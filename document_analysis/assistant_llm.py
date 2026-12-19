"""Complément facultatif : un modèle de langage local (Ollama) propose des champs que les
règles n'ont pas trouvés (tournures inhabituelles, arabe, texte libre).

Garde-fous :
- adresse locale uniquement (127.0.0.1 / localhost) ; refus de toute autre adresse ;
- le modèle doit citer l'identifiant du segment et un extrait mot pour mot ;
- une proposition est rejetée si l'extrait ne figure pas dans le segment cité, ou si la valeur
  ne figure pas dans l'extrait : aucune valeur inventée ne peut passer.
Désactivé par défaut (agent-A-documentaire.yaml, outils.modele_langage.actif).
"""
from __future__ import annotations

import json
import re
import urllib.request
from urllib.parse import urlparse

from .lecture_documents import DocumentLu
from .pre_remplissage import plier

CONSIGNE = """Tu es assistant d'un auditeur. Voici des segments numérotés extraits d'un document.
Relève uniquement les informations PRÉSENTES dans le texte, pour ces champs :
{champs}
Réponds en JSON : {{"propositions": [{{"domaine": "...", "champ": "...", "valeur": "...",
"segment": "S12", "extrait": "copie exacte du passage"}}]}}
N'invente rien. Si une information est absente, ne la mentionne pas.

Segments :
{segments}"""


def _compact(t: str) -> str:
    return re.sub(r"\s+", " ", plier(t)).strip()


def proposer_par_llm(doc: DocumentLu, champs_manquants: list[tuple[str, str]], modele: str,
                     url: str = "http://127.0.0.1:11434", max_caracteres: int = 12000,
                     delai_s: int = 600) -> tuple[list[dict], list[str]]:
    hote = urlparse(url).hostname
    if hote not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Le modèle de langage doit être local (127.0.0.1) : aucun envoi externe.")
    if not champs_manquants:
        return [], []
    lignes, total = [], 0
    for s in doc.segments:
        l = f"[{s.id}] {s.texte}"
        if total + len(l) > max_caracteres:
            break
        lignes.append(l)
        total += len(l)
    prompt = CONSIGNE.format(champs="\n".join(f"- {d}.{c}" for d, c in champs_manquants),
                             segments="\n".join(lignes))
    corps = json.dumps({"model": modele, "prompt": prompt, "format": "json", "stream": False,
                        "options": {"temperature": 0}}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/api/generate", corps,
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=delai_s) as r:
        reponse = json.loads(json.loads(r.read())["response"])

    par_id = {s.id: s for s in doc.segments}
    autorises = set(champs_manquants)
    retenues, rejets = [], []
    for p in reponse.get("propositions", []):
        cle = (p.get("domaine"), p.get("champ"))
        seg = par_id.get(p.get("segment", ""))
        valeur, extrait = (p.get("valeur") or "").strip(), (p.get("extrait") or "").strip()
        if cle not in autorises or not seg or not valeur or not extrait:
            rejets.append(f"{cle} : champ, segment ou extrait manquant")
            continue
        if _compact(extrait) not in _compact(seg.texte) or _compact(valeur) not in _compact(extrait):
            rejets.append(f"{cle} : extrait absent du segment {seg.id} (rejeté)")
            continue
        conf = 0.55 * (seg.confiance if seg.origine == "ocr" else 1.0)
        retenues.append({"domaine": cle[0], "champ": cle[1], "valeur": valeur, "sources": [seg.id],
                         "extrait": seg.texte[:400], "page": seg.page, "confiance": round(conf, 3),
                         "methode": "modele_langage", "origine_lecture": seg.origine,
                         "statut": "proposee", "modele": modele})
    return retenues, rejets
