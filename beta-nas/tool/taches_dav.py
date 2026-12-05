"""Tâches ↔ Rappels de l'iPhone (et toute appli CalDAV : Thunderbird, Tasks.org/jtx avec DAVx⁵…).

Chaque liste de Tâches est une liste de rappels (collection CalDAV « VTODO ») du serveur Radicale de l'Agenda :
- liste perso : dans le dossier de son propriétaire ;
- liste partagée : dans le dossier commun `_famille/`, reliée dans le dossier de chaque compte.

La synchronisation va dans les deux sens. Un état garde l'empreinte de chaque fichier écrit : un fichier changé
depuis vient du téléphone (le téléphone l'emporte), un fichier disparu a été supprimé sur le téléphone, un fichier
inconnu est un rappel créé sur le téléphone. Une liste de rappels créée sur l'iPhone devient une liste perso.
Elle tourne après chaque changement (page ou téléphone) et toutes les 30 secondes."""

import hashlib
import os
import re
import shutil
import threading
import time
import uuid
from datetime import date, datetime

import store

ETAT = "taches/dav"
PREFIXE = "taches-"
COULEURS = {"bleu": "#3b82f6", "vert": "#10b981", "ambre": "#f59e0b", "rose": "#ec4899", "violet": "#8b5cf6", "bleu-vert": "#14b8a6"}
RRULES = {"daily": "FREQ=DAILY", "weekdays": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "weekly": "FREQ=WEEKLY",
          "biweekly": "FREQ=WEEKLY;INTERVAL=2", "monthly": "FREQ=MONTHLY", "yearly": "FREQ=YEARLY"}
_lock = threading.RLock()
_reveil = threading.Event()
auteurs = {}  # dossier → compte (principal) qui vient d'écrire dedans par CalDAV


def actif():
    import agenda
    import settings
    return agenda.radicale_ok() and settings.enabled("taches")


def planifier():
    """Demande une synchronisation au plus vite (après un changement dans la page ou sur le téléphone)."""
    _reveil.set()


def boucle():
    while True:
        _reveil.wait(30)
        _reveil.clear()
        time.sleep(0.5)  # regroupe les écritures rapprochées
        try:
            if actif():
                synchroniser()
        except Exception as e:  # noqa: BLE001
            print("tâches ↔ rappels", e, flush=True)


def start():
    threading.Thread(target=boucle, daemon=True).start()


def noter_ecriture(environ):
    """Appelé par la passerelle /dav : retient qui écrit dans quel dossier (pour « untel a fait… »)."""
    if environ.get("REQUEST_METHOD") in ("PUT", "DELETE", "MOVE", "MKCALENDAR", "MKCOL", "PROPPATCH"):
        parts = [p for p in environ.get("PATH_INFO", "").split("/") if p]
        if len(parts) >= 2:
            auteurs[parts[1]] = parts[0]
        planifier()


# --- Fichiers iCalendar ---------------------------------------------------------------------------------

def _empreinte(texte):
    return hashlib.sha256(texte.encode()).hexdigest()[:20]


def _ecrire(chemin, texte):
    tmp = os.path.join(os.path.dirname(chemin), f".tmp-{uuid.uuid4().hex[:8]}")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(texte)
    os.replace(tmp, chemin)


def _ics(it):
    """Une tâche → VTODO (texte, notes, échéance, fait, étoile = priorité haute, répétition, personne)."""
    import vobject
    from dateutil.tz import tzutc
    utc = tzutc()
    cal = vobject.iCalendar()
    cal.add("prodid").value = "-//Beta Tool//Taches//FR"
    td = cal.add("vtodo")
    td.add("uid").value = it.get("uid") or f"{it['id']}@beta-tool"
    td.add("dtstamp").value = datetime.now(utc)
    if it.get("created"):
        td.add("created").value = datetime.fromtimestamp(it["created"], utc)
    td.add("summary").value = it.get("text") or ""
    if it.get("notes"):
        td.add("description").value = it["notes"]
    if it.get("due"):
        td.add("due").value = date.fromisoformat(it["due"])
    if it.get("done"):
        td.add("status").value = "COMPLETED"
        td.add("percent-complete").value = "100"
        td.add("completed").value = datetime.fromtimestamp(it.get("done_at") or time.time(), utc)
    else:
        td.add("status").value = "NEEDS-ACTION"
    td.add("priority").value = "1" if it.get("star") else "0"
    if it.get("repeat") in RRULES:
        td.add("rrule").value = RRULES[it["repeat"]]
    if it.get("assignee"):
        td.add("x-beta-assignee").value = it["assignee"]
    return cal.serialize()


def _repetition(rule):
    r = dict(x.split("=", 1) for x in (rule or "").upper().split(";") if "=" in x)
    freq, inter = r.get("FREQ"), r.get("INTERVAL", "1")
    if freq == "DAILY":
        return "daily"
    if freq == "WEEKLY":
        if r.get("BYDAY") == "MO,TU,WE,TH,FR":
            return "weekdays"
        return "biweekly" if inter == "2" else "weekly"
    return {"MONTHLY": "monthly", "YEARLY": "yearly"}.get(freq, "")


def _lire(chemin):
    try:
        with open(chemin, encoding="utf-8") as f:
            texte = f.read()
    except OSError:
        return None, ""
    return _analyser(texte), texte


def _analyser(texte):
    """VTODO → champs d'une tâche (ou None si ce n'est pas une tâche)."""
    import vobject
    try:
        td = next(iter(getattr(vobject.readOne(texte), "vtodo_list", [])), None)
    except Exception:  # noqa: BLE001
        return None
    if td is None:
        return None

    def val(k):
        x = getattr(td, k, None)
        return x.value if x is not None else None
    due = val("due")
    if isinstance(due, datetime):
        due = (due.astimezone() if due.tzinfo else due).date()
    termine = val("completed")
    try:
        prio = int(val("priority") or 0)
    except ValueError:
        prio = 0
    return {"uid": str(val("uid") or ""), "text": str(val("summary") or "").strip()[:300] or "Sans titre",
            "notes": str(val("description") or "").strip()[:3000], "due": due.isoformat() if isinstance(due, date) else "",
            "done": str(val("status") or "").upper() == "COMPLETED" or termine is not None,
            "done_at": termine.timestamp() if isinstance(termine, datetime) else None,
            "star": 1 <= prio <= 4, "repeat": _repetition(str(val("rrule") or "")),
            "assignee": str(val("x_beta_assignee") or "")[:60]}


CHAMPS = ("text", "notes", "due", "done", "star", "repeat", "assignee")


def _cle(champs):
    return tuple(champs.get(k) for k in CHAMPS) if champs else None


# --- Dossiers des listes -----------------------------------------------------------------------------------

def nom_dossier(lst):
    return lst.get("dossier") or PREFIXE + lst["id"]


def chemin_reel(lst):
    import agenda
    base = os.path.join(agenda.COLL, agenda.SHARED) if lst.get("shared") else os.path.join(agenda.COLL, agenda.principal_of(lst["owner"]))
    return os.path.join(base, nom_dossier(lst))


def _props_liste(lst):
    return {"tag": "VCALENDAR", "D:displayname": lst["name"], "ICAL:calendar-color": COULEURS.get(lst.get("color"), "#3b82f6"),
            "C:calendar-description": "Liste partagée de Bêta Tool" if lst.get("shared") else "Liste de Bêta Tool",
            "C:supported-calendar-component-set": "VTODO"}


def _est_liste_rappels(props):
    comp = props.get("C:supported-calendar-component-set", "")
    return props.get("tag") == "VCALENDAR" and "VTODO" in comp and "VEVENT" not in comp


def _placer(lst, etat_liste):
    """Le dossier de la liste au bon endroit (déplacé si la liste devient partagée ou perso). Renvoie (chemin,
    supprimée sur le téléphone)."""
    import agenda
    reel = chemin_reel(lst)
    if os.path.isdir(reel) and not os.path.islink(reel):
        return reel, False
    autres = [os.path.join(agenda.COLL, agenda.principal_of(lst["owner"]), nom_dossier(lst)),
              os.path.join(agenda.COLL, agenda.SHARED, nom_dossier(lst))]
    for a in autres:
        if a != reel and os.path.isdir(a) and not os.path.islink(a):
            if os.path.islink(reel):
                os.unlink(reel)
            os.makedirs(os.path.dirname(reel), exist_ok=True)
            shutil.move(a, reel)
            return reel, False
    if etat_liste and not lst.get("shared"):  # synchronisée puis disparue : supprimée sur le téléphone
        return reel, True
    os.makedirs(reel, exist_ok=True)
    agenda._write_props(reel, _props_liste(lst))
    return reel, False


def _comptes():
    import auth
    return [u["name"] for u in auth.users()] if auth.mode() == "accounts" else ["local"]


def _relier(d):
    """Dans le dossier de chaque compte : un lien vers chaque liste partagée, rien vers les listes qu'il ne voit plus."""
    import agenda
    partagees = {nom_dossier(l) for l in d["lists"] if l.get("shared")}
    for user in _comptes():
        home = os.path.join(agenda.COLL, agenda.ensure_user(user))
        for nom in partagees:
            lien = os.path.join(home, nom)
            if not os.path.lexists(lien):
                os.symlink(os.path.relpath(os.path.join(agenda.COLL, agenda.SHARED, nom), home), lien)
        for nom in os.listdir(home):
            p = os.path.join(home, nom)
            if os.path.islink(p) and nom not in partagees and os.path.realpath(p).startswith(os.path.realpath(os.path.join(agenda.COLL, agenda.SHARED)) + os.sep) \
                    and _est_liste_rappels(agenda._props(p) or {"tag": "VCALENDAR", "C:supported-calendar-component-set": "VTODO"}):
                os.unlink(p)


def _nouvelles_listes(d, etat):
    """Listes de rappels créées sur le téléphone (dossier inconnu dans le dossier d'un compte) → listes perso."""
    import agenda
    connus = {nom_dossier(l) for l in d["lists"]} | set(etat.get("listes", {}))
    for user in _comptes():
        home = os.path.join(agenda.COLL, agenda.principal_of(user))
        if not os.path.isdir(home):
            continue
        for nom in os.listdir(home):
            p = os.path.join(home, nom)
            if nom.startswith(".") or nom in connus or os.path.islink(p) or not os.path.isdir(p) or not _est_liste_rappels(agenda._props(p)):
                continue
            props = agenda._props(p)
            d["lists"].append({"id": uuid.uuid4().hex[:8], "name": str(props.get("D:displayname") or "Rappels")[:60], "color": "bleu",
                               "icon": "check", "owner": user, "shared": False, "items": [], "dossier": nom})


# --- Synchronisation ---------------------------------------------------------------------------------------

def _auteur(lst):
    import agenda
    p = auteurs.get(nom_dossier(lst))
    acc = agenda.sync_accounts().get(p or "", {})
    return acc.get("user") or lst["owner"]


def _sync_liste(lst, etat_liste, notifs):
    """Une liste ↔ son dossier. Renvoie le nouvel état de la liste, ou None si elle a été supprimée sur le téléphone."""
    import agenda
    import taches
    dossier, supprimee = _placer(lst, etat_liste)
    if supprimee:
        return None
    props = agenda._props(dossier)
    nom_tel = str(props.get("D:displayname") or "")
    if nom_tel and nom_tel != etat_liste.get("nom") and nom_tel != lst["name"]:  # renommée sur le téléphone
        lst["name"] = nom_tel[:60]
    voulu = _props_liste(lst)
    if any(props.get(k) != v for k, v in voulu.items() if k != "ICAL:calendar-color" or not props.get(k)):
        agenda._write_props(dossier, {**props, **voulu, "ICAL:calendar-color": props.get("ICAL:calendar-color") or voulu["ICAL:calendar-color"]})
    vus = etat_liste.get("items", {})
    fichiers = {}
    for nom in os.listdir(dossier):
        if nom.endswith(".ics") and not nom.startswith("."):
            champs, texte = _lire(os.path.join(dossier, nom))
            if champs and champs["uid"]:
                fichiers[champs["uid"]] = (nom, champs, _empreinte(texte))
    qui = None
    nouveaux, gardes = {}, []
    for it in list(lst["items"]):
        uid = it.get("uid") or f"{it['id']}@beta-tool"
        f = fichiers.pop(uid, None)
        if f is None:
            if uid not in vus:  # nouvelle dans la page : écrite plus bas
                gardes.append(it)
            continue  # sinon : supprimée sur le téléphone
        nom, champs, emp = f
        it["fichier"] = nom
        if emp != vus.get(uid):  # changée sur le téléphone : le téléphone l'emporte
            qui = qui or _auteur(lst)
            avant_fait = it.get("done")
            for k in ("text", "notes", "due", "star", "repeat"):
                it[k] = champs[k]
            if champs["assignee"]:  # une appli qui ne garde pas ce champ ne retire pas la personne
                it["assignee"] = champs["assignee"]
            if champs["done"] and not avant_fait:
                it["done"] = False
                suite = taches.cocher(lst, it, qui, notifs)
                if suite:
                    gardes.append(suite)
            elif not champs["done"] and avant_fait:
                it.update(done=False, done_at=None, done_by=None)
        texte = _ics(it)
        if _cle(champs) != _cle(_analyser(texte)):
            _ecrire(os.path.join(dossier, nom), texte)
            emp = _empreinte(texte)
        nouveaux[uid] = emp
        gardes.append(it)
    for uid, (nom, champs, emp) in fichiers.items():
        if uid in vus:  # supprimée dans la page
            try:
                os.remove(os.path.join(dossier, nom))
            except OSError:
                pass
            continue
        qui = qui or _auteur(lst)  # créée sur le téléphone
        fait = champs["done"]
        gardes.insert(0, {**champs, "id": uuid.uuid4().hex[:8], "fichier": nom, "created": time.time(), "by": qui,
                          "done_at": (champs["done_at"] or time.time()) if fait else None, "done_by": qui if fait else None})
        nouveaux[uid] = emp
    for it in gardes:  # nouvelles dans la page (et tâches suivantes des répétitions) : vers le téléphone
        uid = it.get("uid") or f"{it['id']}@beta-tool"
        if uid not in nouveaux:
            nom = it.get("fichier") or re.sub(r"[^\w.@-]", "_", uid) + ".ics"
            texte = _ics(it)
            _ecrire(os.path.join(dossier, nom), texte)
            it["fichier"] = nom
            nouveaux[uid] = _empreinte(texte)
    lst["items"] = gardes
    return {"nom": lst["name"], "items": nouveaux}


def synchroniser():
    """Toutes les listes ↔ leurs dossiers CalDAV."""
    import activity
    notifs = []
    with _lock:
        etat = store.load(ETAT, {"listes": {}})

        def go(d):
            _nouvelles_listes(d, etat)
            nouvel = {}
            for lst in list(d["lists"]):
                e = _sync_liste(lst, etat["listes"].get(lst["id"], {}), notifs)
                if e is None:
                    d["lists"].remove(lst)
                else:
                    nouvel[lst["id"]] = e
            for lid in set(etat["listes"]) - set(nouvel):  # listes supprimées dans la page
                _effacer_dossiers(lid, etat["listes"][lid].get("dossier"))
            for lst in d["lists"]:
                nouvel[lst["id"]]["dossier"] = nom_dossier(lst)
            _relier(d)
            etat["listes"] = nouvel
        store.update("taches", {"lists": []}, go)
        store.save(ETAT, etat)
    for who, texte, lien in notifs:
        activity.log(who, "taches", texte, lien)


def _effacer_dossiers(lid, nom):
    import agenda
    nom = nom or PREFIXE + lid
    for base in [os.path.join(agenda.COLL, agenda.SHARED)] + [os.path.join(agenda.COLL, agenda.principal_of(u)) for u in _comptes()]:
        p = os.path.join(base, nom)
        if os.path.islink(p):
            os.unlink(p)
        elif os.path.isdir(p) and _est_liste_rappels(agenda._props(p)):
            shutil.rmtree(p, ignore_errors=True)
