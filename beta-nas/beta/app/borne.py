"""Borne de recharge (intégration OCPP de Home Assistant) : état dans Bêta home et accord avant chaque charge.

Quand la voiture est branchée (statut OCPP « Preparing »), Bêta envoie une notification avec deux boutons,
« Accepter » et « Refuser », sur l'appli Home Assistant du téléphone et sur Discord (et un bouton sur la page).
Accepter lance la charge à distance (interrupteur « Charge control » de l'intégration OCPP → RemoteStartTransaction).
Si la borne démarre toute seule (charge libre), Bêta demande quand même : « Refuser » arrête la charge.

Entités reconnues (intégration github.com/lbbrhzn/ocpp, identifiant de borne « charger » par défaut) :
  sensor.<borne>_status_connector       Available, Preparing, Charging, SuspendedEV, Finishing…
  switch.<borne>_charge_control         marche/arrêt de la charge
  sensor.<borne>_power_active_import    puissance (W ou kW)
  sensor.<borne>_energy_session         énergie de la charge en cours (kWh)
  number.<borne>_maximum_current        courant maximum (A)
BORNE_MOTIF (.env) : les mots qui reconnaissent la borne dans les identifiants (par défaut charger, borne, wallbox,
ocpp, evse)."""

from __future__ import annotations

import re
import secrets
import time

STATUTS = {"available": "Libre", "preparing": "Voiture branchée", "charging": "En charge", "suspendedev": "En pause (voiture)",
           "suspendedevse": "En pause (borne)", "finishing": "Charge terminée", "reserved": "Réservée",
           "unavailable": "Indisponible", "faulted": "En défaut"}
ROLES = (  # (rôle, domaines, motif dans l'identifiant)
    ("statut", ("sensor",), r"status_connector|connector_status"),
    ("controle", ("switch",), r"charge_control"),
    ("disponible", ("switch",), r"availability"),
    ("puissance", ("sensor",), r"power_active_import"),
    ("session", ("sensor",), r"energy_session|energy_active_import_session"),
    ("courant", ("number",), r"maximum_current"),
)
DELAI = 30 * 60  # secondes pour répondre ; ensuite la demande expire (rien n'est lancé)
MOTIF = "charger|borne|wallbox|ocpp|evse"


def _nombre(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def borne(appareils: list[dict], motif: str = MOTIF) -> dict | None:
    """La borne : statut (texte OCPP et libellé), puissance en kW, énergie de la session, entités utiles. None sans borne."""
    try:
        reconnait = re.compile(motif or MOTIF, re.IGNORECASE)
    except re.error:
        reconnait = re.compile(MOTIF, re.IGNORECASE)
    candidats = [a for a in appareils if reconnait.search(a["id"])]
    champs = {}
    for role, domaines, m in ROLES:
        e = next((a for a in candidats if a["id"].split(".", 1)[0] in domaines and re.search(m, a["id"])), None)
        if e:
            champs[role] = e
    if "statut" not in champs:  # autre nommage : un capteur dont la valeur est un statut OCPP
        e = next((a for a in candidats if a["id"].startswith("sensor.") and str(a.get("etat", "")).lower() in STATUTS), None)
        if e:
            champs["statut"] = e
    if "statut" not in champs:
        return None
    statut = str(champs["statut"].get("etat") or "")
    puissance = _nombre(champs.get("puissance", {}).get("etat"))
    if puissance is not None and (champs["puissance"].get("attr") or {}).get("unit_of_measurement", "W") == "W":
        puissance /= 1000
    return {
        "statut": statut, "libelle": STATUTS.get(statut.lower(), statut or "Inconnu"),
        "en_charge": statut.lower() == "charging", "branchee": statut.lower() in ("preparing", "charging", "suspendedev", "suspendedevse", "finishing"),
        "kw": round(puissance, 1) if puissance is not None else None,
        "session_kwh": _nombre(champs.get("session", {}).get("etat")),
        "courant_max": _nombre(champs.get("courant", {}).get("etat")),
        "entites": {r: e["id"] for r, e in champs.items()},
    }


class Demandes:
    """Les demandes d'accord de charge : une à la fois, valable DELAI secondes, décidée une seule fois."""

    def __init__(self, delai: float = DELAI):
        self.delai = delai
        self.demande: dict | None = None
        self._statut: str | None = None
        self._acceptee_a = 0.0

    def actuelle(self) -> dict | None:
        d = self.demande
        if d and d["etat"] == "attente" and time.time() - d["debut"] > self.delai:
            d["etat"] = "expiree"
        return d

    def observer(self, statut: str) -> dict | None:
        """Nouveau statut de la borne. Renvoie une nouvelle demande à envoyer, ou None.
        Le tout premier statut vu (démarrage de Bêta) ne déclenche rien."""
        statut = (statut or "").lower()
        avant, self._statut = self._statut, statut
        if avant is None or statut == avant:
            return None
        en_attente = (self.actuelle() or {}).get("etat") == "attente"
        if statut == "preparing" and not en_attente:
            return self._nouvelle("branchee")
        if statut == "charging" and not en_attente and time.time() - self._acceptee_a > self.delai:
            return self._nouvelle("demarree")  # la borne a démarré sans accord : on demande s'il faut laisser charger
        if statut in ("available", "unavailable", "faulted") and en_attente:
            self.demande["etat"] = "annulee"  # voiture débranchée avant la réponse
        return None

    def _nouvelle(self, raison: str) -> dict:
        self.demande = {"id": secrets.token_hex(4), "raison": raison, "debut": time.time(), "etat": "attente", "par": ""}
        return self.demande

    def decider(self, ident: str, accepter: bool, par: str = "") -> dict:
        d = self.actuelle()
        if not d or d["id"] != ident:
            raise ValueError("Cette demande de charge n'existe plus")
        if d["etat"] != "attente":
            raise ValueError({"acceptee": f"Déjà acceptée{' par ' + d['par'] if d['par'] else ''}",
                              "refusee": f"Déjà refusée{' par ' + d['par'] if d['par'] else ''}",
                              "expiree": "Demande expirée (pas de réponse à temps)",
                              "annulee": "La voiture a été débranchée"}.get(d["etat"], "Demande close"))
        d.update(etat="acceptee" if accepter else "refusee", par=(par or "")[:40], decision=time.time())
        if accepter:
            self._acceptee_a = time.time()
        return d

    def manuelle(self, accepter: bool, par: str = "") -> None:
        """Démarrer ou arrêter depuis la page : ferme la demande en cours, et un démarrage voulu n'est pas redemandé."""
        if (self.actuelle() or {}).get("etat") == "attente":
            self.demande.update(etat="acceptee" if accepter else "refusee", par=par, decision=time.time())
        if accepter:
            self._acceptee_a = time.time()


def commande(b: dict | None, accepter: bool) -> tuple[str, str, dict] | None:
    """Le service Home Assistant à appeler : accepter → lancer la charge (si elle ne tourne pas),
    refuser → l'arrêter (si elle tourne). None : rien à faire."""
    if not b:
        raise ValueError("Aucune borne de recharge dans Home Assistant")
    controle = b["entites"].get("controle")
    if not controle:
        raise ValueError("La borne n'a pas d'interrupteur « Charge control » (intégration OCPP) : impossible de la piloter")
    if accepter and not b["en_charge"]:
        return "switch", "turn_on", {"entity_id": controle}
    if not accepter and (b["en_charge"] or b["statut"].lower() in ("suspendedev", "suspendedevse")):
        return "switch", "turn_off", {"entity_id": controle}
    return None


BOUTON = re.compile(r"^charge:(oui|non):([0-9a-f]{8})$")
