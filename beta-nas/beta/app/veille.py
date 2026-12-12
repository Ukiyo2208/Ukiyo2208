"""La veille de Bêta : ce qui mérite un message (sur Discord d'abord), avec des boutons pour agir.

- Borne : ralentie si la maison dépasse l'abonnement (ABONNEMENT_KVA), puis remontée ; rapport à la fin de chaque
  charge (kWh, durée, coût, total du mois) ; rappel le soir si la voiture est basse et pas branchée.
- Caméras : quelqu'un détecté (dehors, ou partout quand la maison est vide), on sonne, livreur à la porte (colis
  attendu dans Bêta Tool, ou colis détecté par la caméra) ; image de la caméra jointe.
- Voiture pas verrouillée la nuit ou quand tout le monde est parti ; résumé de sécurité au coucher.
- Préchauffage de la voiture avant le premier rendez-vous de l'agenda (froid en hiver, chaleur en été).
Logique pure (testable) : main.py lui donne l'état de la maison et envoie les messages."""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

PERSONNE = re.compile(r"person|personne|human|humain|people|pieton", re.I)
COLIS = re.compile(r"package|colis|parcel", re.I)
SONNETTE = re.compile(r"doorbell|sonnette|visitor|visiteur|\bring\b|_ring_|bell", re.I)
MOUVEMENT = re.compile(r"motion|mouvement|movement|moving", re.I)
ENTREE = re.compile(r"porte|entr[ée]e|sonnette|doorbell|portail|portillon|front|door", re.I)
DEHORS = re.compile(r"ext|jardin|terrasse|dehors|fa[cç]ade|portail|all[ée]e|parking|cour\b|garage|rue|front|outdoor|garden|yard", re.I)
OUVERTURES = {"door": "porte", "window": "fenêtre", "garage_door": "porte de garage", "opening": "ouverture"}
VERROUILLE = re.compile(r"^lock|verrouill", re.I)
TOUJOURS_ALLUMES = re.compile(r"frigo|r[ée]frig|cong[ée]l|fridge|freezer|box|routeur|nas\b|serveur|server|borne|wallbox|charger|"
                              r"ballon|chauffe.?eau|pompe|vmc|aquarium|g[ée]n[ée]ral|compteur|linky|total", re.I)
SILENCE_CAMERA = 10 * 60
COURANT_MIN = 6
TENSION = 230


@dataclass
class Message:
    cle: str
    titre: str
    message: str
    boutons: list = field(default_factory=list)
    camera: str = ""
    niveau: str = "info"
    # « alarme » ou « voiture » : la commande ne se fait que sur la tablette de la maison ; ailleurs, la notification
    # ouvre l'appli sur le téléphone (raccourci iPhone ou appli Android)
    ouvrir: str = ""


def _nombre(v):
    try:
        n = float(v)
        return n if n == n else None
    except (TypeError, ValueError):
        return None


def euros(v: float) -> str:
    return f"{v:.2f} €".replace(".", ",")


def kwh(v: float) -> str:
    return f"{v:.1f} kWh".replace(".", ",")


def duree(secondes: float) -> str:
    m = int(secondes // 60)
    return f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"


def maison_vide(personnes: list[dict]) -> bool:
    return bool(personnes) and all(p.get("etat") != "home" for p in personnes)


def puissance_reseau(appareils: list[dict], general: str = "") -> float | None:
    """Comme puissance_generale, mais négative quand la maison rend au réseau (surplus solaire)."""
    from .energie import capteurs
    _, puissances = capteurs(appareils, general=general)
    for p in puissances:
        if p["general"] and _nombre(p["etat"]) is not None:
            return _nombre(p["etat"]) * p["facteur"]
    return None


def puissance_generale(appareils: list[dict], general: str = "") -> float | None:
    """Puissance tirée du réseau par toute la maison (compteur général, pince derrière le disjoncteur, Linky…) en W,
    ou None sans compteur général. Négative quand les panneaux solaires rendent au réseau : comptée 0."""
    from .energie import capteurs
    _, puissances = capteurs(appareils, general=general)
    for p in puissances:
        if p["general"] and _nombre(p["etat"]) is not None:
            return max(0.0, _nombre(p["etat"]) * p["facteur"])
    return None


def camera_de(capteur: dict, appareils: list[dict], groupes: list[dict]) -> dict | None:
    """La caméra liée à un capteur : même appareil, sinon même pièce."""
    for g in groupes:
        if capteur["id"] in (g.get("entites") or []):
            cam = next((e for e in g["entites"] if e.startswith("camera.")), None)
            if cam:
                return next((a for a in appareils if a["id"] == cam), {"id": cam, "nom": g.get("nom", cam)})
    if capteur.get("piece_id"):
        return next((a for a in appareils if a["id"].startswith("camera.") and a.get("piece_id") == capteur["piece_id"]), None)
    return None


def genre_detection(a: dict) -> str | None:
    """sonnette, colis, personne, mouvement ou None pour un capteur."""
    domaine, cls = a["id"].split(".", 1)[0], (a.get("attr") or {}).get("device_class")
    texte = f"{a['id']} {a.get('nom', '')}"
    if domaine == "event":
        return "sonnette" if cls == "doorbell" or SONNETTE.search(texte) else None
    if domaine != "binary_sensor":
        return None
    if COLIS.search(texte):
        return "colis"
    if SONNETTE.search(texte):
        return "sonnette"
    if PERSONNE.search(texte):
        return "personne"
    if cls in ("motion", "moving", "occupancy", "presence") or MOUVEMENT.search(texte):
        return "mouvement"
    return None


class Veille:
    def __init__(self, fichier_charges: Path | None = None, abonnement_kva: float = 9.0, courant_max: int = 16,
                 prix_kwh: float = 0.2516, mode_cameras: str = "exterieur", heure_rappel: str = "21:00",
                 heure_coucher: str = "22:30", seuil_batterie: float = 30, trajet_min: int = 20):
        self.fichier_charges = fichier_charges
        self._abonnement_w = abonnement_kva * 1000
        self.elec = None  # electricite.Electricite : réglages de Bêta home › Énergie (abonnement, délestage, notification)
        self.courant_max, self.prix_kwh, self.mode_cameras = courant_max, prix_kwh, mode_cameras
        self.fin_au_debranchement = False  # charge pilotée (soleil, heures creuses) : les pauses ne coupent pas le rapport
        self.tarif = None  # tarifs.Tarif : chaque kWh de la charge compté au prix de son heure (heures creuses)
        self.heure_rappel, self.heure_coucher = heure_rappel, heure_coucher
        self.seuil_batterie, self.trajet_min = seuil_batterie, trajet_min
        self._faits: set[str] = set()  # messages du jour déjà envoyés (clé + date)
        self._derniers: dict[str, float] = {}  # anti-répétition : clé -> instant
        self._silence: dict[str, float] = {}  # caméra -> muette jusqu'à
        self._session: dict | None = None
        self._bas_depuis: float | None = None
        self._ralentie = False
        self._deverrouillee_depuis: float | None = None
        self.detections_du_jour: dict[str, int] = {}
        try:
            self.charges: list[dict] = json.loads(fichier_charges.read_text(encoding="utf-8")) if fichier_charges else []
        except (OSError, ValueError):
            self.charges = []

    # ------------------------------------------------------------ utilitaires
    def _une_fois(self, cle: str, jour: str) -> bool:
        k = f"{cle}:{jour}"
        if k in self._faits:
            return False
        if len(self._faits) > 200:  # Bêta tourne des mois : on oublie les jours passés
            self._faits = {f for f in self._faits if f.endswith(f":{jour}")}
        self._faits.add(k)
        return True

    def _pas_trop_souvent(self, cle: str, maintenant: float, delai: float) -> bool:
        if maintenant - self._derniers.get(cle, float("-inf")) < delai:
            return False
        self._derniers[cle] = maintenant
        return True

    @staticmethod
    def _a_l_heure(heure: str, maintenant: datetime, fenetre_min: int = 20) -> bool:
        h, m = (int(x) for x in heure.split(":"))
        ecart = (maintenant.hour * 60 + maintenant.minute) - (h * 60 + m)
        return 0 <= ecart < fenetre_min

    def taire(self, camera: str, minutes: int = 60) -> None:
        self._silence[camera] = time.time() + minutes * 60

    # ------------------------------------------------------------ borne : délestage
    @property
    def abonnement_w(self) -> float:
        return self.elec.abonnement_w if self.elec else self._abonnement_w

    @property
    def ralentie(self) -> bool:
        return self._ralentie

    def liberer(self) -> None:
        """Délestage arrêté pendant qu'il bridait la borne : on oublie, la page remet le courant au maximum."""
        self._ralentie, self._bas_depuis = False, None
        if self.elec:
            self.elec.fin_delestage()

    def delestage(self, puissance_w: float | None, borne: dict | None, maintenant: float | None = None) -> tuple[int | None, Message | None]:
        """Nouveau courant max de la borne (A) si la maison dépasse l'abonnement, ou None ; et un message la 1re fois."""
        maintenant = time.time() if maintenant is None else maintenant
        actif = self.elec.reglages.delestage if self.elec else self.abonnement_w > 0
        if not actif or self.abonnement_w <= 0:  # délestage arrêté : Bêta ne touche jamais au courant de la borne
            return None, None
        minimum = max(COURANT_MIN, self.elec.reglages.courant_min) if self.elec else COURANT_MIN
        if puissance_w is None or not borne or not borne.get("en_charge") or not borne["entites"].get("courant"):
            self._bas_depuis = None
            if borne and not borne.get("branchee"):
                self._ralentie = False
                if self.elec:
                    self.elec.fin_delestage(maintenant)
            return None, None
        courant = int(borne.get("courant_max") or self.courant_max)
        if puissance_w > self.abonnement_w * 0.95 and courant > minimum:
            exces = puissance_w - self.abonnement_w * 0.85
            nouveau = max(minimum, courant - max(2, math.ceil(exces / TENSION)))
            self._bas_depuis = None
            message = None
            if self.elec:
                self.elec.debut_delestage(puissance_w, nouveau, maintenant)
            if not self._ralentie and (not self.elec or self.elec.reglages.notifier_delestage):
                message = Message("delestage", "⚡ Borne ralentie", f"La maison consomme {puissance_w / 1000:.1f} kW pour un abonnement de "
                                  f"{self.abonnement_w / 1000:.0f} kVA : la borne passe de {courant} à {nouveau} A pour ne pas disjoncter. "
                                  "Elle remontera toute seule.".replace(".", ",", 1))
            self._ralentie = True
            return nouveau, message
        # Ne remonte que ce que Bêta a lui-même baissé (un courant réglé à la main, pour un essai, reste tel quel)
        if self._ralentie and puissance_w < self.abonnement_w * 0.75 and courant < self.courant_max:
            self._bas_depuis = self._bas_depuis or maintenant
            if maintenant - self._bas_depuis >= 120:
                self._bas_depuis = maintenant
                nouveau = min(self.courant_max, courant + 2)
                if nouveau == self.courant_max:
                    self._ralentie = False
                    if self.elec:
                        self.elec.fin_delestage(maintenant)
                return nouveau, None
        else:
            self._bas_depuis = None
        return None, None

    # ------------------------------------------------------------ borne : chaque charge
    def suivre_charge(self, borne: dict | None, batterie: float | None = None, maintenant: float | None = None) -> Message | None:
        """Début et fin de charge ; à la fin, le rapport (kWh, durée, coût, mois) est gardé et renvoyé."""
        maintenant = time.time() if maintenant is None else maintenant
        if not borne:
            return None
        statut = borne["statut"].lower()
        if statut in ("charging", "suspendedev", "suspendedevse"):
            if self._session is None:
                self._session = {"debut": maintenant, "kwh": 0.0, "euros": 0.0, "kwh_hc": 0.0, "euros_hc": 0.0, "batterie_debut": batterie, "pic_kw": 0.0}
            s = self._session
            self._compter(s, borne.get("session_kwh") or 0.0, maintenant)
            s["pic_kw"] = max(s["pic_kw"], borne.get("kw") or 0.0)
            s["batterie_fin"] = batterie
            if statut == "charging":
                s["fin_charge"] = maintenant
            return None
        fins = ("available", "unavailable", "faulted") if self.fin_au_debranchement else ("finishing", "available", "preparing", "unavailable", "faulted")
        if self._session is None or statut not in fins:
            return None
        s, self._session = self._session, None
        self._compter(s, borne.get("session_kwh") or 0.0, s.get("fin_charge", maintenant))
        if s["kwh"] < 0.1:
            return None
        fin = s.get("fin_charge", maintenant)
        charge = {"debut": s["debut"], "fin": fin, "kwh": round(s["kwh"], 2), "euros": round(s["euros"], 2),
                  "batterie_debut": s.get("batterie_debut"), "batterie_fin": s.get("batterie_fin"), "pic_kw": round(s["pic_kw"], 1)}
        hphc = bool(self.tarif and self.tarif.mode == "hphc")
        if hphc:  # avant d'enregistrer : la part mesurée en heures creuses ne doit pas être perdue au redémarrage
            charge["kwh_hc"] = round(s["kwh_hc"], 2)
            charge["euros_hc"] = round(s.get("euros_hc", 0.0), 2)
            charge["tout_hp"] = round(s["kwh"] * self.tarif.hp, 2)  # ce qu'elle aurait coûté tout en heures pleines
        self.charges.append(charge)
        del self.charges[:-200]
        self._sauver_charges()
        mois = datetime.fromtimestamp(fin).strftime("%Y-%m")
        du_mois = [c for c in self.charges if datetime.fromtimestamp(c["fin"]).strftime("%Y-%m") == mois]
        lignes = [f"⚡ {kwh(charge['kwh'])} en {duree(fin - s['debut'])} · {euros(charge['euros'])}"]
        if hphc:
            part = s["kwh_hc"] / s["kwh"] * 100
            hp_kwh, hp_euros = s["kwh"] - s["kwh_hc"], charge["euros"] - charge["euros_hc"]
            lignes.append(f"🌙 HC {kwh(s['kwh_hc'])} · {euros(charge['euros_hc'])}  ☀️ HP {kwh(hp_kwh)} · {euros(hp_euros)} ({part:.0f} % en creuses)")
            if charge["tout_hp"] - charge["euros"] >= 0.05:
                lignes.append(f"💰 {euros(charge['tout_hp'] - charge['euros'])} économisés grâce aux heures creuses")
        if charge["batterie_debut"] is not None and charge["batterie_fin"] is not None:
            gain = charge["batterie_fin"] - charge["batterie_debut"]
            lignes.append(f"🔋 {charge['batterie_debut']:.0f} % → {charge['batterie_fin']:.0f} % (+{gain:.0f} %)"
                          + (f" · {euros(charge['euros'] / gain)} les 1 %" if gain >= 5 else ""))
        if charge["pic_kw"]:
            lignes.append(f"📈 jusqu'à {charge['pic_kw']:.1f} kW".replace(".", ","))
        lignes.append(f"📅 Ce mois-ci : {len(du_mois)} charge{'s' if len(du_mois) > 1 else ''}, {kwh(sum(c['kwh'] for c in du_mois))}, "
                      f"{euros(sum(c['euros'] for c in du_mois))}")
        return Message("fin_charge", "🔋 Charge terminée", "\n".join(lignes))

    def _compter(self, s: dict, session_kwh: float, instant: float) -> None:
        """Les kWh ajoutés depuis le dernier passage, comptés au prix de cette heure-là."""
        ajout = max(0.0, session_kwh - s["kwh"])
        if not ajout:
            return
        quand = datetime.fromtimestamp(instant)
        prix = self.tarif.prix(quand) if self.tarif else self.prix_kwh
        s["kwh"] += ajout
        s["euros"] += ajout * prix
        if self.tarif and self.tarif.creuse(quand):
            s["kwh_hc"] += ajout
            s["euros_hc"] = s.get("euros_hc", 0.0) + ajout * prix

    def recalculer_charges(self, tarif) -> int:
        """Recompte le coût des recharges notées avec le tarif actuel (après un changement de prix dans la page).
        La part en heures creuses vient de la charge elle-même quand elle a été mesurée ; sinon elle est estimée
        d'après les heures de début et de fin (puissance supposée constante). Renvoie le nombre de recharges revues."""
        from datetime import timedelta
        for c in self.charges:
            hphc = tarif.mode == "hphc"
            if hphc:
                if c.get("kwh_hc") is None or c.get("estime"):
                    debut, fin = datetime.fromtimestamp(c["debut"]), datetime.fromtimestamp(max(c["fin"], c["debut"] + 60))
                    pas, n, creuses, t = timedelta(minutes=5), 0, 0, debut
                    while t < fin and n < 2000:
                        creuses += tarif.creuse(t)
                        n += 1
                        t += pas
                    c["kwh_hc"], c["estime"] = round(c["kwh"] * creuses / max(1, n), 2), True
                c["euros_hc"] = round(c["kwh_hc"] * tarif.hc, 2)
                c["euros"] = round(c["euros_hc"] + (c["kwh"] - c["kwh_hc"]) * tarif.hp, 2)
                c["tout_hp"] = round(c["kwh"] * tarif.hp, 2)
            else:
                c["euros"] = round(c["kwh"] * tarif.base, 2)
                for k in ("euros_hc", "tout_hp"):
                    c.pop(k, None)
        self._sauver_charges()
        return len(self.charges)

    def _sauver_charges(self) -> None:
        if not self.fichier_charges:
            return
        self.fichier_charges.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichier_charges.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.charges, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.fichier_charges)

    def bilan_charges(self, maintenant: float | None = None, batterie: float | None = None) -> dict:
        """Recharges : coût (heures creuses / pleines), % chargés, et % déchargés entre deux recharges (les trajets).
        `batterie` : le niveau actuel de la voiture, pour ce qui a été utilisé depuis la dernière recharge."""
        maintenant = time.time() if maintenant is None else maintenant
        mois = datetime.fromtimestamp(maintenant).strftime("%Y-%m")
        enrichies = []
        for i, c in enumerate(self.charges):
            c = dict(c)
            if c.get("batterie_debut") is not None and c.get("batterie_fin") is not None:
                c["gain"] = round(c["batterie_fin"] - c["batterie_debut"], 1)
                if c["gain"] >= 5:
                    c["euros_par_pct"] = round(c["euros"] / c["gain"], 4)
                    c["kwh_par_pct"] = round(c["kwh"] / c["gain"], 3)
            avant = self.charges[i - 1] if i else None
            if avant and avant.get("batterie_fin") is not None and c.get("batterie_debut") is not None:
                utilise = avant["batterie_fin"] - c["batterie_debut"]
                if utilise > 0:
                    c["utilise_avant"] = round(utilise, 1)  # % consommés en roulant depuis la recharge précédente
                    if avant.get("euros") and (avant.get("batterie_fin", 0) - (avant.get("batterie_debut") or 0)) >= 5:
                        c["euros_utilise_avant"] = round(utilise * avant["euros"] / (avant["batterie_fin"] - avant["batterie_debut"]), 2)
            enrichies.append(c)
        du_mois = [c for c in enrichies if datetime.fromtimestamp(c["fin"]).strftime("%Y-%m") == mois]
        bilan_mois = {"nombre": len(du_mois), "kwh": round(sum(c["kwh"] for c in du_mois), 2), "euros": round(sum(c["euros"] for c in du_mois), 2),
                      "pct_charges": round(sum(c.get("gain", 0) for c in du_mois), 1),
                      "pct_utilises": round(sum(c.get("utilise_avant", 0) for c in du_mois), 1)}
        if self.tarif and self.tarif.mode == "hphc" and any("kwh_hc" in c for c in du_mois):
            bilan_mois |= {"kwh_hc": round(sum(c.get("kwh_hc", 0) for c in du_mois), 2), "euros_hc": round(sum(c.get("euros_hc", 0) for c in du_mois), 2),
                           "economie": round(sum(c.get("tout_hp", c["euros"]) - c["euros"] for c in du_mois), 2)}
        out = {"dernieres": enrichies[-10:][::-1], "mois": bilan_mois, "en_cours": None, "depuis": None}
        if self._session:
            s = self._session
            out["en_cours"] = {"debut": s["debut"], "kwh": round(s["kwh"], 2), "euros": round(s["euros"], 2), "kwh_hc": round(s["kwh_hc"], 2),
                               "batterie_debut": s.get("batterie_debut"), "batterie": s.get("batterie_fin")}
        elif self.charges and batterie is not None and self.charges[-1].get("batterie_fin") is not None:
            derniere = enrichies[-1]
            utilise = derniere["batterie_fin"] - batterie
            out["depuis"] = {"fin": derniere["fin"], "batterie_fin": derniere["batterie_fin"], "batterie": batterie,
                             "utilise": round(max(0.0, utilise), 1),
                             "euros": round(max(0.0, utilise) * derniere["euros_par_pct"], 2) if derniere.get("euros_par_pct") else None}
        return out

    # ------------------------------------------------------------ caméras, sonnette, livreur
    def detection(self, capteur: dict, camera: dict | None, personnes: list[dict], colis_attendus: int = 0,
                  lumieres_piece: bool = False, maintenant: float | None = None) -> Message | None:
        """Un capteur vient de passer à « détecté » (ou la sonnette a sonné)."""
        maintenant = time.time() if maintenant is None else maintenant
        genre = genre_detection(capteur)
        if not genre or self.mode_cameras == "non":
            return None
        cam_id = (camera or {}).get("id", "")
        if cam_id and self._silence.get(cam_id, 0) > maintenant:
            return None
        nom_cam = (camera or {}).get("nom") or capteur.get("nom") or "la caméra"
        lieu = f"{nom_cam} {(camera or capteur).get('piece', '')}"
        dehors, vide = bool(DEHORS.search(lieu)), maison_vide(personnes)
        entree = bool(ENTREE.search(lieu))
        if genre == "mouvement" and not vide:
            return None
        if genre == "personne" and not (vide or self.mode_cameras == "toujours" or (self.mode_cameras == "exterieur" and dehors)):
            return None
        if not self._pas_trop_souvent(f"{cam_id or capteur['id']}:{'porte' if genre in ('sonnette', 'colis') else 'presence'}",
                                      maintenant, 120 if genre == "sonnette" else SILENCE_CAMERA):
            return None
        jour = datetime.fromtimestamp(maintenant).strftime("%Y-%m-%d")
        if jour not in self.detections_du_jour:
            self.detections_du_jour = {j: n for j, n in self.detections_du_jour.items() if j >= datetime.fromtimestamp(maintenant - 7 * 86400).strftime("%Y-%m-%d")}
        self.detections_du_jour[jour] = self.detections_du_jour.get(jour, 0) + 1
        if genre == "colis":
            titre, texte = "📦 Colis déposé", f"La caméra {nom_cam} voit un colis."
        elif genre == "sonnette" and colis_attendus:
            titre, texte = "📦 Livreur à la porte", f"On sonne et {colis_attendus} colis {'sont attendus' if colis_attendus > 1 else 'est attendu'} aujourd'hui."
        elif genre == "sonnette":
            titre, texte = "🔔 On sonne à la porte", f"Quelqu'un sonne ({nom_cam})."
        elif genre == "personne" and entree and colis_attendus:
            titre, texte = "📦 Livreur probable", f"Quelqu'un devant {nom_cam}, et un colis est attendu aujourd'hui."
        elif vide:
            titre, texte = ("🚨 Quelqu'un alors que la maison est vide" if genre == "personne" else "🚨 Mouvement alors que la maison est vide",
                            f"{'Personne détectée' if genre == 'personne' else 'Mouvement'} : {nom_cam}.")
        else:
            titre, texte = "👤 Quelqu'un dehors", f"Personne détectée : {nom_cam}."
        boutons = []
        if lumieres_piece and (camera or capteur).get("piece_id"):
            boutons.append({"id": f"lumieres:allumer:{(camera or capteur)['piece_id']}", "titre": "💡 Allumer les lumières"})
        if cam_id:
            boutons.append({"id": f"camera:taire:{cam_id}", "titre": "🔕 Silence 1 h"})
        return Message(f"camera:{cam_id}", titre, texte, boutons, cam_id, "attention" if vide else "info")

    # ------------------------------------------------------------ voiture
    def voiture_verrou(self, voiture: dict | None, personnes: list[dict], maintenant: datetime | None = None) -> Message | None:
        maintenant = maintenant or datetime.now()
        verrou = ((voiture or {}).get("champs") or {}).get("verrou")
        if not verrou or VERROUILLE.search(str(verrou.get("etat"))) or str(verrou.get("etat")) in ("unavailable", "unknown"):
            self._deverrouillee_depuis = None
            return None
        nuit = maintenant.hour >= 22 or maintenant.hour < 6
        if not (nuit or maison_vide(personnes)):
            return None
        instant = maintenant.timestamp()
        self._deverrouillee_depuis = self._deverrouillee_depuis or instant
        if instant - self._deverrouillee_depuis < 300 or not self._pas_trop_souvent("voiture_verrou", instant, 3 * 3600):
            return None
        raison = "Il fait nuit" if nuit else "Tout le monde est parti"
        return Message("voiture_verrou", "🚗 Voiture pas verrouillée", f"{raison} et {voiture['nom']} n'est pas verrouillée.",
                       niveau="attention", ouvrir="voiture")

    def rappel_charge(self, voiture: dict | None, borne: dict | None, vacances: bool, maintenant: datetime | None = None) -> Message | None:
        maintenant = maintenant or datetime.now()
        if vacances or not voiture or not self._a_l_heure(self.heure_rappel, maintenant):
            return None
        champs = voiture.get("champs") or {}
        pct = _nombre((champs.get("batterie") or {}).get("etat"))
        position = (champs.get("position") or {}).get("etat")
        if pct is None or pct >= self.seuil_batterie or (position and position != "home") or (borne and borne.get("branchee")):
            return None
        if not self._une_fois("rappel_charge", maintenant.strftime("%Y-%m-%d")):
            return None
        return Message("rappel_charge", "🔌 Pense à brancher la voiture", f"{voiture['nom']} est à {pct:.0f} % et n'est pas branchée.")

    def prechauffage(self, voiture: dict | None, evenements: list[dict], temperature: float | None, saison: str, vacances: bool,
                     maintenant: datetime | None = None) -> Message | None:
        """15 minutes avant de partir au premier rendez-vous (heure moins le trajet) : proposer de préchauffer."""
        maintenant = maintenant or datetime.now()
        champs = (voiture or {}).get("champs") or {}
        if vacances or not voiture or not champs.get("demarrage") or temperature is None:
            return None
        if (champs.get("position") or {}).get("etat") not in (None, "home"):
            return None
        froid, chaud = saison != "ete" and temperature < 5, saison != "hiver" and temperature > 27
        if not (froid or chaud):
            return None
        for ev in evenements:
            m = re.match(r"^(\d{1,2})[:h](\d{2})", str(ev.get("time") or ""))
            if not m:
                continue
            rdv = maintenant.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
            depart = (rdv.timestamp() - self.trajet_min * 60)
            if not (depart - 15 * 60 <= maintenant.timestamp() < depart):
                continue
            if not self._une_fois(f"prechauffage:{ev.get('title')}:{ev.get('time')}", maintenant.strftime("%Y-%m-%d")):
                return None
            quoi = "préchauffer" if froid else "rafraîchir"
            return Message("prechauffage", f"{'🔥' if froid else '❄️'} {quoi.capitalize()} la voiture ?",
                           f"Il fait {temperature:.0f} °C. « {ev.get('title')} » à {rdv:%H:%M} : départ dans environ "
                           f"{max(1, round((depart - maintenant.timestamp()) / 60))} min.", ouvrir="voiture")
        return None

    # ------------------------------------------------------------ coucher et vacances
    def coucher(self, appareils: list[dict], voiture: dict | None, borne: dict | None, bouton_alarme: dict | None,
                maintenant: datetime | None = None, forcer: bool = False, puissances: list[dict] | None = None) -> Message | None:
        """Le tour de la maison avant de dormir, avec les boutons pour corriger."""
        maintenant = maintenant or datetime.now()
        if not forcer and (not self._a_l_heure(self.heure_coucher, maintenant)
                           or not self._une_fois("coucher", maintenant.strftime("%Y-%m-%d"))):
            return None
        lignes, boutons, ouvrir = [], [], []
        ouvertes = [a["nom"] for a in appareils if a["id"].startswith("binary_sensor.") and a.get("etat") == "on"
                    and (a.get("attr") or {}).get("device_class") in OUVERTURES and not a.get("technique")]
        garages = [a["nom"] for a in appareils if a["id"].startswith("cover.") and a.get("etat") in ("open", "opening")
                   and (a.get("attr") or {}).get("device_class") in ("garage", "gate")]
        if ouvertes or garages:
            lignes.append("🚪 Ouvert : " + ", ".join(ouvertes + garages))
        chauffe = [a for a in appareils if a["id"].startswith("climate.") and (a.get("etat") in ("heat", "heat_cool", "auto")
                   and (a.get("attr") or {}).get("hvac_action") in (None, "heating", "preheating"))]
        fenetres = [a for a in appareils if a["id"].startswith("binary_sensor.") and a.get("etat") == "on"
                    and (a.get("attr") or {}).get("device_class") in ("window", "opening") and not a.get("technique")]
        if chauffe and fenetres:
            pieces = {a.get("piece_id") for a in chauffe}
            memes = [f["nom"] for f in fenetres if f.get("piece_id") in pieces] or [f["nom"] for f in fenetres]
            lignes.append("🔥 Chauffage allumé avec la fenêtre ouverte : " + ", ".join(memes[:4]))
        allumes = [p for p in (puissances or []) if not p.get("general") and p.get("watts", 0) >= 300
                   and not TOUJOURS_ALLUMES.search(f"{p['id']} {p.get('nom', '')}")]
        if allumes:
            lignes.append("⚡ Encore allumé : " + ", ".join(f"{p['nom']} ({p['watts']} W)"
                                                         for p in sorted(allumes, key=lambda p: -p["watts"])[:4]))
        champs = (voiture or {}).get("champs") or {}
        pct = _nombre((champs.get("batterie") or {}).get("etat"))
        position = (champs.get("position") or {}).get("etat")
        pas_branchee = pct is not None and pct < 30 and position in (None, "home") and not (borne and borne.get("branchee"))
        if pas_branchee:
            lignes.append(f"🔋 {voiture['nom']} à {pct:.0f} % et pas branchée")
        alarme = next((a for a in appareils if a["id"].startswith("alarm_control_panel.")), None)
        if alarme:
            armee = str(alarme.get("etat")).startswith("armed")
            lignes.append(f"🛡 Alarme : {'activée' if armee else 'désactivée'}")
            if not armee:
                ouvrir.append("alarme")
        verrou = ((voiture or {}).get("champs") or {}).get("verrou")
        if verrou:
            ok = bool(VERROUILLE.search(str(verrou.get("etat"))))
            lignes.append(f"🚗 Voiture : {'verrouillée' if ok else 'PAS verrouillée'}")
            if not ok:
                ouvrir.append("voiture")
        if borne:
            lignes.append(f"🔌 Borne : {borne['libelle'].lower()}")
        lumieres = [a for a in appareils if a["id"].startswith("light.") and a.get("etat") == "on" and not a.get("technique")]
        if lumieres:
            lignes.append(f"💡 {len(lumieres)} lumière{'s' if len(lumieres) > 1 else ''} allumée{'s' if len(lumieres) > 1 else ''} : "
                          + ", ".join(a["nom"] for a in lumieres[:6]))
            boutons.append({"id": "lumieres:eteindre:tout", "titre": "💡 Tout éteindre"})
        tout_va = not (ouvertes or garages or boutons or ouvrir or allumes or pas_branchee or (chauffe and fenetres))
        return Message("coucher", "🌙 " + ("Tout est en ordre pour la nuit" if tout_va else "Avant de dormir"),
                       "\n".join(lignes) or "Rien à signaler.", boutons, ouvrir=ouvrir[0] if ouvrir else "")

    def resume_vacances(self, appareils: list[dict], personnes: list[dict], energie_jour: dict | None,
                        maintenant: datetime | None = None) -> Message | None:
        maintenant = maintenant or datetime.now()
        if not self._a_l_heure("20:00", maintenant) or not self._une_fois("vacances", maintenant.strftime("%Y-%m-%d")):
            return None
        temp = [_nombre(a.get("etat")) for a in appareils if a["id"].startswith("sensor.") and (a.get("attr") or {}).get("device_class") == "temperature"
                and not DEHORS.search(f"{a['id']} {a.get('nom', '')} {a.get('piece', '')}")]
        temp = [t for t in temp if t is not None]
        ouvertes = [a["nom"] for a in appareils if a["id"].startswith("binary_sensor.") and a.get("etat") == "on"
                    and (a.get("attr") or {}).get("device_class") in OUVERTURES]
        alarme = next((a for a in appareils if a["id"].startswith("alarm_control_panel.")), None)
        lignes = [f"🌡 {sum(temp) / len(temp):.1f} °C dans la maison".replace(".", ",") if temp else "",
                  f"🛡 Alarme {'activée' if alarme and str(alarme.get('etat')).startswith('armed') else 'désactivée'}" if alarme else "",
                  "🚪 Ouvert : " + ", ".join(ouvertes) if ouvertes else "🚪 Tout est fermé",
                  f"⚡ {kwh(energie_jour['kwh'])} aujourd'hui ({euros(energie_jour['euros'])})" if energie_jour else "",
                  f"📷 {self.detections_du_jour.get(maintenant.strftime('%Y-%m-%d'), 0)} détection(s) des caméras aujourd'hui",
                  "👥 Quelqu'un est à la maison" if not maison_vide(personnes) else ""]
        return Message("vacances", "🏖 La maison pendant les vacances", "\n".join(l for l in lignes if l))
