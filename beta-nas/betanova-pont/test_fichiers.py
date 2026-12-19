"""Tests des fichiers du NAS : liste, lecture, enregistrement, et surtout impossibilité de sortir du dossier."""
import json
import os
import sys
import tempfile
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))
import pont  # noqa: E402

root = tempfile.mkdtemp(prefix='partage-')
outside = tempfile.mkdtemp(prefix='secret-')
open(os.path.join(outside, 'secret.txt'), 'w').write('NE DOIT PAS SORTIR')
os.makedirs(os.path.join(root, 'Administratif', 'Impôts 2026'))
os.makedirs(os.path.join(root, '@eaDir'))
os.makedirs(os.path.join(root, '.cache'))
open(os.path.join(root, 'Administratif', 'Impôts 2026', 'avis.pdf'), 'wb').write(b'%PDF-1.4 test')
open(os.path.join(root, 'note.txt'), 'w', encoding='utf-8').write('Liste de courses : pâtes')
open(os.path.join(root, '.DS_Store'), 'w').write('x')
os.symlink(outside, os.path.join(root, 'lien-vers-dehors'))

cfg = {'token': 't' * 32, 'files_root': root, 'max_upload_mb': 1, 'calendars': [], 'mailboxes': []}
json.dump(cfg, open('/tmp/pont-files.json', 'w'))
os.environ['PONT_CONFIG'] = '/tmp/pont-files.json'
pont.CFG = pont.load_config()
pont.TZ = ZoneInfo('Europe/Paris')
srv = ThreadingHTTPServer(('127.0.0.1', 0), pont.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()


def call(method, path, body=None, token='t' * 32, raw=False):
    req = urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', data=body, method=method, headers={'Authorization': 'Bearer ' + token})
    try:
        with urllib.request.urlopen(req) as r:
            data = r.read()
            return r.status, (data if raw else json.loads(data)), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b'{}'), dict(e.headers)


ok = True


def check(cond, label):
    global ok
    print(('OK  ' if cond else 'ÉCHEC ') + label)
    ok = ok and cond


q = urllib.parse.quote
c, b, _ = call('GET', '/api/files', token='faux')
check(c == 401, 'jeton obligatoire')
c, b, _ = call('GET', '/api/files')
check(c == 200 and [d['name'] for d in b['dirs']] == ['Administratif'] and [f['name'] for f in b['files']] == ['note.txt'], 'liste de la racine (cachés, @eaDir et liens vers l’extérieur masqués)')
c, b, _ = call('GET', '/api/files?path=' + q('Administratif/Impôts 2026'))
check(c == 200 and b['files'][0]['name'] == 'avis.pdf' and b['files'][0]['type'] == 'application/pdf', 'sous-dossier avec accents')
c, data, h = call('GET', '/api/file?path=' + q('Administratif/Impôts 2026/avis.pdf'), raw=True)
check(c == 200 and data == b'%PDF-1.4 test' and h['Content-Type'] == 'application/pdf', 'lecture d’un PDF')
c, data, h = call('GET', '/api/file?path=note.txt', raw=True)
check(data.decode() == 'Liste de courses : pâtes' and 'charset=utf-8' in h['Content-Type'], 'lecture d’un texte')

for bad in ['../', '..%2F..%2Fetc', q('Administratif/../../'), q('/etc/passwd'), 'lien-vers-dehors', q('lien-vers-dehors/secret.txt'), '.DS_Store', '@eaDir']:
    c1, b1, _ = call('GET', '/api/files?path=' + bad)
    c2, b2, _ = call('GET', '/api/file?path=' + bad, raw=False)
    leaked = 'NE DOIT PAS' in json.dumps(b1) + json.dumps(b2) or 'root:' in json.dumps(b2)
    check(c1 in (403, 404) and c2 in (403, 404) and not leaked, f'refusé : {urllib.parse.unquote(bad)}')

c, b, _ = call('POST', '/api/save?path=' + q('Administratif') + '&name=' + q('Fiche de paie Léa novembre 2026.pdf'), body=b'%PDF scan 1')
check(c == 200 and b['path'] == 'Administratif/Fiche de paie Léa novembre 2026.pdf', 'enregistrement d’un scan')
c, b, _ = call('POST', '/api/save?path=' + q('Administratif') + '&name=' + q('Fiche de paie Léa novembre 2026.pdf'), body=b'%PDF scan 2')
check(c == 200 and b['name'] == 'Fiche de paie Léa novembre 2026 (2).pdf', 'jamais d’écrasement : « (2) » ajouté')
check(open(os.path.join(root, 'Administratif', 'Fiche de paie Léa novembre 2026.pdf'), 'rb').read() == b'%PDF scan 1', 'le premier fichier est intact')
c, b, _ = call('POST', '/api/save?path=&name=' + q('../../evil.pdf'), body=b'x')
check(c == 200 and b['path'] == 'evil.pdf' and not os.path.exists(os.path.join(root, '..', 'evil.pdf')), 'nom piégé nettoyé (reste dans le dossier)')
c, b, _ = call('POST', '/api/save?path=' + q('../') + '&name=a.pdf', body=b'x')
check(c == 403, 'enregistrement hors du dossier refusé')
c, b, _ = call('POST', '/api/save?path=lien-vers-dehors&name=a.pdf', body=b'x')
check(c == 403 and not os.path.exists(os.path.join(outside, 'a.pdf')), 'enregistrement via un lien vers l’extérieur refusé')
c, b, _ = call('POST', '/api/save?path=&name=gros.pdf', body=b'x' * (1024 * 1024 + 10))
check(c == 413, 'taille maximale respectée')
c, b, _ = call('POST', '/api/save?path=' + q('Nouveau/Sous dossier') + '&name=x.pdf', body=b'x')
check(c == 404, 'dossier absent sans create=1 : refusé')
c, b, _ = call('POST', '/api/save?path=' + q('Nouveau/Sous dossier') + '&name=x.pdf&create=1', body=b'x')
check(c == 200 and os.path.isfile(os.path.join(root, 'Nouveau', 'Sous dossier', 'x.pdf')), 'dossier absent recréé avec create=1')
c, b, _ = call('POST', '/api/save?path=' + q('lien-vers-dehors/neuf') + '&name=x.pdf&create=1', body=b'x')
check(c == 403 and not os.path.exists(os.path.join(outside, 'neuf')), 'recréation via un lien vers l’extérieur refusée')
c, b, _ = call('POST', '/api/mkdir?path=' + q('Administratif') + '&name=' + q('Fiches de paie'))
check(c == 200 and os.path.isdir(os.path.join(root, 'Administratif', 'Fiches de paie')), 'création d’un dossier')
c, b, _ = call('POST', '/api/mkdir?path=&name=' + q('../dehors'))
check(c == 200 and os.path.isdir(os.path.join(root, 'dehors')) and not os.path.exists(os.path.join(os.path.dirname(root), 'dehors')), 'nom de dossier piégé nettoyé')
check(not any(n.endswith('.part') for _, _, fs in os.walk(root) for n in fs), 'aucun fichier temporaire laissé')
# --- musique : liens signés + lecture par morceaux (Range) ---
os.makedirs(os.path.join(root, 'Musique', 'Album'))
song = bytes(range(256)) * 400
open(os.path.join(root, 'Musique', 'Album', '01 Titre.mp3'), 'wb').write(song)
c, b, _ = call('GET', '/api/sign?path=' + q('Musique/Album/01 Titre.mp3'))
check(c == 200 and b['url'].startswith('/api/stream?'), 'lien de lecture signé')
url = b['url']


def raw(path, headers=None):
    req = urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', headers=headers or {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


c, data, h = raw(url)
check(c == 200 and data == song and h['Content-Type'] == 'audio/mpeg' and h['Accept-Ranges'] == 'bytes', 'lecture complète sans jeton (lien signé)')
c, data, h = raw(url, {'Range': 'bytes=0-1'})
check(c == 206 and data == song[:2] and h['Content-Range'] == f'bytes 0-1/{len(song)}', 'Range bytes=0-1 (test de Safari)')
c, data, h = raw(url, {'Range': 'bytes=50000-'})
check(c == 206 and data == song[50000:], 'avance rapide (Range ouvert)')
c, data, h = raw(url, {'Range': 'bytes=999999-'})
check(c == 416, 'Range hors fichier refusé')
c, data, _ = raw(url.replace('Album', 'Autre'))
check(c == 403, 'lien modifié refusé')
import re as _re
c, data, _ = raw(_re.sub(r'exp=\d+', 'exp=1000', url))
check(c == 403, 'lien expiré refusé')
c, b, _ = call('GET', '/api/sign?path=' + q('lien-vers-dehors/secret.txt'))
check(c in (403, 404), 'impossible de signer un fichier hors du partage')
c, data, _ = raw('/api/stream?path=../secret&exp=9999999999&sig=' + 'a' * 64)
check(c == 403, 'lien inventé refusé')
# --- notes ---
NOW = int(time.time() * 1000)
def post_json(path, obj):
    return call('POST', path, body=json.dumps(obj).encode())
c, b, _ = post_json('/api/notes', {'items': [{'id': 'c0001', 'kind': 'course', 'text': 'Pâtes', 'upd': NOW}, {'id': 'n0001', 'kind': 'note', 'title': 'Code portail', 'body': '4521', 'upd': NOW}]})
check(c == 200 and len(b['items']) == 2, 'notes : premier envoi')
c, b, _ = post_json('/api/notes', {'items': [{'id': 'c0001', 'kind': 'course', 'text': 'Pâtes (vieux)', 'upd': NOW - 5000}, {'id': 'c0002', 'kind': 'course', 'text': 'Café', 'done': True, 'upd': NOW + 1000}]})
d = {x['id']: x for x in b['items']}
check(d['c0001']['text'] == 'Pâtes' and d['c0002']['done'], 'notes : la version la plus récente gagne, élément par élément')
c, b, _ = post_json('/api/notes', {'items': [{'id': 'n0001', 'del': True, 'upd': NOW + 2000}]})
check({x['id']: x for x in b['items']}['n0001']['del'], 'notes : suppression transmise')
c, b, _ = post_json('/api/notes', {'items': [{'id': '../x', 'text': 'pirate', 'upd': NOW}]})
check(all(x['id'] != '../x' for x in b['items']), 'notes : identifiant invalide ignoré')
md = open(os.path.join(root, 'Betanova', 'Liste de courses.md'), encoding='utf-8').read()
check('- [ ] Pâtes' in md and '- [x] Café' in md, 'notes : « Liste de courses.md » lisible sur le NAS')
c, b, _ = call('GET', '/api/notes')
check(c == 200 and len(b['items']) == 3, 'notes : relecture')
print('\nRÉSULTAT :', 'tout est bon' if ok else 'des tests échouent')
sys.exit(0 if ok else 1)
