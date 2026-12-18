"""API de Bêta Tool pour Bêta Hub : notes, recettes, colis, médias, fichiers (droits hub:read, fichiers:read, fichiers:write)."""

import io
import os
import sys
import tempfile

BASE = tempfile.mkdtemp()
os.environ.setdefault("DATA_DIR", os.path.join(BASE, "data"))
os.environ.setdefault("DOCS_DIR", os.path.join(BASE, "documents"))
os.environ.setdefault("WORK_DIR", os.path.join(BASE, "work"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import store  # noqa: E402


def _jeton(scopes):
    import api
    from app import app
    with app.test_request_context(json={"name": "Bêta Hub", "scopes": scopes}):
        import flask
        flask.g.user = {"name": "papa", "role": "admin"}
        return api.new_token().get_json()["token"]


def test_hub_et_fichiers(monkeypatch, tmp_path):
    import activity
    import garde
    import notes
    from app import app
    monkeypatch.setattr(activity, "log", lambda *a, **k: None)
    garde.vider()
    videos = tmp_path / "telechargements"
    (videos / "Ma playlist").mkdir(parents=True)
    (videos / "Ma playlist" / "Super vidéo [dQw4w9WgXcQ].mp4").write_bytes(b"0123456789")
    (videos / "Ma playlist" / "Super vidéo [dQw4w9WgXcQ].webp").write_bytes(b"img")
    (videos / "secret.txt").write_text("non")
    monkeypatch.setenv("DOWNLOAD_DIR", str(videos))
    store.save("api/jetons", {"tokens": []})
    store.save(notes.key("papa"), [{"id": "n1", "title": "Idées", "body": "**Acheter** du pain", "pinned": True, "updated": 5, "trashed": False},
                                   {"id": "n2", "title": "Vieille", "body": "x", "updated": 1, "trashed": True}])
    store.save("recettes", {"r1": {"id": "r1", "title": "Crêpes", "ingredients": ["farine"], "steps": ["mélanger"], "created": 1, "image": False}})
    store.save("courses", {"items": [{"id": "i1", "text": "lait", "aisle": "Frais"}, {"id": "i2", "text": "pain", "checked": True}], "updated": 0})
    c = app.test_client()
    lecture = {"Authorization": f"Bearer {_jeton(['hub:read'])}"}
    d = c.get("/api/v1/hub", headers=lecture).get_json()
    assert [n["titre"] for n in d["notes"]] == ["Idées"] and d["notes"][0]["extrait"] == "Acheter du pain"
    assert d["recettes"][0]["titre"] == "Crêpes" and d["courses"] == [{"id": "i1", "texte": "lait", "rayon": "Frais"}]
    assert c.get("/api/v1/notes/n1", headers=lecture).get_json()["texte"] == "**Acheter** du pain"
    assert c.get("/api/v1/notes/n2", headers=lecture).status_code == 404
    assert c.get("/api/v1/recettes/r1", headers=lecture).get_json()["ingredients"] == ["farine"]
    m = c.get("/api/v1/medias", headers=lecture).get_json()
    v = m["videos"][0]
    assert v["titre"] == "Super vidéo" and v["vignette"] == "Ma playlist/Super vidéo [dQw4w9WgXcQ].webp" and v["racine"] == "telechargements"
    r = c.get("/api/v1/medias/brut", query_string={"root": "telechargements", "path": v["chemin"]}, headers={**lecture, "Range": "bytes=2-4"})
    assert r.status_code == 206 and r.data == b"234"
    assert c.get("/api/v1/medias/brut", query_string={"root": "telechargements", "path": "secret.txt"}, headers=lecture).status_code == 403
    # sans « fichiers:read » : pas l'explorateur
    assert c.get("/api/v1/fichiers", query_string={"root": "telechargements"}, headers=lecture).status_code == 403
    tout = {"Authorization": f"Bearer {_jeton(['hub:read', 'fichiers:read', 'fichiers:write'])}"}
    lst = c.get("/api/v1/fichiers", query_string={"root": "telechargements"}, headers=tout).get_json()
    assert {e["name"] for e in lst["entries"]} == {"Ma playlist", "secret.txt"}
    assert c.get("/api/v1/fichiers/brut", query_string={"root": "telechargements", "path": "secret.txt"}, headers=tout).data == b"non"
    assert c.get("/api/v1/fichiers/brut", query_string={"root": "telechargements", "path": "../../etc/passwd"}, headers=tout).status_code == 400
    r = c.post("/api/v1/fichiers", data={"root": "telechargements", "path": "", "file": (io.BytesIO(b"pdf"), "scan.pdf")}, headers=tout)
    assert r.get_json()["saved"] == ["scan.pdf"] and (videos / "scan.pdf").read_bytes() == b"pdf"
    assert c.post("/api/v1/fichiers", data={"root": "telechargements", "file": (io.BytesIO(b"x"), "a.txt")}, headers=lecture).status_code == 403
