"""Bêta Map : recherche (IGN + Google), itinéraire IGN, bornes (IRVE + Google en direct), carburants, positions, envoi au téléphone."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import carte

MAISON = (45.75, 4.85)


def _gestion(req: httpx.Request) -> httpx.Response:
    u = req.url
    if u.path == "/geocodage/search":
        return httpx.Response(200, json={"features": [
            {"geometry": {"coordinates": [4.851, 45.751]}, "properties": {"label": "12 Rue de la Paix 69002 Lyon", "_type": "address"}},
            {"geometry": {"coordinates": [4.86, 45.76]}, "properties": {"toponym": "Gare Part-Dieu", "_type": "poi", "category": ["gare"],
                                                                         "city": "Lyon", "postcode": "69003"}}]})
    if u.path == "/v1/places:searchText":
        assert req.headers["X-Goog-Api-Key"] == "G" and "places.evChargeOptions" in req.headers["X-Goog-FieldMask"]
        assert json.loads(req.content)["locationBias"]["circle"]["center"]["latitude"] == MAISON[0]
        return httpx.Response(200, json={"places": [{"displayName": {"text": "Boulangerie Paul"}, "formattedAddress": "1 place, Lyon",
                                                     "location": {"latitude": 45.752, "longitude": 4.852}, "rating": 4.5, "types": ["bakery"],
                                                     "currentOpeningHours": {"openNow": True}}]})
    if u.path == "/v1/places:searchNearby":
        return httpx.Response(200, json={"places": [{"displayName": {"text": "Ionity Lyon"}, "location": {"latitude": 45.7601, "longitude": 4.8601},
            "evChargeOptions": {"connectorCount": 6, "connectorAggregation": [
                {"type": "EV_CONNECTOR_TYPE_CCS_COMBO_2", "maxChargeRateKw": 350, "count": 6, "availableCount": 2, "outOfServiceCount": 1}]}}]})
    if u.path == "/navigation/itineraire":
        p = dict(u.params)
        assert p["start"] == "4.85,45.75" and p["intermediates"] == "4.9,45.8" and p["profile"] == "car"
        return httpx.Response(200, json={"distance": 12.4, "duration": 18.5, "geometry": {"type": "LineString", "coordinates": [[4.85, 45.75], [5, 46]]},
            "portions": [{"steps": [{"instruction": {"type": "turn", "modifier": "left"}, "attributes": {"name": {"nom_1_gauche": "Rue Neuve"}}, "distance": 0.3},
                                    {"instruction": {"type": "arrive"}, "distance": 0}]}]})
    if "bornes-irve" in u.path:
        assert "consolidated_latitude>=" in u.params["where"]
        r = {"nom_station": "Parking Mairie", "nom_operateur": "Izivia", "consolidated_latitude": 45.7602, "consolidated_longitude": 4.8602,
             "puissance_nominale": 22, "prise_type_2": "true", "id_station_itinerance": "FR*A"}
        r2 = {"nom_station": "Lidl", "consolidated_latitude": 45.70, "consolidated_longitude": 4.80, "puissance_nominale": 50,
              "prise_type_combo_ccs": "true", "id_station_itinerance": "FR*B"}
        return httpx.Response(200, json={"results": [r, dict(r, puissance_nominale=11), r2]})
    if "carburants" in u.path:
        assert "within_distance(geom, geom'POINT(4.85 45.75)', 5km)" == u.params["where"]
        return httpx.Response(200, json={"results": [
            {"id": 1, "adresse": "Route A", "cp": "69000", "ville": "Lyon", "geom": {"lat": 45.76, "lon": 4.86}, "gazole_prix": 1.789, "gazole_maj": "2026-12-12T08:00:00"},
            {"id": 2, "adresse": "Route B", "cp": "69000", "ville": "Lyon", "latitude": "4572000", "longitude": "484000", "gazole_prix": 1.659, "e10_prix": 1.799,
             "carburants_indisponibles": "E85;GPLc", "horaires_automate_24_24": "Oui"},
            {"id": 3, "adresse": "Route C", "cp": "69000", "ville": "Lyon", "geom": {"lat": 45.77, "lon": 4.87}, "e10_prix": 1.7}]})
    return httpx.Response(404)


def _carte(google=""):
    return carte.Carte(google, "", httpx.AsyncClient(transport=httpx.MockTransport(_gestion)))


def test_recherche_ign_et_google_entreprises():
    r = asyncio.run(_carte("G").rechercher("paul", MAISON))
    noms = [x["nom"] for x in r["resultats"]]
    assert {"12 Rue de la Paix 69002 Lyon", "Gare Part-Dieu", "Boulangerie Paul"} <= set(noms)
    paul = next(x for x in r["resultats"] if x["source"] == "google")
    assert paul["ouvert"] and paul["note"] == 4.5 and paul["distance_km"] < 1
    assert r["sources"] == {"ign": "ok", "google": "ok"}
    # sans clé Google : IGN seulement
    assert set(asyncio.run(_carte().rechercher("paul", MAISON))["sources"]) == {"ign"}


def test_itineraire_ign_et_liens_gps():
    t = asyncio.run(_carte().itineraire([MAISON, (45.8, 4.9), (46.0, 5.0)]))
    assert t["km"] == 12.4 and t["minutes"] == 18.5 and t["geometrie"]["type"] == "LineString"
    assert t["consignes"][0]["texte"] == "Tourner à gauche sur Rue Neuve" and t["consignes"][-1]["texte"] == "Arrivée"
    assert "daddr=46.0,5.0" in t["liens"]["apple"] and "waze.com" in t["liens"]["waze"]
    with pytest.raises(carte.ErreurCarte):
        asyncio.run(_carte().itineraire([MAISON]))


def test_bornes_irve_regroupees_et_dispo_google_en_direct():
    r = asyncio.run(_carte("G").bornes(MAISON, 5))
    noms = [b["nom"] for b in r["bornes"]]
    assert "Ionity Lyon" in noms and "Parking Mairie" not in noms  # même endroit : la borne Google (dispo en direct) gagne
    ionity = next(b for b in r["bornes"] if b["nom"] == "Ionity Lyon")
    assert ionity["disponibles"] == 2 and ionity["hors_service"] == 1 and ionity["kw_max"] == 350 and ionity["prises"] == ["CCS"]
    seule = asyncio.run(_carte().bornes(MAISON, 5))["bornes"]
    mairie = next(b for b in seule if b["nom"] == "Parking Mairie")
    assert mairie["points"] == 2 and mairie["kw_max"] == 22 and mairie["disponibles"] is None


def test_carburants_du_moins_cher_au_plus_cher():
    r = asyncio.run(_carte().carburants(MAISON, 5, "gazole"))
    assert [s["prix"]["gazole"]["prix"] for s in r["stations"]] == [1.659, 1.789]  # la station C n'a pas de gazole
    b = r["stations"][0]
    assert b["lat"] == 45.72 and b["automate_24h"] and b["ruptures"] == ["E85", "GPLc"]


def test_une_source_en_panne_ne_casse_pas_les_autres():
    def panne(req):
        return httpx.Response(503) if "googleapis" in req.url.host else _gestion(req)
    c = carte.Carte("G", "", httpx.AsyncClient(transport=httpx.MockTransport(panne)))
    r = asyncio.run(c.rechercher("paul", MAISON))
    assert r["sources"]["ign"] == "ok" and r["sources"]["google"].startswith("indisponible") and r["resultats"]


def test_routes_positions_et_envoi(monkeypatch, tmp_path):
    from app import main

    monkeypatch.setenv("BETA_TOKEN", "secret")
    monkeypatch.setenv("BETA_CONFIG", str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ALERTES", "non")
    monkeypatch.setenv("BETA_DONNEES", str(tmp_path / "donnees"))

    async def brute(fraiche=False):
        return {"domicile": {"lat": 45.75, "lon": 4.85}, "personnes": [{"id": "person.b", "nom": "B", "etat": "home", "lat": 45.75, "lon": 4.85},
                                                                       {"id": "person.l", "nom": "L", "etat": "not_home", "lat": None, "lon": None}],
                "voiture": [{"id": "device_tracker.fordpass", "nom": "Position", "etat": "home", "lat": 45.7, "lon": 4.8}]}
    monkeypatch.setattr(main, "_maison_brute", brute)
    envois = []
    monkeypatch.setattr(main.notifications, "destinations", lambda: ["ha:mobile_app_iphone"])
    monkeypatch.setattr(main.notifications, "envoyer", lambda *a, **k: envois.append((a, k)))
    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        assert c.get("/carte/").status_code == 200
        pts = c.get("/v1/carte/positions").json()["points"]
        assert [p["type"] for p in pts] == ["maison", "personne", "voiture"]
        assert c.get("/v1/carte/config").json()["fonds"]["plan"]["url"].startswith("https://data.geopf.fr/wmts")
        assert c.get("/v1/carte/itineraire?de=abc&a=1,2").status_code == 400
        r = c.post("/v1/carte/envoyer", json={"nom": "Gare", "lat": 45.76, "lon": 4.86, "km": 3.2, "minutes": 9}).json()
        assert r["ok"] and "google.com/maps" in envois[0][1]["lien"] and envois[0][1]["boutons"][1]["titre"] == "Waze"
