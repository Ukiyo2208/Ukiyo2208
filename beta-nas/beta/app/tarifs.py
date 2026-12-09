"""Prix de l'électricité : tarif unique (« base ») ou heures pleines / heures creuses.

Réglable dans Bêta home (onglet Énergie › Tarif) ; les valeurs de départ viennent de .env (PRIX_KWH, PRIX_KWH_HP,
PRIX_KWH_HC, HEURES_CREUSES). Les heures creuses sont écrites sur ta facture ou ton espace client (souvent 8 h par
jour, par exemple « 22:00-06:00 » ou « 01:30-07:30,12:30-14:30 »). Gardé dans data/beta/tarif.json.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

_PLAGE = re.compile(r"^([01]?\d|2[0-3])[:h]([0-5]\d)\s*-\s*([01]?\d|2[0-3])[:h]([0-5]\d)$")


def lire_plages(texte: str) -> list[tuple[int, int]]:
    """« 22:00-06:00, 12:30-14:30 » → [(1320, 360), (750, 870)] en minutes. ValueError si mal écrit."""
    plages = []
    for morceau in re.split(r"[,;]", texte or ""):
        morceau = morceau.strip()
        if not morceau:
            continue
        m = _PLAGE.match(morceau)
        if not m:
            raise ValueError(f"Plage d'heures creuses mal écrite : « {morceau} » (exemple : 22:00-06:00)")
        debut, fin = int(m.group(1)) * 60 + int(m.group(2)), int(m.group(3)) * 60 + int(m.group(4))
        if debut == fin:
            raise ValueError(f"Plage vide : « {morceau} »")
        plages.append((debut, fin))
    return plages


def ecrire_plages(plages: list[tuple[int, int]]) -> str:
    return ", ".join(f"{d // 60:02d}:{d % 60:02d}-{f // 60:02d}:{f % 60:02d}" for d, f in plages)


def _prix(v, nom: str) -> float:
    try:
        p = float(str(v).replace(",", "."))
    except ValueError:
        raise ValueError(f"Prix {nom} invalide") from None
    if not 0 <= p <= 5:
        raise ValueError(f"Prix {nom} : entre 0 et 5 € le kWh")
    return round(p, 5)


class Tarif:
    def __init__(self, fichier: Path | None, base: float = 0.2516, hp: float = 0.0, hc: float = 0.0,
                 heures_creuses: str = "22:00-06:00"):
        self.fichier = fichier
        self.mode = "hphc" if hp > 0 and hc > 0 else "base"
        self.base, self.hp, self.hc = base, hp or base, hc or base
        try:
            self.plages = lire_plages(heures_creuses) or [(22 * 60, 6 * 60)]
        except ValueError:
            self.plages = [(22 * 60, 6 * 60)]
        if fichier:
            try:
                d = json.loads(fichier.read_text(encoding="utf-8"))
                self.regler(d.get("mode", self.mode), d.get("base", self.base), d.get("hp", self.hp), d.get("hc", self.hc),
                            d.get("heures_creuses", ecrire_plages(self.plages)), sauver=False)
            except (OSError, ValueError, TypeError):
                pass

    def regler(self, mode: str, base, hp, hc, heures_creuses: str, sauver: bool = True) -> None:
        if mode not in ("base", "hphc"):
            raise ValueError("Tarif : « base » ou « hphc »")
        base, hp, hc = _prix(base, "base"), _prix(hp, "heures pleines"), _prix(hc, "heures creuses")
        plages = lire_plages(heures_creuses)
        if mode == "hphc" and not plages:
            raise ValueError("Indique au moins une plage d'heures creuses")
        self.mode, self.base, self.hp, self.hc = mode, base, hp, hc
        self.plages = plages or self.plages
        if sauver and self.fichier:
            try:
                self.fichier.parent.mkdir(parents=True, exist_ok=True)
                self.fichier.write_text(json.dumps(self.etat(), ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass

    def creuse(self, instant: datetime) -> bool:
        if self.mode != "hphc":
            return False
        m = instant.hour * 60 + instant.minute
        return any((d <= m < f) if d < f else (m >= d or m < f) for d, f in self.plages)

    def prix(self, instant: datetime | None = None) -> float:
        if self.mode != "hphc":
            return self.base
        return self.hc if self.creuse(instant or datetime.now()) else self.hp

    def moyen(self) -> float:
        """Prix moyen sur une journée (pour les estimations sans heure précise)."""
        if self.mode != "hphc":
            return self.base
        creuses = sum(((f - d) % 1440) for d, f in self.plages) / 1440
        return round(self.hc * creuses + self.hp * (1 - creuses), 5)

    def etat(self, maintenant: datetime | None = None) -> dict:
        maintenant = maintenant or datetime.now()
        return {"mode": self.mode, "base": self.base, "hp": self.hp, "hc": self.hc, "heures_creuses": ecrire_plages(self.plages),
                "creuse_maintenant": self.creuse(maintenant), "prix_maintenant": self.prix(maintenant)}
