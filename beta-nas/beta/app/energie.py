"""Énergie : consommation par appareil et coût en euros (aujourd'hui, hier, ce mois-ci, 30 derniers jours),
d'après les capteurs d'énergie (kWh) et de puissance (W) de Home Assistant et ses statistiques longues.

Le compteur général (Linky, compteur, total…) est montré à part pour ne pas compter deux fois la maison et
ses prises. Prix du kWh : tarif unique ou heures pleines / heures creuses (tarifs.py) ; avec les heures creuses,
les statistiques sont lues heure par heure pour compter chaque kWh à son prix. Et l'historique des capteurs pour les graphiques des fiches.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

_GENERAL = re.compile(r"linky|compteur|general|général|total|maison|grid|reseau|réseau|edf|enedis|teleinfo|téléinfo|"
                      r"house|home_energy|consommation_totale", re.I)
# Ce qui n'est pas de la consommation : production solaire, réinjection, batterie (virtuelle ou non)… MyLight Systems
# nomme ses totaux « total_solar_production », « grid_returned_energy », « total_grid_with/without_battery… ».
_PRODUCTION = re.compile(r"solar|solaire|production|photovolt|\bpv\b|_pv_|panneau", re.I)
_INJECTION = re.compile(r"returned|injection|inject|export|surplus|revente|rendu|feed_?in", re.I)
_A_PART = re.compile(r"without[_ ]battery|sans[_ ]batterie|msb|(?<!with[_ ])battery|(?<!avec[_ ])batterie|autonom|self_?conso|autoconso|green", re.I)
_FACTEURS = {"wh": 0.001, "w/h": 0.001, "kwh": 1.0, "kw/h": 1.0, "mwh": 1000.0}  # « W/h » : écrit ainsi par certaines intégrations
_FACTEURS_W = {"w": 1.0, "kw": 1000.0}


def _nombre(valeur):
    try:
        n = float(valeur)
        return n if n == n else None  # NaN
    except (TypeError, ValueError):
        return None


def role(a: dict) -> str:
    """conso, production (solaire), injection (rendu au réseau) ou a_part (batterie, taux d'autonomie…)."""
    texte = f"{a['id']} {a.get('nom', '')}"
    if _INJECTION.search(texte):
        return "injection"
    if _PRODUCTION.search(texte):
        return "production"
    if _A_PART.search(texte):
        return "a_part"
    return "conso"


def capteurs(appareils: list[dict], tous: bool = False, general: str = "") -> tuple[list[dict], list[dict]]:
    """(capteurs d'énergie en kWh, capteurs de puissance en W) de consommation ; `tous` : aussi la production,
    la réinjection et le reste (champ « role »). `general` : l'entité choisie comme compteur général
    (COMPTEUR_GENERAL, ex. la pince derrière le disjoncteur) ; elle seule l'est alors pour la puissance."""
    energie, puissance = [], []
    for a in appareils:
        if not a["id"].startswith("sensor.") or a.get("etat") in ("unavailable", "unknown"):
            continue
        at = a.get("attr") or {}
        unite = str(at.get("unit_of_measurement") or "").lower()
        classe = at.get("device_class")
        if classe not in ("energy", "power") and not (classe is None and unite in ("w/h", "kw/h")):
            continue
        rl = "conso" if general and a["id"] == general else role(a)
        if rl != "conso" and not tous:
            continue
        if classe != "power" and unite in _FACTEURS:
            energie.append({**a, "facteur": _FACTEURS[unite], "role": rl, "general": rl == "conso" and bool(_GENERAL.search(f"{a['id']} {a['nom']}"))})
        elif classe == "power" and unite in _FACTEURS_W:
            est_general = a["id"] == general if general else rl == "conso" and bool(_GENERAL.search(f"{a['id']} {a['nom']}"))
            puissance.append({**a, "facteur": _FACTEURS_W[unite], "role": rl, "general": est_general})
    return energie, puissance


def _instant(debut) -> datetime:
    """Heure locale du début d'une période de statistiques (millisecondes ou ISO)."""
    if isinstance(debut, (int, float)):
        return datetime.fromtimestamp(debut / 1000).astimezone()
    return datetime.fromisoformat(str(debut).replace("Z", "+00:00")).astimezone()


def _jour(debut) -> str:
    """Date locale (AAAA-MM-JJ) du début d'une période de statistiques (millisecondes ou ISO)."""
    return _instant(debut).date().isoformat()


def bilan(appareils: list[dict], stats: dict[str, list[dict]], tarif, aujourdhui: str | None = None, general: str = "") -> dict:
    """Ce qu'affiche la page Énergie. `stats` : statistiques de Home Assistant ({id: [{start, change}]}), par jour,
    ou par heure pour les heures creuses. `tarif` : un tarifs.Tarif, ou un prix unique du kWh."""
    from .tarifs import Tarif
    if not isinstance(tarif, Tarif):
        tarif = Tarif(None, base=float(tarif))
    hphc = tarif.mode == "hphc"
    aujourdhui = aujourdhui or datetime.now().astimezone().date().isoformat()
    hier = (datetime.fromisoformat(aujourdhui) - timedelta(days=1)).date().isoformat()
    mois = aujourdhui[:7]
    energie, puissance = capteurs(appareils, tous=True, general=general)
    autres = {"production": {}, "injection": {}}
    for c in [c for c in energie if c["role"] in autres]:
        for point in stats.get(c["id"], []):
            change = _nombre(point.get("change"))
            if change is not None and change >= 0:
                j = _jour(point.get("start"))
                autres[c["role"]][j] = autres[c["role"]].get(j, 0) + change * c["facteur"]
    solaire = sum(_nombre(p["etat"]) * p["facteur"] for p in puissance if p["role"] == "production" and _nombre(p["etat"]) is not None)
    a_solaire = any(c["role"] == "production" for c in energie + puissance)
    energie = [c for c in energie if c["role"] == "conso"]
    puissance = [p for p in puissance if p["role"] == "conso"]

    lignes, jours_total, jours_general = [], {}, {}
    eur_total, eur_general, hc_total, hc_general = {}, {}, {}, {}
    for c in energie:
        par_jour: dict[str, float] = {}
        eur_jour: dict[str, float] = {}
        hc_jour: dict[str, float] = {}
        for point in stats.get(c["id"], []):
            change = _nombre(point.get("change"))
            if change is None or change < 0:
                continue
            instant = _instant(point.get("start"))
            j, v = instant.date().isoformat(), change * c["facteur"]
            par_jour[j] = par_jour.get(j, 0) + v
            eur_jour[j] = eur_jour.get(j, 0) + v * (tarif.prix(instant) if hphc else tarif.base)
            if hphc and tarif.creuse(instant):
                hc_jour[j] = hc_jour.get(j, 0) + v
        for source, cible in ((par_jour, jours_general if c["general"] else jours_total),
                              (eur_jour, eur_general if c["general"] else eur_total),
                              (hc_jour, hc_general if c["general"] else hc_total)):
            for j, v in source.items():
                cible[j] = cible.get(j, 0) + v
        lignes.append({
            "id": c["id"], "nom": c["nom"], "piece": c.get("piece", ""), "appareil": c.get("appareil"), "general": c["general"],
            "aujourdhui": round(par_jour.get(aujourdhui, 0), 3), "hier": round(par_jour.get(hier, 0), 3),
            "mois": round(sum(v for j, v in par_jour.items() if j.startswith(mois)), 3),
            "euros_mois": round(sum(v for j, v in eur_jour.items() if j.startswith(mois)), 2),
            "total": _nombre(c.get("etat")) * c["facteur"] if _nombre(c.get("etat")) is not None else None,
        })
    lignes.sort(key=lambda l: (not l["general"], -l["mois"], -l["aujourdhui"]))
    jours = jours_general or jours_total  # le compteur général s'il existe, sinon la somme des appareils
    eur = eur_general if jours_general else eur_total
    hc = hc_general if jours_general else hc_total
    serie = []
    debut = datetime.fromisoformat(aujourdhui) - timedelta(days=29)
    for i in range(30):
        j = (debut + timedelta(days=i)).date().isoformat()
        serie.append({"jour": j, "kwh": round(jours.get(j, 0), 3), "euros": round(eur.get(j, 0), 2), "kwh_hc": round(hc.get(j, 0), 3)})

    puissances = [{"id": p["id"], "nom": p["nom"], "piece": p.get("piece", ""), "general": p["general"],
                   "watts": round(_nombre(p["etat"]) * p["facteur"])} for p in puissance if _nombre(p["etat"]) is not None]
    puissances.sort(key=lambda p: (not p["general"], -p["watts"]))
    generale = next((p["watts"] for p in puissances if p["general"]), None)

    def periode(carte: dict, cle: str) -> float:
        return sum(v for j, v in carte.items() if (j.startswith(mois) if cle == "mois" else j == {"aujourdhui": aujourdhui, "hier": hier}[cle]))

    resume = {cle: {"kwh": round(periode(jours, cle), 2), "euros": round(periode(eur, cle), 2),
                    **({"kwh_hc": round(periode(hc, cle), 2)} if hphc else {}),
                    **({"production_kwh": round(periode(autres["production"], cle), 2),
                        "injection_kwh": round(periode(autres["injection"], cle), 2)} if a_solaire else {})}
              for cle in ("aujourdhui", "hier", "mois")}
    return {"prix_kwh": tarif.moyen(), "tarif": tarif.etat(), "resume": resume, "jours": serie, "appareils": lignes,
            "puissance": {"maintenant": generale if generale is not None else sum(p["watts"] for p in puissances if not p["general"]),
                          "source": "compteur général" if generale is not None else "somme des appareils", "detail": puissances[:30]},
            "compteur_general": bool(jours_general) or generale is not None,
            "solaire": {"watts": round(solaire)} if a_solaire else None}


def points_historique(historique: list[dict], maximum: int = 240) -> list[list]:
    """[[instant ISO, valeur], …] numériques, réduits à `maximum` points (moyenne par paquet)."""
    points = []
    for p in historique:
        v = _nombre(p.get("s", p.get("state")))
        t = p.get("lu", p.get("last_updated", p.get("last_changed")))
        if v is not None and t:
            points.append([t, v])
    if len(points) <= maximum:
        return points
    taille = len(points) / maximum
    reduits = []
    for i in range(maximum):
        paquet = points[int(i * taille):int((i + 1) * taille)] or [points[-1]]
        reduits.append([paquet[-1][0], round(sum(v for _, v in paquet) / len(paquet), 3)])
    return reduits
