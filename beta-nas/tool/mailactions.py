"""Suggestions en haut d'un mail ouvert : ce que Bêta Tool peut faire pour toi d'un clic.

- Ajouter à l'agenda : les dates trouvées dans le mail (rendez-vous, livraison, échéance…), plusieurs à la fois ;
- Suivre le colis : les numéros de suivi trouvés (ceux qui ne sont pas encore suivis) ;
- Ajouter le document : les pièces jointes qui ressemblent à des papiers (PDF, photos, documents) vers
  Paperasse ou le NAS, toujours après une vérification « ce document n'est pas risqué » ;
- Se désinscrire : les newsletters.

La vérification d'une pièce jointe regarde le mail (faux mail ?), le nom du fichier (programme, double extension,
page web, archive…) et son contenu (PDF avec JavaScript ou fichiers cachés, document Office avec macros, archive
protégée ou contenant un programme…). Rien n'est envoyé sur Internet.
"""

import io
import os
import re
import zipfile

DANGER = {"exe", "scr", "com", "bat", "cmd", "pif", "js", "jse", "vbs", "vbe", "wsf", "wsh", "ps1", "psm1", "msi", "msp", "jar",
          "lnk", "hta", "cpl", "reg", "dll", "sys", "iso", "img", "vhd", "vhdx", "apk", "app", "application", "gadget", "msc", "scf",
          "url", "chm", "xll", "inf"}
MACROS = {"docm", "dotm", "xlsm", "xltm", "xlam", "pptm", "potm", "ppsm", "sldm"}
PAGES = {"html", "htm", "shtml", "xhtml", "svg", "mht", "mhtml"}
ARCHIVES = {"zip", "rar", "7z", "gz", "tgz", "tar", "ace", "cab", "arj", "bz2", "xz"}
PAPIERS = {"pdf", "jpg", "jpeg", "png", "heic", "heif", "webp", "tif", "tiff", "doc", "docx", "odt", "xls", "xlsx", "ods",
           "csv", "ofx", "qif", "txt", "rtf"}
NIVEAUX = ["ok", "attention", "danger"]


def _ext(nom):
    return os.path.splitext(nom or "")[1].lower().lstrip(".")


def _pire(a, b):
    return a if NIVEAUX.index(a) >= NIVEAUX.index(b) else b


def risque_nom(nom, niveau_mail="ok"):
    """Première estimation, sans ouvrir le fichier : {niveau, raisons}."""
    niveau, raisons = "ok", []
    ext = _ext(nom)
    parties = (nom or "").lower().split(".")
    if niveau_mail == "phishing":
        niveau, raisons = "danger", ["Le mail ressemble à un faux mail (hameçonnage)"]
    elif niveau_mail == "suspect":
        niveau, raisons = "attention", ["Le mail est signalé comme suspect"]
    if ext in DANGER:
        niveau = "danger"
        raisons.append(f"« .{ext} » est un programme ou un raccourci : il peut installer un virus")
    elif len(parties) > 2 and parties[-2] in PAPIERS and ext not in PAPIERS:
        niveau = "danger"
        raisons.append("Double extension (ex. « facture.pdf.exe ») : déguisé en document")
    elif ext in MACROS:
        niveau = _pire(niveau, "attention")
        raisons.append("Document Office avec macros (petits programmes)")
    elif ext in PAGES:
        niveau = _pire(niveau, "attention")
        raisons.append("Page web en pièce jointe : souvent un faux formulaire de connexion")
    elif ext in ARCHIVES:
        niveau = _pire(niveau, "attention")
        raisons.append("Archive : son contenu est vérifié avant l'ajout")
    return {"niveau": niveau, "raisons": raisons}


def risque_contenu(nom, data, niveau_mail="ok"):
    """Vérification complète, contenu compris (avant d'ajouter le document)."""
    r = risque_nom(nom, niveau_mail)
    niveau, raisons = r["niveau"], list(r["raisons"])
    ext = _ext(nom)
    tete = data[:8]
    if ext == "pdf" or tete.startswith(b"%PDF"):
        if not tete.startswith(b"%PDF"):
            niveau = "danger"
            raisons.append("Le fichier dit être un PDF mais n'en est pas un")
        else:
            marques = {b"/JavaScript": "du JavaScript", b"/JS": "du JavaScript", b"/Launch": "une commande qui lance un programme",
                       b"/EmbeddedFile": "un fichier caché à l'intérieur", b"/RichMedia": "un contenu Flash", b"/XFA": "un formulaire actif"}
            vus = sorted({texte for m, texte in marques.items() if re.search(re.escape(m) + rb"(?![A-Za-z])", data)})
            if vus:
                niveau = _pire(niveau, "danger" if "une commande qui lance un programme" in vus else "attention")
                raisons.append("Ce PDF contient " + ", ".join(vus))
    elif tete.startswith(b"MZ"):
        niveau = "danger"
        raisons.append("C'est un programme Windows, quel que soit son nom")
    elif tete.startswith(b"PK"):  # zip : Office récent (docx, xlsx…) ou archive
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                noms = z.namelist()
                if any(i.flag_bits & 0x1 for i in z.infolist()):
                    niveau = _pire(niveau, "attention")
                    raisons.append("Archive protégée par mot de passe : son contenu ne peut pas être vérifié")
                if any(n.lower().endswith("vbaproject.bin") for n in noms):
                    niveau = _pire(niveau, "attention")
                    raisons.append("Document avec des macros (petits programmes)")
                for n in noms:
                    if n.lower().endswith(".rels"):
                        try:
                            if re.search(rb'TargetMode="External"[^>]*attachedTemplate|attachedTemplate[^>]*TargetMode="External"', z.read(n)):
                                niveau = _pire(niveau, "attention")
                                raisons.append("Le document charge un modèle depuis Internet")
                                break
                        except (KeyError, RuntimeError, zipfile.BadZipFile):
                            pass
                cachés = [n for n in noms if _ext(n) in DANGER]
                if cachés:
                    niveau = "danger"
                    raisons.append("L'archive contient un programme : " + ", ".join(os.path.basename(n) for n in cachés[:3]))
        except zipfile.BadZipFile:
            pass
    elif tete.startswith(b"\xd0\xcf\x11\xe0"):  # ancien Office (doc, xls)
        if b"VBA" in data or b"_VBA_PROJECT" in data or b"Macros" in data:
            niveau = _pire(niveau, "attention")
            raisons.append("Ancien document Office avec des macros")
    elif re.search(rb"<script|<form|<iframe", data[:200000], re.I) and ext in PAGES:
        niveau = "danger"
        raisons.append("Page web avec un formulaire ou un script")
    if not raisons:
        raisons.append("Rien de suspect trouvé (type de fichier, contenu, expéditeur)")
    return {"niveau": niveau, "raisons": raisons}


def suggestions(acc, msg, lu):
    """Ce qu'on peut faire de ce mail : {agenda, colis, documents, desinscrire}. `lu` : le mail lu (mail.read)."""
    out = {"agenda": [], "colis": [], "documents": [], "desinscrire": bool(lu.get("unsubscribe") and not (lu["unsubscribe"] or {}).get("done"))}
    niveau = (lu.get("security") or {}).get("level", "ok")
    if niveau == "phishing":  # faux mail : aucune action proposée, sauf l'avertissement
        out["desinscrire"] = False
        return out
    try:
        import mailplus
        if not lu.get("invite"):
            out["agenda"] = mailplus.dates_du_mail(msg)["candidates"][:8]
    except Exception as e:  # noqa: BLE001
        print("suggestions agenda", e)
    try:
        import colis
        suivis = {p.get("number", "").upper() for p in colis.load(acc["owner"])}
        out["colis"] = [{"transporteur": colis.CARRIERS.get(c, (c.capitalize(),))[0], "code": c, "numero": n}
                        for c, n in colis.find_numbers(msg) if n.upper() not in suivis]
    except Exception as e:  # noqa: BLE001
        print("suggestions colis", e)
    for a in lu.get("attachments") or []:
        if _ext(a.get("name")) in PAPIERS or _ext(a.get("name")) in DANGER | MACROS | PAGES | ARCHIVES:
            out["documents"].append({"n": a["n"], "name": a["name"], "size": a.get("size", 0),
                                     "paperasse": _ext(a["name"]) in {"pdf", "jpg", "jpeg", "png", "heic", "heif", "webp", "tif", "tiff"},
                                     "risque": risque_nom(a["name"], niveau)})
    return out
