"""Borne de recharge OCPP : reconnue dans Home Assistant, accord demandé quand la voiture est branchée
(notification Accepter / Refuser sur l'appli Home Assistant et Discord), charge lancée ou arrêtée."""

import asyncio
import json

import pytest

from app import borne, notifications


def _appareils(statut="Available", charge="off", puissance="0", unite="W"):
    return [
        {"id": "sensor.charger_status_connector", "nom": "Statut", "etat": statut, "attr": {}},
        {"id": "switch.charger_charge_control", "nom": "Charge control", "etat": charge, "attr": {}},
        {"id": "switch.charger_availability", "nom": "Disponible", "etat": "on", "attr": {}},
        {"id": "sensor.charger_power_active_import", "nom": "Puissance", "etat": puissance, "attr": {"unit_of_measurement": unite}},
        {"id": "sensor.charger_energy_session", "nom": "Session", "etat": "12.34", "attr": {"unit_of_measurement": "kWh"}},
        {"id": "number.charger_maximum_current", "nom": "Courant", "etat": "16", "attr": {}},
        {"id": "sensor.pixel_8_battery_level", "nom": "Téléphone", "etat": "80", "attr": {}},
    ]


def test_borne_reconnue():
    b = borne.borne(_appareils("Charging", "on", "7200"))
    assert b["libelle"] == "En charge" and b["en_charge"] and b["kw"] == 7.2 and b["session_kwh"] == 12.34
    assert b["entites"]["controle"] == "switch.charger_charge_control" and b["courant_max"] == 16
    assert borne.borne(_appareils("Charging", puissance="3.7", unite="kW"))["kw"] == 3.7
    assert borne.borne([{"id": "sensor.pixel_8_battery_level", "etat": "80"}]) is None
    # autre nommage : le capteur dont la valeur est un statut OCPP
    assert borne.borne([{"id": "sensor.wallbox_etat", "etat": "Preparing"}])["libelle"] == "Voiture branchée"


def test_demandes():
    d = borne.Demandes()
    assert d.observer("Available") is None  # premier statut vu au démarrage : rien
    nouvelle = d.observer("Preparing")
    assert nouvelle and nouvelle["raison"] == "branchee" and nouvelle["etat"] == "attente"
    assert d.observer("Preparing") is None
    d.decider(nouvelle["id"], True, "bastien")
    with pytest.raises(ValueError, match="Déjà acceptée par bastien"):
        d.decider(nouvelle["id"], False)
    assert d.observer("Charging") is None  # charge acceptée : pas redemandée
    # charge démarrée toute seule (charge libre), sans accord : demande quand même
    e = borne.Demandes()
    e.observer("Available")
    e._acceptee_a = 0
    assert e.observer("Charging")["raison"] == "demarree"
    # débranchée avant la réponse : annulée ; expirée sans réponse
    f = borne.Demandes(delai=0)
    f.observer("Available")
    g = f.observer("Preparing")
    with pytest.raises(ValueError, match="expirée"):
        f.decider(g["id"], True)
    h = borne.Demandes()
    h.observer("Available")
    i = h.observer("Preparing")
    h.observer("Available")
    assert h.actuelle()["etat"] == "annulee"
    with pytest.raises(ValueError):
        h.decider(i["id"], True)


def test_commande():
    assert borne.commande(borne.borne(_appareils("Preparing")), True) == ("switch", "turn_on", {"entity_id": "switch.charger_charge_control"})
    assert borne.commande(borne.borne(_appareils("Charging", "on")), False) == ("switch", "turn_off", {"entity_id": "switch.charger_charge_control"})
    assert borne.commande(borne.borne(_appareils("Charging", "on")), True) is None
    assert borne.commande(borne.borne(_appareils("Preparing")), False) is None
    with pytest.raises(ValueError):
        borne.commande(None, True)
    with pytest.raises(ValueError, match="Charge control"):
        borne.commande(borne.borne([{"id": "sensor.charger_status_connector", "etat": "Preparing"}]), True)
    assert borne.BOUTON.match("charge:oui:0a1b2c3d") and not borne.BOUTON.match("charge:oui:0a1b; rm")


def test_notification_avec_boutons(monkeypatch):
    monkeypatch.setenv("HA_URL", "http://ha:8123")
    monkeypatch.setenv("HA_TOKEN", "t")
    boutons = [{"id": "charge:oui:0a1b2c3d", "titre": "✅ Accepter"}, {"id": "charge:non:0a1b2c3d", "titre": "❌ Refuser"}]
    r = notifications.requete("ha:mobile_app_pixel_8", "🔌 Voiture branchée", "Accepter ?", "", boutons, "beta-borne")
    corps = json.loads(r.data)
    assert r.full_url.endswith("/api/services/notify/mobile_app_pixel_8")
    assert corps["data"]["actions"] == [{"action": "charge:oui:0a1b2c3d", "title": "✅ Accepter"}, {"action": "charge:non:0a1b2c3d", "title": "❌ Refuser"}]
    assert corps["data"]["tag"] == "beta-borne"
    assert json.loads(notifications.requete("discord-bot", "t", "m", "", boutons).data)["boutons"] == boutons
    assert "boutons" not in json.loads(notifications.requete("discord-bot", "t", "m").data)


def test_accord_de_charge_de_bout_en_bout(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app import main
    from app.routeur import Routeur
    from app.settings import Settings

    monkeypatch.setenv("BETA_TOKEN", "secret")
    monkeypatch.setenv("BETA_CONFIG", str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ALERTES", "non")
    envoyes, effaces = [], []
    monkeypatch.setattr(notifications, "envoyer", lambda titre, message, **k: envoyes.append((titre, k)))
    monkeypatch.setattr(notifications, "effacer", lambda etiquette: effaces.append(etiquette))

    class HA:
        services = []

        async def maison(self, motif_voiture="fordpass"):
            return {"appareils": _appareils(), "appareils_ha": {}, "personnes": [], "voiture": [], "domicile": None, "meteo": None}

        async def service(self, domaine, service, donnees):
            HA.services.append((domaine, service, donnees))

    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        main.etat["routeur"] = Routeur(Settings(), HA(), None, None, extras=main._commandes_beta)
        main._maison_cache["valeur"] = None
        main._charges.__init__()
        main._flux["vivant"] = True
        assert c.get("/v1/maison/etat").json()["borne"]["libelle"] == "Libre"
        # la voiture est branchée : statut « Preparing » arrive par le flux de Home Assistant
        main._changement({"entity_id": "sensor.charger_status_connector", "state": "Preparing", "attributes": {}})
        titre, k = envoyes[-1]
        assert titre == "🔌 Voiture branchée" and [b["titre"] for b in k["boutons"]] == ["✅ Accepter", "❌ Refuser"]
        oui = k["boutons"][0]["id"]
        assert c.get("/v1/maison/etat").json()["borne"]["demande"]["etat"] == "attente"
        # « Accepter » sur Discord (le bot appelle /v1/bouton)
        r = c.post("/v1/bouton", json={"id": oui, "par": "bastien"}).json()
        assert r["texte"].startswith("✅ Charge acceptée par bastien")
        assert HA.services[-1] == ("switch", "turn_on", {"entity_id": "switch.charger_charge_control"})
        assert effaces == ["beta-borne"]
        # le même bouton touché ensuite sur le téléphone : déjà décidé
        assert c.post("/v1/bouton", json={"id": oui}).status_code == 409
        assert c.post("/v1/bouton", json={"id": "autre:chose"}).status_code == 404
        # depuis la page : arrêter la charge
        main._changement({"entity_id": "sensor.charger_status_connector", "state": "Charging", "attributes": {}})
        assert len(envoyes) == 1  # charge acceptée : pas de nouvelle demande
        assert c.post("/v1/borne", json={"action": "arreter"}).json()["texte"] == "Charge arrêtée"
        assert HA.services[-1][1] == "turn_off"
        # nouveau branchement, refusé depuis l'appli Home Assistant (événement mobile_app_notification_action)
        main._changement({"entity_id": "sensor.charger_status_connector", "state": "Available", "attributes": {}})
        main._changement({"entity_id": "sensor.charger_status_connector", "state": "Preparing", "attributes": {}})
        non = envoyes[-1][1]["boutons"][1]["id"]
        nb = len(HA.services)

        async def toucher_dans_l_appli():
            main._action_ha(non)
            await asyncio.sleep(0.05)
        asyncio.run(toucher_dans_l_appli())
        assert main._charges.actuelle()["etat"] == "refusee" and main._charges.actuelle()["par"] == "l'appli Home Assistant"
        assert len(HA.services) == nb  # voiture pas en charge : rien à arrêter
        main._flux["vivant"] = False
