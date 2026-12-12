"""La maison qui veille et qui parle :

- coupure de courant : l'onduleur (intégration NUT de Home Assistant) passe sur batterie, batterie faible, retour du courant ;
- vigilance Météo-France orange ou rouge (jaune en option) ; pour vent, orages ou canicule, un bouton propose de fermer
  les volets choisis (jamais garage, portail ni portes) ;
- annonces dans les pièces : « dis aux enfants de venir manger », « annonce dans le salon : … » (tts.speak de Home Assistant) ;
- mots laissés : « laisse un mot à Léa : … », dit sur les enceintes quand Léa rentre ;
- temps d'écran (désactivé par défaut) : rappel avant l'heure, puis un bouton « Couper » (rien n'est coupé sans clic) ;
- connexions refusées : trop de jetons faux depuis une adresse → pause de 15 min et alerte ;
- mises à jour : chaque semaine, les nouvelles versions des images figées dans docker-compose.yml et les mises à jour
  signalées par Home Assistant ; la mise à jour reste à faire à la main (docker compose pull).

Ici, seulement la logique (testable sans Home Assistant) ; main.py s'occupe des appels.
"""

from __future__ import annotations

import ipaddress
import os
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from .quotidien import INTERDITS, _ecrire, _lire, simple


@dataclass
class ReglagesFoyer:
    onduleur: bool = True
    vigilance: bool = True
    vigilance_jaune: bool = False
    vigilance_volets: list = field(default_factory=list)  # volets à proposer de fermer (vent, orages, canicule)
    annonce_tts: str = ""  # entité tts.* ; vide = la première trouvée
    annonce_pieces: dict = field(default_factory=dict)  # « salon » -> [media_player…]
    annonce_personnes: dict = field(default_factory=dict)  # « Léa » -> [media_player…] (sa chambre)
    annonce_enfants: list = field(default_factory=list)  # prénoms des enfants (« dis aux enfants… »)
    annonce_volume: int = 0  # % ; 0 = volume inchangé
    mots: bool = True
    ecran: bool = False  # temps d'écran : désactivé tant qu'on ne l'allume pas
    ecran_entite: str = ""  # console ou télé : switch.* / media_player.* / input_boolean.*
    ecran_heure: str = "20:00"
    ecran_jours: list = field(default_factory=lambda: [0, 1, 2, 3, 6])  # soirs d'école (dimanche → jeudi)
    ecran_avance: int = 10  # minutes
    ecran_piece: str = ""  # pièce où dire « plus que 10 minutes »
    mises_a_jour: bool = True


ENTITE_ECRAN = re.compile(r"((switch|media_player|input_boolean)\.[a-z0-9_]+)?")
_LISTES_MEDIA = ("annonce_pieces", "annonce_personnes")


def _medias(v) -> list[str]:
    return [e for e in list(v or [])[:12] if isinstance(e, str) and re.fullmatch(r"media_player\.[a-z0-9_]+", e)]


@dataclass
class Foyer:
    fichier: Path | None = None
    reglages: ReglagesFoyer = field(default_factory=ReglagesFoyer)
    mots: list = field(default_factory=list)  # [{id, pour, de, texte, ts}]
    onduleurs: dict = field(default_factory=dict)  # préfixe -> dernier état connu
    vigilances: dict = field(default_factory=dict)  # entité -> "jour:niveau" déjà signalé
    signales: dict = field(default_factory=dict)  # clé -> jour
    versions: dict = field(default_factory=dict)  # image -> dernière version signalée
    _presences: dict = field(default_factory=dict)  # person.x -> état (en mémoire)

    @classmethod
    def charger(cls, fichier: Path | None) -> Foyer:
        d = _lire(fichier, {})
        connus = ReglagesFoyer.__dataclass_fields__
        f = cls(fichier, ReglagesFoyer(**{**asdict(ReglagesFoyer()), **{k: v for k, v in (d.get("reglages") or {}).items() if k in connus}}))
        for k in ("mots", "onduleurs", "vigilances", "signales", "versions"):
            if k in d:
                setattr(f, k, d[k])
        return f

    def enregistrer(self) -> None:
        _ecrire(self.fichier, {"reglages": asdict(self.reglages), "mots": self.mots, "onduleurs": self.onduleurs,
                               "vigilances": self.vigilances, "signales": self.signales, "versions": self.versions})

    def regler(self, champs: dict) -> ReglagesFoyer:
        r = asdict(self.reglages)
        for k, v in champs.items():
            if v is None or k not in r:
                continue
            if k == "vigilance_volets":
                v = [e for e in list(v)[:30] if isinstance(e, str) and e.startswith("cover.") and not INTERDITS.search(e)]
            elif k in _LISTES_MEDIA:
                v = {str(n).strip()[:30]: _medias(m) for n, m in list(dict(v).items())[:20] if str(n).strip()}
            elif k == "annonce_enfants":
                v = [str(n).strip()[:30] for n in list(v)[:10] if str(n).strip()]
            elif k == "annonce_tts":
                v = str(v) if re.fullmatch(r"(tts\.[a-z0-9_]+)?", str(v)) else ""
            elif k == "ecran_entite":
                v = str(v) if ENTITE_ECRAN.fullmatch(str(v)) and not INTERDITS.search(str(v)) else ""
            elif k == "ecran_heure":
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(v)):
                    raise ValueError("Heure au format HH:MM.")
                v = str(v)
            elif k == "ecran_jours":
                v = sorted({int(j) for j in v if 0 <= int(j) <= 6})
            elif k in ("annonce_volume", "ecran_avance"):
                v = int(float(v))
                bas, haut = {"annonce_volume": (0, 100), "ecran_avance": (0, 60)}[k]
                if not bas <= v <= haut:
                    raise ValueError(f"Valeur entre {bas} et {haut}.")
            elif isinstance(r[k], bool):
                v = bool(v)
            else:
                v = str(v)[:40]
            r[k] = v
        self.reglages = ReglagesFoyer(**r)
        self.enregistrer()
        return self.reglages

    def une_fois(self, cle: str, jour: str) -> bool:
        if self.signales.get(cle) == jour:
            return False
        self.signales[cle] = jour
        if len(self.signales) > 200:
            self.signales = dict(list(self.signales.items())[-150:])
        self.enregistrer()
        return True


# ------------------------------------------------------------------ onduleur (intégration NUT de Home Assistant)
_ETATS_ONDULEUR = {"OL": "secteur", "OB": "batterie", "LB": "faible"}


def onduleurs(appareils: list[dict]) -> list[dict]:
    """Les onduleurs vus par Home Assistant : sensor.<nom>_status_data (« OL », « OB DISCHRG », « OB LB »…) ou
    sensor.<nom>_status (« Online », « On Battery », « Low Battery »), avec la charge et l'autonomie."""
    par_id = {a["id"]: a for a in appareils}
    out = []
    for a in appareils:
        m = re.fullmatch(r"sensor\.(.+?)_status(_data)?", a["id"])
        if not m or (not m.group(2) and f"sensor.{m.group(1)}_status_data" in par_id):
            continue
        brut = str(a.get("etat") or "")
        if m.group(2):
            codes = brut.upper().split()
            if not any(c in _ETATS_ONDULEUR for c in codes):
                continue
            etat = "faible" if "LB" in codes else "batterie" if "OB" in codes else "secteur"
        else:
            b = brut.lower()
            if not re.search(r"online|on battery|low battery|on line", b):
                continue
            etat = "faible" if "low battery" in b else "batterie" if "on battery" in b else "secteur"
        p = m.group(1)
        charge = _nombre((par_id.get(f"sensor.{p}_battery_charge") or {}).get("etat"))
        autonomie = _nombre((par_id.get(f"sensor.{p}_battery_runtime") or {}).get("etat"))
        unite = ((par_id.get(f"sensor.{p}_battery_runtime") or {}).get("attr") or {}).get("unit_of_measurement", "s")
        minutes = None if autonomie is None else round(autonomie / 60) if unite in ("s", None) else round(autonomie) if unite == "min" else round(autonomie * 60)
        nom = re.sub(r"\s*(status( data)?|statut|état)$", "", a.get("nom") or p, flags=re.I).strip() or p
        out.append({"prefixe": p, "nom": nom, "etat": etat, "charge": charge, "autonomie": minutes})
    return out


def _nombre(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def alertes_onduleur(f: Foyer, liste: list[dict]) -> list[tuple[str, str, str]]:
    """Changements d'état depuis la dernière fois : [(clé, message, niveau)]. Le premier passage ne fait que noter."""
    out = []
    for o in liste:
        avant = f.onduleurs.get(o["prefixe"])
        f.onduleurs[o["prefixe"]] = o["etat"]
        if avant is None or avant == o["etat"]:
            continue
        reste = (f" Batterie {o['charge']:.0f} %" if o["charge"] is not None else "") + \
                (f", environ {o['autonomie']} min d'autonomie." if o["autonomie"] else "." if o["charge"] is not None else "")
        if o["etat"] == "batterie":
            out.append((f"onduleur:{o['prefixe']}", f"Coupure de courant : {o['nom']} tient le NAS sur batterie.{reste}", "attention"))
        elif o["etat"] == "faible":
            out.append((f"onduleur:{o['prefixe']}", f"Batterie de {o['nom']} presque vide : le NAS va s'éteindre s'il est réglé pour.{reste}", "alerte"))
        elif avant in ("batterie", "faible"):
            out.append((f"onduleur:{o['prefixe']}", f"Le courant est revenu ({o['nom']} est de nouveau sur secteur).", "info"))
    if out:
        f.enregistrer()
    return out


# ------------------------------------------------------------------ vigilance Météo-France
COULEURS = {"vert": 1, "jaune": 2, "orange": 3, "rouge": 4}
VOLETS_POUR = re.compile(r"vent|orage|canicule", re.I)


def vigilances(appareils: list[dict]) -> list[dict]:
    """sensor.<département>_weather_alert de l'intégration Météo-France : couleur globale et phénomènes."""
    out = []
    for a in appareils:
        if not re.fullmatch(r"sensor\.[a-z0-9_]*weather_alert[a-z0-9_]*", a["id"]):
            continue
        niveau = COULEURS.get(simple(a.get("etat")))
        if not niveau:
            continue
        phen = [(k, simple(v)) for k, v in ((a.get("attr") or {}).get("vigilance") or {}).items() if COULEURS.get(simple(v), 0) >= 2]
        out.append({"id": a["id"], "nom": a.get("nom", a["id"]), "niveau": niveau, "couleur": simple(a.get("etat")), "phenomenes": phen})
    return out


def alerte_vigilance(f: Foyer, v: dict, jour: str) -> tuple[str, bool] | None:
    """(message, proposer de fermer les volets) si la vigilance est à signaler et pas encore signalée à ce niveau aujourd'hui."""
    r = f.reglages
    seuil = 2 if r.vigilance_jaune else 3
    if v["niveau"] < seuil:
        f.vigilances.pop(v["id"], None)
        return None
    cle = f"{jour}:{v['niveau']}"
    if f.vigilances.get(v["id"]) == cle:
        return None
    f.vigilances[v["id"]] = cle
    f.enregistrer()
    emoji = {2: "🟡", 3: "🟠", 4: "🔴"}[v["niveau"]]
    quoi = ", ".join(f"{n.lower()} ({c})" for n, c in v["phenomenes"]) if v["phenomenes"] else ""
    texte = f"{emoji} Vigilance {v['couleur']}" + (f" : {quoi}" if quoi else "") + "."
    conseils = {"vent": "Rentre ce qui peut s'envoler (salon de jardin, poubelles).", "orage": "Débranche ce qui est fragile si l'orage approche.",
                "canicule": "Volets fermés le jour, aère la nuit, bois souvent.", "neige": "Prudence sur la route, prévois plus de temps.",
                "inondation": "Évite les routes inondées, surveille la cave.", "pluie": "Évite les routes inondées, surveille la cave.",
                "froid": "Protège les tuyaux extérieurs et les plantes."}
    for mot, conseil in conseils.items():
        if any(mot in simple(n) for n, _ in v["phenomenes"]):
            texte += " " + conseil
            break
    volets = bool(r.vigilance_volets) and any(VOLETS_POUR.search(simple(n)) for n, _ in v["phenomenes"])
    if volets:
        texte += " Je peux fermer les volets choisis."
    return texte, volets


def appels_volets(r: ReglagesFoyer, appareils: list[dict]) -> list[tuple[str, str, dict]]:
    """Fermer les volets choisis, revérifiés ici : jamais garage, portail ni portes."""
    connus = {a["id"]: a for a in appareils}
    ids = [e for e in r.vigilance_volets if e in connus and not INTERDITS.search(f"{e} {connus[e].get('nom', '')}")
           and (connus[e].get("attr") or {}).get("device_class") not in ("garage", "gate", "door")]
    return [("cover", "close_cover", {"entity_id": ids})] if ids else []


# ------------------------------------------------------------------ annonces dans les pièces
ANNONCE_RE = [
    # « annonce dans le salon : à table », « annonce partout que … »
    re.compile(r"^(?:fais |fait )?(?:une )?annonce(?:r)? (?:dans (?:le |la |l'|les )?(?P<piece>.+?)|partout|a tout le monde|dans toute la maison)\s*(?::|que |qu'|,)\s*(?P<msg>.+)$"),
    # « dis aux enfants de venir manger », « dis à Léo que le repas est prêt », « dis dans le salon que … »
    re.compile(r"^(?:dis|dites|previens|previens) (?:aux |a la |a l'|a |au |dans (?:le |la |l'|les )?)(?P<qui>.+?) (?P<lien>de |d'|que |qu')(?P<msg>.+)$"),
]
MOT_RE = re.compile(r"^(?:laisse|laisser|laisses|ecris|note) (?:un |le )?(?:mot|message|petit mot) (?:a|pour) (?P<qui>[\w\- ]+?)\s*(?::|que |qu'|,|pour lui dire|pour dire)\s*(?P<msg>.+)$")
LIRE_MOTS_RE = re.compile(r"(?:qu'est-ce qu'on m'a laisse|qu'est ce qu'on m'a laisse|on m'a laisse (?:un )?(?:mot|message)|"
                          r"(?:des|un|les|mes) (?:mots?|messages?) (?:pour|de) (?P<qui>[\w\- ]+)|(?:mes|des) mots? laisses?|lis (?:moi )?(?:les|mes) mots)")


def comprendre_annonce(texte: str, r: ReglagesFoyer, prenoms: list[str]) -> dict | None:
    """{"cibles": [media_player…], "message": …, "pour": libellé} ou {"erreur": …} ; None si ce n'est pas une annonce."""
    t = simple(texte)
    for i, rx in enumerate(ANNONCE_RE):
        m = rx.search(t)
        if not m:
            continue
        msg = _texte_original(texte, m.group("msg"))
        if i == 0:
            qui = m.group("piece") or "partout"
        else:
            qui = m.group("qui")
            if m.group("lien") in ("de ", "d'"):  # « dis aux enfants de venir manger » → « Venez manger ! »
                msg = _imperatif(msg, pluriel=qui.startswith("enfants") or qui in ("tout le monde", "toute la maison", "tous"))
        cibles, pour, genre = _cibles(qui, r, prenoms)
        if cibles is None:
            if i == 1 and not any(simple(n) == simple(qui.split()[0]) for n in prenoms) and simple(qui) not in ("enfants", "tout le monde"):
                return None  # « dis-moi de quoi tu es capable » : pas une annonce
            return {"erreur": f"Je ne sais pas où est « {qui} ». Choisis ses enceintes dans Bêta home › Options › Quotidien."}
        message = msg[:1].upper() + msg[1:]
        if genre == "personne" and i == 1:
            message = f"{pour}, {message[:1].lower() + message[1:]}"
        return {"cibles": cibles, "message": message.rstrip(".") + ("" if message.endswith(("!", "?")) else "."), "pour": pour,
                "ou": phrase_ou(pour, genre)}
    return None


def _texte_original(texte: str, morceau: str) -> str:
    """Retrouve dans la phrase d'origine (accents, majuscules) la fin qui correspond à « morceau »."""
    n = len(morceau)
    brut = texte.strip(" .!?")
    return brut[-n:] if simple(brut[-n:]) == morceau else morceau


_IMPERATIF = {"venir": ("Viens", "Venez"), "descendre": ("Descends", "Descendez"), "monter": ("Monte", "Montez"),
              "aller": ("Va", "Allez"), "faire": ("Fais", "Faites"), "mettre": ("Mets", "Mettez"), "prendre": ("Prends", "Prenez"),
              "eteindre": ("Éteins", "Éteignez"), "ranger": ("Range", "Rangez"), "se brosser": ("Brosse-toi", "Brossez-vous"),
              "se preparer": ("Prépare-toi", "Préparez-vous"), "se depecher": ("Dépêche-toi", "Dépêchez-vous"), "se coucher": ("Va te coucher", "Allez vous coucher"),
              "arreter": ("Arrête", "Arrêtez"), "sortir": ("Sors", "Sortez"), "finir": ("Finis", "Finissez")}


def _imperatif(msg: str, pluriel: bool) -> str:
    s = simple(msg)
    for inf, (tu, vous) in _IMPERATIF.items():
        if s.startswith(inf + " ") or s == inf:
            reste = msg[len(inf):].strip()
            return f"{vous if pluriel else tu} {reste}".strip() + " !"
    m = re.match(r"(\w+?)(er)\b(.*)", msg)
    if m:  # verbe du 1er groupe : « ranger sa chambre » → « Range sa chambre » / « Rangez sa chambre »
        return f"{m.group(1).capitalize()}{'ez' if pluriel else 'e'}{m.group(3)} !"
    return msg


def _cibles(qui: str, r: ReglagesFoyer, prenoms: list[str]) -> tuple[list[str] | None, str, str]:
    q = simple(qui)
    tout = sorted({m for liste in list(r.annonce_pieces.values()) + list(r.annonce_personnes.values()) for m in liste})
    if q in ("partout", "tout le monde", "toute la maison", "tous", "la maison"):
        return (tout or None), "tout le monde", "groupe"
    if q.startswith("enfants") or q in ("les enfants", "petits"):
        cibles = sorted({m for n in r.annonce_enfants for k, liste in r.annonce_personnes.items() if simple(k) == simple(n) for m in liste})
        return (cibles or tout or None), "les enfants", "groupe"
    for k, liste in r.annonce_personnes.items():
        if simple(k) == q.split(" ")[0] and liste:
            return liste, k, "personne"
    for k, liste in r.annonce_pieces.items():
        if simple(k) in q and liste:
            return liste, f"le {k}" if not simple(k).startswith(("chambre", "cuisine", "salle", "buanderie", "veranda", "terrasse", "cave")) else f"la {k}", "piece"
    if any(simple(n) == q.split(" ")[0] for n in prenoms) and tout:  # une personne sans enceinte à elle : partout
        nom = next(n for n in prenoms if simple(n) == q.split(" ")[0])
        return tout, nom, "personne"
    return None, "", ""


def phrase_ou(pour: str, genre: str) -> str:
    """« dans le salon », « à Léo », « aux enfants », « partout »."""
    if genre == "piece":
        return f"dans {pour}"
    if pour == "les enfants":
        return "aux enfants"
    if pour == "tout le monde" or not pour:
        return "partout"
    return f"à {pour}"


def appel_annonce(r: ReglagesFoyer, tts: str, cibles: list[str], message: str) -> list[tuple[str, str, dict]]:
    appels = []
    if r.annonce_volume:
        appels.append(("media_player", "volume_set", {"entity_id": cibles, "volume_level": round(r.annonce_volume / 100, 2)}))
    appels.append(("tts", "speak", {"entity_id": tts, "media_player_entity_id": cibles, "message": message, "cache": False}))
    return appels


# ------------------------------------------------------------------ mots laissés
def comprendre_mot(texte: str) -> tuple[str, str] | None:
    """« laisse un mot à Léa : n'oublie pas ta clé » → ("Léa", "n'oublie pas ta clé")."""
    m = MOT_RE.search(simple(texte))
    if not m:
        return None
    return m.group("qui").strip().title(), _texte_original(texte, m.group("msg"))


def laisser_mot(f: Foyer, pour: str, texte: str, de: str = "", maintenant: float | None = None) -> dict:
    texte = re.sub(r"\s+", " ", texte).strip()[:300]
    if not texte:
        raise ValueError("Quel est le mot ?")
    mot = {"id": secrets.token_hex(4), "pour": pour.strip()[:30], "de": de[:30], "texte": texte, "ts": maintenant or time.time()}
    f.mots = [m for m in f.mots if (maintenant or time.time()) - m["ts"] < 30 * 86400][-50:] + [mot]
    f.enregistrer()
    return mot


def mots_pour(f: Foyer, qui: str | None) -> list[dict]:
    return [m for m in f.mots if qui is None or simple(m["pour"]) == simple(qui).split(" ")[0]]


def lire_mots(f: Foyer, qui: str | None) -> tuple[str, list[dict]]:
    """Phrase qui lit les mots (et les retire)."""
    mots = mots_pour(f, qui)
    if not mots:
        return ("Pas de mot pour " + qui + "." if qui else "Personne n'a laissé de mot."), []
    phrases = []
    for m in mots:
        de = f" de {m['de']}" if m.get("de") else ""
        phrases.append((f"Pour {m['pour']}{de} : " if not qui else (f"Mot{de} : " if len(mots) > 1 or de else "")) + m["texte"].rstrip(".") + ".")
    f.mots = [m for m in f.mots if m not in mots]
    f.enregistrer()
    intro = f"{len(mots)} mots pour {mots[0]['pour']}. " if qui and len(mots) > 1 else ""
    return intro + " ".join(phrases), mots


def arrivees(f: Foyer, personnes: list[dict]) -> list[dict]:
    """Personnes qui viennent de rentrer à la maison (pas au démarrage de Bêta)."""
    out, premier = [], not f._presences
    for p in personnes:
        avant = f._presences.get(p["id"])
        f._presences[p["id"]] = p.get("etat")
        if not premier and avant is not None and avant != "home" and p.get("etat") == "home":
            out.append(p)
    return out


# ------------------------------------------------------------------ temps d'écran
def etape_ecran(f: Foyer, maintenant: datetime) -> str | None:
    """« rappel » quelques minutes avant l'heure, « fin » à l'heure (une fois par jour chacun) ; None sinon."""
    r = f.reglages
    if not r.ecran or not r.ecran_entite or maintenant.weekday() not in r.ecran_jours:
        return None
    h, mi = map(int, r.ecran_heure.split(":"))
    fin = maintenant.replace(hour=h, minute=mi, second=0, microsecond=0)
    jour = maintenant.date().isoformat()
    if fin <= maintenant < fin + timedelta(minutes=20):
        return "fin" if f.une_fois("ecran:fin", jour) else None
    if r.ecran_avance and fin - timedelta(minutes=r.ecran_avance) <= maintenant < fin:
        return "rappel" if f.une_fois("ecran:rappel", jour) else None
    return None


def appel_couper(entite: str) -> list[tuple[str, str, dict]]:
    if not entite or INTERDITS.search(entite) or not ENTITE_ECRAN.fullmatch(entite):
        return []
    return [(entite.split(".", 1)[0], "turn_off", {"entity_id": entite})]


# ------------------------------------------------------------------ connexions refusées (jeton faux)
class Garde:
    """5 jetons faux en 10 minutes depuis une adresse d'Internet → 15 minutes de pause. Depuis le réseau de la maison,
    seulement l'alerte (personne n'est enfermé dehors). Rien n'est définitif."""

    ESSAIS, FENETRE, BLOCAGE = 5, 600, 900

    def __init__(self) -> None:
        self.essais: dict[str, list[float]] = {}
        self.bloques: dict[str, float] = {}
        self.alertes: dict[str, float] = {}  # une alerte par adresse et par heure au plus

    @staticmethod
    def locale(ip: str) -> bool:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
            a = a.ipv4_mapped
        return a.is_private or a.is_loopback

    def attente(self, ip: str, maintenant: float | None = None) -> int:
        maintenant = maintenant or time.time()
        fin = self.bloques.get(ip, 0)
        if fin <= maintenant:
            self.bloques.pop(ip, None)
            return 0
        return int(fin - maintenant) + 1

    def echec(self, ip: str, maintenant: float | None = None) -> bool:
        """True quand le seuil vient d'être atteint (alerte à envoyer)."""
        maintenant = maintenant or time.time()
        liste = [t for t in self.essais.get(ip, []) if maintenant - t < self.FENETRE] + [maintenant]
        self.essais[ip] = liste
        if len(self.essais) > 500:
            self.essais = {k: v for k, v in self.essais.items() if maintenant - v[-1] < self.FENETRE}
        if len(liste) < self.ESSAIS:
            return False
        self.essais.pop(ip, None)
        if not self.locale(ip):
            self.bloques[ip] = maintenant + self.BLOCAGE
        if ip in self.alertes and maintenant - self.alertes[ip] < 3600:
            return False
        self.alertes[ip] = maintenant
        return True


def ip_client(hote: str, entetes: dict) -> str:
    """Adresse du visiteur : derrière un proxy du réseau local (tunnel, Nginx…), la dernière de X-Forwarded-For."""
    transmis = entetes.get("x-forwarded-for", "") or entetes.get("x-real-ip", "")
    if hote and Garde.locale(hote) and transmis:
        derniere = transmis.split(",")[-1].strip()
        try:
            ipaddress.ip_address(derniere)
            return derniere
        except ValueError:
            pass
    return hote or "?"


# ------------------------------------------------------------------ mises à jour
# image figée dans docker-compose.yml -> projet GitHub qui publie les versions
PROJETS = {
    "ghcr.io/immich-app/immich-server": "immich-app/immich",
    "ghcr.io/immich-app/immich-machine-learning": "",  # même version qu'immich-server : déjà signalée
    "vaultwarden/server": "dani-garcia/vaultwarden",
    "onlyoffice/documentserver": "ONLYOFFICE/DocumentServer",
    "ghcr.io/wg-easy/wg-easy": "wg-easy/wg-easy",
    "redroid/redroid": "",
    "alpine": "",
}
_VAR = re.compile(r"\$\{(\w+)(?::?-([^}]*))?\}")


def images_figees(compose: str, env: dict | None = None) -> list[dict]:
    """Images de docker-compose.yml avec une version précise (ni latest, ni stable) : [{image, version, projet}]."""
    env = os.environ if env is None else env
    out, vues = [], set()
    for ligne in compose.splitlines():
        m = re.match(r"\s*image:\s*[\"']?([^\"'\s#]+)", ligne)
        if not m:
            continue
        ref = _VAR.sub(lambda v: env.get(v.group(1)) or (v.group(2) or ""), m.group(1)).split("@")[0]
        if ":" not in ref.rsplit("/", 1)[-1]:
            continue
        image, version = ref.rsplit(":", 1)
        image = image.removeprefix("docker.io/").removeprefix("library/")
        if not re.match(r"v?\d", version) or image in vues:
            continue
        vues.add(image)
        out.append({"image": image, "version": version, "projet": PROJETS.get(image)})
    return out


def _tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", re.split(r"[-+_]", v.lstrip("vV"), maxsplit=1)[0])[:3])


def plus_recente(actuelle: str, derniere: str) -> bool:
    """« 13 » contre « v15.1.0 » : comparées sur la précision de la version figée (13 < 15)."""
    a, d = _tuple(actuelle), _tuple(derniere)
    if not a or not d:
        return False
    return d[:len(a)] > a


async def derniere_version(projet: str, client: httpx.AsyncClient) -> dict | None:
    r = await client.get(f"https://api.github.com/repos/{projet}/releases/latest", headers={"Accept": "application/vnd.github+json"})
    if r.status_code != 200:
        return None
    d = r.json()
    return {"version": d.get("tag_name", ""), "lien": d.get("html_url", ""), "date": (d.get("published_at") or "")[:10]}


async def verifier_mises_a_jour(compose: str, actuelles: dict | None = None, env: dict | None = None) -> list[dict]:
    """Nouvelles versions des images figées. actuelles : versions réellement en service (ex. Immich lu par son API)."""
    out = []
    async with httpx.AsyncClient(timeout=15) as client:
        for i in images_figees(compose, env):
            if not i["projet"]:
                continue
            version = (actuelles or {}).get(i["image"]) or i["version"]
            try:
                d = await derniere_version(i["projet"], client)
            except httpx.HTTPError:
                continue
            if d and plus_recente(version, d["version"]):
                out.append({"image": i["image"], "actuelle": version, **d})
    return out


def mises_a_jour_ha(appareils: list[dict]) -> list[dict]:
    """Entités update.* de Home Assistant qui annoncent une mise à jour (Home Assistant, HACS, micrologiciels…)."""
    return [{"nom": a.get("nom", a["id"]), "actuelle": (a.get("attr") or {}).get("installed_version", ""),
             "version": (a.get("attr") or {}).get("latest_version", "")} for a in appareils
            if a["id"].startswith("update.") and a.get("etat") == "on"]


def message_mises_a_jour(f: Foyer, images: list[dict], ha: list[dict]) -> str | None:
    """Le message de la semaine, seulement avec ce qui n'a pas encore été signalé."""
    nouv = [i for i in images if f.versions.get(i["image"]) != i["version"]]
    nouv_ha = [u for u in ha if f.versions.get("ha:" + u["nom"]) != u["version"]]
    if not nouv and not nouv_ha:
        return None
    lignes = [f"• {i['image'].rsplit('/', 1)[-1]} : {i['actuelle']} → {i['version']} ({i['lien']})" for i in nouv]
    lignes += [f"• {u['nom']} : {u['actuelle']} → {u['version']}" for u in nouv_ha[:15]]
    for i in nouv:
        f.versions[i["image"]] = i["version"]
    for u in nouv_ha:
        f.versions["ha:" + u["nom"]] = u["version"]
    f.enregistrer()
    texte = "Nouvelles versions disponibles :\n" + "\n".join(lignes)
    if nouv:
        texte += ("\nLis les notes de version (surtout Immich), change la version dans .env ou docker-compose.yml, "
                  "puis « docker compose pull && docker compose up -d ». Rien n'est mis à jour tout seul.")
    return texte
