"""Outil « Sur mon téléphone » : utiliser Bêta Tool avec les applis du téléphone, sans ouvrir le site.

- Calendrier et Contacts de l'iPhone : un profil de configuration (.mobileconfig) installe d'un coup les comptes
  CalDAV et CardDAV (Radicale, intégré à Bêta Tool), avec le certificat de la maison si le site est en https local.
- Fichiers : « Mes fichiers » et les papiers de Paperasse (lecture seule, seulement ceux que le compte peut voir)
  dans une appli de fichiers WebDAV (FE File Explorer, Documents de Readdle, Owlfiles…), voir telephones.webdav_app.
- Le reste : Immich (photos), Home Assistant, ntfy (notifications), Bitwarden (Coffre), Raccourcis (Siri).
"""

import base64
import os
import plistlib
import secrets
import time
import uuid

from flask import Blueprint, Response, g, jsonify, request

import auth
import notifications

bp = Blueprint("iphone", __name__)
_jetons = {}  # jeton à usage unique → (profil, expiration) : Safari télécharge le profil sans session


def adresse():
    """Adresse vue par le téléphone : https://maison.exemple.fr ou http://192.168.1.10:8080."""
    proto = request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0].strip()
    hote = request.headers.get("X-Forwarded-Host", request.host).split(",")[0].strip()
    return proto, hote


def _hote_port(proto, hote):
    if hote.startswith("["):  # IPv6
        h, _, p = hote[1:].partition("]")
        p = p.lstrip(":")
    else:
        h, _, p = hote.partition(":")
    return h, int(p) if p.isdigit() else (443 if proto == "https" else 80)


def profil(user, proto, hote, mot_de_passe, login, avec_ca=True):
    """Profil iOS/macOS : comptes CalDAV + CardDAV (+ certificat de la maison)."""
    h, port = _hote_port(proto, hote)
    ssl = proto == "https"
    racine = f"/dav/{login}/"
    ident = "fr.betatool." + login
    contenu = [
        {"PayloadType": "com.apple.caldav.account", "PayloadVersion": 1, "PayloadIdentifier": ident + ".caldav", "PayloadUUID": str(uuid.uuid4()).upper(),
         "PayloadDisplayName": "Agenda Bêta Tool", "CalDAVAccountDescription": "Bêta Tool", "CalDAVHostName": h, "CalDAVPort": port,
         "CalDAVUseSSL": ssl, "CalDAVUsername": login, "CalDAVPassword": mot_de_passe, "CalDAVPrincipalURL": racine},
        {"PayloadType": "com.apple.carddav.account", "PayloadVersion": 1, "PayloadIdentifier": ident + ".carddav", "PayloadUUID": str(uuid.uuid4()).upper(),
         "PayloadDisplayName": "Contacts Bêta Tool", "CardDAVAccountDescription": "Bêta Tool", "CardDAVHostName": h, "CardDAVPort": port,
         "CardDAVUseSSL": ssl, "CardDAVUsername": login, "CardDAVPassword": mot_de_passe, "CardDAVPrincipalURL": racine},
    ]
    ca = os.environ.get("CADDY_CA", "/caddy/caddy/pki/authorities/local/root.crt")
    if avec_ca and ssl and os.path.exists(ca):  # https avec le certificat de la maison : l'iPhone doit lui faire confiance
        pem = open(ca, encoding="ascii", errors="ignore").read()
        der = base64.b64decode("".join(x for x in pem.splitlines() if x and not x.startswith("-----")))
        contenu.insert(0, {"PayloadType": "com.apple.security.root", "PayloadVersion": 1, "PayloadIdentifier": ident + ".ca",
                           "PayloadUUID": str(uuid.uuid4()).upper(), "PayloadDisplayName": "Certificat de la maison (Bêta Tool)",
                           "PayloadContent": der})
    return plistlib.dumps({
        "PayloadType": "Configuration", "PayloadVersion": 1, "PayloadIdentifier": ident, "PayloadUUID": str(uuid.uuid4()).upper(),
        "PayloadDisplayName": f"Bêta Tool · {user}", "PayloadOrganization": "Bêta Tool",
        "PayloadDescription": "Ajoute ton agenda, tes tâches et tes contacts Bêta Tool dans Calendrier, Rappels et Contacts.",
        "PayloadRemovalDisallowed": False, "PayloadContent": contenu})


@bp.get("/api/iphone")
def etat():
    import agenda
    import roots
    import telephones
    proto, hote = adresse()
    base = f"{proto}://{hote}"
    login = agenda.principal_of(g.user["name"])
    comptes = auth.mode() == "accounts"
    h = hote.split(":")[0]
    return jsonify(
        adresse=base, https=proto == "https", comptes=comptes, login=login, utilisateur=g.user["name"],
        synchro=bool(agenda.sync_accounts().get(login)), radicale=agenda.radicale_ok(),
        webdav=bool(telephones.webdav_app_ok()) and comptes,
        dossiers={"fichiers": f"{base}/webdav/mesfichiers/{roots.slug(g.user['name'])}/",
                  "papiers": f"{base}/webdav/papiers/{roots.slug(g.user['name'])}/",
                  "telephone": f"{base}/webdav/{telephones.safe_name(g.user['name'])}/"},
        immich=f"{proto}://{h}:2283", homeassistant=f"http://{h}:8123",
        coffre=os.environ.get("VAULT_URL", "").rstrip("/"),
        ntfy=any(d.startswith("ntfy:") for d in notifications.destinations()))


@bp.post("/api/iphone/profil")
def creer_profil():
    """Crée le mot de passe de synchronisation (remplace l'ancien) et un lien de téléchargement du profil, valable
    10 minutes et une seule fois (Safari doit l'ouvrir lui-même pour proposer l'installation)."""
    import agenda
    import contacts
    user = g.user["name"]
    agenda.ensure_user(user)
    try:
        contacts.ensure(user)
    except Exception as e:  # noqa: BLE001
        print("iphone contacts", e)
    login = agenda.principal_of(user)
    mdp = agenda.new_sync_password(user)
    proto, hote = adresse()
    data = profil(user, proto, hote, mdp, login, avec_ca=(request.get_json(silent=True) or {}).get("ca", True))
    for j in [j for j, (_, fin) in _jetons.items() if fin < time.time()]:
        _jetons.pop(j, None)
    jeton = secrets.token_urlsafe(16)
    _jetons[jeton] = (data, time.time() + 600)
    return jsonify(lien=f"/api/public/iphone/{jeton}.mobileconfig", login=login, mot_de_passe=mdp)


@bp.get("/api/public/iphone/<jeton>.mobileconfig")
def telecharger(jeton):
    data, fin = _jetons.pop(jeton, (None, 0))
    if not data or fin < time.time():
        return "Lien expiré : recrée le profil dans Bêta Tool › Sur mon téléphone.", 410
    return Response(data, mimetype="application/x-apple-aspen-config",
                    headers={"Content-Disposition": 'attachment; filename="beta-tool.mobileconfig"', "Cache-Control": "no-store"})
