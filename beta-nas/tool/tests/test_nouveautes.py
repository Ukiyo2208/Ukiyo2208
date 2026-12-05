"""Suggestions des mails (agenda, colis, documents vérifiés), Photos (Immich) et tri global de Paperasse."""

import io
import json
import os
import sys
import tempfile
import time
import zipfile
from email.message import EmailMessage

BASE = tempfile.mkdtemp()
os.environ.setdefault("DATA_DIR", os.path.join(BASE, "data"))
os.environ.setdefault("DOCS_DIR", os.path.join(BASE, "documents"))
os.environ.setdefault("WORK_DIR", os.path.join(BASE, "work"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mailactions  # noqa: E402


def zip_de(fichiers, chiffre=False):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for nom, data in fichiers.items():
            z.writestr(nom, data)
    data = bytearray(b.getvalue())
    if chiffre:  # bit « chiffré » des en-têtes
        for sig in (b"PK\x03\x04", b"PK\x01\x02"):
            i = data.find(sig)
            while i >= 0:
                pos = i + (6 if sig == b"PK\x03\x04" else 8)
                data[pos] |= 1
                i = data.find(sig, i + 4)
    return bytes(data)


def test_risques_des_pieces_jointes():
    n = lambda nom, data, mail="ok": mailactions.risque_contenu(nom, data, mail)["niveau"]  # noqa: E731
    assert n("facture.pdf", b"%PDF-1.4 simple") == "ok"
    assert n("facture.pdf", b"%PDF-1.4 /OpenAction << /S /JavaScript /JS (app.alert(1)) >>") == "attention"
    assert n("facture.pdf", b"%PDF-1.4 /Launch /F (cmd.exe)") == "danger"
    assert n("facture.pdf", b"MZ\x90\x00 pas un pdf") == "danger"
    assert n("facture.pdf.exe", b"MZ") == "danger"
    assert n("devis.docm", zip_de({"word/document.xml": "x"})) == "attention"
    assert n("devis.docx", zip_de({"word/document.xml": "x", "word/vbaProject.bin": "x"})) == "attention"
    assert n("photos.zip", zip_de({"vacances/IMG_1.jpg": "x", "setup.exe": "MZ"})) == "danger"
    assert n("archive.zip", zip_de({"a.txt": "x"}, chiffre=True)) == "attention"
    assert n("connexion.html", b"<form action=x><input name=password>") == "danger"
    assert n("facture.pdf", b"%PDF-1.4", "phishing") == "danger"
    assert "Rien de suspect" in mailactions.risque_contenu("a.pdf", b"%PDF-1.4")["raisons"][0]


def test_suggestions_d_un_mail(monkeypatch):
    import colis
    monkeypatch.setattr(colis, "load", lambda user: [])
    msg = EmailMessage()
    msg["Subject"] = "Votre commande est expédiée"
    msg["From"] = "Boutique <commande@boutique.fr>"
    msg["Date"] = "Mon, 01 Dec 2026 09:00:00 +0100"
    msg.set_content("Bonjour, votre colis Colissimo 6A12345678901 est en route. Livraison prévue le mardi 8 décembre à 14h. "
                    "Rendez-vous de pose le 15 décembre à 9h30.")
    lu = {"security": {"level": "ok"}, "unsubscribe": {"link": "x"}, "invite": None,
          "attachments": [{"n": 2, "name": "facture.pdf", "size": 1000}, {"n": 3, "name": "photo.exe", "size": 10}]}
    s = mailactions.suggestions({"owner": "local"}, msg, lu)
    assert [c["numero"] for c in s["colis"]] == ["6A12345678901"]
    assert len(s["agenda"]) >= 2 and s["desinscrire"]
    docs = {d["name"]: d for d in s["documents"]}
    assert docs["facture.pdf"]["paperasse"] and docs["facture.pdf"]["risque"]["niveau"] == "ok"
    assert docs["photo.exe"]["risque"]["niveau"] == "danger"
    faux = mailactions.suggestions({"owner": "local"}, msg, {**lu, "security": {"level": "phishing"}})
    assert faux["agenda"] == [] and faux["colis"] == [] and not faux["desinscrire"]  # faux mail : rien à proposer


class Rep:
    def __init__(self, code, data=None, contenu=b"", entetes=None):
        self.status_code, self._d, self.headers = code, data, entetes or {}
        self.content = contenu or (json.dumps(data).encode() if data is not None else b"")

    def json(self):
        return self._d

    def iter_content(self, n):
        yield self.content


def test_photos_immich(monkeypatch):
    import immich
    appels = []

    def requete(methode, url, **kw):
        appels.append((methode, url.replace(immich.IMMICH_URL, ""), kw.get("json"), kw["headers"].get("x-api-key")))
        chemin = url.replace(immich.IMMICH_URL, "")
        if kw["headers"]["x-api-key"] != "cle-ok":
            return Rep(401, {"message": "Invalid API key"})
        if chemin == "/api/users/me":
            return Rep(200, {"name": "Bastien", "email": "b@x.fr"})
        if chemin == "/api/search/metadata":
            return Rep(200, {"assets": {"items": [{"id": "a1", "type": "IMAGE", "localDateTime": "2026-11-30T10:00:00", "originalFileName": "IMG_1.HEIC"},
                                                  {"id": "a2", "type": "VIDEO", "duration": "0:00:12.000", "isFavorite": True}], "nextPage": "2"}})
        if chemin == "/api/albums":
            return Rep(200, [{"id": "al1", "albumName": "Vacances", "assetCount": 2, "albumThumbnailAssetId": "a1"}])
        if chemin == "/api/assets/a1/thumbnail?size=thumbnail":
            return Rep(200, None, b"JPEG", {"Content-Type": "image/jpeg"})
        raise AssertionError(chemin)
    monkeypatch.setattr(immich.requests, "request", requete)
    from app import app
    c = app.test_client()
    assert c.get("/api/immich").get_json()["relie"] is False
    assert c.put("/api/immich/cle", json={"cle": "mauvaise"}).status_code >= 400
    assert c.put("/api/immich/cle", json={"cle": "cle-ok"}).get_json() == {"relie": True, "nom": "Bastien"}
    d = c.get("/api/immich/photos").get_json()
    assert [p["type"] for p in d["photos"]] == ["image", "video"] and d["suite"] and d["photos"][1]["favori"]
    assert c.get("/api/immich/albums").get_json()["albums"][0]["nom"] == "Vacances"
    r = c.get("/api/immich/miniature/a1")
    assert r.data == b"JPEG" and r.headers["Content-Type"] == "image/jpeg"
    assert all(a[3] in ("mauvaise", "cle-ok") for a in appels)  # la clé part seulement vers Immich


def test_tri_global():
    import paperasse
    import rangements
    import reconnaissance
    import store
    from test_paperasse import pdf
    store.save("paperasse/appris", {"emetteurs": {}})
    paperasse.start()

    def deposer(nom, lignes, cat):
        tmp = os.path.join(BASE, "entrants", nom)
        pdf(tmp, lignes)
        job = paperasse.ingest_file(tmp, "local", "test", preset={"category": cat, "apprendre": False})
        for _ in range(150):
            if paperasse._status[job]["done"]:
                break
            time.sleep(0.1)
        return next(d for d in paperasse.load()["docs"].values() if d["original"] == nom)

    a = deposer("ecole1.pdf", ["ECOLE SAINT JOSEPH", "Facture cantine du 02/11/2026", "Total 85,00 EUR"], "Factures")
    b = deposer("ecole2.pdf", ["ECOLE SAINT JOSEPH", "Facture cantine du 02/12/2026", "Total 90,00 EUR"], "Factures")
    reconnaissance.apprendre("Scolarité", "Cantine", "Ecole Saint Joseph")  # tu as décidé : l'école va dans Scolarité
    props = {p["id"]: p for p in rangements.retrier()}
    assert set(props) >= {a["id"], b["id"]}
    assert props[a["id"]]["changes"]["category"] == {"label": "Catégorie", "avant": "Factures", "apres": "Scolarité"}
    assert props[a["id"]]["source"] == "appris" and "Cantine" in props[a["id"]]["nouveau_nom"]
    rangements._retri["resultat"] = {"propositions": list(props.values())}
    from app import app
    assert app.test_client().post("/api/papers/retrier/appliquer", json={"ids": [a["id"]]}).get_json()["faits"] == 1
    a2 = paperasse.load()["docs"][a["id"]]
    assert a2["category"] == "Scolarité" and a2["path"].startswith("Scolarité/2026/") and paperasse.load()["docs"][b["id"]]["category"] == "Factures"


def test_duree_des_videos_immich():
    import immich
    assert immich._duree("0:00:12.345") == "0:12" and immich._duree("1:02:03.5") == "1:02:04"
    assert immich._duree(185) == "3:05" and immich._duree(None) == "" and immich._duree("n/a") == ""
    assert immich._photo({"id": "x", "type": "VIDEO", "duration": 42})["duree"] == "0:42"
    assert immich._photo({"id": "y", "type": "IMAGE", "duration": "0:00:00.00000"})["duree"] == ""
