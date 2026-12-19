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

## Modèles « best » pour relire les lignes difficiles

Dossier `C:\IA\modeles\tesseract` (réglage `outils.ocr.tessdata_lignes`), fichiers du dépôt officiel
`tesseract-ocr/tessdata_best`, commit `e12c65a915945e4c28e237a9b52bc4a8f39a0cec`. Empreintes SHA-256 :

- `ara` : `ab9d157d8e38ca00e7e39c7d5363a5239e053f5b0dbdb3167dde9d8124335896`
- `fra` : `907743d98915c91a3906dfbf6e48b97598346698fe53aaa797e1a064ffcac913`
- `eng` : `8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba`

Les pages sont lues avec les modèles « fast » : sur les tableaux de montants, « best » n'était pas
meilleur et prenait plus de temps. « best » sert à relire une à une les lignes peu sûres ou sautées.
Si le dossier manque, l'agent le signale et utilise les modèles de l'installation.

## Dépendances Python de l'agent

`pip install -r requirements-document.txt` dans l'environnement distinct des agents
(`C:\Users\Dell\.venvs\agents`, phase 2).

## Essai

```
python -m pytest -q tests
python -m document_analysis.agent_documentaire chemin\vers\document.pdf --client-id 1 --mission-id 1 --sortie paquet.json
```
