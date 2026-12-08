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
    for mauvais in ({"nom": "Ouvrir le portail", "paquet": "com.exemple.app"}, {"nom": "Robot", "paquet": "com.nuki.app"},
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
