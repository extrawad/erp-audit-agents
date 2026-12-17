# Phase 2 : socle technique

Installation et essais réalisés le 17/12/2026 sur le poste du cabinet.

## Conclusion

Le socle est installé et fonctionne en local. Sur les premiers enregistrements réels, la transcription n'est pas utilisable sans relecture : 27 % seulement des segments dépassent le seuil de confiance du modèle.

**Décision du 17/12/2026 : le Derja est reporté.** La chaîne retient Whisper large-v3-turbo, avec large-v3 en option, et pyannote. Le modèle Derja reste sur le disque, désactivé. Les passages en Derja d'un enregistrement sont donc transcrits par Whisper, qui ne les distingue pas de l'arabe standard : ils doivent être relus ou saisis à la main.

Reste ouvert : l'essai câble réseau débranché et la mesure du taux d'erreur, qui suppose une transcription de référence.

## Matériel relevé

| Élément | Relevé |
| --- | --- |
| Processeur | Intel Core i7-1365U (13e génération), 10 cœurs, 12 fils |
| Carte graphique | Intel Iris Xe intégrée, pas de carte NVIDIA : calcul sur le processeur seul |
| Mémoire vive | 32 Go |
| Système | Windows 11 Professionnel, 10.0.26300, 64 bits |
| Espace libre sur C: | 443,6 Go avant, 424,6 Go après, soit environ 19 Go consommés |

## Installations

| Outil | Version | Emplacement | Contrôle |
| --- | --- | --- | --- |
| Python | 3.12.10 | `C:\Users\Dell\.venvs\agents` | environnement distinct de celui d'Audit-Book |
| Faster-Whisper | 1.2.1 (CTranslate2 4.9.3, PyAV 18.1.1) | environnement Python | `pip check` sans conflit |
| PyTorch, torchaudio | 2.16.0 et 2.11.1, version processeur | environnement Python | idem |
| pyannote.audio | 4.2.0 | environnement Python | idem |
| Ollama | 0.40.23 | dossier utilisateur | signature Ollama Inc. valide ; écoute sur 127.0.0.1:11434 seulement |
| FFmpeg | 9.0.2 essentials (gyan.dev) | `C:\IA\ffmpeg` | SHA-256 conforme à celui publié |
| Visual C++ Redistributable x64 | 14.44.35211 | Windows | signature Microsoft valide ; installé par l'utilisateur |

Les versions exactes des bibliothèques sont dans `requirements.lock`.

Réglages utilisateur modifiés : variable `OLLAMA_MODELS=C:\IA\modeles\ollama` et ajout du dossier `bin` de FFmpeg à la fin du PATH. L'ancien PATH est conservé dans `C:\IA\telechargements\PATH-utilisateur-avant.txt`. Un FFmpeg 9.0.2 installé par WinGet existait déjà sur le poste ; il n'a pas été modifié.

## Modèles

| Modèle | Usage | Licence | Taille |
| --- | --- | --- | --- |
| Systran/faster-whisper-large-v3 | transcription | MIT | 3,09 Go |
| deepdml/faster-whisper-large-v3-turbo-ct2 | transcription rapide | MIT | 1,62 Go |
| TheBiggyBang/whisper-small-tunisian-derja-ct2 | Derja : **reporté**, désactivé | Apache-2.0 | 0,25 Go |
| pyannote/speaker-diarization-community-1 | séparation des intervenants | CC-BY-4.0 | 0,03 Go |
| qwen3:8b (Ollama) | traduction et analyse | Apache-2.0 | 5,23 Go |

Les révisions et empreintes SHA-256 sont dans `config/registre-modeles.json`. Aucun écart avec les empreintes publiées par Hugging Face (fichiers volumineux) et Ollama. Le script `live_asr.py` joint au modèle Derja n'a pas été téléchargé. Whisperv3-tunisian-codeswitch n'a pas été téléchargé, faute de licence clarifiée.

## Essais

Les bibliothèques Hugging Face étaient en mode hors ligne (`HF_HUB_OFFLINE=1`), mais le poste restait connecté au réseau.

| Essai | Résultat | Durée |
| --- | --- | --- |
| large-v3-turbo, int8, français, audio de 12,7 s | texte exact (nombre écrit en chiffres) | chargement 4,0 s, transcription 8,0 s (0,63 fois la durée de l'audio) |
| Modèle Derja, int8, même audio français | transcription lisible, quelques fautes d'accord | chargement 0,5 s, transcription 3,2 s (0,25 fois) |
| pyannote, une voix, 12,7 s | un intervenant, correct | 3,0 s |
| pyannote, deux voix de synthèse, 21,8 s | **un seul intervenant trouvé au lieu de deux** | 9,0 s |
| qwen3:8b, traduction FR vers AR, via l'API locale d'Ollama | montant et date exacts, terme métier erroné | 5,5 à 5,8 jetons par seconde, chargement 8,6 s |
| `ffmpeg -version` | 9.0.2 | immédiat |

Mémoire : pic de 2,0 Go pour le processus Whisper, 5,9 Go pour qwen3:8b. Whisper large-v3 (non turbo) est téléchargé et contrôlé, mais n'a pas été essayé.

### Premiers enregistrements réels

Cinq enregistrements, 29 minutes au total, traités sur le poste par `audio/transcrire_lot.py`. Ni les audios ni les textes ne sont dans ce dépôt.

| Mesure | Résultat |
| --- | --- |
| Segments produits par large-v3-turbo | 696 : 27 % sûrs, 67 % incertains, 7 % inaudibles (arrondis) |
| Vitesse, transcription large-v3-turbo | environ 0,8 fois la durée de l'audio |
| Vitesse, séparation des intervenants | environ 1 fois |
| **Chaîne retenue, sans Derja** | **environ 1,8 fois, soit 3 h 30 à 4 h pour une réunion de 2 heures** |
| Avec le modèle Derja (reporté) | environ 2,7 fois |
| Mémoire | 2,0 Go pour Whisper, 2,5 Go pour pyannote |

Les vitesses viennent de l'enregistrement le moins perturbé par la mise en veille (6 min 38). Une extrapolation à 2 heures reste à confirmer.

Points à retenir pour la phase 3 :

- **Confiance n'est pas exactitude.** Le taux d'erreur réel ne sera connu qu'avec une transcription de référence.
- **Nombre d'intervenants à vérifier.** Quatre à six voix trouvées selon les enregistrements, dont certaines très brèves ; à l'inverse, deux voix de synthèse ont été confondues.
- **Whisper large-v3 reste à comparer** à large-v3-turbo sur les mêmes passages.
- **Terminologie.** « Commissaire aux comptes » a été mal traduit par qwen3:8b, et de deux façons différentes. Le glossaire prévu au plan et une relecture humaine sont nécessaires.
- **Mise en veille.** Elle suspend les calculs. Le poste doit rester branché et ouvert pendant un traitement.

## Anomalies rencontrées

1. **PyTorch ne démarrait pas** : `msvcp140_atomic_wait.dll` manquait, le composant Visual C++ du poste datant de la version 14.24. Corrigé par la version 14.44. L'installeur signale qu'un redémarrage de Windows est requis.
2. **Faster-Whisper 1.2.1 incompatible avec PyAV 19.1.0** (`unexpected keyword argument 'metadata_errors'`). Corrigé en revenant à PyAV 18.1.1. Ne pas mettre PyAV à jour sans nouvel essai.

## Confidentialité

- pyannote.audio comporte une mesure d'usage ; elle a été désactivée pendant les essais de diarisation par `PYANNOTE_METRICS_ENABLED=0`. Les agents devront toujours fixer cette variable, ainsi que `HF_HUB_OFFLINE=1`.
- La clé Hugging Face de l'utilisateur est enregistrée dans son profil Windows, hors du dépôt. Elle n'est plus utile une fois pyannote téléchargé et peut être révoquée.
- Aucune donnée client n'a été utilisée.

## Fonctionnement hors ligne

Pendant le traitement des enregistrements réels, aucune connexion sortante de Python ni d'Ollama n'a été relevée de 17 h 30 à 18 h 25. Le relevé de la première partie du traitement a été perdu. Le pare-feu n'a pas été modifié.

## Audit-Book

Aucune écriture dans `C:\Users\Dell\Audit-Book`. `git status` y est identique avant et après (branche `v2.14`, commit `7faaaff`). Ce contrôle ne couvre pas les dossiers exclus de Git (`donnees`, `pilotes`), qui n'ont été ni lus ni modifiés.

La batterie d'essais a été passée après redémarrage sur une copie du code, avec une base de démonstration séparée : 892 contrôles réussis. L'essai v4 exige une base neuve ; il a échoué sur une base déjà utilisée, puis réussi (48 sur 48) sur une base neuve. La partie facultative de l'essai v7 et le contrôle de navigation (navigateur) n'ont pas été lancés.

## Reste à faire

- [x] Redémarrer Windows.
- [x] Passer la batterie d'essais d'Audit-Book sur une démonstration.
- [ ] Refaire les essais câble réseau débranché.
- [ ] Relire deux extraits pour mesurer le taux d'erreur et comparer large-v3 à large-v3-turbo.
- [ ] Derja : reprendre quand une méthode d'intégration sera retenue.
