# Plateforme d’agents IA multilingues – Phase 1 : analyse et plan

Dec 17, 2026 · @Wt

## Synthèse

Le projet est faisable sur votre poste, à condition de construire les agents comme un **service local séparé** de l’ERP et de les faire travailler **en file, un modèle lourd à la fois**. Audit-Book 2.14 possède déjà l’essentiel du socle : stockage des pièces par empreinte, file de traitements de fond, propositions à valider avec page et extrait, journal chaîné, versions, modèles Word et exports Excel. Les agents doivent s’y brancher plutôt que le dupliquer.

- **Ce qui est solide** : transcription français, anglais et arabe standard avec Whisper ; diarisation locale avec pyannote ; extraction vidéo avec FFmpeg ; OCR des images par le moteur Windows déjà utilisé par l’ERP.
- **Ce qui reste fragile** : le Derja. Le meilleur modèle public relevé affiche environ 15 % de mots erronés sur un banc de test, les modèles plus légers 30 % à 38 %. Une validation humaine reste obligatoire.
- **Le vrai goulot** : la puissance de calcul. Sans carte graphique NVIDIA, une réunion de deux heures demandera plusieurs heures de traitement complet (transcription, diarisation, traduction, compte rendu). Le modèle exact du processeur et de la carte graphique reste à confirmer.
- **Ce qui change par rapport à la proposition initiale** : FFmpeg n’est plus indispensable pour l’audio (Faster-Whisper l’embarque) mais reste utile pour la vidéo ; la diarisation demande un compte Hugging Face pour un premier téléchargement ; Whisper ne distingue pas le Derja de l’arabe standard, il faut une étape de détection propre.

**Recommandation** : valider ce plan, me communiquer le processeur et la carte graphique, puis lancer la phase 2 (socle technique et banc d’essai sur 3 à 5 enregistrements réels anonymisés) avant tout développement d’agent.

## Analyse de l’ERP existant

Audit-Book 2.14 (`C:\Users\Dell\Audit-Book`) est une application locale de dossiers d’audit, sans framework, conçue pour ne transmettre aucune donnée à l’extérieur. Constats tirés du code et de sa documentation (`docs/ARCHITECTURE.md`, `ETAT-DES-MODULES.md`, `PILOTAGE-MULTI-IA.md`, `multilingue/ARCHITECTURE-MULTILINGUE.md`), lus le 17/12/2026.

| Couche | Constat | Conséquence pour les agents |
| --- | --- | --- |
| Serveur | Python 3.12, `ThreadingHTTPServer` de la bibliothèque standard, port 8765 en local, HTTPS optionnel pour l’équipe | Les agents ne doivent pas alourdir ce serveur : PyTorch et les modèles vivront dans un processus séparé |
| Base | SQLite en mode WAL, 14 migrations numérotées dans `db.py`, instantané automatique avant chaque migration | Les tables des agents s’ajouteront par une migration 15, uniquement par ajouts |
| Fichiers | Stockage par empreinte SHA-256 (`donnees/pieces`), contrôle d’intégrité à chaque lecture | Les audios et vidéos y seront déposés tels quels : la source originale est garantie |
| Traitements longs | `fond.py` : table `travaux_fond`, 2 places simultanées, file unique pour les lectures de masse, reprise après arrêt | Base directe de la file des agents ; il faudra une place réservée « modèle lourd » |
| Lecture documentaire | `ocr.py` (OCR Windows, arabe et français, plusieurs lectures par page, cache), `interpretation.py` (règles, sans IA), `modules/lecture.py` | L’agent documentaire A existe déjà en grande partie, sans modèle de langage |
| Validation humaine | Tables `lectures` et `propositions` : chaque information porte sa page, son extrait, sa confiance et un statut Proposée, Acceptée ou Rejetée | Modèle exact de la règle « rien n’entre dans le dossier sans validation » |
| Traçabilité | Journal chaîné (empreinte de la ligne précédente), versions de chaque modification, droits par profil et par rôle dans la mission | Chaque exécution d’agent sera journalisée avec la version du modèle |
| Interface | JavaScript sans bibliothèque (`web/`, 18 fichiers), aucun `innerHTML` | Un écran « Réunions et enregistrements » s’ajoutera sur le même modèle |
| Livrables | 14 modèles Word (`modeles/DOC-01` à `DOC-14`, dont CR de réunion, lettre de contrôle interne), python-docx et openpyxl | Comptes rendus et tableaux des risques réutiliseront ces modèles |
| Multilingue | Conception validée mais non développée : table `terminologie` FR, EN, AR par domaine (audit, fiscalité…) | Le glossaire des agents (Derja, termes comptables) doit être cette même table |
| Tests | Scripts d’essai HTTP sur une instance de démonstration fictive (environ 425 contrôles), pas de tests unitaires | Chaque phase ajoutera son script d’essai et repassera la batterie complète |
| Versions du code | Dépôt Git local, sans dépôt distant ; `donnees/` et `pilotes/` exclus | Les agents seront développés sur une branche dédiée |

**Point d’attention.** `ETAT-DES-MODULES.md` prévoit déjà une « passerelle d’IA » avec trois principes : aucun accès direct d’un modèle à la base, extraits choisis par l’auditeur, journal de chaque requête. La plateforme d’agents doit être cette passerelle, et non un second système à côté.

**Contrainte d’installation.** L’installeur livre un Python 3.12 réduit (`python312._pth`) et l’ERP n’utilise que sept bibliothèques légères. Ajouter PyTorch (plus de 2 Go) à ce runtime alourdirait chaque mise à jour de l’ERP. D’où la recommandation d’un environnement Python distinct pour les agents.

## Composants réutilisables

Onze composants de l’ERP couvrent déjà une partie du besoin ; les agents doivent les appeler et non les réécrire.

| Composant existant | Fichier | Réemploi par les agents |
| --- | --- | --- |
| Stockage par empreinte | `stockage.py` | Dépôt des fichiers audio et vidéo originaux, preuve d’intégrité de la source |
| File de traitements de fond | `fond.py`, table `travaux_fond` | Lancement, avancement, reprise après arrêt des transcriptions et traductions |
| Moteur OCR | `ocr.py`, `outils_win/ocr_service.ps1` | Lecture des images extraites des vidéos (diapositives, tableaux affichés) |
| Lecture et classement | `modules/lecture.py`, `modules/a_valider.py` | Rattachement d’un enregistrement au client et à la mission, onglet « À valider » |
| Propositions à valider | tables `lectures`, `propositions` | Format des constats de l’agent d’analyse : valeur, extrait, horodatage, confiance, décision |
| Interprétation par règles | `interpretation.py` | Premier filtre déterministe (montants, dates, matricules) avant le modèle de langage |
| Preuves ciblées | `modules/preuves.py`, `modules/liens.py` | Lien d’un constat vers son extrait source et vers le test du programme |
| Incidences et programme | `modules/incidences.py`, `referentiel.json`, `normes.json` | Rattachement des risques relevés en réunion aux tests de la bibliothèque |
| Journal chaîné et versions | `db.py`, `versions.py` | Traçabilité de chaque exécution d’agent et de chaque correction humaine |
| Droits et rôles | `securite.py` | Qui peut lancer, corriger, valider une transcription ou une traduction |
| Modèles Word et Excel | `modeles/DOC-07`, `DOC-09`, `DOC-10`, `classeur.py` | Compte rendu, lettre de contrôle interne, synthèse, tableaux de risques |

À ne pas dupliquer : l’analyse documentaire (agent A) existe déjà. Elle gagnera un modèle de langage pour les tournures inhabituelles et pour l’arabe, mais pas un second moteur de lecture.

## Architecture des agents

Les agents vivent dans un service local séparé, appelé par la file de traitements de l’ERP ; ils ne lisent jamais la base directement et ne déposent que des propositions que l’auditeur accepte ou rejette.

*Diagram: Les agents tournent à côté de l’ERP et ne versent que des propositions (architecture cible · ERP, service d'agents, moteurs locaux)*

La chaîne garde trois sorties distinctes et horodatées, jamais fusionnées : **transcription fidèle** (langue parlée, Derja conservé), **traduction** (langue du livrable), **analyse** (constats liés à l’extrait source). La version normalisée du Derja est une quatrième couche, stockée à côté de la transcription fidèle et jamais à sa place.

**Modèle commun d’agent.** Chaque agent est décrit par un fichier de configuration unique : identité et mission, entrées acceptées, langues, outils, modèle et version exacte (empreinte), consignes, format de sortie JSON, contrôles qualité, gestion des erreurs, mode hors ligne. Ajouter un agent revient à ajouter un fichier et une fonction, sans toucher au reste.

**Pourquoi un service séparé** : l’ERP garde son runtime léger et son installeur actuel ; un plantage d’un modèle n’arrête pas Audit-Book ; les modèles se mettent à jour sans redistribuer l’ERP. Le lien se limite à un appel local (127.0.0.1) et aux tables ajoutées en phase 9.

## Agent autonome et liaison API avec l’ERP

Retenu le 17/12/2026 : l’agent est une application autonome, avec sa propre interface, qui envoie ses résultats à Audit-Book par une API, chaque envoi étant rattaché à un client et à une mission. Audit-Book n’est pas nécessaire pour transcrire, traduire ou analyser ; il l’est seulement pour verser les résultats au dossier.

**L’application d’agents (autonome)**

- Démarre seule sur le poste (raccourci « Agents Audit », `http://127.0.0.1:8770`), dans son propre environnement Python, avec sa propre base SQLite (`agents.db`) et son propre stockage par empreinte.
- Interface : dépôt d’un fichier audio, vidéo ou document ; choix des langues et de la langue du livrable ; suivi de la file ; relecture côte à côte de la transcription fidèle, de la version normalisée et de la traduction, avec lecture de l’audio au clic sur un segment ; correction humaine versionnée ; nommage des intervenants.
- Fonctionne Audit-Book arrêté : les envois en attente restent dans une file d’expédition et repartent au retour de l’ERP.

**La liaison avec Audit-Book (API)**

| Étape | Route côté Audit-Book (ajoutée en phase 9) | Contenu |
| --- | --- | --- |
| 1. Choisir le dossier | `GET /api/agents/missions` | Clients et missions que le titulaire du jeton peut voir (code, dénomination, exercice) |
| 2. Envoyer le traitement | `POST /api/agents/paquets` | Un « paquet » : client, mission, fichier source et son empreinte, transcription segmentée, traduction, constats avec extrait et horodatage, livrables Word et Excel, version des modèles |
| 3. Suivre la décision | `GET /api/agents/paquets/<id>` | Statut de chaque élément : Proposé, Accepté, Rejeté, avec le motif |

- **Rattachement** : le client et la mission sont choisis dans l’application d’agents à partir de la liste fournie par l’ERP, jamais saisis librement. L’ERP refuse un paquet dont la mission n’existe pas ou n’est pas accessible.
- **Entrée dans le dossier** : le paquet devient une lecture et des propositions dans l’onglet « À valider » de la mission. Rien n’est écrit dans les risques, les tests ou la fiche client sans la décision d’un auditeur habilité.
- **Sécurité** : jeton d’application créé dans Paramètres par l’administrateur, stocké sous forme d’empreinte, révocable, limité à ces trois routes et à l’adresse locale 127.0.0.1 ; chaque appel est inscrit au journal chaîné. Aucun accès direct de l’agent à la base de l’ERP.
- **Contrat versionné** : le format du paquet porte un numéro de version (`paquet v1`), décrit dans un schéma JSON et vérifié des deux côtés ; un paquet invalide est refusé en bloc, avec la liste des erreurs.
- **Idempotence** : un même paquet renvoyé deux fois (même empreinte) n’est versé qu’une fois.

**Effet sur le plan** : la phase 4 livre l’application autonome avec son interface et l’export du paquet en fichier ; la phase 9 ajoute les trois routes dans Audit-Book, le jeton d’application et l’import vers « À valider ». Entre les deux, un paquet exporté peut déjà être relu à la main.

## Logiciels et modèles

Six briques suffisent, toutes gratuites et sous licence permissive pour les choix retenus ; aucune n’est installée à ce stade. Versions vérifiées en ligne le 17/12/2026.

| Fonction | Choix recommandé | Licence | Taille approximative | Remarque |
| --- | --- | --- | --- | --- |
| Exécution des modèles de langage | [Ollama pour Windows](https://docs.ollama.com/windows) | MIT | 4 Go de binaires + modèles | Windows 10 22H2 minimum, API locale `localhost:11434`, dossier des modèles réglable (`OLLAMA_MODELS`) |
| Transcription FR, EN, AR | [Faster-Whisper 1.2.1](https://pypi.org/project/faster-whisper) avec Whisper large-v3 ou large-v3-turbo | MIT | 1,5 à 3 Go | Décodage audio intégré (PyAV), filtre de silence Silero, horodatage au mot |
| Transcription Derja (candidat 1) | [Whisperv3-tunisian-codeswitch](https://huggingface.co/oddadmix/Whisperv3-tunisian-codeswitch) | Non indiquée | environ 6 Go (F32) | WER 15,2 % sur le banc NADI 2026 (Derja mêlé de français) ; licence à clarifier avant tout usage |
| Transcription Derja (candidat 2) | [whisper-small-tunisian-derja-ct2](https://github.com/TheBiggyBang1/whisper-tn-ct2) | Apache-2.0 | moins de 0,5 Go | WER 30,4 %, CER 12 % ; rapide sur processeur ; format compatible Faster-Whisper |
| Diarisation (qui parle) | [pyannote speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) | CC-BY-4.0 | environ 0,1 Go + PyTorch (2 Go) | Accès conditionné : compte Hugging Face pour le premier téléchargement, puis fonctionnement hors ligne depuis un dossier local |
| Vidéo | FFmpeg (version officielle Windows) | LGPL/GPL | environ 0,1 Go | Extraction de la piste audio et des images à chaque changement de scène |
| Analyse, traduction, rédaction | Famille [Qwen3 ou Qwen3.5](https://cohorte.co/blog/ollama-models-list) via Ollama, taille 7 à 14 milliards de paramètres | Apache-2.0 | 5 à 10 Go | Multilingue AR, FR, EN ; un seul modèle chargé à la fois |
| Alternative à tester | Gemma 4 (e4b ou 12b) via Ollama | Apache-2.0 | 4,6 à 10 Go | Annoncé avec entrée audio et image : à comparer au banc, sans le retenir d’office |

Trois écarts avec la proposition initiale :

- **Whisper et Faster-Whisper** ne sont pas deux briques : Faster-Whisper exécute les mêmes modèles Whisper, plus vite et avec moins de mémoire. On n’installe que Faster-Whisper.
- **Mistral** : la gamme disponible sous Ollama (mistral 7b, ministral-3) est moins documentée en arabe que Qwen. Elle reste une seconde option pour le contrôle croisé de l’agent qualité.
- **Le Derja n’a pas de code langue dans Whisper**. Il est reconnu comme « arabe ». La distinction Derja, arabe standard et français se fera segment par segment, par le modèle de langage, et sera toujours marquée comme estimation.

> **⚠️ Analyse complémentaire — Source non fiabilisée.** Les scores Derja proviennent des fiches publiées par leurs auteurs, sur leurs propres jeux de test, souvent proches des données d’entraînement. Sur des réunions de cabinet (vocabulaire comptable, bruit, voix qui se chevauchent), il faut s’attendre à des taux d’erreur nettement supérieurs. Seul le banc d’essai de la phase 2, sur vos propres enregistrements, permettra de choisir.

## Limites matérielles

Les 32 Go de mémoire suffisent ; c’est la présence ou non d’une carte graphique NVIDIA qui fixe les délais. Le poste (Dell, Windows, i7, SSD 1 To) n’a pas pu être interrogé à distance : le modèle du processeur et de la carte graphique restent à confirmer.

**Données publiées.** Sur un Intel Core i7-12700K (8 fils), Faster-Whisper en modèle *small* int8 transcrit 13 minutes d’audio en 1 min 42 s, avec 1,5 Go de mémoire ([source](https://pypi.org/project/faster-whisper)). Le modèle Derja *small* int8 tourne à 0,89 fois le temps réel sur 4 fils ([source](https://github.com/TheBiggyBang1/whisper-tn-ct2)). Ollama exploite les cartes NVIDIA (pilote 551.61 ou plus) et AMD Radeon ; sans elles, tout passe par le processeur ([source](https://docs.ollama.com/windows)).

**Budget mémoire, en traitement séquentiel** (un modèle lourd chargé à la fois) :

| Élément | Mémoire vive |
| --- | --- |
| Windows, navigateur, Audit-Book | 6 à 8 Go |
| Transcription Whisper large-v3 int8 | 3 à 5 Go |
| Diarisation pyannote | 2 à 3 Go |
| Modèle de langage 8 milliards, quantifié 4 bits | 6 à 8 Go |
| Modèle de langage 14 milliards, quantifié 4 bits | 10 à 12 Go |

Deux modèles lourds ensemble restent possibles en mémoire, mais ralentiraient fortement le poste : la file d’attente imposera un seul traitement lourd à la fois.

> **⚠️ Analyse complémentaire — Source non fiabilisée.** Estimation par extrapolation, sans mesure sur votre poste, pour une réunion de 2 heures traitée uniquement sur le processeur d’un i7 portable récent :
>
> - transcription large-v3 : 2 à 4 heures (large-v3-turbo : 1 à 2 heures) ;
> - diarisation : 20 à 60 minutes ;
> - traduction intégrale par un modèle de 8 milliards (environ 25 000 mots) : 2 à 4 heures ;
> - compte rendu et analyse : 20 à 40 minutes.
>
> Soit une demi-journée à une nuit de calcul. Avec une carte NVIDIA de 8 Go ou plus, le total tomberait probablement sous une heure. Le banc d’essai de la phase 2 mesurera les durées réelles.

**Conséquences pour la conception** : traitement de nuit possible (file persistante, reprise après arrêt), découpage des longues réunions en blocs de 10 à 20 minutes, mise en veille de Windows à désactiver pendant un traitement, mode « rapide » (modèle *turbo* et modèle de langage léger) pour un premier jet.

## Plan par phases et tests d’acceptation

Le plan suit les dix phases de votre prompt maître ; chaque phase se termine par votre validation, et aucune ne touche l’ERP avant la phase 9. Les seuils chiffrés sont des propositions à ajuster après le banc de la phase 3.

| Phase | Contenu | Tests d’acceptation | Ce qui est demandé à votre accord |
| --- | --- | --- | --- |
| 1 | Analyse de l’ERP, architecture, logiciels, matériel, plan (ce document) | Document validé par vous | Validation du plan |
| 2 | Socle : dossier `ERP_AUDIT_AGENTS` (dépôt Git local), environnement Python distinct, installation d’Ollama, Faster-Whisper, FFmpeg, pyannote ; modèle standard de configuration d’agent (fichier YAML : mission, langues, outils, modèle et version, règles, format de sortie, contrôles, mode hors ligne) | Chaque outil répond hors ligne (câble réseau débranché) ; empreintes SHA-256 des modèles enregistrées ; Audit-Book démarre et passe sa batterie d’essais sans changement | Liste exacte des installations et téléchargements (environ 20 Go) ; création d’un compte Hugging Face pour pyannote |
| 3 | Banc d’essai et choix techniques : 10 extraits de 5 minutes (FR, AR, Derja, Derja-FR mêlés, EN), avec transcription de référence saisie par vous | Tableau mesuré par modèle : taux de mots erronés, durée, mémoire ; choix du modèle Derja et du modèle de langage justifié par les chiffres | Fourniture des extraits anonymisés et des références |
| 4 | Agent audio : détection des langues par segment, transcription fidèle horodatée, intervenants (Intervenant 1, 2…), passages incertains marqués `[inaudible]` ou `[incertain]`, version normalisée distincte et jamais substituée | Sur le banc : FR et EN ≤ 10 % d’erreurs, AR standard ≤ 15 %, Derja mesuré et affiché ; 0 passage inventé sur 3 extraits contenant du silence ou du bruit ; horodatage à ± 1 s ; réunion de 2 h traitée de bout en bout sans erreur ni dépassement mémoire | Validation des seuils |
| 5 | Tests des langues sur enregistrements réels (vos tests 1 à 5 et 7) : chevauchements, accents, bruit, noms propres ; glossaire Derja et comptable dans la table `terminologie` | Taux d’erreur mesurés par langue et rapport signé ; amorce du glossaire (au moins 200 termes) ; attribution des intervenants correcte sur au moins 85 % de la durée pour une réunion de 3 à 5 personnes | Relecture des transcriptions de contrôle |
| 6 | Agent traduction : intégrale, segment par segment, horodatages conservés, chiffres et noms propres vérifiés, expressions ambiguës signalées ; langue du livrable paramétrable par mission et par livrable | 100 % des montants, dates et noms propres identiques à la source (contrôle automatique) ; nombre de segments traduits = nombre de segments source ; relecture humaine de 50 segments AR→FR et FR→EN jugée fidèle à au moins 90 % | Relecture de l’échantillon |
| 7 | Agent vidéo : piste audio vers l’agent audio, images aux changements de scène, OCR par le moteur de l’ERP, alignement image-dialogue | Votre test 6 : texte des diapositives retrouvé à au moins 90 % ; aucun texte affiché attribué à un intervenant ; chaque image liée à son horodatage | — |
| 8 | Agents analyse métier, rédaction, contrôle qualité : constats en propositions à valider, chacun lié à un extrait, un horodatage et si possible un intervenant ; livrables Word et Excel depuis les modèles DOC-07, DOC-09, DOC-10 | 100 % des constats portent un extrait source vérifiable ; l’agent qualité rejette un jeu piégé (10 conclusions non justifiées, 10 chiffres altérés) à au moins 90 % ; livrables ouverts sans erreur dans Word et Excel | Relecture d’un compte rendu complet |
| 9 | Intégration dans Audit-Book sur une branche dédiée : migration 15 (tables par ajout), module `modules/agents.py`, écran « Réunions et enregistrements », droits, journal | Instantané avant migration ; batterie complète (environ 425 contrôles) au vert ; nouvel essai `essai_v16.py` ; aucun élément écrit dans un dossier sans validation d’un utilisateur habilité | Fusion dans la branche principale, nouvelle version de l’installeur |
| 10 | Tests hors ligne et non-régression (votre test 10), sauvegarde et restauration incluant les nouvelles tables | Parcours complet audio → traduction → compte rendu avec le réseau coupé ; aucune connexion sortante observée (pare-feu Windows en blocage) ; restauration d’une mission avec ses transcriptions | Recette finale |

**Ordre de priorité conservé** : l’agent audio passe en premier, comme vous le recommandez ; le projet pilote visé est une réunion de deux heures en français, arabe et Derja, transcrite, traduite et résumée en compte rendu.

## Phase 2 : installations à autoriser

La phase 2 demande environ 20 Go de téléchargements, une seule fois, puis tout fonctionne hors ligne. Rien n’est installé tant que vous n’avez pas coché cette liste ; l’ERP et son dossier ne sont pas touchés.

| # | Élément | Origine | Emplacement proposé | Taille approximative |
| --- | --- | --- | --- | --- |
| 1 | Dossier de développement `ERP_AUDIT_AGENTS`, clone du dépôt GitHub privé extrawad/erp-audit-agents | Créé sur le poste | `C:\Users\Dell\ERP_AUDIT_AGENTS` | négligeable |
| 2 | Environnement Python 3.12 distinct | `python -m venv` | `C:\Users\Dell\.venvs\agents` | 0,1 Go |
| 3 | Faster-Whisper 1.2.1 (avec CTranslate2, PyAV, détection de silence) | PyPI | environnement n° 2 | 0,3 Go |
| 4 | PyTorch version processeur et pyannote.audio 4 | PyPI | environnement n° 2 | 2 Go |
| 5 | python-docx, openpyxl, jsonschema | PyPI | environnement n° 2 | 0,1 Go |
| 6 | Ollama pour Windows | ollama.com | dossier utilisateur, modèles dans `C:\IA\modeles` | 4 Go |
| 7 | Modèle de langage Qwen3 8B (et 14B si le banc le justifie) | bibliothèque Ollama | `C:\IA\modeles` | 5 Go (+ 9 Go) |
| 8 | Whisper large-v3 et large-v3-turbo au format Faster-Whisper | Hugging Face | `C:\IA\modeles\whisper` | 4,5 Go |
| 9 | Modèle Derja whisper-small-tunisian-derja-ct2 | Hugging Face | `C:\IA\modeles\whisper` | 0,3 Go |
| 10 | Modèle Derja Whisperv3-tunisian-codeswitch, seulement si sa licence est clarifiée | Hugging Face | `C:\IA\modeles\whisper` | 6 Go |
| 11 | pyannote speaker-diarization-community-1 (compte Hugging Face à créer par vous, conditions à accepter) | Hugging Face | `C:\IA\modeles\pyannote` | 0,1 Go |
| 12 | FFmpeg, version Windows indiquée par ffmpeg.org | ffmpeg.org | `C:\IA\ffmpeg` | 0,1 Go |

**Déroulé** : les installations se font sur votre poste par une session de commande à distance que vous approuvez. Chaque fichier téléchargé voit son empreinte SHA-256 inscrite dans un registre des modèles. Le test d’acceptation se fait câble réseau débranché : chaque outil doit répondre, et Audit-Book doit passer sa batterie d’essais sans changement.

## Décisions attendues

Quatre réponses de votre part permettent de lancer la phase 2.

- [ ] Valider le plan et l’architecture en service séparé (recommandé) plutôt qu’une intégration directe dans le serveur de l’ERP.
- [ ] Indiquer le modèle exact du processeur et de la carte graphique (Gestionnaire des tâches, onglet Performance).
- [ ] Autoriser le compte Hugging Face pour télécharger une fois pyannote, ou choisir de se passer de la diarisation au départ.
- [ ] Confirmer que vous pouvez fournir 10 extraits réels anonymisés de 5 minutes, avec leur transcription de référence.

## Limites des travaux

- **Périmètre** : lecture de l’ERP en lecture seule (documentation, serveur, base, modules de lecture et de traitement). Le contenu de la base réelle, les dossiers pilotes et les données des clients n’ont pas été ouverts.
- **Matériel** : le poste n’a pas pu être interrogé ; les durées sont des estimations signalées comme telles.
- **Modèles** : scores et licences relevés sur les pages des auteurs au 17/12/2026 ; la licence du meilleur modèle Derja n’est pas indiquée et doit être clarifiée avant usage professionnel. Plusieurs jeux de données tunisiens sont sous licence non commerciale : ils ne seront pas utilisés pour entraîner un modèle du cabinet sans vérification.
- **Identité des intervenants** : la diarisation distingue des voix, elle ne les nomme pas. L’attribution d’un nom reste manuelle ou fondée sur des voix enregistrées avec l’accord des personnes.
- **Date** : l’analyse reflète l’état des sources à la date de la recherche ; les versions évoluent vite dans ce domaine.

## Sources

| Source | Organisme | Consultée | Fiabilité |
| --- | --- | --- | --- |
| Code et documentation d’Audit-Book 2.14 | Poste du cabinet | 17/12/2026 | Primaire |
| [Ollama pour Windows](https://docs.ollama.com/windows) | Ollama | 17/12/2026 | Primaire |
| [faster-whisper sur PyPI](https://pypi.org/project/faster-whisper) | SYSTRAN | 17/12/2026 | Primaire |
| [speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) | pyannote | 17/12/2026 | Primaire |
| [Whisperv3-tunisian-codeswitch](https://huggingface.co/oddadmix/Whisperv3-tunisian-codeswitch) | Auteur indépendant | 17/12/2026 | Secondaire (auto-déclaré) |
| [whisper-tn-ct2](https://github.com/TheBiggyBang1/whisper-tn-ct2) | Auteur indépendant | 17/12/2026 | Secondaire (auto-déclaré) |
| [Inventaire des ressources Derja](https://github.com/jjlalli/Tunisian-Derja-NLP-Resources) | Communauté | 17/12/2026 | Secondaire |
| [Liste des modèles Ollama](https://cohorte.co/blog/ollama-models-list) | Cohorte | 17/12/2026 | Secondaire |

Document à usage exclusif du cabinet ; il ne constitue pas un conseil engageant une responsabilité professionnelle.
