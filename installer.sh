#!/usr/bin/env bash
# Installation « plug and play » de Bêta IA sur un NAS (UGREEN UGOS Pro ou tout Linux avec Docker).
#
#   sudo ./installer.sh            pose quelques questions (avec réponses par défaut), puis installe tout
#   sudo ./installer.sh --auto     aucune question : réponses par défaut
#
# Relançable sans risque : ce qui est déjà configuré (.env, config.yaml, comptes, jetons) est conservé.
# Options : --sans-tri (Paperasse ne parcourt pas les volumes du NAS) · --dossier /volume1/docker/beta
#           --prenom bastien · --piece salon

set -euo pipefail

SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AUTO=0 TRI=o DEST="" PRENOM="" PIECE="" DOCUMENTS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --auto) AUTO=1 ;;
    --sans-tri|--sans-openclaw) TRI=n ;;
    --dossier) DEST="$2"; shift ;;
    --prenom) PRENOM="$2"; shift ;;
    --piece) PIECE="$2"; shift ;;
    --documents) DOCUMENTS="$2"; shift ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Option inconnue : $1"; exit 1 ;;
  esac
  shift
done

if [ -t 1 ]; then G=$'\e[1m'; V=$'\e[32m'; J=$'\e[33m'; R=$'\e[31m'; B=$'\e[36m'; N=$'\e[0m'; else G= V= J= R= B= N=; fi
NUM=0
etape() { NUM=$((NUM + 1)); echo; echo "${B}${G}[$NUM] $*${N}"; }
ok() { echo "  ${V}✔${N} $*"; }
avertir() { echo "  ${J}⚠${N} $*"; }
echec() { echo "  ${R}✘ $*${N}"; exit 1; }

demander() { # demander VARIABLE "Question" défaut [secret]
  local var="$1" question="$2" defaut="$3" secret="${4:-}" reponse=""
  if [ -n "${!var:-}" ]; then return; fi
  if [ "$AUTO" = 1 ] || [ ! -r /dev/tty ]; then printf -v "$var" '%s' "$defaut"; return; fi
  if [ -n "$secret" ]; then
    read -r -s -p "  $question ${defaut:+[$defaut] }: " reponse < /dev/tty; echo
  else
    read -r -p "  $question ${defaut:+[$defaut] }: " reponse < /dev/tty
  fi
  printf -v "$var" '%s' "${reponse:-$defaut}"
}

env_lire() { [ -f "$1" ] && grep -E "^$2=" "$1" | tail -n1 | cut -d= -f2- || true; }

env_ecrire() { # env_ecrire FICHIER CLE VALEUR
  local tmp; tmp=$(mktemp)
  if grep -qE "^$2=" "$1"; then
    awk -v cle="$2" -v val="$3" 'index($0, cle "=") == 1 { print cle "=" val; next } { print }' "$1" > "$tmp"
    cat "$tmp" > "$1"
  else
    printf '%s=%s\n' "$2" "$3" >> "$1"
  fi
  rm -f "$tmp"
}

env_si_vide() { [ -n "$(env_lire "$1" "$2")" ] || env_ecrire "$1" "$2" "$3"; }

demander_une_fois() { # comme demander, mais aussi pendant une mise à jour automatique (une seule fois : MEMO dans .env)
  local var="$1" memo="$2"; shift 2
  if [ -n "$(env_lire "$ENV_BETA" "$memo")" ] || [ ! -r /dev/tty ]; then return; fi
  local auto="$AUTO"; AUTO=0; demander "$var" "$@"; AUTO="$auto"
  MEMOS="${MEMOS:-} $memo"
}
profil_ajouter() { # profil_ajouter nom : ajoute un profil Docker Compose (homeassistant, photos, discord…)
  local p; p=$(env_lire "$ENV_BETA" COMPOSE_PROFILES)
  case ",$p," in *",$1,"*) ;; *) env_ecrire "$ENV_BETA" COMPOSE_PROFILES "${p:+$p,}$1" ;; esac
}
profil_retirer() {
  local p; p=$(env_lire "$ENV_BETA" COMPOSE_PROFILES)
  env_ecrire "$ENV_BETA" COMPOSE_PROFILES "$(echo ",$p," | sed "s/,$1,/,/g; s/^,//; s/,$//")"
}
a_profil() { case ",$(env_lire "$ENV_BETA" COMPOSE_PROFILES)," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }
notif_ajouter() { # notif_ajouter destination : ajoute une destination aux NOTIFICATIONS si elle n'y est pas
  local n; n=$(env_lire "$ENV_BETA" NOTIFICATIONS)
  case " $n " in *" $1 "*) return 1 ;; *) env_ecrire "$ENV_BETA" NOTIFICATIONS "${n:+$n }$1" ;; esac
}
aleatoire() { openssl rand -hex "${1:-32}" 2>/dev/null || head -c "${1:-32}" /dev/urandom | od -An -tx1 | tr -d ' \n'; }

normaliser() { # « Léa Martin » -> « lea-martin » (fonctionne quelle que soit la langue du système)
  echo "$1" | sed -E 's/À|Â|Ä|Á|à|â|ä|á|ã/a/g; s/É|È|Ê|Ë|é|è|ê|ë/e/g; s/Î|Ï|Í|î|ï|í|ì/i/g; s/Ô|Ö|Ó|ô|ö|ó|ò|õ/o/g;
    s/Û|Ü|Ù|Ú|û|ü|ù|ú/u/g; s/Ç|ç/c/g; s/Ñ|ñ/n/g' | tr '[:upper:]' '[:lower:]' \
    | sed -E 's/[^a-z0-9-]+/-/g; s/^-+//; s/-+$//'
}

ip_nas() {
  local ip
  ip=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") print $(i + 1)}')
  echo "${ip:-$(hostname -I 2>/dev/null | awk '{print $1}')}"
}

attendre() { # attendre "description" secondes commande…
  local quoi="$1" delai="$2"; shift 2
  local fin=$((SECONDS + delai))
  until "$@" >/dev/null 2>&1; do
    [ $SECONDS -lt $fin ] || return 1
    sleep 3
  done
}

copier_code() { # copie le code sans toucher aux réglages ni aux données déjà présents
  mkdir -p "$2"
  tar -C "$1" --exclude=.env --exclude=data --exclude=config/config.yaml --exclude=FICHE-API.md \
      --exclude=__pycache__ --exclude=.pytest_cache -cf - . | tar -C "$2" -xf -
}

# ====================================================================== 1. Vérifications

etape "Vérification du NAS"
if [ "$(id -u)" -ne 0 ]; then
  echo "  Il faut les droits administrateur : relance avec  sudo $0 $*"; exit 1
fi
command -v docker >/dev/null || echec "Docker est introuvable : installe l'application Docker depuis le Centre d'applications d'UGOS."
if docker compose version >/dev/null 2>&1; then DC=(docker compose)
elif command -v docker-compose >/dev/null; then DC=(docker-compose)
else echec "Docker Compose est introuvable."; fi
docker info >/dev/null 2>&1 || echec "Docker ne répond pas (est-il démarré ?)."
ok "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null)"
[ "$(uname -m)" = x86_64 ] || avertir "Processeur $(uname -m) : prévu pour Intel/AMD (x86_64), certains modèles peuvent manquer."
ram=$(awk '/MemTotal/ {printf "%d", $2 / 1048576}' /proc/meminfo)
[ "$ram" -ge 8 ] && ok "Mémoire : ${ram} Go" || avertir "Mémoire : ${ram} Go (8 Go conseillés, 16 Go avec l'IA locale de Paperasse)"
[ -d "$SOURCE/beta-nas" ] || echec "Lance ce script depuis le dossier du projet (celui qui contient beta-nas/)."

# ====================================================================== 2. Questions

etape "Quelques questions (Entrée = valeur proposée)"
# Par défaut : à côté du dossier téléchargé, donc sur le volume et dans le dossier Docker que tu as choisis
VOLUME=$(echo "$SOURCE" | grep -oE '^/volume[0-9]+' || true)
[ -n "$VOLUME" ] || VOLUME=$(ls -d /volume[0-9]* 2>/dev/null | head -n1 || true)
VOLUME=${VOLUME:-/opt}
if [[ "$SOURCE" == /volume* ]]; then dest_defaut="$(dirname "$SOURCE")/beta"; else dest_defaut="$VOLUME/docker/beta"; fi
demander DEST "Dossier d'installation" "$dest_defaut"
demander PRENOM "Ton prénom" "bastien"
PRENOM=$(normaliser "$PRENOM")
demander PIECE "Pièce où sera la tablette" "salon"
PIECE=$(normaliser "$PIECE")
if [ "$TRI" = o ]; then
  demander TRI "Laisser Paperasse (Bêta Tool) chercher tes papiers dans tous les volumes du NAS ? (o/n)" "o"
  TRI=$(echo "$TRI" | cut -c1 | tr '[:upper:]' '[:lower:]')
fi
ENV_BETA="$DEST/beta-nas/.env"
if [ -z "$(env_lire "$ENV_BETA" HA_TOKEN)" ]; then
  demander HA_EXISTANT "Adresse de TON Home Assistant s'il existe déjà, ex http://192.168.1.30:8123 (vide = en installer un)" ""
  if [ -n "$HA_EXISTANT" ]; then
    echo "  Identifiants de ton Home Assistant (pour créer le jeton de Bêta, le mot de passe n'est pas enregistré) :"
  else
    echo "  Compte Home Assistant (créé automatiquement s'il n'existe pas encore) :"
  fi
  demander HA_UTILISATEUR "Identifiant" "$PRENOM"
  HA_MDP_GENERE=0
  if [ -n "$HA_EXISTANT" ]; then
    # Ton compte existe déjà : il faut son vrai mot de passe, jamais un mot de passe généré
    while [ -z "${HA_MDP:-}" ]; do
      demander HA_MDP "Mot de passe de ton Home Assistant" "" secret
      [ -n "$HA_MDP" ] || { [ "$AUTO" = 1 ] && break; echo "  Le mot de passe est obligatoire pour ton Home Assistant."; }
    done
  else
    demander HA_MDP "Mot de passe (vide = généré)" "" secret
    if [ -z "$HA_MDP" ]; then HA_MDP=$(aleatoire 9); HA_MDP_GENERE=1; fi
  fi
fi
echo "  Discussion et automatisations : IA cloud, ou modèle puissant sur un PC avec carte graphique."
demander CLE_ANTHROPIC "Clé de l'IA cloud Claude (vide = aucune)" "" secret
demander PUISSANT_URL "Adresse d'Ollama sur un PC puissant, ex http://192.168.1.50:11434 (vide = aucun)" ""
[ -n "$PUISSANT_URL" ] && demander PUISSANT_MODELE "Modèle de ce PC" "qwen3.5:27b"
# Options gratuites en plus (posées une seule fois, même pendant une mise à jour)
PHOTOS="" DISCORD_JETON="" DISCORD_ID="" DISCORD_SALON_ID="" SMS_FREE=""
demander_une_fois PHOTOS DEMANDE_PHOTOS "Installer Immich : sauvegarde gratuite des photos du téléphone, comme Google Photos ? (o/n)" "o"
PHOTOS=$(echo "$PHOTOS" | cut -c1 | tr '[:upper:]' '[:lower:]')
MATTER=""
demander_une_fois MATTER DEMANDE_MATTER "Installer le serveur Matter de Bêta : tes appareils Matter (Wi-Fi, Thread) pilotés sans Home Assistant ? (o/n)" "o"
MATTER=$(echo "$MATTER" | cut -c1 | tr '[:upper:]' '[:lower:]')
CARTE=""
demander_une_fois CARTE DEMANDE_CARTE "Héberger Bêta Map sur le NAS (carte, recherche et itinéraires de la France, ~30 Go, construction de quelques heures) ? (o/n)" "o"
CARTE=$(echo "$CARTE" | cut -c1 | tr '[:upper:]' '[:lower:]')
demander_une_fois DISCORD_JETON DEMANDE_DISCORD "Jeton d'un bot Discord pour piloter Bêta et recevoir les alertes (vide = non ; voir INSTALLATION.md)" "" secret
if [ -n "$DISCORD_JETON" ]; then
  demander DISCORD_ID "Ton identifiant Discord (Discord › Paramètres › Avancés › Mode développeur, puis clic droit sur ton nom › Copier l'identifiant)" ""
  demander DISCORD_SALON_ID "Identifiant du salon des notifications (clic droit sur le salon › Copier l'identifiant ; vide = en message privé)" ""
fi
TAILSCALE=""
demander_une_fois TAILSCALE DEMANDE_TAILSCALE "Tailscale : Bêta, le Hub, Bêta Tool et le pont Betanova depuis le téléphone, même hors de la maison. Clé tskey-auth-… (console Tailscale › Settings › Keys ; vide = non)" "" secret
demander_une_fois SMS_FREE DEMANDE_SMS "SMS gratuits des alertes urgentes : chez Free Mobile, « identifiant:clé » de l'option Notifications par SMS (vide = non)" "" secret
PRIX_KWH=""
if [ -z "$(env_lire "$ENV_BETA" PRIX_KWH)" ]; then
  demander PRIX_KWH "Prix du kWh TTC sur ta facture d'électricité, en euros (page Énergie)" "0.2516"
fi

# ====================================================================== 3. Fichiers

etape "Installation des fichiers dans $DEST"
if [ "$SOURCE" != "$DEST" ]; then
  copier_code "$SOURCE/beta-nas" "$DEST/beta-nas"
  cp "$SOURCE/installer.sh" "$DEST/"
fi
chmod +x "$DEST/beta-nas/outils/fiche-api.sh"
ok "Code copié (réglages et données existants conservés)"

[ -f "$ENV_BETA" ] || cp "$DEST/beta-nas/.env.example" "$ENV_BETA"
chmod 600 "$ENV_BETA"
env_si_vide "$ENV_BETA" BETA_TOKEN "$(aleatoire 32)"
# https de la maison (GPS et guidage de Bêta Map) : le certificat « Bêta maison » couvre l'adresse actuelle du NAS
NOM_NAS=$(hostname 2>/dev/null | tr -cd 'A-Za-z0-9-')
env_ecrire "$ENV_BETA" HTTPS_NOMS "$(ip_nas)${NOM_NAS:+,$NOM_NAS.local}"
env_si_vide "$ENV_BETA" BETA_LECTURE_TOKEN "$(aleatoire 32)"
env_si_vide "$ENV_BETA" NAS_NOM "$(hostname 2>/dev/null || echo NAS)"
[ -n "$CLE_ANTHROPIC" ] && env_ecrire "$ENV_BETA" ANTHROPIC_API_KEY "$CLE_ANTHROPIC"
if [ -n "${HA_EXISTANT:-}" ]; then
  env_ecrire "$ENV_BETA" HA_URL "${HA_EXISTANT%/}"
  profil_retirer homeassistant
elif ! grep -q '^COMPOSE_PROFILES=' "$ENV_BETA"; then
  # Installation d'avant cette option : on garde le Home Assistant du NAS s'il était utilisé
  case "$(env_lire "$ENV_BETA" HA_URL)" in
    *host.docker.internal*|"") env_ecrire "$ENV_BETA" COMPOSE_PROFILES homeassistant ;;
    *) env_ecrire "$ENV_BETA" COMPOSE_PROFILES "" ;;
  esac
fi
[ -n "$PUISSANT_URL" ] && env_ecrire "$ENV_BETA" PUISSANT_URL "$PUISSANT_URL" && env_ecrire "$ENV_BETA" PUISSANT_MODELE "$PUISSANT_MODELE"
BETA_TOKEN=$(env_lire "$ENV_BETA" BETA_TOKEN)
# Réglages d'OpenClaw, qui n'existe plus
sed -i '/^OPENCLAW_URL=/d; /^# Adresse d.OpenClaw/d' "$ENV_BETA"
ok "Réglages : $ENV_BETA (jeton généré)"

CONFIG="$DEST/beta-nas/config/config.yaml"
if [ ! -f "$CONFIG" ]; then
  zones="    rez-de-chaussee: [salon, sejour, entree, cuisine]
    etage: [couloir-etage, chambre, bureau]
    grenier: [grenier]
    exterieur: [jardin, cour, sonnette]"
  echo "$zones" | grep -qE "[[ ]$PIECE[],]" || zones="$zones
    tablette: [$PIECE]"
  cat > "$CONFIG" <<EOF
# Généré par installer.sh. Toutes les options sont décrites dans config.example.yaml.
seuil_confiance: 0.4

personnes:
  $PRENOM:
    role: admin
    companion: person.$PRENOM

maison:
  validite_minutes: 15
  zones:
$zones

# Caméras Reolink : voir la section « cameras » de config.example.yaml
cameras: []
EOF
  ok "Configuration : $CONFIG"
else
  ok "Configuration existante conservée"
fi

# ====================================================================== 4. Papiers (Paperasse de Bêta Tool)

# OpenClaw n'est plus utilisé : ses conteneurs, son image et son dossier sont retirés
if [ -d "$DEST/openclaw-nas" ] || docker inspect openclaw >/dev/null 2>&1 || docker inspect openclaw-trieur >/dev/null 2>&1; then
  etape "Retrait d'OpenClaw"
  if [ -f "$DEST/openclaw-nas/docker-compose.yml" ]; then
    (cd "$DEST/openclaw-nas" && "${DC[@]}" --profile cli down --rmi all --remove-orphans >/dev/null 2>&1) || true
  fi
  for c in openclaw openclaw-trieur; do docker rm -f "$c" >/dev/null 2>&1 || true; done
  docker images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep -E '(^|/)openclaw' | xargs -r docker rmi -f >/dev/null 2>&1 || true
  docker network rm openclaw_defaut >/dev/null 2>&1 || true
  rm -rf "$DEST/openclaw-nas" "$DEST/installation-openclaw.log"
  ok "OpenClaw retiré (les papiers sont rangés par Paperasse, dans Bêta Tool)"
fi

sous_nas() { # /volume3/Docker/beta -> /nas/volume3/Docker/beta (chemin vu par Bêta Tool)
  case "$1" in /volume[0-9]*) echo "/nas${1}" ;; *) echo "" ;; esac
}
SURCHARGE="$DEST/beta-nas/docker-compose.override.yml"
mkdir -p "$DEST/beta-nas/data/beta" "$DEST/beta-nas/data/ponts"
# Bêta home n'est plus un conteneur à part : sa page fait partie de Bêta
docker rm -f beta-home beta-alexa >/dev/null 2>&1 || true
# L'ancien trieur de documents est supprimé : tout passe par Paperasse (Bêta Tool › Paperasse)
if docker inspect beta-trieur >/dev/null 2>&1 || [ -d "$DEST/beta-nas/data/tri" ]; then
  docker rm -f beta-trieur >/dev/null 2>&1 || true
  docker images --format '{{.Repository}}' 2>/dev/null | grep -E '(^|[-_])trieur$' | xargs -r docker rmi -f >/dev/null 2>&1 || true
  rm -rf "$DEST/beta-nas/data/tri" "$DEST/beta-nas/trieur"  # seulement l'état de l'ancien trieur : tes fichiers ne sont pas touchés
  ok "Ancien trieur de documents supprimé : Paperasse (Bêta Tool) range tes papiers"
fi
if [ -f "$ENV_BETA" ]; then  # réglages de l'ancien trieur, devenus inutiles
  sed -i -E '/^(TRI_URL|TRI_HEURES|TRI_RANGEMENT|TRI_IGNORER|TRI_LIEN|TRI_PROPOSITIONS|PUID|PGID)=/d' "$ENV_BETA"
fi
env_ecrire "$ENV_BETA" BETA_TOOL_LIEN "http://$(ip_nas):8080"
VOLUMES_NAS=$(ls -d /volume[0-9]* 2>/dev/null || true)
if [ "$TRI" = o ] && [ -n "$VOLUMES_NAS" ]; then
  env_si_vide "$ENV_BETA" TRI_MODELE "qwen3.5:9b"  # l'IA locale aide Paperasse pour les papiers difficiles
  # Paperasse voit tous les volumes du NAS (/volume1 -> /nas/volume1…) pour y trouver tes papiers
  {
    echo "# Écrit par installer.sh : les volumes du NAS où Paperasse (Bêta Tool) cherche tes papiers."
    echo "services:"
    echo "  beta-tool:"
    echo "    volumes:"
    for v in $VOLUMES_NAS; do echo "      - \"$v:/nas/${v#/}\""; done
  } > "$SURCHARGE"
  ok "Paperasse cherchera tes papiers dans : $(echo $VOLUMES_NAS | tr ' ' ',')"
else
  printf 'services:\n  beta-tool:\n    volumes: []\n' > "$SURCHARGE"
fi

# ---------------------------------------------------------------- Bêta Tool (http://IP:8080)
# Reprend ton installation existante (/volume3/BetaTool et /volume3/Docker/Beta-tool/data) si elle existe
if [ -z "$(env_lire "$ENV_BETA" BETA_TOOL_DONNEES)" ]; then
  if [ -d /volume3/Docker/Beta-tool/data ]; then env_ecrire "$ENV_BETA" BETA_TOOL_DONNEES /volume3/Docker/Beta-tool/data
  else env_ecrire "$ENV_BETA" BETA_TOOL_DONNEES "$DEST/beta-nas/data/tool"; fi
fi
if [ -z "$(env_lire "$ENV_BETA" BETA_TOOL_FICHIERS)" ]; then
  if [ -d /volume3/BetaTool ]; then env_ecrire "$ENV_BETA" BETA_TOOL_FICHIERS /volume3/BetaTool
  else env_ecrire "$ENV_BETA" BETA_TOOL_FICHIERS "$VOLUME/BetaTool"; fi
fi
env_si_vide "$ENV_BETA" ONLYOFFICE_JWT_SECRET "$(aleatoire 21)"
FICHIERS_TOOL=$(env_lire "$ENV_BETA" BETA_TOOL_FICHIERS)
for d in Telechargements Conversions PDF Decompresses Documents Photos Recus Telephones; do mkdir -p "$FICHIERS_TOOL/$d"; done
mkdir -p "$(env_lire "$ENV_BETA" BETA_TOOL_DONNEES)"
# L'ancien Bêta Tool lancé à part (son propre docker-compose) laisse la place : ses données restent dans ses dossiers
for c in beta-tool beta-work vaultwarden wg-easy; do
  projet=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$c" 2>/dev/null || true)
  if [ -n "$projet" ] && [ "$projet" != beta-nas ]; then
    docker rm -f "$c" >/dev/null 2>&1 && ok "Ancien conteneur $c retiré (ses données sont conservées)"
  fi
done

# Options : photos (Immich), bot Discord, SMS Free Mobile
for m in ${MEMOS:-}; do env_ecrire "$ENV_BETA" "$m" fait; done
if [ "$PHOTOS" = o ]; then
  profil_ajouter photos
  env_si_vide "$ENV_BETA" IMMICH_DB_MOT_DE_PASSE "$(aleatoire 16)"
  if [ -z "$(env_lire "$ENV_BETA" IMMICH_PHOTOS)" ]; then
    if [ -d "$VOLUME/Photos" ]; then env_ecrire "$ENV_BETA" IMMICH_PHOTOS "$VOLUME/Photos/Immich"
    else env_ecrire "$ENV_BETA" IMMICH_PHOTOS "$VOLUME/Immich"; fi
  fi
  mkdir -p "$(env_lire "$ENV_BETA" IMMICH_PHOTOS)" "$DEST/beta-nas/data/immich/postgres"
  ok "Immich : photos du téléphone dans $(env_lire "$ENV_BETA" IMMICH_PHOTOS)"
fi
if [ "$MATTER" = o ]; then
  profil_ajouter matter
  # Le serveur Matter n'écoute que le NAS et la passerelle Docker (celle que les conteneurs appellent host.docker.internal)
  PASSERELLE=$(ip -4 -o addr show docker0 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n1)
  env_ecrire "$ENV_BETA" MATTER_IP_DOCKER "${PASSERELLE:-172.17.0.1}"
  env_si_vide "$ENV_BETA" MATTER_URL "ws://host.docker.internal:$(env_lire "$ENV_BETA" MATTER_PORT | grep . || echo 5580)/ws"
  mkdir -p "$DEST/beta-nas/data/matter"
  ok "Serveur Matter : appareils à ajouter dans Bêta › Plus › Marques en direct › Matter"
fi
if [ "$CARTE" = o ]; then
  profil_ajouter carte
  mkdir -p "$DEST/beta-nas/data/carte/tuiles" "$DEST/beta-nas/data/carte/itineraires" "$DEST/beta-nas/data/carte/recherche"
  # Bêta parle aux services de carte par le réseau Docker ; tant qu'ils construisent, il reste sur l'IGN
  env_si_vide "$ENV_BETA" CARTE_VALHALLA_URL "http://carte-itineraires:8002"
  env_si_vide "$ENV_BETA" CARTE_PHOTON_URL "http://carte-recherche:2322"
  env_si_vide "$ENV_BETA" CARTE_TUILES_URL "http://carte-tuiles:8080"
  # Mémoire et processeurs prêtés aux constructions, selon le NAS (modifiables dans .env)
  RAM_GO=$(awk '/MemTotal/ {printf "%d", $2/1024/1024}' /proc/meminfo 2>/dev/null)
  if [ "${RAM_GO:-0}" -ge 12 ]; then env_si_vide "$ENV_BETA" CARTE_RAM_TUILES 4g
  elif [ "${RAM_GO:-0}" -ge 7 ]; then env_si_vide "$ENV_BETA" CARTE_RAM_TUILES 3g
  else env_si_vide "$ENV_BETA" CARTE_RAM_TUILES 2g; fi
  COEURS=$(nproc 2>/dev/null || echo 2)
  env_si_vide "$ENV_BETA" CARTE_THREADS "$(( COEURS > 3 ? COEURS / 2 : 1 ))"
  LIBRE_GO=$(df -Pk "$DEST/beta-nas/data/carte" 2>/dev/null | awk 'NR==2 {printf "%d", $4/1024/1024}')
  if [ "${LIBRE_GO:-0}" -lt 35 ]; then
    avertir "Bêta Map : seulement ${LIBRE_GO:-?} Go libres là où est installé Bêta ; il en faut ~35 pendant la construction."
  fi
  [ "${RAM_GO:-0}" -lt 6 ] && avertir "Bêta Map : ${RAM_GO:-?} Go de mémoire, la construction risque d'être très lente (l'IGN reste utilisé en attendant)."
  ok "Bêta Map sur le NAS : construction lancée en fond (quelques heures) ; suivi dans Bêta Map › Trajet, ou : docker logs -f beta-carte-itineraires"
fi
if [ -n "$DISCORD_JETON" ]; then
  env_ecrire "$ENV_BETA" DISCORD_TOKEN "$DISCORD_JETON"
  [ -n "$DISCORD_ID" ] && env_ecrire "$ENV_BETA" DISCORD_UTILISATEURS "${DISCORD_ID//[^0-9]/}=$PRENOM"
  [ -n "$DISCORD_SALON_ID" ] && env_ecrire "$ENV_BETA" DISCORD_SALON "${DISCORD_SALON_ID//[^0-9]/}"
fi
if [ -n "$(env_lire "$ENV_BETA" DISCORD_TOKEN)" ]; then
  profil_ajouter discord
  notif_ajouter discord-bot || true
fi
if [ -n "$TAILSCALE" ]; then
  env_ecrire "$ENV_BETA" TS_AUTHKEY "$TAILSCALE"
  profil_ajouter pont
fi
if a_profil pont; then
  # Tailscale (HTTPS sur le tailnet) + pont Betanova Mobile ; la clé Tailscale ne sert qu'à la première connexion
  mkdir -p "$DEST/beta-nas/data/tailscale" "$DEST/beta-nas/data/pont/etat"
  CONF_PONT="$DEST/beta-nas/data/pont/config.json"
  # le pont écrit dans « Mes fichiers » avec l'identité du propriétaire de ce dossier (sinon : Permission denied)
  DOSSIER_PONT=$(env_lire "$ENV_BETA" PONT_DOSSIER | grep . || env_lire "$ENV_BETA" BETA_TOOL_FICHIERS)
  if [ -d "$DOSSIER_PONT" ] && [ "$(stat -c %u "$DOSSIER_PONT")" != 0 ]; then
    env_ecrire "$ENV_BETA" PONT_PUID "$(stat -c %u "$DOSSIER_PONT")"
    env_ecrire "$ENV_BETA" PONT_PGID "$(stat -c %g "$DOSSIER_PONT")"
  fi
  if [ ! -f "$CONF_PONT" ]; then
    sed "s/REMPLACE-MOI-par-une-longue-phrase-secrete-de-32-caracteres-ou-plus/$(aleatoire 24)/" \
      "$DEST/beta-nas/betanova-pont/config.example.json" > "$CONF_PONT"
    avertir "Pont Betanova : remplis tes agendas et tes boîtes mail dans $CONF_PONT (voir betanova-pont/LISEZMOI.md)"
  fi
  chown "$(env_lire "$ENV_BETA" PONT_PUID | grep . || echo 1000):$(env_lire "$ENV_BETA" PONT_PGID | grep . || echo 10)" "$CONF_PONT" 2>/dev/null || true
  chmod 600 "$CONF_PONT"
  chown "$(env_lire "$ENV_BETA" PONT_PUID | grep . || echo 1000):$(env_lire "$ENV_BETA" PONT_PGID | grep . || echo 10)" "$DEST/beta-nas/data/pont/etat" 2>/dev/null || true
  ok "Tailscale et pont Betanova : le NAS apparaîtra dans ta console Tailscale sous « $(env_lire "$ENV_BETA" PONT_NOM_TAILSCALE | grep . || echo betanova-pont) »"
fi
[ -n "$SMS_FREE" ] && notif_ajouter "freemobile:${SMS_FREE// /}@urgent" || true

# Énergie et lien ouvert en touchant une alerte
[ -n "$PRIX_KWH" ] && env_ecrire "$ENV_BETA" PRIX_KWH "${PRIX_KWH/,/.}"
env_ecrire "$ENV_BETA" BETA_LIEN "http://$(ip_nas):8800/home/"

# Sauvegarde de la nuit : sur un autre volume que le projet si le NAS en a un (un disque qui lâche ne prend pas tout)
if [ -z "$(env_lire "$ENV_BETA" SAUVEGARDE_DOSSIER)" ]; then
  AUTRE=$(ls -d /volume[0-9]* 2>/dev/null | grep -vx "$VOLUME" | head -n1 || true)
  env_ecrire "$ENV_BETA" SAUVEGARDE_DOSSIER "${AUTRE:-$VOLUME}/Sauvegardes/Beta"
fi
mkdir -p "$(env_lire "$ENV_BETA" SAUVEGARDE_DOSSIER)"
ok "Sauvegarde chaque nuit dans $(env_lire "$ENV_BETA" SAUVEGARDE_DOSSIER)"
# Jamais parcourus par Paperasse : l'installation de Bêta, le dossier téléchargé, les dossiers de Bêta Tool, les sauvegardes
IGNORER=""
for d in "$DEST" "$SOURCE" "$(env_lire "$ENV_BETA" BETA_TOOL_FICHIERS)" "$(env_lire "$ENV_BETA" BETA_TOOL_DONNEES)" \
         "$(env_lire "$ENV_BETA" SAUVEGARDE_DOSSIER)" "$VOLUME/docker" "$VOLUME/Docker"; do
  c=$(sous_nas "$d"); [ -n "$c" ] && IGNORER="${IGNORER:+$IGNORER;}$c"
done
env_ecrire "$ENV_BETA" PAPERASSE_IGNORER "$IGNORER"

# ====================================================================== 5. Bêta

etape "Démarrage de Bêta (première fois : 5 à 15 minutes)"
cd "$DEST/beta-nas"
mkdir -p data
# Ton propre Home Assistant est utilisé : celui du NAS est arrêté (ses données restent dans data/)
if ! a_profil homeassistant && docker inspect homeassistant >/dev/null 2>&1; then
  docker stop homeassistant >/dev/null 2>&1; docker rm homeassistant >/dev/null 2>&1
  ok "Home Assistant du NAS arrêté : Bêta utilise $(env_lire "$ENV_BETA" HA_URL)"
fi
JOURNAL="$DEST/installation-beta.log"
echo "  (journal détaillé : $JOURNAL)"
if ! "${DC[@]}" up -d --build > "$JOURNAL" 2>&1; then
  echo; tail -n 25 "$JOURNAL" | sed 's/^/    /'
  echec "Le démarrage de Bêta a échoué (message ci-dessus). Envoie-le pour qu'on corrige."
fi
"${DC[@]}" ps --format '  {{.Name}} : {{.Status}}' 2>/dev/null || "${DC[@]}" ps
docker inspect -f '{{.State.Running}}' beta 2>/dev/null | grep -q true \
  || { docker logs --tail 25 beta 2>&1 | sed 's/^/    /'; echec "Bêta ne reste pas démarré (journal ci-dessus)."; }
ok "Bêta est démarré"

etape "Home Assistant"
if [ -z "$(env_lire "$ENV_BETA" HA_TOKEN)" ]; then
  HA_INTERNE=$(env_lire "$ENV_BETA" HA_URL)
  HA_HOTE=${HA_INTERNE/host.docker.internal/127.0.0.1}
  echo "  Attente de Home Assistant ($HA_HOTE)…"
  attendre "Home Assistant" 600 curl -sf --noproxy '*' -o /dev/null "$HA_HOTE/manifest.json" \
    || avertir "Home Assistant ne répond pas encore"
  NOM_AFFICHE="$(echo "${PRENOM:0:1}" | tr '[:lower:]' '[:upper:]')${PRENOM:1}"
  if jeton=$("${DC[@]}" run --rm --no-deps -T beta python -m app.installation ha \
        --url "$HA_INTERNE" --nom "$NOM_AFFICHE" \
        --utilisateur "$HA_UTILISATEUR" --mot-de-passe "$HA_MDP" | tail -n1) && [ -n "$jeton" ]; then
    env_ecrire "$ENV_BETA" HA_TOKEN "$jeton"
    "${DC[@]}" up -d >/dev/null 2>&1
    ok "Compte et jeton Home Assistant prêts"
  else
    HA_ECHEC=1
    avertir "Jeton Home Assistant non créé automatiquement. Crée-le dans Home Assistant (Profil → Sécurité →"
    avertir "Jetons d'accès longue durée), puis : sudo $DEST/beta-nas/outils/fiche-api.sh regler HA_TOKEN <jeton>"
  fi
else
  ok "Jeton Home Assistant déjà configuré"
fi

etape "Alertes sur le téléphone et Bêta Tool"
REDEMARRER=0
if ! env_lire "$ENV_BETA" NOTIFICATIONS | grep -q "ha:" && [ -n "$(env_lire "$ENV_BETA" HA_TOKEN)" ]; then
  # Les téléphones qui ont l'appli Home Assistant reçoivent les alertes (et les notifications de Bêta Tool)
  TELEPHONES=$(docker exec beta python -m app.installation telephones --url "$(env_lire "$ENV_BETA" HA_URL)" \
    --jeton "$(env_lire "$ENV_BETA" HA_TOKEN)" 2>/dev/null | tail -n1 || true)
  if [ -n "$TELEPHONES" ]; then
    for t in $TELEPHONES; do notif_ajouter "$t" || true; done; REDEMARRER=1
    ok "Alertes envoyées sur : $(echo "$TELEPHONES" | sed 's/ha:mobile_app_//g; s/ /, /g')"
  else
    avertir "Aucun téléphone avec l'appli Home Assistant : installe l'appli « Home Assistant » sur ton téléphone,"
    avertir "connecte-la à ta maison, puis relance l'installateur (ou remplis NOTIFICATIONS dans .env)."
  fi
fi
[ -n "$(env_lire "$ENV_BETA" NOTIFICATIONS)" ] && ok "Alertes envoyées vers : $(env_lire "$ENV_BETA" NOTIFICATIONS \
  | sed -E 's#https?://[^ ]*#(webhook)#g; s#freemobile:[^ @]*#SMS Free Mobile#g; s#sms:[^ @]*#SMS Android#g; s#ha:mobile_app_##g; s# #, #g')"
if [ -z "$(env_lire "$ENV_BETA" BETA_TOOL_JETON)" ] || [ "$(env_lire "$ENV_BETA" BETA_TOOL_JETON_DROITS)" != "assistant,extension,hub" ]; then
  # Jeton « Commandes vocales et widget » + « Extension » + droits de Bêta Hub (mails, agenda, notes, recettes, colis,
  # médias, fichiers) créé dans Bêta Tool (visible et révocable dans Réglages → API). Ancien jeton : remplacé.
  attendre "Bêta Tool" 300 docker exec beta-tool python -c "import api" >/dev/null 2>&1 || true
  JETON_TOOL=$(docker exec beta-tool python scripts/jeton_beta.py "$PRENOM" 2>/dev/null | tail -n1 || true)
  if [ "${JETON_TOOL#bt_}" != "$JETON_TOOL" ]; then
    env_ecrire "$ENV_BETA" BETA_TOOL_JETON "$JETON_TOOL"; env_ecrire "$ENV_BETA" BETA_TOOL_JETON_DROITS "assistant,extension,hub"; REDEMARRER=1
    ok "Bêta relié à Bêta Tool (résumé du matin, courses, agenda et colis à la voix, et Bêta Hub)"
  else
    avertir "Bêta Tool pas encore prêt : relance l'installateur plus tard pour relier Bêta et Bêta Tool"
  fi
else
  ok "Bêta est relié à Bêta Tool"
fi
if a_profil pont && [ -z "$(env_lire "$ENV_BETA" BETA_TOOL_JETON_PONT)" ]; then
  # le mobile lit les boîtes mail et agendas ajoutés dans Bêta Hub (jeton en lecture seule : mails et agenda)
  JETON_PONT_TOOL=$(docker exec beta-tool python scripts/jeton_beta.py --pont "$PRENOM" 2>/dev/null | tail -n1 || true)
  if [ "${JETON_PONT_TOOL#bt_}" != "$JETON_PONT_TOOL" ]; then
    env_ecrire "$ENV_BETA" BETA_TOOL_JETON_PONT "$JETON_PONT_TOOL"; REDEMARRER=1
    ok "Betanova Mobile lit les mails et l'agenda de Bêta Hub"
  fi
fi
if [ "$REDEMARRER" = 1 ]; then
  "${DC[@]}" up -d >/dev/null 2>&1  # relit .env (jetons, destinations) ; les profils actifs seulement
  if [ -n "$(env_lire "$ENV_BETA" NOTIFICATIONS)" ] \
     && attendre "Bêta" 90 curl -sf --noproxy '*' -o /dev/null http://127.0.0.1:8800/sante \
     && curl -sf --noproxy '*' -X POST -H "Authorization: Bearer $BETA_TOKEN" http://127.0.0.1:8800/v1/alertes/test >/dev/null; then
    ok "Notification d'essai envoyée : regarde ton téléphone 🔔"
  fi
fi

etape "Modèle d'IA local de Bêta"
MODELE=$(env_lire "$ENV_BETA" OLLAMA_MODEL); MODELE=${MODELE:-qwen2.5:3b}
attendre "Ollama" 120 docker exec beta-ollama ollama list || true
docker exec beta-ollama ollama pull "$MODELE" 2>&1 | tail -n1 && ok "$MODELE prêt" || avertir "Téléchargement de $MODELE à refaire"
env_si_vide "$ENV_BETA" TRI_MODELE "qwen3.5:9b"
if [ -n "$(env_lire "$ENV_BETA" TRI_MODELE)" ]; then
  MODELE_TRI=$(env_lire "$ENV_BETA" TRI_MODELE)
  echo "  Modèle qui lit les papiers difficiles (Paperasse) et écrit les automatisations : $MODELE_TRI (environ 6 Go, une seule fois)…"
  docker exec beta-ollama ollama pull "$MODELE_TRI" 2>&1 | tail -n1 && ok "$MODELE_TRI prêt" || avertir "Téléchargement de $MODELE_TRI à refaire"
fi

# ====================================================================== 6. Résumé

IP=$(ip_nas)
etape "C'est prêt !"
cat <<EOF

  ${G}Bêta${N}              http://$IP:8800        (accueil, discussion, maison ; sans jeton à la maison)
  ${G}Home Assistant${N}    $(env_lire "$ENV_BETA" HA_URL | sed "s#host.docker.internal#$IP#")
EOF
[ "$TRI" = o ] && echo "  ${G}Papiers du NAS${N}    http://$IP:8800/hub/#outil/paperasse/nas  (Paperasse, dans Bêta Hub : les papiers trouvés, à ranger d'un clic)"
echo "  ${G}Bêta home${N}         http://$IP:8800/home/  (maison, musique, Plex ; Alexa et HomeKit : boutons en haut)"
echo "  ${G}Bêta Tool${N}         http://$IP:8080        (ta boîte à outils : onglet « Bêta Tool » de la barre)"
a_profil photos && echo "  ${G}Photos (Immich)${N}   http://$IP:2283        (crée ton compte, puis appli « Immich » sur le téléphone : sauvegarde automatique)"
echo "  ${G}Guidage (https)${N}   https://$IP:8443/carte/  (une fois : installe http://$IP:8800/certificat sur le téléphone)"
a_profil carte && echo "  ${G}Bêta Map${N}          http://$IP:8800/carte/  (hébergée sur le NAS ; IGN en attendant la fin de la construction)"
a_profil matter && echo "  ${G}Matter${N}            http://$IP:8800/dev/  (Matter › colle le code de partage d'un appareil › Associer)"
if a_profil pont; then
  # Le vrai nom Tailscale du NAS (ex. betanova-pont.tail1234.ts.net), une fois connecté ; sinon un modèle à compléter
  TS_NOM=$(docker exec betanova-tailscale tailscale status --json 2>/dev/null | grep -o '"DNSName": *"[^"]*' | head -n1 | sed 's/.*"//; s/\.$//')
  [ -n "$TS_NOM" ] || TS_NOM="$(env_lire "$ENV_BETA" PONT_NOM_TAILSCALE | grep . || echo betanova-pont).TON-TAILNET.ts.net"
  JETON_PONT=$(grep -o '"token": *"[^"]*' "$DEST/beta-nas/data/pont/config.json" 2>/dev/null | sed 's/.*"//')
  echo "  ${G}Betanova Mobile${N}   https://$TS_NOM  (sur l'iPhone, Tailscale connecté : Safari › Partager › Sur l'écran d'accueil)"
  echo "                    à la maison : http://$IP:8790 · jeton du pont : ${G}${JETON_PONT:-voir data/pont/config.json}${N}"
  echo "  ${G}Hors de la maison${N} https://$TS_NOM:8800/hub/  (Bêta Hub ; :8800/home/ Bêta Home, :8080 Bêta Tool, :11434/v1 IA du NAS)"
fi
a_profil discord && echo "  ${G}Bot Discord${N}       tape /aide dans ton serveur Discord"
echo "  ${G}Écran de veille${N}   http://$IP:8800/home/?veille=1&piece=$PIECE  (à ouvrir une fois sur l'écran de la tablette)"
if [ "${HA_MDP_GENERE:-0}" = 1 ] && [ -z "${HA_ECHEC:-}" ]; then
  echo
  echo "  ${J}Compte Home Assistant${N} : identifiant ${G}$HA_UTILISATEUR${N}, mot de passe ${G}$HA_MDP${N}  ← note-le"
fi
cat <<EOF

  ${G}Tablette${N} : installe l'APK Bêta, ouvre-la et scanne ce QR code
  (ou depuis un PC : http://$IP:8800/tableau → « Afficher le QR d'appairage »).

EOF
docker exec beta python -m app.installation qr --url "http://$IP:8800" --jeton "$BETA_TOKEN" --piece "$PIECE" 2>/dev/null \
  || echo "  Adresse : http://$IP:8800 · Jeton : sudo $DEST/beta-nas/outils/fiche-api.sh --secrets"
cat <<EOF

  Ensuite, dans Home Assistant : ajoute tes appareils et range-les dans des pièces.
  Fiche de connexion complète : ${G}sudo $DEST/beta-nas/outils/fiche-api.sh${N}
  Mise à jour plus tard : relance ${G}sudo $DEST/installer.sh${N} depuis le nouveau dossier téléchargé.
EOF
