"""Bot Discord : commandes valides pour Discord, accès, et appels à Bêta / Bêta Tool (réseau simulé)."""

import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.update(BETA_TOKEN="secret", BETA_TOOL_JETON="bt_x", BETA_TOOL_LIEN="http://nas:8080")

import actions  # noqa: E402
import bot  # noqa: E402


def test_commandes_valides_pour_discord():
    noms = set()
    for c in bot.bot.tree.get_commands():
        assert c.name == c.name.lower() and len(c.name) <= 32 and c.name.isascii(), c.name
        assert 1 <= len(c.description) <= 100, (c.name, len(c.description))
        noms.add(c.name)
    assert {"beta", "maison", "camera", "energie", "colis", "agenda", "courses", "telecharger", "envoyer", "aide"} <= noms
    assert len(noms) <= 100


def test_utilisateurs_autorises():
    assert bot.utilisateurs("123456789012345678=Bastien, 987654321098765432=julie;abc=x") == {
        123456789012345678: "bastien", 987654321098765432: "julie"}
    assert bot.utilisateurs("") == {}


@pytest.fixture
def reseau(monkeypatch):
    appels = []

    def repondre(req: httpx.Request):
        appels.append((req.method, str(req.url), req.headers.get("Authorization"), req.content))
        chemin = req.url.path
        if chemin == "/v1/texte":
            corps = json.loads(req.content)
            return httpx.Response(200, json={"reponse": f"OK : {corps['texte']} ({corps['personne']})"})
        if chemin == "/v1/maison/etat":
            return httpx.Response(200, json={
                "appareils": [{"id": "light.salon", "nom": "Lustre", "etat": "on", "piece": "Salon"},
                              {"id": "binary_sensor.porte", "nom": "Porte", "etat": "on", "piece": "Entrée", "attr": {"device_class": "door"}},
                              {"id": "camera.jardin", "nom": "Jardin", "etat": "idle"}],
                "groupes": [{"nom": "Lustre", "principal": "light.salon", "piece": "Salon"}],
                "personnes": [{"nom": "Bastien", "etat": "home"}], "meteo": {"etat": "sunny", "temperature": 18}})
        if chemin == "/v1/cameras":
            return httpx.Response(200, json=[{"id": "abc", "nom": "Entrée"}])
        if chemin in ("/v1/cameras/abc/image", "/v1/maison/camera/camera.jardin"):
            return httpx.Response(200, content=b"JPEG")
        if chemin == "/api/v1/command":
            return httpx.Response(200, json={"speech": "C'est noté : Lait sur la liste de courses.", "link": "#/recettes/courses"})
        if chemin == "/api/v1/ext/upload":
            return httpx.Response(200, json={"label": "Paperasse", "detail": "Lecture en cours", "link": "#/paperasse"})
        if chemin == "/api/v1/ext/video":
            return httpx.Response(200, json={"ids": ["x"]})
        if chemin == "/v1/bouton":
            corps = json.loads(req.content)
            return httpx.Response(200, json={"ok": True, "texte": f"✅ Charge acceptée par {corps['par']} ({corps['id']})"})
        return httpx.Response(404, json={"detail": "inconnu"})

    vrai = httpx.AsyncClient
    monkeypatch.setattr(actions.httpx, "AsyncClient", lambda **k: vrai(transport=httpx.MockTransport(repondre), **k))
    return appels


def test_parler_et_maison(reseau):
    r = asyncio.run(actions.parler("allume le salon", "bastien"))
    assert r.texte == "OK : allume le salon (bastien)" and reseau[0][2] == "Bearer secret"
    m = asyncio.run(actions.maison())
    assert "18°" in m.texte and "à la maison" in m.texte
    champs = dict(m.champs)
    assert "💡 Lustre" in champs["Salon"] and "🚪 Porte ouvert" in champs["Entrée"]


def test_cameras(reseau):
    assert asyncio.run(actions.cameras()) == [("Entrée", "cam:abc"), ("Jardin", "ha:camera.jardin")]
    assert asyncio.run(actions.camera("ha:camera.jardin")).image == b"JPEG"
    assert asyncio.run(actions.camera("entrée")).image == b"JPEG"  # nom tapé à la main


def test_bete_tool(reseau):
    r = asyncio.run(actions.commande_tool("ajoute du lait à la liste de courses", "🛒 Courses"))
    assert "Lait" in r.texte and r.lien == "http://nas:8080/#/recettes/courses" and reseau[-1][2] == "Bearer bt_x"
    f = asyncio.run(actions.envoyer_fichier("facture.pdf", b"%PDF"))
    assert "Paperasse" in f.texte
    v = asyncio.run(actions.telecharger("https://youtu.be/x", audio=True))
    assert "musique" in v.texte and json.loads(reseau[-1][3])["mode"] == "audio"
    with pytest.raises(actions.Erreur):
        asyncio.run(actions.telecharger("pas un lien"))


def test_embed():
    e, f = bot.embed(actions.Reponse("texte", titre="T", champs=[("a", "b")], image=b"x"))
    assert e.title == "T" and e.fields[0].name == "a" and f is not None


def test_notifications_dans_le_salon(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    envoyes = []

    class Salon:
        async def send(self, content=None, embed=None):
            envoyes.append((content, embed.title, embed.description))

    monkeypatch.setattr(bot, "SALON", 42)
    monkeypatch.setattr(bot.bot, "get_channel", lambda i: Salon() if i == 42 else None)

    async def scenario():
        app = web.Application()
        app.router.add_post("/notifier", bot.bot.recevoir)
        async with TestClient(TestServer(app)) as c:
            assert (await c.post("/notifier", json={"titre": "x"})).status == 401
            r = await c.post("/notifier", json={"titre": "💧 Fuite d'eau", "message": "Cuisine"}, headers={"Authorization": "Bearer secret"})
            assert (await r.json())["envoyes"] == 1
            await c.post("/notifier", json={"titre": "📦 Colis livré", "message": "Casque"}, headers={"Authorization": "Bearer secret"})
    asyncio.run(scenario())
    assert envoyes == [("@here", "💧 Fuite d'eau", "Cuisine"), (None, "📦 Colis livré", "Casque")]


def test_boutons_de_notification(reseau):
    async def scenario():
        vue = bot.boutons([{"id": "charge:oui:0a1b2c3d", "titre": "✅ Accepter"}, {"id": "charge:non:0a1b2c3d", "titre": "❌ Refuser"}])
        return [(b.custom_id, b.style, b.label) for b in vue.children], bot.boutons([])
    liste, rien = asyncio.run(scenario())
    assert rien is None
    assert liste[0][0] == "beta:charge:oui:0a1b2c3d" and liste[0][1] == bot.discord.ButtonStyle.success
    assert liste[1][1] == bot.discord.ButtonStyle.danger and all(len(c) <= 100 for c, _, _ in liste)
    assert asyncio.run(actions.bouton("charge:oui:0a1b2c3d", "bastien")) == "✅ Charge acceptée par bastien (charge:oui:0a1b2c3d)"


def test_mot_de_passe():
    from verrou import Verrou
    t = [1000.0]
    v = Verrou("Sésame 42", minutes=10, horloge=lambda: t[0])
    assert v.actif and not v.ouvert(1)
    assert v.correspond(" Sésame 42 ") and not v.correspond("allume le salon")
    assert v.restants(1) == 5  # correspond ne compte pas d'erreur
    assert not v.essayer(1, "sesame") and v.restants(1) == 4
    assert v.essayer(1, "Sésame 42") and v.ouvert(1) and not v.ouvert(2)  # chacun le sien
    t[0] += 601
    assert not v.ouvert(1)  # redemandé après 10 minutes
    for _ in range(5):
        v.essayer(2, "faux")
    assert v.bloque(2) and not v.essayer(2, "Sésame 42")  # même le bon attend la pause
    t[0] += 601
    assert v.essayer(2, "Sésame 42")
    v.mettre_en_attente(3, "allume le salon")
    assert v.en_attente(3) == "allume le salon"
    t[0] += 121
    assert v.en_attente(3) is None
    v.fermer(2)
    assert not v.ouvert(2)
    assert Verrou("").ouvert(1) and not Verrou("").actif  # sans mot de passe réglé : ouvert
