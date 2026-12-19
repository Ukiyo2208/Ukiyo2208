"""API de Bêta : la tablette envoie l'audio + qui parle, Bêta répond en texte et en voix."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import re
import logging
import secrets
import time
import uuid
import json
import os
from contextlib import asynccontextmanager
import dataclasses
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import settings as cfg
from . import cameras as cameras_
from . import alertes as alertes_, android as android_, borne as borne_, commandes, confiance as confiance_, electricite as electricite_, modes as modes_, veille as veille_, energie as energie_, maison, nas, notifications
from . import resume as resume_
from . import routines as routines_
from . import quotidien as quotidien_
from . import foyer as foyer_
from . import cles as cles_
from . import ha_yaml
from . import hub as hub_
from . import tarifs as tarifs_
from . import pilotage as pilotage_
from . import aiguillage, carte as carte_, https_local, direct as direct_, mammouth as mammouth_, ocpp_serveur
from . import plex as plex_
from . import stats as st
from .homeassistant import HomeAssistant, attributs_utiles
from .llm_local import LLMLocal
from .localisation import Localisation, prenom_dans
from .routeur import APRES_CAMERA, IDENTIFICATION_REQUISE, INITIALE, QUI_REQUIS, Resultat, Routeur
from .voix import ErreurAudio, synthetiser, transcrire

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("beta")

etat: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = cfg.charger()
    if not s.beta_token:
        raise RuntimeError("BETA_TOKEN est vide : renseigne-le dans le fichier .env")
    if not s.ha_token:
        log.warning("HA_TOKEN est vide : Home Assistant refusera les commandes")

    ha = HomeAssistant(s.ha_url, s.ha_token, s.ha_agent_id, s.langue)
    llm = LLMLocal(s.ia, s.ollama_url, s.ollama_model)
    localisation = Localisation(s, ha)
    etat.update(settings=s, routeur=Routeur(s, ha, llm, s.ia, localisation, extras=_commandes_beta),
                surveillance=alertes_.Surveillance(s.batterie_faible))
    prechauffage = asyncio.create_task(llm.prechauffer())
    publication = asyncio.create_task(_publier_en_boucle()) if s.publication_url else None
    surveillance = asyncio.create_task(_surveiller_en_boucle()) if s.alertes else None
    flux = asyncio.create_task(_flux_en_boucle()) if s.ha_token else None
    veille_tache = asyncio.create_task(_veille_en_boucle()) if s.ha_token else None
    if s.ocpp_port:
        try:
            direct_.SERVEUR_OCPP = ocpp_serveur.ServeurOCPP(s.ocpp_port, Path(s.donnees) / "ocpp.json", s.borne_courant_max)
            await direct_.SERVEUR_OCPP.demarrer()
        except OSError as e:
            log.warning("Serveur OCPP non démarré (port %s) : %s", s.ocpp_port, e)
            direct_.SERVEUR_OCPP = None
    https = asyncio.create_task(_https_en_fond(app, s)) if s.https_port else None
    for tache, modeles in s.ia.resume().items():
        log.info("IA pour « %s » : %s", tache, " → ".join(modeles) or "aucune")
    yield
    if https:
        if "https" in etat:
            etat["https"].should_exit = True
        try:
            await asyncio.wait_for(https, 5)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            https.cancel()
    prechauffage.cancel()
    if publication:
        publication.cancel()
    if surveillance:
        surveillance.cancel()
    if flux:
        flux.cancel()
    if veille_tache:
        veille_tache.cancel()
    await ha.fermer()
    await llm.fermer()
    await localisation.fermer()
    await s.ia.fermer()
    if direct_.SERVEUR_OCPP:
        await direct_.SERVEUR_OCPP.arreter()
        direct_.SERVEUR_OCPP = None
    if "direct" in etat:
        await etat["direct"].fermer()
    if "mammouth" in etat:
        await etat["mammouth"].fermer()
    if "carte" in etat:
        await etat["carte"].fermer()


async def _https_en_fond(app_: FastAPI, s: cfg.Settings) -> None:
    """https de la maison sur HTTPS_PORT (certificat « Bêta maison ») : sans lui, pas de GPS dans Bêta Map."""
    try:
        _, certificat, cle = await asyncio.to_thread(https_local.preparer, Path(s.donnees) / "https", https_local.noms_voulus(s.https_noms))
        etat["https"] = https_local.serveur(app_, s.https_port, certificat, cle)
        log.info("https de la maison sur le port %s", s.https_port)
        await etat["https"].serve()
    except (SystemExit, OSError, ImportError, ValueError) as e:  # port pris, certificat illisible… Bêta continue en http
        log.warning("https non démarré (port %s) : %s", s.https_port, e)


STATIQUE = Path(__file__).parent / "static"

app = FastAPI(
    title="Bêta",
    description=(
        '<img src="/static/logo.png" width="120" alt="Logo de Bêta">\n\n'
        "L'assistant vocal de la maison. Depuis le réseau de la maison, pas besoin de jeton ; ailleurs, "
        "clique sur **Authorize** et colle ton `BETA_TOKEN`. Essaie `/v1/texte` avec par exemple "
        "`allume la lumière du salon`."
    ),
    lifespan=lifespan,
    docs_url=None,  # remplacée ci-dessous pour afficher le logo dans l'onglet
)
app.mount("/static", StaticFiles(directory=STATIQUE), name="static")


# Appli web d'une autre adresse (CORS) : les sites de BETA_CORS peuvent lire (GET, ex. /v1/nas) ; l'adresse d'appli
# d'une clé d'API (Bêta Nova…) peut aussi commander, avec sa clé. Les autres sites n'ont aucun en-tête CORS.
def _cles() -> cles_.Cles:
    if "cles" not in etat:
        etat["cles"] = cles_.Cles(Path(etat["settings"].donnees) / "cles_api.json")
    return etat["cles"]


@app.middleware("http")
async def cors_dynamique(request: Request, appel_suivant):
    origine = (request.headers.get("origin") or "").rstrip("/").lower()
    if not origine or "settings" not in etat:
        return await appel_suivant(request)
    des_cles = origine in _cles().origines() or origine in _cles_hub().origines()
    if not des_cles and origine not in {o.lower() for o in etat["settings"].cors_origines}:
        return await appel_suivant(request)
    entetes = {"Access-Control-Allow-Origin": origine, "Vary": "Origin", "Access-Control-Max-Age": "600",
               "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE" if des_cles else "GET",
               "Access-Control-Allow-Headers": "Authorization, Content-Type"}
    if request.method == "OPTIONS" and request.headers.get("access-control-request-method"):
        if request.headers.get("access-control-request-private-network") == "true":  # site public → adresse Tailscale
            entetes["Access-Control-Allow-Private-Network"] = "true"
        return Response(status_code=204, headers=entetes)
    reponse = await appel_suivant(request)
    for k, v in entetes.items():
        reponse.headers[k] = v
    return reponse


@app.middleware("http")
async def journal_des_cles(request: Request, appel_suivant):
    """Note chaque appel fait avec une clé d'API : qui (la clé), d'où, quoi, et la réponse."""
    reponse = await appel_suivant(request)
    cle = getattr(request.state, "cle", None)
    if cle:
        (_cles_hub() if getattr(request.state, "registre", "") == "hub" else _cles()).noter(cle["id"], getattr(request.state, "ip", ""), request.method, request.url.path, reponse.status_code)
    return reponse

statistiques = st.Statistiques()
_PAS_SUIVIS = (
    "/static", "/favicon.ico", "/v1/stats", "/v1/nas", "/v1/appairage", "/v1/tri/etat", "/v1/papiers", "/v1/maison/appareils",
    "/tableau", "/tri", "/home", "/nova", "/hub/api/f", "/hub/", "/v1/maison/etat", "/v1/maison/flux", "/v1/maison/image", "/v1/maison/plan3d", "/v1/maison/camera", "/v1/cameras", "/v1/android", "/v1/automatisations", "/v1/plex", "/v1/ponts", "/docs", "/openapi.json", "/dev", "/v1/direct",
)


@app.middleware("http")
async def suivre_utilisation(request: Request, appel_suivant):
    """Compte chaque appel de l'API : temps de réponse, statut, client, et ce que Bêta a fait."""
    if request.url.path == "/" or request.url.path.startswith(_PAS_SUIVIS):
        return await appel_suivant(request)
    infos: dict = {}
    st.demande_en_cours.set(infos)
    debut = time.monotonic()
    statut = 500
    try:
        reponse = await appel_suivant(request)
        statut = reponse.status_code
        return reponse
    finally:
        route = request.scope.get("route")
        statistiques.requete(
            request.method,
            getattr(route, "path", request.url.path),
            statut,
            (time.monotonic() - debut) * 1000,
            request.client.host if request.client else "?",
            infos,
        )


@app.get("/docs", include_in_schema=False)
async def docs():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url, title="Bêta", swagger_favicon_url="/static/favicon.png"
    )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(STATIQUE / "favicon.png")


_bearer = HTTPBearer(auto_error=False)


_ENTETES_PROXY = ("x-forwarded-for", "forwarded", "x-real-ip")


def reseau_local(request: Request) -> bool:
    """Vrai pour un appareil du réseau local (192.168.x.x, 10.x.x.x…) qui se connecte directement.
    Une requête relayée par un proxy (accès à distance) n'en fait jamais partie."""
    if not request.client or any(h in request.headers for h in _ENTETES_PROXY):
        return False
    try:
        ip = ipaddress.ip_address(request.client.host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback


def depuis_la_maison(request: Request) -> bool:
    """Réseau local, et l'accès sans jeton à la maison permis (BETA_LOCAL_LIBRE)."""
    return etat["settings"].acces_local_libre and reseau_local(request)


_garde = foyer_.Garde()


def _jeton_faux(ip: str, request: Request) -> None:
    if _garde.echec(ip):
        pause = "" if foyer_.Garde.locale(ip) else " Cette adresse est bloquée 15 minutes."
        _envoyer(veille_.Message(f"refus:{ip}", "🔒 Connexions refusées",
                                 f"{foyer_.Garde.ESSAIS} jetons faux en quelques minutes depuis {ip} ({request.url.path}).{pause} "
                                 "Si ce n'est pas un appareil à toi resté avec un ancien jeton ou une clé révoquée, change BETA_TOKEN.", niveau="attention"))


def verifier_jeton(request: Request, identifiants: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    """Pas de jeton à la maison ; hors du réseau local, le BETA_TOKEN est obligatoire.
    5 jetons faux en 10 min depuis une adresse d'Internet : 15 min de pause et une alerte (à la maison : l'alerte seulement)."""
    recu = identifiants.credentials if identifiants else ""
    if recu:
        ip = foyer_.ip_client(request.client.host if request.client else "", request.headers)
        attente = _garde.attente(ip)
        if attente:
            raise HTTPException(status_code=429, detail=f"Trop de jetons faux : réessaie dans {attente // 60 + 1} min",
                                headers={"Retry-After": str(attente)})
        if secrets.compare_digest(recu.encode(), etat["settings"].beta_token.encode()):
            return
        try:
            cle = _cles().resoudre(recu, ip)
        except cles_.CleEnPause as e:  # appel noté dans le journal de la clé, sans compter comme un jeton faux
            request.state.cle, request.state.ip = e.cle, ip
            raise HTTPException(status_code=423, detail=str(e)) from e
        if cle:  # clé d'API (Bêta Nova…) : ses droits, et jamais la gestion des clés
            request.state.cle, request.state.ip = cle, ip  # l'appel sera noté dans son journal (même refusé)
            if not cles_.autorise(cle, request.method):
                raise HTTPException(status_code=403, detail=f"La clé « {cle['nom']} » est en lecture seule")
            request.state.cle = cle
            return
        _jeton_faux(ip, request)
        raise HTTPException(status_code=401, detail="Jeton invalide")
    if not depuis_la_maison(request):
        raise HTTPException(status_code=401, detail="Jeton requis hors du réseau de la maison")


class Reponse(BaseModel):
    texte_reconnu: str
    reponse: str
    route: str
    duree_ms: int
    audio_wav_base64: str | None = None
    # Rempli quand route vaut identification_requise (-> /v1/identite) ou qui_requis (-> /v1/qui)
    demande_id: str | None = None


class Identite(BaseModel):
    demande_id: str
    personne: str = ""
    confiance: float = 0.0
    sans_voix: bool = False


class Empreintes(BaseModel):
    empreintes: list[list[float]]


@dataclass
class _Demande:
    texte: str
    piece: str | None
    expire: float


DUREE_DEMANDE = 60  # secondes pour regarder ou répondre à « C'est pour qui ? »
_demandes: dict[str, _Demande] = {}


class DemandeTexte(BaseModel):
    texte: str
    personne: str | None = None
    confiance: float = 1.0
    piece: str | None = None
    voix: bool = False
    mode: str | None = None  # page web : « discussion » ou « maison »


def _reprendre(demande_id: str) -> _Demande:
    demande = _demandes.pop(demande_id, None)
    if not demande or demande.expire < time.monotonic():
        raise HTTPException(status_code=404, detail="Demande inconnue ou expirée")
    return demande


async def _repondre(texte: str, voix: bool, debut: float, piece: str | None, **identite) -> Reponse:
    resultat = await etat["routeur"].traiter(texte, piece=piece, **identite)

    demande_id = None
    if resultat.route in (IDENTIFICATION_REQUISE, QUI_REQUIS):
        maintenant = time.monotonic()
        for ancien in [k for k, d in _demandes.items() if d.expire < maintenant]:
            del _demandes[ancien]
        demande_id = secrets.token_urlsafe(12)
        _demandes[demande_id] = _Demande(texte, piece, maintenant + DUREE_DEMANDE)
    log.info("[%s %s] « %s » -> %s : %s", piece, identite, texte, resultat.route, resultat.texte)
    infos = st.demande_en_cours.get()
    if infos is not None:
        infos.update(route=resultat.route, texte=texte)

    return Reponse(
        texte_reconnu=texte,
        reponse=resultat.texte,
        route=resultat.route,
        duree_ms=int((time.monotonic() - debut) * 1000),
        audio_wav_base64=await _voix(resultat.texte) if voix else None,
        demande_id=demande_id,
    )


async def _voix(texte: str) -> str | None:
    """La réponse lue par Piper, en WAV base64 (None si Piper ne répond pas)."""
    s: cfg.Settings = etat["settings"]
    try:
        return base64.b64encode(await synthetiser(s.piper_host, s.piper_port, texte, s.piper_voix)).decode()
    except OSError:
        log.exception("Piper injoignable, réponse sans voix")
        return None


async def _transcrire(audio: UploadFile) -> str:
    s: cfg.Settings = etat["settings"]
    try:
        return await transcrire(s.whisper_host, s.whisper_port, await audio.read(), s.langue)
    except ErreurAudio as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except OSError as e:
        raise HTTPException(status_code=503, detail="Whisper injoignable") from e


@app.post("/v1/commande", response_model=Reponse, dependencies=[Depends(verifier_jeton)])
async def commande(
    audio: UploadFile = File(..., description="WAV 16 kHz mono 16 bits"),
    personne: str = Form(""),
    confiance: float = Form(0.0),
    piece: str = Form("", description="Pièce de la tablette, pour savoir qui est à cet étage"),
    # Un booléen absent d'un formulaire vaut False (comme une case décochée), d'où le « sans_ »
    sans_voix: bool = Form(False),
):
    """Appelé par la tablette après « Hey Bêta », sans caméra. Si la demande est personnelle et que
    personne d'autre n'est à l'étage, Bêta sait déjà qui parle ; sinon la réponse vaut
    `identification_requise`."""
    debut = time.monotonic()
    texte = await _transcrire(audio)
    return await _repondre(
        texte, not sans_voix, debut, piece or None, personne=personne or None, confiance=confiance, etape=INITIALE
    )


@app.post("/v1/identite", response_model=Reponse, dependencies=[Depends(verifier_jeton)])
async def identite(demande: Identite):
    """La tablette a regardé qui parle : on reprend la demande mise de côté, sans la redemander."""
    d = _reprendre(demande.demande_id)
    return await _repondre(
        d.texte, not demande.sans_voix, time.monotonic(), d.piece,
        personne=demande.personne or None, confiance=demande.confiance, etape=APRES_CAMERA,
    )


@app.post("/v1/qui", response_model=Reponse, dependencies=[Depends(verifier_jeton)])
async def qui(
    audio: UploadFile = File(..., description="La réponse à « C'est pour qui ? »"),
    demande_id: str = Form(...),
    sans_voix: bool = Form(False),
):
    """Réponse à « C'est pour qui ? » : on cherche un prénom connu dans la phrase."""
    debut = time.monotonic()
    d = _reprendre(demande_id)
    nom = prenom_dans(await _transcrire(audio), etat["settings"])
    if not nom:
        message = "Je ne connais pas ce prénom."
        return Reponse(
            texte_reconnu=d.texte,
            reponse=message,
            route="refus",
            duree_ms=int((time.monotonic() - debut) * 1000),
            audio_wav_base64=None if sans_voix else await _voix(message),
        )
    return await _repondre(d.texte, not sans_voix, debut, d.piece, personne=nom, niveau=cfg.DECLARATION)


@app.post("/v1/visages/{nom}", dependencies=[Depends(verifier_jeton)])
async def envoyer_visages(nom: str, donnees: Empreintes):
    """La tablette partage les visages enregistrés avec le service de présence (caméras)."""
    s: cfg.Settings = etat["settings"]
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                f"{s.presence_url}/visages/{nom}",
                headers={"Authorization": f"Bearer {s.beta_token}"},
                json=donnees.model_dump(),
            )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Service de présence injoignable") from e
    if r.status_code != 200:
        raise HTTPException(status_code=r.status_code, detail=r.text)
    return r.json()


@app.post("/v1/texte", response_model=Reponse, dependencies=[Depends(verifier_jeton)])
async def texte(demande: DemandeTexte):
    """Même chose sans audio : pratique pour tester depuis un navigateur ou un terminal."""
    return await _repondre(
        demande.texte, demande.voix, time.monotonic(), demande.piece,
        personne=demande.personne, confiance=demande.confiance, mode=demande.mode,
    )


_services_cache: dict = {"instant": 0.0, "valeur": {}}


async def _services() -> dict:
    # Au plus un tour de vérification toutes les 5 secondes, même avec plusieurs écrans ouverts
    if time.monotonic() - _services_cache["instant"] > 5:
        _services_cache["valeur"] = await st.etat_services(etat["settings"])
        _services_cache["instant"] = time.monotonic()
    return _services_cache["valeur"]


@app.get("/v1/stats", dependencies=[Depends(verifier_jeton)])
async def stats(format: str = "json"):
    """Utilisation de l'API en temps réel. `?format=texte` pour un affichage dans le terminal."""
    instantane, services = statistiques.instantane(), await _services()
    if format == "texte":
        return PlainTextResponse(st.en_texte(instantane, services))
    return {"services": services, **instantane}


@app.get("/v1/appairage", dependencies=[Depends(verifier_jeton)])
async def appairage(request: Request, piece: str = ""):
    """QR code à scanner avec la tablette : adresse de Bêta telle que vue par ce navigateur + jeton."""
    from .installation import lien_appairage, qr_svg  # chargé seulement à l'usage

    lien = lien_appairage(str(request.base_url), etat["settings"].beta_token, piece)
    return Response(qr_svg(lien), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


def verifier_lecture(request: Request, identifiants: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    """Accepte le jeton principal ou le jeton de lecture seule (BETA_LECTURE_TOKEN), ou la maison."""
    recu = (identifiants.credentials if identifiants else "").encode()
    s: cfg.Settings = etat["settings"]
    if not recu and depuis_la_maison(request):
        return
    autorises = [t for t in (s.beta_token, s.lecture_token) if t]
    if any(secrets.compare_digest(recu, t.encode()) for t in autorises):
        return
    try:
        if not _cles().resoudre(recu.decode(errors="ignore")):
            raise HTTPException(status_code=401, detail="Jeton invalide")
    except cles_.CleEnPause as e:
        raise HTTPException(status_code=423, detail=str(e)) from e


_nas_cache: dict = {"instant": 0.0, "valeur": None}


async def _etat_nas() -> dict:
    if _nas_cache["valeur"] is None or time.monotonic() - _nas_cache["instant"] > 5:
        _nas_cache["valeur"] = await nas.etat_complet(etat["settings"], statistiques, await _services())
        _nas_cache["instant"] = time.monotonic()
    return _nas_cache["valeur"]


@app.get("/v1/nas", dependencies=[Depends(verifier_lecture)])
async def infos_nas():
    """Tout l'état du NAS pour un site : système, IA, services, utilisation de l'API.
    Aucune donnée personnelle. Accessible avec le jeton de lecture seule."""
    return await _etat_nas()


async def _publier_en_boucle() -> None:
    """Envoie l'état du NAS au site (PUBLICATION_URL) : le NAS n'a rien à ouvrir sur Internet."""
    s: cfg.Settings = etat["settings"]
    entetes = {"Authorization": f"Bearer {s.publication_jeton}"} if s.publication_jeton else {}
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            try:
                r = await client.post(s.publication_url, json=await _etat_nas(), headers=entetes)
                if r.status_code >= 400:
                    log.warning("Le site refuse les infos du NAS (%s)", r.status_code)
            except httpx.HTTPError as e:
                log.warning("Envoi des infos du NAS impossible : %s", e)
            await asyncio.sleep(s.publication_intervalle)


@app.get("/tableau", include_in_schema=False)
async def tableau():
    """Tableau de bord détaillé : interroge /v1/stats toutes les 2 secondes."""
    return HTMLResponse((STATIQUE / "tableau.html").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- Page d'accueil (http://IP_DU_NAS:8800)

APPAREILS_PILOTABLES = ["light", "switch", "cover", "fan", "media_player", "scene", "input_boolean"]


class Bascule(BaseModel):
    entite: str


@app.get("/", include_in_schema=False)
async def accueil():
    return HTMLResponse((STATIQUE / "accueil.html").read_text(encoding="utf-8"))


@app.get("/v1/maison/appareils", dependencies=[Depends(verifier_jeton)])
async def appareils_maison():
    """Lumières, prises, volets… avec leur état et leur pièce (les serrures n'y sont jamais)."""
    try:
        return await etat["routeur"].ha.etats(APPAREILS_PILOTABLES)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant injoignable") from e


@app.post("/v1/maison/basculer", dependencies=[Depends(verifier_jeton)])
async def basculer(demande: Bascule):
    if demande.entite.split(".", 1)[0] not in APPAREILS_PILOTABLES:
        raise HTTPException(status_code=400, detail="Appareil non pilotable depuis la page")
    try:
        await etat["routeur"].ha.basculer(demande.entite)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant a refusé") from e
    return {"ok": True}


# ---------------------------------------------------------------- Papiers (Paperasse de Bêta Tool)
# Le tri des documents est fait par Paperasse (Bêta Hub › Paperasse, servi par Bêta Tool) : Bêta affiche seulement son état.

@app.get("/v1/papiers", dependencies=[Depends(verifier_jeton)])
@app.get("/v1/tri/etat", dependencies=[Depends(verifier_jeton)], include_in_schema=False)  # ancienne adresse
async def etat_papiers():
    """Paperasse : papiers trouvés sur le NAS, à valider, à payer bientôt (None si Bêta Tool n'est pas relié)."""
    s: cfg.Settings = etat["settings"]
    if not s.beta_tool_jeton:
        return {"paperasse": None}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(f"{s.beta_tool_url}/api/v1/paperasse", headers={"Authorization": f"Bearer {s.beta_tool_jeton}"})
            r.raise_for_status()
            return {"paperasse": r.json()}
    except (httpx.HTTPError, ValueError):
        return {"paperasse": None}


@app.get("/tri", include_in_schema=False)
@app.get("/tri/", include_in_schema=False)
async def page_tri(request: Request):
    """Ancienne page du tri : renvoie vers Bêta Hub › Paperasse › Sur le NAS."""
    return RedirectResponse("/hub/#outil/paperasse/nas")


# ---------------------------------------------------------------- Bêta home (http://IP_DU_NAS:8800/home/)
# La maison avec le design de Bêta home, par la connexion Home Assistant de Bêta, et Alexa (pont Matter).

class ActionMaison(BaseModel):
    entite: str
    action: str
    valeur: float | None = None
    option: str | None = None  # mode de clim, source de la télé, programme…


class ChoixPont(BaseModel):
    entite: str
    pour: str = "alexa"  # « alexa » ou « homekit »
    visible: bool


class CommandePont(BaseModel):
    key: str
    patch: dict
    pour: str = "alexa"


_maison_cache: dict = {"instant": 0.0, "valeur": None, "index": {}}
# Temps réel : Bêta suit les changements d'état de Home Assistant (WebSocket) et les relaie aux pages ouvertes.
# Tant que le flux est vivant, l'état gardé en mémoire est tenu à jour : pas besoin de tout relire.
_flux: dict = {"vivant": False, "abonnes": set()}


def _duree_cache() -> float:
    return 60.0 if _flux["vivant"] else 1.0


async def _maison_brute(fraiche: bool = False) -> dict:
    """État de la maison : tenu à jour en direct par le flux, sinon gardé 1 seconde (le pont Alexa et les
    écrans interrogent souvent)."""
    if fraiche or _maison_cache["valeur"] is None or time.monotonic() - _maison_cache["instant"] > _duree_cache():
        try:
            valeur = await etat["routeur"].ha.maison(etat["settings"].voiture_motif)
        except httpx.HTTPStatusError as e:
            log.warning("Home Assistant refuse la lecture de la maison : %s %s", e.response.status_code, e.response.text[:300])
            detail = ("Home Assistant refuse le jeton de Bêta (HA_TOKEN) : crée un nouveau jeton longue durée"
                      if e.response.status_code in (401, 403) else f"Home Assistant a répondu {e.response.status_code}")
            raise HTTPException(status_code=503, detail=detail) from e
        except httpx.HTTPError as e:
            log.warning("Home Assistant injoignable pour la page Domotique : %s", e)
            raise HTTPException(status_code=503, detail=f"Home Assistant injoignable ({etat['settings'].ha_url})") from e
        index = {a["id"]: a for a in valeur.get("appareils", [])}
        index.update({p["id"]: p for p in valeur.get("personnes", [])})
        index.update({v["id"]: v for v in valeur.get("voiture", [])})
        _maison_cache.update(valeur=valeur, index=index, instant=time.monotonic())
        _verifier_borne()
    return _maison_cache["valeur"]


# ---------------------------------------------------------------- modes (saison, vacances) et veille
def _modes() -> modes_.Modes:
    if "modes" not in etat:
        s: cfg.Settings = etat["settings"]
        etat["modes"] = modes_.Modes(Path(s.donnees) / "modes.json", s.saison, s.charge_mode)
    return etat["modes"]


def _pilote() -> pilotage_.Pilote:
    if "pilote" not in etat:
        s: cfg.Settings = etat["settings"]
        etat["pilote"] = pilotage_.Pilote(s.borne_courant_max, s.charge_cible, s.solaire_tolerance)
    return etat["pilote"]


async def _piloter_charge(appareils: list[dict], b: dict | None, batterie: float | None, mode: str) -> None:
    """Mode de charge (malin, soleil, heures creuses) : lancer, arrêter, régler le courant de la borne."""
    _veille().fin_au_debranchement = mode != "normal"
    plafond = int(b["courant_max"]) if b and _veille().ralentie and b.get("courant_max") else None  # le délestage a la priorité
    actions, avis = _pilote().decider(mode, b, veille_.puissance_reseau(appareils, etat["settings"].compteur_general),
                                      _tarif().creuse(datetime.now()), batterie, (b or {}).get("demande"), plafond=plafond)
    appels = []
    for quoi, valeur in actions:
        if quoi == "courant":
            appels.append(("number", "set_value", {"entity_id": b["entites"]["courant"], "value": valeur}))
        else:
            appels.append(("switch", "turn_on" if valeur else "turn_off", {"entity_id": b["entites"]["controle"]}))
    await _services_ha(appels)
    if avis:
        _envoyer(veille_.Message("pilotage", avis.titre, avis.message))


def _veille() -> veille_.Veille:
    if "veille" not in etat:
        s: cfg.Settings = etat["settings"]
        etat["veille"] = veille_.Veille(Path(s.donnees) / "charges.json", s.abonnement_kva, s.borne_courant_max, s.prix_kwh,
                                        s.presence_cameras, s.rappel_charge_heure, s.coucher_heure or "99:99",
                                        s.rappel_charge_seuil, s.voiture_trajet)
        etat["veille"].tarif = _tarif()
        etat["veille"].elec = _electricite()
    return etat["veille"]


def _electricite() -> electricite_.Electricite:
    if "electricite" not in etat:
        s: cfg.Settings = etat["settings"]
        etat["electricite"] = electricite_.Electricite.charger(Path(s.donnees) / "electricite.json", s.abonnement_kva)
    return etat["electricite"]


def _puissances(appareils: list[dict]) -> list[dict]:
    """Puissance actuelle de chaque appareil mesuré (W), pour dire qui tire le plus."""
    _, puissances = energie_.capteurs(appareils, general=etat["settings"].compteur_general)
    out = []
    for p in puissances:
        v = veille_._nombre(p.get("etat"))
        if v is not None:
            out.append({"id": p["id"], "nom": p.get("nom", p["id"]), "watts": round(v * p["facteur"]), "general": p["general"]})
    return out


def _envoyer(m: veille_.Message | None) -> None:
    if not m:
        return
    log.info("Veille : %s : %s", m.titre, m.message.replace("\n", " · "))
    message, ouvrir = m.message, None
    if m.ouvrir:
        ouvrir = _liens_applis().get(m.ouvrir)
        message += f"\n📱 {_refus_tablette(m.ouvrir)}"
    notifications.envoyer(m.titre, message, niveau=m.niveau, boutons=m.boutons or None, camera=m.camera, ouvrir=ouvrir)


def _refus_saison(entite: str, service: str, donnees: dict) -> None:
    """La saison (été / hiver) interdit-elle cette commande ? ActionRefusee si oui."""
    appareil = _maison_cache["index"].get(entite) if _maison_cache["valeur"] is not None else None
    raison = modes_.refus_saison(_modes().saison(), appareil or {"id": entite, "etat": "off"}, service, donnees)
    if raison:
        raise maison.ActionRefusee(raison)


async def _services_ha(appels: list[tuple[str, str, dict]]) -> None:
    for domaine, service, donnees in appels:
        try:
            await etat["routeur"].ha.service(domaine, service, donnees)
        except httpx.HTTPError as e:
            log.info("Appel %s.%s refusé : %s", domaine, service, e)


_widget_outil: dict = {"valeur": None, "instant": 0.0}


async def _outil_du_jour() -> dict:
    """Le widget de Bêta Tool (rendez-vous du jour, colis attendus), gardé 10 minutes."""
    if time.monotonic() - _widget_outil["instant"] > 600:
        s: cfg.Settings = etat["settings"]
        _widget_outil.update(valeur=await resume_.lire_beta_tool(s.beta_tool_url, s.beta_tool_jeton) or {}, instant=time.monotonic())
    return _widget_outil["valeur"] or {}


def _bouton_alarme() -> dict | None:
    """Le bouton Android appris « Activer l'alarme », s'il existe."""
    try:
        return next((r for r in _android().raccourcis if r.get("activation") and r.get("categorie") == "alarme"), None)
    except Exception:  # noqa: BLE001
        return None


async def _detection(capteur: dict) -> None:
    """Un capteur de caméra (personne, mouvement, colis) ou la sonnette vient de se déclencher."""
    donnees = await _maison_brute()
    appareils = donnees.get("appareils", [])
    camera = veille_.camera_de(capteur, appareils, maison.groupes(appareils, donnees.get("appareils_ha", {}), True))
    piece = (camera or capteur).get("piece_id")
    colis = 0
    if veille_.genre_detection(capteur) in ("sonnette", "personne"):
        colis = int((await _outil_du_jour()).get("parcels") or 0)
    m = _veille().detection(capteur, camera, donnees.get("personnes", []), colis,
                            any(a["id"].startswith("light.") and a.get("piece_id") == piece for a in appareils) if piece else False)
    if m and veille_.genre_detection(capteur) in ("sonnette", "colis") and camera:
        _diffuser({"sonnette": camera["id"]})  # la tablette murale affiche la caméra de la porte
    _envoyer(m)


_TACHES: set[asyncio.Task] = set()  # référence gardée : sinon une tâche en cours peut être effacée par le ramasse-miettes


def _tache(coro, quoi: str = "Veille") -> asyncio.Task:
    t = asyncio.get_running_loop().create_task(coro)
    _TACHES.add(t)

    def fin(t: asyncio.Task) -> None:
        _TACHES.discard(t)
        if not t.cancelled() and t.exception():
            log.info("%s : %s", quoi, t.exception())
    t.add_done_callback(fin)
    return t


async def _veille_en_boucle() -> None:
    """Toutes les 30 secondes : borne (délestage, fin de charge), voiture, rappels, coucher, vacances."""
    await asyncio.sleep(20)
    while True:
        try:
            await _veiller()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.info("Veille : %s", e)
        await asyncio.sleep(30)


async def _veiller(maintenant: datetime | None = None) -> None:
    """Un tour de veille. Chaque étape est isolée : une erreur (capteur bizarre, Home Assistant qui refuse un appel)
    n'empêche plus les suivantes (coucher, vacances, routines…) de tourner."""
    donnees = await _maison_brute()
    appareils, personnes = donnees.get("appareils", []), donnees.get("personnes", [])
    v = maison.voiture(donnees.get("voiture", []), etat["settings"].voiture_nom)
    b, w, modes = _borne(), _veille(), _modes()
    batterie = veille_._nombre(((v or {}).get("champs", {}).get("batterie") or {}).get("etat"))
    puissances: list[dict] | None = None

    def mesures() -> list[dict]:  # calculées une seule fois par tour, et seulement si une étape en a besoin
        nonlocal puissances
        if puissances is None:
            puissances = _puissances(appareils)
        return puissances

    async def piloter():
        await _piloter_charge(appareils, b, batterie, modes.charge)

    async def borne_et_abonnement():
        generale = veille_.puissance_generale(appareils, etat["settings"].compteur_general)
        elec = _electricite()
        elec.noter(generale)
        alerte = elec.alerte(generale, mesures() if generale is not None else None)
        if alerte:
            _envoyer(veille_.Message("abonnement", *alerte, niveau="attention"))
        # au soleil, le courant suit déjà le surplus : le délestage le remonterait à contretemps
        courant, message = (None, None) if _pilote().phase == "soleil" else w.delestage(generale, b)
        if courant is not None and b:
            await _services_ha([("number", "set_value", {"entity_id": b["entites"]["courant"], "value": courant})])
        _envoyer(message)
        _envoyer(w.suivre_charge(b, batterie))

    async def voiture_et_soir():
        _envoyer(w.voiture_verrou(v, personnes, maintenant))
        _envoyer(w.rappel_charge(v, b, modes.vacances, maintenant))
        if w._a_l_heure(w.heure_coucher, maintenant or datetime.now()):  # les puissances ne servent qu'à l'heure du coucher
            _envoyer(w.coucher(appareils, v, b, _bouton_alarme(), maintenant, puissances=mesures()))

    async def prechauffage():
        if v and (v.get("champs") or {}).get("demarrage"):
            outil = await _outil_du_jour()
            _envoyer(w.prechauffage(v, outil.get("events") or [], veille_._nombre((donnees.get("meteo") or {}).get("temperature")),
                                    modes.saison(maintenant), modes.vacances, maintenant))

    async def vacances():
        if modes.vacances:
            await _services_ha(modes.simulation(appareils, maintenant))
            _envoyer(w.resume_vacances(appareils, personnes, (_energie_cache.get("valeur") or {}).get("resume", {}).get("aujourdhui"), maintenant))

    async def routines():
        await _routines_veille(donnees, appareils, personnes, maintenant, mesures)

    async def quotidien():
        await _quotidien_veille(donnees, appareils, personnes, v, maintenant)

    async def foyer():
        await _foyer_veille(appareils, personnes, maintenant)

    for etape in (piloter, borne_et_abonnement, voiture_et_soir, prechauffage, vacances, routines, quotidien, foyer):
        try:
            await etape()
        except Exception as e:  # noqa: BLE001
            log.info("Veille (%s) : %s", etape.__name__, e)


# ---------------------------------------------------------------- routines : appareils oubliés, volets, rapport du mois
def _routines() -> routines_.Routines:
    if "routines" not in etat:
        etat["routines"] = routines_.Routines.charger(Path(etat["settings"].donnees) / "routines.json")
    return etat["routines"]


async def _routines_veille(donnees: dict, appareils: list[dict], personnes: list[dict], maintenant: datetime | None = None,
                           mesures=None) -> None:
    r = _routines()
    for o in r.oublis(mesures() if mesures else _puissances(appareils), appareils, veille_.maison_vide(personnes), maintenant.timestamp() if maintenant else None):
        boutons = []
        if o["interrupteur"]:
            r.coupables.add(o["interrupteur"])
            boutons.append({"id": f"couper:{o['interrupteur']}", "titre": "⏻ Couper"})
        quand = "alors que personne n'est à la maison" if o["vide"] else "à cette heure-ci"
        _envoyer(veille_.Message(f"oubli:{o['id']}", f"🔥 {o['nom']} encore allumé",
                                 f"{o['nom']} tire {o['watts']} W depuis {o['minutes']} min, {quand}.", boutons, niveau="attention"))
    dom = donnees.get("domicile") or {}
    appels, phrases = r.volets(appareils, dom.get("lat"), dom.get("lon"), veille_._nombre((donnees.get("meteo") or {}).get("temperature")),
                               _modes().saison(maintenant), maintenant)
    if appels:
        await _services_ha(appels)
        _envoyer(veille_.Message("volets", "🪟 Volets selon le soleil", "\n".join(phrases)))
    await _rapport_mensuel(appareils, maintenant)


async def _rapport_mensuel(appareils: list[dict], maintenant: datetime | None = None, forcer: bool = False) -> str | None:
    """Le 1er du mois à partir de 9 h : le bilan du mois écoulé (consommation, coût, recharges, pic, heures creuses)."""
    r, quand = _routines(), maintenant or datetime.now()
    debut_mois = quand.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    fin_avant = debut_mois - timedelta(days=1)
    mois = fin_avant.strftime("%Y-%m")
    if not forcer:
        if not r.reglages.rapport_mois or quand.day != 1 or quand.hour < 9 or r.dernier_rapport == mois:
            return None
        r.dernier_rapport = mois
        r.enregistrer()
    debut_avant = (fin_avant.replace(day=1) - timedelta(days=1)).replace(day=1)
    conso = conso_avant = None
    try:
        capteurs, _ = energie_.capteurs(appareils, tous=True, general=etat["settings"].compteur_general)
        stats = await etat["routeur"].ha.statistiques([c["id"] for c in capteurs], debut_avant.astimezone().isoformat(),
                                                      "hour" if _tarif().mode == "hphc" else "day")
        conso = energie_.bilan(appareils, stats, _tarif(), fin_avant.date().isoformat(), etat["settings"].compteur_general)["resume"]["mois"]
        dernier_avant = (fin_avant.replace(day=1) - timedelta(days=1)).date().isoformat()
        conso_avant = energie_.bilan(appareils, stats, _tarif(), dernier_avant, etat["settings"].compteur_general)["resume"]["mois"]
    except Exception as e:  # noqa: BLE001
        log.info("Rapport du mois : statistiques indisponibles (%s)", e)
    charges = [c for c in _veille().charges if datetime.fromtimestamp(c["fin"]).strftime("%Y-%m") == mois]
    elec = _electricite()
    pics = [(j, p) for j, p in elec.pics.items() if j.startswith(mois)]
    pic = max(({"jour": j, "w": p["w"]} for j, p in pics), key=lambda p: p["w"], default=None)
    texte = routines_.rapport_du_mois(mois, conso if conso and conso.get("kwh") else None, conso_avant, charges, pic,
                                      elec.reglages.kva or 0, _tarif().mode == "hphc")
    if not forcer:
        _envoyer(veille_.Message("rapport_mois", "📊 Le mois à la maison", texte))
    return texte


# ---------------------------------------------------------------- borne de recharge (OCPP) : accord avant la charge
_charges = borne_.Demandes()
ETIQUETTE_BORNE = "beta-borne"


def _borne() -> dict | None:
    valeur = _maison_cache["valeur"]
    if not valeur:
        return None
    b = borne_.borne(valeur.get("appareils", []), etat["settings"].borne_motif)
    return b and b | {"demande": _charges.actuelle()}


def _verifier_borne() -> None:
    """Statut de la borne relu : voiture branchée (ou charge démarrée sans accord) → demande Accepter / Refuser."""
    b = _borne()
    if not b:
        return
    valeur = _maison_cache["valeur"] or {}
    v = maison.voiture(valeur.get("voiture", []), etat["settings"].voiture_nom)
    _envoyer(_veille().suivre_charge(b, veille_._nombre(((v or {}).get("champs", {}).get("batterie") or {}).get("etat"))))
    d = _charges.observer(b["statut"])
    if d and etat["settings"].borne_demander:
        titre = "🔌 Voiture branchée" if d["raison"] == "branchee" else "🔌 Charge démarrée"
        message = ("Accepter la charge sur la borne ?" if d["raison"] == "branchee"
                   else "La borne a démarré une charge sans accord. Laisser charger ? « Refuser » l'arrête.")
        notifications.envoyer(titre, message, boutons=[{"id": f"charge:oui:{d['id']}", "titre": "✅ Accepter"},
                                                       {"id": f"charge:non:{d['id']}", "titre": "❌ Refuser"}],
                              etiquette=ETIQUETTE_BORNE)
        log.info("Borne : demande d'accord envoyée (%s)", d["raison"])
    _diffuser({"borne": _borne()})


async def _commander_borne(accepter: bool) -> str:
    b = _borne()
    try:
        cmd = borne_.commande(b, accepter)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if cmd:
        await etat["routeur"].ha.service(*cmd)
    return ("Charge lancée" if cmd else "La voiture charge déjà") if accepter else ("Charge arrêtée" if cmd else "Pas de charge en cours")


# Alarme et voiture n'y sont pas : elles ne se commandent que sur la tablette de la maison (exiger_tablette).
BOUTONS = re.compile(r"^(charge:(oui|non):[0-9a-f]{8}|lumieres:allumer:[a-z0-9_]{1,60}|lumieres:eteindre:tout|"
                     r"camera:taire:camera\.[a-z0-9_]{1,80}|couper:switch\.[a-z0-9_]{1,80}|rappel:(fait|1h):[0-9a-f]{10}|arrosage:(arroser|sauter)|"
                     r"vigilance:volets|ecran:couper)$")
SENSIBLES = re.compile(r"^(voiture:|alarme:|android:)")


async def action_bouton(ident: str, par: str = "") -> str:
    """Un bouton de notification touché (Discord, appli Home Assistant, page) : charge, lumières, caméra.
    Jamais l'alarme ni la voiture : seulement sur la tablette de la maison, avec le code."""
    if SENSIBLES.match(ident or ""):
        raise HTTPException(status_code=403, detail="🔒 " + _refus_tablette("alarme" if ident.startswith("alarme") else "voiture"))
    if not BOUTONS.match(ident or ""):
        raise HTTPException(status_code=404, detail="Bouton inconnu")
    if ident.startswith(("rappel:", "arrosage:")):
        return await _bouton_quotidien(ident, par)
    if ident in ("vigilance:volets", "ecran:couper"):
        return await _bouton_foyer(ident, par)
    if not ident.startswith("charge:"):
        return await _autre_bouton(ident, par)
    m = borne_.BOUTON.match(ident)
    accepter = m.group(1) == "oui"
    try:
        _charges.decider(m.group(2), accepter, par)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    notifications.effacer(ETIQUETTE_BORNE)
    mode = _modes().charge
    try:
        if accepter and mode != "normal":  # c'est le mode de charge qui choisit le moment
            texte = {"malin": "elle démarrera au soleil ou en heures creuses", "solaire": "elle démarrera au prochain surplus des panneaux",
                     "creuses": "elle démarrera en heures creuses"}[mode]
        else:
            texte = await _commander_borne(accepter)
    finally:
        _diffuser({"borne": _borne()})
    log.info("Borne : charge %s par %s", "acceptée" if accepter else "refusée", par or "?")
    return f"{'✅ Charge acceptée' if accepter else '❌ Charge refusée'}{' par ' + par if par else ''} : {texte.lower()}."


async def _autre_bouton(ident: str, par: str) -> str:
    ha = etat["routeur"].ha
    donnees = await _maison_brute()
    appareils = donnees.get("appareils", [])
    try:
        if ident.startswith("lumieres:allumer:"):
            piece = ident.rsplit(":", 1)[1]
            ids = [a["id"] for a in appareils if a["id"].startswith("light.") and a.get("piece_id") == piece]
            if not ids:
                return "Pas de lumière dans cette pièce."
            await ha.service("light", "turn_on", {"entity_id": ids})
            return f"💡 {len(ids)} lumière{'s' if len(ids) > 1 else ''} allumée{'s' if len(ids) > 1 else ''}."
        if ident == "lumieres:eteindre:tout":
            ids = [a["id"] for a in appareils if a["id"].startswith("light.") and a.get("etat") == "on"]
            if ids:
                await ha.service("light", "turn_off", {"entity_id": ids})
            return f"💡 {len(ids)} lumière{'s' if len(ids) > 1 else ''} éteinte{'s' if len(ids) > 1 else ''}."
        if ident.startswith("couper:"):
            prise = ident.removeprefix("couper:")
            if prise not in _routines().coupables:  # seulement la prise d'un appareil oublié signalé par Bêta
                raise HTTPException(status_code=403, detail="Cette prise n'a pas été signalée comme oubliée.")
            await ha.service("switch", "turn_off", {"entity_id": prise})
            _routines().coupables.discard(prise)
            nom = next((a.get("nom", prise) for a in appareils if a["id"] == prise), prise)
            return f"⏻ {nom} coupé."
        if ident.startswith("camera:taire:"):
            _veille().taire(ident.removeprefix("camera:taire:"), 60)
            return "🔕 Plus de message de cette caméra pendant 1 h."
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant a refusé") from e
    finally:
        log.info("Bouton %s touché par %s", ident, par or "?")
    raise HTTPException(status_code=404, detail="Bouton inconnu")


def _action_ha(ident: str) -> None:
    if BOUTONS.match(ident):
        _tache(action_bouton(ident, "l'appli Home Assistant"), "Bouton de notification")


def _diffuser(message: dict) -> None:
    for file in list(_flux["abonnes"]):
        try:
            file.put_nowait(message)
        except asyncio.QueueFull:  # page trop lente : elle rechargera tout
            pass


def _changement(nouveau: dict | None) -> None:
    """Un état a changé dans Home Assistant : mise à jour de la mémoire et des pages ouvertes."""
    if nouveau is None or nouveau.get("supprime"):  # pièces, appareils ou entités changés
        _maison_cache["valeur"] = None
        return _diffuser({"recharger": True})
    eid = nouveau.get("entity_id") or ""
    attr = nouveau.get("attributes") or {}
    domaine = eid.split(".", 1)[0]
    valeur = _maison_cache["valeur"]
    if valeur is None:
        return
    connu = _maison_cache["index"].get(eid)
    if domaine == "weather" and valeur.get("meteo") and valeur["meteo"].get("id") == eid:
        valeur["meteo"].update(etat=nouveau.get("state"), temperature=attr.get("temperature"), humidite=attr.get("humidity"),
                               vent=attr.get("wind_speed"))
        return _diffuser({"meteo": valeur["meteo"]})
    if connu is None:
        if domaine in maison_ha_domaines() and etat["settings"].voiture_motif.lower() not in eid:
            _maison_cache["instant"] = 0.0  # nouvelle entité : relue au prochain affichage
            _diffuser({"recharger": True})
        return
    ancien, connu["etat"] = connu.get("etat"), nouveau.get("state")
    if ancien != connu["etat"] and domaine in ("binary_sensor", "event") and "attr" in connu:
        connu["attr"] = attributs_utiles(attr)
        declenche = connu["etat"] == "on" if domaine == "binary_sensor" else connu["etat"] not in ("unavailable", "unknown", None)
        if declenche and veille_.genre_detection(connu) and ancien not in (None, "unavailable", "unknown"):
            _tache(_detection(dict(connu)))
    if domaine in ("sensor", "switch", "number") and re.search(etat["settings"].borne_motif or borne_.MOTIF, eid, re.IGNORECASE):
        connu["attr"] = attributs_utiles(attr)
        _verifier_borne()
    if domaine == "person":
        connu.update(lat=attr.get("latitude"), lon=attr.get("longitude"), precision=attr.get("gps_accuracy"))
        return _diffuser({"personne": connu})
    if "attr" in connu:
        connu["attr"] = attributs_utiles(attr)
        return _diffuser({"id": eid, "etat": connu["etat"], "attr": connu["attr"]})
    connu.update(unite=attr.get("unit_of_measurement"), lat=attr.get("latitude"), lon=attr.get("longitude"))
    _diffuser({"voiture": True})


def maison_ha_domaines() -> list[str]:
    from .homeassistant import DOMAINES_MAISON
    return DOMAINES_MAISON


async def _flux_en_boucle() -> None:
    """Suit Home Assistant en direct ; se reconnecte tout seul (2 s, puis de plus en plus espacé)."""
    attente = 2.0

    def pret() -> None:
        nonlocal attente
        _flux["vivant"], attente = True, 2.0
        _maison_cache["instant"] = 0.0  # relire une fois tout, puis suivre les changements
        _diffuser({"vivant": True, "recharger": True})
        log.info("Bêta home : changements de Home Assistant suivis en direct")

    while True:
        try:
            await etat["routeur"].ha.suivre(_changement, pret, _action_ha)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — Home Assistant redémarre, réseau coupé…
            log.info("Flux de Home Assistant coupé (%s) : nouvel essai dans %.0f s", e, attente)
        if _flux["vivant"]:
            _flux["vivant"] = False
            _diffuser({"vivant": False})
        await asyncio.sleep(attente)
        attente = min(60.0, attente * 2)


def _partage() -> maison.Partage:
    if "partage" not in etat:
        etat["partage"] = maison.Partage(Path(etat["settings"].donnees) / "alexa.json")
    return etat["partage"]


def _favoris() -> maison.Favoris:
    if "favoris" not in etat:
        etat["favoris"] = maison.Favoris(Path(etat["settings"].donnees) / "ma_position.json")
    return etat["favoris"]


def _plex() -> plex_.Plex:
    if "plex" not in etat:
        s: cfg.Settings = etat["settings"]
        etat["plex"] = plex_.Plex(s.plex_url, s.plex_token)
    return etat["plex"]


# ---------------------------------------------------------------- Marques en direct (sans Home Assistant)

def _direct() -> direct_.Pilotes:
    if "direct" not in etat:
        etat["direct"] = direct_.Pilotes(Path(etat["settings"].donnees) / "connexions.json")
    return etat["direct"]


def _seulement_maison(request: Request) -> None:
    """Les réglages (mots de passe, clés) ne se changent que depuis le réseau de la maison."""
    if not reseau_local(request):
        raise HTTPException(status_code=403, detail="Les connexions se règlent depuis le réseau de la maison")


class ReglageMarque(BaseModel):
    valeurs: dict[str, str | None] = {}


class Association(BaseModel):
    pin: str = ""


class CommandeDirecte(BaseModel):
    appareil: str
    controle: str
    valeur: bool | int | float | str | None = None


def _marque(cle: str) -> None:
    if cle not in direct_.PILOTES:
        raise HTTPException(status_code=404, detail="Marque inconnue")


@app.get("/dev", include_in_schema=False)
async def page_dev_sans_barre():
    return RedirectResponse("/dev/")


@app.get("/dev/", include_in_schema=False)
async def page_dev():
    return HTMLResponse((STATIQUE / "dev.html").read_text(encoding="utf-8"))


@app.get("/v1/direct", dependencies=[Depends(verifier_jeton)])
async def direct_catalogue(request: Request):
    """Les marques pilotables sans Home Assistant, leurs réglages (secrets masqués) et les étapes."""
    return {**_direct().catalogue(), "modifiable": reseau_local(request)}


@app.put("/v1/direct/{cle}", dependencies=[Depends(verifier_jeton)])
async def direct_regler(cle: str, demande: ReglageMarque, request: Request):
    _seulement_maison(request)
    _marque(cle)
    _direct().regler(cle, demande.valeurs)
    return _direct().catalogue()


@app.post("/v1/direct/{cle}/associer", dependencies=[Depends(verifier_jeton)])
async def direct_associer(cle: str, demande: Association, request: Request):
    _seulement_maison(request)
    _marque(cle)
    try:
        await _direct().associer(cle, demande.model_dump())
    except direct_.ErreurPilote as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001 : un appareil peut répondre n'importe quoi
        raise HTTPException(status_code=502, detail=f"Association impossible : {type(e).__name__}") from e
    return {"ok": True}


@app.get("/v1/direct/{cle}/connexion", dependencies=[Depends(verifier_jeton)])
async def direct_connexion(cle: str, request: Request):
    """Adresse de la page de connexion de la marque (Navimow, SmartThings) : elle revient sur /retour."""
    _seulement_maison(request)
    _marque(cle)
    retour = str(request.url_for("direct_retour", cle=cle))
    try:
        return {"url": _direct().connexion(cle, retour)}
    except direct_.ErreurPilote as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@app.get("/v1/direct/{cle}/retour", include_in_schema=False)
async def direct_retour(cle: str, request: Request, code: str = "", state: str = ""):
    """La page de connexion de la marque renvoie ici le navigateur avec un code (vérifié par l'état aléatoire)."""
    _seulement_maison(request)
    _marque(cle)
    try:
        if not code:
            raise direct_.ErreurPilote("La marque n'a pas renvoyé de code")
        await _direct().retour(cle, code, state)
        message = "Connecté ✓"
    except direct_.ErreurPilote as e:
        message = str(e)
    except Exception as e:  # noqa: BLE001
        log.exception("Retour de connexion %s", cle)
        message = f"Connexion impossible : {type(e).__name__}"
    from urllib.parse import quote
    return RedirectResponse(f"/dev/?message={quote(message)}#connexions")


@app.get("/v1/direct/{cle}/appareils", dependencies=[Depends(verifier_jeton)])
async def direct_appareils(cle: str, brut: bool = False):
    _marque(cle)
    debut = time.monotonic()
    try:
        liste = await _direct().appareils(cle)
        erreur = ""
    except direct_.ErreurPilote as e:
        liste, erreur = [], str(e)
    except Exception as e:  # noqa: BLE001
        log.exception("Pilote %s", cle)
        liste, erreur = [], f"Réponse inattendue : {type(e).__name__}"
    if not brut:
        liste = [{k: v for k, v in a.items() if k != "brut"} for a in liste]
    return {"appareils": liste, "erreur": erreur, "duree_ms": round((time.monotonic() - debut) * 1000)}


@app.post("/v1/direct/{cle}/commande", dependencies=[Depends(verifier_jeton)])
async def direct_commande(cle: str, demande: CommandeDirecte):
    _marque(cle)
    try:
        await _direct().commander(cle, demande.appareil, demande.controle, demande.valeur)
    except direct_.ErreurPilote as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        log.exception("Commande %s", cle)
        raise HTTPException(status_code=502, detail=f"Réponse inattendue : {type(e).__name__}") from e
    return {"ok": True}


@app.get("/v1/direct/{cle}/image/{appareil}", dependencies=[Depends(verifier_jeton)])
async def direct_image(cle: str, appareil: str):
    _marque(cle)
    try:
        return Response(await _direct().image(cle, appareil), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except direct_.ErreurPilote as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


# ---------------------------------------------------------------- Mammouth AI

def _mammouth() -> mammouth_.Mammouth:
    cle = etat["settings"].mammouth_api_key or _direct().connexions.lire("mammouth").get("cle", "")
    if "mammouth" not in etat or etat["mammouth"].cle != cle:
        etat["mammouth"] = mammouth_.Mammouth(cle)
    return etat["mammouth"]


class CleMammouth(BaseModel):
    cle: str = ""


class DiscussionMammouth(BaseModel):
    modele: str
    messages: list[dict]
    systeme: str = ""


@app.get("/v1/mammouth", dependencies=[Depends(verifier_jeton)])
async def mammouth_etat():
    m = _mammouth()
    return {"configure": m.configure, "dans_env": bool(etat["settings"].mammouth_api_key),
            "modeles": await m.modeles() if m.configure else mammouth_.MODELES_CONNUS}


@app.put("/v1/mammouth/cle", dependencies=[Depends(verifier_jeton)])
async def mammouth_cle(demande: CleMammouth, request: Request):
    _seulement_maison(request)
    _direct().connexions.regler("mammouth", {"cle": demande.cle.strip() or "-"})
    return await mammouth_etat()


@app.post("/v1/mammouth/chat", dependencies=[Depends(verifier_jeton)])
async def mammouth_chat(demande: DiscussionMammouth):
    if not demande.messages or len(demande.messages) > 60:
        raise HTTPException(status_code=400, detail="Entre 1 et 60 messages")
    try:
        return await _mammouth().discuter(demande.modele, demande.messages[-40:], demande.systeme)
    except mammouth_.ErreurMammouth as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


class DemandeDiscussion(BaseModel):
    texte: str
    voix: bool = False
    mammouth: bool = False          # la discussion est passée chez Mammouth
    modele: str | None = None       # modèle Mammouth choisi
    propose: bool = False           # Bêta vient de proposer Mammouth
    historique: list[dict] = []     # les derniers échanges, pour que Mammouth ait le fil


@app.post("/v1/discussion", dependencies=[Depends(verifier_jeton)])
async def discussion(demande: DemandeDiscussion):
    """Une seule discussion : l'IA de la maison, ou Mammouth quand on le demande (jamais sans clé)."""
    debut, texte, m = time.monotonic(), demande.texte.strip(), _mammouth()
    if not texte:
        raise HTTPException(status_code=400, detail="Message vide")
    fil = [x for x in demande.historique[-30:] if x.get("role") in ("user", "assistant") and x.get("content")]

    async def reponse(texte_reponse: str, route: str, mammouth: bool, **plus) -> dict:
        return {"reponse": texte_reponse, "route": route, "mammouth": mammouth, "configure": m.configure,
                "duree_ms": int((time.monotonic() - debut) * 1000),
                "audio_wav_base64": await _voix(texte_reponse) if demande.voix and texte_reponse else None, **plus}

    async def mammouth_repond(messages: list[dict]) -> dict:
        modele = demande.modele or aiguillage.modele_par_defaut(await m.modeles())
        try:
            r = await m.discuter(modele, messages[-40:], "Tu réponds en français, clairement, dans la discussion de Bêta (l'assistant de la maison).")
        except mammouth_.ErreurMammouth as e:
            return await reponse(f"Mammouth ne répond pas : {e}. Dis « reviens en local » pour repasser sur Bêta.", "mammouth:erreur", True, erreur=True)
        return await reponse(r["texte"] or "(réponse vide)", "mammouth", True, modele=r["modele"])

    if demande.mammouth and m.configure:
        if aiguillage.veut_local(texte):
            return await reponse("Je reprends la main : on repasse sur l'IA de la maison, rien ne part plus dehors.", "bascule:local", False)
        return await mammouth_repond(fil + [{"role": "user", "content": texte}])

    accepte = demande.propose and aiguillage.accepte(texte)
    if aiguillage.veut_mammouth(texte) or accepte:
        if not m.configure:
            return await reponse("Je n'ai pas encore de clé Mammouth, alors on reste en local. "
                                 "Tu peux l'ajouter dans la carte « Mammouth AI » sous la discussion.", "bascule:sans_cle", False)
        if accepte:  # on renvoie la question d'avant à Mammouth
            question = next((x for x in reversed(fil) if x["role"] == "user"), None)
            if question:
                return await mammouth_repond(fil[:fil.index(question) + 1])
        modele = demande.modele or aiguillage.modele_par_defaut(await m.modeles())
        return await reponse(f"C'est parti, tu parles maintenant à Mammouth ({modele}). "
                             "Ce que tu écris part chez Mammouth AI. Dis « reviens en local » pour revenir sur Bêta.",
                             "bascule:mammouth", True, modele=modele)

    r = await _repondre(texte, demande.voix, debut, None, mode="discussion")
    proposition = m.configure and aiguillage.trop_complique(texte)
    return {**r.model_dump(), "mammouth": False, "configure": m.configure, "proposition": proposition}


@app.get("/home", include_in_schema=False)
async def page_home_sans_barre():
    return RedirectResponse("/home/")


@app.get("/home/", include_in_schema=False)
async def page_home():
    return HTMLResponse((STATIQUE / "home.html").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- Bêta Map (/carte/) : carte IGN, recherche, trajets, bornes, carburants

def _carte() -> carte_.Carte:
    if "carte" not in etat:
        s: cfg.Settings = etat["settings"]
        etat["carte"] = carte_.Carte(s.google_places_key, s.openchargemap_key, valhalla=s.carte_valhalla_url,
                                     photon=s.carte_photon_url, tuiles=s.carte_tuiles_url)
    return etat["carte"]


def _erreur_carte(e: Exception) -> HTTPException:
    if isinstance(e, carte_.ErreurCarte):
        return HTTPException(status_code=400 if "Position" in str(e) or "étape" in str(e) or "départ" in str(e) else 502, detail=str(e))
    return HTTPException(status_code=502, detail=f"Service de carte injoignable : {type(e).__name__}")


@app.get("/carte", include_in_schema=False)
async def page_carte_sans_barre():
    return RedirectResponse("/carte/")


@app.get("/carte/", include_in_schema=False)
async def page_carte():
    return HTMLResponse((STATIQUE / "carte.html").read_text(encoding="utf-8"))


@app.get("/certificat", include_in_schema=False)
async def certificat_maison():
    """Le certificat PUBLIC de l'autorité « Bêta maison », à installer une fois sur le téléphone (jamais la clé)."""
    s: cfg.Settings = etat["settings"]
    chemin = Path(s.donnees) / "https" / "autorite.crt"
    if not s.https_port or not chemin.exists():
        raise HTTPException(status_code=404, detail="https de la maison non activé (HTTPS_PORT)")
    return Response(chemin.read_bytes(), media_type="application/x-x509-ca-cert",
                    headers={"Content-Disposition": 'attachment; filename="Beta-maison.crt"'})


@app.get("/carte/tuiles/{z}/{x}/{y}.png", include_in_schema=False)
async def carte_tuile(z: int, x: int, y: int):
    """Fond OpenStreetMap hébergé sur le NAS. Sans jeton (des images <img> ne peuvent pas en envoyer) :
    ce ne sont que des données publiques d'OpenStreetMap, rien de la maison."""
    try:
        contenu = await _carte().tuile(z, x, y)
    except carte_.ErreurCarte as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail="Fond de carte du NAS injoignable (en construction ?)") from e
    return Response(contenu, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/v1/carte/nas", dependencies=[Depends(verifier_jeton)])
async def carte_nas():
    """Les services de carte hébergés sur le NAS répondent-ils ?"""
    return await _carte().etat_nas()


@app.get("/v1/carte/config", dependencies=[Depends(verifier_jeton)])
async def carte_config():
    """Fonds de carte (IGN), style vectoriel pour l'appli iOS, et quelles sources sont actives."""
    r = _routines().reglages
    return _carte().config() | {"https_port": etat["settings"].https_port,
                                "arrivee": {"choisis": len(r.arrivee), "auto": r.arrivee_auto}}


@app.get("/v1/carte/positions", dependencies=[Depends(verifier_jeton)])
async def carte_positions():
    """La maison, les téléphones (personnes de Home Assistant) et la voiture, quand leur position est connue."""
    d = await _maison_brute()
    points = []
    if (dom := d.get("domicile")) and dom.get("lat") is not None:
        points.append({"type": "maison", "nom": "Maison", "lat": dom["lat"], "lon": dom["lon"]})
    for p in d.get("personnes", []):
        if p.get("lat") is not None:
            points.append({"type": "personne", "id": p["id"], "nom": p["nom"], "lat": p["lat"], "lon": p["lon"],
                           "etat": p.get("etat"), "precision": p.get("precision")})
    v = maison.voiture(d.get("voiture", []), etat["settings"].voiture_nom)
    pos = ((v or {}).get("champs") or {}).get("position") or {}
    if pos.get("lat") is not None:
        points.append({"type": "voiture", "nom": v["nom"], "lat": pos["lat"], "lon": pos["lon"]})
    return {"points": points}


@app.get("/v1/carte/recherche", dependencies=[Depends(verifier_jeton)])
async def carte_recherche(q: str, pres: str | None = None):
    try:
        return await _carte().rechercher(q, carte_.point(pres) if pres else None)
    except (carte_.ErreurCarte, httpx.HTTPError, ValueError) as e:
        raise _erreur_carte(e) from e


@app.get("/v1/carte/itineraire", dependencies=[Depends(verifier_jeton)])
async def carte_itineraire(de: str, a: str, via: str = "", profil: str = "voiture", plus_court: bool = False):
    """de, a : « lat,lon » ; via : « lat,lon;lat,lon » ; profil : voiture ou pied."""
    try:
        etapes = [carte_.point(de)] + [carte_.point(x) for x in via.split(";") if x.strip()] + [carte_.point(a)]
        return await _carte().itineraire(etapes, "pied" if profil == "pied" else "voiture", plus_court)
    except (carte_.ErreurCarte, httpx.HTTPError, ValueError) as e:
        raise _erreur_carte(e) from e


@app.get("/v1/carte/bornes", dependencies=[Depends(verifier_jeton)])
async def carte_bornes(pres: str, rayon: float = 5):
    try:
        return await _carte().bornes(carte_.point(pres), rayon)
    except carte_.ErreurCarte as e:
        raise _erreur_carte(e) from e


@app.get("/v1/carte/carburants", dependencies=[Depends(verifier_jeton)])
async def carte_carburants(pres: str, rayon: float = 5, carburant: str = ""):
    try:
        return await _carte().carburants(carte_.point(pres), rayon, carburant if carburant in carte_.CARBURANTS_NOMS else "")
    except carte_.ErreurCarte as e:
        raise _erreur_carte(e) from e


class EnvoiTrajet(BaseModel):
    nom: str = ""
    lat: float
    lon: float
    km: float | None = None
    minutes: float | None = None


@app.post("/v1/carte/envoyer", dependencies=[Depends(verifier_jeton)])
async def carte_envoyer(demande: EnvoiTrajet):
    """Envoie la destination au téléphone (notification Bêta) : un toucher ouvre Plans, Google Maps ou Waze."""
    if not (-90 <= demande.lat <= 90 and -180 <= demande.lon <= 180):
        raise HTTPException(status_code=400, detail="Position hors de la Terre")
    if not notifications.destinations():
        raise HTTPException(status_code=409, detail="Aucune destination de notification (NOTIFICATIONS dans .env)")
    liens = carte_.liens_navigation(demande.lat, demande.lon, demande.nom[:80])
    duree = f" · {round(demande.minutes)} min" if demande.minutes else ""
    km = f" · {demande.km:.1f} km".replace(".", ",") if demande.km else ""
    notifications.envoyer(f"🧭 {demande.nom[:80] or 'Destination'}", f"Trajet prêt{km}{duree}. Touche pour lancer le GPS.", lien=liens["google"],
                          boutons=[{"titre": "Plans (Apple)", "lien": liens["apple"]}, {"titre": "Waze", "lien": liens["waze"]}])
    return {"ok": True, "liens": liens}


@app.get("/media", include_in_schema=False)
async def page_media_sans_barre():
    return RedirectResponse("/media/")


@app.get("/media/", include_in_schema=False)
async def page_media():
    """Bêta Média : la musique (radios, enceintes) et Plex. Même page que Bêta Home, qui se met en mode média."""
    return HTMLResponse((STATIQUE / "home.html").read_text(encoding="utf-8"))


@app.get("/v1/maison/etat", dependencies=[Depends(verifier_jeton)])
async def etat_maison(tout: bool = False):
    """Appareils (pièce, étage, état, attributs), personnes et météo, pour la page Bêta home.
    tout=1 : aussi les entités techniques seules (réglages, diagnostic, capteurs sans appareil)."""
    donnees, partage = await _maison_brute(), _partage()
    toutes = donnees.get("appareils", [])
    groupes = maison.groupes(toutes, donnees.get("appareils_ha", {}), tout)
    dans_un_groupe = {eid for g in groupes for eid in g["entites"]}
    # Entités envoyées : celles des tuiles, plus les capteurs utiles à l'en-tête des pièces et les scènes
    liste = [a | {"alexa": partage.visible(a, "alexa"), "homekit": partage.visible(a, "homekit"),
                  "partage_possible": partage.type_pont(a) is not None}
             for a in toutes if a["id"] in dans_un_groupe or maison.utile(a) and a["id"].split(".", 1)[0] in (
                 "sensor", "binary_sensor", "scene")]
    return {"appareils": liste, "groupes": groupes, "personnes": donnees.get("personnes", []), "meteo": donnees.get("meteo"),
            "domicile": donnees.get("domicile"), "avertissement": donnees.get("avertissement", ""),
            "voiture": maison.voiture(donnees.get("voiture", []), etat["settings"].voiture_nom), "borne": _borne(), "modes": _modes().etat(), "applis": _liens_applis(),
            "compte": {"entites": len(toutes), "appareils": len(donnees.get("appareils_ha", {})), "tuiles": len(groupes),
                       "techniques": sum(1 for a in toutes if a.get("technique"))}}


@app.get("/v1/maison/flux", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def flux_maison(request: Request):
    """Changements en direct pour la page (Server-Sent Events) : {"changements": [{id, etat, attr}…]},
    {"recharger": true} quand il faut tout relire, {"vivant": bool}."""
    file: asyncio.Queue = asyncio.Queue(maxsize=1000)
    _flux["abonnes"].add(file)

    async def generer():
        try:
            yield f"data: {json.dumps({'vivant': _flux['vivant']})}\n\n"
            while not await request.is_disconnected():
                try:
                    premier = await asyncio.wait_for(file.get(), 20)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                lot = [premier]
                while not file.empty() and len(lot) < 200:  # les changements rapprochés partent ensemble
                    lot.append(file.get_nowait())
                yield f"data: {json.dumps({'changements': lot}, ensure_ascii=False)}\n\n"
        finally:
            _flux["abonnes"].discard(file)

    return StreamingResponse(generer(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class Bouton(BaseModel):
    id: str
    par: str = ""


@app.post("/v1/bouton", dependencies=[Depends(verifier_jeton)])
async def bouton_notification(b: Bouton):
    """Réponse à un bouton de notification (bot Discord) : « charge:oui:<demande> » ou « charge:non:<demande> »."""
    return {"ok": True, "texte": await action_bouton(b.id, b.par)}


class ChoixModes(BaseModel):
    saison: str | None = None  # auto, ete, hiver, libre
    vacances: bool | None = None
    charge: str | None = None  # normal, malin, solaire, creuses


@app.get("/v1/modes", dependencies=[Depends(verifier_jeton)])
async def modes_maison():
    """Saison (été / hiver : autorisations de la clim et du chauffage) et mode vacances."""
    return _modes().etat()


@app.put("/v1/modes", dependencies=[Depends(verifier_jeton)])
async def changer_modes(c: ChoixModes):
    return await _changer_modes(c.saison, c.vacances, c.charge)


async def _changer_modes(saison: str | None = None, vacances: bool | None = None, charge: str | None = None) -> dict:
    m = _modes()
    texte = []
    if charge is not None:
        try:
            m.choisir_charge(charge)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        cible = f"{etat['settings'].charge_cible:.0f} %"
        texte.append({"normal": "🔌 Charge normale : la voiture charge dès que tu acceptes.",
                      "malin": f"🧠 Charge maligne : au soleil quand il y en a, sinon en heures creuses, jusqu'à {cible}.",
                      "solaire": "☀️ Charge au soleil seulement (surplus des panneaux).",
                      "creuses": f"🌙 Charge en heures creuses seulement, jusqu'à {cible}."}[charge])
        if charge == "normal":
            _pilote().phase = ""
    if saison is not None:
        try:
            m.choisir(saison)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        texte.append({"ete": "☀️ Mode été : chauffage désactivé.", "hiver": "❄️ Mode hiver : clim désactivée.",
                      "libre": "Clim et chauffage permis toute l'année.", "auto": f"Saison automatique ({'été' if m.saison() == 'ete' else 'hiver'})."}[saison])
    if vacances is not None and vacances != m.vacances:
        appareils = (await _maison_brute()).get("appareils", [])
        appels = m.partir(appareils) if vacances else m.rentrer()
        await _services_ha(appels)
        if vacances:
            texte.append("🏖 Mode vacances : " + ("chauffage en hors-gel (12 °C)" if m.saison() == "hiver" else "clim et chauffage coupés")
                         + ", lumières éteintes, présence simulée le soir, résumé chaque jour à 20 h.")
            notifications.envoyer("🏖 Bonnes vacances", "Pense à activer l'alarme.\n📱 " + _refus_tablette("alarme"),
                                  ouvrir=_liens_applis().get("alarme"))
        else:
            texte.append("🏠 Bon retour : chaque clim et radiateur reprend ses réglages d'avant.")
    _diffuser({"modes": m.etat()})
    return m.etat() | {"texte": " ".join(texte)}


@app.get("/v1/borne/charges", dependencies=[Depends(verifier_jeton)])
async def charges_borne():
    """Les dernières recharges (kWh, coût heures creuses / pleines, % chargés, % utilisés entre deux) et le mois."""
    donnees = await _maison_brute()
    v = maison.voiture(donnees.get("voiture", []), etat["settings"].voiture_nom)
    batterie = veille_._nombre(((v or {}).get("champs", {}).get("batterie") or {}).get("etat"))
    return _veille().bilan_charges(batterie=batterie) | {"tarif": _tarif().etat()}


@app.post("/v1/coucher", dependencies=[Depends(verifier_jeton)])
async def resume_coucher(envoyer: bool = False):
    """Le tour de la maison (ouvertures, alarme, voiture, lumières) maintenant ; envoyer=1 : aussi sur Discord."""
    donnees = await _maison_brute()
    m = _veille().coucher(donnees.get("appareils", []), maison.voiture(donnees.get("voiture", []), etat["settings"].voiture_nom),
                          _borne(), _bouton_alarme(), forcer=True, puissances=_puissances(donnees.get("appareils", [])))
    if envoyer:
        _envoyer(m)
    return {"titre": m.titre, "message": m.message, "boutons": m.boutons}


class ActionBorne(BaseModel):
    action: str  # accepter, refuser (la demande en cours), demarrer, arreter


@app.post("/v1/borne", dependencies=[Depends(verifier_jeton)])
async def action_borne(a: ActionBorne):
    """Borne de recharge depuis la page : répondre à la demande, ou lancer / arrêter la charge."""
    await _maison_brute()
    d = _charges.actuelle()
    if a.action in ("accepter", "refuser"):
        if not d or d["etat"] != "attente":
            raise HTTPException(status_code=409, detail="Pas de demande de charge en attente")
        return {"ok": True, "texte": await action_bouton(f"charge:{'oui' if a.action == 'accepter' else 'non'}:{d['id']}", "la page")}
    if a.action not in ("demarrer", "arreter"):
        raise HTTPException(status_code=400, detail="Action inconnue")
    if a.action == "demarrer" and _modes().charge != "normal":
        await _changer_modes(charge="normal")  # « Lancer la charge » : tout de suite, quel que soit le mode
    _charges.manuelle(a.action == "demarrer", "la page")
    notifications.effacer(ETIQUETTE_BORNE)
    texte = await _commander_borne(a.action == "demarrer")
    _diffuser({"borne": _borne()})
    return {"ok": True, "texte": texte}


class ActionVoiture(BaseModel):
    action: str  # verrouiller, demarrer, actualiser


@app.post("/v1/maison/voiture", dependencies=[Depends(verifier_jeton)])
async def action_voiture(demande: ActionVoiture, request: Request):
    """Verrouiller, démarrer à distance ou actualiser la voiture (jamais la déverrouiller depuis la page).
    Verrouiller et démarrer : seulement sur la tablette de la maison, avec le code."""
    if demande.action != "actualiser":
        exiger_tablette(request, "voiture")
    v = maison.voiture((await _maison_brute()).get("voiture", []))
    try:
        domaine, service, donnees = maison.commande_voiture(v, demande.action)
        await etat["routeur"].ha.service(domaine, service, donnees)
    except maison.ActionRefusee as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant a refusé") from e
    _maison_cache["valeur"] = None
    return {"ok": True}


@app.post("/v1/maison/action", dependencies=[Depends(verifier_jeton)])
async def action_maison(demande: ActionMaison):
    ha = etat["routeur"].ha
    try:
        # attributs déjà en mémoire (tenus à jour en direct) : un aller-retour vers Home Assistant de moins
        connu = _maison_cache["index"].get(demande.entite) if _maison_cache["valeur"] is not None else None
        attributs = connu["attr"] if connu and "attr" in connu else await ha.attributs(demande.entite)
        if demande.action in ("ma_position", "enregistrer_ma_position"):
            if not demande.entite.startswith("cover.") or attributs.get("device_class") in maison.INTERDITS:
                raise maison.ActionRefusee("« Ma position » est pour les volets")
            favoris = _favoris()
            if demande.action == "enregistrer_ma_position":
                position = demande.valeur if demande.valeur is not None else attributs.get("current_position")
                favoris.enregistrer(demande.entite, position)
                return {"ok": True, "position": favoris.positions[demande.entite]}
            brute = await _maison_brute()
            groupe = next((g for g in maison.groupes(brute.get("appareils", []), brute.get("appareils_ha", {}), True)
                           if demande.entite in g["entites"]), None)
            domaine, service, donnees = maison.commande_ma_position(demande.entite, groupe, favoris)
        else:
            domaine, service, donnees = maison.commande_page(demande.entite, demande.action, demande.valeur, attributs,
                                                             demande.option)
            _refus_saison(demande.entite, service, donnees)
        await ha.service(domaine, service, donnees)
    except maison.ActionRefusee as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant a refusé") from e
    if not _flux["vivant"]:
        _maison_cache["valeur"] = None  # sans le flux, le prochain affichage relit l'état
    return {"ok": True}


class ActionGroupe(BaseModel):
    entites: list[str]
    action: str  # eteindre, allumer


@app.post("/v1/maison/groupe", dependencies=[Depends(verifier_jeton)])
async def action_groupe(demande: ActionGroupe):
    """Tout éteindre (ou allumer) d'un coup : lumières d'un étage, climatisations… Un appel par domaine."""
    try:
        appels = maison.commande_groupe(demande.entites[:300], demande.action)
        if demande.action == "allumer":
            for eid in demande.entites[:300]:
                _refus_saison(eid, "turn_on", {})
        await asyncio.gather(*(etat["routeur"].ha.service(d, s, donnees) for d, s, donnees in appels))
    except maison.ActionRefusee as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant a refusé") from e
    if not _flux["vivant"]:
        _maison_cache["valeur"] = None
    return {"ok": True}


@app.get("/v1/maison/image/{entite}", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def image_maison(entite: str):
    """Pochette de ce qui joue sur une enceinte, servie par Home Assistant (avec la connexion de Bêta)."""
    appareil = next((a for a in (await _maison_brute()).get("appareils", []) if a["id"] == entite), None)
    chemin = ((appareil or {}).get("attr") or {}).get("entity_picture") or ""
    if chemin.startswith(("http://", "https://")):
        return RedirectResponse(chemin)
    if not chemin.startswith("/api/"):
        raise HTTPException(status_code=404, detail="Pas d'image")
    try:
        contenu, type_ = await etat["routeur"].ha.image(chemin)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=404, detail="Pas d'image") from e
    return Response(contenu, media_type=type_, headers={"Cache-Control": "max-age=300"})


# ---------------------------------------------------------------- Maison en 3D (illustrations Cour et Jardin de Bêta home)
# Les images de la maison restent sur le NAS (data/plan3d/), jamais dans le code : le dépôt est public.

VUES_3D = ("cour", "jardin")
_IMAGES_3D = {b"\x89PNG": ("png", "image/png"), b"\xff\xd8\xff": ("jpg", "image/jpeg"), b"RIFF": ("webp", "image/webp")}


def _dossier_3d() -> Path:
    d = Path(etat["settings"].donnees) / "plan3d"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _image_3d(vue: str) -> Path | None:
    return next((f for f in (_dossier_3d() / f"{vue}.{ext}" for ext, _ in _IMAGES_3D.values()) if f.exists()), None)


def _vue_3d(vue: str) -> None:
    if vue not in VUES_3D:
        raise HTTPException(status_code=404, detail="Vue inconnue (cour ou jardin)")


@app.get("/v1/maison/plan3d", dependencies=[Depends(verifier_jeton)])
async def plan3d(request: Request):
    """Les images 3D de la maison (cour, jardin) : déposées ou pas, et si on peut les changer d'ici."""
    vues = {}
    for v in VUES_3D:
        f = _image_3d(v)
        vues[v] = {"image": bool(f), "version": int(f.stat().st_mtime) if f else 0}
    return {"vues": vues, "modifiable": reseau_local(request)}


@app.get("/v1/maison/plan3d/{vue}/image", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def plan3d_image(vue: str):
    _vue_3d(vue)
    f = _image_3d(vue)
    if not f:
        raise HTTPException(status_code=404, detail="Pas encore d'image pour cette vue")
    return FileResponse(f, headers={"Cache-Control": "max-age=86400"})


@app.put("/v1/maison/plan3d/{vue}/image", dependencies=[Depends(verifier_jeton)])
async def plan3d_deposer(vue: str, request: Request, image: UploadFile = File(...)):
    """Dépose l'image 3D d'une vue (PNG, JPEG ou WebP, 20 Mo au plus), depuis le réseau de la maison."""
    if not reseau_local(request):
        raise HTTPException(status_code=403, detail="L'image se dépose depuis le réseau de la maison")
    _vue_3d(vue)
    contenu = await image.read(20 * 1024 * 1024 + 1)
    if len(contenu) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Image trop lourde (20 Mo au plus)")
    sorte = next((v for debut, v in _IMAGES_3D.items() if contenu.startswith(debut)), None)
    if not sorte or (sorte[0] == "webp" and contenu[8:12] != b"WEBP"):
        raise HTTPException(status_code=415, detail="Image PNG, JPEG ou WebP attendue")
    ancienne = _image_3d(vue)
    if ancienne:
        ancienne.unlink()
    (_dossier_3d() / f"{vue}.{sorte[0]}").write_bytes(contenu)
    return {"ok": True}


@app.get("/v1/maison/camera/{entite}", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def image_camera(entite: str):
    """Image actuelle d'une caméra de Home Assistant (la page la rafraîchit toutes les quelques secondes)."""
    if not re.fullmatch(r"camera\.[a-z0-9_]+", entite):
        raise HTTPException(status_code=404, detail="Caméra inconnue")
    try:
        contenu, type_ = await etat["routeur"].ha.image(f"/api/camera_proxy/{entite}")
    except httpx.HTTPError as e:
        raise HTTPException(status_code=404, detail="Image indisponible") from e
    return Response(contenu, media_type=type_, headers={"Cache-Control": "max-age=5"})


# ---------------------------------------------------------------- Automatisations (Bêta home › Automatisations)
# L'IA (cloud, PC puissant, ou le modèle local du NAS) écrit le YAML ; Bêta le vérifie ; tu le relis, le modifies
# si besoin, puis il est créé dans Home Assistant (comme avec son éditeur). Rien n'est créé sans ton clic.

class DemandeAutomatisation(BaseModel):
    texte: str


class YamlAutomatisation(BaseModel):
    yaml: str


class ActionAutomatisation(BaseModel):
    entite: str
    action: str  # activer, desactiver, lancer


@app.get("/v1/automatisations", dependencies=[Depends(verifier_jeton)])
async def liste_automatisations():
    """Tes automatisations Home Assistant, et l'IA qui écrira les nouvelles."""
    try:
        liste = await etat["routeur"].ha.automatisations()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant injoignable") from e
    ia = etat["routeur"].ia
    try:  # les règles selon la saison ont besoin de l'intégration « Saison » de Home Assistant
        from .ia_web import est_capteur_saison

        saison = any(est_capteur_saison(x) for x in await etat["routeur"].ha.appareils(["sensor"]))
    except httpx.HTTPError:
        saison = False
    return {"saison": saison, "automatisations": sorted(({**a, "beta": a["id"].startswith("beta_")} for a in liste), key=lambda a: a["nom"].lower()),
            "ia": [f"{m.nom} ({m.modele})" for m in ia.candidats("automatisations")] if ia else []}


_suggestions_cache: dict = {"instant": 0.0, "valeur": None}


@app.get("/v1/automatisations/suggestions", dependencies=[Depends(verifier_jeton)])
async def suggestions_automatisations(fraiches: bool = False):
    """Suggestions sans IA : tes habitudes (journal des 14 derniers jours) et des idées selon tes appareils.
    Chaque YAML est déjà vérifié ; gardées 10 minutes."""
    from . import suggestions as sugg
    from .ia_web import ErreurAutomatisation, en_yaml, verifier

    if not fraiches and _suggestions_cache["valeur"] and time.monotonic() - _suggestions_cache["instant"] < 600:
        return _suggestions_cache["valeur"]
    s, ha = etat["settings"], etat["routeur"].ha
    donnees = await _maison_brute()
    appareils = [a for a in donnees.get("appareils", []) if not a.get("technique")]
    personnes = donnees.get("personnes", [])
    try:
        journal, journal_ok = await ha.journal(14), True
    except httpx.HTTPError as e:
        log.info("Journal de Home Assistant indisponible pour les habitudes : %s", e)
        journal, journal_ok = [], False
    try:
        existantes = {a["nom"].lower() for a in await ha.automatisations()}
    except httpx.HTTPError:
        existantes = set()
    noms = {a["id"]: a["nom"] for a in appareils}
    reels = {eid: eid for eid in [*noms, *(p["id"] for p in personnes)]}
    resultat = []
    for idee in [*sugg.habitudes(journal, noms)[:8], *sugg.idees(appareils, personnes)]:
        if idee["titre"].lower() in existantes:
            continue  # déjà créée
        try:
            config = verifier(en_yaml(idee["config"]), reels, s.domaines_exposes, alias=idee["titre"])
        except ErreurAutomatisation as e:
            log.info("Suggestion écartée (%s) : %s", idee["titre"], e)
            continue
        resultat.append({"type": idee["type"], "titre": idee["titre"], "pourquoi": idee["pourquoi"], "yaml": en_yaml(config)})
    _suggestions_cache.update(instant=time.monotonic(), valeur={"suggestions": resultat, "journal": journal_ok})
    return _suggestions_cache["valeur"]


@app.post("/v1/automatisations/proposer", dependencies=[Depends(verifier_jeton)])
async def proposer_automatisation_page(demande: DemandeAutomatisation):
    """« Tous les soirs au coucher du soleil, ferme les volets du salon » -> un YAML vérifié, à relire."""
    from .ia_web import ErreurAutomatisation, en_yaml, proposer_automatisation

    s, routeur = etat["settings"], etat["routeur"]
    if not routeur.ia or not routeur.ia.disponible("automatisations"):
        raise HTTPException(status_code=503, detail="Aucune IA pour les automatisations (ni cloud, ni PC puissant, ni modèle local)")
    debut = time.monotonic()
    try:
        # + les personnes, pour « si personne n'est à la maison »
        appareils = await routeur.ha.appareils([*s.domaines_exposes, "person"])
        p = await proposer_automatisation(routeur.ia, demande.texte.strip()[:500], appareils, s.domaines_exposes,
                                          s.envoyer_noms_appareils)
    except ErreurAutomatisation as e:
        raise HTTPException(status_code=422, detail=f"L'IA a proposé quelque chose de non valable : {e}. Reformule ou précise.") from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant injoignable") from e
    return {"possible": p.possible, "resume": p.resume, "yaml": en_yaml(p.config) if p.possible else "",
            "modele": p.modele, "duree_s": round(time.monotonic() - debut)}


@app.post("/v1/automatisations", dependencies=[Depends(verifier_jeton)])
async def creer_automatisation_page(demande: YamlAutomatisation):
    """Crée l'automatisation (YAML relu, éventuellement modifié) après les mêmes vérifications que pour l'IA."""
    from .ia_web import ErreurAutomatisation, verifier

    s, ha = etat["settings"], etat["routeur"].ha
    try:
        appareils = await ha.appareils([*s.domaines_exposes, "person"])
        config = verifier(demande.yaml, {a.entity_id: a.entity_id for a in appareils}, s.domaines_exposes)
        await _controle_complet(ha, config, "automation")
        identifiant = f"beta_{uuid.uuid4().hex[:12]}"
        await ha.creer_automatisation(identifiant, {"id": identifiant, **config})
    except (ErreurAutomatisation, ha_yaml.RefusYaml) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=422, detail=f"Home Assistant refuse cette automatisation : {e.response.text[:200]}") from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant injoignable") from e
    _suggestions_cache["valeur"] = None
    log.info("Automatisation créée depuis la page : %s (%s)", config.get("alias"), identifiant)
    return {"id": identifiant, "alias": config.get("alias")}


@app.post("/v1/automatisations/action", dependencies=[Depends(verifier_jeton)])
async def action_automatisation(demande: ActionAutomatisation):
    service = {"activer": "turn_on", "desactiver": "turn_off", "lancer": "trigger"}.get(demande.action)
    if not service or not re.fullmatch(r"automation\.[a-z0-9_]+", demande.entite):
        raise HTTPException(status_code=400, detail="Action inconnue")
    ha = etat["routeur"].ha
    try:
        if service == "trigger":
            await _controle_lancement(ha, demande.entite)
        await ha.service("automation", service, {"entity_id": demande.entite})
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant a refusé") from e
    return {"ok": True}


def verifier_editeur(request: Request, identifiants: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    """Écrire ou supprimer une automatisation ou un script : depuis la maison ou avec le BETA_TOKEN, pas avec une clé d'API."""
    verifier_jeton(request, identifiants)
    if getattr(request.state, "cle", None):
        raise HTTPException(status_code=403, detail="Une clé d'API ne peut pas modifier les automatisations ni les scripts")


@app.delete("/v1/automatisations/{identifiant}", dependencies=[Depends(verifier_editeur)])
async def supprimer_automatisation(identifiant: str):
    """Supprime une automatisation de l'éditeur de Home Assistant (la page demande confirmation)."""
    return await supprimer_yaml("automation", identifiant)


# ---------------------------------------------------------------- Éditeur YAML, scripts et scènes (comme dans Home Assistant)
_SORTES_YAML = {"automation", "script"}
_ID_YAML = re.compile(r"[A-Za-z0-9_\-]{1,100}")


class YamlHA(BaseModel):
    yaml: str = Field(max_length=200_000)


class LancerHA(BaseModel):
    entite: str


def _sorte_id(sorte: str, identifiant: str | None = None) -> None:
    if sorte not in _SORTES_YAML or (identifiant is not None and not _ID_YAML.fullmatch(identifiant)):
        raise HTTPException(status_code=404, detail="Inconnu")


async def _controle_complet(ha, config: dict, sorte: str, interdites: set[str] | None = None) -> None:
    """ha_yaml.controler, puis les scripts appelés (lus dans Home Assistant) et les scènes activées."""
    if interdites is None:
        etats_ = await ha.etats_bruts()
        interdites = ha_yaml.entites_interdites(etats_)
        scenes_ = {e["entity_id"]: e for e in etats_ if e.get("entity_id", "").startswith("scene.")}
    else:
        scenes_ = {e["entity_id"]: e for e in await ha.etats_bruts(("scene",))}
    a_voir, vus = [(config, sorte)], set()
    while a_voir:
        cfg, sorte_ = a_voir.pop()
        scripts, scenes = ha_yaml.controler(cfg, sorte_, interdites)
        for sc in scenes:
            ha_yaml.scene_sure(scenes_.get(sc), interdites)
        for sc in scripts - vus:
            vus.add(sc)
            if len(vus) > 20:
                raise ha_yaml.RefusYaml("Trop de scripts imbriqués à vérifier")
            try:
                a_voir.append((await ha.config_yaml("script", sc.split(".", 1)[1]), "script"))
            except LookupError as e:
                raise ha_yaml.RefusYaml(f"{sc} est écrit dans les fichiers de Home Assistant : Bêta ne peut pas vérifier ce "
                                        "qu'il fait, donc ne l'appelle pas") from e


async def _controle_lancement(ha, entite: str) -> None:
    """Avant de lancer une automatisation, un script ou une scène depuis Bêta."""
    etats_ = await ha.etats_bruts()
    interdites = ha_yaml.entites_interdites(etats_)
    if entite in interdites:
        raise HTTPException(status_code=403, detail="Serrures, garage, portail et alarme ne se commandent pas depuis Bêta")
    try:
        if entite.startswith("scene."):
            return ha_yaml.scene_sure(next((e for e in etats_ if e.get("entity_id") == entite), None), interdites)
        sorte = entite.split(".", 1)[0]
        if sorte == "automation":
            ident = str(((next((e for e in etats_ if e.get("entity_id") == entite), None) or {}).get("attributes") or {}).get("id") or "")
            if not ident:
                raise ha_yaml.RefusYaml("Automatisation écrite dans les fichiers de Home Assistant : Bêta ne peut pas vérifier ses actions")
        else:
            ident = entite.split(".", 1)[1]
        try:
            config = await ha.config_yaml(sorte, ident)
        except LookupError as e:
            raise ha_yaml.RefusYaml("Écrit dans les fichiers de Home Assistant : Bêta ne peut pas vérifier ce qu'il fait, "
                                    "lance-le depuis Home Assistant") from e
        await _controle_complet(ha, config, sorte, interdites)
    except ha_yaml.RefusYaml as e:
        raise HTTPException(status_code=403, detail=str(e)) from e


@app.get("/v1/ha/yaml/{sorte}/{identifiant}", dependencies=[Depends(verifier_jeton)])
async def lire_yaml(sorte: str, identifiant: str):
    """Le YAML d'une automatisation ou d'un script, et s'il peut être enregistré depuis Bêta (sinon pourquoi)."""
    _sorte_id(sorte, identifiant)
    ha = etat["routeur"].ha
    try:
        config = await ha.config_yaml(sorte, identifiant)
    except LookupError as e:
        raise HTTPException(status_code=404, detail="Écrit dans les fichiers de Home Assistant (configuration.yaml…) : "
                                                    "il se modifie là-bas") from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant injoignable") from e
    raison = ""
    try:
        await _controle_complet(ha, config, sorte)
    except ha_yaml.RefusYaml as e:
        raison = str(e)
    return {"yaml": ha_yaml.en_yaml(config, sorte), "modifiable": not raison, "raison": raison}


async def _enregistrer_yaml(sorte: str, identifiant: str, texte: str) -> dict:
    ha = etat["routeur"].ha
    try:
        config = ha_yaml.lire(texte)
        config.pop("id", None)
        config.setdefault("alias", "Automatisation Bêta" if sorte == "automation" else "Script Bêta")
        config.setdefault("mode", "single")
        await _controle_complet(ha, config, sorte)
        await ha.sauver_yaml(sorte, identifiant, {"id": identifiant, **config} if sorte == "automation" else config)
    except ha_yaml.RefusYaml as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=422, detail=f"Home Assistant refuse : {e.response.text[:300]}") from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant injoignable") from e
    _suggestions_cache["valeur"] = None
    log.info("%s enregistré depuis l'éditeur YAML : %s (%s)", sorte, config.get("alias"), identifiant)
    return {"id": identifiant, "alias": config.get("alias")}


@app.put("/v1/ha/yaml/{sorte}/{identifiant}", dependencies=[Depends(verifier_editeur)])
async def modifier_yaml(sorte: str, identifiant: str, demande: YamlHA):
    _sorte_id(sorte, identifiant)
    return await _enregistrer_yaml(sorte, identifiant, demande.yaml)


@app.post("/v1/ha/yaml/{sorte}", dependencies=[Depends(verifier_editeur)])
async def creer_yaml(sorte: str, demande: YamlHA):
    """Nouvelle automatisation ou nouveau script écrit à la main."""
    _sorte_id(sorte)
    if sorte == "automation":
        identifiant = f"beta_{uuid.uuid4().hex[:12]}"
    else:
        try:
            alias = str(ha_yaml.lire(demande.yaml).get("alias") or "script")
        except ha_yaml.RefusYaml as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        import unicodedata
        base = re.sub(r"[^a-z0-9]+", "_", unicodedata.normalize("NFKD", alias).encode("ascii", "ignore").decode().lower()).strip("_")[:40] or "script"
        existants = {e["entity_id"].split(".", 1)[1] for e in await etat["routeur"].ha.etats_bruts(("script",))}
        identifiant, n = base, 2
        while identifiant in existants:
            identifiant, n = f"{base}_{n}", n + 1
    return await _enregistrer_yaml(sorte, identifiant, demande.yaml)


@app.delete("/v1/ha/yaml/{sorte}/{identifiant}", dependencies=[Depends(verifier_editeur)])
async def supprimer_yaml(sorte: str, identifiant: str):
    _sorte_id(sorte, identifiant)
    try:
        await etat["routeur"].ha.supprimer_yaml(sorte, identifiant)
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=404 if e.response.status_code in (400, 404) else 503,
                            detail="Introuvable dans l'éditeur de Home Assistant (écrit dans ses fichiers ?)") from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant a refusé") from e
    log.info("%s supprimé depuis Bêta : %s", sorte, identifiant)
    return {"ok": True}


@app.get("/v1/ha/modeles", dependencies=[Depends(verifier_jeton)])
async def modeles_yaml():
    return {"automation": ha_yaml.MODELE_AUTOMATISATION, "script": ha_yaml.MODELE_SCRIPT}


@app.get("/v1/ha/scripts", dependencies=[Depends(verifier_jeton)])
async def scripts_et_scenes():
    """Les scripts et les scènes de Home Assistant, comme dans ses pages Scripts et Scènes."""
    try:
        etats_ = await etat["routeur"].ha.etats_bruts(("script", "scene"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant injoignable") from e

    def fiche(e: dict) -> dict:
        a = e.get("attributes") or {}
        return {"entite": e["entity_id"], "nom": a.get("friendly_name") or e["entity_id"], "etat": e.get("state"),
                "derniere": a.get("last_triggered") or (e.get("state") if e["entity_id"].startswith("scene.") else None),
                "id": e["entity_id"].split(".", 1)[1], "icone": a.get("icon") or "", "membres": len(a.get("entity_id") or [])}
    tri = lambda x: x["nom"].lower()  # noqa: E731
    return {"scripts": sorted((fiche(e) for e in etats_ if e["entity_id"].startswith("script.")), key=tri),
            "scenes": sorted((fiche(e) for e in etats_ if e["entity_id"].startswith("scene.")), key=tri)}


@app.post("/v1/ha/lancer", dependencies=[Depends(verifier_jeton)])
async def lancer_script_scene(demande: LancerHA):
    """Lance un script ou active une scène, après avoir vérifié qu'il ne touche ni serrure, ni garage, ni portail, ni alarme."""
    if not re.fullmatch(r"(script|scene)\.[a-z0-9_]+", demande.entite):
        raise HTTPException(status_code=400, detail="Seulement un script ou une scène")
    ha = etat["routeur"].ha
    try:
        await _controle_lancement(ha, demande.entite)
        await ha.service(demande.entite.split(".", 1)[0], "turn_on", {"entity_id": demande.entite})
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant a refusé") from e
    return {"ok": True}


# ---------------------------------------------------------------- Caméras directes (ONVIF ou RTSP, sans Home Assistant)

class NouvelleCamera(BaseModel):
    nom: str
    piece: str = ""
    rtsp: str = ""  # soit l'adresse RTSP…
    ip: str = ""  # … soit l'adresse IP pour ONVIF
    port: int = 80
    utilisateur: str = ""
    mot_de_passe: str = ""


def _cameras() -> cameras_.Cameras:
    if "cameras" not in etat:
        etat["cameras"] = cameras_.Cameras(Path(etat["settings"].donnees) / "cameras.json")
    return etat["cameras"]


@app.get("/v1/cameras", dependencies=[Depends(verifier_jeton)])
async def liste_cameras():
    """Caméras ajoutées directement (ONVIF ou RTSP). Jamais les mots de passe."""
    return _cameras().publiques()


@app.post("/v1/cameras", dependencies=[Depends(verifier_jeton)])
async def ajouter_camera(c: NouvelleCamera):
    """ONVIF (ip, port, utilisateur, mot_de_passe) ou RTSP (rtsp). Bêta vérifie qu'il obtient une image avant d'enregistrer."""
    if not c.rtsp and not c.ip:
        raise HTTPException(status_code=400, detail="Donne l'adresse IP de la caméra (ONVIF) ou son adresse rtsp://")
    try:
        return await _cameras().ajouter(c.nom, c.piece, c.rtsp, c.ip, c.port, c.utilisateur, c.mot_de_passe)
    except cameras_.ErreurCamera as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/v1/cameras/{ident}", dependencies=[Depends(verifier_jeton)])
async def supprimer_camera(ident: str):
    try:
        _cameras().supprimer(ident)
    except cameras_.ErreurCamera as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return {"ok": True}


@app.get("/v1/cameras/{ident}/image", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def image_camera_directe(ident: str):
    try:
        contenu = await _cameras().image(_cameras().trouver(ident))
    except cameras_.ErreurCamera as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    return Response(contenu, media_type="image/jpeg", headers={"Cache-Control": "max-age=2"})


@app.get("/v1/cameras/{ident}/direct", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def direct_camera(ident: str):
    """Vidéo en direct (MJPEG, 5 images par seconde), lue par une balise <img> du navigateur."""
    try:
        camera = _cameras().trouver(ident)
    except cameras_.ErreurCamera as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return StreamingResponse(_cameras().direct(camera), media_type="multipart/x-mixed-replace;boundary=ffmpeg",
                             headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- écran Android (applis sans Home Assistant)

def _android() -> android_.Android:
    if "android" not in etat:
        s: cfg.Settings = etat["settings"]
        etat["android"] = android_.Android(Path(s.donnees) / "android.json", s.android_adb)
    return etat["android"]


# ---------------------------------------------------------------- tablette de la maison (alarme, voiture)

def _appareils() -> confiance_.Appareils:
    if "appareils" not in etat:
        etat["appareils"] = confiance_.Appareils(Path(etat["settings"].donnees) / "appareils.json")
    return etat["appareils"]


def appareil_de(request: Request) -> dict | None:
    """L'appareil approuvé qui fait la demande (en-tête X-Appareil, ou ?a= pour les images), s'il est sur le Wi-Fi."""
    if not reseau_local(request):
        return None
    return _appareils().verifier(request.headers.get("X-Appareil") or request.query_params.get("a"))


def _liens_applis() -> dict[str, dict]:
    s: cfg.Settings = etat["settings"]
    paquets = {"alarme": s.appli_android_alarme, "voiture": s.appli_android_voiture}
    try:  # sinon : l'appli du bouton Android appris pour cette catégorie
        for r in _android().raccourcis:
            if r.get("categorie") in paquets and not paquets[r["categorie"]] and r.get("paquet"):
                paquets[r["categorie"]] = r["paquet"]
    except Exception:  # noqa: BLE001
        pass
    return confiance_.liens_applis({"alarme": s.raccourci_ios_alarme, "voiture": s.raccourci_ios_voiture}, paquets)


def _refus_tablette(categorie: str) -> str:
    quoi = confiance_.NOMS.get(categorie, "l'alarme et la voiture")
    return f"Commande de {quoi} : seulement sur la tablette de la maison, avec le code. Sinon, ouvre l'appli sur ton téléphone."


def exiger_tablette(request: Request, categorie: str = "") -> dict:
    """Alarme, voiture, écran Android : un appareil approuvé, sur le Wi-Fi de la maison, et le code saisi depuis
    moins de 15 minutes (en-tête X-Android-Jeton, ou ?j= pour les images)."""
    appareil = appareil_de(request)
    if not appareil:
        raise HTTPException(status_code=403, detail="🔒 " + _refus_tablette(categorie))
    a = _android()
    if not a.protege:
        raise HTTPException(status_code=423, detail="Mets d'abord un code (onglet Android › Réglages)")
    if not a.autorise(request.headers.get("X-Android-Jeton") or request.query_params.get("j")):
        raise HTTPException(status_code=423, detail="Saisis le code")
    return appareil


def android_deverrouille(request: Request) -> None:
    exiger_tablette(request)


_ANDROID = [Depends(verifier_jeton), Depends(android_deverrouille)]


class Approbation(BaseModel):
    nom: str = ""
    code: str = ""


@app.get("/v1/appareil", dependencies=[Depends(verifier_jeton)])
async def appareil_etat(request: Request):
    """Cet appareil : approuvé (la tablette de la maison) ou non, sur le Wi-Fi ou non ; liens pour ouvrir les applis."""
    a = appareil_de(request)
    return {"approuve": bool(a), "nom": a["nom"] if a else "", "local": reseau_local(request),
            "protege": _android().protege, "applis": _liens_applis()}


@app.post("/v1/appareil", dependencies=[Depends(verifier_jeton)])
async def appareil_approuver(demande: Approbation, request: Request):
    """Approuver la tablette : sur le Wi-Fi de la maison seulement, avec le code (le premier code se choisit ici)."""
    if not reseau_local(request):
        raise HTTPException(status_code=403, detail="Seulement depuis le Wi-Fi de la maison")
    a = _android()
    try:
        if not a.protege:
            a.definir_code(demande.code)
        a.deverrouiller(demande.code)  # même compteur d'essais que l'écran Android
        jeton = _appareils().approuver(demande.nom)
    except (android_.ErreurAndroid, ValueError) as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    log.info("Appareil approuvé : %s (%s)", demande.nom or "Tablette", request.client.host if request.client else "?")
    return {"jeton": jeton, "jeton_code": a.deverrouiller(demande.code)}


@app.get("/v1/appareils", dependencies=_ANDROID)
async def appareils_liste():
    return _appareils().liste()


@app.delete("/v1/appareils/{ident}", dependencies=_ANDROID)
async def appareil_retirer(ident: str):
    if not _appareils().retirer(ident):
        raise HTTPException(status_code=404, detail="Appareil inconnu")
    return {"ok": True}


class CodeAndroid(BaseModel):
    code: str = ""
    ancien: str = ""


@app.post("/v1/android/deverrouiller", dependencies=[Depends(verifier_jeton)])
async def android_deverrouiller(demande: CodeAndroid, request: Request):
    if not appareil_de(request):
        raise HTTPException(status_code=403, detail="🔒 " + _refus_tablette(""))
    try:
        return {"jeton": _android().deverrouiller(demande.code)}
    except android_.ErreurAndroid as e:
        raise HTTPException(status_code=403, detail=str(e)) from e


@app.post("/v1/android/verrouiller", dependencies=[Depends(verifier_jeton)])
async def android_verrouiller(request: Request):
    _android().verrouiller(request.headers.get("X-Android-Jeton"))
    return {"ok": True}


@app.put("/v1/android/code", dependencies=[Depends(verifier_jeton)])
async def android_code(demande: CodeAndroid, request: Request):
    """Mettre, changer ou enlever (code vide) le code. Le premier code : depuis le Wi-Fi ; ensuite, sur la tablette."""
    if _android().protege:
        exiger_tablette(request)
        if not demande.code and _appareils().liste():
            raise HTTPException(status_code=400, detail="Le code protège l'alarme et la voiture : change-le, sans l'enlever")
    elif not reseau_local(request):
        raise HTTPException(status_code=403, detail="Seulement depuis le Wi-Fi de la maison")
    try:
        _android().definir_code(demande.code, demande.ancien)
    except android_.ErreurAndroid as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True, "protege": _android().protege}


def _erreur_android(e: Exception) -> HTTPException:
    return HTTPException(status_code=400 if isinstance(e, android_.ErreurAndroid) else 503, detail=str(e))


class AdresseAndroid(BaseModel):
    adresse: str
    code: str = ""  # Android 11+ : code d'association du « Débogage sans fil »
    associer: str = ""  # adresse d'association (IP:port), différente de celle de connexion


class GesteAndroid(BaseModel):
    type: str  # toucher, glisser, touche, texte
    x: float = 0
    y: float = 0
    x2: float = 0
    y2: float = 0
    ms: int = 300
    touche: str = ""
    texte: str = ""


@app.get("/v1/android", dependencies=[Depends(verifier_jeton)])
async def android_etat(request: Request):
    """Appareil relié (modèle, version, taille d'écran) et boutons enregistrés ; {"verrouille": true} sans le code."""
    a = _android()
    if not appareil_de(request):
        return {"verrouille": True, "tablette": False, "protege": a.protege, "raccourcis": _boutons_publics(a)}
    if not a.autorise(request.headers.get("X-Android-Jeton")) or not a.protege:
        return {"verrouille": True, "protege": a.protege, "raccourcis": _boutons_publics(a)}
    return await a.etat() | {"raccourcis": _boutons_publics(a), "journal": a.journal}


def _boutons_publics(a: android_.Android) -> list[dict]:
    """Les boutons sans les vignettes d'écran (inutiles à la page, et plus légers)."""
    return [r | {"etapes": [{k: v for k, v in e.items() if k != "repere"} | ({"verifie": True} if e.get("repere") else {}) for e in r["etapes"]]}
            for r in a.raccourcis]


@app.get("/v1/android/repere", dependencies=_ANDROID, include_in_schema=False)
async def android_repere(x: float, y: float):
    """Vignette de l'écran autour d'un toucher, gardée avec le geste enregistré pour vérifier l'écran au moment de le rejouer."""
    try:
        return {"repere": base64.b64encode(await _android().repere(x, y)).decode()}
    except (android_.ErreurAndroid, asyncio.TimeoutError) as e:
        raise _erreur_android(e) from e


@app.get("/v1/android/raccourcis", dependencies=[Depends(verifier_jeton)])
async def android_raccourcis():
    """Les boutons seulement (sans interroger l'appareil) : pour la page Maison."""
    return {"raccourcis": _boutons_publics(_android()), "adresse": _android().adresse, "journal": _android().journal}


@app.put("/v1/android/adresse", dependencies=_ANDROID)
async def android_adresse(demande: AdresseAndroid):
    a = _android()
    try:
        if demande.code:
            await a.associer(demande.associer or demande.adresse, demande.code)
        a.changer_adresse(demande.adresse)
        return await a.etat()
    except android_.ErreurAndroid as e:
        raise _erreur_android(e) from e


@app.get("/v1/android/image", dependencies=_ANDROID, include_in_schema=False)
async def android_image():
    try:
        return Response(await _android().image(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except (android_.ErreurAndroid, asyncio.TimeoutError) as e:
        raise _erreur_android(e) from e


@app.get("/v1/android/direct", dependencies=_ANDROID, include_in_schema=False)
async def android_direct():
    a = _android()
    try:
        await a.connecter()
        await a.taille()
    except android_.ErreurAndroid as e:
        raise _erreur_android(e) from e
    return StreamingResponse(a.direct(), media_type="multipart/x-mixed-replace;boundary=ffmpeg", headers={"Cache-Control": "no-store"})


@app.post("/v1/android/geste", dependencies=_ANDROID)
async def android_geste(g: GesteAndroid):
    a = _android()
    try:
        if g.type == "toucher":
            await a.toucher(g.x, g.y)
        elif g.type == "glisser":
            await a.glisser(g.x, g.y, g.x2, g.y2, g.ms)
        elif g.type == "touche":
            await a.touche(g.touche)
        elif g.type == "texte":
            await a.texte(g.texte)
        else:
            raise android_.ErreurAndroid("geste inconnu")
    except android_.ErreurAndroid as e:
        raise _erreur_android(e) from e
    return {"ok": True}


@app.get("/v1/android/applis", dependencies=_ANDROID)
async def android_applis():
    try:
        return {"applis": await _android().applis()}
    except android_.ErreurAndroid as e:
        raise _erreur_android(e) from e


class LancerAppli(BaseModel):
    paquet: str


@app.post("/v1/android/lancer", dependencies=_ANDROID)
async def android_lancer(demande: LancerAppli):
    try:
        await _android().lancer(demande.paquet)
    except android_.ErreurAndroid as e:
        raise _erreur_android(e) from e
    return {"ok": True}


@app.post("/v1/android/raccourcis", dependencies=_ANDROID)
async def android_enregistrer(raccourci: dict):
    try:
        r = _android().enregistrer(raccourci)
        return next(x for x in _boutons_publics(_android()) if x["id"] == r["id"])
    except android_.ErreurAndroid as e:
        raise _erreur_android(e) from e


@app.delete("/v1/android/raccourcis/{ident}", dependencies=_ANDROID)
async def android_supprimer(ident: str):
    _android().supprimer(ident)
    return {"ok": True}


@app.post("/v1/android/raccourcis/{ident}/lancer", dependencies=[Depends(verifier_jeton)])
async def android_executer(ident: str, request: Request):
    """Un bouton appris. Alarme et voiture : seulement sur la tablette de la maison, avec le code."""
    r = next((x for x in _android().raccourcis if x["id"] == ident), None)
    if r and (r.get("activation") or r.get("categorie") in ("alarme", "voiture")):
        exiger_tablette(request, r.get("categorie", ""))
    try:
        r = await _android().executer(ident)
    except android_.ErreurAndroid as e:
        raise _erreur_android(e) from e
    return {"ok": True, "nom": r["nom"]}


@app.get("/v1/musique/radios", dependencies=[Depends(verifier_jeton)])
async def radios():
    """Radios en direct : écoutées dans le navigateur, ou sur une enceinte (action « radio », valeur = rang)."""
    return maison.RADIOS


@app.get("/v1/plex", dependencies=[Depends(verifier_jeton)])
async def plex_apercu():
    """En cours, à reprendre et ajouts récents sur ton serveur Plex (PLEX_URL et PLEX_TOKEN dans .env)."""
    return await _plex().apercu()


@app.get("/v1/plex/image", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def plex_image(chemin: str):
    try:
        contenu, type_ = await _plex().image(chemin)
    except (plex_.PlexIndisponible, httpx.HTTPError) as e:
        raise HTTPException(status_code=404, detail="Image indisponible") from e
    return Response(contenu, media_type=type_, headers={"Cache-Control": "max-age=86400"})


@app.get("/v1/ponts", dependencies=[Depends(verifier_jeton)])
async def ponts_etat():
    """Alexa (Matter) et HomeKit : en ligne, appairé, code d'appairage."""
    return _partage().etat_ponts()


@app.put("/v1/ponts/choix", dependencies=[Depends(verifier_jeton)])
async def ponts_choix(choix: ChoixPont):
    try:
        _partage().choisir(choix.entite, choix.pour, choix.visible)
    except maison.ActionRefusee as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True}


@app.get("/v1/ponts/qr/{pour}.svg", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def ponts_qr(pour: str):
    from .installation import qr_svg

    code = _partage().etat_ponts().get(pour, {}).get("qr")
    if not code:
        raise HTTPException(status_code=404, detail="Pont pas encore prêt")
    return Response(qr_svg(code), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


# Appelés par les ponts (conteneur beta-ponts : Matter pour Alexa, HAP pour HomeKit)
@app.get("/v1/ponts/etat", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def ponts_elements(pour: str = "alexa"):
    return {"items": _partage().elements(maison.appareils(await _maison_brute()), pour)}


@app.post("/v1/ponts/commande", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def ponts_commande(demande: CommandePont):
    appareil = next((a for a in maison.appareils(await _maison_brute()) if a["id"] == demande.key), None)
    if not appareil:
        raise HTTPException(status_code=404, detail="appareil inconnu")
    try:
        domaine, service, donnees = _partage().commande(appareil, demande.patch, demande.pour)
        await etat["routeur"].ha.service(domaine, service, donnees)
    except maison.ActionRefusee as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Home Assistant a refusé") from e
    _maison_cache["valeur"] = None
    log.info("%s : %s %s", demande.pour, demande.key, demande.patch)
    return {"ok": True}


@app.post("/v1/ponts/statut", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def ponts_statut(statut: dict):
    _partage().statut = {**statut, "recu": time.time()}
    return {"ok": True}


@app.get("/sante")
async def sante():
    routeur: Routeur = etat["routeur"]
    return {
        "beta": "ok",
        "home_assistant": await routeur.ha.en_ligne(),
        "ia_web": routeur.ia is not None and routeur.ia.disponible("automatisations"),
        "ia": routeur.ia.resume() if routeur.ia else {},
    }


# ---------------------------------------------------------------- alertes, énergie, résumé, sauvegarde

def _etat_sauvegarde() -> dict:
    """État de la sauvegarde de la nuit (fichier écrit par le conteneur beta-sauvegarde)."""
    dossier = Path(etat["settings"].sauvegardes)
    fichier = dossier / "etat.json"
    if not fichier.exists():
        return {"existe": False}
    try:
        info = json.loads(fichier.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"existe": True, "erreur": "état illisible"}
    archives = sorted(dossier.glob("beta-*.tar.gz"))
    return {"existe": True, **info, "archives": len(archives), "taille_totale": sum(a.stat().st_size for a in archives)}


async def _surveiller_en_boucle() -> None:
    """Toutes les minutes : la maison, les services et la sauvegarde ; les alertes partent sur le téléphone."""
    await asyncio.sleep(30)  # laisse les autres services démarrer
    while True:
        try:
            donnees = await _maison_brute()
            toutes = donnees.get("appareils", [])
            nouvelles = etat["surveillance"].verifier(
                toutes, maison.groupes(toutes, donnees.get("appareils_ha", {}), True), donnees.get("personnes", []),
                await _services(), _etat_sauvegarde())
            for a in nouvelles:
                log.info("Alerte : %s : %s", a.titre, a.message)
                notifications.envoyer(a.titre, a.message, a.niveau)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # Home Assistant arrêté, etc. : on réessaie à la minute suivante
            log.info("Surveillance impossible ce tour-ci : %s", e)
        await asyncio.sleep(60)


@app.get("/v1/alertes", dependencies=[Depends(verifier_jeton)])
async def liste_alertes():
    s: cfg.Settings = etat["settings"]
    return {"actives": s.alertes, "destinations": notifications.resume(),
            "alertes": [a.__dict__ for a in etat["surveillance"].historique]}


@app.post("/v1/alertes/test", dependencies=[Depends(verifier_jeton)])
async def tester_alertes():
    """Envoie une notification d'essai à chaque destination et dit ce qui a marché."""
    if not notifications.destinations():
        raise HTTPException(status_code=400, detail="Aucune destination : remplis NOTIFICATIONS dans .env")
    resultats = await asyncio.to_thread(notifications.envoyer_maintenant, "🔔 Bêta", "Les alertes de la maison arrivent bien ici.",
                                        "", None, "urgence")  # « urgence » : les destinations @urgent (SMS) sont testées aussi
    return {notifications.masquer(d): r for d, r in resultats.items()}


@app.get("/v1/liens", dependencies=[Depends(verifier_jeton)])
async def liens():
    """Ce qui est installé à côté de Bêta, pour les raccourcis de l'accueil."""
    return {"immich": etat["settings"].immich}


@app.get("/v1/sauvegarde", dependencies=[Depends(verifier_jeton)])
async def etat_sauvegarde():
    return _etat_sauvegarde()


_energie_cache: dict = {"instant": 0.0, "valeur": None}


async def _energie(fraiche: bool = False) -> dict:
    """Bilan énergie, gardé 5 minutes (les statistiques de Home Assistant sont calculées toutes les 5 minutes)."""
    if not fraiche and _energie_cache["valeur"] and time.monotonic() - _energie_cache["instant"] < 300:
        return _energie_cache["valeur"]
    appareils = (await _maison_brute()).get("appareils", [])
    capteurs, _ = energie_.capteurs(appareils, tous=True, general=etat["settings"].compteur_general)  # avec la production solaire et la réinjection
    debut = (datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=31)).isoformat()
    avertissement = ""
    try:
        stats = await etat["routeur"].ha.statistiques([c["id"] for c in capteurs], debut,
                                                      "hour" if _tarif().mode == "hphc" else "day")
    except Exception as e:  # WebSocket refusé, ancienne version de Home Assistant…
        log.info("Statistiques d'énergie indisponibles : %s", e)
        stats, avertissement = {}, "Historique de consommation indisponible : seule la puissance actuelle est affichée."
    valeur = energie_.bilan(appareils, stats, _tarif(), general=etat["settings"].compteur_general) | {"avertissement": avertissement}
    _energie_cache.update(instant=time.monotonic(), valeur=valeur)
    return valeur


def _tarif() -> tarifs_.Tarif:
    if "tarif" not in etat:
        s: cfg.Settings = etat["settings"]
        etat["tarif"] = tarifs_.Tarif(Path(s.donnees) / "tarif.json", s.prix_kwh, s.prix_kwh_hp, s.prix_kwh_hc, s.heures_creuses)
    return etat["tarif"]


class ReglageTarif(BaseModel):
    mode: str = "base"  # base, hphc
    base: float | str = 0.2516
    hp: float | str = 0
    hc: float | str = 0
    heures_creuses: str = ""


@app.get("/v1/energie/tarif", dependencies=[Depends(verifier_jeton)])
async def tarif_etat():
    return _tarif().etat()


@app.put("/v1/energie/tarif", dependencies=[Depends(verifier_jeton)])
async def tarif_regler(r: ReglageTarif):
    """Tarif unique ou heures pleines / heures creuses (prix en € le kWh, plages « 22:00-06:00, 12:30-14:30 »)."""
    t = _tarif()
    try:
        t.regler(r.mode, r.base, r.hp if r.mode == "hphc" else (r.hp or t.hp), r.hc if r.mode == "hphc" else (r.hc or t.hc),
                 r.heures_creuses or tarifs_.ecrire_plages(t.plages))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    _energie_cache["valeur"] = None
    revues = _veille().recalculer_charges(t)  # les recharges déjà notées, au nouveau prix
    return t.etat() | {"recharges_recalculees": revues}


class ReglageAbonnement(BaseModel):
    kva: float | str | None = None
    delestage: bool | None = None
    courant_min: int | None = None
    notifier_delestage: bool | None = None
    alerte: bool | None = None
    seuil_alerte: int | None = None


async def _etat_abonnement() -> dict:
    elec, donnees = _electricite(), await _maison_brute()
    appareils = donnees.get("appareils", [])
    generale = veille_.puissance_generale(appareils, etat["settings"].compteur_general)
    b = _borne()
    return {"reglages": dataclasses.asdict(elec.reglages), "paliers": electricite_.PALIERS_KVA, "seuils": electricite_.SEUILS_ALERTE,
            "puissance_w": generale, "compteur_general": generale is not None,
            "pic_jour": elec.pic(1), "pic_30j": elec.pic(30), "conseil": elec.conseil(),
            "kva_linky": electricite_.kva_detecte(appareils), "journal": elec.journal[-8:][::-1],
            "borne": {"presente": bool(b), "ralentie": _veille().ralentie, "courant": (b or {}).get("courant_max"),
                      "courant_max": etat["settings"].borne_courant_max}}


@app.get("/v1/energie/abonnement", dependencies=[Depends(verifier_jeton)])
async def abonnement_etat():
    """Abonnement (kVA), délestage de la borne, alerte, pics de puissance et conseil."""
    return await _etat_abonnement()


@app.put("/v1/energie/abonnement", dependencies=[Depends(verifier_jeton)])
async def abonnement_regler(r: ReglageAbonnement):
    """Change l'abonnement ou le délestage depuis Bêta home. Arrêter le délestage pendant qu'il bride la borne
    lui rend tout de suite son courant maximum (Bêta ne garde jamais une borne bridée pour rien)."""
    elec, w = _electricite(), _veille()
    try:
        elec.regler(**r.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not elec.reglages.delestage and w.ralentie:
        b = _borne()
        w.liberer()
        if b and b["entites"].get("courant"):
            await _services_ha([("number", "set_value", {"entity_id": b["entites"]["courant"], "value": etat["settings"].borne_courant_max})])
    return await _etat_abonnement()


class ReglageRoutines(BaseModel):
    oublis: bool | None = None
    oublis_minutes: int | None = None
    volets_auto: bool | None = None
    volets_temperature: float | str | None = None
    volets_position: int | None = None
    orientations: dict | None = None
    arrivee: list[str] | None = None
    arrivee_auto: bool | None = None
    arrivee_lumieres_nuit: bool | None = None
    rapport_mois: bool | None = None


async def _etat_routines() -> dict:
    r, donnees = _routines(), await _maison_brute()
    appareils = donnees.get("appareils", [])
    dom = donnees.get("domicile") or {}
    soleil = routines_.soleil(dom["lat"], dom["lon"]) if dom.get("lat") is not None else None
    volets = [{"id": a["id"], "nom": a.get("nom", a["id"]), "piece": a.get("piece", ""),
               "position": (a.get("attr") or {}).get("current_position"), "orientation": r.reglages.orientations.get(a["id"], ""),
               "ferme_par_beta": a["id"] in r.volets_fermes}
              for a in appareils if a["id"].startswith("cover.") and not routines_.volet_interdit(a) and not a.get("technique")]
    return {"reglages": dataclasses.asdict(r.reglages), "volets": volets, "orientations": list(routines_.ORIENTATIONS),
            "soleil": {"hauteur": soleil[0], "azimut": soleil[1]} if soleil else None,
            "temperature": veille_._nombre((donnees.get("meteo") or {}).get("temperature")), "saison": _modes().saison(),
            "candidats_arrivee": routines_.candidats_arrivee(appareils), "domicile": bool(dom.get("lat") is not None)}


@app.get("/v1/routines", dependencies=[Depends(verifier_jeton)])
async def routines_etat():
    """Appareils oubliés, volets selon le soleil, « J'arrive », rapport du mois."""
    return await _etat_routines()


@app.put("/v1/routines", dependencies=[Depends(verifier_jeton)])
async def routines_regler(r: ReglageRoutines):
    """Réglé d'un clic dans Bêta home : c'est ce clic qui autorise Bêta à fermer et rouvrir les volets choisis
    tout seul (jamais porte de garage, portail ni portes)."""
    try:
        _routines().regler(r.model_dump(), (await _maison_brute()).get("appareils", []))
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return await _etat_routines()


@app.get("/v1/routines/rapport", dependencies=[Depends(verifier_jeton)])
async def routines_rapport(envoyer: bool = False):
    """Le rapport du mois écoulé, tout de suite (envoyer=1 : aussi sur Discord)."""
    texte = await _rapport_mensuel((await _maison_brute()).get("appareils", []), forcer=True)
    if envoyer:
        _envoyer(veille_.Message("rapport_mois", "📊 Le mois à la maison", texte))
    return {"texte": texte}


# ---------------------------------------------------------------- vie quotidienne : mémoire, cinéma, souvenirs, trajets,
# carnet de la voiture, Wi-Fi, invités, plantes, courses (logique dans quotidien.py)
def _quotidien() -> quotidien_.Quotidien:
    if "quotidien" not in etat:
        etat["quotidien"] = quotidien_.Quotidien.charger(Path(etat["settings"].donnees) / "quotidien.json")
    return etat["quotidien"]


def _memoire() -> quotidien_.Memoire:
    if "memoire" not in etat:
        etat["memoire"] = quotidien_.Memoire.charger(Path(etat["settings"].donnees) / "memoire.json")
    return etat["memoire"]


async def _duree_trajet(t: dict, depart: dict | None) -> dict | None:
    """Durée avec trafic (TomTom) ; sinon celle du calcul d'itinéraire du NAS (sans trafic)."""
    if not depart or depart.get("lat") is None:
        return None
    s: cfg.Settings = etat["settings"]
    d = await quotidien_.duree_tomtom(s.trafic_cle, (depart["lat"], depart["lon"]), (t["lat"], t["lon"]))
    if d:
        return d | {"trafic": True}
    try:
        it = await _carte().itineraire([(depart["lat"], depart["lon"]), (t["lat"], t["lon"])])
    except Exception:  # noqa: BLE001
        return None
    return {"minutes": round(it["minutes"]), "sans_trafic": round(it["minutes"]), "retard": 0, "km": it.get("km"), "trafic": False} if it.get("minutes") else None


async def _pluie_du_jour() -> float | None:
    return ((await _outil_du_jour()).get("weather") or {}).get("rain")


async def _quotidien_veille(donnees: dict, appareils: list[dict], personnes: list[dict], v: dict | None,
                            maintenant: datetime | None = None) -> None:
    q, quand = _quotidien(), maintenant or datetime.now()
    jour, r = quand.date().isoformat(), q.reglages
    # carnet de la voiture : le compteur une fois par jour, et la révision
    km = veille_._nombre(((v or {}).get("champs", {}).get("kilometrage") or {}).get("etat"))
    quotidien_.noter_km(q, km, jour)
    texte = quotidien_.alerte_revision(q, km)
    if texte:
        _envoyer(veille_.Message("revision", "🔧 Entretien de la voiture", texte))
    # nouvel appareil sur le Wi-Fi (alerte seulement, rien n'est bloqué)
    if r.wifi_alerte:
        for a in quotidien_.nouveaux_traceurs(q, appareils):
            _envoyer(veille_.Message(f"wifi:{a['id']}", "📶 Nouvel appareil sur le réseau",
                                     f"{a.get('nom', a['id'])} vient d'apparaître ({a['id']}). Si tu ne le connais pas, change le mot de passe du Wi-Fi.",
                                     niveau="attention"))
    # courses : quelqu'un arrive au supermarché
    s: cfg.Settings = etat["settings"]
    for p in quotidien_.arrivees_magasin(q, personnes):
        if r.courses_magasin and s.beta_tool_jeton:
            articles = await resume_.courses_beta_tool(s.beta_tool_url, s.beta_tool_jeton)
            texte = quotidien_.message_courses(p.get("nom", "Quelqu'un"), p["zone"], articles or [])
            if texte:
                _envoyer(veille_.Message(f"courses:{p['id']}", "🛒 Liste de courses", texte))
    # l'arrosage coupé hier pour la pluie est rétabli le lendemain matin
    if q.arrosage_a_retablir and q.arrosage_a_retablir != jour and quand.hour >= 5:
        entite = r.arrosage
        q.arrosage_a_retablir = ""
        q.enregistrer()
        if entite.split(".", 1)[0] in ("switch", "input_boolean"):
            await _services_ha([(entite.split(".", 1)[0], "turn_on", {"entity_id": entite})])
    # le matin : plantes et arrosage (une fois), trajets habituels
    if 7 <= quand.hour < 10 and q.une_fois_par_jour("plantes", jour):
        conseil = quotidien_.conseil_arrosage(await _pluie_du_jour(), quotidien_.plantes_seches(appareils, r.plantes_seuil), r.arrosage)
        if conseil:
            _envoyer(veille_.Message("arrosage", "🌱 Jardin", conseil[0], conseil[1]))
    for t in quotidien_.trajets_a_verifier(r, quand):
        if not q.une_fois_par_jour(f"trajet:{t['nom']}", jour):
            continue
        d = await _duree_trajet(t, donnees.get("domicile"))
        texte = quotidien_.message_trajet(t, d, r.trafic_seuil) if d and d.get("trafic") else None
        if texte:
            _envoyer(veille_.Message(f"trajet:{t['nom']}", "🚗 Pars plus tôt", texte, niveau="attention"))


async def _bouton_quotidien(ident: str, par: str) -> str:
    """Boutons « Fait » / « Dans 1 h » des rappels de Bêta Tool, et ceux de l'arrosage (seulement sur ton clic)."""
    s: cfg.Settings = etat["settings"]
    if ident.startswith("rappel:"):
        _, action, rid = ident.split(":")
        if not s.beta_tool_jeton:
            return "Bêta Tool n'est pas relié (BETA_TOOL_JETON)."
        return await resume_.rappel_beta_tool(s.beta_tool_url, s.beta_tool_jeton, rid, action, par) or "Bêta Tool ne répond pas."
    q = _quotidien()
    entite = q.reglages.arrosage
    if not entite:
        return "Choisis d'abord l'arrosage dans Bêta home › Options › Quotidien."
    domaine = entite.split(".", 1)[0]
    if ident == "arrosage:sauter":
        if domaine == "valve":
            await _services_ha([("valve", "close_valve", {"entity_id": entite})])
            return "⏸ Arrosage fermé."
        await _services_ha([(domaine, "turn_off", {"entity_id": entite})])
        q.arrosage_a_retablir = datetime.now().date().isoformat()
        q.enregistrer()
        return "⏸ Pas d'arrosage aujourd'hui : je le remets en route demain matin."
    minutes = q.reglages.arrosage_minutes
    await _services_ha([("valve", "open_valve", {"entity_id": entite}) if domaine == "valve" else (domaine, "turn_on", {"entity_id": entite})])

    async def arreter():
        await asyncio.sleep(minutes * 60)
        await _services_ha([("valve", "close_valve", {"entity_id": entite}) if domaine == "valve" else (domaine, "turn_off", {"entity_id": entite})])
    _tache(arreter(), "fin de l'arrosage")
    return f"🚿 J'arrose {minutes} min."


async def _commande_quotidien(intention: commandes.Intention) -> Resultat:
    t = intention.type
    if t == "memoire":
        m, quoi = _memoire(), intention.detail
        if intention.action == "retenir":
            try:
                note = m.retenir(quoi)
            except ValueError as e:
                return Resultat(str(e), "memoire")
            return Resultat(f"C'est noté : {note['texte'].rstrip('.')}.", "memoire")
        if intention.action == "oublier":
            partis = m.oublier(quoi)
            return Resultat(f"J'ai oublié : {partis[0]['texte'].rstrip('.')}." if len(partis) == 1 else
                            f"J'ai oublié {len(partis)} choses." if partis else "Je n'avais rien retenu là-dessus.", "memoire")
        reponse = quotidien_.reponse_memoire(m.chercher(quoi))
        if reponse:
            return Resultat(reponse, "memoire")
        try:  # « où est papa ? » : la position de la personne
            personnes = (await _maison_brute()).get("personnes", [])
        except HTTPException:
            personnes = []
        cible = next((p for p in personnes if quotidien_.simple(p.get("nom", "")).split(" ")[0] in quotidien_.simple(quoi).split()), None)
        if cible:
            lieu = {"home": "à la maison", "not_home": "pas à la maison"}.get(cible.get("etat"), f"à {cible.get('etat')}")
            return Resultat(f"{cible['nom']} est {lieu}.", "memoire")
        s: cfg.Settings = etat["settings"]
        if s.beta_tool_jeton:  # un papier, un colis : Bêta Tool sait peut-être
            reponse = await resume_.commande_beta_tool(s.beta_tool_url, s.beta_tool_jeton, intention.texte)
            if reponse and not reponse.startswith("Je n'ai pas compris"):
                return Resultat(reponse, "beta_tool")
        return Resultat("Je ne sais pas. Dis-moi « retiens que… » la prochaine fois, et je m'en souviendrai.", "memoire")
    if t == "cinema":
        try:
            r = await cinema(Cinema(allumer=intention.action != "arreter"))
        except HTTPException as e:
            return Resultat(str(e.detail), "refus")
        return Resultat(r["texte"], "cinema")
    if t == "carnet":
        c = quotidien_.carnet(_quotidien(), _veille().charges)
        if c["compteur"] is None:
            return Resultat("Je n'ai pas encore le kilométrage de la voiture (capteur odomètre de FordPass).", "carnet")
        m = c["mois"][0]
        texte = f"Compteur : {c['compteur']} kilomètres."
        if m["km"] is not None:
            texte += f" Ce mois-ci, {m['km']} kilomètres"
            texte += f", {_fr(m['euros_100km'], 2)} euros aux 100 kilomètres" if m.get("euros_100km") else ""
            texte += "."
        if c["revision"]:
            texte += f" Prochaine révision dans {max(0, c['revision']['reste'])} kilomètres."
        return Resultat(texte, "carnet")
    if t == "trajet":
        trajets = _quotidien().reglages.trajets
        if not trajets:
            return Resultat("Ajoute d'abord tes trajets habituels dans Bêta home › Options › Quotidien.", "trajet")
        voulu = quotidien_.simple(intention.detail)
        cible = next((x for x in trajets if voulu and quotidien_.simple(x["nom"]) in voulu), trajets[0])
        try:
            domicile = (await _maison_brute()).get("domicile")
        except HTTPException:
            domicile = None
        d = await _duree_trajet(cible, domicile)
        return Resultat(quotidien_.phrase_trajet(cible, d) if d else "Je n'arrive pas à calculer le trajet.", "trajet")
    return Resultat("Je n'ai pas compris.", "erreur")


class Cinema(BaseModel):
    allumer: bool = True


@app.post("/v1/cinema", dependencies=[Depends(verifier_jeton)])
async def cinema(c: Cinema):
    """Mode cinéma : lumières tamisées, volets fermés (jamais garage, portail ni portes), Plex sur la télé."""
    r = _quotidien().reglages
    appels = quotidien_.appels_cinema(r, (await _maison_brute()).get("appareils", []), c.allumer)
    if not appels:
        raise HTTPException(status_code=400, detail="Choisis les lumières, les volets et la télé du mode cinéma dans Bêta home › Options › Quotidien.")
    await _services_ha(appels)
    _maison_cache["valeur"] = None
    return {"texte": ("Bonne séance ! 🍿" if c.allumer else "Fin de la séance, je rallume doucement."), "appels": len(appels)}


class ReglageQuotidien(BaseModel):
    cinema_lumieres: list[str] | None = None
    cinema_luminosite: int | None = None
    cinema_volets: list[str] | None = None
    cinema_media: str | None = None
    cinema_appli: str | None = None
    souvenirs: bool | None = None
    trajets: list[dict] | None = None
    trafic_seuil: int | None = None
    revision_km: int | None = None
    revision_derniere_km: int | None = None
    wifi_alerte: bool | None = None
    plantes_seuil: int | None = None
    arrosage: str | None = None
    arrosage_minutes: int | None = None
    courses_magasin: bool | None = None


async def _etat_quotidien() -> dict:
    q = _quotidien()
    try:
        appareils = (await _maison_brute()).get("appareils", [])
    except HTTPException:
        appareils = []
    def choix(dom: str, filtrer: bool = True) -> list[dict]:  # volets et interrupteurs : jamais garage, portail, portes, serrures
        return [{"id": a["id"], "nom": a.get("nom", a["id"]), "piece": a.get("piece", "")} for a in appareils
                if a["id"].startswith(dom) and not a.get("technique")
                and not (filtrer and (quotidien_.INTERDITS.search(f"{a['id']} {a.get('nom', '')}")
                                      or (a.get("attr") or {}).get("device_class") in ("garage", "gate", "door")))]
    s: cfg.Settings = etat["settings"]
    return {"reglages": dataclasses.asdict(q.reglages), "lumieres": choix("light.", False), "volets": choix("cover."),
            "medias": choix("media_player.", False), "cameras": choix("camera.", False),
            "arrosages": choix("switch.") + choix("valve.") + choix("input_boolean."),
            "plantes": quotidien_.plantes_seches(appareils, 101), "carnet": quotidien_.carnet(q, _veille().charges),
            "traceurs": len(q.traceurs), "trafic": bool(s.trafic_cle), "immich": bool(s.immich_cle),
            "invites": [{k: i[k] for k in ("jeton", "nom", "fin", "lumieres", "camera")} for i in q.invites if i["fin"] > time.time()]}


@app.get("/v1/quotidien", dependencies=[Depends(verifier_jeton)])
async def quotidien_etat():
    return await _etat_quotidien()


@app.put("/v1/quotidien", dependencies=[Depends(verifier_jeton)])
async def quotidien_regler(r: ReglageQuotidien):
    try:
        _quotidien().regler(r.model_dump())
    except (ValueError, TypeError, KeyError) as e:
        raise HTTPException(status_code=400, detail=str(e) or "Réglage invalide") from e
    return await _etat_quotidien()


# ---------------------------------------------------------------- la maison qui veille et qui parle : onduleur, vigilance,
# annonces, mots laissés, temps d'écran, mises à jour (logique dans foyer.py)
def _foyer() -> foyer_.Foyer:
    if "foyer" not in etat:
        etat["foyer"] = foyer_.Foyer.charger(Path(etat["settings"].donnees) / "foyer.json")
    return etat["foyer"]


_voix_cache: dict = {"t": 0.0, "liste": []}


async def _voix_ha() -> list[dict]:
    """Les voix (entités tts.*) de Home Assistant, gardées 10 minutes."""
    if time.monotonic() - _voix_cache["t"] > 600 or not _voix_cache["liste"]:
        try:
            liste = await etat["routeur"].ha.etats(["tts"])
        except (httpx.HTTPError, ValueError, KeyError):
            liste = []
        _voix_cache.update(t=time.monotonic(), liste=liste)
    return _voix_cache["liste"]


async def _annoncer(cibles: list[str], message: str) -> str | None:
    """Dit le message sur les enceintes ; renvoie la raison si c'est impossible."""
    r = _foyer().reglages
    if not cibles:
        return "Choisis d'abord les enceintes des pièces dans Bêta home › Options › Quotidien."
    tts = r.annonce_tts or next((x["id"] for x in await _voix_ha()), "")
    if not tts:
        return "Home Assistant n'a pas de voix (entité tts) : ajoute par exemple l'intégration Piper ou Google Translate."
    await _services_ha(foyer_.appel_annonce(r, tts, cibles, message))
    return None


def _toutes_enceintes(r: foyer_.ReglagesFoyer) -> list[str]:
    return sorted({m for liste in list(r.annonce_pieces.values()) + list(r.annonce_personnes.values()) for m in liste})


_maj_semaine: dict = {"cle": ""}


async def _mises_a_jour(forcer: bool = False) -> str | None:
    """Nouvelles versions des images figées dans docker-compose.yml (monté en lecture seule) et mises à jour de Home Assistant."""
    f, s = _foyer(), etat["settings"]
    try:
        compose = await asyncio.to_thread(Path(os.environ.get("BETA_COMPOSE", "/compose/docker-compose.yml")).read_text, encoding="utf-8")
    except OSError:
        compose = ""
    actuelles = {}
    if s.immich_url:  # la version d'Immich réellement en service
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                r = await c.get(s.immich_url.rstrip("/") + "/api/server/version", headers={"x-api-key": s.immich_cle} if s.immich_cle else {})
            if r.status_code == 200:
                d = r.json()
                actuelles["ghcr.io/immich-app/immich-server"] = f"v{d['major']}.{d['minor']}.{d['patch']}"
        except (httpx.HTTPError, ValueError, KeyError):
            pass
    images = await foyer_.verifier_mises_a_jour(compose, actuelles) if compose else []
    try:
        appareils = (await _maison_brute()).get("appareils", [])
    except HTTPException:
        appareils = []
    if forcer:
        f.versions = {}
    return foyer_.message_mises_a_jour(f, images, foyer_.mises_a_jour_ha(appareils))


async def _foyer_veille(appareils: list[dict], personnes: list[dict], maintenant: datetime | None = None) -> None:
    f, quand = _foyer(), maintenant or datetime.now()
    jour, r = quand.date().isoformat(), f.reglages
    # coupure de courant (onduleur)
    if r.onduleur:
        for cle, texte, niveau in foyer_.alertes_onduleur(f, foyer_.onduleurs(appareils)):
            _envoyer(veille_.Message(cle, "🔌 Onduleur", texte, niveau=niveau))
    # vigilance Météo-France
    if r.vigilance:
        for vg in foyer_.vigilances(appareils):
            a = foyer_.alerte_vigilance(f, vg, jour)
            if a:
                boutons = [{"id": "vigilance:volets", "titre": "🪟 Fermer les volets"}] if a[1] else []
                _envoyer(veille_.Message(f"vigilance:{vg['id']}", "⚠️ Vigilance Météo-France", a[0], boutons,
                                         niveau="alerte" if vg["niveau"] >= 4 else "attention"))
    # mots laissés : dits quand la personne rentre (2 min plus tard, le temps d'ouvrir la porte)
    if r.mots and f.mots:
        for p in foyer_.arrivees(f, personnes):
            prenom = (p.get("nom") or "").split(" ")[0]
            if not prenom or not foyer_.mots_pour(f, prenom):
                continue
            texte, _ = foyer_.lire_mots(f, prenom)
            cibles = next((m for k, m in r.annonce_personnes.items() if quotidien_.simple(k) == quotidien_.simple(prenom)), None) or _toutes_enceintes(r)

            async def dire(cibles=cibles, texte=texte, prenom=prenom):
                await asyncio.sleep(120)
                if await _annoncer(cibles, f"{prenom}, on t'a laissé un mot. {texte}"):
                    _envoyer(veille_.Message(f"mot:{prenom}", f"💌 Pour {prenom}", texte))  # pas d'enceinte : en notification
            _tache(dire(), "mot laissé")
    else:
        foyer_.arrivees(f, personnes)
    # temps d'écran (seulement s'il est allumé dans les options)
    etape = foyer_.etape_ecran(f, quand)
    if etape:
        nom = next((a.get("nom", r.ecran_entite) for a in appareils if a["id"] == r.ecran_entite), r.ecran_entite)
        cibles = r.annonce_pieces.get(r.ecran_piece) or _toutes_enceintes(r)
        if etape == "rappel":
            await _annoncer(cibles, f"Plus que {r.ecran_avance} minutes d'écran.")
        else:
            await _annoncer(cibles, "C'est l'heure d'arrêter les écrans.")
            _envoyer(veille_.Message("ecran", "🎮 Temps d'écran", f"Il est {r.ecran_heure.replace(':', 'h')} : c'est l'heure d'arrêter {nom}.",
                                     [{"id": "ecran:couper", "titre": f"⏻ Couper {nom}"}]))
    # mises à jour : le dimanche à partir de 10 h, une fois par semaine
    semaine = "%d-%02d" % quand.isocalendar()[:2]
    if r.mises_a_jour and quand.weekday() == 6 and quand.hour >= 10 and _maj_semaine["cle"] != semaine and f.une_fois("maj", semaine):
        _maj_semaine["cle"] = semaine

        async def verifier():
            texte = await _mises_a_jour()
            if texte:
                _envoyer(veille_.Message("maj", "⬆️ Mises à jour", texte))
        _tache(verifier(), "mises à jour")


async def _bouton_foyer(ident: str, par: str) -> str:
    """Fermer les volets choisis (vigilance) ou couper la console (temps d'écran) : seulement sur ton clic."""
    r = _foyer().reglages
    if ident == "vigilance:volets":
        appels = foyer_.appels_volets(r, (await _maison_brute()).get("appareils", []))
        if not appels:
            return "Choisis d'abord les volets dans Bêta home › Options › Quotidien."
        await _services_ha(appels)
        _maison_cache["valeur"] = None
        return f"🪟 {len(appels[0][2]['entity_id'])} volet(s) en train de se fermer."
    appels = foyer_.appel_couper(r.ecran_entite)
    if not appels:
        return "Choisis d'abord la console ou la télé dans Bêta home › Options › Quotidien."
    await _services_ha(appels)
    _maison_cache["valeur"] = None
    log.info("Temps d'écran : %s coupé par %s", r.ecran_entite, par or "?")
    return "⏻ C'est coupé."


async def _commande_foyer(intention: commandes.Intention) -> Resultat | None:
    f = _foyer()
    try:
        personnes = (await _maison_brute()).get("personnes", [])
    except HTTPException:
        personnes = []
    prenoms = [(p.get("nom") or "").split(" ")[0] for p in personnes if p.get("nom")]
    if intention.type == "annonce":
        a = foyer_.comprendre_annonce(intention.texte, f.reglages, prenoms + list(f.reglages.annonce_personnes))
        if a is None:
            return None
        if "erreur" in a:
            return Resultat(a["erreur"], "annonce")
        refus = await _annoncer(a["cibles"], a["message"])
        return Resultat(refus or f"C'est dit {a['ou']} : « {a['message']} »", "annonce")
    if intention.action == "laisser":
        compris = foyer_.comprendre_mot(intention.texte)
        if not compris:
            return Resultat("Dis par exemple « laisse un mot à Léa : n'oublie pas ta clé ».", "mot")
        mot = foyer_.laisser_mot(f, *compris)
        return Resultat(f"C'est noté, je le dirai à {mot['pour']} en rentrant.", "mot")
    texte, _ = foyer_.lire_mots(f, intention.detail or None)
    return Resultat(texte, "mot")


class ReglageFoyer(BaseModel):
    onduleur: bool | None = None
    vigilance: bool | None = None
    vigilance_jaune: bool | None = None
    vigilance_volets: list[str] | None = None
    annonce_tts: str | None = None
    annonce_pieces: dict[str, list[str]] | None = None
    annonce_personnes: dict[str, list[str]] | None = None
    annonce_enfants: list[str] | None = None
    annonce_volume: int | None = None
    mots: bool | None = None
    ecran: bool | None = None
    ecran_entite: str | None = None
    ecran_heure: str | None = None
    ecran_jours: list[int] | None = None
    ecran_avance: int | None = None
    ecran_piece: str | None = None
    mises_a_jour: bool | None = None


async def _etat_foyer() -> dict:
    f = _foyer()
    try:
        donnees = await _maison_brute()
    except HTTPException:
        donnees = {}
    appareils = donnees.get("appareils", [])
    def choix(dom: str) -> list[dict]:
        return [{"id": a["id"], "nom": a.get("nom", a["id"]), "piece": a.get("piece", "")} for a in appareils
                if a["id"].startswith(dom) and not a.get("technique") and not quotidien_.INTERDITS.search(f"{a['id']} {a.get('nom', '')}")
                and (a.get("attr") or {}).get("device_class") not in ("garage", "gate", "door")]
    return {"reglages": dataclasses.asdict(f.reglages), "voix": await _voix_ha(),
            "enceintes": choix("media_player."), "volets": choix("cover."),
            "ecrans": choix("switch.") + choix("media_player.") + choix("input_boolean."),
            "personnes": [(p.get("nom") or "").split(" ")[0] for p in donnees.get("personnes", []) if p.get("nom")],
            "pieces": sorted({a.get("piece") for a in appareils if a.get("piece")}),
            "onduleurs": foyer_.onduleurs(appareils), "vigilances": foyer_.vigilances(appareils),
            "mots": [{k: m[k] for k in ("id", "pour", "texte", "ts")} for m in f.mots]}


@app.get("/v1/foyer", dependencies=[Depends(verifier_jeton)])
async def foyer_etat():
    return await _etat_foyer()


@app.put("/v1/foyer", dependencies=[Depends(verifier_jeton)])
async def foyer_regler(r: ReglageFoyer):
    try:
        _foyer().regler(r.model_dump())
    except (ValueError, TypeError, KeyError) as e:
        raise HTTPException(status_code=400, detail=str(e) or "Réglage invalide") from e
    return await _etat_foyer()


class Annonce(BaseModel):
    texte: str
    ou: str = "partout"  # pièce, prénom, « enfants » ou « partout »


@app.post("/v1/annonce", dependencies=[Depends(verifier_jeton)])
async def annonce(a: Annonce):
    """Une annonce sur les enceintes (« À table ! » dans toute la maison)."""
    r, texte = _foyer().reglages, a.texte.strip()[:300]
    if not texte:
        raise HTTPException(status_code=400, detail="Quel message ?")
    cibles, pour, genre = foyer_._cibles(a.ou, r, list(r.annonce_personnes))
    refus = await _annoncer(cibles or [], texte)
    if refus:
        raise HTTPException(status_code=400, detail=refus)
    return {"texte": f"C'est dit {foyer_.phrase_ou(pour, genre)} : « {texte} »", "pour": pour}


class MotLaisse(BaseModel):
    pour: str
    texte: str


@app.post("/v1/mots", dependencies=[Depends(verifier_jeton)])
async def mot_laisser(m: MotLaisse):
    try:
        return foyer_.laisser_mot(_foyer(), m.pour, m.texte)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/v1/mots/{ident}", dependencies=[Depends(verifier_jeton)])
async def mot_effacer(ident: str):
    f = _foyer()
    avant = len(f.mots)
    f.mots = [m for m in f.mots if m["id"] != ident]
    f.enregistrer()
    if len(f.mots) == avant:
        raise HTTPException(status_code=404, detail="Mot inconnu")
    return {"ok": True}


@app.get("/v1/mises-a-jour", dependencies=[Depends(verifier_jeton)])
async def mises_a_jour():
    """Vérifie tout de suite les nouvelles versions (rien n'est installé : la mise à jour reste à faire à la main)."""
    return {"texte": await _mises_a_jour(forcer=True) or "Tout est à jour (pour les images à version figée et Home Assistant)."}


# ---------------------------------------------------------------- clés d'API (Bêta Nova sur le téléphone, par Tailscale…)
def verifier_maitre(request: Request, identifiants: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    """BETA_TOKEN ou la maison : une clé d'API ne peut pas créer ni révoquer de clé."""
    verifier_jeton(request, identifiants)
    if getattr(request.state, "cle", None):
        raise HTTPException(status_code=403, detail="Une clé d'API ne peut pas gérer les clés")


class NouvelleCle(BaseModel):
    nom: str
    droits: list[str] = ["commandes"]
    origines: list[str] = []  # adresse de l'appli web (ex. https://nova.exemple.fr)
    jours: int = 0  # 0 = sans fin


class PauseCle(BaseModel):
    minutes: int = Field(0, ge=0, le=60 * 24 * 365)  # 0 = jusqu'à ce qu'on la relance


@app.get("/v1/cles", dependencies=[Depends(verifier_maitre)])
async def cles_liste(request: Request):
    k = _cles()
    return {"cles": [cles_.Cles.publique(c) | k.resume(c["id"]) for c in k.cles], "droits": cles_.DROITS,
            "adresse": str(request.base_url).rstrip("/"), "journal": k.journal_de(None, 30), **k.etat_pause()}


def _pause(k: cles_.Cles, ident: str, minutes: int | None) -> dict:
    """minutes None : relancer. ident « tout » : toute l'API."""
    if not (k.reprendre(ident) if minutes is None else k.mettre_en_pause(ident, minutes)):
        raise HTTPException(status_code=404, detail="Clé inconnue")
    log.info("API %s : %s", "relancée" if minutes is None else f"en pause ({minutes or 'sans fin'} min)", ident)
    return {"ok": True, **k.etat_pause()}


@app.post("/v1/cles/{ident}/pause", dependencies=[Depends(verifier_maitre)])
async def cles_pause(ident: str, p: PauseCle):
    """Met une clé (ou « tout » : toute l'API de Bêta Home) en pause : ses appels reçoivent 423 jusqu'à la fin de la pause."""
    return _pause(_cles(), ident, p.minutes)


@app.delete("/v1/cles/{ident}/pause", dependencies=[Depends(verifier_maitre)])
async def cles_reprendre(ident: str):
    return _pause(_cles(), ident, None)


@app.get("/v1/cles/{ident}/journal", dependencies=[Depends(verifier_maitre)])
async def cles_journal(ident: str, nombre: int = 100):
    """Les derniers appels faits avec cette clé : heure, adresse (Tailscale : 100.x), méthode, chemin, réponse."""
    return {"appels": _cles().journal_de(ident, max(1, min(300, nombre)))}


@app.post("/v1/cles", dependencies=[Depends(verifier_maitre)])
async def cles_creer(n: NouvelleCle):
    """La clé n'est montrée qu'une fois : seule son empreinte est gardée sur le NAS."""
    try:
        cle, info = _cles().creer(n.nom, n.droits, n.origines, max(0, min(3650, n.jours)))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    log.info("Clé d'API créée : %s (%s)", info["nom"], ", ".join(info["droits"]))
    return {"cle": cle, **info}


@app.delete("/v1/cles/{ident}", dependencies=[Depends(verifier_maitre)])
async def cles_revoquer(ident: str):
    if not _cles().revoquer(ident):
        raise HTTPException(status_code=404, detail="Clé inconnue")
    return {"ok": True}


@app.get("/v1/moi", dependencies=[Depends(verifier_jeton)])
async def moi(request: Request):
    """Pour « Tester la connexion » dans une appli : qui je suis pour Bêta."""
    cle = getattr(request.state, "cle", None)
    if cle:
        return {"nom": cle["nom"], "droits": cle["droits"], "type": "cle"}
    return {"nom": "Bêta home", "droits": list(cles_.DROITS), "type": "maison" if not request.headers.get("authorization") else "jeton principal"}


# --- mémoire perso (Bêta IA › Mémoire)
class Note(BaseModel):
    texte: str


@app.get("/v1/memoire", dependencies=[Depends(verifier_jeton)])
async def memoire_liste(q: str = ""):
    m = _memoire()
    return {"notes": m.chercher(q) if q else m.notes}


@app.post("/v1/memoire", dependencies=[Depends(verifier_jeton)])
async def memoire_ajouter(n: Note):
    try:
        return _memoire().retenir(n.texte)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/v1/memoire/{ident}", dependencies=[Depends(verifier_jeton)])
async def memoire_effacer(ident: str):
    if not _memoire().oublier(ident if re.fullmatch(r"[0-9a-f]{8}", ident) else "§"):
        raise HTTPException(status_code=404, detail="Note inconnue")
    return {"ok": True}


# --- souvenirs Immich (fond d'écran de la tablette murale)
_souvenirs_cache: dict = {}


@app.get("/v1/souvenirs", dependencies=[Depends(verifier_jeton)])
async def souvenirs():
    """Les photos « il y a N ans aujourd'hui » d'Immich (la veille de la tablette les affiche en fond)."""
    s: cfg.Settings = etat["settings"]
    if not (s.immich_cle and _quotidien().reglages.souvenirs):
        return {"photos": []}
    jour = datetime.now().date().isoformat()
    if _souvenirs_cache.get("jour") != jour or time.time() - _souvenirs_cache.get("t", 0) > 3600:
        _souvenirs_cache.update(jour=jour, t=time.time(), photos=await quotidien_.souvenirs_immich(s.immich_url, s.immich_cle))
    return {"photos": [{"id": p["id"], "legende": quotidien_.legende_souvenir(p["annees"]), "url": f"/v1/souvenirs/{p['id']}.jpg"}
                       for p in _souvenirs_cache["photos"]]}


@app.get("/v1/souvenirs/{ident}.jpg", dependencies=[Depends(verifier_jeton)], include_in_schema=False)
async def souvenir_image(ident: str):
    s: cfg.Settings = etat["settings"]
    if not re.fullmatch(r"[0-9a-f-]{36}", ident) or ident not in {p["id"] for p in _souvenirs_cache.get("photos", [])}:
        raise HTTPException(status_code=404, detail="Photo inconnue")  # seulement les souvenirs du jour, pas toute la photothèque
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(f"{s.immich_url}/api/assets/{ident}/thumbnail", params={"size": "preview"}, headers={"x-api-key": s.immich_cle})
            r.raise_for_status()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail="Immich ne répond pas") from e
    return Response(r.content, media_type=r.headers.get("content-type", "image/jpeg"), headers={"Cache-Control": "max-age=86400"})


# --- accès invité : un lien qui expire, limité à quelques lumières et à la sonnette
class Invite(BaseModel):
    nom: str = "Invité"
    heures: float = 48
    lumieres: list[str] = []
    camera: str = ""


@app.post("/v1/invites", dependencies=[Depends(verifier_jeton)])
async def invite_creer(i: Invite, request: Request):
    try:
        inv = quotidien_.creer_invite(_quotidien(), i.nom, i.heures, i.lumieres, i.camera)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return inv | {"lien": f"{str(request.base_url).rstrip('/')}/invite/{inv['jeton']}"}


@app.delete("/v1/invites/{jeton}", dependencies=[Depends(verifier_jeton)])
async def invite_revoquer(jeton: str):
    if not quotidien_.revoquer_invite(_quotidien(), jeton):
        raise HTTPException(status_code=404, detail="Lien inconnu")
    return {"ok": True}


def _invite(jeton: str) -> dict:
    inv = quotidien_.invite_valide(_quotidien(), jeton)
    if not inv:
        raise HTTPException(status_code=404, detail="Ce lien a expiré ou n'existe pas.")
    return inv


@app.get("/invite/{jeton}", include_in_schema=False)
async def page_invite(jeton: str):
    _invite(jeton)
    return HTMLResponse((STATIQUE / "invite.html").read_text(encoding="utf-8"), headers={"Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"})


@app.get("/invite/{jeton}/etat", include_in_schema=False)
async def invite_etat(jeton: str):
    inv = _invite(jeton)
    appareils = {a["id"]: a for a in (await _maison_brute()).get("appareils", [])}
    return {"nom": inv["nom"], "fin": inv["fin"], "camera": bool(inv["camera"]),
            "lumieres": [{"id": e, "nom": appareils[e].get("nom", e), "etat": appareils[e].get("etat")} for e in inv["lumieres"] if e in appareils]}


class LumiereInvite(BaseModel):
    id: str
    allumer: bool


@app.post("/invite/{jeton}/lumiere", include_in_schema=False)
async def invite_lumiere(jeton: str, l: LumiereInvite):
    inv = _invite(jeton)
    if l.id not in inv["lumieres"]:  # seulement les lumières choisies pour ce lien
        raise HTTPException(status_code=403, detail="Lumière non autorisée")
    await _services_ha([("light", "turn_on" if l.allumer else "turn_off", {"entity_id": l.id})])
    _maison_cache["valeur"] = None
    return {"ok": True}


@app.get("/invite/{jeton}/camera.jpg", include_in_schema=False)
async def invite_camera(jeton: str):
    inv = _invite(jeton)
    if not inv["camera"]:
        raise HTTPException(status_code=404, detail="Pas de caméra pour ce lien")
    return await image_camera(inv["camera"])


class Arrivee(BaseModel):
    minutes: float | None = None
    auto: bool = False  # déclenché par le guidage, sans bouton touché


@app.post("/v1/carte/arrivee", dependencies=[Depends(verifier_jeton)])
async def carte_arrivee(a: Arrivee):
    """« J'arrive » : allume ce qui a été choisi dans Bêta home (lumières, chauffage, scène…), jamais l'alarme,
    les serrures, le garage ni le portail."""
    r = _routines()
    if a.auto and not r.reglages.arrivee_auto:
        raise HTTPException(status_code=403, detail="« J'arrive » automatique désactivé dans Bêta home")
    if not r.reglages.arrivee:
        raise HTTPException(status_code=400, detail="Choisis d'abord quoi préparer dans Bêta home › Options › J'arrive")
    donnees = await _maison_brute()
    dom = donnees.get("domicile") or {}
    nuit = routines_.soleil(dom["lat"], dom["lon"])[0] < 3 if dom.get("lat") is not None else True
    appels = []
    for appel in routines_.appels_arrivee(r.reglages.arrivee, donnees.get("appareils", []), nuit, r.reglages.arrivee_lumieres_nuit):
        try:
            _refus_saison(appel[2]["entity_id"], appel[1], appel[2])
            appels.append(appel)
        except maison.ActionRefusee:
            pass
    await _services_ha(appels)
    noms = {x["id"]: x.get("nom", x["id"]) for x in donnees.get("appareils", [])}
    faits = [noms.get(c[2]["entity_id"], c[2]["entity_id"]) for c in appels]
    if faits:
        dans = f" (arrivée dans {round(a.minutes)} min)" if a.minutes else ""
        _envoyer(veille_.Message("arrivee", "🏠 J'arrive", "Préparé" + dans + " : " + ", ".join(faits)))
    return {"faits": faits, "nuit": nuit}


@app.get("/v1/carte/trajet", dependencies=[Depends(verifier_jeton)])
async def carte_trajet(de: str, a: str, via: str = "", batterie: float | None = None, autonomie: float = 400,
                       reserve: float = 10, cible: float = 80):
    """Trajet en voiture électrique avec les arrêts recharge (bornes rapides ≥ 50 kW). Sans « batterie » :
    celle de la voiture lue dans Home Assistant."""
    if batterie is None:
        donnees = await _maison_brute()
        v = maison.voiture(donnees.get("voiture", []), etat["settings"].voiture_nom)
        batterie = veille_._nombre(((v or {}).get("champs", {}).get("batterie") or {}).get("etat"))
        if batterie is None:
            raise HTTPException(status_code=400, detail="Batterie de la voiture inconnue : indique-la")
    try:
        etapes = [carte_.point(de)] + [carte_.point(x) for x in via.split(";") if x.strip()] + [carte_.point(a)]
        return await _carte().trajet_recharges(etapes, batterie, autonomie, reserve, cible)
    except (carte_.ErreurCarte, httpx.HTTPError, ValueError) as e:
        raise _erreur_carte(e) from e


@app.get("/v1/siri", dependencies=[Depends(verifier_jeton)], response_class=PlainTextResponse)
async def siri_get(q: str):
    """Pour un raccourci Siri : la question en texte, la réponse de Bêta en texte (Siri la lit)."""
    return await _siri(q)


@app.post("/v1/siri", dependencies=[Depends(verifier_jeton)], response_class=PlainTextResponse)
async def siri_post(request: Request):
    try:
        corps = await request.json()
        texte = corps.get("texte") or corps.get("q") or "" if isinstance(corps, dict) else str(corps)
    except ValueError:
        texte = (await request.body()).decode("utf-8", "replace")
    return await _siri(texte)


async def _siri(texte: str) -> str:
    texte = (texte or "").strip()[:500]
    if not texte:
        raise HTTPException(status_code=400, detail="Rien entendu")
    r = await _repondre(texte, False, time.monotonic(), None, personne=None, confiance=1.0, mode=None)
    return r.reponse or "C'est fait."


@app.get("/v1/energie", dependencies=[Depends(verifier_jeton)])
async def page_energie(fraiche: bool = False):
    """Consommation par appareil et coût : aujourd'hui, hier, ce mois-ci, 30 jours ; puissance actuelle."""
    return await _energie(fraiche)


@app.get("/v1/maison/historique/{entite}", dependencies=[Depends(verifier_jeton)])
async def historique_entite(entite: str, heures: int = 24):
    """Valeurs d'un capteur sur les dernières heures (graphique de la fiche)."""
    if not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", entite):
        raise HTTPException(status_code=400, detail="Entité invalide")
    debut = (datetime.now(timezone.utc) - timedelta(hours=max(1, min(heures, 24 * 7)))).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        brut = await etat["routeur"].ha.historique(entite, debut)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail="Historique indisponible") from e
    return {"entite": entite, "points": energie_.points_historique(brut)}


async def _resume(perso: bool) -> dict:
    s: cfg.Settings = etat["settings"]
    try:
        donnees, injoignable = await _maison_brute(), ""
    except HTTPException as e:  # Home Assistant coupé : l'agenda, les colis et les alertes restent utiles
        donnees, injoignable = {}, f"Je n'arrive pas à joindre la maison ({e.detail})."
    groupes = maison.groupes(donnees.get("appareils", []), donnees.get("appareils_ha", {}))
    outil = await resume_.lire_beta_tool(s.beta_tool_url, s.beta_tool_jeton)
    nuit = time.time() - 12 * 3600
    alertes = [a for a in etat["surveillance"].historique
               if a.quand > nuit and a.cle.split(":")[0] in ("urgence", "absence", "service", "sauvegarde")]
    try:
        hier = (await _energie())["resume"]["hier"]
    except Exception:
        hier = None
    v = maison.voiture(donnees.get("voiture", []), s.voiture_nom)
    trajet = ""
    maintenant = datetime.now()
    prochains = [t for t in _quotidien().reglages.trajets if maintenant.weekday() in t.get("jours", []) and t["heure"] > maintenant.strftime("%H:%M")]
    if prochains and maintenant.hour < 11:  # le matin : combien de temps pour aller au travail
        d = await _duree_trajet(prochains[0], donnees.get("domicile"))
        trajet = quotidien_.phrase_trajet(prochains[0], d) if d else ""
    r = resume_.composer(donnees, groupes, outil, alertes, hier, perso, voiture=v, trajet=trajet)
    if injoignable:  # pas de « tout est calme » quand Bêta ne voit pas la maison
        r["morceaux"] = [injoignable if m == "Tout est calme à la maison." else m for m in r["morceaux"]]
        if injoignable not in r["morceaux"]:
            r["morceaux"].insert(1, injoignable)
        r["texte"] = " ".join(r["morceaux"])
    return r


@app.get("/v1/resume", dependencies=[Depends(verifier_jeton)])
async def resume_du_matin(voix: bool = False):
    """Le résumé du matin (sans l'agenda ni les tâches : la tablette est partagée), avec la voix si `voix=1`."""
    r = await _resume(perso=False)
    return r | {"audio_wav_base64": await _voix(r["texte"]) if voix else None}


# ---------------------------------------------------------------- Bêta Hub : le quotidien (/hub/) et son API à part (/hub/api/…, clés hub_…)

def _cles_hub() -> cles_.Cles:
    if "cles_hub" not in etat:
        etat["cles_hub"] = cles_.Cles(Path(etat["settings"].donnees) / "cles_hub.json", cles_.PREFIXE_HUB, cles_.DROITS_HUB)
    return etat["cles_hub"]


def _secret_hub() -> bytes:
    if "secret_hub" not in etat:  # propre à ce démarrage : les adresses signées meurent aussi au redémarrage
        etat["secret_hub"] = secrets.token_bytes(32)
    return etat["secret_hub"]


def _verifier_hub(request: Request, identifiants: HTTPAuthorizationCredentials | None, droit: str | None) -> dict | None:
    """BETA_TOKEN ou la maison : tout ; une clé hub_… : ses droits. Une clé de Bêta Home (bh_…) n'ouvre pas le Hub."""
    recu = identifiants.credentials if identifiants else ""
    if not recu:
        if not depuis_la_maison(request):
            raise HTTPException(status_code=401, detail="Clé Bêta Hub requise hors du réseau de la maison")
        return None
    ip = foyer_.ip_client(request.client.host if request.client else "", request.headers)
    attente = _garde.attente(ip)
    if attente:
        raise HTTPException(status_code=429, detail=f"Trop de clés fausses : réessaie dans {attente // 60 + 1} min",
                            headers={"Retry-After": str(attente)})
    if secrets.compare_digest(recu.encode(), etat["settings"].beta_token.encode()):
        return None
    try:
        cle = _cles_hub().resoudre(recu, ip)
    except cles_.CleEnPause as e:
        request.state.cle, request.state.ip, request.state.registre = e.cle, ip, "hub"
        raise HTTPException(status_code=423, detail=str(e)) from e
    if not cle:
        _jeton_faux(ip, request)
        raise HTTPException(status_code=401, detail="Clé Bêta Hub invalide (une clé bh_… de Bêta Home n'ouvre pas le Hub)")
    request.state.cle, request.state.ip, request.state.registre = cle, ip, "hub"
    if droit and droit not in cle["droits"]:
        raise HTTPException(status_code=403, detail=f"La clé « {cle['nom']} » n'a pas le droit « {cles_.DROITS_HUB[droit]} »")
    return cle


def hub_cle(request: Request, identifiants: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict | None:
    return _verifier_hub(request, identifiants, None)


def hub_lecture(request: Request, identifiants: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict | None:
    return _verifier_hub(request, identifiants, "lecture")


def hub_fichiers(request: Request, identifiants: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict | None:
    return _verifier_hub(request, identifiants, "fichiers")


def hub_envoi(request: Request, identifiants: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict | None:
    return _verifier_hub(request, identifiants, "envoi")


def hub_maitre(request: Request, identifiants: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    if _verifier_hub(request, identifiants, None):
        raise HTTPException(status_code=403, detail="Une clé d'API ne peut pas gérer les clés")


def _peut(cle: dict | None, droit: str) -> bool:
    return cle is None or droit in cle["droits"]


def _url(sorte: str, duree: int = hub_.DUREE_IMAGE, **params) -> str:
    return hub_.signer(sorte, _secret_hub(), duree, **params)


@app.get("/hub", include_in_schema=False)
async def page_hub_sans_barre():
    return RedirectResponse("/hub/")


@app.get("/hub/", include_in_schema=False)
async def page_hub():
    return HTMLResponse((STATIQUE / "hub.html").read_text(encoding="utf-8"))


@app.get("/nova", include_in_schema=False)
@app.get("/nova/", include_in_schema=False)
async def page_nova():  # ancien nom du centre
    return RedirectResponse("/hub/")


@app.get("/hub/api/moi", tags=["Bêta Hub"])
async def hub_moi(cle: dict | None = Depends(hub_cle)):
    """Test de connexion : nom et droits de la clé."""
    if cle:
        return {"nom": cle["nom"], "droits": cle["droits"], "type": "cle"}
    return {"nom": "Bêta Hub", "droits": list(cles_.DROITS_HUB), "type": "maître"}


async def _photos_hub() -> dict:
    s: cfg.Settings = etat["settings"]
    if not s.immich_cle:
        return {"erreur": "Immich n'est pas relié (IMMICH_CLE)."}
    souvenirs_, recentes = await asyncio.gather(quotidien_.souvenirs_immich(s.immich_url, s.immich_cle),
                                                hub_.photos_recentes(s.immich_url, s.immich_cle, 18))
    vus: set = set()
    souv = []
    for p in souvenirs_[:12]:
        if p["id"] not in vus:
            vus.add(p["id"])
            souv.append({"id": p["id"], "legende": quotidien_.legende_souvenir(p["annees"]), "url": _url("photo", id=p["id"])})
    return {"souvenirs": souv, "recentes": [{"id": i, "url": _url("photo", id=i), "miniature": _url("photo", id=i, t="thumbnail")}
                                            for i in recentes if i not in vus]}


@app.get("/hub/api/tout", tags=["Bêta Hub"])
async def hub_tout(cle: dict | None = Depends(hub_lecture)):
    """Le quotidien en un appel : la maison en bref, mails, agenda (7 jours), tâches, colis, notes, recettes, courses,
    menu, papiers (Paperasse) et photos. Chaque partie peut être {"erreur": …} sans casser les autres."""
    s: cfg.Settings = etat["settings"]
    erreurs: list[str] = []

    async def maison_():
        try:
            r = await _resume(perso=False)
            return {"texte": r.get("texte", ""), "morceaux": r.get("morceaux", [])}
        except Exception as e:
            log.warning("hub : résumé de la maison impossible (%s)", e)
            erreurs.append("Le résumé de la maison n'a pas pu être fait.")
            return {"texte": "", "morceaux": []}

    maison_r, photos_r, q = await asyncio.gather(maison_(), _photos_hub(), hub_.quotidien(s.beta_tool_url, s.beta_tool_jeton))
    h = q["hub"]
    out: dict = {"quand": datetime.now().strftime("%H:%M"), "droits": cle["droits"] if cle else list(cles_.DROITS_HUB), "maitre": cle is None, "erreurs": erreurs,
                 "maison": maison_r, "mails": q["mails"], "agenda": q["agenda"], "photos": photos_r}
    if "erreur" in h:
        for k in ("taches", "colis", "notes", "recettes", "courses", "paperasse"):
            out[k] = {"erreur": h["erreur"]}
        out["menu"] = None
        return out
    out |= {"taches": h.get("taches", []), "colis": h.get("colis", []), "notes": h.get("notes", []), "courses": h.get("courses", []),
            "menu": h.get("menu"),
            "recettes": [r | {"image": _url("recette", id=r["id"]) if r.get("image") else ""} for r in h.get("recettes", [])]}
    papiers = h.get("paperasse")
    if papiers is not None:
        voir = _peut(cle, "fichiers")
        for liste in ("echeances", "recents"):
            papiers[liste] = [d | {"url": _url("papier", id=d["id"]) if voir else ""} for d in papiers.get(liste, [])]
    out["paperasse"] = papiers
    return out


@app.get("/hub/api/medias", tags=["Bêta Hub"])
async def hub_medias(cle: dict | None = Depends(hub_lecture)):
    """Vidéos (téléchargées sur le NAS, avec leur vignette), musique du NAS, radios, Plex et photos. Les adresses de
    lecture sont signées : on peut les mettre telles quelles dans <video>, <audio> ou <img> (valables 12 h)."""
    s: cfg.Settings = etat["settings"]

    async def nas_():
        try:
            return await hub_.lire_tool(s.beta_tool_url, s.beta_tool_jeton, "/api/v1/medias")
        except (ValueError, LookupError, httpx.HTTPError) as e:
            return {"erreur": str(e) if isinstance(e, ValueError) else "Bêta Tool ne répond pas."}

    nas_r, plex_r, photos_r = await asyncio.gather(nas_(), _plex().apercu(), _photos_hub())
    if "erreur" not in nas_r:
        d = hub_.DUREE_MEDIA
        nas_r["videos"] = [v | {"url": _url("media", d, r=v["racine"], p=v["chemin"]),
                                "vignette": _url("media", d, r=v["racine"], p=v["vignette"]) if v.get("vignette") else ""} for v in nas_r["videos"]]
        nas_r["musique"] = [m | {"url": _url("media", d, r=m["racine"], p=m["chemin"])} for m in nas_r["musique"]]
    for liste in ("en_cours", "reprendre", "ajouts"):
        for m in plex_r.get(liste, []):
            m["image"] = _url("plex", c=m["image"]) if str(m.get("image", "")).startswith("/library/") else ""
    return {"videos": nas_r.get("videos", []), "musique": nas_r.get("musique", []), "erreur_nas": nas_r.get("erreur", ""),
            "radios": maison.RADIOS, "plex": plex_r, "photos": photos_r}


@app.get("/hub/api/notes/{ident}", tags=["Bêta Hub"], dependencies=[Depends(hub_lecture)])
async def hub_note(ident: str):
    return await _tool_hub(f"/api/v1/notes/{re.sub(r'[^0-9a-f]', '', ident)}")


@app.get("/hub/api/recettes/{ident}", tags=["Bêta Hub"], dependencies=[Depends(hub_lecture)])
async def hub_recette(ident: str):
    r = await _tool_hub("/api/v1/recettes/" + re.sub(r"[^\w-]", "", ident))
    return r | {"image": _url("recette", id=r["id"]) if r.get("image") else ""}


async def _tool_hub(chemin: str, params: dict | None = None):
    s: cfg.Settings = etat["settings"]
    try:
        return await hub_.lire_tool(s.beta_tool_url, s.beta_tool_jeton, chemin, params)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail="Bêta Tool ne répond pas") from e


@app.get("/hub/api/fichiers/racines", tags=["Bêta Hub"], dependencies=[Depends(hub_fichiers)])
async def hub_racines():
    """Les dossiers du NAS visibles (ceux de l'explorateur de Bêta Tool, pour le compte de BETA_TOOL_JETON)."""
    return {"racines": await _tool_hub("/api/v1/fichiers/racines")}


@app.get("/hub/api/fichiers", tags=["Bêta Hub"], dependencies=[Depends(hub_fichiers)])
async def hub_fichiers_liste(racine: str, chemin: str = ""):
    """Le contenu d'un dossier ; chaque fichier a son adresse (ouvrir, télécharger, miniature) valable 12 h."""
    d = await _tool_hub("/api/v1/fichiers", {"root": racine, "path": chemin})
    duree = hub_.DUREE_MEDIA
    entrees = []
    for e in d.get("entries", []):
        x = {"nom": e["name"], "chemin": e["path"], "dossier": e["dir"], "taille": e.get("size"), "date": e.get("mtime"), "genre": e.get("kind"),
             "nombre": e.get("count")}
        if not e["dir"]:
            x["url"] = _url("fichier", duree, r=racine, p=e["path"])
            x["telecharger"] = _url("fichier", duree, r=racine, p=e["path"], dl="1")
            if e.get("kind") in ("image", "video", "pdf"):
                x["miniature"] = _url("miniature", duree, r=racine, p=e["path"])
        entrees.append(x)
    return {"racine": racine, "chemin": d.get("path", chemin), "entrees": entrees}


async def _poster_tool(chemin: str, data: dict, fichiers: list[UploadFile]) -> dict:
    s: cfg.Settings = etat["settings"]
    if not s.beta_tool_jeton:
        raise HTTPException(status_code=503, detail="Bêta Tool n'est pas relié (BETA_TOOL_JETON)")
    try:
        async with hub_.client_tool(s.beta_tool_url, s.beta_tool_jeton, timeout=600) as client:
            r = await client.post(chemin, data=data, files=[("file", (f.filename or "fichier", f.file, f.content_type or "application/octet-stream"))
                                                             for f in fichiers])
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail="Bêta Tool ne répond pas") from e
    d = r.json() if r.content else {}
    if r.status_code >= 400:
        raise HTTPException(status_code=r.status_code if r.status_code < 500 else 502,
                            detail=d.get("error") or f"Bêta Tool a refusé ({r.status_code})")
    return d


@app.post("/hub/api/fichiers", tags=["Bêta Hub"], dependencies=[Depends(hub_envoi)])
async def hub_envoyer(racine: str = Form(...), chemin: str = Form(""), fichier: list[UploadFile] = File(...)):
    """Envoyer un ou plusieurs fichiers dans un dossier du NAS."""
    return await _poster_tool("/api/v1/fichiers", {"root": racine, "path": chemin}, fichier)


@app.post("/hub/api/scan", tags=["Bêta Hub"], dependencies=[Depends(hub_envoi)])
async def hub_scan(fichier: UploadFile = File(...)):
    """Photo ou PDF d'un papier → Paperasse : lu, reconnu et rangé (une notification dit où)."""
    d = await _poster_tool("/api/v1/paperasse/scan", {}, [fichier])
    return {"message": d.get("speech") or "Envoyé à Paperasse."}


@app.post("/hub/api/photos", tags=["Bêta Hub"], dependencies=[Depends(hub_envoi)])
async def hub_photo(fichier: UploadFile = File(...)):
    """Une photo ou une vidéo du téléphone → Immich."""
    s: cfg.Settings = etat["settings"]
    try:
        r = await hub_.envoyer_immich(s.immich_url, s.immich_cle, fichier.filename or "photo.jpg", await fichier.read(), fichier.content_type or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail="Immich ne répond pas") from e
    return r | {"message": "Déjà dans Immich." if r["doublon"] else "Photo envoyée dans Immich ✓"}


@app.get("/hub/api/f", include_in_schema=False)
async def hub_ressource(request: Request):
    """Une photo, une vignette, une vidéo, une musique ou un fichier montré par le Hub : adresse signée, sans clé
    (une balise <img>/<video> ne peut pas en envoyer). La lecture en continu et l'avance rapide passent (Range)."""
    s: cfg.Settings = etat["settings"]
    p = hub_.verifier(dict(request.query_params), _secret_hub())
    if not p:
        raise HTTPException(status_code=403, detail="Adresse expirée ou fausse : recharge le Hub")
    try:
        url, params, service = hub_.cible(p, s.beta_tool_url, s.immich_url)
    except (ValueError, KeyError) as e:
        raise HTTPException(status_code=403, detail="Adresse fausse") from e
    if service == "plex":
        try:
            contenu, type_ = await _plex().image(url)
        except (plex_.PlexIndisponible, httpx.HTTPError) as e:
            raise HTTPException(status_code=404, detail="Image indisponible") from e
        return Response(contenu, media_type=type_, headers={"Cache-Control": "private, max-age=86400"})
    entetes = {"x-api-key": s.immich_cle} if service == "immich" else {"Authorization": f"Bearer {s.beta_tool_jeton}"}
    if request.headers.get("range"):
        entetes["Range"] = request.headers["range"]
    client = httpx.AsyncClient(timeout=httpx.Timeout(30, read=None))
    try:
        r = await client.send(client.build_request("GET", url, params=params, headers=entetes), stream=True)
    except httpx.HTTPError as e:
        await client.aclose()
        raise HTTPException(status_code=502, detail="Le NAS ne répond pas") from e
    if r.status_code >= 400:
        await r.aclose()
        await client.aclose()
        raise HTTPException(status_code=404 if r.status_code < 500 else 502, detail="Introuvable")
    passe = {k: r.headers[k] for k in ("content-type", "content-length", "content-encoding", "content-range", "accept-ranges", "content-disposition", "last-modified")
             if k in r.headers}
    passe["Cache-Control"] = "private, max-age=3600"

    async def corps():
        try:
            async for morceau in r.aiter_raw():
                yield morceau
        finally:
            await r.aclose()
            await client.aclose()

    return StreamingResponse(corps(), status_code=r.status_code, headers=passe)


@app.get("/hub/api/cles", tags=["Bêta Hub"], dependencies=[Depends(hub_maitre)])
async def hub_cles(request: Request):
    k = _cles_hub()
    return {"cles": [cles_.Cles.publique(c) | k.resume(c["id"]) for c in k.cles], "droits": cles_.DROITS_HUB,
            "adresse": str(request.base_url).rstrip("/"), "journal": k.journal_de(None, 30), **k.etat_pause()}


@app.post("/hub/api/cles/{ident}/pause", tags=["Bêta Hub"], dependencies=[Depends(hub_maitre)])
async def hub_cles_pause(ident: str, p: PauseCle):
    return _pause(_cles_hub(), ident, p.minutes)


@app.delete("/hub/api/cles/{ident}/pause", tags=["Bêta Hub"], dependencies=[Depends(hub_maitre)])
async def hub_cles_reprendre(ident: str):
    return _pause(_cles_hub(), ident, None)


@app.get("/hub/api/cles/{ident}/journal", tags=["Bêta Hub"], dependencies=[Depends(hub_maitre)])
async def hub_cles_journal(ident: str, nombre: int = 100):
    return {"appels": _cles_hub().journal_de(ident, max(1, min(300, nombre)))}


@app.post("/hub/api/cles", tags=["Bêta Hub"], dependencies=[Depends(hub_maitre)])
async def hub_cles_creer(n: NouvelleCle):
    try:
        cle, info = _cles_hub().creer(n.nom, n.droits, n.origines, max(0, min(3650, n.jours)))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    log.info("Clé Bêta Hub créée : %s (%s)", info["nom"], ", ".join(info["droits"]))
    return {"cle": cle, **info}


@app.delete("/hub/api/cles/{ident}", tags=["Bêta Hub"], dependencies=[Depends(hub_maitre)])
async def hub_cles_revoquer(ident: str):
    if not _cles_hub().revoquer(ident):
        raise HTTPException(status_code=404, detail="Clé inconnue")
    return {"ok": True}


def _fr(x: float, n: int = 1) -> str:
    return f"{x:.{n}f}".replace(".", ",")


async def _commande_nouvelle(intention: commandes.Intention) -> Resultat:
    """Borne, alarme, saisons et vacances, résumé de sécurité : à la voix, sur Discord, dans le salon de Bêta."""
    t = intention.type
    try:
        if t == "charges":
            bilan = _veille().bilan_charges()
            if not bilan["dernieres"]:
                return Resultat("Je n'ai encore noté aucune recharge.", "borne")
            c, mois = bilan["dernieres"][0], bilan["mois"]
            batterie = f", de {c['batterie_debut']:.0f} à {c['batterie_fin']:.0f} % (+{c['gain']:.0f} %)" if c.get("gain") is not None else ""
            avant = f" Tu avais utilisé {c['utilise_avant']:.0f} % de batterie depuis la précédente." if c.get("utilise_avant") else ""
            return Resultat(f"La dernière recharge : {_fr(c['kwh'])} kilowattheures{batterie}, soit {_fr(c['euros'], 2)} euros.{avant} Ce mois-ci : "
                            f"{mois['nombre']} recharge{'s' if mois['nombre'] > 1 else ''}, {_fr(mois['euros'], 2)} euros"
                            + (f", dont {_fr(mois['economie'], 2)} euros économisés en heures creuses." if mois.get("economie", 0) > 0.05 else "."), "borne")
        if t == "borne":
            await _maison_brute()
            d = _charges.actuelle()
            if d and d["etat"] == "attente":
                return Resultat(await action_bouton(f"charge:{'oui' if intention.action == 'demarrer' else 'non'}:{d['id']}", "la voix"), "borne")
            if intention.action == "demarrer" and _modes().charge != "normal":
                await _changer_modes(charge="normal")  # « lance la charge » : tout de suite, quel que soit le mode
            _charges.manuelle(intention.action == "demarrer", "la voix")
            return Resultat(await _commander_borne(intention.action == "demarrer") + ".", "borne")
        if t == "alarme":
            if intention.action == "desactiver":
                return Resultat("Je ne désactive jamais l'alarme : fais-le dans l'appli Verisure (onglet Android de Bêta home).", "refus")
            return Resultat(_refus_tablette("alarme"), "refus")
        if t == "modes":
            if intention.action.startswith("charge:"):
                r = await _changer_modes(charge=intention.action.split(":", 1)[1])
            elif intention.action in ("partir", "rentrer"):
                r = await _changer_modes(vacances=intention.action == "partir")
            else:
                r = await _changer_modes(saison=intention.action)
            return Resultat(r["texte"] or "C'est déjà le cas.", "modes")
        if t == "coucher":
            r = await resume_coucher()
            return Resultat(f"{r['titre'].lstrip('🌙 ')}. " + r["message"].replace("\n", ". "), "coucher")
    except HTTPException as e:
        return Resultat(str(e.detail), "refus")
    return Resultat("Je n'ai pas compris.", "erreur")


async def _commandes_beta(intention: commandes.Intention, capacites: set) -> Resultat | None:
    """Exécute ce que commandes.reconnaitre a compris (appelé par le routeur)."""
    s: cfg.Settings = etat["settings"]
    if intention.type == "resume":
        return Resultat((await _resume(perso=cfg.MAILS in capacites))["texte"], "resume")
    if intention.type == "energie":
        e = await _energie()
        if not e["appareils"] and not e["puissance"]["detail"]:
            return Resultat("Je ne trouve aucun capteur d'énergie dans Home Assistant.", "energie")
        r = e["resume"]
        nombre = lambda x, n=1: f"{x:.{n}f}".replace(".", ",")  # noqa: E731
        texte = (f"Aujourd'hui, {nombre(r['aujourdhui']['kwh'])} kilowattheures, soit {nombre(r['aujourdhui']['euros'], 2)} euros. "
                 f"Hier, {nombre(r['hier']['kwh'])} kilowattheures. Ce mois-ci, {nombre(r['mois']['euros'], 2)} euros.")
        if e["puissance"]["maintenant"]:
            texte += f" En ce moment, la maison consomme {e['puissance']['maintenant']} watts."
        return Resultat(texte, "energie")
    if intention.type in ("charges", "borne", "alarme", "modes", "coucher"):
        return await _commande_nouvelle(intention)
    if intention.type in ("memoire", "cinema", "carnet", "trajet"):
        return await _commande_quotidien(intention)
    if intention.type in ("annonce", "mot"):
        return await _commande_foyer(intention)
    if intention.type == "appareil":
        donnees = await _maison_brute()
        cible = commandes.choisir_entite(intention, donnees.get("appareils", []), intention.texte or "")
        if not cible:
            return None  # Home Assistant essaiera
        try:
            domaine, service, donnees_service = maison.commande_page(cible["id"], intention.action, intention.valeur, cible.get("attr") or {})
            _refus_saison(cible["id"], service, donnees_service)
            await etat["routeur"].ha.service(domaine, service, donnees_service)
        except maison.ActionRefusee as e:
            return Resultat(str(e), "refus")
        except httpx.HTTPError:
            return Resultat("Home Assistant n'a pas répondu.", "erreur")
        _maison_cache["valeur"] = None
        return Resultat(commandes.phrase(intention, cible), "beta")
    if intention.type == "beta_tool":
        if not s.beta_tool_jeton:
            return Resultat("Pour ça, relie Bêta Tool : crée un jeton dans Bêta Tool, Réglages, API, puis mets-le dans BETA_TOOL_JETON.",
                            "beta_tool")
        reponse = await resume_.commande_beta_tool(s.beta_tool_url, s.beta_tool_jeton, intention.texte)
        return Resultat(reponse or "Bêta Tool ne répond pas.", "beta_tool")
    return None
