# Agent A documentaire : lecture OCR et pré-remplissage

Lit un document et propose, pour l'onglet « À valider » d'Audit-Book, les informations du
**client**, de la **mission**, de l'**organisation**, des **process** (cycles), des **risques** et
des **tests**. Chaque proposition cite le segment source (page, ligne), son extrait, sa confiance
et sa méthode ; rien n'est écrit dans le dossier sans décision d'un auditeur.

| Étape | Fichier | Rôle |
| --- | --- | --- |
| Lecture | `lecture_documents.py` | PDF (texte natif d'abord, OCR seulement pour les pages scannées ou illisibles), images, Word (texte, tableaux, images collées), Excel, texte |
| OCR | `moteur_ocr.py` | Tesseract 5.5.3 : redressement (OSD), mise à 300 dpi, contraste, seuillage d'Otsu, débruitage, plusieurs lectures et choix de la plus sûre, confiance par ligne |
| Contrôle arithmétique | `controle_arithmetique.py` | Bilan et état de résultat : chaque total recalculé par colonne, actif = capitaux propres + passifs ; écart en alerte, lignes « incertaines », correction suggérée (signe perdu, montant coupé) jamais appliquée. Excel non contrôlé |
| Pré-remplissage | `pre_remplissage.py` + `knowledge_base/referentiel_pre_remplissage.yaml` | Étiquettes FR/AR/EN (« Matricule fiscal : … », tableaux « étiquette, valeur »), formats contrôlés (matricule, montants, dates), conflits signalés ; cycles détectés par mots-clés, avec risques (assertion) et tests du référentiel ; phrases signalant un risque |
| Complément facultatif | `assistant_llm.py` | Modèle local Ollama pour les champs non trouvés ; rejet de toute valeur dont l'extrait n'est pas mot pour mot dans le segment cité |
| Paquet | `agent_documentaire.py` | Paquet v1 (révision 1.1) validé par `config/paquet-v1.schema.json`, empreinte SHA-256, modèles et langues OCR tracés |

Configuration : `config/agent-A-documentaire.yaml`. Installation : `INSTALLATION-OCR.md`.
