"""Outil « Sauvegardes » (administrateurs) : copie planifiée de dossiers du NAS
vers BACKUP_DIR (disque USB, autre volume…) avec rsync.

- incrémental : un instantané daté par sauvegarde ; les fichiers inchangés sont
  des liens physiques vers l'instantané précédent (chaque version complète ne
  coûte que la place des fichiers modifiés) ; on garde les N derniers ;
- miroir : une seule copie à jour (les suppressions sont répercutées).

Chaque mois, un test de restauration : un fichier tiré au hasard dans la dernière copie est restauré dans
un dossier temporaire et comparé (empreinte SHA-256) à l'original, s'il n'a pas changé depuis. Une
sauvegarde ratée ou un test raté prévient aussi les téléphones (comme les alertes de Santé du NAS)."""

import hashlib
import os
import random
import re
import secrets
import tempfile
import shutil
import subprocess
import threading
import time

from flask import Blueprint, g, jsonify, request

import activity
import roots
import store

bp = Blueprint("backup", __name__)
BACKUP_DIR = os.environ.get("BACKUP_DIR", "/backup")
SNAP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}$")
EXCLUDES = ["@eaDir", "#recycle", ".corbeille", "*.tmp", ".DS_Store", "Thumbs.db"]
running = {}
_run_lock = threading.Lock()


@bp.before_request
def admins_only():
    if g.user["role"] != "admin":
        raise PermissionError("Réservé aux administrateurs")


def jobs():
    return store.load("backups", {"jobs": []})["jobs"]


def target(job):
    return os.path.join(BACKUP_DIR, re.sub(r"[^\w .-]", "_", job["name"]).strip() or job["id"])


def snapshots(job):
    base = target(job)
    if not os.path.isdir(base):
        return []
    return sorted((d for d in os.listdir(base) if SNAP_RE.match(d)), reverse=True)


def rsync(src, dest, link_dest=None, delete=True):
    cmd = ["rsync", "-a", "--stats", "--human-readable", *[f"--exclude={e}" for e in EXCLUDES]]
    if delete:
        cmd.append("--delete")
    if link_dest:
        cmd.append(f"--link-dest={link_dest}")
    os.makedirs(dest, exist_ok=True)
    proc = subprocess.run([*cmd, src.rstrip("/") + "/", dest.rstrip("/") + "/"], capture_output=True, text=True, timeout=24 * 3600)
    if proc.returncode not in (0, 24):  # 24 : des fichiers ont disparu pendant la copie (sans gravité)
        raise RuntimeError((proc.stderr.strip().splitlines() or ["rsync a échoué"])[-1])
    stats = {}
    for line in proc.stdout.splitlines():
        if line.startswith("Number of regular files transferred"):
            stats["files"] = int(re.sub(r"\D", "", line.split(":")[1]) or 0)
        if line.startswith("Total transferred file size"):
            stats["size"] = line.split(":")[1].strip().split(" bytes")[0]
    return stats


def run(job_id, user):
    job = next((j for j in jobs() if j["id"] == job_id), None)
    if not job:
        return
    with _run_lock:
        if job_id in running:
            return
        running[job_id] = time.time()
    started = time.time()
    result = {"at": started, "status": "ok", "files": 0, "size": "0", "message": ""}
    try:
        if not os.path.isdir(BACKUP_DIR):
            raise RuntimeError(f"Destination absente : monte un disque sur {BACKUP_DIR} (voir le README)")
        base = target(job)
        sizes = []
        if job["mode"] == "mirror":
            for rid in job["sources"]:
                st = rsync(roots.get(rid)["path"], os.path.join(base, "miroir", rid))
                result["files"] += st.get("files", 0)
                sizes.append(st.get("size", "0"))
        else:
            previous = snapshots(job)
            snap = os.path.join(base, time.strftime("%Y-%m-%d_%H%M"))
            for rid in job["sources"]:
                link = os.path.join(base, previous[0], rid) if previous and os.path.isdir(os.path.join(base, previous[0], rid)) else None
                st = rsync(roots.get(rid)["path"], os.path.join(snap, rid), link_dest=link)
                result["files"] += st.get("files", 0)
                sizes.append(st.get("size", "0"))
            for old in snapshots(job)[max(1, int(job.get("keep") or 7)):]:
                shutil.rmtree(os.path.join(base, old), ignore_errors=True)
        result["size"] = " + ".join(sizes)
        result["message"] = f"{result['files']} fichier(s) copié(s)"
    except Exception as e:  # noqa: BLE001
        result.update(status="error", message=str(e))
    finally:
        result["duration"] = round(time.time() - started)
        running.pop(job_id, None)

    def save_last(data):
        for j in data["jobs"]:
            if j["id"] == job_id:
                j["last"] = result
    store.update("backups", {"jobs": []}, save_last)
    texte = f"Sauvegarde « {job['name']} » : " + (result["message"] if result["status"] == "ok" else "échec — " + result["message"])
    # une sauvegarde ratée part aussi sur les téléphones (outil « nas », transmis à Discord / Home Assistant)
    activity.log(user or job.get("owner", "*"), "sauvegardes" if result["status"] == "ok" else "nas", texte,
                 "#/sauvegardes", "ok" if result["status"] == "ok" else "err", title="Sauvegardes")


# --- Test de restauration ---------------------------------------------------------------------------

def _empreinte(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def derniere_copie(job):
    """(dossier de la dernière copie, date de la copie) ou (None, None)."""
    base = target(job)
    if job["mode"] == "mirror":
        dossier = os.path.join(base, "miroir")
        return (dossier, (job.get("last") or {}).get("at")) if os.path.isdir(dossier) else (None, None)
    snaps = snapshots(job)
    if not snaps:
        return None, None
    return os.path.join(base, snaps[0]), time.mktime(time.strptime(snaps[0], "%Y-%m-%d_%H%M"))


def tester_restauration(job, rng=None, max_taille=500 * 1024 ** 2):
    """Restaure un fichier au hasard de la dernière copie et le vérifie. {"ok", "message", "fichier", "at"}."""
    rng = rng or random.Random()
    out = {"at": time.time(), "job": job["name"], "ok": False}
    copie, quand = derniere_copie(job)
    if not copie:
        return {**out, "message": f"aucune copie de « {job['name']} » à tester"}
    candidats = []
    for rid in job["sources"]:
        racine = os.path.join(copie, rid)
        for dossier, sous, fichiers in os.walk(racine):
            sous[:] = [x for x in sous if not x.startswith((".", "@", "#"))]
            for nom in fichiers:
                chemin = os.path.join(dossier, nom)
                if os.path.isfile(chemin) and not os.path.islink(chemin) and os.path.getsize(chemin) <= max_taille:
                    candidats.append((rid, os.path.relpath(chemin, racine)))
            if len(candidats) >= 5000:
                break
    if not candidats:
        return {**out, "message": f"la copie de « {job['name']} » est vide"}
    rid, rel = rng.choice(candidats)
    sauve = os.path.join(copie, rid, rel)
    out["fichier"] = rel
    with tempfile.TemporaryDirectory() as tmp:
        restaure = os.path.join(tmp, os.path.basename(rel))
        try:
            shutil.copy2(sauve, restaure)
            e_restaure = _empreinte(restaure)
        except OSError as e:
            return {**out, "message": f"{rel} illisible dans la sauvegarde ({e.strerror or e})"}
    if e_restaure != _empreinte(sauve):
        return {**out, "message": f"{rel} restauré mais différent de la copie"}
    try:
        racine = roots.get(rid)["path"]
    except Exception:  # noqa: BLE001  dossier source retiré depuis
        racine = None
    original = os.path.join(racine, rel) if racine else None
    if original and os.path.isfile(original) and quand and os.path.getmtime(original) <= quand:
        if _empreinte(original) != e_restaure:
            return {**out, "message": f"{rel} : la copie ne correspond pas à l'original (fichier abîmé ?)"}
        return {**out, "ok": True, "message": f"{rel} restauré et identique à l'original"}
    return {**out, "ok": True, "message": f"{rel} restauré et lisible (l'original a changé ou disparu depuis)"}


def restauration_du_mois(maintenant=None):
    """Le 1er dimanche du mois (à partir de 11 h), une fois : un test sur une sauvegarde au hasard."""
    maintenant = maintenant or time.localtime()
    mois = time.strftime("%Y-%m", maintenant)
    etat = store.load("backups/restauration", {})
    if maintenant.tm_wday != 6 or maintenant.tm_mday > 7 or maintenant.tm_hour < 11 or etat.get("mois") == mois:
        return None
    candidats = [j for j in jobs() if (j.get("last") or {}).get("status") == "ok" and j["id"] not in running]
    store.update("backups/restauration", {}, lambda d: d.__setitem__("mois", mois))
    if not candidats:
        return None
    job = random.choice(candidats)
    r = tester_restauration(job)
    store.update("backups/restauration", {}, lambda d: d.__setitem__("dernier", r))
    activity.log(job.get("owner", "*"), "sauvegardes" if r["ok"] else "nas",
                 f"Test de restauration ({r['job']}) : {r['message']}", "#/sauvegardes", "ok" if r["ok"] else "err", title="Test de restauration")
    return r


def scheduler():
    """Vérifie toutes les 30 s si une sauvegarde doit partir (heure et jour programmés)."""
    while True:
        try:  # une erreur passagère ne doit pas arrêter la boucle pour toujours
            time.sleep(30)
            now = time.localtime()
            hhmm = time.strftime("%H:%M", now)
            for j in jobs():
                last = (j.get("last") or {}).get("at", 0)
                if j.get("enabled") and j.get("time") == hhmm and now.tm_wday in j.get("days", []) and time.time() - last > 120:
                    threading.Thread(target=run, args=(j["id"], None), daemon=True).start()
            if not running and now.tm_wday == 6 and now.tm_mday <= 7 and now.tm_hour >= 11:
                threading.Thread(target=restauration_du_mois, args=(now,), daemon=True).start()
        except Exception as e:  # noqa: BLE001
            print("backup.scheduler :", e, flush=True)
            time.sleep(30)


@bp.get("/api/backup")
def overview():
    ok = os.path.isdir(BACKUP_DIR)
    usage = shutil.disk_usage(BACKUP_DIR) if ok else None
    out = []
    for j in jobs():
        out.append({**j, "running": j["id"] in running, "snapshots": snapshots(j)[:30]})
    sources = [{"id": r["id"], "label": r["label"]} for r in roots.all_roots() if r["id"] != "sauvegardes"]
    return jsonify(jobs=out, restauration=store.load("backups/restauration", {}).get("dernier"), sources=sources, dest={"ok": ok, "path": BACKUP_DIR, "free": usage.free if usage else None,
                                                    "total": usage.total if usage else None}, rsync=bool(shutil.which("rsync")))


@bp.post("/api/backup")
def save():
    d = request.get_json(silent=True) or {}
    name = str(d.get("name") or "").strip()[:60]
    sources = [s for s in d.get("sources") or [] if any(r["id"] == s for r in roots.all_roots()) and s != "sauvegardes"]
    if not name or not sources:
        raise ValueError("Donne un nom et choisis au moins un dossier à sauvegarder")
    if not re.fullmatch(r"\d{2}:\d{2}", str(d.get("time") or "")):
        raise ValueError("Heure invalide")
    job = {"id": d.get("id") or secrets.token_hex(4), "name": name, "sources": sources, "mode": "mirror" if d.get("mode") == "mirror" else "incremental",
           "time": d["time"], "days": sorted({int(x) for x in d.get("days", []) if 0 <= int(x) <= 6}), "keep": max(1, min(365, int(d.get("keep") or 7))),
           "enabled": bool(d.get("enabled", True)), "owner": g.user["name"]}

    def go(data):
        old = next((j for j in data["jobs"] if j["id"] == job["id"]), None)
        if old:
            job["last"] = old.get("last")
            data["jobs"][data["jobs"].index(old)] = job
        else:
            data["jobs"].append(job)
    store.update("backups", {"jobs": []}, go)
    return jsonify(job)


@bp.delete("/api/backup/<job_id>")
def delete(job_id):
    store.update("backups", {"jobs": []}, lambda data: data.__setitem__("jobs", [j for j in data["jobs"] if j["id"] != job_id]))
    return jsonify(ok=True, note="Les copies déjà faites restent sur le disque de sauvegarde")


@bp.post("/api/backup/<job_id>/test")
def test_now(job_id):
    """Tester la restauration maintenant (un fichier au hasard de la dernière copie)."""
    job = next((j for j in jobs() if j["id"] == job_id), None)
    if not job:
        raise ValueError("Sauvegarde introuvable")
    r = tester_restauration(job)
    store.update("backups/restauration", {}, lambda d: d.__setitem__("dernier", r))
    return jsonify(r)


@bp.post("/api/backup/<job_id>/run")
def run_now(job_id):
    if job_id in running:
        raise ValueError("Cette sauvegarde est déjà en cours")
    threading.Thread(target=run, args=(job_id, g.user["name"]), daemon=True).start()
    return jsonify(ok=True)


def start():
    threading.Thread(target=scheduler, daemon=True).start()
