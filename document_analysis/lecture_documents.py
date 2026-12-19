"""Lecture d'un document en segments traçables (page, ligne, origine, confiance).

Ordre de préférence, page par page :
1. Couche texte native (PDF numérique, Word, Excel) : exacte, confiance 1.
2. OCR Tesseract si la page n'a pas de texte exploitable (scan, photo, PDF image),
   ou si le texte natif est illisible (encodage cassé).
Chaque segment garde sa page et sa zone : un constat peut toujours être rattaché à son extrait.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field, asdict
from pathlib import Path

from PIL import Image

EXT_IMAGES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
MIN_CARACTERES_PAGE = 40           # sous ce seuil, la page est considérée comme scannée
SEUIL_COUVERTURE_SCAN = 0.5        # images couvrant plus de la moitié de la page : page scannée
SEUIL_INCERTAIN = 0.60             # confiance OCR sous laquelle une ligne est « incertain »

ARABE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
LATIN = re.compile(r"[A-Za-zÀ-ÿ]")
MOTS_FR = {"le", "la", "les", "de", "des", "du", "et", "en", "au", "aux", "pour", "par", "sur", "est", "une", "un", "société"}
MOTS_EN = {"the", "and", "of", "to", "for", "in", "is", "on", "with", "by", "company", "are"}


@dataclass
class Segment:
    id: str
    page: int
    texte: str
    langue: str
    statut: str                 # sur | incertain
    confiance: float
    origine: str                # texte_natif | ocr
    bbox: list[int] | None = None
    tableau: bool = False

    def pour_paquet(self) -> dict:
        d = asdict(self)
        d.pop("tableau")
        if d["bbox"] is None:
            d.pop("bbox")
        return d


@dataclass
class DocumentLu:
    nom: str
    sha256: str
    type_mime: str
    pages: int
    segments: list[Segment] = field(default_factory=list)
    alertes: list[str] = field(default_factory=list)
    ocr: dict | None = None     # moteur, version, langues : pour la traçabilité

    @property
    def texte(self) -> str:
        return "\n".join(s.texte for s in self.segments)


def sha256_fichier(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def detecter_langue(texte: str) -> str:
    ar, la = len(ARABE.findall(texte)), len(LATIN.findall(texte))
    if ar + la == 0:
        return "inconnue"
    if ar and la and min(ar, la) / (ar + la) > 0.25:
        return "mixte"
    if ar > la:
        return "ar"
    mots = set(re.findall(r"[a-zà-ÿ]+", texte.lower()))
    fr, en = len(mots & MOTS_FR), len(mots & MOTS_EN)
    if fr == en == 0:
        return "fr" if re.search(r"[éèêàçù]", texte.lower()) else "inconnue"
    return "fr" if fr >= en else "en"


def nettoyer(texte: str) -> str:
    texte = unicodedata.normalize("NFC", texte).replace("\u00a0", " ").replace("\u202f", " ")
    texte = re.sub("[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", texte)   # marques de sens d'écriture
    return re.sub(r"[ \t]+", " ", texte).strip()


def plier_simple(texte: str) -> str:
    return re.sub(r"\s+", "", texte).lower()


def couverture_images(page) -> float:
    """Part de la surface de la page couverte par des images (union approchée, plafonnée à 1)."""
    surface = float(page.width * page.height) or 1.0
    total = 0.0
    for im in page.images or []:
        x0, x1 = max(im.get("x0", 0), 0), min(im.get("x1", 0), page.width)
        y0, y1 = max(im.get("top", 0), 0), min(im.get("bottom", 0), page.height)
        if x1 > x0 and y1 > y0:
            total += (x1 - x0) * (y1 - y0)
    return min(total / surface, 1.0)


def texte_illisible(texte: str) -> bool:
    """Texte natif inexploitable : polices sans table Unicode (cid:xx) ou caractères de remplacement."""
    if not texte:
        return True
    mauvais = texte.count("\ufffd") + len(re.findall(r"\(cid:\d+\)", texte)) * 5
    return mauvais / max(len(texte), 1) > 0.05


class LecteurDocuments:
    def __init__(self, moteur=None, multi_lectures: bool = True, dpi_rendu: int = 300,
                 seuil_incertain: float = SEUIL_INCERTAIN):
        self.moteur = moteur            # MoteurTesseract ou None (OCR désactivé)
        self.multi_lectures = multi_lectures
        self.dpi_rendu = dpi_rendu
        self.seuil_incertain = seuil_incertain
        self._n = 0

    def _seg(self, doc: DocumentLu, page: int, texte: str, confiance: float, origine: str,
             bbox=None, tableau=False):
        texte = nettoyer(texte)
        if not texte:
            return
        self._n += 1
        statut = "sur" if confiance >= self.seuil_incertain else "incertain"
        doc.segments.append(Segment(f"S{self._n}", page, texte, detecter_langue(texte), statut,
                                    round(confiance, 3), origine, list(bbox) if bbox else None, tableau))

    # ---------------------------------------------------------------- entrée
    def lire(self, chemin: str | Path) -> DocumentLu:
        chemin = Path(chemin)
        self._n = 0
        ext = chemin.suffix.lower()
        doc = DocumentLu(chemin.name, sha256_fichier(chemin), "", 0)
        if ext == ".pdf":
            doc.type_mime = "application/pdf"
            self._lire_pdf(chemin, doc)
        elif ext in EXT_IMAGES:
            doc.type_mime = f"image/{ext.lstrip('.').replace('jpg', 'jpeg').replace('tif', 'tiff')}"
            self._lire_images(chemin, doc)
        elif ext == ".docx":
            doc.type_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            self._lire_docx(chemin, doc)
        elif ext in {".xlsx", ".xlsm"}:
            doc.type_mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            self._lire_xlsx(chemin, doc)
        elif ext in {".txt", ".csv"}:
            doc.type_mime = "text/plain"
            doc.pages = 1
            for ligne in chemin.read_text(encoding="utf-8", errors="replace").splitlines():
                self._seg(doc, 1, ligne, 1.0, "texte_natif")
        else:
            raise ValueError(f"Format non pris en charge : {ext} (convertir les .doc/.xls en .docx/.xlsx)")
        if self.moteur:
            doc.ocr = {"moteur": "tesseract", "version": self.moteur.version(), "langues": self.moteur.langues}
        if not doc.segments:
            doc.alertes.append("Aucun texte lu : document vide, protégé ou OCR indisponible.")
        return doc

    # ---------------------------------------------------------------- PDF
    def _lire_pdf(self, chemin: Path, doc: DocumentLu):
        import pdfplumber
        import pypdfium2 as pdfium

        pdf_img = pdfium.PdfDocument(str(chemin))
        with pdfplumber.open(str(chemin)) as pdf:
            doc.pages = len(pdf.pages)
            for i, page in enumerate(pdf.pages, start=1):
                natif = page.extract_text() or ""
                scan = couverture_images(page) >= SEUIL_COUVERTURE_SCAN
                if not scan and len(natif.strip()) >= MIN_CARACTERES_PAGE and not texte_illisible(natif):
                    for t in page.extract_tables() or []:
                        for row in t:
                            cellules = [nettoyer(c or "") for c in row]
                            if any(cellules):
                                self._seg(doc, i, " | ".join(cellules), 1.0, "texte_natif", tableau=True)
                    for ligne in natif.splitlines():
                        self._seg(doc, i, ligne, 1.0, "texte_natif")
                    continue
                if not self.moteur:
                    doc.alertes.append(f"Page {i} : pas de texte natif et OCR non disponible.")
                    continue
                image = pdf_img[i - 1].render(scale=self.dpi_rendu / 72).to_pil()
                self._ocr_page(doc, i, image, self.dpi_rendu)
                if scan and natif.strip():
                    # page scannée portant un texte ajouté (cachet de signature électronique,
                    # tampon) : ce texte natif est conservé à côté de l'OCR, jamais à sa place
                    lus = {plier_simple(s.texte) for s in doc.segments if s.page == i}
                    for ligne in natif.splitlines():
                        if plier_simple(ligne) not in lus:
                            self._seg(doc, i, ligne, 1.0, "texte_natif")
        pdf_img.close()

    def _ocr_page(self, doc: DocumentLu, page: int, image: Image.Image, dpi: float | None):
        res = self.moteur.lire_image(image, dpi_source=dpi, multi_lectures=self.multi_lectures)
        for l in res.lignes:
            self._seg(doc, page, l.texte, l.confiance, "ocr", l.bbox)
        if res.lignes_non_lues:
            n = res.lignes_non_lues
            doc.alertes.append(f"Page {page} : {n} ligne{'s' if n > 1 else ''} de texte probablement non "
                               f"lue{'s' if n > 1 else ''} : relire la page d'origine.")
        if res.confiance_moyenne and res.confiance_moyenne < self.seuil_incertain:
            doc.alertes.append(f"Page {page} : lecture OCR peu sûre ({res.confiance_moyenne:.0%}), "
                               "vérifier la qualité du scan (300 dpi conseillés).")

    def _lire_images(self, chemin: Path, doc: DocumentLu):
        if not self.moteur:
            raise RuntimeError("Image sans texte natif : l'OCR Tesseract est nécessaire.")
        with Image.open(chemin) as im:
            n = getattr(im, "n_frames", 1)
            doc.pages = n
            for i in range(n):
                im.seek(i)
                self._ocr_page(doc, i + 1, im.copy(), (im.info.get("dpi") or (None,))[0])

    # ---------------------------------------------------------------- Office
    def _lire_docx(self, chemin: Path, doc: DocumentLu):
        import docx
        d = docx.Document(str(chemin))
        doc.pages = 1
        for p in d.paragraphs:
            self._seg(doc, 1, p.text, 1.0, "texte_natif")
        for t in d.tables:
            for row in t.rows:
                vus, cellules = set(), []
                for c in row.cells:            # les cellules fusionnées sont répétées
                    if id(c._tc) not in vus:
                        vus.add(id(c._tc))
                        cellules.append(nettoyer(c.text))
                if any(cellules):
                    self._seg(doc, 1, " | ".join(cellules), 1.0, "texte_natif", tableau=True)
        # images insérées dans le Word (pièce scannée collée) : OCR
        if self.moteur:
            import io
            for rel in d.part.rels.values():
                if "image" in rel.reltype:
                    try:
                        img = Image.open(io.BytesIO(rel.target_part.blob))
                        if img.width * img.height > 400_000:
                            self._ocr_page(doc, 1, img, None)
                    except Exception:
                        continue

    def _lire_xlsx(self, chemin: Path, doc: DocumentLu):
        import openpyxl
        wb = openpyxl.load_workbook(str(chemin), data_only=True, read_only=True)
        doc.pages = len(wb.sheetnames)
        for i, ws in enumerate(wb.worksheets, start=1):
            self._seg(doc, i, f"Feuille : {ws.title}", 1.0, "texte_natif")
            for row in ws.iter_rows(values_only=True):
                cellules = [nettoyer(str(c)) for c in row if c is not None and str(c).strip()]
                if cellules:
                    self._seg(doc, i, " | ".join(cellules), 1.0, "texte_natif", tableau=True)
        wb.close()
