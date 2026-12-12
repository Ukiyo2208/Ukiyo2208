"""Abonnement électrique et délestage, réglables dans Bêta home › Énergie (plus besoin de toucher au .env).

- puissance de l'abonnement (kVA) : proposée depuis le Linky quand Home Assistant la connaît (PREF, ISOUSC…) ;
- délestage de la borne : marche / arrêt, courant minimum, notification quand la borne est ralentie ;
- alerte quand la maison approche de l'abonnement (même sans voiture en charge), avec les plus gros appareils ;
- pics de puissance de chaque jour (gardés un an) et conseil d'abonnement (trop juste, ou plus grand que besoin) ;
- journal des derniers délestages.
Les réglages vivent dans data/electricite.json ; ABONNEMENT_KVA du .env ne sert plus que de valeur de départ.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

PALIERS_KVA = (3, 6, 9, 12, 15, 18, 24, 30, 36)  # puissances proposées par les fournisseurs (monophasé jusqu'à 12)
SEUILS_ALERTE = (80, 85, 90, 95)
RE_SOUSCRIT = re.compile(r"puissance.?souscrite|isousc|\bpref\b|_pref\b|subscribed.?power|puissance.?de.?r[ée]f[ée]rence", re.I)


@dataclass
class Reglages:
    kva: float = 9.0
    delestage: bool = True  # baisser la borne avant de faire disjoncter
    courant_min: int = 6  # le délestage ne descend pas en dessous (A)
    notifier_delestage: bool = True
    alerte: bool = True  # prévenir quand la maison approche de l'abonnement
    seuil_alerte: int = 90  # % de l'abonnement


@dataclass
class Electricite:
    fichier: Path | None = None
    reglages: Reglages = field(default_factory=Reglages)
    pics: dict = field(default_factory=dict)  # "AAAA-MM-JJ" -> {"w": watts, "t": instant}
    journal: list = field(default_factory=list)  # derniers délestages {debut, fin, w_max, courant_min}
    _au_dessus: int = 0
    _derniere_alerte: float = 0.0

    @classmethod
    def charger(cls, fichier: Path | None, kva_env: float = 9.0) -> "Electricite":
        e = cls(fichier, Reglages(kva=kva_env if kva_env > 0 else 9.0, delestage=kva_env > 0))
        try:
            d = json.loads(fichier.read_text(encoding="utf-8")) if fichier else {}
        except (OSError, ValueError):
            d = {}
        connus = Reglages.__dataclass_fields__
        e.reglages = Reglages(**{**asdict(e.reglages), **{k: v for k, v in (d.get("reglages") or {}).items() if k in connus}})
        e.pics = d.get("pics") or {}
        e.journal = d.get("journal") or []
        return e

    def enregistrer(self) -> None:
        if not self.fichier:
            return
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps({"reglages": asdict(self.reglages), "pics": self.pics, "journal": self.journal},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.fichier)

    # ------------------------------------------------------------ réglages
    @property
    def abonnement_w(self) -> float:
        return self.reglages.kva * 1000

    def regler(self, **champs) -> Reglages:
        r = asdict(self.reglages)
        if "kva" in champs and champs["kva"] is not None:
            kva = float(str(champs["kva"]).replace(",", "."))
            if not 1 <= kva <= 36:
                raise ValueError("La puissance de l'abonnement va de 1 à 36 kVA (elle est sur ta facture).")
            r["kva"] = kva
        if "courant_min" in champs and champs["courant_min"] is not None:
            c = int(champs["courant_min"])
            if not 6 <= c <= 32:
                raise ValueError("Le courant minimum de la borne va de 6 à 32 A.")
            r["courant_min"] = c
        if "seuil_alerte" in champs and champs["seuil_alerte"] is not None:
            s = int(champs["seuil_alerte"])
            if not 50 <= s <= 100:
                raise ValueError("Le seuil d'alerte va de 50 à 100 %.")
            r["seuil_alerte"] = s
        for k in ("delestage", "notifier_delestage", "alerte"):
            if champs.get(k) is not None:
                r[k] = bool(champs[k])
        self.reglages = Reglages(**r)
        self.enregistrer()
        return self.reglages

    # ------------------------------------------------------------ mesures (toutes les 30 s, depuis la veille)
    def noter(self, puissance_w: float | None, maintenant: float | None = None) -> None:
        """Garde le pic de puissance du jour (et un an d'historique)."""
        if puissance_w is None:
            return
        maintenant = time.time() if maintenant is None else maintenant
        jour = datetime.fromtimestamp(maintenant).date().isoformat()
        pic = self.pics.get(jour)
        if not pic or puissance_w > pic["w"] * 1.01:
            self.pics[jour] = {"w": round(puissance_w), "t": round(maintenant)}
            for vieux in sorted(self.pics)[:-400]:
                del self.pics[vieux]
            self.enregistrer()

    def alerte(self, puissance_w: float | None, puissances: list[dict] | None = None, maintenant: float | None = None) -> tuple[str, str] | None:
        """(titre, message) quand la maison reste au-dessus du seuil (deux mesures de suite, au plus toutes les 30 min)."""
        r = self.reglages
        if not r.alerte or puissance_w is None:
            self._au_dessus = 0
            return None
        maintenant = time.time() if maintenant is None else maintenant
        if puissance_w < self.abonnement_w * r.seuil_alerte / 100:
            self._au_dessus = 0
            return None
        self._au_dessus += 1
        if self._au_dessus < 2 or maintenant - self._derniere_alerte < 1800:
            return None
        self._derniere_alerte = maintenant
        gros = sorted((p for p in (puissances or []) if not p.get("general") and p.get("watts", 0) >= 300), key=lambda p: -p["watts"])[:3]
        detail = (" Les plus gourmands : " + ", ".join(f"{p['nom']} {p['watts'] / 1000:.1f} kW".replace(".", ",") for p in gros) + ".") if gros else ""
        part = round(puissance_w / self.abonnement_w * 100)
        return ("⚡ Proche de l'abonnement",
                f"La maison tire {puissance_w / 1000:.1f} kW, soit {part} % de tes {r.kva:g} kVA : le disjoncteur peut sauter."
                .replace(".", ",", 1) + detail)

    def debut_delestage(self, puissance_w: float, courant: int, maintenant: float | None = None) -> None:
        maintenant = time.time() if maintenant is None else maintenant
        if self.journal and self.journal[-1].get("fin") is None:
            dernier = self.journal[-1]
            dernier["w_max"] = max(dernier["w_max"], round(puissance_w))
            dernier["courant_min"] = min(dernier["courant_min"], courant)
        else:
            self.journal.append({"debut": round(maintenant), "fin": None, "w_max": round(puissance_w), "courant_min": courant})
            self.journal = self.journal[-30:]
        self.enregistrer()

    def fin_delestage(self, maintenant: float | None = None) -> None:
        if self.journal and self.journal[-1].get("fin") is None:
            self.journal[-1]["fin"] = round(time.time() if maintenant is None else maintenant)
            self.enregistrer()

    # ------------------------------------------------------------ ce qu'affiche la page
    def pic(self, jours: int, maintenant: float | None = None) -> dict | None:
        maintenant = time.time() if maintenant is None else maintenant
        limite = datetime.fromtimestamp(maintenant - (jours - 1) * 86400).date().isoformat()
        retenus = [(j, p) for j, p in self.pics.items() if j >= limite]
        if not retenus:
            return None
        jour, p = max(retenus, key=lambda x: x[1]["w"])
        return {"jour": jour, "w": p["w"], "t": p["t"]}

    def conseil(self, maintenant: float | None = None) -> str:
        """Abonnement trop juste, ou plus grand que nécessaire, d'après les pics de 30 jours (au moins 14 jours notés)."""
        maintenant = time.time() if maintenant is None else maintenant
        limite = datetime.fromtimestamp(maintenant - 29 * 86400).date().isoformat()
        jours = [p["w"] for j, p in self.pics.items() if j >= limite]
        kva = self.reglages.kva
        if not jours:
            return ""
        pic = max(jours)
        if pic >= self.abonnement_w * 0.95:
            return (f"Ton pic des 30 derniers jours ({pic / 1000:.1f} kW) frôle tes {kva:g} kVA. Le délestage protège la borne ; "
                    "si le disjoncteur saute quand même, décale les gros appareils ou passe au palier au-dessus.").replace(".", ",", 1)
        if len(jours) < 14:
            return f"Encore {14 - len(jours)} jour(s) de mesures avant un conseil sur ton abonnement."
        juste = next((p for p in PALIERS_KVA if p * 1000 * 0.85 >= pic), PALIERS_KVA[-1])
        if juste < kva:
            return (f"Ton pic des 30 derniers jours est de {pic / 1000:.1f} kW : un abonnement à {juste} kVA suffirait "
                    f"(au lieu de {kva:g}), avec un abonnement mensuel moins cher. Pense à la voiture et à l'hiver avant de baisser.").replace(".", ",", 1)
        return f"Ton abonnement de {kva:g} kVA est bien dimensionné (pic des 30 derniers jours : {pic / 1000:.1f} kW).".replace(".", ",", 1)


def kva_detecte(appareils: list[dict]) -> float | None:
    """La puissance souscrite lue sur le Linky dans Home Assistant (PREF en kVA, ou ISOUSC en A), sinon None."""
    for a in appareils:
        if not a["id"].startswith("sensor."):
            continue
        if not RE_SOUSCRIT.search(f"{a['id']} {a.get('nom', '')}"):
            continue
        try:
            v = float(str(a.get("etat")).replace(",", "."))
        except ValueError:
            continue
        unite = str((a.get("attr") or {}).get("unit_of_measurement") or "").lower()
        if unite == "a" or re.search(r"isousc", a["id"], re.I):
            v = v * 0.2  # 30 A -> 6 kVA, 45 A -> 9 kVA, 60 A -> 12 kVA (monophasé)
        elif unite in ("va",):
            v = v / 1000
        if 1 <= v <= 36:
            return round(v, 1)
    return None
