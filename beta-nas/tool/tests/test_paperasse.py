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


DEVIS = "PLOMBERIE DUPONT\n12 rue des Lilas 67000 Strasbourg\nDevis n 42 du 03/02/2026\nRemplacement chauffe-eau\nTotal 890,00 EUR"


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
