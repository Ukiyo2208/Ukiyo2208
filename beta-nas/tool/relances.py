"""Boutons « ✅ Fait » et « ⏰ Dans 1 h » sous les rappels (agenda, tâches du jour).

Le rappel part sur Discord et l'appli Home Assistant avec deux boutons. Le bouton touché arrive à Bêta
(/v1/bouton), qui le renvoie ici (POST /api/v1/rappels/<id>, jeton « assistant:use ») :
- Fait : le rappel est noté comme fait (et la tâche est cochée s'il s'agit d'une tâche) ;
- Dans 1 h : le même rappel repart une heure plus tard, avec les mêmes boutons.

Rien d'autre n'est possible avec ces boutons."""

import threading
import time
import uuid
from datetime import datetime

import activity
import store

KEY = "relances"
EMPTY = {"items": {}}
GARDE = 3 * 86400  # un rappel touché ou non est oublié au bout de 3 jours
DELAI = 3600
_verrou = threading.Lock()


def boutons(rid):
    return [{"id": f"rappel:fait:{rid}", "titre": "✅ Fait"}, {"id": f"rappel:1h:{rid}", "titre": "⏰ Dans 1 h"}]


def creer(user, tool, texte, lien, titre, tache=None, maintenant=None, medoc=None):
    """Mémorise un rappel envoyé et renvoie ses boutons. tache : (id de liste, id de tâche) à cocher avec « Fait »."""
    maintenant = maintenant or time.time()
    rid = uuid.uuid4().hex[:10]
    item = {"user": user, "tool": tool, "text": texte, "link": lien, "title": titre, "ts": maintenant, "due": None, "done": False}
    if tache:
        item["tache"] = list(tache)
    if medoc:  # (compte, id du médicament) : « Fait » fait baisser le stock
        item["medoc"] = list(medoc)

    def go(d):
        d["items"] = {k: v for k, v in d["items"].items() if maintenant - v.get("ts", 0) < GARDE}
        d["items"][rid] = item
    store.update(KEY, EMPTY, go)
    return boutons(rid)


def envoyer(user, tool, texte, lien, titre, tache=None, kind="ok", medoc=None):
    """activity.log avec les boutons « Fait » / « Dans 1 h »."""
    return activity.log(user, tool, texte, lien, kind, title=titre, boutons=creer(user, tool, texte, lien, titre, tache, medoc=medoc))


def agir(rid, action, par="", maintenant=None):
    """« fait » ou « 1h » : renvoie la phrase à afficher sous le bouton."""
    maintenant = maintenant or time.time()
    if action not in ("fait", "1h"):
        raise ValueError("Action inconnue")
    with _verrou:
        item = store.load(KEY, EMPTY)["items"].get(rid)
        if not item:
            raise KeyError("Ce rappel est trop ancien ou inconnu")
        if item.get("done"):
            return f"✅ Déjà fait : {item['text']}"
        if action == "fait":
            item.update(done=True, done_at=maintenant, done_by=par, due=None)
            if item.get("tache"):
                _cocher(*item["tache"], item["user"])
            if item.get("medoc"):
                import sante
                sante.prise(*item["medoc"])
        else:
            item["due"] = maintenant + DELAI
        store.update(KEY, EMPTY, lambda d: d["items"].__setitem__(rid, item))
    if action == "fait":
        return f"✅ C'est noté : {item['text']}"
    return "⏰ Je te le rappelle à " + datetime.fromtimestamp(item["due"]).strftime("%Hh%M").replace("h00", "h") + "."


def _cocher(lid, iid, user):
    import taches
    notify = []

    def go(d):
        for lst in d["lists"]:
            if lst["id"] != lid:
                continue
            for it in lst["items"]:
                if it["id"] == iid and not it.get("done"):
                    follow = taches.cocher(lst, it, user, notify)
                    if follow:
                        lst["items"].insert(lst["items"].index(it), follow)
                    return
    store.update("taches", {"lists": []}, go)
    for who, texte, lien in notify:  # tâche partagée, ou « chacun son tour » : la personne suivante est prévenue
        activity.log(who, "taches", texte, lien)
    taches._dav()


def dus(maintenant=None):
    """Rappels « Dans 1 h » arrivés à échéance (et retirés de l'attente)."""
    maintenant = maintenant or time.time()
    out = []

    def go(d):
        for rid, it in d["items"].items():
            if it.get("due") and it["due"] <= maintenant and not it.get("done"):
                it["due"] = None
                out.append((rid, it))
    with _verrou:
        store.update(KEY, EMPTY, go)
    return out


def boucle():
    while True:
        time.sleep(30)
        try:
            for rid, it in dus():
                activity.log(it["user"], it["tool"], it["text"], it.get("link"), title="⏰ " + (it.get("title") or "Rappel"), boutons=boutons(rid))
        except Exception as e:  # noqa: BLE001
            print("relances", e, flush=True)


def start():
    threading.Thread(target=boucle, daemon=True).start()
