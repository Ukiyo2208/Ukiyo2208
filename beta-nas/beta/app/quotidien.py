"""La vie de tous les jours avec Bêta :

- mémoire perso : « retiens que le passeport est dans le tiroir du bureau », « où est le passeport ? », « oublie… » ;
  gardée sur le NAS (data/memoire.json), visible et effaçable dans Bêta IA ;
- mode cinéma : lumières tamisées, volets fermés (jamais garage, portail ni portes), Plex sur la télé ;
- souvenirs Immich « il y a N ans » en fond d'écran de la tablette murale ;
- trajets habituels : le matin, prévenir s'il faut partir plus tôt (trafic TomTom si une clé est donnée) ;
- carnet de la voiture : kilomètres par mois, coût et kWh aux 100 km d'après les recharges, prochaine révision ;
- nouvel appareil sur le Wi-Fi : une alerte, jamais de blocage ;
- accès invité : un lien qui expire, limité à quelques lumières et à la sonnette ;
- plantes et arrosage : terre trop sèche, pluie prévue ; Bêta propose, tu valides d'un bouton ;
- liste de courses quand quelqu'un arrive au supermarché.

Ici, seulement la logique (testable sans Home Assistant) ; main.py s'occupe des appels.
"""

from __future__ import annotations

import json
import re
import secrets
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx


def simple(texte: str) -> str:
    t = unicodedata.normalize("NFKD", str(texte or "").lower()).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t.replace("’", "'")).strip(" .!?")


def _lire(fichier: Path | None, defaut):
    try:
        return json.loads(fichier.read_text(encoding="utf-8")) if fichier and fichier.exists() else defaut
    except (OSError, ValueError):
        return defaut


def _ecrire(fichier: Path | None, donnees) -> None:
    if not fichier:
        return
    fichier.parent.mkdir(parents=True, exist_ok=True)
    tmp = fichier.with_suffix(".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(fichier)


# ================================================================ 1. mémoire perso
VIDES = {"le", "la", "les", "l", "un", "une", "des", "de", "du", "d", "mon", "ma", "mes", "ton", "ta", "tes", "notre", "nos", "son", "sa", "ses",
         "est", "sont", "j", "ai", "a", "au", "aux", "en", "dans", "sur", "que", "qu", "quoi", "ou", "range", "rangee", "ranges", "rangees", "mis",
         "mise", "pose", "posee", "trouve", "il", "elle", "y", "ce", "cet", "cette", "et", "pour", "se", "trouvent", "trouve-t-il", "t", "tu",
         "sais", "me", "rappelles", "rappelle", "souviens", "toi", "qui", "c", "s"}
RE_RETENIR = re.compile(r"^(?:retiens|souviens[- ]toi|rappelle[- ]toi|note|memorise|n'oublie pas)\s+(?:bien\s+)?(?:que|qu'|de ce que|ceci\s*:?)\s*(.+)$")
RE_CHERCHER = re.compile(r"^(?:ou (?:est|sont|se trouvent?|j'ai (?:range|mis|pose)|ai-je (?:range|mis|pose)|on a (?:range|mis))|"
                         r"qu'est-ce que tu sais (?:sur|de|du|des)|tu te souviens (?:de|du|des|d')|rappelle-moi ou)\s+(.+)$")
RE_OUBLIER = re.compile(r"^(?:oublie|efface|supprime)\s+(?:ce que je t'ai dit sur|ce que tu sais sur|le souvenir|la note)?\s*(?:sur |de |du |des |d'|le |la |les |l')?(.+)$")


def _mots(texte: str) -> set[str]:
    out = set()
    for m in re.findall(r"[a-z0-9]+", simple(texte)):
        if m in VIDES or len(m) < 2:
            continue
        out.add(m[:-1] if len(m) > 4 and m.endswith("s") else m)
    return out


def _sujet(texte: str) -> frozenset:
    """Les mots avant le verbe : « Le passeport est dans… » → {passeport}. Vide si la phrase n'a pas cette forme."""
    morceaux = re.split(r"\b(?:est|sont|se trouvent?|c'est|range\w*|mis|pose\w*)\b", simple(texte), maxsplit=1)
    return frozenset(_mots(morceaux[0])) if len(morceaux) == 2 else frozenset()


@dataclass
class Memoire:
    fichier: Path | None = None
    notes: list = field(default_factory=list)  # [{"id", "texte", "par", "quand"}]

    @classmethod
    def charger(cls, fichier: Path | None) -> "Memoire":
        return cls(fichier, list(_lire(fichier, {}).get("notes", [])))

    def enregistrer(self) -> None:
        _ecrire(self.fichier, {"notes": self.notes})

    def retenir(self, texte: str, par: str = "") -> dict:
        texte = re.sub(r"\s+", " ", str(texte or "")).strip(" .")[:500]
        if not texte:
            raise ValueError("Dis-moi ce que je dois retenir.")
        texte = texte[:1].upper() + texte[1:]
        # « le passeport est dans le bureau » remplace « le passeport est dans la valise » (même sujet)
        sujet = _sujet(texte)
        if sujet:
            self.notes = [n for n in self.notes if _sujet(n["texte"]) != sujet]
        note = {"id": secrets.token_hex(4), "texte": texte, "par": par, "quand": time.time()}
        self.notes.insert(0, note)
        del self.notes[500:]
        self.enregistrer()
        return note

    def chercher(self, question: str) -> list[dict]:
        voulus = _mots(question)
        if not voulus:
            return []
        notes = []
        for n in self.notes:
            commun = voulus & _mots(n["texte"])
            if commun:
                notes.append((len(commun) / len(voulus), n["quand"], n))
        notes.sort(key=lambda x: (-x[0], -x[1]))
        meilleur = notes[0][0] if notes else 0
        return [n for score, _, n in notes if score >= max(0.5, meilleur - 0.01)][:3]

    def oublier(self, quoi: str) -> list[dict]:
        if quoi in {n["id"] for n in self.notes}:
            partis = [n for n in self.notes if n["id"] == quoi]
        else:
            partis = self.chercher(quoi)
        ids = {n["id"] for n in partis}
        self.notes = [n for n in self.notes if n["id"] not in ids]
        self.enregistrer()
        return partis


def comprendre_memoire(texte: str) -> tuple[str, str] | None:
    """(« retenir » | « chercher » | « oublier », le reste de la phrase) ou None."""
    t = simple(texte)
    for action, motif in (("retenir", RE_RETENIR), ("oublier", RE_OUBLIER), ("chercher", RE_CHERCHER)):
        m = motif.search(t)
        if m and m.group(1).strip():
            if action == "retenir":  # on garde les accents et majuscules de la phrase d'origine
                brut = re.sub(r"^\s*\S+(?:[- ]toi)?\s+(?:bien\s+)?(?:que|qu['’]|de ce que|ceci\s*:?)\s*", "", texte.strip(), flags=re.I)
                return action, brut.strip(" .!?") or m.group(1)
            return action, m.group(1)
    return None


def reponse_memoire(notes: list[dict]) -> str:
    if not notes:
        return ""
    if len(notes) == 1:
        return notes[0]["texte"].rstrip(".") + "."
    return "Je me souviens de ça : " + " ; ".join(n["texte"].rstrip(".") for n in notes) + "."


# ================================================================ réglages de la vie quotidienne
@dataclass
class Reglages:
    # mode cinéma
    cinema_lumieres: list = field(default_factory=list)
    cinema_luminosite: int = 15  # % ; 0 = éteintes
    cinema_volets: list = field(default_factory=list)
    cinema_media: str = ""  # media_player de la télé
    cinema_appli: str = "Plex"  # appli à lancer sur la télé (source)
    # souvenirs Immich en fond d'écran
    souvenirs: bool = True
    # trajets habituels
    trajets: list = field(default_factory=list)  # [{"nom", "lat", "lon", "heure", "jours": [0..6], "habituel": min}]
    trafic_seuil: int = 10  # minutes de retard à partir desquelles on prévient
    # carnet de la voiture
    revision_km: int = 0  # 0 = pas suivi ; sinon tous les N km
    revision_derniere_km: int = 0
    # Wi-Fi, plantes, courses
    wifi_alerte: bool = True
    plantes_seuil: int = 20  # % d'humidité de la terre
    arrosage: str = ""  # vanne ou interrupteur d'arrosage
    arrosage_minutes: int = 10
    courses_magasin: bool = True


INTERDITS = re.compile(r"garage|portail|portillon|\bporte\b|serrure|lock|alarme|borne|charger|wallbox", re.I)


@dataclass
class Quotidien:
    fichier: Path | None = None
    reglages: Reglages = field(default_factory=Reglages)
    km: dict = field(default_factory=dict)  # "AAAA-MM-JJ" -> km au compteur (une valeur par jour)
    traceurs: list = field(default_factory=list)  # device_tracker déjà vus
    revision_signalee: int = 0
    invites: list = field(default_factory=list)
    signales: dict = field(default_factory=dict)  # clé -> jour (une alerte par jour)
    arrosage_a_retablir: str = ""  # interrupteur coupé pour la journée (à rallumer le lendemain)
    _magasins: dict = field(default_factory=dict)  # personne -> zone où la liste a été envoyée

    @classmethod
    def charger(cls, fichier: Path | None) -> "Quotidien":
        d = _lire(fichier, {})
        connus = Reglages.__dataclass_fields__
        q = cls(fichier, Reglages(**{**asdict(Reglages()), **{k: v for k, v in (d.get("reglages") or {}).items() if k in connus}}))
        for k in ("km", "traceurs", "revision_signalee", "invites", "signales", "arrosage_a_retablir"):
            if k in d:
                setattr(q, k, d[k])
        return q

    def enregistrer(self) -> None:
        _ecrire(self.fichier, {"reglages": asdict(self.reglages), "km": self.km, "traceurs": self.traceurs,
                               "revision_signalee": self.revision_signalee, "invites": self.invites,
                               "signales": self.signales, "arrosage_a_retablir": self.arrosage_a_retablir})

    def regler(self, champs: dict) -> Reglages:
        r = asdict(self.reglages)
        for k, v in champs.items():
            if v is None or k not in r:
                continue
            if k in ("cinema_lumieres", "cinema_volets"):
                dom = "light." if k == "cinema_lumieres" else "cover."
                v = [e for e in list(v)[:30] if isinstance(e, str) and e.startswith(dom) and (dom == "light." or not INTERDITS.search(e))]
            elif k == "cinema_media":
                v = str(v) if re.fullmatch(r"(media_player\.[a-z0-9_]+)?", str(v)) else ""
            elif k == "arrosage":
                v = str(v) if re.fullmatch(r"((switch|valve|input_boolean)\.[a-z0-9_]+)?", str(v)) else ""
            elif k == "trajets":
                v = [_trajet(t) for t in list(v)[:5]]
            elif k in ("cinema_luminosite", "trafic_seuil", "revision_km", "revision_derniere_km", "plantes_seuil", "arrosage_minutes"):
                v = int(float(v))
                bornes = {"cinema_luminosite": (0, 100), "trafic_seuil": (3, 60), "revision_km": (0, 100000),
                          "revision_derniere_km": (0, 2000000), "plantes_seuil": (5, 60), "arrosage_minutes": (1, 60)}[k]
                if not bornes[0] <= v <= bornes[1]:
                    raise ValueError(f"Valeur entre {bornes[0]} et {bornes[1]}.")
            elif isinstance(r[k], bool):
                v = bool(v)
            else:
                v = str(v)[:40]
            r[k] = v
        self.reglages = Reglages(**r)
        self.enregistrer()
        return self.reglages

    def une_fois_par_jour(self, cle: str, jour: str) -> bool:
        """True la première fois de la journée (et le note)."""
        if self.signales.get(cle) == jour:
            return False
        self.signales[cle] = jour
        if len(self.signales) > 300:
            self.signales = dict(list(self.signales.items())[-200:])
        self.enregistrer()
        return True


def _trajet(t: dict) -> dict:
    nom = str(t.get("nom") or "Travail").strip()[:30]
    lat, lon = float(t["lat"]), float(t["lon"])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Position du trajet invalide.")
    heure = str(t.get("heure") or "08:00")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", heure):
        raise ValueError("Heure de départ invalide (HH:MM).")
    jours = sorted({int(j) for j in (t.get("jours") or [0, 1, 2, 3, 4]) if 0 <= int(j) <= 6})
    return {"nom": nom, "lat": lat, "lon": lon, "heure": heure, "jours": jours, "adresse": str(t.get("adresse") or "")[:120],
            "habituel": int(t["habituel"]) if t.get("habituel") else None}


# ================================================================ 9. mode cinéma
def appels_cinema(r: Reglages, appareils: list[dict], allumer: bool = True) -> list[tuple[str, str, dict]]:
    """Les services à appeler pour lancer (ou arrêter) le mode cinéma. Jamais garage, portail, portes."""
    index = {a["id"]: a for a in appareils}
    appels = []
    lumieres = [e for e in r.cinema_lumieres if e in index and e.startswith("light.")]
    volets = [e for e in r.cinema_volets if e in index and not INTERDITS.search(f"{e} {index[e].get('nom', '')}")
              and (index[e].get("attr") or {}).get("device_class") not in ("garage", "gate", "door")]
    if allumer:
        if lumieres:
            if r.cinema_luminosite > 0:
                appels.append(("light", "turn_on", {"entity_id": lumieres, "brightness_pct": r.cinema_luminosite, "transition": 3}))
            else:
                appels.append(("light", "turn_off", {"entity_id": lumieres, "transition": 3}))
        if volets:
            appels.append(("cover", "close_cover", {"entity_id": volets}))
        if r.cinema_media in index:
            appels.append(("media_player", "turn_on", {"entity_id": r.cinema_media}))
            sources = (index[r.cinema_media].get("attr") or {}).get("source_list") or []
            source = next((s for s in sources if simple(r.cinema_appli) and simple(r.cinema_appli) in simple(s)), None)
            if source:
                appels.append(("media_player", "select_source", {"entity_id": r.cinema_media, "source": source}))
    else:
        if lumieres:
            appels.append(("light", "turn_on", {"entity_id": lumieres, "brightness_pct": 70, "transition": 3}))
    return appels


# ================================================================ 10. souvenirs Immich
async def souvenirs_immich(url: str, cle: str, jour: date | None = None) -> list[dict]:
    """Les photos « il y a N ans aujourd'hui » : [{"id", "annees"}]. Liste vide si Immich ne répond pas."""
    if not (url and cle):
        return []
    jour = jour or date.today()
    entetes = {"x-api-key": cle, "Accept": "application/json"}
    out: list[dict] = []
    async with httpx.AsyncClient(timeout=10, base_url=url.rstrip("/")) as client:
        try:  # Immich récent : /api/memories
            r = await client.get("/api/memories", params={"for": f"{jour.isoformat()}T12:00:00Z"}, headers=entetes)
            r.raise_for_status()
            for m in r.json():
                annee = (m.get("data") or {}).get("year")
                for a in m.get("assets") or []:
                    if a.get("type", "IMAGE") == "IMAGE":
                        out.append({"id": a["id"], "annees": jour.year - int(annee) if annee else None})
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            try:  # anciennes versions : memory-lane
                r = await client.get("/api/assets/memory-lane", params={"day": jour.day, "month": jour.month}, headers=entetes)
                r.raise_for_status()
                for m in r.json():
                    n = m.get("yearsAgo")
                    for a in m.get("assets") or []:
                        if a.get("type", "IMAGE") == "IMAGE":
                            out.append({"id": a["id"], "annees": n})
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                return []
    return [x for x in out if re.fullmatch(r"[0-9a-f-]{36}", str(x["id"]))][:40]


def legende_souvenir(annees: int | None) -> str:
    if not annees:
        return "Un souvenir de ce jour"
    return "Il y a un an, jour pour jour" if annees == 1 else f"Il y a {annees} ans, jour pour jour"


# ================================================================ 11. trajets habituels
async def duree_tomtom(cle: str, depart: tuple[float, float], arrivee: tuple[float, float]) -> dict | None:
    """Durée avec et sans trafic (API Routing de TomTom, offre gratuite). None sans clé ou en cas d'erreur."""
    if not cle:
        return None
    url = f"https://api.tomtom.com/routing/1/calculateRoute/{depart[0]},{depart[1]}:{arrivee[0]},{arrivee[1]}/json"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(url, params={"key": cle, "traffic": "true", "travelMode": "car", "computeTravelTimeFor": "all"})
            r.raise_for_status()
            s = r.json()["routes"][0]["summary"]
        return {"minutes": round(s["travelTimeInSeconds"] / 60), "sans_trafic": round(s.get("noTrafficTravelTimeInSeconds", s["travelTimeInSeconds"]) / 60),
                "retard": round(s.get("trafficDelayInSeconds", 0) / 60), "km": round(s.get("lengthInMeters", 0) / 1000, 1)}
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        return None


def trajets_a_verifier(r: Reglages, maintenant: datetime) -> list[dict]:
    """Les trajets dont le départ habituel est dans 30 à 60 minutes (pour prévenir à temps)."""
    out = []
    for t in r.trajets:
        if maintenant.weekday() not in t.get("jours", []):
            continue
        h, m = map(int, t["heure"].split(":"))
        depart = maintenant.replace(hour=h, minute=m, second=0, microsecond=0)
        if timedelta(minutes=30) <= depart - maintenant <= timedelta(minutes=60):
            out.append(t)
    return out


def message_trajet(t: dict, duree: dict, seuil: int) -> str | None:
    """« Pars 12 min plus tôt » si le trafic ajoute au moins `seuil` minutes au temps habituel."""
    habituel = t.get("habituel") or duree.get("sans_trafic") or duree["minutes"]
    retard = duree["minutes"] - habituel
    if retard < seuil:
        return None
    h, m = map(int, t["heure"].split(":"))
    plus_tot = (datetime(2000, 1, 1, h, m) - timedelta(minutes=retard)).strftime("%Hh%M")
    return (f"Ce matin, {duree['minutes']} min jusqu'à « {t['nom']} » au lieu de {habituel} (+{retard} min de bouchons). "
            f"Pour arriver à l'heure, pars vers {plus_tot}.")


def phrase_trajet(t: dict, duree: dict) -> str:
    habituel = t.get("habituel") or duree.get("sans_trafic") or duree["minutes"]
    retard = duree["minutes"] - habituel
    return (f"Pour aller à « {t['nom']} », {duree['minutes']} minutes" + (f", {retard} de plus que d'habitude" if retard >= 3 else "") + ".")


# ================================================================ 12. carnet de la voiture
def noter_km(q: Quotidien, km: float | None, jour: str) -> bool:
    if km is None or km <= 0:
        return False
    precedent = max(q.km.values()) if q.km else 0
    if km < precedent - 5 or q.km.get(jour) == round(km):  # compteur qui recule : lecture fausse
        return False
    q.km[jour] = round(km)
    if len(q.km) > 800:
        q.km = dict(sorted(q.km.items())[-730:])
    q.enregistrer()
    return True


def km_du_mois(km: dict, mois: str) -> int | None:
    """Kilomètres parcourus pendant un mois (« AAAA-MM »), d'après le compteur relevé chaque jour."""
    jours = sorted(km.items())
    avant = [v for j, v in jours if j < mois + "-01"]
    pendant = [v for j, v in jours if j.startswith(mois)]
    if not pendant:
        return None
    depart = avant[-1] if avant else pendant[0]
    return max(0, pendant[-1] - depart)


def _mois_de(quand) -> str:
    if isinstance(quand, (int, float)):
        return datetime.fromtimestamp(quand).strftime("%Y-%m")
    return str(quand or "")[:7]


def carnet(q: Quotidien, charges: list[dict], aujourdhui: date | None = None) -> dict:
    """Le carnet : compteur, km et coût des 6 derniers mois, coût et kWh aux 100 km, prochaine révision."""
    aujourdhui = aujourdhui or date.today()
    mois = []
    d = aujourdhui.replace(day=1)
    for _ in range(6):
        cle = d.strftime("%Y-%m")
        recharges = [c for c in charges if _mois_de(c.get("fin") or c.get("debut")) == cle]
        kwh = sum(float(c.get("kwh") or 0) for c in recharges)
        euros = sum(float(c.get("euros") or 0) for c in recharges)
        km = km_du_mois(q.km, cle)
        mois.append({"mois": cle, "km": km, "kwh": round(kwh, 1), "euros": round(euros, 2), "recharges": len(recharges),
                     "euros_100km": round(euros / km * 100, 2) if km and km > 20 and euros else None,
                     "kwh_100km": round(kwh / km * 100, 1) if km and km > 20 and kwh else None})
        d = (d - timedelta(days=1)).replace(day=1)
    compteur = max(q.km.values()) if q.km else None
    revision = None
    r = q.reglages
    if r.revision_km and compteur is not None:
        prochaine = (r.revision_derniere_km or 0) + r.revision_km
        revision = {"a_km": prochaine, "reste": prochaine - compteur}
    return {"compteur": compteur, "mois": mois, "revision": revision}


def alerte_revision(q: Quotidien, compteur: float | None) -> str | None:
    r = q.reglages
    if not r.revision_km or compteur is None:
        return None
    prochaine = (r.revision_derniere_km or 0) + r.revision_km
    reste = prochaine - compteur
    if reste <= 1000 and q.revision_signalee != prochaine:
        q.revision_signalee = prochaine
        q.enregistrer()
        return (f"Révision de la voiture dans {max(0, round(reste))} km (à {prochaine} km)." if reste > 0
                else f"La révision de la voiture est dépassée de {round(-reste)} km (prévue à {prochaine} km).")
    return None


# ================================================================ 16. nouvel appareil sur le Wi-Fi
def nouveaux_traceurs(q: Quotidien, appareils: list[dict]) -> list[dict]:
    """Les device_tracker jamais vus (routeur, box, UniFi…). Au premier passage : on apprend sans prévenir."""
    vus = [a for a in appareils if a["id"].startswith("device_tracker.")]
    connus = set(q.traceurs)
    if not vus:
        return []
    nouveaux = [a for a in vus if a["id"] not in connus]
    premier = not q.traceurs
    if nouveaux:
        q.traceurs = sorted(connus | {a["id"] for a in nouveaux})
        q.enregistrer()
    if premier:
        return []
    # un téléphone (appli Home Assistant, GPS) n'est pas « sur le Wi-Fi »
    return [a for a in nouveaux if (a.get("attr") or {}).get("source_type") in (None, "router", "bluetooth", "bluetooth_le")]


# ================================================================ 17. accès invité


def creer_invite(q: Quotidien, nom: str, heures: float, lumieres: list[str], camera: str, maintenant: float | None = None) -> dict:
    maintenant = maintenant or time.time()
    heures = float(heures)
    if not 1 <= heures <= 24 * 14:
        raise ValueError("Durée entre 1 heure et 14 jours.")
    # une lumière ou une image de caméra n'ouvre rien : seuls ces deux domaines sont possibles
    lumieres = [e for e in lumieres[:20] if re.fullmatch(r"light\.[a-z0-9_]+", e)]
    camera = camera if re.fullmatch(r"camera\.[a-z0-9_]+", camera or "") else ""
    if not lumieres and not camera:
        raise ValueError("Choisis au moins une lumière ou la caméra de la sonnette.")
    inv = {"jeton": secrets.token_urlsafe(18), "nom": str(nom or "Invité").strip()[:40] or "Invité", "fin": maintenant + heures * 3600,
           "lumieres": lumieres, "camera": camera, "cree": maintenant, "vu": None}
    q.invites = [i for i in q.invites if i["fin"] > maintenant][-30:] + [inv]
    q.enregistrer()
    return inv


def invite_valide(q: Quotidien, jeton: str, maintenant: float | None = None) -> dict | None:
    maintenant = maintenant or time.time()
    return next((i for i in q.invites if secrets.compare_digest(i["jeton"], str(jeton or "")) and i["fin"] > maintenant), None)


def revoquer_invite(q: Quotidien, jeton: str) -> bool:
    avant = len(q.invites)
    q.invites = [i for i in q.invites if i["jeton"] != jeton]
    q.enregistrer()
    return len(q.invites) != avant


# ================================================================ 20. plantes et arrosage
def plantes_seches(appareils: list[dict], seuil: int) -> list[dict]:
    """Capteurs d'humidité de la terre (device_class moisture, Mi Flora…) sous le seuil."""
    out = []
    for a in appareils:
        if not a["id"].startswith("sensor."):
            continue
        attr = a.get("attr") or {}
        if attr.get("device_class") != "moisture" and not re.search(r"moisture|humidite.*(sol|terre)|plante|plant", f"{a['id']} {a.get('nom', '')}", re.I):
            continue
        if attr.get("unit_of_measurement") not in (None, "%"):
            continue
        try:
            v = float(a.get("etat"))
        except (TypeError, ValueError):
            continue
        if 0 <= v < seuil:
            out.append({"id": a["id"], "nom": a.get("nom", a["id"]), "valeur": v})
    return out


def conseil_arrosage(pluie_pct: float | None, seches: list[dict], arrosage: str) -> tuple[str, list[dict]] | None:
    """(message, boutons) : pluie prévue → ne pas arroser aujourd'hui ; terre sèche sans pluie → arroser. Bêta ne fait rien seul."""
    if pluie_pct is not None and pluie_pct >= 60 and arrosage:
        return (f"🌧️ {round(pluie_pct)} % de risque de pluie aujourd'hui : je te propose de sauter l'arrosage.",
                [{"id": "arrosage:sauter", "titre": "⏸ Pas d'arrosage aujourd'hui"}])
    if seches and (pluie_pct is None or pluie_pct < 40):
        noms = ", ".join(f"{p['nom']} ({p['valeur']:.0f} %)" for p in seches[:4])
        texte = f"🌱 Terre sèche : {noms}." + (" Pas de pluie prévue." if pluie_pct is not None else "")
        return texte, ([{"id": "arrosage:arroser", "titre": "🚿 Arroser"}] if arrosage else [])
    return None


# ================================================================ 18. courses au supermarché
MAGASINS = re.compile(r"supermarch|hypermarch|magasin|courses|carrefour|leclerc|auchan|intermarch|lidl|super ?u\b|hyper ?u\b|monoprix|"
                      r"franprix|casino|aldi|netto|match|cora|grand frais|biocoop|picard", re.I)


def arrivees_magasin(q: Quotidien, personnes: list[dict]) -> list[dict]:
    """Les personnes qui viennent d'entrer dans une zone « supermarché » de Home Assistant (une fois par visite)."""
    out = []
    for p in personnes:
        zone = str(p.get("etat") or "")
        dans = bool(MAGASINS.search(zone)) and zone not in ("home", "not_home")
        if dans and q._magasins.get(p["id"]) != zone:
            out.append({**p, "zone": zone})
        if dans:
            q._magasins[p["id"]] = zone
        else:
            q._magasins.pop(p["id"], None)
    return out


def message_courses(personne: str, zone: str, articles: list[dict]) -> str | None:
    if not articles:
        return None
    par_rayon: dict[str, list[str]] = {}
    for a in articles:
        par_rayon.setdefault(a.get("aisle") or "Divers", []).append(a["text"])
    lignes = [f"{rayon} : {', '.join(x)}" for rayon, x in par_rayon.items()]
    return f"{personne} est à {zone}. Sur la liste ({len(articles)}) :\n" + "\n".join(lignes[:12])
