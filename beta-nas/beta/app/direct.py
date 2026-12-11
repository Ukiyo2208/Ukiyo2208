"""Pilotage direct des marques, sans Home Assistant.

Chaque marque est un « pilote » : il liste ses appareils avec leurs contrôles, et applique une commande.
Les réglages (adresse IP, clé, mot de passe) sont enregistrés sur le NAS (/data/connexions.json), jamais
renvoyés à la page : un champ secret n'y apparaît que comme « rempli ».

Sécurité, comme pour le reste de Bêta :
- les serrures, portes de garage, portails, alarmes et sirènes ne sont JAMAIS commandés : leurs contrôles sont
  en lecture seule, et Pilotes.commander() refuse toute commande dont l'appareil ou le contrôle en parle ;
- une commande n'est acceptée que si le pilote annonce ce contrôle (type, bornes, choix) pour cet appareil.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import socket
import time
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger("beta.direct")

# Ce que Bêta ne commande jamais, quelle que soit la marque
INTERDIT = re.compile(r"lock|serrure|verrou|garage|gate|portail|alarm|alarme|security|s[ée]curit|siren|sir[èe]ne|doorcontrol", re.I)

# Types sûrs : pour eux, seul le type compte (une « caméra du garage » garde son projecteur)
_SUR = re.compile(r"light|lumi[èe]re|cam[ée]ra|t[ée]l[ée]|ampli|ordinateur|m[ée]t[ée]o|solaire|onduleur|RollerShutter|Screen|Awning|Blind|Curtain|Pergola", re.I)


def bloque(type_: str, nom: str) -> bool:
    """Vrai pour une serrure, une porte de garage, un portail ou une alarme : jamais commandés."""
    if INTERDIT.search(type_ or ""):
        return True
    return not _SUR.search(type_ or "") and bool(INTERDIT.search(nom or ""))


TYPES = ("bascule", "niveau", "choix", "bouton", "couleur", "lecture")


class ErreurPilote(RuntimeError):
    """Message lisible, affiché tel quel dans la page."""


def controle(id: str, nom: str, type: str, valeur: Any = None, **extra) -> dict:
    assert type in TYPES
    return {"id": id, "nom": nom, "type": type, "valeur": valeur, **extra}


def lecture(id: str, nom: str, valeur: Any, unite: str = "") -> dict:
    return controle(id, nom, "lecture", valeur, unite=unite)


def appareil(id: str, nom: str, type: str, controles: list[dict], brut: Any = None, **extra) -> dict:
    """Un appareil vu par Bêta. Si son type ou son nom parle de serrure, garage, portail ou alarme,
    tous ses contrôles passent en lecture seule."""
    ferme = bloque(type, nom)
    if ferme:
        controles = [c if c["type"] == "lecture" else {**c, "type": "lecture", "bloque": True} for c in controles]
    return {"id": str(id), "nom": nom or str(id), "type": type, "controles": controles, "brut": brut, "bloque": ferme, **extra}


def _liste(texte: str) -> list[str]:
    return [x.strip() for x in re.split(r"[,;\n]", texte or "") if x.strip()]


# ---------------------------------------------------------------- réglages enregistrés

class Connexions:
    """Réglages de chaque marque, dans un fichier JSON du NAS."""

    def __init__(self, fichier: Path):
        self.fichier = Path(fichier)
        try:
            self._d: dict[str, dict] = json.loads(self.fichier.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._d = {}

    def lire(self, marque: str) -> dict:
        return dict(self._d.get(marque, {}))

    def regler(self, marque: str, valeurs: dict, secrets_: set[str] = frozenset()) -> dict:
        """Un champ secret laissé vide garde l'ancienne valeur ; « - » l'efface."""
        actuel = self._d.setdefault(marque, {})
        for k, v in valeurs.items():
            v = "" if v is None else str(v).strip()
            if k in secrets_ and v == "":
                continue
            if v in ("", "-"):
                actuel.pop(k, None)
            else:
                actuel[k] = v
        self._enregistrer()
        return self.lire(marque)

    def effacer(self, marque: str) -> None:
        self._d.pop(marque, None)
        self._enregistrer()

    def _enregistrer(self) -> None:
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._d, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.chmod(0o600)
        tmp.replace(self.fichier)


# ---------------------------------------------------------------- base des pilotes

class Pilote:
    cle = ""
    nom = ""
    local = True  # False : passe par le cloud de la marque
    champs: list[dict] = []  # {id, nom, aide, secret, requis}
    etapes: list[str] = []
    associer_aide = ""  # vide : pas d'association

    def __init__(self, conf: dict, http: httpx.AsyncClient, web: httpx.AsyncClient, cache: dict):
        self.conf, self.http, self.web, self.cache = conf, http, web, cache

    @classmethod
    def secrets(cls) -> set[str]:
        return {c["id"] for c in cls.champs if c.get("secret")}

    @property
    def configure(self) -> bool:
        return all(self.conf.get(c["id"]) for c in self.champs if c.get("requis"))

    async def appareils(self) -> list[dict]:
        raise NotImplementedError

    async def commander(self, appareil_id: str, controle_id: str, valeur: Any) -> None:
        raise ErreurPilote("Cette marque est en lecture seule")

    async def associer(self, valeurs: dict) -> dict:
        """Renvoie les réglages à enregistrer (clé obtenue…)."""
        raise ErreurPilote("Pas d'association pour cette marque")

    async def image(self, appareil_id: str) -> bytes:
        raise ErreurPilote("Pas d'image pour cette marque")


def _ok(r: httpx.Response, quoi: str) -> httpx.Response:
    if r.status_code in (401, 403):
        raise ErreurPilote(f"{quoi} refuse la connexion : vérifie la clé ou le mot de passe")
    if r.status_code >= 400:
        raise ErreurPilote(f"{quoi} répond {r.status_code} : {r.text[:150]}")
    return r


# ---------------------------------------------------------------- Philips Hue (pont, local)

class Hue(Pilote):
    cle, nom = "hue", "Philips Hue"
    champs = [{"id": "ip", "nom": "Adresse IP du pont", "requis": True, "aide": "ex : 192.168.1.20"},
              {"id": "cle", "nom": "Clé du pont", "secret": True, "requis": True, "aide": "remplie par « Associer »"}]
    etapes = ["Dans l'appli Hue › Paramètres › Ponts Hue › (i) : note l'adresse IP du pont.",
              "Écris l'IP ici et enregistre.",
              "Appuie sur le gros bouton rond du pont, puis dans les 30 secondes clique sur « Associer ».",
              "La clé est enregistrée sur le NAS : les lumières apparaissent dans l'explorateur."]
    associer_aide = "Appuie d'abord sur le bouton du pont"

    def _url(self, chemin: str) -> str:
        return f"http://{self.conf['ip']}/api/{self.conf.get('cle', '')}{chemin}"

    async def associer(self, valeurs: dict) -> dict:
        r = _ok(await self.http.post(f"http://{self.conf['ip']}/api", json={"devicetype": "beta#nas"}), "Le pont Hue")
        rep = (r.json() or [{}])[0]
        if "success" in rep:
            return {"cle": rep["success"]["username"]}
        raise ErreurPilote("Appuie sur le bouton du pont Hue, puis réessaie dans les 30 secondes")

    async def appareils(self) -> list[dict]:
        r = _ok(await self.http.get(self._url("/lights")), "Le pont Hue")
        donnees = r.json()
        if isinstance(donnees, list):  # [{"error": …}] : clé refusée
            raise ErreurPilote("Clé refusée par le pont : refais « Associer »")
        sortie = []
        for id_, l in donnees.items():
            st = l.get("state", {})
            c = [controle("on", "Allumée", "bascule", bool(st.get("on")))]
            if "bri" in st:
                c.append(controle("luminosite", "Luminosité", "niveau", round(st["bri"] / 2.54), min=1, max=100, unite="%"))
            if "ct" in st:
                c.append(controle("temperature", "Blanc (chaud → froid)", "niveau", round(1e6 / st["ct"]), min=2200, max=6500, unite="K"))
            if "xy" in st or "hue" in st:
                c.append(controle("couleur", "Couleur", "couleur", None))
            c.append(lecture("joignable", "Joignable", st.get("reachable")))
            sortie.append(appareil(id_, l.get("name", id_), l.get("type", "lumière"), c, l, modele=l.get("modelid")))
        return sortie

    async def commander(self, appareil_id, controle_id, valeur):
        corps: dict[str, Any] = {"on": bool(valeur)} if controle_id == "on" else {"on": True}
        if controle_id == "luminosite":
            corps["bri"] = max(1, min(254, round(float(valeur) * 2.54)))
        elif controle_id == "temperature":
            corps["ct"] = max(153, min(500, round(1e6 / float(valeur))))
        elif controle_id == "couleur":
            corps["xy"] = _hex_vers_xy(valeur)
        r = _ok(await self.http.put(self._url(f"/lights/{appareil_id}/state"), json=corps), "Le pont Hue")
        erreurs = [x["error"]["description"] for x in r.json() if isinstance(x, dict) and "error" in x]
        if erreurs:
            raise ErreurPilote("Hue : " + "; ".join(erreurs))


def _hex_vers_rgb(h: str) -> tuple[int, int, int]:
    h = str(h).lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", h):
        raise ErreurPilote("Couleur attendue au format #RRGGBB")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex_vers_xy(h: str) -> list[float]:
    def lin(c: float) -> float:
        return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92
    r, g, b = (lin(x / 255) for x in _hex_vers_rgb(h))
    X, Y, Z = r * 0.664511 + g * 0.154324 + b * 0.162028, r * 0.283881 + g * 0.668433 + b * 0.047685, r * 0.000088 + g * 0.072310 + b * 0.986039
    s = X + Y + Z or 1
    return [round(X / s, 4), round(Y / s, 4)]


# ---------------------------------------------------------------- Elgato Light (local, sans clé)

class Elgato(Pilote):
    cle, nom = "elgato", "Elgato Light"
    champs = [{"id": "ips", "nom": "Adresses IP des lampes", "requis": True, "aide": "séparées par des virgules"}]
    etapes = ["Dans Elgato Control Center : (⚙) de la lampe › note son adresse IP.",
              "Donne-lui une IP fixe dans ta box (bail DHCP), sinon elle peut changer.",
              "Écris les IP ici : rien d'autre, ces lampes n'ont pas de mot de passe."]

    async def appareils(self) -> list[dict]:
        sortie = []
        for ip in _liste(self.conf.get("ips", "")):
            try:
                l = _ok(await self.http.get(f"http://{ip}:9123/elgato/lights"), "La lampe")
                info = (await self.http.get(f"http://{ip}:9123/elgato/accessory-info")).json()
            except httpx.HTTPError:
                sortie.append(appareil(ip, f"Lampe {ip}", "lumière", [lecture("joignable", "Joignable", False)]))
                continue
            st = (l.json().get("lights") or [{}])[0]
            sortie.append(appareil(ip, info.get("displayName") or info.get("productName") or ip, "lumière", [
                controle("on", "Allumée", "bascule", bool(st.get("on"))),
                controle("luminosite", "Luminosité", "niveau", st.get("brightness"), min=3, max=100, unite="%"),
                controle("temperature", "Blanc (chaud → froid)", "niveau", round(1e6 / st["temperature"]) if st.get("temperature") else None,
                         min=2900, max=7000, unite="K"),
            ], {"lumiere": st, "info": info}, modele=info.get("productName")))
        return sortie

    async def commander(self, appareil_id, controle_id, valeur):
        l: dict[str, Any] = {}
        if controle_id == "on":
            l["on"] = 1 if valeur else 0
        elif controle_id == "luminosite":
            l.update(on=1, brightness=int(valeur))
        elif controle_id == "temperature":
            l.update(on=1, temperature=max(143, min(344, round(1e6 / float(valeur)))))
        _ok(await self.http.put(f"http://{appareil_id}:9123/elgato/lights", json={"numberOfLights": 1, "lights": [l]}), "La lampe")


# ---------------------------------------------------------------- Govee (API LAN, UDP)

class Govee(Pilote):
    cle, nom = "govee", "Govee (local)"
    champs = [{"id": "ips", "nom": "Adresses IP des lampes", "requis": True, "aide": "séparées par des virgules"}]
    etapes = ["Dans l'appli Govee Home › la lampe › ⚙ : active « LAN Control » (pas sur tous les modèles).",
              "Note l'IP de la lampe dans ta box, et donne-lui une IP fixe.",
              "Écris les IP ici. Pour lire l'état, le port UDP 4002 du NAS doit être ouvert vers Bêta (docker-compose)."]

    @staticmethod
    def _envoyer(ip: str, cmd: str, data: dict, reponse: bool = False) -> dict | None:
        msg = json.dumps({"msg": {"cmd": cmd, "data": data}}).encode()
        if not reponse:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.sendto(msg, (ip, 4003))
            return None
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", 4002))
            s.settimeout(1.5)
            s.sendto(msg, (ip, 4003))
            while True:
                donnees, (expediteur, _) = s.recvfrom(4096)
                if expediteur == ip:
                    return json.loads(donnees).get("msg", {}).get("data", {})

    async def appareils(self) -> list[dict]:
        sortie = []
        for ip in _liste(self.conf.get("ips", "")):
            try:
                st = await asyncio.to_thread(self._envoyer, ip, "devStatus", {}, True) or {}
            except (OSError, ValueError):
                st = {}
            c = st.get("color") or {}
            sortie.append(appareil(ip, f"Govee {ip}", "lumière", [
                controle("on", "Allumée", "bascule", bool(st["onOff"]) if "onOff" in st else None),
                controle("luminosite", "Luminosité", "niveau", st.get("brightness"), min=1, max=100, unite="%"),
                controle("couleur", "Couleur", "couleur", "#%02x%02x%02x" % (c.get("r", 0), c.get("g", 0), c.get("b", 0)) if c else None),
            ], st, etat_inconnu=not st))
        return sortie

    async def commander(self, appareil_id, controle_id, valeur):
        if controle_id == "on":
            cmd, data = "turn", {"value": 1 if valeur else 0}
        elif controle_id == "luminosite":
            cmd, data = "brightness", {"value": int(valeur)}
        else:
            r, g, b = _hex_vers_rgb(valeur)
            cmd, data = "colorwc", {"color": {"r": r, "g": g, "b": b}, "colorTemInKelvin": 0}
        await asyncio.to_thread(self._envoyer, appareil_id, cmd, data)


# ---------------------------------------------------------------- Reolink (caméras, NVR, Home Hub)

class Reolink(Pilote):
    cle, nom = "reolink", "Reolink"
    champs = [{"id": "ip", "nom": "Adresse IP (caméra, NVR ou Home Hub)", "requis": True},
              {"id": "utilisateur", "nom": "Utilisateur", "requis": True, "aide": "crée un compte dédié « beta »"},
              {"id": "mot_de_passe", "nom": "Mot de passe", "secret": True, "requis": True},
              {"id": "http", "nom": "HTTP au lieu de HTTPS", "aide": "« oui » si HTTPS est désactivé"}]
    etapes = ["Appli Reolink › l'appareil › ⚙ › Réseau › Services réseau : active HTTPS (ou HTTP).",
              "⚙ › Gestion des utilisateurs : ajoute un utilisateur « beta » (pas l'admin), avec un mot de passe à lui.",
              "Écris l'IP du NVR / Home Hub (ou de chaque caméra) ici, avec cet utilisateur.",
              "Les projecteurs et la vision nocturne se commandent ; l'image de chaque caméra s'affiche. La sirène n'est jamais déclenchée."]

    @property
    def _base(self) -> str:
        return f"{'http' if (self.conf.get('http') or '').lower() in ('oui', '1', 'true') else 'https'}://{self.conf['ip']}"

    async def _jeton(self, neuf: bool = False) -> str:
        j = self.cache.get("jeton")
        if j and not neuf and j[1] > time.time():
            return j[0]
        corps = [{"cmd": "Login", "action": 0, "param": {"User": {"Version": "0", "userName": self.conf["utilisateur"],
                                                                  "password": self.conf["mot_de_passe"]}}}]
        r = _ok(await self.http.post(f"{self._base}/api.cgi?cmd=Login", json=corps), "Reolink")
        rep = r.json()[0]
        if rep.get("code") != 0:
            raise ErreurPilote("Reolink refuse l'utilisateur ou le mot de passe")
        t = rep["value"]["Token"]
        self.cache["jeton"] = (t["name"], time.time() + int(t.get("leaseTime", 3600)) - 60)
        return t["name"]

    async def _cmds(self, cmds: list[dict]) -> list[dict]:
        for essai in (0, 1):
            j = await self._jeton(neuf=bool(essai))
            r = _ok(await self.http.post(f"{self._base}/api.cgi?token={j}", json=cmds), "Reolink")
            rep = r.json()
            if any(x.get("error", {}).get("rspCode") == -6 for x in rep) and not essai:  # jeton expiré
                continue
            return rep
        return []

    async def appareils(self) -> list[dict]:
        info, canaux = await self._cmds([{"cmd": "GetDevInfo", "action": 0, "param": {}},
                                         {"cmd": "GetChannelstatus", "action": 0, "param": {}}])
        dev = info.get("value", {}).get("DevInfo", {})
        liste = canaux.get("value", {}).get("status") if canaux.get("code") == 0 else None
        if not liste:
            liste = [{"channel": i, "name": dev.get("name", "Caméra"), "online": 1} for i in range(int(dev.get("channelNum", 1)))]
        liste = [c for c in liste if c.get("online", 1)]
        cmds = []
        for c in liste:
            cmds += [{"cmd": "GetWhiteLed", "action": 0, "param": {"channel": c["channel"]}},
                     {"cmd": "GetIrLights", "action": 0, "param": {"channel": c["channel"]}}]
        reps = await self._cmds(cmds) if cmds else []
        sortie = []
        for i, c in enumerate(liste):
            led, ir = (reps[2 * i:2 * i + 2] + [{}, {}])[:2]
            ctl = [lecture("image", "Image", f"/v1/direct/reolink/image/{c['channel']}")]
            if led.get("code") == 0:
                w = led["value"]["WhiteLed"]
                ctl += [controle("projecteur", "Projecteur", "bascule", bool(w.get("state"))),
                        controle("projecteur_niveau", "Puissance du projecteur", "niveau", w.get("bright"), min=0, max=100, unite="%")]
            if ir.get("code") == 0:
                ctl.append(controle("ir", "Vision nocturne", "choix", ir["value"]["IrLights"].get("state"),
                                    options=["Auto", "On", "Off"]))
            sortie.append(appareil(c["channel"], c.get("name") or f"Caméra {c['channel'] + 1}", "caméra", ctl,
                                   {"canal": c, "projecteur": led.get("value"), "ir": ir.get("value")}, modele=dev.get("model")))
        return sortie

    async def commander(self, appareil_id, controle_id, valeur):
        canal = int(appareil_id)
        if controle_id == "projecteur":
            cmd = {"cmd": "SetWhiteLed", "param": {"WhiteLed": {"channel": canal, "state": 1 if valeur else 0}}}
        elif controle_id == "projecteur_niveau":
            cmd = {"cmd": "SetWhiteLed", "param": {"WhiteLed": {"channel": canal, "bright": int(valeur)}}}
        else:
            cmd = {"cmd": "SetIrLights", "param": {"IrLights": {"channel": canal, "state": str(valeur)}}}
        rep = (await self._cmds([{**cmd, "action": 0}]) or [{}])[0]
        if rep.get("code") != 0:
            raise ErreurPilote(f"Reolink : {rep.get('error', {}).get('detail', 'refusé')}")

    async def image(self, appareil_id: str) -> bytes:
        j = await self._jeton()
        r = _ok(await self.http.get(f"{self._base}/cgi-bin/api.cgi", params={"cmd": "Snap", "channel": int(appareil_id),
                                                                            "rs": secrets.token_hex(4), "token": j}), "Reolink")
        if not r.headers.get("content-type", "").startswith("image"):
            raise ErreurPilote("Reolink n'a pas renvoyé d'image")
        return r.content


# ---------------------------------------------------------------- Enphase Envoy (solaire, local)

class Enphase(Pilote):
    cle, nom = "enphase", "Enphase Envoy"
    champs = [{"id": "ip", "nom": "Adresse IP de l'Envoy", "requis": True, "aide": "ou envoy.local"},
              {"id": "jeton", "nom": "Jeton (token) Enphase", "secret": True, "requis": True, "aide": "valable 1 an"}]
    etapes = ["Trouve l'IP de l'Envoy dans ta box (nom « envoy »).",
              "Sur entrez.enphaseenergy.com, connecte-toi avec ton compte Enlighten, choisis ton site et ton Envoy (numéro de série "
              "sur l'étiquette ou dans l'appli Enphase) › « Create access token ». C'est la seule étape en ligne.",
              "Colle le jeton ici : la production, et la consommation si l'Envoy a des pinces de consommation, sont lues en direct sur ton réseau.",
              "Le jeton dure 1 an : Bêta t'affichera une erreur « refuse la connexion » quand il faudra le refaire."]

    async def _get(self, chemin: str) -> Any:
        r = await self.http.get(f"https://{self.conf['ip']}{chemin}", headers={"Authorization": f"Bearer {self.conf['jeton']}"})
        return _ok(r, "L'Envoy").json()

    async def appareils(self) -> list[dict]:
        prod = await self._get("/production.json?details=1")
        mesures = {}
        for groupe in ("production", "consumption"):
            for m in prod.get(groupe, []):
                mesures[m.get("measurementType") or m.get("type")] = m
        ctl = []
        p = mesures.get("production") or mesures.get("inverters") or {}
        ctl.append(lecture("production", "Production", round(p.get("wNow", 0)), "W"))
        if mesures.get("production", {}).get("whToday") is not None:
            ctl.append(lecture("production_jour", "Produit aujourd'hui", round(mesures["production"]["whToday"] / 1000, 2), "kWh"))
        if "total-consumption" in mesures:
            ctl.append(lecture("consommation", "Consommation de la maison", round(mesures["total-consumption"].get("wNow", 0)), "W"))
        if "net-consumption" in mesures:
            ctl.append(lecture("reseau", "Réseau (+ achat / − revente)", round(mesures["net-consumption"].get("wNow", 0)), "W"))
        sortie = [appareil("envoy", "Envoy", "passerelle solaire", ctl, prod)]
        try:
            for o in await self._get("/api/v1/production/inverters"):
                sortie.append(appareil(o["serialNumber"], f"Micro-onduleur {o['serialNumber'][-4:]}", "micro-onduleur",
                                       [lecture("puissance", "Puissance", o.get("lastReportWatts"), "W"),
                                        lecture("max", "Maximum atteint", o.get("maxReportWatts"), "W")], o))
        except (ErreurPilote, httpx.HTTPError, ValueError):
            pass
        return sortie


# ---------------------------------------------------------------- Onkyo / Integra / Pioneer récents (eISCP)

SOURCES_ONKYO = {"10": "BD/DVD", "01": "CBL/SAT", "02": "GAME", "05": "PC", "03": "AUX", "12": "TV", "23": "CD",
                 "22": "PHONO", "24": "FM", "2B": "NET", "2E": "BLUETOOTH", "29": "USB"}


class Onkyo(Pilote):
    cle, nom = "onkyo", "Onkyo (ampli)"
    champs = [{"id": "ip", "nom": "Adresse IP de l'ampli", "requis": True},
              {"id": "volume_max", "nom": "Volume maximum autorisé", "aide": "défaut 60 (sur 100)"}]
    etapes = ["Menu de l'ampli › Network : note l'adresse IP (donne-lui une IP fixe dans la box).",
              "Menu › Hardware › Network Standby : « On », sinon l'ampli éteint ne répond pas.",
              "Écris l'IP ici : marche, volume, muet et source se commandent (port 60128, sans mot de passe)."]

    @staticmethod
    def paquet(cmd: str) -> bytes:
        data = f"!1{cmd}\r".encode()
        return b"ISCP" + (16).to_bytes(4, "big") + len(data).to_bytes(4, "big") + b"\x01\x00\x00\x00" + data

    @staticmethod
    def lire_reponses(brut: bytes) -> dict[str, str]:
        return {m.group(1).decode(): m.group(2).decode() for m in re.finditer(rb"!1([A-Z]{3})([^\x1a\r\n]*)", brut)}

    async def _echanger(self, cmds: list[str], attendre: float = 1.2) -> dict[str, str]:
        try:
            lecteur, ecrivain = await asyncio.wait_for(asyncio.open_connection(self.conf["ip"], 60128), 4)
        except (OSError, asyncio.TimeoutError) as e:
            raise ErreurPilote("L'ampli ne répond pas (Network Standby activé ?)") from e
        try:
            for c in cmds:
                ecrivain.write(self.paquet(c))
            await ecrivain.drain()
            brut, fin = b"", time.monotonic() + attendre
            while time.monotonic() < fin:
                try:
                    brut += await asyncio.wait_for(lecteur.read(4096), max(0.05, fin - time.monotonic()))
                except asyncio.TimeoutError:
                    break
            return self.lire_reponses(brut)
        finally:
            ecrivain.close()

    @property
    def _vmax(self) -> int:
        try:
            return max(1, min(100, int(self.conf.get("volume_max") or 60)))
        except ValueError:
            return 60

    async def appareils(self) -> list[dict]:
        r = await self._echanger(["PWRQSTN", "MVLQSTN", "AMTQSTN", "SLIQSTN"])
        vol = int(r["MVL"], 16) if re.fullmatch(r"[0-9A-Fa-f]{2}", r.get("MVL", "")) else None
        return [appareil("ampli", "Ampli Onkyo", "ampli", [
            controle("on", "Allumé", "bascule", r.get("PWR") == "01" if "PWR" in r else None),
            controle("volume", "Volume", "niveau", vol, min=0, max=self._vmax),
            controle("muet", "Muet", "bascule", r.get("AMT") == "01" if "AMT" in r else None),
            controle("source", "Source", "choix", SOURCES_ONKYO.get(r.get("SLI", ""), r.get("SLI")), options=list(SOURCES_ONKYO.values())),
        ], r)]

    async def commander(self, appareil_id, controle_id, valeur):
        if controle_id == "on":
            cmd = "PWR01" if valeur else "PWR00"
        elif controle_id == "muet":
            cmd = "AMT01" if valeur else "AMT00"
        elif controle_id == "volume":
            cmd = "MVL%02X" % max(0, min(self._vmax, int(valeur)))
        else:
            code = next(k for k, v in SOURCES_ONKYO.items() if v == valeur)
            cmd = f"SLI{code}"
        await self._echanger([cmd], 0.3)


# ---------------------------------------------------------------- Philips TV (Android, JointSpace v6)

_CLE_PHILIPS = base64.b64decode("ZmVay1EQVFOaZhwQ4Kv81ypLAZNczV9sG4KkseXWn1NEk6cXmPKO/MCa9sryslvLCFMnNe4Z4CPXzToowvhHvA==")
TOUCHES_TV = ["Home", "Back", "Confirm", "CursorUp", "CursorDown", "CursorLeft", "CursorRight", "PlayPause", "ChannelStepUp",
              "ChannelStepDown", "Source", "Options"]


def signature_philips(horodatage: Any, pin: str) -> str:
    vals = hmac.new(_CLE_PHILIPS, f"{horodatage}{pin}".encode(), hashlib.sha1).hexdigest().encode()
    return base64.b64encode(vals).decode()


class PhilipsTV(Pilote):
    cle, nom = "philips_tv", "Philips TV"
    champs = [{"id": "ip", "nom": "Adresse IP de la TV", "requis": True},
              {"id": "identifiant", "nom": "Identifiant", "aide": "rempli par « Associer »"},
              {"id": "cle", "nom": "Clé", "secret": True, "requis": True, "aide": "remplie par « Associer »"}]
    etapes = ["TV allumée : Paramètres › Réseau et Internet › état du réseau : note l'IP (IP fixe conseillée dans la box).",
              "Écris l'IP ici et enregistre, puis clique « Associer » : un code à 4 chiffres s'affiche sur la TV.",
              "Tape ce code dans la case et clique de nouveau « Associer ».",
              "Marche/veille, volume, muet et touches de la télécommande se commandent."]
    associer_aide = "1er clic : code affiché sur la TV ; 2e clic avec le code"

    def _appareil_tv(self, ident: str) -> dict:
        return {"device_name": "beta", "device_os": "Android", "app_id": "app.id", "app_name": "Bêta", "type": "native", "id": ident}

    @property
    def _auth(self) -> httpx.DigestAuth:
        return httpx.DigestAuth(self.conf.get("identifiant", ""), self.conf.get("cle", ""))

    def _url(self, chemin: str) -> str:
        return f"https://{self.conf['ip']}:1926/6/{chemin}"

    async def associer(self, valeurs: dict) -> dict:
        pin = str(valeurs.get("pin") or "").strip()
        attente = self.cache.get("attente")
        if not pin or not attente:
            ident = secrets.token_hex(8)
            r = _ok(await self.http.post(self._url("pair/request"), json={"scope": ["read", "write", "control"],
                                                                           "device": self._appareil_tv(ident)}), "La TV")
            rep = r.json()
            if rep.get("error_id") not in (None, "SUCCESS"):
                raise ErreurPilote(f"La TV refuse : {rep.get('error_text') or rep.get('error_id')}")
            self.cache["attente"] = {"id": ident, "cle": rep["auth_key"], "horodatage": rep["timestamp"]}
            raise ErreurPilote("Code affiché sur la TV : tape-le puis clique de nouveau « Associer »")
        corps = {"auth": {"auth_AppId": "1", "pin": pin, "auth_timestamp": attente["horodatage"],
                          "auth_signature": signature_philips(attente["horodatage"], pin)},
                 "device": self._appareil_tv(attente["id"])}
        r = await self.http.post(self._url("pair/grant"), json=corps, auth=httpx.DigestAuth(attente["id"], attente["cle"]))
        self.cache.pop("attente", None)
        _ok(r, "La TV")
        return {"identifiant": attente["id"], "cle": attente["cle"]}

    async def appareils(self) -> list[dict]:
        try:
            p = _ok(await self.http.get(self._url("powerstate"), auth=self._auth), "La TV").json()
        except httpx.HTTPError as e:
            raise ErreurPilote("La TV ne répond pas (éteinte complètement ?)") from e
        try:
            v = _ok(await self.http.get(self._url("audio/volume"), auth=self._auth), "La TV").json()
        except (ErreurPilote, httpx.HTTPError):
            v = {}
        return [appareil("tv", "TV Philips", "télé", [
            controle("on", "Allumée", "bascule", p.get("powerstate") == "On"),
            controle("volume", "Volume", "niveau", v.get("current"), min=v.get("min", 0), max=v.get("max", 60)),
            controle("muet", "Muet", "bascule", v.get("muted")),
            controle("touche", "Télécommande", "choix", None, options=TOUCHES_TV, action=True),
        ], {"alimentation": p, "volume": v})]

    async def commander(self, appareil_id, controle_id, valeur):
        if controle_id == "on":
            chemin, corps = "powerstate", {"powerstate": "On" if valeur else "Standby"}
        elif controle_id in ("volume", "muet"):
            v = _ok(await self.http.get(self._url("audio/volume"), auth=self._auth), "La TV").json()
            chemin, corps = "audio/volume", {"current": int(valeur) if controle_id == "volume" else v.get("current", 0),
                                             "muted": bool(valeur) if controle_id == "muet" else v.get("muted", False)}
        else:
            chemin, corps = "input/key", {"key": str(valeur)}
        _ok(await self.http.post(self._url(chemin), json=corps, auth=self._auth), "La TV")


# ---------------------------------------------------------------- Matter (via Matter Server, local)

CLUSTERS = {6: "Marche/arrêt", 8: "Niveau", 257: "Serrure", 258: "Volet", 513: "Thermostat", 768: "Couleur",
            1026: "Température", 1029: "Humidité", 1030: "Présence", 1024: "Luminosité", 69: "Contact", 2820: "Mesure électrique"}


class Matter(Pilote):
    cle, nom = "matter", "Matter (Thread / Wi-Fi)"
    champs = [{"id": "url", "nom": "Adresse du Matter Server", "requis": True, "aide": "ws://IP_DU_SERVEUR:5580/ws"}]
    etapes = ["Aujourd'hui, tes 34 appareils Matter sont gérés par le « Matter Server » de Home Assistant : c'est lui qu'on interroge.",
              "Home Assistant › Paramètres › Modules complémentaires › Matter Server › Configuration › Réseau : "
              "remplis le port 5580, enregistre et redémarre le module.",
              "Écris ici ws://IP_DE_HOME_ASSISTANT:5580/ws : les appareils apparaissent, sans passer par Home Assistant.",
              "Pour te séparer de Home Assistant : lance le Matter Server seul dans Docker sur une machine du réseau, en reprenant "
              "son dossier de données (la « fabric »), ou partage chaque appareil (« multi-admin ») vers lui. Le Thread a besoin "
              "d'un routeur de bordure (HomePod, box, Nest…) qui reste sur le réseau."]

    async def _demander(self, commande: str, args: dict | None = None) -> Any:
        import websockets  # déjà utilisé par Bêta

        try:
            async with websockets.connect(self.conf["url"], open_timeout=5, max_size=2 ** 24) as ws:
                await asyncio.wait_for(ws.recv(), 5)  # infos du serveur
                ident = secrets.token_hex(4)
                await ws.send(json.dumps({"message_id": ident, "command": commande, "args": args or {}}))
                while True:
                    rep = json.loads(await asyncio.wait_for(ws.recv(), 15))
                    if rep.get("message_id") == ident:
                        if "error_code" in rep:
                            raise ErreurPilote(f"Matter : {rep.get('details') or rep['error_code']}")
                        return rep.get("result")
        except (OSError, asyncio.TimeoutError, websockets.exceptions.WebSocketException) as e:
            raise ErreurPilote("Matter Server injoignable (port 5580 ouvert ?)") from e

    @staticmethod
    def decrire(n: dict) -> dict:
        at = n.get("attributes", {})
        nom = at.get("0/40/5") or at.get("0/40/3") or f"Nœud {n['node_id']}"
        eps: dict[int, set[int]] = {}
        for k in at:
            try:
                ep, cl, _ = (int(x) for x in k.split("/"))
            except ValueError:
                continue
            eps.setdefault(ep, set()).add(cl)
        ctl, types = [], []
        for ep, cls in sorted(eps.items()):
            if ep == 0:
                continue
            suffixe = f" ({ep})" if len([e for e in eps if e]) > 1 else ""
            types += [CLUSTERS[c] for c in cls if c in CLUSTERS]
            if 257 in cls:
                ctl.append(lecture(f"{ep}/serrure", f"Serrure{suffixe}", {1: "verrouillée", 2: "déverrouillée"}.get(at.get(f"{ep}/257/0"), at.get(f"{ep}/257/0"))))
                continue  # jamais de commande sur une serrure
            if 6 in cls:
                ctl.append(controle(f"{ep}/on", f"Marche{suffixe}", "bascule", at.get(f"{ep}/6/0")))
            if 8 in cls and 6 in cls:
                niv = at.get(f"{ep}/8/0")
                ctl.append(controle(f"{ep}/niveau", f"Niveau{suffixe}", "niveau", round(niv / 2.54) if isinstance(niv, int) else None, min=1, max=100, unite="%"))
            if 258 in cls:
                pos = at.get(f"{ep}/258/14")
                ctl.append(controle(f"{ep}/volet", f"Volet{suffixe}", "niveau", 100 - pos // 100 if isinstance(pos, int) else None, min=0, max=100, unite="% ouvert"))
            for cl, nomc, unite in ((1026, "Température", "°C"), (1029, "Humidité", "%")):
                if cl in cls and isinstance(at.get(f"{ep}/{cl}/0"), (int, float)):
                    ctl.append(lecture(f"{ep}/{cl}", f"{nomc}{suffixe}", round(at[f"{ep}/{cl}/0"] / 100, 1), unite))
            if 1030 in cls:
                ctl.append(lecture(f"{ep}/presence", f"Présence{suffixe}", bool(at.get(f"{ep}/1030/0"))))
            if 69 in cls:
                ctl.append(lecture(f"{ep}/contact", f"Contact{suffixe}", at.get(f"{ep}/69/0")))
        ctl.append(lecture("disponible", "Disponible", n.get("available")))
        return appareil(n["node_id"], nom, ", ".join(dict.fromkeys(types)) or "appareil", ctl,
                        {"vendeur": at.get("0/40/1"), "produit": at.get("0/40/3"), "attributs": len(at)}, marque_fabricant=at.get("0/40/1"))

    async def appareils(self) -> list[dict]:
        return [self.decrire(n) for n in (await self._demander("get_nodes") or [])]

    async def commander(self, appareil_id, controle_id, valeur):
        ep, quoi = controle_id.split("/", 1)
        args: dict[str, Any] = {"node_id": int(appareil_id), "endpoint_id": int(ep)}
        if quoi == "on":
            args.update(cluster_id=6, command_name="On" if valeur else "Off", payload={})
        elif quoi == "niveau":
            args.update(cluster_id=8, command_name="MoveToLevelWithOnOff",
                        payload={"level": max(1, min(254, round(float(valeur) * 2.54))), "transitionTime": 0, "optionsMask": 0, "optionsOverride": 0})
        elif quoi == "volet":
            args.update(cluster_id=258, command_name="GoToLiftPercentage", payload={"liftPercent100thsValue": (100 - int(valeur)) * 100})
        else:
            raise ErreurPilote("Contrôle inconnu")
        await self._demander("device_command", args)


# ---------------------------------------------------------------- Somfy TaHoma / Connexoon (Overkiz, API locale)

_OVERKIZ_PILOTABLES = {"RollerShutter", "ExteriorScreen", "Screen", "Awning", "Pergola", "VenetianBlind", "ExteriorVenetianBlind",
                       "Curtain", "Light", "OnOff"}


class Somfy(Pilote):
    cle, nom = "somfy", "Somfy TaHoma (Overkiz)"
    champs = [{"id": "adresse", "nom": "Adresse de la box", "requis": True, "aide": "gateway-XXXX-XXXX-XXXX.local:8443 ou IP:8443"},
              {"id": "jeton", "nom": "Jeton local", "secret": True, "requis": True}]
    etapes = ["Sur somfy.fr › Mon compte › ma TaHoma : active le « Mode développeur » (TaHoma Switch, TaHoma v2 récente).",
              "Le PIN de la box (XXXX-XXXX-XXXX) est sous la box et dans l'appli : l'adresse est gateway-PIN.local:8443 (ou son IP:8443).",
              "Génère le jeton local une fois (le module Overkiz de Home Assistant en a déjà créé un ; sinon, avec l'outil "
              "« somfy-tahoma-developer-mode » ou la doc developer.somfy.com) et colle-le ici.",
              "Volets, stores, lumières et prises Somfy se commandent ; garage, portail, serrures et alarme restent en lecture seule."]

    @property
    def _base(self) -> str:
        a = self.conf["adresse"].removeprefix("https://").rstrip("/")
        return f"https://{a if ':' in a else a + ':8443'}/enduser-mobile-web/1/enduserAPI"

    @property
    def _entetes(self) -> dict:
        return {"Authorization": f"Bearer {self.conf['jeton']}"}

    async def appareils(self) -> list[dict]:
        r = _ok(await self.http.get(f"{self._base}/setup/devices", headers=self._entetes), "La TaHoma")
        sortie = []
        for d in r.json():
            classe = d.get("definition", {}).get("uiClass", "")
            etats = {s["name"]: s.get("value") for s in d.get("states", [])}
            cmds = {c["commandName"] for c in d.get("definition", {}).get("commands", [])}
            ctl = []
            if classe in _OVERKIZ_PILOTABLES:
                if {"open", "close"} <= cmds:
                    ctl.append(controle("mouvement", "Monter / descendre", "choix", None, options=["open", "close", "stop"], action=True))
                if "setClosure" in cmds:
                    fermeture = etats.get("core:ClosureState")
                    ctl.append(controle("ouverture", "Ouverture", "niveau", 100 - fermeture if isinstance(fermeture, int) else None,
                                        min=0, max=100, unite="%"))
                if {"on", "off"} <= cmds:
                    ctl.append(controle("on", "Allumé", "bascule", etats.get("core:OnOffState") == "on"))
            for nom_etat in ("core:ClosureState", "core:OpenClosedState", "core:StatusState", "core:LockedUnlockedState"):
                if nom_etat in etats:
                    ctl.append(lecture(nom_etat, nom_etat.split(":")[1], etats[nom_etat]))
            sortie.append(appareil(d["deviceURL"], d.get("label", ""), classe or d.get("controllableName", ""), ctl, d))
        return sortie

    async def commander(self, appareil_id, controle_id, valeur):
        if controle_id == "mouvement":
            commande = {"name": str(valeur), "parameters": []}
        elif controle_id == "ouverture":
            commande = {"name": "setClosure", "parameters": [100 - int(valeur)]}
        else:
            commande = {"name": "on" if valeur else "off", "parameters": []}
        corps = {"label": "Bêta", "actions": [{"deviceURL": appareil_id, "commands": [commande]}]}
        _ok(await self.http.post(f"{self._base}/exec/apply", json=corps, headers=self._entetes), "La TaHoma")


# ---------------------------------------------------------------- Samsung SmartThings (cloud)

_ST_INTERDITS = {"lock", "doorControl", "garageDoorControl", "securitySystem", "alarm"}
_ST_LECTURES = {"temperatureMeasurement": ("temperature", "Température"), "relativeHumidityMeasurement": ("humidity", "Humidité"),
                "powerMeter": ("power", "Puissance"), "energyMeter": ("energy", "Énergie"), "battery": ("battery", "Batterie"),
                "contactSensor": ("contact", "Contact"), "motionSensor": ("motion", "Mouvement"),
                "washerOperatingState": ("machineState", "Lave-linge"), "dryerOperatingState": ("machineState", "Sèche-linge"),
                "dishwasherOperatingState": ("machineState", "Lave-vaisselle"), "thermostatCoolingSetpoint": ("coolingSetpoint", "Consigne froid"),
                "airConditionerMode": ("airConditionerMode", "Mode clim"), "lock": ("lock", "Serrure")}


class SmartThings(Pilote):
    cle, nom, local = "smartthings", "Samsung SmartThings", False
    champs = [{"id": "jeton", "nom": "Jeton d'accès SmartThings", "secret": True, "requis": True}]
    etapes = ["Va sur account.smartthings.com/tokens (compte Samsung) › « Generate new token ».",
              "Coche Devices (list, see, control) et Locations (see), puis copie le jeton et colle-le ici.",
              "Attention : depuis fin 2024, ces jetons expirent après 24 h. Pour un accès durable, il faut créer une "
              "application OAuth avec le « SmartThings CLI » (smartthings apps:create) : dis-le-moi et je l'ajoute.",
              "Ça passe par le cloud de Samsung (pas de local possible pour SmartThings)."]

    @property
    def _entetes(self) -> dict:
        return {"Authorization": f"Bearer {self.conf['jeton']}"}

    async def appareils(self) -> list[dict]:
        liste = _ok(await self.web.get("https://api.smartthings.com/v1/devices", headers=self._entetes), "SmartThings").json().get("items", [])

        async def statut(d: dict) -> dict:
            try:
                r = await self.web.get(f"https://api.smartthings.com/v1/devices/{d['deviceId']}/status", headers=self._entetes)
                return r.json().get("components", {}).get("main", {}) if r.status_code == 200 else {}
            except httpx.HTTPError:
                return {}

        statuts = await asyncio.gather(*(statut(d) for d in liste))
        sortie = []
        for d, st in zip(liste, statuts):
            caps = {c["id"] for comp in d.get("components", []) if comp.get("id") == "main" for c in comp.get("capabilities", [])}
            val = lambda cap, attr: (st.get(cap, {}).get(attr) or {}).get("value")  # noqa: E731
            ctl = []
            if "switch" in caps:
                ctl.append(controle("on", "Allumé", "bascule", val("switch", "switch") == "on"))
            if "switchLevel" in caps:
                ctl.append(controle("niveau", "Niveau", "niveau", val("switchLevel", "level"), min=0, max=100, unite="%"))
            for cap, (attr, nom) in _ST_LECTURES.items():
                if cap in caps:
                    ctl.append(lecture(cap, nom, val(cap, attr), (st.get(cap, {}).get(attr) or {}).get("unit", "")))
            type_ = " ".join(sorted(caps & _ST_INTERDITS)) or (d.get("ocf") or {}).get("deviceType") or d.get("name", "")
            sortie.append(appareil(d["deviceId"], d.get("label") or d.get("name"), type_, ctl, {"appareil": d, "statut": st}))
        return sortie

    async def commander(self, appareil_id, controle_id, valeur):
        if controle_id == "on":
            cmd = {"component": "main", "capability": "switch", "command": "on" if valeur else "off"}
        else:
            cmd = {"component": "main", "capability": "switchLevel", "command": "setLevel", "arguments": [int(valeur)]}
        _ok(await self.web.post(f"https://api.smartthings.com/v1/devices/{appareil_id}/commands",
                                json={"commands": [cmd]}, headers=self._entetes), "SmartThings")


# ---------------------------------------------------------------- Wake on LAN

def paquet_magique(mac: str) -> bytes:
    hexa = re.sub(r"[^0-9a-fA-F]", "", mac)
    if len(hexa) != 12:
        raise ErreurPilote(f"Adresse MAC invalide : {mac}")
    return b"\xff" * 6 + bytes.fromhex(hexa) * 16


class WakeOnLan(Pilote):
    cle, nom = "wol", "Wake on LAN"
    champs = [{"id": "machines", "nom": "Machines", "requis": True, "aide": "Nom=AA:BB:CC:DD:EE:FF, une par ligne ou séparées par des virgules"},
              {"id": "diffusion", "nom": "Adresse de diffusion", "aide": "ex : 192.168.1.255 (défaut 255.255.255.255)"}]
    etapes = ["Sur le PC : BIOS › Wake on LAN activé, et dans Windows › carte réseau › Gestion de l'alimentation : « autoriser à sortir de veille ».",
              "Note l'adresse MAC (ipconfig /all › « Adresse physique »).",
              "Écris Nom=MAC ici. Mets l'adresse de diffusion de ton réseau (souvent 192.168.1.255)."]

    def _machines(self) -> dict[str, str]:
        return dict(x.split("=", 1) for x in _liste(self.conf.get("machines", "")) if "=" in x)

    async def appareils(self) -> list[dict]:
        return [appareil(nom.strip(), nom.strip(), "ordinateur", [controle("allumer", "Allumer", "bouton"), lecture("mac", "MAC", mac.strip())])
                for nom, mac in self._machines().items()]

    async def commander(self, appareil_id, controle_id, valeur):
        mac = self._machines()[appareil_id]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.sendto(paquet_magique(mac), (self.conf.get("diffusion") or "255.255.255.255", 9))


# ---------------------------------------------------------------- Météo (Met.no, sans compte)

class MetNo(Pilote):
    cle, nom, local = "metno", "Météo (Met.no)", False
    champs = [{"id": "latitude", "nom": "Latitude", "requis": True, "aide": "ex : 48.85"},
              {"id": "longitude", "nom": "Longitude", "requis": True, "aide": "ex : 2.35"}]
    etapes = ["Sans compte ni clé : écris la latitude et la longitude de la maison (clic droit sur Google Maps)."]

    async def appareils(self) -> list[dict]:
        r = _ok(await self.web.get("https://api.met.no/weatherapi/locationforecast/2.0/compact",
                                   params={"lat": round(float(self.conf["latitude"]), 3), "lon": round(float(self.conf["longitude"]), 3)},
                                   headers={"User-Agent": "BetaNova-domotique/1.0"}), "Met.no")
        t = r.json()["properties"]["timeseries"][0]
        d = t["data"]["instant"]["details"]
        prochaine = (t["data"].get("next_1_hours") or {})
        return [appareil("meteo", "Météo de la maison", "météo", [
            lecture("temperature", "Température", d.get("air_temperature"), "°C"),
            lecture("humidite", "Humidité", d.get("relative_humidity"), "%"),
            lecture("vent", "Vent", round(d.get("wind_speed", 0) * 3.6), "km/h"),
            lecture("ciel", "Prochaine heure", (prochaine.get("summary") or {}).get("symbol_code")),
            lecture("pluie", "Pluie (1 h)", (prochaine.get("details") or {}).get("precipitation_amount"), "mm"),
        ], t)]


# ---------------------------------------------------------------- catalogue

PILOTES: dict[str, type[Pilote]] = {p.cle: p for p in (Hue, Elgato, Govee, Reolink, Enphase, Onkyo, PhilipsTV, Matter, Somfy,
                                                       SmartThings, WakeOnLan, MetNo)}

# Ce qu'on voit dans Home Assistant et qui n'a pas (encore) de pilote direct : pourquoi, et la suite
AUTRES = [
    {"nom": "OCPP (la borne)", "statut": "à faire", "detail": "Bêta peut devenir lui-même le serveur OCPP de la borne (la borne se connecte "
     "à Bêta au lieu de Home Assistant). C'est le plus gros morceau : dis-moi quand tu veux le faire, la charge pilotée en dépend."},
    {"nom": "Roborock", "statut": "possible", "detail": "Pilotage local possible, mais il faut une fois la « clé locale » donnée par le cloud "
     "Roborock (bibliothèque python-roborock). À ajouter si tu veux."},
    {"nom": "Music Assistant", "statut": "déjà séparable", "detail": "Music Assistant existe en serveur autonome (Docker) avec sa propre "
     "API : il suffit de le sortir de Home Assistant, Bêta le pilotera ensuite."},
    {"nom": "MyLight Systems", "statut": "cloud", "detail": "Pas d'API locale : seulement leur cloud (relevés toutes les 15 min). "
     "L'Envoy Enphase donne la même production en direct et en local : préfère-le."},
    {"nom": "Home Connect (Bosch/Siemens)", "statut": "cloud", "detail": "API officielle mais cloud, avec un compte développeur "
     "Home Connect (OAuth). Possible plus tard."},
    {"nom": "Navimow", "statut": "cloud", "detail": "Intégration non officielle, cloud Segway uniquement : à garder dans Home Assistant pour l'instant."},
    {"nom": "PlayStation Network", "statut": "cloud", "detail": "Lecture seule (qui joue, à quoi), cloud Sony : peu utile sans Home Assistant."},
    {"nom": "Electricity Maps", "statut": "cloud", "detail": "Intensité carbone du réseau : simple API web avec clé, ajoutable si tu t'en sers."},
    {"nom": "UPnP/IGD (la box)", "statut": "inutile", "detail": "Débit de la box seulement ; Bêta n'en a pas besoin."},
    {"nom": "Soleil", "statut": "intégré", "detail": "Lever/coucher calculés à partir de la position : pas d'appareil."},
    {"nom": "Thread", "statut": "réseau", "detail": "Ce n'est pas une marque : le réseau radio de certains appareils Matter (voir Matter)."},
    {"nom": "HomeKit Bridge", "statut": "à remplacer", "detail": "C'est Home Assistant qui expose tes appareils à l'app Maison ; Bêta a déjà "
     "son propre pont HomeKit (bouton HomeKit en haut de Bêta home)."},
    {"nom": "Home Assistant Supervisor", "statut": "interne", "detail": "Partie de Home Assistant lui-même."},
]


class Pilotes:
    def __init__(self, fichier: Path):
        self.connexions = Connexions(fichier)
        self.http = httpx.AsyncClient(timeout=8, verify=False)  # appareils du réseau : certificats auto-signés
        self.web = httpx.AsyncClient(timeout=15)  # cloud : certificats vérifiés
        self._caches: dict[str, dict] = {}

    def pilote(self, cle: str) -> Pilote:
        if cle not in PILOTES:
            raise KeyError(cle)
        return PILOTES[cle](self.connexions.lire(cle), self.http, self.web, self._caches.setdefault(cle, {}))

    def catalogue(self) -> dict:
        marques = []
        for cle, P in PILOTES.items():
            conf = self.connexions.lire(cle)
            p = self.pilote(cle)
            marques.append({
                "cle": cle, "nom": P.nom, "local": P.local, "etapes": P.etapes, "associer": P.associer_aide, "configure": p.configure,
                "champs": [{**c, "valeur": "" if c.get("secret") else conf.get(c["id"], ""), "rempli": bool(conf.get(c["id"]))} for c in P.champs],
            })
        return {"marques": marques, "autres": AUTRES}

    def regler(self, cle: str, valeurs: dict) -> None:
        P = PILOTES[cle]
        connus = {c["id"] for c in P.champs}
        self.connexions.regler(cle, {k: v for k, v in valeurs.items() if k in connus}, P.secrets())
        self._caches.pop(cle, None)

    async def associer(self, cle: str, valeurs: dict) -> None:
        p = self.pilote(cle)
        if not p.conf.get(p.champs[0]["id"]):
            raise ErreurPilote(f"Remplis d'abord « {p.champs[0]['nom']} » et enregistre")
        self.connexions.regler(cle, await p.associer(valeurs))

    async def appareils(self, cle: str) -> list[dict]:
        p = self.pilote(cle)
        if not p.configure:
            raise ErreurPilote("Pas encore réglé : remplis les champs de la marque")
        try:
            return await p.appareils()
        except httpx.HTTPError as e:
            raise ErreurPilote(f"{p.nom} injoignable : {type(e).__name__}") from e

    async def commander(self, cle: str, appareil_id: str, controle_id: str, valeur: Any) -> None:
        """Vérifie que la commande est permise, à partir de ce que le pilote annonce maintenant."""
        appareils = await self.appareils(cle)
        a = next((x for x in appareils if x["id"] == str(appareil_id)), None)
        if a is None:
            raise ErreurPilote("Appareil introuvable")
        c = next((x for x in a["controles"] if x["id"] == controle_id), None)
        if c is None:
            raise ErreurPilote("Contrôle inconnu pour cet appareil")
        if c["type"] == "lecture" or c.get("bloque") or bloque(a["type"], a["nom"]) or INTERDIT.search(c["nom"]):
            raise ErreurPilote("Bêta ne commande jamais les serrures, portes de garage, portails ni alarmes")
        if c["type"] == "bascule":
            valeur = valeur in (True, 1, "1", "true", "on", "oui")
        elif c["type"] == "niveau":
            try:
                valeur = float(valeur)
            except (TypeError, ValueError) as e:
                raise ErreurPilote("Nombre attendu") from e
            if not c.get("min", valeur) <= valeur <= c.get("max", valeur):
                raise ErreurPilote(f"Valeur entre {c.get('min')} et {c.get('max')}")
        elif c["type"] == "choix" and valeur not in c.get("options", []):
            raise ErreurPilote("Choix non proposé")
        elif c["type"] == "couleur":
            _hex_vers_rgb(valeur)
        log.info("Commande directe %s › %s › %s = %r", cle, a["nom"], controle_id, valeur)
        try:
            await self.pilote(cle).commander(str(appareil_id), controle_id, valeur)
        except httpx.HTTPError as e:
            raise ErreurPilote(f"{PILOTES[cle].nom} injoignable : {type(e).__name__}") from e

    async def image(self, cle: str, appareil_id: str) -> bytes:
        try:
            return await self.pilote(cle).image(appareil_id)
        except httpx.HTTPError as e:
            raise ErreurPilote("Image indisponible") from e

    async def fermer(self) -> None:
        await self.http.aclose()
        await self.web.aclose()
