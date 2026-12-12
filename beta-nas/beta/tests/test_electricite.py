"""Abonnement et délestage réglables depuis Bêta home › Énergie."""

import json
from datetime import datetime

import pytest

from app import electricite, veille

T0 = datetime(2026, 12, 1, 12, 0).timestamp()


def _borne(courant=16, en_charge=True, branchee=True):
    return {"en_charge": en_charge, "branchee": branchee, "courant_max": courant,
            "entites": {"courant": "number.charger_maximum_current", "controle": "switch.charger_charge_control"}}


def test_reglages_enregistres_et_valeur_du_env(tmp_path):
    f = tmp_path / "electricite.json"
    e = electricite.Electricite.charger(f, 9)
    assert e.reglages.kva == 9 and e.reglages.delestage
    e.regler(kva="12", delestage=False, seuil_alerte=85, courant_min=8)
    relu = electricite.Electricite.charger(f, 9)  # le .env ne gagne plus une fois réglé dans la page
    assert relu.reglages.kva == 12 and not relu.reglages.delestage and relu.reglages.seuil_alerte == 85 and relu.reglages.courant_min == 8
    assert not electricite.Electricite.charger(tmp_path / "autre.json", 0).reglages.delestage  # ABONNEMENT_KVA=0 : arrêté
    for mauvais in ({"kva": 99}, {"courant_min": 3}, {"seuil_alerte": 20}):
        with pytest.raises(ValueError):
            e.regler(**mauvais)


def test_delestage_suit_les_reglages_de_la_page(tmp_path):
    e = electricite.Electricite.charger(tmp_path / "e.json", 9)
    v = veille.Veille(abonnement_kva=9, courant_max=16)
    v.elec = e
    e.regler(kva=12)
    assert v.delestage(9500, _borne(), T0) == (None, None)  # 9,5 kW passe sous 12 kVA
    courant, m = v.delestage(11800, _borne(), T0 + 30)
    assert courant is not None and "12 kVA" in m.message and e.journal[-1]["fin"] is None
    e.regler(courant_min=10)
    assert v.delestage(16000, _borne(courant=16), T0 + 60)[0] == 10  # jamais sous le minimum choisi
    assert v.delestage(16000, _borne(courant=10), T0 + 61) == (None, None)
    v.liberer()
    assert not v.ralentie and e.journal[-1]["fin"] is not None
    e.regler(delestage=False)
    assert v.delestage(20000, _borne(), T0 + 90) == (None, None)
    e.regler(delestage=True, notifier_delestage=False)
    courant, m = v.delestage(11800, _borne(), T0 + 120)
    assert courant is not None and m is None  # ralentie, mais sans notification


def test_alerte_pics_et_conseil(tmp_path):
    e = electricite.Electricite.charger(tmp_path / "e.json", 12)
    detail = [{"nom": "Four", "watts": 3200, "general": False}, {"nom": "Linky", "watts": 11000, "general": True},
              {"nom": "Lampe", "watts": 40, "general": False}]
    assert e.alerte(11000, detail, T0) is None  # une seule mesure : on attend la suivante
    titre, msg = e.alerte(11000, detail, T0 + 30)
    assert "92 %" in msg and "Four 3,2 kW" in msg and "Linky" not in msg and "Lampe" not in msg
    assert e.alerte(11500, detail, T0 + 60) is None  # pas plus d'une alerte par demi-heure
    assert e.alerte(4000, detail, T0 + 90) is None
    # Pics : 20 jours autour de 5 kW -> un abonnement plus petit suffirait
    for j in range(20):
        e.noter(4000 + j * 50, T0 - j * 86400)
    e.noter(1000, T0)  # plus bas que le pic du jour : ignoré
    assert e.pic(1, T0)["w"] == 4000 and e.pic(30, T0)["w"] == 4950
    assert "6 kVA suffirait" in e.conseil(T0)
    e.noter(11800, T0)
    assert "frôle" in e.conseil(T0)
    assert json.loads((tmp_path / "e.json").read_text())["pics"]


def test_kva_lu_sur_le_linky():
    assert electricite.kva_detecte([{"id": "sensor.linky_isousc", "nom": "Linky ISOUSC", "etat": "60", "attr": {"unit_of_measurement": "A"}}]) == 12
    assert electricite.kva_detecte([{"id": "sensor.linky_pref", "nom": "PREF", "etat": "9", "attr": {"unit_of_measurement": "kVA"}}]) == 9
    assert electricite.kva_detecte([{"id": "sensor.salon_temperature", "nom": "Salon", "etat": "21"}]) is None


def test_routes_abonnement(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main
    for k, v in {"BETA_TOKEN": "secret", "BETA_CONFIG": str(tmp_path / "absent.yaml"), "OLLAMA_URL": "http://127.0.0.1:9", "ALERTES": "non",
                 "BETA_DONNEES": str(tmp_path / "donnees"), "ABONNEMENT_KVA": "9"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HTTPS_PORT", raising=False)

    async def brute(fraiche=False):
        return {"appareils": [{"id": "sensor.linky_papp", "nom": "Linky", "etat": "5400", "attr": {"device_class": "power", "unit_of_measurement": "W"}},
                              {"id": "sensor.linky_isousc", "nom": "Linky ISOUSC", "etat": "60", "attr": {"unit_of_measurement": "A"}}]}
    monkeypatch.setattr(main, "_maison_brute", brute)
    appels = []

    async def services(a):
        appels.extend(a)
    monkeypatch.setattr(main, "_services_ha", services)
    h = {"Authorization": "Bearer secret"}
    with TestClient(main.app) as c:
        for k in ("electricite", "veille"):
            main.etat.pop(k, None)
        d = c.get("/v1/energie/abonnement", headers=h).json()
        assert d["reglages"]["kva"] == 9 and d["kva_linky"] == 12 and d["puissance_w"] == 5400
        main._veille()._ralentie = True  # Bêta bridait la borne…
        monkeypatch.setattr(main, "_borne", lambda: _borne(courant=8))
        d = c.put("/v1/energie/abonnement", headers=h, json={"kva": 12, "delestage": False}).json()
        assert d["reglages"]["kva"] == 12 and not d["reglages"]["delestage"] and not d["borne"]["ralentie"]
        assert appels == [("number", "set_value", {"entity_id": "number.charger_maximum_current", "value": main.etat["settings"].borne_courant_max})]
        assert c.put("/v1/energie/abonnement", headers=h, json={"kva": 99}).status_code == 400
        assert json.loads((tmp_path / "donnees" / "electricite.json").read_text())["reglages"]["kva"] == 12
