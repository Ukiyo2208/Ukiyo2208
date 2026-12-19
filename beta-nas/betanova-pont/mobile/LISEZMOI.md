# Betanova Mobile : tes agents IA, sur l'iPhone ou sur ton NAS

> Nouveau nom : **Betanova Mobile**. Toutes les adresses et jetons (pont du NAS, IA du NAS, Paperless) se règlent maintenant dans la page **Connexions** (accueil, tout en bas), avec un bouton « Tester » pour chacun.

## Les agents
- Pour créer un agent, ouvre le menu en haut à gauche et touche « Créer un agent ». Tu lui donnes un nom et un prompt, et tu peux partir d'un des modèles proposés.
- Deux types de réponse :
  - **Discussion** : une conversation classique.
  - **Inventaire trié** : l'IA ne fait qu'extraire des lignes « quantité | désignation | type | charge ». C'est le code qui trie, additionne et range chaque désignation dans son onglet du rapport. Le rapport se copie en texte ou en CSV pour Excel ou Numbers.
- Chaque agent garde ses propres conversations.

## Mode Perso / Mode Pro
En haut de l'Accueil, un sélecteur **Perso | Pro** :
- **Perso** (par défaut) : seulement tes assistants perso et tes conversations récentes.
- **Pro** : tes assistants pro, plus les interventions **Électricité** et **Levage**, les **Demandes de devis** et les éléments récents du travail.
Chaque agent est rangé dans un espace (Perso ou Pro), que tu choisis quand tu le crées.

## Côté perso
- **Bibliothèque d'agents** : quand tu crées un agent, choisis un modèle (Cuisine, Courses, Sport, Traduction, Résumé, Devoirs, Voyage…). Tu peux aussi lui donner une icône et une couleur.
- **Mémoire** : chaque agent retient ce que tu lui dis de toi. Les souvenirs se voient, s'ajoutent et se suppriment dans la fiche de l'agent.
- **Mode voix** : touche le micro. Tu parles, l'agent répond à voix haute, puis t'écoute à nouveau. Si tu ne dis rien, le mode s'arrête. Il faut autoriser le micro et la reconnaissance vocale pour Safari.
- **Recherche** : dans le menu des agents, cherche un mot dans toutes tes conversations.
- **Sauvegarde** : dans Réglages, puis Sauvegarde, tu obtiens un fichier avec tout dedans, photos comprises. Enregistre-le dans Fichiers (iCloud Drive, ou ton NAS ajouté dans l'app Fichiers). « Restaurer » le recharge.
- **Verrouillage Touch ID** : dans Réglages, puis Verrouillage. Betanova se verrouille à l'ouverture et après 1 minute en arrière-plan. La clé est créée dans l'app Mots de passe de l'iPhone sous le nom « Betanova ». C'est un écran de confidentialité, pas un chiffrement des données.

## Scanner de documents (Perso)
Sur l'Accueil Perso, ouvre **Scanner**.
1. Touche **Scanner une page**, puis **Ajouter une page** autant de fois que nécessaire : toutes les pages forment un seul document tant que tu ne valides pas.
2. Chaque page est **recadrée et redressée automatiquement**, les ombres sont effacées et le papier blanchi. Trois rendus sont proposés : Document, Couleur et Noir et blanc. Si la feuille est mal repérée, tu ajustes les 4 coins à la main.
3. Le texte est lu sur le téléphone. Les **numéros de page** (« Page 3/9 », « 3 / 9 »…) servent à **remettre les pages dans l'ordre**, et un **titre est proposé** (type de document, émetteur, mois).
4. **Valider le document** : tu gardes le titre proposé ou tu écris le tien, puis tu l'envoies à **Paperless** ou tu enregistres le PDF.
5. Si tu as modifié le titre, Betanova te demande s'il doit **retenir ta préférence**. Par exemple : « Fiche de paie Bastien {mois} {année} » pour tous les bulletins de ce type. Tu retrouves et supprimes ces préférences dans Réglages, puis Scanner et Paperless.
Sans réseau, le document reste **en attente** et part quand tu touches « Envoyer les documents en attente ».
Conseil : pose la feuille sur une surface plutôt sombre, avec une lumière uniforme.

## Mail & Agenda (Perso, lecture seule)
Sur l'Accueil Perso, la carte **Mail & Agenda** ouvre deux vues :
- **Agenda** : les 14 prochains jours de tes calendriers iCloud et Outlook, classés par jour.
- **Mails** : tes boîtes Gmail et iCloud. Touche un mail pour le lire en entier.
Les données viennent du **pont installé sur ton NAS** (voir le paquet betanova-pont), par Tailscale. Rien n'est modifié dans tes boîtes : les mails restent « non lus ». Sans réseau, tu vois la dernière version chargée.
Pour le brancher : dans Réglages, ouvre **Mail & Agenda (NAS)**, renseigne l'adresse et le jeton du pont, puis touche « Tester la connexion ».

## Rendez-vous vers le Calendrier Apple
Demande par exemple « note un rendez-vous chez le dentiste jeudi à 14 h 30 ». La réponse affiche une carte **Ajouter au calendrier** : elle ouvre un fichier .ics, et iOS propose de l'ajouter à Calendrier, avec un rappel 30 minutes avant. Vérifie la date avant de valider : le petit modèle peut se tromper.
Les fichiers .ics que tu reçois par mail ou dans Fichiers s'ouvrent déjà de la même façon : il suffit de toucher le fichier.

## Questions rapides et conversations épinglées
- Sous la zone de saisie, des suggestions propres à chaque agent. Celles qui finissent par « : » se placent dans la saisie pour que tu les complètes ; les autres partent directement. Tu les modifies dans la fiche de l'agent.
- Pour épingler une conversation, touche l'épingle dans le menu des agents. Les conversations épinglées restent en haut et apparaissent sur l'Accueil.

## « Envoyer à Betanova » (menu Partager)
Dans l'app Raccourcis, crée un raccourci nommé « Envoyer à Betanova » :
1. Touche l'icône ⓘ, active **Afficher dans la feuille de partage** et choisis Texte, URL et Articles Safari.
2. Ajoute **Choisir dans le menu** avec les agents que tu veux, par exemple Résumé, Traduction et Perso.
3. Dans chaque choix, ajoute **Texte** avec le nom de l'agent.
4. Ajoute **Encoder en URL** avec l'Entrée du raccourci.
5. Ajoute **URL** : colle le lien « Envoyer à Betanova » depuis Réglages, puis Raccourcis Siri, et remplace [Agent] et [Entrée du raccourci] par les variables.
6. Ajoute **Ouvrir les URL**.
Ensuite, depuis Safari, Mail ou Notes, touche Partager, puis Envoyer à Betanova, et choisis l'agent : il répond tout seul.

## Brief du matin en notification (sans ouvrir Betanova)
Le brief se fait entièrement dans l'app Raccourcis, avec le modèle Apple Intelligence intégré à l'iPhone :
1. Va dans Raccourcis, puis Automatisation, puis **+**, puis **Heure de la journée** (par exemple 7 h 30, tous les jours), et choisis **Exécuter immédiatement**.
2. Ajoute **Obtenir les événements à venir** (ceux d'aujourd'hui) et **Obtenir la météo actuelle**.
3. Ajoute **Utiliser le modèle**, en choisissant **Sur l'appareil**, avec ce prompt : « Fais-moi un brief du matin en 3 phrases, en français, à partir de mon agenda et de la météo : [Événements] [Météo] ».
4. Ajoute **Afficher la notification** avec la Réponse du modèle.
Astuce : la galerie de Raccourcis contient déjà un modèle « Résumé matinal ». Tu peux partir de celui-là et remplacer la dernière action par « Afficher la notification ».

## Navigation (adaptée à l'iPhone Duo)
- **Téléphone plié** : il n'y a pas de barre en bas. L'écran **Accueil** regroupe l'assistant (avec tes agents), les interventions (Électricité, Levage), le commercial (Devis) et les éléments récents. Le bouton en haut à gauche ramène à l'Accueil.
- **Téléphone déplié** (ou iPad) : deux colonnes, avec la navigation à gauche en permanence et le contenu à droite. L'app bascule toute seule quand tu ouvres ou fermes le téléphone.

## Trois espaces séparés pour le travail
Chaque espace a ses propres visites, ses outils et son PDF :
- **Élec** : disjoncteurs lus sur photo et scans de texte. Il produit le *Rapport de vérification électrique*.
- **Levage** : essais en charge avec chrono, **inventaire dicté** (qui ouvre l'agent inventaire et le relie à la visite) et scans. Il produit le *Rapport levage*, avec l'inventaire trié.
- **Devis** : la prise d'infos pendant l'appel. Il produit la *Fiche de demande de devis* et le mail en brouillon.

## Détail des outils de visite
- **Essai en charge** : client, appareil, repère, CMU, type d'épreuve (avec une charge conseillée indicative), poids appliqué, mesure, **chrono** avec une durée visée (bip et vibration à la fin, écran maintenu allumé), photos de l'appareil avec la charge, résultat et observations.
- **Disjoncteur** : tu prends la photo, le texte est lu sur le téléphone (OCR) et les champs se remplissent tout seuls : marque, référence, courbe, calibre, pouvoir de coupure, pôles, différentiel, tension. **Vérifie toujours ce qui a été lu.**
- **Scan texte** : la photo d'un document devient du texte modifiable, que tu peux copier ou envoyer à un agent.
- **Rapport PDF** : essais, disjoncteurs, photos et, si tu veux, l'inventaire d'un agent. Tu peux le partager par mail ou AirDrop, ou l'enregistrer dans Fichiers.
- **Copier les essais / Copier les disjoncteurs** : à coller directement en tableau dans ton rapport Word ou Excel.

## Onglet Devis (pendant l'appel)
- Tu remplis le client, le contact, le SIRET et l'adresse.
- **Saisie rapide** : tu dictes par exemple « labo, deux coffrets, 600 m² », puis « 36 kVA », et les totaux (m², armoires et coffrets, kVA) s'additionnent. Un SIRET dicté remplit le champ SIRET.
- Tu indiques les rapports ou la vérification initiale, l'offre ponctuelle ou périodique (par exemple VGP annuelle), le Q18, et tu ajoutes des photos (site, schéma, armoire).
- Quand tu touches **« C'est bon, je valide »**, l'app signale ce qui manque, crée la fiche PDF et prépare le mail en brouillon avec la fiche et les photos. Tu relis, puis tu envoies. L'adresse de destination se règle dans les réglages.

## Avant de partir sans réseau
Dans les réglages, touche **« Préparer le scan et le PDF pour le hors-ligne »** une fois, en Wi-Fi.

## Économie de ressources (pensée pour le téléphone)
- Modèles proposés (du plus conseillé au plus léger) : **Qwen3-1.7B** (~2 Go, recommandé : bien plus malin que l'ancien Qwen2.5-1.5B pour la même taille), **Qwen3-4B** (~3,4 Go, le plus intelligent, pour les iPhone 15 Pro et plus récents, 8 Go de RAM ou plus), Llama-3.2-3B (~2,3 Go), puis les anciens Qwen2.5-1.5B, Llama-3.2-1B, Qwen2.5-3B et Qwen2.5-0.5B. Les Qwen3 répondent directement (leur « réflexion » est coupée pour aller vite).
- Pour encore plus d'intelligence, garde la source **Auto** : à la maison ou par Tailscale, c'est le modèle du NAS (Ollama) qui répond.
- La fenêtre de contexte est de 2 048 tokens (4 096 pour les Qwen3), les réponses de 400 tokens (700 pour les Qwen3), et seuls les 8 derniers messages sont envoyés. En mode inventaire, chaque dictée est traitée seule.
- Les prompts sont courts, avec un exemple, ce qui marche mieux avec les petits modèles.
- L'option « Économie d'énergie » libère le modèle de la mémoire après 2 minutes en arrière-plan.

## Sources d'IA
- **Auto** : utilise le NAS s'il répond en moins de 2 secondes, sinon le modèle du téléphone.
- **Téléphone** : fonctionne entièrement hors ligne. Il faut iOS 26 et un iPhone compatible WebGPU (iPhone 15 Pro ou plus récent d'après Apple).
- **NAS** : n'importe quelle API compatible OpenAI, par exemple Ollama (`/v1`), LM Studio ou llama.cpp.

### Brancher le NAS avec Tailscale
La page est en HTTPS, donc le NAS doit l'être aussi. Sur le NAS :
```
tailscale serve --bg 11434
```
L'adresse à mettre dans les réglages devient alors `https://nom-du-nas.ton-tailnet.ts.net/v1`, avec un modèle comme `qwen2.5:7b`.
Avec Ollama, autorise aussi l'origine de ta page : `OLLAMA_ORIGINS=https://ton-site.netlify.app`.

## Installer 100 % sur l'iPhone (sans hébergement)
1. Installe l'app gratuite **a-Shell mini** (App Store). Elle contient Python.
2. Dans l'app Fichiers, touche betanova-mobile.zip pour le décompresser, puis déplace le dossier **betanova-mobile** dans « Sur mon iPhone », puis « a-Shell mini ».
3. Ouvre a-Shell mini et tape `pickFolder`, choisis le dossier **betanova-mobile**, puis :
   ```
   bookmark betanova
   python3 serve.py
   ```
   (Ensuite, les fois suivantes : `jump betanova` puis `python3 serve.py`.) N’utilise pas `python3 -m http.server` : sur l’iPhone il plante quand a-Shell est mis en pause.
4. Ouvre Safari, va sur **http://localhost:8000**, touche Partager, puis « Sur l'écran d'accueil », et laisse « Ouvrir en tant qu'app web » activé.
5. Lance Betanova Mobile depuis l'écran d'accueil (iOS peut raccourcir le nom sous l’icône ; tu peux le modifier au moment d’« Ajouter à l’écran d’accueil »). En Wi-Fi, télécharge le modèle, puis touche Réglages et « Préparer le scan et le PDF pour le hors-ligne ».
6. C'est fini : tu peux fermer a-Shell. L'app est gardée en mémoire sur le téléphone et fonctionne sans serveur et sans réseau.

Pour une **mise à jour**, remplace le contenu du dossier (si tu avais l’ancien dossier « betanova », tu peux le supprimer : tes données ne sont pas dedans, elles restent dans Safari tant que tu gardes le port 8000), relance `jump betanova` puis `python3 serve.py` et ouvre l'app une fois.
Utilise toujours **le même port (8000)**, car tes données sont liées à cette adresse.
Pour les raccourcis Siri, les liens commencent par `webapp://localhost:8000/`.

## Mise en ligne et installation (autre option : hébergement)
1. Mets le dossier en ligne sur Netlify Drop (https://app.netlify.com/drop) ou sur GitHub Pages.
2. Ouvre l'adresse dans Safari, puis touche Partager et « Sur l'écran d'accueil ».
3. Au premier lancement, en Wi-Fi, touche « Télécharger et démarrer ». Ensuite, l'app fonctionne hors ligne.

## Raccourcis Siri (« Dis Siri, contrôle levage »)
L'app accepte des liens directs. Dans Betanova, va dans Réglages, puis « Raccourcis Siri » : tu y trouves les liens à copier.

**Créer « Contrôle levage » dans l'app Raccourcis :**
1. Touche +. Le nom du raccourci, par exemple « Contrôle levage », est la phrase à dire à Siri.
2. Ajoute **Demander une saisie** : « Quel client ? ». Fais de même pour l'appareil, la CMU, le poids et la durée en minutes (type Nombre pour ces trois derniers).
3. Ajoute **Démarrer le minuteur** et mets la variable Durée en minutes. C'est le minuteur de l'iPhone : il sonne même écran verrouillé.
4. Ajoute **URL** : colle le lien « Contrôle levage » et remplace [Client], [Appareil], etc. par les variables des étapes précédentes.
5. Ajoute **Ouvrir les URL**.

Résultat : Siri pose les questions, lance le minuteur, puis ouvre Betanova sur l'essai déjà rempli, avec le chrono de l'app démarré au même moment. Il ne te reste qu'à ajouter la mesure et les photos.

Fais la même chose pour « Contrôle élec », qui ouvre directement la fiche disjoncteur, et pour « Demande de devis ».

À savoir : le préfixe `webapp://` sert à ouvrir l'app installée sur l'écran d'accueil plutôt que Safari. Il fonctionne depuis iOS 26, mais Apple le documente peu. Si ça ouvre Safari, dis-le-moi.

## Fichiers
`index.html` (l'app), `sw.js` (le hors-ligne), `manifest.webmanifest` et les icônes.

## Mes fichiers (NAS)

Accueil (mode Perso) → Documents → **Mes fichiers** : tes dossiers du NAS, ouverture des PDF/photos/textes, « Ajouter un fichier ici ». Dans le scanner, « Enregistrer sur le NAS » ouvre le choix du dossier (avec « Nouveau dossier »). Quand tu enregistres une préférence de titre, Betanova retient aussi le dossier : la prochaine fiche de paie de Bastien te proposera directement le bon dossier. Il faut le pont en version 1.1 (voir son LISEZMOI).

## Mode sombre

Betanova est maintenant en sombre par défaut. Réglages → Apparence : Sombre, Clair, ou « Comme l’iPhone ».

## Météo
Carte en haut de l'accueil : température, ressenti, ciel, vent, prochaines heures et demain. Source : **Open-Meteo** (gratuit, sans compte, modèles de Météo-France inclus), actualisée toutes les 30 minutes ; touche la carte pour la mettre à jour. Position : celle du téléphone (si tu l'as autorisée), sinon la **Maison** de la Navigation. Les agents connaissent aussi la météo du moment.

## Agenda de l'iPhone (Exchange, Outlook pro, iCloud) sans mot de passe d'application
L'app Calendrier de l'iPhone a déjà tes comptes : un **raccourci** les envoie au pont toutes les heures (lecture seule). Le mode d'emploi pas à pas est dans **Connexions → Agenda de l'iPhone**, avec l'adresse et le jeton à copier. Résumé :
1. Raccourcis → + → **Rechercher des événements du calendrier** (prochains 60 jours, sans limite).
2. **Répéter avec chaque élément** → **Texte** : `Titre ;; Date de début ;; Date de fin ;; Journée entière ;; Lieu ;; Calendrier` (dates au format **ISO 8601**, heure incluse).
3. **Combiner le texte** (nouvelles lignes) → **Obtenir le contenu de l'URL** : `https://betanova-pont.xxxx.ts.net/api/agenda/iphone`, POST, en-tête `Authorization: Bearer <jeton du pont>`, corps « Fichier » = le texte combiné.
4. Automatisation → Heure de la journée → toutes les heures → Exécuter immédiatement.
Les événements apparaissent dans **Agenda** ici, et dans **Bêta Hub** (Agenda → Raccorder un agenda → « Calendrier de l'iPhone »). Si le raccourci ne tourne plus pendant 2 jours, l'agenda l'indique.
Pour **iCloud seul**, le plus simple reste le raccordement direct (mot de passe pour app créé sur account.apple.com) : il permet aussi d'ajouter des rendez-vous depuis Bêta Hub.

## Agenda et Mails

Ce sont maintenant deux entrées séparées sur l’accueil (section Organisation), toujours en lecture seule.

## Média : musique et radio

Accueil → Média → **Musique et radio**, trois onglets :
- **Ma musique** : ta bibliothèque du NAS (dossier « Musique » par défaut, modifiable dans Réglages → Pont du NAS). Range-la en Artiste / Album / morceaux ; une image `cover.jpg` ou `folder.jpg` dans le dossier de l’album sert de pochette. Tout lire, Aléatoire, morceau suivant automatique. Formats : MP3, AAC/M4A, FLAC, WAV, ALAC.
- **Radio** : FIP et ses déclinaisons, France Inter, Info, Culture, Musique, Mouv’, plus tes radios (« + Ajouter une radio », avec l’adresse du flux). Fonctionne dès que tu as du réseau, même sans le NAS.
- **YouTube** : ouvre YouTube Music dans le navigateur (avec recherche directe).

Le lecteur reste en bas de l’écran partout dans l’app, et se pilote depuis l’écran verrouillé et le Centre de contrôle. Il faut le pont en version 1.2.

## Podcasts, hors ligne, playlists, minuterie (Média)

- **Podcasts** : onglet Podcasts → cherche un nom (ou colle le lien RSS) → « S’abonner ». Un rond violet marque les nouveaux épisodes ; l’écoute reprend là où tu t’étais arrêté ; boutons −15 s / +30 s.
- **Hors ligne** : sur un titre ou un épisode, touche « ⋯ » → « Télécharger sur le téléphone ». Sur un album ou une playlist, le bouton ⬇ télécharge tout. La carte « Sur le téléphone » regroupe tout ce qui s’écoute sans réseau ni NAS.
- **Favoris et playlists** : « ⋯ » → « Ajouter aux favoris » ou « Ajouter à une playlist… » (tu peux en créer une, par exemple « Chantier »).
- **Minuterie de sommeil** : dans le lecteur en grand, la lune : 10 min à 1 h, ou « fin du titre ». Le son baisse doucement avant l’arrêt.
- **Siri** (Réglages → Raccourcis Siri) : « Lancer une radio », « Lancer une playlist », « Dernier épisode d’un podcast ». Si iOS bloque le démarrage automatique du son, Betanova ouvre le lecteur : touche ▶.

## Photos (Immich)

Accueil → Média → **Photos** : tes photos récentes, tes albums et tes favoris Immich, avec la visionneuse (glisse pour passer à la suivante) et « Partager ». Nécessite le pont en version 1.3 avec Immich configuré (voir son LISEZMOI).

## Connexion au NAS

L’accueil indique « NAS connecté » ou « NAS hors de portée ». Quand le NAS n’est pas joignable (Tailscale coupé, NAS éteint, pas de réseau), un bandeau le dit dans les écrans qui en dépendent, et ce qui marche quand même reste disponible : téléchargements, radios (avec du réseau), et tout ce qui est sur le téléphone.

## Au quotidien (marche sans réseau)

- **Notes** (accueil → Au quotidien) : liste de courses (écris ou dicte « pâtes, café et piles » → 3 articles) et notes libres. Tout est sur le téléphone ; dès que le NAS répond, c’est envoyé dans `Betanova/` sur le NAS (`Liste de courses.md`, `Notes.md`). Si tu modifies sur deux appareils, la modification la plus récente de chaque élément gagne.
- **Outils** : lecteur de QR codes et codes-barres (Wi-Fi avec mot de passe à copier, liens, contacts, codes produits ; ajoute une note pour retrouver un code), niveau à bulle (avec « régler le zéro »), boussole, sonomètre (valeur approximative, correction possible). La première fois, l’iPhone demande l’accès à l’appareil photo, au micro ou à « Mouvement et orientation ».
- **Dictée sur le téléphone** : Réglages → Dictée → « Télécharger la dictée sur le téléphone » (une fois, ~80 Mo, avec du réseau). Ensuite la voix ne quitte jamais l’iPhone. Sans réseau, Betanova bascule tout seul dessus. Micro dans les notes, la liste de courses et le mode voix.
- **Résumer / traduire** : dans Mes fichiers (PDF, texte, photo), dans le Scanner (après la lecture des pages) et dans une note. C’est l’IA du téléphone qui travaille : rien n’est envoyé. Le résultat peut être gardé dans tes notes.
- **Documents hors ligne** : dans Mes fichiers, ouvre un document → « Garder hors ligne ». Ils apparaissent en haut de Mes fichiers, et restent lisibles sans réseau ni NAS.
- **Albums hors ligne** : Photos → Albums → ouvre un album → « Garder cet album hors ligne » (photos en qualité écran, sans les vidéos).

## Navigation

Accueil → Sur la route → **Navigation** (ou **Ma voiture**).
- **Rechercher** une adresse ou un lieu (adresses officielles françaises de l’IGN, sinon OpenStreetMap). **Maison** et **Travail** se règlent d’un toucher ; ☆ sur un trajet récent l’ajoute aux favoris.
- **Itinéraire** : calculé par ton NAS (Valhalla), sinon par le serveur public OpenStreetMap. Jusqu’à 3 propositions, options « éviter les péages » et « éviter l’autoroute ».
- **Guidage** : voix en français, flèche et distance du prochain changement de direction, heure d’arrivée, vitesse, recalcul si tu sors du trajet. L’écran reste allumé. **Garde Betanova ouverte à l’écran** : écran verrouillé ou appli en arrière-plan, l’iPhone met la page en pause (GPS et voix compris). Pas de CarPlay.
- **⚡ Bornes** : toutes les bornes publiques (Base nationale IRVE), en vert s’il y a un point libre, orange si tout est occupé, rouge hors service, gris si l’opérateur ne publie pas l’état en direct. **Filtres** : opérateur(s) (Ionity, Tesla, Izivia…), puissance, prise, « libres maintenant ». Touche une borne pour le détail de chaque point et « Y aller ».
- **⛽ Carburant** : prix officiels (mis à jour toutes les 10 min) du carburant choisi, la moins chère en vert. Les données officielles ne donnent pas l’enseigne.
- **Ma voiture** : « J’ai garé ma voiture ici », puis une flèche et la distance pour la retrouver (même sans réseau), ou « Y aller à pied ».
- **Cartes hors ligne** : bouton « Hors ligne » avant de démarrer (garde la carte du trajet), ou « Garder la zone affichée ».
- **Siri** : lien « Aller à un favori » dans Réglages → Raccourcis Siri (par exemple « Dis Siri, rentre à la maison »).

Il faut le pont en version 1.5 et le dossier **betanova-carte** installé sur le NAS (voir leurs LISEZMOI).


## Connexions

Accueil → tout en bas → **Connexions** (ou Réglages → « Connexions »).
- **Pont du NAS** : adresse (`https://betanova-pont.xxxx.ts.net`) et jeton (`token` de config.json). « Tester » montre ce qui est branché : agenda, mails, fichiers, dossier de musique, Immich, itinéraires, carte, bornes, avec la raison quand quelque chose manque.
- **IA du NAS** : adresse compatible OpenAI (souvent en `/v1`), modèle (la liste des modèles installés apparaît après le test) et jeton facultatif.
- **Paperless-ngx** : adresse et jeton d’API.
- **Services publics** : adresses IGN, itinéraires et carte de secours, carburants, radios : rien à régler, « Tester » vérifie qu’ils répondent.
- **Autre appareil** : « Copier la configuration » sur ce téléphone, puis « Coller une configuration » sur l’iPad ou l’autre iPhone (contient tes jetons : garde-la pour toi).
