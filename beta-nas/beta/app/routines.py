"""Routines de la maison, réglables dans Bêta home › Options :

- appareils oubliés : four, plaque, fer à repasser… qui tirent encore du courant quand personne n'est là, ou tard ;
- volets selon le soleil : l'été, Bêta ferme les volets de la façade au soleil quand il fait chaud, puis les
  rouvre quand le soleil est passé (seulement ceux qu'il a fermés, et s'ils n'ont pas bougé entre-temps) ;
  activé d'un clic dans la page, puis automatique (porte de garage, portail et portes jamais commandés) ;
- « J'arrive » (Bêta Map) : ce que Bêta prépare quand le guidage approche de la maison ;
- rapport du mois, le 1er au matin.
Réglages et état dans data/routines.json.
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

RISQUE = re.compile(r"\bfour\b|plaque|induction|cuisini[eè]re|vitroc|fer [àa] repasser|centrale vapeur|\bfer\b|lisseur|"
                    r"s[eè]che.?cheveux|friteuse|grille.?pain|plancha|raclette|gaufrier|radiateur d.appoint|"
                    r"chauffage d.appoint|soufflant|convecteur mobile", re.I)
ORIENTATIONS = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SO": 225, "O": 270, "NO": 315}
INTERDITS = {"garage", "gate", "door"}  # comme maison.INTERDITS : jamais commandés
RE_INTERDIT = re.compile(r"garage|portail|portillon|\bporte\b", re.I)
DOMAINES_ARRIVEE = ("light", "switch", "climate", "scene", "script", "fan", "input_boolean", "media_player")
RE_ARRIVEE_INTERDIT = re.compile(r"alarme|serrure|lock|garage|portail|borne|charger|wallbox", re.I)


# ---------------------------------------------------------------- soleil (sans Internet)
def soleil(lat: float, lon: float, quand: datetime | None = None) -> tuple[float, float]:
    """(hauteur, azimut) du soleil en degrés (azimut : 0 = nord, 90 = est, 180 = sud). Algorithme de la NOAA."""
    t = (quand or datetime.now(timezone.utc)).astimezone(timezone.utc)
    jour = t.timetuple().tm_yday
    heure = t.hour + t.minute / 60 + t.second / 3600
    g = 2 * math.pi / 365 * (jour - 1 + (heure - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    angle = math.radians(((heure * 60 + eqt + 4 * lon) / 4) - 180)
    phi = math.radians(lat)
    cos_zen = math.sin(phi) * math.sin(decl) + math.cos(phi) * math.cos(decl) * math.cos(angle)
    zen = math.acos(max(-1.0, min(1.0, cos_zen)))
    hauteur = 90 - math.degrees(zen)
    az = math.degrees(math.atan2(math.sin(angle), math.cos(angle) * math.sin(phi) - math.tan(decl) * math.cos(phi))) + 180
    return round(hauteur, 2), round(az % 360, 2)


def ecart_angle(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


# ---------------------------------------------------------------- réglages
@dataclass
class Reglages:
    oublis: bool = True
    oublis_minutes: int = 20
    volets_auto: bool = False  # activé d'un clic dans Bêta home
    volets_temperature: float = 24.0  # °C dehors à partir desquels on ferme côté soleil
    volets_position: int = 0  # 0 = fermé ; ex. 20 pour laisser un peu de jour
    orientations: dict = field(default_factory=dict)  # cover.x -> "S", "SO"…
    arrivee: list = field(default_factory=list)  # entités allumées à l'arrivée
    arrivee_auto: bool = False  # sans demander, quand le guidage arrive à la maison
    arrivee_lumieres_nuit: bool = True  # les lumières seulement quand il fait nuit
    rapport_mois: bool = True


@dataclass
class Routines:
    fichier: Path | None = None
    reglages: Reglages = field(default_factory=Reglages)
    volets_fermes: dict = field(default_factory=dict)  # cover -> {"avant": position, "mise": position, "t": instant}
    dernier_rapport: str = ""
    _oublis: dict = field(default_factory=dict)  # sensor -> depuis
    _signales: set = field(default_factory=set)
    coupables: set = field(default_factory=set)  # prises qu'un bouton « Couper » peut éteindre (appareils oubliés signalés)

    @classmethod
    def charger(cls, fichier: Path | None) -> "Routines":
        r = cls(fichier)
        try:
            d = json.loads(fichier.read_text(encoding="utf-8")) if fichier else {}
        except (OSError, ValueError):
            d = {}
        connus = Reglages.__dataclass_fields__
        r.reglages = Reglages(**{**asdict(Reglages()), **{k: v for k, v in (d.get("reglages") or {}).items() if k in connus}})
        r.volets_fermes = d.get("volets_fermes") or {}
        r.dernier_rapport = d.get("dernier_rapport", "")
        return r

    def enregistrer(self) -> None:
        if not self.fichier:
            return
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps({"reglages": asdict(self.reglages), "volets_fermes": self.volets_fermes,
                                   "dernier_rapport": self.dernier_rapport}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.fichier)

    def regler(self, champs: dict, appareils: list[dict] | None = None) -> Reglages:
        r = asdict(self.reglages)
        for k, v in champs.items():
            if v is None or k not in r:
                continue
            if k == "oublis_minutes":
                v = int(v)
                if not 5 <= v <= 240:
                    raise ValueError("Entre 5 et 240 minutes.")
            elif k == "volets_temperature":
                v = float(str(v).replace(",", "."))
                if not 15 <= v <= 40:
                    raise ValueError("Température entre 15 et 40 °C.")
            elif k == "volets_position":
                v = int(v)
                if not 0 <= v <= 60:
                    raise ValueError("Position fermée entre 0 et 60 %.")
            elif k == "orientations":
                v = {c: o for c, o in dict(v).items() if re.fullmatch(r"cover\.[a-z0-9_]+", c) and o in ORIENTATIONS}
                if appareils is not None:
                    interdits = {a["id"] for a in appareils if a["id"].startswith("cover.") and volet_interdit(a)}
                    v = {c: o for c, o in v.items() if c not in interdits}
            elif k == "arrivee":
                v = [e for e in list(v)[:30] if isinstance(e, str) and e.split(".", 1)[0] in DOMAINES_ARRIVEE
                     and not RE_ARRIVEE_INTERDIT.search(e)]
            elif isinstance(r[k], bool):
                v = bool(v)
            r[k] = v
        self.reglages = Reglages(**r)
        self.enregistrer()
        return self.reglages

    # ------------------------------------------------------------ appareils oubliés
    def oublis(self, puissances: list[dict], appareils: list[dict], maison_vide: bool, maintenant: float | None = None) -> list[dict]:
        """Les appareils à risque allumés depuis trop longtemps quand personne n'est là, ou la nuit (23 h - 5 h).
        Un message par épisode ; renvoie [{nom, watts, minutes, interrupteur}]."""
        if not self.reglages.oublis:
            self._oublis.clear()
            return []
        maintenant = time.time() if maintenant is None else maintenant
        heure = datetime.fromtimestamp(maintenant).hour
        moment = maison_vide or heure >= 23 or heure < 5
        index = {a["id"]: a for a in appareils}
        alertes, vus = [], set()
        for p in puissances:
            if p.get("general") or p.get("watts", 0) < 150:
                continue
            a = index.get(p["id"], {})
            if not RISQUE.search(f"{p['id']} {p.get('nom', '')} {a.get('nom_appareil', '')}"):
                continue
            vus.add(p["id"])
            if not moment:
                self._oublis[p["id"]] = maintenant  # allumé pendant qu'on est là : normal, on repart de zéro
                continue
            depuis = self._oublis.setdefault(p["id"], maintenant)
            minutes = (maintenant - depuis) / 60
            if minutes >= self.reglages.oublis_minutes and p["id"] not in self._signales:
                self._signales.add(p["id"])
                alertes.append({"id": p["id"], "nom": p.get("nom", p["id"]), "watts": p["watts"], "minutes": round(minutes),
                                "interrupteur": interrupteur_de(a, appareils), "vide": maison_vide})
        for eid in list(self._oublis):
            if eid not in vus:  # éteint : l'épisode est fini
                self._oublis.pop(eid, None)
                self._signales.discard(eid)
        return alertes

    # ------------------------------------------------------------ volets
    def volets(self, appareils: list[dict], lat: float | None, lon: float | None, temperature: float | None, saison: str,
               quand: datetime | None = None) -> tuple[list[tuple[str, str, dict]], list[str]]:
        """(appels Home Assistant, phrases) : fermer côté soleil quand il fait chaud l'été, rouvrir après."""
        r = self.reglages
        if not r.volets_auto or lat is None or lon is None:
            return [], []
        hauteur, azimut = soleil(lat, lon, quand)
        chaud = saison == "ete" and temperature is not None and temperature >= r.volets_temperature
        index = {a["id"]: a for a in appareils}
        appels, phrases, change = [], [], False
        for cover, orientation in r.orientations.items():
            a = index.get(cover)
            if not a or volet_interdit(a) or a.get("etat") in ("unavailable", "unknown"):
                continue
            pos = (a.get("attr") or {}).get("current_position")
            face = ORIENTATIONS[orientation]
            au_soleil = hauteur > 12 and ecart_angle(azimut, face) < 70
            parti = hauteur <= 5 or ecart_angle(azimut, face) > 85  # marge : pas de va-et-vient
            ferme = self.volets_fermes.get(cover)
            if ferme is None and chaud and au_soleil and (pos is None or pos > r.volets_position + 5):
                self.volets_fermes[cover] = {"avant": pos if pos is not None else 100, "mise": r.volets_position, "t": round(time.time())}
                appels.append(_position(cover, r.volets_position, a))
                phrases.append(f"{a.get('nom', cover)} fermé (soleil {orientation.lower() if len(orientation) > 1 else orientation})")
            elif ferme is not None and (parti or saison != "ete"):
                del self.volets_fermes[cover]
                change = True
                bouge = pos is not None and abs(pos - ferme["mise"]) > 5  # quelqu'un l'a réglé à la main : on n'y touche plus
                if not bouge:
                    appels.append(_position(cover, ferme["avant"], a))
                    phrases.append(f"{a.get('nom', cover)} rouvert")
        if appels or change:
            self.enregistrer()
        return appels, phrases


def _position(cover: str, position: int, appareil: dict) -> tuple[str, str, dict]:
    fonctions = int((appareil.get("attr") or {}).get("supported_features") or 0)
    if fonctions & 4 or (appareil.get("attr") or {}).get("current_position") is not None:  # SET_POSITION
        return ("cover", "set_cover_position", {"entity_id": cover, "position": int(position)})
    return ("cover", "close_cover" if position < 50 else "open_cover", {"entity_id": cover})


def volet_interdit(a: dict) -> bool:
    return (a.get("attr") or {}).get("device_class") in INTERDITS or bool(RE_INTERDIT.search(f"{a['id']} {a.get('nom', '')}"))


def interrupteur_de(capteur: dict, appareils: list[dict]) -> str:
    """La prise ou l'interrupteur du même appareil Home Assistant qu'un capteur de puissance (pour « Couper »)."""
    appareil = capteur.get("appareil")
    if not appareil:
        return ""
    return next((a["id"] for a in appareils if a["id"].startswith("switch.") and a.get("appareil") == appareil
                 and not a.get("technique")), "")


def candidats_arrivee(appareils: list[dict]) -> list[dict]:
    return [{"id": a["id"], "nom": a.get("nom", a["id"]), "piece": a.get("piece", "")} for a in appareils
            if a["id"].split(".", 1)[0] in DOMAINES_ARRIVEE and not a.get("technique")
            and not RE_ARRIVEE_INTERDIT.search(f"{a['id']} {a.get('nom', '')}")]


def appels_arrivee(entites: list[str], appareils: list[dict], nuit: bool, lumieres_nuit: bool) -> list[tuple[str, str, dict]]:
    index = {a["id"]: a for a in appareils}
    appels = []
    for eid in entites:
        if eid not in index or RE_ARRIVEE_INTERDIT.search(eid):
            continue
        domaine = eid.split(".", 1)[0]
        if domaine == "light" and lumieres_nuit and not nuit:
            continue
        if domaine == "media_player":
            appels.append(("media_player", "turn_on", {"entity_id": eid}))
        elif domaine in ("scene", "script"):
            appels.append((domaine, "turn_on", {"entity_id": eid}))
        else:
            appels.append((domaine, "turn_on", {"entity_id": eid}))
    return appels


# ---------------------------------------------------------------- rapport du mois
def rapport_du_mois(mois: str, conso: dict | None, conso_avant: dict | None, charges: list[dict], pic: dict | None,
                    kva: float, tarif_hphc: bool) -> str:
    """Le texte du rapport : « mois » = AAAA-MM du mois écoulé."""
    noms = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    an, m = mois.split("-")
    f = lambda x, n=1: f"{x:.{n}f}".replace(".", ",")  # noqa: E731
    lignes = [f"📅 {noms[int(m) - 1].capitalize()} {an}"]
    if conso:
        ligne = f"⚡ {f(conso['kwh'], 0)} kWh · {f(conso['euros'], 2)} €"
        if conso_avant and conso_avant.get("kwh"):
            ecart = (conso["kwh"] - conso_avant["kwh"]) / conso_avant["kwh"] * 100
            ligne += f" ({'+' if ecart >= 0 else ''}{f(ecart, 0)} % par rapport au mois d'avant)"
        lignes.append(ligne)
        if tarif_hphc and conso.get("kwh_hc") is not None and conso["kwh"]:
            lignes.append(f"🌙 {f(conso['kwh_hc'] / conso['kwh'] * 100, 0)} % en heures creuses")
        if conso.get("production_kwh"):
            lignes.append(f"☀️ {f(conso['production_kwh'], 0)} kWh produits par les panneaux")
    if charges:
        kwh = sum(c["kwh"] for c in charges)
        euros = sum(c["euros"] for c in charges)
        eco = sum(c.get("tout_hp", c["euros"]) - c["euros"] for c in charges)
        gain = sum(c["batterie_fin"] - c["batterie_debut"] for c in charges if c.get("batterie_debut") is not None and c.get("batterie_fin") is not None)
        ligne = f"🚗 {len(charges)} recharge{'s' if len(charges) > 1 else ''} · {f(kwh, 0)} kWh · {f(euros, 2)} €"
        if gain:
            ligne += f" · +{f(gain, 0)} % de batterie"
        lignes.append(ligne)
        if eco >= 0.5:
            lignes.append(f"💰 {f(eco, 2)} € économisés grâce aux heures creuses")
    if pic:
        jour = datetime.fromisoformat(pic["jour"]).strftime("%d/%m")
        lignes.append(f"📈 Pic de puissance : {f(pic['w'] / 1000)} kW le {jour}"
                      + (f" ({f(pic['w'] / 10 / kva, 0)} % de tes {kva:g} kVA)" if kva else ""))
    return "\n".join(lignes)
