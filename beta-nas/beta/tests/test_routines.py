import asyncio
import json
from datetime import datetime

import httpx

from app import carte, routines


def test_soleil():
    # Paris, 21 juin à midi solaire (≈ 11 h 50 UTC) : soleil au sud, haut ; à minuit : couché
    h, az = routines.soleil(48.85, 2.35, datetime.fromisoformat("2026-06-21T11:50:00+00:00"))
    assert 62 < h < 66 and 170 < az < 190
    h, az = routines.soleil(48.85, 2.35, datetime.fromisoformat("2026-06-21T06:00:00+00:00"))
    assert 15 < h < 35 and 70 < az < 100  # le matin, à l'est
    assert routines.soleil(48.85, 2.35, datetime.fromisoformat("2026-12-21T23:00:00+00:00"))[0] < 0


def _puissance(id_, nom, w, appareil="d1"):
    return {"id": id_, "nom": nom, "watts": w, "general": False}


def test_appareil_oublie():
    r = routines.Routines()
    appareils = [{"id": "sensor.four_puissance", "nom": "Four puissance", "appareil": "d1"},
                 {"id": "switch.four", "nom": "Four", "appareil": "d1"},
                 {"id": "sensor.tv_power", "nom": "TV", "appareil": "d2"}]
    p = [_puissance("sensor.four_puissance", "Four", 1800), _puissance("sensor.tv_power", "TV", 200)]
    t = datetime(2026, 12, 12, 15, 0).timestamp()
    assert r.oublis(p, appareils, False, t) == []  # quelqu'un est là, l'après-midi : normal
    assert r.oublis(p, appareils, True, t + 60) == []  # personne depuis 1 min seulement
    a = r.oublis(p, appareils, True, t + 60 + 21 * 60)
    assert [x["nom"] for x in a] == ["Four"] and a[0]["interrupteur"] == "switch.four" and a[0]["vide"]
    assert r.oublis(p, appareils, True, t + 60 + 30 * 60) == []  # une seule fois par épisode
    assert r.oublis([], appareils, True, t + 3000) == []  # éteint : épisode fini
    nuit = datetime(2026, 12, 12, 23, 30).timestamp()
    r.oublis(p, appareils, False, nuit)
    assert len(r.oublis(p, appareils, False, nuit + 25 * 60)) == 1  # après 23 h, même avec quelqu'un
    r.regler({"oublis": False})
    assert r.oublis(p, appareils, True, nuit + 99 * 60) == []


def test_volets_selon_le_soleil(tmp_path):
    r = routines.Routines(tmp_path / "routines.json")
    volets = [{"id": "cover.salon", "nom": "Volet salon", "etat": "open", "attr": {"current_position": 100, "supported_features": 15}},
              {"id": "cover.garage", "nom": "Porte garage", "etat": "open", "attr": {"current_position": 100, "device_class": "garage"}},
              {"id": "cover.chambre", "nom": "Volet chambre", "etat": "open", "attr": {"current_position": 100}}]
    r.regler({"orientations": {"cover.salon": "S", "cover.garage": "S", "cover.chambre": "N"}}, volets)
    assert "cover.garage" not in r.reglages.orientations  # jamais le garage
    midi = datetime.fromisoformat("2026-07-10T12:00:00+00:00")
    assert r.volets(volets, 48.85, 2.35, 30, "ete", midi) == ([], [])  # pas activé : rien
    r.regler({"volets_auto": True})
    assert r.volets(volets, 48.85, 2.35, 21, "ete", midi) == ([], [])  # pas assez chaud
    appels, phrases = r.volets(volets, 48.85, 2.35, 30, "hiver", midi)
    assert appels == []  # pas l'été
    appels, phrases = r.volets(volets, 48.85, 2.35, 30, "ete", midi)
    assert appels == [("cover", "set_cover_position", {"entity_id": "cover.salon", "position": 0})] and "Volet salon" in phrases[0]
    assert json.loads((tmp_path / "routines.json").read_text())["volets_fermes"]["cover.salon"]["avant"] == 100
    volets[0]["attr"]["current_position"] = 0
    assert r.volets(volets, 48.85, 2.35, 30, "ete", midi)[0] == []  # déjà fermé par Bêta
    soir = datetime.fromisoformat("2026-07-10T19:30:00+00:00")  # soleil à l'ouest-nord-ouest
    appels, _ = r.volets(volets, 48.85, 2.35, 30, "ete", soir)
    assert appels == [("cover", "set_cover_position", {"entity_id": "cover.salon", "position": 100})]
    # bougé à la main pendant qu'il était fermé : Bêta ne le rouvre pas
    volets[0]["attr"]["current_position"] = 100
    r.volets(volets, 48.85, 2.35, 30, "ete", midi)
    volets[0]["attr"]["current_position"] = 50
    assert r.volets(volets, 48.85, 2.35, 30, "ete", soir) == ([], [])


def test_jarrive():
    appareils = [{"id": "light.entree", "nom": "Entrée"}, {"id": "climate.salon", "nom": "Salon"}, {"id": "lock.porte", "nom": "Porte"},
                 {"id": "switch.portail", "nom": "Portail"}, {"id": "scene.retour", "nom": "Retour"}]
    noms = [c["id"] for c in routines.candidats_arrivee(appareils)]
    assert noms == ["light.entree", "climate.salon", "scene.retour"]
    r = routines.Routines()
    r.regler({"arrivee": ["light.entree", "climate.salon", "lock.porte", "switch.portail", "alarm_control_panel.x"]})
    assert r.reglages.arrivee == ["light.entree", "climate.salon"]
    assert routines.appels_arrivee(r.reglages.arrivee, appareils, nuit=False, lumieres_nuit=True) == [("climate", "turn_on", {"entity_id": "climate.salon"})]
    assert len(routines.appels_arrivee(r.reglages.arrivee, appareils, nuit=True, lumieres_nuit=True)) == 2


def test_rapport_du_mois():
    texte = routines.rapport_du_mois("2026-11", {"kwh": 420.4, "euros": 98.5, "kwh_hc": 210}, {"kwh": 380}, [
        {"kwh": 30, "euros": 6.2, "tout_hp": 8.1, "batterie_debut": 20, "batterie_fin": 80},
        {"kwh": 20, "euros": 4.1, "tout_hp": 5.4, "batterie_debut": 40, "batterie_fin": 80}],
        {"jour": "2026-11-14", "w": 8400}, 12, True)
    assert texte.startswith("📅 Novembre 2026") and "420 kWh · 98,50 €" in texte and "+11 %" in texte
    assert "50 % en heures creuses" in texte and "2 recharges · 50 kWh · 10,30 € · +100 %" in texte
    assert "3,20 € économisés" in texte and "8,4 kW le 14/11 (70 % de tes 12 kVA)" in texte


def test_trajet_avec_recharges():
    # Ligne droite de 300 km vers le nord ; bornes rapides tous les ~0,5°
    coords = [[2.0, 45 + i * 0.027] for i in range(101)]  # ≈ 300 km

    def gestion(req: httpx.Request):
        if req.url.path == "/route":
            corps = json.loads(req.content)
            return httpx.Response(200, json={"trip": {"legs": [{"shape": "", "maneuvers": []}], "summary": {"length": 300, "time": 10800},
                                                      "locations": corps["locations"]}})
        lat = float(str(req.url.params.get("where")).split("consolidated_latitude>=")[1].split(" ")[0])
        centre = lat + 12 / 111
        return httpx.Response(200, json={"results": [{"consolidated_latitude": centre, "consolidated_longitude": 2.0, "nom_station": f"Aire {centre:.2f}",
                                                      "puissance_nominale": 150, "id_station_itinerance": f"S{centre:.2f}", "prise_type_combo_ccs": True}]})
    c = carte.Carte("", "", httpx.AsyncClient(transport=httpx.MockTransport(gestion)), valhalla="http://vh")

    async def itineraire(etapes, profil="voiture", plus_court=False):
        return {"geometrie": {"type": "LineString", "coordinates": coords}, "km": 300, "minutes": 180, "consignes": [], "etapes": etapes}
    c.itineraire = itineraire
    t = asyncio.run(c.trajet_recharges([(45, 2), (45 + 2.7, 2)], 90, 250))
    r = t["recharges"]
    assert len(r["arrets"]) == 1 and r["arrets"][0]["kw_max"] == 150 and r["arrets"][0]["batterie_arrivee"] >= 10
    assert len(t["etapes"]) == 3 and r["batterie_arrivee"] >= 10
    sans = asyncio.run(c.trajet_recharges([(45, 2), (45 + 2.7, 2)], 100, 600))
    assert sans["recharges"]["arrets"] == [] and sans["recharges"]["batterie_arrivee"] == 50


def test_routes_routines(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HTTPS_PORT", raising=False)
    appareils = [{"id": "cover.salon", "nom": "Volet salon", "etat": "open", "attr": {"current_position": 100}},
                 {"id": "cover.portail", "nom": "Portail", "etat": "closed", "attr": {"device_class": "gate"}},
                 {"id": "light.entree", "nom": "Entrée", "etat": "off", "attr": {}},
                 {"id": "switch.four", "nom": "Four", "etat": "on", "attr": {}}]

    async def brute(fraiche=False):
        return {"appareils": appareils, "domicile": {"lat": 48.85, "lon": 2.35}, "meteo": {"temperature": 20}}
    monkeypatch.setattr(main, "_maison_brute", brute)
    appels = []

    async def services(a):
        appels.extend(a)
    monkeypatch.setattr(main, "_services_ha", services)
    monkeypatch.setattr(main, "_envoyer", lambda m: None)
    h = {"Authorization": "Bearer secret"}
    with TestClient(main.app) as c:
        main.etat.pop("routines", None)
        d = c.get("/v1/routines", headers=h).json()
        assert [v["id"] for v in d["volets"]] == ["cover.salon"] and d["soleil"] and not d["reglages"]["volets_auto"]
        d = c.put("/v1/routines", headers=h, json={"volets_auto": True, "orientations": {"cover.salon": "SO", "cover.portail": "S"},
                                                   "arrivee": ["light.entree"], "arrivee_lumieres_nuit": False}).json()
        assert d["reglages"]["volets_auto"] and d["reglages"]["orientations"] == {"cover.salon": "SO"}
        assert c.put("/v1/routines", headers=h, json={"oublis_minutes": 1}).status_code == 400
        assert c.post("/v1/carte/arrivee", headers=h, json={"auto": True}).status_code == 403  # automatique pas activé
        r = c.post("/v1/carte/arrivee", headers=h, json={"minutes": 4}).json()
        assert r["faits"] == ["Entrée"] and appels == [("light", "turn_on", {"entity_id": "light.entree"})]
        assert c.get("/v1/carte/config", headers=h).json()["arrivee"] == {"choisis": 1, "auto": False}
        # « Couper » : seulement une prise signalée comme oubliée
        assert c.post("/v1/bouton", headers=h, json={"id": "couper:switch.four"}).status_code == 403
        main._routines().coupables.add("switch.four")

        class HA:
            async def service(self, *a):
                appels.append(a)
        monkeypatch.setattr(main.etat["routeur"], "ha", HA())
        r = c.post("/v1/bouton", headers=h, json={"id": "couper:switch.four"})
        assert r.status_code == 200 and appels[-1] == ("switch", "turn_off", {"entity_id": "switch.four"})

        async def repondre(texte, voix, debut, piece, **_):
            return main.Reponse(texte_reconnu=texte, reponse=f"OK : {texte}", route="test", duree_ms=1)
        monkeypatch.setattr(main, "_repondre", repondre)
        assert c.post("/v1/siri", headers=h, json={"texte": "allume le salon"}).text == "OK : allume le salon"
        assert c.get("/v1/siri?q=bonjour", headers=h).text == "OK : bonjour"
        texte = c.get("/v1/routines/rapport", headers=h).json()["texte"]  # sans statistiques : le rapport sort quand même
        assert texte.startswith("📅 ")
        import asyncio as aio
        aio.run(main._routines_veille(aio.run(brute()), appareils, [], datetime(2026, 12, 1, 10, 0)))
        assert main._routines().dernier_rapport == "2026-11"
