"""Reconnaissance des documents administratifs (factures, fiches de paie, impôts…)
à partir de leur texte : type, catégorie, émetteur, date, montant, échéance.

Utilisé par Paperasse (classement) et Stockage → Rangement (suggestions).
Tout est fait en local, par mots-clés : rien n'est envoyé sur Internet."""

import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from datetime import date, datetime

CATEGORIES = [
    ("Factures", "receipt", "bleu"), ("Impôts", "landmark", "rose"), ("Banque", "chart", "vert"), ("Travail", "briefcase", "violet"),
    ("Santé", "heart", "rose"), ("Logement", "home", "ambre"), ("Maison", "key", "ambre"), ("Abonnements", "refresh", "violet"),
    ("Assurances", "shield", "bleu-vert"), ("Véhicule", "car", ""),
    ("Identité & famille", "user", "violet"), ("Scolarité", "notebook", "vert"), ("Achats & garanties", "cart", "ambre"), ("Autres", "file", ""),
]
# Qui voit un papier par défaut (Paperasse, d'après sa catégorie) : « prive » = seulement son propriétaire,
# « parents » = les comptes parents (pas les enfants), « famille » = tout le monde, enfants compris.
VISIBILITE = {"Travail": "prive", "Santé": "prive", "Banque": "prive", "Scolarité": "famille"}
CATEGORY_NAMES = [c[0] for c in CATEGORIES]

# (libellé du type, catégorie, {mot-clé: poids})
TYPES = [
    ("Facture d'énergie", "Factures", {"kwh": 3, "electricite": 2, "fourniture d'energie": 3, "compteur": 1, "gaz naturel": 3, "point de livraison": 3, "pdl": 2, "edf": 2, "engie": 2, "totalenergies": 2}),
    ("Facture internet / téléphone", "Factures", {"forfait": 2, "box": 1, "mobile": 1, "internet": 1, "fibre": 2, "ligne fixe": 2, "go de donnees": 3, "appels": 1, "sms": 1}),
    ("Facture d'eau", "Factures", {"eau potable": 3, "assainissement": 3, "m3": 2, "consommation d'eau": 3}),
    ("Facture", "Factures", {"facture": 3, "total ttc": 2, "montant ttc": 2, "tva": 1, "net a payer": 2, "montant ht": 2, "reglement": 1}),
    ("Avis d'impôt", "Impôts", {"avis d'impot": 4, "impot sur le revenu": 4, "revenu fiscal de reference": 4, "dgfip": 3, "impots.gouv": 3, "finances publiques": 3, "prelevement a la source": 2}),
    ("Taxe foncière", "Impôts", {"taxe fonciere": 6, "proprietes baties": 3}),
    ("Taxe d'habitation", "Impôts", {"taxe d'habitation": 6}),
    ("Relevé de compte", "Banque", {"releve de compte": 4, "releve bancaire": 4, "iban": 2, "solde crediteur": 3, "solde debiteur": 3, "nouveau solde": 3, "ancien solde": 3, "bic": 1}),
    ("Prêt / crédit", "Banque", {"offre de pret": 5, "tableau d'amortissement": 5, "taeg": 3, "credit immobilier": 4, "mensualite": 2}),
    ("Fiche de paie", "Travail", {"bulletin de paie": 6, "bulletin de salaire": 6, "fiche de paie": 6, "salaire brut": 3, "salaire de base": 3,
                                  "net a payer avant impot": 4, "net a payer": 1, "cotisations salariales": 3, "cotisations patronales": 3,
                                  "conges payes": 2, "net imposable": 2, "matricule": 1, "convention collective": 3, "heures supplementaires": 2,
                                  "urssaf": 1, "periode de paie": 4}),
    ("Contrat de travail", "Travail", {"contrat de travail": 6, "periode d'essai": 3, "duree indeterminee": 2, "cdi": 1, "cdd": 1}),
    ("Attestation employeur", "Travail", {"attestation employeur": 5, "certificat de travail": 5, "france travail": 4, "pole emploi": 4}),
    ("Remboursement santé", "Santé", {"assurance maladie": 4, "ameli": 3, "cpam": 3, "decompte": 2, "remboursement": 1, "mutuelle": 3, "tiers payant": 2, "feuille de soins": 4, "complementaire sante": 3}),
    ("Soins / honoraires", "Santé", {"note d'honoraires": 6, "honoraires": 3, "chirurgien-dentiste": 4, "dentaire": 3, "patient": 2, "consultation": 2,
                                      "kinesitherapeute": 4, "osteopathe": 4, "orthodontie": 4, "opticien": 4, "lunettes": 2, "audioprothese": 4, "soins": 1}),
    ("Ordonnance", "Santé", {"ordonnance": 4, "posologie": 3, "comprime": 2, "pharmacie": 2, "medecin": 1}),
    ("Compte rendu médical", "Santé", {"laboratoire": 2, "analyses medicales": 3, "compte rendu": 2, "radiologie": 3, "examen": 1}),
    ("Devis", "Maison", {"devis": 6, "devis n": 4, "proposition commerciale": 4, "validite de l'offre": 4, "bon pour accord": 5, "offre valable": 3,
                          "acompte": 2, "main d'oeuvre": 2, "fourniture et pose": 4}),
    ("Facture de travaux", "Maison", {"travaux": 3, "fourniture et pose": 4, "main d'oeuvre": 3, "chantier": 3, "plomberie": 3, "electricite generale": 3,
                                      "menuiserie": 3, "peinture": 2, "maconnerie": 3, "renovation": 3, "artisan": 2, "siret": 1, "tva 10": 2}),
    ("Entretien de la maison", "Maison", {"ramonage": 6, "entretien chaudiere": 6, "entretien annuel": 4, "pompe a chaleur": 4, "climatisation": 2,
                                          "contrat d'entretien": 5, "attestation d'entretien": 5, "vidange fosse": 5, "elagage": 4, "jardinier": 3}),
    ("Électroménager & équipement", "Maison", {"lave-linge": 3, "lave-vaisselle": 3, "refrigerateur": 3, "electromenager": 4, "notice": 1,
                                               "mode d'emploi": 4, "garantie constructeur": 3, "television": 2}),
    ("Abonnement", "Abonnements", {"abonnement": 4, "abonnement mensuel": 5, "renouvellement": 3, "reconduction tacite": 4, "netflix": 5, "spotify": 5,
                                   "disney": 4, "canal+": 4, "deezer": 5, "amazon prime": 5, "salle de sport": 5, "basic-fit": 5, "fitness park": 5,
                                   "presse": 2, "magazine": 3, "cotisation": 2, "adhesion": 3, "licence": 2, "periode d'essai": 2}),
    ("Résiliation", "Abonnements", {"resiliation de mon": 8, "resilier mon": 6, "objet : resiliation": 8, "objet: resiliation": 8, "resiliation": 6, "demande de resiliation": 6, "confirmation de resiliation": 6, "preavis": 3, "fin de contrat": 4}),
    ("Bail", "Logement", {"contrat de location": 5, "bail": 3, "locataire": 3, "bailleur": 3, "depot de garantie": 3}),
    ("Quittance de loyer", "Logement", {"quittance": 5, "loyer": 3, "charges locatives": 2}),
    ("Charges de copropriété", "Logement", {"copropriete": 4, "syndic": 3, "appel de fonds": 4, "tantiemes": 3}),
    ("Assurance", "Assurances", {"attestation d'assurance": 5, "assurance": 2, "assure": 2, "sinistre": 3, "multirisque habitation": 4, "responsabilite civile": 2, "avis d'echeance": 3, "cotisation annuelle": 2}),
    ("Carte grise", "Véhicule", {"certificat d'immatriculation": 6, "carte grise": 6, "immatriculation": 2}),
    ("Entretien du véhicule", "Véhicule", {"controle technique": 5, "vidange": 3, "kilometrage": 2, "pneumatiques": 2, "garage": 2, "vehicule": 1}),
    ("Amende", "Véhicule", {"avis de contravention": 6, "amende forfaitaire": 5, "antai": 5, "infraction": 2}),
    ("Papiers d'identité", "Identité & famille", {"carte nationale d'identite": 6, "passeport": 4, "livret de famille": 6, "acte de naissance": 6, "acte de mariage": 6, "etat civil": 3}),
    ("Allocations", "Identité & famille", {"caf": 3, "allocations familiales": 4, "prime d'activite": 4, "aide au logement": 3, "msa": 2}),
    ("Scolarité", "Scolarité", {"bulletin scolaire": 6, "bulletin trimestriel": 5, "eleve": 2, "academie": 2, "cantine": 3, "diplome": 3, "certificat de scolarite": 6, "universite": 2}),
    ("Ticket / garantie", "Achats & garanties", {"garantie": 3, "ticket de caisse": 4, "bon de commande": 3, "confirmation de commande": 4, "livraison": 1, "facture d'achat": 3, "numero de serie": 2}),
]

ISSUERS = [
    (r"\bedf\b|electricite de france", "EDF"), (r"\bengie\b", "Engie"), (r"totalenergies|total energies|total direct energie", "TotalEnergies"),
    (r"\bekwateur\b", "ekWateur"), (r"\bveolia\b", "Veolia"), (r"\bsuez\b", "Suez"), (r"\borange\b", "Orange"), (r"\bsosh\b", "Sosh"),
    (r"\bsfr\b", "SFR"), (r"\bred by sfr\b", "RED by SFR"), (r"\bfree mobile\b", "Free Mobile"), (r"\bfree\b|freebox", "Free"),
    (r"bouygues telecom|\bbouygues\b", "Bouygues Telecom"), (r"\bb&you\b", "B&You"),
    (r"dgfip|finances publiques|impots\.gouv", "Impôts (DGFiP)"), (r"\burssaf\b", "Urssaf"), (r"\bcaf\b|caisse d'allocations familiales", "CAF"),
    (r"\bcpam\b|assurance maladie|\bameli\b", "Assurance Maladie"), (r"france travail|pole emploi", "France Travail"), (r"\bmsa\b", "MSA"),
    (r"credit agricole", "Crédit Agricole"), (r"\bbnp\b|bnp paribas", "BNP Paribas"), (r"societe generale", "Société Générale"),
    (r"\blcl\b", "LCL"), (r"caisse d'epargne", "Caisse d'Épargne"), (r"banque populaire", "Banque Populaire"), (r"banque postale", "La Banque Postale"),
    (r"boursorama|boursobank", "BoursoBank"), (r"credit mutuel", "Crédit Mutuel"), (r"\bcic\b", "CIC"), (r"hello ?bank", "Hello bank!"),
    (r"\brevolut\b", "Revolut"), (r"\bn26\b", "N26"), (r"\bmaif\b", "MAIF"), (r"\bmacif\b", "MACIF"), (r"\baxa\b", "AXA"), (r"\bmatmut\b", "Matmut"),
    (r"\bmma\b", "MMA"), (r"\ballianz\b", "Allianz"), (r"\bgroupama\b", "Groupama"), (r"\bgmf\b", "GMF"), (r"\bmaaf\b", "MAAF"),
    (r"\bharmonie mutuelle\b", "Harmonie Mutuelle"), (r"\bmgen\b", "MGEN"), (r"\balan\b", "Alan"), (r"\bamazon\b", "Amazon"), (r"\bfnac\b", "Fnac"),
    (r"\bdarty\b", "Darty"), (r"\bboulanger\b", "Boulanger"), (r"leroy merlin", "Leroy Merlin"), (r"\bikea\b", "IKEA"), (r"\bsncf\b", "SNCF"),
    (r"\bantai\b", "ANTAI"), (r"\bnetflix\b", "Netflix"), (r"\bspotify\b", "Spotify"), (r"\bapple\b", "Apple"), (r"\bgoogle\b", "Google"),
    (r"\bfortuneo\b", "Fortuneo"), (r"\bmonabanq\b", "Monabanq"), (r"\bqonto\b", "Qonto"), (r"\bing\b(?! ?[a-z])", "ING"), (r"compte[- ]nickel|\bnickel\b", "Nickel"),
    (r"basic[- ]fit", "Basic-Fit"), (r"\bdeezer\b", "Deezer"), (r"disney ?\+|disney plus", "Disney+"), (r"canal ?\+", "Canal+"),
    (r"\bmutuelle generale\b", "Mutuelle Générale"), (r"\bmalakoff\b", "Malakoff Humanis"), (r"\bag2r\b", "AG2R La Mondiale"),
    (r"\bswisslife\b|swiss life", "Swiss Life"), (r"\bdirect assurance\b", "Direct Assurance"), (r"\bleclerc\b", "E.Leclerc"),
    (r"\bcarrefour\b", "Carrefour"), (r"\bcdiscount\b", "Cdiscount"), (r"\bdecathlon\b", "Decathlon"), (r"\bcastorama\b", "Castorama"),
    (r"\bnorauto\b", "Norauto"), (r"\bfeu vert\b", "Feu Vert"), (r"\bspeedy\b", "Speedy"), (r"\bdoctolib\b", "Doctolib"),
    (r"\btotal ?energies\b", "TotalEnergies"), (r"\bselectra\b", "Selectra"), (r"\bvattenfall\b", "Vattenfall"), (r"\bes energies\b|electricite de strasbourg", "ÉS Énergies"),
]

BANQUES = {"Crédit Agricole", "BNP Paribas", "Société Générale", "LCL", "Caisse d'Épargne", "Banque Populaire", "La Banque Postale",
           "BoursoBank", "Crédit Mutuel", "CIC", "Hello bank!", "Revolut", "N26", "Fortuneo", "Monabanq", "Qonto", "Shine", "ING", "Nickel"}
ORGANISMES_SOCIAUX = {"Urssaf", "CAF", "Assurance Maladie", "MSA", "France Travail", "Impôts (DGFiP)"}
# Une facture « générique » est précisée d'après son émetteur
GENRE_EMETTEUR = {**{n: "Facture d'énergie" for n in ("EDF", "Engie", "TotalEnergies", "ekWateur")},
                  **{n: "Facture d'eau" for n in ("Veolia", "Suez")},
                  **{n: "Facture internet / téléphone" for n in ("Orange", "Sosh", "SFR", "RED by SFR", "Free Mobile", "Free", "Bouygues Telecom", "B&You")},
                  **{n: "Abonnement" for n in ("Netflix", "Spotify", "Basic-Fit", "Deezer", "Disney+", "Canal+")}}
FORMES = r"(?:SASU|SAS|SARL|EURL|SA|SNC|SCI|SCOP|SELARL|SCP|GIE)"

MONTHS = {"janvier": 1, "janv": 1, "fevrier": 2, "fevr": 2, "fev": 2, "mars": 3, "avril": 4, "avr": 4, "mai": 5, "juin": 6, "juillet": 7,
          "juil": 7, "aout": 8, "septembre": 9, "sept": 9, "octobre": 10, "oct": 10, "novembre": 11, "nov": 11, "decembre": 12, "dec": 12}
DATE_RE = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})\b|\b(\d{1,2})(?:er)?\s+(" + "|".join(sorted(MONTHS, key=len, reverse=True))
                     + r")\.?\s+(\d{4})\b")
AMOUNT_RE = r"(\d{1,3}(?:[  .]\d{3})*(?:,\d{2})|\d+(?:[.,]\d{2}))\s?(?:€|eur\b|euros?\b)?"
TOTAL_KEYS = r"(?:total ttc|montant ttc|net a payer|montant a payer|total a payer|montant total|reste a payer|solde a payer|net paye|montant du|total facture|montant preleve)"
DUE_KEYS = r"(?:a payer avant|payable avant|date limite(?: de paiement)?|a regler avant|echeance|sera preleve|preleve le|date de prelevement|avant le)"


def plain(text):
    """Minuscules sans accents (pour comparer les mots-clés)."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[ \t]+", " ", text.lower().replace("’", "'"))


def parse_date(m):
    try:
        if m.group(1):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            y += 2000 if y < 100 else 0
        else:
            d, mo, y = int(m.group(4)), MONTHS[m.group(5)], int(m.group(6))
        return date(y, mo, d)
    except (ValueError, KeyError):
        return None


def parse_amount(s):
    s = s.replace(" ", "").replace(" ", "")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def find_dates(p):
    today = date.today()
    out = []
    for m in DATE_RE.finditer(p):
        d = parse_date(m)
        if d and date(1950, 1, 1) <= d <= date(today.year + 3, 12, 31):
            out.append((m.start(), d))
    return out


def analyze(text, filename=""):
    """Renvoie {type, category, issuer, date, amount, due, title, confidence, suggested_name}."""
    p = plain(text)
    pf = plain(os.path.splitext(os.path.basename(filename))[0].replace("_", " ").replace("-", " "))
    scores = []
    for label, cat, words in TYPES:
        score = 0
        for w, weight in words.items():
            n = len(re.findall(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", p))
            score += weight * min(n, 3) + (weight if w in pf else 0)
        scores.append((score, label, cat))
    scores.sort(reverse=True)
    best = scores[0]
    kind, category = (best[1], best[2]) if best[0] >= 4 else ("Document", "Autres")
    issuer, issuer_source = find_issuer(text, kind, category)
    if kind in ("Facture", "Document") and issuer in GENRE_EMETTEUR:  # facture générique précisée par son émetteur (énergie, télécoms…)
        kind = GENRE_EMETTEUR[issuer]
        category = next(c for label, c, _ in TYPES if label == kind)

    # dates qui ne sont pas celle du papier : naissance, entrée dans l'entreprise, ancienneté, ancien solde…
    dates = [(pos, d) for pos, d in find_dates(p)
             if not re.search(r"(naissance|ne le|nee le|ne\(e\) le|entree|anciennete|embauche|depuis le|client depuis|ancien solde[^\n]*)\W*$", p[max(0, pos - 40):pos])]
    doc_date = None
    if kind in ("Fiche de paie", "Relevé de compte", "Remboursement santé"):  # papiers d'une période : la date de fin
        m = re.search(r"(?:periode|du)\s*:?\s*(?:du\s*)?(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})\s*(?:au|-)\s*(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})", p)
        fin = parse_date(DATE_RE.match(m.group(2))) if m and DATE_RE.match(m.group(2)) else None
        doc_date = fin
    for m in ([] if doc_date else re.finditer(r"(?:date(?: de| d')? ?(?:facture|emission|edition|document)|emis le|edite le|fait le|facture[^\n]{0,25}? du|"
                                                   r"date(?! limite)(?! d.?echeance)(?! de prelevement)(?! de paiement)(?! d.?effet)(?:[ a-z']{0,32}?(?=\s*:))?|, le)\s*:?\s*", p)):
        near = [d for pos, d in dates if m.end() <= pos <= m.end() + 25]
        if near:
            doc_date = near[0]
            break
    if not doc_date and dates:
        doc_date = dates[0][1]
    due = None
    for m in re.finditer(DUE_KEYS, p):
        near = [d for pos, d in dates if m.end() <= pos <= m.end() + 40]
        if near and (not doc_date or near[0] >= doc_date):
            due = near[0]
            break

    expire = None  # date de fin de validité : carte d'identité, passeport, assurance, contrôle technique, garantie…
    for m in re.finditer(r"(?:valable jusqu.?au|valide jusqu.?au|date d.?expiration|expire le|date de fin de validite|fin de validite|"
                         r"valable du [^\n]{0,30}? au|prochain controle (?:avant le|le)|garantie jusqu.?au)\s*:?\s*", p):
        loin = date(date.today().year + 16, 12, 31)  # une carte d'identité vaut 15 ans
        near = [d for d in (parse_date(x) for x in DATE_RE.finditer(p[m.end():m.end() + 30])) if d and date(1950, 1, 1) <= d <= loin]
        if near:
            expire = near[0]
            break

    amount = None
    for m in re.finditer(TOTAL_KEYS + r"[^0-9\n]{0,40}" + AMOUNT_RE, p):
        amount = parse_amount(m.group(1))
        if amount:
            break
    if amount is None and category in ("Factures", "Achats & garanties"):
        vals = [parse_amount(m.group(1)) for m in re.finditer(r"(\d[\d  .]*,\d{2})\s?(?:€|eur)", p)]
        vals = [v for v in vals if v]
        amount = max(vals) if vals else None

    if category == "Travail" and kind == "Fiche de paie":
        m = re.search(r"net a payer(?! avant)[^0-9\n]{0,40}" + AMOUNT_RE, p)
        amount = parse_amount(m.group(1)) if m else amount
    confidence = "haute" if best[0] >= 10 else "moyenne" if best[0] >= 4 else "faible"
    title = make_title(kind, doc_date, text, filename)
    return {"type": kind, "category": category, "issuer": issuer, "issuer_source": issuer_source, "date": doc_date.isoformat() if doc_date else None,
            "due": due.isoformat() if due else None, "amount": amount, "title": title, "confidence": confidence,
            "expire": expire.isoformat() if expire else None,
            "score": best[0], "suggested_name": suggested_name(title if kind == "Document" or title != kind else kind, issuer, doc_date, filename)}


PERIODIQUES = ("Fiche de paie", "Relevé de compte")
MOIS_NOMS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def nom_generique(filename):
    """« scan_0001 », « IMG_2034 », « Document (3) »… : un nom de fichier qui ne dit rien."""
    base = plain(os.path.splitext(os.path.basename(filename or ""))[0])
    return not re.search(r"[a-z]{3}", re.sub(r"\b(scan(ne|nee)?|img|image|photo|document|doc|numerisation|capture|cam|dsc|pxl|file|fichier|sans titre|untitled|copie|copy|page|pdf)\b", "", base))


def make_title(kind, d, text, filename):
    """Titre lisible : « Fiche de paie mars 2026 », l'objet d'un courrier, sinon le type ou le nom du fichier s'il dit quelque chose."""
    if kind in PERIODIQUES and d:
        return f"{kind} {MOIS_NOMS[d.month - 1]} {d.year}"
    if kind != "Document":
        return kind
    m = re.search(r"(?im)^\s*(?:objet|concerne|ref(?:erence)?\s*objet)\s*:\s*(.{4,80}?)\s*$", text or "")
    if m:
        return m.group(1).strip(" .")[:70]
    if not nom_generique(filename):
        return os.path.splitext(os.path.basename(filename))[0][:60]
    for line in (text or "").splitlines()[:15]:  # un intitulé en capitales (« ATTESTATION DE DOMICILE »)
        line = line.strip()
        if 8 <= len(line) <= 60 and line.isupper() and not re.search(r"\d{3}|rue|avenue|^m\.|^mme|madame|monsieur", line, re.I):
            return line.capitalize()
    return "Document"


def joli(nom):
    """« PLOMBERIE MARTIN » → « Plomberie Martin » (les sigles courts restent en capitales)."""
    nom = re.sub(r"\s+", " ", nom).strip(" .,;:-–")
    if sum(c.isupper() for c in nom) > sum(c.islower() for c in nom):
        nom = " ".join(w if (len(w) <= 3 and w.isalpha() and w.upper() not in ("DES", "LES", "DU", "DE", "LA", "LE", "ET")) else w.capitalize() if not "-" in w
                       else "-".join(x.capitalize() for x in w.split("-")) for w in nom.split())
        nom = re.sub(r"\b(De|Des|Du|La|Le|Les|Et)\b", lambda m: m.group(1).lower(), nom)
        nom = nom[:1].upper() + nom[1:]
    return nom[:50]


_PERSONNE = re.compile(r"^(m|mr|mme|mlle|madame|monsieur|mademoiselle|m\.|melle|docteur|dr)\b\.?\s", re.I)
_ADRESSE = re.compile(r"\b(rue|avenue|av|bd|boulevard|chemin|allee|place|impasse|route|quai|cedex|bp|lieu-dit|faubourg|square|cours)\b|\b\d{5}\b", re.I)
_PAS_UN_NOM = re.compile(r"\b(facture|devis|bulletin|releve|avis|attestation|contrat|decompte|objet|date|client|reference|page|periode|tel|telephone|"
                         r"fax|email|e-mail|courriel|siret|siren|iban|bic|total|montant|compte|madame|monsieur|cher|chere|votre|vos|notre|n°|no|"
                         r"ordonnance|certificat|duplicata|copie|original|www|http|edition|echeance|paiement|matricule|bon de)\b|@|\d{2}[/.]\d{2}", re.I)


def find_issuer(text, kind="Document", category="Autres"):
    """L'organisme qui a écrit le papier → (nom, source). Source : « libelle » (« Employeur : … »), « connu » (liste
    d'organismes, dans l'en-tête), « forme » (« … SARL au capital », SIRET), « entete » (première ligne qui ressemble à un
    nom : à confirmer), ou None. On regarde l'en-tête et le pied de page, pas le corps (un relevé cite d'autres sociétés)."""
    lignes = [x for x in (text or "").splitlines() if x.strip()]
    if not lignes:
        return None, None
    m = re.search(r"(?im)^\W*(?:employeur|raison sociale|societe|soci[ée]t[ée]|emetteur|vendeur|prestataire|entreprise)\s*:\s*([^\n]{3,60}?)\s*(?:$|\s{2,})", text)
    if m and not _PAS_UN_NOM.search(plain(m.group(1))):
        return joli(re.sub(FORMES + r"\b.*$", "", m.group(1)).strip() or m.group(1)), "libelle"

    entete = [plain(x) for x in lignes[:6]]
    pied = [plain(x) for x in lignes[-4:]]
    exclus = set()
    if kind == "Fiche de paie":
        exclus = ORGANISMES_SOCIAUX
    connus = []
    for rx, name in ISSUERS:
        if name in exclus or (category == "Banque" and name not in BANQUES):
            continue
        for i, ligne in enumerate(entete):
            mm = re.search(rx, ligne)
            if mm:
                connus.append((i, mm.start(), -len(mm.group(0)), name))
                break
    if connus:
        return min(connus)[3], "connu"

    # « ACME INDUSTRIES SAS » en tête, ou « Plomberie Martin SARL au capital de… » en pied de page
    for ligne in lignes[:6] + lignes[-4:]:
        for seg in re.split(r"\s{2,}|\s[-–|]\s", ligne.strip()):
            mm = re.match(r"^\s*([A-Za-zÀ-ÿ0-9&'’. -]{2,45}?)\s+" + FORMES + r"\b", seg)
            if mm and re.search(r"[A-Za-zÀ-ÿ]{3}", mm.group(1)) and not _PAS_UN_NOM.search(plain(mm.group(1))) and not _PERSONNE.match(mm.group(1) + " "):
                return joli(mm.group(1)), "forme"

    for ligne in pied:  # pied de page : un organisme connu dans les mentions légales
        for rx, name in ISSUERS:
            if name not in exclus and (category != "Banque" or name in BANQUES) and re.search(rx, ligne):
                return name, "connu"

    nom = first_line_issuer(text)
    return (nom, "entete") if nom else (None, None)


def first_line_issuer(text):
    """Faute de nom connu : le premier bloc de l'en-tête qui ressemble à un nom d'organisme (en capitales ou en
    majuscules initiales), en sautant le destinataire (« M. Jean Durand » et son adresse), les adresses, les dates et
    les intitulés (« Facture n° … »). Les colonnes de pdftotext -layout sont séparées."""
    destinataire = False
    for line in (text or "").splitlines()[:12]:
        for seg in re.split(r"\s{3,}", line.strip()):
            seg = seg.strip(" ,;:")
            if not seg:
                continue
            if _PERSONNE.match(seg + " "):
                destinataire = True
                continue
            if destinataire and (_ADRESSE.search(plain(seg)) or re.search(r"\d", seg)):
                continue
            pl = plain(seg)
            if not (3 <= len(seg) <= 45) or not re.search(r"[A-Za-zÀ-ÿ]{3}", seg) or _ADRESSE.search(pl) or _PAS_UN_NOM.search(pl):
                continue
            if sum(c.isdigit() for c in seg) > 2 or re.search(r"\b(le|du|au)\s+\d", pl):
                continue
            mots = seg.split()
            lettres = [c for c in seg if c.isalpha()]
            capitales = sum(c.isupper() for c in lettres) / len(lettres) > .6
            initiales = len(mots) <= 5 and all(w[:1].isupper() or not w[:1].isalpha() or w.lower() in ("de", "des", "du", "la", "le", "et", "d'", "l'") for w in mots)
            if capitales or (initiales and len(mots) >= 1 and not seg.endswith(".")):
                return joli(seg)
    return None


def suggested_name(kind, issuer, d, filename=""):
    ext = os.path.splitext(filename)[1].lower() or ".pdf"
    parts = [d.isoformat() if isinstance(d, date) else (d or datetime.now().strftime("%Y-%m-%d"))]
    garder_nom = filename and not nom_generique(filename)
    parts.append(" - ".join(x for x in (issuer, kind if kind != "Document" else None) if x)
                 or (os.path.splitext(os.path.basename(filename))[0] if garder_nom else "") or "Document")
    name = re.sub(r"\s*/\s*", " et ", " ".join(parts))
    return re.sub(r'[\\/:*?"<>|]+', " ", name).strip()[:120] + (".pdf" if ext in (".jpg", ".jpeg", ".png", ".heic", ".webp", ".tif", ".tiff") else ext)


# --- Extraction du texte ----------------------------------------------------

def pdf_text(path, max_pages=6):
    try:
        out = subprocess.run(["pdftotext", "-l", str(max_pages), "-layout", path, "-"], capture_output=True, text=True, timeout=60)
        return out.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def ocr_image(path, lang="fra+eng"):
    try:
        out = subprocess.run(["tesseract", path, "stdout", "-l", lang], capture_output=True, text=True, timeout=180)
        return out.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def ocr_pdf(src, dst, sidecar, force=False):
    """PDF → PDF cherchable (OCRmyPDF) + texte. Renvoie True si l'OCR a réussi."""
    cmd = [sys.executable, "-m", "ocrmypdf", "-l", "fra+eng", "--rotate-pages", "--deskew", "--output-type", "pdf",
           "--sidecar", sidecar, "--force-ocr" if force else "--skip-text", "--optimize", "1", src, dst]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    except subprocess.TimeoutExpired:
        return False
    return proc.returncode in (0, 4, 6)  # 6 = le PDF contenait déjà du texte


def quick_text(path):
    """Texte rapide pour un aperçu : texte du PDF, sinon OCR de la première page seulement."""
    ext = os.path.splitext(path)[1].lower()
    if ext != ".pdf":
        return text_of(path, ocr=ext in (".jpg", ".jpeg", ".png"))
    t = pdf_text(path, max_pages=2)
    if lisible(t):
        return t
    with tempfile.TemporaryDirectory() as tmp:
        base = os.path.join(tmp, "p")
        try:
            subprocess.run(["pdftoppm", "-r", "200", "-gray", "-png", "-f", "1", "-l", "1", "-singlefile", path, base], capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return t
        return ocr_image(base + ".png") if os.path.exists(base + ".png") else t


def lisible(texte):
    """Le texte d'un PDF est-il vraiment lisible ? Certains PDF (scanners, polices sans table) donnent un texte vide ou
    des caractères sans sens : il faut alors refaire l'OCR."""
    t = texte or ""
    if len(t.strip()) < 40:
        return False
    bizarres = sum(1 for c in t if c == "\ufffd" or 0xE000 <= ord(c) <= 0xF8FF or (ord(c) < 32 and c not in "\n\r\t\f"))
    if bizarres > len(t) * .02 or t.count("(cid:") > 5:
        return False
    mots = re.findall(r"[A-Za-zÀ-ÿ]{3,}", t[:20000])
    if len(mots) < 8:
        return False
    bons = sum(1 for w in mots if re.search(r"[aeiouyàâéèêëîïôûùAEIOUYÉÈ]", w) and not re.search(r"[^aeiouyàâéèêëîïôûù\W\d_]{5}", w.lower()))
    return bons / len(mots) >= .7


def text_of(path, ocr=True):
    """Texte d'un document (PDF, image ou texte), avec OCR si besoin."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        t = pdf_text(path)
        if not lisible(t) and ocr:  # PDF scanné (pas de texte) ou texte illisible
            with tempfile.TemporaryDirectory() as tmp:
                side = os.path.join(tmp, "t.txt")
                if ocr_pdf(path, os.path.join(tmp, "o.pdf"), side, force=True) and os.path.exists(side):
                    t = open(side, encoding="utf-8", errors="replace").read()
        return t
    if ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp") and ocr:
        return ocr_image(path)
    if ext in (".txt", ".md"):
        return open(path, encoding="utf-8", errors="replace").read(200_000)
    if ext in (".docx", ".odt"):
        try:
            import zipfile
            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml" if ext == ".docx" else "content.xml").decode("utf-8", "replace")
            return re.sub(r"<[^>]+>", " ", xml)
        except Exception:  # noqa: BLE001
            return ""
    return ""
