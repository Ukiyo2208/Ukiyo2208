"""Serveur OCPP 1.6 de Bêta : la borne de recharge se connecte directement à Bêta, sans Home Assistant.

Tant que la borne est réglée sur Home Assistant, ce serveur attend sans rien faire. Pour basculer, on change
dans la borne l'adresse du « serveur OCPP / Central System » : ws://IP_DU_NAS:9100/NOM_DE_LA_BORNE
(une borne ne parle qu'à un seul serveur à la fois). Seules les bornes du réseau de la maison sont acceptées.

Ce que Bêta sait faire avec : lire l'état, la puissance et l'énergie, démarrer et arrêter une charge,
limiter le courant (profil de charge en ampères) et rendre la borne indisponible.
"""

from __future__ import annotations

import asyncio
import ipaddress
import itertools
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import websockets
from ocpp.routing import after, on
from ocpp.v16 import ChargePoint, call, call_result
from ocpp.v16.enums import (Action, AuthorizationStatus, AvailabilityType, ChargingProfileKindType, ChargingProfilePurposeType,
                            ChargingRateUnitType, DataTransferStatus, RegistrationStatus)

log = logging.getLogger("beta.ocpp")

INTERVALLE = 60  # battement de cœur demandé à la borne (s)
COURANT_MIN = 6  # en dessous, la norme IEC 61851 ne permet pas de charger


def _maintenant() -> str:
    return datetime.now(timezone.utc).isoformat()


def lire_mesures(meter_value: list[dict]) -> dict[str, float]:
    """Les valeurs utiles d'un MeterValues : énergie (Wh), puissance (W), courant (A), tension (V), batterie (%)."""
    sortie: dict[str, float] = {}
    for mv in meter_value or []:
        for sv in mv.get("sampled_value") or mv.get("sampledValue") or []:
            mesure = sv.get("measurand") or "Energy.Active.Import.Register"
            phase = sv.get("phase")
            try:
                v = float(sv.get("value"))
            except (TypeError, ValueError):
                continue
            unite = (sv.get("unit") or "").lower()
            if unite in ("kwh", "kw"):
                v *= 1000
            cle = {"Energy.Active.Import.Register": "energie_wh", "Power.Active.Import": "puissance_w",
                   "Current.Import": "courant_a", "Voltage": "tension_v", "SoC": "batterie"}.get(mesure)
            if not cle:
                continue
            if cle == "courant_a" and phase:  # trois phases : on garde la plus chargée
                sortie[cle] = max(sortie.get(cle, 0.0), v)
            elif cle == "tension_v" and phase and cle in sortie:
                continue
            else:
                sortie[cle] = v
    return sortie


class Borne(ChargePoint):
    def __init__(self, ident: str, connexion, serveur: "ServeurOCPP"):
        super().__init__(ident, connexion, response_timeout=20)
        self.serveur = serveur
        self.etat: dict[str, Any] = {"id": ident, "connectee": True, "statut": "Inconnu", "erreur": "NoError", "transaction": None,
                                     "energie_debut_wh": None, "vue": time.time()}

    def _vu(self, **maj) -> None:
        self.etat.update(maj, vue=time.time())

    # ---------------- messages de la borne
    @on(Action.boot_notification)
    async def on_boot(self, charge_point_vendor: str, charge_point_model: str, **extra):
        self._vu(fabricant=charge_point_vendor, modele=charge_point_model, firmware=extra.get("firmware_version"),
                 serie=extra.get("charge_point_serial_number"))
        log.info("Borne %s connectée : %s %s", self.id, charge_point_vendor, charge_point_model)
        return call_result.BootNotification(current_time=_maintenant(), interval=INTERVALLE, status=RegistrationStatus.accepted)

    @after(Action.boot_notification)
    async def apres_boot(self, **_):
        """Demande à la borne d'envoyer énergie, puissance et courant toutes les 30 s (par défaut,
        beaucoup de bornes, dont les Schneider, n'envoient que l'énergie)."""
        self._reglage = asyncio.ensure_future(self.regler_mesures())  # référence gardée jusqu'à la fin

    async def regler_mesures(self) -> None:
        for cle, valeur in (("MeterValuesSampledData", "Energy.Active.Import.Register,Power.Active.Import,Current.Import"),
                            ("MeterValueSampleInterval", "30")):
            try:
                r = await asyncio.wait_for(self.call(call.ChangeConfiguration(key=cle, value=valeur)), 20)
                self.etat.setdefault("reglages", {})[cle] = r.status
            except Exception as e:  # noqa: BLE001 : réglage facultatif, la borne peut refuser
                log.info("Borne %s : réglage %s non appliqué (%s)", self.id, cle, e)

    @on(Action.heartbeat)
    async def on_heartbeat(self):
        self._vu()
        return call_result.Heartbeat(current_time=_maintenant())

    @on(Action.status_notification)
    async def on_statut(self, connector_id: int, error_code: str, status: str, **extra):
        if connector_id in (0, 1):
            self._vu(statut=status, erreur=error_code, info=extra.get("info"))
        return call_result.StatusNotification()

    @on(Action.authorize)
    async def on_authorize(self, id_tag: str):
        self._vu(badge=id_tag)
        return call_result.Authorize(id_tag_info={"status": AuthorizationStatus.accepted})

    @on(Action.start_transaction)
    async def on_start(self, connector_id: int, id_tag: str, meter_start: int, timestamp: str, **extra):
        tx = self.serveur.nouvelle_transaction()
        self._vu(transaction=tx, energie_debut_wh=meter_start, energie_wh=meter_start, debut=timestamp, badge=id_tag)
        return call_result.StartTransaction(transaction_id=tx, id_tag_info={"status": AuthorizationStatus.accepted})

    @on(Action.stop_transaction)
    async def on_stop(self, meter_stop: int, timestamp: str, transaction_id: int, **extra):
        debut = self.etat.get("energie_debut_wh")
        self._vu(transaction=None, energie_wh=meter_stop, derniere_session_kwh=round((meter_stop - debut) / 1000, 2) if debut is not None else None,
                 puissance_w=0)
        return call_result.StopTransaction(id_tag_info={"status": AuthorizationStatus.accepted})

    @on(Action.meter_values)
    async def on_mesures(self, connector_id: int, meter_value: list, **extra):
        self._vu(**lire_mesures(meter_value))
        return call_result.MeterValues()

    @on(Action.data_transfer)
    async def on_data_transfer(self, vendor_id: str, **extra):
        return call_result.DataTransfer(status=DataTransferStatus.accepted)

    @on(Action.firmware_status_notification)
    async def on_firmware(self, status: str):
        return call_result.FirmwareStatusNotification()

    @on(Action.diagnostics_status_notification)
    async def on_diagnostics(self, status: str):
        return call_result.DiagnosticsStatusNotification()

    @on(Action.security_event_notification)
    async def on_securite(self, type: str, timestamp: str, **extra):
        return call_result.SecurityEventNotification()

    # ---------------- commandes de Bêta
    async def demarrer(self) -> str:
        r = await self.call(call.RemoteStartTransaction(id_tag="beta", connector_id=1))
        return r.status

    async def arreter(self) -> str:
        tx = self.etat.get("transaction")
        if tx is None:
            return "Rejected"
        r = await self.call(call.RemoteStopTransaction(transaction_id=tx))
        return r.status

    async def limiter(self, amperes: int) -> str:
        profil = {"charging_profile_id": 1, "stack_level": 0,
                  "charging_profile_purpose": ChargingProfilePurposeType.tx_default_profile,
                  "charging_profile_kind": ChargingProfileKindType.relative,
                  "charging_schedule": {"charging_rate_unit": ChargingRateUnitType.amps,
                                        "charging_schedule_period": [{"start_period": 0, "limit": float(amperes)}]}}
        r = await self.call(call.SetChargingProfile(connector_id=0, cs_charging_profiles=profil))
        if r.status == "Accepted":
            self._vu(limite_a=amperes)
        return r.status

    async def disponible(self, oui: bool) -> str:
        r = await self.call(call.ChangeAvailability(connector_id=0, type=AvailabilityType.operative if oui else AvailabilityType.inoperative))
        return r.status


class ServeurOCPP:
    def __init__(self, port: int, fichier: Path | None = None, courant_max: int = 32):
        self.port, self.fichier, self.courant_max = port, fichier, courant_max
        self.bornes: dict[str, Borne] = {}
        self._serveur = None
        depart = 1
        if fichier:
            try:
                depart = int(json.loads(Path(fichier).read_text()).get("transaction", 0)) + 1
            except (OSError, ValueError):
                pass
        self._compteur = itertools.count(depart)

    def nouvelle_transaction(self) -> int:
        tx = next(self._compteur)
        if self.fichier:
            try:
                Path(self.fichier).write_text(json.dumps({"transaction": tx}))
            except OSError:
                pass
        return tx

    @staticmethod
    def _locale(adresse) -> bool:
        try:
            ip = ipaddress.ip_address((adresse or ("",))[0])
        except ValueError:
            return False
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_private or ip.is_loopback

    async def _accueillir(self, connexion) -> None:
        if not self._locale(connexion.remote_address):
            log.warning("Connexion OCPP refusée depuis %s (hors du réseau de la maison)", connexion.remote_address)
            await connexion.close(1008, "Réseau local seulement")
            return
        if connexion.subprotocol != "ocpp1.6":
            await connexion.close(1002, "OCPP 1.6 attendu")
            return
        ident = connexion.request.path.rstrip("/").rsplit("/", 1)[-1] or "borne"
        borne = Borne(ident, connexion, self)
        self.bornes[ident] = borne
        try:
            await borne.start()
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            borne.etat["connectee"] = False
            log.info("Borne %s déconnectée", ident)

    async def demarrer(self) -> None:
        self._serveur = await websockets.serve(self._accueillir, "0.0.0.0", self.port, subprotocols=["ocpp1.6"])
        log.info("Serveur OCPP prêt sur le port %s (ws://IP_DU_NAS:%s/NOM_DE_LA_BORNE)", self.port, self.port)

    async def arreter(self) -> None:
        if self._serveur:
            self._serveur.close()
            await self._serveur.wait_closed()

    def borne(self, ident: str | None = None) -> Borne | None:
        actives = [b for b in self.bornes.values() if b.etat.get("connectee")]
        if ident:
            return next((b for b in actives if b.id == ident), None)
        return actives[0] if actives else None

    def etat(self) -> list[dict]:
        return [dict(b.etat) for b in self.bornes.values()]


async def attendre(coro, delai: float = 25) -> str:
    try:
        return await asyncio.wait_for(coro, delai)
    except asyncio.TimeoutError:
        return "Timeout"
