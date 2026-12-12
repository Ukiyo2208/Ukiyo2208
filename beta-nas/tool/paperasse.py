"""Outil « Paperasse » : classement automatique des papiers (factures, fiches de paie,
impôts, contrats…). Chaque document est lu (OCR si c'est un scan), reconnu
(doctype.py), renommé « 2026-03-12 EDF - Facture d'énergie.pdf » et rangé dans
PAPERS_DIR/<Catégorie>/<Année>/. Les échéances (« à payer avant le… ») donnent
lieu à des rappels.

Entrées : envoi depuis la page, Scanner, Rangement (Stockage), « Sur le NAS », le dossier
« À classer » (pratique pour un scanner réseau ou le téléphone), et les dossiers de catégorie :
un fichier posé directement dans Paperasse/Santé (par exemple) est lu et rangé dans Santé/<Année>/.
Paperasse apprend de tes corrections (reconnaissance.py) et s'aide de l'IA locale du NAS."""

import os
import queue as queue_mod
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import date, datetime, timedelta

from flask import Blueprint, g, jsonify, request, send_file

import activity
import doctype
import reconnaissance
import store
from converter import WORK_DIR, sanitize_name, unique_path

bp = Blueprint("paperasse", __name__)
DOCS_DIR = os.environ.get("DOCS_DIR", "/documents")
PAPERS_DIR = os.environ.get("PAPERS_DIR", os.path.join(DOCS_DIR, "Paperasse"))
WATCH = "À classer"
STAGING = ".a-valider"
TEXTS = store.path("paperasse", "texte")
THUMBS = store.path("paperasse", "miniatures")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff", ".bmp")
ACCEPTED = (".pdf",) + IMAGE_EXT
_queue = queue_mod.Queue()
_status = {}  # id → {name, step, error}
_lock = threading.Lock()


# --- Qui voit quoi -------------------------------------------------------------------------------------
# « prive » : seulement son propriétaire (fiches de paie, santé, banque…) ; « parents » : les comptes parents
# (administrateurs et membres), pas les enfants ; « famille » : tout le monde. Par défaut d'après la catégorie.
VISIBILITES = {"prive": "Moi seul", "parents": "Les parents", "famille": "Toute la famille"}


def visibilite_par_defaut(categorie):
    return doctype.VISIBILITE.get(categorie, "parents")


def _qui(user):
    """{"name", "role"} d'après un nom de compte ou un utilisateur déjà connu."""
    if isinstance(user, dict):
        return user
    import auth
    if auth.mode() != "accounts":
        return {"name": user or "local", "role": "admin"}
    u = auth.find(user) or {}
    return {"name": user, "role": u.get("role", "member")}


def peut_voir(doc, user):
    import auth
    if auth.mode() != "accounts":  # un seul utilisateur : tout est à lui
        return True
    u = _qui(user)
    vis = doc.get("visibilite") or visibilite_par_defaut(doc.get("category"))
    proprio = doc.get("proprietaire")
    if proprio and proprio == u.get("name"):
        return True
    if vis == "famille":
        return True
    if u.get("role") == "child":
        return False
    return vis == "parents" or (vis == "prive" and not proprio)  # privé sans propriétaire : les parents


def visibles(user):
    """Les documents que ce compte peut voir."""
    return [d for d in load()["docs"].values() if peut_voir(d, user)]


def courant():
    """Le compte de la requête en cours (None en tâche de fond)."""
    from flask import has_request_context
    return getattr(g, "user", None) if has_request_context() else None


def pour_moi():
    """Les documents visibles par le compte de la requête (tous en tâche de fond) : pour les autres outils."""
    u = courant()
    return visibles(u) if u else list(load()["docs"].values())


def destinataires(doc):
    """À qui envoyer une notification sur ce document (noms de comptes, ou « * » pour tout le monde)."""
    import auth
    if auth.mode() != "accounts":
        return ["*"]
    vis = doc.get("visibilite") or visibilite_par_defaut(doc.get("category"))
    if vis == "famille":
        return ["*"]
    if vis == "prive" and doc.get("proprietaire"):
        return [doc["proprietaire"]]
    return [u["name"] for u in auth.users() if u.get("role") != "child"]


def _doc_visible(doc_id):
    doc = load()["docs"].get(doc_id)
    if not doc or not peut_voir(doc, g.user):
        raise ValueError("Document introuvable")
    return doc


def load():
    return store.load("paperasse", {"docs": {}, "settings": {"auto": False}})


def save_doc(doc):
    store.update("paperasse", {"docs": {}, "settings": {"auto": False}}, lambda d: d["docs"].__setitem__(doc["id"], doc))


def abs_path(doc):
    return os.path.join(PAPERS_DIR, doc["path"])


def _set(job, **kw):
    with _lock:
        if job in _status:
            _status[job].update(kw)


# --- Traitement d'un document -------------------------------------------------

def to_pdf(src, dst):
    """Image (photo, scan) → PDF d'une page."""
    from PIL import Image, ImageOps
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    img.save(dst, "PDF", resolution=200.0)


def thumb(doc_id, pdf):
    os.makedirs(THUMBS, exist_ok=True)
    base = os.path.join(THUMBS, doc_id)
    subprocess.run(["pdftoppm", "-jpeg", "-r", "50", "-scale-to", "480", "-f", "1", "-l", "1", "-singlefile", pdf, base],
                   capture_output=True, timeout=60)


def process(job, src, name, user, source):
    import rangements
    photo = source in ("scan", "photo")  # photo prise au téléphone : on dit où le papier a été rangé
    work = os.path.join(WORK_DIR, f"paperasse-{job}")
    os.makedirs(work, exist_ok=True)
    try:
        emp_source = rangements.empreinte(src)
        pareil = rangements.identique(emp_source)
        if pareil:  # exactement le même fichier est déjà dans Paperasse
            _presets.pop(job, None)
            rangements.mettre_de_cote(src, name)
            _set(job, step="Déjà dans Paperasse", done=True, doc=pareil["id"])
            activity.log(user, "paperasse", f"« {name} » est déjà dans Paperasse ({pareil.get('name')}) : copie mise de côté dans la corbeille",
                         f"#/paperasse/doc/{pareil['id']}", push=False)
            return
        ext = os.path.splitext(name)[1].lower()
        pdf = os.path.join(work, "doc.pdf")
        if ext in IMAGE_EXT:
            _set(job, step="Conversion en PDF")
            to_pdf(src, pdf)
        else:
            shutil.copy(src, pdf)
        text = doctype.pdf_text(pdf)
        if not doctype.lisible(text):  # scan sans texte, ou texte illisible : OCR → PDF cherchable
            _set(job, step="Lecture du texte (OCR)")
            out, side = os.path.join(work, "ocr.pdf"), os.path.join(work, "ocr.txt")
            if doctype.ocr_pdf(pdf, out, side, force=True) and os.path.exists(out):
                pdf = out
                lu = open(side, encoding="utf-8", errors="replace").read() if os.path.exists(side) else doctype.pdf_text(out)
                text = lu if len(lu.strip()) >= len(text.strip()) * .5 or not text.strip() else text
        emp_texte = rangements.empreinte_texte(text)
        pareil = rangements.identique(emp_texte, "empreinte_texte") if emp_texte else None
        if pareil:  # même contenu (même PDF réenregistré, renommé…)
            _presets.pop(job, None)
            rangements.mettre_de_cote(src, name)
            _set(job, step="Déjà dans Paperasse", done=True, doc=pareil["id"])
            activity.log(user, "paperasse", f"« {name} » a le même contenu que {pareil.get('name')} : copie mise de côté dans la corbeille",
                         f"#/paperasse/doc/{pareil['id']}", push=False)
            return
        _set(job, step="Reconnaissance")
        info = reconnaissance.reconnaitre(text, name, ia=job not in _presets or not _presets[job].get("category"))
        doc_id = uuid.uuid4().hex[:10]
        staging = os.path.join(PAPERS_DIR, STAGING)
        os.makedirs(staging, exist_ok=True)
        dest = os.path.join(staging, doc_id + ".pdf")
        shutil.move(pdf, dest)
        os.makedirs(TEXTS, exist_ok=True)
        with open(os.path.join(TEXTS, doc_id + ".txt"), "w", encoding="utf-8") as f:
            f.write(text[:500_000])
        thumb(doc_id, dest)
        doc = {"id": doc_id, "status": "inbox", "path": os.path.relpath(dest, PAPERS_DIR), "original": name, "source": source,
               "added_by": user, "added": time.time(), "pages": page_count(dest), "paid": False, "notes": "",
               **{k: info[k] for k in ("type", "category", "issuer", "date", "due", "amount", "title", "confidence")}, "expire": info.get("expire"),
               "proprietaire": None if user in ("*", None) else user, "visibilite": visibilite_par_defaut(info["category"]),
               "source_reco": info.get("source"), "empreinte_source": emp_source, "empreinte_texte": emp_texte,
               "empreinte": rangements.empreinte(dest), "name": info["suggested_name"]}
        sosie = rangements.sosie(doc)
        if sosie:  # même émetteur, même date, même montant : peut-être un doublon (scan d'un papier déjà là)
            doc["doublon_possible"] = sosie["id"]
        save_doc(doc)
        if sosie:
            _presets.pop(job, None)
            activity.log(user, "paperasse", f"À vérifier : « {name} » ressemble à {sosie.get('name')} (doublon ?)", "#/paperasse", push=False)
        elif job in _presets:  # déjà validé (« Sur le NAS », dossier de catégorie) : rangé tout de suite
            preset = _presets.pop(job)
            doc = file_doc(doc_id, {k: v for k, v in preset.items() if k != "apprendre"}, apprendre=preset.get("apprendre", True))
            activity.log(user, "paperasse", f"Rangé : {doc['name']} ({doc['category']})", "#/paperasse/docs", push=photo)
        elif load()["settings"].get("auto") and info["confidence"] == "haute":
            doc = file_doc(doc_id, {"auto": True})
            annoncer(doc, (f"📷 Rangé dans {os.path.dirname(doc.get('path') or '') or doc['category']} : {doc['name']}" if photo
                           else f"Classé automatiquement : {doc['name']} ({doc['category']})"), f"#/paperasse/doc/{doc_id}", push=photo,
                     title="Paperasse · scan rangé" if photo else None)
        else:
            activity.log(user, "paperasse", ("📷 Je propose de le ranger dans " + info["category"] + " : " if photo else "Document à valider : ")
                         + f"{info['title']}{' · ' + info['issuer'] if info['issuer'] else ''}" + (" (touche pour valider)" if photo else ""),
                         "#/paperasse", push=source == "watch" or photo, title="Paperasse · scan à valider" if photo else None)
        _set(job, step="Terminé", done=True, doc=doc_id)
    except Exception as e:  # noqa: BLE001
        _set(job, step="Échec", error=str(e)[:300], done=True)
        activity.log(user, "paperasse", f"Impossible de traiter « {name} » : {e}", "#/paperasse", "err", push=False)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def page_count(pdf):
    try:
        import pikepdf
        with pikepdf.open(pdf) as p:
            return len(p.pages)
    except Exception:  # noqa: BLE001
        return None


def worker():
    while True:
        try:  # une erreur passagère ne doit pas arrêter la boucle pour toujours
            job, src, name, user, source, cleanup = _queue.get()
            try:
                process(job, src, name, user, source)
            finally:
                if cleanup:
                    try:
                        os.remove(src)
                    except OSError:
                        pass
            _queue.task_done()
        except Exception as e:  # noqa: BLE001
            print("paperasse.worker :", e, flush=True)
            time.sleep(1)


def enqueue(src, name, user, source="upload", cleanup=True, preset=None):
    """Ajoute un fichier à traiter ; src est copié/déplacé par l'appelant dans un endroit temporaire.
    preset : document déjà validé, rangé dès qu'il est lu avec ces champs (ex. {"category": "Santé"})."""
    if not name.lower().endswith(ACCEPTED):
        raise ValueError(f"« {name} » : seuls les PDF et les images (photo, scan) sont acceptés")
    job = uuid.uuid4().hex[:10]
    if preset is not None:
        _presets[job] = preset
    with _lock:
        _status[job] = {"id": job, "name": name, "step": "En attente", "error": None, "done": False, "at": time.time()}
    _queue.put((job, src, name, user, source, cleanup))
    return job


# Documents déjà validés (proposition « Sur le NAS » acceptée) : rangés dès qu'ils sont lus, avec ces réglages
_presets = {}


def ingest_file(path, user, source="rangement", move=True, preset=None):
    """Envoie un fichier du NAS vers Paperasse (déplacé ou copié dans la file). preset : document déjà validé,
    rangé tout de suite avec ces champs (ex. {"category": "Santé"})."""
    tmp_dir = os.path.join(WORK_DIR, "paperasse-entrants")
    os.makedirs(tmp_dir, exist_ok=True)
    tmp = os.path.join(tmp_dir, uuid.uuid4().hex[:8] + os.path.splitext(path)[1].lower())
    (shutil.move if move else shutil.copy2)(path, tmp)
    return enqueue(tmp, os.path.basename(path), user, source, preset=preset)


def folder_for(doc):
    cat = doc.get("category") if doc.get("category") in doctype.CATEGORY_NAMES else "Autres"
    year = (doc.get("date") or "")[:4] or str(datetime.now().year)
    return os.path.join(PAPERS_DIR, cat, year)


def clean_name(name):
    name = sanitize_name(re.sub(r'[\\/:*?"<>|]+', " ", name or "").strip()) or "Document"
    return name if name.lower().endswith(".pdf") else name + ".pdf"


def file_doc(doc_id, fields, apprendre=False):
    """Range un document (déplacé dans <Catégorie>/<Année>/). apprendre : c'est toi qui l'as classé, Paperasse
    retient son émetteur pour reconnaître les suivants."""
    doc = load()["docs"].get(doc_id)
    if not doc:
        raise ValueError("Document introuvable")
    apply_fields(doc, fields)
    doc["auto"] = bool(fields.get("auto"))  # classé par le classement automatique (et non par toi)
    doc.pop("doublon_possible", None) if apprendre else None
    folder = folder_for(doc)
    os.makedirs(folder, exist_ok=True)
    src = abs_path(doc)
    wanted = clean_name(doc["name"])
    if os.path.dirname(src) == folder and os.path.basename(src) == wanted:
        dest = src
    else:
        dest = unique_path(folder, wanted)
        shutil.move(src, dest)
    doc.update(path=os.path.relpath(dest, PAPERS_DIR), name=os.path.basename(dest), status="filed", filed=time.time())
    save_doc(doc)
    if apprendre:
        doc["valide"] = True  # classé ou corrigé par toi : le tri global ne le contredit pas sur de simples mots-clés
        save_doc(doc)
        reconnaissance.apprendre(doc.get("category"), doc.get("type"), doc.get("issuer"))
    try:
        import files
        files.invalidate()
    except Exception:  # noqa: BLE001
        pass
    return doc


def apply_fields(doc, f):
    for key in ("title", "issuer", "type", "notes", "name"):
        if key in f:
            doc[key] = str(f[key] or "").strip()[:200] or None
    if "category" in f and f["category"] in doctype.CATEGORY_NAMES:
        if f["category"] != doc.get("category") and not doc.get("visibilite_choisie"):
            doc["visibilite"] = visibilite_par_defaut(f["category"])  # la visibilité suit la catégorie tant que tu ne l'as pas choisie
        doc["category"] = f["category"]
    if f.get("visibilite") in VISIBILITES:
        doc["visibilite"], doc["visibilite_choisie"] = f["visibilite"], True
    for key in ("date", "due", "expire"):
        if key in f:
            v = str(f[key] or "")
            doc[key] = v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else None
    if "amount" in f:
        try:
            doc["amount"] = round(float(str(f["amount"]).replace(",", ".")), 2) if str(f["amount"]).strip() else None
        except ValueError:
            raise ValueError("Montant invalide") from None
    if "paid" in f:
        doc["paid"] = bool(f["paid"])
    if not doc.get("name"):
        doc["name"] = doctype.suggested_name(doc.get("type") or "Document", doc.get("issuer"), doc.get("date"), "doc.pdf")


# --- Dossier « À classer » et rappels d'échéances -------------------------------

LISEZ_MOI = """PAPERASSE : TES PAPIERS, RANGÉS COMME DANS BÊTA TOOL
==================================================

Ce dossier est celui de Paperasse (Bêta Tool › Paperasse). Il a un dossier par catégorie,
les mêmes que dans Paperasse :

{categories}

Dans chaque catégorie, un dossier par année : Factures/2026/2026-03-12 EDF - Facture d'énergie.pdf

POUR RANGER UN PAPIER À LA MAIN
  Pose le fichier (PDF ou photo) directement dans le dossier de sa catégorie, par exemple Santé/.
  En moins d'une minute, Paperasse le lit, le renomme (date, émetteur, type), le range dans
  Santé/<Année>/ et l'ajoute à Paperasse (recherche, échéances, rappels). Il retient aussi
  l'émetteur : les prochains papiers du même émetteur seront reconnus tout seuls.

POUR LAISSER PAPERASSE CHOISIR
  Pose le fichier dans « À classer » (pratique pour un scanner réseau ou le téléphone).
  Paperasse le reconnaît et le propose dans l'onglet « À valider » (ou le range tout seul si le
  classement automatique est activé et qu'il est sûr de lui).

LES PAPIERS DÉJÀ AILLEURS SUR LE NAS
  Bêta Tool › Paperasse › « Sur le NAS » les trouve chaque nuit et propose de les ranger ici.

QUI VOIT QUOI DANS BÊTA TOOL
  Avec des comptes, Travail (fiches de paie), Santé et Banque sont privés : seul leur propriétaire
  les voit. Les papiers de la maison (factures, logement, maison, assurances…) sont pour les parents,
  Scolarité pour toute la famille. Ça se change dans la fiche de chaque papier.
  Ce dossier-ci, lui, n'est pas protégé par Bêta Tool : règle les droits du dossier partagé dans
  le système du NAS si d'autres personnes y ont accès.

À NE PAS FAIRE
  Ne renomme pas et ne déplace pas les fichiers déjà rangés dans les dossiers d'années : fais-le
  depuis Paperasse (sinon Paperasse ne les retrouve plus). Le dossier « .a-valider » est interne.

Ce fichier est réécrit par Bêta Tool à chaque démarrage.
"""


def preparer_dossiers():
    """Un dossier par catégorie de Paperasse (les mêmes onglets), « À classer », et le LISEZ-MOI qui explique tout."""
    os.makedirs(os.path.join(PAPERS_DIR, WATCH), exist_ok=True)
    for cat in doctype.CATEGORY_NAMES:
        os.makedirs(os.path.join(PAPERS_DIR, cat), exist_ok=True)
    liste = "\n".join(f"  {cat:<22} {EXEMPLES.get(cat, '')}" for cat in doctype.CATEGORY_NAMES)
    liste += f"\n  {WATCH:<22} papiers à reconnaître (Paperasse choisit la catégorie)"
    try:
        with open(os.path.join(PAPERS_DIR, "LISEZ-MOI.txt"), "w", encoding="utf-8") as f:
            f.write(LISEZ_MOI.format(categories=liste))
    except OSError as e:
        print("paperasse lisez-moi", e)


EXEMPLES = {"Factures": "électricité, gaz, eau, internet, téléphone…", "Impôts": "avis d'impôt, taxe foncière, taxe d'habitation",
            "Banque": "relevés, prêts, crédits", "Travail": "fiches de paie, contrats, attestations",
            "Santé": "ordonnances, remboursements, comptes rendus", "Logement": "bail, quittances, copropriété",
            "Maison": "devis, travaux, entretien (chaudière, ramonage), électroménager",
            "Abonnements": "streaming, salle de sport, presse, résiliations",
            "Assurances": "attestations, avis d'échéance, sinistres", "Véhicule": "carte grise, entretien, amendes",
            "Identité & famille": "papiers d'identité, livret de famille, CAF", "Scolarité": "bulletins, certificats, cantine",
            "Achats & garanties": "tickets, factures d'achat, garanties", "Autres": "le reste"}


def _a_lire(dossier):
    try:
        return [n for n in os.listdir(dossier) if not n.startswith(".") and n.lower().endswith(ACCEPTED)
                and os.path.isfile(os.path.join(dossier, n))]
    except OSError:
        return []


def releve_dossiers(seen):
    """Un passage : « À classer » (Paperasse choisit) et Paperasse/<Catégorie>/ (pas les années : la catégorie est
    celle du dossier). Un fichier n'est pris qu'une fois immobile (scanner ou copie terminés). Renvoie les tâches."""
    taches = []
    sources = [(os.path.join(PAPERS_DIR, WATCH), None)] + [(os.path.join(PAPERS_DIR, c), c) for c in doctype.CATEGORY_NAMES]
    for dossier, categorie in sources:
        for n in _a_lire(dossier):
            p = os.path.join(dossier, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            key = (st.st_size, st.st_mtime)
            if seen.get(p) == key and time.time() - st.st_mtime > 20:
                seen.pop(p, None)
                try:
                    if categorie:
                        taches.append(ingest_file(p, "*", "dossier", preset={"category": categorie, "apprendre": True}))
                    else:
                        taches.append(ingest_file(p, "*", "watch"))
                except Exception as e:  # noqa: BLE001
                    print("paperasse", n, e)
            else:
                seen[p] = key
    return taches


def watcher():
    seen = {}
    while True:
        try:  # une erreur passagère ne doit pas arrêter la boucle pour toujours
            time.sleep(30)
            releve_dossiers(seen)
        except Exception as e:  # noqa: BLE001
            print("paperasse.watcher :", e, flush=True)
            time.sleep(30)


def annoncer(doc, texte, lien, kind="ok", push=True, title=None):
    """Une notification sur un document, seulement aux comptes qui peuvent le voir."""
    for qui in destinataires(doc):
        activity.log(qui, "paperasse", texte, lien, kind, push=push, title=title)


def rappels_du_jour(today=None):
    """Échéances (à payer avant) et expirations (carte d'identité, passeport, assurance…) : [(doc, marque, texte, genre)]."""
    today = today or date.today()
    out = []
    for doc in load()["docs"].values():
        if doc.get("due") and not doc.get("paid"):
            left = (date.fromisoformat(doc["due"]) - today).days
            for mark, cond in (("j7", 0 < left <= 7), ("j1", left == 1), ("j0", left == 0), ("late", left == -3)):
                if cond and mark not in doc.get("reminded", []):
                    when = {"j7": f"dans {left} jours", "j1": "demain", "j0": "aujourd'hui", "late": "il y a 3 jours (en retard)"}[mark]
                    amount = f" ({doc['amount']:.2f} €)".replace(".", ",") if doc.get("amount") else ""
                    out.append((doc, mark, f"Échéance {when} : {doc.get('issuer') or doc.get('title')}{amount}", "err" if mark in ("j0", "late") else "ok"))
                    break
        if doc.get("expire"):
            left = (date.fromisoformat(doc["expire"]) - today).days
            for mark, cond in (("x60", 30 < left <= 60), ("x30", 7 < left <= 30), ("x7", 0 < left <= 7), ("x0", left == 0)):
                if cond and mark not in doc.get("reminded", []):
                    when = "aujourd'hui" if left == 0 else f"dans {left} jours"
                    quoi = doc.get("type") or doc.get("title") or "Un document"
                    out.append((doc, mark, f"{quoi} expire {when} ({date.fromisoformat(doc['expire']).strftime('%d/%m/%Y')}) : pense à le renouveler",
                                "err" if mark in ("x7", "x0") else "ok"))
                    break
    return out


def reminders():
    while True:
        try:  # une erreur passagère ne doit pas arrêter la boucle pour toujours
            changes = []
            for doc, mark, texte, kind in rappels_du_jour():
                annoncer(doc, texte, "#/paperasse/echeances", kind,
                         title="Paperasse · expiration" if mark.startswith("x") else "Paperasse · échéance")
                changes.append((doc["id"], mark))
            if changes:
                def go(d):
                    for doc_id, mark in changes:
                        if doc_id in d["docs"]:
                            d["docs"][doc_id].setdefault("reminded", []).append(mark)
                store.update("paperasse", {"docs": {}, "settings": {"auto": False}}, go)
            time.sleep(3600 * 3)
        except Exception as e:  # noqa: BLE001
            print("paperasse.reminders :", e, flush=True)
            time.sleep(30)


def start():
    preparer_dossiers()
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=watcher, daemon=True).start()
    threading.Thread(target=reminders, daemon=True).start()


def text(doc_id):
    try:
        with open(os.path.join(TEXTS, doc_id + ".txt"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def public(doc):
    return {**doc, "folder": os.path.relpath(os.path.dirname(abs_path(doc)), PAPERS_DIR) if doc["status"] == "filed" else None}


# --- Routes -----------------------------------------------------------------

@bp.get("/api/papers")
def list_docs():
    a = request.args
    docs = visibles(g.user)
    counts = {"inbox": sum(1 for d in docs if d["status"] == "inbox"),
              "categories": {c: sum(1 for d in docs if d["status"] == "filed" and d.get("category") == c) for c in doctype.CATEGORY_NAMES},
              "years": sorted({(d.get("date") or "")[:4] for d in docs if d.get("date")}, reverse=True)}
    status = a.get("status", "filed")
    docs = [d for d in docs if d["status"] == status]
    if a.get("category"):
        docs = [d for d in docs if d.get("category") == a["category"]]
    if a.get("year"):
        docs = [d for d in docs if (d.get("date") or "").startswith(a["year"])]
    q = doctype.plain(a.get("q", "")).strip()
    if q:
        docs = [d for d in docs if q in doctype.plain(" ".join(str(d.get(k) or "") for k in ("title", "issuer", "name", "type", "notes")))
                or q in doctype.plain(text(d["id"]))]
    docs.sort(key=lambda d: (d.get("date") or "", d["added"]), reverse=True)
    with _lock:
        pending = [s for s in _status.values() if not s["done"] or time.time() - s["at"] < 30]
    return jsonify(docs=[public(d) for d in docs[:500]], counts=counts, processing=pending,
                   categories=doctype.CATEGORIES, settings=load()["settings"], watch=os.path.join(os.path.basename(PAPERS_DIR), WATCH))


@bp.post("/api/papers/upload")
def upload():
    files = request.files.getlist("files") or request.files.getlist("file")
    if not files:
        raise ValueError("Aucun fichier")
    tmp_dir = os.path.join(WORK_DIR, "paperasse-entrants")
    os.makedirs(tmp_dir, exist_ok=True)
    jobs = []
    for f in files:
        name = sanitize_name(f.filename or "document.pdf")
        if not name.lower().endswith(ACCEPTED):
            raise ValueError(f"« {name} » : seuls les PDF et les images (photo, scan) sont acceptés")
        tmp = os.path.join(tmp_dir, uuid.uuid4().hex[:8] + os.path.splitext(name)[1].lower())
        f.save(tmp)
        jobs.append(enqueue(tmp, name, g.user["name"], request.form.get("source") or "upload"))
    return jsonify(jobs=jobs)


@bp.get("/api/papers/<doc_id>")
def get_doc(doc_id):
    doc = _doc_visible(doc_id)
    return jsonify({**public(doc), "text": text(doc_id)[:4000], "categories": doctype.CATEGORIES, "visibilites": VISIBILITES})


@bp.put("/api/papers/<doc_id>")
def edit(doc_id):
    d = request.get_json(silent=True) or {}
    doc = _doc_visible(doc_id)
    if d.get("visibilite") and g.user.get("role") == "child" and doc.get("proprietaire") != g.user["name"]:
        d.pop("visibilite")  # un enfant ne change la visibilité que de ses propres papiers
    if not doc.get("proprietaire") and (d.get("visibilite") == "prive" or (d.get("file") and doc["status"] == "inbox")):
        doc["proprietaire"] = g.user["name"]  # celui qui le classe (ou le rend privé) en devient le propriétaire
        save_doc(doc)
    if d.get("file") or doc["status"] == "filed" and any(k in d for k in ("category", "date", "name")):
        return jsonify(public(file_doc(doc_id, d, apprendre=True)))  # (re)classe : déplace le fichier si besoin, et retient
    apply_fields(doc, d)
    save_doc(doc)
    return jsonify(public(doc))


@bp.post("/api/papers/<doc_id>/reanalyze")
def reanalyze(doc_id):
    doc = _doc_visible(doc_id)
    info = reconnaissance.reconnaitre(text(doc_id), doc.get("original") or doc["name"])
    return jsonify(info)


@bp.delete("/api/papers/<doc_id>")
def delete(doc_id):
    _doc_visible(doc_id)
    supprimer(doc_id)
    return jsonify(ok=True)


def supprimer(doc_id, definitif=False):
    """Retire un document de Paperasse ; son fichier va dans la corbeille de Documents (récupérable), ou est effacé
    pour de bon (definitif : une copie identique d'un autre papier)."""
    doc = load()["docs"].get(doc_id)
    if not doc:
        raise ValueError("Document introuvable")
    src = abs_path(doc)
    if os.path.exists(src) and definitif:
        os.remove(src)
    elif os.path.exists(src):
        trash = os.path.join(DOCS_DIR, ".corbeille")
        os.makedirs(trash, exist_ok=True)
        shutil.move(src, unique_path(trash, doc.get("name") or os.path.basename(src)))
    store.update("paperasse", {"docs": {}, "settings": {"auto": False}}, lambda d: d["docs"].pop(doc_id, None))
    for p in (os.path.join(TEXTS, doc_id + ".txt"), os.path.join(THUMBS, doc_id + ".jpg")):
        try:
            os.remove(p)
        except OSError:
            pass


@bp.get("/api/papers/<doc_id>/pdf")
def pdf(doc_id):
    doc = load()["docs"].get(doc_id)
    if not doc or not peut_voir(doc, g.user) or not os.path.exists(abs_path(doc)):
        raise ValueError("Document introuvable")
    return send_file(abs_path(doc), mimetype="application/pdf", download_name=doc.get("name") or "document.pdf",
                     as_attachment=request.args.get("dl") == "1")


@bp.get("/api/papers/<doc_id>/thumb")
def thumbnail(doc_id):
    _doc_visible(doc_id)
    p = os.path.join(THUMBS, doc_id + ".jpg")
    if not os.path.exists(p):
        doc = load()["docs"].get(doc_id)
        if doc and os.path.exists(abs_path(doc)):
            thumb(doc_id, abs_path(doc))
    if not os.path.exists(p):
        return "", 404
    resp = send_file(p, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "max-age=86400"
    return resp


@bp.get("/api/papers/deadlines")
def deadlines():
    out = [public(d) for d in visibles(g.user) if d.get("due") or d.get("expire")]
    out.sort(key=lambda d: (bool(d.get("paid")) and not d.get("expire"), d.get("due") or d.get("expire")))
    return jsonify(out)


@bp.post("/api/papers/<doc_id>/partager")
def partager(doc_id):
    """Lien de partage temporaire (outil Partage) : une copie du PDF, valable N jours, avec mot de passe si voulu.
    Pratique pour envoyer une attestation, un RIB ou une facture sans ouvrir tout Paperasse."""
    import secrets as _secrets

    import drop
    doc = _doc_visible(doc_id)
    if not os.path.exists(abs_path(doc)):
        raise ValueError("Fichier introuvable sur le NAS")
    d = request.get_json(silent=True) or {}
    jours = min(max(float(d.get("jours") or 7), 0.04), 90)
    token = _secrets.token_urlsafe(8)
    dossier = os.path.join(drop.FILES, token)
    os.makedirs(dossier)
    dest = os.path.join(dossier, sanitize_name(doc.get("name") or "document.pdf"))
    shutil.copy2(abs_path(doc), dest)
    mdp = str(d.get("mot_de_passe") or "")
    share = {"token": token, "kind": "send", "owner": g.user["name"], "title": (doc.get("type") or "Document") + (f" · {doc['issuer']}" if doc.get("issuer") else ""),
             "message": str(d.get("message") or "").strip()[:1000], "created": time.time(), "expires": time.time() + jours * 86400,
             "max_downloads": int(d.get("max") or 0) or None, "downloads": 0, "received": 0,
             "password": drop._hash(mdp, token) if mdp else None, "folder": None, "papier": doc_id,
             "items": [{"name": os.path.basename(dest), "size": os.path.getsize(dest), "src": "upload", "path": dest}]}
    store.update("shares", {}, lambda tout: tout.__setitem__(token, share))
    activity.log(g.user["name"], "paperasse", f"Lien de partage créé pour « {doc.get('name')} » ({jours:g} j)", "#/drop", push=False)
    return jsonify(token=token, lien=f"{request.host_url.rstrip('/')}/d/{token}", expire=share["expires"])


@bp.put("/api/papers/settings")
def set_settings():
    f = request.get_json(silent=True) or {}
    patch = {}
    if "auto" in f:
        patch["auto"] = bool(f["auto"])
    if f.get("doublons") in ("supprimer", "corbeille"):
        patch["doublons"] = f["doublons"]
    store.update("paperasse", {"docs": {}, "settings": {"auto": False}}, lambda d: d["settings"].update(patch))
    return jsonify(load()["settings"])


@bp.get("/api/papers/appris")
def learned():
    """Les émetteurs que Paperasse a appris de tes classements."""
    em = reconnaissance.appris().get("emetteurs", {})
    return jsonify(emetteurs=sorted(({"nom": v["nom"], "category": v["category"], "type": v["type"], "n": v.get("n", 1)} for v in em.values()),
                                    key=lambda x: x["nom"].lower()))


@bp.delete("/api/papers/appris")
def forget():
    nom = (request.get_json(silent=True) or {}).get("nom") or request.args.get("nom")
    reconnaissance.oublier(nom)
    return jsonify(ok=True)


@bp.post("/api/papers/approve-all")
def approve_all():
    """Valide tous les documents en attente avec la proposition faite."""
    n = 0
    for doc in [d for d in visibles(g.user) if d["status"] == "inbox"]:
        file_doc(doc["id"], {})
        n += 1
    return jsonify(filed=n)


def search(q, user):
    out = []
    for d in visibles(user):
        hay = doctype.plain(" ".join(str(d.get(k) or "") for k in ("title", "issuer", "name", "type")))
        if doctype.plain(q) in hay:
            out.append({"type": "paper", "title": d.get("name") or d.get("title"), "sub": f"Paperasse · {d.get('category')}", "link": f"#/paperasse/doc/{d['id']}"})
    return out[:8]


def count(user):
    return sum(1 for d in visibles(user) if d["status"] == "inbox") or None


def upcoming(days=60, user=None):
    """Échéances à venir (pour l'agenda et le tableau de bord) ; seulement celles que `user` peut voir s'il est donné."""
    limit = (date.today() + timedelta(days=days)).isoformat()
    docs = visibles(user) if user is not None else load()["docs"].values()
    return [d for d in docs if d.get("due") and not d.get("paid") and d["due"] <= limit]
