"""Agenda de l'iPhone envoyé par un raccourci : lecture des lignes / du JSON, jeton exigé, fusion dans /api/agenda."""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))
import pont  # noqa: E402

dossier = tempfile.mkdtemp()
conf = os.path.join(dossier, 'config.json')
json.dump({'token': 't' * 32, 'calendars': [], 'mailboxes': []}, open(conf, 'w'))
os.environ['PONT_CONFIG'] = conf
pont.CFG = pont.load_config()
pont.TZ = ZoneInfo('Europe/Paris')
pont.ETAT_DIR = os.path.join(dossier, 'etat')
srv = ThreadingHTTPServer(('127.0.0.1', 0), pont.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
ok = True


def appel(method, path, body=None, token='t' * 32):
    h = {'Authorization': 'Bearer ' + token} if token else {}
    req = urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b'{}')


def check(name, cond):
    global ok
    print(('OK   ' if cond else 'ÉCHEC ') + name)
    ok &= bool(cond)


demain = (datetime.now() + timedelta(days=1)).date().isoformat()
lignes = '\n'.join([
    f'Réunion équipe ;; {demain}T09:00:00+01:00 ;; {demain}T10:00:00+01:00 ;; Non ;; Salle B ;; Travail',
    f'Anniversaire ;; {demain}T00:00:00+01:00 ;; {demain}T23:59:00+01:00 ;; Oui ;;  ;; Famille',
    'Ligne cassée ;; pas une date ;; ;; non ;; ;; Travail',
    'texte sans séparateur',
]).encode()

code, r = appel('POST', '/api/agenda/iphone', lignes, token='faux')
check('jeton exigé', code == 401)
code, r = appel('POST', '/api/agenda/iphone', lignes)
check('envoi accepté', code == 200 and r['events'] == 2 and r['ignored'] == 1 and r['calendars'] == ['Famille', 'Travail'])
code, a = appel('GET', '/api/agenda?days=7')
evs = {e['title']: e for e in a['events']}
check('événements dans /api/agenda', 'Réunion équipe' in evs and 'Anniversaire' in evs)
check('journée entière de minuit à minuit', evs['Anniversaire']['allDay'] and evs['Anniversaire']['end'][11:16] == '00:00'
      and evs['Anniversaire']['end'][:10] > evs['Anniversaire']['start'][:10])
check('nom du calendrier et lieu', evs['Réunion équipe']['cal'] == 'Travail' and evs['Réunion équipe']['location'] == 'Salle B')
check('pas d’alerte si envoi récent', not any('iPhone' in x for x in a['errors']))

js = json.dumps([{'titre': 'Dentiste', 'debut': f'{demain} 15:00', 'fin': '', 'journee': False, 'calendrier': 'iCloud'}]).encode()
code, r = appel('POST', '/api/agenda/iphone', js)
check('JSON accepté, remplace l’envoi précédent', code == 200 and r['events'] == 1)
code, a = appel('GET', '/api/agenda?days=7')
check('remplacement effectif', [e['title'] for e in a['events']] == ['Dentiste'])

code, r = appel('POST', '/api/agenda/iphone', b'X ;; nimporte ;; ;; ;; ;; Y')
check('dates illisibles : erreur claire', code == 400 and 'ISO 8601' in r['error'])

f = pont.iphone_fichier()
d = json.load(open(f))
d['at'] = (datetime.now(pont.TZ) - timedelta(days=4)).isoformat()
json.dump(d, open(f, 'w'))
pont.CACHE.clear()
code, a = appel('GET', '/api/agenda?days=7')
check('alerte si le raccourci ne tourne plus', any('il y a 4 jours' in x for x in a['errors']))

srv.shutdown()
print('TOUT VA BIEN' if ok else 'DES TESTS ÉCHOUENT')
sys.exit(0 if ok else 1)
