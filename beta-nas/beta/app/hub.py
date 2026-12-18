"""Bêta Hub : le quotidien (mails, agenda, tâches, colis, notes, recettes, courses, médias, photos, fichiers) sur une page,
/hub/, et dans une API à part, /hub/api/…, avec ses propres clés (hub_…), séparée de Bêta Home (la maison) et de Bêta Tool
(les outils).

- Bêta Hub lit Bêta Tool avec BETA_TOOL_JETON (mails, agenda, notes, recettes, colis, fichiers…) et Immich avec IMMICH_CLE :
  ces jetons ne quittent jamais le NAS ;
- une balise <img>, <video> ou <audio> ne sait pas envoyer de clé : les photos, vignettes, vidéos et fichiers passent par
  des adresses signées (/hub/api/f?…) qui expirent, et seulement pour ce que le Hub vient de montrer.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from datetime import date, timedelta
from urllib.parse import urlencode

import httpx

ID_IMMICH = re.compile(r"[0-9a-f-]{36}")
DUREE_IMAGE = 3600
DUREE_MEDIA = 12 * 3600  # une vidéo longue se regarde (et s'avance) pendant des heures
SORTES = {"photo", "media", "fichier", "miniature", "recette", "papier", "plex"}


def _sig(params: dict, secret: bytes) -> str:
    texte = "&".join(f"{k}={params[k]}" for k in sorted(params))
    return hmac.new(secret, texte.encode(), hashlib.sha256).hexdigest()[:32]


def signer(sorte: str, secret: bytes, duree: int = DUREE_IMAGE, maintenant: float | None = None, **params: str) -> str:
    """« /hub/api/f?k=photo&id=…&e=…&s=… » : une ressource précise, pour un temps limité."""
    p = {"k": sorte, **{k: str(v) for k, v in params.items()}, "e": str(int((maintenant or time.time()) + duree))}
    return "/hub/api/f?" + urlencode(p | {"s": _sig(p, secret)})


def verifier(params: dict, secret: bytes, maintenant: float | None = None) -> dict | None:
    """Les paramètres signés (sans « s ») si la signature est bonne et pas expirée, sinon None."""
    p = {k: str(v) for k, v in params.items() if k != "s"}
    try:
        fin = int(p.get("e", "0"))
    except ValueError:
        return None
    if p.get("k") not in SORTES or fin < (maintenant or time.time()):
        return None
    return p if hmac.compare_digest(_sig(p, secret), str(params.get("s") or "")) else None


# --- Immich -----------------------------------------------------------------------------------------

async def photos_recentes(url: str, cle: str, nombre: int = 12) -> list[str]:
    """Les dernières photos d'Immich (ids), les plus récentes d'abord."""
    if not (url and cle):
        return []
    try:
        async with httpx.AsyncClient(timeout=10, base_url=url.rstrip("/")) as client:
            r = await client.post("/api/search/metadata", json={"type": "IMAGE", "order": "desc", "size": nombre},
                                  headers={"x-api-key": cle, "Accept": "application/json"})
            r.raise_for_status()
            items = ((r.json().get("assets") or {}).get("items")) or []
    except (httpx.HTTPError, ValueError, AttributeError):
        return []
    return [a["id"] for a in items if ID_IMMICH.fullmatch(str(a.get("id", "")))][:nombre]


async def envoyer_immich(url: str, cle: str, nom: str, contenu: bytes, type_: str, quand: float | None = None) -> dict:
    """Une photo prise sur le téléphone → Immich (la clé d'Immich doit avoir le droit asset.upload)."""
    if not (url and cle):
        raise ValueError("Immich n'est pas relié (IMMICH_CLE)")
    instant = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(quand or time.time()))
    empreinte = hashlib.sha1(contenu).hexdigest()
    async with httpx.AsyncClient(timeout=120, base_url=url.rstrip("/")) as client:
        r = await client.post("/api/assets", headers={"x-api-key": cle, "Accept": "application/json"},
                              data={"deviceAssetId": f"beta-hub-{empreinte}", "deviceId": "beta-hub",
                                    "fileCreatedAt": instant, "fileModifiedAt": instant},
                              files={"assetData": (nom, contenu, type_ or "application/octet-stream")})
    if r.status_code in (401, 403):
        raise ValueError("Immich refuse : la clé IMMICH_CLE doit avoir le droit « asset.upload »")
    r.raise_for_status()
    d = r.json()
    return {"id": d.get("id"), "doublon": d.get("status") == "duplicate"}


# --- Bêta Tool ----------------------------------------------------------------------------------------

class RefusTool(Exception):
    pass


async def _tool(client: httpx.AsyncClient, chemin: str, params: dict | None = None):
    r = await client.get(chemin, params=params)
    if r.status_code == 403:
        raise RefusTool((r.json() if r.content else {}).get("error") or "droit manquant")
    r.raise_for_status()
    return r.json()


def client_tool(url: str, jeton: str, timeout: float = 12) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, base_url=url.rstrip("/"), headers={"Authorization": f"Bearer {jeton}"})


async def lire_tool(url: str, jeton: str, chemin: str, params: dict | None = None):
    """Un appel à l'API de Bêta Tool ; ValueError lisible si le jeton manque ou n'a pas le droit."""
    if not jeton:
        raise ValueError("Bêta Tool n'est pas relié (BETA_TOOL_JETON)")
    async with client_tool(url, jeton) as client:
        try:
            return await _tool(client, chemin, params)
        except RefusTool as e:
            raise ValueError(f"Le jeton BETA_TOOL_JETON n'a pas le droit nécessaire ({e})") from e
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (400, 404):
                raise LookupError((e.response.json() if e.response.content else {}).get("error") or "Introuvable") from e
            raise


async def quotidien(url: str, jeton: str, jours: int = 7, aujourdhui: date | None = None) -> dict:
    """{"mails", "agenda", "hub"} depuis Bêta Tool ; chaque partie peut être {"erreur": …} sans casser les autres."""
    if not jeton:
        message = "Bêta Tool n'est pas relié (BETA_TOOL_JETON)."
        return {"mails": {"erreur": message}, "agenda": {"erreur": message}, "hub": {"erreur": message}}
    debut = aujourdhui or date.today()
    out: dict = {}
    async with client_tool(url, jeton) as client:
        try:
            nonlus = await _tool(client, "/api/v1/mail/unread")
            liste = await _tool(client, "/api/v1/mail/messages", {"unread": "1", "limit": "10"}) if nonlus.get("total") else {"messages": []}
            out["mails"] = {"total": nonlus.get("total", 0),
                            "comptes": [{"nom": a["label"], "non_lus": a["unread"]} for a in nonlus.get("accounts", [])],
                            "messages": [mail_simple(m) for m in liste.get("messages", [])]}
        except RefusTool:
            out["mails"] = {"erreur": "Le jeton BETA_TOOL_JETON n'a pas le droit « Lire les mails » (Bêta Tool › Réglages › API)."}
        except (httpx.HTTPError, ValueError) as e:
            out["mails"] = {"erreur": f"Mails indisponibles ({type(e).__name__})."}
        try:
            ev = await _tool(client, "/api/v1/events", {"start": debut.isoformat(), "end": (debut + timedelta(days=jours)).isoformat()})
            out["agenda"] = agenda_simple(ev)
        except RefusTool:
            out["agenda"] = {"erreur": "Le jeton BETA_TOOL_JETON n'a pas le droit « Lire l'agenda » (Bêta Tool › Réglages › API)."}
        except (httpx.HTTPError, ValueError) as e:
            out["agenda"] = {"erreur": f"Agenda indisponible ({type(e).__name__})."}
        try:
            out["hub"] = await _tool(client, "/api/v1/hub")
        except RefusTool:
            out["hub"] = {"erreur": "Le jeton BETA_TOOL_JETON n'a pas le droit « Bêta Hub : notes, recettes… » (Bêta Tool › Réglages › API)."}
        except (httpx.HTTPError, ValueError) as e:
            out["hub"] = {"erreur": f"Notes, recettes et colis indisponibles ({type(e).__name__})."}
    return out


def mail_simple(m: dict) -> dict:
    de = (m.get("from") or [{}])[0]
    return {"de": de.get("name") or de.get("email") or "?", "sujet": m.get("subject") or "(sans objet)", "date": m.get("date") or 0,
            "piece_jointe": bool(m.get("attach"))}


def agenda_simple(evenements: list[dict]) -> list[dict]:
    out = []
    for e in evenements:
        debut = str(e.get("start") or "")
        if not debut:
            continue
        out.append({"titre": e.get("title") or "(sans titre)", "debut": debut[:16], "fin": str(e.get("end") or "")[:16],
                    "journee": bool(e.get("allday")), "lieu": e.get("location") or "", "couleur": e.get("color") or ""})
    return sorted(out, key=lambda x: (x["debut"][:10], not x["journee"], x["debut"]))[:40]


# --- Ressources signées → adresse chez Bêta Tool / Immich / Plex ------------------------------------------

def _ident(x: str) -> str:
    return re.sub(r"[^\w-]", "", x)


def cible(p: dict, tool_url: str, immich_url: str) -> tuple[str, dict, str]:
    """(adresse, paramètres, service) d'une ressource signée ; service = "tool", "immich" ou "plex"."""
    k = p["k"]
    if k == "photo":
        if not ID_IMMICH.fullmatch(p.get("id", "")):
            raise ValueError("photo")
        return f"{immich_url}/api/assets/{p['id']}/thumbnail", {"size": p.get("t") or "preview"}, "immich"
    if k == "media":
        return f"{tool_url}/api/v1/medias/brut", {"root": p["r"], "path": p["p"]}, "tool"
    if k == "fichier":
        return f"{tool_url}/api/v1/fichiers/brut", {"root": p["r"], "path": p["p"], **({"dl": "1"} if p.get("dl") else {})}, "tool"
    if k == "miniature":
        return f"{tool_url}/api/v1/fichiers/miniature", {"root": p["r"], "path": p["p"], "s": "480"}, "tool"
    if k == "recette":
        return f"{tool_url}/api/v1/recettes/{_ident(p['id'])}/image", {}, "tool"
    if k == "papier":
        return f"{tool_url}/api/v1/paperasse/{_ident(p['id'])}/pdf", {}, "tool"
    if k == "plex":
        return p["c"], {}, "plex"
    raise ValueError(k)
