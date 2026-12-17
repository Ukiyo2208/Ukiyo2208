"""Le centre de Bêta Nova : /v1/centre (maison, photos, mails, agenda en un appel) et la page /nova/."""

import asyncio
from datetime import date

import httpx

from app import centre as centre_

ID = "0b5a2f6e-1c2d-4e5f-8a9b-0c1d2e3f4a5b"
ID2 = "1b5a2f6e-1c2d-4e5f-8a9b-0c1d2e3f4a5b"


def test_signature_des_photos():
    secret = b"x" * 32
    url = centre_.signer(ID, secret, maintenant=1000)
    fin, sig = int(url.split("e=")[1].split("&")[0]), url.split("s=")[1]
    assert url.startswith(f"/v1/centre/photo/{ID}?") and fin == 1000 + centre_.DUREE_PHOTO
    assert centre_.signature_valide(ID, fin, sig, secret, maintenant=1001)
    assert not centre_.signature_valide(ID, fin, sig, secret, maintenant=fin + 1)  # expirée
    assert not centre_.signature_valide(ID, fin + 10, sig, secret, maintenant=1001)  # fin trafiquée
    assert not centre_.signature_valide(ID2, fin, sig, secret, maintenant=1001)  # autre photo
    assert not centre_.signature_valide(ID, fin, sig, b"y" * 32, maintenant=1001)  # autre démarrage
    assert not centre_.signature_valide("../../api/users", fin, sig, secret, maintenant=1001)


def test_mails_agenda_simplifies():
    assert centre_.mail_simple({"from": [{"name": "", "email": "a@b.fr"}], "subject": "", "date": 5, "attach": [1]}) == \
        {"de": "a@b.fr", "sujet": "(sans objet)", "date": 5, "piece_jointe": True}
    a = centre_.agenda_simple([{"title": "Dentiste", "start": "2026-12-18T14:30:00", "end": "2026-12-18T15:00:00"},
                               {"title": "Noël", "start": "2026-12-18", "allday": True},
                               {"title": "Sans date"},
                               {"title": "Courses", "start": "2026-12-17T09:00:00", "location": "Leclerc", "color": "#ff0000"}])
    assert [x["titre"] for x in a] == ["Courses", "Noël", "Dentiste"]
    assert a[0]["lieu"] == "Leclerc" and a[2]["debut"] == "2026-12-18T14:30"


def test_mails_et_agenda(monkeypatch):
    vus = []

    def repondre(req: httpx.Request):
        vus.append((req.url.path, dict(req.url.params), req.headers.get("authorization")))
        if req.url.path == "/api/v1/mail/unread":
            return httpx.Response(200, json={"total": 2, "accounts": [{"id": "a", "label": "Perso", "unread": 2}]})
        if req.url.path == "/api/v1/mail/messages":
            return httpx.Response(200, json={"messages": [{"from": [{"name": "Banque"}], "subject": "Relevé", "date": 9}]})
        return httpx.Response(403, json={"error": "scope agenda:read manquant"})

    vrai = httpx.AsyncClient
    monkeypatch.setattr(centre_.httpx, "AsyncClient", lambda **kw: vrai(transport=httpx.MockTransport(repondre), **kw))
    r = asyncio.run(centre_.mails_et_agenda("http://tool:8080", "tok", aujourdhui=date(2026, 12, 17)))
    assert r["mails"] == {"total": 2, "comptes": [{"nom": "Perso", "non_lus": 2}],
                          "messages": [{"de": "Banque", "sujet": "Relevé", "date": 9, "piece_jointe": False}]}
    assert "Lire l'agenda" in r["agenda"]["erreur"]
    assert vus[0][2] == "Bearer tok" and vus[2][1] == {"start": "2026-12-17", "end": "2026-12-24"}
    assert "BETA_TOOL_JETON" in asyncio.run(centre_.mails_et_agenda("http://tool:8080", ""))["mails"]["erreur"]


def test_route_centre(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main, quotidien as quotidien_
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees"), "IMMICH_CLE": "immich"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HTTPS_PORT", raising=False)
    monkeypatch.setattr(main, "_envoyer", lambda m: None)

    async def resume(perso):
        return {"texte": "Tout est calme.", "morceaux": ["Tout est calme."]}

    async def souvenirs(url, cle):
        return [{"id": ID, "annees": 3}]

    async def recentes(url, cle, nombre):
        return [ID, ID2]

    async def mails_agenda(url, jeton):
        return {"mails": {"total": 0, "comptes": [], "messages": []}, "agenda": []}

    monkeypatch.setattr(main, "_resume", resume)
    monkeypatch.setattr(quotidien_, "souvenirs_immich", souvenirs)
    monkeypatch.setattr(centre_, "photos_recentes", recentes)
    monkeypatch.setattr(centre_, "mails_et_agenda", mails_agenda)
    h = {"Authorization": "Bearer secret"}
    with TestClient(main.app) as c:
        main.etat.pop("cles", None)
        main._garde.__init__()
        d = c.get("/v1/centre", headers=h).json()
        assert d["perso"] and d["commandes"] and d["maison"]["texte"] == "Tout est calme."
        assert d["mails"]["total"] == 0 and d["agenda"] == []
        assert [p["id"] for p in d["photos"]["souvenirs"]] == [ID] and [p["id"] for p in d["photos"]["recentes"]] == [ID2]
        assert "il y a 3 ans" in d["photos"]["souvenirs"][0]["legende"].lower()
        # une adresse de photo trafiquée est refusée (sans jeton : une <img> n'en envoie pas)
        url = d["photos"]["recentes"][0]["url"]
        assert c.get(url.replace(ID2, ID)).status_code == 403
        assert c.get(url[:-1] + ("0" if url[-1] != "0" else "1")).status_code == 403
        # une clé sans le droit « perso » : la maison seulement
        lecture = c.post("/v1/cles", headers=h, json={"nom": "Nova", "droits": ["lecture"]}).json()["cle"]
        d = c.get("/v1/centre", headers={"Authorization": f"Bearer {lecture}"}).json()
        assert not d["perso"] and not d["commandes"] and "mails" not in d and "photos" not in d and "agenda" not in d and d["refus"]
        perso = c.post("/v1/cles", headers=h, json={"nom": "Nova perso", "droits": ["lecture", "perso"]}).json()
        assert perso["droits"] == ["lecture", "perso"]
        d = c.get("/v1/centre", headers={"Authorization": f"Bearer {perso['cle']}"}).json()
        assert d["perso"] and "mails" in d and not d["commandes"]
        assert c.get("/v1/centre", headers={"Authorization": "Bearer faux"}).status_code == 401
        p = c.get("/nova/")
        assert p.status_code == 200 and "/v1/centre" in p.text
