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
                    "format": re.compile(regle["format"], re.I) if regle.get("format") else None,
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
                        mf = fmt.search(valeur)
                        if not mf:
                            continue
                        valeur = mf.group(0).strip()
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
        return _consolider(candidats)

    @staticmethod
    def _prop(domaine, champ, valeur, sources, extrait, seg: Segment, base, methode) -> dict:
        conf = max(0.05, min(base, 0.97)) * (seg.confiance if seg.origine == "ocr" else 1.0)
        return {"domaine": domaine, "champ": champ, "valeur": valeur, "sources": sources,
                "extrait": extrait[:400], "page": seg.page, "confiance": round(conf, 3),
                "methode": methode, "origine_lecture": seg.origine, "statut": "proposee"}

    # ================================================================== cycles, risques, tests
    def detecter_cycles(self, doc: DocumentLu) -> list[dict]:
        props = []
        plies = [(s, plier(s.texte)) for s in doc.segments]
        for code, cycle in self.ref.get("cycles", {}).items():
            trouves: dict[str, list[Segment]] = defaultdict(list)
            for mot in cycle["mots_cles"]:
                motif = re.compile(_motif_etiquette(mot))
                for seg, plie in plies:
                    if motif.search(plie):
                        trouves[mot].append(seg)
            if len(trouves) < cycle.get("seuil", 2):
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
        if len(props) > 1:
            for p in props:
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
