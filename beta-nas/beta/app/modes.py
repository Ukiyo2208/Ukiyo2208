"""Modes de la maison : saison (été / hiver, autorisations différentes) et vacances.

Saison (choisie dans Bêta home, sur Discord ou à la voix ; « auto » : été de mai à septembre) :
- hiver : la clim (froid, déshumidification) est refusée ; le chauffage est permis ;
- été : le chauffage est refusé (radiateurs, mode chaud des clims réversibles) ; la clim est permise ;
- libre : tout est permis.
Le refus vaut pour la page, la voix et Discord (les commandes passent toutes par Bêta).

Vacances :
- hiver : chauffage en hors-gel (12 °C), clim coupée ; été : clim et chauffage coupés ; lumières éteintes ;
- simulation de présence le soir (une lumière d'une pièce de vie allumée puis éteinte, au hasard, de 19 h à 23 h 30) ;
- au retour, chaque clim et radiateur reprend son mode et sa consigne d'avant.
Les rappels de charge et le préchauffage de la voiture se taisent pendant les vacances."""

from __future__ import annotations

import json
import random
import re
import time
from datetime import datetime
from pathlib import Path

RE_CLIM = re.compile(r"clim|split|air ?co|climatis|daikin|mitsubishi|fujitsu|toshiba|\bgree\b|\bac\b", re.I)
RE_CHAUFF = re.compile(r"radiateur|chauffage|chauffe(?!.?eau)|thermostat|po[eê]le|plancher|fil.?pilote|convecteur|"
                       r"s[eè]che.?serviette|pompe [aà] chaleur|\bpac\b", re.I)
RE_VIE = re.compile(r"salon|s[ée]jour|cuisine|salle [aà] manger|entr[ée]e|bureau|chambre|living", re.I)
RE_DEHORS = re.compile(r"ext|jardin|terrasse|dehors|fa[cç]ade|portail|all[ée]e|garage", re.I)
SAISONS = ("auto", "ete", "hiver", "libre")
HORS_GEL = 12.0
SIMULATION = (19 * 60, 23 * 60 + 30)  # minutes : de 19 h à 23 h 30


def saison_auto(maintenant: datetime | None = None) -> str:
    return "ete" if 5 <= (maintenant or datetime.now()).month <= 9 else "hiver"


def genre_climat(a: dict) -> str | None:
    """« clim », « chauffage », « reversible » ou None pour un appareil."""
    domaine = a["id"].split(".", 1)[0]
    nom = f"{a.get('nom', '')} {a['id'].split('.', 1)[-1].replace('_', ' ')}"
    if domaine == "climate":
        modes = set((a.get("attr") or {}).get("hvac_modes") or [])
        froid, chaud = bool(modes & {"cool", "dry"}), bool(modes & {"heat", "heat_cool"})
        if froid and chaud:
            return "reversible"
        if froid or (not chaud and RE_CLIM.search(nom)):
            return "clim"
        return "chauffage"
    if domaine in ("switch", "input_boolean") and RE_CHAUFF.search(nom):
        return "chauffage"
    return None


def refus_saison(saison: str, appareil: dict, service: str, donnees: dict) -> str | None:
    """Le message de refus si la saison interdit cette commande, sinon None."""
    if saison not in ("ete", "hiver"):
        return None
    genre = genre_climat(appareil)
    if not genre:
        return None
    eteint = str(appareil.get("etat")) in ("off", "unavailable", "unknown")
    allume = service in ("turn_on",) or (service == "toggle" and eteint)
    mode = str(donnees.get("hvac_mode") or "")
    if saison == "hiver":
        if mode in ("cool", "dry") or (genre == "clim" and allume) or (genre == "clim" and mode and mode != "off"):
            return "Mode hiver : la clim est désactivée (change de saison dans Bêta home ou avec « mode été »)."
    else:
        if mode in ("heat", "heat_cool") or (genre == "chauffage" and allume) or (genre == "chauffage" and mode and mode != "off"):
            return "Mode été : le chauffage est désactivé (change de saison dans Bêta home ou avec « mode hiver »)."
    return None


CHARGES = ("normal", "malin", "solaire", "creuses")


class Modes:
    def __init__(self, fichier: Path, saison_defaut: str = "auto", charge_defaut: str = "normal"):
        self.fichier = fichier
        try:
            self.donnees = json.loads(fichier.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.donnees = {}
        self.donnees.setdefault("saison", saison_defaut if saison_defaut in SAISONS else "auto")
        self.donnees.setdefault("vacances", {"actif": False})
        self.donnees.setdefault("charge", charge_defaut if charge_defaut in CHARGES else "normal")
        self._simulees: dict[str, float] = {}  # lumière allumée par la simulation -> heure d'extinction

    def _sauver(self) -> None:
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.donnees, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.fichier)

    # ------------------------------------------------------------ saison
    @property
    def choix(self) -> str:
        return self.donnees["saison"]

    def saison(self, maintenant: datetime | None = None) -> str:
        return saison_auto(maintenant) if self.choix == "auto" else self.choix

    def choisir(self, saison: str) -> None:
        if saison not in SAISONS:
            raise ValueError("Saison inconnue (auto, ete, hiver, libre)")
        self.donnees["saison"] = saison
        self._sauver()

    # ------------------------------------------------------------ mode de charge de la voiture (pilotage.py)
    @property
    def charge(self) -> str:
        return self.donnees["charge"]

    def choisir_charge(self, mode: str) -> None:
        if mode not in CHARGES:
            raise ValueError("Mode de charge inconnu (normal, malin, solaire, creuses)")
        self.donnees["charge"] = mode
        self._sauver()

    def etat(self) -> dict:
        v = self.donnees["vacances"]
        return {"saison_choix": self.choix, "saison": self.saison(), "vacances": bool(v.get("actif")), "vacances_depuis": v.get("depuis"),
                "charge": self.charge}

    # ------------------------------------------------------------ vacances
    @property
    def vacances(self) -> bool:
        return bool(self.donnees["vacances"].get("actif"))

    def partir(self, appareils: list[dict]) -> list[tuple[str, str, dict]]:
        """Active les vacances ; renvoie les appels Home Assistant (hors-gel ou tout coupé, lumières éteintes)."""
        saison, appels, sauvegarde = self.saison(), [], {}
        for a in appareils:
            if a.get("technique"):
                continue
            domaine, at, etat = a["id"].split(".", 1)[0], a.get("attr") or {}, str(a.get("etat"))
            genre = genre_climat(a)
            if domaine == "climate":
                sauvegarde[a["id"]] = {"hvac_mode": etat, "temperature": at.get("temperature")}
                if saison == "hiver" and genre in ("chauffage", "reversible") and "heat" in (at.get("hvac_modes") or ["heat"]):
                    appels.append(("climate", "set_hvac_mode", {"entity_id": a["id"], "hvac_mode": "heat"}))
                    appels.append(("climate", "set_temperature", {"entity_id": a["id"], "temperature": HORS_GEL}))
                elif etat != "off":
                    appels.append(("climate", "turn_off", {"entity_id": a["id"]}))
            elif genre == "chauffage" and etat == "on" and saison != "hiver":
                sauvegarde[a["id"]] = {"etat": "on"}
                appels.append((domaine, "turn_off", {"entity_id": a["id"]}))
            elif domaine == "light" and etat == "on":
                appels.append(("light", "turn_off", {"entity_id": a["id"]}))
        self.donnees["vacances"] = {"actif": True, "depuis": time.time(), "saison": saison, "sauvegarde": sauvegarde}
        self._sauver()
        return appels

    def rentrer(self) -> list[tuple[str, str, dict]]:
        """Fin des vacances : chaque clim et radiateur reprend son mode et sa consigne d'avant."""
        v, appels = self.donnees["vacances"], []
        for eid, avant in (v.get("sauvegarde") or {}).items():
            domaine = eid.split(".", 1)[0]
            if domaine == "climate":
                if avant.get("hvac_mode") in (None, "off", "unavailable", "unknown"):
                    appels.append(("climate", "turn_off", {"entity_id": eid}))
                else:
                    appels.append(("climate", "set_hvac_mode", {"entity_id": eid, "hvac_mode": avant["hvac_mode"]}))
                    if avant.get("temperature") is not None:
                        appels.append(("climate", "set_temperature", {"entity_id": eid, "temperature": avant["temperature"]}))
            elif avant.get("etat") == "on":
                appels.append((domaine, "turn_on", {"entity_id": eid}))
        appels += [("light", "turn_off", {"entity_id": eid}) for eid in self._simulees]
        self._simulees.clear()
        self.donnees["vacances"] = {"actif": False}
        self._sauver()
        return appels

    def simulation(self, appareils: list[dict], maintenant: datetime | None = None,
                   hasard: random.Random | None = None) -> list[tuple[str, str, dict]]:
        """Toutes les minutes pendant les vacances : allume ou éteint une lumière d'une pièce de vie, au hasard."""
        if not self.vacances:
            return []
        maintenant, hasard = maintenant or datetime.now(), hasard or random
        minute, instant = maintenant.hour * 60 + maintenant.minute, maintenant.timestamp()
        appels = []
        for eid, fin in list(self._simulees.items()):
            if instant >= fin or not (SIMULATION[0] <= minute < SIMULATION[1]):
                appels.append(("light", "turn_off", {"entity_id": eid}))
                del self._simulees[eid]
        if SIMULATION[0] <= minute < SIMULATION[1] and not self._simulees and hasard.random() < 0.15:
            choix = [a for a in appareils if a["id"].startswith("light.") and not a.get("technique")
                     and RE_VIE.search(f"{a.get('piece', '')} {a.get('nom', '')}") and not RE_DEHORS.search(f"{a.get('piece', '')} {a.get('nom', '')}")]
            if choix:
                a = hasard.choice(choix)
                self._simulees[a["id"]] = instant + hasard.randint(15, 50) * 60
                appels.append(("light", "turn_on", {"entity_id": a["id"]}))
        return appels
