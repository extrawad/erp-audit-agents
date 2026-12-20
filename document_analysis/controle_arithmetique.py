"""Contrôle arithmétique des états financiers lus (bilan, état de résultat).

Pour chaque total, sous-total ou résultat, cherche les lignes qui le précèdent et dont la somme
l'explique, colonne par colonne (exercice N, N-1), puis vérifie actif = capitaux propres + passifs.
Un écart devient une alerte et les lignes concernées passent en « incertain ». Quand un signe perdu
ou un montant coupé explique exactement l'écart, la correction est suggérée, jamais appliquée.

Limites : un total dont les composantes ne sont pas reconnues est compté « non vérifié », sans
alerte d'écart ; les classeurs Excel ne sont pas contrôlés (colonnes non repérées à la lecture).
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field

from .lecture_documents import DocumentLu, Segment
from .pre_remplissage import _pages_etats_financiers, plier

NOMBRE = re.compile(r"(?<![\w/.,])[-–]?\(?\d{1,3}(?:[ .]\d{3})+(?:,\d{1,3})?\)?(?![\w/])"
                    r"|(?<![\w/.,])[-–]?\(?\d+(?:,\d{1,3})?\)?(?![\w/])")
BIEN_FORME = re.compile(r"\s*[-–]?\(?(?:\d{1,3}(?:[ .]\d{3})*|\d+)(?:,\d{1,3})?\)?\s*")
TOTAL = re.compile(r"^\W*(?:sous[- ]?)?tota(?:l|ux)\b")
RESULTAT = re.compile(r"^\W*resultat")
CHARGE = re.compile(r"\b(?:charges?|pertes?|impots?|contribution|dotations?|achats?)\b")
VOCABULAIRE = re.compile(r"\b(?:actifs?|passifs?|capitaux propres|resultat|produits d.exploitation|"
                         r"charges d.exploitation|bilan|immobilisations)\b")
TOTAL_ACTIF = re.compile(r"^\W*total\s+(?:general\s+)?(?:des\s+|de\s+l.)?actifs?\W*$")
TOTAL_PASSIF = re.compile(r"^\W*total\s+(?:general\s+)?(?:des\s+)?capitaux\s+propres\s+et\s+(?:des\s+)?passifs?\W*$")
LIGNES_MAX = 30                    # composantes cherchées au plus au-dessus d'un total


@dataclass
class Ligne:
    libelle: str
    valeurs: list                  # un montant (en millièmes), ou None, par colonne
    coupes: dict = field(default_factory=dict)     # colonne -> texte d'un montant mal formé
    flou: bool = False             # un seul montant, colonne inconnue (rangé en première position)
    segments: list = field(default_factory=list)
    page: int = 0

    @property
    def total(self) -> bool:
        return bool(TOTAL.search(plier(self.libelle)))

    @property
    def resultat(self) -> bool:
        return bool(RESULTAT.search(plier(self.libelle)))

    def signe(self) -> int:
        """Dans un calcul de résultat, une charge affichée en positif se déduit."""
        return -1 if CHARGE.search(plier(self.libelle)) and not self.resultat else 1

    def nom(self) -> str:
        return self.libelle.strip(" |:") or "ligne sans libellé"


def _montant(texte: str) -> int | None:
    t = texte.strip()
    entier, _, dec = re.sub(r"[^\d,]", "", t).partition(",")
    if not entier:
        return None
    v = int(entier) * 1000 + int((dec + "000")[:3])      # en millièmes : pas d'arrondi
    return -v if t[0] in "-–(" else v


def _afficher(v: int) -> str:
    entier, dec = divmod(abs(v), 1000)
    return ("-" if v < 0 else "") + f"{entier:,}".replace(",", " ") + (f",{dec:03d}" if dec else "")


def _decouper(texte: str, colonnes: int) -> list[str]:
    """Montants d'une suite sans séparateur : « 117 000 000 98 000 000 » -> deux montants."""
    trouves = NOMBRE.findall(texte)
    if len(trouves) == 1 and colonnes == 2:
        groupes = trouves[0].split(" ")
        coupures = [i for i in range(1, len(groupes)) if not groupes[i].startswith("0")]
        if len(groupes) >= 4 and coupures:
            i = min(coupures, key=lambda i: abs(2 * i - len(groupes)))
            return [" ".join(groupes[:i]), " ".join(groupes[i:])]
    return trouves


def _rangees(segs: list[Segment]) -> list[list[Segment]]:
    """Réunit les segments d'une même ligne de tableau (libellé et montants lus séparément)."""
    res: list[list[Segment]] = []
    for s in segs:
        if s.bbox and res and res[-1][0].bbox:
            a, b = res[-1][0].bbox, s.bbox
            if abs((a[1] + a[3] / 2) - (b[1] + b[3] / 2)) < 0.6 * max(min(a[3], b[3]), 20):
                res[-1].append(s)
                continue
        res.append([s])
    return [sorted(r, key=lambda s: s.bbox[0]) if len(r) > 1 else r for r in res]


def _annees(segs: list[Segment]) -> list[str]:
    """Les deux exercices de l'en-tête du tableau, s'ils sont lus."""
    for r in _rangees(segs):
        t = " ".join(s.texte for s in r)
        a = re.findall(r"\b(?:19|20)\d{2}\b", t)
        if len(a) == 2 and len(re.sub(r"[\d\s|/.-]", "", t)) < 25:
            return a
    return []


def lire_lignes(segs: list[Segment], colonnes: int) -> list[Ligne]:
    brutes = []
    for r in _rangees(segs):
        libelle, montants = "", []             # montants : (texte, bord droit ou None)
        for s in r:
            cellules = s.texte.split(" | ")
            for k, c in enumerate(cellules):
                c = c.strip(" |")
                m = re.search(r"(?:(?<=\s)|^)[-–]?\(?\d[\d .,()–-]*$", c)
                if m and (k > 0 or m.start() == 0 or len(re.sub(r"\D", "", m.group(0))) >= 4):
                    libelle += " " + c[:m.start()]
                    brut = m.group(0).strip()
                    # cellule isolée (colonne repérée à la lecture) : un seul montant, même mal formé
                    isolee = len(cellules) > 1 or bool(s.bbox)
                    nombres = [brut] if isolee and BIEN_FORME.fullmatch(brut) else _decouper(brut, colonnes)
                    if isolee and (not nombres or any(len(re.sub(r"\D", "", n)) < 3 for n in nombres)):
                        nombres = [brut]
                    dernier = k == len(cellules) - 1
                    for i, n in enumerate(nombres):
                        fin = dernier and i == len(nombres) - 1
                        montants.append((n.strip(), s.bbox[0] + s.bbox[2] if s.bbox and fin else None))
                else:
                    libelle += " " + c
        if montants:
            brutes.append((libelle.strip(), montants, r))
    bords = sorted(m[-1][1] for _, m, _ in brutes if len(m) == colonnes and m[-1][1])
    droite = bords[len(bords) // 2] if bords else None
    lignes = []
    for libelle, montants, r in brutes:
        if len(montants) > colonnes:           # un chiffre isolé est un reste de cadre ou un renvoi de note
            longs = [m for m in montants if len(re.sub(r"\D", "", m[0])) > 2]
            montants = (longs or montants)[-colonnes:]
        # sans libellé, il faut un vrai montant : sinon c'est un reste de cadre ou de cachet
        chiffres = max(len(re.sub(r"\D", "", m[0])) for m in montants if BIEN_FORME.fullmatch(m[0])) \
            if any(BIEN_FORME.fullmatch(m[0]) for m in montants) else 0
        if chiffres < (3 if re.search(r"[^\W\d_]{3}", libelle) else 5):
            continue
        if all(re.fullmatch(r"(?:19|20)\d{2}", m[0]) for m in montants):
            continue                           # en-tête des exercices
        ligne = Ligne(libelle, [None] * colonnes, segments=r, page=r[0].page)
        rang = 0
        if len(montants) < colonnes:
            if droite and montants[0][1]:
                rang = colonnes - 1 if abs(montants[0][1] - droite) < 40 else 0
            else:
                ligne.flou = True
        for k, (t, _) in enumerate(montants):
            if BIEN_FORME.fullmatch(t):
                ligne.valeurs[rang + k] = _montant(t)
            else:
                ligne.coupes[rang + k] = t
        lignes.append(ligne)
    return lignes


def _somme(comp: list[Ligne], col: int, signee: bool, flous: dict) -> int:
    total = 0
    for l in comp:
        v = l.valeurs[col] if not l.flou else l.valeurs[0] if flous[id(l)] == col else None
        total += (v or 0) * (l.signe() if signee else 1)
    return total


def _placements(comp: list[Ligne], colonnes: int):
    """Toutes les colonnes possibles des montants de colonne inconnue (quatre au plus)."""
    f = [l for l in comp if l.flou]
    for choix in itertools.product(range(colonnes), repeat=min(len(f), 4)):
        d = {id(l): 0 for l in f}
        d.update({id(l): c for l, c in zip(f, choix)})
        yield d


def _proches(a: int, b: int) -> bool:
    x, y = str(abs(a)), str(abs(b))
    return a != 0 and len(x) == len(y) and sum(i != j for i, j in zip(x, y)) <= 2


class Controle:
    def __init__(self, doc: DocumentLu):
        self.doc = doc
        self.verifies = self.non_verifies = 0
        self.ecarts: list[str] = []

    def _ecart(self, t: Ligne, colonne: str, texte: str, lignes: list[Ligne]):
        self.ecarts.append(f"Page {t.page}, ligne {t.segments[0].id} « {t.nom()[:70]} »{colonne} : {texte}")
        for l in lignes:
            for s in l.segments:
                s.statut = "incertain"

    def page(self, segs: list[Segment]) -> list[Ligne]:
        annees = _annees(segs)
        n = 2 if annees or sum(len(_decouper(s.texte, 1)) == 2 for s in segs) >= 4 else 1
        noms = [f" (colonne {a})" for a in annees] if annees else \
            [" (1re colonne)", " (2e colonne)"] if n == 2 else [""]
        lignes = lire_lignes(segs, n)
        connus = {(c, v) for l in lignes if not l.flou for c, v in enumerate(l.valeurs) if v}
        pile: list[Ligne] = []                 # lignes pas encore reprises dans un total
        for t in lignes:
            if not (t.total or t.resultat) or t.flou or not pile:
                pile.append(t)
                continue
            k = self._expliquer(t, pile, n, noms, connus)
            if k:
                self.verifies += 1
                pile[-k:] = [t]
                continue
            if t.total:
                self.non_verifies += 1
                while pile and not (pile[-1].total or pile[-1].resultat):
                    pile.pop()
            pile.append(t)
        return lignes

    def _expliquer(self, t: Ligne, pile: list[Ligne], n: int, noms, connus) -> int:
        """Nombre de lignes de la pile qui composent t (0 : pas d'explication) ; note les écarts."""
        cols = [c for c in range(n) if t.valeurs[c] is not None]
        if not cols:
            return 0
        essais = [(pile[-k:], sg, f) for k in range(1, min(len(pile), LIGNES_MAX) + 1)
                  for sg in ((True, False) if t.resultat else (False,)) for f in _placements(pile[-k:], n)]
        partiels = []
        for comp, sg, f in essais:
            justes = [c for c in cols if _somme(comp, c, sg, f) == t.valeurs[c]
                      and not any(c in l.coupes for l in comp)]
            if any(t.valeurs[c] for c in justes):
                if len(justes) == len(cols) and not t.coupes:
                    return len(comp)
                partiels.append((comp, sg, f, justes))
        # une colonne tombe juste avec ces lignes : l'écart de l'autre colonne est une erreur
        if partiels:
            comp, sg, f, justes = partiels[0]
            for c in range(n):
                if c not in justes and (c in t.coupes or t.valeurs[c] is not None):
                    self._signaler(t, comp, c, sg, f, noms[c], connus)
            return len(comp)
        # aucune colonne juste : un signe ou un montant coupé explique-t-il exactement tout ?
        for comp, sg, f in essais:
            if len(comp) > 1 and all(self._suggestion(t, comp, c, sg, f, connus)[0] for c in cols):
                for c in cols:
                    self._signaler(t, comp, c, sg, f, noms[c], connus)
                return len(comp)
        # sinon, la somme des lignes qui précèdent ne diffère-t-elle que d'un ou deux chiffres ?
        k = 0
        while k < len(pile) and not (pile[-1 - k].total or pile[-1 - k].resultat):
            k += 1
        if k >= 2 and not t.resultat:
            for f in _placements(pile[-k:], n):
                if all(_proches(_somme(pile[-k:], c, False, f), t.valeurs[c]) for c in cols):
                    for c in cols:
                        self._signaler(t, pile[-k:], c, False, f, noms[c], connus)
                    return k
        return 0

    @staticmethod
    def _suggestion(t: Ligne, comp: list[Ligne], c: int, sg: bool, f: dict, connus):
        """(texte, ligne en cause) si un signe perdu ou un montant coupé explique exactement l'écart."""
        somme = _somme(comp, c, sg, f)
        coupees = [l for l in comp if c in l.coupes]
        if c in t.coupes:
            chiffres = re.sub(r"\D", "", t.coupes[c])
            if not coupees and len(chiffres) >= 4 and str(abs(somme) // 1000).startswith(chiffres):
                ailleurs = ", montant déjà lu sur une autre ligne" if (c, somme) in connus else ""
                return f"montant coupé, « {t.coupes[c]} » serait {_afficher(somme)}{ailleurs}", t
            return None, None
        if t.valeurs[c] is None:
            return None, None
        ecart = t.valeurs[c] - somme
        if coupees:
            l = coupees[0]
            attendu = ecart * (l.signe() if sg else 1)
            chiffres = re.sub(r"\D", "", l.coupes[c])
            if len(coupees) == 1 and len(chiffres) >= 4 and str(abs(attendu) // 1000).startswith(chiffres):
                return f"montant coupé sur « {l.nom()[:60]} », « {l.coupes[c]} » serait {_afficher(attendu)}", l
            return None, None
        fautives = [l for l in comp if not l.flou and l.valeurs[c]
                    and ecart == -2 * l.valeurs[c] * (l.signe() if sg else 1)]
        if len(fautives) == 1 and len(comp) > 1:
            l = fautives[0]
            return f"signe de « {l.nom()[:60]} », {_afficher(l.valeurs[c])} serait {_afficher(-l.valeurs[c])}", l
        return None, None

    def _signaler(self, t: Ligne, comp: list[Ligne], c: int, sg: bool, f: dict, colonne: str, connus):
        somme = _somme(comp, c, sg, f)
        if t.valeurs[c] == somme and not any(c in l.coupes for l in comp):
            return
        lu = f"« {t.coupes[c]} »" if c in t.coupes else _afficher(t.valeurs[c])
        texte = f"{lu} lu, {_afficher(somme)} calculé d'après {len(comp)} ligne{'s' if len(comp) > 1 else ''}"
        if c not in t.coupes:
            texte += f", écart {_afficher(t.valeurs[c] - somme)}"
        suggestion, fautive = self._suggestion(t, comp, c, sg, f, connus)
        if suggestion:
            self._ecart(t, colonne, f"{texte}. Correction suggérée : {suggestion}.", [t, fautive])
        else:
            self._ecart(t, colonne, f"{texte}. Relire ces lignes sur la page d'origine.", [t, *comp])

    def equilibre(self, lignes: list[Ligne]):
        actif = [l for l in lignes if TOTAL_ACTIF.search(plier(l.libelle)) and not l.flou]
        passif = [l for l in lignes if TOTAL_PASSIF.search(plier(l.libelle)) and not l.flou]
        if len(actif) != 1 or len(passif) != 1:
            return
        a, p = actif[0], passif[0]
        for c, (x, y) in enumerate(zip(a.valeurs, p.valeurs)):
            if x is None or y is None:
                continue
            if x == y:
                self.verifies += 1
            else:
                self._ecart(p, f" ({'1re' if c == 0 else '2e'} colonne)",
                            f"total des capitaux propres et passifs {_afficher(y)}, total des actifs "
                            f"{_afficher(x)} (page {a.page}), écart {_afficher(x - y)}.", [a, p])


def controler(doc: DocumentLu) -> dict:
    """Contrôle le document ; ajoute les alertes et renvoie le bilan pour « qualite.controles »."""
    ctl = Controle(doc)
    if not doc.type_mime.endswith("sheet"):
        toutes: list[Ligne] = []
        for page in sorted(_pages_etats_financiers(doc)):
            segs = [s for s in doc.segments if s.page == page and not s.tableau]
            if len({m for s in segs for m in VOCABULAIRE.findall(plier(s.texte))}) >= 2:
                toutes += ctl.page(segs)
        ctl.equilibre(toutes)
    doc.alertes += ctl.ecarts
    return {"totaux_verifies": ctl.verifies, "totaux_non_verifies": ctl.non_verifies,
            "ecarts_arithmetiques": len(ctl.ecarts)}
