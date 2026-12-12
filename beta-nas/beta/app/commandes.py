"""Commandes vocales de Bêta en plus de celles de Home Assistant :

- « résumé », « quoi de neuf ? » : le résumé du matin ;
- « combien j'ai consommé ? » : l'énergie d'aujourd'hui et d'hier ;
- borne : « charge la voiture », « accepte la charge », « arrête la charge », « combien a coûté la dernière charge ? » ;
- « active l'alarme » (bouton Android appris ; jamais de désarmement à la voix) ;
- « mode vacances », « on est rentrés », « mode été », « mode hiver », « saison automatique » ;
- « tout est fermé ? », « tour de la maison » : le résumé de sécurité ;
- « lance la tondeuse », « rentre la tondeuse » ;
- « mets le ballon à 60 », « éteins le chauffe-eau » ;
- « mets le déshumidificateur à 50 % », « allume l'humidificateur » ;
- Bêta Tool : « ajoute du lait à la liste de courses », « rappelle-moi d'appeler le garage demain à 9h »,
  « rendez-vous chez le dentiste mardi à 14h », « qu'est-ce que j'ai demain ? », « où en sont mes colis ? »,
  « combien j'ai dépensé ce mois-ci ? », « combien j'ai payé d'électricité l'an dernier ? », « quand expire l'assurance ? » ;
- mémoire : « retiens que le passeport est dans le tiroir du bureau », « où est le passeport ? », « oublie le passeport » ;
- « mode cinéma », « fin du film » ;
- « combien de kilomètres ce mois-ci ? » (carnet de la voiture), « combien de temps pour aller au travail ? » ;
- annonces : « dis aux enfants de venir manger », « annonce dans le salon : à table » ;
- mots laissés : « laisse un mot à Léa : … », « qu'est-ce qu'on m'a laissé ? » ;
- garantie (Bêta Tool › Inventaire) : « le lave-linge est en panne », « la télé est-elle sous garantie ? ».

Ici on reconnaît seulement la demande (testable sans rien d'autre) ; main.py l'exécute.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

DOMOTIQUE, PERSO, LIBRE = "domotique", "mails", "questions"  # capacité demandée (voir settings.py)


@dataclass
class Intention:
    type: str  # resume, energie, appareil, beta_tool
    capacite: str
    domaine: str = ""
    action: str = ""
    valeur: float | None = None
    texte: str = ""
    detail: str = ""  # mémoire : ce qu'il faut retenir, chercher ou oublier ; trajet : la destination


def _simple(texte: str) -> str:
    t = unicodedata.normalize("NFKD", texte.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t.replace("’", "'")).strip(" .!?")


_ETEINDRE = re.compile(r"\b(eteins|eteindre|coupe|couper|arrete|arreter|stoppe|desactive)\b")
_ALLUMER = re.compile(r"\b(allume|allumer|demarre|demarrer|active|activer|lance|lancer|mets en marche|remets)\b")
_NOMBRE = re.compile(r"\b(\d{1,3}(?:[.,]\d)?)\s*(?:degres?|°|%|pour ?cent)?")


def reconnaitre(texte: str) -> Intention | None:
    intention = _reconnaitre(texte)
    if intention and not intention.texte:
        intention.texte = texte.strip()
    return intention


def _reconnaitre(texte: str) -> Intention | None:
    t = _simple(texte)
    if not t:
        return None
    from .foyer import ANNONCE_RE, LIRE_MOTS_RE, MOT_RE
    if MOT_RE.search(t):  # « laisse un mot à Léa : … »
        return Intention("mot", DOMOTIQUE, action="laisser")
    m = LIRE_MOTS_RE.search(t)
    if m:  # « qu'est-ce qu'on m'a laissé ? », « des mots pour Léa ? »
        return Intention("mot", DOMOTIQUE, action="lire", detail=(m.group("qui") or "").strip().title())
    if any(rx.search(t) for rx in ANNONCE_RE):  # « dis aux enfants de venir manger », « annonce dans le salon : … »
        return Intention("annonce", DOMOTIQUE)
    from .quotidien import comprendre_memoire
    memoire = comprendre_memoire(texte)
    papier_numerique = re.search(r"\b(factures?|fiches? de pai\w*|bulletins?|avis d|attestations?|releves?|quittances?|devis|contrats?|ordonnances?|colis)\b", t)
    if memoire and not (memoire[0] == "chercher" and papier_numerique):  # une facture, un colis : c'est Bêta Tool qui sait
        return Intention("memoire", PERSO, action=memoire[0], detail=memoire[1])
    if re.search(r"^combien (?:est-ce que |est ce que )?(?:j'ai|ai-je|on a|nous avons) ?(?:paye|regle|verse)\b|^quand (?:est-ce qu'|est ce qu')?(?:expire|expirent|se termine)|"
                 r"date d'expiration|jusqu'a quand (?:est valable|est valide)|sous garantie|\bgarantie (?:du|de la|de l'|de mon|de ma|des)\b|"
                 r"\b(?:est|sont) (?:en panne|casse|cassee|hs)\b|\b(?:ne marche|ne fonctionne|ne demarre|ne s'allume) plus\b", t):
        return Intention("beta_tool", PERSO, texte=texte.strip())  # papiers (Paperasse) et garantie d'un appareil (Inventaire)
    if re.search(r"\b(mode|soiree) (cinema|film)\b|\b(lance|mets|active) (le )?(mode )?cinema\b|\bon (se )?regarde un film\b", t):
        fin = re.search(r"\b(fin|arrete|desactive|quitte|coupe|termine)\w*", t)
        return Intention("cinema", DOMOTIQUE, action="arreter" if fin else "lancer")
    if re.search(r"\bfin du film\b|\ble film est fini\b", t):
        return Intention("cinema", DOMOTIQUE, action="arreter")
    if re.search(r"\b(kilometres?|km|kilometrage|compteur)\b.*\b(mois|annee|voiture|fait|parcouru)|\bcarnet de (la )?voiture\b|\bcout (au|aux|par) (km|kilometre|100)", t):
        return Intention("carnet", LIBRE)
    m = re.search(r"\b(?:combien de temps|temps de trajet|bouchons?|trafic|embouteillages?)\b.*?\b(?:pour (?:aller )?(?:au|a la|a l'|a|chez)|jusqu'(?:au|a la|a))\s+(.+)$", t) \
        or re.search(r"\b(?:bouchons?|trafic|embouteillages?)\b", t)
    if m:
        return Intention("trajet", LIBRE, detail=m.group(1) if m.lastindex else "")
    if re.search(r"\b(resume|quoi de neuf|programme du jour|ma journee|briefing)\b", t):
        return Intention("resume", LIBRE)
    if re.search(r"\b(derniere|dernieres|mes|des)\s+(re)?charges?\b", t) and re.search(r"\b(cout\w*|combien|prix|bilan|kwh)\b", t):
        return Intention("charges", LIBRE)
    m = re.search(r"\b(?:mode de charge|charge|recharge|charger)\s+(?:en mode\s+|la voiture\s+)?(normale?|malin|maligne|intelligente?|solaire|au soleil|"
                  r"(?:en |aux )?heures? creuses?)\b", t)
    if m:
        mot = m.group(1)
        return Intention("modes", DOMOTIQUE, action="charge:" + ("normal" if mot.startswith("normal") else "solaire" if "sol" in mot
                                                               else "creuses" if "creuse" in mot else "malin"))
    if re.search(r"\b(la|une)\s+(re)?charge\b|\bcharger la voiture\b|\bcharge la voiture\b|\bborne\b", t):
        if re.search(r"\b(arrete|arreter|stoppe|stop|coupe|couper|refuse|refuser|suspend)\w*", t):
            return Intention("borne", DOMOTIQUE, action="arreter")
        if re.search(r"\b(accepte|accepter|lance|lancer|demarre|demarrer|charge|autorise|vas-y|ok)\b", t):
            return Intention("borne", DOMOTIQUE, action="demarrer")
    if re.search(r"\balarme\b", t):
        if re.search(r"\b(desactive|desactiver|desarme|desarmer|coupe|couper|eteins|arrete)\w*", t):
            return Intention("alarme", DOMOTIQUE, action="desactiver")
        if re.search(r"\b(active|activer|arme|armer|mets|allume|enclenche)\w*", t):
            return Intention("alarme", DOMOTIQUE, action="activer")
    if re.search(r"\b(vacances)\b", t):
        fin = re.search(r"\b(fin|finies|fini|termine|retour|rentre|arrete|desactive|quitte)\w*", t)
        return Intention("modes", DOMOTIQUE, action="rentrer" if fin else "partir")
    if re.search(r"\b(on est|je suis|nous sommes) (rentre|rentres|rentrees|de retour)\b", t):
        return Intention("modes", DOMOTIQUE, action="rentrer")
    m = re.search(r"\b(mode|saison|passe en|passe au)\s+(ete|hiver|auto\w*|libre)\b", t)
    if m:
        return Intention("modes", DOMOTIQUE, action={"ete": "ete", "hiver": "hiver", "libre": "libre"}.get(m.group(2), "auto"))
    if re.search(r"\b(tout est (bien )?ferme|tour de la maison|resume (de securite|du soir)|avant de dormir|on peut dormir)\b", t):
        return Intention("coucher", DOMOTIQUE)
    if re.search(r"\b(consomm\w*|electricite|kwh|kilowatt)\b", t) and not re.search(r"\b(allume|eteins|mets)\b", t):
        return Intention("energie", LIBRE)

    if re.search(r"\b(tondeuse|tondre|tonte)\b", t):
        if re.search(r"\b(rentre|rentrer|range|ranger|base|maison|garage|retour)\b", t) or _ETEINDRE.search(t):
            return Intention("appareil", DOMOTIQUE, "lawn_mower", "base")
        if re.search(r"\bpause\b", t):
            return Intention("appareil", DOMOTIQUE, "lawn_mower", "pause")
        return Intention("appareil", DOMOTIQUE, "lawn_mower", "lancer")

    if re.search(r"\b(chauffe.?eau|ballon|cumulus)\b", t):
        nombre = _NOMBRE.search(re.sub(r"\b(chauffe.?eau|ballon|cumulus)\b", "", t))
        if nombre and re.search(r"\b(mets|met|regle|passe|monte|baisse|a)\b", t):
            return Intention("appareil", DOMOTIQUE, "water_heater", "temperature", float(nombre.group(1).replace(",", ".")))
        if _ETEINDRE.search(t):
            return Intention("appareil", DOMOTIQUE, "water_heater", "eteindre")
        if _ALLUMER.search(t):
            return Intention("appareil", DOMOTIQUE, "water_heater", "allumer")

    if re.search(r"\b(des)?humidificateur\b", t):
        nombre = _NOMBRE.search(t)
        if nombre:
            return Intention("appareil", DOMOTIQUE, "humidifier", "humidite", float(nombre.group(1).replace(",", ".")))
        if _ETEINDRE.search(t):
            return Intention("appareil", DOMOTIQUE, "humidifier", "eteindre")
        if _ALLUMER.search(t):
            return Intention("appareil", DOMOTIQUE, "humidifier", "allumer")

    if (re.search(r"\b(liste de courses|liste des courses|courses|a la liste|dans la liste|sur la liste|mes taches)\b", t)
            or re.search(r"^(rappelle[- ]moi|fais[- ]moi penser|n'oublie pas)\b", t)
            or re.search(r"\b(rendez-vous|rendez vous|rdv)\b", t)
            or re.search(r"(qu'est-ce que|qu est ce que|j'ai quoi|mon agenda|mon programme).*(aujourd'hui|demain|ce soir|apres-demain|semaine)?", t)
            and re.search(r"\b(j'ai|agenda|programme)\b", t)
            or re.search(r"\b(colis|livraison|paquet)\b", t)
            or re.search(r"\b(depense|depenses|budget)\b", t)
            or re.search(r"^(retrouve|cherche|trouve|ou est|ou sont|montre|sors)(-moi| moi)?\b.*\b(facture|papier|document|fiche de pai|bulletin|avis d|attestation|"
                         r"contrat|releve|devis|quittance|carte grise|carte d'identite|carte vitale|passeport|ordonnance|certificat)", t)):
        return Intention("beta_tool", PERSO, texte=texte.strip())
    return None


def choisir_entite(intention: Intention, appareils: list[dict], texte: str) -> dict | None:
    """L'entité visée : celle du bon domaine dont le nom est dans la phrase, sinon la seule (ou la première)."""
    candidats = [a for a in appareils if a["id"].startswith(intention.domaine + ".") and not a.get("technique")]
    if not candidats:
        return None
    t = _simple(texte)
    for a in candidats:
        mots = [m for m in re.findall(r"\w+", _simple(a.get("nom", ""))) if len(m) > 3]
        if mots and any(m in t for m in mots if m not in ("ballon", "tondeuse", "chauffe", "deshumidificateur", "humidificateur")):
            return a
        if a.get("piece") and _simple(a["piece"]) in t:
            return a
    return candidats[0]


def phrase(intention: Intention, entite: dict) -> str:
    nom = entite.get("nom", "l'appareil")
    v = intention.valeur
    textes = {
        ("lawn_mower", "lancer"): f"C'est parti, {nom} commence à tondre.",
        ("lawn_mower", "base"): f"{nom} rentre à sa base.",
        ("lawn_mower", "pause"): f"{nom} est en pause.",
        ("water_heater", "temperature"): f"Je règle {nom} à {v:g} degrés." if v is not None else "",
        ("water_heater", "allumer"): f"J'allume {nom}.",
        ("water_heater", "eteindre"): f"J'éteins {nom}.",
        ("humidifier", "humidite"): f"Je règle {nom} à {v:g} % d'humidité." if v is not None else "",
        ("humidifier", "allumer"): f"J'allume {nom}.",
        ("humidifier", "eteindre"): f"J'éteins {nom}.",
    }
    return textes.get((intention.domaine, intention.action), "C'est fait.")
