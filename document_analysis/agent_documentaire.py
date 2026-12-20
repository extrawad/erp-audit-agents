"""Agent A documentaire : lecture (texte natif + OCR Tesseract) et pré-remplissage,
produit un paquet v1 à verser dans l'onglet « À valider » d'Audit-Book.

Usage :
    python -m document_analysis.agent_documentaire FICHIER --client-id 12 --mission-id 34 \
        [--sortie paquet.json] [--config config/agent-A-documentaire.yaml] [--sans-ocr]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .controle_arithmetique import controler
from .lecture_documents import LecteurDocuments, sha256_fichier
from .moteur_ocr import MoteurTesseract, TesseractIntrouvable
from .pre_remplissage import PreRemplisseur, charger_referentiel

RACINE = Path(__file__).resolve().parent.parent
CONFIG_DEFAUT = RACINE / "config" / "agent-A-documentaire.yaml"
SCHEMA = RACINE / "config" / "paquet-v1.schema.json"


def charger_config(chemin=None) -> dict:
    with open(chemin or CONFIG_DEFAUT, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _dossier_tessdata(moteur: MoteurTesseract, dossier: str | None) -> Path | None:
    candidats = [dossier, Path(moteur.cmd).parent / "tessdata",
                 *sorted(Path("/usr/share/tesseract-ocr").glob("*/tessdata"))]
    for c in candidats:
        if c and Path(c).is_dir():
            return Path(c)
    return None


def modeles_utilises(moteur: MoteurTesseract | None, ref_chemin: Path) -> list[dict]:
    res = [{"role": "referentiel_pre_remplissage", "nom": ref_chemin.name, "sha256": sha256_fichier(ref_chemin)}]
    if moteur:
        res.append({"role": "ocr_moteur", "nom": moteur.version(), "sha256": sha256_fichier(Path(moteur.cmd))})
        usages = [("ocr_langue", moteur.tessdata)]
        if moteur.tessdata_lignes != moteur.tessdata:
            usages.append(("ocr_relecture_ligne", moteur.tessdata_lignes))
        for role, choisi in usages:
            dossier = _dossier_tessdata(moteur, choisi)
            for langue in moteur.langues.split("+"):
                f = dossier / f"{langue}.traineddata" if dossier else None
                res.append({"role": f"{role}_{langue}", "nom": f"{langue}.traineddata",
                            "sha256": sha256_fichier(f) if f and f.is_file() else "introuvable"})
    return res


def construire_paquet(chemin: str | Path, client_id: int, mission_id: int, config: dict | None = None,
                      ocr: bool = True) -> dict:
    config = config or charger_config()
    o = config["outils"]["ocr"]
    moteur = None
    alertes = []
    if ocr and o.get("actif", True):
        try:
            relecture = o.get("tessdata_lignes")
            if relecture and not all((Path(relecture) / f"{l}.traineddata").is_file() for l in o["langues"]):
                alertes.append(f"Modèles de relecture absents de {relecture} : modèles de l'installation utilisés.")
                relecture = None
            moteur = MoteurTesseract(langues="+".join(o["langues"]), chemin=o.get("chemin"),
                                     tessdata=o.get("tessdata"), delai_s=o.get("delai_page_s", 120),
                                     tessdata_lignes=relecture)
            manquantes = set(o["langues"]) - set(moteur.langues_installees())
            if manquantes:
                alertes.append(f"Langues OCR non installées : {', '.join(sorted(manquantes))}")
                moteur.langues = "+".join(l for l in o["langues"] if l not in manquantes) or "eng"
        except TesseractIntrouvable as e:
            alertes.append(str(e))

    lecteur = LecteurDocuments(moteur, multi_lectures=o.get("multi_lectures", True),
                               dpi_rendu=o.get("dpi_rendu", 300),
                               seuil_incertain=config["controle_qualite"]["seuil_confiance_segment"])
    doc = lecteur.lire(chemin)
    arithmetique = controler(doc)      # écarts ajoutés aux alertes, lignes en cause « incertaines »
    alertes += doc.alertes

    ref_chemin = RACINE / config["pre_remplissage"]["referentiel"]
    pr = PreRemplisseur(charger_referentiel(ref_chemin))
    propositions = pr.proposer(doc)

    llm = config["outils"].get("modele_langage", {})
    if llm.get("actif"):
        from .assistant_llm import proposer_par_llm
        trouves = {(p["domaine"], p["champ"]) for p in propositions}
        manquants = [(d, c) for d, champs in pr.ref["champs"].items() for c in champs if (d, c) not in trouves]
        try:
            ajouts, rejets = proposer_par_llm(doc, manquants, llm["nom"], llm.get("url", "http://127.0.0.1:11434"))
            propositions += ajouts
            alertes += [f"Modèle de langage : {r}" for r in rejets]
        except Exception as e:  # le modèle est un complément : son échec n'arrête pas l'agent
            alertes.append(f"Modèle de langage indisponible : {e}")

    seuil = config["pre_remplissage"].get("confiance_min", 0.2)
    propositions = [p for p in propositions if p["confiance"] >= seuil]

    segments = [s.pour_paquet() for s in doc.segments]
    nb_ocr = sum(1 for s in doc.segments if s.origine == "ocr")
    nb_incertains = sum(1 for s in doc.segments if s.statut == "incertain")
    paquet = {
        "format": "paquet-v1",
        "cree_le": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "client_id": int(client_id),
        "mission_id": int(mission_id),
        "source": {"nom": doc.nom, "sha256": doc.sha256, "type": "document", "duree_s": None,
                   "pages": doc.pages, "type_mime": doc.type_mime},
        "modeles": modeles_utilises(moteur, ref_chemin),
        "transcription": segments,
        "pre_remplissage": propositions,
        "qualite": {
            "agent": f"{config['identite']['code']} {config['identite']['version']}",
            "segments": len(segments), "segments_ocr": nb_ocr, "segments_incertains": nb_incertains,
            "propositions": len(propositions),
            "controles": {"chaque_proposition_a_une_source": all(p["sources"] for p in propositions),
                          **arithmetique},
            "alertes": alertes,
        },
    }
    paquet["id"] = empreinte_paquet(paquet)
    return paquet


def empreinte_paquet(paquet: dict) -> str:
    sans_id = {k: v for k, v in paquet.items() if k != "id"}
    canon = json.dumps(sans_id, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def valider_paquet(paquet: dict) -> list[str]:
    import jsonschema
    with open(SCHEMA, encoding="utf-8") as f:
        schema = json.load(f)
    v = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    return [f"{'/'.join(map(str, e.path))} : {e.message}" for e in v.iter_errors(paquet)]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Agent A documentaire : lecture OCR et pré-remplissage")
    ap.add_argument("fichier")
    ap.add_argument("--client-id", type=int, required=True)
    ap.add_argument("--mission-id", type=int, required=True)
    ap.add_argument("--sortie")
    ap.add_argument("--config")
    ap.add_argument("--sans-ocr", action="store_true")
    a = ap.parse_args(argv)
    paquet = construire_paquet(a.fichier, a.client_id, a.mission_id, charger_config(a.config), ocr=not a.sans_ocr)
    erreurs = valider_paquet(paquet)
    if erreurs:
        print("Paquet invalide :\n- " + "\n- ".join(erreurs), file=sys.stderr)
        return 2
    texte = json.dumps(paquet, ensure_ascii=False, indent=2)
    if a.sortie:
        Path(a.sortie).write_text(texte, encoding="utf-8")
        q = paquet["qualite"]
        print(f"{a.sortie} : {q['segments']} segments ({q['segments_ocr']} par OCR, "
              f"{q['segments_incertains']} incertains), {q['propositions']} propositions.")
        for al in q["alertes"]:
            print(f"  ! {al}")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(texte)
    return 0


if __name__ == "__main__":
    sys.exit(main())
