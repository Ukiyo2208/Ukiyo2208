"""Veille de Bêta (borne, caméras, voiture, coucher, préchauffage) et modes de la maison (saisons, vacances)."""

import random
import pytest
from datetime import datetime

from app import commandes, modes, veille

LA = [{"id": "person.b", "etat": "home"}]
PARTIS = [{"id": "person.b", "etat": "not_home"}, {"id": "person.l", "etat": "work"}]


def _borne(statut="Charging", kw=7.2, session=0.0, courant=16):
    return {"statut": statut, "libelle": statut, "en_charge": statut == "Charging", "branchee": statut != "Available",
            "kw": kw, "session_kwh": session, "courant_max": courant,
            "entites": {"courant": "number.charger_maximum_current", "controle": "switch.charger_charge_control"}}


def test_delestage_de_la_borne():
    v = veille.Veille(abonnement_kva=9, courant_max=16)
    courant, m = v.delestage(9200, _borne(courant=16), 0)
    assert courant is not None and 6 <= courant < 16 and "ne pas disjoncter" in m.message
    assert v.delestage(9100, _borne(courant=courant), 1)[1] is None  # un seul message
    assert v.delestage(5000, _borne(courant=10), 10) == (None, None)  # attend 2 minutes de calme
    assert v.delestage(5000, _borne(courant=10), 140)[0] == 12
    assert v.delestage(9500, _borne(courant=6), 200) == (None, None)  # déjà au minimum
    assert v.delestage(9500, _borne("Preparing"), 300) == (None, None)  # pas en charge
    assert v.delestage(None, _borne(), 400) == (None, None)  # sans compteur général
    # Un courant baissé à la main (essai) n'est jamais remonté par Bêta
    v2 = veille.Veille(abonnement_kva=9, courant_max=16)
    assert v2.delestage(5000, _borne(courant=8), 0) == (None, None) and v2.delestage(5000, _borne(courant=8), 300) == (None, None)
    # ABONNEMENT_KVA=0 : délestage arrêté, même si la maison tire beaucoup
    v0 = veille.Veille(abonnement_kva=0, courant_max=16)
    assert v0.delestage(20000, _borne(courant=16), 0) == (None, None) and v0.delestage(100, _borne(courant=8), 300) == (None, None)


def test_puissance_generale():
    app = [{"id": "sensor.linky_papp", "nom": "Linky", "etat": "2.4", "attr": {"device_class": "power", "unit_of_measurement": "kW"}},
           {"id": "sensor.prise_tv", "nom": "TV", "etat": "80", "attr": {"device_class": "power", "unit_of_measurement": "W"}}]
    assert veille.puissance_generale(app) == 2400
    assert veille.puissance_generale(app[1:]) is None


def test_rapport_de_fin_de_charge(tmp_path):
    v = veille.Veille(tmp_path / "charges.json", prix_kwh=0.25)
    debut = datetime(2026, 12, 9, 22, 0).timestamp()
    assert v.suivre_charge(_borne("Charging", session=0.5), 30, debut) is None
    assert v.suivre_charge(_borne("Charging", kw=7.4, session=18.0), 70, debut + 7200) is None
    assert v.suivre_charge(_borne("SuspendedEV", session=20.0), 80, debut + 9000) is None
    m = v.suivre_charge(_borne("Available", session=0.0), 80, debut + 9300)  # compteur remis à zéro au débranchement
    assert m.titre == "🔋 Charge terminée" and "20,0 kWh en 2 h 00 · 5,00 €" in m.message and "30 % → 80 % (+50 %)" in m.message and "0,10 € les 1 %" in m.message
    assert "Ce mois-ci : 1 charge, 20,0 kWh, 5,00 €" in m.message
    relu = veille.Veille(tmp_path / "charges.json").bilan_charges(debut)
    assert relu["mois"] == {"nombre": 1, "kwh": 20.0, "euros": 5.0, "pct_charges": 50.0, "pct_utilises": 0}
    assert v.suivre_charge(_borne("Available"), None, debut + 9400) is None


CAMERA = {"id": "camera.portail", "nom": "Caméra portail", "piece": "Jardin", "piece_id": "jardin"}
SALON = {"id": "camera.salon", "nom": "Caméra salon", "piece": "Salon", "piece_id": "salon"}


def _capteur(eid, cls=None, piece="jardin"):
    return {"id": eid, "nom": eid, "etat": "on", "piece_id": piece, "attr": {"device_class": cls} if cls else {}}


def test_cameras_et_livreur():
    v = veille.Veille(mode_cameras="exterieur")
    m = v.detection(_capteur("binary_sensor.portail_person"), CAMERA, LA, lumieres_piece=True, maintenant=0)
    assert m.titre == "👤 Quelqu'un dehors" and m.camera == "camera.portail"
    assert [b["id"] for b in m.boutons] == ["lumieres:allumer:jardin", "camera:taire:camera.portail"]
    assert v.detection(_capteur("binary_sensor.portail_person"), CAMERA, LA, maintenant=60) is None  # pas deux fois en 10 min
    # dedans : rien tant que quelqu'un est là ; tout quand la maison est vide
    assert v.detection(_capteur("binary_sensor.salon_person", piece="salon"), SALON, LA, maintenant=0) is None
    assert v.detection(_capteur("binary_sensor.salon_motion", "motion", "salon"), SALON, LA, maintenant=0) is None
    alerte = v.detection(_capteur("binary_sensor.salon_motion", "motion", "salon"), SALON, PARTIS, maintenant=1000)
    assert alerte.titre.startswith("🚨") and alerte.niveau == "attention"
    # sonnette : livreur si un colis est attendu (Bêta Tool)
    porte = {"id": "camera.porte", "nom": "Sonnette porte", "piece": "Entrée", "piece_id": "entree"}
    assert v.detection(_capteur("binary_sensor.porte_visitor", piece="entree"), porte, LA, colis_attendus=1, maintenant=0).titre == "📦 Livreur à la porte"
    assert v.detection(_capteur("event.porte_doorbell", "doorbell", "entree"), porte, LA, maintenant=500).titre == "🔔 On sonne à la porte"
    assert v.detection(_capteur("binary_sensor.porte_package", piece="entree"), porte, LA, maintenant=1500).titre == "📦 Colis déposé"
    # silence demandé avec le bouton
    v.taire("camera.portail", 60)
    assert v.detection(_capteur("binary_sensor.portail_person"), CAMERA, PARTIS) is None
    assert veille.Veille(mode_cameras="non").detection(_capteur("binary_sensor.porte_visitor"), porte, LA) is None


def test_camera_liee_au_capteur():
    app = [{"id": "camera.allee", "nom": "Allée", "piece_id": "jardin"}, {"id": "binary_sensor.allee_person", "piece_id": "jardin"}]
    groupes = [{"nom": "Allée", "entites": ["camera.allee", "binary_sensor.allee_person"]}]
    assert veille.camera_de(app[1], app, groupes)["id"] == "camera.allee"
    assert veille.camera_de({"id": "binary_sensor.x", "piece_id": "jardin"}, app, [])["id"] == "camera.allee"
    assert veille.camera_de({"id": "binary_sensor.y", "piece_id": "cave"}, app, []) is None


def _voiture(verrou="unlocked", batterie="25", position="home", demarrage=True):
    champs = {"verrou": {"id": "lock.fordpass_doors", "etat": verrou}, "batterie": {"id": "sensor.fordpass_soc", "etat": batterie},
              "position": {"id": "device_tracker.fordpass", "etat": position}}
    if demarrage:
        champs["demarrage"] = {"id": "button.fordpass_remote_start", "etat": "unknown"}
    return {"nom": "Puma", "champs": champs}


def test_voiture_pas_verrouillee():
    v = veille.Veille()
    nuit = datetime(2026, 12, 9, 23, 0)
    assert v.voiture_verrou(_voiture(), LA, nuit) is None  # attend 5 minutes
    m = v.voiture_verrou(_voiture(), LA, nuit.replace(minute=6))
    assert m and m.boutons == [] and m.ouvrir == "voiture"  # commande sur la tablette ; ailleurs, l'appli
    assert v.voiture_verrou(_voiture(), LA, nuit.replace(minute=30)) is None  # une fois
    assert veille.Veille().voiture_verrou(_voiture(), LA, datetime(2026, 12, 9, 15, 0)) is None  # journée, quelqu'un là
    assert veille.Veille().voiture_verrou(_voiture("locked"), PARTIS, nuit) is None


def test_rappel_du_soir_et_prechauffage():
    v = veille.Veille(heure_rappel="21:00", seuil_batterie=30, trajet_min=20)
    soir = datetime(2026, 12, 9, 21, 5)
    m = v.rappel_charge(_voiture(batterie="25"), _borne("Available"), False, soir)
    assert m and "25 %" in m.message
    assert v.rappel_charge(_voiture(batterie="25"), _borne("Available"), False, soir) is None  # une fois par jour
    assert veille.Veille().rappel_charge(_voiture(batterie="25"), _borne("Preparing"), False, soir) is None  # déjà branchée
    assert veille.Veille().rappel_charge(_voiture(batterie="80"), None, False, soir) is None
    assert veille.Veille().rappel_charge(_voiture(batterie="25"), None, True, soir) is None  # vacances
    # rendez-vous à 8 h 30, 20 min de route : proposition entre 7 h 55 et 8 h 10 s'il gèle
    ev = [{"time": "08:30", "title": "Dentiste"}]
    w = veille.Veille(trajet_min=20)
    assert w.prechauffage(_voiture(), ev, -2, "hiver", False, datetime(2026, 12, 9, 7, 40)) is None
    p = w.prechauffage(_voiture(), ev, -2, "hiver", False, datetime(2026, 12, 9, 8, 0))
    assert p and not p.boutons and p.ouvrir == "voiture" and "Dentiste" in p.message
    assert w.prechauffage(_voiture(), ev, -2, "hiver", False, datetime(2026, 12, 9, 8, 2)) is None
    assert veille.Veille().prechauffage(_voiture(), ev, 12, "hiver", False, datetime(2026, 12, 9, 8, 0)) is None  # pas froid
    assert veille.Veille().prechauffage(_voiture(), ev, 31, "ete", False, datetime(2026, 7, 9, 8, 0)).titre.startswith("❄️")
    assert veille.Veille().prechauffage(_voiture(demarrage=False), ev, -2, "hiver", False, datetime(2026, 12, 9, 8, 0)) is None


def test_coucher():
    app = [{"id": "binary_sensor.fenetre_cuisine", "nom": "Fenêtre cuisine", "etat": "on", "attr": {"device_class": "window"}},
           {"id": "alarm_control_panel.verisure", "nom": "Alarme", "etat": "disarmed", "attr": {}},
           {"id": "light.salon", "nom": "Salon", "etat": "on", "attr": {}}]
    v = veille.Veille(heure_coucher="22:30")
    assert v.coucher(app, _voiture(), None, {"id": "r2"}, datetime(2026, 12, 9, 21, 0)) is None
    m = v.coucher(app, _voiture(), _borne("Charging"), {"id": "r2"}, datetime(2026, 12, 9, 22, 31))
    assert m.titre == "🌙 Avant de dormir" and "Fenêtre cuisine" in m.message and "PAS verrouillée" in m.message
    assert [b["id"] for b in m.boutons] == ["lumieres:eteindre:tout"] and m.ouvrir == "alarme"
    assert "pas branchée" not in m.message  # 25 % mais la borne charge
    calme = v.coucher([{"id": "alarm_control_panel.v", "nom": "A", "etat": "armed_away", "attr": {}}], _voiture("locked", "80"), None, None, forcer=True)
    assert calme.titre == "🌙 Tout est en ordre pour la nuit" and not calme.boutons


def test_coucher_plus_complet():
    app = [{"id": "binary_sensor.fenetre_chambre", "nom": "Fenêtre chambre", "etat": "on", "piece_id": "chambre", "attr": {"device_class": "window"}},
           {"id": "climate.radiateur_chambre", "nom": "Radiateur", "etat": "heat", "piece_id": "chambre", "attr": {"hvac_action": "heating"}}]
    puissances = [{"id": "sensor.four_power", "nom": "Four", "watts": 2100, "general": False},
                  {"id": "sensor.frigo_power", "nom": "Frigo", "watts": 400, "general": False},
                  {"id": "sensor.linky_papp", "nom": "Linky", "watts": 3200, "general": True},
                  {"id": "sensor.tv_power", "nom": "TV", "watts": 90, "general": False}]
    m = veille.Veille().coucher(app, _voiture("locked", "22"), None, None, forcer=True, puissances=puissances)
    assert "🔥 Chauffage allumé avec la fenêtre ouverte : Fenêtre chambre" in m.message
    assert "⚡ Encore allumé : Four (2100 W)" in m.message and "Frigo" not in m.message and "TV" not in m.message
    assert "🔋 Puma à 22 % et pas branchée" in m.message and m.titre == "🌙 Avant de dormir"


def test_saisons():
    clim = {"id": "climate.clim_salon", "nom": "Clim salon", "etat": "off", "attr": {"hvac_modes": ["off", "cool", "dry"]}}
    rev = {"id": "climate.pac", "nom": "PAC", "etat": "off", "attr": {"hvac_modes": ["off", "cool", "heat"]}}
    radiateur = {"id": "switch.radiateur_chambre", "nom": "Radiateur chambre", "etat": "off", "attr": {}}
    assert modes.refus_saison("hiver", clim, "turn_on", {}) and modes.refus_saison("hiver", rev, "set_hvac_mode", {"hvac_mode": "cool"})
    assert not modes.refus_saison("hiver", rev, "set_hvac_mode", {"hvac_mode": "heat"})
    assert not modes.refus_saison("hiver", clim, "turn_off", {})  # éteindre est toujours permis
    assert modes.refus_saison("ete", radiateur, "turn_on", {}) and modes.refus_saison("ete", radiateur, "toggle", {})
    assert not modes.refus_saison("ete", {**radiateur, "etat": "on"}, "toggle", {})  # basculer un radiateur allumé = l'éteindre
    assert modes.refus_saison("ete", rev, "set_hvac_mode", {"hvac_mode": "heat"}) and not modes.refus_saison("ete", clim, "turn_on", {})
    assert not modes.refus_saison("libre", clim, "turn_on", {})
    assert modes.refus_saison("hiver", {"id": "light.salon", "nom": "Salon"}, "turn_on", {}) is None
    assert modes.saison_auto(datetime(2026, 7, 1)) == "ete" and modes.saison_auto(datetime(2026, 12, 1)) == "hiver"


def test_vacances(tmp_path):
    m = modes.Modes(tmp_path / "modes.json", "hiver")
    app = [{"id": "climate.pac", "nom": "PAC", "etat": "heat", "attr": {"hvac_modes": ["off", "heat", "cool"], "temperature": 20}},
           {"id": "climate.clim", "nom": "Clim", "etat": "cool", "attr": {"hvac_modes": ["off", "cool"], "temperature": 24}},
           {"id": "light.salon", "nom": "Lampe", "piece": "Salon", "etat": "on", "attr": {}},
           {"id": "light.jardin", "nom": "Spots", "piece": "Jardin", "etat": "off", "attr": {}}]
    appels = m.partir(app)
    assert ("climate", "set_temperature", {"entity_id": "climate.pac", "temperature": modes.HORS_GEL}) in appels
    assert ("climate", "turn_off", {"entity_id": "climate.clim"}) in appels and ("light", "turn_off", {"entity_id": "light.salon"}) in appels
    assert modes.Modes(tmp_path / "modes.json").vacances  # gardé au redémarrage
    # simulation de présence : une lumière d'une pièce de vie le soir, jamais dehors
    hasard = random.Random(1)
    allumees = set()
    for minute in range(0, 240):
        for d, s, data in m.simulation(app, datetime(2026, 12, 9, 19, 0).replace(hour=19 + minute // 60, minute=minute % 60), hasard):
            if s == "turn_on":
                allumees.add(data["entity_id"])
    assert allumees == {"light.salon"}
    assert m.simulation(app, datetime(2026, 12, 9, 14, 0), hasard) == [] or all(s == "turn_off" for _, s, _ in m.simulation(app, datetime(2026, 12, 9, 14, 0), hasard))
    retour = m.rentrer()
    assert ("climate", "set_temperature", {"entity_id": "climate.pac", "temperature": 20}) in retour
    assert ("climate", "set_hvac_mode", {"entity_id": "climate.clim", "hvac_mode": "cool"}) in retour
    assert not m.vacances


def test_commandes_vocales():
    attendu = {"charge la voiture": ("borne", "demarrer"), "arrête la charge": ("borne", "arreter"),
               "combien a coûté la dernière charge ?": ("charges", ""), "active l'alarme": ("alarme", "activer"),
               "désactive l'alarme": ("alarme", "desactiver"), "mode vacances": ("modes", "partir"), "on est rentrés": ("modes", "rentrer"),
               "passe en mode été": ("modes", "ete"), "tout est fermé ?": ("coucher", "")}
    for phrase, (t, a) in attendu.items():
        i = commandes.reconnaitre(phrase)
        assert (i.type, i.action) == (t, a), phrase
    assert commandes.reconnaitre("allume le salon") is None


def test_api_boutons_saisons_cameras(monkeypatch, tmp_path):
    import asyncio

    from fastapi.testclient import TestClient

    from app import main, notifications
    from app.routeur import Routeur
    from app.settings import Settings

    monkeypatch.setenv("BETA_TOKEN", "secret")
    monkeypatch.setenv("BETA_CONFIG", str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ALERTES", "non")
    monkeypatch.setenv("SAISON", "hiver")
    monkeypatch.setenv("BETA_DONNEES", str(tmp_path))
    envoyes = []
    monkeypatch.setattr(notifications, "envoyer", lambda titre, message, niveau="info", **k: envoyes.append((titre, k)))

    class HA:
        services = []

        async def maison(self, motif_voiture="fordpass"):
            return {"appareils": [
                {"id": "climate.clim_salon", "nom": "Clim salon", "etat": "off", "piece_id": "salon", "attr": {"hvac_modes": ["off", "cool"]}},
                {"id": "light.jardin", "nom": "Spots", "etat": "off", "piece_id": "jardin", "attr": {}},
                {"id": "camera.portail", "nom": "Caméra portail", "etat": "idle", "piece": "Jardin", "piece_id": "jardin", "attr": {}},
                {"id": "binary_sensor.portail_person", "nom": "Personne portail", "etat": "off", "piece": "Jardin", "piece_id": "jardin", "attr": {}}],
                "appareils_ha": {}, "personnes": [{"id": "person.b", "nom": "B", "etat": "home"}],
                "voiture": [{"id": "lock.fordpass_doors", "nom": "Portes", "etat": "unlocked"}], "domicile": None, "meteo": None}

        async def attributs(self, entite):
            return {}

        async def service(self, domaine, service, donnees):
            HA.services.append((domaine, service, donnees))

    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        main.etat["routeur"] = Routeur(Settings(), HA(), None, None, extras=main._commandes_beta)
        main.etat.pop("modes", None)
        main.etat.pop("veille", None)
        main._maison_cache["valeur"] = None
        main._flux["vivant"] = True
        etat_ = c.get("/v1/maison/etat").json()
        assert etat_["modes"]["saison"] == "hiver"
        # hiver : la clim est refusée, partout
        r = c.post("/v1/maison/action", json={"entite": "climate.clim_salon", "action": "allumer"})
        assert r.status_code == 400 and "hiver" in r.json()["detail"]
        assert c.put("/v1/modes", json={"saison": "ete"}).json()["saison"] == "ete"
        assert c.post("/v1/maison/action", json={"entite": "climate.clim_salon", "action": "allumer"}).json() == {"ok": True}
        # boutons des notifications
        assert "1 lumière allumée" in c.post("/v1/bouton", json={"id": "lumieres:allumer:jardin"}).json()["texte"]
        assert HA.services[-1] == ("light", "turn_on", {"entity_id": ["light.jardin"]})
        # alarme et voiture : jamais par une notification (seulement la tablette de la maison)
        for ident in ("voiture:verrouiller", "voiture:deverrouiller", "alarme:activer", "android:r2"):
            r = c.post("/v1/bouton", json={"id": ident})
            assert r.status_code == 403 and "tablette" in r.json()["detail"]
        assert ("lock", "lock", {"entity_id": "lock.fordpass_doors"}) not in HA.services
        assert "tablette" in c.post("/v1/texte", json={"texte": "active l'alarme", "personne": None, "confiance": 1.0}).json()["reponse"]
        assert c.get("/v1/maison/etat").json()["applis"]["voiture"]["ios"] == "shortcuts://run-shortcut?name=Voiture"
        assert "1 h" in c.post("/v1/bouton", json={"id": "camera:taire:camera.jardin"}).json()["texte"]
        # caméra : quelqu'un au portail → message avec l'image et les boutons
        envoyes.clear()

        async def detecter():
            main._changement({"entity_id": "binary_sensor.portail_person", "state": "on", "attributes": {}})
            await asyncio.sleep(0.05)
        asyncio.run(detecter())
        titre, k = envoyes[-1]
        assert titre == "👤 Quelqu'un dehors" and k["camera"] == "camera.portail"
        assert {"id": "lumieres:allumer:jardin", "titre": "💡 Allumer les lumières"} in k["boutons"]
        # voix et Discord passent par les mêmes commandes
        assert "vacances" in c.post("/v1/texte", json={"texte": "mode vacances", "personne": None, "confiance": 1.0}).json()["reponse"].lower()
        assert c.get("/v1/modes").json()["vacances"] is True
        main._flux["vivant"] = False


def test_ouvrir_l_appli_sur_le_telephone(monkeypatch):
    import json as json_

    from app import confiance, notifications
    liens = confiance.liens_applis({"alarme": "Alarme maison", "voiture": ""}, {"alarme": "fr.verisure.mobile", "voiture": "pas un paquet; rm"})
    assert liens["alarme"]["ios"] == "shortcuts://run-shortcut?name=Alarme%20maison"
    assert liens["alarme"]["android"] == "intent://#Intent;package=fr.verisure.mobile;end"
    assert liens["voiture"] == {"ios": "", "android": "", "android_app": "", "paquet": "", "raccourci": ""}
    monkeypatch.setenv("HA_TOKEN", "x")
    corps = json_.loads(notifications.requete("ha:mobile_app_iphone", "🚗", "Pas verrouillée", ouvrir=liens["alarme"]).data)
    assert corps["data"] == {"url": "shortcuts://run-shortcut?name=Alarme%20maison", "clickAction": "app://fr.verisure.mobile"}


def test_heures_pleines_et_creuses(tmp_path):
    from app import energie, tarifs
    t = tarifs.Tarif(tmp_path / "tarif.json", base=0.25, hp=0.27, hc=0.20, heures_creuses="22:00-06:00, 12:30-14:30")
    assert t.mode == "hphc"
    assert t.prix(datetime(2026, 12, 9, 23, 0)) == 0.20 and t.prix(datetime(2026, 12, 9, 5, 59)) == 0.20
    assert t.prix(datetime(2026, 12, 9, 6, 0)) == 0.27 and t.prix(datetime(2026, 12, 9, 13, 0)) == 0.20
    assert round(t.moyen(), 4) == round(0.20 * 10 / 24 + 0.27 * 14 / 24, 4)
    with pytest.raises(ValueError):
        t.regler("hphc", 0.25, 0.27, 0.2, "25:00-06:00")
    t.regler("hphc", "0,25", "0,2700", "0,2068", "01:30-07:30")
    assert tarifs.Tarif(tmp_path / "tarif.json").etat()["heures_creuses"] == "01:30-07:30"  # gardé
    # bilan heure par heure : 2 kWh à 3 h (creuse), 1 kWh à 18 h (pleine)
    def ms(h):
        return datetime(2026, 12, 9, h).timestamp() * 1000
    app = [{"id": "sensor.linky", "nom": "Linky", "etat": "100", "attr": {"device_class": "energy", "unit_of_measurement": "kWh"}}]
    b = energie.bilan(app, {"sensor.linky": [{"start": ms(3), "change": 2}, {"start": ms(18), "change": 1}]}, t, "2026-12-09")
    assert b["resume"]["aujourdhui"] == {"kwh": 3, "euros": round(2 * 0.2068 + 0.27, 2), "kwh_hc": 2}
    assert b["tarif"]["mode"] == "hphc"
    assert energie.bilan(app, {}, 0.25, "2026-12-09")["prix_kwh"] == 0.25  # tarif unique, comme avant
    # une charge de 22 h à minuit puis jusqu'à 7 h : comptée au prix de chaque heure
    v = veille.Veille(prix_kwh=0.25)
    v.tarif = tarifs.Tarif(None, hp=0.27, hc=0.20, heures_creuses="23:00-07:00")
    debut = datetime(2026, 12, 9, 22, 0).timestamp()
    v.suivre_charge(_borne("Charging", session=0), 50, debut)
    v.suivre_charge(_borne("Charging", session=7), 60, debut + 3599)  # 7 kWh avant 23 h : heures pleines
    v.suivre_charge(_borne("Charging", session=17), 80, debut + 3 * 3600)  # 10 kWh la nuit
    m = v.suivre_charge(_borne("Finishing", session=17), 80, debut + 3 * 3600 + 60)
    assert v.charges[-1]["euros"] == round(7 * 0.27 + 10 * 0.20, 2) and v.charges[-1]["kwh_hc"] == 10
    assert "(59 % en creuses)" in m.message and "HC 10,0 kWh · 2,00 €" in m.message and "HP 7,0 kWh · 1,89 €" in m.message
    assert "0,70 € économisés" in m.message  # 17 kWh tout en HP : 4,59 €
    assert v.charges[-1]["euros_hc"] == 2.0 and v.charges[-1]["tout_hp"] == 4.59


def test_batterie_chargee_et_dechargee(tmp_path):
    v = veille.Veille(tmp_path / "charges.json", prix_kwh=0.25)
    j1 = datetime(2026, 12, 3, 22, 0).timestamp()
    # 1re recharge : 20 -> 80 % pour 30 kWh (7,50 €, soit 0,125 € le 1 %)
    v.suivre_charge(_borne("Charging", session=0.5), 20, j1)
    v.suivre_charge(_borne("Charging", session=30), 80, j1 + 3600)
    v.suivre_charge(_borne("Available"), 80, j1 + 3700)
    # on roule : 80 -> 45 %, 2e recharge 45 -> 90 %
    j2 = j1 + 3 * 86400
    v.suivre_charge(_borne("Charging", session=0.5), 45, j2)
    en_cours = v.bilan_charges(j2 + 60)["en_cours"]
    assert en_cours["batterie_debut"] == 45 and en_cours["kwh"] == 0.5
    v.suivre_charge(_borne("Charging", session=22.5), 90, j2 + 3600)
    v.suivre_charge(_borne("Available"), 90, j2 + 3700)
    b = v.bilan_charges(j2 + 7200, batterie=72)
    derniere = b["dernieres"][0]
    assert derniere["gain"] == 45 and derniere["utilise_avant"] == 35 and derniere["euros_utilise_avant"] == round(35 * 7.5 / 60, 2)
    assert b["mois"]["pct_charges"] == 105 and b["mois"]["pct_utilises"] == 35
    assert b["depuis"] == {"fin": derniere["fin"], "batterie_fin": 90, "batterie": 72, "utilise": 18, "euros": round(18 * derniere["euros_par_pct"], 2)}
    assert b["en_cours"] is None


def test_mylight_solaire_et_reinjection():
    from app import energie

    def capteur(ident, unite="kWh", classe="energy", etat="100"):
        return {"id": ident, "nom": ident.split(".")[1].replace("_", " "), "etat": etat,
                "attr": {"device_class": classe, "unit_of_measurement": unite}}
    app = [capteur("sensor.total_solar_production", "W/h"), capteur("sensor.grid_returned_energy", "W/h"),
           capteur("sensor.total_grid_with_battery_consumption", "W/h"), capteur("sensor.total_grid_without_battery_consumption", "W/h"),
           capteur("sensor.total_green_energy", "W/h"), capteur("sensor.battery_state", "kW", "power", "1.2"),
           capteur("sensor.solar_power", "W", "power", "2300"), capteur("sensor.prise_four")]
    assert [energie.role(a) for a in app] == ["production", "injection", "conso", "a_part", "a_part", "a_part", "production", "conso"]
    jour = datetime(2026, 12, 9, 12).timestamp() * 1000
    stats = {"sensor.total_solar_production": [{"start": jour, "change": 9000}], "sensor.grid_returned_energy": [{"start": jour, "change": 3000}],
             "sensor.total_grid_with_battery_consumption": [{"start": jour, "change": 6000}],
             "sensor.total_grid_without_battery_consumption": [{"start": jour, "change": 8000}], "sensor.prise_four": [{"start": jour, "change": 1.5}]}
    b = energie.bilan(app, stats, 0.25, "2026-12-09")
    r = b["resume"]["aujourdhui"]
    assert r["kwh"] == 6 and r["production_kwh"] == 9 and r["injection_kwh"] == 3  # le solaire n'est pas de la consommation
    assert b["solaire"] == {"watts": 2300} and b["compteur_general"]


def test_pince_derriere_le_disjoncteur():
    from app import energie
    app = [{"id": "sensor.shelly_pro_em_channel_1_power", "nom": "Shelly canal 1", "etat": "6900", "attr": {"device_class": "power", "unit_of_measurement": "W"}},
           {"id": "sensor.prise_maison_tv", "nom": "TV maison", "etat": "90", "attr": {"device_class": "power", "unit_of_measurement": "W"}}]
    assert veille.puissance_generale(app) == 90  # deviné au nom (« maison ») : la mauvaise
    assert veille.puissance_generale(app, "sensor.shelly_pro_em_channel_1_power") == 6900  # COMPTEUR_GENERAL
    app[0]["etat"] = "-1500"  # les panneaux rendent au réseau
    assert veille.puissance_generale(app, "sensor.shelly_pro_em_channel_1_power") == 0
    b = energie.bilan(app, {}, 0.25, "2026-12-09", general="sensor.shelly_pro_em_channel_1_power")
    assert b["puissance"]["source"] == "compteur général"


def test_charge_maligne_soleil_et_heures_creuses():
    from app import pilotage
    p = pilotage.Pilote(courant_max=16, cible=80, tolerance_w=300)

    def borne_(statut="Preparing", kw=0.0, courant=16):
        return _borne(statut, kw=kw, courant=courant)
    # normal : rien ne change
    assert p.decider("normal", borne_(), -3000, False) == ([], None)
    # charge refusée ou en attente : jamais lancée
    assert p.decider("malin", borne_(), -5000, True, demande={"etat": "refusee"}) == ([], None)
    # heures creuses : pleine puissance
    a, avis = p.decider("malin", borne_(), 800, True, batterie=40, maintenant=0)
    assert ("charge", True) in a and avis.titre.startswith("🌙")
    # 80 % atteints : arrêt
    a, avis = p.decider("malin", borne_("Charging", kw=3.7), 800, True, batterie=80, maintenant=30)
    assert a == [("charge", False)] and avis.titre.startswith("🔋")
    # le week-end au soleil : 2,3 kW rendus au réseau → démarrage après 2 minutes, à 11 A
    p2 = pilotage.Pilote(16, 80, 300)
    assert p2.decider("solaire", borne_(), -2300, False, maintenant=1000)[0] == []
    a, avis = p2.decider("solaire", borne_(), -2300, False, maintenant=1121)
    assert ("charge", True) in a and ("courant", 11) in a and avis.titre.startswith("☀️")
    # nuage : la maison tire 1 kW avec la voiture à 2,5 kW → surplus 1,8 kW = 7 A, on suit
    a, _ = p2.decider("solaire", borne_("Charging", kw=2.5, courant=11), 1000, False, maintenant=1200)
    assert a == [("courant", 7)]
    # plus de soleil pendant 5 minutes : pause
    assert ("charge", False) not in p2.decider("solaire", borne_("Charging", kw=1.4, courant=6), 2500, False, maintenant=1300)[0]  # pas encore
    a, avis = p2.decider("solaire", borne_("Charging", kw=1.4, courant=6), 2500, False, maintenant=1700)
    assert ("charge", False) in a and avis.titre.startswith("⛅")
    # solaire sans compteur général
    p3 = pilotage.Pilote()
    a, avis = p3.decider("solaire", borne_(), None, False)
    assert a == [] and "COMPTEUR_GENERAL" in avis.message
    # heures creuses seulement : rien en journée
    p4 = pilotage.Pilote()
    assert p4.decider("creuses", borne_(), -3000, False)[0] == []
    # voix
    assert commandes.reconnaitre("charge la voiture au soleil").action == "charge:solaire"
    assert commandes.reconnaitre("lance la charge").type == "borne"


def test_recalcul_des_recharges_apres_changement_de_prix(tmp_path):
    from app import tarifs
    v = veille.Veille(tmp_path / "charges.json", prix_kwh=0.25)
    debut = datetime(2026, 12, 3, 21, 0).timestamp()  # 21 h -> 1 h : moitié avant 23 h, moitié après
    v.suivre_charge(_borne("Charging", session=0.5), 20, debut)
    v.suivre_charge(_borne("Charging", session=20), 80, debut + 4 * 3600)
    v.suivre_charge(_borne("Available"), 80, debut + 4 * 3600 + 60)
    assert v.charges[-1]["euros"] == 5.0
    t = tarifs.Tarif(None, hp=0.30, hc=0.20, heures_creuses="23:00-07:00")
    v.tarif = t
    assert v.recalculer_charges(t) == 1
    c = v.charges[-1]
    assert c["estime"] and c["kwh_hc"] == 10 and c["euros"] == 10 * 0.2 + 10 * 0.3 and c["tout_hp"] == 6.0
    assert v.bilan_charges(debut + 5 * 3600)["mois"]["economie"] == 1.0
    t.regler("base", 0.25, 0.30, 0.20, "23:00-07:00")
    v.recalculer_charges(t)
    assert v.charges[-1]["euros"] == 5.0 and "kwh_hc" not in v.bilan_charges(debut + 5 * 3600)["mois"]


def test_pilote_respecte_le_delestage():
    from app import pilotage
    p = pilotage.Pilote(courant_max=16, cible=80)
    b = _borne(courant=10)
    # heures creuses : le pilote voudrait 16 A, mais le délestage a baissé la borne à 10 A
    actions, _ = p.decider("creuses", b, 8000, True, 40, maintenant=0, plafond=10)
    assert not any(a == "courant" for a, _ in actions)
    actions, _ = p.decider("creuses", b, 3000, True, 40, maintenant=100)
    assert ("courant", 16) in actions  # délestage fini : il remonte


def test_heures_creuses_gardees_au_redemarrage(tmp_path):
    from app import tarifs
    t = tarifs.Tarif(None, 0.25, 0.27, 0.20, "22:00-06:00")
    f = tmp_path / "charges.json"
    v = veille.Veille(f)
    v.tarif = t
    nuit = datetime(2026, 12, 10, 23, 0).timestamp()
    v.suivre_charge(_borne(session=0.0), 40, nuit)
    v.suivre_charge(_borne(session=10.0), 60, nuit + 3600)
    assert v.suivre_charge(_borne("Available", session=10.0), 60, nuit + 3700)
    relu = veille.Veille(f).charges[-1]
    assert relu["kwh_hc"] == 10.0 and relu["euros_hc"] == 2.0 and relu["tout_hp"] == 2.7


def test_un_bug_n_arrete_pas_la_veille(monkeypatch, tmp_path):
    import asyncio
    from app import main
    for k, val in {"BETA_TOKEN": "x", "BETA_DONNEES": str(tmp_path), "BETA_CONFIG": str(tmp_path / "absent.yaml"), "ALERTES": "non"}.items():
        monkeypatch.setenv(k, val)
    main.etat["settings"] = main.cfg.charger()
    for k in ("veille", "electricite", "routines", "modes", "pilote", "tarif"):
        main.etat.pop(k, None)

    async def brute(fraiche=False):
        return {"appareils": [], "personnes": [], "voiture": []}
    vu = []

    async def routines(*a, **k):
        vu.append("routines")

    async def casse(*a, **k):
        raise RuntimeError("pilote cassé")
    monkeypatch.setattr(main, "_maison_brute", brute)
    monkeypatch.setattr(main, "_borne", lambda: None)
    monkeypatch.setattr(main, "_piloter_charge", casse)
    monkeypatch.setattr(main, "_routines_veille", routines)
    asyncio.run(main._veiller(datetime(2026, 12, 12, 15, 0)))
    assert vu == ["routines"]


def test_resume_sans_home_assistant(monkeypatch, tmp_path):
    import asyncio
    from fastapi import HTTPException
    from app import main, resume
    for k, val in {"BETA_TOKEN": "x", "BETA_DONNEES": str(tmp_path), "BETA_CONFIG": str(tmp_path / "absent.yaml"), "ALERTES": "non"}.items():
        monkeypatch.setenv(k, val)
    main.etat["settings"] = main.cfg.charger()
    main.etat.setdefault("surveillance", main.alertes_.Surveillance(20))

    async def brute(fraiche=False):
        raise HTTPException(503, "Home Assistant injoignable")

    async def outil(*a):
        return {}
    monkeypatch.setattr(main, "_maison_brute", brute)
    monkeypatch.setattr(resume, "lire_beta_tool", outil)
    r = asyncio.run(main._resume(perso=False))
    assert "Je n'arrive pas à joindre la maison" in r["texte"] and "Tout est calme" not in r["texte"]
