"""Mémoire perso, mode cinéma, souvenirs, trajets, carnet de la voiture, Wi-Fi, invités, plantes, courses."""

import asyncio
import json
from datetime import date, datetime

from app import commandes, quotidien as q, resume


def test_memoire(tmp_path):
    m = q.Memoire.charger(tmp_path / "memoire.json")
    action, quoi = q.comprendre_memoire("Retiens que le passeport est dans le tiroir du bureau")
    assert action == "retenir" and quoi == "le passeport est dans le tiroir du bureau"
    m.retenir(quoi)
    m.retenir("Les clés de la cave sont sur le clou")
    assert q.reponse_memoire(m.chercher(q.comprendre_memoire("Où est le passeport ?")[1])) == "Le passeport est dans le tiroir du bureau."
    assert q.reponse_memoire(m.chercher("où j'ai rangé les clés de la cave")) == "Les clés de la cave sont sur le clou."
    m.retenir("Le passeport est dans la valise bleue")  # même sujet : remplace l'ancienne note
    assert [n["texte"] for n in m.notes if "passeport" in n["texte"]] == ["Le passeport est dans la valise bleue"]
    assert json.loads((tmp_path / "memoire.json").read_text())["notes"][0]["texte"] == "Le passeport est dans la valise bleue"
    assert q.comprendre_memoire("oublie le passeport")[0] == "oublier"
    assert len(m.oublier("passeport")) == 1 and m.chercher("passeport") == []
    assert m.chercher("trottinette") == [] and q.reponse_memoire([]) == ""
    assert q.comprendre_memoire("allume la lumière") is None


def test_commandes_du_quotidien():
    r = commandes.reconnaitre
    assert (r("Mode cinéma").type, r("Mode cinéma").action) == ("cinema", "lancer")
    assert r("fin du film").action == "arreter"
    assert r("combien de kilomètres ce mois-ci ?").type == "carnet"
    i = r("combien de temps pour aller au travail ?")
    assert i.type == "trajet" and i.detail == "travail"
    assert r("où est le passeport ?").type == "memoire"
    assert r("où est ma facture EDF").type == "beta_tool"  # un papier numérique : Bêta Tool
    assert r("Combien j'ai payé d'électricité l'an dernier ?").type == "beta_tool"  # pas la consommation du jour
    assert r("quand expire l'assurance ?").type == "beta_tool"
    assert r("combien j'ai consommé aujourd'hui").type == "energie"


def test_mode_cinema_sans_garage():
    r = q.Reglages(cinema_lumieres=["light.salon"], cinema_volets=["cover.salon", "cover.garage"], cinema_media="media_player.tv", cinema_luminosite=10)
    appareils = [{"id": "light.salon"}, {"id": "cover.salon", "nom": "Volet salon"}, {"id": "cover.garage", "nom": "Porte du garage", "attr": {"device_class": "garage"}},
                 {"id": "media_player.tv", "attr": {"source_list": ["Netflix", "Plex", "YouTube"]}}]
    appels = q.appels_cinema(r, appareils)
    assert ("cover", "close_cover", {"entity_id": ["cover.salon"]}) in appels
    assert ("media_player", "select_source", {"entity_id": "media_player.tv", "source": "Plex"}) in appels
    assert appels[0] == ("light", "turn_on", {"entity_id": ["light.salon"], "brightness_pct": 10, "transition": 3})
    assert all("garage" not in json.dumps(a) for a in appels)
    qq = q.Quotidien()
    qq.regler({"cinema_volets": ["cover.salon", "cover.portail"], "cinema_media": "lock.porte"})
    assert qq.reglages.cinema_volets == ["cover.salon"] and qq.reglages.cinema_media == ""


def test_trajets():
    r = q.Reglages(trajets=[q._trajet({"nom": "Travail", "lat": 45.75, "lon": 4.85, "heure": "08:30"})], trafic_seuil=10)
    lundi = datetime(2026, 12, 14, 7, 45)
    assert [t["nom"] for t in q.trajets_a_verifier(r, lundi)] == ["Travail"]
    assert q.trajets_a_verifier(r, datetime(2026, 12, 13, 7, 45)) == []  # dimanche
    assert q.trajets_a_verifier(r, datetime(2026, 12, 14, 8, 15)) == []  # trop tard pour prévenir
    t = r.trajets[0]
    texte = q.message_trajet(t, {"minutes": 41, "sans_trafic": 25}, 10)
    assert "41 min" in texte and "+16 min" in texte and "08h14" in texte
    assert q.message_trajet(t, {"minutes": 30, "sans_trafic": 25}, 10) is None
    assert q.phrase_trajet(t, {"minutes": 30, "sans_trafic": 25}) == "Pour aller à « Travail », 30 minutes, 5 de plus que d'habitude."


def test_carnet_de_la_voiture(tmp_path):
    qq = q.Quotidien(tmp_path / "quotidien.json")
    for jour, km in (("2026-10-31", 20000), ("2026-11-15", 20600), ("2026-11-30", 21200), ("2026-12-10", 21500)):
        assert q.noter_km(qq, km, jour)
    assert not q.noter_km(qq, 100, "2026-12-11")  # compteur qui recule : lecture fausse
    charges = [{"fin": datetime(2026, 11, 20, 6).timestamp(), "kwh": 30, "euros": 6.0},
               {"fin": datetime(2026, 11, 28, 6).timestamp(), "kwh": 20, "euros": 4.0}]
    c = q.carnet(qq, charges, date(2026, 12, 12))
    nov = next(m for m in c["mois"] if m["mois"] == "2026-11")
    assert nov["km"] == 1200 and nov["euros_100km"] == 0.83 and nov["kwh_100km"] == 4.2
    assert c["compteur"] == 21500 and c["mois"][0]["km"] == 300
    qq.regler({"revision_km": 20000, "revision_derniere_km": 2000})
    assert "dans 500 km" in q.alerte_revision(qq, 21500)
    assert q.alerte_revision(qq, 21600) is None  # une seule fois
    assert q.Quotidien.charger(tmp_path / "quotidien.json").km["2026-12-10"] == 21500


def test_nouvel_appareil_wifi():
    qq = q.Quotidien()
    vus = [{"id": "device_tracker.iphone_papa", "attr": {"source_type": "gps"}}, {"id": "device_tracker.tv", "attr": {"source_type": "router"}}]
    assert q.nouveaux_traceurs(qq, vus) == []  # le premier passage apprend sans prévenir
    vus += [{"id": "device_tracker.inconnu", "nom": "Inconnu", "attr": {"source_type": "router"}},
            {"id": "device_tracker.ipad_invite", "attr": {"source_type": "gps"}}]
    assert [a["id"] for a in q.nouveaux_traceurs(qq, vus)] == ["device_tracker.inconnu"]
    assert q.nouveaux_traceurs(qq, vus) == []


def test_acces_invite_limite():
    qq = q.Quotidien()
    inv = q.creer_invite(qq, "Léa", 48, ["light.salon", "lock.porte", "switch.garage"], "camera.sonnette", maintenant=1000)
    assert inv["lumieres"] == ["light.salon"] and inv["camera"] == "camera.sonnette"
    assert q.invite_valide(qq, inv["jeton"], 1000 + 47 * 3600) and not q.invite_valide(qq, inv["jeton"], 1000 + 49 * 3600)
    assert not q.invite_valide(qq, "faux", 1000)
    try:
        q.creer_invite(qq, "X", 48, ["lock.porte"], "alarm_control_panel.maison")
        raise AssertionError
    except ValueError:
        pass
    assert q.revoquer_invite(qq, inv["jeton"]) and not q.invite_valide(qq, inv["jeton"], 1000)


def test_plantes_et_arrosage():
    appareils = [{"id": "sensor.ficus_moisture", "nom": "Ficus", "etat": "12", "attr": {"device_class": "moisture", "unit_of_measurement": "%"}},
                 {"id": "sensor.basilic_humidite_sol", "nom": "Basilic", "etat": "45", "attr": {"unit_of_measurement": "%"}},
                 {"id": "sensor.salon_humidite", "nom": "Salon", "etat": "10", "attr": {"device_class": "humidity", "unit_of_measurement": "%"}}]
    seches = q.plantes_seches(appareils, 20)
    assert [p["nom"] for p in seches] == ["Ficus"]
    texte, boutons = q.conseil_arrosage(80, seches, "switch.arrosage")
    assert "sauter l'arrosage" in texte and boutons == [{"id": "arrosage:sauter", "titre": "⏸ Pas d'arrosage aujourd'hui"}]
    texte, boutons = q.conseil_arrosage(10, seches, "switch.arrosage")
    assert "Ficus (12 %)" in texte and boutons[0]["id"] == "arrosage:arroser"
    assert q.conseil_arrosage(10, [], "switch.arrosage") is None


def test_courses_au_supermarche():
    qq = q.Quotidien()
    p = [{"id": "person.papa", "nom": "Papa", "etat": "Leclerc"}]
    assert [x["zone"] for x in q.arrivees_magasin(qq, p)] == ["Leclerc"]
    assert q.arrivees_magasin(qq, p) == []  # une fois par visite
    q.arrivees_magasin(qq, [{"id": "person.papa", "etat": "home"}])
    assert len(q.arrivees_magasin(qq, p)) == 1
    texte = q.message_courses("Papa", "Leclerc", [{"text": "Lait", "aisle": "Crèmerie"}, {"text": "Pommes", "aisle": "Fruits et légumes"}, {"text": "Beurre", "aisle": "Crèmerie"}])
    assert texte.startswith("Papa est à Leclerc. Sur la liste (3)") and "Crèmerie : Lait, Beurre" in texte
    assert q.message_courses("Papa", "Leclerc", []) is None


def test_briefing_voiture_et_trajet():
    v = {"champs": {"batterie": {"etat": "24"}, "autonomie": {"etat": "95"}}}
    r = resume.composer({}, [], None, [], None, voiture=v, trajet="Pour aller à « Travail », 25 minutes.")
    assert "La voiture est à 24 %, 95 kilomètres d'autonomie, pense à la brancher." in r["morceaux"]
    assert "Pour aller à « Travail », 25 minutes." in r["morceaux"]


def test_souvenirs_immich(monkeypatch):
    uid = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"

    def repondre(requete):
        assert requete.headers["x-api-key"] == "cle"
        if requete.url.path == "/api/memories":
            return httpx.Response(200, json=[{"data": {"year": 2023}, "assets": [{"id": uid, "type": "IMAGE"}, {"id": "x", "type": "VIDEO"}]}])
        return httpx.Response(404)
    import httpx
    vrai = httpx.AsyncClient
    monkeypatch.setattr(q.httpx, "AsyncClient", lambda **kw: vrai(transport=httpx.MockTransport(repondre), **kw))
    photos = asyncio.run(q.souvenirs_immich("http://immich", "cle", date(2026, 12, 12)))
    assert photos == [{"id": uid, "annees": 3}]
    assert q.legende_souvenir(1) == "Il y a un an, jour pour jour" and q.legende_souvenir(3) == "Il y a 3 ans, jour pour jour"
    assert asyncio.run(q.souvenirs_immich("", "", None)) == []


def test_routes_du_quotidien(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees"), "BETA_TOOL_JETON": "bt_x"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HTTPS_PORT", raising=False)
    appareils = [{"id": "light.salon", "nom": "Salon", "etat": "off", "attr": {}},
                 {"id": "cover.salon", "nom": "Volet salon", "etat": "open", "attr": {}},
                 {"id": "cover.portail", "nom": "Portail", "etat": "closed", "attr": {"device_class": "gate"}},
                 {"id": "camera.sonnette", "nom": "Sonnette", "etat": "idle", "attr": {}},
                 {"id": "switch.arrosage", "nom": "Arrosage", "etat": "on", "attr": {}}]
    personnes = [{"id": "person.papa", "nom": "Papa", "etat": "Carrefour"}]

    async def brute(fraiche=False):
        return {"appareils": appareils, "personnes": personnes, "domicile": {"lat": 48.85, "lon": 2.35}}
    monkeypatch.setattr(main, "_maison_brute", brute)
    appels, envois = [], []

    async def services(a):
        appels.extend(a)
    monkeypatch.setattr(main, "_services_ha", services)
    monkeypatch.setattr(main, "_envoyer", lambda m: envois.append(m))
    rappels = []

    async def rappel(url, jeton, rid, action, par=""):
        rappels.append((rid, action))
        return "⏰ Je te le rappelle à 10h."
    monkeypatch.setattr(main.resume_, "rappel_beta_tool", rappel)

    async def courses(url, jeton):
        return [{"text": "Lait", "aisle": "Crèmerie"}]
    monkeypatch.setattr(main.resume_, "courses_beta_tool", courses)
    h = {"Authorization": "Bearer secret"}
    with TestClient(main.app) as c:
        for k in ("quotidien", "memoire"):
            main.etat.pop(k, None)
        d = c.get("/v1/quotidien", headers=h).json()
        assert [v["id"] for v in d["volets"]] == ["cover.salon"] and [x["id"] for x in d["cameras"]] == ["camera.sonnette"]
        assert c.post("/v1/cinema", headers=h, json={}).status_code == 400  # rien de choisi
        d = c.put("/v1/quotidien", headers=h, json={"cinema_lumieres": ["light.salon"], "cinema_volets": ["cover.salon", "cover.portail"],
                                                    "arrosage": "switch.arrosage"}).json()
        assert d["reglages"]["cinema_volets"] == ["cover.salon"]
        assert c.post("/v1/cinema", headers=h, json={"allumer": True}).json()["texte"].startswith("Bonne séance")
        assert ("cover", "close_cover", {"entity_id": ["cover.salon"]}) in appels
        # mémoire
        assert c.post("/v1/memoire", headers=h, json={"texte": "Le code du vélo est 1234"}).status_code == 200
        notes = c.get("/v1/memoire?q=vélo", headers=h).json()["notes"]
        assert notes[0]["texte"] == "Le code du vélo est 1234"
        assert c.delete(f"/v1/memoire/{notes[0]['id']}", headers=h).status_code == 200
        assert c.delete("/v1/memoire/inconnue", headers=h).status_code == 404
        # boutons : rappel transmis à Bêta Tool ; arrosage seulement sur clic
        r = c.post("/v1/bouton", headers=h, json={"id": "rappel:1h:0123456789"})
        assert r.status_code == 200 and rappels == [("0123456789", "1h")]
        assert c.post("/v1/bouton", headers=h, json={"id": "rappel:1h:../../x"}).status_code == 404
        r = c.post("/v1/bouton", headers=h, json={"id": "arrosage:sauter"})
        assert r.status_code == 200 and appels[-1] == ("switch", "turn_off", {"entity_id": "switch.arrosage"})
        # invité : lumière choisie seulement, pas d'accès sans lien valide
        inv = c.post("/v1/invites", headers=h, json={"nom": "Léa", "heures": 4, "lumieres": ["light.salon"], "camera": "camera.sonnette"}).json()
        assert inv["lien"].endswith(f"/invite/{inv['jeton']}")
        assert c.get(f"/invite/{inv['jeton']}").status_code == 200
        assert c.get(f"/invite/{inv['jeton']}/etat").json()["lumieres"][0]["id"] == "light.salon"
        assert c.post(f"/invite/{inv['jeton']}/lumiere", json={"id": "light.salon", "allumer": True}).status_code == 200
        assert c.post(f"/invite/{inv['jeton']}/lumiere", json={"id": "cover.portail", "allumer": True}).status_code == 403
        assert c.get("/invite/faux/etat").status_code == 404
        assert c.delete(f"/v1/invites/{inv['jeton']}", headers=h).status_code == 200
        assert c.get(f"/invite/{inv['jeton']}/etat").status_code == 404
        # veille : courses au supermarché
        asyncio.run(main._quotidien_veille(asyncio.run(brute()), appareils, personnes, None, datetime(2026, 12, 12, 15, 0)))
        assert any(m.titre == "🛒 Liste de courses" and "Crèmerie : Lait" in m.message for m in envois)
        # commandes à la voix
        r = asyncio.run(main._commandes_beta(commandes.reconnaitre("retiens que la clé de la cave est sur le clou"), set()))
        assert r.texte == "C'est noté : La clé de la cave est sur le clou."
        r = asyncio.run(main._commandes_beta(commandes.reconnaitre("où est la clé de la cave ?"), set()))
        assert r.texte == "La clé de la cave est sur le clou."
        r = asyncio.run(main._commandes_beta(commandes.reconnaitre("où est papa ?"), set()))
        assert r.texte == "Papa est à Carrefour."
