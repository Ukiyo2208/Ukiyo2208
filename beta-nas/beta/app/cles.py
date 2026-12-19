"""Clés d'API de Bêta home, pour d'autres applis (Bêta Nova sur le téléphone, par Tailscale…).

- Chaque clé a un nom, des droits et, pour une appli web, l'adresse de l'appli (CORS) ;
- elle se crée et se révoque dans Bêta home › Options › Clés d'API ; seule son empreinte (SHA-256) est gardée ;
- droits : « lecture » (GET seulement) ou « commandes » (aussi allumer, éteindre, parler à Bêta…) ;
- chaque appel fait avec une clé est noté (heure, adresse, méthode, chemin, réponse) : Bêta home montre qui utilise
  l'API, combien de fois et pour quoi (300 derniers appels gardés) ;
- pause : une clé, ou toute l'API d'un coup, se met en pause pour une durée (1 h, 8 h…) ou jusqu'à ce qu'on la relance ;
  pendant la pause, la clé reste valable mais chaque appel reçoit 423 « API en pause » (noté dans le journal) ;
- une clé ne gère jamais les clés, et ne passe jamais les protections de la tablette (alarme, voiture, Android :
  seulement sur le Wi-Fi de la maison, appareil approuvé et code).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from .quotidien import _ecrire, _lire

DROITS = {"lecture": "Lire l'état de la maison (GET)", "commandes": "Lire et commander (allumer, éteindre, parler à Bêta…)"}
PREFIXE = "bh_"
# Bêta Hub a ses propres clés (hub_…) : le quotidien, séparé de la maison et des outils
DROITS_HUB = {"lecture": "Voir : mails, agenda, tâches, colis, notes, recettes, courses, médias, photos",
              "fichiers": "Parcourir et ouvrir les fichiers du NAS et les papiers de Paperasse",
              "envoi": "Envoyer : photos dans Immich, scans dans Paperasse, fichiers sur le NAS"}
PREFIXE_HUB = "hub_"
JOURNAL_MAX = 300


class CleEnPause(Exception):
    """Clé valable, mais elle (ou toute l'API) est en pause."""

    def __init__(self, cle: dict, jusqua: float | None) -> None:
        self.cle, self.jusqua = cle, jusqua
        quand = time.strftime("%d/%m à %H:%M", time.localtime(jusqua)) if jusqua else "jusqu'à ce qu'elle soit relancée"
        super().__init__(f"API en pause {'jusqu’au ' + quand if jusqua else quand}")


def _en_pause(valeur: float | None, maintenant: float) -> bool:
    """None : active ; 0 : en pause sans fin ; un instant : en pause jusque-là."""
    return valeur is not None and (valeur == 0 or valeur > maintenant)


def _empreinte(cle: str) -> str:
    return hashlib.sha256(cle.encode()).hexdigest()


def origine_propre(o: str) -> str:
    """« https://nova.exemple.fr/app/ » → « https://nova.exemple.fr » ; "" si ce n'est pas une adresse web."""
    o = str(o or "").strip()
    if not o:
        return ""
    p = urlsplit(o if "://" in o else "https://" + o)
    if p.scheme not in ("http", "https") or not p.hostname or not re.fullmatch(r"[A-Za-z0-9.\-\[\]:]+", p.netloc):
        raise ValueError(f"Adresse d'appli web illisible : {o}")
    return f"{p.scheme}://{p.netloc}".lower()


class Cles:
    def __init__(self, fichier: Path | None, prefixe: str = PREFIXE, droits: dict | None = None) -> None:
        self.fichier = fichier
        self.prefixe, self.droits = prefixe, droits or DROITS
        d = _lire(fichier, {})
        self.cles: list[dict] = d.get("cles", [])
        self.journal: list[dict] = d.get("journal", [])  # [{cle, t, ip, m, p, s}] du plus ancien au plus récent
        self.pause: float | None = d.get("pause")  # toute l'API : None, 0 (sans fin) ou jusqu'à cet instant
        self._verrou = threading.Lock()
        self._sauve = 0.0

    def _enregistrer(self) -> None:
        self._sauve = time.time()
        _ecrire(self.fichier, {"cles": self.cles, "journal": self.journal, "pause": self.pause})

    def noter(self, ident: str, ip: str, methode: str, chemin: str, statut: int, maintenant: float | None = None) -> None:
        """Un appel fait avec la clé (gardé sur le disque au plus toutes les 30 s)."""
        maintenant = maintenant or time.time()
        with self._verrou:
            self.journal.append({"cle": ident, "t": round(maintenant, 1), "ip": ip[:45], "m": methode[:7], "p": chemin.split("?")[0][:120], "s": int(statut)})
            del self.journal[:-JOURNAL_MAX]
            if maintenant - self._sauve > 30:
                self._enregistrer()

    def journal_de(self, ident: str | None = None, nombre: int = 100) -> list[dict]:
        """Les derniers appels (d'une clé, ou de toutes), du plus récent au plus ancien, avec le nom de la clé."""
        noms = {c["id"]: c["nom"] for c in self.cles}
        lignes = [x for x in reversed(self.journal) if ident is None or x["cle"] == ident][:nombre]
        return [x | {"nom": noms.get(x["cle"], "clé révoquée")} for x in lignes]

    def resume(self, ident: str, maintenant: float | None = None) -> dict:
        maintenant = maintenant or time.time()
        siens = [x for x in self.journal if x["cle"] == ident]
        jour = [x for x in siens if maintenant - x["t"] < 86400]
        return {"appels_24h": len(jour), "refus_24h": sum(x["s"] >= 400 for x in jour),
                "adresses": sorted({x["ip"] for x in jour if x["ip"]}), "dernier": siens[-1] if siens else None}

    def creer(self, nom: str, droits: list[str], origines: list[str] | None = None, jours: int = 0) -> tuple[str, dict]:
        nom = re.sub(r"\s+", " ", str(nom or "")).strip()[:60]
        if not nom:
            raise ValueError("Donne un nom à la clé (ex. Bêta Nova)")
        droits = [d for d in self.droits if d in (droits or [])]
        if not droits:
            raise ValueError("Choisis au moins un droit")
        origines = sorted({x for x in (origine_propre(o) for o in (origines or [])[:5]) if x})
        cle = self.prefixe + secrets.token_urlsafe(32)
        entree = {"id": secrets.token_hex(5), "nom": nom, "droits": droits, "origines": origines, "empreinte": _empreinte(cle),
                  "debut": cle[:len(self.prefixe) + 4] + "…", "creee": time.time(), "expire": time.time() + jours * 86400 if jours > 0 else None,
                  "utilisee": 0, "ip": ""}
        with self._verrou:
            self.cles.append(entree)
            self._enregistrer()
        return cle, self.publique(entree)

    def resoudre(self, cle: str, ip: str = "", maintenant: float | None = None) -> dict | None:
        """La clé valide correspondante (et note sa dernière utilisation), sinon None."""
        if not cle.startswith(self.prefixe):
            return None
        maintenant = maintenant or time.time()
        e = _empreinte(cle)
        trouvee = next((c for c in self.cles if hmac.compare_digest(c["empreinte"], e)), None)
        if not trouvee or (trouvee.get("expire") and trouvee["expire"] < maintenant):
            return None
        for valeur in (self.pause, trouvee.get("pause")):
            if _en_pause(valeur, maintenant):
                raise CleEnPause(trouvee, valeur or None)
        if maintenant - trouvee.get("utilisee", 0) > 60:  # pas d'écriture à chaque appel
            with self._verrou:
                trouvee.update(utilisee=maintenant, ip=ip[:45])
                self._enregistrer()
        return trouvee

    def mettre_en_pause(self, ident: str, minutes: int = 0, maintenant: float | None = None) -> bool:
        """ident « tout » : toute l'API ; minutes 0 : jusqu'à ce qu'on la relance. False si la clé est inconnue."""
        valeur = (maintenant or time.time()) + minutes * 60 if minutes > 0 else 0
        return self._regler_pause(ident, valeur)

    def reprendre(self, ident: str) -> bool:
        return self._regler_pause(ident, None)

    def _regler_pause(self, ident: str, valeur: float | None) -> bool:
        with self._verrou:
            if ident == "tout":
                self.pause = valeur
            else:
                c = next((c for c in self.cles if c["id"] == ident), None)
                if not c:
                    return False
                c["pause"] = valeur
            self._enregistrer()
        return True

    def etat_pause(self, maintenant: float | None = None) -> dict:
        """Pour la page : {pause, jusqua} de toute l'API."""
        maintenant = maintenant or time.time()
        return {"pause": _en_pause(self.pause, maintenant), "jusqua": self.pause or None}

    def revoquer(self, ident: str) -> bool:
        with self._verrou:
            avant = len(self.cles)
            self.cles = [c for c in self.cles if c["id"] != ident]
            self._enregistrer()  # son journal reste visible (« clé révoquée ») jusqu'à ce qu'il soit poussé dehors
            return len(self.cles) != avant

    def origines(self) -> set[str]:
        maintenant = time.time()
        return {o for c in self.cles if not (c.get("expire") and c["expire"] < maintenant) for o in c.get("origines", [])}

    @staticmethod
    def publique(c: dict) -> dict:
        pause = _en_pause(c.get("pause"), time.time())
        return {k: c.get(k) for k in ("id", "nom", "droits", "origines", "debut", "creee", "expire", "utilisee", "ip")} | {
            "pause": pause, "pause_jusqua": (c.get("pause") or None) if pause else None}


def autorise(cle: dict, methode: str) -> bool:
    """« lecture » : GET et HEAD seulement ; « commandes » : tout."""
    return "commandes" in cle.get("droits", []) or methode in ("GET", "HEAD")
