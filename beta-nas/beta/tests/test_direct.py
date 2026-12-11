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
