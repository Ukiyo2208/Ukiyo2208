"""Onduleur, vigilance Météo-France, annonces, mots laissés, temps d'écran, connexions refusées, mises à jour."""

import asyncio
from datetime import datetime

from app import commandes, foyer as fy


def _foyer(tmp_path, **reglages):
    f = fy.Foyer.charger(tmp_path / "foyer.json")
    if reglages:
        f.regler(reglages)
    return f


def test_onduleur(tmp_path):
    f = _foyer(tmp_path)
    app = lambda etat: [{"id": "sensor.eaton_status_data", "nom": "Eaton Status Data", "etat": etat},  # noqa: E731
                        {"id": "sensor.eaton_status", "nom": "Eaton Status", "etat": "Online"},
                        {"id": "sensor.eaton_battery_charge", "etat": "87"}, {"id": "sensor.eaton_battery_runtime", "etat": "1500", "attr": {"unit_of_measurement": "s"}},
                        {"id": "sensor.salon_status", "etat": "ok"}]
    o = fy.onduleurs(app("OL CHRG"))
    assert o == [{"prefixe": "eaton", "nom": "Eaton", "etat": "secteur", "charge": 87.0, "autonomie": 25}]
    assert fy.alertes_onduleur(f, o) == []  # premier passage : on note seulement
    a = fy.alertes_onduleur(f, fy.onduleurs(app("OB DISCHRG")))
    assert a[0][2] == "attention" and "Coupure de courant" in a[0][1] and "25 min" in a[0][1]
    assert fy.alertes_onduleur(f, fy.onduleurs(app("OB DISCHRG"))) == []
    assert fy.alertes_onduleur(f, fy.onduleurs(app("OB LB")))[0][2] == "alerte"
    assert "revenu" in fy.alertes_onduleur(f, fy.onduleurs(app("OL")))[0][1]
    assert fy.Foyer.charger(tmp_path / "foyer.json").onduleurs == {"eaton": "secteur"}


def test_vigilance(tmp_path):
    f = _foyer(tmp_path, vigilance_volets=["cover.salon", "cover.porte_garage", "light.x"])
    assert f.reglages.vigilance_volets == ["cover.salon"]  # jamais le garage
    app = [{"id": "sensor.35_weather_alert", "nom": "35 Weather alert", "etat": "Orange",
            "attr": {"vigilance": {"Vent violent": "Orange", "Orages": "Jaune", "Canicule": "Vert"}}}]
    v = fy.vigilances(app)
    assert v[0]["niveau"] == 3 and v[0]["phenomenes"] == [("Vent violent", "orange"), ("Orages", "jaune")]
    texte, volets = fy.alerte_vigilance(f, v[0], "2026-12-12")
    assert texte.startswith("🟠 Vigilance orange : vent violent (orange)") and volets and "s'envoler" in texte
    assert fy.alerte_vigilance(f, v[0], "2026-12-12") is None  # déjà dit
    v[0]["niveau"], v[0]["couleur"] = 4, "rouge"
    assert fy.alerte_vigilance(f, v[0], "2026-12-12")[0].startswith("🔴")  # passe au rouge : on redit
    jaune = {"id": "sensor.35_weather_alert", "niveau": 2, "couleur": "jaune", "phenomenes": [("Pluie-inondation", "jaune")]}
    assert fy.alerte_vigilance(f, jaune, "2026-12-13") is None  # jaune : pas signalé par défaut
    appareils = [{"id": "cover.salon", "nom": "Volet salon"}]
    assert fy.appels_volets(f.reglages, appareils) == [("cover", "close_cover", {"entity_id": ["cover.salon"]})]
    assert fy.appels_volets(f.reglages, [{"id": "cover.salon", "nom": "Volet", "attr": {"device_class": "garage"}}]) == []


def test_annonces(tmp_path):
    f = _foyer(tmp_path, annonce_pieces={"salon": ["media_player.salon"], "cuisine": ["media_player.cuisine", "pas_un_media"]},
               annonce_personnes={"Léo": ["media_player.chambre_leo"], "Léa": ["media_player.chambre_lea"]}, annonce_enfants=["Léo", "Léa"])
    r = f.reglages
    assert r.annonce_pieces["cuisine"] == ["media_player.cuisine"]
    a = fy.comprendre_annonce("Dis aux enfants de venir manger", r, [])
    assert a == {"cibles": ["media_player.chambre_lea", "media_player.chambre_leo"], "message": "Venez manger !", "pour": "les enfants", "ou": "aux enfants"}
    a = fy.comprendre_annonce("Dis à Léo que le repas est prêt", r, [])
    assert a["cibles"] == ["media_player.chambre_leo"] and a["message"] == "Léo, le repas est prêt."
    a = fy.comprendre_annonce("Annonce dans le salon : on part dans 5 minutes", r, [])
    assert a["cibles"] == ["media_player.salon"] and a["message"] == "On part dans 5 minutes."
    a = fy.comprendre_annonce("annonce partout que le dîner est servi", r, [])
    assert len(a["cibles"]) == 4
    assert "erreur" in fy.comprendre_annonce("annonce dans le garage : coucou", r, [])
    assert fy.comprendre_annonce("dis à Marc de ranger sa chambre", r, ["Marc"])["message"] == "Marc, range sa chambre !"
    assert fy.comprendre_annonce("dis aux voisins de baisser le son", r, []) is None
    appels = fy.appel_annonce(r, "tts.piper", ["media_player.salon"], "À table !")
    assert appels == [("tts", "speak", {"entity_id": "tts.piper", "media_player_entity_id": ["media_player.salon"], "message": "À table !", "cache": False})]
    assert commandes.reconnaitre("Dis aux enfants de venir manger").type == "annonce"
    assert commandes.reconnaitre("annonce dans le salon : à table").type == "annonce"


def test_mots_laisses(tmp_path):
    f = _foyer(tmp_path)
    assert fy.comprendre_mot("Laisse un mot à Léa : n'oublie pas ta clé") == ("Lea", "n'oublie pas ta clé")
    fy.laisser_mot(f, "Léa", "n'oublie pas ta clé", de="Papa")
    fy.laisser_mot(f, "Léo", "Le goûter est dans le placard")
    personnes = [{"id": "person.lea", "nom": "Léa", "etat": "école"}]
    assert fy.arrivees(f, personnes) == []  # démarrage : on note
    assert fy.arrivees(f, [{"id": "person.lea", "nom": "Léa", "etat": "home"}])[0]["id"] == "person.lea"
    assert fy.arrivees(f, [{"id": "person.lea", "nom": "Léa", "etat": "home"}]) == []
    texte, mots = fy.lire_mots(f, "Lea")
    assert texte == "Mot de Papa : n'oublie pas ta clé." and len(mots) == 1
    assert fy.lire_mots(f, "Léa")[0] == "Pas de mot pour Léa."
    assert fy.lire_mots(f, None)[0] == "Pour Léo : Le goûter est dans le placard."
    i = commandes.reconnaitre("laisse un mot à Léa : rappelle-toi le piano")
    assert (i.type, i.action) == ("mot", "laisser")
    i = commandes.reconnaitre("Qu'est-ce qu'on m'a laissé ?")
    assert (i.type, i.action, i.detail) == ("mot", "lire", "")
    assert commandes.reconnaitre("il y a des mots pour Léo ?").detail == "Leo"


def test_temps_d_ecran(tmp_path):
    f = _foyer(tmp_path)
    assert f.reglages.ecran is False  # désactivé tant qu'on ne l'allume pas
    jeudi = datetime(2026, 12, 10, 19, 52)
    assert fy.etape_ecran(f, jeudi) is None
    f.regler({"ecran": True, "ecran_entite": "switch.console", "ecran_heure": "20:00", "ecran_avance": 10})
    assert fy.etape_ecran(f, jeudi) == "rappel" and fy.etape_ecran(f, jeudi.replace(minute=55)) is None
    assert fy.etape_ecran(f, jeudi.replace(hour=20, minute=1)) == "fin" and fy.etape_ecran(f, jeudi.replace(hour=20, minute=2)) is None
    assert fy.etape_ecran(f, datetime(2026, 12, 11, 20, 1)) is None  # vendredi : pas un soir d'école
    assert fy.appel_couper("switch.console") == [("switch", "turn_off", {"entity_id": "switch.console"})]
    assert fy.appel_couper("switch.portail") == [] and fy.appel_couper("lock.entree") == []
    f.regler({"ecran_entite": "switch.porte_garage"})
    assert f.reglages.ecran_entite == ""


def test_garde():
    g = fy.Garde()
    t = 1000.0
    assert fy.ip_client("172.18.0.3", {"x-forwarded-for": "1.2.3.4, 81.2.69.160"}) == "81.2.69.160"
    assert fy.ip_client("81.2.69.1", {"x-forwarded-for": "10.0.0.1"}) == "81.2.69.1"
    assert [g.echec("81.2.69.160", t + i) for i in range(5)] == [False, False, False, False, True]
    assert g.attente("81.2.69.160", t + 10) > 800 and g.attente("81.2.69.160", t + 1000) == 0
    assert [g.echec("192.168.1.5", t + i) for i in range(5)][-1] is True and g.attente("192.168.1.5", t + 6) == 0
    assert [g.echec("192.168.1.5", t + 10 + i) for i in range(5)][-1] is False  # une alerte par heure au plus


def test_mises_a_jour(tmp_path, monkeypatch):
    compose = """
    image: ghcr.io/home-assistant/home-assistant:stable
    image: vaultwarden/server:1.32.7
    image: ghcr.io/wg-easy/wg-easy:13
    image: ghcr.io/immich-app/immich-server:${IMMICH_VERSION:-v3.4.2}
    image: docker.io/valkey/valkey:9@sha256:abc
    image: onlyoffice/documentserver:8.3.3
    """
    imgs = fy.images_figees(compose, {"IMMICH_VERSION": "v3.5.0"})
    assert [(i["image"], i["version"]) for i in imgs] == [("vaultwarden/server", "1.32.7"), ("ghcr.io/wg-easy/wg-easy", "13"),
                                                           ("ghcr.io/immich-app/immich-server", "v3.5.0"), ("valkey/valkey", "9"),
                                                           ("onlyoffice/documentserver", "8.3.3")]
    assert fy.plus_recente("13", "v15.1.0") and not fy.plus_recente("15", "v15.1.0")
    assert fy.plus_recente("1.32.7", "1.33.0") and not fy.plus_recente("v3.5.0", "v3.5.0") and not fy.plus_recente("8.3.3", "v8.3.3")

    async def faux(projet, client):
        return {"vaultwarden": {"version": "1.33.2", "lien": "https://github.com/dani-garcia/vaultwarden/releases/tag/1.33.2", "date": "2026-11-30"},
                "wg-easy": {"version": "v13.0.0", "lien": "", "date": ""}}.get(projet.split("/")[1].lower())
    monkeypatch.setattr(fy, "derniere_version", faux)
    trouve = asyncio.run(fy.verifier_mises_a_jour(compose, env={}))
    assert [(x["image"], x["actuelle"], x["version"]) for x in trouve] == [("vaultwarden/server", "1.32.7", "1.33.2")]
    ha = fy.mises_a_jour_ha([{"id": "update.home_assistant_core_update", "nom": "Home Assistant Core", "etat": "on",
                              "attr": {"installed_version": "2026.11.3", "latest_version": "2026.12.0"}}, {"id": "update.x", "etat": "off"}])
    f = _foyer(tmp_path)
    texte = fy.message_mises_a_jour(f, trouve, ha)
    assert "server : 1.32.7 → 1.33.2" in texte and "Home Assistant Core : 2026.11.3 → 2026.12.0" in texte and "docker compose pull" in texte
    assert fy.message_mises_a_jour(f, trouve, ha) is None  # déjà signalé


def test_garantie_vers_beta_tool():
    for phrase in ("Le lave-linge est en panne", "Est-ce que la télé est encore sous garantie ?", "le frigo ne marche plus", "garantie du four"):
        assert commandes.reconnaitre(phrase).type == "beta_tool", phrase


def test_routes_du_foyer(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HTTPS_PORT", raising=False)
    appareils = [{"id": "media_player.salon", "nom": "Enceinte salon", "etat": "idle", "attr": {}},
                 {"id": "cover.salon", "nom": "Volet salon", "etat": "open", "attr": {}},
                 {"id": "cover.garage", "nom": "Porte de garage", "etat": "closed", "attr": {"device_class": "garage"}},
                 {"id": "switch.console", "nom": "Console", "etat": "on", "attr": {}},
                 {"id": "sensor.35_weather_alert", "nom": "Vigilance", "etat": "Rouge", "attr": {"vigilance": {"Vent violent": "Rouge"}}}]
    personnes = [{"id": "person.lea", "nom": "Léa", "etat": "not_home"}]

    async def brute(fraiche=False):
        return {"appareils": appareils, "personnes": personnes}
    monkeypatch.setattr(main, "_maison_brute", brute)
    appels, envois = [], []

    async def services(a):
        appels.extend(a)

    async def voix():
        return [{"id": "tts.piper", "nom": "Piper"}]
    monkeypatch.setattr(main, "_services_ha", services)
    monkeypatch.setattr(main, "_voix_ha", voix)
    monkeypatch.setattr(main, "_envoyer", lambda m: envois.append(m))
    h = {"Authorization": "Bearer secret"}
    with TestClient(main.app) as c:
        main.etat.pop("foyer", None)
        d = c.get("/v1/foyer", headers=h).json()
        assert [v["id"] for v in d["volets"]] == ["cover.salon"] and d["reglages"]["ecran"] is False
        d = c.put("/v1/foyer", headers=h, json={"annonce_pieces": {"salon": ["media_player.salon"]}, "vigilance_volets": ["cover.salon", "cover.garage"],
                                                "ecran_entite": "switch.console"}).json()
        assert d["reglages"]["vigilance_volets"] == ["cover.salon"]
        assert c.post("/v1/annonce", headers=h, json={"texte": "À table !", "ou": "salon"}).status_code == 200
        assert appels[-1] == ("tts", "speak", {"entity_id": "tts.piper", "media_player_entity_id": ["media_player.salon"], "message": "À table !", "cache": False})
        # vigilance rouge : alerte avec le bouton, les volets seulement sur clic
        asyncio.run(main._foyer_veille(appareils, personnes, datetime(2026, 12, 12, 15, 0)))
        m = next(m for m in envois if m.titre.startswith("⚠️"))
        assert m.boutons[0]["id"] == "vigilance:volets" and m.niveau == "alerte"
        assert not any(a[0] == "cover" for a in appels)
        assert c.post("/v1/bouton", headers=h, json={"id": "vigilance:volets"}).status_code == 200
        assert appels[-1] == ("cover", "close_cover", {"entity_id": ["cover.salon"]})
        assert c.post("/v1/bouton", headers=h, json={"id": "ecran:couper"}).status_code == 200
        assert appels[-1] == ("switch", "turn_off", {"entity_id": "switch.console"})
        # voix : annonce et mot laissé
        r = asyncio.run(main._commandes_beta(commandes.reconnaitre("annonce dans le salon : on part"), set()))
        assert r.texte == "C'est dit dans le salon : « On part. »"
        r = asyncio.run(main._commandes_beta(commandes.reconnaitre("laisse un mot à Léa : bravo pour ton contrôle"), set()))
        assert r.texte == "C'est noté, je le dirai à Lea en rentrant."
        assert c.get("/v1/foyer", headers=h).json()["mots"][0]["texte"] == "bravo pour ton contrôle"
        # jetons faux : 5 depuis Internet → 429
        main._garde.__init__()  # le client de test n'a pas d'adresse IP : il compte comme Internet
        for _ in range(5):
            assert c.get("/v1/foyer", headers={"Authorization": "Bearer faux"}).status_code == 401
        assert sum(m.titre == "🔒 Connexions refusées" for m in envois) == 1
        r = c.get("/v1/foyer", headers=h)
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 800
        main._garde.__init__()
