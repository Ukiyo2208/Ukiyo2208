"""Accueil de Bêta home : images 3D de la maison (gardées sur le NAS) et points posés dessus."""

from fastapi.testclient import TestClient

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _app(monkeypatch, tmp_path):
    from app import main

    monkeypatch.setenv("BETA_TOKEN", "secret")
    monkeypatch.setenv("BETA_CONFIG", str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ALERTES", "non")
    monkeypatch.setenv("BETA_DONNEES", str(tmp_path / "donnees"))
    return main


def test_images_et_points_depuis_la_maison(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        r = c.get("/v1/maison/plan3d").json()
        assert r["modifiable"] and r["vues"]["cour"]["image"] is False and r["points"] == {"cour": [], "jardin": []}
        assert c.get("/v1/maison/plan3d/cour/image").status_code == 404
        assert c.put("/v1/maison/plan3d/cour/image", files={"image": ("x.txt", b"pas une image")}).status_code == 415
        assert c.put("/v1/maison/plan3d/salon/image", files={"image": ("m.png", PNG)}).status_code == 404
        assert c.put("/v1/maison/plan3d/cour/image", files={"image": ("m.png", PNG)}).status_code == 200
        assert c.get("/v1/maison/plan3d/cour/image").content == PNG
        assert (tmp_path / "donnees" / "plan3d" / "cour.png").exists()
        r = c.put("/v1/maison/plan3d/points", json={"cour": [{"id": "a", "entite": "light.salon", "x": 120, "y": 40.123}]})
        assert r.status_code == 200
        r = c.get("/v1/maison/plan3d").json()
        assert r["vues"]["cour"]["image"] and r["points"]["cour"] == [{"id": "a", "entite": "light.salon", "x": 100, "y": 40.12}]


def test_de_dehors_on_regarde_sans_rien_changer(monkeypatch, tmp_path):
    main = _app(monkeypatch, tmp_path)
    jeton = {"Authorization": "Bearer secret"}
    with TestClient(main.app, client=("8.8.8.8", 50000)) as c:
        assert c.get("/v1/maison/plan3d").status_code == 401
        r = c.get("/v1/maison/plan3d", headers=jeton).json()
        assert r["modifiable"] is False
        assert c.put("/v1/maison/plan3d/cour/image", files={"image": ("m.png", PNG)}, headers=jeton).status_code == 403
        assert c.put("/v1/maison/plan3d/points", json={"cour": []}, headers=jeton).status_code == 403
