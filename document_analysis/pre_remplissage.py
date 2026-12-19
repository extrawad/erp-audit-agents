"""Transforme le texte lu en propositions de pré-remplissage pour Audit-Book.

Domaines couverts : client, mission, organisation, process (cycles), risque, test.
Trois méthodes, toujours tracées dans la proposition :
- « regle »        : étiquette reconnue (« Matricule fiscal : … ») ou phrase signalant un risque ;
- « referentiel »  : cycle détecté par ses mots-clés, risques et tests proposés depuis le référentiel ;
- « modele_langage » (facultatif, voir assistant_llm.py) : valeur proposée par un modèle local,
  conservée uniquement si l'extrait cité figure mot pour mot dans le segment source.

Règle impérative : aucune valeur sans segment source ni extrait. Tout reste « proposee »
jusqu'à la décision d'un auditeur dans l'onglet « À valider ».
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from pathlib import Path

import yaml

from .lecture_documents import DocumentLu, Segment

REF_DEFAUT = Path(__file__).resolve().parent.parent / "knowledge_base" / "referentiel_pre_remplissage.yaml"
SEPARATEUR = r"\s*(?:\([^)]{0,30}\))?\s*(?:[:：=|]|-\s|–|—)\s*"
FIN_SANS_SEP = re.compile(r"(?:\ble|\bdu|\bde|\bpar|\bau|\bpour)$", re.I)
MAX_VALEUR = 160


def plier(texte: str) -> str:
    """Minuscule sans accents, même longueur que le texte d'origine (indices conservés)."""
    sortie = []
    for c in texte:
        d = unicodedata.normalize("NFD", c)
        base = d[0] if d and not unicodedata.combining(d[0]) else c
        sortie.append(base.lower() if len(base.lower()) == 1 else base)
    return "".join(sortie)


def charger_referentiel(chemin: str | Path | None = None) -> dict:
    with open(chemin or REF_DEFAUT, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _motif_etiquette(etiquette: str) -> str:
    p = re.escape(plier(etiquette)).replace(r"\ ", r"\s+")
    # bornes de mot seulement côté latin (l'arabe n'a pas de \b fiable avec les ligatures)
    if re.match(r"[a-z0-9]", plier(etiquette)):
        p = r"(?<![a-z0-9])" + p
    if re.search(r"[a-z0-9]$", plier(etiquette)):
        p += r"(?![a-z0-9])"
    return p


class PreRemplisseur:
    def __init__(self, referentiel: dict | None = None):
        self.ref = referentiel or charger_referentiel()
        self._compiles = {}
        toutes = {e for champs in self.ref["champs"].values() for r in champs.values()
                  for e in r.get("etiquettes", []) if len(e) >= 4}
        # début d'un autre couple « étiquette : valeur » sur la même ligne : la valeur s'arrête avant
        self._fin_valeur = re.compile(
            r"(?:[.;,]\s+|\s{2,}|\s)(?:" + "|".join(_motif_etiquette(e) for e in sorted(toutes, key=len, reverse=True))
            + r")(?:" + SEPARATEUR + r"|\s+(?:le|du|de|au)\s)"
            + r"|\.\s+[a-z\u0600-\u06ff][^:.]{0,40}\s?:")
        for domaine, champs in self.ref["champs"].items():
            for champ, regle in champs.items():
                etiquettes = sorted(regle.get("etiquettes", []), key=len, reverse=True)
                self._compiles[(domaine, champ)] = {
                    "etiquettes": [(e, re.compile(_motif_etiquette(e))) for e in etiquettes],
                    "format": re.compile(regle["format"], 0 if regle.get("casse_stricte") else re.I)
                    if regle.get("format") else None,
                    "motifs": [re.compile(_plier_motif(m)) for m in regle.get("motifs", [])],
                    "motifs_tete": [re.compile(_plier_motif(m)) for m in regle.get("motifs_tete", [])],
                    "liste": bool(regle.get("liste")),
                    "type": regle.get("type"),
                    "valeurs": [(v, re.compile(_motif_etiquette(v))) for v in
                                sorted(regle.get("valeurs", []), key=len, reverse=True)],
                }

    # ================================================================== champs
    def _valeur_apres(self, seg: Segment, plie: str, motif: re.Pattern, etiquette: str):
        """Cherche « étiquette : valeur » ; retourne (valeur, extrait, base_confiance) ou None."""
        for m in motif.finditer(plie):
            avant = plie[:m.start()]
            debut_ok = not avant.strip() or avant.rstrip().endswith(("|", ":", ";")) \
                or avant.endswith(("  ", "\t")) or bool(re.search(r"[.;]\s+$", avant)) \
                or bool(re.search(r"\S\s*[:：|]\s*\S", avant))   # couple précédent sur la même ligne
            reste = plie[m.end():]
            sep = re.match(SEPARATEUR, reste)
            # l'étiquette doit ouvrir la ligne ou la cellule (« Référentiel comptable : » ne doit pas
            # alimenter « comptable »), sauf les tournures « exercice clos le … » lues en pleine phrase
            sans_sep = FIN_SANS_SEP.search(plier(etiquette))
            if sep and debut_ok:
                debut_val, base = m.end() + sep.end(), 0.9
            elif sans_sep and not reste.strip():
                return ("", seg.texte, 0.75)          # « arrêtés au » : la date est à la ligne suivante
            elif sans_sep and reste[:1].isspace():
                debut_val, base = m.end() + (len(reste) - len(reste.lstrip())), 0.75
            elif debut_ok and reste[:1].isspace() and len(plier(etiquette)) >= 8:
                debut_val, base = m.end() + (len(reste) - len(reste.lstrip())), 0.6
            else:
                continue
            brut = seg.texte[debut_val:]
            fin = self._fin_valeur.search(plie[debut_val:])
            if fin and fin.start() > 0:
                brut = brut[:fin.start()]
            valeur = re.split(r"\s\|\s|\s{3,}", brut, maxsplit=1)[0].strip(" .;,:-–")
            if not valeur:
                return ("", seg.texte, base)          # valeur peut-être à la ligne suivante
            return (valeur[:MAX_VALEUR], seg.texte, base)
        return None

    def extraire_champs(self, doc: DocumentLu) -> list[dict]:
        candidats: dict[tuple, list[dict]] = defaultdict(list)
        segs = doc.segments
        plies = [plier(s.texte) for s in segs]
        rang, n = {}, defaultdict(int)                # position de chaque segment dans sa page
        for s in segs:
            rang[s.id] = n[s.page]
            n[s.page] += 1
        for (domaine, champ), regle in self._compiles.items():
            fmt = regle["format"]
            for i, seg in enumerate(segs):
                plie = plies[i]
                trouve = False
                for etiquette, motif in regle["etiquettes"]:
                    r = self._valeur_apres(seg, plie, motif, etiquette)
                    if r is None:
                        continue
                    valeur, extrait, base, sources = *r, [seg.id]
                    if not valeur and i + 1 < len(segs) and segs[i + 1].page == seg.page \
                            and len(segs[i + 1].texte) <= MAX_VALEUR:
                        valeur, extrait = segs[i + 1].texte, f"{seg.texte} / {segs[i + 1].texte}"
                        base, sources = base - 0.15, [seg.id, segs[i + 1].id]
                    if not valeur:
                        continue
                    if fmt:                            # la valeur doit avoir le format attendu
                        if regle["type"] == "identifiant":
                            valeur = _decoller_cases(valeur)
                        mf = fmt.search(valeur)
                        if not mf:
                            continue
                        valeur = _normaliser(mf.group(0).strip(), regle["type"])
                    if regle["valeurs"] and not fmt:  # valeur fermée : normaliser si reconnue
                        for v, mv in regle["valeurs"]:
                            if mv.search(plier(valeur)):
                                valeur, base = v, base + 0.05
                                break
                    if _trop_generique(valeur):
                        continue
                    candidats[(domaine, champ)].append(self._prop(
                        domaine, champ, valeur, sources, extrait, seg, base, "regle"))
                    trouve = True
                    break
                motifs = regle["motifs"] + (regle["motifs_tete"] if rang[seg.id] < 4 else [])
                for motif in motifs if not trouve else []:    # tournure propre au champ
                    m = motif.search(plie)
                    if not m:
                        continue
                    valeur = seg.texte[m.start("v"):m.end("v")].strip(" .;,:-–|")
                    if regle["type"] == "nom" and not _est_un_nom(valeur):
                        continue
                    valeur = _normaliser(valeur, regle["type"])
                    if _trop_generique(valeur):
                        continue
                    candidats[(domaine, champ)].append(self._prop(
                        domaine, champ, valeur[:MAX_VALEUR], [seg.id], seg.texte, seg, 0.75, "regle"))
                    trouve = True
                    break
                if not trouve and regle["valeurs"]:   # valeur caractéristique sans étiquette
                    for v, mv in regle["valeurs"]:
                        if len(v) >= 3 and mv.search(plie):
                            candidats[(domaine, champ)].append(self._prop(
                                domaine, champ, v, [seg.id], seg.texte, seg, 0.55, "regle"))
                            break
                if not trouve and fmt and champ in ("matricule_fiscal", "email"):
                    mf = fmt.search(seg.texte)        # format assez distinctif seul
                    if mf:
                        candidats[(domaine, champ)].append(self._prop(
                            domaine, champ, mf.group(0).strip(), [seg.id], seg.texte, seg, 0.6, "regle"))
        listes = []
        for (domaine, champ), regle in self._compiles.items():
            if regle["liste"] and (domaine, champ) in candidats:   # une ligne par personne : une seule proposition
                props = candidats.pop((domaine, champ))
                listes.append({**props[0], "valeur": " ; ".join(p["valeur"] for p in props),
                               "sources": _uniq_str([s for p in props for s in p["sources"]]),
                               "extrait": " / ".join(p["extrait"] for p in props)[:400],
                               "confiance": round(sum(p["confiance"] for p in props) / len(props), 3),
                               "occurrences": len(props)})
        _recouper_capital(candidats.get(("client", "capital_social"), []))
        _recouper_exercice(candidats.get(("mission", "exercice"), []))
        return _consolider(candidats) + listes

    @staticmethod
    def _prop(domaine, champ, valeur, sources, extrait, seg: Segment, base, methode) -> dict:
        conf = max(0.05, min(base, 0.97)) * (seg.confiance if seg.origine == "ocr" else 1.0)
        return {"domaine": domaine, "champ": champ, "valeur": valeur, "sources": sources,
                "extrait": extrait[:400], "page": seg.page, "confiance": round(conf, 3),
                "methode": methode, "origine_lecture": seg.origine, "statut": "proposee"}

    # ================================================================== cycles, risques, tests
    def detecter_cycles(self, doc: DocumentLu) -> list[dict]:
        props = []
        # une rubrique d'états financiers (« Stocks », « Immobilisations ») existe dans tout bilan :
        # elle ne dit rien du process, donc ces pages ne déclenchent aucun cycle
        etats = _pages_etats_financiers(doc)
        plies = [(s, plier(s.texte)) for s in doc.segments if s.page not in etats]
        for code, cycle in self.ref.get("cycles", {}).items():
            trouves: dict[str, list[Segment]] = defaultdict(list)
            for mot in cycle["mots_cles"]:
                motif = re.compile(_motif_etiquette(mot))
                for seg, plie in plies:
                    if motif.search(plie):
                        trouves[mot].append(seg)
            distincts = {re.sub(r"s\b", "", plier(m)) for m in trouves}     # « stock » et « stocks » : un seul
            if len(distincts) < cycle.get("seuil", 2):
                continue
            segs = _uniques([s for liste in trouves.values() for s in liste])[:5]
            conf_cycle = round(min(0.45 + 0.08 * len(trouves), 0.85), 3)
            ids = [s.id for s in segs]
            extrait = " … ".join(s.texte[:120] for s in segs[:2])
            props.append({"domaine": "process", "champ": code, "valeur": cycle["libelle"],
                          "sources": ids, "extrait": extrait, "page": segs[0].page,
                          "confiance": conf_cycle, "methode": "referentiel", "statut": "proposee",
                          "mots_cles": sorted(trouves)})
            for r in cycle.get("risques", []):
                props.append({"domaine": "risque", "champ": r["code"], "valeur": r["libelle"],
                              "assertion": r.get("assertion"), "cycle": code, "sources": ids,
                              "extrait": extrait, "page": segs[0].page,
                              "confiance": round(conf_cycle * 0.75, 3), "methode": "referentiel",
                              "statut": "proposee"})
            for t in cycle.get("tests", []):
                props.append({"domaine": "test", "champ": t["code"], "valeur": t["libelle"],
                              "test_programme": t["code"], "risques_couverts": t.get("risques", []),
                              "cycle": code, "sources": ids, "extrait": extrait, "page": segs[0].page,
                              "confiance": round(conf_cycle * 0.7, 3), "methode": "referentiel",
                              "statut": "proposee"})
        return props

    def risques_releves(self, doc: DocumentLu) -> list[dict]:
        """Phrases du document qui signalent elles-mêmes un risque ou une faiblesse."""
        motifs = [re.compile(_motif_etiquette(m)) for m in self.ref.get("signaux_risque", [])]
        props = []
        for seg in doc.segments:
            if len(seg.texte) < 25 or seg.tableau:
                continue
            if len(re.findall(r"\d", seg.texte)) >= 9:   # ligne d'états financiers (montants)
                continue
            plie = plier(seg.texte)
            if any(m.search(plie) for m in motifs):
                props.append(self._prop("risque", "risque_releve", seg.texte[:300], [seg.id],
                                        seg.texte, seg, 0.6, "regle"))
        return props[:40]

    # ================================================================== ensemble
    def proposer(self, doc: DocumentLu) -> list[dict]:
        return self.extraire_champs(doc) + self.detecter_cycles(doc) + self.risques_releves(doc)


# ---------------------------------------------------------------------- outils
def _plier_motif(motif: str) -> str:
    """Met les lettres arabes d'un motif sous la même forme que le texte plié (أ -> ا, ئ -> ي)."""
    return "".join(plier(c) if "\u0600" <= c <= "\u06ff" else c for c in motif)


def _decoller_cases(valeur: str) -> str:
    """« 1 2 3 4 5 6 7 A » (un caractère par case) -> « 1234567A »."""
    return re.sub(r"(?<!\S)(?:[0-9A-Z]\s+){7,}[0-9A-Z](?!\S)", lambda m: re.sub(r"\s+", "", m.group(0)), valeur)


def _normaliser(valeur: str, type_champ: str | None) -> str:
    if type_champ == "identifiant":       # en arabe, la lettre est souvent lue avant les chiffres
        m = re.fullmatch(r"([A-Z])\s*(\d{7})", valeur)
        if m:
            return m.group(2) + m.group(1)
        m = re.fullmatch(r"(\d{7})\s*([A-Z])", valeur)
        return m.group(1) + m.group(2) if m else valeur
    if type_champ == "montant":
        return _premier_montant(valeur)
    return valeur


def _premier_montant(valeur: str) -> str:
    """Deux colonnes collées (exercice N puis N-1) : ne garder que la première."""
    m = re.match(r"\s*(\d{1,3}(?:[ .]\d{3})+)(?![\d,])", valeur)
    if not m:
        return valeur.strip()
    groupes = re.split(r"[ .]", m.group(1))
    reste = valeur[m.end():]
    if re.match(r"\s+\d", reste):         # « 2 500 000 1 200 000 » : groupe court = nouveau montant
        return m.group(1)
    if len(groupes) >= 4 and len(groupes) % 2 == 0 and not groupes[len(groupes) // 2].startswith("0") \
            and all(g.startswith("0") or i in (0, len(groupes) // 2) for i, g in enumerate(groupes)):
        return " ".join(groupes[:len(groupes) // 2])
    return valeur.strip()


def _nombre(valeur: str) -> float | None:
    m = re.search(r"\d[\d .]*(?:,\d+)?", valeur)
    if not m:
        return None
    entier, _, dec = m.group(0).partition(",")
    return float(re.sub(r"\D", "", entier) + ("." + dec if dec else ""))


def _a_une_unite(valeur: str) -> bool:
    return bool(re.search(r"(?i)\b(?:dt|tnd|dinars?|mdt|eur|mad|dh)\b|€|دينار", valeur))


def _recouper_capital(props: list[dict]) -> None:
    """Liasse en millimes et acte en dinars : même capital si le rapport est exactement 1 000.
    Sans recoupement, une valeur lue sans unité est signalée à vérifier ; rien n'est converti."""
    avec = [p for p in props if _a_une_unite(p["valeur"])]
    for p in [p for p in props if not _a_une_unite(p["valeur"])]:
        for q in avec:
            a, b = _nombre(p["valeur"]), _nombre(q["valeur"])
            if a and b and a == b * 1000:
                q["unite"] = "dinars"
                q["remarque"] = f"Concorde avec {p['valeur']} en millimes (page {p['page']})"
                q["sources"] = _uniq_str(q["sources"] + p["sources"])
                q["confiance"] = round(min(q["confiance"] + 0.1, 0.97), 3)
                if p in props:
                    props.remove(p)
        if p in props:
            p["remarque"] = "Unité non indiquée sur la ligne : vérifier s'il s'agit de dinars ou de millimes"


def _recouper_exercice(props: list[dict]) -> None:
    """« 2025 » et « 31/12/2025 » ne se contredisent pas : la date complète est gardée."""
    def annee(p):
        m = re.search(r"(?:19|20)\d{2}", p["valeur"])
        if m:
            return m.group(0)
        m = re.search(r"[/.-](\d{2})$", p["valeur"])
        return "20" + m.group(1) if m else None
    dates = [p for p in props if not re.fullmatch(r"\d{4}", p["valeur"])]
    for p in dates:
        m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2})", p["valeur"])
        if m:
            p["valeur"] = f"{int(m.group(1)):02d}/{int(m.group(2)):02d}/20{m.group(3)}"
    for p in [p for p in props if re.fullmatch(r"\d{4}", p["valeur"])]:
        d = next((d for d in dates if annee(d) == p["valeur"]), None)
        if d:
            p["valeur"], p["extrait"], p["page"] = d["valeur"], d["extrait"], d["page"]
            p["sources"] = _uniq_str(d["sources"] + p["sources"])
            p["origine_lecture"] = d["origine_lecture"]


def _est_un_nom(valeur: str) -> bool:
    return 2 <= len(valeur.split()) <= 6 and not re.search(r"\d", valeur)


MONTANT = re.compile(r"(?<![\d/])\d{1,3}(?:[ .]\d{3})+(?!\d)")


def _pages_etats_financiers(doc: DocumentLu) -> set[int]:
    """Pages de bilan, d'état de résultat, etc. : beaucoup de lignes courtes portant des montants."""
    par_page = defaultdict(int)
    for s in doc.segments:
        if len(s.texte) <= 140 and MONTANT.search(s.texte):
            par_page[s.page] += 1
    return {p for p, n in par_page.items() if n >= 6}


def _ecriture(valeur: str) -> str:
    return "ar" if re.search(r"[\u0600-\u06FF]", valeur) else "la"


GENERIQUES = {"", "n/a", "na", "neant", "néant", "-", "/", "nom", "date", "oui", "non", "x"}


def _trop_generique(valeur: str) -> bool:
    v = plier(valeur).strip()
    return v in GENERIQUES or len(v) < 2 or not re.search(r"[\w\u0600-\u06FF]", v)


def _uniques(segs):
    vus, res = set(), []
    for s in segs:
        if s.id not in vus:
            vus.add(s.id)
            res.append(s)
    return res


def _consolider(candidats: dict[tuple, list[dict]]) -> list[dict]:
    """Regroupe les valeurs identiques, renforce la confiance si plusieurs sources concordent,
    signale un conflit quand le document donne plusieurs valeurs différentes."""
    res = []
    for (_, _), liste in candidats.items():
        groupes: dict[str, list[dict]] = defaultdict(list)
        for p in liste:
            groupes[re.sub(r"\W+", "", plier(p["valeur"]))].append(p)
        props = []
        for g in groupes.values():
            meilleur = max(g, key=lambda p: p["confiance"])
            sources = _uniq_str([s for p in g for s in p["sources"]])
            bonus = min(0.05 * (len(g) - 1), 0.1)
            props.append({**meilleur, "sources": sources[:6],
                          "confiance": round(min(meilleur["confiance"] + bonus, 0.98), 3),
                          "occurrences": len(g)})
        props.sort(key=lambda p: (-p["confiance"], -p["occurrences"]))
        props = props[:3]
        # le même nom en arabe et en français n'est pas une contradiction
        ecritures = [_ecriture(p["valeur"]) for p in props]
        for p, e in zip(props, ecritures):
            if ecritures.count(e) > 1 or (len(props) > 1 and p["champ"] != "denomination"):
                p["conflit"] = True
        res.extend(props)
    return res


def _uniq_str(xs):
    vus, res = set(), []
    for x in xs:
        if x not in vus:
            vus.add(x)
            res.append(x)
    return res
