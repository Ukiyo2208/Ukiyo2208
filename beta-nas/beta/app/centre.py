"""Le centre de Bêta Nova : un seul appel (GET /v1/centre) qui rassemble la maison, les photos d'Immich, les mails
et l'agenda (de Bêta Tool), et la page /nova/ qui l'affiche telle quelle sur le téléphone.

- les mails, l'agenda et les photos ne vont qu'au jeton principal, à la maison, ou à une clé qui a le droit « perso » ;
- les photos passent par Bêta (la clé d'Immich ne quitte jamais le NAS) avec une adresse signée qui expire au bout
  d'une heure : seulement les photos que le centre vient de montrer, jamais toute la photothèque.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from datetime import date, timedelta

import httpx

ID_IMMICH = re.compile(r"[0-9a-f-]{36}")
DUREE_PHOTO = 3600


def signer(ident: str, secret: bytes, maintenant: float | None = None) -> str:
    """« /v1/centre/photo/<id>?e=…&s=… » : valable une heure."""
    fin = int((maintenant or time.time()) + DUREE_PHOTO)
    s = hmac.new(secret, f"{ident}:{fin}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"/v1/centre/photo/{ident}?e={fin}&s={s}"


def signature_valide(ident: str, fin: int, sig: str, secret: bytes, maintenant: float | None = None) -> bool:
    if not ID_IMMICH.fullmatch(ident) or fin < (maintenant or time.time()):
        return False
    attendu = hmac.new(secret, f"{ident}:{fin}".encode(), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(attendu, sig or "")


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


class RefusTool(Exception):
    pass


async def _tool(client: httpx.AsyncClient, chemin: str, params: dict | None = None):
    r = await client.get(chemin, params=params)
    if r.status_code == 403:
        raise RefusTool((r.json() if r.content else {}).get("error") or "droit manquant")
    r.raise_for_status()
    return r.json()


async def mails_et_agenda(url: str, jeton: str, jours: int = 7, aujourdhui: date | None = None) -> dict:
    """{"mails": {...} ou {"erreur"}, "agenda": [...] ou {"erreur"}} depuis l'API de Bêta Tool (jeton BETA_TOOL_JETON)."""
    if not jeton:
        message = "Bêta Tool n'est pas relié (BETA_TOOL_JETON)."
        return {"mails": {"erreur": message}, "agenda": {"erreur": message}}
    debut = aujourdhui or date.today()
    out: dict = {}
    async with httpx.AsyncClient(timeout=12, base_url=url.rstrip("/"), headers={"Authorization": f"Bearer {jeton}"}) as client:
        try:
            nonlus = await _tool(client, "/api/v1/mail/unread")
            liste = await _tool(client, "/api/v1/mail/messages", {"unread": "1", "limit": "8"}) if nonlus.get("total") else {"messages": []}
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
