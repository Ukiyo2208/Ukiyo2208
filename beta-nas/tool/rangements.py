"""Paperasse : doublons et « Analyser mes rangements ».

Doublons
- à l'arrivée : un fichier identique (ou au contenu identique) déjà dans Paperasse n'est pas ajouté une seconde
  fois, la copie est mise de côté dans la corbeille de Documents ; un papier du même émetteur, à la même date
  et du même montant est signalé « doublon possible » et attend ta décision ;
- à la demande : la liste des doublons déjà rangés, pour en supprimer (corbeille).

Analyser mes rangements (bouton de l'onglet Documents)
1. les fichiers que tu as déplacés toi-même sur le NAS (ex. de Paperasse/Factures/2025 vers Logement/2025) sont
   retrouvés : Paperasse met à jour leur catégorie et apprend l'émetteur ;
2. les fichiers que tu as copiés directement dans un dossier d'année sont ajoutés à Paperasse ;
3. ce qu'il sait est recalculé d'après tous tes rangements (catégorie la plus fréquente par émetteur) ;
4. les papiers du même émetteur rangés ailleurs sont proposés « à reclasser comme les autres » ;
5. les papiers en attente (À valider, Sur le NAS) prennent tout de suite la bonne catégorie ;
6. les doublons sont comptés.
"""

import hashlib
import os
import re
import shutil
import threading
import time
from collections import Counter, defaultdict

from flask import Blueprint, g, jsonify, request

import doctype
import reconnaissance
import store

bp = Blueprint("rangements", __name__)
_etat = {"en_cours": False, "etape": "", "resultat": None, "fin": None}
_verrou = threading.Lock()


def empreinte(path):
    try:
        h = hashlib.sha1()
        with open(path, "rb") as f:
            for bloc in iter(lambda: f.read(1 << 20), b""):
                h.update(bloc)
        return h.hexdigest()
    except OSError:
        return None


def empreinte_texte(texte):
    """Empreinte du contenu (texte sans espaces ni accents) : le même PDF renommé ou réenregistré a la même."""
    plat = re.sub(r"[^a-z0-9]", "", doctype.plain(texte or ""))
    return hashlib.sha1(plat[:30000].encode()).hexdigest() if len(plat) >= 200 else None


def _docs():
    import paperasse
    return paperasse.load()["docs"]


def identique(valeur, champ=None):
    """Le document déjà dans Paperasse dont le fichier (ou le contenu) est identique, ou None."""
    if not valeur:
        return None
    champs = [champ] if champ else ["empreinte", "empreinte_source"]
    return next((d for d in _docs().values() if any(d.get(c) == valeur for c in champs)), None)


def _signature(d):
    k = reconnaissance.cle(d.get("issuer"))
    if not k or not d.get("date") or d.get("amount") is None:
        return None
    return (k, d["date"], round(float(d["amount"]), 2))


def sosie(doc):
    """Un document déjà là du même émetteur, à la même date et du même montant (doublon probable)."""
    sig = _signature(doc)
    if not sig:
        return None
    return next((d for d in _docs().values() if d["id"] != doc["id"] and _signature(d) == sig), None)


def supprimer_doublons():
    """Réglage de Paperasse : les copies identiques sont supprimées (par défaut) ou gardées dans la corbeille."""
    import paperasse
    return paperasse.load()["settings"].get("doublons", "supprimer") == "supprimer"


def effacer_copie(path, garde):
    """Supprime une copie identique (même empreinte qu'un papier rangé : rien n'est perdu). Renvoie True si effacée."""
    import activity
    import paperasse
    try:
        original = paperasse.abs_path(garde) if garde else None
        if not original or not os.path.exists(original) or os.path.samefile(path, original):
            return False  # samefile : le même fichier vu par un autre chemin (volume du NAS monté deux fois) n'est jamais effacé
        if (os.sep + "Paperasse" + os.sep) in path and not path.startswith(paperasse.PAPERS_DIR + os.sep):
            return False  # le dossier Paperasse vu depuis « Sur le NAS » : jamais touché
        if empreinte(path) != (garde.get("empreinte") or empreinte(paperasse.abs_path(garde))):
            return False
        if supprimer_doublons():
            os.remove(path)
        else:
            mettre_de_cote(path, os.path.basename(path), forcer=True)
            os.remove(path)
        activity.log("*", "paperasse", f"Doublon supprimé : {os.path.basename(path)} (identique à {garde.get('name')})", f"#/paperasse/doc/{garde['id']}", push=False)
        return True
    except OSError as e:
        print("paperasse doublon", path, e)
        return False


def mettre_de_cote(src, nom, forcer=False):
    """La copie en double est supprimée (réglage par défaut) ou va dans la corbeille de Documents (récupérable)."""
    import paperasse
    from converter import unique_path
    if not forcer and supprimer_doublons():
        return
    dossier = os.path.join(paperasse.DOCS_DIR, ".corbeille", "Doublons")
    os.makedirs(dossier, exist_ok=True)
    try:
        shutil.copy2(src, unique_path(dossier, nom))
    except OSError as e:
        print("paperasse doublon", e)


def doublons():
    """Groupes de documents rangés en double : identiques, ou même émetteur + date + montant."""
    docs = [d for d in _docs().values() if d["status"] == "filed"]
    groupes, vus = [], set()
    for champ, genre in (("empreinte", "identiques"), ("empreinte_texte", "même contenu")):
        par = defaultdict(list)
        for d in docs:
            if d.get(champ):
                par[d[champ]].append(d)
        for liste in par.values():
            ids = frozenset(d["id"] for d in liste)
            if len(liste) > 1 and ids not in vus:
                vus.add(ids)
                groupes.append({"genre": genre, "docs": liste})
    par = defaultdict(list)
    for d in docs:
        sig = _signature(d)
        if sig:
            par[sig].append(d)
    for liste in par.values():
        ids = frozenset(d["id"] for d in liste)
        if len(liste) > 1 and not any(ids <= v for v in vus):
            vus.add(ids)
            groupes.append({"genre": "probables", "docs": liste})
    for gr in groupes:  # le plus ancien d'abord : c'est celui qu'on garde par défaut
        gr["docs"] = sorted(({k: d.get(k) for k in ("id", "name", "category", "issuer", "date", "amount", "path", "added", "pages")}
                             for d in gr["docs"]), key=lambda d: d.get("added") or 0)
    return groupes


def nettoyer_doublons_identiques():
    """Papiers rangés deux fois à l'identique (même fichier ou même contenu) : le plus ancien reste, les autres sont
    retirés de Paperasse et leur fichier supprimé (ou mis à la corbeille selon le réglage)."""
    import paperasse
    n = 0
    for gr in doublons():
        if gr["genre"] not in ("identiques", "même contenu"):
            continue
        for d in gr["docs"][1:]:
            try:
                paperasse.supprimer(d["id"], definitif=supprimer_doublons())
                n += 1
            except ValueError:
                pass
    return n


# --- Analyser mes rangements ----------------------------------------------------------------------------

def _fichiers_rangés(racine):
    """{chemin relatif: taille} des fichiers dans <Catégorie>/<Année>/… (pas les dossiers internes)."""
    out = {}
    for cat in doctype.CATEGORY_NAMES:
        base = os.path.join(racine, cat)
        for dossier, sous, fichiers in os.walk(base):
            sous[:] = [x for x in sous if not x.startswith(".")]
            if dossier == base:
                continue  # fichiers posés à la racine d'une catégorie : la surveillance de Paperasse s'en occupe
            for f in fichiers:
                if not f.startswith(".") and f.lower().endswith((".pdf",) + tuple(e for e in (".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".webp"))):
                    p = os.path.join(dossier, f)
                    try:
                        out[os.path.relpath(p, racine)] = os.path.getsize(p)
                    except OSError:
                        pass
    return out


def analyser(user):
    import explorateur
    import paperasse
    res = {"deplaces": [], "nouveaux": 0, "appris": 0, "a_reclasser": [], "en_attente_mis_a_jour": 0, "doublons": 0}
    racine = paperasse.PAPERS_DIR
    _etat["etape"] = "Recherche des fichiers déplacés"
    fichiers = _fichiers_rangés(racine)
    connus = {d["path"] for d in _docs().values()}
    par_taille = defaultdict(list)
    for rel, taille in fichiers.items():
        if rel not in connus:
            par_taille[taille].append(rel)
    cache = {}

    def emp(rel):
        if rel not in cache:
            cache[rel] = empreinte(os.path.join(racine, rel))
        return cache[rel]

    retrouves = set()
    for d in list(_docs().values()):
        if d["status"] != "filed":
            continue
        chemin = os.path.join(racine, d["path"])
        if os.path.exists(chemin):
            if not d.get("empreinte"):  # anciens documents : empreinte calculée une fois pour toutes
                d["empreinte"] = empreinte(chemin)
                paperasse.save_doc(d)
            continue
        # fichier absent : déplacé ou renommé par toi sur le NAS ? (même contenu d'abord, sinon même nom)
        inconnus = [r for rels in par_taille.values() for r in rels if r not in retrouves]
        candidat = next((r for r in inconnus if d.get("empreinte") and emp(r) == d["empreinte"]), None) \
            or next((r for r in inconnus if os.path.basename(r) == d.get("name")), None)
        if not candidat:
            continue
        retrouves.add(candidat)
        categorie = candidat.split(os.sep)[0]
        avant = d.get("category")
        d.update(path=candidat, name=os.path.basename(candidat), category=categorie, auto=False)
        if not d.get("empreinte"):
            d["empreinte"] = emp(candidat)
        paperasse.save_doc(d)
        if categorie != avant:
            reconnaissance.apprendre(categorie, d.get("type"), d.get("issuer"))
            res["deplaces"].append({"id": d["id"], "name": d["name"], "de": avant, "vers": categorie})

    _etat["etape"] = "Ajout des fichiers posés dans les dossiers d'années"
    for rels in par_taille.values():
        for rel in rels:
            if rel in retrouves:
                continue
            p = os.path.join(racine, rel)
            garde = identique(emp(rel))
            if garde:  # copie d'un document déjà rangé : supprimée (ou mise à la corbeille selon le réglage)
                if effacer_copie(p, garde):
                    res["doublons_supprimes"] = res.get("doublons_supprimes", 0) + 1
                continue
            try:
                paperasse.ingest_file(p, user, "dossier", move=True, preset={"category": rel.split(os.sep)[0], "apprendre": True})
                res["nouveaux"] += 1
            except Exception as e:  # noqa: BLE001
                print("rangements", rel, e)

    _etat["etape"] = "Apprentissage d'après tous tes rangements"
    votes = defaultdict(Counter)
    noms, types = {}, {}
    for d in _docs().values():
        k = reconnaissance.cle(d.get("issuer"))
        if d["status"] == "filed" and k and not d.get("auto") and d.get("category") not in (None, "Autres"):
            votes[k][d["category"]] += 1
            noms.setdefault(k, d["issuer"])
            types.setdefault((k, d["category"]), d.get("type"))
    majorite = {}
    for k, c in votes.items():
        (cat, n), = c.most_common(1)
        majorite[k] = cat

        def go(data, k=k, cat=cat, n=n):
            data.setdefault("emetteurs", {})[k] = {"nom": noms[k], "category": cat, "type": types.get((k, cat)) or "Document", "n": n}
        store.update("paperasse/appris", {"emetteurs": {}}, go)
        res["appris"] += 1

    _etat["etape"] = "Recherche des papiers similaires"
    for d in _docs().values():
        k = reconnaissance.cle(d.get("issuer"))
        if d["status"] == "filed" and k in majorite and d.get("category") != majorite[k]:
            res["a_reclasser"].append({"id": d["id"], "name": d.get("name"), "issuer": d.get("issuer"), "de": d.get("category"), "vers": majorite[k]})
        elif d["status"] == "inbox" and k in majorite and d.get("category") != majorite[k]:
            d.update(category=majorite[k], confidence="haute", source_reco="appris")
            paperasse.save_doc(d)
            res["en_attente_mis_a_jour"] += 1

    def nas(data):
        n = 0
        for p in data.get("props", {}).values():
            k = reconnaissance.cle(p.get("emetteur"))
            if p.get("outil") == "paperasse" and k in majorite and p.get("categorie") != majorite[k]:
                p.update(categorie=majorite[k], confiance="haute", reconnu_par="appris")
                n += 1
        return n
    res["en_attente_mis_a_jour"] += explorateur.update(nas) or 0
    _etat["etape"] = "Suppression des doublons identiques"
    res["doublons_supprimes"] = res.get("doublons_supprimes", 0) + nettoyer_doublons_identiques()
    res["doublons"] = len(doublons())
    return res


def _lancer(user):
    try:
        _etat["resultat"] = analyser(user)
    except Exception as e:  # noqa: BLE001
        _etat["resultat"] = {"erreur": str(e)[:300]}
        print("rangements", e, flush=True)
    finally:
        _etat.update(en_cours=False, etape="", fin=time.time())


# --- Tri global : tout relire avec ce qui est appris et proposer les corrections ---------------------------

_retri = {"en_cours": False, "fait": 0, "total": 0, "resultat": None, "fin": None}
CHAMPS = {"category": "Catégorie", "type": "Type", "issuer": "Émetteur", "date": "Date", "amount": "Montant", "due": "À payer avant"}


def retrier(ia=False, ia_max=100):
    """Relit chaque papier rangé (son texte est gardé) avec ce que Paperasse a appris, les mots-clés et, si demandé,
    l'IA locale ; renvoie les corrections proposées. Rien n'est changé ici : c'est toi qui appliques."""
    import paperasse
    docs = [d for d in _docs().values() if d["status"] == "filed"]
    _retri.update(total=len(docs), fait=0)
    propositions, budget = [], ia_max
    for d in docs:
        _retri["fait"] += 1
        texte = paperasse.text(d["id"])
        if not texte.strip():
            continue
        demander_ia = ia and budget > 0 and (d.get("category") == "Autres" or not d.get("issuer"))
        if demander_ia:
            budget -= 1
        info = reconnaissance.reconnaitre(texte, d.get("original") or d.get("name") or "", ia=demander_ia)
        appris = info["source"] == "appris"
        changes = {}
        # catégorie et type : d'après ce qui est appris toujours ; d'après les mots-clés ou l'IA seulement si tu n'as pas
        # validé ce papier toi-même et que la reconnaissance est au moins probable
        if info["category"] not in ("Autres", None) and (appris or (not d.get("valide") and info["confidence"] in ("haute", "moyenne"))):
            if info["category"] != d.get("category"):
                changes["category"] = [d.get("category"), info["category"]]
            if info.get("type") and info["type"] != d.get("type") and (appris or d.get("type") in (None, "", "Document")):
                changes["type"] = [d.get("type"), info["type"]]
        for k in ("issuer", "date", "amount", "due"):  # ce qui manque est complété
            if d.get(k) in (None, "") and info.get(k) not in (None, ""):
                changes[k] = [d.get(k), info[k]]
        # papier que tu n'as pas validé toi-même : un émetteur ou une date lus de façon sûre corrigent l'ancienne lecture
        sur = info.get("issuer_source") in ("connu", "forme", "libelle", "IA locale") or appris
        if not d.get("valide") and sur and info.get("issuer") and d.get("issuer") and info["issuer"] != d["issuer"]:
            changes["issuer"] = [d["issuer"], info["issuer"]]
        if not d.get("valide") and info.get("date") and d.get("date") and info["date"] != d["date"] and info.get("type") in doctype.PERIODIQUES:
            changes["date"] = [d["date"], info["date"]]
        apres = {**d, **{k: v[1] for k, v in changes.items()}}
        from datetime import date as _date
        jour = _date.fromisoformat(apres["date"]) if apres.get("date") else None
        genre = apres.get("type") or "Document"
        libelle = doctype.make_title(genre, jour, texte, d.get("original") or "") if genre in doctype.PERIODIQUES or genre == "Document" else genre
        nom = doctype.suggested_name(libelle, apres.get("issuer"), jour, d.get("original") or d.get("name") or "")
        ext = os.path.splitext(d.get("name") or "")[1] or ".pdf"
        nom = os.path.splitext(nom)[0] + ext
        renommer = nom != d.get("name") and (not d.get("valide") or doctype.nom_generique(d.get("name") or ""))
        if not changes and not renommer:
            continue
        propositions.append({"id": d["id"], "name": d.get("name"), "path": d.get("path"), "source": info["source"],
                             "changes": {k: {"label": CHAMPS[k], "avant": v[0], "apres": v[1]} for k, v in changes.items()},
                             "nouveau_nom": nom if renommer or any(k in changes for k in ("category", "type", "issuer", "date")) else None})
    propositions.sort(key=lambda x: (x["source"] != "appris", "category" not in x["changes"], x["name"] or ""))
    return propositions


def _lancer_retri(ia):
    try:
        _retri["resultat"] = {"propositions": retrier(ia)}
    except Exception as e:  # noqa: BLE001
        _retri["resultat"] = {"erreur": str(e)[:300]}
        print("tri global", e, flush=True)
    finally:
        _retri.update(en_cours=False, fin=time.time())


@bp.post("/api/papers/retrier")
def route_retrier():
    ia = bool((request.get_json(silent=True) or {}).get("ia"))
    with _verrou:
        if not _retri["en_cours"]:
            _retri.update(en_cours=True, fait=0, total=0, resultat=None)
            threading.Thread(target=_lancer_retri, args=(ia,), daemon=True).start()
    return jsonify(_filtre(_retri, ("propositions",)))


@bp.get("/api/papers/retrier")
def route_retrier_etat():
    return jsonify(_filtre(_retri, ("propositions",)))


@bp.post("/api/papers/retrier/appliquer")
def route_retrier_appliquer():
    """Applique les corrections choisies (déplace et renomme les fichiers si besoin)."""
    import paperasse
    choix = (request.get_json(silent=True) or {}).get("ids") or []
    props = {p["id"]: p for p in ((_retri.get("resultat") or {}).get("propositions") or [])}
    faits = 0
    for doc_id in choix[:2000]:
        p = props.get(doc_id)
        if not p or not _vu(doc_id):
            continue
        champs = {k: v["apres"] for k, v in p["changes"].items()}
        if p.get("nouveau_nom"):
            champs["name"] = p["nouveau_nom"]
        paperasse.file_doc(doc_id, champs)
        faits += 1
    return jsonify(faits=faits)


# --- Routes -------------------------------------------------------------------------------------------

def _vu(doc_id):
    """Le compte de la requête peut-il voir ce papier ? (papiers privés d'un autre compte : non)"""
    import paperasse
    d = _docs().get(doc_id)
    return bool(d) and paperasse.peut_voir(d, g.user)


def _filtre(etat, cles):
    """Copie de l'état sans les papiers que ce compte ne peut pas voir."""
    res = etat.get("resultat")
    if not isinstance(res, dict):
        return etat
    res = {k: ([x for x in v if _vu(x.get("id"))] if k in cles and isinstance(v, list) else v) for k, v in res.items()}
    return {**etat, "resultat": res}


@bp.post("/api/papers/rangements")
def route_lancer():
    with _verrou:
        if not _etat["en_cours"]:
            _etat.update(en_cours=True, etape="Démarrage", resultat=None)
            threading.Thread(target=_lancer, args=(g.user["name"],), daemon=True).start()
    return jsonify(_filtre(_etat, ("deplaces", "a_reclasser")))


@bp.get("/api/papers/rangements")
def route_etat():
    return jsonify(_filtre(_etat, ("deplaces", "a_reclasser")))


@bp.post("/api/papers/reclasser")
def route_reclasser():
    """Range les papiers choisis dans la catégorie de leurs semblables (d'après ce qui est appris)."""
    import paperasse
    ids = (request.get_json(silent=True) or {}).get("ids") or []
    connus = reconnaissance.appris().get("emetteurs", {})
    faits = 0
    for doc_id in ids[:1000]:
        d = _docs().get(doc_id) if _vu(doc_id) else None
        v = connus.get(reconnaissance.cle((d or {}).get("issuer")))
        if d and v and v["category"] != d.get("category"):
            paperasse.file_doc(doc_id, {"category": v["category"]})
            faits += 1
    return jsonify(faits=faits)


@bp.get("/api/papers/doublons")
def route_doublons():
    return jsonify(groupes=[gr for gr in doublons() if all(_vu(d["id"]) for d in gr["docs"])])


@bp.post("/api/papers/doublons/supprimer")
def route_supprimer_doublons():
    """Supprime les documents choisis (le fichier va dans la corbeille de Documents)."""
    import paperasse
    ids = (request.get_json(silent=True) or {}).get("ids") or []
    identiques = {d["id"] for gr in doublons() if gr["genre"] in ("identiques", "même contenu") for d in gr["docs"]}
    n = 0
    for doc_id in ids[:1000]:
        if _vu(doc_id):  # copie identique : supprimée pour de bon (selon le réglage) ; doublon probable : corbeille
            paperasse.supprimer(doc_id, definitif=doc_id in identiques and supprimer_doublons())
            n += 1
    return jsonify(supprimes=n)


@bp.post("/api/papers/doublons/nettoyer")
def route_nettoyer_doublons():
    """Supprime d'un coup toutes les copies identiques (le plus ancien de chaque groupe reste) et vide les doublons
    mis de côté dans la corbeille."""
    import paperasse
    if g.user.get("role") == "child":
        raise PermissionError("Réservé aux parents")
    n = nettoyer_doublons_identiques()
    cote = os.path.join(paperasse.DOCS_DIR, ".corbeille", "Doublons")
    vides = len(os.listdir(cote)) if os.path.isdir(cote) else 0
    shutil.rmtree(cote, ignore_errors=True)
    return jsonify(supprimes=n, corbeille=vides)
