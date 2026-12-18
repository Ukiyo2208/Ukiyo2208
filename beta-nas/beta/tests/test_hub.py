"""Bêta Hub : adresses signées, lecture de Bêta Tool, API /hub/api/… avec ses propres clés (hub_…) et la page /hub/."""

import asyncio
from datetime import date
from urllib.parse import parse_qsl, urlsplit

import httpx

from app import hub as hub_

ID = "0b5a2f6e-1c2d-4e5f-8a9b-0c1d2e3f4a5b"
ID2 = "1b5a2f6e-1c2d-4e5f-8a9b-0c1d2e3f4a5b"


def _params(url):
    return dict(parse_qsl(urlsplit(url).query))


def test_adresses_signees():
    secret = b"x" * 32
    url = hub_.signer("media", secret, 100, maintenant=1000, r="telechargements", p="Ma playlist/vidéo.mp4")
    p = _params(url)
    assert url.startswith("/hub/api/f?") and p["e"] == "1100"
    ok = hub_.verifier(p, secret, maintenant=1001)
    assert ok == {"k": "media", "r": "telechargements", "p": "Ma playlist/vidéo.mp4", "e": "1100"}
    assert hub_.verifier(p, secret, maintenant=1101) is None  # expirée
    assert hub_.verifier(p | {"p": "../secret.txt"}, secret, maintenant=1001) is None  # autre fichier
    assert hub_.verifier(p | {"k": "fichier"}, secret, maintenant=1001) is None  # autre sorte
    assert hub_.verifier(p | {"e": "9999"}, secret, maintenant=1001) is None  # durée allongée
    assert hub_.verifier(p, b"y" * 32, maintenant=1001) is None  # autre démarrage
    assert hub_.verifier(p | {"dl": "1"}, secret, maintenant=1001) is None  # paramètre ajouté


def test_cibles():
    u, params, svc = hub_.cible({"k": "photo", "id": ID}, "http://tool", "http://immich")
    assert (u, params, svc) == (f"http://immich/api/assets/{ID}/thumbnail", {"size": "preview"}, "immich")
    assert hub_.cible({"k": "fichier", "r": "a", "p": "b.pdf", "dl": "1"}, "http://tool", "")[1] == {"root": "a", "path": "b.pdf", "dl": "1"}
    assert hub_.cible({"k": "recette", "id": "../../x"}, "http://tool", "")[0] == "http://tool/api/v1/recettes/x/image"
    try:
        hub_.cible({"k": "photo", "id": "../users"}, "http://tool", "http://immich")
        raise AssertionError
    except ValueError:
        pass


def test_quotidien(monkeypatch):
    vus = []

    def repondre(req: httpx.Request):
        vus.append((req.url.path, dict(req.url.params), req.headers.get("authorization")))
        if req.url.path == "/api/v1/mail/unread":
            return httpx.Response(200, json={"total": 2, "accounts": [{"id": "a", "label": "Perso", "unread": 2}]})
        if req.url.path == "/api/v1/mail/messages":
            return httpx.Response(200, json={"messages": [{"from": [{"name": "Banque"}], "subject": "Relevé", "date": 9}]})
        if req.url.path == "/api/v1/hub":
            return httpx.Response(200, json={"notes": [], "recettes": []})
        return httpx.Response(403, json={"error": "scope agenda:read manquant"})

    vrai = httpx.AsyncClient
    monkeypatch.setattr(hub_.httpx, "AsyncClient", lambda **kw: vrai(transport=httpx.MockTransport(repondre), **kw))
    r = asyncio.run(hub_.quotidien("http://tool:8080", "tok", aujourdhui=date(2026, 12, 17)))
    assert r["mails"]["messages"] == [{"de": "Banque", "sujet": "Relevé", "date": 9, "piece_jointe": False}]
    assert "Lire l'agenda" in r["agenda"]["erreur"] and r["hub"] == {"notes": [], "recettes": []}
    assert vus[0][2] == "Bearer tok" and vus[2][1] == {"start": "2026-12-17", "end": "2026-12-24"}
    assert "BETA_TOOL_JETON" in asyncio.run(hub_.quotidien("http://tool:8080", ""))["hub"]["erreur"]
    a = hub_.agenda_simple([{"title": "Dentiste", "start": "2026-12-18T14:30:00"}, {"title": "Noël", "start": "2026-12-18", "allday": True},
                            {"title": "Sans date"}, {"title": "Courses", "start": "2026-12-17T09:00:00"}])
    assert [x["titre"] for x in a] == ["Courses", "Noël", "Dentiste"]


def test_api_du_hub(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main, quotidien as quotidien_
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees"), "IMMICH_CLE": "immich", "BETA_TOOL_JETON": "bt_tool"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HTTPS_PORT", raising=False)
    monkeypatch.setattr(main, "_envoyer", lambda m: None)

    async def resume(perso):
        return {"texte": "Tout est calme.", "morceaux": ["Tout est calme."]}

    async def souvenirs(url, cle):
        return [{"id": ID, "annees": 3}]

    async def recentes(url, cle, nombre):
        return [ID, ID2]

    async def quotidien(url, jeton):
        return {"mails": {"total": 0, "comptes": [], "messages": []}, "agenda": [],
                "hub": {"notes": [{"id": "n1", "titre": "Idées"}], "recettes": [{"id": "r1", "titre": "Crêpes", "image": True}], "courses": [],
                        "colis": [], "taches": [], "menu": None,
                        "paperasse": {"a_valider": 1, "echeances": [], "recents": [{"id": "d1", "titre": "Facture"}]}}}

    # Bêta Tool et Immich simulés (pour les adresses signées et l'envoi de fichiers)
    appels = []

    def nas(req: httpx.Request):
        appels.append(req)
        if req.url.path == "/api/v1/fichiers/brut":
            return httpx.Response(206, stream=httpx.ByteStream(b"234"), headers={"content-type": "video/mp4", "content-range": "bytes 2-4/10", "accept-ranges": "bytes"})
        if req.url.path == "/api/v1/fichiers" and req.method == "POST":
            return httpx.Response(200, json={"saved": ["scan.pdf"]})
        if req.url.path == "/api/v1/fichiers":
            return httpx.Response(200, json={"path": "", "entries": [{"name": "Films", "path": "Films", "dir": True, "count": 2},
                                                                     {"name": "a.jpg", "path": "a.jpg", "dir": False, "size": 5, "kind": "image"}]})
        return httpx.Response(404, json={"error": "?"})

    vrai = httpx.AsyncClient
    monkeypatch.setattr(main, "_resume", resume)
    monkeypatch.setattr(quotidien_, "souvenirs_immich", souvenirs)
    monkeypatch.setattr(hub_, "photos_recentes", recentes)
    monkeypatch.setattr(hub_, "quotidien", quotidien)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: vrai(transport=httpx.MockTransport(nas), **kw))
    h = {"Authorization": "Bearer secret"}
    with TestClient(main.app) as c:
        main.etat.pop("cles_hub", None)
        main.etat.pop("cles", None)
        main._garde.__init__()
        d = c.get("/hub/api/tout", headers=h).json()
        assert d["maitre"] and d["maison"]["texte"] == "Tout est calme." and d["notes"][0]["titre"] == "Idées"
        assert d["recettes"][0]["image"].startswith("/hub/api/f?") and d["paperasse"]["recents"][0]["url"]
        assert [p["id"] for p in d["photos"]["souvenirs"]] == [ID] and [p["id"] for p in d["photos"]["recentes"]] == [ID2]
        # une clé « lecture » : le quotidien, sans les fichiers ni les papiers à ouvrir
        lecture = c.post("/hub/api/cles", headers=h, json={"nom": "Nova", "droits": ["lecture"], "origines": ["https://nova.exemple.fr"]}).json()
        assert lecture["cle"].startswith("hub_")
        hl = {"Authorization": f"Bearer {lecture['cle']}"}
        d = c.get("/hub/api/tout", headers=hl).json()
        assert not d["maitre"] and d["droits"] == ["lecture"] and d["paperasse"]["recents"][0]["url"] == ""
        assert c.get("/hub/api/fichiers/racines", headers=hl).status_code == 403
        assert c.get("/hub/api/cles", headers=hl).status_code == 403  # une clé ne gère pas les clés
        assert c.get("/v1/moi", headers=hl).status_code == 401  # une clé du Hub n'ouvre pas Bêta Home
        maison = c.post("/v1/cles", headers=h, json={"nom": "Maison", "droits": ["lecture"]}).json()["cle"]
        assert c.get("/hub/api/tout", headers={"Authorization": f"Bearer {maison}"}).status_code == 401  # ni l'inverse
        pre = c.options("/hub/api/tout", headers={"Origin": "https://nova.exemple.fr", "Access-Control-Request-Method": "GET"})
        assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == "https://nova.exemple.fr"
        # une clé « fichiers + envoi » : l'explorateur, avec des adresses signées
        tout = c.post("/hub/api/cles", headers=h, json={"nom": "Nova+", "droits": ["lecture", "fichiers", "envoi"]}).json()
        ht = {"Authorization": f"Bearer {tout['cle']}"}
        f = c.get("/hub/api/fichiers", params={"racine": "telechargements", "chemin": ""}, headers=ht).json()
        assert [x["nom"] for x in f["entrees"]] == ["Films", "a.jpg"] and "url" not in f["entrees"][0]
        url = f["entrees"][1]["url"]
        r = c.get(url, headers={"Range": "bytes=2-4"})  # sans clé : l'adresse signée suffit
        assert r.status_code == 206 and r.content == b"234" and r.headers["content-range"] == "bytes 2-4/10"
        dernier = appels[-1]
        assert dernier.headers["range"] == "bytes=2-4" and dernier.headers["authorization"] == "Bearer bt_tool"
        assert dict(dernier.url.params) == {"root": "telechargements", "path": "a.jpg"}
        assert c.get(url.replace("a.jpg", "b.jpg")).status_code == 403
        r = c.post("/hub/api/fichiers", headers=ht, data={"racine": "telechargements", "chemin": ""}, files={"fichier": ("scan.pdf", b"pdf")})
        assert r.json() == {"saved": ["scan.pdf"]} and b"pdf" in appels[-1].content
        assert c.post("/hub/api/fichiers", headers=hl, data={"racine": "x"}, files={"fichier": ("a", b"a")}).status_code == 403
        # journal : qui utilise l'API du Hub
        j = c.get(f"/hub/api/cles/{tout['id']}/journal", headers=h).json()["appels"]
        assert j[0]["p"] == "/hub/api/fichiers" and j[0]["nom"] == "Nova+"
        assert c.get("/hub/api/moi", headers=ht).json() == {"nom": "Nova+", "droits": ["lecture", "fichiers", "envoi"], "type": "cle"}
        assert c.get("/hub/api/tout", headers={"Authorization": "Bearer hub_faux"}).status_code == 401
        p = c.get("/hub/")
        assert p.status_code == 200 and "/hub/api/tout" in p.text
        assert c.get("/nova/", follow_redirects=False).headers["location"] == "/hub/"
