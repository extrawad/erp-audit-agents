"""Transcription locale et hors ligne d'un lot d'enregistrements, avec document Word à relire.

Usage : python audio/transcrire_lot.py --sortie DOSSIER fichier1.m4a [fichier2.m4a ...]

Deux étapes, chacune dans son propre processus (un seul modèle lourd en mémoire à la fois) :
  transcription  Whisper large-v3-turbo (ou large-v3 avec --modele), langue détectée au fil de l'enregistrement
  diarisation    pyannote community-1
Le modèle Derja est reporté : il ne tourne qu'avec l'option --derja, à titre d'essai.
Une étape déjà faite n'est pas refaite. Le contenu transcrit n'est jamais affiché à l'écran.
"""
import argparse
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

# Aucun appel sortant : modes hors ligne, mesures d'usage coupées, mandataire inexistant.
os.environ.update({
    "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
    "PYANNOTE_METRICS_ENABLED": "0", "OTEL_SDK_DISABLED": "true",
    "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9", "NO_PROXY": "",
    "PYTHONIOENCODING": "utf-8",
})

RACINE = Path(__file__).resolve().parent.parent
MODELES = {
    "turbo": "faster-whisper-large-v3-turbo-ct2",
    "large-v3": "faster-whisper-large-v3",
    "derja": "whisper-small-tunisian-derja-ct2",
    "diarisation": "speaker-diarization-community-1",
}
SEUIL_CONFIANCE = 0.6      # en dessous : segment marqué incertain
SEUIL_REPETITION = 2.4     # taux de compression au-delà duquel le texte est suspect (boucle)
TROU_INAUDIBLE = 1.5       # parole détectée mais non transcrite, en secondes
ARABE = re.compile(r"[؀-ۿݐ-ݿ]")
LATIN = re.compile(r"[A-Za-zÀ-ÿ]")
MOTS_EN = set("the and is are of to in for we you they this that it was with have will be not what on".split())
MOTS_FR = set("le la les et est de des du un une dans pour nous vous ils ce cette que qui pas avec il on je sur c d l".split())


def empreinte(chemin):
    with open(chemin, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pic_memoire_go():
    class Mem(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("defauts", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("pic", "ws", "a", "b", "c", "d", "page", "pic_page")]
    m = Mem()
    m.cb = ctypes.sizeof(m)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Mem), wintypes.DWORD]
    if not k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(m), m.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return round(m.pic / 1e9, 2)


def ecrire(chemin, donnees):
    temporaire = chemin.with_suffix(".tmp")
    temporaire.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporaire, chemin)


def lire(chemin):
    return json.loads(chemin.read_text(encoding="utf-8"))


def modele_verifie(etape):
    """Dossier du modèle, après contrôle de ses empreintes dans le registre."""
    registre = lire(RACINE / "config" / "registre-modeles.json")
    fiche = next(m for m in registre["modeles"] if m["nom"] == MODELES[etape])
    for f in fiche["fichiers"]:
        if empreinte(Path(fiche["dossier"]) / f["fichier"]) != f["sha256"]:
            raise SystemExit(f"Empreinte non conforme : {fiche['nom']} / {f['fichier']}")
    principal = max(fiche["fichiers"], key=lambda f: f["taille"])
    return fiche["dossier"], {"role": etape, "nom": fiche["nom"], "sha256": principal["sha256"]}


# --- Étapes de calcul -------------------------------------------------------

def etape_whisper(etape, travaux):
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio
    dossier, fiche = modele_verifie(etape)
    t = time.time()
    modele = WhisperModel(dossier, device="cpu", compute_type="int8", cpu_threads=10)
    chargement = time.time() - t
    options = {"language": "ar"} if etape == "derja" else {"multilingual": True}
    for source, dest in travaux:
        audio = decode_audio(str(source))
        t = time.time()
        segments, info = modele.transcribe(audio, beam_size=5, vad_filter=True, word_timestamps=True,
                                           condition_on_previous_text=False, **options)
        sortie = [{
            "debut": round(s.start, 2), "fin": round(s.end, 2), "texte": s.text.strip(),
            "logprob": s.avg_logprob, "silence": s.no_speech_prob, "compression": s.compression_ratio,
            "mots": [{"debut": m.start, "fin": m.end, "mot": m.word, "p": m.probability} for m in s.words or []],
        } for s in segments]
        ecrire(dest, {
            "modele": fiche, "duree_audio_s": round(len(audio) / 16000, 1), "parole_s": round(info.duration_after_vad, 1),
            "calcul_s": round(time.time() - t, 1), "chargement_s": round(chargement, 1), "pic_memoire_go": pic_memoire_go(),
            "langue": info.language, "langue_p": round(info.language_probability, 2),
            "langues": [(l, round(p, 2)) for l, p in (info.all_language_probs or [])[:4]], "segments": sortie})
        print(f"{etape} : {source.name} terminé en {time.time() - t:.0f} s", flush=True)


def etape_diarisation(etape, travaux):
    import torch
    from faster_whisper.audio import decode_audio
    from pyannote.audio import Pipeline
    dossier, fiche = modele_verifie(etape)
    t = time.time()
    chaine = Pipeline.from_pretrained(dossier)
    chargement = time.time() - t
    for source, dest in travaux:
        audio = decode_audio(str(source))
        t = time.time()
        r = chaine({"waveform": torch.from_numpy(audio)[None], "sample_rate": 16000})
        tours = [{"debut": round(s.start, 2), "fin": round(s.end, 2), "voix": v}
                 for s, _, v in r.exclusive_speaker_diarization.itertracks(yield_label=True)]
        ecrire(dest, {"modele": fiche, "calcul_s": round(time.time() - t, 1), "chargement_s": round(chargement, 1),
                      "pic_memoire_go": pic_memoire_go(), "tours": tours})
        print(f"{etape} : {source.name} terminé en {time.time() - t:.0f} s", flush=True)


# --- Fusion -----------------------------------------------------------------

def langue_estimee(texte):
    """Langue d'après l'écriture et les mots courants : elle ne distingue pas le Derja de l'arabe standard."""
    a, l = len(ARABE.findall(texte)), len(LATIN.findall(texte))
    if a + l == 0:
        return "inconnue"
    part = a / (a + l)
    if part >= 0.15:
        return "ar" if part > 0.85 else "mixte"
    mots = re.findall(r"[a-zà-ÿ]+", texte.lower())
    en, fr = (sum(m in liste for m in mots) for liste in (MOTS_EN, MOTS_FR))
    return "en" if en > fr else "fr"


def fusionner(turbo, derja, diar):
    ordre = {}
    for tour in diar["tours"]:
        ordre.setdefault(tour["voix"], f"I{len(ordre) + 1}")

    def intervenant(debut, fin):
        cumul = {}
        for tour in diar["tours"]:
            commun = min(fin, tour["fin"]) - max(debut, tour["debut"])
            if commun > 0:
                cumul[ordre[tour["voix"]]] = cumul.get(ordre[tour["voix"]], 0) + commun
        return max(cumul, key=cumul.get) if cumul else None

    lignes = []
    for s in turbo["segments"]:
        if not s["texte"]:
            continue
        confiance = sum(m["p"] for m in s["mots"]) / len(s["mots"]) if s["mots"] else 0.0
        if s["silence"] > 0.6 and s["logprob"] < -1:
            statut = "inaudible"
        elif confiance < SEUIL_CONFIANCE or s["compression"] > SEUIL_REPETITION:
            statut = "incertain"
        else:
            statut = "sur"
        texte = "[inaudible]" if statut == "inaudible" else s["texte"]
        lignes.append({"debut": s["debut"], "fin": s["fin"], "intervenant": intervenant(s["debut"], s["fin"]),
                       "langue": "inconnue" if statut == "inaudible" else langue_estimee(texte), "langue_estimee": True,
                       "texte": texte, "statut": statut, "confiance": round(confiance, 2), "origine": "parole",
                       "corrige_par": None})
    # Parole repérée par la diarisation mais absente de la transcription : signalée, jamais comblée.
    for tour in diar["tours"]:
        position = tour["debut"]
        voisins = sorted((l for l in lignes if l["fin"] > tour["debut"] and l["debut"] < tour["fin"]),
                         key=lambda l: l["debut"])
        trous = []
        for l in voisins:
            trous.append((position, l["debut"]))
            position = max(position, l["fin"])
        trous.append((position, tour["fin"]))
        for debut, fin in trous:
            if fin - debut >= TROU_INAUDIBLE:
                lignes.append({"debut": round(debut, 2), "fin": round(fin, 2), "intervenant": ordre[tour["voix"]],
                               "langue": "inconnue", "langue_estimee": True, "texte": "[inaudible]",
                               "statut": "inaudible", "confiance": 0.0, "origine": "parole", "corrige_par": None})
    lignes.sort(key=lambda l: (l["debut"], l["fin"]))
    for i, l in enumerate(lignes, 1):
        l["id"] = f"S{i}"
    # Chaque mot du modèle Derja rejoint la ligne la plus proche dans le temps.
    colonnes = {l["id"]: [] for l in lignes}
    for m in (m for s in (derja["segments"] if derja else []) for m in s["mots"]):
        milieu = (m["debut"] + m["fin"]) / 2
        if lignes:
            proche = min(lignes, key=lambda l: max(l["debut"] - milieu, milieu - l["fin"], 0))
            colonnes[proche["id"]].append(m["mot"])
    return lignes, {k: "".join(v).strip() for k, v in colonnes.items()}, sorted(set(ordre.values()), key=lambda c: int(c[1:]))


def mmss(s):
    return f"{int(s // 60):02d}:{int(s % 60):02d}"


def document_word(chemin, nom, modele, lignes, derja, intervenants):
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    d = Document()
    s = d.sections[0]
    s.orientation, s.page_width, s.page_height = WD_ORIENT.LANDSCAPE, Cm(29.7), Cm(21)
    s.left_margin = s.right_margin = s.top_margin = s.bottom_margin = Cm(1.5)
    d.styles["Normal"].font.name, d.styles["Normal"].font.size = "Calibri", Pt(10)
    d.add_heading(f"Transcription à relire : {nom}", 1)
    d.add_paragraph("Transcription automatique non validée. Écoutez l'enregistrement et saisissez le texte exact dans la "
                    "dernière colonne, dans la langue réellement parlée, sans traduire. Laissez [inaudible] si le passage "
                    "ne s'entend pas.")
    d.add_paragraph(f"Intervenants repérés automatiquement : {', '.join(intervenants) or 'aucun'}. Corrigez le code "
                    "dans la colonne Repère si la voix n'est pas la bonne. [incertain] signale une faible confiance du modèle.")

    def remplir(cellule, texte, gris=False, gras=False):
        p = cellule.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(texte)
        r.bold = gras
        if gris:
            r.font.color.rgb = RGBColor(0x80, 0x80, 0x80)
        if langue_estimee(texte) in ("ar", "mixte") and len(ARABE.findall(texte)) > len(LATIN.findall(texte)):
            p._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT  # « début de ligne », donc à droite en écriture arabe
            r._r.get_or_add_rPr().append(OxmlElement("w:rtl"))

    titres = ["Repère", f"Whisper {modele}", *(["Modèle Derja"] if derja else []), "Texte exact (à saisir)"]
    largeurs = [Cm(2.6)] + [Cm(24.1 / (len(titres) - 1))] * (len(titres) - 1)
    t = d.add_table(rows=1, cols=len(titres))
    t.style, t.autofit = "Table Grid", False
    for c, titre in zip(t.rows[0].cells, titres):
        remplir(c, titre, gras=True)
    entete = OxmlElement("w:tblHeader")
    entete.set(qn("w:val"), "true")
    t.rows[0]._tr.get_or_add_trPr().append(entete)
    for l in lignes:
        c = t.add_row().cells
        remplir(c[0], f"{l['id']}  {mmss(l['debut'])}-{mmss(l['fin'])}\n{l['intervenant'] or 'I ?'}")
        remplir(c[1], ("[incertain] " if l["statut"] == "incertain" else "") + l["texte"], gris=l["statut"] != "sur")
        if derja:
            remplir(c[2], derja[l["id"]])
    for ligne in t.rows:
        for c, w in zip(ligne.cells, largeurs):
            c.width = w
    d.save(chemin)


def assembler(source, dossier, modele="turbo", avec_derja=False):
    from jsonschema import Draft202012Validator
    etapes = [modele, *(["derja"] if avec_derja else []), "diarisation"]
    bruts = {e: lire(dossier / f"brut_{e}.json") for e in etapes}
    turbo, derja, diar = bruts[modele], bruts.get("derja"), bruts["diarisation"]
    lignes, colonne, intervenants = fusionner(turbo, derja, diar)
    schema = lire(RACINE / "config" / "paquet-v1.schema.json")["$defs"]["segment"]
    for l in lignes:
        Draft202012Validator(schema).validate(l)
    duree = turbo["duree_audio_s"]
    parole = sum(t["fin"] - t["debut"] for t in diar["tours"])
    compte = {k: sum(l["statut"] == k for l in lignes) for k in ("sur", "incertain", "inaudible")}
    langues = {}
    for l in lignes:
        langues[l["langue"]] = round(langues.get(l["langue"], 0) + l["fin"] - l["debut"], 1)
    mesures = {
        "duree_audio_s": duree, "parole_s": round(parole, 1), "segments": len(lignes), "statuts": compte,
        "part_incertain": round(compte["incertain"] / len(lignes), 2) if lignes else None,
        "confiance_moyenne": round(sum(l["confiance"] for l in lignes) / len(lignes), 2) if lignes else None,
        "langue_globale": [turbo["langue"], turbo["langue_p"]], "secondes_par_langue_estimee": langues,
        "mots": sum(len(s["mots"]) for s in turbo["segments"]),
        "repetitions": sum(s["compression"] > SEUIL_REPETITION for s in turbo["segments"]),
        "temps_par_intervenant_s": {},
        "etapes": {e: {"calcul_s": b["calcul_s"], "facteur": round(b["calcul_s"] / duree, 2),
                       "pic_memoire_go": b["pic_memoire_go"]} for e, b in bruts.items()},
    }
    for l in lignes:
        c = l["intervenant"] or "non attribué"
        mesures["temps_par_intervenant_s"][c] = round(mesures["temps_par_intervenant_s"].get(c, 0) + l["fin"] - l["debut"], 1)
    suffixe = f"{modele}{'+derja' if avec_derja else ''}"
    ecrire(dossier / f"transcription_{suffixe}.json", {
        "format": "transcription-locale-v1", "cree_le": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": {"nom": source.name, "sha256": empreinte(source), "type": "audio", "duree_s": duree},
        "modeles": [b["modele"] for b in bruts.values()],
        "intervenants": [{"code": c, "nom": None, "nomme_par": None} for c in intervenants],
        "transcription": lignes, **({"derja_par_segment": colonne} if avec_derja else {}), "mesures": mesures})
    word = dossier / f"{source.stem} - à relire ({suffixe}).docx"
    if not word.exists():      # ne jamais écraser un document que l'utilisateur a pu corriger
        document_word(word, source.stem, MODELES[modele].replace("faster-whisper-", "").replace("-ct2", ""),
                      lignes, colonne if avec_derja else None, intervenants)
    return mesures


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sortie", type=Path, required=True)
    p.add_argument("--modele", choices=("turbo", "large-v3"), default="turbo", help="large-v3 : plus lent")
    p.add_argument("--derja", action="store_true", help="ajoute le modèle Derja (reporté, à titre d'essai)")
    p.add_argument("--etape", choices=MODELES, help=argparse.SUPPRESS)
    p.add_argument("fichiers", nargs="+", type=Path)
    a = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.etape:
        travaux = [(f, a.sortie / f.stem / f"brut_{a.etape}.json") for f in a.fichiers]
        (etape_diarisation if a.etape == "diarisation" else etape_whisper)(a.etape, travaux)
        return
    for f in a.fichiers:
        if not f.is_file():
            raise SystemExit(f"Fichier introuvable : {f}")
        (a.sortie / f.stem).mkdir(parents=True, exist_ok=True)
    for etape in (a.modele, *(["derja"] if a.derja else []), "diarisation"):
        restant = [str(f) for f in a.fichiers if not (a.sortie / f.stem / f"brut_{etape}.json").exists()]
        if restant:
            subprocess.run([sys.executable, __file__, "--sortie", str(a.sortie), "--etape", etape, *restant], check=True)
    for f in a.fichiers:
        print(f.stem, json.dumps(assembler(f, a.sortie / f.stem, a.modele, a.derja), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
