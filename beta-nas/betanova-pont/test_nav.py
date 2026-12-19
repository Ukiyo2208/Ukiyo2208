"""Tests navigation du pont : lecture PMTiles, itinéraires (faux Valhalla), bornes IRVE (faux fichiers nationaux)."""
import gzip
import json
import os
import struct
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(__file__))
import pont  # noqa: E402

ok = True


def check(cond, label):
    global ok
    print(('OK  ' if cond else 'ÉCHEC ') + label)
    ok = ok and cond


# ---------- identifiants de tuiles : valeurs de la spécification PMTiles + Hilbert de référence (Wikipédia, n entier) ----------
def xy2d_ref(n, x, y):
    d, s = 0, n // 2
    while s > 0:
        rx = 1 if (x & s) > 0 else 0
        ry = 1 if (y & s) > 0 else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                x, y = n - 1 - x, n - 1 - y
            x, y = y, x
        s //= 2
    return d


check([pont.tile_id(0, 0, 0), pont.tile_id(1, 0, 0), pont.tile_id(1, 0, 1), pont.tile_id(1, 1, 1), pont.tile_id(1, 1, 0)] == [0, 1, 2, 3, 4], 'numéros de tuiles z0-z1 conformes à la spécification')
check(all(pont.tile_id(z, x, y) == (4 ** z - 1) // 3 + xy2d_ref(1 << z, x, y) for z in range(2, 9) for x in range(0, 1 << z, max(1, (1 << z) // 8)) for y in range(0, 1 << z, max(1, (1 << z) // 8))), 'courbe de Hilbert identique à la référence (z2-z8)')


# ---------- écriture d'un petit PMTiles v3 (avec un répertoire « feuille ») ----------
def varint(v):
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def encode_dir(entries):  # entries: (tile_id, offset, length, run_length)
    b = varint(len(entries))
    last = 0
    for tid, *_ in entries:
        b += varint(tid - last); last = tid
    for e in entries:
        b += varint(e[3])
    for e in entries:
        b += varint(e[2])
    for i, e in enumerate(entries):
        b += varint(0 if i > 0 and e[1] == entries[i - 1][1] + entries[i - 1][2] else e[1] + 1)
    return gzip.compress(b)


tiles = {}
for z in range(0, 4):
    for x in range(1 << z):
        for y in range(1 << z):
            if (x + y) % 3 != 1:  # quelques trous, pour tester l'absence de tuile
                tiles[(z, x, y)] = gzip.compress(f'tuile {z}/{x}/{y}'.encode())
order = sorted(tiles, key=lambda k: pont.tile_id(*k))
data, entries, off = b'', [], 0
for k in order:
    t = tiles[k]
    entries.append((pont.tile_id(*k), off, len(t), 1)); data += t; off += len(t)
leaf1, leaf2 = encode_dir(entries[:20]), encode_dir(entries[20:])
root = encode_dir([(entries[0][0], 0, len(leaf1), 0), (entries[20][0], len(leaf1), len(leaf2), 0)])
leaves = leaf1 + leaf2
meta = gzip.compress(b'{}')
root_off = 127; meta_off = root_off + len(root); leaf_off = meta_off + len(meta); data_off = leaf_off + len(leaves)
hdr = b'PMTiles' + bytes([3]) + struct.pack('<8Q', root_off, len(root), meta_off, len(meta), leaf_off, len(leaves), data_off, len(data))
hdr += struct.pack('<3Q', len(tiles), len(tiles), len(tiles)) + bytes([1, 2, 2, 1, 0, 3]) + struct.pack('<4i', -54000000, 410000000, 98000000, 512000000) + bytes([5]) + struct.pack('<2i', 23000000, 468000000)
assert len(hdr) == 127, len(hdr)
tmp = tempfile.mkdtemp()
pmf = os.path.join(tmp, 'france.pmtiles')
open(pmf, 'wb').write(hdr + root + meta + leaves + data)

# ---------- faux Valhalla et faux fichiers IRVE ----------
STATIC = '''nom_amenageur,nom_operateur,nom_enseigne,id_station_itinerance,nom_station,adresse_station,coordonneesXY,puissance_nominale,prise_type_ef,prise_type_2,prise_type_combo_ccs,prise_type_chademo,gratuit,paiement_cb,tarification,horaires,condition_acces,id_pdc_itinerance,consolidated_longitude,consolidated_latitude
Ionity,Ionity,IONITY,FRIONE1,Aire de Lyon,A6 Lyon,"[4.85, 45.76]",350,false,false,true,false,false,true,0.59€/kWh,24/7,Accès libre,FRIONE1P1,4.85,45.76
Ionity,Ionity,IONITY,FRIONE1,Aire de Lyon,A6 Lyon,"[4.85, 45.76]",350,false,false,true,false,false,true,0.59€/kWh,24/7,Accès libre,FRIONE1P2,4.85,45.76
Tesla,Tesla,Tesla Supercharger,FRTSLA1,Superchargeur Lyon,Rue X,"[4.80, 45.75]",250,false,false,true,false,false,true,,24/7,Accès libre,FRTSLA1P1,,
Ville,Izivia,Izivia,FRIZIV1,Place Bellecour,Place Bellecour,"[4.83, 45.757]",22000,true,true,false,false,true,false,,8h-20h,Accès libre,FRIZIV1P1,4.83,45.757
Ville,Izivia,Izivia,FRIZIV2,Paris centre,Rue de Rivoli,"[2.35, 48.86]",22,false,true,false,false,false,true,,24/7,Accès libre,FRIZIV2P1,2.35,48.86
Mauvais,Op,Op,FRBAD,Sans coordonnées,?,"",22,false,true,false,false,false,false,,,,FRBADP1,,
'''
DYN = '''id_pdc_itinerance,etat_pdc,occupation_pdc,horodatage,etat_prise_type_2,etat_prise_type_combo_ccs,etat_prise_type_chademo,etat_prise_type_ef
FRIONE1P1,en_service,libre,2026-12-17T09:00:00+01:00,,fonctionnel,,
FRIONE1P2,en_service,occupe,2026-12-17T09:00:00+01:00,,fonctionnel,,
FRIZIV1P1,hors_service,inconnu,2026-12-17T08:00:00+01:00,hors_service,,,
'''
GOT = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, data, ct='application/json'):
        self.send_response(code); self.send_header('Content-Type', ct); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        if self.path == '/static.csv':
            return self.send(200, STATIC.encode('utf-8-sig'), 'text/csv')
        if self.path == '/dyn.csv.gz':
            return self.send(200, gzip.compress(DYN.encode()), 'application/gzip')
        self.send(404, b'{}')

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)))
        GOT.append(body)
        if self.path == '/route':
            if body['locations'][0]['lat'] > 80:
                return self.send(400, json.dumps({'error': 'No suitable edges near location'}).encode())
            return self.send(200, json.dumps({'trip': {'language': body.get('language'), 'summary': {'length': 465.2, 'time': 16200},
                                                       'legs': [{'shape': 'abc', 'maneuvers': [{'type': 1, 'instruction': 'Conduisez vers le sud sur la rue de Rivoli.'}]}]}}).encode())
        self.send(404, b'{}')


fake = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
FP = fake.server_address[1]
threading.Thread(target=fake.serve_forever, daemon=True).start()
cfg = {'token': 't' * 32, 'calendars': [], 'mailboxes': [], 'valhalla': f'http://127.0.0.1:{FP}', 'map_pmtiles': pmf,
       'irve': False, 'irve_static_url': f'http://127.0.0.1:{FP}/static.csv', 'irve_dynamic_url': f'http://127.0.0.1:{FP}/dyn.csv.gz'}
json.dump(cfg, open('/tmp/pont-nav.json', 'w'))
os.environ['PONT_CONFIG'] = '/tmp/pont-nav.json'
pont.CFG = pont.load_config()
pont.IRVE.refresh_static(); pont.IRVE.refresh_dynamic()
srv = ThreadingHTTPServer(('127.0.0.1', 0), pont.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()


def call(path, body=None, token='t' * 32, raw=False):
    h = {'Authorization': 'Bearer ' + token}
    if body is not None:
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            d = r.read(); return r.status, (d if raw else json.loads(d or b'{}')), dict(r.headers)
    except urllib.error.HTTPError as e:
        d = e.read(); return e.code, (d if raw else json.loads(d or b'{}')), dict(e.headers)


# ---------- carte ----------
allok = True
for (z, x, y), t in tiles.items():
    c, d, h = call(f'/api/tiles/{z}/{x}/{y}.mvt', raw=True)
    allok = allok and c == 200 and d == t and h.get('Content-Encoding') == 'gzip'
check(allok, f'les {len(tiles)} tuiles sont relues à l’identique (répertoires feuilles compris)')
c, d, _ = call('/api/tiles/3/0/1.mvt', raw=True)
check(c == 204, 'tuile absente : réponse vide (204)')
c, d, _ = call('/api/tiles/9/0/0.mvt', raw=True)
check(c == 204, 'zoom au-delà de la carte : réponse vide')
c, d, _ = call('/api/tiles/1/0/0.mvt', token='faux', raw=True)
check(c == 401, 'tuiles : jeton obligatoire')
c, b, _ = call('/api/tiles/../../etc/passwd')
check(c == 404, 'chemin de tuile invalide refusé')
c, b, _ = call('/api/map')
check(c == 200 and b['maxzoom'] == 3 and abs(b['bounds'][0] + 5.4) < 1e-6, 'infos de la carte')

# ---------- itinéraire ----------
req = {'locations': [{'lat': 48.86, 'lon': 2.35}, {'lat': 45.76, 'lon': 4.85}], 'costing': 'auto', 'language': 'fr-FR'}
c, b, _ = call('/api/route', req)
check(c == 200 and b['trip']['summary']['length'] == 465.2 and GOT[-1]['language'] == 'fr-FR', 'itinéraire calculé par Valhalla (demande transmise telle quelle)')
c, b, _ = call('/api/route', {'locations': [{'lat': 89, 'lon': 0}, {'lat': 45, 'lon': 4}]})
check(c == 502 and 'No suitable edges' in b['error'], 'erreur de Valhalla relayée clairement')
c, b, _ = call('/api/route', req, token='faux')
check(c == 401, 'itinéraire : jeton obligatoire')

# ---------- bornes ----------
c, b, _ = call('/api/irve?bbox=4.7,45.7,4.9,45.8')
names = [s['name'] for s in b['stations']]
check(c == 200 and set(names) == {'Aire de Lyon', 'Superchargeur Lyon', 'Place Bellecour'}, 'bornes dans la zone (Lyon), pas celles de Paris')
d = {s['name']: s for s in b['stations']}
check(d['Aire de Lyon']['n'] == 2 and d['Aire de Lyon']['free'] == 1 and d['Aire de Lyon']['busy'] == 1, 'station regroupée : 2 points, 1 libre, 1 occupé (temps réel)')
check(d['Place Bellecour']['down'] == 1 and d['Place Bellecour']['kw'] == 22, 'hors service + puissance en watts corrigée (22000 → 22 kW)')
check(d['Superchargeur Lyon']['unknown'] == 1, 'opérateur sans temps réel : statut inconnu')
c, b, _ = call('/api/irve?bbox=4.7,45.7,4.9,45.8&op=' + urllib.parse.quote('IONITY|Izivia'))
check(sorted(s['name'] for s in b['stations']) == ['Aire de Lyon', 'Place Bellecour'], 'filtre par opérateur (plusieurs)')
c, b, _ = call('/api/irve?bbox=4.7,45.7,4.9,45.8&kw=100&plug=CCS&libre=1')
check([s['name'] for s in b['stations']] == ['Aire de Lyon'], 'filtres puissance + prise + « libre maintenant »')
c, b, _ = call('/api/irve/station?id=FRIONE1')
check(c == 200 and b['price'] == '0.59€/kWh' and [p['state'] for p in b['points']] == ['libre', 'occupe'], 'détail d’une station (tarif, état de chaque point)')
c, b, _ = call('/api/irve/operators')
ops = {o['name']: o for o in b['operators']}
check(ops['IONITY']['live'] and not ops['Tesla Supercharger']['live'] and ops['Izivia']['stations'] == 2, 'liste des opérateurs (avec ou sans temps réel)')
check('Op' not in ops, 'ligne sans coordonnées ignorée')
c, b, _ = call('/api/irve?bbox=-5,41,10,51')
check(c == 403, 'zone trop grande refusée (protège le NAS)')
c, b, _ = call('/api/health')
check(b['route'] and b['map'] and b['irve'] == 4, 'état du pont : itinéraires, carte, bornes')
print('\nRÉSULTAT :', 'tout est bon' if ok else 'des tests échouent')
sys.exit(0 if ok else 1)
