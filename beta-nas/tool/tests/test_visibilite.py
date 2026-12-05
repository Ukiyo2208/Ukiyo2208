"""Papiers rattachés aux comptes (privé / parents / famille), comptes parent et enfant, « Mes fichiers »,
nouveaux types (maison, abonnements, devis, paie), dates d'expiration, lien de partage et recherche vocale."""

import os
import sys
import tempfile
import uuid
from datetime import date, timedelta

import pytest

BASE = tempfile.mkdtemp()
os.environ.setdefault("DATA_DIR", os.path.join(BASE, "data"))
os.environ.setdefault("DOCS_DIR", os.path.join(BASE, "documents"))
os.environ.setdefault("WORK_DIR", os.path.join(BASE, "work"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, g, jsonify, request  # noqa: E402

import doctype  # noqa: E402
import paperasse  # noqa: E402
import store  # noqa: E402

COMPTES = [{"name": "papa", "role": "admin"}, {"name": "maman", "role": "member"}, {"name": "leo", "role": "child"}]


@pytest.fixture
def famille():
    avant = store.load("users", {"users": []})
    store.save("users", {"users": COMPTES})
    yield
    store.save("users", avant)


def papier(categorie, proprietaire=None, **champs):
    doc = {"id": uuid.uuid4().hex[:10], "status": "filed", "category": categorie, "proprietaire": proprietaire,
           "visibilite": paperasse.visibilite_par_defaut(categorie), "name": f"{categorie}.pdf", "added": 1,
           "path": f"{categorie}/2026/{categorie}.pdf", **champs}
    paperasse.save_doc(doc)
    return doc


def appli():
    import files
    app = Flask(__name__)
    app.register_blueprint(paperasse.bp)
    app.register_blueprint(files.bp)

    @app.before_request
    def qui():
        nom = request.headers.get("X-Compte", "papa")
        g.user = next(u for u in COMPTES if u["name"] == nom)

    @app.errorhandler(ValueError)
    def err(e):
        return jsonify(error=str(e)), 400
    return app


def test_nouveaux_types():
    r = lambda t: doctype.analyze(t, "scan.pdf")  # noqa: E731
    assert (r("DEVIS N 12\nPlomberie Martin\nRemplacement chaudière\nTotal TTC 1 200,00 €")["category"]) == "Maison"
    assert r("Votre abonnement Netflix Standard\nProchain prélèvement 13,49 €")["category"] == "Abonnements"
    assert r("BULLETIN DE PAIE\nSalaire de base\nNet à payer avant impôt 2 100,00")["type"] == "Fiche de paie"
    assert paperasse.visibilite_par_defaut("Travail") == "prive" and paperasse.visibilite_par_defaut("Santé") == "prive"
    assert paperasse.visibilite_par_defaut("Maison") == "parents" and paperasse.visibilite_par_defaut("Scolarité") == "famille"


def test_date_d_expiration():
    cni = doctype.analyze("CARTE NATIONALE D'IDENTITE\nNom DURAND\nDate d'expiration : 14/03/2031", "cni.pdf")
    assert cni["expire"] == "2031-03-14"
    assurance = doctype.analyze("ATTESTATION D'ASSURANCE\nContrat valable du 01/01/2026 au 31/12/2026", "a.pdf")
    assert assurance["expire"] == "2026-12-31"


def test_qui_voit_quoi(famille):
    paie_maman = papier("Travail", "maman", type="Fiche de paie")
    maison = papier("Maison", "papa", type="Devis")
    ecole = papier("Scolarité", "papa")
    sante_leo = papier("Santé", "leo")
    sans_proprio = papier("Santé", None)
    vus = {n: {d["id"] for d in paperasse.visibles(n)} for n in ("papa", "maman", "leo")}
    assert paie_maman["id"] in vus["maman"] and paie_maman["id"] not in vus["papa"] and paie_maman["id"] not in vus["leo"]
    assert maison["id"] in vus["papa"] and maison["id"] in vus["maman"] and maison["id"] not in vus["leo"]
    assert ecole["id"] in vus["leo"]
    assert sante_leo["id"] in vus["leo"] and sante_leo["id"] not in vus["maman"]
    assert sans_proprio["id"] in vus["papa"] and sans_proprio["id"] not in vus["leo"]  # arrivé par le dossier : les parents
    assert paperasse.destinataires(paie_maman) == ["maman"]
    assert set(paperasse.destinataires(maison)) == {"papa", "maman"}
    assert paperasse.destinataires(ecole) == ["*"]


def test_un_seul_utilisateur_voit_tout():
    d = papier("Travail", "quelquun")
    assert paperasse.peut_voir(d, "local") and paperasse.destinataires(d) == ["*"]


def test_routes_filtrees(famille):
    paie = papier("Travail", "maman", type="Fiche de paie")
    c = appli().test_client()
    assert c.get(f"/api/papers/{paie['id']}", headers={"X-Compte": "papa"}).status_code == 400
    assert c.get(f"/api/papers/{paie['id']}", headers={"X-Compte": "maman"}).status_code == 200
    ids = {d["id"] for d in c.get("/api/papers?status=filed&category=Travail", headers={"X-Compte": "papa"}).get_json()["docs"]}
    assert paie["id"] not in ids
    # maman la partage avec les parents : papa la voit, Léo toujours pas
    assert c.put(f"/api/papers/{paie['id']}", json={"visibilite": "parents"}, headers={"X-Compte": "maman"}).status_code == 200
    assert c.get(f"/api/papers/{paie['id']}", headers={"X-Compte": "papa"}).status_code == 200
    assert c.get(f"/api/papers/{paie['id']}", headers={"X-Compte": "leo"}).status_code == 400


def test_la_visibilite_suit_la_categorie_tant_qu_on_ne_la_choisit_pas(famille):
    d = papier("Autres", "papa")
    paperasse.apply_fields(d, {"category": "Santé"})
    assert d["visibilite"] == "prive"
    paperasse.apply_fields(d, {"visibilite": "famille"})
    paperasse.apply_fields(d, {"category": "Banque"})
    assert d["visibilite"] == "famille"


def test_rappels_d_expiration():
    today = date(2026, 6, 1)
    d = papier("Identité & famille", None, type="Passeport", expire=(today + timedelta(days=30)).isoformat())
    rappels = [x for x in paperasse.rappels_du_jour(today) if x[0]["id"] == d["id"]]
    assert rappels and rappels[0][1] == "x30" and "Passeport expire dans 30 jours" in rappels[0][2]
    d["reminded"] = ["x30"]  # noté par reminders() une fois envoyé : pas de second rappel le lendemain
    paperasse.save_doc(d)
    assert not [x for x in paperasse.rappels_du_jour(today + timedelta(days=1)) if x[0]["id"] == d["id"]]
    assert [x[1] for x in paperasse.rappels_du_jour(today + timedelta(days=23)) if x[0]["id"] == d["id"]] == ["x7"]


def test_mes_fichiers_et_dossiers_prives(famille):
    import roots
    docs = os.environ["DOCS_DIR"]
    os.makedirs(os.path.join(docs, "Paperasse", "Santé"), exist_ok=True)
    os.makedirs(os.path.join(docs, "Projets"), exist_ok=True)
    c = appli().test_client()
    r = c.get("/api/files/roots", headers={"X-Compte": "maman"}).get_json()
    assert r[0]["id"] == "perso" and r[0]["label"] == "Mes fichiers"
    assert os.path.isdir(os.path.join(docs, "Personnel", "maman"))
    noms = [e["name"] for e in c.get("/api/files/list?root=documents&path=").get_json()["entries"]]
    assert "Projets" in noms and "Paperasse" not in noms and "Personnel" not in noms
    assert c.get("/api/files/list?root=documents&path=Paperasse/Santé").status_code == 400
    assert c.get("/api/files/list?root=documents&path=Personnel/maman").status_code == 400
    assert roots.reserve("documents", "Paperasse") and not roots.reserve("documents", "Projets")


def test_lien_de_partage(famille):
    import drop
    chemin = os.path.join(paperasse.PAPERS_DIR, "Banque", "2026", "rib.pdf")
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "wb") as f:
        f.write(b"%PDF-1.4 rib")
    d = papier("Banque", "papa", type="RIB", path=os.path.relpath(chemin, paperasse.PAPERS_DIR), name="rib.pdf")
    c = appli().test_client()
    assert c.post(f"/api/papers/{d['id']}/partager", json={"jours": 7}, headers={"X-Compte": "maman"}).status_code == 400
    r = c.post(f"/api/papers/{d['id']}/partager", json={"jours": 7, "mot_de_passe": "1234"}).get_json()
    assert r["lien"].endswith("/d/" + r["token"])
    s = drop.shares()[r["token"]]
    assert s["password"] and s["items"][0]["src"] == "upload" and os.path.exists(s["items"][0]["path"])
    assert 6.9 * 86400 < s["expires"] - s["created"] < 7.1 * 86400


def test_recherche_vocale(famille, monkeypatch):
    import commande
    monkeypatch.setattr(paperasse, "text", lambda doc_id: "")
    papier("Factures", "papa", type="Facture d'électricité", issuer="EDF", date="2026-03-02")
    papier("Factures", "papa", type="Facture d'électricité", issuer="EDF", date="2026-05-02")
    papier("Travail", "maman", type="Fiche de paie", issuer="ACME", date="2026-03-31")
    r = commande.run("papa", "Retrouve ma dernière facture EDF")
    assert r["action"] == "paper" and "02/05/2026" in r["speech"] and r["link"].startswith("#/paperasse/doc/")
    assert "02/03/2026" in commande.run("papa", "cherche la facture EDF de mars")["speech"]
    assert "aucun" in commande.run("papa", "où est ma fiche de paie de mars")["speech"].lower()  # celle de maman
    assert "31/03/2026" in commande.run("maman", "où est ma fiche de paie de mars")["speech"]


def test_un_enfant_ne_change_pas_la_visibilite_des_autres(famille):
    d = papier("Scolarité", "papa")
    c = appli().test_client()
    c.put(f"/api/papers/{d['id']}", json={"visibilite": "prive"}, headers={"X-Compte": "leo"})
    assert paperasse.load()["docs"][d["id"]]["visibilite"] == "famille"


def test_le_budget_compte_les_factures_de_paperasse(famille):
    import budget
    edf = papier("Factures", "papa", type="Facture d'énergie", issuer="EDF", date="2026-11-05", due="2026-11-20", amount=84.12)
    free = papier("Factures", "papa", type="Facture internet / téléphone", issuer="Free", date="2026-11-03", amount=29.99)
    devis = papier("Maison", "papa", type="Devis", issuer="Plomberie Martin", date="2026-11-10", amount=890.0)
    paie = papier("Travail", "papa", type="Fiche de paie", issuer="ACME", date="2026-11-30", amount=1801.22)
    d = {"tx": [{"date": "2026-11-04", "amount": -29.99, "label": "PRLV FREE", "category": "Internet & téléphone"}]}  # Free déjà prélevé
    pap = budget.papiers_du_budget(d, [edf, free, devis, paie])
    assert {(x["category"], x["amount"]) for x in pap} == {("Énergie", -84.12), ("Revenus", 1801.22)}
    s = budget.summary(d, "2026-11", pap)
    assert s["by_cat"] == {"Énergie": 84.12, "Internet & téléphone": 29.99} and s["income"] == 1801.22 and len(s["papiers"]) == 2


def test_profil_iphone_calendrier_et_contacts():
    import plistlib
    import iphone
    p = plistlib.loads(iphone.profil("maman", "https", "maison.exemple.fr", "abcd-efgh", "maman", avec_ca=False))
    types = {x["PayloadType"]: x for x in p["PayloadContent"]}
    cal, card = types["com.apple.caldav.account"], types["com.apple.carddav.account"]
    assert (cal["CalDAVHostName"], cal["CalDAVPort"], cal["CalDAVUseSSL"], cal["CalDAVPrincipalURL"]) == ("maison.exemple.fr", 443, True, "/dav/maman/")
    assert card["CardDAVPassword"] == "abcd-efgh" and card["CardDAVUsername"] == "maman"
    p = plistlib.loads(iphone.profil("maman", "http", "192.168.1.10:8080", "x", "maman"))
    assert p["PayloadContent"][0]["CalDAVPort"] == 8080 and p["PayloadContent"][0]["CalDAVUseSSL"] is False


def test_webdav_mes_fichiers_et_papiers():
    import base64
    import hashlib
    import secrets as sec
    from werkzeug.middleware.dispatcher import DispatcherMiddleware
    from werkzeug.test import Client
    import settings
    import telephones
    avant = store.load("users", {"users": []})
    comptes = []
    for nom, role in (("papa", "admin"), ("maman", "member"), ("leo", "child")):
        sel = sec.token_hex(16)
        comptes.append({"name": nom, "role": role, "salt": sel, "hash": hashlib.pbkdf2_hmac("sha256", b"mdp-" + nom.encode(), bytes.fromhex(sel), 200_000).hex()})
    store.save("users", {"users": comptes})
    try:
        chemin = os.path.join(paperasse.PAPERS_DIR, "Travail", "2026", "paie-maman.pdf")
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "wb") as f:
            f.write(b"%PDF-1.4 paie")
        papier("Travail", "maman", type="Fiche de paie", date="2026-03-31", name="paie-maman.pdf", path="Travail/2026/paie-maman.pdf")
        app = telephones.webdav_app()
        c = Client(DispatcherMiddleware(lambda e, s: s("404 Not Found", []) or [b""], {"/webdav": app}))
        auth_ = lambda n, **h: {"Authorization": "Basic " + base64.b64encode(f"{n}:mdp-{n}".encode()).decode(), **h}  # noqa: E731
        r = c.open("/webdav/papiers/maman/", method="PROPFIND", headers=auth_("maman", Depth="1"))
        assert r.status_code == 207 and "Travail" in r.get_data(as_text=True)
        r = c.open("/webdav/papiers/maman/Travail/2026/", method="PROPFIND", headers=auth_("maman", Depth="1"))
        assert r.status_code == 207 and "paie-maman.pdf" in r.get_data(as_text=True)
        r = c.get("/webdav/papiers/maman/Travail/2026/paie-maman.pdf", headers=auth_("maman"))
        assert r.status_code == 200, r.get_data(as_text=True)[:800]
        assert r.data == b"%PDF-1.4 paie"
        assert c.get("/webdav/papiers/maman/Travail/2026/paie-maman.pdf", headers=auth_("papa")).status_code in (401, 403)
        r = c.open("/webdav/papiers/papa/", method="PROPFIND", headers=auth_("papa", Depth="1"))
        assert "Travail" not in r.get_data(as_text=True)  # la fiche de paie de maman reste à elle
        assert c.put("/webdav/papiers/maman/Travail/x.pdf", data=b"x", headers=auth_("maman")).status_code in (403, 405)
        # Mes fichiers : écriture dans son dossier, rien chez les autres (enfants compris)
        assert c.put("/webdav/mesfichiers/leo/devoirs.txt", data=b"maths", headers=auth_("leo")).status_code in (201, 204)
        assert open(os.path.join(os.environ["DOCS_DIR"], "Personnel", "leo", "devoirs.txt"), "rb").read() == b"maths"
        assert c.get("/webdav/mesfichiers/leo/devoirs.txt", headers=auth_("maman")).status_code in (401, 403)
        assert settings.enabled("paperasse")
    finally:
        store.save("users", avant)


def test_onglets_par_theme_communs(famille):
    import budget
    import themes
    assert themes.theme_papier({"type": "Facture d'énergie", "category": "Factures"}) == "energie"
    assert themes.theme_papier({"type": "Facture", "category": "Factures", "issuer": "Orange"}) == "telecom"
    assert themes.theme_papier({"type": "Devis", "category": "Maison"}) == "logement"
    assert themes.theme_papier({"type": "Fiche de paie", "category": "Travail"}) == "travail"
    assert themes.theme_budget("Courses") == "achats" and themes.theme_budget("Énergie") == "energie"
    papier("Factures", "maman", type="Facture d'énergie", issuer="EDF", date=date.today().isoformat(), amount=70.0)
    store.save(budget.key("maman"), {**budget.EMPTY, "accounts": [{"id": "c1", "name": "Courant"}],
                                     "tx": [{"id": "t1", "date": date.today().isoformat(), "label": "PRLV ENGIE", "amount": -55.5, "account": "c1", "category": "Énergie", "note": ""}]})
    c = appli()
    c.register_blueprint(themes.bp)
    cl = c.test_client()
    lst = {t["id"]: t for t in cl.get("/api/themes", headers={"X-Compte": "maman"}).get_json()["themes"]}
    assert lst["energie"]["papiers"] >= 1 and lst["energie"]["montant"] >= 125.5
    d = cl.get("/api/themes/energie", headers={"X-Compte": "maman"}).get_json()
    labels = {o["label"] for o in d["operations"]}
    assert "PRLV ENGIE" in labels and any("EDF" in x for x in labels)  # relevé + facture pas encore prélevée
    assert any(p.get("issuer") == "EDF" for p in d["papiers"]) and d["sorties"] >= 125.5
    assert cl.get("/api/themes/inconnu", headers={"X-Compte": "maman"}).status_code == 400
