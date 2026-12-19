"""L'appli Betanova Mobile servie par le pont : les fichiers de l'appli sans jeton, rien d'autre."""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(__file__))
import pont  # noqa: E402

conf = os.path.join(tempfile.mkdtemp(), 'config.json')
json.dump({'token': 't' * 32, 'calendars': [], 'mailboxes': []}, open(conf, 'w'))
os.environ['PONT_CONFIG'] = conf
pont.CFG = pont.load_config()
srv = ThreadingHTTPServer(('127.0.0.1', 0), pont.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
ok = True


def get(path, token=None):
    h = {'Authorization': 'Bearer ' + token} if token else {}
    try:
        with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', headers=h)) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def check(cond, label):
    global ok
    print(('OK  ' if cond else 'ÉCHEC ') + label)
    ok = ok and cond


c, b, h = get('/')
check(c == 200 and b'Betanova' in b and h['Content-Type'].startswith('text/html'), "l'appli à la racine, sans jeton")
check(get('/index.html')[0] == 200, 'index.html')
c, b, h = get('/sw.js')
check(c == 200 and h['Content-Type'].startswith('text/javascript'), 'service worker en JavaScript (hors ligne)')
check(get('/manifest.webmanifest')[2]['Content-Type'] == 'application/manifest+json', "manifeste pour « Sur l'écran d'accueil »")
check(get('/icon-192.png')[2]['Content-Type'] == 'image/png', 'icône')
for chemin in ('/serve.py', '/LISEZMOI.md', '/../pont.py', '/%2e%2e/pont.py', '/..%2fpont.py', '/inconnu.html', '/mobile/index.html'):
    check(get(chemin)[0] == 404, f'refusé : {chemin}')
check(get('/api/health')[0] == 401, "l'API demande toujours le jeton")
c, b, _ = get('/api/health', 't' * 32)
check(c == 200 and json.loads(b)['version'] == pont.VERSION, "l'API avec le jeton")
sys.exit(0 if ok else 1)
