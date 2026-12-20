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


def test_valeurs_coupees_et_faux_risques(tmp_path):
    f = tmp_path / "ligne.txt"
    f.write_text("Dénomination : ACC. Exercice clos le 31 décembre 2025. Associé responsable : STE 4A\n"
                 "Raison sociale : SOCIETE X SARL   Capital social : 1 000 000\n"
                 "Réserve légale 296 333 398 120 000 sous réserve de la créance\n", encoding="utf-8")
    props = PreRemplisseur().proposer(LecteurDocuments(None).lire(f))
    v = {(p["domaine"], p["champ"], p["valeur"]) for p in props}
    assert ("client", "denomination", "ACC") in v
    assert ("mission", "exercice", "31 décembre 2025") in v
    assert ("client", "capital_social", "1 000 000") in v
    assert not [p for p in props if p["domaine"] == "risque"]


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract non installé")
def test_scan_avec_cachet_texte_passe_par_ocr(tmp_path):
    """Page scannée portant un cachet de signature électronique en texte (cas des EBILAN)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    img = scan_fictif(tmp_path / "scan.png")
    pdf = tmp_path / "scan_cachet.pdf"
    c = canvas.Canvas(str(pdf), pagesize=A4)
    c.drawImage(str(img), 0, 0, width=A4[0], height=A4[1])
    c.setFont("Helvetica", 7)
    c.drawString(30, 20, "Document signe electroniquement par EXEMPLE le 01/01/2026 - empreinte 0123456789abcdef")
    c.save()
    p = construire_paquet(pdf, 1, 2, charger_config())
    assert p["qualite"]["segments_ocr"] > 10
    assert any("signe" in s["texte"].lower() for s in p["transcription"])   # cachet lu (natif ou OCR)
    assert ("client", "denomination") in _valeurs(p["pre_remplissage"])


def _proposer(tmp_path, lignes):
    f = tmp_path / "essai.txt"
    f.write_text("\n".join(lignes), encoding="utf-8")
    return PreRemplisseur().proposer(LecteurDocuments(None).lire(f))


def test_identifiant_avec_lettre_obligatoire(tmp_path):
    v = _valeurs(_proposer(tmp_path, ["المعرف الوحيد 12345670"]))
    assert ("client", "registre_commerce") not in v and ("client", "matricule_fiscal") not in v
    v = _valeurs(_proposer(tmp_path, ["معرفها الوحيد عدد B 1234567 على إثر استدعاء",
                                      "Matricule fiscal : 1 2 3 4 5 6 7 B"]))
    assert v[("client", "registre_commerce")] == "1234567B"
    assert v[("client", "matricule_fiscal")] == "1234567B"


def test_liasse_deux_colonnes(tmp_path):
    bilan = ["STE EXEMPLE FICTIF", "ETATS FINANCIERS ARRETES AU", "31/12/2025",
             "CAPITAL SOCIAL 250 000 000 250 000 000", "STOCKS 12 000 000 11 000 000",
             "Variation de stock 1 000 000 900 000", "Inventaire 12 000 000 11 000 000",
             "Fournisseurs 5 000 000 4 000 000", "Clients 7 000 000 6 000 000", "Total 24 000 000 21 000 000"]
    props = _proposer(tmp_path, bilan)
    v = _valeurs(props)
    assert v[("client", "denomination")] == "STE EXEMPLE FICTIF"
    assert v[("client", "capital_social")] == "250 000 000"
    assert v[("mission", "exercice")] == "31/12/2025"
    assert not {"process", "risque", "test"} & {p["domaine"] for p in props}
    capital = [p for p in _proposer(tmp_path, bilan + ["شركة رأسمالها 250.000 دينار"]) if p["champ"] == "capital_social"]
    assert len(capital) == 1 and capital[0]["unite"] == "dinars"


def test_pv_en_arabe(tmp_path):
    v = _valeurs(_proposer(tmp_path, [
        "لمجلس إدارة بنك المثال", "المنعقد يوم الأربعاء 15 سبتمبر 2021", "- سمير المثالي : رئيس المجلس",
        "- منى التجريبي : عضوة", "- كمال النموذجي 7 اعضو",   # deux-points mal lus par l'OCR
        "- نبيل الافتراضي : مراقب الحسابات",
        "وافق المجلس على اقتراح تعيين مديرة عامة وذلك بتعيين السيدة منى التجريبي خلفا للسيد"]))
    assert v[("client", "denomination")] == "بنك المثال"
    assert v[("client", "dirigeant")] == "منى التجريبي"
    assert v[("mission", "commissaire_aux_comptes")] == "نبيل الافتراضي"
    assert v[("organisation", "date_reunion")] == "15 سبتمبر 2021"
    assert v[("organisation", "membres_conseil")] == "منى التجريبي ; كمال النموذجي"


def test_ligne_sautee_reperee(tmp_path):
    from document_analysis.moteur_ocr import LigneOCR, lignes_sautees
    img = Image.new("L", (1600, 400), 255)
    d = ImageDraw.Draw(img)
    for y in (50, 150, 250):
        d.text((100, y), "Ligne fictive numero 12345", fill=0, font=_police(44))
    lues = [LigneOCR("a", 0.9, (90, y, 800, 60)) for y in (45, 245)]
    trouvees = lignes_sautees(img, lues)
    assert len(trouvees) == 1 and 140 < trouvees[0][1] < 210


RESULTAT_FICTIF = [
    "Etat de résultat", "2025 | 2024",
    "Revenus | 1 000 000 | 900 000", "Total des produits d'exploitation | 1 000 000 | 900 000",
    "Variation de stock | -50 000 | -20 000", "Achats | 400 000 | 380 000", "Charges de personnel | 200 000 | 190 000",
    "Total des charges d'exploitation | 550 000 | 550 000", "Résultat d'exploitation | 450 000 | 350 000",
    "Charges financières | 30 000 | 25 000", "Produits exceptionnels | 5 000 | 2 000",
    "Résultat avant impôt | 425 000 | 327 000", "Impôt sur les bénéfices | 100 000 | 80 000",
    "Résultat net | 325 000 | 247 000", "Résultat après modifications | 325 000 | 247 000",
]
BILAN_FICTIF = ["Bilan", "2025 | 2024", "Immobilisations | 700 000 | 650 000", "Stocks | 200 000 | 150 000",
                "Clients | 100 000 | 90 000", "Total des actifs | 1 000 000 | 890 000",
                "Capital social | 300 000 | 300 000", "Réserves | 400 000 | 340 000",
                "Total des capitaux propres | 700 000 | 640 000", "Fournisseurs | 300 000 | 250 000",
                "Total des passifs | 300 000 | 250 000",
                "Total des capitaux propres et des passifs | 1 000 000 | 890 000"]


def _controler(tmp_path, lignes, **remplacements):
    from document_analysis.controle_arithmetique import controler
    texte = "\n".join(lignes)
    for ancien, nouveau in remplacements.get("r", []):
        assert texte.count(ancien) == 1
        texte = texte.replace(ancien, nouveau)
    f = tmp_path / "etats.txt"
    f.write_text(texte, encoding="utf-8")
    doc = LecteurDocuments(None).lire(f)
    return doc, controler(doc)


def test_etats_financiers_justes_sans_alerte(tmp_path):
    for lignes in (RESULTAT_FICTIF, BILAN_FICTIF):
        doc, c = _controler(tmp_path, lignes)
        assert c["ecarts_arithmetiques"] == 0 and c["totaux_non_verifies"] == 0, doc.alertes
        assert c["totaux_verifies"] >= 6
        assert all(s.statut == "sur" for s in doc.segments)
    # mêmes montants sans séparateur de colonnes, comme dans un PDF numérique
    doc, c = _controler(tmp_path, [l.replace(" | ", " ") for l in RESULTAT_FICTIF])
    assert c["ecarts_arithmetiques"] == 0, doc.alertes


def test_signe_perdu_et_montant_coupe(tmp_path):
    doc, c = _controler(tmp_path, RESULTAT_FICTIF, r=[
        ("-50 000 | -20 000", "-50 000 | 20 000"),
        ("après modifications | 325 000", "après modifications | 1 | 325 00")])
    assert c["ecarts_arithmetiques"] == 2, doc.alertes
    assert "colonne 2024" in doc.alertes[0] and "20 000 serait -20 000" in doc.alertes[0]
    assert "325 00 » serait 325 000" in doc.alertes[1]
    incertains = [s.texte for s in doc.segments if s.statut == "incertain"]
    assert any(t.startswith("Variation de stock") for t in incertains)
    assert any("20 000" in t and "-20 000" not in t for t in incertains)      # rien n'est corrigé


def test_bilan_desequilibre(tmp_path):
    doc, c = _controler(tmp_path, BILAN_FICTIF, r=[
        ("Total des actifs | 1 000 000", "Total des actifs | 1 000 800")])
    assert c["ecarts_arithmetiques"] == 2, doc.alertes          # somme de l'actif, puis actif = passif
    assert any("total des actifs" in a for a in doc.alertes)
