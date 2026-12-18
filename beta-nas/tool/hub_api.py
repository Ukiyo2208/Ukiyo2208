"""API de Bêta Tool pour Bêta Hub (le quotidien) : notes, recettes, courses, colis, tâches, Paperasse, médias et fichiers.

Bêta Hub (dans Bêta, port 8800) les lit avec son jeton BETA_TOOL_JETON :
- « hub:read » : notes, recettes, courses, colis, tâches, papiers de Paperasse, vidéos et musique ;
- « fichiers:read » : parcourir et ouvrir les fichiers du NAS (mêmes dossiers et mêmes règles que l'explorateur) ;
- « fichiers:write » : envoyer des fichiers sur le NAS.
Tout est vu avec les droits du compte à qui appartient le jeton (dossiers privés et papiers des autres : non)."""

import os
import re

from flask import Blueprint, g, jsonify, request

import api
import colis
import files
import media
import notes
import paperasse
import recipes
import settings
import taches

bp = Blueprint("hub_api", __name__)
VIGNETTES = (".jpg", ".webp", ".png", ".jpeg")
_ID_YT = re.compile(r"\s*\[[\w-]{6,}\]$")


def _actif(outil):
    return settings.enabled(outil)


def extrait(texte, n=160):
    t = re.sub(r"<[^>]+>", " ", str(texte or ""))
    t = re.sub(r"[#*_>`\[\]]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:n] + ("…" if len(t) > n else "")


def note_courte(n):
    return {"id": n["id"], "titre": n.get("title") or extrait(n.get("body"), 50) or "(sans titre)", "extrait": extrait(n.get("body")),
            "dossier": n.get("folder") or "", "epinglee": bool(n.get("pinned")), "modifiee": n.get("updated") or 0}


def recette_courte(r):
    return {"id": r["id"], "titre": r.get("title") or "", "categorie": r.get("category") or "", "favori": bool(r.get("favorite")),
            "image": bool(r.get("image")), "temps": r.get("total") or ((r.get("prep") or 0) + (r.get("cook") or 0)) or None,
            "etiquettes": r.get("tags") or []}


def colis_court(p):
    q = colis.public(p)
    return {"id": p["id"], "nom": p.get("label") or "", "etat": q["status_label"], "transporteur": q["carrier_name"],
            "prevu": (p.get("expected") or "")[:10], "suivi": q["url"], "livre": p["status"] == "livre"}


def papier_court(d):
    return {"id": d["id"], "titre": d.get("title") or d.get("name") or d.get("original") or "Document", "type": d.get("type") or "",
            "emetteur": d.get("issuer") or "", "date": d.get("date") or "", "echeance": d.get("due") or "",
            "montant": d.get("amount"), "a_valider": d.get("status") == "inbox"}


def vignette_de(item):
    """L'image posée à côté de la vidéo par le Téléchargeur (« Titre [id].webp »), ou None."""
    try:
        dossier = os.path.dirname(files.roots.resolve(item["root"], item["path"]))
    except ValueError:
        return None
    base = os.path.splitext(os.path.basename(item["path"]))[0]
    for ext in VIGNETTES:
        if os.path.exists(os.path.join(dossier, base + ext)):
            return (os.path.dirname(item["path"]) + "/" + base + ext).lstrip("/")
    return None


def medias():
    lib = media.scan()
    videos = [{"titre": _ID_YT.sub("", v["name"]), "dossier": v["folder"], "racine": v["root"], "chemin": v["path"],
               "taille": v["size"], "date": v["mtime"], "vignette": vignette_de(v)} for v in lib["videos"][:300]]
    musique = [{"titre": m["title"], "artiste": m["artist"], "album": m["album"], "racine": m["root"], "chemin": m["path"]}
               for m in lib["music"][:1000]]
    return {"videos": videos, "musique": musique}


# --- Routes ----------------------------------------------------------------------------------------

@bp.get("/api/v1/hub")
@api.need("hub:read")
def hub():
    """Tout le quotidien en un appel (sans les mails ni l'agenda, qui ont leurs routes)."""
    user = g.user["name"]
    out = {}
    if _actif("notes"):
        ns = [n for n in notes.all_notes(user) if not n.get("trashed")]
        out["notes"] = [note_courte(n) for n in sorted(ns, key=lambda n: (not n.get("pinned"), -(n.get("updated") or 0)))[:30]]
    if _actif("recettes"):
        rs = sorted(recipes.recipes().values(), key=lambda r: (not r.get("favorite"), -(r.get("created") or 0)))
        out["recettes"] = [recette_courte(r) for r in rs[:200]]
        d = recipes.shopping()
        out["courses"] = [{"id": i.get("id"), "texte": i["text"], "rayon": i.get("aisle") or ""} for i in d["items"] if not i.get("checked")]
        menu = recipes.menu_etat()
        out["menu"] = menu.get("semaine") if menu.get("actif") else None
    if _actif("colis"):
        out["colis"] = [colis_court(p) for p in colis.load(user) if not p.get("archived")][:20]
    if _actif("taches"):
        from datetime import date
        out["taches"] = [{"texte": t["text"], "detail": t.get("sub") or "", "en_retard": bool(t.get("late"))} for t in taches.brief(user, date.today())]
    if _actif("paperasse"):
        docs = paperasse.visibles(g.user)
        out["paperasse"] = {"a_valider": sum(1 for d in docs if d.get("status") == "inbox"),
                            "echeances": [papier_court(d) for d in sorted(paperasse.upcoming(30, g.user), key=lambda d: d["due"])][:10],
                            "recents": [papier_court(d) for d in sorted(docs, key=lambda d: -(d.get("added") or d.get("created") or 0))][:15]}
    return jsonify(out)


@bp.get("/api/v1/notes/<nid>")
@api.need("hub:read")
def note(nid):
    n = next((n for n in notes.all_notes(g.user["name"]) if n["id"] == nid and not n.get("trashed")), None)
    if not n:
        return jsonify(error="Note introuvable"), 404
    return jsonify(note_courte(n) | {"texte": n.get("body") or ""})


@bp.get("/api/v1/recettes/<rid>")
@api.need("hub:read")
def recette(rid):
    r = recipes.recipes().get(rid)
    if not r:
        return jsonify(error="Recette introuvable"), 404
    return jsonify(recette_courte(r) | {k: r.get(k) for k in ("ingredients", "steps", "servings", "prep", "cook", "description", "notes", "source")})


@bp.get("/api/v1/recettes/<rid>/image")
@api.need("hub:read")
def recette_image(rid):
    return recipes.image(re.sub(r"[^\w-]", "", rid))


@bp.get("/api/v1/medias")
@api.need("hub:read")
def route_medias():
    return jsonify(medias())


@bp.get("/api/v1/paperasse/<doc_id>/pdf")
@api.need("fichiers:read")
def papier(doc_id):
    return paperasse.pdf(doc_id)


@bp.get("/api/v1/fichiers/racines")
@api.need("fichiers:read")
def racines():
    return files.list_roots()


@bp.get("/api/v1/fichiers")
@api.need("fichiers:read")
def lister():
    """?root=…&path=… : le contenu d'un dossier (comme l'explorateur)."""
    return files.list_dir()


@bp.get("/api/v1/fichiers/brut")
@api.need("fichiers:read")
def brut():
    """?root=…&path=…[&dl=1] : le fichier (lecture en continu et avance rapide : en-tête Range)."""
    return files.raw()


@bp.get("/api/v1/fichiers/miniature")
@api.need("fichiers:read")
def miniature():
    return files.thumb()


@bp.get("/api/v1/medias/brut")
@api.need("hub:read")
def media_brut():
    """Une vidéo, une musique ou une vignette de la médiathèque (pas tout le NAS : seulement ses dossiers et ses formats)."""
    root = request.args.get("root", "")
    ext = os.path.splitext(request.args.get("path", ""))[1].lower().lstrip(".")
    if root in media.SKIP_ROOTS or ext not in files.KINDS["video"] | files.KINDS["audio"] | {e.lstrip(".") for e in VIGNETTES}:
        return jsonify(error="Ce n'est pas un média"), 403
    return files.raw()


@bp.post("/api/v1/fichiers")
@api.need("fichiers:write")
def envoyer():
    """Formulaire : root, path (dossier) et file (un ou plusieurs)."""
    return files.upload()


api.SCOPES.update({
    "hub:read": "Bêta Hub : notes, recettes, courses, colis, tâches, Paperasse, vidéos et musique",
    "fichiers:read": "Bêta Hub : parcourir et ouvrir les fichiers du NAS et les papiers",
    "fichiers:write": "Bêta Hub : envoyer des fichiers sur le NAS",
})
api.TOOL_OF.update({"hub": None, "fichiers": None})
