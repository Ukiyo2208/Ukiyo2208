"""Commandes en langage courant, à la voix ou au clavier : « ajoute du lait à la liste de courses »,
« rendez-vous chez le dentiste mardi à 14h », « qu'est-ce que j'ai demain ? », « où est mon colis ? »…

Utilisé par le micro de l'appli (/api/command) et par les Raccourcis iPhone / Google Assistant /
Home Assistant (/api/v1/command avec un jeton). Tout est compris sur le NAS, sans service en ligne."""

import re
import time
import unicodedata
import uuid
from datetime import date, datetime, timedelta

from flask import Blueprint, g, jsonify, request

import settings
import store

bp = Blueprint("commande", __name__)

EXAMPLES = ["Ajoute du lait et des œufs à la liste de courses", "Rendez-vous chez le dentiste mardi à 14h30",
            "Rappelle-moi d'appeler le garage demain à 9h", "Ajoute « réparer le vélo » à la liste Maison", "Qu'est-ce que j'ai demain ?",
            "Où en sont mes colis ?", "Combien j'ai dépensé ce mois-ci ?", "Quel temps fait-il ?", "Résumé de ma journée",
            "Retrouve ma dernière facture EDF", "Combien j'ai payé d'électricité l'an dernier ?", "Quand expire l'assurance de la voiture ?",
            "Le lave-linge est en panne", "Est-ce que la télé est encore sous garantie ?"]


def plain(s):
    s = unicodedata.normalize("NFKD", str(s or "").lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[’']", "'", re.sub(r"\s+", " ", s)).strip(" .!?")


def norm_map(raw):
    """Texte simplifié (minuscules, sans accents) + position de chaque caractère dans le texte d'origine."""
    out, idx = [], []
    for i, ch in enumerate(raw):
        p = unicodedata.normalize("NFKD", ch.lower()).encode("ascii", "ignore").decode() or ("'" if ch in "’" else "")
        for c in p:
            out.append(c)
            idx.append(i)
    idx.append(len(raw))
    return "".join(out), idx


def raw_group(raw, idx, m, n=1):
    """Groupe n d'une recherche faite sur le texte simplifié, recopié depuis le texte d'origine."""
    return raw[idx[m.start(n)]:idx[m.end(n)]] if m.end(n) > m.start(n) else ""


def _split_items(text):
    """« du lait, des œufs et 2 baguettes » → ["lait", "œufs", "2 baguettes"]."""
    parts = re.split(r",|\bet\b|\bpuis\b|\bainsi que\b", text)
    out = []
    for p in parts:
        p = re.sub(r"^\s*(du|de la|de l'|des|de|d'|le|la|les|l'|un|une)\s+", "", p.strip(), flags=re.I).strip(" .«»\"")
        if p:
            out.append(p[:1].upper() + p[1:])
    return out


def _strip_dates(text):
    """Retire les dates et heures d'une phrase pour garder le titre."""
    import datefr
    t = text
    for f in datefr.find(text):
        t = t.replace(f["text"], " ")
    t = re.sub(r"\b(demain|aujourd'hui|apres-demain|après-demain|ce soir|ce matin|ce midi|cet après-midi)\b", " ", t, flags=re.I)
    t = re.sub(r"\b(à|a|vers|pour|le|de|d')\s*$", "", re.sub(r"\s+", " ", t).strip(" ,.")).strip(" ,.")
    return t


def _say_when(start, allday):
    d = start if isinstance(start, date) and not isinstance(start, datetime) else start.date()
    today = date.today()
    day = "aujourd'hui" if d == today else "demain" if d == today + timedelta(days=1) else f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"
    day = day.replace("Monday", "lundi").replace("Tuesday", "mardi").replace("Wednesday", "mercredi").replace("Thursday", "jeudi").replace("Friday", "vendredi").replace("Saturday", "samedi").replace("Sunday", "dimanche")
    for en, fr in (("January", "janvier"), ("February", "février"), ("March", "mars"), ("April", "avril"), ("May", "mai"), ("June", "juin"), ("July", "juillet"),
                   ("August", "août"), ("September", "septembre"), ("October", "octobre"), ("November", "novembre"), ("December", "décembre")):
        day = day.replace(en, fr)
    return day if allday else f"{day} à {start.hour}h{start.minute:02d}".replace("h00", "h")


# --- Actions --------------------------------------------------------------------------------------------------

def add_shopping(user, items):
    import recipes

    def go(data):
        for t in items:
            data["items"].append({"id": uuid.uuid4().hex[:8], "text": t, "aisle": recipes.aisle_of(t), "checked": False, "by": user, "added": time.time()})
        data["updated"] = time.time()
    store.update("courses", {"items": [], "updated": 0}, go)
    return {"speech": f"C'est noté : {', '.join(items)} sur la liste de courses.", "link": "#/recettes/courses", "action": "shopping"}


def add_task(user, text, list_name=None, due=None):
    import taches
    name, it = taches.quick_add(user, text, list_name)
    if due:
        def go(d):
            for l in d["lists"]:
                for i in l["items"]:
                    if i["id"] == it["id"]:
                        i["due"] = due.isoformat()
        store.update("taches", {"lists": []}, go)
    return {"speech": f"J'ai ajouté « {it['text']} » à la liste {name}" + (f" pour {_say_when(due, True)}" if due else "") + ".", "link": "#/taches", "action": "task"}


def add_event(user, title, found, reminder=None):
    import agenda
    f = found[0]
    s = f["start"]
    if f["allday"]:
        d = {"title": title, "allday": True, "start": s.isoformat(), "end": s.isoformat(), "reminder": "-480" if reminder else ""}
    else:
        d = {"title": title, "allday": False, "start": s.strftime("%Y-%m-%dT%H:%M"), "end": (s + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
             "reminder": "0" if reminder else "30"}
    agenda.write_event(user, "personnel", d)
    return {"speech": f"{'Rappel' if reminder else 'Rendez-vous'} « {title} » ajouté {_say_when(s, f['allday'])}.", "link": "#/agenda", "action": "event"}


def agenda_day(user, day):
    import agenda
    s = datetime.combine(day, datetime.min.time())
    evs = [e for e in agenda.all_events(user, s, s + timedelta(days=1)) if not e.get("paid")]
    when = "aujourd'hui" if day == date.today() else "demain" if day == date.today() + timedelta(days=1) else _say_when(day, True)
    if not evs:
        return {"speech": f"Rien de prévu {when}.", "link": "#/agenda", "action": "agenda"}
    parts = []
    for e in evs[:6]:
        parts.append(e["title"] if e["allday"] else f"{e['title']} à {int(e['start'][11:13])}h{e['start'][14:16]}".replace("h00", "h"))
    return {"speech": f"{when.capitalize()}, tu as {len(evs)} chose{'s' if len(evs) > 1 else ''} : " + ", ".join(parts) + ".", "link": "#/agenda", "action": "agenda"}


def parcels(user):
    import colis
    items = colis.brief(user, date.today())
    if not items:
        return {"speech": "Aucun colis en route.", "link": "#/colis", "action": "parcels"}
    return {"speech": " ; ".join(f"{p['text']} : {p['sub']}" for p in items[:5]) + ".", "link": "#/colis", "action": "parcels"}


def spending(user):
    import budget
    d = budget.load(user)
    try:
        import paperasse
        papiers = budget.papiers_du_budget(d, paperasse.visibles(user))
    except Exception:  # noqa: BLE001
        papiers = []
    if not d["tx"] and not papiers:
        return {"speech": "Je n'ai pas encore tes relevés : importe-les dans l'outil Budget.", "link": "#/budget", "action": "budget"}
    s = budget.summary(d, date.today().isoformat()[:7], papiers)
    top = list(s["by_cat"].items())[:2]
    return {"speech": f"Ce mois-ci, tu as dépensé {budget.euros(s['spent'])}" + (f", surtout en {top[0][0].lower()} ({budget.euros(top[0][1])})" if top else "") + ".",
            "link": "#/budget", "action": "budget"}


def weather(user):
    import journee
    w = journee.weather(journee.prefs(user), date.today())
    if not w:
        return {"speech": "Indique ta ville dans Ma journée pour avoir la météo.", "link": "#/journee", "action": "weather"}
    return {"speech": f"{w['label']}, entre {w['min']} et {w['max']} degrés" + (f", {w['rain']} % de risque de pluie" if w.get("rain") else "") + ".", "link": "#/journee", "action": "weather"}


def day_summary(user):
    import journee
    b = journee.build(user)
    return {"speech": journee.summary(b) or "Journée calme, rien de spécial.", "link": "#/journee", "action": "summary"}


PAPIER_RE = re.compile(r"^(?:retrouve|cherche|trouve|ou est|ou sont|ou j'ai mis|montre|ouvre|sors)(?:[- ]moi)?\s+(?:ma |mon |mes |la |le |les |l'|une |un |la derniere |le dernier |ma derniere |mon dernier )?"
                       r"(factures?|papiers?|documents?|fiches? de paie|fiches? de paye|bulletins?(?: de salaire)?|avis|attestations?|contrats?|releves?|devis|quittances?|"
                       r"cartes? (?:grise|d'identite|vitale)|passeport|ordonnances?|certificats?|courriers?|lettres?)\b(.*)$")
VIDES = {"de", "d", "du", "des", "le", "la", "les", "l", "pour", "chez", "a", "au", "aux", "en", "sur", "mon", "ma", "mes", "dernier", "derniere", "s'il", "te", "plait", "stp", "svp"}


def find_paper(user, kind, rest):
    """« Retrouve ma facture EDF », « où est la fiche de paie de mars » : cherche dans les papiers que ce compte peut voir."""
    import datefr
    import paperasse
    mots = [w for w in re.findall(r"[a-z0-9']+", rest) if w not in VIDES]
    annee = next((w for w in mots if re.fullmatch(r"20\d\d", w)), None)
    mois = next((datefr.MONTHS[w] for w in mots if w in datefr.MONTHS), None)
    mots = [w for w in mots if w != annee and w not in datefr.MONTHS]
    genre = kind.split()[0].rstrip("s")
    genre = {"fiche": "paie", "bulletin": "paie", "releve": "releve", "carte": kind.split()[-1]}.get(genre, genre)
    generique = genre in ("papier", "document", "courrier", "lettre")
    trouves = []
    for d in paperasse.visibles(user):
        if d.get("status") != "filed":
            continue
        meta = plain(" ".join(str(d.get(k) or "") for k in ("type", "title", "issuer", "name", "category")))
        if not generique and genre not in meta:
            continue
        if annee and not (d.get("date") or "").startswith(annee):
            continue
        if mois and (d.get("date") or "")[5:7] != f"{mois:02d}":
            continue
        if mots and not all(w in meta or w in plain(paperasse.text(d["id"])[:6000]) for w in mots):
            continue
        trouves.append(d)
    trouves.sort(key=lambda d: (d.get("date") or "", d.get("added") or 0), reverse=True)
    if not trouves:
        return {"speech": "Je n'ai trouvé aucun papier qui corresponde" + (f" à « {' '.join(mots)} »" if mots else "") + ".",
                "link": "#/paperasse/docs", "action": "paper"}
    d = trouves[0]
    quand = f" du {date.fromisoformat(d['date']).strftime('%d/%m/%Y')}" if d.get("date") else ""
    autres = f" J'en ai {len(trouves)} en tout." if len(trouves) > 1 else ""
    return {"speech": f"Voilà : {d.get('type') or 'document'}{' ' + d['issuer'] if d.get('issuer') else ''}{quand}, rangé dans {d.get('category')}.{autres}",
            "link": f"#/paperasse/doc/{d['id']}", "action": "paper", "papers": [{"id": x["id"], "name": x.get("name"), "date": x.get("date")} for x in trouves[:5]]}


# Questions sur les papiers : « combien j'ai payé d'électricité l'an dernier ? », « quand expire l'assurance ? »
SUJETS = {  # mot dit → mots cherchés dans le type, l'émetteur, la catégorie et le titre des papiers
    "electricite": ["electricite", "energie", "edf", "engie", "totalenergies", "enercoop", "ekwateur", "octopus", "mint", "vattenfall", "ilek"],
    "gaz": ["gaz", "energie", "engie", "grdf", "totalenergies"],
    "energie": ["energie", "electricite", "gaz", "edf", "engie", "totalenergies"],
    "eau": ["eau", "veolia", "suez", "saur"],
    "internet": ["internet", "telephone", "box", "orange", "sfr", "free", "bouygues", "sosh", "red"],
    "telephone": ["telephone", "internet", "mobile", "orange", "sfr", "free", "bouygues", "sosh", "red"],
    "assurance": ["assurance"], "loyer": ["loyer", "quittance", "bail"], "impot": ["impot", "taxe", "dgfip"],
    "taxe fonciere": ["fonciere"], "taxe d'habitation": ["habitation"], "credit": ["credit", "pret"], "mutuelle": ["mutuelle", "sante"],
    "voiture": ["voiture", "auto", "vehicule", "carte grise"], "creche": ["creche", "garde", "nounou"], "cantine": ["cantine", "scolaire"],
}
PERIODES = r"(l'an dernier|l'annee derniere|l'an passe|cette annee|ce mois-ci|ce mois ci|ce mois|le mois dernier|depuis le debut de l'annee|en (20\d\d))"
TOTAL_RE = re.compile(r"^combien (?:est-ce que |est ce que )?(?:j'ai|ai-je|on a|nous avons|j'ai deja|ca m'a|m'a) ?(?:paye|depense|regle|coute|verse|donne)\s+(?:en |d'|de |du |des |pour |a )?(?:l'|la |le |les |mon |ma |mes )?(.*)$")
EXPIRE_RE = re.compile(r"^(?:quand (?:est-ce qu'|est ce qu')?(?:expire|expirent|se termine|se terminent|finit|arrive a echeance|faut-il renouveler|dois-je renouveler|je dois renouveler|faut renouveler)"
                       r"|(?:c'est )?quand (?:la )?(?:fin|l'echeance|la date d'expiration) d[eu']?|date d'expiration d[eu']?|jusqu'a quand (?:est valable|est valide|vaut))\s*(?:mon |ma |mes |le |la |les |l'|de |du |d')?(.*)$")


def _mots_sujet(texte):
    t = re.sub(r"\s+", " ", texte).strip(" ?")
    for cle, mots in SUJETS.items():
        if re.search(r"\b" + cle + r"s?\b", t):
            return cle, mots
    mots = [w for w in re.findall(r"[a-z0-9']+", t) if w not in VIDES and len(w) > 1]
    return (" ".join(mots), mots) if mots else (None, [])


def _periode(t, today):
    m = re.search(PERIODES, t)
    if not m:
        return None, None, ""
    p = m.group(1)
    if m.group(2):
        y = int(m.group(2))
        return date(y, 1, 1), date(y, 12, 31), f"en {y}"
    if "dernier" in p and "mois" in p:
        fin = today.replace(day=1) - timedelta(days=1)
        return fin.replace(day=1), fin, "le mois dernier"
    if "mois" in p:
        return today.replace(day=1), today, "ce mois-ci"
    if "derniere" in p or "dernier" in p or "passe" in p:
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), f"en {today.year - 1}"
    return date(today.year, 1, 1), today, "cette année"


def _correspond(d, mots):
    meta = plain(" ".join(str(d.get(k) or "") for k in ("type", "title", "issuer", "category", "name")))
    return any(re.search(r"\b" + re.escape(w), meta) for w in mots)


def papers_total(user, t, today=None):
    """Somme des montants des papiers rangés (factures, avis…) d'un sujet sur une période. None si pas une question pour nous."""
    import budget
    import paperasse
    today = today or date.today()
    m = TOTAL_RE.search(t)
    if not m:
        return None
    debut, fin, quand = _periode(m.group(1), today)
    sujet, mots = _mots_sujet(re.sub(PERIODES, "", m.group(1)))
    if not mots:
        return None  # « combien j'ai dépensé ce mois-ci » : c'est le Budget qui répond
    debut, fin, quand = (debut, fin, quand) if debut else (date(today.year - 1, today.month, 1), today, "sur les 12 derniers mois")
    docs = [d for d in paperasse.visibles(user) if d.get("status") == "filed" and d.get("amount") and d.get("date")
            and d.get("type") not in budget.PAS_UNE_DEPENSE and debut.isoformat() <= d["date"] <= fin.isoformat() and _correspond(d, mots)]
    if not docs:
        return {"speech": f"Je n'ai trouvé aucun papier avec un montant pour « {sujet} » {quand}.", "link": "#/paperasse/docs", "action": "paper_total"}
    total = sum(float(d["amount"]) for d in docs)
    emetteurs = sorted({d.get("issuer") for d in docs if d.get("issuer")})
    return {"speech": f"{quand.capitalize()}, {budget.euros(total)} pour {sujet}, sur {len(docs)} papier{'s' if len(docs) > 1 else ''}"
                      + (f" ({', '.join(emetteurs[:3])})" if emetteurs else "") + ".",
            "link": "#/paperasse/docs", "action": "paper_total", "total": round(total, 2), "count": len(docs)}


def papers_expire(user, t, today=None):
    """« Quand expire l'assurance / le passeport ? » : la date d'expiration (ou d'échéance) des papiers rangés."""
    import paperasse
    today = today or date.today()
    m = EXPIRE_RE.search(t)
    if not m:
        return None
    sujet, mots = _mots_sujet(m.group(1))
    if not mots:
        return None
    docs = [d for d in paperasse.visibles(user) if d.get("expire") and _correspond(d, mots)]
    if not docs:
        return {"speech": f"Je ne connais pas de date d'expiration pour « {sujet} ». Ajoute-la sur le papier dans Paperasse.",
                "link": "#/paperasse/echeances", "action": "paper_expire"}
    a_venir = sorted((d for d in docs if d["expire"] >= today.isoformat()), key=lambda d: d["expire"])
    d = a_venir[0] if a_venir else max(docs, key=lambda d: d["expire"])
    jour = date.fromisoformat(d["expire"])
    reste = (jour - today).days
    quoi = d.get("type") or d.get("title") or "Ce papier"
    if d.get("issuer"):
        quoi += f" ({d['issuer']})"
    if reste < 0:
        phrase = f"{quoi} a expiré le {jour.strftime('%d/%m/%Y')}, il y a {-reste} jours."
    else:
        phrase = f"{quoi} expire le {jour.strftime('%d/%m/%Y')}, " + ("aujourd'hui." if reste == 0 else f"dans {reste} jour{'s' if reste > 1 else ''}.")
    if reste <= 60:
        phrase += " Je te le rappellerai aussi 30 et 7 jours avant."
    return {"speech": phrase, "link": f"#/paperasse/doc/{d['id']}", "action": "paper_expire"}


# --- Compréhension ---------------------------------------------------------------------------------------------

# Garantie : « le lave-linge est en panne », « garantie du frigo », « la télé est-elle encore sous garantie ? »
_ART = r"(?:le |la |les |l'|mon |ma |mes |notre |nos |du |de la |de l'|des |de mon |de ma |de notre )?"
GARANTIE_RE = [
    re.compile(r"^(?:j'ai )?(?:un probleme avec |un souci avec )" + _ART + r"(.+?)$"),
    re.compile(r"^" + _ART + r"(.+?) (?:est|sont|semble|semblent) (?:en panne|casse|cassee|casses|mort|morte|hs|foutu|foutue|en rade|en carafe)\b.*$"),
    re.compile(r"^" + _ART + r"(.+?) (?:ne marche plus|ne marchent plus|ne fonctionne plus|ne fonctionnent plus|marche plus|fonctionne plus|ne demarre plus|ne s'allume plus|fuit)\b.*$"),
    re.compile(r"^(?:quelle est |c'est quoi |jusqu'a quand (?:court |va |dure )?)?(?:la )?garantie " + _ART + r"(.+?)$"),
    re.compile(r"^(?:est-ce que |est ce que )?" + _ART + r"(.+?) (?:est|sont|est-il|est-elle|sont-ils|sont-elles)(?: encore| toujours)? sous garantie$"),
    re.compile(r"^(?:jusqu'a quand|quand) " + _ART + r"(.+?) (?:est|sont)(?:-il|-elle|-ils|-elles)? (?:garanti|garantie|garantis|garanties)$"),
]


def _fr(d):
    return date.fromisoformat(d).strftime("%d/%m/%Y")


def warranty(user, objet, today=None):
    """Cherche l'objet dans l'Inventaire (garantie, achat, magasin, n° de série, facture) et sinon une facture dans Paperasse."""
    import inventaire
    today = today or date.today()
    mots = [w for w in re.findall(r"[a-z0-9]+", plain(objet)) if w not in VIDES and len(w) > 1]
    if not mots:
        return None
    racines = [w.rstrip("sx") for w in mots]
    trouves = []
    for it in inventaire.load()["items"]:
        meta = plain(" ".join(str(it.get(k) or "") for k in ("name", "brand", "model", "category", "room")))
        if all(r in meta for r in racines):
            trouves.append(it)
    if not trouves:
        speech = f"Je ne trouve pas « {objet} » dans l'Inventaire."
        r = {"speech": speech, "action": "warranty", "link": "#/inventaire"}
        if settings.enabled("paperasse"):
            import paperasse
            factures = [d for d in paperasse.visibles(user) if d.get("status") == "filed" and "factur" in plain(d.get("type") or d.get("name") or "")
                        and all(x in plain(" ".join(str(d.get(k) or "") for k in ("title", "name", "issuer")) + " " + paperasse.text(d["id"])[:6000]) for x in racines)]
            factures.sort(key=lambda d: d.get("date") or "", reverse=True)
            if factures:
                d = factures[0]
                quand = f" du {_fr(d['date'])}" if d.get("date") else ""
                r = {"speech": speech + f" Mais j'ai une facture{quand}{' de ' + d['issuer'] if d.get('issuer') else ''} qui en parle : je te l'ouvre."
                     + (_legale(d["date"], today) if d.get("date") else ""), "action": "warranty", "link": f"#/paperasse/doc/{d['id']}"}
        return r
    trouves.sort(key=lambda it: (bool(it.get("warranty")), it.get("bought") or ""), reverse=True)
    it = trouves[0]
    nom = " ".join(x for x in (it.get("name"), it.get("brand")) if x)
    achat = (f", acheté le {_fr(it['bought'])}" if it.get("bought") else "") + (f" chez {it['shop']}" if it.get("shop") else "")
    if it.get("warranty"):
        w = date.fromisoformat(it["warranty"])
        if w >= today:
            reste = (w - today).days
            duree = f"{reste} jours" if reste < 62 else f"environ {round(reste / 30.4)} mois"
            phrase = f"Bonne nouvelle : {nom}{achat} est encore garanti jusqu'au {_fr(it['warranty'])}, soit {duree}."
        else:
            phrase = f"{nom}{achat} n'est plus garanti depuis le {_fr(it['warranty'])}."
    elif it.get("bought"):
        phrase = f"{nom}{achat} : je n'ai pas noté de garantie." + _legale(it["bought"], today)
    else:
        phrase = f"Je connais {nom}, mais sans date d'achat ni garantie."
    if it.get("serial"):
        phrase += f" Numéro de série : {it['serial']}."
    if it.get("paper"):
        phrase += " La facture est rangée dans Paperasse."
    elif it.get("warranty") and date.fromisoformat(it["warranty"]) >= today:
        phrase += " Garde la facture sous la main pour le service après-vente."
    autres = len(trouves) - 1
    if autres:
        phrase += f" ({autres} autre{'s' if autres > 1 else ''} objet{'s' if autres > 1 else ''} correspond{'ent' if autres > 1 else ''} aussi.)"
    return {"speech": phrase, "action": "warranty", "link": f"#/paperasse/doc/{it['paper']}" if it.get("paper") else f"#/inventaire/{it['id']}",
            "item": {"id": it["id"], "name": it.get("name"), "warranty": it.get("warranty"), "bought": it.get("bought"), "shop": it.get("shop"), "serial": it.get("serial")}}


def _legale(achat, today):
    """Garantie légale de conformité : 2 ans pour un objet neuf acheté à un vendeur professionnel."""
    a = date.fromisoformat(achat)
    try:
        fin = a.replace(year=a.year + 2)
    except ValueError:
        fin = a.replace(year=a.year + 2, day=28)
    if fin >= today:
        return f" S'il a été acheté neuf à un professionnel, la garantie légale de 2 ans court jusqu'au {fin.strftime('%d/%m/%Y')}."
    return " La garantie légale de 2 ans est terminée."


def run(user, raw):
    import datefr
    raw = re.sub(r"\s+", " ", str(raw or "")).strip(" .!?")[:500]
    t, idx = norm_map(raw)
    if not t:
        raise ValueError("Dis ou écris une commande")
    on = settings.enabled

    # Liste de courses
    m = re.search(r"(?:ajoute|rajoute|mets|met|note|il faut|achete|acheter)\s+(.+?)\s+(?:a|dans|sur)\s+(?:la|ma)\s+liste (?:de |des )?courses?$", t) \
        or re.search(r"^(?:liste de courses|courses)\s*:?\s+(.+)$", t)
    if m and on("recettes"):
        items = _split_items(raw_group(raw, idx, m))
        return add_shopping(user, items)

    # Tâche dans une liste nommée : « ajoute X à la liste Maison »
    m = re.search(r"(?:ajoute|rajoute|mets|note)\s+(.+?)\s+(?:a|dans|sur)\s+(?:la liste|ma liste|mes taches|la liste des taches)\s*(.*)$", t)
    if m and on("taches"):
        text = raw_group(raw, idx, m).strip(" «»\"")
        found = datefr.find(text)
        return add_task(user, _strip_dates(text) or text, m.group(2).strip() or None, found[0]["start"] if found and found[0]["allday"] else None)

    # Rappel : « rappelle-moi de … demain à 9h »
    m = re.search(r"^(?:rappelle[- ]moi|fais[- ]moi penser|n'oublie pas)\s+(?:de |d'|que |a )?(.+)$", t)
    if m:
        rest = re.sub(r"^\s*(rappelle[- ]moi|fais[- ]moi penser|n['’]oublie pas)\s+(de |d['’]|que |à |a )?", "", raw, flags=re.I)
        found = datefr.find(rest)
        title = _strip_dates(rest) or rest
        title = title[:1].upper() + title[1:]
        if found and on("agenda"):
            return add_event(user, title, found, reminder=True)
        if on("taches"):
            return add_task(user, title)

    # Rendez-vous / événement
    m = re.search(r"^(?:ajoute |cree |note |prends |mets )?(?:un |le )?(rendez-vous|rdv|reunion|diner|dejeuner|anniversaire|evenement|rendez vous)\b(.*)$", t)
    if m and on("agenda"):
        found = datefr.find(raw)
        if not found:
            return {"speech": "Pour quand ? Dis par exemple « rendez-vous chez le dentiste mardi à 14h ».", "action": "ask"}
        title = _strip_dates(re.sub(r"^(ajoute|crée|cree|note|prends|mets)\s+(un|le)?\s*", "", raw, flags=re.I))
        title = re.sub(r"^(rdv|rendez vous)\b", "Rendez-vous", title, flags=re.I).strip() or "Rendez-vous"
        return add_event(user, title[:1].upper() + title[1:], found)

    # Questions sur les papiers : totaux et dates d'expiration
    if on("paperasse"):
        for question in (papers_total, papers_expire):
            r = question(user, t)
            if r:
                return r

    # Garantie d'un appareil
    if on("inventaire"):
        for g_re in GARANTIE_RE:
            m = g_re.search(t)
            if m:
                r = warranty(user, raw_group(raw, idx, m))
                if r:
                    return r
                break

    # Retrouver un papier (avant les questions : « retrouve la facture de ma commande »)
    m = PAPIER_RE.search(t)
    if m and on("paperasse"):
        return find_paper(user, m.group(1), m.group(2))

    # Questions
    if re.search(r"(qu'est-ce que|qu est ce que|quoi|programme|planning|agenda).*(aujourd'hui|demain|ce soir|apres-demain)|^(aujourd'hui|demain)\s*\?*$|j'ai quoi", t) and on("agenda"):
        day = date.today() + timedelta(days=2 if "apres-demain" in t else 1 if "demain" in t else 0)
        return agenda_day(user, day)
    if re.search(r"\bcolis\b|livraison|paquet|commande", t) and on("colis"):
        return parcels(user)
    if re.search(r"depense|budget|combien.*(mois|semaine)|argent", t) and on("budget"):
        return spending(user)
    if re.search(r"meteo|temps fait|pleuvoir|pluie|temperature|fait-il|fait il", t) and on("journee"):
        return weather(user)
    if re.search(r"resume|ma journee|bonjour|quoi de neuf", t) and on("journee"):
        return day_summary(user)

    # Par défaut : une tâche (« acheter des piles », « appeler maman »)
    if re.search(r"^(ajoute|rajoute|note|penser a|pense a)\b", t) and on("taches"):
        text = re.sub(r"^(ajoute|rajoute|note|penser à|pense à|penser a|pense a)\s+", "", raw, flags=re.I)
        found = datefr.find(text)
        return add_task(user, _strip_dates(text) or text, None, found[0]["start"] if found and found[0]["allday"] else None)
    return {"speech": "Je n'ai pas compris. Essaie par exemple : « " + EXAMPLES[0] + " » ou « " + EXAMPLES[4] + " ».", "action": "unknown", "examples": EXAMPLES}


@bp.post("/api/command")
def command():
    d = request.get_json(silent=True) or {}
    return jsonify(run(g.user["name"], d.get("text")))


@bp.get("/api/command/examples")
def examples():
    return jsonify(EXAMPLES)
