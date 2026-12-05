"""L'intelligence de Paperasse : reconnaître un papier le mieux possible, pour qu'il y ait de moins en moins à
corriger à la main. Utilisé par Paperasse (envois, scanner, dossiers du NAS) et « Sur le NAS ».

Trois étapes, de la plus sûre à la plus large :
1. ce que tu as appris à Paperasse : chaque fois que tu classes ou corriges un document, l'émetteur est retenu
   avec sa catégorie et son type (« EDF » → Factures / Facture d'énergie). Le document suivant du même émetteur
   est reconnu à coup sûr, et rangé tout seul si le classement automatique est activé ;
2. les mots-clés (doctype.py) : factures, impôts, fiches de paie, santé… ;
3. l'IA locale du NAS (Ollama, PAPERASSE_IA_URL) quand les mots-clés hésitent ou qu'il manque l'émetteur, la
   date ou le montant. Rien ne part sur Internet.
"""

import json
import os
import re
from datetime import date

import doctype
import store

IA_URL = os.environ.get("PAPERASSE_IA_URL", "").rstrip("/")
IA_MODELE = os.environ.get("PAPERASSE_IA_MODELE", "qwen3.5:9b")
VIDE = {"emetteurs": {}}
MOTS_VIDES = {"sa", "sas", "sarl", "ste", "societe", "la", "le", "les", "de", "du", "des", "et", "france", "service", "services"}


def cle(emetteur):
    """« EDF SA » et « edf » donnent la même clé."""
    mots = [m for m in re.findall(r"[a-z0-9]+", doctype.plain(emetteur or "")) if m not in MOTS_VIDES]
    return " ".join(mots)[:60]


def appris():
    return store.load("paperasse/appris", VIDE)


def apprendre(categorie, type_, emetteur):
    """Retient l'émetteur d'un document classé par toi (catégorie et type), pour les prochains."""
    k = cle(emetteur)
    if not k or len(k) < 2 or categorie not in doctype.CATEGORY_NAMES or categorie == "Autres":
        return False

    def go(d):
        d.setdefault("emetteurs", {})
        avant = d["emetteurs"].get(k, {})
        meme = avant.get("category") == categorie
        d["emetteurs"][k] = {"nom": emetteur, "category": categorie, "type": type_ or avant.get("type") or "Document",
                             "n": (avant.get("n", 0) + 1) if meme else 1}
    store.update("paperasse/appris", {"emetteurs": {}}, go)
    return True


def oublier(emetteur):
    store.update("paperasse/appris", {"emetteurs": {}}, lambda d: d.setdefault("emetteurs", {}).pop(cle(emetteur), None))


def _deja_vu(info, texte):
    """L'émetteur reconnu, ou un émetteur appris présent en toutes lettres dans le haut du texte."""
    connus = appris().get("emetteurs", {})
    if not connus:
        return None
    k = cle(info.get("issuer"))
    if k and k in connus:
        return connus[k]
    haut = " " + " ".join(re.findall(r"[a-z0-9]+", doctype.plain(texte[:4000]))) + " "
    for k, v in sorted(connus.items(), key=lambda kv: -len(kv[0])):  # « edf entreprises » avant « edf »
        if len(k) >= 3 and f" {k} " in haut:
            return v
    return None


def demander_ia(texte, nom):
    """L'IA locale lit le document : {papier, categorie, type, emetteur, date, montant, echeance, titre} ou None."""
    if not IA_URL or len(texte.strip()) < 60:
        return None
    import requests
    consigne = ("Tu ranges les papiers d'un particulier français. Lis le document et réponds seulement en JSON : "
                '{"papier": true ou false (document administratif ou personnel à garder : facture, contrat, banque, santé, impôts, '
                'travail, logement, assurance, véhicule, identité, scolarité, garantie, courrier officiel), '
                f'"categorie": une valeur exacte parmi {json.dumps(doctype.CATEGORY_NAMES, ensure_ascii=False)}, '
                '"type": type précis en français (ex : « Facture d\'énergie », « Fiche de paie », « Ordonnance »), '
                '"emetteur": organisme ou entreprise qui a écrit ou envoyé le document (jamais le destinataire, ni une personne à qui il est adressé), '
                '"date": date du document AAAA-MM-JJ ou "", "montant": montant total en euros (nombre) ou null, '
                '"echeance": date limite de paiement AAAA-MM-JJ ou "", "titre": titre court}.\n\n'
                f"Nom du fichier : {nom}\nTexte :\n{texte[:4000]}")
    try:
        r = requests.post(f"{IA_URL}/api/generate", timeout=300, json={
            "model": IA_MODELE, "prompt": consigne, "format": "json", "stream": False, "think": False,
            "options": {"temperature": 0, "num_ctx": 6144}})
        r.raise_for_status()
        rep = json.loads(r.json().get("response") or "{}")
    except Exception as e:  # noqa: BLE001  (IA arrêtée, modèle absent, réponse illisible…)
        print("paperasse ia", e, flush=True)
        return None
    return rep if isinstance(rep, dict) else None


def _date(v):
    try:
        d = date.fromisoformat(str(v or "")[:10])
        return d.isoformat() if 1990 <= d.year <= date.today().year + 2 else None
    except ValueError:
        return None


def _montant(v):
    try:
        x = round(float(str(v).replace(",", ".").replace("€", "").replace(" ", "")), 2)
        return x if 0 < x < 1_000_000 else None
    except (TypeError, ValueError):
        return None


def reconnaitre(texte, nom, ia=True):
    """Comme doctype.analyze, en mieux : ce qui a été appris, puis l'IA si besoin. Ajoute « source »
    (appris, mots-clés, IA locale) et « papier » (False si l'IA dit que ce n'est pas un papier à garder)."""
    info = doctype.analyze(texte, nom)
    info["source"], info["papier"] = "mots-clés", info["category"] != "Autres"
    vu = _deja_vu(info, texte)
    if vu:
        info.update(category=vu["category"], type=vu["type"], issuer=info.get("issuer") or vu["nom"], confidence="haute",
                    source="appris", papier=True)
        if info["title"] in ("Document", os.path.splitext(os.path.basename(nom))[0][:60]):
            info["title"] = vu["type"]
    faible = info["confidence"] == "faible" or info["category"] == "Autres"
    douteux = info.get("issuer_source") == "entete"  # émetteur deviné d'après l'en-tête : l'IA le vérifie
    manque = douteux or not info.get("issuer") or not info.get("date") or (info["category"] in ("Factures", "Impôts") and info.get("amount") is None)
    if ia and (faible or manque) and info["source"] != "appris":
        rep = demander_ia(texte, nom)
        if rep:
            if faible:
                if rep.get("papier") is False:
                    info["papier"] = False
                elif rep.get("categorie") in doctype.CATEGORY_NAMES and rep["categorie"] != "Autres":
                    info.update(category=rep["categorie"], confidence="moyenne", papier=True, source="IA locale")
                    if rep.get("type"):
                        info["type"] = str(rep["type"])[:60]
            emetteur = str(rep.get("emetteur") or "").strip()[:60]
            if emetteur and emetteur.lower() not in ("", "inconnu", "null", "none", "n/a") and (douteux or not info.get("issuer")):
                info["issuer"], info["issuer_source"] = doctype.joli(emetteur), "IA locale"
            info["date"] = info.get("date") or _date(rep.get("date"))
            info["due"] = info.get("due") or _date(rep.get("echeance"))
            if info.get("amount") is None:
                info["amount"] = _montant(rep.get("montant"))
            if rep.get("titre") and (info["source"] == "IA locale" or info.get("type") == "Document"):
                info["title"] = str(rep["titre"])[:80]
            if info["source"] == "mots-clés" and manque:
                info["source"] = "mots-clés + IA locale"
    d = date.fromisoformat(info["date"]) if info.get("date") else None
    if info.get("type") in doctype.PERIODIQUES and d:
        info["title"] = doctype.make_title(info["type"], d, "", nom)
    libelle = info["title"] if info.get("type") == "Document" or info["title"].startswith(info.get("type") or "\0") else info["type"]
    info["suggested_name"] = doctype.suggested_name(libelle, info.get("issuer"), d, nom)
    return info
