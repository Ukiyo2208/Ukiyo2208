"""Configuration de Bêta : variables d'environnement (.env) + config.yaml."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .ia import IA, TACHES_PAR_DEFAUT, Modele

# Capacités possibles d'un rôle
DOMOTIQUE = "domotique"
MAILS = "mails"
QUESTIONS = "questions"
AUTOMATISATIONS = "automatisations"

# Comment on sait qui parle, du plus sûr au moins sûr
VISAGE = "visage"  # caméra de la tablette
PRESENCE = "presence"  # seule personne connue vue récemment à cet étage par les caméras
DECLARATION = "declaration"  # réponse à « C'est pour qui ? »
# Ce qui exige d'avoir vu le visage : une présence ou une déclaration ne suffisent pas
CAPACITES_VISAGE_OBLIGATOIRE = {AUTOMATISATIONS}

ROLES_PAR_DEFAUT = {
    "admin": [DOMOTIQUE, MAILS, QUESTIONS, AUTOMATISATIONS],
    "adulte": [DOMOTIQUE, MAILS, QUESTIONS],
    "enfant": [DOMOTIQUE, QUESTIONS],
    # Sans visage : tout ce qui ne dépend pas de la personne (maison, questions générales)
    "inconnu": [DOMOTIQUE, QUESTIONS],
}


@dataclass
class CompteMail:
    serveur: str
    utilisateur: str
    mot_de_passe: str
    port: int = 993


@dataclass
class Personne:
    nom: str
    role: str
    mail: CompteMail | None = None
    companion: str | None = None  # entité person.xxx de l'app Home Assistant Companion
    surnoms: list[str] = field(default_factory=list)  # autres façons de dire son prénom


@dataclass
class Settings:
    # Sécurité de l'API (la tablette doit envoyer ce jeton)
    beta_token: str = ""

    # Home Assistant
    ha_url: str = "http://host.docker.internal:8123"
    ha_token: str = ""
    ha_agent_id: str = "conversation.home_assistant"

    # Services vocaux (protocole Wyoming)
    whisper_host: str = "whisper"
    whisper_port: int = 10300
    piper_host: str = "piper"
    piper_port: int = 10200
    piper_voix: str = "fr_FR-siwis-medium"

    # LLM local
    ollama_url: str = "http://ollama:11434"
    ollama_model: str = "qwen2.5:3b"
    ollama_timeout: float = 30.0

    # IA web (optionnelle)
    anthropic_api_key: str = ""
    ocpp_port: int = 9100  # serveur OCPP de Bêta pour la borne (0 = arrêté)
    mammouth_api_key: str = ""  # Mammouth AI (onglet de Bêta home) ; sinon la clé collée dans la page
    google_places_key: str = ""  # Bêta Map : entreprises et disponibilité des bornes (Google Places, facultatif)
    openchargemap_key: str = ""  # Bêta Map : bornes d'Open Charge Map (facultatif)
    # Bêta Map hébergée sur le NAS (profil « carte ») : vides = services IGN en ligne
    carte_valhalla_url: str = ""  # itinéraires (Valhalla), ex. http://carte-itineraires:8002
    carte_photon_url: str = ""  # recherche d'adresses et de lieux (Photon), ex. http://carte-recherche:2322
    https_port: int = 0  # https de la maison (GPS de Bêta Map) : 8443 dans docker-compose, 0 = arrêté
    https_noms: str = ""  # adresses du NAS dans le certificat, ex. 192.168.1.20,nas.local (écrit par l'installateur)
    carte_tuiles_url: str = ""  # fond de carte OpenStreetMap (tileserver-gl), ex. http://carte-tuiles:8080
    claude_model: str = "claude-opus-5-5"

    langue: str = "fr"

    # Issu de config.yaml
    seuil_confiance: float = 0.4
    personnes: dict[str, Personne] = field(default_factory=dict)
    roles: dict[str, list[str]] = field(default_factory=lambda: dict(ROLES_PAR_DEFAUT))
    domaines_exposes: list[str] = field(
        default_factory=lambda: [
            "light", "switch", "cover", "climate", "fan", "media_player",
            "lock", "scene", "sensor", "binary_sensor", "input_boolean", "vacuum",
        ]
    )
    envoyer_noms_appareils: bool = True

    # Quelle IA fait quoi (section `ia` de config.yaml), construit par charger()
    ia: IA | None = None

    # Infos du NAS pour un site externe (/v1/nas) : jeton de lecture seule, sites autorisés, envoi
    lecture_token: str = ""
    cors_origines: list[str] = field(default_factory=list)
    nas_nom: str = "NAS"
    nas_disques: list[str] = field(default_factory=lambda: ["Stockage=/config"])
    publication_url: str = ""
    publication_jeton: str = ""
    publication_intervalle: int = 60
    android_adb: str = ""  # appareil Android piloté par Bêta home (ex. 192.168.1.60:5555), modifiable dans la page
    donnees: str = "/data"  # ce que Bêta enregistre (choix des appareils visibles par Alexa…)
    voiture_motif: str = "fordpass"  # entités de la voiture dans Home Assistant (leur identifiant contient ce mot)
    voiture_nom: str = "Voiture"
    borne_motif: str = "charger|borne|wallbox|ocpp|evse"  # borne de recharge OCPP (mots dans les identifiants)
    borne_demander: bool = True
    abonnement_kva: float = 9.0  # puissance de l'abonnement : la borne ralentit avant de faire disjoncter (0 = délestage arrêté)
    borne_courant_max: int = 16  # ampères rendus à la borne quand la maison consomme peu
    presence_cameras: str = "exterieur"  # exterieur (dehors toujours, dedans si maison vide), absent, toujours, non
    rappel_charge_heure: str = "21:00"
    rappel_charge_seuil: float = 30.0
    coucher_heure: str = "22:30"  # résumé de sécurité ; vide : jamais
    voiture_trajet: int = 20  # minutes de route avant le premier rendez-vous (préchauffage)
    # Alarme et voiture hors de la tablette de la maison : ouvrir l'appli sur le téléphone. Nom du raccourci de l'app
    # Raccourcis (iPhone) et paquet de l'appli Android (vide : celui du bouton Android appris, s'il y en a un)
    # Heures pleines / heures creuses (les deux prix remplis : tarif HP/HC ; réglable aussi dans Bêta home)
    charge_mode: str = "normal"  # normal, malin, solaire, creuses (réglable dans Bêta home)
    charge_cible: float = 80  # % de batterie visé en mode malin / heures creuses
    solaire_tolerance: float = 300  # W tirés du réseau permis pendant une charge solaire
    compteur_general: str = ""  # capteur de puissance (W) de toute la maison, ex. sensor.shelly_pro_em_power (vide : deviné)
    prix_kwh_hp: float = 0.0
    prix_kwh_hc: float = 0.0
    heures_creuses: str = "22:00-06:00"
    raccourci_ios_alarme: str = "Alarme"
    raccourci_ios_voiture: str = "Voiture"
    appli_android_alarme: str = ""
    appli_android_voiture: str = "com.ford.fordpasseu"
    saison: str = "auto"  # auto, ete, hiver, libre (réglable aussi dans Bêta home)  # demander l'accord (notification Accepter / Refuser) quand la voiture est branchée
    plex_url: str = ""  # ex : http://192.168.68.91:32400
    plex_token: str = ""
    # À la maison (adresse du réseau local), la page et l'API ne demandent pas de jeton
    acces_local_libre: bool = True
    # Alertes sur le téléphone (même format que le tri : ha:mobile_app_xxx, Discord, ntfy, webhook)
    notifications: str = ""
    alertes: bool = True
    batterie_faible: int = 15  # % sous lequel un capteur est signalé
    # Énergie
    prix_kwh: float = 0.2516  # € TTC (tarif bleu base 2025) ; PRIX_KWH dans .env
    # Bêta Tool (résumé du matin, agenda, courses, colis à la voix) : jeton « assistant » créé dans Bêta Tool
    beta_tool_url: str = "http://beta-tool:8080"
    beta_tool_jeton: str = ""
    immich_url: str = ""  # souvenirs « il y a N ans » en fond d'écran de la tablette
    immich_cle: str = ""  # clé d'API Immich (lecture : asset.read, memory.read)
    trafic_cle: str = ""  # clé TomTom (gratuite) pour le trafic des trajets habituels
    # Sauvegardes (conteneur beta-sauvegarde) : dossier lu pour l'état et les alertes
    sauvegardes: str = "/sauvegardes"
    immich: bool = False  # photos du téléphone sauvegardées par Immich (port 2283), lien sur l'accueil

    # Présence (service beta-presence + caméras)
    presence_url: str = "http://presence:8801"
    zones: dict[str, str] = field(default_factory=dict)  # pièce -> zone (étage)
    validite_minutes: float = 15

    def identifie(self, personne: str | None, confiance: float) -> bool:
        return bool(personne) and personne in self.personnes and confiance >= self.seuil_confiance

    def capacites(self, personne: str | None, niveau: str | None) -> set[str]:
        """Ce que la personne peut faire selon la façon dont on l'a reconnue."""
        inconnu = set(self.roles.get("inconnu", []))
        if not personne or not niveau or personne not in self.personnes:
            return inconnu
        capacites = set(self.roles.get(self.personnes[personne].role, [])) | inconnu
        if niveau != VISAGE:
            capacites -= CAPACITES_VISAGE_OBLIGATOIRE
        return capacites

    def zone_de(self, piece: str | None) -> str | None:
        return self.zones.get(piece, piece) if piece else None


def _env(nom: str, defaut: str = "") -> str:
    return os.environ.get(nom, defaut).strip()


def charger(chemin_config: str | None = None) -> Settings:
    s = Settings(
        beta_token=_env("BETA_TOKEN"),
        ha_url=_env("HA_URL", Settings.ha_url).rstrip("/"),
        ha_token=_env("HA_TOKEN"),
        ha_agent_id=_env("HA_AGENT_ID", Settings.ha_agent_id),
        whisper_host=_env("WHISPER_HOST", Settings.whisper_host),
        whisper_port=int(_env("WHISPER_PORT", str(Settings.whisper_port))),
        piper_host=_env("PIPER_HOST", Settings.piper_host),
        piper_port=int(_env("PIPER_PORT", str(Settings.piper_port))),
        piper_voix=_env("PIPER_VOICE", Settings.piper_voix),
        ollama_url=_env("OLLAMA_URL", Settings.ollama_url).rstrip("/"),
        ollama_model=_env("OLLAMA_MODEL", Settings.ollama_model),
        anthropic_api_key=_env("ANTHROPIC_API_KEY"),
        mammouth_api_key=_env("MAMMOUTH_API_KEY"),
        google_places_key=_env("GOOGLE_PLACES_KEY"),
        openchargemap_key=_env("OPENCHARGEMAP_KEY"),
        carte_valhalla_url=_env("CARTE_VALHALLA_URL").rstrip("/"),
        carte_photon_url=_env("CARTE_PHOTON_URL").rstrip("/"),
        carte_tuiles_url=_env("CARTE_TUILES_URL").rstrip("/"),
        https_port=int(_env("HTTPS_PORT", "0") or 0),
        https_noms=_env("HTTPS_NOMS"),
        ocpp_port=int(_env("OCPP_PORT", "9100") or 0),
        claude_model=_env("CLAUDE_MODEL", Settings.claude_model),
        presence_url=_env("PRESENCE_URL", Settings.presence_url).rstrip("/"),
        lecture_token=_env("BETA_LECTURE_TOKEN"),
        cors_origines=[o.strip().rstrip("/") for o in _env("BETA_CORS").split(",") if o.strip()],
        nas_nom=_env("NAS_NOM", "NAS"),
        nas_disques=[d.strip() for d in _env("NAS_DISQUES", "Stockage=/config").split(",") if d.strip()],
        publication_url=_env("PUBLICATION_URL"),
        publication_jeton=_env("PUBLICATION_JETON"),
        publication_intervalle=max(15, int(_env("PUBLICATION_INTERVALLE", "60") or 60)),
        donnees=_env("BETA_DONNEES", Settings.donnees),
        android_adb=_env("ANDROID_ADB"),
        voiture_motif=_env("VOITURE_MOTIF", Settings.voiture_motif),
        voiture_nom=_env("VOITURE_NOM", Settings.voiture_nom),
        borne_motif=_env("BORNE_MOTIF", Settings.borne_motif),
        borne_demander=_env("BORNE_DEMANDER", "oui").strip().lower() not in ("non", "0", "false", "no"),
        abonnement_kva=float(_env("ABONNEMENT_KVA", "9").replace(",", ".") or 9),
        borne_courant_max=int(_env("BORNE_COURANT_MAX", "16") or 16),
        presence_cameras=_env("PRESENCE_CAMERAS", "exterieur").lower() or "exterieur",
        rappel_charge_heure=_env("RAPPEL_CHARGE_HEURE", "21:00"),
        rappel_charge_seuil=float(_env("RAPPEL_CHARGE_SEUIL", "30") or 30),
        coucher_heure=_env("COUCHER_HEURE", "22:30"),
        voiture_trajet=int(_env("VOITURE_TRAJET", "20") or 20),
        saison=_env("SAISON", "auto").lower() or "auto",
        compteur_general=_env("COMPTEUR_GENERAL").lower(),
        charge_mode=_env("CHARGE_MODE", "normal").lower() or "normal",
        charge_cible=float(_env("CHARGE_CIBLE", "80") or 80),
        solaire_tolerance=float(_env("SOLAIRE_TOLERANCE", "300") or 300),
        prix_kwh_hp=float(_env("PRIX_KWH_HP", "0").replace(",", ".") or 0),
        prix_kwh_hc=float(_env("PRIX_KWH_HC", "0").replace(",", ".") or 0),
        heures_creuses=_env("HEURES_CREUSES", "22:00-06:00"),
        raccourci_ios_alarme=_env("RACCOURCI_IOS_ALARME", "Alarme"),
        raccourci_ios_voiture=_env("RACCOURCI_IOS_VOITURE", "Voiture"),
        appli_android_alarme=_env("APPLI_ANDROID_ALARME", ""),
        appli_android_voiture=_env("APPLI_ANDROID_VOITURE", "com.ford.fordpasseu"),
        plex_url=_env("PLEX_URL").rstrip("/"),
        plex_token=_env("PLEX_TOKEN"),
        acces_local_libre=_env("BETA_LOCAL_LIBRE", "oui").lower() not in ("non", "false", "0", "no"),
        notifications=_env("NOTIFICATIONS"),
        alertes=_env("ALERTES", "oui").lower() not in ("non", "false", "0", "no", "off"),
        batterie_faible=int(_env("BATTERIE_FAIBLE", "15") or 15),
        prix_kwh=float(_env("PRIX_KWH", "0.2516").replace(",", ".") or 0.2516),
        beta_tool_url=_env("BETA_TOOL_URL", Settings.beta_tool_url).rstrip("/"),
        beta_tool_jeton=_env("BETA_TOOL_JETON"),
        immich_url=_env("IMMICH_URL", "http://immich-server:2283").rstrip("/"),
        immich_cle=_env("IMMICH_CLE"),
        trafic_cle=_env("TOMTOM_CLE"),
        sauvegardes=_env("BETA_SAUVEGARDES", Settings.sauvegardes),
        immich="photos" in _env("COMPOSE_PROFILES").replace(" ", "").split(","),
    )

    chemin = Path(chemin_config or _env("BETA_CONFIG", "/config/config.yaml"))
    if not chemin.exists():
        s.ia = _charger_ia(s, {})
        return s

    brut = yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}
    s.seuil_confiance = float(brut.get("seuil_confiance", s.seuil_confiance))
    s.envoyer_noms_appareils = bool(brut.get("envoyer_noms_appareils", s.envoyer_noms_appareils))
    if brut.get("domaines_exposes"):
        s.domaines_exposes = list(brut["domaines_exposes"])
    for role, capacites in (brut.get("roles") or {}).items():
        s.roles[role] = list(capacites or [])

    s.ia = _charger_ia(s, brut.get("ia") or {})

    maison = brut.get("maison") or {}
    s.validite_minutes = float(maison.get("validite_minutes", s.validite_minutes))
    for zone, pieces in (maison.get("zones") or {}).items():
        for piece in pieces or []:
            s.zones[str(piece)] = str(zone)

    for nom, infos in (brut.get("personnes") or {}).items():
        infos = infos or {}
        mail = None
        if infos.get("mail"):
            m = infos["mail"]
            mail = CompteMail(
                serveur=m["serveur"],
                utilisateur=m["utilisateur"],
                # Le mot de passe reste dans .env, jamais dans config.yaml
                mot_de_passe=_env(m.get("mot_de_passe_env", "")),
                port=int(m.get("port", 993)),
            )
        s.personnes[nom] = Personne(
            nom=nom,
            role=infos.get("role", "adulte"),
            mail=mail,
            companion=infos.get("companion"),
            surnoms=[str(x) for x in infos.get("surnoms") or []],
        )
    return s


def _charger_ia(s: Settings, section: dict) -> IA:
    """Les IA disponibles et leurs tâches. Sans section `ia`, valeurs par défaut :
    rapide = Ollama du NAS, cloud = Claude si une clé existe, puissant = PUISSANT_URL du .env."""
    modeles = {
        "rapide": Modele("rapide", "ollama", s.ollama_model, url=s.ollama_url, contexte=2048, timeout=s.ollama_timeout),
        "cloud": Modele("cloud", "anthropic", s.claude_model, cle=s.anthropic_api_key),
        "puissant": Modele(
            "puissant", "ollama", _env("PUISSANT_MODELE"), url=_env("PUISSANT_URL"), contexte=8192, timeout=180
        ),
        # Le modèle du tri des documents, déjà installé sur le NAS : assez bon pour écrire une automatisation
        "local": Modele("local", "ollama", _env("TRI_MODELE", "qwen3.5:9b"), url=s.ollama_url, contexte=8192, timeout=420),
        # Mammouth AI (facultatif) : à mettre dans une liste de `taches` de config.yaml pour l'utiliser
        "mammouth": Modele("mammouth", "openai", _env("MAMMOUTH_MODELE", "gpt-4.1-mini"), url="https://api.mammouth.ai/v1",
                           cle=_env("MAMMOUTH_API_KEY")),
    }
    for nom, infos in (section.get("modeles") or {}).items():
        infos = infos or {}
        base = modeles.get(nom)
        type_ = infos.get("type", base.type if base else "ollama")
        modeles[nom] = Modele(
            nom=nom,
            type=type_,
            modele=str(infos.get("modele", base.modele if base else "")),
            url=str(infos.get("url", base.url if base and base.type == type_ else (s.ollama_url if type_ == "ollama" else ""))),
            # La clé reste dans .env : on indique seulement le nom de la variable
            cle=_env(infos["cle_env"]) if infos.get("cle_env") else (base.cle if base else s.anthropic_api_key),
            contexte=int(infos.get("contexte", base.contexte if base else 8192)),
            timeout=float(infos.get("timeout", base.timeout if base else 120)),
        )
    taches = {t: list(v) for t, v in TACHES_PAR_DEFAUT.items()}
    for tache, noms in (section.get("taches") or {}).items():
        taches[tache] = [noms] if isinstance(noms, str) else list(noms or [])
    return IA(modeles, taches)
