"""Paperasse plus intelligent : apprentissage des émetteurs, IA locale, dossiers de catégorie sur le NAS."""

import os
import sys
import tempfile
import time

import pytest

BASE = tempfile.mkdtemp()
os.environ.setdefault("DATA_DIR", os.path.join(BASE, "data"))
os.environ["DOCS_DIR"] = os.path.join(BASE, "documents")
os.environ["WORK_DIR"] = os.path.join(BASE, "work")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import doctype  # noqa: E402
import paperasse  # noqa: E402
import reconnaissance  # noqa: E402
import store  # noqa: E402


def pdf(chemin, lignes):
    flux = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(f"({l}) '" for l in lignes) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            f"<< /Length {len(flux.encode('latin-1'))} >>\nstream\n{flux}\nendstream"]
    out, pos = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        pos.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{p:010d} 00000 n \n" for p in pos).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF".encode()
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "wb") as f:
        f.write(out)


@pytest.fixture(autouse=True)
def propre(monkeypatch):
    store.save("paperasse/appris", {"emetteurs": {}})
    monkeypatch.setattr(reconnaissance, "IA_URL", "")


# texte que les mots-clés ne savent pas classer (« Devis » serait reconnu tout seul, dans Maison)
DEVIS = "PLOMBERIE DUPONT\n12 rue des Lilas 67000 Strasbourg\nProposition n 42 du 03/02/2026\nRemplacement chauffe-eau\nTotal 890,00 EUR"


def test_apprend_l_emetteur():
    avant = reconnaissance.reconnaitre(DEVIS, "scan001.pdf", ia=False)
    assert avant["category"] == "Autres" and avant["confidence"] == "faible"
    assert reconnaissance.apprendre("Logement", "Devis de travaux", "Plomberie Dupont SARL")
    apres = reconnaissance.reconnaitre(DEVIS, "scan002.pdf", ia=False)
    assert (apres["category"], apres["type"], apres["confidence"], apres["source"]) == ("Logement", "Devis de travaux", "haute", "appris")
    assert apres["suggested_name"].startswith("2026-02-03") and "Devis de travaux" in apres["suggested_name"]
    reconnaissance.oublier("plomberie dupont")
    assert reconnaissance.reconnaitre(DEVIS, "x.pdf", ia=False)["category"] == "Autres"
    assert not reconnaissance.apprendre("Autres", "x", "Truc")  # « Autres » ne s'apprend pas


def test_ia_locale_complete(monkeypatch):
    monkeypatch.setattr(reconnaissance, "IA_URL", "http://ollama:11434")
    monkeypatch.setattr(reconnaissance, "demander_ia", lambda t, n: {
        "papier": True, "categorie": "Logement", "type": "Devis de travaux", "emetteur": "Plomberie Dupont",
        "date": "2026-02-03", "montant": "890,00", "echeance": "", "titre": "Devis chauffe-eau"})
    info = reconnaissance.reconnaitre(DEVIS, "scan.pdf")
    assert (info["category"], info["issuer"], info["amount"], info["source"]) == ("Logement", "Plomberie Dupont", 890.0, "IA locale")
    monkeypatch.setattr(reconnaissance, "demander_ia", lambda t, n: {"papier": False})
    assert reconnaissance.reconnaitre("Notice de montage de l'étagère, étape 1 visser les pieds", "notice.pdf")["papier"] is False


def test_ia_jamais_pour_un_emetteur_appris(monkeypatch):
    reconnaissance.apprendre("Logement", "Devis de travaux", "Plomberie Dupont")
    monkeypatch.setattr(reconnaissance, "IA_URL", "http://ollama:11434")
    monkeypatch.setattr(reconnaissance, "demander_ia", lambda t, n: pytest.fail("IA appelée pour rien"))
    assert reconnaissance.reconnaitre(DEVIS, "a.pdf")["source"] == "appris"


def test_dossiers_de_categorie_et_lisez_moi():
    paperasse.preparer_dossiers()
    for cat in doctype.CATEGORY_NAMES + ["À classer"]:
        assert os.path.isdir(os.path.join(paperasse.PAPERS_DIR, cat)), cat
    texte = open(os.path.join(paperasse.PAPERS_DIR, "LISEZ-MOI.txt"), encoding="utf-8").read()
    assert "Santé" in texte and "ordonnances" in texte and "À classer" in texte


def test_fichier_pose_dans_un_dossier_de_categorie():
    paperasse.preparer_dossiers()
    paperasse.start()
    chemin = os.path.join(paperasse.PAPERS_DIR, "Logement", "devis.pdf")
    pdf(chemin, ["PLOMBERIE DUPONT", "Devis du 03/02/2026", "Remplacement chauffe-eau", "Total 890,00 EUR"])
    vieux = time.time() - 60
    os.utime(chemin, (vieux, vieux))
    seen = {}
    assert paperasse.releve_dossiers(seen) == []  # premier passage : on attend qu'il ne bouge plus
    taches = paperasse.releve_dossiers(seen)
    assert len(taches) == 1 and not os.path.exists(chemin)
    for _ in range(100):
        if paperasse._status[taches[0]]["done"]:
            break
        time.sleep(0.1)
    assert paperasse._status[taches[0]]["error"] is None
    doc = next(d for d in paperasse.load()["docs"].values() if d["original"] == "devis.pdf")
    assert doc["status"] == "filed" and doc["category"] == "Logement" and doc["path"].startswith("Logement/2026/")
    assert os.path.exists(os.path.join(paperasse.PAPERS_DIR, doc["path"]))
    assert "plomberie dupont" in reconnaissance.appris()["emetteurs"]  # l'émetteur est appris pour la suite


def attendre(job):
    for _ in range(150):
        if paperasse._status[job]["done"]:
            return paperasse._status[job]
        time.sleep(0.1)
    raise AssertionError("traitement trop long")


def deposer(nom, lignes, categorie=None):
    tmp = os.path.join(BASE, "entrants", nom)
    pdf(tmp, lignes)
    return attendre(paperasse.ingest_file(tmp, "local", "test", preset={"category": categorie, "apprendre": True} if categorie else None))


def doc_de(original):
    return [d for d in paperasse.load()["docs"].values() if d["original"] == original]


def test_doublons_a_l_arrivee():
    import rangements
    paperasse.start()
    lignes = ["GARAGE MARTIN", "Facture du 10/01/2026", "Vidange et filtres", "Total TTC 180,00 EUR"]
    assert deposer("garage.pdf", lignes, "Véhicule")["error"] is None
    st = deposer("garage-copie.pdf", lignes, "Véhicule")  # le même papier une deuxième fois
    assert st["step"] == "Déjà dans Paperasse" and not doc_de("garage-copie.pdf")
    assert not os.path.exists(os.path.join(paperasse.DOCS_DIR, ".corbeille", "Doublons", "garage-copie.pdf"))  # supprimée (réglage par défaut)
    # même émetteur, même date, même montant mais fichier différent (nouveau scan) : signalé, pas rangé tout seul
    deposer("garage-scan.pdf", lignes + ["Merci de votre visite"], "Véhicule")
    d = doc_de("garage-scan.pdf")[0]
    assert d["status"] == "inbox" and d["doublon_possible"] == doc_de("garage.pdf")[0]["id"]
    assert any(gr["genre"] == "probables" for gr in rangements.doublons()) is False  # l'un n'est pas encore rangé
    paperasse.file_doc(d["id"], {}, apprendre=True)
    assert any(gr["genre"] == "probables" and len(gr["docs"]) == 2 for gr in rangements.doublons())


def test_analyser_mes_rangements():
    import rangements
    paperasse.start()
    deposer("box1.pdf", ["FIBRE DUVAL TELECOM", "Facture du 05/01/2026", "Forfait fibre", "Total TTC 39,99 EUR"], "Factures")
    deposer("box2.pdf", ["FIBRE DUVAL TELECOM", "Facture du 05/02/2026", "Forfait fibre", "Total TTC 41,99 EUR"], "Factures")
    deposer("box3.pdf", ["FIBRE DUVAL TELECOM", "Facture du 05/03/2026", "Forfait fibre", "Total TTC 42,99 EUR"], "Factures")
    d1, d2 = doc_de("box1.pdf")[0], doc_de("box2.pdf")[0]
    # tu déplaces toi-même deux factures dans Logement sur le NAS (explorateur de fichiers)
    for d in (d1, d2):
        vers = os.path.join(paperasse.PAPERS_DIR, "Logement", "2026", os.path.basename(d["path"]))
        os.makedirs(os.path.dirname(vers), exist_ok=True)
        os.rename(os.path.join(paperasse.PAPERS_DIR, d["path"]), vers)
    # et tu copies un papier directement dans un dossier d'année
    pdf(os.path.join(paperasse.PAPERS_DIR, "Assurances", "2026", "attestation.pdf"),
        ["MUTUELLE ROCHE", "Attestation d'assurance habitation", "Valable du 01/01/2026 au 31/12/2026"])
    r = rangements.analyser("local")
    assert {(x["de"], x["vers"]) for x in r["deplaces"]} == {("Factures", "Logement")} and len(r["deplaces"]) == 2
    assert doc_de("box1.pdf")[0]["category"] == "Logement" and doc_de("box1.pdf")[0]["path"].startswith("Logement/2026/")
    assert reconnaissance.appris()["emetteurs"]["fibre duval telecom"]["category"] == "Logement"  # 2 contre 1
    duval = [x for x in r["a_reclasser"] if "duval" in (x["issuer"] or "").lower()]
    assert [x["name"] for x in duval] == [doc_de("box3.pdf")[0]["name"]]  # la 3e : à ranger comme les autres
    assert r["nouveaux"] == 1
    for _ in range(150):
        if doc_de("attestation.pdf") and doc_de("attestation.pdf")[0]["status"] == "filed":
            break
        time.sleep(0.1)
    assert doc_de("attestation.pdf")[0]["category"] == "Assurances"
    # « Ranger comme les autres » (route de la page)
    from app import app
    rep = app.test_client().post("/api/papers/reclasser", json={"ids": [x["id"] for x in duval]}).get_json()
    assert rep["faits"] == 1 and doc_de("box3.pdf")[0]["category"] == "Logement"


def test_lecture_des_emetteurs_et_titres():
    paie = ("ACME INDUSTRIES SAS                    BULLETIN DE PAIE\n12 avenue de l'Europe 67300 Schiltigheim     Période du 01/03/2026 au 31/03/2026\n"
            "SIRET 123 456 789 00012                M. JEAN DURAND\nMatricule 0042   Date d'entrée 01/09/2019\nSalaire de base 2 450,00\n"
            "Cotisations salariales URSSAF\nNet à payer avant impôt sur le revenu 1 912,34\nNet à payer 1 801,22 €")
    r = doctype.analyze(paie, "scan_0001.pdf")
    assert (r["issuer"], r["type"], r["date"]) == ("Acme Industries", "Fiche de paie", "2026-03-31")
    assert r["suggested_name"] == "2026-03-31 Acme Industries - Fiche de paie mars 2026.pdf"
    releve = ("CREDIT AGRICOLE ALSACE VOSGES          RELEVE DE COMPTE\n                du 01/11/2026 au 30/11/2026\nM. JEAN DURAND   IBAN FR76 1234\n"
              "Ancien solde créditeur au 31/10/2026  1 234,56\n03/11 PRLV SEPA AMAZON PAYMENTS 45,99\n08/11 PRLV FREE MOBILE 19,99\nNouveau solde créditeur 2 001,10")
    r = doctype.analyze(releve, "x.pdf")
    assert (r["issuer"], r["date"]) == ("Crédit Agricole", "2026-11-30")
    artisan = ("                 FACTURE N° 2026-118\nPLOMBERIE MARTIN                       Date : 20/11/2026\n5 rue du Moulin 67100 Strasbourg   Client : Mme Sophie Durand\n"
               "Remplacement du chauffe-eau, fourniture et pose\nTotal TTC 1 240,00 €\nPlomberie Martin SARL au capital de 5 000 € - SIRET 812 345 678 00019")
    assert doctype.analyze(artisan, "x.pdf")["issuer"] == "Plomberie Martin"
    assert doctype.analyze("Free Mobile\nFacture n° 1 du 05/10/2026\nForfait 19,99 €\nTotal TTC 19,99 €", "x.pdf")["type"] == "Facture internet / téléphone"
    assert not doctype.lisible("xqzpt rrkkl zzwq mmnbv pplkj trwqz hgfds qwrtz xcvbn bbbbb") and doctype.lisible(paie)


def test_retrier_corrige_un_vieux_nom():
    d = deposer("scan_0042.pdf", ["ACME INDUSTRIES SAS", "BULLETIN DE PAIE", "Periode du 01/04/2026 au 30/04/2026",
                                   "Salaire de base 2 450,00", "Cotisations salariales URSSAF", "Net a payer avant impot 1 912,34"])
    doc = paperasse.load()["docs"][d["doc"]]
    doc.update(issuer="Urssaf", name="scan_0042.pdf", status="filed", valide=False)
    paperasse.save_doc(doc)
    import rangements
    prop = next(p for p in rangements.retrier() if p["id"] == doc["id"])
    assert prop["changes"]["issuer"]["apres"] == "Acme Industries"
    assert prop["nouveau_nom"] == "2026-04-30 Acme Industries - Fiche de paie avril 2026.pdf"


def test_copies_identiques_supprimees_pour_de_bon(monkeypatch):
    import explorateur
    import rangements
    paperasse.start()
    lignes = ["CABINET WEBER", "Note d'honoraires du 03/03/2026", "Consultation patient 60,00 EUR"]
    assert deposer("weber.pdf", lignes, "Santé")["error"] is None
    garde = doc_de("weber.pdf")[0]
    original = paperasse.abs_path(garde)
    assert not rangements.effacer_copie(original, garde)  # jamais le fichier rangé lui-même
    # une copie posée à la main dans un dossier d'année : supprimée par « Analyser mes rangements »
    copie = os.path.join(os.path.dirname(original), "weber (copie).pdf")
    with open(original, "rb") as a, open(copie, "wb") as b:
        b.write(a.read())
    res = rangements.analyser("local")
    assert not os.path.exists(copie) and os.path.exists(original) and res["doublons_supprimes"] >= 1
    # la même chose ailleurs sur le NAS : supprimée par l'analyse « Sur le NAS » (mode « déplacer »)
    nas = os.path.join(BASE, "nas")
    ailleurs = os.path.join(nas, "volume1", "Bureau", "weber scan.pdf")
    os.makedirs(os.path.dirname(ailleurs), exist_ok=True)
    with open(original, "rb") as a, open(ailleurs, "wb") as b:
        b.write(a.read())
    os.utime(ailleurs, (time.time() - 3600, time.time() - 3600))
    monkeypatch.setattr(explorateur, "NAS_ROOT", nas)
    explorateur.analyse()
    assert not os.path.exists(ailleurs) and os.path.exists(original)
