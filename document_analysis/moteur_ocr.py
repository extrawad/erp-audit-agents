"""Moteur OCR Tesseract pour l'agent documentaire A.

Appelle l'exécutable Tesseract installé sur le poste (aucune bibliothèque réseau,
aucun téléchargement). Tesseract n'est utilisé que pour les pages sans couche texte
exploitable (scans, photos, PDF image) : le texte natif d'un PDF ou d'un Word est
toujours préféré, car il est exact.

Amélioration de lecture par rapport à une lecture simple :
1. Prétraitement de l'image : niveaux de gris, mise à l'échelle vers 300 dpi,
   contraste automatique, seuillage d'Otsu, réduction du bruit.
2. Redressement : orientation détectée par Tesseract (OSD) puis rotation.
3. Plusieurs lectures (image brute et image prétraitée, deux modes de mise en page)
   et conservation de la meilleure selon la confiance moyenne des mots.
4. Résultat par ligne avec la confiance de Tesseract : en dessous du seuil, la ligne
   est marquée « incertain » ; rien n'est corrigé ou complété par le moteur.
"""
from __future__ import annotations

import csv
import io
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

# Emplacements Windows habituels de l'installeur UB Mannheim, puis le PATH.
CHEMINS_WINDOWS = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    r"C:\IA\tesseract\tesseract.exe",
)

DPI_CIBLE = 300


class TesseractIntrouvable(RuntimeError):
    pass


@dataclass
class LigneOCR:
    texte: str
    confiance: float          # 0 à 1
    bbox: tuple[int, int, int, int]  # x, y, largeur, hauteur (pixels de l'image lue)


@dataclass
class PageOCR:
    lignes: list[LigneOCR] = field(default_factory=list)
    confiance_moyenne: float = 0.0
    variante: str = ""         # quelle lecture a été retenue
    rotation: int = 0

    @property
    def texte(self) -> str:
        return "\n".join(l.texte for l in self.lignes)


def trouver_tesseract(chemin: str | None = None) -> str:
    """Retourne le chemin de tesseract.exe ; la variable TESSERACT_CMD l'emporte."""
    candidats = [chemin, os.environ.get("TESSERACT_CMD"), shutil.which("tesseract"), *CHEMINS_WINDOWS]
    for c in candidats:
        if c and Path(c).is_file():
            return str(c)
    raise TesseractIntrouvable(
        "Tesseract n'est pas installé ou introuvable. Installer tesseract-ocr-w64-setup-5.5.3 "
        "(voir document_analysis/INSTALLATION-OCR.md) ou renseigner TESSERACT_CMD."
    )


class MoteurTesseract:
    def __init__(self, langues: str = "fra+ara+eng", chemin: str | None = None,
                 tessdata: str | None = None, delai_s: int = 120):
        self.cmd = trouver_tesseract(chemin)
        self.langues = langues
        self.tessdata = tessdata or os.environ.get("TESSDATA_PREFIX")
        self.delai_s = delai_s

    # ------------------------------------------------------------------ appels
    def _executer(self, image: Image.Image, args: list[str]) -> str:
        with tempfile.TemporaryDirectory(prefix="ocr_") as tmp:
            src = Path(tmp) / "page.png"
            image.save(src, dpi=(DPI_CIBLE, DPI_CIBLE))
            cmd = [self.cmd, str(src), "stdout", *args]
            if self.tessdata:
                cmd += ["--tessdata-dir", self.tessdata]
            env = dict(os.environ, OMP_THREAD_LIMIT=os.environ.get("OMP_THREAD_LIMIT", "4"))
            res = subprocess.run(cmd, capture_output=True, timeout=self.delai_s, env=env,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if res.returncode != 0:
                raise RuntimeError(f"Tesseract a échoué : {res.stderr.decode('utf-8', 'replace')[:400]}")
            return res.stdout.decode("utf-8", "replace")

    def version(self) -> str:
        res = subprocess.run([self.cmd, "--version"], capture_output=True, timeout=30)
        return (res.stdout or res.stderr).decode("utf-8", "replace").splitlines()[0].strip()

    def langues_installees(self) -> list[str]:
        cmd = [self.cmd, "--list-langs"] + (["--tessdata-dir", self.tessdata] if self.tessdata else [])
        res = subprocess.run(cmd, capture_output=True, timeout=30)
        lignes = (res.stdout or res.stderr).decode("utf-8", "replace").splitlines()
        return [l.strip() for l in lignes[1:] if l.strip()]

    def orientation(self, image: Image.Image) -> int:
        """Rotation en degrés à appliquer (0, 90, 180, 270) ; 0 si OSD indisponible."""
        try:
            sortie = self._executer(image, ["--psm", "0", "-l", "osd"])
        except Exception:
            return 0
        m = re.search(r"Rotate:\s*(\d+)", sortie)
        c = re.search(r"Orientation confidence:\s*([\d.]+)", sortie)
        if m and c and float(c.group(1)) >= 2.0:
            return int(m.group(1)) % 360
        return 0

    def _lire_tsv(self, image: Image.Image, psm: int) -> list[LigneOCR]:
        tsv = self._executer(image, ["-l", self.langues, "--oem", "1", "--psm", str(psm),
                                     "-c", "preserve_interword_spaces=1", "tsv"])
        lignes: dict[tuple, dict] = {}
        for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
            try:
                if int(row["level"]) != 5:
                    continue
                conf = float(row["conf"])
            except (KeyError, ValueError, TypeError):
                continue
            mot = (row.get("text") or "").strip()
            if not mot or conf < 0:
                continue
            cle = (int(row["page_num"]), int(row["block_num"]), int(row["par_num"]), int(row["line_num"]))
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            l = lignes.setdefault(cle, {"mots": [], "confs": [], "box": [x, y, x + w, y + h]})
            l["mots"].append(mot)
            l["confs"].append(conf)
            b = l["box"]
            b[0], b[1], b[2], b[3] = min(b[0], x), min(b[1], y), max(b[2], x + w), max(b[3], y + h)
        res = []
        for cle in sorted(lignes):
            l = lignes[cle]
            b = l["box"]
            res.append(LigneOCR(" ".join(l["mots"]), round(sum(l["confs"]) / len(l["confs"]) / 100, 3),
                                (b[0], b[1], b[2] - b[0], b[3] - b[1])))
        return res

    # ------------------------------------------------------------------ lecture
    def lire_image(self, image: Image.Image, dpi_source: float | None = None,
                   multi_lectures: bool = True) -> PageOCR:
        image = ImageOps.exif_transpose(image)
        image = normaliser_echelle(image, dpi_source)
        rotation = self.orientation(image)
        if rotation:
            image = image.rotate(-rotation, expand=True, fillcolor="white")

        variantes = [("pretraitee_psm3", pretraiter(image), 3)]
        if multi_lectures:
            variantes += [("brute_psm3", image.convert("L"), 3), ("pretraitee_psm6", variantes[0][1], 6)]
        meilleure = PageOCR(rotation=rotation)
        for nom, img, psm in variantes:
            lignes = self._lire_tsv(img, psm)
            if not lignes:
                continue
            # confiance pondérée par la longueur : une ligne longue et sûre compte plus
            total = sum(len(l.texte) for l in lignes)
            conf = sum(l.confiance * len(l.texte) for l in lignes) / total if total else 0
            if conf > meilleure.confiance_moyenne:
                meilleure = PageOCR(lignes, round(conf, 3), nom, rotation)
            if conf >= 0.92:      # lecture déjà très sûre : inutile d'essayer les autres
                break
        return meilleure


# ---------------------------------------------------------------------- images
def normaliser_echelle(image: Image.Image, dpi_source: float | None) -> Image.Image:
    """Ramène l'image vers 300 dpi ; Tesseract lit mal sous 200 dpi."""
    dpi = dpi_source or (image.info.get("dpi") or (None,))[0]
    if not dpi or dpi < 50:
        # estimation : un A4 en largeur mesure 8,27 pouces
        dpi = max(image.width / 8.27, 72)
    facteur = DPI_CIBLE / dpi
    if 1.15 < facteur <= 4:
        image = image.resize((int(image.width * facteur), int(image.height * facteur)), Image.LANCZOS)
    return image


def seuil_otsu(gris: Image.Image) -> int:
    hist = gris.histogram()[:256]
    total = sum(hist)
    somme = sum(i * h for i, h in enumerate(hist))
    sb, wb, meilleur, seuil = 0.0, 0, 0.0, 127
    for i, h in enumerate(hist):
        wb += h
        if wb == 0:
            continue
        wf = total - wb
        if wf == 0:
            break
        sb += i * h
        mb, mf = sb / wb, (somme - sb) / wf
        var = wb * wf * (mb - mf) ** 2
        if var > meilleur:
            meilleur, seuil = var, i
    return seuil


def pretraiter(image: Image.Image) -> Image.Image:
    gris = ImageOps.grayscale(image.convert("RGB"))
    gris = ImageOps.autocontrast(gris, cutoff=1)
    gris = gris.filter(ImageFilter.MedianFilter(3))
    s = seuil_otsu(gris)
    return gris.point(lambda p: 255 if p > s else 0, mode="L")
