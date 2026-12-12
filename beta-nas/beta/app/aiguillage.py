"""Une seule discussion : l'IA locale d'abord, Mammouth AI quand on le demande (ou quand Bêta le propose).

- « je veux parler à Mammouth », « passe sur Mammouth »…  -> la suite part chez Mammouth (si une clé existe) ;
- « reviens en local », « repasse sur Bêta »…           -> retour à l'IA de la maison ;
- une demande longue ou lourde (code, rédaction, analyse) -> Bêta répond en local et propose Mammouth.
Sans clé Mammouth, rien ne part dehors et Bêta ne propose rien.
"""

from __future__ import annotations

import re
import unicodedata


def _simple(texte: str) -> str:
    t = unicodedata.normalize("NFKD", texte.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


_VERBES_VERS = re.compile(
    r"\b(parler|parle|discuter|discute|passer|passe|passons|basculer|bascule|aller|va|utiliser|utilise|demander|demande|"
    r"envoyer|envoie|essayer|essaie|essaye|veux|voudrais|aimerais|prends|prendre|connecte|appelle)\b")
_MOT_MAMMOUTH = re.compile(r"\bmam+o?u?th?e?\b")
_VERS_LOCAL = re.compile(
    r"\b(reviens?|revenir|repasse[rz]?|retourne[rz]?|retour|quitte[rz]?|arrete[rz]?|stop)\b.{0,25}"
    r"\b(local|locale|beta|maison|mammouth)\b")
_OUI = re.compile(r"^\s*(oui|ok|okay|d'?accord|vas[- ]y|go|carrement|volontiers|yes|ouais)\b")

# Ce que l'IA de la maison fait mal : code, longues rédactions, analyses fouillées
_LOURD = re.compile(
    r"\b(code|script|fonction|python|javascript|sql|regex|algorithme|debug|bug|"
    r"redige|rediger|ecris[- ]moi|dissertation|lettre de motivation|cv\b|contrat|"
    r"analyse|analyser|compare[rz]?|comparatif|explique en detail|en detail|detaille|"
    r"traduis|traduire|resume[rz]? ce|strategie|business plan|demonstration|equation)\b")


def veut_mammouth(texte: str) -> bool:
    t = _simple(texte)
    if not _MOT_MAMMOUTH.search(t) or veut_local(texte):
        return False
    return bool(_VERBES_VERS.search(t)) or t.strip(" !.?") in ("mammouth", "mammouth ai", "mammouth ia")


def veut_local(texte: str) -> bool:
    return bool(_VERS_LOCAL.search(_simple(texte)))


def accepte(texte: str) -> bool:
    """« oui », « vas-y »… après une proposition de passer sur Mammouth."""
    return bool(_OUI.search(_simple(texte))) and len(texte) < 40


def trop_complique(texte: str) -> bool:
    """Assez lourd pour proposer Mammouth : long, ou du code / de la rédaction / une analyse."""
    t = _simple(texte)
    if _MOT_MAMMOUTH.search(t):
        return False
    return len(texte) > 400 or texte.count("\n") >= 4 or "```" in texte or bool(_LOURD.search(t))


PREFERES = ("gpt-4.1", "claude-sonnet-4-5", "gemini-2.5-pro", "gpt-4.1-mini")


def modele_par_defaut(modeles: list[str]) -> str:
    return next((m for m in PREFERES if m in modeles), modeles[0] if modeles else PREFERES[0])
