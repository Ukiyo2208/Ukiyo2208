"""Médicaments, garantie d'un appareil, connexions refusées et menu de la semaine."""

import os
import random
import sys
import tempfile
from datetime import date, datetime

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


def test_medicaments_rappel_fait_et_stock(monkeypatch):
    import relances
    import sante
    envois = _journal(monkeypatch)
    m = sante._clean_med({"name": "Doliprane", "dose": "1 g", "times": "8h00, 20:00", "days": [0, 1, 2, 3, 4, 5, 6], "stock": "3", "threshold": "2"}, {"id": "m1"})
    assert m["times"] == ["08:00", "20:00"] and m["stock"] == 3
    d = {"members": [{"id": "x", "name": "Léa"}], "meds": [m | {"member": "x"}]}
    lundi = datetime(2026, 12, 14, 8, 5)
    dues = sante.prises_dues(d, lundi)
    assert [(x["name"], h) for x, h in dues] == [("Doliprane", "08:00")]
    assert sante.prises_dues(d, lundi.replace(minute=7)) == []  # une seule fois
    assert sante.prises_dues(d, lundi.replace(hour=20, minute=30)) == []  # trop tard (> 15 min) : on ne rattrape pas
    assert sante.texte_prise(d, d["meds"][0]) == "Doliprane (1 g) pour Léa"
    store.save(sante.key("papa"), d)
    relances.envoyer("papa", "sante", "08:00 : Doliprane", "#/sante/medicaments", "💊 Médicament", medoc=("papa", "m1"))
    rid = envois[-1]["boutons"][0]["id"].split(":")[2]
    relances.agir(rid, "fait", "papa")
    med = sante.load("papa")["meds"][0]
    assert med["stock"] == 2 and med["alerted"]
    assert "pharmacie" in envois[-1]["text"]
    n = len(envois)
    sante.prise("papa", "m1")  # déjà prévenu : pas de second message
    assert len(envois) == n and sante.load("papa")["meds"][0]["stock"] == 1
    m2 = sante._clean_med({"stock": "30"}, sante.load("papa")["meds"][0])  # boîte rachetée
    assert m2["alerted"] is False


def test_garantie(monkeypatch):
    import commande
    import settings
    monkeypatch.setattr(settings, "enabled", lambda t: t != "paperasse")
    store.save("inventaire", {"items": [
        {"id": "a1", "name": "Lave-linge", "brand": "Bosch", "bought": "2025-03-12", "warranty": "2027-03-12", "shop": "Darty", "serial": "WAX123"},
        {"id": "a2", "name": "Télévision", "brand": "LG", "bought": "2021-01-05", "warranty": "2023-01-05"},
        {"id": "a3", "name": "Grille-pain", "bought": "2026-02-01"}]})
    r = commande.run("papa", "Le lave-linge est en panne")
    assert r["action"] == "warranty" and "12/03/2027" in r["speech"] and "Darty" in r["speech"] and "WAX123" in r["speech"]
    r = commande.run("papa", "Est-ce que la télévision est encore sous garantie ?")
    assert "n'est plus garanti depuis le 05/01/2023" in r["speech"]
    r = commande.warranty("papa", "grille-pain", today=date(2026, 12, 12))
    assert "garantie légale de 2 ans court jusqu'au 01/02/2028" in r["speech"]
    assert "ne trouve pas" in commande.run("papa", "le frigo ne marche plus")["speech"]
    assert commande.run("papa", "garantie du lave-linge")["action"] == "warranty"


def test_connexions_refusees():
    import garde
    garde.vider()
    t = 1000.0
    assert garde.ip_client("172.18.0.5", "1.2.3.4, 9.9.9.9") == "9.9.9.9"  # proxy local : on croit son en-tête
    assert garde.ip_client("8.8.8.8", "1.1.1.1") == "8.8.8.8"  # en direct depuis Internet : en-tête ignoré
    for i in range(4):
        assert garde.echec("9.9.9.9", t + i) is False
    assert garde.echec("9.9.9.9", t + 5) is True
    assert garde.attente("9.9.9.9", t + 6) > 800 and garde.attente("9.9.9.9", t + 1000) == 0
    for i in range(5):
        alerte = garde.echec("192.168.1.20", t + i)
    assert alerte and garde.attente("192.168.1.20", t + 6) == 0  # à la maison : alerte mais pas de blocage
    for i in range(4):
        garde.echec("5.5.5.5", t + i * 200)  # étalé sur plus de 10 min : pas d'alerte
    assert garde.attente("5.5.5.5", t + 900) == 0


def test_login_bloque(monkeypatch):
    import auth
    import garde
    from app import app
    garde.vider()
    envois = _journal(monkeypatch)
    monkeypatch.setattr(auth, "login", lambda n, p: False)
    monkeypatch.setattr(auth, "users", lambda: [{"name": "papa", "role": "admin"}, {"name": "leo", "role": "member"}])
    c = app.test_client()
    for _ in range(5):
        r = c.post("/login", data={"username": "papa", "password": "x"}, environ_base={"REMOTE_ADDR": "81.2.69.160"})
    assert r.headers["Location"].endswith("erreur=1")
    assert [e["user"] for e in envois] == ["papa"] and "81.2.69.160" in envois[0]["text"]
    r = c.post("/login", data={"username": "papa", "password": "bon"}, environ_base={"REMOTE_ADDR": "81.2.69.160"})
    assert r.headers["Location"].endswith("erreur=bloque")


def test_menu_de_la_semaine():
    import recipes
    toutes = [{"id": f"p{i}", "title": f"Plat {i}", "category": "Plat", "ingredients": ["200 g de farine", "3 œufs", f"1 ingrédient {i}"]} for i in range(8)]
    toutes.append({"id": "d", "title": "Tarte", "category": "Dessert", "ingredients": []})
    etat = dict(recipes.MENU_VIDE)
    assert etat["actif"] is False  # désactivé tant qu'on ne l'allume pas
    recipes.nouvelle_semaine(etat, toutes, date(2026, 12, 13), random.Random(1))  # un dimanche → semaine du lundi 14
    sem = etat["semaine"]
    assert sem["debut"] == "2026-12-14" and len(sem["plats"]) == 5 and len({p["id"] for p in sem["plats"]}) == 5
    assert "d" not in [p["id"] for p in sem["plats"]]
    avant = {p["id"] for p in sem["plats"]}
    recipes.nouvelle_semaine(etat, toutes, date(2026, 12, 20), random.Random(2))
    assert len(avant & {p["id"] for p in etat["semaine"]["plats"]}) == 2  # 8 plats : 3 nouveaux seulement, puis on complète
    manquants = recipes.ingredients_manquants(toutes[:2], [{"text": "Farine", "checked": False}, {"text": "œufs", "checked": True}])
    assert [m["text"] for m in manquants] == ["3 œufs", "1 ingrédient 0", "1 ingrédient 1"]


def test_jeton_appli_web_cors(monkeypatch):
    import api
    import garde
    from app import app
    garde.vider()
    _journal(monkeypatch)
    store.save("api/jetons", {"tokens": []})
    c = app.test_client()
    # création directe (la route demande une session du navigateur)
    with app.test_request_context(json={"name": "Bêta Nova", "scopes": ["assistant:use"], "origins": ["https://Nova.exemple.fr/"]}):
        import flask
        flask.g.user = {"name": "papa", "role": "admin"}
        jeton = api.new_token().get_json()["token"]
    assert api.cors_origins() == {"https://nova.exemple.fr"}
    pre = c.options("/api/v1/widget", headers={"Origin": "https://nova.exemple.fr", "Access-Control-Request-Method": "GET"})
    assert pre.status_code == 204 and pre.headers["Access-Control-Allow-Origin"] == "https://nova.exemple.fr"
    r = c.get("/api/v1/me", headers={"Authorization": f"Bearer {jeton}", "Origin": "https://nova.exemple.fr"})
    assert r.status_code == 200 and r.headers["Access-Control-Allow-Origin"] == "https://nova.exemple.fr"
    assert "Access-Control-Allow-Origin" not in c.get("/api/v1/me", headers={"Authorization": f"Bearer {jeton}", "Origin": "https://pirate.exemple"}).headers
    tid = next(t["id"] for t in api.tokens() if t["name"] == "Bêta Nova")
    r = api.resume(tid)
    assert r["calls_24h"] == 2 and r["last"]["p"] == "/api/v1/me" and r["last"]["s"] == 200
    for _ in range(5):
        assert c.get("/api/v1/me", headers={"Authorization": "Bearer bt_faux"}, environ_base={"REMOTE_ADDR": "81.2.69.160"}).status_code == 401
    assert c.get("/api/v1/me", headers={"Authorization": f"Bearer {jeton}"}, environ_base={"REMOTE_ADDR": "81.2.69.160"}).status_code == 429
    garde.vider()
