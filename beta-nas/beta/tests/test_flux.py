"""Bêta home plus rapide : état tenu à jour en direct (flux de Home Assistant), commandes sans relecture,
pièces et appareils gardés en mémoire."""

import asyncio
import json

import httpx


def _client_ha(monkeypatch, appels):
    from app import homeassistant

    def reponse(requete):
        appels.append(requete.url.path)
        if requete.url.path == "/api/states":
            return httpx.Response(200, json=[{"entity_id": "light.salon", "state": "off", "attributes": {"friendly_name": "Salon"}}])
        if requete.url.path == "/api/template":
            corps = json.loads(requete.content)["template"]
            if "areas()" in corps:
                return httpx.Response(200, text=json.dumps([["salon", "Salon", "Rez-de-chaussée", ["light.salon"]]]))
            return httpx.Response(200, text=json.dumps({"entites": [["light.salon", "d1"]], "appareils": [["d1", "Lampe", "IKEA", "Tradfri"]]}))
        return httpx.Response(404)
    ha = homeassistant.HomeAssistant("http://ha:8123", "j", "conversation.home_assistant")
    ha._client = httpx.AsyncClient(base_url="http://ha:8123", transport=httpx.MockTransport(reponse))
    ha._registre, ha._registre_instant = {}, 1e12  # pas de WebSocket dans le test
    return ha


def test_pieces_et_appareils_gardes_en_memoire(monkeypatch):
    appels = []
    ha = _client_ha(monkeypatch, appels)

    async def deux_fois():
        a = await ha.maison()
        b = await ha.maison()
        return a, b
    a, b = asyncio.run(deux_fois())
    assert b["appareils"][0]["etage"] == "Rez-de-chaussée" and b["appareils"][0]["appareil"] == "d1"
    assert appels.count("/api/states") == 2 and appels.count("/api/template") == 2  # pièces et appareils lus une fois
    ha.oublier_pieces()
    asyncio.run(ha.maison())
    assert appels.count("/api/template") == 4


def test_flux_tient_la_memoire_a_jour_et_commande_sans_relire(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app import main
    from app.routeur import Routeur
    from app.settings import Settings

    monkeypatch.setenv("BETA_TOKEN", "secret")
    monkeypatch.setenv("BETA_CONFIG", str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ALERTES", "non")

    class HA:
        lectures, services = 0, []

        async def maison(self, motif_voiture="fordpass"):
            HA.lectures += 1
            return {"appareils": [{"id": "light.salon", "nom": "Salon", "etat": "off", "piece": "Salon", "piece_id": "salon",
                                   "etage": "RDC", "attr": {"supported_color_modes": ["brightness"]}}],
                    "appareils_ha": {}, "personnes": [{"id": "person.lea", "nom": "Léa", "etat": "not_home"}], "voiture": [],
                    "domicile": None, "meteo": {"id": "weather.maison", "etat": "sunny", "temperature": 21}}

        async def attributs(self, entite):
            raise AssertionError("les attributs sont déjà en mémoire")

        async def service(self, domaine, service, donnees):
            HA.services.append((domaine, service, donnees))

    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        main.etat["routeur"] = Routeur(Settings(), HA(), None, None, extras=main._commandes_beta)
        main._maison_cache["valeur"] = None
        main._flux["vivant"] = True
        file = asyncio.Queue(maxsize=10)
        main._flux["abonnes"].add(file)
        try:
            assert c.get("/v1/maison/etat").json()["appareils"][0]["etat"] == "off"
            assert c.post("/v1/maison/action", json={"entite": "light.salon", "action": "luminosite", "valeur": 40}).json() == {"ok": True}
            assert HA.services == [("light", "turn_on", {"entity_id": "light.salon", "brightness_pct": 40})]
            # Home Assistant annonce le changement : la mémoire suit, la page reçoit juste ce qui change
            main._changement({"entity_id": "light.salon", "state": "on", "attributes": {"brightness": 102, "friendly_name": "Salon"}})
            main._changement({"entity_id": "person.lea", "state": "home", "attributes": {}})
            main._changement({"entity_id": "sun.sun", "state": "below_horizon", "attributes": {}})  # ignoré
            assert file.get_nowait() == {"id": "light.salon", "etat": "on", "attr": {"brightness": 102}}
            assert file.get_nowait()["personne"]["etat"] == "home" and file.empty()
            etat_ = c.get("/v1/maison/etat").json()
            assert etat_["appareils"][0]["etat"] == "on" and etat_["personnes"][0]["etat"] == "home"
            assert HA.lectures == 1  # rien relu : tout est venu du flux
            main._changement({"entity_id": "light.nouvelle", "state": "on", "attributes": {}})
            assert file.get_nowait() == {"recharger": True}
            c.get("/v1/maison/etat")
            assert HA.lectures == 2
        finally:
            main._flux["abonnes"].discard(file)
            main._flux["vivant"] = False


def test_commande_de_groupe():
    import pytest

    from app import maison
    appels = maison.commande_groupe(["light.salon", "light.cuisine", "switch.radiateur", "light.salon"], "eteindre")
    assert appels == [("light", "turn_off", {"entity_id": ["light.salon", "light.cuisine"]}),
                      ("switch", "turn_off", {"entity_id": ["switch.radiateur"]})]
    for interdit in (["lock.porte"], ["cover.garage"], ["alarm_control_panel.maison"], ["valve.eau"]):
        with pytest.raises(maison.ActionRefusee):
            maison.commande_groupe(interdit, "eteindre")
    with pytest.raises(maison.ActionRefusee):
        maison.commande_groupe(["switch.radiateur"], "allumer")
