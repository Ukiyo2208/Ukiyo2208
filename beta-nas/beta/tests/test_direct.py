"""Marques pilotées en direct, sans Home Assistant (page /dev), et Mammouth AI."""

import asyncio
import json

import httpx
import pytest

from app import direct, mammouth


def _pilotes(tmp_path, gestion):
    p = direct.Pilotes(tmp_path / "connexions.json")
    p.http = httpx.AsyncClient(transport=httpx.MockTransport(gestion))
    p.web = httpx.AsyncClient(transport=httpx.MockTransport(gestion))
    return p


def test_les_secrets_restent_sur_le_nas(tmp_path):
    p = direct.Pilotes(tmp_path / "c.json")
    p.regler("reolink", {"ip": "192.168.1.30", "utilisateur": "beta", "mot_de_passe": "s3cret", "inconnu": "x"})
    cat = json.dumps(p.catalogue())
    assert "s3cret" not in cat and "192.168.1.30" in cat and "inconnu" not in p.connexions.lire("reolink")
    p.regler("reolink", {"mot_de_passe": ""})  # vide : garde l'ancien
    assert p.connexions.lire("reolink")["mot_de_passe"] == "s3cret"
    p.regler("reolink", {"mot_de_passe": "-"})  # « - » : efface
    assert "mot_de_passe" not in direct.Connexions(tmp_path / "c.json").lire("reolink")
    assert (tmp_path / "c.json").stat().st_mode & 0o077 == 0


def test_hue_association_lecture_et_commande(tmp_path):
    vu = []

    def gestion(req):
        vu.append((req.method, req.url.path, req.content))
        if req.url.path == "/api" and req.method == "POST":
            return httpx.Response(200, json=[{"success": {"username": "cleHue"}}])
        if req.url.path.endswith("/lights"):
            return httpx.Response(200, json={"1": {"name": "Salon", "type": "Extended color light",
                                                   "state": {"on": True, "bri": 127, "ct": 366, "xy": [0.4, 0.4], "reachable": True}}})
        return httpx.Response(200, json=[{"success": {}}])

    p = _pilotes(tmp_path, gestion)
    p.regler("hue", {"ip": "192.168.1.20"})
    asyncio.run(p.associer("hue", {}))
    assert p.connexions.lire("hue")["cle"] == "cleHue"
    (a,) = asyncio.run(p.appareils("hue"))
    ctl = {c["id"]: c for c in a["controles"]}
    assert ctl["on"]["valeur"] is True and ctl["luminosite"]["valeur"] == 50 and ctl["temperature"]["valeur"] == 2732
    asyncio.run(p.commander("hue", "1", "luminosite", 100))
    assert vu[-1][1] == "/api/cleHue/lights/1/state" and json.loads(vu[-1][2]) == {"on": True, "bri": 254}
    with pytest.raises(direct.ErreurPilote, match="entre"):
        asyncio.run(p.commander("hue", "1", "luminosite", 500))
    with pytest.raises(direct.ErreurPilote, match="jamais"):  # un contrôle en lecture ne se commande pas
        asyncio.run(p.commander("hue", "1", "joignable", False))


def test_elgato_plusieurs_lampes_une_par_ligne(tmp_path):
    vu = []

    def gestion(req):
        ip = req.url.host
        vu.append((req.method, ip, req.content))
        if ip == "192.168.68.52":
            raise httpx.ConnectError("injoignable")
        if req.url.path.endswith("/accessory-info"):
            return httpx.Response(200, json={"displayName": f"Lampe {ip[-2:]}", "productName": "Elgato Key Light"})
        if req.method == "GET" and ip == "192.168.68.51":  # Light Strip : couleur, pas de blanc
            return httpx.Response(200, json={"lights": [{"on": 0, "brightness": 40, "hue": 120.0, "saturation": 100.0}]})
        return httpx.Response(200, json={"lights": [{"on": 1, "brightness": 60, "temperature": 222}]})

    p = _pilotes(tmp_path, gestion)
    p.regler("elgato", {"ips": "192.168.68.50\n192.168.68.51, 192.168.68.52\n"})
    a, b, c = asyncio.run(p.appareils("elgato"))
    assert [x["nom"] for x in (a, b)] == ["Lampe 50", "Lampe 51"] and c["hors_ligne"]
    assert {x["id"] for x in a["controles"]} == {"on", "luminosite", "temperature"}
    assert {x["id"]: x["valeur"] for x in b["controles"]}["couleur"] == "#00ff00"
    asyncio.run(p.commander("elgato", "192.168.68.51", "couleur", "#ff0000"))
    assert vu[-1][1] == "192.168.68.51" and json.loads(vu[-1][2])["lights"][0] == {"on": 1, "hue": 0, "saturation": 100}
    with pytest.raises(direct.ErreurPilote):
        asyncio.run(p.commander("elgato", "10.0.0.9", "on", True))  # IP non réglée : refusée


def test_jamais_garage_portail_serrure(tmp_path):
    envoye = []

    def gestion(req):
        if req.url.path.endswith("/setup/devices"):
            return httpx.Response(200, json=[
                {"deviceURL": "io://1/garage", "label": "Porte garage", "definition": {"uiClass": "GarageDoor",
                 "commands": [{"commandName": "open"}, {"commandName": "close"}]}, "states": [{"name": "core:OpenClosedState", "value": "closed"}]},
                {"deviceURL": "io://1/volet", "label": "Volet salon", "definition": {"uiClass": "RollerShutter",
                 "commands": [{"commandName": "open"}, {"commandName": "close"}, {"commandName": "setClosure"}]},
                 "states": [{"name": "core:ClosureState", "value": 30}]},
            ])
        envoye.append(json.loads(req.content))
        return httpx.Response(200, json={"execId": "x"})

    p = _pilotes(tmp_path, gestion)
    p.regler("somfy", {"adresse": "gateway-1234-5678-9012.local", "jeton": "j"})
    garage, volet = asyncio.run(p.appareils("somfy"))
    assert all(c["type"] == "lecture" for c in garage["controles"])
    assert {c["id"]: c["valeur"] for c in volet["controles"]}["ouverture"] == 70
    with pytest.raises(direct.ErreurPilote):
        asyncio.run(p.commander("somfy", "io://1/garage", "mouvement", "open"))
    asyncio.run(p.commander("somfy", "io://1/volet", "ouverture", 100))
    assert envoye == [{"label": "Bêta", "actions": [{"deviceURL": "io://1/volet", "commands": [{"name": "setClosure", "parameters": [0]}]}]}]
    # une caméra « du garage » garde son projecteur ; une prise nommée « portail » non
    assert not direct.bloque("caméra", "Caméra garage") and direct.bloque("OnOff", "Portail") and direct.bloque("lock", "Entrée")


def test_matter_serrure_en_lecture_seule():
    n = {"node_id": 7, "available": True, "attributes": {
        "0/40/5": "Entrée", "1/257/0": 1, "2/6/0": True, "2/8/0": 254, "3/1026/0": 2150}}
    a = direct.Matter.decrire(n)
    assert all(c["type"] == "lecture" for c in a["controles"])  # un appareil avec une serrure : tout en lecture
    lampe = direct.Matter.decrire({"node_id": 8, "available": True, "attributes": {"0/40/3": "Ampoule", "1/6/0": False, "1/8/0": 127}})
    ctl = {c["id"]: c for c in lampe["controles"]}
    assert ctl["1/on"]["type"] == "bascule" and ctl["1/niveau"]["valeur"] == 50


def test_matter_serveur_de_beta_et_appairage(monkeypatch):
    """Sans adresse, Bêta prend son propre serveur Matter (MATTER_URL) ; « Associer » envoie le code de partage."""
    import json as json_

    import websockets

    recu = []

    async def serveur(ws):
        await ws.send(json_.dumps({"fabric_id": 1, "schema_version": 11}))
        async for brut in ws:
            m = json_.loads(brut)
            recu.append(m)
            await ws.send(json_.dumps({"message_id": m["message_id"], "result": {"node_id": 35}}))

    async def scenario():
        async with websockets.serve(serveur, "127.0.0.1", 0) as srv:
            port = srv.sockets[0].getsockname()[1]
            monkeypatch.setenv("MATTER_URL", f"ws://127.0.0.1:{port}/ws")
            m = direct.Matter({}, None, None, {})
            assert m.configure
            assert await m.associer({"pin": "3497-011-2332"}) == {}
            with pytest.raises(direct.ErreurPilote):
                await m.associer({"pin": "1234"})
        monkeypatch.delenv("MATTER_URL")
        assert not direct.Matter({}, None, None, {}).configure

    asyncio.run(scenario())
    assert recu == [{"message_id": recu[0]["message_id"], "command": "commission_with_code",
                     "args": {"code": "34970112332", "network_only": True}}]
    assert direct.Matter.code_appairage("MT:Y.K9042C00KA0648G00") == "MT:Y.K9042C00KA0648G00"


def test_smartthings_lit_et_bloque_les_serrures(tmp_path):
    def gestion(req):
        if req.url.path == "/v1/devices":
            return httpx.Response(200, json={"items": [
                {"deviceId": "a", "label": "Lave-linge", "components": [{"id": "main", "capabilities": [{"id": "switch"}, {"id": "washerOperatingState"}]}]},
                {"deviceId": "b", "label": "Serrure", "components": [{"id": "main", "capabilities": [{"id": "lock"}, {"id": "switch"}]}]}]})
        if req.url.path.endswith("/status"):
            return httpx.Response(200, json={"components": {"main": {"switch": {"switch": {"value": "on"}},
                                                                     "washerOperatingState": {"machineState": {"value": "run"}}}}})
        return httpx.Response(200, json={})

    p = _pilotes(tmp_path, gestion)
    p.regler("smartthings", {"jeton": "t"})
    linge, serrure = asyncio.run(p.appareils("smartthings"))
    assert {c["id"]: c["valeur"] for c in linge["controles"]} == {"on": True, "washerOperatingState": "run"}
    assert all(c["type"] == "lecture" for c in serrure["controles"])
    with pytest.raises(direct.ErreurPilote, match="jamais"):
        asyncio.run(p.commander("smartthings", "b", "on", False))


def test_onkyo_wol_philips():
    pq = direct.Onkyo.paquet("PWR01")
    assert pq.startswith(b"ISCP\x00\x00\x00\x10") and pq.endswith(b"!1PWR01\r")
    assert direct.Onkyo.lire_reponses(b"ISCP...!1PWR01\x1a\r\nISCP...!1MVL2A\x1a") == {"PWR": "01", "MVL": "2A"}
    assert direct.paquet_magique("AA:BB:CC:DD:EE:FF") == b"\xff" * 6 + bytes.fromhex("aabbccddeeff") * 16
    with pytest.raises(direct.ErreurPilote):
        direct.paquet_magique("pas une mac")
    assert direct.signature_philips(123, "4567") == direct.signature_philips("123", "4567")
    assert direct._hex_vers_xy("#ffffff") == pytest.approx([0.3227, 0.329], abs=1e-3)


def test_enphase_production_et_consommation(tmp_path):
    def gestion(req):
        if req.url.path == "/production.json":
            assert req.headers["authorization"] == "Bearer jeton"
            return httpx.Response(200, json={"production": [{"type": "inverters", "wNow": 2100},
                                                            {"type": "eim", "measurementType": "production", "wNow": 2150, "whToday": 8400}],
                                             "consumption": [{"type": "eim", "measurementType": "total-consumption", "wNow": 900},
                                                             {"type": "eim", "measurementType": "net-consumption", "wNow": -1250}]})
        return httpx.Response(200, json=[{"serialNumber": "12345678", "lastReportWatts": 210, "maxReportWatts": 300}])

    p = _pilotes(tmp_path, gestion)
    p.regler("enphase", {"ip": "192.168.1.40", "jeton": "jeton"})
    envoy, onduleur = asyncio.run(p.appareils("enphase"))
    assert {c["id"]: c["valeur"] for c in envoy["controles"]} == {"production": 2150, "production_jour": 8.4, "consommation": 900, "reseau": -1250}
    assert onduleur["nom"] == "Micro-onduleur 5678"


def test_api_direct_et_mammouth(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setenv("BETA_TOKEN", "secret")
    monkeypatch.setenv("BETA_CONFIG", str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ALERTES", "non")
    monkeypatch.setenv("MAMMOUTH_API_KEY", "")
    monkeypatch.setenv("BETA_DONNEES", str(tmp_path / "donnees"))
    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        main.etat.pop("direct", None)
        main.etat.pop("mammouth", None)
        assert c.get("/dev/").status_code == 200
        r = c.put("/v1/direct/wol", json={"valeurs": {"machines": "PC=AA:BB:CC:DD:EE:FF"}})
        assert r.status_code == 200
        r = c.get("/v1/direct/wol/appareils").json()
        assert r["erreur"] == "" and r["appareils"][0]["controles"][0]["id"] == "allumer"
        assert c.get("/v1/direct/hue/appareils").json()["erreur"].startswith("Pas encore réglé")
        assert c.get("/v1/direct/inconnue/appareils").status_code == 404
        assert c.get("/v1/mammouth").json()["configure"] is False
        assert c.post("/v1/mammouth/chat", json={"modele": "gpt-4.1", "messages": [{"role": "user", "content": "x"}]}).status_code == 502
    with TestClient(main.app, client=("8.8.8.8", 50000)) as c:  # de l'extérieur, avec le jeton : réglages refusés
        r = c.put("/v1/direct/wol", json={"valeurs": {"machines": ""}}, headers={"Authorization": "Bearer secret"})
        assert r.status_code == 403
        assert c.get("/v1/direct", headers={"Authorization": "Bearer secret"}).json()["modifiable"] is False


def test_mammouth_discussion():
    def gestion(req):
        assert req.headers["authorization"] == "Bearer cle"
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gpt-4.1"}, {"id": "claude-sonnet-4-5"}]})
        corps = json.loads(req.content)
        assert corps["messages"][0] == {"role": "system", "content": "court"} and corps["model"] == "gpt-4.1"
        return httpx.Response(200, json={"model": "gpt-4.1", "choices": [{"message": {"content": " Bonjour "}}], "usage": {"total_tokens": 9}})

    m = mammouth.Mammouth("cle")
    m._client = httpx.AsyncClient(transport=httpx.MockTransport(gestion))
    assert asyncio.run(m.modeles()) == ["claude-sonnet-4-5", "gpt-4.1"]
    r = asyncio.run(m.discuter("gpt-4.1", [{"role": "user", "content": "salut"}, {"role": "system", "content": "ignoré"}], "court"))
    assert r == {"texte": "Bonjour", "modele": "gpt-4.1", "jetons": 9}


def test_mylight_comme_home_assistant(tmp_path):
    vu = []

    def gestion(req):
        vu.append(req.url.path)
        q = dict(req.url.params)
        if req.url.path == "/api/auth":
            return httpx.Response(200, json={"status": "ok", "authToken": "T"} if q["password"] == "bon" else {"status": "error", "error": "invalid.credentials"})
        assert q["authToken"] == "T"
        reponses = {
            "/api/profile": {"status": "ok", "id": "1", "gridType": "1 phase"},
            "/api/devices": {"status": "ok", "devices": [{"id": "v1", "type": "vrt"}, {"id": "c1", "type": "cmp", "deviceTypeId": "asoka_electric_counter"},
                                                         {"id": "s1", "type": "sw"}]},
            "/api/states": {"status": "ok", "deviceStates": [{"deviceId": "c1", "state": "on", "sensorStates": [
                {"sensorId": "c1-p", "measure": {"type": "electric_power", "value": -850, "unit": "watt"}}]},
                {"deviceId": "s1", "state": "off", "sensorStates": []}]},
            "/api/rooms": {"status": "ok", "rooms": [{"id": "r", "name": "Garage", "type": "x", "devices": [{"device_id": "s1", "name": "Ballon", "ecnType": "", "type_id": ""}]}]},
            "/api/measures/total": {"status": "ok", "measure": {"values": [{"type": "produced_energy", "value": 36_000_000, "unit": "watt_second"}]}},
            "/api/device/switch": {"status": "ok", "state": "on"},
        }
        return httpx.Response(200, json=reponses[req.url.path])

    p = _pilotes(tmp_path, gestion)
    p.regler("mylight", {"email": "a@b.fr", "mot_de_passe": "faux"})
    with pytest.raises(direct.ErreurPilote, match="refuse"):
        asyncio.run(p.appareils("mylight"))
    p.regler("mylight", {"mot_de_passe": "bon"})
    install, compteur, ballon = asyncio.run(p.appareils("mylight"))
    assert install["controles"][0] == {**install["controles"][0], "id": "produced_energy", "valeur": 10.0, "unite": "kWh"}
    assert compteur["nom"].startswith("Compteur du réseau") and compteur["controles"][0]["valeur"] == -850
    assert ballon["nom"] == "Ballon" and ballon["controles"][0]["type"] == "bascule"
    asyncio.run(p.commander("mylight", "s1", "on", True))
    assert vu[-1] == "/api/device/switch"


def test_navimow_connexion_et_commande(tmp_path):
    envois = []

    def gestion(req):
        if req.url.path.endswith("/oauth/getAccessToken"):
            corps = dict(x.split("=") for x in req.content.decode().split("&"))
            envois.append(corps["grant_type"])
            return httpx.Response(200, json={"access_token": "A", "refresh_token": "R2", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer A"
        if req.url.path.endswith("/authList"):
            return httpx.Response(200, json={"code": 1, "data": {"payload": {"devices": [{"id": "m1", "name": "Tondeuse"}]}}})
        if req.url.path.endswith("/getVehicleStatus"):
            return httpx.Response(200, json={"code": 1, "data": {"payload": {"devices": [{"id": "m1", "vehicleState": "isDocked",
                                                                                           "capacityRemaining": [{"rawValue": 87}]}]}}})
        envois.append(json.loads(req.content)["commands"][0]["execution"])
        return httpx.Response(200, json={"code": 1, "data": {"payload": {"commands": [{"status": "SUCCESS"}]}}})

    p = _pilotes(tmp_path, gestion)
    lien = p.connexion("navimow", "http://192.168.1.10:8800/v1/direct/navimow/retour")
    etat = lien.split("state=")[1]
    assert "redirect_uri=http%3A%2F%2F192.168.1.10" in lien
    with pytest.raises(direct.ErreurPilote):
        asyncio.run(p.retour("navimow", "C", "mauvais"))
    p.connexion("navimow", "http://192.168.1.10:8800/v1/direct/navimow/retour")
    etat = p._caches["navimow"]["oauth"]["etat"]
    asyncio.run(p.retour("navimow", "C", etat))
    assert p.connexions.lire("navimow")["rafraichir"] == "R2" and envois == ["authorization_code"]
    (t,) = asyncio.run(p.appareils("navimow"))
    assert {c["id"]: c["valeur"] for c in t["controles"]}["batterie"] == 87
    asyncio.run(p.commander("navimow", "m1", "action", "Retour à la base"))
    assert envois[-1] == {"command": "action.devices.commands.Dock", "params": None}


def test_smartthings_jeton_renouvele_et_clim(tmp_path):
    jetons = []

    def gestion(req):
        if req.url.path == "/oauth/token":
            jetons.append(req.content.decode())
            return httpx.Response(200, json={"access_token": "neuf", "refresh_token": "R2", "expires_in": 86400})
        assert req.headers["authorization"] == "Bearer neuf"
        if req.url.path == "/v1/devices":
            return httpx.Response(200, json={"items": [{"deviceId": "c", "label": "Clim salon", "components": [{"id": "main", "capabilities": [
                {"id": "switch"}, {"id": "airConditionerMode"}, {"id": "thermostatCoolingSetpoint"}]}]}]})
        if req.url.path.endswith("/status"):
            return httpx.Response(200, json={"components": {"main": {"switch": {"switch": {"value": "off"}},
                                                                     "airConditionerMode": {"airConditionerMode": {"value": "cool"}, "supportedAcModes": {"value": ["cool", "heat"]}},
                                                                     "thermostatCoolingSetpoint": {"coolingSetpoint": {"value": 24}}}}})
        jetons.append(json.loads(req.content))
        return httpx.Response(200, json={})

    p = _pilotes(tmp_path, gestion)
    p.connexions.regler("smartthings", {"client_id": "id", "client_secret": "SECRET-XYZ", "rafraichir": "R1", "acces": "vieux", "expire": "0"})
    (clim,) = asyncio.run(p.appareils("smartthings"))
    assert "refresh_token=R1" in jetons[0] and p.connexions.lire("smartthings")["rafraichir"] == "R2"
    ctl = {c["id"]: c for c in clim["controles"]}
    assert ctl["mode_clim"]["options"] == ["cool", "heat"] and ctl["consigne"]["valeur"] == 24
    asyncio.run(p.commander("smartthings", "c", "consigne", 22))
    assert jetons[-1] == {"commands": [{"component": "main", "capability": "thermostatCoolingSetpoint", "command": "setCoolingSetpoint", "arguments": [22.0]}]}
    cat = json.dumps(p.catalogue())
    assert "SECRET-XYZ" not in cat and "neuf" not in cat and "R2" not in cat  # secret et jetons jamais renvoyés


def test_roborock_envoie_le_code(tmp_path, monkeypatch):
    from roborock.web_api import RoborockApiClient

    appels = []

    async def request_code_v4(self):
        appels.append(("code", self._username))

    class Donnees:
        def as_dict(self):
            return {"rriot": {"u": "x"}}

    async def code_login_v4(self, code, *a, **k):
        appels.append(("login", code))
        return Donnees()

    monkeypatch.setattr(RoborockApiClient, "request_code_v4", request_code_v4)
    monkeypatch.setattr(RoborockApiClient, "code_login_v4", code_login_v4)
    monkeypatch.setattr(RoborockApiClient, "base_url", property(lambda self: _valeur("https://euiot.roborock.com")))
    p = direct.Pilotes(tmp_path / "c.json")
    p.regler("roborock", {"email": "a@b.fr"})
    with pytest.raises(direct.ErreurPilote, match="Code envoyé"):
        asyncio.run(p.associer("roborock", {}))
    asyncio.run(p.associer("roborock", {"pin": "123456"}))
    session = json.loads(p.connexions.lire("roborock")["session"])
    assert appels == [("code", "a@b.fr"), ("login", "123456")] and session["url"] == "https://euiot.roborock.com"
    assert "rriot" not in json.dumps(p.catalogue())


async def _valeur(v):
    return v


def test_serveur_ocpp_avec_une_borne_simulee(tmp_path):
    import websockets
    from ocpp.routing import on
    from ocpp.v16 import ChargePoint, call, call_result
    from ocpp.v16.enums import Action

    from app import ocpp_serveur

    recu = {}

    class BorneSimulee(ChargePoint):
        @on(Action.remote_start_transaction)
        async def demarrage(self, id_tag, **k):
            recu["demarrage"] = id_tag
            return call_result.RemoteStartTransaction(status="Accepted")

        @on(Action.change_configuration)
        async def configuration(self, key, value):
            recu.setdefault("config", {})[key] = value
            return call_result.ChangeConfiguration(status="Accepted")

        @on(Action.set_charging_profile)
        async def profil(self, connector_id, cs_charging_profiles):
            recu["limite"] = cs_charging_profiles["charging_schedule"]["charging_schedule_period"][0]["limit"]
            return call_result.SetChargingProfile(status="Accepted")

    async def scenario():
        serveur = ocpp_serveur.ServeurOCPP(0, tmp_path / "ocpp.json", 16)
        serveur._serveur = await websockets.serve(serveur._accueillir, "127.0.0.1", 0, subprotocols=["ocpp1.6"])
        port = serveur._serveur.sockets[0].getsockname()[1]
        direct.SERVEUR_OCPP = serveur
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}/garage", subprotocols=["ocpp1.6"]) as ws:
                borne = BorneSimulee("garage", ws)
                tache = asyncio.create_task(borne.start())
                r = await borne.call(call.BootNotification(charge_point_vendor="Wallbox", charge_point_model="Pulsar"))
                assert r.status == "Accepted" and r.interval == 60
                await borne.call(call.StatusNotification(connector_id=1, error_code="NoError", status="Charging"))
                tx = await borne.call(call.StartTransaction(connector_id=1, id_tag="beta", meter_start=1000, timestamp="2026-12-11T20:00:00Z"))
                await borne.call(call.MeterValues(connector_id=1, transaction_id=tx.transaction_id, meter_value=[{"timestamp": "2026-12-11T20:30:00Z", "sampledValue": [
                    {"value": "4.6", "measurand": "Energy.Active.Import.Register", "unit": "kWh"},
                    {"value": "7200", "measurand": "Power.Active.Import", "unit": "W"}]}]))
                p = direct.Pilotes(tmp_path / "c.json")
                (a,) = await p.appareils("ocpp")
                ctl = {c["id"]: c["valeur"] for c in a["controles"]}
                assert ctl["statut"] == "Charging" and ctl["puissance"] == 7200 and ctl["session"] == 3.6 and ctl["charge"] is True
                assert a["modele"] == "Wallbox Pulsar"
                await p.commander("ocpp", "garage", "limite", 10)
                assert recu["limite"] == 10
                assert recu["config"]["MeterValueSampleInterval"] == "30" and "Power.Active.Import" in recu["config"]["MeterValuesSampledData"]
                with pytest.raises(direct.ErreurPilote):
                    await p.commander("ocpp", "garage", "limite", 40)  # au-delà du maximum de la borne
                tache.cancel()
            assert json.loads((tmp_path / "ocpp.json").read_text())["transaction"] == tx.transaction_id
        finally:
            direct.SERVEUR_OCPP = None
            await serveur.arreter()

    asyncio.run(scenario())


def test_mesures_ocpp():
    from app.ocpp_serveur import lire_mesures

    m = lire_mesures([{"sampled_value": [{"value": "16.2", "measurand": "Current.Import", "phase": "L1"},
                                         {"value": "15.8", "measurand": "Current.Import", "phase": "L2"},
                                         {"value": "1234", "unit": "Wh"}, {"value": "x", "measurand": "Voltage"}]}])
    assert m == {"courant_a": 16.2, "energie_wh": 1234.0}
