# OCR Tesseract : installation et vérification

## Ce qui est en place sur le poste (vérifié le 19/12/2026)

- Tesseract OCR 5.5.3 (version Windows 64 bits de l'Université de Mannheim) installé dans
  `C:\Program Files\Tesseract-OCR`.
- Installeur `tesseract-ocr-w64-setup-5.5.3.20260724.exe` : signature Authenticode valide
  (Universität Mannheim, autorité GEANT Code Signing CA 4) ; empreinte SHA-256
  `bee9e3434bd94fd65387d9be28cd467a41f61b1275383b55b0f59a1331270ae4`, identique à celle publiée
  pour la version officielle (paquet Chocolatey `tesseract` 5.5.3.20260724, téléchargement GitHub tesseract-ocr).
- Langues présentes dans `tessdata` : `fra`, `ara`, `eng` et `osd` (détection d'orientation), soit
  tout ce que l'agent A demande. Ce sont les modèles « fast » livrés par l'installeur.

## Comment l'agent trouve Tesseract

Dans l'ordre : `outils.ocr.chemin` dans `config/agent-A-documentaire.yaml`, la variable
`TESSERACT_CMD`, le `PATH`, puis `C:\Program Files\Tesseract-OCR\tesseract.exe`. Aucune
bibliothèque intermédiaire (pytesseract) n'est nécessaire : l'agent appelle l'exécutable et lit
sa sortie TSV (mot, position, confiance). Tesseract ne fait aucun appel réseau.

## Amélioration facultative de la précision

Les modèles « best » (dépôt officiel `tesseract-ocr/tessdata_best`) sont plus précis, surtout en
arabe, mais 3 à 10 fois plus lents. Pour les essayer sans toucher à l'installation : copier
`fra`, `ara`, `eng` `.traineddata` best dans `C:\IA\modeles\tesseract`, puis renseigner
`tessdata: C:\IA\modeles\tesseract` (ou `TESSDATA_PREFIX`). Leur empreinte est inscrite dans
chaque paquet (champ `modeles`).

## Dépendances Python de l'agent

`pip install -r requirements-document.txt` dans l'environnement distinct des agents
(`C:\Users\Dell\.venvs\agents`, phase 2).

## Essai

```
python -m pytest -q tests
python -m document_analysis.agent_documentaire chemin\vers\document.pdf --client-id 1 --mission-id 1 --sortie paquet.json
```
