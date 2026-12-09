"""Écran Android de Bêta home : ADB simulé par un faux « adb » qui note ce qu'on lui demande."""

import asyncio
import json
import stat

import pytest

from app import android

FAUX_ADB = r"""#!/bin/sh
echo "$@" >> "{journal}"
case "$*" in
  *"connect "*) echo "connected to 192.168.1.60:5555";;
  *"getprop ro.product.model"*) echo "Pixel 4a";;
  *"getprop ro.build.version.release"*) echo "13";;
  *"wm size"*) echo "Physical size: 1080x2340";;
  *"SurfaceOrientation"*) echo "      SurfaceOrientation: {rotation}";;
  *"pm list packages"*) printf 'package:com.xiaomi.smarthome\npackage:com.exemple.robot_aspi\n';;
  *"monkey -p com.absent"*) echo "** No activities found to run, monkey aborted.";;
esac
exit 0
"""


def _appareil(tmp_path, rotation=0):
    journal = tmp_path / "journal.txt"
    adb = tmp_path / "adb"
    adb.write_text(FAUX_ADB.replace("{journal}", str(journal)).replace("{rotation}", str(rotation)))
    adb.chmod(adb.stat().st_mode | stat.S_IEXEC)
    a = android.Android(tmp_path / "android.json", "192.168.1.60:5555", adb=str(adb))
    return a, journal


def test_etat_gestes_et_applis(tmp_path):
    a, journal = _appareil(tmp_path)

    async def scenario():
        e = await a.etat()
        await a.toucher(0.5, 0.25)
        await a.glisser(0.5, 0.8, 0.5, 0.2, 250)
        await a.touche("retour")
        await a.texte("Bonjour à 100% chez moi")
        return e, await a.applis()
    e, applis = asyncio.run(scenario())
    assert e["connecte"] and e["modele"] == "Pixel 4a" and (e["largeur"], e["hauteur"]) == (1080, 2340)
    lignes = journal.read_text()
    assert "input tap 540 585" in lignes and "input swipe 540 1871 540 468 250" in lignes and "input keyevent 4" in lignes
    assert "input text 'Bonjour%sà%s100\\%%schez%smoi'" in lignes
    assert applis == [{"paquet": "com.exemple.robot_aspi", "nom": "Robot Aspi"}, {"paquet": "com.xiaomi.smarthome", "nom": "Xiaomi Home"}]


def test_paysage_inverse_les_coordonnees(tmp_path):
    a, journal = _appareil(tmp_path, rotation=1)
    asyncio.run(a.toucher(1, 1))
    assert "input tap 2339 1079" in journal.read_text()


def test_boutons_enregistres_et_rejoues(tmp_path, monkeypatch):
    a, journal = _appareil(tmp_path)
    vrai_sleep = asyncio.sleep
    monkeypatch.setattr(android.asyncio, "sleep", lambda s: vrai_sleep(0))
    r = a.enregistrer({"nom": "Lancer le robot", "paquet": "com.xiaomi.smarthome",
                       "etapes": [{"type": "attendre", "ms": 99999}, {"type": "toucher", "x": 0.9, "y": 0.1}, {"type": "touche", "touche": "accueil"}]})
    assert r["etapes"][0]["ms"] == android.ATTENTE_MAX_MS
    assert json.loads((tmp_path / "android.json").read_text())["raccourcis"][0]["nom"] == "Lancer le robot"
    asyncio.run(a.executer(r["id"]))
    lignes = journal.read_text()
    assert "monkey -p com.xiaomi.smarthome" in lignes and "input tap 971 234" in lignes and "input keyevent 3" in lignes
    a.supprimer(r["id"])
    assert a.raccourcis == []


def test_garde_fous(tmp_path):
    a, _ = _appareil(tmp_path)
    # alarme et voiture : un bouton peut ouvrir l'appli à l'écran, jamais rejouer des gestes
    ouvrir = a.enregistrer({"nom": "Verisure", "paquet": "fr.verisure.mobile"})
    assert ouvrir["ouvrir"] and ouvrir["etapes"] == []
    assert a.enregistrer({"nom": "Ma voiture", "paquet": "com.ford.fordpasseu"})["ouvrir"]
    for mauvais in ({"nom": "Désarmer", "paquet": "fr.verisure.mobile", "etapes": [{"type": "toucher", "x": .5, "y": .5}]},
                    {"nom": "Voiture", "paquet": "com.ford.fordpasseu", "etapes": [{"type": "toucher", "x": .5, "y": .5}]},
                    {"nom": "Ouvrir le portail", "paquet": "com.exemple.app", "etapes": [{"type": "touche", "touche": "accueil"}]},
                    {"nom": "Alarme maison", "etapes": [{"type": "touche", "touche": "accueil"}]},
                    {"nom": "Robot", "etapes": [{"type": "shell", "commande": "rm -rf /"}]}, {"nom": "Vide"}, {"nom": "X", "paquet": "pas un paquet; reboot"}):
        with pytest.raises(android.ErreurAndroid):
            a.enregistrer(mauvais)
    with pytest.raises(android.ErreurAndroid):
        asyncio.run(a.lancer("com.absent.appli"))
    with pytest.raises(android.ErreurAndroid):
        a.changer_adresse("192.168.1.60:5555; reboot")
    a.changer_adresse("192.168.1.70")
    assert a.adresse == "192.168.1.70:5555"


def test_code_de_l_onglet(tmp_path, monkeypatch):
    a, _ = _appareil(tmp_path)
    assert a.autorise(None) and a.deverrouiller("") == ""  # sans code : ouvert
    with pytest.raises(android.ErreurAndroid):
        a.definir_code("12")
    a.definir_code("2468")
    assert a.protege and not a.autorise(None) and not a.autorise("au hasard")
    jeton = a.deverrouiller("2468")
    assert a.autorise(jeton)
    a.verrouiller(jeton)
    assert not a.autorise(jeton)
    with pytest.raises(android.ErreurAndroid):
        a.definir_code("1357", ancien="0000")  # il faut l'ancien code
    for _ in range(android.ESSAIS_MAX):
        with pytest.raises(android.ErreurAndroid, match="incorrect"):
            a.deverrouiller("0000")
    with pytest.raises(android.ErreurAndroid, match="Trop d'essais"):
        a.deverrouiller("2468")  # même le bon code attend la fin de la pause
    # le code survit au redémarrage (gardé haché, jamais en clair)
    b = android.Android(tmp_path / "android.json", "", adb=a.adb)
    assert b.protege and "2468" not in (tmp_path / "android.json").read_text() and b.deverrouiller("2468")


def test_api_verrouillee(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app import main
    from app.routeur import Routeur
    from app.settings import Settings

    monkeypatch.setenv("BETA_TOKEN", "secret")
    monkeypatch.setenv("BETA_CONFIG", str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ALERTES", "non")
    monkeypatch.setenv("BETA_DONNEES", str(tmp_path / "donnees"))
    a, journal = _appareil(tmp_path)
    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:  # depuis le Wi-Fi de la maison
        main.etat["routeur"] = Routeur(Settings(), None, None, None)
        main.etat["android"] = a
        main.etat.pop("appareils", None)
        # un appareil quelconque du Wi-Fi (téléphone) : écran fermé, même avec le code
        assert c.get("/v1/android").json() | {"raccourcis": []} == {"verrouille": True, "tablette": False, "protege": False, "raccourcis": []}
        assert c.post("/v1/android/geste", json={"type": "touche", "touche": "accueil"}).status_code == 403
        assert c.get("/v1/android/image").status_code == 403
        assert c.post("/v1/android/deverrouiller", json={"code": "2468"}).status_code == 403
        # approuver la tablette : le premier code se choisit à ce moment
        assert c.post("/v1/appareil", json={"nom": "Tablette", "code": "12"}).status_code == 403  # 4 chiffres au moins
        r = c.post("/v1/appareil", json={"nom": "Tablette salon", "code": "2468"}).json()
        tablette = {"X-Appareil": r["jeton"]}
        assert a.protege and c.get("/v1/appareil", headers=tablette).json()["approuve"] is True
        assert c.get("/v1/appareil").json()["approuve"] is False
        assert c.post("/v1/appareil", json={"nom": "Intrus", "code": "1111"}).status_code == 403  # mauvais code
        assert c.post("/v1/android/geste", json={"type": "touche", "touche": "accueil"}, headers=tablette).status_code == 423
        assert c.post("/v1/android/deverrouiller", json={"code": "1111"}, headers=tablette).status_code == 403
        jeton = c.post("/v1/android/deverrouiller", json={"code": "2468"}, headers=tablette).json()["jeton"]
        assert c.post("/v1/android/geste", json={"type": "touche", "touche": "accueil"}, headers={**tablette, "X-Android-Jeton": jeton}).json() == {"ok": True}
        assert "input keyevent 3" in journal.read_text()
        assert c.get("/v1/android/raccourcis").status_code == 200  # les boutons restent visibles sur la page Maison
        # le code ne s'enlève plus tant qu'une tablette est approuvée ; la retirer la rend ordinaire
        assert c.put("/v1/android/code", json={"code": "", "ancien": "2468"}, headers={**tablette, "X-Android-Jeton": jeton}).status_code == 400
        [ap] = c.get("/v1/appareils", headers={**tablette, "X-Android-Jeton": jeton}).json()
        assert ap["nom"] == "Tablette salon" and "empreinte" not in ap
        assert c.delete(f"/v1/appareils/{ap['id']}", headers={**tablette, "X-Android-Jeton": jeton}).json() == {"ok": True}
        assert c.get("/v1/appareil", headers=tablette).json()["approuve"] is False
    # hors de la maison (accès à distance), même avec le jeton de la tablette : refusé
    r2 = None
    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        main.etat["android"] = a
        main.etat.pop("appareils", None)
        jeton_tab = c.post("/v1/appareil", json={"nom": "Tablette", "code": "2468"}).json()["jeton"]
        r2 = c.get("/v1/appareil", headers={"X-Appareil": jeton_tab, "X-Forwarded-For": "8.8.8.8", "Authorization": "Bearer secret"}).json()
        assert c.post("/v1/appareil", json={"code": "2468"}, headers={"X-Forwarded-For": "8.8.8.8", "Authorization": "Bearer secret"}).status_code == 403
    assert r2["approuve"] is False and r2["local"] is False
    main.etat.pop("android")
    main.etat.pop("appareils", None)


def test_activer_l_alarme_verifie_l_ecran(tmp_path, monkeypatch):
    import base64
    a, journal = _appareil(tmp_path)
    vrai_sleep = asyncio.sleep
    monkeypatch.setattr(android.asyncio, "sleep", lambda s: vrai_sleep(0))
    monkeypatch.setattr(android, "ATTENTE_REPERE", 0)
    bouton_activer = bytes(range(256)) * 4
    repere = base64.b64encode(bouton_activer).decode()
    activer = {"nom": "Activer l'alarme", "paquet": "fr.verisure.mobile",
               "etapes": [{"type": "toucher", "x": .5, "y": .8, "repere": repere}, {"type": "attendre", "ms": 500}]}
    with pytest.raises(android.ErreurAndroid, match="code"):
        a.enregistrer(activer)  # il faut un code sur l'onglet
    a.definir_code("2468")
    for mauvais in ({**activer, "nom": "Désactiver l'alarme"}, {**activer, "nom": "Désarmer"}, {**activer, "nom": "Ouvrir la voiture"},
                    {**activer, "nom": "Démarrer la voiture", "paquet": "com.ford.fordpasseu"},
                    {**activer, "etapes": [{"type": "toucher", "x": .5, "y": .8}]},  # sans photo de l'écran
                    {**activer, "etapes": [{"type": "texte", "texte": "1234"}]},  # pas de code tapé
                    {**activer, "nom": "Activer le portail", "paquet": "com.exemple.portail"},
                    {**activer, "nom": "Fermer le garage", "paquet": "com.exemple.app", "categorie": "alarme"}):
        with pytest.raises(android.ErreurAndroid):
            a.enregistrer(mauvais)
    r = a.enregistrer(activer)
    assert r["activation"] and r["categorie"] == "alarme" and not r["ouvrir"]
    assert a.enregistrer({**activer, "nom": "Verrouiller la voiture", "paquet": "com.ford.fordpasseu"})["categorie"] == "voiture"

    async def ecran_identique(x, y):
        return bouton_activer
    monkeypatch.setattr(a, "repere", ecran_identique)
    asyncio.run(a.executer(r["id"]))
    assert "input tap 540 1871" in journal.read_text()
    assert a.journal[-1]["ok"]

    journal.write_text("")

    async def autre_ecran(x, y):
        return bytes(reversed(bouton_activer))
    monkeypatch.setattr(a, "repere", autre_ecran)
    with pytest.raises(android.ErreurAndroid, match="ne ressemble pas"):
        asyncio.run(a.executer(r["id"]))
    assert "input tap" not in journal.read_text()  # rien touché
    assert not a.journal[-1]["ok"]


def test_categories_devinees(tmp_path):
    a, _ = _appareil(tmp_path)
    assert a.enregistrer({"nom": "Robot", "paquet": "com.roborock.smart"})["categorie"] == "robot"
    assert a.enregistrer({"nom": "Panneaux", "paquet": "com.enphase.envoy"})["categorie"] == "energie"
    assert a.enregistrer({"nom": "X", "paquet": "com.exemple.app", "categorie": "clim"})["categorie"] == "climat"
    assert a.enregistrer({"nom": "Clim", "paquet": "com.daikin.onecta"})["categorie"] == "climat"
