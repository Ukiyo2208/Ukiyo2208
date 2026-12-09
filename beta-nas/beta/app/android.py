"""Écran Android dans Bêta home : les applis qui ne parlent pas à Home Assistant, pilotées depuis la page.

Bêta parle à un appareil Android par ADB (le débogage d'Android, comme scrcpy) :
- un vieux téléphone ou une tablette posé à la maison, « Débogage sans fil » activé (le plus simple) ;
- ou un Android virtuel sur le NAS (conteneur redroid, profil « android » du docker-compose).

L'écran arrive en direct dans la page (MJPEG : screenrecord → ffmpeg, ou des captures si screenrecord manque) ;
les touchers, glissés, touches (retour, accueil…) et le texte repartent vers l'appareil. Une suite de gestes
enregistrée devient un bouton (« Lancer le robot », « Allumer la clim de la chambre »…).

Garde-fous :
- alarme et voiture (Verisure, FordPass…) : un bouton peut rejouer des gestes seulement pour **activer** (armer
  l'alarme, verrouiller la voiture), jamais pour désarmer, déverrouiller, ouvrir ou démarrer. Chaque toucher y est
  vérifié à l'image : Bêta compare l'endroit visé avec l'enregistrement et s'arrête si l'écran ne ressemble pas ;
  pas de texte tapé (pas de code), et il faut un code sur l'onglet pour créer un tel bouton ;
- portails, portes de garage, serrures : un bouton ne fait qu'ouvrir l'appli à l'écran ;
- l'écran en direct, lui, reste celui de l'appareil : ce que tu touches, c'est toi qui le fais. Comme on peut s'y
  connecter à l'alarme, un code protège l'onglet (même depuis le Wi-Fi de la maison)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import logging
import os
import re
import shlex
import time
import uuid
from pathlib import Path

log = logging.getLogger("beta.android")

TOUCHES = {"retour": 4, "accueil": 3, "recents": 187, "alimentation": 26, "volume_plus": 24, "volume_moins": 25,
           "entree": 66, "effacer": 67, "reveil": 224}
INTERDITS = re.compile(r"portail|garage|serrure|verrou|\block\b|unlock|alarm|desarm|désarm|\bgate\b|nuki|verisure|ajax|digicode|"
                       r"somfy.?protect|fordpass|\bford\b|demarr|démarr", re.IGNORECASE)
# l'action d'un bouton d'alarme ou de voiture : activer, oui ; désactiver, ouvrir, démarrer, non
DANGER = re.compile(r"d[ée]s|d[ée]v|unlock|disarm|\boff\b|ouvr|open|d[ée]marr|start|arr[eê]t|coup|stop|eteind|éteind", re.IGNORECASE)
ACTIVER = re.compile(r"activ|\barm|verrouill|\block|ferm|prot[eé]g|total|partiel|nuit|absent", re.IGNORECASE)
APPLIS_ACTIVABLES = re.compile(r"alarm|verisure|ajax|somfy.?protect|fordpass|\bford\b|voiture|\bcar\b", re.IGNORECASE)
CATEGORIES = ("alarme", "voiture", "energie", "climat", "lumieres", "cameras", "robot", "autre")
COTE_REPERE, SEUIL_REPERE, ATTENTE_REPERE = 32, 22.0, 8.0  # vignette 32×32 en gris ; écart moyen toléré ; secondes
DUREE_DEVERROUILLAGE = 15 * 60  # secondes sans rien faire avant que l'écran se reverrouille
ESSAIS_MAX, PAUSE_ESSAIS = 5, 300
ETAPES_MAX, ATTENTE_MAX_MS = 40, 10_000
LARGEUR_DIRECT = 720
_ADRESSE = re.compile(r"^[\w.\-]+(:\d{1,5})?$")
_PAQUET = re.compile(r"^[A-Za-z][\w]*(\.[A-Za-z_][\w]*)+$")
CONNUES = {  # noms lisibles des applis domotiques courantes (sinon : le nom du paquet)
    "com.tuya.smartlife": "Smart Life", "com.tuya.smart": "Tuya Smart", "com.xiaomi.smarthome": "Xiaomi Home",
    "com.roborock.smart": "Roborock", "com.ecovacs.ecosphere.intl": "Ecovacs Home", "com.philips.lighting.hue2": "Philips Hue",
    "com.dreame.smartlife": "Dreame Home", "com.netatmo.camera": "Netatmo Security", "com.netatmo.thermostat": "Netatmo Energy",
    "com.daikin.onecta": "Daikin Onecta", "com.lgeha.nuri": "LG ThinQ", "com.samsung.android.oneconnect": "SmartThings",
    "com.reolink": "Reolink", "com.tplink.iot": "Tapo", "com.ezviz": "EZVIZ", "com.midea.ai.overseas": "MSmartHome",
    "com.hisense.connectlife": "ConnectLife", "com.sec.android.app.launcher": "Accueil Samsung", "com.google.android.youtube": "YouTube",
    "com.netflix.mediaclient": "Netflix", "com.spotify.music": "Spotify", "fr.freebox.android.mobile": "Freebox",
}


class ErreurAndroid(Exception):
    pass


def nom_appli(paquet: str) -> str:
    if paquet in CONNUES:
        return CONNUES[paquet]
    morceaux = [m for m in paquet.split(".") if m not in ("com", "fr", "android", "app", "mobile", "smart", "net", "org", "io")]
    return (morceaux[-1] if morceaux else paquet).replace("_", " ").title()


def deviner_categorie(nom: str, paquet: str) -> str:
    t = f"{nom} {paquet}".lower()
    for cat, motif in (("alarme", r"alarm|verisure|ajax|somfy|s[ée]curit"), ("voiture", r"ford|voiture|\bcar\b|tesla|renault|peugeot|kia|hyundai"),
                       ("energie", r"[ée]nergi|linky|edf|enphase|solaire|watt|charge"),
                       ("climat", r"clim|daikin|midea|split|chauff|radiat|thermo|netatmo.?energy|tado"), ("lumieres", r"hue|lumi|lamp|ampoule"),
                       ("cameras", r"cam[ée]ra|reolink|ezviz|tapo|netatmo.?security"), ("robot", r"robo|aspi|roborock|ecovacs|dreame|tondeuse")):
        if re.search(motif, t):
            return cat
    return "autre"


def _repere(v) -> str:
    """Vignette de l'écran autour d'un toucher (base64 de 32×32 octets gris), prise à l'enregistrement."""
    try:
        brut = base64.b64decode(str(v), validate=True)
    except (ValueError, TypeError) as e:
        raise ErreurAndroid("repère d'écran illisible") from e
    if len(brut) != COTE_REPERE * COTE_REPERE:
        raise ErreurAndroid("repère d'écran illisible")
    return str(v)


def ecart(a: bytes, b: bytes) -> float:
    """Écart moyen entre deux vignettes (0 = identiques, 255 = opposées), luminosité moyenne compensée."""
    if len(a) != len(b) or not a:
        return 255.0
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    return sum(abs((x - ma) - (y - mb)) for x, y in zip(a, b)) / len(a)


def verifier_raccourci(r: dict) -> dict:
    """Un bouton propre : nom, appli à ouvrir (facultative) et étapes bornées. ErreurAndroid sinon."""
    nom = str(r.get("nom") or "").strip()[:60]
    if not nom:
        raise ErreurAndroid("Donne un nom au bouton")
    paquet = str(r.get("paquet") or "").strip()
    if paquet and not _PAQUET.match(paquet):
        raise ErreurAndroid("Appli inconnue")
    categorie = {"clim": "climat", "chauffage": "climat"}.get(r.get("categorie"), r.get("categorie"))  # anciens boutons
    categorie = categorie if categorie in CATEGORIES else deviner_categorie(nom, paquet)
    sensible = bool(INTERDITS.search(nom) or INTERDITS.search(paquet))
    activation = False
    if sensible and r.get("etapes"):
        portes = re.search(r"portail|garage|serrure|nuki|digicode|\bgate\b", f"{nom} {paquet}", re.IGNORECASE)
        activable = not portes and bool(APPLIS_ACTIVABLES.search(nom) or APPLIS_ACTIVABLES.search(paquet) or categorie in ("alarme", "voiture"))
        if not activable or DANGER.search(nom) or not ACTIVER.search(nom):
            raise ErreurAndroid("Alarme et voiture : un bouton appris sert seulement à activer (« Activer l'alarme », « Verrouiller "
                                "la voiture »). Désarmer, déverrouiller, ouvrir ou démarrer : le bouton ouvre l'appli, le geste "
                                "c'est toi qui le fais. Portails, garages, serrures : ouverture de l'appli seulement.")
        if not r.get("_protege", True):
            raise ErreurAndroid("Mets d'abord un code à l'onglet Android pour créer un bouton d'alarme ou de voiture")
        activation = True
    etapes = []
    for e in (r.get("etapes") or [])[:ETAPES_MAX]:
        t = e.get("type")
        if activation and (t in ("texte", "lancer") or (t == "touche" and e.get("touche") not in ("retour", "accueil"))):
            raise ErreurAndroid("Bouton d'alarme ou de voiture : seulement des touchers, des glissés et des pauses (pas de texte ni de code)")
        if activation and t in ("toucher", "glisser") and not e.get("repere"):
            raise ErreurAndroid("Bouton d'alarme ou de voiture : réenregistre les gestes (Bêta doit voir l'écran à chaque toucher)")
        repere = {"repere": _repere(e["repere"])} if t in ("toucher", "glisser") and e.get("repere") else {}
        if t == "toucher":
            etapes.append({"type": t, "x": _rel(e.get("x")), "y": _rel(e.get("y")), **repere})
        elif t == "glisser":
            etapes.append({"type": t, **{k: _rel(e.get(k)) for k in ("x1", "y1", "x2", "y2")}, "ms": int(min(3000, max(50, e.get("ms") or 300))), **repere})
        elif t == "touche" and e.get("touche") in TOUCHES:
            etapes.append({"type": t, "touche": e["touche"]})
        elif t == "texte":
            etapes.append({"type": t, "texte": str(e.get("texte") or "")[:200]})
        elif t == "attendre":
            etapes.append({"type": t, "ms": int(min(ATTENTE_MAX_MS, max(0, e.get("ms") or 0)))})
        elif t == "lancer" and _PAQUET.match(str(e.get("paquet") or "")) and not INTERDITS.search(e["paquet"]):
            etapes.append({"type": t, "paquet": e["paquet"]})
        else:
            raise ErreurAndroid(f"Étape inconnue : {t}")
    if not paquet and not etapes:
        raise ErreurAndroid("Choisis une appli ou enregistre des gestes")
    return {"id": str(r.get("id") or uuid.uuid4().hex[:8]), "nom": nom, "paquet": paquet, "etapes": etapes,
            "icone": str(r.get("icone") or "")[:4], "ouvrir": not etapes, "categorie": categorie, "activation": activation}


def _rel(v) -> float:
    try:
        return round(max(0.0, min(1.0, float(v))), 4)
    except (TypeError, ValueError) as e:
        raise ErreurAndroid("position invalide") from e


def texte_adb(texte: str) -> str:
    """« input text » ne prend ni espace ni caractère spécial du shell : %s pour l'espace, le reste échappé."""
    return shlex.quote(texte.replace("%", r"\%").replace(" ", "%s"))


class Android:
    def __init__(self, fichier: Path, adresse: str = "", adb: str = "adb", ffmpeg: str = "ffmpeg"):
        self.fichier, self.adb, self.ffmpeg = fichier, adb, ffmpeg
        self.reglages = self._lire()
        self.adresse = self.reglages.get("adresse") or adresse
        self._taille: tuple[int, int] | None = None
        self._orientation = (0.0, 0)
        self._verrou = asyncio.Lock()
        self._jetons: dict[str, float] = {}
        self._essais = (0, 0.0)
        home = fichier.parent / "android-adb"  # clés ADB gardées : l'appareil ne redemande pas d'autoriser Bêta
        home.mkdir(parents=True, exist_ok=True)
        self._env = {**os.environ, "HOME": str(home)}

    # ------------------------------------------------------------ réglages et boutons
    def _lire(self) -> dict:
        try:
            return json.loads(self.fichier.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"raccourcis": []}

    def _sauver(self) -> None:
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.reglages, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.fichier)

    @property
    def raccourcis(self) -> list[dict]:
        return self.reglages.setdefault("raccourcis", [])

    def enregistrer(self, r: dict) -> dict:
        propre = verifier_raccourci({**r, "_protege": self.protege})
        self.reglages["raccourcis"] = [x for x in self.raccourcis if x["id"] != propre["id"]] + [propre]
        self._sauver()
        return propre

    def supprimer(self, ident: str) -> None:
        self.reglages["raccourcis"] = [x for x in self.raccourcis if x["id"] != ident]
        self._sauver()

    def changer_adresse(self, adresse: str) -> None:
        adresse = adresse.strip()
        if adresse and not _ADRESSE.match(adresse):
            raise ErreurAndroid("Adresse invalide (ex. 192.168.1.60:5555)")
        if adresse and ":" not in adresse:
            adresse += ":5555"
        self.adresse, self._taille = adresse, None
        self.reglages["adresse"] = adresse
        self._sauver()

    # ------------------------------------------------------------ code de l'onglet
    @property
    def protege(self) -> bool:
        return bool(self.reglages.get("code"))

    @staticmethod
    def _empreinte(code: str, sel: str) -> str:
        return hashlib.pbkdf2_hmac("sha256", code.encode(), bytes.fromhex(sel), 200_000).hex()

    def _code_ok(self, code: str) -> bool:
        c = self.reglages.get("code") or {}
        return bool(c) and hmac.compare_digest(c["hash"], self._empreinte(code, c["sel"]))

    def definir_code(self, nouveau: str, ancien: str = "") -> None:
        """Code de 4 à 12 chiffres ; « nouveau » vide l'enlève. Il faut l'ancien pour le changer."""
        if self.protege and not self._code_ok(ancien):
            raise ErreurAndroid("Ancien code incorrect")
        if nouveau and not re.fullmatch(r"\d{4,12}", nouveau):
            raise ErreurAndroid("Le code fait de 4 à 12 chiffres")
        if nouveau:
            sel = secrets.token_hex(16)
            self.reglages["code"] = {"sel": sel, "hash": self._empreinte(nouveau, sel)}
        else:
            self.reglages.pop("code", None)
        self._jetons.clear()
        self._sauver()

    def deverrouiller(self, code: str) -> str:
        """Renvoie un jeton valable DUREE_DEVERROUILLAGE (prolongé à chaque geste). 5 erreurs : 5 minutes de pause."""
        if not self.protege:
            return ""
        maintenant = time.monotonic()
        if self._essais[0] >= ESSAIS_MAX and maintenant - self._essais[1] < PAUSE_ESSAIS:
            raise ErreurAndroid("Trop d'essais : réessaie dans quelques minutes")
        if not self._code_ok(code):
            self._essais = (self._essais[0] + 1 if maintenant - self._essais[1] < PAUSE_ESSAIS else 1, maintenant)
            raise ErreurAndroid("Code incorrect")
        self._essais = (0, 0.0)
        jeton = secrets.token_urlsafe(24)
        self._jetons[jeton] = maintenant + DUREE_DEVERROUILLAGE
        return jeton

    def autorise(self, jeton: str | None) -> bool:
        if not self.protege:
            return True
        maintenant = time.monotonic()
        for j in [j for j, fin in self._jetons.items() if fin < maintenant]:
            del self._jetons[j]
        if not jeton or jeton not in self._jetons:
            return False
        self._jetons[jeton] = maintenant + DUREE_DEVERROUILLAGE
        return True

    def verrouiller(self, jeton: str | None) -> None:
        self._jetons.pop(jeton or "", None)

    # ------------------------------------------------------------ ADB
    async def _executer(self, *args: str, timeout: float = 10, cible: bool = True) -> bytes:
        if cible and not self.adresse:
            raise ErreurAndroid("Aucun appareil Android : indique son adresse dans Bêta home › Android")
        cmd = [self.adb, *(["-s", self.adresse] if cible else []), *args]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=self._env)
        except FileNotFoundError as e:
            raise ErreurAndroid("adb n'est pas installé dans le conteneur de Bêta (reconstruis l'image)") from e
        try:
            sortie, erreurs = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError as e:
            proc.kill()
            raise ErreurAndroid("l'appareil Android ne répond pas") from e
        if proc.returncode != 0:
            message = (erreurs or sortie).decode(errors="replace").strip().splitlines()[-1:] or ["erreur adb"]
            if "unauthorized" in message[0]:
                raise ErreurAndroid("Autorise Bêta sur l'écran de l'appareil (« Autoriser le débogage »), puis réessaie")
            raise ErreurAndroid(message[0][:200])
        return sortie

    async def shell(self, commande: str, timeout: float = 10) -> str:
        return (await self._executer("shell", commande, timeout=timeout)).decode(errors="replace")

    async def connecter(self) -> bool:
        if not self.adresse:
            return False
        sortie = (await self._executer("connect", self.adresse, cible=False, timeout=8)).decode(errors="replace")
        return "connected" in sortie and "cannot" not in sortie and "failed" not in sortie

    async def associer(self, adresse: str, code: str) -> str:
        """Android 11+ : « Débogage sans fil › Associer l'appareil avec un code »."""
        if not _ADRESSE.match(adresse.strip()) or not re.fullmatch(r"\d{6}", code.strip()):
            raise ErreurAndroid("Adresse d'association (IP:port) et code à 6 chiffres affichés sur l'appareil")
        sortie = (await self._executer("pair", adresse.strip(), code.strip(), cible=False, timeout=20)).decode(errors="replace")
        if "Successfully" not in sortie:
            raise ErreurAndroid(sortie.strip()[:200] or "association refusée")
        return sortie.strip()

    async def etat(self) -> dict:
        base = {"adresse": self.adresse, "raccourcis": self.raccourcis, "protege": self.protege}
        if not self.adresse:
            return base | {"connecte": False, "message": "Aucun appareil configuré"}
        try:
            async with self._verrou:
                await self.connecter()
                modele = (await self.shell("getprop ro.product.model", timeout=6)).strip()
                version = (await self.shell("getprop ro.build.version.release", timeout=6)).strip()
            l, h = await self.taille()
            return base | {"connecte": True, "modele": modele, "android": version, "largeur": l, "hauteur": h}
        except ErreurAndroid as e:
            return base | {"connecte": False, "message": str(e)}

    async def taille(self) -> tuple[int, int]:
        """Taille de l'écran dans l'orientation du moment (les coordonnées d'« input tap » la suivent)."""
        if self._taille is None:
            sortie = await self.shell("wm size")
            tailles = re.findall(r"(\d+)x(\d+)", sortie)
            if not tailles:
                raise ErreurAndroid("taille d'écran inconnue")
            self._taille = tuple(map(int, tailles[-1]))  # « Override size » s'il y en a une
        instant, rotation = self._orientation
        if time.monotonic() - instant > 3:
            sortie = await self.shell("dumpsys input | grep -m1 SurfaceOrientation", timeout=6)
            m = re.search(r"SurfaceOrientation:\s*(\d)", sortie)
            rotation = int(m.group(1)) if m else 0
            self._orientation = (time.monotonic(), rotation)
        l, h = self._taille
        return (h, l) if rotation in (1, 3) else (l, h)

    async def _px(self, x: float, y: float) -> tuple[int, int]:
        l, h = await self.taille()
        return round(_rel(x) * (l - 1)), round(_rel(y) * (h - 1))

    # ------------------------------------------------------------ gestes
    async def toucher(self, x: float, y: float) -> None:
        px, py = await self._px(x, y)
        await self.shell(f"input tap {px} {py}")

    async def glisser(self, x1: float, y1: float, x2: float, y2: float, ms: int = 300) -> None:
        a, b = await self._px(x1, y1)
        c, d = await self._px(x2, y2)
        await self.shell(f"input swipe {a} {b} {c} {d} {int(min(3000, max(50, ms)))}")

    async def touche(self, nom: str) -> None:
        if nom not in TOUCHES:
            raise ErreurAndroid("touche inconnue")
        await self.shell(f"input keyevent {TOUCHES[nom]}")

    async def texte(self, texte: str) -> None:
        texte = texte[:500]
        if texte:
            await self.shell(f"input text {texte_adb(texte)}")

    async def lancer(self, paquet: str) -> None:
        if not _PAQUET.match(paquet or ""):
            raise ErreurAndroid("Appli inconnue")
        sortie = await self.shell(f"monkey -p {paquet} -c android.intent.category.LAUNCHER 1", timeout=15)
        if "No activities found" in sortie:
            raise ErreurAndroid(f"{nom_appli(paquet)} n'est pas installée sur l'appareil")

    async def applis(self) -> list[dict]:
        sortie = await self.shell("pm list packages -3", timeout=15)
        paquets = sorted({l.split(":", 1)[1].strip() for l in sortie.splitlines() if l.startswith("package:")})
        return sorted(({"paquet": p, "nom": nom_appli(p)} for p in paquets), key=lambda a: a["nom"].lower())

    async def repere(self, x: float, y: float) -> bytes:
        """Vignette 32×32 en gris de l'écran autour de (x, y) : un carré de 12 % de la largeur."""
        png = await self._executer("exec-out", "screencap -p", timeout=12)
        if not png.startswith(b"\x89PNG"):
            raise ErreurAndroid("capture d'écran illisible")
        c = "min(iw\\,ih)*0.12"
        filtre = (f"crop={c}:{c}:max(0\\,min(iw-{c}\\,iw*{_rel(x)}-{c}/2)):max(0\\,min(ih-{c}\\,ih*{_rel(y)}-{c}/2)),"
                  f"scale={COTE_REPERE}:{COTE_REPERE},format=gray")
        proc = await asyncio.create_subprocess_exec(
            self.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "png_pipe", "-i", "pipe:0", "-vf", filtre,
            "-f", "rawvideo", "pipe:1", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        brut, _ = await asyncio.wait_for(proc.communicate(png), 10)
        if len(brut) != COTE_REPERE * COTE_REPERE:
            raise ErreurAndroid("repère d'écran impossible")
        return brut

    async def _attendre_repere(self, numero: int, x: float, y: float, attendu: str) -> None:
        """Attend (jusqu'à ATTENTE_REPERE s) que l'écran ressemble à l'enregistrement autour du point visé."""
        cible, fin = base64.b64decode(attendu), time.monotonic() + ATTENTE_REPERE
        while True:
            if ecart(await self.repere(x, y), cible) <= SEUIL_REPERE:
                return
            if time.monotonic() > fin:
                raise ErreurAndroid(f"Geste {numero} : l'écran ne ressemble pas à l'enregistrement, je m'arrête "
                                    "(rien n'a été touché à cette étape). Regarde l'onglet Android.")
            await asyncio.sleep(0.6)

    def _noter(self, r: dict, ok: bool, message: str = "") -> None:
        journal = self.reglages.setdefault("journal", [])
        journal.append({"nom": r["nom"], "quand": time.strftime("%Y-%m-%dT%H:%M:%S"), "ok": ok, "message": message[:200]})
        del journal[:-30]
        self._sauver()

    @property
    def journal(self) -> list[dict]:
        return self.reglages.get("journal", [])

    async def executer(self, ident: str) -> dict:
        """Joue un bouton : ouvre l'appli, puis rejoue les gestes enregistrés (vérifiés à l'image s'il y a un repère)."""
        r = next((x for x in self.raccourcis if x["id"] == ident), None)
        if not r:
            raise ErreurAndroid("Bouton introuvable")
        r = verifier_raccourci({**r, "_protege": self.protege})  # même si le fichier a été modifié à la main
        if not r["activation"]:
            return await self._jouer(r)
        try:
            await self._jouer(r)
        except ErreurAndroid as e:
            self._noter(r, False, str(e))
            raise
        self._noter(r, True)
        return r

    async def _jouer(self, r: dict) -> dict:
        await self.connecter()
        await self.shell("input keyevent 224")  # réveille l'écran
        if r["paquet"]:
            await self.lancer(r["paquet"])
            # le temps que l'appli s'ouvre (déjà compté si l'enregistrement commence par une pause)
            await asyncio.sleep(2.5 if r["etapes"] and r["etapes"][0]["type"] != "attendre" else 0)
        for numero, e in enumerate(r["etapes"], 1):
            t = e["type"]
            if e.get("repere"):
                await self._attendre_repere(numero, e.get("x", e.get("x1")), e.get("y", e.get("y1")), e["repere"])
            if t == "toucher":
                await self.toucher(e["x"], e["y"])
            elif t == "glisser":
                await self.glisser(e["x1"], e["y1"], e["x2"], e["y2"], e["ms"])
            elif t == "touche":
                await self.touche(e["touche"])
            elif t == "texte":
                await self.texte(e["texte"])
            elif t == "attendre":
                await asyncio.sleep(e["ms"] / 1000)
            elif t == "lancer":
                await self.lancer(e["paquet"])
        return r

    # ------------------------------------------------------------ écran
    async def image(self) -> bytes:
        """Une capture de l'écran en JPEG (réduite à LARGEUR_DIRECT)."""
        png = await self._executer("exec-out", "screencap -p", timeout=12)
        if not png.startswith(b"\x89PNG"):
            raise ErreurAndroid("capture d'écran illisible")
        proc = await asyncio.create_subprocess_exec(
            self.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "png_pipe", "-i", "pipe:0",
            "-vf", f"scale='min({LARGEUR_DIRECT},iw)':-2", "-f", "image2", "-c:v", "mjpeg", "-q:v", "6", "pipe:1",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        jpeg, _ = await asyncio.wait_for(proc.communicate(png), 10)
        if not jpeg.startswith(b"\xff\xd8"):
            raise ErreurAndroid("conversion de la capture impossible")
        return jpeg

    async def direct(self):
        """Vidéo en direct (MJPEG) : screenrecord (H.264, ~15 images/s) passé dans ffmpeg, relancé toutes les
        3 minutes (limite d'Android). Arrêté dès que la page se ferme."""
        l, h = await self.taille()
        echelle = min(1.0, LARGEUR_DIRECT / max(1, min(l, h)))
        taille = f"{int(l * echelle) // 2 * 2}x{int(h * echelle) // 2 * 2}"
        while True:
            lecture, ecriture = os.pipe()
            adb = await asyncio.create_subprocess_exec(
                self.adb, "-s", self.adresse, "exec-out", f"screenrecord --output-format=h264 --size {taille} --bit-rate 3000000 -",
                stdout=ecriture, stderr=asyncio.subprocess.DEVNULL, env=self._env)
            os.close(ecriture)
            ff = await asyncio.create_subprocess_exec(
                self.ffmpeg, "-hide_banner", "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay",
                "-f", "h264", "-i", "pipe:0", "-an", "-vf", "fps=15", "-c:v", "mjpeg", "-q:v", "6", "-f", "mpjpeg", "pipe:1",
                stdin=lecture, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            os.close(lecture)
            recu = 0
            try:
                while True:
                    bloc = await ff.stdout.read(65536)
                    if not bloc:
                        break
                    recu += len(bloc)
                    yield bloc
            finally:
                for p in (adb, ff):
                    if p.returncode is None:
                        p.kill()
                        await p.wait()
            if not recu:  # pas de screenrecord sur cet appareil : la page passera aux captures
                return
