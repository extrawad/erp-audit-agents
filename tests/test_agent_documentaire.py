"""Essais de l'agent A documentaire sur des documents fictifs générés à la volée
(aucune donnée de client). L'essai OCR est sauté si Tesseract n'est pas installé."""
import random
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from document_analysis.agent_documentaire import charger_config, construire_paquet, valider_paquet
from document_analysis.lecture_documents import LecteurDocuments, detecter_langue
from document_analysis.pre_remplissage import PreRemplisseur

FICHE = [
    "FICHE D'ACCEPTATION DE MISSION",
    "Raison sociale : SOCIETE EXEMPLE DES TEXTILES",
    "Forme juridique : SA",
    "Matricule fiscal : 1234567/A/M/000",
    "Capital social : 2 500 000 DT",
    "Siège social : 12 rue de l'Exemple, 1002 Tunis",
    "Directeur général : M. Karim Exemple",
    "Nature de la mission : Commissariat aux comptes",
    "Exercice clos le 31/12/2025",
    "Référentiel comptable : Système comptable des entreprises",
    "Honoraires : 45 000 DT HT",
    "Effectif : 320",
    "ERP : Sage X3",
    "Les ventes et la facturation des clients sont suivies par le service commercial.",
    "Les créances clients anciennes ne sont pas dépréciées : risque de surévaluation.",
    "Le rapprochement bancaire est établi par le chef comptable ; la caisse est tenue au siège.",
]
ATTENDUS = {
    ("client", "denomination"): "SOCIETE EXEMPLE DES TEXTILES",
    ("client", "forme_juridique"): "SA",
    ("client", "matricule_fiscal"): "1234567/A/M/000",
    ("client", "capital_social"): "2 500 000 DT",
    ("mission", "nature"): "commissariat aux comptes",
    ("mission", "exercice"): "31/12/2025",
    ("mission", "honoraires"): "45 000 DT",
    ("organisation", "effectif"): "320",
}


def _police(taille):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", r"C:\Windows\Fonts\arial.ttf"):
        try:
            return ImageFont.truetype(p, taille)
        except OSError:
            continue
    return ImageFont.load_default()


def scan_fictif(chemin, bruit=True):
    """Image A4 à 200 dpi, légèrement inclinée et bruitée, comme un scan de bureau."""
    img = Image.new("L", (1654, 2339), 255)
    d = ImageDraw.Draw(img)
    f = _police(30)
    for i, l in enumerate(FICHE):
        d.text((120, 120 + i * 62), l, fill=20, font=f)
    if bruit:
        rnd = random.Random(1)
        for _ in range(4000):
            img.putpixel((rnd.randrange(img.width), rnd.randrange(img.height)), rnd.randrange(120, 255))
        img = img.rotate(0.8, expand=False, fillcolor=255).filter(ImageFilter.GaussianBlur(0.6))
    img.save(chemin, dpi=(200, 200))
    return chemin


def _valeurs(props):
    return {(p["domaine"], p["champ"]): p["valeur"] for p in sorted(props, key=lambda p: p["confiance"])}


def test_texte_natif_et_pre_remplissage(tmp_path):
    f = tmp_path / "fiche.txt"
    f.write_text("\n".join(FICHE), encoding="utf-8")
    doc = LecteurDocuments(None).lire(f)
    props = PreRemplisseur().proposer(doc)
    v = _valeurs(props)
    for cle, attendu in ATTENDUS.items():
        assert cle in v, f"champ non trouvé : {cle}"
        assert attendu.lower() in v[cle].lower(), (cle, v[cle])
    domaines = {p["domaine"] for p in props}
    assert {"client", "mission", "organisation", "process", "risque", "test"} <= domaines
    cycles = {p["champ"] for p in props if p["domaine"] == "process"}
    assert {"ventes_clients", "tresorerie"} <= cycles
    assert all(p["sources"] and p["extrait"] for p in props)


def test_docx_tableau_et_arabe(tmp_path):
    import docx
    d = docx.Document()
    d.add_paragraph("بطاقة الحريف")
    t = d.add_table(rows=3, cols=2)
    for r, (a, b) in enumerate([("المعرف الجبائي", "7654321/B/A/000"),
                                ("Dénomination", "EXEMPLE IMMOBILIER SARL"),
                                ("Capital", "100 000 DT")]):
        t.cell(r, 0).text, t.cell(r, 1).text = a, b
    chemin = tmp_path / "fiche.docx"
    d.save(chemin)
    doc = LecteurDocuments(None).lire(chemin)
    v = _valeurs(PreRemplisseur().proposer(doc))
    assert v[("client", "matricule_fiscal")] == "7654321/B/A/000"
    assert v[("client", "denomination")] == "EXEMPLE IMMOBILIER SARL"
    assert v[("client", "capital_social")] == "100 000 DT"
    assert detecter_langue("بطاقة الحريف") == "ar"


def test_paquet_valide_sans_ocr(tmp_path):
    f = tmp_path / "fiche.txt"
    f.write_text("\n".join(FICHE), encoding="utf-8")
    p = construire_paquet(f, 1, 2, charger_config(), ocr=False)
    assert valider_paquet(p) == []
    assert len(p["id"]) == 64


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract non installé")
def test_ocr_scan_vers_paquet(tmp_path):
    img = scan_fictif(tmp_path / "scan.png")
    pdf = tmp_path / "scan.pdf"
    Image.open(img).convert("RGB").save(pdf, resolution=200)   # PDF image, sans couche texte
    p = construire_paquet(pdf, 1, 2, charger_config())
    assert valider_paquet(p) == []
    assert p["qualite"]["segments_ocr"] > 10
    v = _valeurs(p["pre_remplissage"])
    trouves = sum(1 for cle, attendu in ATTENDUS.items()
                  if cle in v and attendu.lower().replace(" ", "") in v[cle].lower().replace(" ", ""))
    assert trouves >= 6, v
