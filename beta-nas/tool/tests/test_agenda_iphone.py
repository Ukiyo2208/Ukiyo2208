"""Calendrier de l'iPhone : le fichier écrit par le pont Betanova devient des agendas en lecture seule."""

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import extcal  # noqa: E402


@pytest.fixture
def etat(monkeypatch, tmp_path):
    monkeypatch.setattr(extcal, "PONT_ETAT", str(tmp_path))
    return tmp_path


def test_rien_envoye(etat):
    with pytest.raises(ValueError, match="rien envoyé"):
        extcal.discover({"cal": {"kind": "iphone"}})


def test_agendas_et_evenements(etat):
    demain = (datetime.now() + timedelta(days=1)).date()
    evs = [{"title": "Réunion", "start": f"{demain}T09:00:00+01:00", "end": f"{demain}T10:00:00+01:00", "allDay": False, "location": "Salle B", "calendar": "Travail"},
           {"title": "Anniversaire", "start": f"{demain}T00:00:00+01:00", "end": f"{demain + timedelta(days=1)}T00:00:00+01:00", "allDay": True, "calendar": "Famille"},
           {"title": "Vieux", "start": "2020-01-01T09:00:00+01:00", "end": "2020-01-01T10:00:00+01:00", "calendar": "Travail"}]
    (etat / "agenda-iphone.json").write_text(json.dumps({"at": datetime.now().isoformat(), "events": evs}))
    acc = {"id": "abc", "provider": "iphone", "cal": {"kind": "iphone", "readonly": True}}
    cals = extcal.discover(acc)
    assert [c["name"] for c in cals] == ["Famille", "Travail"] and all(c["ro"] and c["color"] for c in cals)
    acc["cal"]["calendars"] = cals
    travail = next(c for c in cals if c["name"] == "Travail")
    debut = datetime.combine(datetime.now().date(), datetime.min.time())
    out = extcal._fetch(acc, travail, debut, debut + timedelta(days=7))
    assert [e["title"] for e in out] == ["Réunion"] and out[0]["location"] == "Salle B" and not out[0]["allday"]
    famille = next(c for c in cals if c["name"] == "Famille")
    assert extcal._fetch(acc, famille, debut, debut + timedelta(days=7))[0]["allday"]
    assert extcal._writer(acc) is None  # jamais d'écriture : lecture seule
