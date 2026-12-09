"""Appareils de confiance : la tablette qui reste à la maison.

L'alarme et la voiture ne se commandent que depuis un appareil approuvé (une fois, sur le Wi-Fi de la maison, avec
le code), connecté directement au réseau local, et avec le code saisi depuis moins de 15 minutes. Partout ailleurs
(téléphone, Discord, voix, notifications), Bêta propose seulement d'ouvrir l'appli (Verisure, FordPass) sur le
téléphone : un raccourci iPhone (app Raccourcis) ou l'appli Android.

Seule l'empreinte du jeton est gardée (data/beta/appareils.json) ; le jeton lui-même reste dans le navigateur de la
tablette. Retirer un appareil le fait redevenir un appareil comme les autres.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.parse
from pathlib import Path

MAX_APPAREILS = 10


def _empreinte(jeton: str) -> str:
    return hashlib.sha256(jeton.encode()).hexdigest()


class Appareils:
    def __init__(self, fichier: Path):
        self.fichier = fichier
        try:
            self.liste_: list[dict] = json.loads(fichier.read_text(encoding="utf-8")).get("appareils", [])
        except (OSError, ValueError):
            self.liste_ = []

    def _sauver(self) -> None:
        try:
            self.fichier.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.fichier.with_suffix(".tmp")
            tmp.write_text(json.dumps({"appareils": self.liste_}, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.fichier)
        except OSError:
            pass

    def approuver(self, nom: str) -> str:
        """Renvoie le jeton (montré une seule fois, gardé par le navigateur)."""
        nom = re.sub(r"\s+", " ", nom or "").strip()[:40] or "Tablette"
        if len(self.liste_) >= MAX_APPAREILS:
            raise ValueError(f"{MAX_APPAREILS} appareils au plus : retires-en un d'abord")
        jeton = secrets.token_urlsafe(32)
        self.liste_.append({"id": secrets.token_hex(4), "nom": nom, "empreinte": _empreinte(jeton),
                            "depuis": int(time.time()), "vu": int(time.time())})
        self._sauver()
        return jeton

    def verifier(self, jeton: str | None) -> dict | None:
        if not jeton or len(jeton) > 100:
            return None
        e = _empreinte(jeton)
        for a in self.liste_:
            if hmac.compare_digest(a["empreinte"], e):
                if time.time() - a.get("vu", 0) > 3600:
                    a["vu"] = int(time.time())
                    self._sauver()
                return a
        return None

    def liste(self) -> list[dict]:
        return [{k: a[k] for k in ("id", "nom", "depuis", "vu")} for a in self.liste_]

    def retirer(self, ident: str) -> bool:
        avant = len(self.liste_)
        self.liste_ = [a for a in self.liste_ if a["id"] != ident]
        self._sauver()
        return len(self.liste_) < avant


# ---------------------------------------------------------------- ouvrir l'appli sur le téléphone

NOMS = {"alarme": "l'alarme", "voiture": "la voiture"}


def liens_applis(raccourcis_ios: dict[str, str], paquets: dict[str, str]) -> dict[str, dict]:
    """Pour chaque catégorie (alarme, voiture) : le lien qui lance le raccourci iPhone (app Raccourcis) et celui
    qui ouvre l'appli Android. Un lien vide : rien de configuré."""
    liens = {}
    for cat in NOMS:
        nom_ios, paquet = (raccourcis_ios.get(cat) or "").strip(), (paquets.get(cat) or "").strip()
        if paquet and not re.fullmatch(r"[A-Za-z][\w]*(\.[A-Za-z_][\w]*)+", paquet):
            paquet = ""
        liens[cat] = {
            "ios": f"shortcuts://run-shortcut?name={urllib.parse.quote(nom_ios)}" if nom_ios else "",
            "android": f"intent://#Intent;package={paquet};end" if paquet else "",
            "android_app": f"app://{paquet}" if paquet else "",  # notification de l'appli Home Assistant (Android)
            "paquet": paquet, "raccourci": nom_ios,
        }
    return liens
