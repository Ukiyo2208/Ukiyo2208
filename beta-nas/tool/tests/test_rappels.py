"""Tâches ↔ Rappels de l'iPhone : synchronisation dans les deux sens par CalDAV (Radicale)."""

import base64
import os
import shutil
import sys
import tempfile

BASE = tempfile.mkdtemp()
os.environ.setdefault("DATA_DIR", os.path.join(BASE, "data"))
os.environ.setdefault("DOCS_DIR", os.path.join(BASE, "documents"))
os.environ.setdefault("WORK_DIR", os.path.join(BASE, "work"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
from werkzeug.test import Client  # noqa: E402

import agenda  # noqa: E402
import store  # noqa: E402
import taches_dav  # noqa: E402

VTODO = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Apple Inc.//iOS 18//EN
BEGIN:VTODO
UID:{uid}
SUMMARY:{texte}
DUE;VALUE=DATE:20261210
PRIORITY:1
STATUS:{statut}
END:VTODO
END:VCALENDAR
"""


@pytest.fixture
def maison():
    avant_u, avant_t = store.load("users", {"users": []}), store.load("taches", {"lists": []})
    store.save("users", {"users": [{"name": "papa", "role": "admin"}, {"name": "maman", "role": "member"}]})
    store.save("taches", {"lists": [
        {"id": "maison1", "name": "Maison", "color": "vert", "icon": "home", "owner": "papa", "shared": True, "items": []},
        {"id": "perso01", "name": "Perso", "color": "bleu", "icon": "user", "owner": "maman", "shared": False,
         "items": [{"id": "t1", "text": "Prendre RDV dentiste", "done": False, "due": "2026-12-12", "notes": "", "assignee": "", "repeat": "", "created": 1, "by": "maman"}]},
    ]})
    store.save(taches_dav.ETAT, {"listes": {}})
    shutil.rmtree(agenda.COLL, ignore_errors=True)
    app = agenda.radicale_app()
    mdp = agenda.new_sync_password("maman")
    yield Client(app), {"Authorization": "Basic " + base64.b64encode(f"maman:{mdp}".encode()).decode()}
    store.save("users", avant_u)
    store.save("taches", avant_t)


def _listes():
    return {l["id"]: l for l in store.load("taches", {"lists": []})["lists"]}


def test_taches_vers_rappels_et_retour(maison):
    tel, auth = maison
    taches_dav.synchroniser()
    # le téléphone voit ses listes de rappels (perso + partagée), pas ses agendas d'événements
    r = tel.open("/maman/", method="PROPFIND", headers=auth | {"Depth": "1"})
    xml = r.get_data(as_text=True)
    assert r.status_code == 207 and "taches-perso01" in xml and "taches-maison1" in xml
    r = tel.get("/maman/taches-perso01/t1@beta-tool.ics", headers=auth)
    assert r.status_code == 200 and "SUMMARY:Prendre RDV dentiste" in r.get_data(as_text=True)
    assert "DUE;VALUE=DATE:20261212" in r.get_data(as_text=True)
    assert all(c["id"] not in ("taches-perso01", "taches-maison1") for c in agenda.calendars("maman"))

    # un rappel créé sur l'iPhone dans la liste partagée → tâche, avec l'étoile (priorité haute)
    r = tel.put("/maman/taches-maison1/ABC-1.ics", data=VTODO.format(uid="ABC-1", texte="Acheter des piles", statut="NEEDS-ACTION"),
                headers=auth | {"Content-Type": "text/calendar"})
    assert r.status_code in (201, 204), r.get_data(as_text=True)
    taches_dav.noter_ecriture({"REQUEST_METHOD": "PUT", "PATH_INFO": "/maman/taches-maison1/ABC-1.ics"})
    taches_dav.synchroniser()
    it = next(i for i in _listes()["maison1"]["items"] if i["text"] == "Acheter des piles")
    assert it["due"] == "2026-12-10" and it["star"] and not it["done"] and it["by"] == "maman"

    # cochée sur l'iPhone → faite dans la page
    tel.put("/maman/taches-maison1/ABC-1.ics", data=VTODO.format(uid="ABC-1", texte="Acheter des piles", statut="COMPLETED"),
            headers=auth | {"Content-Type": "text/calendar"})
    taches_dav.synchroniser()
    assert next(i for i in _listes()["maison1"]["items"] if i.get("uid") == "ABC-1")["done"]

    # modifiée dans la page → le fichier suit ; supprimée sur l'iPhone → supprimée dans la page
    store.update("taches", {"lists": []}, lambda d: d["lists"][1]["items"][0].update(text="RDV dentiste lundi"))
    taches_dav.synchroniser()
    assert "SUMMARY:RDV dentiste lundi" in tel.get("/maman/taches-perso01/t1@beta-tool.ics", headers=auth).get_data(as_text=True)
    assert tel.delete("/maman/taches-perso01/t1@beta-tool.ics", headers=auth).status_code in (200, 204)
    taches_dav.synchroniser()
    assert _listes()["perso01"]["items"] == []

    # supprimée dans la page → disparaît du téléphone
    store.update("taches", {"lists": []}, lambda d: d["lists"][0].__setitem__("items", []))
    taches_dav.synchroniser()
    assert tel.get("/maman/taches-maison1/ABC-1.ics", headers=auth).status_code == 404


def test_tache_repetee_cochee_sur_le_telephone(maison):
    tel, auth = maison
    store.update("taches", {"lists": []}, lambda d: d["lists"][1]["items"].append(
        {"id": "chien", "text": "Sortir le chien", "done": False, "due": "2026-12-01", "repeat": "daily", "notes": "", "assignee": "", "created": 1, "by": "maman"}))
    taches_dav.synchroniser()
    ics = tel.get("/maman/taches-perso01/chien@beta-tool.ics", headers=auth).get_data(as_text=True)
    assert "RRULE:FREQ=DAILY" in ics
    tel.put("/maman/taches-perso01/chien@beta-tool.ics", data=ics.replace("STATUS:NEEDS-ACTION", "STATUS:COMPLETED"),
            headers=auth | {"Content-Type": "text/calendar"})
    taches_dav.synchroniser()
    chiens = [i for i in _listes()["perso01"]["items"] if i["text"] == "Sortir le chien"]
    assert len(chiens) == 2 and sum(not i["done"] for i in chiens) == 1
    suivante = next(i for i in chiens if not i["done"])
    assert suivante["repeat"] == "daily" and suivante.get("uid") is None
    taches_dav.synchroniser()  # la suivante arrive sur le téléphone, une seule fois
    xml = tel.open("/maman/taches-perso01/", method="PROPFIND", headers=auth | {"Depth": "1"}).get_data(as_text=True)
    assert suivante["id"] in xml, (suivante, [i["id"] for i in _listes()["perso01"]["items"]], os.listdir(os.path.join(agenda.COLL, "maman", "taches-perso01")))


def test_liste_creee_renommee_sur_le_telephone(maison):
    tel, auth = maison
    taches_dav.synchroniser()
    corps = ('<?xml version="1.0"?><C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:set><D:prop>'
             '<D:displayname>Courses</D:displayname><C:supported-calendar-component-set><C:comp name="VTODO"/>'
             '</C:supported-calendar-component-set></D:prop></D:set></C:mkcalendar>')
    assert tel.open("/maman/9F2C-LISTE/", method="MKCALENDAR", data=corps, headers=auth).status_code == 201
    taches_dav.synchroniser()
    courses = next(l for l in _listes().values() if l["name"] == "Courses")
    assert courses["owner"] == "maman" and not courses["shared"] and courses["dossier"] == "9F2C-LISTE"
    renomme = ('<?xml version="1.0"?><D:propertyupdate xmlns:D="DAV:"><D:set><D:prop><D:displayname>Courses Lidl</D:displayname>'
               '</D:prop></D:set></D:propertyupdate>')
    tel.open("/maman/9F2C-LISTE/", method="PROPPATCH", data=renomme, headers=auth)
    taches_dav.synchroniser()
    assert _listes()[courses["id"]]["name"] == "Courses Lidl"
    # liste perso supprimée sur le téléphone → supprimée dans la page
    assert tel.delete("/maman/9F2C-LISTE/", headers=auth).status_code in (200, 204)
    taches_dav.synchroniser()
    assert courses["id"] not in _listes()


def test_liste_devient_partagee(maison):
    taches_dav.synchroniser()
    store.update("taches", {"lists": []}, lambda d: d["lists"][1].__setitem__("shared", True))
    taches_dav.synchroniser()
    papa = os.path.join(agenda.COLL, agenda.principal_of("papa"), "taches-perso01")
    assert os.path.islink(papa) and os.path.isfile(os.path.join(papa, "t1@beta-tool.ics"))
    store.update("taches", {"lists": []}, lambda d: d["lists"][1].__setitem__("shared", False))
    taches_dav.synchroniser()
    assert not os.path.lexists(papa) and os.path.isdir(os.path.join(agenda.COLL, "maman", "taches-perso01"))
    assert len(_listes()["perso01"]["items"]) == 1
