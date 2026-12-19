"""Clés d'API de Bêta home (Bêta Nova sur le téléphone, par Tailscale) et CORS de l'appli web."""

import pytest

from app import cles as cles_


def test_cles(tmp_path):
    c = cles_.Cles(tmp_path / "cles.json")
    cle, info = c.creer("Bêta Nova", ["lecture", "inconnu"], ["https://Nova.exemple.fr/app/", ""])
    assert cle.startswith("bh_") and info["droits"] == ["lecture"] and info["origines"] == ["https://nova.exemple.fr"]
    assert cle not in (tmp_path / "cles.json").read_text()  # seulement l'empreinte
    assert c.resoudre(cle, "100.101.102.103")["nom"] == "Bêta Nova"
    assert cles_.Cles(tmp_path / "cles.json").cles[0]["ip"] == "100.101.102.103"
    assert c.resoudre("bh_faux") is None and c.resoudre("autre") is None
    assert cles_.autorise(info, "GET") and not cles_.autorise(info, "POST")
    assert c.origines() == {"https://nova.exemple.fr"}
    with pytest.raises(ValueError):
        c.creer("", ["lecture"])
    with pytest.raises(ValueError):
        c.creer("x", ["lecture"], ["javascript:alert(1)"])
    vieille, _ = c.creer("Vieille", ["commandes"], jours=1)
    assert c.resoudre(vieille, maintenant=10**11) is None
    assert c.revoquer(info["id"]) and c.resoudre(cle) is None and not c.revoquer(info["id"])


def test_routes_des_cles(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HTTPS_PORT", raising=False)
    monkeypatch.setattr(main, "_envoyer", lambda m: None)
    h = {"Authorization": "Bearer secret"}
    with TestClient(main.app) as c:
        main.etat.pop("cles", None)
        main._garde.__init__()
        r = c.post("/v1/cles", headers=h, json={"nom": "Bêta Nova", "droits": ["lecture"], "origines": ["https://nova.exemple.fr"]}).json()
        lecture = {"Authorization": f"Bearer {r['cle']}"}
        assert c.get("/v1/moi", headers=lecture).json() == {"nom": "Bêta Nova", "droits": ["lecture"], "type": "cle"}
        assert c.put("/v1/foyer", headers=lecture, json={}).status_code == 403  # lecture seule
        assert c.get("/v1/cles", headers=lecture).status_code == 403  # une clé ne gère pas les clés
        assert c.post("/v1/cles", headers=lecture, json={"nom": "x"}).status_code == 403
        r2 = c.post("/v1/cles", headers=h, json={"nom": "Nova commandes", "droits": ["commandes"]}).json()
        assert c.put("/v1/foyer", headers={"Authorization": f"Bearer {r2['cle']}"}, json={}).status_code == 200
        # CORS : l'appli web de la clé, pas les autres sites
        pre = c.options("/v1/moi", headers={"Origin": "https://nova.exemple.fr", "Access-Control-Request-Method": "POST",
                                             "Access-Control-Request-Private-Network": "true"})
        assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == "https://nova.exemple.fr"
        assert "POST" in pre.headers["access-control-allow-methods"] and pre.headers["access-control-allow-private-network"] == "true"
        g = c.get("/v1/moi", headers={**lecture, "Origin": "https://nova.exemple.fr"})
        assert g.headers["access-control-allow-origin"] == "https://nova.exemple.fr"
        assert "access-control-allow-origin" not in c.get("/v1/moi", headers={**lecture, "Origin": "https://pirate.exemple"}).headers
        # journal : qui utilise l'API, d'où, pour quoi
        j = c.get(f"/v1/cles/{r['id']}/journal", headers=h).json()["appels"]
        assert [(x["m"], x["p"], x["s"]) for x in j[:2]] == [("GET", "/v1/moi", 200), ("GET", "/v1/moi", 200)]
        assert ("PUT", "/v1/foyer", 403) in [(x["m"], x["p"], x["s"]) for x in j] and j[0]["nom"] == "Bêta Nova"
        liste = c.get("/v1/cles", headers=h).json()
        mine = next(k for k in liste["cles"] if k["id"] == r["id"])
        assert mine["appels_24h"] == len(j) and mine["refus_24h"] == 3 and mine["dernier"]["p"] == "/v1/moi"
        assert c.get(f"/v1/cles/{r['id']}/journal", headers=lecture).status_code == 403
        # révocation
        assert c.delete(f"/v1/cles/{r['id']}", headers=h).status_code == 200
        assert c.get("/v1/moi", headers=lecture).status_code == 401
        assert "access-control-allow-origin" not in c.options("/v1/moi", headers={"Origin": "https://nova.exemple.fr", "Access-Control-Request-Method": "GET"}).headers
        main._garde.__init__()


def test_pause_d_une_cle_et_de_toute_l_api(tmp_path):
    c = cles_.Cles(tmp_path / "cles.json")
    cle, info = c.creer("Bêta Nova", ["lecture"])
    autre, _ = c.creer("Autre", ["lecture"])
    assert c.mettre_en_pause(info["id"], 60, maintenant=1000)
    with pytest.raises(cles_.CleEnPause, match="en pause"):
        c.resoudre(cle, maintenant=1000 + 59 * 60)
    assert c.resoudre(cle, maintenant=1000 + 61 * 60)  # la pause se termine toute seule
    assert c.resoudre(autre)  # les autres clés continuent
    assert c.mettre_en_pause("tout")  # toute l'API, sans fin
    for k in (cle, autre):
        with pytest.raises(cles_.CleEnPause, match="relancée"):
            c.resoudre(k)
    assert cles_.Cles(tmp_path / "cles.json").etat_pause()["pause"]  # gardé après un redémarrage
    assert c.reprendre("tout") and c.resoudre(autre) and not c.etat_pause()["pause"]
    assert not c.mettre_en_pause("inconnue")


def test_routes_de_pause(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HTTPS_PORT", raising=False)
    monkeypatch.setattr(main, "_envoyer", lambda m: None)
    h = {"Authorization": "Bearer secret"}
    with TestClient(main.app) as c:
        main.etat.pop("cles", None)
        main._garde.__init__()
        r = c.post("/v1/cles", headers=h, json={"nom": "Bêta Nova", "droits": ["lecture"]}).json()
        k = {"Authorization": f"Bearer {r['cle']}"}
        assert c.post(f"/v1/cles/{r['id']}/pause", headers=k, json={"minutes": 60}).status_code == 403  # une clé ne se relance pas elle-même
        assert c.post(f"/v1/cles/{r['id']}/pause", headers=h, json={"minutes": 60}).status_code == 200
        p = c.get("/v1/moi", headers=k)
        assert p.status_code == 423 and "pause" in p.json()["detail"]
        assert next(x for x in c.get("/v1/cles", headers=h).json()["cles"] if x["id"] == r["id"])["pause"]
        assert c.delete(f"/v1/cles/{r['id']}/pause", headers=h).status_code == 200 and c.get("/v1/moi", headers=k).status_code == 200
        assert c.post("/v1/cles/tout/pause", headers=h, json={"minutes": 0}).json()["pause"] is True
        assert c.get("/v1/moi", headers=k).status_code == 423 and c.get("/v1/moi", headers=h).status_code == 200  # le BETA_TOKEN passe
        assert ("GET", "/v1/moi", 423) in [(x["m"], x["p"], x["s"]) for x in c.get(f"/v1/cles/{r['id']}/journal", headers=h).json()["appels"]]
        for _ in range(8):  # une clé en pause ne compte pas comme un jeton faux
            c.get("/v1/moi", headers=k)
        assert c.delete("/v1/cles/tout/pause", headers=h).json()["pause"] is False and c.get("/v1/moi", headers=k).status_code == 200
        assert c.post("/v1/cles/inconnue/pause", headers=h, json={}).status_code == 404
