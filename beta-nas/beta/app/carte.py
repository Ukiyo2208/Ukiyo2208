"""Bêta Map : recherche, itinéraires, bornes de recharge et stations-service, pour la page /carte/ (et plus tard l'appli iOS).

Tout passe par Bêta (le navigateur et l'appli ne voient jamais les clés), avec des sources ouvertes d'abord :
- fonds de carte : IGN Géoplateforme (Plan IGN, photos aériennes), sans clé, appelés directement par la page ;
- recherche d'adresses et de lieux : Géoplateforme (Base Adresse Nationale + points d'intérêt), sans clé ;
  entreprises et commerces : Google Places (GOOGLE_PLACES_KEY, facultatif) ;
- itinéraires : Géoplateforme (graphe BD TOPO, OSRM ou Valhalla), voiture ou à pied, sans clé ;
- bornes : fichier national IRVE (data.gouv, via ODRÉ), sans clé ; disponibilité en direct par Google Places
  (evChargeOptions) et, si OPENCHARGEMAP_KEY, Open Charge Map ;
- carburants : prix-carburants du gouvernement (flux instantané, mis à jour toutes les 10 min), sans clé.
Une source qui ne répond pas est signalée (« sources ») sans faire échouer les autres.

Hébergement complet sur le NAS (profil Docker « carte », données OpenStreetMap de la France) :
- itinéraires : Valhalla (CARTE_VALHALLA_URL), consignes en français ;
- recherche : Photon (CARTE_PHOTON_URL) ;
- fond de carte : tuiles construites par planetiler et dessinées par tileserver-gl (CARTE_TUILES_URL),
  servies à la page par Bêta (/carte/tuiles/z/x/y.png).
Le NAS passe en premier ; s'il ne répond pas (construction en cours, conteneur arrêté), Bêta repasse sur l'IGN.
Bornes et carburants restent en ligne : ce sont des données en direct.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
import urllib.parse
from typing import Any

import httpx

GEOPF = "https://data.geopf.fr"
CARBURANTS = ("https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/"
              "prix-des-carburants-en-france-flux-instantane-v2/records")
IRVE = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/bornes-irve/records"
OCM = "https://api.openchargemap.io/v3/poi/"
PLACES = "https://places.googleapis.com/v1/places"

# Fonds de carte (tuiles WMTS de la Géoplateforme, sans clé) : la page les charge directement
WMTS = (GEOPF + "/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&STYLE=normal&TILEMATRIXSET=PM"
        "&LAYER={couche}&FORMAT={format}&TILEMATRIX={{z}}&TILEROW={{y}}&TILECOL={{x}}")
FONDS = {
    "plan": {"nom": "Plan IGN", "url": WMTS.format(couche="GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2", format="image/png"), "max": 19},
    "photo": {"nom": "Photos aériennes", "url": WMTS.format(couche="ORTHOIMAGERY.ORTHOPHOTOS", format="image/jpeg"), "max": 19},
    "cadastre": {"nom": "Cadastre", "url": WMTS.format(couche="CADASTRALPARCELS.PARCELLAIRE_EXPRESS", format="image/png"), "max": 19,
                 "calque": True},
}
# Fond hébergé sur le NAS : la page demande les tuiles à Bêta, qui les prend chez tileserver-gl
TUILES_STYLE = "basic-preview"  # style fourni avec tileserver-gl pour les tuiles OpenMapTiles de planetiler
FOND_NAS = {"nom": "OpenStreetMap (NAS)", "url": "/carte/tuiles/{z}/{x}/{y}.png", "max": 20,
            "attribution": "© OpenStreetMap, OpenMapTiles"}

# Pour l'appli iOS (MapLibre) : le style vectoriel officiel du Plan IGN
STYLE_VECTORIEL = GEOPF + "/annexes/ressources/vectorTiles/styles/PLAN.IGN/standard.json"

CARBURANTS_NOMS = {"gazole": "Gazole", "e10": "SP95-E10", "sp95": "SP95", "sp98": "SP98", "e85": "E85", "gplc": "GPLc"}
GOOGLE_CHAMPS = ("places.id,places.displayName,places.formattedAddress,places.location,places.types,places.rating,"
                 "places.userRatingCount,places.nationalPhoneNumber,places.websiteUri,places.googleMapsUri,"
                 "places.currentOpeningHours.openNow,places.evChargeOptions,places.fuelOptions")
CONNECTEURS = {"EV_CONNECTOR_TYPE_TYPE_2": "Type 2", "EV_CONNECTOR_TYPE_CCS_COMBO_2": "CCS", "EV_CONNECTOR_TYPE_CHADEMO": "CHAdeMO",
               "EV_CONNECTOR_TYPE_J1772": "Type 1", "EV_CONNECTOR_TYPE_TESLA": "Tesla", "EV_CONNECTOR_TYPE_OTHER": "Autre"}


class ErreurCarte(RuntimeError):
    pass


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    (la1, lo1), (la2, lo2) = map(lambda p: (math.radians(p[0]), math.radians(p[1])), (a, b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return round(6371 * 2 * math.asin(math.sqrt(h)), 2)


def point(texte: str) -> tuple[float, float]:
    """« 48.85,2.35 » -> (48.85, 2.35), en vérifiant que c'est bien sur Terre."""
    try:
        lat, lon = (float(x) for x in texte.split(","))
    except ValueError as e:
        raise ErreurCarte(f"Position illisible : {texte!r} (lat,lon attendu)") from e
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ErreurCarte("Position hors de la Terre")
    return lat, lon


def _nb(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def liens_navigation(lat: float, lon: float, nom: str = "") -> dict[str, str]:
    """Ouvrir le trajet sur le téléphone : Plans (Apple), Google Maps, Waze."""
    q = urllib.parse.quote(nom or f"{lat},{lon}")
    return {"apple": f"https://maps.apple.com/?daddr={lat},{lon}&q={q}&dirflg=d",
            "google": f"https://www.google.com/maps/dir/?api=1&destination={lat},{lon}&travelmode=driving",
            "waze": f"https://waze.com/ul?ll={lat},{lon}&navigate=yes"}


class Carte:
    def __init__(self, google_cle: str = "", ocm_cle: str = "", client: httpx.AsyncClient | None = None,
                 valhalla: str = "", photon: str = "", tuiles: str = ""):
        self.google_cle, self.ocm_cle = google_cle, ocm_cle
        self.valhalla, self.photon, self.tuiles = (u.rstrip("/") for u in (valhalla, photon, tuiles))
        self.http = client or httpx.AsyncClient(timeout=12, headers={"User-Agent": "BetaMap/1.0"})
        self._cache: dict[str, tuple[float, Any]] = {}

    def config(self) -> dict:
        fonds = ({"osm": FOND_NAS} if self.tuiles else {}) | FONDS
        return {"fonds": fonds, "fond_defaut": "osm" if self.tuiles else "plan", "style_vectoriel": STYLE_VECTORIEL,
                "nas": {"itineraires": bool(self.valhalla), "recherche": bool(self.photon), "tuiles": bool(self.tuiles)},
                "sources": {"ign": True, "carburants": True, "irve": True, "google": bool(self.google_cle), "openchargemap": bool(self.ocm_cle)}}

    async def etat_nas(self) -> dict:
        """Les services de carte du NAS répondent-ils ? (une construction peut durer des heures)"""
        async def essai(url: str, chemin: str) -> str:
            if not url:
                return "non installé"
            try:
                r = await self.http.get(url + chemin, timeout=4)
                return "ok" if r.status_code < 500 else f"répond {r.status_code}"
            except httpx.HTTPError as e:
                return f"injoignable ({type(e).__name__}) : peut-être en construction"
        noms = ("itineraires", "recherche", "tuiles")
        etats = await asyncio.gather(essai(self.valhalla, "/status"), essai(self.photon, "/api?q=paris&limit=1"),
                                     essai(self.tuiles, "/health"))
        return dict(zip(noms, etats))

    async def tuile(self, z: int, x: int, y: int) -> bytes:
        """Une tuile du fond OpenStreetMap hébergé sur le NAS (PNG 256 px)."""
        if not self.tuiles:
            raise ErreurCarte("Fond de carte du NAS non installé")
        if not (0 <= z <= 20 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
            raise ErreurCarte("Tuile hors de la carte")
        r = await self.http.get(f"{self.tuiles}/styles/{TUILES_STYLE}/256/{z}/{x}/{y}.png")
        if r.status_code >= 400:
            raise ErreurCarte(f"tuiles du NAS : réponse {r.status_code}")
        return r.content

    async def _json(self, cle: str, duree: float, appel) -> Any:
        """Petit cache (les mêmes bornes, les mêmes prix, pendant quelques minutes)."""
        maintenant = time.time()
        if cle in self._cache and self._cache[cle][0] > maintenant:
            return self._cache[cle][1]
        r = await appel()
        if r.status_code >= 400:
            raise ErreurCarte(f"{r.request.url.host} répond {r.status_code}")
        valeur = r.json()
        self._cache[cle] = (maintenant + duree, valeur)
        if len(self._cache) > 400:
            for k in sorted(self._cache, key=lambda k: self._cache[k][0])[:100]:
                del self._cache[k]
        return valeur

    # ------------------------------------------------------------ recherche
    async def rechercher(self, texte: str, pres: tuple[float, float] | None = None, limite: int = 10) -> dict:
        texte = texte.strip()[:200]
        if len(texte) < 2:
            return {"resultats": [], "sources": {}}
        taches = {"nas": self._recherche_photon(texte, pres, limite)} if self.photon else {"ign": self._recherche_ign(texte, pres, limite)}
        if self.google_cle:
            taches["google"] = self._recherche_google(texte, pres, limite)
        resultats, sources = await self._ensemble(taches)
        if sources.get("nas", "ok") != "ok":  # le NAS ne répond pas : l'IGN prend le relais
            secours, s2 = await self._ensemble({"ign": self._recherche_ign(texte, pres, limite)})
            resultats += secours
            sources.update(s2)
        if pres:
            for r in resultats:
                r["distance_km"] = distance_km(pres, (r["lat"], r["lon"]))
        # Google d'abord pour les entreprises (plus complet), puis adresses ; doublons proches retirés
        vus, uniques = [], []
        for r in resultats:
            if any(distance_km((r["lat"], r["lon"]), (v["lat"], v["lon"])) < 0.03 and r["nom"].lower() == v["nom"].lower() for v in vus):
                continue
            vus.append(r)
            uniques.append(r)
        return {"resultats": uniques[: limite * 2], "sources": sources}

    async def _recherche_ign(self, texte: str, pres, limite: int) -> list[dict]:
        params = {"q": texte, "limit": limite, "index": "address,poi"}
        if pres:
            params.update(lat=pres[0], lon=pres[1])
        d = await self._json(f"ign:{params}", 3600, lambda: self.http.get(f"{GEOPF}/geocodage/search", params=params))
        out = []
        for f in d.get("features", []):
            lon, lat = f["geometry"]["coordinates"][:2]
            p = f.get("properties", {})
            poi = p.get("_type") == "poi" or "toponym" in p
            nom = (p.get("toponym") or p.get("name") or p.get("label") or "").strip()
            if isinstance(nom, list):
                nom = nom[0] if nom else ""
            adresse = p.get("label") if not poi else ", ".join(x for x in (p.get("city") if isinstance(p.get("city"), str) else "",
                                                                            p.get("postcode") if isinstance(p.get("postcode"), str) else "") if x)
            out.append({"nom": nom or p.get("label", ""), "adresse": adresse or "", "lat": lat, "lon": lon, "source": "ign",
                        "type": "lieu" if poi else "adresse", "categorie": ", ".join(p.get("category", [])) if isinstance(p.get("category"), list) else ""})
        return out

    async def _recherche_photon(self, texte: str, pres, limite: int) -> list[dict]:
        params: dict[str, Any] = {"q": texte, "limit": limite, "lang": "fr"}
        if pres:
            params.update(lat=pres[0], lon=pres[1])
        d = await self._json(f"photon:{params}", 3600, lambda: self.http.get(f"{self.photon}/api", params=params))
        out = []
        for f in d.get("features", []):
            lon, lat = f["geometry"]["coordinates"][:2]
            p = f.get("properties", {})
            rue = " ".join(str(x) for x in (p.get("housenumber"), p.get("street")) if x)
            ville = " ".join(str(x) for x in (p.get("postcode"), p.get("city")) if x)
            cle = p.get("osm_key", "")
            lieu = bool(p.get("name")) and cle not in ("place", "highway", "boundary", "building")
            nom = p.get("name") or rue or ville
            adresse = ", ".join(x for x in (rue if rue != nom else "", ville if ville != nom else "") if x)
            out.append({"nom": nom, "adresse": adresse, "lat": lat, "lon": lon, "source": "nas",
                        "type": "lieu" if lieu else "adresse", "categorie": str(p.get("osm_value", "")).replace("_", " ") if lieu else ""})
        return out

    def _google(self, chemin: str, corps: dict, champs: str = GOOGLE_CHAMPS):
        return lambda: self.http.post(f"{PLACES}:{chemin}", json=corps,
                                      headers={"X-Goog-Api-Key": self.google_cle, "X-Goog-FieldMask": champs})

    async def _recherche_google(self, texte: str, pres, limite: int) -> list[dict]:
        corps: dict[str, Any] = {"textQuery": texte, "languageCode": "fr", "regionCode": "FR", "pageSize": min(limite, 20)}
        if pres:
            corps["locationBias"] = {"circle": {"center": {"latitude": pres[0], "longitude": pres[1]}, "radius": 30000.0}}
        d = await self._json(f"g:{texte}:{pres}", 900, self._google("searchText", corps))
        return [self._lieu_google(p) for p in d.get("places", []) if p.get("location")]

    @staticmethod
    def _lieu_google(p: dict) -> dict:
        ouvert = (p.get("currentOpeningHours") or {}).get("openNow")
        return {"nom": (p.get("displayName") or {}).get("text", ""), "adresse": p.get("formattedAddress", ""),
                "lat": p["location"]["latitude"], "lon": p["location"]["longitude"], "source": "google", "type": "entreprise",
                "categorie": ", ".join(t.replace("_", " ") for t in (p.get("types") or [])[:2]), "note": p.get("rating"),
                "avis": p.get("userRatingCount"), "telephone": p.get("nationalPhoneNumber"), "site": p.get("websiteUri"),
                "lien": p.get("googleMapsUri"), "ouvert": ouvert}

    # ------------------------------------------------------------ itinéraire
    async def itineraire(self, etapes: list[tuple[float, float]], profil: str = "voiture", plus_court: bool = False) -> dict:
        if len(etapes) < 2:
            raise ErreurCarte("Il faut un départ et une arrivée")
        if len(etapes) > 12:
            raise ErreurCarte("12 étapes au maximum")
        if self.valhalla:
            try:
                return await self._itineraire_valhalla(etapes, profil, plus_court)
            except (httpx.HTTPError, ErreurCarte, KeyError, ValueError, TypeError) as e:
                trajet = await self._itineraire_ign(etapes, profil, plus_court)
                trajet["secours"] = f"Itinéraires du NAS indisponibles ({_court(e)}) : trajet calculé par l'IGN"
                return trajet
        return await self._itineraire_ign(etapes, profil, plus_court)

    async def _itineraire_valhalla(self, etapes, profil: str, plus_court: bool) -> dict:
        costing = "pedestrian" if profil == "pied" else "auto"
        corps: dict[str, Any] = {"locations": [{"lat": a, "lon": o} for a, o in etapes], "costing": costing,
                                 "directions_options": {"language": "fr-FR", "units": "kilometers"}}
        if plus_court and costing == "auto":
            corps["costing_options"] = {"auto": {"shortest": True}}
        d = await self._json(f"vh:{corps}", 600, lambda: self.http.post(f"{self.valhalla}/route", json=corps))
        trip = d["trip"]
        coords: list[list[float]] = []
        consignes = []
        for jambe in trip.get("legs", []):
            points = decoder_polyline(jambe.get("shape", ""), 6)
            coords.extend([lon, lat] for lat, lon in (points[1:] if coords else points))
            for m in jambe.get("maneuvers", []):
                consignes.append({"texte": m.get("instruction", ""), "voix": m.get("verbal_pre_transition_instruction") or "", "km": _nb(m.get("length")),
                                  "min": round(_nb(m.get("time")) / 60, 1) if _nb(m.get("time")) is not None else None})
        resume = trip.get("summary", {})
        temps = _nb(resume.get("time"))
        return {"geometrie": {"type": "LineString", "coordinates": coords}, "km": _nb(resume.get("length")),
                "minutes": round(temps / 60, 1) if temps is not None else None, "profil": profil, "consignes": consignes,
                "liens": liens_navigation(*etapes[-1]), "source": "Valhalla (NAS, OpenStreetMap)"}

    async def _itineraire_ign(self, etapes, profil: str, plus_court: bool) -> dict:
        ll = lambda p: f"{p[1]},{p[0]}"  # noqa: E731 : la Géoplateforme veut « lon,lat »
        params = {"resource": "bdtopo-osrm", "start": ll(etapes[0]), "end": ll(etapes[-1]),
                  "profile": "pedestrian" if profil == "pied" else "car", "optimization": "shortest" if plus_court else "fastest",
                  "geometryFormat": "geojson", "getSteps": "true", "distanceUnit": "kilometer", "timeUnit": "minute"}
        if len(etapes) > 2:
            params["intermediates"] = "|".join(ll(p) for p in etapes[1:-1])
        d = await self._json(f"it:{params}", 600, lambda: self.http.get(f"{GEOPF}/navigation/itineraire", params=params))
        consignes = []
        for portion in d.get("portions", []):
            for s in portion.get("steps", []):
                nom = (s.get("attributes") or {}).get("name", {})
                rue = nom.get("nom_1_gauche") or nom.get("nom_1_droite") or "" if isinstance(nom, dict) else ""
                consignes.append({"texte": _consigne(s.get("instruction") or {}, rue), "km": _nb(s.get("distance")), "min": _nb(s.get("duration"))})
        dest = etapes[-1]
        return {"geometrie": d.get("geometry"), "km": _nb(d.get("distance")), "minutes": _nb(d.get("duration")),
                "profil": profil, "consignes": consignes, "liens": liens_navigation(*dest), "source": "IGN Géoplateforme"}

    # ------------------------------------------------------------ bornes de recharge
    async def trajet_recharges(self, etapes: list[tuple[float, float]], batterie: float, autonomie_km: float,
                               reserve: float = 10, cible: float = 80, kw_min: float = 50) -> dict:
        """Itinéraire voiture électrique : s'il faut recharger en route, Bêta choisit des bornes rapides (≥ kw_min)
        à portée, en gardant `reserve` % de marge, et recharge jusqu'à `cible` %. Dispo en direct si Google est réglé."""
        if not (1 <= batterie <= 100 and 50 <= autonomie_km <= 1200 and 0 <= reserve < cible <= 100):
            raise ErreurCarte("Batterie (1-100 %) ou autonomie (50-1200 km) invalide")
        trajet = await self.itineraire(etapes, "voiture")
        coords = [(lat, lon) for lon, lat in (trajet.get("geometrie") or {}).get("coordinates", [])]
        total = trajet.get("km") or 0
        cumul = [0.0]
        for a, b in zip(coords, coords[1:]):
            cumul.append(cumul[-1] + distance_km(a, b))
        echelle = total / cumul[-1] if len(coords) > 1 and cumul[-1] else 1
        cumul = [c * echelle for c in cumul]
        km_par_pct = autonomie_km / 100
        arrets, position, charge = [], 0.0, batterie
        while total - position > (charge - reserve) * km_par_pct:
            if len(arrets) >= min(6, 12 - len(etapes)):
                raise ErreurCarte("Trajet trop long pour planifier les recharges : ajoute une étape")
            portee = (charge - reserve) * km_par_pct
            choix = None
            for part in (0.85, 0.65, 0.45):
                d = position + portee * part
                if d <= position + 5:
                    break
                lieu = coords[min(range(len(cumul)), key=lambda i: abs(cumul[i] - d))]
                try:
                    trouvees = (await self.bornes(lieu, 12)).get("bornes", [])
                except ErreurCarte:
                    trouvees = []
                rapides = [b for b in trouvees if (b.get("kw_max") or 0) >= kw_min and b.get("disponibles") != 0]
                if rapides:
                    choix = max(rapides, key=lambda b: ((b.get("disponibles") or 0) > 0, min(b.get("kw_max") or 0, 150),
                                                        -b["distance_km"]))
                    choix = {**choix, "km": round(d), "detour_km": round(choix["distance_km"], 1)}
                    break
            if not choix:
                raise ErreurCarte("Aucune borne rapide trouvée à portée : essaie avec plus de batterie au départ")
            arrivee = max(reserve, charge - (choix["km"] - position + choix["detour_km"]) / km_par_pct)
            kwh = (cible - arrivee) / 100 * autonomie_km * 0.17  # ≈ 17 kWh / 100 km
            choix.update(batterie_arrivee=round(arrivee), recharge_a=round(cible),
                         minutes=round(kwh / max(20, min(choix.get("kw_max") or 50, 120) * 0.8) * 60))
            arrets.append(choix)
            position, charge = choix["km"], cible
        if arrets:
            def km_de(p):  # où tombe une étape le long du trajet
                return cumul[min(range(len(coords)), key=lambda i: distance_km(coords[i], p))] if coords else 0
            vias = sorted([(km_de(p), p) for p in etapes[1:-1]] + [(b["km"], (b["lat"], b["lon"])) for b in arrets])
            trajet = await self.itineraire([etapes[0], *[p for _, p in vias], etapes[-1]], "voiture")
        arrivee_pct = charge - (total - position) / km_par_pct
        trajet["recharges"] = {"arrets": arrets, "batterie_depart": round(batterie), "batterie_arrivee": round(max(0, arrivee_pct)),
                               "minutes_recharge": sum(b["minutes"] for b in arrets), "autonomie_km": round(autonomie_km)}
        return trajet

    async def bornes(self, centre: tuple[float, float], rayon_km: float = 5) -> dict:
        rayon_km = max(0.5, min(rayon_km, 30))
        taches = {"irve": self._bornes_irve(centre, rayon_km)}
        if self.google_cle:
            taches["google"] = self._bornes_google(centre, rayon_km)
        if self.ocm_cle:
            taches["openchargemap"] = self._bornes_ocm(centre, rayon_km)
        bornes, sources = await self._ensemble(taches)
        # Fusion : une borne Google (avec la dispo en direct) remplace la borne IRVE au même endroit
        directes = [b for b in bornes if b.get("disponibles") is not None]
        fusion = directes + [b for b in bornes if b.get("disponibles") is None
                             and not any(distance_km((b["lat"], b["lon"]), (d["lat"], d["lon"])) < 0.05 for d in directes)]
        for b in fusion:
            b["distance_km"] = distance_km(centre, (b["lat"], b["lon"]))
        fusion.sort(key=lambda b: b["distance_km"])
        return {"bornes": fusion[:150], "sources": sources}

    async def _bornes_irve(self, centre, rayon_km: float) -> list[dict]:
        dlat, dlon = rayon_km / 111, rayon_km / (111 * max(0.2, math.cos(math.radians(centre[0]))))
        where = (f"consolidated_latitude>={centre[0] - dlat} and consolidated_latitude<={centre[0] + dlat} and "
                 f"consolidated_longitude>={centre[1] - dlon} and consolidated_longitude<={centre[1] + dlon}")
        params = {"where": where, "limit": 100}
        d = await self._json(f"irve:{where}", 3600, lambda: self.http.get(IRVE, params=params))
        stations: dict[str, dict] = {}
        for r in d.get("results", []):
            lat, lon = _nb(r.get("consolidated_latitude")), _nb(r.get("consolidated_longitude"))
            if lat is None or lon is None:
                continue
            cle = r.get("id_station_itinerance") or f"{lat:.5f},{lon:.5f}"
            s = stations.setdefault(cle, {"nom": r.get("nom_station") or r.get("nom_enseigne") or "Borne", "adresse": r.get("adresse_station", ""),
                                          "lat": lat, "lon": lon, "operateur": r.get("nom_operateur") or r.get("nom_enseigne") or "",
                                          "points": 0, "kw_max": 0.0, "prises": set(), "gratuit": r.get("gratuit") in (True, "true", "TRUE", 1),
                                          "horaires": r.get("horaires", ""), "disponibles": None, "source": "irve"})
            s["points"] += 1
            s["kw_max"] = max(s["kw_max"], _nb(r.get("puissance_nominale")) or 0)
            for champ, nom in (("prise_type_2", "Type 2"), ("prise_type_combo_ccs", "CCS"), ("prise_type_chademo", "CHAdeMO"), ("prise_type_ef", "Domestique")):
                if r.get(champ) in (True, "true", "TRUE", 1):
                    s["prises"].add(nom)
        return [{**s, "prises": sorted(s["prises"])} for s in stations.values()]

    async def _bornes_google(self, centre, rayon_km: float) -> list[dict]:
        corps = {"includedTypes": ["electric_vehicle_charging_station"], "maxResultCount": 20, "languageCode": "fr",
                 "locationRestriction": {"circle": {"center": {"latitude": centre[0], "longitude": centre[1]}, "radius": rayon_km * 1000}}}
        d = await self._json(f"gb:{centre}:{rayon_km}", 180, self._google("searchNearby", corps))
        out = []
        for p in d.get("places", []):
            if not p.get("location"):
                continue
            ev = p.get("evChargeOptions") or {}
            agr = ev.get("connectorAggregation") or []
            dispo = [a.get("availableCount") for a in agr if a.get("availableCount") is not None]
            hs = sum(a.get("outOfServiceCount") or 0 for a in agr)
            out.append({**self._lieu_google(p), "operateur": "", "points": ev.get("connectorCount") or sum(a.get("count") or 0 for a in agr),
                        "kw_max": max((a.get("maxChargeRateKw") or 0 for a in agr), default=0),
                        "prises": sorted({CONNECTEURS.get(a.get("type"), "Autre") for a in agr}),
                        "disponibles": sum(dispo) if dispo else None, "hors_service": hs,
                        "maj": max((a.get("availabilityLastUpdateTime") or "" for a in agr), default="") or None, "source": "google"})
        return out

    async def _bornes_ocm(self, centre, rayon_km: float) -> list[dict]:
        params = {"output": "json", "latitude": centre[0], "longitude": centre[1], "distance": rayon_km, "distanceunit": "KM",
                  "maxresults": 100, "compact": "true", "verbose": "false", "countrycode": "FR", "key": self.ocm_cle}
        d = await self._json(f"ocm:{centre}:{rayon_km}", 900, lambda: self.http.get(OCM, params=params))
        out = []
        for p in d if isinstance(d, list) else []:
            a = p.get("AddressInfo") or {}
            if a.get("Latitude") is None:
                continue
            cx = p.get("Connections") or []
            statut = (p.get("StatusType") or {}).get("IsOperational")
            out.append({"nom": a.get("Title", "Borne"), "adresse": ", ".join(x for x in (a.get("AddressLine1"), a.get("Town")) if x),
                        "lat": a["Latitude"], "lon": a["Longitude"], "operateur": (p.get("OperatorInfo") or {}).get("Title", ""),
                        "points": p.get("NumberOfPoints") or len(cx), "kw_max": max((c.get("PowerKW") or 0 for c in cx), default=0),
                        "prises": [], "disponibles": None, "en_service": statut, "source": "openchargemap"})
        return out

    # ------------------------------------------------------------ carburants
    async def carburants(self, centre: tuple[float, float], rayon_km: float = 5, carburant: str = "") -> dict:
        rayon_km = max(0.5, min(rayon_km, 30))
        params = {"where": f"within_distance(geom, geom'POINT({centre[1]} {centre[0]})', {rayon_km:g}km)", "limit": 100}
        try:
            d = await self._json(f"carb:{params['where']}", 600, lambda: self.http.get(CARBURANTS, params=params))
        except (httpx.HTTPError, ErreurCarte, ValueError) as e:
            return {"stations": [], "sources": {"carburants": f"indisponible ({_court(e)})"}}
        stations = []
        for r in d.get("results", []):
            g = r.get("geom") or {}
            lat, lon = _nb(g.get("lat")), _nb(g.get("lon"))
            if lat is None:
                lat, lon = (_nb(r.get("latitude")) or 0) / 100000, (_nb(r.get("longitude")) or 0) / 100000
            if not lat:
                continue
            prix = {c: {"prix": _nb(r.get(f"{c}_prix")), "maj": r.get(f"{c}_maj")} for c in CARBURANTS_NOMS if _nb(r.get(f"{c}_prix"))}
            if carburant and carburant not in prix:
                continue
            stations.append({"id": r.get("id"), "adresse": f"{r.get('adresse', '')}, {r.get('cp', '')} {r.get('ville', '')}".strip(", "),
                             "lat": lat, "lon": lon, "prix": prix, "automate_24h": r.get("horaires_automate_24_24") in ("Oui", "oui", True),
                             "ruptures": _liste(r.get("carburants_indisponibles")), "distance_km": distance_km(centre, (lat, lon))})
        if carburant:
            stations.sort(key=lambda s: s["prix"][carburant]["prix"])
        else:
            stations.sort(key=lambda s: s["distance_km"])
        return {"stations": stations, "noms": CARBURANTS_NOMS, "sources": {"carburants": "ok"}}

    # ------------------------------------------------------------ outils
    async def _ensemble(self, taches: dict) -> tuple[list[dict], dict[str, str]]:
        noms = list(taches)
        resultats = await asyncio.gather(*taches.values(), return_exceptions=True)
        tout, sources = [], {}
        for nom, r in zip(noms, resultats):
            if isinstance(r, BaseException):
                sources[nom] = f"indisponible ({_court(r)})"
            else:
                sources[nom] = "ok"
                tout.extend(r)
        return tout, sources

    async def fermer(self) -> None:
        await self.http.aclose()


def decoder_polyline(texte: str, precision: int = 6) -> list[tuple[float, float]]:
    """Décode une polyligne encodée (format Google, précision 6 chez Valhalla) en [(lat, lon), …]."""
    points, index, lat, lon, facteur = [], 0, 0, 0, 10 ** precision
    while index < len(texte):
        valeurs = []
        for _ in range(2):
            decalage = resultat = 0
            while True:
                b = ord(texte[index]) - 63
                index += 1
                resultat |= (b & 0x1F) << decalage
                decalage += 5
                if b < 0x20:
                    break
            valeurs.append(~(resultat >> 1) if resultat & 1 else resultat >> 1)
        lat += valeurs[0]
        lon += valeurs[1]
        points.append((lat / facteur, lon / facteur))
    return points


def _court(e: BaseException) -> str:
    return str(e)[:80] or type(e).__name__


def _liste(v: Any) -> list[str]:
    if isinstance(v, list):
        return [str(x) for x in v]
    return [x for x in re.split(r"[;,]\s*", str(v or "")) if x]


_MANOEUVRES = {"turn": "Tourner", "depart": "Départ", "arrive": "Arrivée", "roundabout": "Au rond-point", "rotary": "Au rond-point",
               "merge": "S'insérer", "fork": "À l'embranchement", "on ramp": "Prendre la bretelle", "off ramp": "Sortir",
               "continue": "Continuer", "new name": "Continuer", "end of road": "Au bout de la route"}
_COTES = {"left": "à gauche", "right": "à droite", "slight left": "légèrement à gauche", "slight right": "légèrement à droite",
          "sharp left": "franchement à gauche", "sharp right": "franchement à droite", "straight": "tout droit", "uturn": "demi-tour"}


def _consigne(instruction: dict, rue: str) -> str:
    t, m = instruction.get("type", ""), instruction.get("modifier", "")
    texte = " ".join(x for x in (_MANOEUVRES.get(t, t.capitalize() if t else "Continuer"), _COTES.get(m, "")) if x)
    if t == "arrive":
        return "Arrivée"
    return f"{texte}{' sur ' + rue if rue else ''}"
