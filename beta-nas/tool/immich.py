"""Outil « Photos (Immich) » : la photothèque Immich dans Bêta Tool (chronologie, albums, favoris, visionneuse,
vidéos), sans quitter Bêta Tool. Bêta Tool parle à Immich sur le réseau du NAS (IMMICH_URL) avec la clé d'API de
chaque compte (Immich › Compte › Paramètres › Clés API) : la clé reste sur le NAS, le navigateur ne la voit pas.
"""

import os

import requests
from flask import Blueprint, Response, g, jsonify, request, stream_with_context

import store

bp = Blueprint("immich", __name__)
IMMICH_URL = os.environ.get("IMMICH_URL", "http://immich-server:2283").rstrip("/")
PAGE = 120


def _cle(user=None):
    return store.load("immich/" + (user or g.user["name"]), {}).get("cle", "")


def _appel(methode, chemin, cle=None, brut=False, **kw):
    cle = cle or _cle()
    if not cle:
        raise ValueError("Immich n'est pas relié : colle ta clé d'API Immich dans cet outil")
    try:
        r = requests.request(methode, IMMICH_URL + chemin, timeout=kw.pop("timeout", 30),
                             headers={"x-api-key": cle, "Accept": "application/json", **kw.pop("headers", {})}, **kw)
    except requests.RequestException as e:
        raise ValueError(f"Immich ne répond pas ({e.__class__.__name__}) : est-il installé et démarré ?") from None
    if r.status_code == 401:
        raise ValueError("Immich refuse la clé d'API : recrée-la dans Immich (Compte › Paramètres › Clés API)")
    if r.status_code >= 400 and not brut:
        try:
            msg = r.json().get("message")
        except ValueError:
            msg = None
        raise ValueError(f"Immich a répondu {r.status_code}" + (f" : {msg}" if msg else ""))
    return r if brut else (r.json() if r.content else {})


def _duree(v):
    """Durée d'une vidéo en « m:ss » (ou « h:mm:ss »). Immich la donne en texte « 0:00:12.345 » ou, selon la
    version, en nombre (secondes, ou millisecondes pour les grands nombres)."""
    try:
        if isinstance(v, str):
            if ":" not in v:
                v = float(v)
            else:
                h, m, sec = (v.split(":") + ["0", "0"])[:3] if v.count(":") == 2 else ["0", *v.split(":")]
                v = int(h) * 3600 + int(m) * 60 + float(sec)
        if isinstance(v, dict):
            v = v.get("seconds") or v.get("value") or 0
        v = float(v or 0)
    except (TypeError, ValueError):
        return ""
    if v > 86400:  # millisecondes
        v /= 1000
    if v <= 0:
        return ""
    v = int(round(v))
    h, m, sec = v // 3600, v % 3600 // 60, v % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _photo(a):
    return {"id": a["id"], "type": "video" if a.get("type") == "VIDEO" else "image", "date": a.get("localDateTime") or a.get("fileCreatedAt"),
            "nom": a.get("originalFileName"), "favori": bool(a.get("isFavorite")), "duree": _duree(a.get("duration")) if a.get("type") == "VIDEO" else "",
            "largeur": (a.get("exifInfo") or {}).get("exifImageWidth"), "hauteur": (a.get("exifInfo") or {}).get("exifImageHeight")}


@bp.get("/api/immich")
def etat():
    cle = _cle()
    out = {"relie": bool(cle), "adresse": f"{request.scheme}://{request.host.split(':')[0]}:2283"}
    if cle:
        try:
            moi = _appel("GET", "/api/users/me", cle)
            out.update(nom=moi.get("name"), email=moi.get("email"))
        except ValueError as e:
            out["erreur"] = str(e)
    return jsonify(out)


@bp.put("/api/immich/cle")
def relier():
    cle = str((request.get_json(silent=True) or {}).get("cle") or "").strip()
    if not cle:
        store.save("immich/" + g.user["name"], {})
        return jsonify(relie=False)
    moi = _appel("GET", "/api/users/me", cle)  # vérifie la clé avant de la garder
    store.save("immich/" + g.user["name"], {"cle": cle})
    return jsonify(relie=True, nom=moi.get("name"))


@bp.get("/api/immich/photos")
def photos():
    """Chronologie (les plus récentes d'abord), page par page ; ?favoris=1 pour les favoris."""
    page = max(1, int(request.args.get("page", 1) or 1))
    corps = {"page": page, "size": PAGE, "order": "desc", "withExif": True}
    if request.args.get("favoris") == "1":
        corps["isFavorite"] = True
    d = _appel("POST", "/api/search/metadata", json=corps)
    bloc = d.get("assets") or {}
    return jsonify(photos=[_photo(a) for a in bloc.get("items", [])], suite=bool(bloc.get("nextPage")), page=page)


@bp.get("/api/immich/albums")
def albums():
    liste = _appel("GET", "/api/albums")
    return jsonify(albums=[{"id": a["id"], "nom": a.get("albumName") or "Album", "nombre": a.get("assetCount", 0),
                            "couverture": a.get("albumThumbnailAssetId"), "debut": a.get("startDate"), "fin": a.get("endDate"),
                            "partage": bool(a.get("shared"))} for a in liste])


@bp.get("/api/immich/albums/<album_id>")
def album(album_id):
    a = _appel("GET", f"/api/albums/{album_id}")
    photos = a.get("assets")
    if photos is None:  # versions où les photos de l'album passent par la recherche
        d = _appel("POST", "/api/search/metadata", json={"albumIds": [album_id], "size": 1000, "order": "desc", "withExif": True})
        photos = (d.get("assets") or {}).get("items", [])
    photos = sorted(photos, key=lambda x: x.get("localDateTime") or x.get("fileCreatedAt") or "", reverse=True)
    return jsonify(nom=a.get("albumName"), description=a.get("description"), photos=[_photo(x) for x in photos])


def _flux(chemin, telecharger=False):
    entetes = {"Range": request.headers["Range"]} if request.headers.get("Range") else {}
    r = _appel("GET", chemin, brut=True, stream=True, headers=entetes, timeout=120)
    if r.status_code >= 400:
        return Response(status=r.status_code)
    garder = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "content-length", "content-range", "accept-ranges",
                                                                   "content-disposition", "etag", "last-modified")}
    garder["Cache-Control"] = "private, max-age=86400"
    if not telecharger:
        garder.pop("Content-Disposition", None)
    return Response(stream_with_context(r.iter_content(256 * 1024)), status=r.status_code, headers=garder)


@bp.get("/api/immich/miniature/<asset_id>")
def miniature(asset_id):
    taille = "preview" if request.args.get("taille") == "grande" else "thumbnail"
    return _flux(f"/api/assets/{asset_id}/thumbnail?size={taille}")


@bp.get("/api/immich/original/<asset_id>")
def original(asset_id):
    return _flux(f"/api/assets/{asset_id}/original", telecharger=request.args.get("dl") == "1")


@bp.get("/api/immich/video/<asset_id>")
def video(asset_id):
    return _flux(f"/api/assets/{asset_id}/video/playback")


@bp.put("/api/immich/favori/<asset_id>")
def favori(asset_id):
    oui = bool((request.get_json(silent=True) or {}).get("favori"))
    _appel("PUT", f"/api/assets/{asset_id}", json={"isFavorite": oui})
    return jsonify(favori=oui)
