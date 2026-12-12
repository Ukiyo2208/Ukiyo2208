"""Bêta IA : une seule discussion, l'IA de la maison d'abord, Mammouth seulement si on le demande (et avec une clé)."""

from fastapi.testclient import TestClient

from app import aiguillage


def test_on_comprend_quand_on_veut_mammouth_ou_revenir():
    assert aiguillage.veut_mammouth("J'aimerais parler à ma Mammouth IA")
    assert aiguillage.veut_mammouth("passe sur mammouth")
    assert not aiguillage.veut_mammouth("c'est quoi mammouth ?")
    assert not aiguillage.veut_mammouth("Allume le salon")
    assert aiguillage.veut_local("reviens en local") and aiguillage.veut_local("quitte Mammouth")
    assert aiguillage.accepte("oui vas-y") and not aiguillage.accepte("non merci")
    assert aiguillage.trop_complique("écris-moi un script python qui trie mes photos")
    assert not aiguillage.trop_complique("Quelle heure est-il ?")
    assert aiguillage.modele_par_defaut(["x", "claude-sonnet-4-5"]) == "claude-sonnet-4-5"


class FauxMammouth:
    def __init__(self, cle):
        self.cle, self.recu = cle, []

    @property
    def configure(self):
        return bool(self.cle)

    async def modeles(self):
        return ["gpt-4.1"]

    async def discuter(self, modele, messages, systeme=""):
        self.recu.append(messages)
        return {"texte": f"réponse de {modele}", "modele": modele}

    async def fermer(self):
        pass


def _client(monkeypatch, tmp_path, cle):
    from app import main

    monkeypatch.setenv("BETA_TOKEN", "secret")
    monkeypatch.setenv("BETA_CONFIG", str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ALERTES", "non")
    monkeypatch.setenv("BETA_DONNEES", str(tmp_path / "donnees"))
    faux = FauxMammouth(cle)
    monkeypatch.setattr(main, "_mammouth", lambda: faux)
    return main, faux


def test_sans_cle_on_reste_a_la_maison(monkeypatch, tmp_path):
    main, faux = _client(monkeypatch, tmp_path, "")
    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        r = c.post("/v1/discussion", json={"texte": "je veux parler à Mammouth"}).json()
        assert r["mammouth"] is False and r["route"] == "bascule:sans_cle"
        r = c.post("/v1/discussion", json={"texte": "écris-moi un script python", "mammouth": True}).json()
        assert r["mammouth"] is False and not r["proposition"]
    assert faux.recu == []


def test_avec_cle_on_bascule_on_propose_et_on_revient(monkeypatch, tmp_path):
    main, faux = _client(monkeypatch, tmp_path, "cle")
    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        r = c.post("/v1/discussion", json={"texte": "J'aimerais parler à ma Mammouth IA"}).json()
        assert r["mammouth"] and r["modele"] == "gpt-4.1" and faux.recu == []
        r = c.post("/v1/discussion", json={"texte": "Bonjour", "mammouth": True, "modele": "gpt-4.1"}).json()
        assert r["route"] == "mammouth" and r["reponse"] == "réponse de gpt-4.1"
        r = c.post("/v1/discussion", json={"texte": "reviens en local", "mammouth": True}).json()
        assert r["mammouth"] is False and len(faux.recu) == 1
        # Trop lourd pour la maison : Bêta répond en local et propose Mammouth ; « oui » renvoie la question
        q = "écris-moi un script python qui renomme mes photos"
        r = c.post("/v1/discussion", json={"texte": q}).json()
        assert r["proposition"] and r["mammouth"] is False
        fil = [{"role": "user", "content": q}, {"role": "assistant", "content": r["reponse"]}]
        r = c.post("/v1/discussion", json={"texte": "oui", "propose": True, "historique": fil}).json()
        assert r["route"] == "mammouth" and faux.recu[-1][-1]["content"] == q
