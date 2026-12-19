# Bêta IA : partie NAS

Tout le « cerveau » de Bêta tourne sur le NAS (UGREEN DXP4800, UGOS Pro, Docker).
La tablette s'occupe seulement du « Hey Bêta ». Elle envoie ici l'audio de la commande et la pièce
où elle se trouve. Savoir **qui parle** ne sert que pour les demandes personnelles (mails,
automatisations). Dans ce cas, et seulement dans ce cas, Bêta cherche dans cet ordre :

1. **Les caméras de la maison** : si une seule personne connue a été vue récemment à l'étage de la
   tablette, sans inconnu, c'est elle. Pas de caméra à allumer, pas de question.
2. **La caméra de la tablette** : « Regarde la tablette une seconde ».
3. **« C'est pour qui ? »** : tu réponds par ton prénom.

Créer une automatisation exige toujours l'étape 2 (le visage).

```
Tablette ── audio + "salon" ──→ Bêta (port 8800)
                                   │ 1. Whisper : parole → texte
                                   │ 2. Mails ? → lecture IMAP
                                   │ 3. Home Assistant (intentions locales, < 1 s)
                                   │ 4. Pas compris → petit LLM local (Ollama) qui trie
                                   │ 5. Automatisation → IA web, puis « Tu confirmes ? »
                                   │ 6. Piper : texte → voix
Tablette ←── texte + audio WAV ────┘
```

| Conteneur | Rôle |
|---|---|
| `homeassistant` | Domotique, automatisations, musique |
| `beta-whisper` | Reconnaissance vocale (français) |
| `beta-piper` | Voix de Bêta |
| `beta-ollama` | Petit LLM local (`qwen2.5:3b` par défaut) |
| `beta` | Le routeur, c'est-à-dire l'API appelée par la tablette |
| `beta-presence` | Reconnaît les visages quand une Reolink détecte quelqu'un, et tient à jour qui est où |

---

## Quelle IA fait quoi

Chaque type d'action a **son IA attitrée**. Si elle n'est pas disponible, la suivante de sa liste
prend le relais.

| Action | IA (dans l'ordre) | Pourquoi |
|---|---|---|
| Commandes de la maison | Home Assistant, sans IA | Instantané |
| Comprendre la demande | `rapide` : petit modèle du NAS | Rapide, local, ne fait que trier |
| **Discussion et questions** | `cloud`, puis `puissant`, puis `rapide` | Réponses de qualité, avec mémoire de la conversation (10 min) |
| Créer une automatisation | `cloud`, puis `puissant` | Tâche difficile, toujours confirmée avant création |
| Papiers (Paperasse de Bêta Tool) | `TRI_MODELE` (qwen3.5:9b), pour les papiers que les mots-clés ne reconnaissent pas | Bêta Hub › Paperasse |

- `cloud` = Claude : il faut `ANTHROPIC_API_KEY` dans `.env`. Pour la discussion, seule la phrase
  dite (et les échanges des 10 dernières minutes) part sur Internet, sans ton prénom ni rien de la maison.
- `puissant` = Ollama sur un PC avec carte graphique : `PUISSANT_URL` et `PUISSANT_MODELE` dans `.env`.
- Pour changer qui fait quoi, par exemple **une seule IA pour la discussion** : section `ia` de
  `config/config.yaml` (voir l'exemple), puis `sudo docker compose up -d beta`.
- Le tableau de bord (`/tableau`) affiche quelle IA s'occupe de chaque tâche, et qui a répondu à chaque phrase.

## Installation

### 1. Préparer le NAS

1. Dans le **Centre d'applications** d'UGOS Pro, installe **Docker**.
2. Active le **SSH** : *Panneau de configuration → Terminal → SSH*. Ce n'est pas obligatoire, mais c'est
   beaucoup plus simple pour créer les fichiers de configuration.

### 2. Copier le dossier sur le NAS

Copie le dossier `beta-nas` dans le dossier partagé `docker` du NAS, par l'explorateur de fichiers
(SMB) ou l'application Fichiers d'UGOS. Le chemin devient par exemple `/volume1/docker/beta-nas`.

Ou, en SSH :

```bash
cd /volume1/docker
git clone https://github.com/Ukiyo2208/Ukiyo2208.git beta-source
cp -r beta-source/beta-nas ./beta-nas
```

### 3. Créer les fichiers de configuration

En SSH :

```bash
cd /volume1/docker/beta-nas
cp .env.example .env
cp config/config.example.yaml config/config.yaml
openssl rand -hex 32        # copie le résultat : ce sera ton BETA_TOKEN
nano .env                   # colle-le après BETA_TOKEN=  (Ctrl+O pour enregistrer, Ctrl+X pour quitter)
nano config/config.yaml     # ton prénom, ton adresse mail...
```

> `HA_TOKEN` reste vide pour l'instant : tu le créeras à l'étape 5.

### 4. Lancer les conteneurs

**Avec l'interface Docker d'UGOS :** *Docker → Projet → Créer*, choisis le dossier
`/volume1/docker/beta-nas`. Le `docker-compose.yml` est détecté tout seul. Clique ensuite sur *Déployer*.

**Ou en SSH :**

```bash
cd /volume1/docker/beta-nas
sudo docker compose up -d --build
```

Le premier démarrage est long (de 5 à 15 minutes). Le NAS télécharge les images, le modèle Whisper
(environ 500 Mo) et le modèle Ollama (environ 2 Go). Pour suivre l'avancement :

```bash
sudo docker logs -f beta          # attends le message « Modèle qwen2.5:3b prêt »
```

### 5. Configurer Home Assistant

1. Ouvre `http://IP_DU_NAS:8123` et crée ton compte. Choisis la **langue française** et le bon fuseau horaire.
2. Ajoute tes appareils (*Paramètres → Appareils et services*) et range-les dans des **pièces**
   (« Salon », « Chambre »...). C'est ce qui permet de dire « allume le salon ».
3. **Expose tes appareils à Assist** : *Paramètres → Assistants vocaux → Exposer*. Home Assistant
   n'obéit qu'aux appareils exposés.
4. Crée le jeton : clique sur ton **profil** (en bas à gauche) → onglet **Sécurité** →
   *Jetons d'accès longue durée → Créer un jeton*. Colle-le dans `.env` après `HA_TOKEN=`.
5. Redémarre Bêta pour qu'il prenne le jeton :
   ```bash
   sudo docker compose up -d beta
   ```

*Optionnel :* pour que Home Assistant puisse aussi utiliser Whisper et Piper (dans son application mobile, par exemple),
va dans *Appareils et services → Ajouter une intégration → Wyoming Protocol*. Ajoute `127.0.0.1` port
`10300` (Whisper), puis `127.0.0.1` port `10200` (Piper).

### 6. Tester

Remplace `TON_TOKEN` et `IP_DU_NAS` par tes valeurs :

```bash
# Tout est en ligne ?
curl http://IP_DU_NAS:8800/sante

# Une commande en texte (sans la tablette)
curl -X POST http://IP_DU_NAS:8800/v1/texte \
  -H "Authorization: Bearer TON_TOKEN" -H "Content-Type: application/json" \
  -d '{"texte": "allume la lumière du salon", "personne": "bastien", "confiance": 0.9}'
```

La réponse indique par où la demande est passée (`route`) et combien de temps ça a pris (`duree_ms`) :

```json
{"texte_reconnu": "allume la lumière du salon", "reponse": "Lumière allumée", "route": "home_assistant", "duree_ms": 180}
```

Tu peux aussi tester depuis un navigateur : `http://IP_DU_NAS:8800/docs`. Clique sur *Authorize*
et colle ton jeton.

### 7. Activer l'IA web (optionnel)

Elle sert uniquement à **créer des automatisations** (« tous les jours à 6h, ouvre les volets »).

1. Crée une clé API sur https://console.anthropic.com et colle-la dans `.env` après `ANTHROPIC_API_KEY=`.
2. Lance `sudo docker compose up -d beta`.

Ce qui part sur Internet : ta phrase et la liste des appareils (type, pièce, et le nom si
`envoyer_noms_appareils: true`). Les vrais identifiants sont remplacés par des alias, et aucun jeton
ni accès à Home Assistant n'est transmis. L'IA renvoie une proposition. Bêta la vérifie (seulement tes
appareils, pas de script ni de commande système), puis te demande « Tu confirmes ? ». Rien n'est créé tant
que tu n'as pas dit « oui ».

### 8. Présence avec les caméras Reolink (optionnel)

Le service `beta-presence` écoute les détections de personne de tes Reolink dans Home Assistant.
À chaque détection, il prend 3 à 5 captures, reconnaît les visages et met à jour
`sensor.beta_position_<prénom>` dans Home Assistant (la pièce, ou `inconnue` après 15 minutes).
Tu peux aussi utiliser ces capteurs dans tes propres automatisations. Les images ne sont jamais
enregistrées : seules les empreintes des visages enregistrés sont gardées (`data/presence/visages.json`).

1. **Les caméras dans Home Assistant** : ajoute l'intégration **Reolink**
   (*Paramètres → Appareils et services → Ajouter une intégration*). Pour chaque caméra, active le flux
   **Clair** (pleine résolution, souvent désactivé par défaut) : les visages y sont bien plus nets.
2. **Le fichier `config/config.yaml`** :
   - section `maison.zones` : l'étage de chaque pièce. La pièce de la tablette doit y être, même sans caméra ;
   - section `cameras` : le nom **exact** de chaque entité (*Paramètres → Entités*, cherche « Personne »).
     L'exemple contient tes 8 caméras avec des noms probables, à vérifier ;
   - pour chaque personne, `companion: person.xxx` (app Home Assistant Companion). Bêta ignore ainsi
     quelqu'un qui est sorti de la maison.
3. **Les visages** :
   - le plus simple : dans l'app de la tablette, écran **Visages**, appuie sur **Envoyer les visages au NAS** ;
   - le plus fiable : ajoute aussi des captures prises par les Reolink elles-mêmes (vues d'en haut,
     de plus loin). Ouvre `http://IP_DU_NAS:8801/docs`, clique sur *Authorize* et colle ton jeton.
     Dans `POST /visages/{nom}/capturer`, mets ton prénom et `{"camera": "camera.salon_clair"}`, puis
     reste **seul** face à cette caméra, à 1 ou 2 mètres, pendant 15 secondes.
4. Relance : `sudo docker compose up -d --build`. Dans `sudo docker logs -f beta-presence`, tu dois
   voir « À l'écoute de 8 caméras », puis par exemple « salon : bastien » quand tu passes devant.

**Bon à savoir :**
- La reconnaissance marche bien jusqu'à 3 mètres environ. De dos ou de loin, la caméra voit
  quelqu'un sans le reconnaître.
- Un visage non reconnu à un étage compte comme « quelqu'un d'autre est peut-être là ». Bêta
  préfère alors demander plutôt que de deviner.
- Les caméras reconnaissent tout le monde, invités compris : préviens les gens de la maison.
  Seules les personnes enregistrées sont nommées.

---

## Le site : `http://IP_DU_NAS:8800`

Quatre sections en haut de chaque page (`static/nav.js`, en bas de l'écran sur téléphone) : **Bêta Home** (`/home/`),
**Bêta IA** (`/`), **Bêta Hub** (`/hub/` : le quotidien), **Bêta Map** (`/carte/`), **Bêta Média** (`/media/` : Plex, radios, enceintes) et **Bêta Tool** (port 8080),
plus un menu **Plus** (Papiers du NAS, Marques en direct, Tableau de bord, réglages de Bêta Tool). Le mode dev (marques en
direct, `/dev/`) est aussi dans Bêta Home › ⋯ Options.

### Bêta IA : `http://IP_DU_NAS:8800`

Une seule page pour tout, sur PC comme sur téléphone. **À la maison, aucun jeton n'est demandé** (appareils
du réseau local : 192.168.x.x, 10.x.x.x…). Hors de chez toi, ou derrière un proxy, la page demande le
`BETA_TOKEN` (option « Se souvenir de moi »). Pour l'exiger partout : `BETA_LOCAL_LIBRE=non` dans `.env`.
- **Une seule discussion** (`POST /v1/discussion`) : l'IA de la maison répond (commandes, questions, idées),
  avec la mémoire de la conversation et un bouton haut-parleur pour **entendre les réponses** ;
- **Mammouth à la demande** : « je veux parler à Mammouth » fait passer la suite chez Mammouth AI (choix du
  modèle en haut de la discussion), « reviens en local » (ou 🏠) revient sur Bêta. Pour une demande costaude
  (code, rédaction, analyse, long texte), Bêta répond en local puis **propose** Mammouth ; « oui » lui envoie la
  question. **Sans clé Mammouth, tout reste local** et Bêta ne propose rien ;
- **petites cartes** sous la discussion : papiers du NAS (trouvés, à valider, à payer), services, clé Mammouth,
  raccourcis vers les outils de Bêta Tool.

## Bêta Home : `http://IP_DU_NAS:8800/home/` (et Bêta Média : `/media/`)

La maison avec le design de Bêta home (la musique et Plex sont dans **Bêta Média**, `/media/`, même code), servis par Bêta et alimentés par **sa** connexion
Home Assistant (`HA_URL`, `HA_TOKEN`) : le navigateur ne parle jamais à Home Assistant. Pas de mails ni de
calendrier : seulement la domotique, la musique et Plex. Tuiles **Voiture** (entités dont l'identifiant contient `VOITURE_MOTIF`,
`fordpass` par défaut : elles sont retirées des pièces) et **Famille** (positions des `person.*`, carte Leaflet
incluse dans `static/home/leaflet`). La barre du bas est Bêta IA (`/v1/texte`).

**Sans onglets** : à gauche **tous les étages** et, dessous, les pièces de l'étage choisi (température, humidité,
lumières allumées, télé). À droite, les **raccourcis rapides** façon app Maison : Lumières, Clim, **Appareils**
(lave-linge, sèche-linge, aspirateur, prises… tout ce qui n'a pas d'autre famille), Caméras, Alarme, Voiture,
Énergie, puis **Android** et **Automatisations**, qui ouvrent leur panneau (← pour revenir). Les boutons Android
appris se rangent dans leur raccourci (alarme, voiture…). Dessous : les chiffres (solaire, consommation, énergie
du jour, dedans, dehors, lumières, personnes), la maison en 3D, les lumières du dehors et les volets (▲ ■ ▼). La maison est une simple illustration qui
**tourne** : elle passe seule de la cour au jardin toutes les 10 s, ou au doigt (glisser), aux flèches ‹ › et aux
boutons Cour / Jardin. Les deux images se déposent depuis la page (Wi-Fi de la maison, PNG à fond transparent de
préférence) et restent sur le NAS (`data/beta/plan3d/`), jamais dans le code : le dépôt est public.

| API | Rôle |
|---|---|
| `GET /v1/maison/etat` | appareils (pièce, étage, état, attributs), une tuile par appareil Home Assistant (`groupes`), personnes, météo, `compte` ; `?tout=1` : aussi les entités techniques seules |
| `POST /v1/maison/action` | `{"entite", "action", "valeur"}` : basculer, luminosite, ouvrir, fermer, stop, position, temperature, lecture, suivant, precedent, volume, radio… |
| `GET /v1/maison/image/{entite}` | pochette de ce qui joue sur une enceinte |
| `POST /v1/automatisations/proposer` | `{"texte"}` -> résumé + YAML vérifié, écrit par l'IA de la tâche « automatisations » (cloud, puissant, puis `local` = `TRI_MODELE`) |
| `GET /v1/automatisations/suggestions` | habitudes (journal des 14 derniers jours) et idées selon les appareils, YAML vérifié (gardées 10 min) |
| `POST /v1/automatisations`, `GET /v1/automatisations` | crée le YAML relu (mêmes vérifications) ; liste ; `POST …/action` (activer, desactiver, lancer), `DELETE …/{id}` (créées par Bêta seulement) |
| `GET/POST /v1/cameras`, `DELETE /v1/cameras/{id}` | caméras ONVIF / RTSP ajoutées directement (jamais les mots de passe) |
| `GET /v1/cameras/{id}/image`, `GET /v1/cameras/{id}/direct` | image JPEG, vidéo en direct MJPEG (ffmpeg) |
| `POST /v1/maison/voiture` | `{"action": "verrouiller" \| "demarrer" \| "actualiser"}` (jamais déverrouiller ; tablette approuvée et code, sauf actualiser) |
| `GET/POST /v1/appareil`, `GET /v1/appareils`, `DELETE /v1/appareils/{id}` | cet appareil (approuvé ?, liens des applis) ; approuver `{"nom", "code"}` (Wi-Fi) → jeton (en-tête `X-Appareil`) ; liste, retirer |
| `GET /v1/musique/radios` | radios en direct |
| `GET /v1/plex`, `GET /v1/plex/image` | en cours, à reprendre, ajouts récents (`PLEX_URL`, `PLEX_TOKEN`) |
| `GET /v1/ponts`, `PUT /v1/ponts/choix` | état d'Alexa et HomeKit, appareils partagés (`{"entite", "pour", "visible"}`) |

Serrures, portes de garage et portails : affichés, jamais commandés (ni depuis la page, ni par Alexa ou HomeKit).
L'alarme, les vannes et les sirènes non plus.

**Tous les appareils de Home Assistant** ont leur tuile : capteurs (station météo, capteur de porte…), téléphones,
chauffe-eau, déshumidificateur, tondeuse, alarme, vanne… Les entités « réglage » ou « diagnostic » et les entités
cachées dans Home Assistant vont dans la fiche de leur appareil (« ⋯ » → *Réglages avancés et diagnostic*). La case
**Entités techniques** affiche aussi celles qui n'appartiennent à aucun appareil.

**Fond d'écran** : une scène du Japon (`static/fonds/`, vectorielle, générée par `outils/fonds-japon.py`) commune à
toutes les pages (Bêta Home, Bêta IA, Bêta Média, tableau de bord et Bêta Tool), posée par `static/nav.js` avec une teinte
par section. Elle suit l'heure (jour, coucher de soleil, nuit) et la saison (cerisiers, lucioles, érables, neige).
`?fond=nuit` garde toujours la nuit sur un appareil, `?fond=auto` revient au fond qui change.

**Design** : en haut, quatre raccourcis **Caméras**, **Lumières** (« Tout éteindre »), **Clim** (« Couper ») et
**Chauffage**, avec ce qui est allumé ; un toucher filtre la page sur ces appareils, étage par étage. À gauche, la
maison en coupe (toit, 1er, rez-de-chaussée, extérieur : les étages de Home Assistant, triés tout seuls) avec pour
chaque niveau les lumières allumées, la température et les alertes. Les pièces sont en mosaïque (pas de trou sous
une carte plus courte) et les caméras d'une pièce forment une galerie en haut de sa carte.

**Rapidité** : Bêta suit Home Assistant en direct (WebSocket `state_changed`) et pousse les changements à la page
(`GET /v1/maison/flux`, Server-Sent Events) : un appui part tout de suite (attributs déjà en mémoire), l'écran
change dès que Home Assistant confirme, sans relire toute la maison. Pièces et appareils sont gardés 5 minutes (relus
dès qu'ils changent dans Home Assistant). Sans le flux, la page revient à une relecture toutes les 4 secondes.
`POST /v1/maison/groupe` `{"entites", "action": "eteindre" | "allumer"}` : un appel par domaine (lumières,
prises, clim… jamais de serrure, portail, alarme ou vanne).

**Écran Android** (raccourci Android) : pour les applis qui ne parlent pas à Home Assistant (robot, clim, caméra…),
Bêta affiche en direct l'écran d'un appareil Android et lui renvoie tes touchers, glissés, touches et texte (ADB,
comme scrcpy). **Créer un bouton** : choisis l'appli, « Enregistrer mes gestes », touche l'écran comme d'habitude ;
le bouton rejoue tout (avec les pauses) et apparaît aussi à côté des scènes sur la page Maison. Pas de bouton pour
un portail, une porte de garage, une serrure ou une alarme.
- **Verisure, FordPass…** : connecte-toi une fois dans l'appli sur l'Android (le code SMS se tape avec le champ
  texte), puis pilote-la en touchant l'écran dans la page. Un bouton peut **apprendre l'activation** : « Activer
  l'alarme », « Verrouiller la voiture ». À l'enregistrement, Bêta photographie l'endroit de chaque toucher ; en
  rejouant, il attend (8 s au plus) que l'écran ressemble à la photo avant de toucher, sinon il s'arrête sans rien
  toucher. Pas de texte ni de code dans ces boutons, et il faut un code sur l'onglet pour les créer. Désarmer,
  déverrouiller, ouvrir, démarrer : le bouton ouvre seulement l'appli, le geste c'est toi. Portails, garages,
  serrures : ouverture de l'appli seulement. Les 30 derniers lancements sont notés (raccourci Android).
- **Catégories** : chaque bouton a une catégorie (alarme, voiture, énergie, clim, chauffage, lumières, caméras,
  robot…), devinée d'après l'appli ou choisie (clim et chauffage forment une seule catégorie). En haut de la page Maison, les raccourcis **Alarme** (état de la
  centrale Home Assistant, « Activer l'alarme » sur la tablette, avec le code), **Voiture** (FordPass dans Home Assistant ou l'appli)
  et **Énergie** (puissance du moment et coût du jour) rejoignent caméras, lumières, clim et chauffage ; un clic
  filtre la page et montre aussi les boutons Android de la catégorie.
- **Code de la maison** : choisi en approuvant la tablette (voir « Alarme et voiture : la tablette de la maison »),
  modifiable dans Android › Code. Déverrouillé 15 min (prolongé à chaque geste), 5 essais puis 5 min de pause ;
  « 🔒 Verrouiller » le referme tout de suite.
- Certains écrans (saisie de code PIN) peuvent apparaître noirs : l'appli interdit la capture. FordPass a besoin
  des services Google : préfère un vrai téléphone à l'Android virtuel. Verisure peut refuser les émulateurs.
- **Un vieux téléphone ou une tablette** (le plus simple) : Options pour les développeurs › Débogage sans fil ;
  dans Bêta home › Android › Appareil, l'adresse affichée (et, Android 11+, « Associer avec un code »). Accepte
  « Autoriser le débogage » sur l'appareil la première fois. Laisse-le branché, écran autorisé à s'éteindre.
- **Android virtuel sur le NAS** : `docker compose --profile android up -d`, puis `ANDROID_ADB=android:5555`.
  Il faut le module noyau *binder* ; pas de Play Store (installe les APK) et les applis seulement ARM peuvent
  refuser de tourner sur un NAS Intel.

| API | Rôle |
|---|---|
| `GET /v1/android` | appareil (modèle, version, taille d'écran) et boutons |
| `GET /v1/android/direct`, `GET /v1/android/image` | écran en direct (MJPEG) ; une capture JPEG |
| `POST /v1/android/geste` | `{"type": "toucher" \| "glisser" \| "touche" \| "texte", "x", "y", "x2", "y2", "ms", "touche", "texte"}` (positions de 0 à 1) |
| `GET /v1/android/applis`, `POST /v1/android/lancer` | applis installées ; ouvrir `{"paquet"}` |
| `GET/POST /v1/android/raccourcis`, `DELETE …/{id}`, `POST …/{id}/lancer` | boutons enregistrés ; jouer un bouton |
| `GET /v1/android/repere?x=&y=` | vignette de l'écran autour d'un toucher (gardée avec le geste enregistré) |
| `PUT /v1/android/adresse` | `{"adresse", "associer", "code"}` : relier un appareil |
| `POST /v1/android/deverrouiller`, `POST …/verrouiller`, `PUT …/code` | `{"code"}` → jeton (en-tête `X-Android-Jeton`) ; refermer ; `{"code", "ancien"}` |

**Borne de recharge (OCPP)** : avec l'intégration OCPP de Home Assistant (github.com/lbbrhzn/ocpp), la borne
apparaît dans le raccourci **Voiture** (statut, puissance, kWh de la charge) et dans sa vue (Lancer / Arrêter la
charge). **Accord avant chaque charge** : quand la voiture est branchée (statut « Preparing »), Bêta envoie
« 🔌 Voiture branchée — Accepter la charge ? » avec les boutons **Accepter** et **Refuser** :
- sur l'appli Home Assistant du téléphone (destination `ha:mobile_app_…` dans `NOTIFICATIONS`) : touche le
  bouton dans la notification ;
- sur Discord (`discord-bot` dans `NOTIFICATIONS`) : boutons sous le message, réservés à `DISCORD_UTILISATEURS` ;
- sur la page (raccourci Voiture).
La première réponse compte (les autres disent « déjà acceptée par… ») ; sans réponse en 30 minutes, rien ne se
lance. Accepter allume l'interrupteur « Charge control » de la borne (démarrage à distance OCPP). Pour que la borne
attende l'accord, désactive la charge libre (« free vend », « plug & charge », badge non obligatoire) dans ses
réglages : sinon elle démarre seule, Bêta demande quand même, et « Refuser » arrête la charge. Il faut le flux en
direct de Home Assistant (`HA_TOKEN` d'un compte administrateur). `BORNE_DEMANDER=non` pour ne plus demander.

| API | Rôle |
|---|---|
| `POST /v1/borne` | `{"action": "accepter" \| "refuser" \| "demarrer" \| "arreter"}` |
| `POST /v1/bouton` | `{"id": "charge:oui:<demande>", "par"}` : réponse à un bouton de notification (bot Discord) |

**Raccourcis du haut** : caméras, lumières, **clim et chauffage** (réunis : en marche, température dedans, « Tout
couper »), alarme, voiture et borne, énergie.

**Courbes** : dans la fiche d'un appareil (« ⋯ »), chaque capteur chiffré a sa courbe des 24 dernières heures.

**Énergie** (raccourci de Bêta Home) : aujourd'hui, hier, ce mois-ci en kWh et en euros, barres des 30
derniers jours, consommation par appareil et puissance du moment. Les chiffres viennent des statistiques de Home
Assistant (capteurs `energy` en kWh, `power` en W) ; un compteur général (Linky, « compteur », « total »…) est
compté à part pour ne pas compter deux fois la maison et ses prises.

**Solaire** (MyLight Systems, onduleur…) : la production et l'énergie rendue au réseau sont reconnues par leur nom
(« solar », « production », « returned », « injection »…) et montrées à part (carte ☀️), jamais comptées comme
consommation ; la batterie virtuelle et les taux d'autonomie sont ignorés. Avec MyLight, la consommation retenue
est `total_grid_with_battery_consumption` (celle qui ressemble à ta facture). Ses totaux arrivent toutes les
15 minutes : ils ne servent pas au délestage de la borne, qui a besoin d'une puissance en direct.

**Tarif** (Énergie › ⚙ Tarif de l'électricité, ou `PRIX_KWH`, `PRIX_KWH_HP`, `PRIX_KWH_HC`, `HEURES_CREUSES`) :
tarif unique ou heures pleines / heures creuses, avec une ou plusieurs plages (« 22:00-06:00 » ou « 01:30-07:30,
12:30-14:30 »). En heures creuses, Bêta lit les statistiques heure par heure et compte chaque kWh au prix de son
heure ; la part en heures creuses s'affiche sous chaque total, et les recharges de la voiture sont comptées de la
même façon (« 🌙 72 % en heures creuses » dans le rapport de fin de charge).

**Résumé du matin** (bouton ☀ en haut de Bêta home, ou « résumé », « quoi de neuf ? » à la voix) : météo, fête du
jour, poubelles, colis (Bêta Tool), lumières restées allumées, fenêtres ouvertes, machine terminée, alertes de la
nuit, consommation d'hier. L'agenda et les tâches n'y sont que pour une personne reconnue.

**Écran de veille** : ouvre une page de Bêta une fois avec `?veille=1` sur la tablette ou l'écran (options
`&minutes=3`, `&piece=Salon` pour se réveiller au mouvement de la pièce ; `?veille=0` pour l'enlever). L'heure, la
date et la météo sur le fond du moment ; au premier réveil du matin, Bêta lit le résumé.

**Commandes vocales en plus** (avant Home Assistant) : « lance / rentre la tondeuse », « mets le ballon à 60 »,
« éteins le chauffe-eau », « mets le déshumidificateur à 50 % », « combien j'ai consommé ? », « résumé ». Et, avec
Bêta Tool relié (`BETA_TOOL_JETON`) et la personne reconnue : « ajoute du lait à la liste de courses »,
« rappelle-moi d'appeler le garage demain à 9h », « rendez-vous chez le dentiste mardi à 14h »,
« qu'est-ce que j'ai demain ? », « où en sont mes colis ? », « combien j'ai dépensé ce mois-ci ? ».

### La vie de tous les jours

- **Mémoire perso** : « retiens que le passeport est dans le tiroir du bureau », « où est le passeport ? », « oublie le passeport ».
  Gardée sur le NAS (`data/beta/memoire.json`), visible et effaçable dans Bêta IA › Mémoire. « Où est papa ? » donne la zone Home Assistant.
- **Briefing du matin** : le résumé dit aussi la batterie de la voiture et le temps de trajet habituel.
- **Rappels avec boutons** : les rappels de l'agenda et les tâches du jour arrivent sur Discord et l'appli Home Assistant avec
  « ✅ Fait » (coche la tâche) et « ⏰ Dans 1 h ». Poubelles : rappel la veille au soir (réglable dans Ma journée).
- **Papiers** : « combien j'ai payé d'électricité l'an dernier ? », « quand expire l'assurance ? ». Les échéances (30 et 7 jours avant)
  existaient déjà dans Paperasse. Le 2 du mois, le récap des abonnements (total, nouveaux, hausses).
- **Scan par photo** : le Scanner de Bêta Tool ou un raccourci (`POST /api/v1/paperasse/scan`, champ `file`) ; une notification dit où le papier est rangé.
- **Bêta home › Options › Routines** : mode cinéma (« Bêta, mode cinéma »), trajets habituels (alerte « pars plus tôt » avec une clé
  `TOMTOM_CLE` gratuite), carnet de la voiture (km, €/100 km, kWh/100 km, révision), plantes et arrosage (Bêta propose, tu valides),
  nouvel appareil sur le Wi-Fi (alerte seulement), liste de courses quand quelqu'un entre dans une zone « magasin », accès invité.
- **Accès invité** : un lien `/invite/…` qui expire, limité aux lumières choisies et à l'image de la sonnette. Jamais alarme, serrures,
  garage ni portail. Hors de la maison, le lien ne marche qu'avec une adresse publique (VPN ou tunnel).
- **Souvenirs** : avec `IMMICH_CLE`, la veille de la tablette affiche les photos « il y a N ans » d'Immich en fond.
- **Bêta Tool** : tâches « chacun son tour » (la suivante passe à la personne d'après), rapport du NAS le dimanche soir,
  test de restauration d'un fichier au hasard le 1er dimanche du mois, alerte si une sauvegarde échoue.

### La maison qui veille et qui parle

Réglages dans **Bêta home › Options › Routines** (fichier `data/beta/foyer.json`).

- **Coupure de courant** : avec l'intégration **NUT** de Home Assistant (onduleur branché en USB au NAS), alerte quand le NAS
  passe sur batterie, quand la batterie est presque vide, et quand le courant revient. L'arrêt propre du NAS ne se fait pas
  depuis Bêta (un conteneur ne doit pas éteindre l'hôte) : règle-le dans UGOS (Panneau de configuration › Matériel › UPS),
  qui sait éteindre le NAS à X % de batterie et peut servir l'onduleur en réseau (NUT) à Home Assistant.
- **Vigilance Météo-France** : avec l'intégration Météo-France de Home Assistant (capteur `…_weather_alert`), alerte en
  orange et rouge (jaune en option), avec un conseil. Pour vent, orages ou canicule, l'alerte propose « Fermer les volets »
  (les volets choisis ; jamais garage, portail ni portes) : rien ne bouge sans ton clic.
- **Annonces** : « Bêta, dis aux enfants de venir manger » (→ « Venez manger ! » dans leurs chambres), « annonce dans le salon :
  on part dans 5 minutes », « dis à Léo que le repas est prêt ». Par `tts.speak` de Home Assistant (Piper, Google Translate…).
  Range chaque enceinte dans sa pièce ou la chambre de quelqu'un ; aussi un champ « Annoncer » et `POST /v1/annonce`.
- **Mots laissés** : « laisse un mot à Léa : n'oublie pas ta clé » ; Bêta le dit sur les enceintes 2 minutes après le retour
  de Léa (sa personne Home Assistant passe à « home »), ou quand on demande « qu'est-ce qu'on m'a laissé ? ».
- **Temps d'écran** (désactivé par défaut) : console ou télé, heure de fin, jours. Quelques minutes avant, Bêta le dit sur
  l'enceinte ; à l'heure, une notification propose « Couper » : rien n'est coupé sans clic.
- **Connexions refusées** : 5 jetons faux en 10 minutes depuis une adresse d'Internet → 15 minutes de pause (réponse 429) et
  une alerte. Depuis le réseau de la maison, seulement l'alerte (une par heure au plus). Pareil pour la page de connexion de
  Bêta Tool (5 mots de passe ou codes faux → pause de 15 min et message aux administrateurs). Rien de définitif.
- **Mises à jour** : le dimanche, la liste des nouvelles versions des images à version figée de `docker-compose.yml`
  (Immich, Vaultwarden, OnlyOffice, wg-easy ; fichier monté en lecture seule dans Bêta) et des mises à jour signalées par
  Home Assistant (entités `update.*` : Home Assistant, HACS, micrologiciels…), avec le lien des notes de version.
  Les images en `latest` ou `stable` ne sont pas comparées (sans accès à Docker, Bêta ne connaît pas leur version installée).
  La mise à jour reste à la main : `docker compose pull && docker compose up -d`.
- **Bêta Tool** :
  - **Médicaments** (Santé) : nom, dose, heures, jours, stock. Le rappel arrive avec « ✅ Fait » (une prise de moins au stock)
    et « ⏰ Dans 1 h » ; alerte quand le stock passe sous le seuil.
  - **Garantie** : « le lave-linge est en panne », « la télé est-elle encore sous garantie ? » (aussi à Bêta) cherche dans
    l'Inventaire (date de garantie, achat, magasin, n° de série, facture) ; sinon une facture dans Paperasse, avec la garantie
    légale de 2 ans.
  - **Menu de la semaine** (Recettes › Menu, désactivé par défaut) : au jour et à l'heure choisis, des plats du carnet pour les
    soirs de la semaine (favoris plus souvent, pas les plats des deux dernières semaines) ; les ingrédients ne vont sur la
    liste de courses que quand tu touches « Ajouter à la liste ».

### La veille de la maison (toutes les 30 s, avec `HA_TOKEN`)

Les messages partent sur Discord (`discord-bot` dans `NOTIFICATIONS`, conseillé : gratuit et sans limite) et, si
tu veux, sur l'appli Home Assistant (`ha:mobile_app_…`). Les boutons des messages marchent pareil des deux côtés ;
ils ne font que des choses sûres (allumer, éteindre, taire une caméra, accepter la charge). L'alarme et la voiture
n'ont jamais de bouton : le message le rappelle, et sur l'appli Home Assistant, toucher la notification ouvre
l'appli (raccourci iPhone ou appli Android, voir plus bas).

- **Délestage de la borne** : si la maison dépasse 95 % de l'abonnement (`ABONNEMENT_KVA`), Bêta baisse le courant
  de la borne (`number.*maximum_current` d'OCPP, jusqu'à 6 A) au lieu de faire sauter le disjoncteur ; il le
  remonte de 2 A en 2 A quand la maison redescend sous 75 % pendant 2 minutes (seulement ce qu'il a lui-même baissé :
  un courant réglé à la main reste tel quel). Tout se règle dans **Bêta home › Énergie › Abonnement et délestage** :
  puissance de l'abonnement (proposée depuis le Linky quand Home Assistant la connaît : PREF ou ISOUSC), délestage
  marche / arrêt (l'arrêter pendant qu'il bride la borne lui rend aussitôt son courant max), courant minimum,
  notification quand la borne est ralentie, et **alerte** quand la maison approche de l'abonnement (80 à 95 %, même
  sans voiture, avec les appareils qui tirent le plus). La même section montre la jauge en direct, le pic du jour et
  des 30 jours (gardés un an), un conseil d'abonnement (trop juste, ou plus grand que nécessaire) et le journal des
  délestages. Réglages dans `data/beta/electricite.json` ; `ABONNEMENT_KVA` du `.env` ne sert plus que de valeur de
  départ (`0` : délestage arrêté au départ). Il faut la puissance de toute la
  maison en direct : module TIC sur le Linky, ou pince (Shelly Pro EM, Shelly EM…) derrière le disjoncteur
  principal, posée par un électricien ; indique son capteur en W dans `COMPTEUR_GENERAL`. Avec des panneaux
  solaires, la pince mesure ce que tu tires du réseau (négatif quand tu en rends : compté 0).
- **Rapport de fin de charge** : énergie, durée, coût (au prix de chaque heure : détail heures creuses / pleines et
  économie par rapport à tout en heures pleines), batterie avant/après et % chargés, prix du 1 % ; gardé dans
  `data/beta/charges.json`. Panneau Énergie › « Recharges de la voiture » : recharge en cours en direct, % utilisés
  depuis la dernière recharge (et leur coût estimé), % chargés et utilisés dans le mois, économie des heures creuses,
  et chaque recharge (batterie +X %, kWh, 🌙 / ☀️, prix du plein, % utilisés depuis la précédente). Les prix se
  règlent dans « ⚙ Tarif de l'électricité » (lien « modifier les prix ») ; en les enregistrant, les recharges déjà
  notées sont recomptées (part en heures creuses estimée d'après leurs horaires quand elle n'avait pas été mesurée).
- **Rappel du soir** (`RAPPEL_CHARGE_HEURE`) : batterie sous `RAPPEL_CHARGE_SEUIL` % et voiture pas branchée.
- **Caméras** : sonnette (« 🔔 On sonne », la caméra s'affiche en grand sur la page et la tablette), livreur
  (« 📦 Livreur à la porte » si un colis est attendu dans Bêta Tool), personne dehors ou maison vide
  (`PRESENCE_CAMERAS`), avec la photo et les boutons « 💡 Allumer les lumières » et « 🔕 Taire 1 h ». Capteurs
  reconnus : `binary_sensor.*person*`, `*visitor*`/`*doorbell*`, `*package*`, `*motion*`, et les entités `event.*`
  de sonnette (Reolink, UniFi Protect…).
- **Voiture pas verrouillée** la nuit (22 h – 6 h) ou quand tout le monde est parti.
- **Coucher** (`COUCHER_HEURE`, ou « tout est fermé ? » / `/coucher`) : portes et fenêtres ouvertes, alarme, voiture,
  lumières encore allumées, charge, **chauffage allumé avec une fenêtre ouverte**, **appareils qui tirent encore
  plus de 300 W** (sauf frigo, congélateur, box, borne, ballon…) et **voiture sous 30 % pas branchée** ; bouton « Tout éteindre ».
- **Appareils oubliés** : four, plaque, cuisinière, fer à repasser, lisseur, friteuse, radiateur d'appoint… (d'après
  le nom de leur capteur de puissance) qui tirent plus de 150 W depuis 20 min (réglable) quand personne n'est à la
  maison ou après 23 h : un message, avec un bouton **« ⏻ Couper »** si l'appareil est branché sur une prise
  connectée du même appareil Home Assistant (le bouton ne peut éteindre que cette prise-là).
- **Rapport du mois**, le 1er à 9 h : consommation et coût du mois écoulé (comparés au mois d'avant), part en heures
  creuses, production solaire, recharges (kWh, €, % de batterie, économie des heures creuses) et pic de puissance.

### Automatisations, scripts et scènes de Home Assistant (Bêta home › Automatisations)

Comme les pages de Home Assistant, dans Bêta Home :

- **Toutes les automatisations** : chercher, activer / désactiver, lancer, et **YAML** pour voir et modifier (bouton
  « Enregistrer dans Home Assistant », qui recharge tout seul) ou **Supprimer** (confirmation demandée).
- **« ＋ Écrire en YAML »** : une nouvelle automatisation écrite à la main (un modèle est proposé). Ou décris-la en
  français, l'IA l'écrit, tu relis.
- **Scripts** : lancer, voir et modifier le YAML, **« ＋ Nouveau script en YAML »**. **Scènes** : activer.
- **Garde-fous** : avant d'enregistrer ou de lancer, Bêta vérifie les actions, et aussi celles des scripts appelés et
  des scènes activées. Refusé : serrures, alarme, porte de garage, portail (et tout ce qui porte ces noms), une action
  sur une pièce, un étage ou une étiquette entière pour les volets et les prises (choisis les entités une par une), les
  templates (`{{ … }}`) dans les actions. Lire leur état dans un déclencheur ou une condition reste possible.
- **Limites** : ce qui est écrit dans les fichiers de Home Assistant (`configuration.yaml`, `automations.yaml` hors
  éditeur, `scripts.yaml` à la main…) n'existe pas dans l'éditeur de HA : Bêta le montre, l'active ou le désactive,
  mais ne le modifie pas et ne le lance pas (il ne peut pas vérifier ce qu'il fait). Une clé d'API peut lire le YAML,
  pas le modifier ni le supprimer. Les pièces et les étages sont ceux de Home Assistant (onglet Maison).

API : `GET /v1/automatisations`, `GET`/`PUT`/`DELETE /v1/ha/yaml/{automation|script}/{id}`, `POST /v1/ha/yaml/{automation|script}`,
`GET /v1/ha/modeles`, `GET /v1/ha/scripts`, `POST /v1/ha/lancer {"entite": "script.x"}`.

### Routines (Bêta home › ⋯ Options › Routines)

- **Volets selon le soleil** : pour chaque volet, choisis le côté de la maison (Sud, Ouest…). Une fois l'option
  activée (ce clic est ton accord, Bêta ne demande plus ensuite), l'été et au-dessus de la température choisie
  (24 °C par défaut, météo de Home Assistant), Bêta ferme les volets de la façade au soleil (position du soleil
  calculée sur le NAS d'après la position de la maison) et les rouvre à leur position d'avant quand le soleil est
  passé, avec un message. Il ne rouvre que ceux qu'il a fermés et pas un volet bougé à la main entre-temps. Porte
  de garage, portail et portes ne sont jamais commandés (ni proposés).
- **Appareils oubliés** : marche / arrêt et durée.
- **J'arrive** (Bêta Map) : choisis ce qui s'allume quand tu rentres (lumières, chauffage, scène, script… jamais
  l'alarme, les serrures, le garage ni le portail ; lumières seulement la nuit si tu veux). Pendant un guidage vers la
  maison, à 5 min de l'arrivée, un bouton **« J'arrive »** s'affiche ; ou Bêta le fait tout seul si tu l'as activé.
- **Rapport du mois** : marche / arrêt, et « Voir le mois dernier ».
- **Dis Siri, Bêta** : la marche à suivre pour créer le raccourci iPhone (Dicter le texte → `POST /v1/siri` avec
  `{"texte": …}` et l'en-tête `Authorization: Bearer <BETA_TOKEN>` → Énoncer le texte). Siri répond avec la réponse de
  Bêta. Alarme et voiture restent réservées à la tablette de la maison.

Réglages et état dans `data/beta/routines.json`. API : `GET`/`PUT /v1/routines`, `GET /v1/routines/rapport?envoyer=1`,
`POST /v1/carte/arrivee`, `GET /v1/siri?q=…` ou `POST /v1/siri` (réponse en texte brut).
- **Préchauffage** : 15 min avant de partir au prochain rendez-vous de l'agenda (Bêta Tool ; heure du rendez-vous
  moins `VOITURE_TRAJET`), s'il fait moins de 5 °C (hors été) ou plus de 27 °C (hors hiver), un message propose
  de préchauffer (sur la tablette, ou dans FordPass).

### Alarme et voiture : la tablette de la maison

L'alarme, la voiture (verrouiller, démarrer) et l'écran Android ne se commandent que depuis **une tablette
approuvée**, connectée au **Wi-Fi de la maison**, avec le **code** saisi depuis moins de 15 minutes. Discord, la
voix, les notifications et le téléphone n'y ont pas accès, même avec le jeton de Bêta.

1. Sur la tablette qui reste à la maison : Bêta Home › raccourci Android › **Approuver cette tablette** (un nom et
   le code ; la première fois, c'est là qu'on choisit le code). Le jeton reste dans le navigateur de la tablette.
2. Ensuite, chaque commande d'alarme ou de voiture demande le code (valable 15 min).
3. Android › Tablettes approuvées : la liste, et « Retirer ». Approuver un appareil n'est possible que depuis le
   Wi-Fi de la maison, avec le code (5 essais puis 5 min de pause).

**Sur le téléphone**, les boutons d'alarme et de voiture deviennent « 📱 Ouvrir l'appli » :
- **iPhone** : la page lance un raccourci de l'app Raccourcis (`RACCOURCI_IOS_ALARME`, par défaut « Alarme » ;
  `RACCOURCI_IOS_VOITURE`, par défaut « Voiture »). Crée-les dans l'app Raccourcis : action « Ouvrir l'app »
  (Verisure, FordPass), ou les actions de l'appli si elle en propose. Une page web ne peut pas lancer une app
  sans que tu touches un bouton ; iOS demande parfois de confirmer.
- **Android** : la page ouvre l'appli (`APPLI_ANDROID_ALARME`, `APPLI_ANDROID_VOITURE` ; sinon l'appli du bouton
  Android appris).
- **Notifications** : Bêta ne peut pas lancer un raccourci à distance sur l'iPhone (iOS l'interdit). Avec l'appli
  Home Assistant (gratuite, sans Nabu Casa pour les notifications), toucher le message « Voiture pas verrouillée »
  ou « Avant de dormir » ouvre directement le raccourci ou l'appli. Sur Discord, le message le rappelle en texte
  (Discord n'accepte que des liens web).

### Quand charger la voiture (soleil, heures creuses)

Dans la vue Voiture de Bêta home (« Quand charger »), avec `/charge` sur Discord, ou à la voix (« charge solaire »,
« charge en heures creuses », « charge maligne », « charge normale ») :

- **Tout de suite** : comme avant, la borne charge dès que tu acceptes.
- **Malin** : avec le surplus des panneaux quand la voiture est là en journée (le week-end…), sinon en heures
  creuses (raccourci Énergie › Tarif), jusqu'à `CHARGE_CIBLE` % (80). Conseillé.
- **Soleil seulement** / **Heures creuses seulement**.

Au soleil, le courant suit le surplus mesuré par le compteur général (`COMPTEUR_GENERAL`, la pince derrière le
disjoncteur), de 6 à `BORNE_COURANT_MAX` A ; `SOLAIRE_TOLERANCE` watts (300) peuvent venir du réseau pour ne pas
couper à chaque nuage — avec une batterie virtuelle, ils en sortent. Démarrage après 2 minutes de surplus, pause
après 5 minutes sans ; un message à chaque changement (☀️, 🌙, ⛅, 🔋). Accepter la charge ne la lance plus tout de
suite : c'est le mode qui choisit le moment ; « Lancer la charge » (page, voix) repasse en « Tout de suite ». Le
rapport de fin de charge part quand la voiture est débranchée (les pauses ne le coupent pas).

### Saisons et vacances

Barre sous les raccourcis de Bêta Home (et `/saison`, `/vacances`, ou à la voix « mode été », « mode vacances », « on
est rentrés ») : **Été** refuse le chauffage, **Hiver** refuse la clim (page, voix, Discord), **Auto** choisit
selon le mois (`SAISON`), **Libre** n'interdit rien. **Vacances** : en hiver les chauffages passent en hors-gel
(12 °C), sinon clim et chauffage coupés ; lumières éteintes ; le soir (19 h–23 h 30), quelques lumières du séjour
s'allument et s'éteignent au hasard ; un résumé part à 20 h. « On est rentrés » remet les réglages d'avant.

### Tablette murale

Ouvre `http://IP_DU_NAS:8800/home/?mural` sur la tablette : grandes tuiles, sans les menus, l'écran reste allumé,
et la caméra de la sonnette s'affiche en grand quand on sonne (se ferme toute seule après 90 s).

**Commandes vocales de la maison** : « lance la charge », « arrête la charge », « combien m'ont coûté les
recharges ? », « mode vacances », « on est rentrés », « mode été /
hiver / auto / libre », « tour de la maison » ou « tout est fermé ? ».

| API | Rôle |
|---|---|
| `GET /v1/energie` | bilan énergie (gardé 5 min, `?fraiche=1` pour recalculer) |
| `GET /v1/maison/historique/{entite}?heures=24` | valeurs d'un capteur (240 points au plus) |
| `GET /v1/resume?voix=1` | résumé du matin, avec la voix de Piper |
| `GET /v1/alertes`, `POST /v1/alertes/test` | dernières alertes, destinations ; notification d'essai |
| `GET /v1/sauvegarde` | état de la sauvegarde de la nuit |
| `GET/PUT /v1/modes` | saison (`auto`, `ete`, `hiver`, `libre`) et vacances (`{"vacances": true}`) |
| `GET /v1/borne/charges` | dernières recharges (coût HC / HP, % chargés, % utilisés entre deux), en cours, total du mois |
| `POST /v1/coucher?envoyer=1` | le tour de la maison (et l'envoyer en notification) |
| `POST /v1/bouton` | `{"id": "…"}` : bouton d'une notification (Discord, Home Assistant, page) |

## Marques en direct, sans Home Assistant : `http://IP_DU_NAS:8800/dev/`

Pour te séparer de Home Assistant petit à petit, Bêta parle directement aux appareils. La page **Dev**
(menu « Plus » de la barre de Bêta) a quatre onglets :

- **Mes appareils** : tous les appareils de toutes les marques réglées, lus en même temps et rangés par marque,
  avec leurs vraies commandes (interrupteur, curseurs, couleur, boutons « Démarrer », « Retour base »…).
  Filtres par type et recherche. C'est le test grandeur nature : tout ce qui marche ici marche sans Home Assistant.
- **Connexions** : pour chaque marque, les étapes, les champs à remplir (IP, clé, mot de passe) et les boutons
  « Associer » (Hue, Philips TV) et « Tester ». Les mots de passe et les clés sont gardés sur le NAS
  (`data/beta/connexions.json`, lisible seulement par Bêta) et ne reviennent jamais dans la page. Ces réglages
  ne se changent que depuis le Wi-Fi de la maison.
- **Explorateur** : tout ce que chaque marque renvoie (JSON brut à cocher) et les contrôles que Bêta en tire,
  à essayer tout de suite (interrupteurs, curseurs, couleurs, choix).
- **Le reste de Home Assistant** : ce qui n'a pas encore de pilote direct, et pourquoi.

| Marque | Comment | Ce qui se commande |
|---|---|---|
| Philips Hue | pont, local (bouton du pont puis « Associer ») | lumières : marche, luminosité, blanc, couleur |
| Elgato Light | local, sans clé (toutes les IP, une par ligne) | marche, luminosité, blanc, couleur (Light Strip) |
| Govee | « LAN Control » de l'appli, local (UDP) | marche, luminosité, couleur |
| Reolink | NVR / Home Hub / caméra, local (utilisateur dédié) | projecteur, vision nocturne, image ; jamais la sirène |
| Enphase Envoy | local, jeton Enphase (1 an) | lecture : production, consommation, réseau, micro-onduleurs |
| MyLight Systems | cloud MyLight (mêmes identifiants que l'appli), comme dans Home Assistant | lecture : totaux solaires, compteur réseau, batterie virtuelle ; relais (ballon) |
| Onkyo | local (port 60128) | marche, volume (plafonné), muet, source |
| Philips TV | local, code à 4 chiffres affiché sur la TV | marche/veille, volume, muet, touches |
| Matter (Wi-Fi, Thread) | serveur Matter de Bêta (`beta-matter`) ou celui de Home Assistant (port 5580) ; « Associer » avec un code de partage | marche, niveau, volets ; serrures et capteurs en lecture |
| Somfy TaHoma | API locale (mode développeur + jeton) | volets, stores, lumières, prises |
| Roborock | code reçu par e-mail, puis local si possible | nettoyer, pause, retour à la base, aspiration |
| Segway Navimow | « Se connecter » (compte Navimow), cloud Segway | tondre, pause, reprendre, retour à la base |
| SmartThings | appli OAuth gratuite (« Se connecter »), cloud Samsung | marche, niveau, clim (mode, consigne, ventilation) ; capteurs en lecture |
| Borne de recharge | serveur OCPP de Bêta (port 9100) | état, puissance, énergie, démarrer/arrêter, courant maximum |
| Wake on LAN | local | allumer un PC |
| Météo Met.no | web, sans compte | lecture |

**Jamais commandés**, quelle que soit la marque : serrures, portes de garage, portails, alarmes et sirènes.
Leurs contrôles sont en lecture seule (🔒) et Bêta refuse toute commande qui les vise. Une commande n'est
acceptée que si la marque annonce ce contrôle, avec ses bornes (un volume au-delà du maximum est refusé).

Pour Govee, le port UDP 4002 est ouvert vers Bêta dans `docker-compose.yml` (réponses des lampes).
Wake on LAN : mets l'adresse de diffusion de ton réseau (ex : `192.168.1.255`).

**SmartThings sans jeton de 24 h** : crée une fois une appli OAuth (gratuit, avec un compte Samsung) :
`npm install -g @smartthings/cli`, puis `smartthings apps:create` › OAuth-In App, scopes `r:devices:*`,
`x:devices:*`, `r:locations:*`, adresse de retour `http://IP_DU_NAS:8800/v1/direct/smartthings/retour`.
Colle le Client ID et le secret dans la page Dev, puis « Se connecter ». Bêta renouvelle ensuite l'accès seul.

### Borne : serveur OCPP de Bêta (prêt, en attente)

Bêta écoute en OCPP 1.6J sur le port 9100 (`OCPP_PORT`, 0 pour l'arrêter). Tant que la borne est réglée sur
Home Assistant, rien ne change. Pour basculer : dans la configuration de la borne, remplace l'adresse du
serveur OCPP par `ws://IP_DU_NAS:9100/borne`. Elle apparaît alors dans la page Dev (état, puissance, énergie
de la charge, démarrer/arrêter, courant maximum). Seules les bornes du réseau de la maison sont acceptées.
Pour revenir en arrière, remets l'adresse de Home Assistant dans la borne.
**Schneider Charge** : le réglage se fait avec l'appli « eSetup for Electricians » (Bluetooth, à côté de la borne),
là où l'adresse de Home Assistant (`ws://IP_DE_HA:9000/…`) avait été entrée. À la connexion, Bêta demande à la
borne d'envoyer énergie, puissance et courant toutes les 30 s (comme le fait l'intégration OCPP de Home Assistant).
Étape suivante : brancher la recharge pilotée (délestage, modes soleil / heures creuses, rapports) sur ce
serveur à la place de Home Assistant.

Pas encore en direct : Music Assistant (existe en serveur autonome), Home Connect, PlayStation.

### Serveur Matter de Bêta (`beta-matter`, profil `matter`)

L'installateur propose une fois le **serveur Matter** (le « Matter Server » officiel de Home Assistant, en conteneur) :
`COMPOSE_PROFILES=…,matter`, `MATTER_URL` et `MATTER_IP_DOCKER` sont écrits dans `.env`, et la marque Matter de la
page `/dev` est déjà réglée (adresse vide = ce serveur). Il tourne en réseau « hôte » (découverte, IPv6) mais
n'écoute que le NAS et la passerelle Docker : pas de mot de passe, donc jamais ouvert au reste du réseau.

Ajouter un appareil : dans l'appli où il est déjà (Home Assistant, Maison d'Apple, Google Home, Alexa), ouvre-le ›
**Partager** / « Autoriser l'association » : un code à 11 chiffres s'affiche. Dans Bêta › Plus › Marques en direct ›
Matter, colle-le dans « Code » et touche **Associer** (jusqu'à 2 min). L'appareil reste aussi dans l'autre appli
(multi-admin). Un appareil sorti de sa boîte s'ajoute d'abord avec le téléphone (le NAS n'a pas de Bluetooth), puis se
partage. Thread : un routeur de bordure (HomePod, Apple TV, Nest Hub…) doit rester allumé et l'IPv6 actif sur le réseau.
`data/matter` contient la « fabric » (les clés des appareils) : elle part dans la sauvegarde de la nuit, ne la supprime pas.
Pour l'installer plus tard : `COMPOSE_PROFILES=…,matter`, `MATTER_URL=ws://host.docker.internal:5580/ws` et
`MATTER_IP_DOCKER=` (adresse de `docker0`, `ip -4 addr show docker0`) dans `.env`, puis `docker compose up -d`.

## Bêta Map : `http://IP_DU_NAS:8800/carte/`

Carte plein écran (Leaflet, inclus) sur les **fonds de l'IGN** (Géoplateforme, sans clé) : Plan IGN, photos aériennes,
calque cadastre. Dessus : la maison, les téléphones (personnes de Home Assistant) et la voiture, mis à jour toutes les
30 s, et « 📍 Ma position » (le navigateur demande l'accord). Le panneau (en bas sur téléphone) a quatre onglets :

- **Lieux** : adresses et lieux (Base Adresse Nationale et points d'intérêt de l'IGN) ; avec `GOOGLE_PLACES_KEY`,
  aussi les entreprises et commerces (note, ouvert ou fermé, téléphone, site) ;
- **Trajet** : départ (ma position, maison, un téléphone, la voiture), arrivée (un résultat, ou appui long sur la carte),
  voiture ou à pied, rapide ou court ; itinéraire de l'IGN (graphe BD TOPO), durée, distance et consignes.
  **Envoyer au téléphone** : une notification Bêta qui ouvre Google Maps (boutons Plans et Waze dans l'appli Home
  Assistant) ; ou les liens Plans, Google Maps, Waze directement ;
- **Bornes** : fichier national des bornes (IRVE, data.gouv) autour du centre de la carte, puissance et prises ; avec
  `GOOGLE_PLACES_KEY`, le nombre de **points libres en direct** ; avec `OPENCHARGEMAP_KEY`, les bornes d'Open Charge Map ;
- **Essence** : prix officiels des stations (prix-carburants.gouv.fr, toutes les 10 min), du moins cher au plus cher,
  ruptures et automates 24 h/24.

Tout passe par Bêta (`/v1/carte/…`) : les clés restent sur le NAS et la future appli iOS utilisera les mêmes routes.
Une source qui ne répond pas est signalée sous la liste, les autres continuent.

| API | Rôle |
|---|---|
| `GET /certificat` | certificat public de l'autorité « Bêta maison » (à installer sur le téléphone pour le https) |
| `GET /carte/tuiles/{z}/{x}/{y}.png` | fond OpenStreetMap hébergé sur le NAS (sans jeton : données publiques) |
| `GET /v1/carte/nas` | état des services de carte du NAS (ok, en construction…) |
| `GET /v1/carte/config` | fonds de carte IGN, style vectoriel du Plan IGN (pour MapLibre dans l'appli iOS), sources actives |
| `GET /v1/carte/positions` | maison, personnes (téléphones), voiture |
| `GET /v1/carte/recherche?q=…&pres=lat,lon` | adresses, lieux, entreprises |
| `GET /v1/carte/itineraire?de=lat,lon&a=lat,lon&via=lat,lon;…&profil=voiture\|pied&plus_court=0` | trajet (GeoJSON), km, minutes, consignes, liens GPS |
| `GET /v1/carte/trajet?de=…&a=…&batterie=60&autonomie=400&reserve=10&cible=80` | trajet en voiture électrique avec les arrêts recharge (bornes ≥ 50 kW) |
| `GET /v1/carte/bornes?pres=lat,lon&rayon=5` | bornes, puissance, prises, points libres (Google) |
| `GET /v1/carte/carburants?pres=lat,lon&rayon=5&carburant=gazole` | stations et prix (gazole, e10, sp95, sp98, e85, gplc) |
| `POST /v1/carte/envoyer` | `{"nom", "lat", "lon", "km", "minutes"}` : la destination en notification sur le téléphone |

Pour l'appli iOS : MapKit (Apple) fait la recherche d'entreprises et la navigation guidée gratuitement dans l'appli
(`MKLocalSearch`, `MKDirections`), sans clé côté serveur ; ou MapLibre avec le style vectoriel IGN ci-dessus.

### Navigation guidée

Après **Calculer le trajet**, le bouton **▶ Guidage** passe en plein écran : la carte suit le téléphone (flèche dans
le sens de la marche), un bandeau donne la prochaine manœuvre et sa distance (« 260 m · Tournez à gauche sur Rue
Neuve », puis la suivante si elle est proche), en bas l'heure d'arrivée, le temps et les km restants et la vitesse.
La voix française du téléphone annonce chaque manœuvre (« Dans 300 mètres, tournez à gauche… », puis au moment de
tourner ; paliers plus longs sur voie rapide, plus courts à pied) et l'arrivée ; 🔊 coupe la voix. Si tu sors du
trajet, Bêta recalcule tout seul depuis ta position (« Nouvel itinéraire »). L'écran reste allumé pendant le guidage.
Glisser la carte arrête de la suivre ; ◎ la recentre.

**Voiture électrique** : coche « ⚡ prévoir les recharges » (onglet Trajet), avec la batterie au départ (vide = celle
de la voiture lue dans Home Assistant) et l'autonomie à 100 % (gardée sur le téléphone). Si la batterie ne suffit pas
(10 % de marge), Bêta cherche des bornes rapides (50 kW et plus) le long du trajet, à portée, en préférant celles qui
ont des points libres en direct (avec `GOOGLE_PLACES_KEY`) et les plus puissantes, puis ajoute les arrêts au trajet :
pour chacun, batterie à l'arrivée, recharge jusqu'à 80 % et durée estimée. Pendant le guidage, un recalcul garde les
recharges pas encore faites.

Le GPS n'est donné par les navigateurs qu'aux pages en **https**. Bêta sert donc aussi
`https://IP_DU_NAS:8443/carte/` avec un certificat créé sur le NAS (autorité « Bêta maison », dans `data/beta/https`,
la clé ne quitte jamais le NAS ; l'autorité ne peut signer que pour les adresses privées et les noms `.local`, jamais
pour un vrai site) :

1. une seule fois, sur le téléphone, ouvre `http://IP_DU_NAS:8800/certificat` (dans **Safari** sur iPhone), puis
   Réglages › Général › VPN et gestion de l'appareil › installer le profil, et Réglages › Général › Informations ›
   Réglages des certificats › activer « Bêta maison » (Android : Paramètres › Sécurité › Installer un certificat ›
   Certificat CA) ;
2. ouvre `https://IP_DU_NAS:8443/carte/` et ajoute-la à l'écran d'accueil (le jeton est redemandé une fois).

La page explique ces étapes si on lance le guidage en http. Réglages dans `.env` : `HTTPS_PORT` (8443, `0` = arrêté)
et `HTTPS_NOMS` (adresses du NAS dans le certificat, écrites par l'installateur ; si l'adresse change, le certificat
est refait au démarrage, sans réinstaller l'autorité). Hors de la maison : par le VPN (WireGuard), même adresse.
Pour essayer sans bouger : `…/carte/?simuler=30` fait avancer le guidage seul à 30 m/s.

### Bêta Map hébergée sur le NAS (profil `carte`)

L'installateur le propose (« Héberger Bêta Map sur le NAS ») : fond de carte, recherche et itinéraires de **toute la
France** calculés par le NAS à partir d'OpenStreetMap, sans passer par l'IGN. Quatre conteneurs, joints seulement
par Bêta (aucun port ouvert) :

| Conteneur | Projet libre | Rôle | Première fois |
|---|---|---|---|
| `beta-carte-tuiles-construction` | planetiler | construit `data/carte/tuiles/france.mbtiles` puis s'arrête | 1 à 3 h, ~10 Go le temps de la construction |
| `beta-carte-tuiles` | tileserver-gl | dessine le fond « OpenStreetMap (NAS) » | attend les tuiles |
| `beta-carte-itineraires` | Valhalla | trajets voiture et à pied, consignes en français | télécharge la France (~4,5 Go) puis 1 à 4 h de graphe |
| `beta-carte-recherche` | Photon | adresses et lieux | télécharge l'index tout prêt de la France (quelques Go) |

Prévoir **~35 Go libres** pendant la construction (~25 Go ensuite) et au moins 6 Go de mémoire. Les conteneurs
téléchargent eux-mêmes les **données** (Geofabrik, index Photon), jamais de programme en plus des images Docker.
En attendant (ou si un service s'arrête), Bêta reste sur l'IGN : la page le dit sous **Trajet** (« Sur le NAS : … »),
et `GET /v1/carte/nas` donne l'état de chaque service. Le fond « 🏠 OpenStreetMap (NAS) » devient le fond par défaut
(les fonds IGN restent au choix). Bornes et prix des carburants restent en ligne : ce sont des données en direct.

Réglages dans `.env` (écrits par l'installateur) : `CARTE_VALHALLA_URL`, `CARTE_PHOTON_URL`, `CARTE_TUILES_URL`
(vides = IGN), `CARTE_RAM_TUILES` (mémoire Java de planetiler, ex. `3g`), `CARTE_THREADS` (processeurs de Valhalla :
baisser si le NAS rame). Suivre la construction : `docker logs -f beta-carte-tuiles-construction` et
`docker logs -f beta-carte-itineraires`. Mettre la carte à jour : supprimer `data/carte/tuiles/france.mbtiles`
(tuiles) ou le dossier `data/carte/itineraires/valhalla_tiles*` et le `.osm.pbf` (trajets), puis
`docker compose up -d` ; Photon se met à jour seul chaque mois. Le dossier `data/carte` ne va pas dans la sauvegarde
de la nuit : tout se reconstruit.

## Mammouth AI (dans la discussion de Bêta IA)

Dans la discussion de Bêta IA, dis « je veux parler à Mammouth » : la suite part chez Mammouth (GPT, Claude, Gemini,
Mistral, Grok, DeepSeek…) avec une seule clé : crée-la sur mammouth.ai › Paramètres › API, puis mets-la dans `.env`
(`MAMMOUTH_API_KEY=`) ou colle-la dans la petite carte « Mammouth AI » (Wi-Fi de la maison). La liste des modèles
vient de Mammouth. « Reviens en local » revient sur l'IA de la maison. Ce que tu écris à Mammouth part chez lui et
chez le fournisseur du modèle choisi ; sans clé, rien ne sort du NAS.

Mammouth peut aussi servir à Bêta : dans `config.yaml`, ajoute `mammouth` à une tâche, par exemple

```yaml
ia:
  taches:
    conversation: [mammouth, cloud, puissant, rapide]
```

(le modèle est `MAMMOUTH_MODELE`, `gpt-4.1-mini` par défaut).

## Papiers : Paperasse (Bêta Tool)

L'ancien trieur de documents est supprimé : tout passe par Paperasse. Papiers rangés dans
`BETA_TOOL_FICHIERS/Documents/Paperasse/<Catégorie>/<Année>/` (les mêmes catégories que dans Paperasse ;
`LISEZ-MOI.txt` à la racine). Un fichier posé dans `Paperasse/<Catégorie>/` est lu, renommé et rangé dans
l'année ; dans `À classer/`, Paperasse choisit la catégorie. **Sur le NAS** parcourt les volumes (montés dans
`/nas` par l'installateur), chaque nuit et à la demande, et propose de ranger les papiers trouvés (Paperasse, ou
le Budget pour les relevés CSV/OFX/QIF). Reconnaissance (`tool/reconnaissance.py`) : émetteurs appris de tes
classements et corrections, mots-clés, puis l'IA locale (`TRI_MODELE`). Options « Classer automatiquement » et
« Ranger tout seul les papiers sûrs ». Ignorés : doublons, dossiers système, Docker, Bêta Tool, sauvegardes
(`PAPERASSE_IGNORER`). Doublons (`tool/rangements.py`) : refusés à l'arrivée (empreinte du fichier et du contenu), « doublon possible » si même émetteur, date et montant, liste et suppression dans l'onglet Documents ; **Analyser mes rangements** apprend des fichiers déplacés à la main sur le NAS et propose de reclasser les papiers semblables. `GET /v1/papiers` : l'état pour l'accueil.

## Bêta Tool dans Home Assistant

Ce que Bêta Tool annonce (colis expédié, en livraison, livré ; rappel de rendez-vous ; tâches du jour ; échéance
d'un papier ; papiers trouvés sur le NAS ; résumé du matin) part aussi sur les téléphones de `NOTIFICATIONS`
(entrées `ha:mobile_app_…`). Et toutes les 5 minutes, des capteurs pour tes tableaux de bord et automatisations :
`sensor.beta_tool_colis`, `sensor.beta_tool_prochain_rendez_vous`, `sensor.beta_tool_agenda_aujourdhui`,
`sensor.beta_tool_taches`, `sensor.beta_tool_echeances`, `sensor.beta_tool_poubelles`,
`sensor.beta_tool_papiers_a_ranger` (compte `BETA_TOOL_COMPTE`, sinon le premier administrateur).

## Bot Discord (conteneur `beta-discord`, profil `discord`)

`discord/` : commandes slash (maison, caméras, Bêta IA, énergie, alertes, agenda, courses, colis, papiers,
téléchargements, envoi de fichiers) par les API de Bêta et de Bêta Tool, et `POST /notifier` (port 8803, réseau
interne, jeton `BETA_TOKEN`) pour les notifications (`discord-bot` dans `NOTIFICATIONS`), avec la photo de la
caméra et des boutons. Accès : `DISCORD_UTILISATEURS`.

Maison : `/borne` (état, accepter, lancer, arrêter), `/voiture` et `/alarme` (l'état seulement : les commandes se
font sur la tablette de la maison), `/vacances`, `/saison`, `/coucher` ; `/aide` liste tout.

**Parler à Bêta Nova sans « / »** : mets l'identifiant d'un salon dans `DISCORD_SALON_IA` et active « Message
Content Intent » (developers › ton appli › Bot › Privileged Gateway Intents). Tout ce que tu écris dans ce salon
(ou en message privé au bot) passe par Bêta comme à la tablette : « éteins le salon », « lance la charge »…

**Mot de passe** (`DISCORD_MOT_DE_PASSE`) : demandé avant de parler à Bêta Nova et avant chaque commande, puis
redemandé après `DISCORD_DEVERROUILLAGE` minutes (10 ; `/verrouiller` referme tout de suite). Il se tape dans une
fenêtre (bouton « 🔑 Entrer le mot de passe » ; rien n'est écrit dans le salon), ou directement dans le salon de
Bêta Nova : le bot efface le message aussitôt (donne-lui « Gérer les messages » dans ce salon ; en message privé,
Discord ne le permet pas, utilise la fenêtre). 5 erreurs : 10 minutes de pause. Les boutons des notifications
(accepter la charge, allumer les lumières…) n'en ont pas besoin.

## Photos : Immich (profil `photos`)

Immich v3.4.2 (serveur, apprentissage automatique, Valkey, Postgres) : `http://IP_DU_NAS:2283`. Photos dans
`IMMICH_PHOTOS`, base dans `data/immich/postgres` (pas dans la sauvegarde de la nuit : Immich sauvegarde sa base
lui-même dans `IMMICH_PHOTOS/backups`).

## Extension du navigateur

Après un téléchargement (PDF, relevé, photo…), elle propose de l'envoyer sur le NAS (rangé dans le bon outil).
Sur une page qui contient des liens de documents (factures, relevés, PDF…), une bulle propose de les envoyer sur le
NAS ; le bouton **📄 Fichiers de la page** du menu de l'extension les liste tous. Nouvelle version 2.9.2 : à
recharger dans le navigateur (Bêta Tool › Réglages › Extension).

## Alertes sur le téléphone

Toutes les minutes, Bêta regarde la maison et envoie aux destinations de `NOTIFICATIONS` (les mêmes que le tri :
appli Home Assistant, Discord, ntfy, webhook) : fuite d'eau, fumée, gaz, monoxyde de carbone (tout de suite) ;
porte, fenêtre ou garage ouvert quand tout le monde est parti depuis 5 minutes ; lave-linge, sèche-linge ou
lave-vaisselle terminé ; piles faibles (`BATTERIE_FAIBLE`, une fois par jour) ; service de Bêta en panne depuis
5 minutes (et son retour) ; sauvegarde ratée ou de plus de 36 heures. Une alerte part une fois et se réarme quand
tout redevient normal. `ALERTES=non` pour les couper. Le tableau de bord montre les dernières et teste l'envoi.

## Sauvegarde de la nuit (conteneur `beta-sauvegarde`)

Chaque nuit à `SAUVEGARDE_HEURE` (3 h 30), une archive `beta-AAAA-MM-JJ_HHMM.tar.gz` dans `SAUVEGARDE_DOSSIER`
(l'installateur choisit un autre volume que le projet s'il y en a un), gardée `SAUVEGARDE_JOURS` jours : `.env`,
`config/`, appairages Alexa et HomeKit, données de Bêta, du tri et de la présence, configuration de Home Assistant
(sans sa base d'historique) et données de Bêta Tool. Pas les modèles d'IA ni les voix (ils se retéléchargent).
Tout de suite : `docker exec beta-sauvegarde sh /sauvegarde.sh maintenant`. L'archive contient `.env` : elle n'est
lisible que par root ; pour une copie hors du NAS, synchronise ce dossier avec l'outil de sauvegarde d'UGOS vers un
disque USB ou un cloud **chiffré**.

## Bêta Tool : `http://IP_DU_NAS:8080`

La boîte à outils du NAS (dossier `tool/`, conteneur `beta-tool`) : téléchargements, conversions, PDF et signature,
retouche, transcription, Bêta Work, budget, sauvegardes… avec ses propres comptes. Le quotidien (mails, agenda, tâches,
notes, recettes, colis, Paperasse, scanner, fichiers, photos) s'affiche dans **Bêta Hub** ; le serveur de Bêta Tool
continue de le faire tourner (données, relève des mails, rangement des papiers). Elle est dans la barre du haut de toutes les pages.
Fichiers : `BETA_TOOL_FICHIERS` (par défaut `/volume3/BetaTool`), données : `BETA_TOOL_DONNEES` (par défaut
`/volume3/Docker/Beta-tool/data` : une installation existante est reprise telle quelle). Options :
`docker compose --profile work up -d` (OnlyOffice, port 8081), `--profile vault` (Vaultwarden, 8082),
`--profile vpn` (WireGuard). Le premier `docker compose build` est long (LibreOffice, Calibre, ffmpeg…).

### Alexa et HomeKit (conteneur `beta-ponts`)

Les ponts de Bêta home (`ponts/`) : Matter (matter.js) pour Alexa, HAP (HAP-NodeJS) pour l'app Maison d'Apple.
Chacun lit sa liste (`GET /v1/ponts/etat?pour=alexa|homekit`), envoie les ordres à `POST /v1/ponts/commande`
et son état à `POST /v1/ponts/statut`. Choix des appareils : `data/beta/alexa.json` ; appairages : `data/ponts`
(à garder, sinon il faut réappairer). Réseau « hôte » ; IPv6 pour Matter. `ALEXA=off` ou `HOMEKIT=off` pour en
couper un.

## Fiche de connexion et suivi en temps réel

### Le script `outils/fiche-api.sh` (sur le NAS, en SSH)

```bash
cd /volume1/docker/beta-nas
chmod +x outils/fiche-api.sh
sudo ./outils/fiche-api.sh            # la fiche : IP du NAS, ports, état de chaque service, codes masqués, commandes
```

| Commande | Ce qu'elle fait |
|---|---|
| `sudo ./outils/fiche-api.sh` | Détecte l'IP et les ports, teste chaque API et affiche la fiche avec les commandes prêtes à copier |
| `sudo ./outils/fiche-api.sh --secrets` | Même chose, avec les codes en clair |
| `sudo ./outils/fiche-api.sh fichier` | Écrit `FICHE-API.md`, lisible par toi seul (codes en clair, jamais envoyé sur GitHub) |
| `eval "$(sudo ./outils/fiche-api.sh env)"` | Met `$BETA_TOKEN`, `$HA_TOKEN`… dans ton terminal pour utiliser les commandes `curl` de la fiche |
| `sudo ./outils/fiche-api.sh suivre` | **Utilisation en temps réel** dans le terminal : appels, temps de réponse, erreurs, dernières phrases (Ctrl+C pour quitter) |
| `sudo ./outils/fiche-api.sh tester` | Appels de test sur chaque API |
| `sudo ./outils/fiche-api.sh regler OLLAMA_MODEL qwen2.5:1.5b` | Change un réglage du `.env` (sauvegarde de l'ancien) et redémarre le bon conteneur |
| `sudo ./outils/fiche-api.sh jeton` | Crée un nouveau `BETA_TOKEN` (à recopier ensuite dans la tablette) |
| `sudo ./outils/fiche-api.sh logs` | Journaux en direct de Bêta et de la présence |

Si l'IP détectée n'est pas la bonne (NAS avec plusieurs cartes réseau) : `sudo NAS_IP=192.168.1.20 ./outils/fiche-api.sh`.

### Le tableau de bord

Ouvre **`http://IP_DU_NAS:8800/tableau`** sur un PC ou un téléphone (le `BETA_TOKEN` n'est demandé
qu'en dehors du réseau de la maison). La page s'actualise toutes les 2 secondes :
- l'état de chaque service, et le modèle chargé dans Ollama ;
- le nombre d'appels, d'erreurs et le temps moyen d'une commande vocale ;
- qui a traité les demandes (Home Assistant, LLM local, IA web…) ;
- les 50 dernières requêtes, avec la phrase comprise.

Les mêmes données sont disponibles en JSON pour tes propres outils :
`GET /v1/stats`, avec l'en-tête `Authorization: Bearer <BETA_TOKEN>`. Ajoute `?format=texte` pour une version lisible
dans un terminal. Les compteurs repartent de zéro quand le conteneur redémarre.

## Afficher les infos du NAS sur ton site

`GET /v1/nas` renvoie en JSON :
- **le NAS** : processeur, mémoire, disques, température, durée depuis le démarrage ;
- **les IA** : quelle IA fait quoi, modèles installés et modèles chargés en mémoire ;
- **les services** : en ligne ou non ;
- **l'utilisation de l'API** : appels, commandes vocales, erreurs, temps moyen, quelle IA a répondu.

Il n'y a **aucune donnée personnelle** : ni phrases, ni prénoms, ni jetons, ni adresses internes.

**Le jeton de lecture seule** `BETA_LECTURE_TOKEN` (créé par l'installateur) ouvre `/v1/nas`
**et rien d'autre** : il ne peut ni piloter la maison ni parler aux IA. C'est lui qu'on met dans un site,
jamais le `BETA_TOKEN`.

**Deux façons de brancher ton site :**

| Ton site est… | Méthode |
|---|---|
| Sur ton réseau (PC, NAS, Bêta home…) | Il lit directement `http://IP_DU_NAS:8800/v1/nas`. Ajoute son adresse dans `BETA_CORS` pour qu'un navigateur ait le droit de la lire. |
| Sur Internet | **Le NAS envoie ses infos au site** toutes les minutes (`PUBLICATION_URL` + `PUBLICATION_JETON` dans `.env`). Rien n'est ouvert sur le NAS. |

Exemples prêts à l'emploi dans `exemples/site/` :
- `infos-nas.html` : une page complète (système, IA, services, utilisation), qui fonctionne aussi sur mobile.
  Règle `SOURCE` et `JETON` en haut du script ;
- `recevoir-nas.mjs` : le petit serveur côté site qui reçoit les infos envoyées par le NAS.

Après avoir modifié `.env` : `sudo docker compose up -d beta`.

## Réglages utiles

| Où | Quoi |
|---|---|
| `config/config.yaml` → `personnes` | Les prénoms **doivent être identiques** à ceux envoyés par la tablette |
| `config/config.yaml` → `roles` | Qui a le droit de faire quoi (`domotique`, `mails`, `questions`, `automatisations`). Sans visage reconnu, c'est le rôle `inconnu` : domotique seulement, par défaut |
| `config/config.yaml` → `maison.validite_minutes` | Durée pendant laquelle une position vue par les caméras compte (15 min) |
| `config/config.yaml` → `seuil_confiance` | En dessous de ce seuil, le visage est considéré comme inconnu |
| `.env` → `OLLAMA_MODEL` | `qwen2.5:1.5b` si le LLM local est trop lent, `qwen2.5:3b` par défaut |
| `.env` → `WHISPER_MODEL` | `base-int8` (plus rapide), `small-int8` (meilleur en français, par défaut) |

Après une modification : `sudo docker compose up -d` (ou *Redéployer* dans l'interface Docker).

**Mails** : pour Gmail, utilise un *mot de passe d'application* (Compte Google → Sécurité →
Mots de passe des applications) et mets-le dans `.env` (`MAIL_BASTIEN_PASSWORD=`).
Bêta lit l'expéditeur et l'objet des mails non lus, sans les marquer comme lus.

**Musique** : installe *Music Assistant* dans Home Assistant. Ensuite, « mets de la musique dans le salon »
passe directement par Home Assistant.

**Sécurité** : n'ouvre **jamais** le port 8800 sur ta box Internet. Whisper, Piper et Ollama ne sont
accessibles que depuis le NAS lui-même.

---

## Bêta Hub : `http://IP_DU_NAS:8800/hub/` (le quotidien)

Une page, pensée pour le téléphone comme pour l'ordinateur, qui rassemble **tout le quotidien**. Bêta Tool ne garde que les
vrais outils (PDF et signature, conversions, retouche, téléchargement, transcription, Bêta Work, budget, sauvegardes…).

| Onglet | Contenu |
|---|---|
| 🏠 **Accueil** | la maison en bref, l'agenda des 7 jours, les mails non lus, les tâches du jour, les courses, le menu de la semaine, les colis, les notes, les souvenirs Immich, les papiers (échéances, derniers rangés) ; « Ouvrir › » mène à l'écran complet |
| ✉️ Mails · 📅 Agenda · ✅ Tâches · 📝 Notes · 🍳 Recettes & courses · 📦 Colis · 📄 Paperasse · 📷 Scanner · 📁 Fichiers · 📸 Album photo · 🖼️ Immich · ☀️ Ma journée | les écrans complets (lire, écrire, cocher, ranger, régler les comptes mail et agenda…), ceux qui étaient dans Bêta Tool |
| 🎬 **Médias** | les vidéos du NAS (Téléchargeur de YouTube : avec leur vignette) dans un lecteur web, Plex (en cours, à reprendre, ajouts), les radios, la musique du NAS, les photos d'Immich (+ envoyer une photo du téléphone dans Immich) |
| 🗝️ **Clés** | les clés de l'API du Hub (seulement depuis la maison ou avec le BETA_TOKEN) |

**Comment ça marche** : les écrans complets sont servis par le serveur de Bêta Tool (port 8080 : c'est lui qui garde les
données, relève les mails et range les papiers) et affichés dans le Hub, sans le menu de Bêta Tool (`?espace=hub`). Ils
demandent donc la **connexion de Bêta Tool** (une fois par appareil ; on revient ensuite sur l'écran demandé). Un lien
direct ouvre un écran précis : `/hub/#outil/paperasse/nas`, `/hub/#mails`. Dans Bêta Tool, ces outils ont quitté le menu ;
un ancien lien (favori, alerte) affiche « … est dans Bêta Hub » avec un bouton, et les notifications de Bêta Tool
(colis, papiers, mails) ouvrent directement le Hub. Réglages › Outils de Bêta Tool les active ou les coupe toujours
(groupe « Bêta Hub »). Par Tailscale, ça marche pareil : `https://betanova-pont.TON-TAILNET.ts.net:8800/hub/` affiche
les écrans de `…:8080`.

**Réglages** : Bêta Hub lit Bêta Tool avec `BETA_TOOL_JETON` (dans `.env`) et Immich avec `IMMICH_CLE`. **L'installateur
crée ce jeton tout seul** (« Bêta (installateur) » dans Bêta Tool › Réglages › API) avec tous les droits utiles, et le refait
à la mise à jour si l'ancien n'avait pas ceux du Hub. Fait à la main, il a besoin des droits :
- « Lire les mails » (`mails:read`) et « Lire l'agenda » (`agenda:read`) ;
- « Bêta Hub : notes, recettes… » (`hub:read`) ;
- « Bêta Hub : parcourir et ouvrir les fichiers » (`fichiers:read`) et « envoyer des fichiers » (`fichiers:write`) ;
- « Commandes vocales et widget » (`assistant:use`), qui sert aussi au scan vers Paperasse.

Tout est vu avec les droits du compte de Bêta Tool à qui appartient ce jeton : ses mails, son agenda, ses notes ; ni les
dossiers privés ni les papiers des autres comptes. Pour envoyer des photos dans Immich, la clé `IMMICH_CLE` doit avoir le
droit `asset.upload`.

**Vidéos YouTube** : le Téléchargeur de Bêta Tool garde la vignette à côté de la vidéo (`Titre [id].webp`). Le Hub l'affiche
et lit la vidéo dans le navigateur, avec l'avance rapide. Un format que le navigateur ne lit pas (certains `.mkv`, `.avi`)
se télécharge avec ⬇ ou s'ouvre dans Plex.

## Les trois API (Bêta Nova sur le téléphone, par Tailscale)

Trois API séparées, chacune avec ses clés, révocables à tout moment. Une clé n'ouvre que son API.

| | Pour quoi | Où créer la clé | Adresse | Documentation |
|---|---|---|---|---|
| **Bêta Home** | la maison : lumières, chauffage, état, parler à Bêta | Bêta home › Options › Routines › **Clés d'API** (`bh_…`) | `/v1/…` | `/docs` |
| **Bêta Hub** | le quotidien : mails, agenda, tâches, colis, notes, recettes, courses, vidéos, musique, radios, Plex, photos, fichiers, scan | `/hub/` › onglet **Clés** (`hub_…`) | `/hub/api/…` | `/docs`, section « Bêta Hub » |
| **Bêta Tool** | les outils | Bêta Tool › Réglages › **API** (`bt_…`) | `/api/v1/…` (port 8080) | `/api/v1/openapi.json` |

- **Droits Bêta Home** : « lecture » (GET seulement) ou « lire et commander ». Une clé ne gère jamais les clés et ne
  commande jamais l'alarme, la voiture ni l'écran Android : ça reste la tablette de la maison, sur le Wi-Fi, avec le code.
- **Droits Bêta Hub** : « lecture » (voir le quotidien), « fichiers » (parcourir et ouvrir les fichiers du NAS et les papiers),
  « envoi » (photos dans Immich, scans dans Paperasse, fichiers sur le NAS).
  - Un seul appel donne tout l'accueil : `GET /hub/api/tout`. Les médias : `GET /hub/api/medias`. Puis `GET /hub/api/notes/{id}`,
    `GET /hub/api/recettes/{id}`, `GET /hub/api/fichiers/racines`, `GET /hub/api/fichiers?racine=…&chemin=…`,
    `POST /hub/api/photos`, `POST /hub/api/scan`, `POST /hub/api/fichiers` (formulaire, champ `fichier`).
  - Les photos, vidéos et fichiers ont des adresses signées (`/hub/api/f?…`), valables 1 h (images) ou 12 h (vidéos,
    fichiers), à mettre telles quelles dans `<img>`, `<video>` ou `<audio>` : une balise ne sait pas envoyer de clé. Elles
    ne donnent que ce que le Hub vient de montrer, et meurent au redémarrage de Bêta. Les clés d'Immich et de Bêta Tool
    ne quittent jamais le NAS.
- **Appli web** : indique l'adresse de Bêta Nova (ex. `https://nova.exemple.fr`) en créant la clé. Seule cette adresse a
  le droit d'appeler l'API depuis le navigateur (CORS) ; les autres sites n'ont rien.
- **Mettre l'API en pause** : sous la liste des clés, **« Mettre l'API en pause »** pour 1 h, 4 h, 8 h, 24 h, 7 jours ou
  jusqu'à ce que tu la relances ; ou **« Mettre en pause »** sur une seule clé. Pendant la pause, la clé reste valable
  (rien à recréer) mais chaque appel reçoit `423` « API en pause jusqu'au … » (noté dans le journal, sans compter comme
  une clé fausse). Le `BETA_TOKEN` et la maison passent toujours. La pause se termine toute seule à l'heure dite.
  Même chose dans l'onglet **Clés** du Hub, pour les clés `hub_…`. API (BETA_TOKEN ou maison seulement) :
  `POST /v1/cles/{id|tout}/pause {"minutes": 60}` (0 = jusqu'à la relance), `DELETE /v1/cles/{id|tout}/pause` ;
  pour le Hub : `/hub/api/cles/{id|tout}/pause`.
- **Qui utilise l'API** : sous chaque clé ou jeton, les appels des dernières 24 h, les adresses (Tailscale : `100.x.y.z`),
  le dernier appel, et un bouton **Journal** (heure, adresse, méthode, chemin, réponse ; 300 derniers appels gardés).
  Les clés fausses comptent dans la protection « connexions refusées » (pause de 15 min et alerte).
- **Tailscale (dehors comme à la maison)** : profil `pont`. L'installateur demande une clé Tailscale (`tskey-auth-…`,
  console Tailscale › Settings › Keys ; active aussi MagicDNS et « HTTPS Certificates » dans DNS) et lance le conteneur
  `betanova-tailscale`. Adresses, en HTTPS, joignables seulement depuis tes appareils Tailscale (ce n'est pas Funnel) :
  `https://betanova-pont.TON-TAILNET.ts.net:8800` (Bêta Home + Bêta Hub) et `…:8080` (Bêta Tool). Une appli web en
  `https://` ne peut pas appeler une adresse en `http://` : c'est pour ça que Tailscale sert du HTTPS. Le même profil
  lance le pont de Betanova Mobile et **sert l'appli elle-même** sur `https://betanova-pont.TON-TAILNET.ts.net`
  (Safari › Sur l'écran d'accueil), avec l'IA du NAS sur `…:11434/v1` : voir « Tailscale et pont Betanova » plus bas.
- **Dans Bêta Nova, sans rien développer** : ouvre `https://betanova-pont.TON-TAILNET.ts.net:8800/hub/` (et « Ajouter à
  l'écran d'accueil »), ou mets-le en `<iframe>`. La page demande la clé `hub_…` une fois (gardée sur le téléphone ;
  `…/hub/?cle=hub_…` la donne directement, puis l'enlève de l'adresse). Dans une iframe, la barre de navigation de Bêta
  est cachée.
- **Avec ton propre code** : copie `exemples/beta-nova/beta-api.js` dans l'appli, puis
  `new BetaApi({ home: { url, cle }, hub: { url, cle }, tool: { url, jeton } })`. Pour le Hub : `hubTout()`, `hubMedias()`,
  `hubNote(id)`, `hubRecette(id)`, `hubFichiers(racine, chemin)`, `envoyerPhoto(fichier)`, `scanner(fichier)`,
  `envoyerFichier(fichier, racine, chemin)`. Pour la maison : `resume()`, `maison()`, `parler(texte)`. Pour les outils :
  `journee()`, `courses()`, `commandeTool(texte)`. Et `afficher(element)` pose des cartes toutes prêtes.

## Tailscale et pont Betanova (profil `pont`)

Deux conteneurs : **`betanova-tailscale`** (le NAS dans ton réseau Tailscale, en HTTPS : Bêta sur `:8800`, Bêta Tool
sur `:8080`, le pont sans port) et **`betanova-pont`**, le pont de l'appli Betanova Mobile : agenda (iCloud, Outlook)
et mails (Gmail, iCloud) en lecture seule, un dossier du NAS (sans suppression ni écrasement), musique, podcasts,
photos Immich, notes, itinéraires (Valhalla de Bêta Map) et bornes de recharge. Joignable aussi à la maison sur
`http://IP_DU_NAS:8790`.

- Réglages : `beta-nas/data/pont/config.json` (créé par l'installateur avec un jeton tiré au hasard ; agendas et
  boîtes mail à remplir avec des mots de passe d'app), et dans `.env` : `TS_AUTHKEY`, `PONT_NOM_TAILSCALE`,
  `PONT_DOSSIER`, `PONT_PUID`, `PONT_PGID`.
- Tout est expliqué pas à pas dans [`betanova-pont/LISEZMOI.md`](betanova-pont/LISEZMOI.md).

## API pour la tablette

`POST http://IP_DU_NAS:8800/v1/commande` avec l'en-tête `Authorization: Bearer <BETA_TOKEN>`,
au format `multipart/form-data` :

| Champ | Exemple | Description |
|---|---|---|
| `audio` | fichier `.wav` | **16 kHz, mono, 16 bits** : la phrase après « Hey Bêta » |
| `personne` | `bastien` | Nom reconnu par SFace. Vide : la caméra n'a pas été allumée |
| `confiance` | `0.87` | Score de la reconnaissance du visage |
| `sans_voix` | `true` | Optionnel : ne pas générer l'audio de réponse |

Réponse :

```json
{
  "texte_reconnu": "allume le salon",
  "reponse": "Lumière allumée",
  "route": "home_assistant",
  "duree_ms": 1450,
  "audio_wav_base64": "UklGRi..."
}
```

`route` vaut `home_assistant`, `llm_local`, `llm_local+home_assistant`, `ia_web`, `confirmation`,
`mails`, `refus`, `incompris` ou `identification_requise`.

**Caméra à la demande.** La tablette envoie d'abord la commande sans visage. Si la demande dépend
de la personne (mails, automatisation…), la réponse est `identification_requise`. Le champ
`demande_id` est alors rempli et `reponse` vaut « Regarde la tablette une seconde. ». La tablette
allume sa caméra, puis appelle :

`POST /v1/identite` (JSON, même en-tête `Authorization`)

```json
{"demande_id": "…", "personne": "bastien", "confiance": 0.82}
```

Le NAS reprend la phrase mise de côté (sans la retranscrire) et renvoie une réponse normale.
Un `demande_id` ne sert qu'une fois et expire au bout de 60 secondes.

Si la tablette n'a vu personne et que plusieurs personnes sont possibles, la réponse vaut
`qui_requis` (« C'est pour qui ? »), avec un nouveau `demande_id`. La tablette enregistre la réponse
et l'envoie en `multipart/form-data` à `POST /v1/qui` (champs `audio` et `demande_id`).

Le champ `piece` de `/v1/commande` (ex : `salon`) permet à Bêta de savoir à quel étage chercher.

`POST /v1/visages/{nom}` avec `{"empreintes": [[128 valeurs], …]}` transmet au service de présence
les visages enregistrés sur la tablette.

## Développement

```bash
cd beta
pip install -r requirements.txt pytest pytest-asyncio
python -m pytest
```
