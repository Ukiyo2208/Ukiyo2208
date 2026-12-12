"""Quand charger la voiture : mode de charge de la borne (OCPP), choisi dans Bêta home, sur Discord ou à la voix.

- normal  : la borne charge dès que la charge est acceptée (comme avant) ;
- malin   : avec le surplus des panneaux quand la voiture est là en journée (week-end…), sinon en heures creuses,
            jusqu'à la batterie visée (CHARGE_CIBLE) ;
- solaire : seulement avec le surplus des panneaux ;
- creuses : seulement en heures creuses.

Le surplus vient du compteur général (pince derrière le disjoncteur, COMPTEUR_GENERAL) : négatif quand la maison
rend au réseau. Le courant suit le surplus (6 A au moins, 230 V par ampère) ; SOLAIRE_TOLERANCE watts tirés du
réseau sont permis pour ne pas couper à chaque nuage (avec une batterie virtuelle, ils en sortent). La charge
démarre après 2 minutes de surplus suffisant et se met en pause après 5 minutes sans. Une charge refusée ou en
attente de réponse n'est jamais lancée.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

MODES = ("normal", "malin", "solaire", "creuses")
NOMS = {"normal": "Normal", "malin": "Malin (soleil puis heures creuses)", "solaire": "Soleil seulement", "creuses": "Heures creuses"}
TENSION = 230
COURANT_MIN = 6
DEMARRAGE = 120  # s de surplus suffisant avant de lancer
PAUSE = 300  # s sans surplus avant la pause
ENTRE_REGLAGES = 60  # s entre deux changements de courant


@dataclass
class Avis:
    titre: str
    message: str


class Pilote:
    def __init__(self, courant_max: int = 16, cible: float = 80, tolerance_w: float = 300):
        self.courant_max, self.cible, self.tolerance_w = int(courant_max), float(cible), float(tolerance_w)
        self._assez: float | None = None
        self._pas_assez: float | None = None
        self._dernier_reglage = float("-inf")
        self._commande: bool | None = None  # dernier ordre donné à la borne (pour ne pas le répéter toutes les 30 s)
        self.phase: str = ""  # soleil, creuses, attente, pleine, pause, sans_compteur

    def _avis(self, phase: str, mode: str, courant: int) -> Avis | None:
        if phase == self.phase:
            return None
        ancienne, self.phase = self.phase, phase
        if phase == "soleil":
            return Avis("☀️ La voiture charge au soleil", f"Surplus des panneaux : {courant} A ({courant * TENSION / 1000:.1f} kW).".replace(".", ","))
        if phase == "creuses":
            return Avis("🌙 Charge en heures creuses", f"La voiture charge à {courant} A jusqu'à {self.cible:.0f} %.")
        if phase == "pleine":
            return Avis("🔋 Batterie chargée", f"{self.cible:.0f} % atteints : la borne s'arrête.")
        if phase == "pause" and ancienne == "soleil":
            suite = " Elle reprendra en heures creuses." if mode == "malin" else " Elle reprendra au prochain surplus."
            return Avis("⛅ Plus assez de soleil", "Charge en pause." + suite)
        if phase == "sans_compteur":
            return Avis("☀️ Charge solaire impossible", "Il faut la puissance de la maison en direct (pince derrière le disjoncteur : "
                        "COMPTEUR_GENERAL). En attendant, la voiture charge en heures creuses." if mode == "malin" else
                        "Il faut la puissance de la maison en direct (pince derrière le disjoncteur : COMPTEUR_GENERAL).")
        return None

    def decider(self, mode: str, borne: dict | None, reseau_w: float | None, creuse: bool, batterie: float | None = None,
                demande: dict | None = None, maintenant: float | None = None, plafond: int | None = None) -> tuple[list[tuple[str, object]], Avis | None]:
        """Ce qu'il faut faire maintenant : [("charge", True|False), ("courant", ampères)] et un avis à envoyer.
        `plafond` : courant que le délestage impose en ce moment (le pilote ne le dépasse pas, sinon il le
        remonterait toutes les minutes pendant que le délestage le baisse)."""
        maintenant = time.time() if maintenant is None else maintenant
        if mode not in MODES[1:] or not borne or not borne.get("branchee") or not borne["entites"].get("controle"):
            self._assez = self._pas_assez = None
            if not (borne and borne.get("branchee")):
                self.phase, self._commande = "", None
            return [], None
        if demande and demande.get("etat") in ("attente", "refusee"):
            return [], None  # c'est toi qui décides
        en_charge = bool(borne.get("en_charge"))
        courant_actuel = int(borne.get("courant_max") or self.courant_max)
        voulu, courant, phase = False, self.courant_max, "attente"
        if batterie is not None and batterie >= self.cible:
            phase = "pleine"
        elif creuse and mode in ("malin", "creuses"):
            voulu, phase = True, "creuses"
        elif mode in ("malin", "solaire"):
            if reseau_w is None:
                phase = "sans_compteur"
            else:
                surplus = -reseau_w + (float(borne.get("kw") or 0) * 1000 if en_charge else 0) + self.tolerance_w
                amperes = int(surplus // TENSION)
                courant = max(COURANT_MIN, min(self.courant_max, amperes))
                if amperes >= COURANT_MIN:
                    self._pas_assez = None
                    self._assez = self._assez or maintenant
                    voulu = en_charge or maintenant - self._assez >= DEMARRAGE
                    phase = "soleil" if voulu else self.phase or "attente"
                else:
                    self._assez = None
                    self._pas_assez = self._pas_assez or maintenant
                    voulu = en_charge and maintenant - self._pas_assez < PAUSE
                    courant = COURANT_MIN
                    phase = "soleil" if voulu else "pause"
        if plafond is not None:
            courant = max(COURANT_MIN, min(courant, plafond))
        actions: list[tuple[str, object]] = []
        if voulu and courant != courant_actuel and borne["entites"].get("courant") and maintenant - self._dernier_reglage >= ENTRE_REGLAGES:
            actions.append(("courant", courant))
            self._dernier_reglage = maintenant
        if voulu != (en_charge if self._commande is None else self._commande):
            actions.append(("charge", voulu))
            self._commande = voulu
        return actions, self._avis(phase, mode, courant)
