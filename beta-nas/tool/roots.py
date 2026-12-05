"""Dossiers visibles dans l'explorateur, la médiathèque, la recherche…

Chaque outil a le sien ; EXTRA_ROOTS ajoute d'autres dossiers du NAS
(ex. « Films=/media/films;Musique=/media/musique », montés dans docker-compose)."""

import os
import re
import unicodedata

BUILTIN = [
    ("telechargements", "Téléchargements", "DOWNLOAD_DIR", "/downloads", "download"),
    ("conversions", "Conversions", "CONVERT_DIR", "/converted", "convert"),
    ("pdf", "PDF", "PDF_DIR", "/pdf", "pdf"),
    ("decompresses", "Décompressés", "UNZIP_DIR", "/extracted", "archive"),
    ("documents", "Documents (Bêta Work)", "DOCS_DIR", "/documents", "briefcase"),
    ("photos", "Photos", "PHOTOS_DIR", "/photos", "image"),
    ("depots", "Fichiers reçus", "RECEIVE_DIR", "/depots", "inbox"),
    ("sauvegardes", "Sauvegardes", "BACKUP_DIR", "/backup", "save"),
    ("telephones", "Téléphones", "PHONES_DIR", "/phones", "phone"),
]


def slug(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-") or "dossier"


# Dans Documents, ces dossiers ne s'ouvrent pas depuis l'explorateur quand il y a des comptes : les papiers passent par
# Paperasse (qui sait qui peut voir quoi) et chacun voit son dossier perso dans « Mes fichiers ».
PRIVES = ("Paperasse", "Personnel")


def _comptes():
    try:
        import auth
        return auth.mode() == "accounts"
    except Exception:  # noqa: BLE001
        return False


def _utilisateur():
    try:
        from flask import g, has_request_context
        return (getattr(g, "user", None) or {}).get("name") if has_request_context() else None
    except Exception:  # noqa: BLE001
        return None


def dossier_perso(name):
    """Le dossier « Mes fichiers » d'un compte : Documents/Personnel/<compte> (créé au besoin)."""
    base = os.environ.get("DOCS_DIR", "/documents")
    if not os.path.isdir(base):
        return None
    path = os.path.join(base, "Personnel", slug(name))
    os.makedirs(path, exist_ok=True)
    return path


def reserve(root_id, rel):
    """Chemin d'un dossier privé de Documents (Paperasse, dossiers perso) ?"""
    parts = [p for p in str(rel or "").replace("\\", "/").split("/") if p not in ("", ".")]
    return root_id == "documents" and bool(parts) and parts[0] in PRIVES and _comptes()


def all_roots(perso=True):
    out = [{"id": rid, "label": label, "path": os.environ.get(env, default), "icon": ic}
           for rid, label, env, default, ic in BUILTIN]
    nom = _utilisateur() if perso else None
    if nom:
        try:
            chemin = dossier_perso(nom)
            if chemin:
                out.insert(0, {"id": "perso", "label": "Mes fichiers", "path": chemin, "icon": "user"})
        except OSError:
            pass
    for item in filter(None, os.environ.get("EXTRA_ROOTS", "").split(";")):
        if "=" in item:
            label, path = item.split("=", 1)
            out.append({"id": "x-" + slug(label), "label": label.strip(), "path": path.strip(), "icon": "folder"})
    return [r for r in out if os.path.isdir(r["path"])]


def get(root_id):
    r = next((r for r in all_roots() if r["id"] == root_id), None)
    if not r:
        raise ValueError("Dossier inconnu")
    return r


def resolve(root_id, rel="", must_exist=True):
    """(racine, chemin relatif) → chemin absolu, en refusant tout ce qui sort de la racine."""
    base = os.path.realpath(get(root_id)["path"])
    parts = [p for p in str(rel or "").replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in parts:
        raise ValueError("Chemin invalide")
    if reserve(root_id, "/".join(parts)):
        raise ValueError("Dossier privé : les papiers s'ouvrent dans Paperasse, tes fichiers perso dans « Mes fichiers »")
    path = os.path.realpath(os.path.join(base, *parts))
    if path != base and not path.startswith(base + os.sep):
        raise ValueError("Chemin invalide")
    if must_exist and not os.path.exists(path):
        raise ValueError("Introuvable : " + (rel or "/"))
    return path


def relative(root_id, path):
    rel = os.path.relpath(path, os.path.realpath(get(root_id)["path"])).replace(os.sep, "/")
    return "" if rel == "." else rel
