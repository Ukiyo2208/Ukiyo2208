"""Éditeur YAML de Bêta Home : les automatisations et les scripts de Home Assistant, lus, modifiés ou écrits à la main.

Plus large que ce que l'IA a le droit d'écrire (toutes les actions de Home Assistant, les templates dans les
déclencheurs et les conditions), avec les limites de sécurité du reste de Bêta : ce qui est enregistré ou lancé
d'ici ne commande jamais une serrure, une porte de garage, un portail ni l'alarme. Lire leur état dans un
déclencheur ou une condition reste possible (« quand la porte de garage s'ouvre, préviens-moi »).

Les actions sont lues en entier, scripts et scènes appelés compris : un service sur une serrure ou l'alarme, un
appareil interdit nommé n'importe où, une action sur une pièce entière qui pourrait toucher le garage, une action
« appareil » sur une serrure, un volet ou l'alarme, ou un template (il pourrait cacher l'un d'eux) sont refusés."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

import yaml

_ENTITE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
DOMAINES_INTERDITS = {"lock", "alarm_control_panel"}
CLASSES_INTERDITES = {"garage", "gate", "door"}  # volets jamais commandés (comme maison.INTERDITS)
NOMS_INTERDITS = re.compile(r"garage|portail|portillon|\bgate\b|serrure|verrou|\block\b|alarme|\balarm\b|digicode", re.I)
CIBLES_LARGES = ("area_id", "floor_id", "label_id", "device_id")
# Sur une pièce, un étage ou une étiquette entière, ces actions pourraient toucher le garage ou le portail
DOMAINES_SANS_CIBLE_LARGE = {"cover", "homeassistant", "switch", "button", "input_button", "valve"}
NOMS_INERTES = {"sensor", "binary_sensor", "weather", "sun", "zone", "person", "device_tracker", "calendar", "event"}


class RefusYaml(ValueError):
    """YAML invalide, ou qui commanderait une serrure, le garage, le portail ou l'alarme."""


def entites_interdites(etats: list[dict]) -> set[str]:
    """Les entités que Bêta ne commande jamais, lues dans /api/states de Home Assistant."""
    out = set()
    for e in etats:
        eid = e.get("entity_id", "")
        attr = e.get("attributes") or {}
        dom = eid.split(".", 1)[0]
        if dom in DOMAINES_INTERDITS:
            out.add(eid)
        elif dom == "cover" and attr.get("device_class") in CLASSES_INTERDITES:
            out.add(eid)
        elif dom not in NOMS_INERTES and NOMS_INTERDITS.search(f"{eid} {attr.get('friendly_name', '')}"):
            out.add(eid)
    return out


def lire(texte: str) -> dict[str, Any]:
    try:
        config = yaml.safe_load(texte or "")
    except yaml.YAMLError as e:
        raise RefusYaml(f"YAML invalide : {e}") from e
    if isinstance(config, list) and len(config) == 1:
        config = config[0]
    if not isinstance(config, dict):
        raise RefusYaml("Le YAML doit décrire un seul objet (alias, triggers, actions…)")
    return config


def _noeuds(x: Any) -> Iterator[Any]:
    yield x
    if isinstance(x, dict):
        for v in x.values():
            yield from _noeuds(v)
    elif isinstance(x, list):
        for v in x:
            yield from _noeuds(v)


def _ids(x: Any) -> list[str]:
    """Les identifiants d'entité contenus dans une valeur (chaîne, liste, « a, b »)."""
    if isinstance(x, str):
        return [p.strip() for p in x.split(",") if _ENTITE.match(p.strip())]
    if isinstance(x, list):
        return [i for v in x for i in _ids(v)]
    return []


def actions_de(config: dict, sorte: str) -> Any:
    if sorte == "script":
        return config.get("sequence")
    a = config.get("actions")
    return a if a is not None else config.get("action")


def controler(config: dict, sorte: str, interdites: set[str]) -> tuple[set[str], set[str]]:
    """Vérifie une automatisation (sorte « automation ») ou un script (« script »).
    Renvoie (scripts appelés, scènes activées), à vérifier à leur tour. RefusYaml si quelque chose sort du cadre."""
    if sorte == "automation":
        if not (config.get("triggers") or config.get("trigger")):
            raise RefusYaml("Aucun déclencheur (triggers)")
    actions = actions_de(config, sorte)
    if not actions:
        raise RefusYaml("Aucune action (sequence)" if sorte == "script" else "Aucune action (actions)")
    brut = json.dumps(actions, ensure_ascii=False, default=str)
    if "{{" in brut or "{%" in brut:
        raise RefusYaml("Pas de template dans les actions (ils pourraient viser une serrure ou le garage). "
                        "Les templates restent possibles dans les déclencheurs et les conditions.")
    scripts, scenes = set(), set()
    for n in _noeuds(actions):
        if isinstance(n, str) and n in interdites:
            raise RefusYaml(f"{n} : serrures, garage, portail et alarme ne se commandent jamais depuis Bêta")
        if not isinstance(n, dict):
            continue
        service = n.get("action") if isinstance(n.get("action"), str) else n.get("service")
        if isinstance(service, str) and _ENTITE.match(service):
            dom, nom = service.split(".", 1)
            if dom in DOMAINES_INTERDITS:
                raise RefusYaml(f"Action interdite pour ta sécurité : {service}")
            cibles = [c for c in (n, n.get("target"), n.get("data")) if isinstance(c, dict)]
            if dom in DOMAINES_SANS_CIBLE_LARGE and any(k in c for c in cibles for k in CIBLES_LARGES):
                raise RefusYaml(f"{service} sur une pièce, un étage, une étiquette ou un appareil entier : choisis les "
                                "entités une par une (ainsi le garage et le portail ne sont jamais touchés)")
            ids = [i for c in cibles for i in _ids(c.get("entity_id"))]
            if dom == "script" and nom not in ("turn_on", "turn_off", "toggle", "reload"):
                scripts.add(service)
            scripts.update(i for i in ids if i.startswith("script."))
            scenes.update(i for i in ids if i.startswith("scene."))
        elif "device_id" in n and "type" in n and n.get("domain") in DOMAINES_INTERDITS | {"cover"}:
            raise RefusYaml("Action « appareil » sur une serrure, un volet ou l'alarme : utilise plutôt l'action "
                            "cover.… avec l'entité du volet (les portes de garage et portails restent interdits)")
    return scripts, scenes


def scene_sure(etat_scene: dict | None, interdites: set[str]) -> None:
    """Une scène règle plusieurs appareils d'un coup : aucun ne doit être interdit."""
    membres = ((etat_scene or {}).get("attributes") or {}).get("entity_id") or []
    mauvais = sorted(set(_ids(membres)) & interdites)
    if mauvais:
        raise RefusYaml(f"Cette scène règle {', '.join(mauvais)} : serrures, garage, portail et alarme ne se commandent pas depuis Bêta")


def en_yaml(config: dict, sorte: str) -> str:
    """Le YAML à montrer, dans l'ordre de l'éditeur de Home Assistant (sans l'identifiant interne)."""
    ordre = (["alias", "description", "icon", "mode", "max", "fields", "sequence"] if sorte == "script" else
             ["alias", "description", "mode", "max", "triggers", "trigger", "conditions", "condition", "actions", "action"])
    trie = {k: config[k] for k in ordre if k in config} | {k: v for k, v in config.items() if k not in ordre and k != "id"}
    return yaml.safe_dump(trie, allow_unicode=True, sort_keys=False, width=120)


MODELE_AUTOMATISATION = """alias: Ma nouvelle automatisation
description: ""
mode: single
triggers:
  - trigger: time
    at: "07:00:00"
conditions: []
actions:
  - action: light.turn_on
    target:
      entity_id: light.cuisine
    data:
      brightness_pct: 50
"""

MODELE_SCRIPT = """alias: Mon script
mode: single
sequence:
  - action: light.turn_off
    target:
      entity_id: light.salon
"""
