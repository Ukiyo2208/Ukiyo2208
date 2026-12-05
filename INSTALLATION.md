# Installer Bêta IA de A à Z

Compte environ **1 h 30** au total, dont la moitié à attendre des téléchargements.

| Étape | Où | Durée |
|---|---|---|
| A. Préparer le NAS | interface UGOS | 5 min |
| B. Télécharger et copier le projet | PC | 5 min |
| C. Lancer l'installation | SSH | 15 à 30 min (automatique) |
| D. Vérifier que tout tourne | navigateur | 5 min |
| E. Home Assistant : appareils et personnes | navigateur + téléphones | 15 min |
| F. La tablette | tablette | 10 min |
| G. Les visages | tablette (+ caméras) | 10 min |
| H. Les caméras Reolink (optionnel) | Home Assistant + SSH | 15 min |
| I. Tes papiers : Paperasse (Bêta Tool) | navigateur | 5 min |
| J. IA cloud ou PC puissant (optionnel) | SSH | 5 min |
| K. « Hey Bêta » personnalisé (optionnel) | Google Colab | 1 h (automatique) |
| L. Afficher les infos sur ton site (optionnel) | SSH | 5 min |

---

## A. Préparer le NAS (interface UGOS)

1. **Docker** : *Centre d'applications* → installe **Docker**. Le dossier partagé `docker` est créé
   automatiquement (`/volume1/docker`).
2. **SSH** : *Panneau de configuration → Terminal* → active **SSH** (port 22).
3. **Dossier des documents** (si tu veux le tri) : vérifie que tu as un dossier partagé `Documents`.
   Sinon, crée-le dans *Panneau de configuration → Dossiers partagés*.
4. Note l'**adresse IP du NAS** : *Panneau de configuration → Réseau* (ex : `192.168.1.20`).

## Le plus simple : `installer-windows.bat` (installation et mises à jour)

Sur un PC Windows 10 ou 11, double-clique sur **`installer-windows.bat`** (dans le zip, ou sur GitHub). Il
demande l'adresse du NAS, ton utilisateur SSH et le dossier (il retient tes réponses), puis :
1. télécharge la dernière version ;
2. l'envoie sur le NAS dans `<dossier>/BetaNova` ;
3. lance l'installateur : avec ses questions la première fois, **sans aucune question** pour une mise à jour
   (tes réglages, comptes et données sont conservés) ;
4. ouvre Bêta dans le navigateur.

Il propose aussi de créer une **clé SSH** : ensuite, plus de mot de passe SSH à taper (seulement celui de `sudo`).
Il faut que SSH soit activé sur le NAS (étape A). Les étapes B et C ci-dessous font la même chose à la main.

## B. Télécharger et copier le projet (sur ton PC)

1. Connecté à GitHub, télécharge le projet :
   https://github.com/Ukiyo2208/Ukiyo2208/archive/refs/heads/claude/beta-ia-local-voice-kd7s5z.zip
2. Dézippe-le, puis **renomme le dossier obtenu en `BetaNova`** (son nom d'origine est
   `Ukiyo2208-claude-beta-ia-local-voice-kd7s5z`). Ce n'est que le dossier téléchargé : l'installation
   elle-même va dans le dossier `beta`, à côté.
3. Copie ce dossier dans le dossier partagé **`docker`** du NAS : explorateur Windows →
   `\\192.168.1.20\docker` (ou l'application Fichiers d'UGOS).

## C. Lancer l'installation (SSH)

1. Sur ton PC, ouvre un terminal (Windows : *PowerShell*) et connecte-toi au NAS :
   ```bash
   ssh TON_UTILISATEUR_UGOS@192.168.1.20
   ```
2. Lance l'installateur :
   ```bash
   cd /volume1/docker/BetaNova
   sudo bash installer.sh
   ```
3. Réponds aux questions. **Entrée** garde la réponse proposée :

| Question | Quoi répondre |
|---|---|
| Dossier d'installation | Entrée (`/volume1/docker/beta`) |
| Ton prénom | ton prénom, ex : `bastien` |
| Pièce de la tablette | `salon` |
| Laisser Paperasse chercher tes papiers dans tous les volumes du NAS ? | `o` (oui) ou `n` |
| Dossier où ranger les documents triés | Entrée (ton dossier `Document` ou `Documents`) |
| Compte Home Assistant : identifiant | Entrée (ton prénom) |
| Compte Home Assistant : mot de passe | le tien, ou Entrée pour en générer un |
| Clé de l'IA cloud Claude | Entrée pour l'instant (voir étape J) |
| Adresse d'un PC puissant | Entrée pour l'instant (voir étape J) |

4. **Attends** : l'installateur télécharge et démarre tout (environ 8 Go de modèles d'IA).
5. À la fin, il affiche :
   - les adresses (Bêta, Bêta Tool, Home Assistant) ;
   - **le mot de passe Home Assistant** s'il l'a généré : **note-le** ;
   - **un QR code** pour la tablette : laisse le terminal ouvert, ou retrouve-le à l'étape F.

> Ça bloque ou il y a un ✘ rouge ? Voir « Dépannage » en bas.

## D. Vérifier que tout tourne (navigateur)

1. Ouvre **`http://192.168.1.20:8800`** : c'est la page d'accueil de Bêta (accueil, discussion, maison).
   À la maison, **aucun jeton n'est demandé**. Hors de chez toi, la page demande le **BETA_TOKEN**
   (`sudo /volume1/docker/beta/beta-nas/outils/fiche-api.sh --secrets`).
2. Dans **Services**, les points doivent être verts : Home Assistant, IA locale, écoute, voix, présence
   et Bêta Tool. Juste après l'installation, l'IA locale peut rester rouge une ou deux minutes.
3. L'état détaillé (chaque requête, temps de réponse) est sur **`http://192.168.1.20:8800/tableau`**.
4. **Bêta Tool** (ta boîte à outils) est sur **`http://192.168.1.20:8080`**, aussi dans la barre du haut.
   S'il était déjà installé dans `/volume3/Docker/Beta-tool`, ses comptes et ses données sont repris.

Un test rapide en ligne de commande : `sudo /volume1/docker/beta/beta-nas/outils/fiche-api.sh tester`.

## E. Home Assistant : appareils et personnes

1. Ouvre **`http://192.168.1.20:8123`** et connecte-toi (identifiant = ton prénom, mot de passe de l'étape C).
2. **Ajoute tes appareils** : *Paramètres → Appareils et services → Ajouter une intégration*
   (Philips Hue, Tuya, Shelly, Sonos, Reolink…).
3. **Range-les dans des pièces** : sur chaque appareil, choisis sa **Pièce** (Salon, Chambre…).
   C'est ce qui permet de dire « allume le salon ».
4. **Rends-les accessibles à la voix** : *Paramètres → Assistants vocaux → Exposer* → coche tes appareils.
5. **Les personnes de la maison** : *Paramètres → Personnes → Ajouter*, une par personne, avec
   « Autoriser la connexion ». Pour chacune, ajoute dans `/volume1/docker/beta/beta-nas/config/config.yaml` :
   ```yaml
   personnes:
     bastien:
       role: admin
       companion: person.bastien
     lea:
       role: adulte
       companion: person.lea
   ```
   Puis relance Bêta : `cd /volume1/docker/beta/beta-nas && sudo docker compose up -d beta`.
6. **Application Companion** : sur le téléphone de chaque personne, installe **Home Assistant**
   (Play Store / App Store), connecte-toi à `http://192.168.1.20:8123` avec son compte, et accepte la
   localisation. Bêta sait ainsi qui est à la maison.
7. Teste dans le tableau de bord : demande « allume la lumière du salon » avec `/v1/texte`, ou attends
   d'avoir la tablette.

## F. La tablette (Android)

1. **Télécharge l'APK** : https://github.com/Ukiyo2208/Ukiyo2208/actions/workflows/apk-tablette.yml
   → clique sur la dernière exécution verte → en bas, **Artifacts** → **beta-tablette-apk**.
   Dézippe-le pour obtenir le fichier `.apk`.
2. **Copie l'APK sur la tablette** (câble USB, Google Drive…) et ouvre-le. Autorise « installer des
   applications inconnues » quand Android le demande.
3. **Ouvre Bêta.** Autorise le **micro**, la **caméra** et les **notifications**.
4. L'écran **« Connexion au NAS »** s'ouvre : montre-lui le **QR code**. Il est dans le terminal de
   l'étape C, ou sur le tableau de bord (`http://192.168.1.20:8800/tableau` → **Afficher le QR
   d'appairage**, mets `salon` comme pièce).
5. **Batterie** : *Paramètres Android → Applications → Bêta → Batterie → Non restreinte*. Sinon,
   Android coupe l'écoute.
6. **Mode kiosque** (conseillé) : dans l'app, *Réglages → Mode kiosque*, puis appuie sur le bouton
   Accueil et choisis **Bêta → Toujours**. La tablette redémarre ainsi toujours sur Bêta.
7. **Test** : dis **« Hey Jarvis »** (mot provisoire, voir étape K), attends le bip, puis
   « quelle heure est-il ».

## G. Les visages

1. Dans l'app : **Visages** → écris ton prénom **exactement comme dans config.yaml** (`bastien`) →
   mets-toi face à la tablette → **Enregistrer ce visage**.
2. Recommence avec et sans lunettes, et le soir avec la lumière du soir.
3. Fais de même pour chaque personne de la maison.
4. Appuie sur **Envoyer les visages au NAS** : les caméras Reolink pourront aussi vous reconnaître.

## H. Les caméras Reolink (optionnel)

1. Dans Home Assistant : *Ajouter une intégration* → **Reolink** → ajoute chaque caméra.
2. Pour chaque caméra, active le flux **« Clair »** (pleine résolution) : *Paramètres → Entités*,
   cherche `clair`, ouvre l'entité, puis **Activer**.
3. Note les noms exacts : l'entité caméra « Clair » (ex : `camera.salon_clair`) et le capteur
   « Personne » (ex : `binary_sensor.salon_personne`).
4. Ajoute-les dans `/volume1/docker/beta/beta-nas/config/config.yaml` (un modèle complet est dans
   `config.example.yaml`), par exemple :
   ```yaml
   cameras:
     - { camera: camera.salon_clair, detection: binary_sensor.salon_personne, piece: salon }
     - { camera: camera.sejour_clair, detection: binary_sensor.sejour_personne, piece: sejour }
     - { camera: camera.entree_clair, detection: binary_sensor.entree_personne, piece: entree }
     - { camera: camera.couloir_etage_clair, detection: binary_sensor.couloir_etage_personne, piece: couloir-etage }
   ```
5. Relance : `cd /volume1/docker/beta/beta-nas && sudo docker compose up -d`.
6. Vérifie : `sudo docker logs -f beta-presence` doit afficher « À l'écoute de N caméras ». Passe devant
   une caméra : une ligne comme « salon : bastien » apparaît.
7. Plus fiable : enregistre aussi ton visage **vu par une caméra**. Ouvre `http://192.168.1.20:8801/docs`
   → *Authorize* (BETA_TOKEN) → `POST /visages/{nom}/capturer` → nom `bastien`,
   `{"camera": "camera.salon_clair"}` → reste **seul** devant la caméra, à 1 ou 2 m, pendant 15 secondes.

## I. Tes papiers : Paperasse (Bêta Tool)

Tous les papiers passent par **Paperasse** (Bêta Tool › Paperasse, ou l'onglet « Papiers du NAS » en haut du
site). L'ancien « tri des documents » de Bêta est supprimé.

**Où sont tes papiers ?** Dans le dossier `Documents/Paperasse` de Bêta Tool, par défaut
`/volume3/BetaTool/Documents/Paperasse` (réglage `BETA_TOOL_FICHIERS`). Un dossier par catégorie, **les mêmes que
dans Paperasse**, puis un dossier par année :

```
Paperasse/
  LISEZ-MOI.txt            explique tout (réécrit à chaque démarrage)
  À classer/               pose un fichier ici : Paperasse choisit la catégorie
  Factures/2026/2026-03-12 EDF - Facture d'énergie.pdf
  Impôts/  Banque/  Travail/  Santé/  Logement/  Assurances/  Véhicule/
  Identité & famille/  Scolarité/  Achats & garanties/  Autres/
```

L'index de Paperasse (textes lus, miniatures, ce qu'il a appris) est dans les données de Bêta Tool
(`BETA_TOOL_DONNEES`), sauvegardées chaque nuit.

**Trois façons de ranger, de la plus simple à la plus rapide :**
1. **Pose un fichier dans le dossier de sa catégorie** (ex. `Paperasse/Santé/`) depuis ton PC ou ton téléphone :
   en moins d'une minute il est lu, renommé, rangé dans `Santé/<Année>/` et ajouté à Paperasse.
2. **Pose-le dans `À classer`** (ou envoie-le depuis la page, le scanner, l'extension, Discord) : Paperasse le
   reconnaît et le propose dans « À valider ».
3. **Sur le NAS** : chaque nuit, Paperasse parcourt les volumes du NAS et propose les papiers rangés ailleurs.
   « Ajouter » (un par un ou tout d'un coup) les range dans Paperasse ; les relevés CSV/OFX vont dans le Budget.

**Il devient plus malin avec le temps** : chaque papier que tu classes ou corriges lui apprend son émetteur
(« Plomberie Dupont → Logement / Devis de travaux »). Les suivants du même émetteur sont reconnus à coup sûr.
Pour ce qu'il ne connaît pas, l'IA locale du NAS (`TRI_MODELE`) lit le document et trouve la catégorie,
l'émetteur, la date et le montant. Active ensuite :
- **Classer automatiquement** (onglet « À valider ») : les papiers sûrs sont rangés sans passer par toi ;
- **Ranger tout seul les papiers sûrs** (onglet « Sur le NAS ») : idem pour ceux trouvés sur le NAS.
La liste de ce qu'il a appris est en bas de l'onglet « À valider » (avec « oublier » en cas d'erreur).

**Tu ranges toi-même ? Il suit.** Tu peux réorganiser tes papiers directement sur le NAS (déplacer un fichier de
`Factures/2025` vers `Logement/2025`, en copier un dans un dossier d'année…). Ensuite, onglet **Documents** ›
**Analyser mes rangements** : Paperasse retrouve les fichiers déplacés, ajoute ceux que tu as copiés, apprend de
tous tes rangements, met à jour les papiers en attente et te propose de **ranger comme les autres** les papiers du
même émetteur restés ailleurs (tu coches, il déplace).

**Tri global** : onglet Documents › **Tout retrier**. Paperasse relit tous tes papiers avec ce qu'il a appris (et,
si tu coches la case, l'IA locale pour ceux qu'il ne reconnaît pas), puis te montre les corrections : catégorie,
type, émetteur, date ou montant manquants, nouveau nom. Tu coches ce que tu acceptes, il applique. Les papiers que tu
as classés toi-même ne sont corrigés que d'après ce qu'il a appris de toi.

**Dans les mails** (Bêta Tool › Mails), une barre en haut du mail ouvert propose d'un clic : **ajouter à l'agenda**
(une ou plusieurs dates trouvées dans le mail), **suivre le colis**, **ajouter le document** à Paperasse ou au NAS
(toujours après une fenêtre « Vérifie que ce document n'est pas risqué » : faux mail, programme déguisé, PDF avec
JavaScript, macros, archive protégée…) et **se désinscrire** d'une newsletter.

**Jamais deux fois le même papier** : un fichier identique (ou au contenu identique) déjà dans Paperasse n'est pas
ajouté, la copie est mise de côté dans `Documents/.corbeille/Doublons`. Un papier du même émetteur, à la même date
et du même montant est signalé « doublon possible » dans « À valider ». Le bouton **Doublons** (onglet Documents)
liste ceux déjà rangés, pour supprimer les copies (corbeille, récupérable).

## I bis. Bêta home : maison, musique, Plex, Alexa et HomeKit

**Bêta home** : **`http://192.168.1.20:8800/home/`** (onglet **Bêta home** de la page de Bêta). Trois vues, avec le
design de Bêta home, et rien à configurer : tout passe par la connexion Home Assistant de Bêta.
- **Maison** : pièces avec photo, rangées par étage, et **une tuile par appareil** de Home Assistant (un lave-linge
  et ses 8 entités = une tuile) : lumières, prises (avec leur consommation), volets (avec ⭐ « ma position »), clim,
  télé, enceintes, aspirateur, lave-linge, sèche-linge, lave-vaisselle (état, temps restant, progression),
  caméras (image en direct). Le bouton **⋯** de chaque tuile ouvre tous ses réglages : couleur et blanc des
  lumières, modes de la clim, sources de la télé, programme et options des machines, inclinaison des lames…
  - ⭐ sur un volet : le bouton « My » de l'appareil s'il en a un (Somfy), sinon la position que tu enregistres
    dans ⋯ (« Enregistrer la position actuelle comme ma position »).
- **Automatisations** (onglet ⚡) : décris ce que tu veux en français (« tous les soirs au coucher du soleil, ferme
  les volets du salon »). L'IA écrit l'automatisation ; Bêta vérifie chaque ligne (seulement tes vrais appareils, ni
  template ni script, jamais ouvrir une serrure ni désarmer une alarme) ; tu relis et modifies le YAML, puis
  **Créer dans Home Assistant** ou **Télécharger le .yaml**. La liste montre toutes tes automatisations (activer,
  désactiver, lancer) ; celles créées par Bêta se suppriment d'ici.
  - **Suggestions** (sans IA, instantanées) : 🕑 **tes habitudes**, repérées dans le journal de Home Assistant
    (« tu allumes la cuisine vers 7h05 en semaine : 10 jours sur les 14 derniers ») et 💡 **des idées selon tes
    appareils** (volets au coucher du soleil, lumière éteinte sans mouvement, clim coupée si une fenêtre reste
    ouverte, tout éteindre quand tout le monde part…). **Voir et créer** met le YAML prêt dans l'éditeur ; ✕ ne la
    propose plus.
  - **Automatisations complexes** : plusieurs horaires selon les cas, saisons, température, présence, jours de la
    semaine… Exemple : « En automne et en hiver, ferme les volets du salon à 17h30 ; au printemps et en été, à 21h30 ».
    Pour les **saisons**, ajoute une fois l'intégration **Saison** dans Home Assistant (Paramètres → Appareils et
    services → Ajouter une intégration → « Saison »). Sinon, demande « au coucher du soleil » : il suit les saisons.
  - Sans IA cloud ni PC puissant, c'est le **modèle local du NAS** (`qwen3.5:9b`, celui qui aide aussi Paperasse) qui
    écrit : rien ne sort de chez toi, mais compte **1 à 2 minutes** (un peu plus si le tri tourne en même temps).
- **Caméras sans Home Assistant (ONVIF ou RTSP)** : bouton **+ Caméra** en haut de la vue Maison.
  - **ONVIF** (le plus simple) : adresse IP de la caméra, port (80, 8000 pour Reolink et Hikvision, 2020 pour Tapo),
    identifiant et mot de passe. Bêta trouve tout seul le flux vidéo et l'image fixe. Sur certaines caméras,
    ONVIF s'active dans leur application.
  - **RTSP** : colle l'adresse du flux, par exemple `rtsp://192.168.68.50:554/h264Preview_01_main` (Reolink).
  - Bêta vérifie qu'il obtient une image avant d'enregistrer. La caméra se range dans la carte de sa pièce ;
    sa tuile montre une image rafraîchie toutes les 5 secondes, et **⋯** ouvre la **vidéo en direct**
    (5 images par seconde). Les mots de passe restent sur le NAS. Range tes appareils dans des **pièces** et tes pièces dans des **étages** dans Home Assistant.
  Serrures, portes de garage et portails sont affichés mais ne se commandent pas.
- **Musique** : tes enceintes de Home Assistant (Sonos, Google Cast, Music Assistant…) avec pochette, lecture,
  morceau suivant, volume ; et les radios (France Inter, FIP, NRJ…) à écouter sur la tablette ou sur une enceinte.
- **Plex** : en cours, à reprendre, ajouts récents ; toucher une affiche l'ouvre dans Plex. À relier une fois :
  ```bash
  sudo /volume1/docker/beta/beta-nas/outils/fiche-api.sh regler PLEX_URL http://192.168.1.20:32400
  sudo /volume1/docker/beta/beta-nas/outils/fiche-api.sh regler PLEX_TOKEN ton_jeton
  ```
  Le jeton : sur app.plex.tv, ouvre un film › **⋯** › **Infos multimédias** › **Afficher le XML** : il est à la fin
  de l'adresse, après `X-Plex-Token=`.

Deux tuiles apparaissent toutes seules en haut de la vue Maison, dès que Home Assistant a les infos :
- **Voiture** : quand tu ajoutes l'intégration **FordPass** (HACS) dans Home Assistant. Carburant ou batterie,
  autonomie, kilométrage, portes, pneus, verrouillée ou non, à la maison ou pas ; boutons **Verrouiller** et
  **Démarrer** (préchauffage, avec confirmation). Jamais « déverrouiller » depuis la page. Nom affiché :
  `fiche-api.sh regler VOITURE_NOM "Ford Explorer"`. Autre marque : `regler VOITURE_MOTIF` avec le mot présent
  dans les identifiants de ses entités.
- **Famille** : une carte avec la position de chacun (appli Home Assistant des téléphones, localisation
  autorisée), sa distance de la maison, et la voiture. Le fond de carte vient d'OpenStreetMap / CARTO ; les
  positions ne quittent pas ta maison.

La barre du bas parle à **Bêta IA**.

**Alexa et HomeKit**, chacun avec sa liste d'appareils (conteneur `beta-ponts`) :
- **Choisir ce que voient Alexa et HomeKit** (dans Bêta home) : chaque appareil a deux pastilles, « Alexa » et
  « HomeKit ». Par défaut : lumières, prises, volets et scènes. Jamais les serrures, le garage ni le portail.
- **Alexa** (Matter, sans skill) : il faut une **Echo compatible Matter** et l'**IPv6** sur le réseau du NAS
  (UGOS : *Panneau de configuration → Réseau → la carte réseau → IPv6 : Auto*). Bouton **Alexa** en haut de
  Bêta home → QR code → appli Alexa → **+** → **Ajouter un appareil** → **Matter** → scanne.
- **HomeKit** (app Maison d'Apple, Siri) : bouton **HomeKit** en haut de Bêta home → QR code → app **Maison** →
  **+** → **Ajouter un accessoire** → scanne → « Ajouter quand même » (pont non certifié, c'est normal).
  L'iPhone doit être sur le même réseau ; un HomePod ou une Apple TV permet de piloter de l'extérieur.

**Il manque des appareils ?** Bêta montre maintenant tous les appareils de Home Assistant. Le nombre lu est écrit
en haut de *Pièces et appareils* (« 42 tuiles · 40 appareils et 380 entités lus dans Home Assistant »). Ceux qui
ne sont rangés dans aucune pièce sont dans la carte **Sans pièce** (repliée) : range-les dans une pièce dans Home
Assistant. Coche **Entités techniques** pour voir aussi les réglages et capteurs qui n'appartiennent à aucun appareil.

## I ter. Alertes, énergie, résumé du matin, écran de veille, sauvegarde

L'installateur s'en occupe tout seul :

- **Alertes** : il trouve les téléphones qui ont l'appli **Home Assistant** (connectée à ta maison) et leur envoie
  une notification d'essai. Pas d'appli ? Installe-la, connecte-la, puis relance l'installateur. Autre destination
  (Discord, ntfy) : `NOTIFICATIONS` dans `.env`. Test à tout moment : `http://192.168.1.20:8800/tableau`.
- **Énergie** : il demande le prix du kWh de ta facture (`PRIX_KWH`). Les prises connectées et le Linky de Home
  Assistant suffisent.
- **Bêta Tool** : il crée le jeton qui relie Bêta à Bêta Tool (résumé du matin, courses, agenda, colis à la voix),
  visible et révocable dans Bêta Tool → Réglages → API.
- **Sauvegarde** : il choisit le dossier (un autre volume si le NAS en a un) ; elle tourne chaque nuit.
- **Écran de veille** : il affiche l'adresse à ouvrir une fois sur l'écran de la tablette
  (`http://192.168.1.20:8800/home/?veille=1&piece=salon`).

### Tes papiers du NAS, rangés par Paperasse

L'installateur donne à Bêta Tool l'accès aux volumes du NAS (question « Laisser Paperasse chercher tes papiers… »).
Chaque nuit, **Bêta Tool › Paperasse › Sur le NAS** liste les papiers trouvés : vérifie, puis **Ajouter** (ou
**Tout ajouter**). Les factures, impôts, fiches de paie, papiers de santé… vont dans Paperasse, les relevés
bancaires CSV/OFX dans le Budget. Le premier passage peut prendre un moment sur un gros NAS. Tu recevras aussi sur
ton téléphone (appli Home Assistant) les colis, les rendez-vous, les tâches et les échéances.

### Photos du téléphone, gratuit : Immich

PhotoSync fait payer le transfert automatique. À la place, l'installateur propose **Immich** (gratuit, open source,
comme Google Photos mais chez toi) :

1. Ouvre `http://192.168.1.20:2283` et crée ton compte (le premier compte est administrateur).
2. Installe l'appli **Immich** (App Store ou Play Store), adresse du serveur `http://192.168.1.20:2283`.
3. Active la **sauvegarde en arrière-plan** : toutes les photos et vidéos partent sur le NAS (dossier `IMMICH_PHOTOS`).

4. Pour regarder tes photos **dans Bêta Tool** (outil **Photos (Immich)** : chronologie, albums, favoris,
   visionneuse, vidéos) : dans Immich, avatar › Paramètres du compte › Clés API › Nouvelle clé, puis colle-la dans
   l'outil (une fois). La clé reste sur le NAS.

Autres solutions gratuites : l'appli **UGREEN NAS** (sauvegarde des photos), **FolderSync** sur Android (version
gratuite, vers le dossier WebDAV de Bêta Tool › Téléphones), **Documents** de Readdle sur iPhone (WebDAV).

### Notifications sur plusieurs serveurs

`NOTIFICATIONS` (fichier `.env`) peut contenir plusieurs destinations, séparées par des espaces. Ajoute `@urgent` à une
destination pour n'y recevoir que les alertes importantes (fuite, fumée, porte ouverte maison vide, panne).

| Destination | Coût | À mettre dans NOTIFICATIONS |
|---|---|---|
| Appli Home Assistant | gratuit | `ha:mobile_app_ton_telephone` (trouvé tout seul par l'installateur) |
| Bot Discord de Bêta | gratuit | `discord-bot` (ajouté tout seul quand le bot est configuré) |
| SMS chez Free Mobile | gratuit (abonnés Free) | `freemobile:IDENTIFIANT:CLE@urgent` (Espace abonné › Mes options › Notifications par SMS) |
| SMS par ton téléphone Android | gratuit (ton forfait) | `sms:http://IP_DU_TELEPHONE:8080:identifiant:motdepasse:+33612345678@urgent` |
| ntfy | gratuit | `ntfy:https://ntfy.sh/un-nom-long-secret` |

**SMS sans Free Mobile** : installe l'appli open source **SMS Gateway for Android** (capcom6) sur un vieux téléphone
Android qui reste à la maison, active **Serveur local** : elle affiche son adresse, un identifiant et un mot de passe.
Les SMS partent de ce téléphone avec son forfait (les SMS illimités suffisent). Les services payants (Twilio, OVH…)
ne sont pas nécessaires. Sur iPhone, aucune appli ne peut envoyer de SMS toute seule.

### Bot Discord (gratuit)

1. https://discord.com/developers/applications › **New Application** › onglet **Bot** › **Reset Token** : copie le jeton.
2. Onglet **OAuth2 › URL Generator** : coche **bot** et **applications.commands**, ouvre le lien et ajoute le bot à ton serveur.
3. Discord › Paramètres › Avancés › **Mode développeur**. Clic droit sur ton nom › **Copier l'identifiant** (et sur le salon
   des notifications si tu veux un salon).
4. Relance l'installateur : il demande le jeton, ton identifiant et le salon (une seule fois).

Dans Discord, tape `/aide`. Commandes : `/beta` (parler à Bêta), `/allumer`, `/eteindre`, `/volets`, `/maison`,
`/camera` (image en direct), `/resume`, `/energie`, `/alertes`, `/services`, `/journee`, `/agenda`, `/rendezvous`,
`/rappel`, `/courses`, `/tache`, `/colis`, `/depenses`, `/papiers`, `/telecharger` (vidéo ou MP3 sur le NAS),
`/envoyer` (un fichier joint, rangé dans Paperasse, le Budget ou l'Album). Seuls les comptes de
`DISCORD_UTILISATEURS` peuvent s'en servir ; les alertes arrivent dans le salon (`@here` pour les urgences).

### Restaurer une sauvegarde

1. Arrête Bêta : `cd /volume1/docker/beta/beta-nas && sudo docker compose down`.
2. Choisis l'archive (dans le dossier `SAUVEGARDE_DOSSIER`) et extrais-la dans un dossier temporaire :
   `sudo mkdir /tmp/restaure && sudo tar -xzf beta-AAAA-MM-JJ_0330.tar.gz -C /tmp/restaure`.
3. Remets ce qu'il faut : `env/.env` → `beta-nas/.env`, `config/` → `beta-nas/config/`, `beta-nas/*` →
   `beta-nas/data/`, `beta-tool/*` → le dossier de `BETA_TOOL_DONNEES`.
4. Relance : `sudo docker compose up -d`. Les appairages Alexa et HomeKit sont revenus, pas besoin de réappairer.

## J. IA cloud ou PC puissant pour la discussion (optionnel)

La discussion (« raconte-moi… », « explique-moi… ») est bien meilleure avec une grosse IA :
- **IA cloud (Claude)** : crée une clé sur https://console.anthropic.com, puis :
  ```bash
  sudo /volume1/docker/beta/beta-nas/outils/fiche-api.sh regler ANTHROPIC_API_KEY sk-ant-…
  ```
- **PC avec carte graphique** : installe Ollama sur ce PC, règle `OLLAMA_HOST=0.0.0.0:11434`, télécharge
  un modèle (`ollama pull qwen3.5:27b`), puis sur le NAS :
  ```bash
  sudo /volume1/docker/beta/beta-nas/outils/fiche-api.sh regler PUISSANT_URL http://IP_DU_PC:11434
  sudo /volume1/docker/beta/beta-nas/outils/fiche-api.sh regler PUISSANT_MODELE qwen3.5:27b
  ```

Le tableau de bord affiche ensuite quelle IA fait quoi. Pour changer l'ordre, ou imposer une seule IA
par tâche, modifie la section `ia` de `config.yaml`.

## K. « Hey Bêta » personnalisé (optionnel)

L'app utilise « Hey Jarvis » en attendant ton propre mot d'activation :
1. Ouvre le notebook d'entraînement d'openWakeWord sur Google Colab (dépôt GitHub
   `dscripka/openWakeWord`, dossier `notebooks`, fichier `automatic_model_training.ipynb`).
2. Phrase cible : **`hey bayta`**. Lance toutes les cellules (environ 1 h), puis télécharge le `.onnx`.
3. Copie-le sur la tablette. Dans l'app : *Réglages → Importer hey_beta.onnx → Enregistrer*.

## L. Afficher les infos du NAS sur ton site (optionnel)

1. Récupère le **BETA_LECTURE_TOKEN** (`fiche-api.sh --secrets`). Il ne sert qu'à lire.
2. **Site sur ton réseau** : `sudo …/fiche-api.sh regler BETA_CORS http://ADRESSE_DU_SITE`, puis utilise
   l'exemple `beta-nas/exemples/site/infos-nas.html`.
3. **Site sur Internet** : `sudo …/fiche-api.sh regler PUBLICATION_URL https://monsite.fr/api/nas` et
   `regler PUBLICATION_JETON un_jeton`. Côté site, utilise l'exemple `recevoir-nas.mjs`.

---

## Au quotidien

| Pour… | Commande ou adresse |
|---|---|
| **Le site de Bêta**, quatre onglets en haut de chaque page : **Bêta IA** (accueil, discussion), **Domotique**, **Papiers du NAS**, **Outils** (Bêta Tool) | `http://192.168.1.20:8800` |
| **Bêta home** : le tableau de bord de la maison | `http://192.168.1.20:8800/home/` |
| Voir l'état détaillé et l'utilisation | `http://192.168.1.20:8800/tableau` |
| Tous les codes et commandes | `sudo /volume1/docker/beta/beta-nas/outils/fiche-api.sh` |
| Suivre l'API en direct | `sudo …/fiche-api.sh suivre` |
| Voir les journaux | `sudo …/fiche-api.sh logs` |
| Changer un réglage | `sudo …/fiche-api.sh regler CLE valeur` |
| Mettre à jour | Télécharge la nouvelle version (étape B), puis `sudo bash installer.sh` depuis son dossier. Tes réglages, comptes et données sont conservés. |

## Dépannage

| Problème | Solution |
|---|---|
| « Docker est introuvable » | Installe Docker depuis le Centre d'applications (étape A) |
| « Jeton Home Assistant non créé » | Ton compte HA existait déjà avec un autre mot de passe. Dans HA : Profil → Sécurité → Jetons d'accès longue durée → Créer, puis `sudo …/fiche-api.sh regler HA_TOKEN <jeton>` |
| Un service est rouge | `sudo …/fiche-api.sh logs`, ou `sudo docker logs <nom>` (beta, beta-whisper, beta-ollama…) |
| La tablette dit « Jeton refusé » | Rescanne le QR code (Réglages → Scanner le QR code du NAS) |
| « Hey Jarvis » ne se déclenche pas | Réglages de l'app → Sensibilité 0,3 ou 0,4. La barre de l'écran principal montre le score |
| Bêta ne te reconnaît jamais | Le prénom doit être identique dans l'app et dans `config.yaml`. Réenregistre ton visage. Sinon, essaie « Rotation caméra » = 90, 180 ou 270 |
| Les réponses sont lentes | Normal sur le N100 pour la discussion : ajoute l'IA cloud ou un PC puissant (étape J) |
| Aucune tuile dans Domotique | `sudo …/fiche-api.sh maison` : il dit combien d'appareils Bêta lit et pourquoi les pièces manquent. Le plus souvent : le compte du jeton `HA_TOKEN` n'est pas administrateur dans Home Assistant (Paramètres › Personnes › ton compte › Administrateur), puis crée un nouveau jeton et `regler HA_TOKEN` |
| Des invités utilisent ton Wi-Fi | À la maison, Bêta ne demande pas de jeton. Mets tes invités sur le **réseau invité** de ta box, ou exige le jeton partout : `sudo …/fiche-api.sh regler BETA_LOCAL_LIBRE non` |
