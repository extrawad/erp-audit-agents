"""Moteur OCR Tesseract pour l'agent documentaire A.

Appelle l'exécutable Tesseract installé sur le poste (aucune bibliothèque réseau,
aucun téléchargement). Tesseract n'est utilisé que pour les pages sans couche texte
exploitable (scans, photos, PDF image) : le texte natif d'un PDF ou d'un Word est
toujours préféré, car il est exact.

Amélioration de lecture par rapport à une lecture simple :
1. Prétraitement de l'image : niveaux de gris, mise à l'échelle vers 300 dpi,
   contraste automatique, seuillage d'Otsu, réduction du bruit.
2. Redressement : orientation détectée par Tesseract (OSD) puis rotation.
3. Retrait des cadres de tableaux, puis plusieurs lectures (image brute et prétraitée,
   modes de mise en page différents) comparées ligne par ligne.
4. Repérage des lignes de texte qu'aucune lecture n'a vues, relues une à une ; celles qui
   restent illisibles sont comptées et signalées.
5. Résultat par ligne avec la confiance de Tesseract : en dessous du seuil, la ligne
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

import numpy as np
from PIL import Image, ImageFilter, ImageOps
from scipy import ndimage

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
    lignes_non_lues: int = 0   # lignes de texte repérées sur l'image mais restées illisibles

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
                 tessdata: str | None = None, delai_s: int = 120, tessdata_lignes: str | None = None):
        self.cmd = trouver_tesseract(chemin)
        self.langues = langues
        self.tessdata = tessdata or os.environ.get("TESSDATA_PREFIX")
        # modèles utilisés pour relire une ligne isolée (« best », plus précis) ; à défaut, les mêmes
        self.tessdata_lignes = tessdata_lignes or self.tessdata
        self.delai_s = delai_s

    # ------------------------------------------------------------------ appels
    def _executer(self, image: Image.Image, args: list[str], tessdata: str | None = None) -> str:
        with tempfile.TemporaryDirectory(prefix="ocr_") as tmp:
            src = Path(tmp) / "page.png"
            image.save(src, dpi=(DPI_CIBLE, DPI_CIBLE))
            tessdata = tessdata or self.tessdata
            # --tessdata-dir doit précéder les autres arguments, sinon Tesseract l'ignore
            cmd = [self.cmd, str(src), "stdout", *(["--tessdata-dir", str(tessdata)] if tessdata else []), *args]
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

    def _lire_tsv(self, image: Image.Image, psm: int, langues: str | None = None,
                  tessdata: str | None = None) -> list[LigneOCR]:
        # TSV demandé par paramètre : le fichier de configuration « tsv » n'existe pas dans un
        # dossier de modèles séparé
        tsv = self._executer(image, ["-l", langues or self.langues, "--oem", "1", "--psm", str(psm),
                                     "-c", "preserve_interword_spaces=1",
                                     "-c", "tessedit_create_tsv=1"], tessdata)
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
            # grand blanc avant un nombre : changement de colonne dans un tableau de montants
            if l["mots"] and x - l["box"][2] > 2 * max(h, 20) and re.match(r"-?\(?\d", mot):
                l["mots"].append("|")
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
        prete, brute = retirer_cadres(pretraiter(image), image.convert("L"))

        # une lecture faite seulement de traits ou de ponctuation (reste de cadre) n'est pas une ligne
        lectures: list[tuple[str, list[LigneOCR]]] = []
        premiere = self._lire_tsv(prete, 3)
        lectures.append(("pretraitee_psm3", premiere))
        installees = self.langues.split("+")
        arabe = "ara" in installees and _part_arabe(" ".join(l.texte for l in premiere)) > 0.5
        if multi_lectures:
            # page arabe : l'arabe seul évite les mots latins parasites au milieu des lignes ; la
            # première lecture, toutes langues, garde les vraies lignes en français
            langues, suffixe = ("ara", "_ara") if arabe else (self.langues, "")
            for nom, img, psm in (("pretraitee_psm4", prete, 4), ("brute_psm3", brute, 3),
                                  ("pretraitee_psm6", prete, 6)):
                lectures.append((nom + suffixe, self._lire_tsv(img, psm, langues)))

        # Choix de la lecture principale : qualité x couverture. Une lecture très sûre mais qui
        # a sauté des lignes ne doit pas l'emporter sur une lecture complète.
        max_car = max((sum(len(l.texte) for l in ls) for _, ls in lectures), default=0) or 1

        def score(ls):
            total = sum(len(l.texte) for l in ls)
            return sum(qualite(l) * len(l.texte) for l in ls) / total * (total / max_car) ** 0.5 if total else 0.0
        lectures = [(n, [l for l in ls if _est_du_texte(l)]) for n, ls in lectures]
        lectures.sort(key=lambda x: score(x[1]), reverse=True)
        nom, retenues = lectures[0]
        retenues = list(retenues)
        ajouts = 0
        for _, ls in lectures[1:]:
            for l in ls:
                memes = [k for k, r in enumerate(retenues) if _chevauche(l.bbox, r.bbox)]
                if not memes:              # zone que la lecture principale a manquée
                    if l.confiance >= 0.5 and len(l.texte) >= 3:
                        retenues.append(l)
                        ajouts += 1
                elif len(memes) == 1 and _meilleure(l, retenues[memes[0]]):
                    retenues[memes[0]] = l

        non_lues = 0
        if multi_lectures:
            retenues, relues, non_lues = self._relire_lignes(prete, retenues, arabe)
            ajouts += relues
        retenues = ordonner(retenues)
        total = sum(len(l.texte) for l in retenues)
        conf = sum(l.confiance * len(l.texte) for l in retenues) / total if total else 0.0
        return PageOCR(retenues, round(conf, 3), nom + (f"+{ajouts}_lignes_recuperees" if ajouts else ""),
                       rotation, non_lues)

    def _relire_lignes(self, prete: Image.Image, lignes: list[LigneOCR], arabe: bool):
        """Relit une à une les lignes mal lues ou manquées ; retourne (lignes, ajouts, non lues)."""
        lignes = list(lignes)
        for k, l in enumerate(lignes):
            if qualite(l) < SEUIL_RELECTURE and len(l.texte) >= 3 and 12 <= l.bbox[3] <= HAUTEUR_LIGNE_MAX:
                relue = self._lire_ligne(prete, l.bbox, arabe or _part_arabe(l.texte) > 0.5)
                if relue and _meilleure(relue, l, 0.65):
                    lignes[k] = relue
        ajouts = non_lues = 0
        for bbox in lignes_sautees(prete, lignes):
            relue = self._lire_ligne(prete, bbox, arabe)
            if relue and relue.confiance >= 0.5 and _est_du_texte(relue):
                lignes.append(relue)
                ajouts += 1
            else:
                non_lues += 1
        return lignes, ajouts, non_lues

    def _lire_ligne(self, prete: Image.Image, bbox, arabe: bool) -> LigneOCR | None:
        x, y, w, h = bbox
        zone = prete.crop((max(x - 4, 0), max(y - 4, 0), x + w + 4, y + h + 4))
        langues = "ara" if arabe else "+".join(l for l in self.langues.split("+") if l != "ara") or self.langues
        modeles = [(self.tessdata, 0.0)]
        if self.tessdata_lignes != self.tessdata:
            modeles.append((self.tessdata_lignes, 0.05))   # à confiance voisine, le plus précis l'emporte
        essais = []
        for kashida in ((24, 14) if arabe else (None,)):
            img = cadrer_ligne(zone, kashida)
            if img is None:
                return None
            for tessdata, avantage in modeles:
                mots = self._lire_tsv(img, 13, langues, tessdata)
                if mots:
                    texte = " ".join(m.texte for m in mots)
                    conf = sum(m.confiance * len(m.texte) for m in mots) / sum(len(m.texte) for m in mots)
                    ligne = LigneOCR(texte, round(conf, 3), tuple(bbox))
                    essais.append((qualite(ligne) + avantage, ligne))
        return max(essais, key=lambda e: e[0])[1] if essais else None


# ---------------------------------------------------------------------- lignes
SEUIL_RELECTURE = 0.82        # qualité sous laquelle une ligne est relue seule
HAUTEUR_LIGNE_MAX = 110       # pixels à 300 dpi


def _part_arabe(texte: str) -> float:
    ar = len(re.findall(r"[\u0600-\u06FF]", texte))
    la = len(re.findall(r"[A-Za-zÀ-ÿ]", texte))
    return ar / (ar + la) if ar + la else 0.0


def qualite(l: LigneOCR) -> float:
    """Confiance de Tesseract, diminuée quand des mots latins traînent dans une ligne arabe : c'est
    presque toujours un mot arabe mal lu, que Tesseract note pourtant comme sûr. Une majuscule isolée
    n'est pas pénalisée : c'est la lettre d'un identifiant."""
    parasites = re.search(r"[A-Za-zÀ-ÿ]{2,}|(?<![A-Za-z])[a-z](?![A-Za-z])", l.texte)
    return l.confiance - (0.2 if parasites and _part_arabe(l.texte) > 0.5 else 0.0)


IDENTIFIANT = re.compile(r"\b\d{7}\s?[A-Z]\b|\b[A-Z][\s\u200e\u200f]*\d{7}\b")


def _est_du_texte(l: LigneOCR) -> bool:
    """Écarte les restes de cadre : presque aucun caractère sur une grande largeur."""
    n = len(re.findall(r"\w", l.texte))
    return n >= 1 and l.bbox[2] / n <= 120


def _meilleure(a: LigneOCR, b: LigneOCR, longueur_min: float = 0.8) -> bool:
    """a peut remplacer b : même zone, pas (beaucoup) plus courte, et nettement plus sûre.
    Une lecture qui perd des chiffres ou la lettre d'un identifiant n'est jamais préférée."""
    if len(re.findall(r"\d", a.texte)) < len(re.findall(r"\d", b.texte)) and b.confiance >= 0.6:
        return False
    ia, ib = bool(IDENTIFIANT.search(a.texte)), bool(IDENTIFIANT.search(b.texte))
    if ib and not ia and b.confiance >= 0.6:
        return False
    if ia and not ib and a.confiance >= max(0.6, b.confiance - 0.05) and a.bbox[2] >= 0.85 * b.bbox[2]:
        return True
    la, lb = len(re.findall(r"\w", a.texte)), len(re.findall(r"\w", b.texte))
    return (a.bbox[2] >= 0.85 * b.bbox[2] and a.bbox[3] <= 1.6 * max(b.bbox[3], 25)
            and longueur_min * lb <= la <= 1.5 * lb + 3 and qualite(a) > qualite(b) + 0.02)


def _chevauche(a, b, seuil: float = 0.3) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    petite = min(aw * ah, bw * bh) or 1
    return ix * iy / petite > seuil


def ordonner(lignes: list[LigneOCR]) -> list[LigneOCR]:
    """Ordre de lecture : rangées de haut en bas, puis de gauche à droite dans une rangée."""
    rangees: list[list[LigneOCR]] = []
    for l in sorted(lignes, key=lambda l: l.bbox[1] + l.bbox[3] / 2):
        centre = l.bbox[1] + l.bbox[3] / 2
        if rangees:
            d = rangees[-1][0].bbox
            if centre < d[1] + d[3] * 0.8 and d[3] <= HAUTEUR_LIGNE_MAX:
                rangees[-1].append(l)
                continue
        rangees.append([l])
    return [l for r in rangees for l in sorted(r, key=lambda l: l.bbox[0])]


def cadrer_ligne(zone: Image.Image, kashida: int | None, marge: int = 4) -> Image.Image | None:
    """Ligne isolée, cadrée au plus près de l'encre, espaces larges réduits. « kashida » : longueur
    maximale gardée pour les traits d'allongement de l'arabe (عضــــو), qui font échouer l'OCR."""
    noir = np.asarray(zone) < 128
    if noir.sum() < 30:
        return None
    ys, xs = np.where(noir.any(1))[0], np.where(noir.any(0))[0]
    noir = noir[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
    encre = noir.sum(0)
    haut = np.where(encre > 0, noir.shape[0] - noir[::-1].argmax(0) - noir.argmax(0), 0)
    garder = np.ones(noir.shape[1], bool)
    vide = trait = 0
    for x in range(noir.shape[1]):
        vide = vide + 1 if encre[x] == 0 else 0
        trait = trait + 1 if 0 < haut[x] <= 11 else 0
        garder[x] = vide <= (90 if kashida is None else 45) and (kashida is None or trait <= kashida)
    noir = np.pad(noir[:, garder], marge)
    return Image.fromarray(np.where(noir, 0, 255).astype("uint8"))


def lignes_sautees(prete: Image.Image, lignes: list[LigneOCR]) -> list[tuple[int, int, int, int]]:
    """Zones qui ressemblent à une ligne de texte (suite de caractères de taille voisine, alignés)
    et qu'aucune ligne lue ne couvre. Les codes QR, cachets, signatures et bandeaux tramés n'ont pas
    cette forme et sont ignorés."""
    noir = np.asarray(prete) < 128
    etiq, _ = ndimage.label(noir, np.ones((3, 3)))
    boites = [(s[1].start, s[0].start, s[1].stop - s[1].start, s[0].stop - s[0].start)
              for s in ndimage.find_objects(etiq)]
    blocs, _ = ndimage.label(ndimage.binary_closing(noir, np.ones((13, 13))))
    qr = []
    for s in ndimage.find_objects(blocs):
        h, w = s[0].stop - s[0].start, s[1].stop - s[1].start
        if min(h, w) > 120 and 0.75 < w / h < 1.33 and noir[s].mean() > 0.3:
            qr.append((s[1].start, s[0].start, w, h))

    def dans(b, zones, marge=6):
        cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
        return any(x - marge <= cx <= x + w + marge and y - marge <= cy <= y + h + marge for x, y, w, h in zones)
    lues = [l.bbox for l in lignes]
    car = [b for b in boites if 14 <= b[3] <= 75 and 4 <= b[2] <= 600 and not dans(b, lues) and not dans(b, qr)]
    rangees: list[list] = []
    for b in sorted(car, key=lambda b: b[1] + b[3] / 2):
        centre = b[1] + b[3] / 2
        if rangees and centre - np.mean([c[1] + c[3] / 2 for c in rangees[-1]]) < 20:
            rangees[-1].append(b)
        else:
            rangees.append([b])
    res = []
    for r in rangees:
        x0, y0 = min(b[0] for b in r), min(b[1] for b in r)
        x1, y1 = max(b[0] + b[2] for b in r), max(b[1] + b[3] for b in r)
        if len(r) >= 4 and x1 - x0 >= 120 and y1 - y0 <= HAUTEUR_LIGNE_MAX \
                and sum(b[2] for b in r) >= 0.2 * (x1 - x0):
            res.append((x0, y0, x1 - x0, y1 - y0))
    return res


def retirer_cadres(binaire: Image.Image, gris: Image.Image) -> tuple[Image.Image, Image.Image]:
    """Efface les longs traits droits (cadres de tableaux) de l'image binaire et de l'image en gris :
    Tesseract les lit comme « | », « ] » ou « } » et déforme le chiffre voisin."""
    noir = np.asarray(binaire) < 128
    traits = ndimage.binary_opening(noir, np.ones((160, 1))) | ndimage.binary_opening(noir, np.ones((1, 320)))
    if not traits.any():
        return binaire, gris
    bords = ndimage.binary_dilation(traits, np.ones((5, 5)))
    return (Image.fromarray(np.where(noir & ~traits, 0, 255).astype("uint8")),
            Image.fromarray(np.where(bords, 255, np.asarray(gris)).astype("uint8")))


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
