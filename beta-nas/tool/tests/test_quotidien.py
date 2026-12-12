"""Rappels « Fait / Dans 1 h », tâches chacun son tour, poubelles du soir, récap des abonnements,
rapport du NAS, test de restauration et questions sur les papiers."""

import json
import os
import random
import sys
import tempfile
import time
from datetime import date

BASE = tempfile.mkdtemp()
os.environ.setdefault("DATA_DIR", os.path.join(BASE, "data"))
os.environ.setdefault("DOCS_DIR", os.path.join(BASE, "documents"))
os.environ.setdefault("WORK_DIR", os.path.join(BASE, "work"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import activity  # noqa: E402
import store  # noqa: E402


def _journal(monkeypatch):
    envois = []
    monkeypatch.setattr(activity, "log", lambda user, tool, text, link=None, kind="ok", **kw: envois.append(
        {"user": user, "tool": tool, "text": text, "link": link, "kind": kind, **kw}))
    return envois


def test_rappel_fait_et_dans_une_heure(monkeypatch):
    import relances
    envois = _journal(monkeypatch)
    relances.envoyer("papa", "agenda", "Appeler le garage · aujourd'hui à 9h", "#/agenda", "Rappel · Personnel")
    b = envois[-1]["boutons"]
    assert [x["titre"] for x in b] == ["✅ Fait", "⏰ Dans 1 h"]
    rid = b[1]["id"].split(":")[2]
    t0 = time.time()
    assert relances.agir(rid, "1h", "papa", maintenant=t0).startswith("⏰ Je te le rappelle à")
    assert relances.dus(t0 + 1800) == []
    dus = relances.dus(t0 + 3601)
    assert [r for r, _ in dus] == [rid] and relances.dus(t0 + 3700) == []  # une seule fois
    assert relances.agir(rid, "fait", "papa").startswith("✅ C'est noté")
    assert relances.agir(rid, "fait", "papa").startswith("✅ Déjà fait")
    try:
        relances.agir("inconnu", "fait")
        raise AssertionError
    except KeyError:
        pass


def test_tache_chacun_son_tour_cochee_depuis_discord(monkeypatch):
    import relances
    import taches
    envois = _journal(monkeypatch)
    monkeypatch.setattr(taches, "_dav", lambda: None)
    it = taches._clean({"text": "Vider le lave-vaisselle", "due": date.today().isoformat(), "repeat": "daily",
                        "rotation": ["Léo", "Emma", "Léo"]}, "papa")
    assert it["rotation"] == ["Léo", "Emma"] and it["assignee"] == "Léo"
    store.save("taches", {"lists": [{"id": "l1", "name": "Maison", "owner": "papa", "shared": True, "items": [it]}]})
    relances.envoyer("Léo", "taches", "À faire aujourd'hui : Vider le lave-vaisselle", "#/taches/l1", "Tâches", tache=("l1", it["id"]))
    rid = envois[-1]["boutons"][0]["id"].split(":")[2]
    relances.agir(rid, "fait", "Léo")
    items = store.load("taches", {"lists": []})["lists"][0]["items"]
    suivante, faite = items[0], items[1]
    assert faite["done"] and not suivante["done"] and suivante["assignee"] == "Emma"
    assert any(e["user"] == "Emma" and e["text"].startswith("À ton tour : Vider le lave-vaisselle") for e in envois)


def test_poubelles_la_veille_au_soir(monkeypatch):
    import journee
    monkeypatch.setattr(journee, "agenda_part", lambda user, today: ([], ["♻️ Poubelle jaune (recyclage)", "Encombrants"], []))
    assert journee.poubelles_du_soir("papa", date.today()) == "Ce soir : sortir poubelle jaune, Encombrants"
    monkeypatch.setattr(journee, "agenda_part", lambda user, today: ([], [], []))
    assert journee.poubelles_du_soir("papa", date.today()) is None


def test_recap_des_abonnements():
    import budget

    def tx(jour, label, montant, cat):
        return {"date": jour, "label": label, "amount": montant, "category": cat}
    d = {"tx": [tx(f"2026-{m:02d}-05", "PRLV NETFLIX.COM", -13.49 if m < 11 else -15.99, "Abonnements") for m in range(6, 13)]
         + [tx(f"2026-{m:02d}-10", "PRLV SPOTIFY", -10.99, "Abonnements") for m in range(11, 13)]
         + [tx(f"2026-{m:02d}-12", "PRLV FREE MOBILE", -19.99, "Internet & téléphone") for m in range(1, 13)]}
    texte = budget.recap_abonnements(d, date(2026, 12, 15))
    assert texte.startswith("Tu paies 3 abonnements")
    assert "Nouveau : Spotify" in texte and "En hausse : Netflix" in texte
    assert budget.recap_abonnements({"tx": []}) is None


def test_rapport_de_la_semaine_du_nas():
    import nas
    d = {"days": {"1": [["2026-12-01", 100, 1000], ["2026-12-05", 200, 1000], ["2026-12-10", 300, 1000]]}, "semaine": {"temp_max": 61.4}}
    dks = [{"id": "1", "roots": ["Documents"], "pct": 30.0, "free": 700 * 1024 ** 3}]
    sm = {"disks": [{"dev": "/dev/sda", "model": "WD Red", "passed": True}, {"dev": "/dev/sdb", "model": "Seagate", "passed": True, "reallocated": 8}]}
    jobs = [{"name": "Photos", "enabled": True, "last": {"status": "error", "at": time.time()}}]
    texte = nas.rapport_hebdo(d, dks, sm, jobs, {"at": time.time(), "ok": True, "message": "a.jpg restauré et identique à l'original"})
    assert "Documents : 30 % utilisé" in texte and "plein dans" in texte
    assert "1/2 disque(s) en bonne santé — à surveiller : Seagate" in texte
    assert "61 °C" in texte and "« Photos » a échoué" in texte and "Test de restauration" in texte


def test_restauration_d_un_fichier_au_hasard(monkeypatch, tmp_path):
    import backup
    import roots
    source = tmp_path / "source"
    (source / "vacances").mkdir(parents=True)
    (source / "vacances" / "photo.jpg").write_bytes(b"\xff\xd8 une photo")
    monkeypatch.setattr(backup, "BACKUP_DIR", str(tmp_path / "backup"))
    monkeypatch.setattr(roots, "get", lambda rid: {"path": str(source)})
    job = {"id": "j1", "name": "Photos", "sources": ["photos"], "mode": "incremental"}
    copie = tmp_path / "backup" / "Photos" / time.strftime("%Y-%m-%d_%H%M", time.localtime(time.time() + 120)) / "photos" / "vacances"
    copie.mkdir(parents=True)
    (copie / "photo.jpg").write_bytes(b"\xff\xd8 une photo")
    r = backup.tester_restauration(job, random.Random(1))
    assert r["ok"] and "identique à l'original" in r["message"]
    (copie / "photo.jpg").write_bytes(b"\xff\xd8 abimee!!")  # même date, contenu différent
    r = backup.tester_restauration(job, random.Random(1))
    assert not r["ok"] and "ne correspond pas" in r["message"]
    assert not backup.tester_restauration({**job, "name": "Vide"})["ok"]


def test_questions_sur_les_papiers(monkeypatch):
    import commande
    import paperasse
    docs = [
        {"id": "a", "status": "filed", "type": "Facture d'énergie", "issuer": "EDF", "category": "Maison", "date": "2025-03-02", "amount": 120.5},
        {"id": "b", "status": "filed", "type": "Facture d'énergie", "issuer": "EDF", "category": "Maison", "date": "2025-09-02", "amount": 80},
        {"id": "c", "status": "filed", "type": "Facture d'énergie", "issuer": "EDF", "category": "Maison", "date": "2026-01-02", "amount": 99},
        {"id": "d", "status": "filed", "type": "Attestation d'assurance", "issuer": "MAIF", "category": "Voiture", "expire": "2027-01-10"},
        {"id": "e", "status": "filed", "type": "Passeport", "category": "Identité", "expire": "2024-05-01"},
    ]
    monkeypatch.setattr(paperasse, "visibles", lambda user: docs)
    t = commande.plain("Combien j'ai payé d'électricité l'an dernier ?")
    r = commande.papers_total("papa", t, date(2026, 12, 12))
    assert r["total"] == 200.5 and r["count"] == 2 and "En 2025" in r["speech"] and "EDF" in r["speech"]
    assert commande.papers_total("papa", commande.plain("combien j'ai dépensé ce mois-ci"), date(2026, 12, 12)) is None
    r = commande.papers_expire("papa", commande.plain("Quand expire l'assurance de la voiture ?"), date(2026, 12, 12))
    assert "expire le 10/01/2027, dans 29 jours" in r["speech"] and "MAIF" in r["speech"]
    r = commande.papers_expire("papa", commande.plain("Quand expire mon passeport ?"), date(2026, 12, 12))
    assert "a expiré le 01/05/2024" in r["speech"]


def test_boutons_vers_discord_et_home_assistant(monkeypatch):
    import notifications
    b = [{"id": "rappel:fait:abc", "titre": "✅ Fait"}]
    monkeypatch.setenv("HA_URL", "http://ha:8123")
    corps = json.loads(notifications.requete("ha:mobile_app_iphone", "Rappel", "Garage", "", b).data)
    assert corps["data"]["actions"] == [{"action": "rappel:fait:abc", "title": "✅ Fait"}]
    corps = json.loads(notifications.requete("discord-bot", "Rappel", "Garage", "", b).data)
    assert corps["boutons"] == b
