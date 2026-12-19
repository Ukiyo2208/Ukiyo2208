# Tailscale et pont Betanova (profil `pont` de Bêta)

Ce profil ajoute deux conteneurs au Docker de Bêta :

- **`betanova-tailscale`** : Tailscale. Ton NAS rejoint ton réseau Tailscale sous le nom `betanova-pont`, en HTTPS.
  Depuis le téléphone (appli Tailscale connectée), même hors de la maison :
  - `https://betanova-pont.TON-TAILNET.ts.net:8800` : Bêta (Bêta Home, Bêta Hub `/hub/`, carte…) ;
  - `https://betanova-pont.TON-TAILNET.ts.net:8080` : Bêta Tool ;
  - `https://betanova-pont.TON-TAILNET.ts.net` : **l'appli Betanova Mobile** et son pont (`/api/…`) ;
  - `https://betanova-pont.TON-TAILNET.ts.net:11434/v1` : l'IA du NAS (Ollama), pour Betanova Mobile.
  Rien n'est ouvert sur Internet (ce n'est pas Funnel) : seuls tes appareils Tailscale y arrivent. Par Tailscale, Bêta
  ne te considère jamais « à la maison » : il faut une clé (`bh_…`, `hub_…`) ou un jeton.
- **`betanova-pont`** : le pont de l'appli Betanova Mobile (iPhone). Il lit ton **agenda** (iCloud, Outlook) et tes
  **mails** (Gmail, iCloud) en **lecture seule**, donne accès à un **dossier du NAS** (sans suppression), à la
  **musique**, aux **podcasts**, aux photos **Immich**, aux **notes**, aux **itinéraires** et aux **bornes de recharge**.

## Mise en route

1. **Console Tailscale** › DNS : active **MagicDNS** et **HTTPS Certificates**. Puis Settings › Keys ›
   **Generate auth key** : copie la clé `tskey-auth-…`.
2. Relance l'installateur de Bêta : il demande la clé Tailscale (une seule fois). Ou à la main, dans `beta-nas/.env` :
   `TS_AUTHKEY=tskey-auth-…`, ajoute `pont` à `COMPOSE_PROFILES` (ex. `COMPOSE_PROFILES=photos,carte,pont`), puis
   `sudo docker compose up -d --build`.
3. L'installateur crée `beta-nas/data/pont/config.json` avec un jeton tiré au hasard (le champ `"token"`). Remplis-y
   tes agendas et tes boîtes mail (voir plus bas), puis `sudo docker restart betanova-pont`.
4. Après une minute, le NAS apparaît dans la console Tailscale. Le nom exact de ton tailnet (`TON-TAILNET.ts.net`)
   est dans la console, section DNS. La clé Tailscale ne sert qu'à la première connexion : la connexion est gardée
   dans `data/tailscale`.

Réglages dans `beta-nas/.env` :
- `PONT_NOM_TAILSCALE` : le nom du NAS dans Tailscale (`betanova-pont` par défaut) ;
- `PONT_DOSSIER` : le dossier du NAS ouvert par le pont (par défaut celui de Bêta Tool, `BETA_TOOL_FICHIERS`) ;
- `PONT_PUID` / `PONT_PGID` : l'utilisateur propriétaire de ce dossier (souvent 1000 et 10 sur UGOS ; vérifie avec
  `id ton_utilisateur` en SSH).

## Les accès aux mails et agendas (10 minutes)

**iCloud (agenda et mails)**
1. Va sur account.apple.com, puis Connexion et sécurité, puis **Mots de passe pour app**.
2. Crée un mot de passe nommé « Betanova pont ». Il est au format `xxxx-xxxx-xxxx-xxxx`.
3. Identifiant : ton adresse Apple complète (par exemple `marc@icloud.com`).
Le même mot de passe d'app sert à l'agenda (CalDAV) et aux mails (IMAP).

**Gmail**
1. La validation en deux étapes doit être activée sur ton compte Google.
2. Va sur myaccount.google.com/apppasswords et crée un mot de passe nommé « Betanova pont » (16 lettres).

**Outlook / Exchange (agenda)**
1. Ouvre Outlook sur le web, puis Paramètres, puis Calendrier, puis **Calendriers partagés**.
2. Sous « Publier un calendrier », choisis ton calendrier et le niveau de détail, puis touche **Publier**.
3. Copie le **lien ICS**.
Si la section « Publier » n'apparaît pas, c'est que ton entreprise l'a bloquée : il faudra demander au service informatique.
Garde ce lien secret : n'importe qui qui l'a peut lire l'agenda publié.

## Remplir `data/pont/config.json`

```json
{
  "token": "déjà rempli par l'installateur",
  "timezone": "Europe/Paris",
  "allowed_origins": ["http://localhost:8000"],
  "calendars": [
    {"name": "iCloud", "type": "caldav", "url": "https://caldav.icloud.com/",
     "user": "toi@icloud.com", "password": "xxxx-xxxx-xxxx-xxxx"},
    {"name": "Outlook", "type": "ics", "url": "https://outlook.office365.com/owa/calendar/…/reachcalendar.ics"}
  ],
  "mailboxes": [
    {"name": "Gmail",  "host": "imap.gmail.com",   "user": "toi@gmail.com",  "password": "abcd efgh ijkl mnop"},
    {"name": "iCloud", "host": "imap.mail.me.com", "user": "toi@icloud.com", "password": "xxxx-xxxx-xxxx-xxxx"}
  ],
  "files_root": "/partage",
  "immich": {"url": "http://immich-server:2283", "api_key": "COLLE-ICI-TA-CLE-API-IMMICH"},
  "valhalla": "http://carte-itineraires:8002",
  "map_pmtiles": "/cartes/france.pmtiles",
  "irve": true
}
```

- Ne garde que ce que tu utilises : une boîte ou un agenda sans mot de passe d'app ne marchera pas.
- `allowed_origins` : l'adresse où Betanova est ouverte sur ton iPhone (`http://localhost:8000` avec a-Shell).
- Pour ne garder que certains calendriers iCloud : `"only": ["Perso", "Famille"]`.
- **Immich** : dans Immich, Paramètres du compte › Clés API › Nouvelle clé (lecture des albums et des photos).
  L'adresse `http://immich-server:2283` est celle d'Immich installé par Bêta (profil `photos`).
- **Itinéraires** : Valhalla de Bêta Map (profil `carte`). **Carte** : le pont lit un fichier `france.pmtiles`
  dans `data/carte/tuiles` ; Bêta Map construit un `france.mbtiles`, donc la carte du pont reste vide tant qu'il n'y
  a pas de `.pmtiles` (les itinéraires et les bornes marchent quand même).
- Le fichier contient des mots de passe : l'installateur le laisse lisible par son seul propriétaire (`chmod 600`).

## Installer Betanova Mobile sur l'iPhone (servie par le NAS)

L'appli est dans ce dossier (`mobile/`) et le pont la sert à sa racine : plus besoin de a-Shell ni d'hébergement.

1. Sur l'iPhone, installe l'appli **Tailscale** (même compte que la console) et **connecte**-la.
2. Dans **Safari**, ouvre `https://betanova-pont.TON-TAILNET.ts.net` (l'installateur affiche l'adresse exacte à la fin).
3. **Partager › Sur l'écran d'accueil**, garde « Ouvrir en tant qu'app web », puis lance Betanova Mobile depuis l'icône.
4. **Connexions › Pont du NAS** : l'adresse Tailscale est déjà remplie ; colle le **jeton** (`"token"` de
   `data/pont/config.json`, affiché aussi à la fin de l'installateur), puis **Tester**.
5. **Connexions › IA du NAS** (facultatif) : `https://betanova-pont.TON-TAILNET.ts.net:11434/v1`, sans jeton, puis
   **Tester** et choisis un modèle (ex. `qwen3.5:9b`, celui de Bêta).
6. En Wi-Fi : télécharge le modèle du téléphone si tu veux, puis Réglages › « Préparer le scan et le PDF pour le hors-ligne ».

Tes données (agents, conversations, notes…) restent **sur le téléphone**, liées à l'adresse de l'appli. Si tu
utilisais déjà Betanova par a-Shell (`http://localhost:8000`) : là-bas, Réglages › **Sauvegarde**, puis dans la
nouvelle, **Restaurer** ce fichier (ou Connexions › Copier / Coller la configuration pour les seuls réglages).
Mise à jour de l'appli : remplace les fichiers de `mobile/` puis `sudo docker compose up -d --build betanova-pont`.

## Brancher une autre copie de Betanova Mobile

1. Sur l'iPhone, Tailscale doit être **connecté**.
2. Betanova › Réglages › Connexions › Pont du NAS : adresse `https://betanova-pont.TON-TAILNET.ts.net` et le jeton de
   `config.json`, puis **Tester la connexion**.
3. « Adresse à la maison » : `http://IP_DU_NAS:8790` (sans Tailscale ; pas chiffré, le jeton protège l'accès, garde ce
   port fermé sur la box). L'app choisit seule : réseau local chez toi, Tailscale dehors.

## En cas de souci
- **« jeton refusé »** : le jeton dans Betanova n'est pas identique à celui de `config.json`.
- **« NAS injoignable »** : Tailscale n'est pas connecté sur l'iPhone, ou les conteneurs `betanova-tailscale` / `betanova-pont` sont arrêtés.
- **« identifiant ou mot de passe d'app refusé »** : recrée le mot de passe d'app concerné (Apple ou Google).
- **Voir ce qui se passe** : `sudo docker logs -f betanova-pont` (et `betanova-tailscale`).
- **Tout couper d'un coup** : supprime les mots de passe d'app sur les sites d'Apple et de Google. Le pont perd immédiatement l'accès.

## Mes fichiers (version 1.1)

Le pont donne aussi accès à **un dossier partagé du NAS** (le même que ton partage SMB), depuis Betanova → Accueil → Documents → **Mes fichiers** :

- parcourir les dossiers, ouvrir les PDF, photos, vidéos et textes, les partager ;
- déposer un fichier du téléphone dans le dossier ouvert ;
- enregistrer un scan dans le dossier de ton choix (Scanner → Valider → « Enregistrer sur le NAS »). Si le NAS ne répond pas, le scan reste « NAS en attente » et part tout seul dès que le réseau revient.

Sécurité : impossible de sortir du dossier partagé (`..`, liens symboliques vers l’extérieur, chemins absolus sont refusés), les fichiers cachés et `@eaDir` sont masqués, rien n’est jamais écrasé (« (2) » est ajouté au nom), et il n’y a **aucune suppression** possible depuis Betanova. `python3 test_fichiers.py` vérifie tout ça.

## Musique (version 1.2)

Pour la musique, Safari ne sait pas envoyer le jeton du pont dans son lecteur audio. Betanova demande donc au pont un **lien de lecture signé** (`/api/sign`) : il ne vaut que pour un seul fichier, pendant 6 heures, et ne peut pas être modifié pour lire autre chose. La lecture se fait par morceaux (`Range`), donc on peut avancer dans un titre sans tout télécharger. Rien à configurer de plus : la musique est lue dans le dossier partagé (`files_root`), dans le sous-dossier choisi dans Betanova (« Musique » par défaut).

## Podcasts et Immich (version 1.3)

**Podcasts** : le pont lit les flux RSS et fait la recherche (annuaire d’Apple Podcasts), car les sites de podcasts n’autorisent pas Betanova à le faire directement. Par sécurité, il refuse toute adresse de ton réseau local : il ne peut aller que sur Internet.

**Immich** : voir « Remplir `data/pont/config.json` ». La clé reste sur le NAS : Betanova ne la voit jamais. Les photos passent par des liens signés valables quelques heures, comme la musique.

## Notes (version 1.4)

Les notes et la liste de courses de Betanova sont enregistrées dans `Betanova/` à la racine du dossier partagé : `notes.json` (utilisé par Betanova), plus `Liste de courses.md` et `Notes.md` lisibles depuis n’importe quel appareil. Chaque élément garde sa version la plus récente, ce qui évite de perdre une modification faite hors ligne.

## Navigation (version 1.5)

Le pont sert maintenant à la navigation de Betanova :
- **itinéraires** : il transmet les demandes à Valhalla sur le NAS (`"valhalla"` dans config.json) ;
- **carte** : il lit le fichier `france.pmtiles` (`"map_pmtiles"`), tuile par tuile ;
- **bornes de recharge** : il télécharge chaque nuit la Base nationale des bornes (IRVE, transport.data.gouv.fr) et toutes les 5 minutes leur état en temps réel (libre, occupé, hors service), pour les opérateurs qui le publient. Le téléphone ne reçoit que les bornes de la zone affichée. Pour désactiver : `"irve": false`.

## Tests

`cd beta-nas/betanova-pont && python3 test_appli.py && python3 test_pont.py && python3 test_fichiers.py && python3 test_media.py && python3 test_nav.py`
(de faux serveurs, rien n'est envoyé dehors).
