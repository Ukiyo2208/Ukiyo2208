"""Tests podcasts + Immich du pont, avec un faux Immich et un faux flux RSS (aucun accès Internet)."""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))
import pont  # noqa: E402

A1, A2, V1 = '11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222', '33333333-3333-4333-8333-333333333333'
ALB = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
JPEG = b'\xff\xd8\xff\xe0' + b'J' * 500
VIDEO = bytes(range(256)) * 50
RSS = f'''<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<title>Les Pieds sur terre</title><itunes:author>France Culture</itunes:author><itunes:image href="http://127.0.0.1:{{P}}/img.jpg"/>
<description>&lt;p&gt;Des histoires &lt;b&gt;vraies&lt;/b&gt;&lt;/p&gt;</description>
<item><title>Épisode ancien</title><pubDate>Mon, 01 Dec 2026 05:00:00 +0100</pubDate><guid>ep-1</guid>
<enclosure url="http://127.0.0.1:{{P}}/ep1.mp3" length="1234" type="audio/mpeg"/><itunes:duration>28:30</itunes:duration></item>
<item><title>Épisode récent</title><pubDate>Tue, 16 Dec 2026 05:00:00 +0100</pubDate><guid>ep-2</guid>
<enclosure url="http://127.0.0.1:{{P}}/ep2.mp3" length="9" type="audio/mpeg"/><itunes:duration>1740</itunes:duration>
<description>Un &lt;i&gt;récit&lt;/i&gt;</description></item>
<item><title>Sans fichier</title></item>
</channel></rss>'''
GOT = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, data, ctype='application/json', extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        GOT.append((self.path, self.headers.get('x-api-key'), self.headers.get('Range')))
        p = self.path
        if p == '/feed.xml':
            return self.send(200, RSS.replace('{P}', str(self.server.server_address[1])).encode(), 'application/rss+xml')
        if p == '/ep2.mp3':
            return self.send(200, b'EPISODE-2', 'audio/mpeg')
        if p == '/redir':
            self.send_response(302); self.send_header('Location', 'http://127.0.0.1:1/'); self.end_headers(); return
        if not p.startswith('/api/'):
            return self.send(404, b'{}')
        if self.headers.get('x-api-key') != 'immich-cle':
            return self.send(401, b'{"message":"Invalid API key"}')
        if p == '/api/albums':
            return self.send(200, json.dumps([{'id': ALB, 'albumName': 'Vacances Bretagne', 'assetCount': 2, 'albumThumbnailAssetId': A1, 'endDate': '2026-08-20T10:00:00Z'},
                                              {'id': 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', 'albumName': 'Chantier Lyon', 'assetCount': 0, 'endDate': '2026-03-01T10:00:00Z'}]).encode())
        if p == f'/api/albums/{ALB}':
            return self.send(200, json.dumps({'albumName': 'Vacances Bretagne', 'assets': [
                {'id': A1, 'type': 'IMAGE', 'fileCreatedAt': '2026-08-18T10:00:00Z', 'originalFileName': 'IMG_1.HEIC'},
                {'id': V1, 'type': 'VIDEO', 'fileCreatedAt': '2026-08-19T10:00:00Z', 'originalFileName': 'IMG_2.MOV', 'duration': '0:00:12.000'}]}).encode())
        if p.startswith(f'/api/assets/{A1}/thumbnail'):
            return self.send(200, JPEG, 'image/jpeg')
        if p == f'/api/assets/{V1}/video/playback':
            rng = self.headers.get('Range')
            if rng:
                s_, e_ = rng.replace('bytes=', '').split('-'); s_, e_ = int(s_), int(e_ or len(VIDEO) - 1)
                return self.send(206, VIDEO[s_:e_ + 1], 'video/mp4', {'Content-Range': f'bytes {s_}-{e_}/{len(VIDEO)}', 'Accept-Ranges': 'bytes'})
            return self.send(200, VIDEO, 'video/mp4', {'Accept-Ranges': 'bytes'})
        return self.send(404, b'{}')

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        GOT.append((self.path, self.headers.get('x-api-key'), body))
        if self.headers.get('x-api-key') != 'immich-cle':
            return self.send(401, b'{}')
        if self.path == '/api/search/metadata':
            items = [{'id': A2, 'type': 'IMAGE', 'fileCreatedAt': '2026-12-16T18:00:00Z', 'originalFileName': 'IMG_9.JPG', 'isFavorite': True}]
            return self.send(200, json.dumps({'assets': {'items': items, 'nextPage': None if body.get('page', 1) > 1 else '2'}}).encode())
        return self.send(404, b'{}')


fake = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
FP = fake.server_address[1]
threading.Thread(target=fake.serve_forever, daemon=True).start()

cfg = {'token': 't' * 32, 'files_root': tempfile.mkdtemp(), 'calendars': [], 'mailboxes': [],
       'immich': {'url': f'http://127.0.0.1:{FP}', 'api_key': 'immich-cle'}}
json.dump(cfg, open('/tmp/pont-media.json', 'w'))
os.environ['PONT_CONFIG'] = '/tmp/pont-media.json'
pont.CFG = pont.load_config()
pont.TZ = ZoneInfo('Europe/Paris')
srv = ThreadingHTTPServer(('127.0.0.1', 0), pont.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
ok = True


def check(cond, label):
    global ok
    print(('OK  ' if cond else 'ÉCHEC ') + label)
    ok = ok and cond


def call(path, token='t' * 32, headers=None, raw=False):
    h = dict(headers or {})
    if token:
        h['Authorization'] = 'Bearer ' + token
    try:
        with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', headers=h)) as r:
            d = r.read(); return r.status, (d if raw else json.loads(d)), dict(r.headers)
    except urllib.error.HTTPError as e:
        d = e.read(); return e.code, (d if raw else json.loads(d or b'{}')), dict(e.headers)


q = urllib.parse.quote
feed = f'http://127.0.0.1:{FP}/feed.xml'
# --- sécurité : par défaut, aucune adresse locale ---
c, b, _ = call('/api/podcast/feed?url=' + q(feed))
check(c == 403, 'flux sur le réseau local refusé par défaut')
c, b, _ = call('/api/podcast/feed?url=' + q('file:///etc/passwd'))
check(c == 403, 'file:// refusé')
c, b, _ = call('/api/podcast/get?url=' + q('http://169.254.169.254/latest/meta-data'))
check(c == 403, 'adresse interne (169.254…) refusée')
pont.CFG['allow_private_feeds'] = True   # pour la suite du test seulement (le faux serveur est local)
c, b, _ = call('/api/podcast/feed?url=' + q(feed))
check(c == 200 and b['title'] == 'Les Pieds sur terre' and b['author'] == 'France Culture', 'flux RSS lu')
check([e['title'] for e in b['episodes']] == ['Épisode récent', 'Épisode ancien'], 'épisodes triés du plus récent, sans ceux sans fichier')
check(b['episodes'][0]['duration'] == 1740 and b['episodes'][1]['duration'] == 1710, 'durées (secondes et hh:mm:ss)')
check(b['description'] == 'Des histoires vraies' and b['episodes'][0]['summary'] == 'Un récit', 'HTML retiré des textes')
check(b['image'].endswith('/img.jpg'), 'image du podcast')
c, data, h = call('/api/podcast/get?url=' + q(f'http://127.0.0.1:{FP}/ep2.mp3'), raw=True)
check(c == 200 and data == b'EPISODE-2' and h['Content-Type'] == 'audio/mpeg', 'téléchargement d’un épisode par le pont')
c, b, _ = call('/api/podcast/get?url=' + q(f'http://127.0.0.1:{FP}/ep2.mp3'), token='faux')
check(c == 401, 'téléchargement : jeton obligatoire')
pont.CFG['allow_private_feeds'] = False
c, b, _ = call('/api/podcast/feed?url=' + q(f'http://127.0.0.1:{FP}/feed.xml?x=1'))
check(c == 403, 'remis à zéro : local de nouveau refusé')

# --- Immich ---
c, b, _ = call('/api/photos/albums')
check(c == 200 and [a['name'] for a in b['albums']] == ['Vacances Bretagne', 'Chantier Lyon'] and b['albums'][0]['count'] == 2, 'albums Immich')
check(b['albums'][0]['cover'].startswith('/api/photo?') and b['albums'][1]['cover'] == '', 'pochette d’album en lien signé')
cover = b['albums'][0]['cover']
check('immich-cle' not in json.dumps(b), 'la clé Immich n’apparaît jamais dans les réponses')
c, data, h = call(cover, token=None, raw=True)
check(c == 200 and data == JPEG and h['Content-Type'] == 'image/jpeg', 'miniature servie par lien signé, sans jeton')
c, b, _ = call(f'/api/photos/album?id={ALB}')
check(c == 200 and [a['type'] for a in b['assets']] == ['VIDEO', 'IMAGE'], 'contenu d’un album (photo + vidéo, plus récent d’abord)')
vid = b['assets'][0]['video']
c, data, h = call(vid, token=None, headers={'Range': 'bytes=0-99'}, raw=True)
check(c == 206 and data == VIDEO[:100] and h['Content-Range'] == f'bytes 0-99/{len(VIDEO)}', 'vidéo lue par morceaux (Range transmis à Immich)')
c, b, _ = call(cover.replace(A1, A2), token=None)
check(c == 403, 'lien de photo modifié refusé')
c, b, _ = call('/api/photo?id=../../etc&s=original&exp=9999999999&sig=' + 'a' * 64, token=None)
check(c == 403, 'identifiant inventé refusé')
c, b, _ = call('/api/photos/album?id=' + q('../users'))
check(c == 404, 'album : identifiant non conforme refusé')
c, b, _ = call('/api/photos/recent?page=1&fav=1')
check(c == 200 and b['assets'][0]['fav'] and b['next'] == '2', 'photos récentes et favoris')
check(any(p == '/api/search/metadata' and body.get('isFavorite') is True for p, _, body in GOT if isinstance(body, dict)), 'filtre favoris envoyé à Immich')
pont.CFG['immich']['api_key'] = 'mauvaise'
c, b, _ = call('/api/photos/albums?fresh=1')
check(c == 502 and 'clé' in b['error'], 'clé Immich refusée : message clair')
pont.CFG['immich'] = {}
c, b, _ = call('/api/photos/albums?fresh=1')
check(c == 403 and 'configuré' in b['error'], 'Immich non configuré : message clair')
print('\nRÉSULTAT :', 'tout est bon' if ok else 'des tests échouent')
sys.exit(0 if ok else 1)
