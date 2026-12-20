# Agents Audit – plateforme locale d'agents IA multilingues

Application autonome, locale et hors ligne, qui transcrit, traduit et analyse des enregistrements audio, des vidéos et des documents (arabe, français, anglais, Derja tunisien), puis verse ses résultats dans Audit-Book par API, rattachés à un client et une mission, dans l'onglet « À valider ».

État : phase 1 validée (analyse et plan) ; phase 2 (socle technique) en attente de l'accord sur les installations.

## Règles impératives

1. Transcription, normalisation, traduction et analyse sont des couches distinctes ; la transcription fidèle n'est jamais remplacée.
2. Aucun passage inaudible n'est inventé ; les incertitudes sont marquées.
3. Chaque constat cite son extrait, son horodatage et si possible son intervenant.
4. Rien n'entre dans un dossier Audit-Book sans validation humaine.
5. Aucun appel réseau sortant en fonctionnement courant ; aucun modèle téléchargé sans accord.

## Contenu

- `documentation/` : plan de phase 1.
- `config/modele-agent.yaml` : modèle standard de configuration d'un agent.
- `config/paquet-v1.schema.json` : format du paquet envoyé à Audit-Book (révision 1.1 : documents et pré-remplissage).
- `config/agent-A-documentaire.yaml`, `document_analysis/`, `knowledge_base/referentiel_pre_remplissage.yaml` : agent A documentaire, lecture OCR Tesseract et pré-remplissage client, mission, organisation, process, risques et tests (voir `document_analysis/README.md`).
- `tests/` : essais sur documents fictifs (`python -m pytest -q tests`).

Ce dépôt ne contient ni données de clients, ni enregistrements, ni modèles IA (voir `.gitignore`).
