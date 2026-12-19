"""Éditeur YAML de Bêta Home : automatisations, scripts et scènes de Home Assistant, sans jamais toucher serrure, garage,
portail ni alarme."""
import pytest
from fastapi.testclient import TestClient

from app import ha_yaml
from app.routeur import Routeur
from app.settings import Settings

ETATS = [
    {"entity_id": "lock.porte", "attributes": {"friendly_name": "Porte d'entrée"}},
    {"entity_id": "alarm_control_panel.maison", "attributes": {}},
    {"entity_id": "cover.garage", "attributes": {"device_class": "garage", "friendly_name": "Garage"}},
    {"entity_id": "switch.portail", "attributes": {"friendly_name": "Portail"}},
    {"entity_id": "binary_sensor.portail", "attributes": {"friendly_name": "Portail ouvert"}},  # un capteur se lit
    {"entity_id": "cover.volet_salon", "attributes": {"friendly_name": "Volet salon"}},
    {"entity_id": "light.salon", "attributes": {"friendly_name": "Salon"}},
    {"entity_id": "scene.soiree", "attributes": {"friendly_name": "Soirée", "entity_id": ["light.salon", "cover.volet_salon"]}},
    {"entity_id": "scene.depart", "attributes": {"friendly_name": "Départ", "entity_id": ["light.salon", "lock.porte"]}},
    {"entity_id": "script.bonne_nuit", "attributes": {"friendly_name": "Bonne nuit"}},
    {"entity_id": "script.ouvrir_tout", "attributes": {"friendly_name": "Ouvrir tout"}},
    {"entity_id": "automation.matin", "attributes": {"friendly_name": "Matin", "id": "1700"}},
    {"entity_id": "automation.fichier", "attributes": {"friendly_name": "Écrite dans un fichier"}},
]
INTERDITES = ha_yaml.entites_interdites(ETATS)
DEBUT = "triggers:\n  - trigger: time\n    at: '07:00:00'\nactions:\n"


def test_entites_interdites():
    assert INTERDITES == {"lock.porte", "alarm_control_panel.maison", "cover.garage", "switch.portail"}


@pytest.mark.parametrize("actions, motif", [
    ("  - action: lock.unlock\n    target:\n      entity_id: lock.porte", "sécurité"),
    ("  - action: cover.open_cover\n    target:\n      entity_id: [cover.volet_salon, cover.garage]", "cover.garage"),
    ("  - action: homeassistant.turn_on\n    target:\n      entity_id: switch.portail", "switch.portail"),
    ("  - action: alarm_control_panel.alarm_disarm\n    data:\n      code: '1234'", "sécurité"),
    ("  - action: cover.open_cover\n    target:\n      area_id: garage", "une par une"),
    ("  - action: light.turn_on\n    target:\n      entity_id: \"{{ 'lock.porte' }}\"", "template"),
    ("  - device_id: abc\n    domain: lock\n    type: unlock", "appareil"),
])
def test_refus(actions, motif):
    with pytest.raises(ha_yaml.RefusYaml, match=motif):
        ha_yaml.controler(ha_yaml.lire(DEBUT + actions), "automation", INTERDITES)


def test_accepte_et_donne_les_scripts_et_scenes_a_verifier():
    config = ha_yaml.lire(DEBUT + "  - action: light.turn_on\n    target:\n      area_id: salon\n  - action: script.bonne_nuit\n"
                                  "  - action: scene.turn_on\n    target:\n      entity_id: scene.soiree\n")
    config["conditions"] = [{"condition": "template", "value_template": "{{ is_state('lock.porte', 'locked') }}"}]  # lire, oui
    assert ha_yaml.controler(config, "automation", INTERDITES) == ({"script.bonne_nuit"}, {"scene.soiree"})
    with pytest.raises(ha_yaml.RefusYaml, match="Aucun déclencheur"):
        ha_yaml.controler({"actions": [{"action": "light.turn_on"}]}, "automation", INTERDITES)
    with pytest.raises(ha_yaml.RefusYaml, match="sequence"):
        ha_yaml.controler({"alias": "x"}, "script", INTERDITES)
    ha_yaml.scene_sure(ETATS[7], INTERDITES)
    with pytest.raises(ha_yaml.RefusYaml, match="lock.porte"):
        ha_yaml.scene_sure(ETATS[8], INTERDITES)
    for modele, sorte in ((ha_yaml.MODELE_AUTOMATISATION, "automation"), (ha_yaml.MODELE_SCRIPT, "script")):
        ha_yaml.controler(ha_yaml.lire(modele), sorte, INTERDITES)  # les modèles passent


class FauxHA:
    def __init__(self):
        self.configs = {("script", "bonne_nuit"): {"alias": "Bonne nuit", "sequence": [{"action": "light.turn_off", "target": {"entity_id": "light.salon"}}]},
                        ("script", "ouvrir_tout"): {"alias": "Ouvrir tout", "sequence": [{"action": "cover.open_cover", "target": {"entity_id": "cover.garage"}}]},
                        ("automation", "1700"): {"id": "1700", "alias": "Matin", "triggers": [{"trigger": "time", "at": "07:00:00"}],
                                                 "actions": [{"action": "script.bonne_nuit"}]}}
        self.services, self.supprimes = [], []

    async def etats_bruts(self, domaines=()):
        return [e for e in ETATS if not domaines or e["entity_id"].split(".")[0] in domaines]

    async def config_yaml(self, sorte, ident):
        if (sorte, ident) not in self.configs:
            raise LookupError(ident)
        return self.configs[(sorte, ident)]

    async def sauver_yaml(self, sorte, ident, config):
        self.configs[(sorte, ident)] = config

    async def supprimer_yaml(self, sorte, ident):
        self.supprimes.append((sorte, ident))

    async def service(self, domaine, service, donnees):
        self.services.append((domaine, service, donnees))


@pytest.fixture
def client(monkeypatch, tmp_path):
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "BETA_DONNEES": str(tmp_path / "d"),
                 "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non"}.items():
        monkeypatch.setenv(k, v)
    from app import main
    with TestClient(main.app, client=("192.168.68.20", 50000)) as c:
        ha = FauxHA()
        main.etat["routeur"] = Routeur(Settings(), ha, None, None)
        yield c, ha, main


def test_lire_modifier_creer(client):
    c, ha, _ = client
    d = c.get("/v1/ha/yaml/automation/1700").json()
    assert d["modifiable"] and d["yaml"].startswith("alias: Matin") and "id:" not in d["yaml"]
    assert not c.get("/v1/ha/yaml/script/ouvrir_tout").json()["modifiable"]  # lisible, mais refusé à l'enregistrement
    assert c.get("/v1/ha/yaml/automation/inconnue").status_code == 404
    r = c.put("/v1/ha/yaml/automation/1700", json={"yaml": d["yaml"].replace("Matin", "Matin doux")})
    assert r.status_code == 200 and ha.configs[("automation", "1700")]["alias"] == "Matin doux" and ha.configs[("automation", "1700")]["id"] == "1700"
    r = c.post("/v1/ha/yaml/script", json={"yaml": "alias: Café prêt\nsequence:\n  - action: light.turn_on\n    target:\n      entity_id: light.salon\n"})
    assert r.json()["id"] == "cafe_pret" and ("script", "cafe_pret") in ha.configs
    r = c.post("/v1/ha/yaml/automation", json={"yaml": DEBUT + "  - action: script.ouvrir_tout\n"})  # le script appelé ouvre le garage
    assert r.status_code == 422 and "cover.garage" in r.json()["detail"]
    assert c.post("/v1/ha/yaml/script", json={"yaml": "alias: ["}).status_code == 422
    assert c.post("/v1/ha/yaml/automation", json={"yaml": DEBUT + "  - action: script.inconnu\n"}).status_code == 422  # pas vérifiable
    assert c.delete("/v1/ha/yaml/script/cafe_pret").status_code == 200 and ha.supprimes == [("script", "cafe_pret")]
    assert c.get("/v1/ha/yaml/maison/x").status_code in (400, 404)


def test_lancer_scripts_et_scenes(client):
    c, ha, _ = client
    d = c.get("/v1/ha/scripts").json()
    assert [x["entite"] for x in d["scripts"]] == ["script.bonne_nuit", "script.ouvrir_tout"] and d["scenes"][1]["membres"] == 2
    assert c.post("/v1/ha/lancer", json={"entite": "script.bonne_nuit"}).status_code == 200
    assert c.post("/v1/ha/lancer", json={"entite": "scene.soiree"}).status_code == 200
    assert c.post("/v1/ha/lancer", json={"entite": "script.ouvrir_tout"}).status_code == 403
    assert c.post("/v1/ha/lancer", json={"entite": "scene.depart"}).status_code == 403
    assert c.post("/v1/ha/lancer", json={"entite": "lock.porte"}).status_code == 400
    assert c.post("/v1/automatisations/action", json={"entite": "automation.matin", "action": "lancer"}).status_code == 200
    assert c.post("/v1/automatisations/action", json={"entite": "automation.fichier", "action": "lancer"}).status_code == 403
    assert c.post("/v1/automatisations/action", json={"entite": "automation.fichier", "action": "desactiver"}).status_code == 200
    assert [s[1] for s in ha.services] == ["turn_on", "turn_on", "trigger", "turn_off"]


def test_une_cle_d_api_ne_modifie_pas(client):
    c, ha, main = client
    main.etat.pop("cles", None)
    cle, _ = main._cles().creer("Nova", ["commandes"])
    k = {"Authorization": f"Bearer {cle}"}
    assert c.get("/v1/ha/yaml/automation/1700", headers=k).status_code == 200
    assert c.put("/v1/ha/yaml/automation/1700", headers=k, json={"yaml": "alias: x"}).status_code == 403
    assert c.delete("/v1/ha/yaml/automation/1700", headers=k).status_code == 403
