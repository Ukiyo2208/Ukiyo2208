"""Mails et agendas de Bêta Hub lus par l'API de Bêta Tool (simulée) : fusion, jeton, rien marqué comme lu, exemples ignorés."""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))
import pont  # noqa: E402

demain = (datetime.now() + timedelta(days=1)).date().isoformat()
vus = []


class FauxTool(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        vus.append(self.path)
        if self.headers.get('Authorization') != 'Bearer bt_lecture':
            return self.rep(401, {'error': 'Jeton invalide'})
        r = {
            '/api/v1/calendars': [{'id': 'x-a-1', 'name': 'iCloud perso', 'color': '#ff0000', 'provider': 'icloud'},
                                  {'id': 'x-b-2', 'name': 'Travail', 'provider': 'iphone'}],
            '/api/v1/events': [{'cal': 'x-a-1', 'title': 'Dentiste', 'start': f'{demain}T15:00:00', 'end': f'{demain}T15:30:00', 'allday': False, 'location': 'Lyon'},
                               {'cal': 'x-b-2', 'title': 'Doublon iPhone', 'start': f'{demain}T09:00:00', 'end': f'{demain}T10:00:00', 'allday': False}],
            '/api/v1/mail/accounts': [{'id': 'acc1', 'label': 'Gmail', 'email': 'moi@gmail.com', 'provider': 'gmail'}],
            '/api/v1/mail/messages': {'messages': [{'uid': '42', 'from': [{'name': 'EDF', 'email': 'facture@edf.fr'}], 'subject': 'Votre facture',
                                                    'date': 1766000000, 'seen': False}]},
            '/api/v1/mail/messages/acc1/42': {'uid': '42', 'from': [{'name': 'EDF', 'email': 'facture@edf.fr'}], 'to': [{'email': 'moi@gmail.com'}],
                                              'subject': 'Votre facture', 'date': 1766000000, 'text': 'Bonjour, voici votre facture.',
                                              'attachments': [{'name': 'facture.pdf'}]},
        }.get(u.path)
        return self.rep(200, r) if r is not None else self.rep(404, {'error': 'introuvable'})

    def rep(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)


tool = ThreadingHTTPServer(('127.0.0.1', 0), FauxTool)
threading.Thread(target=tool.serve_forever, daemon=True).start()

dossier = tempfile.mkdtemp()
conf = os.path.join(dossier, 'config.json')
json.dump({'token': 't' * 32, 'calendars': [{'name': 'iCloud', 'type': 'caldav', 'url': 'https://caldav.icloud.com/', 'user': 'ton-adresse@icloud.com',
                                             'password': 'xxxx-xxxx-xxxx-xxxx'}],
           'mailboxes': [{'name': 'Gmail', 'host': 'imap.gmail.com', 'user': 'ton-adresse@gmail.com', 'password': 'xxxx-xxxx-xxxx-xxxx'}]}, open(conf, 'w'))
os.environ['PONT_CONFIG'] = conf
os.environ['BETA_TOOL_URL'] = f'http://127.0.0.1:{tool.server_address[1]}'
os.environ['BETA_TOOL_JETON'] = 'bt_lecture'
pont.CFG = pont.load_config()
pont.TZ = ZoneInfo('Europe/Paris')
pont.ETAT_DIR = os.path.join(dossier, 'etat')
srv = ThreadingHTTPServer(('127.0.0.1', 0), pont.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
ok = True


def get(path):
    req = urllib.request.Request(f'http://127.0.0.1:{srv.server_address[1]}{path}', headers={'Authorization': 'Bearer ' + 't' * 32})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b'{}')


def check(nom, cond):
    global ok
    print(('OK   ' if cond else 'ÉCHEC ') + nom)
    ok &= bool(cond)


check('exemples de config.json ignorés', pont.CFG['calendars'] == [] and pont.CFG['mailboxes'] == [])
code, a = get('/api/agenda?days=7')
check('agenda de Bêta Hub', code == 200 and [e['title'] for e in a['events']] == ['Dentiste'] and a['errors'] == [])
ev = a['events'][0]
check('nom, couleur et fuseau', ev['cal'] == 'iCloud perso' and ev['color'] == '#ff0000' and ev['start'].endswith(('+01:00', '+02:00')))
code, m = get('/api/mails')
check('mails de Bêta Hub', code == 200 and len(m['mails']) == 1 and m['mails'][0]['from'] == 'EDF' and m['mails'][0]['unread'] and m['mails'][0]['box'] == 'Gmail')
code, d = get('/api/mail?box=Gmail&uid=42')
check('lecture d’un mail', code == 200 and d['text'].startswith('Bonjour') and d['attachments'] == ['facture.pdf'] and d['to'] == 'moi@gmail.com')
check('jamais marqué comme lu', not any('mark_read' in v for v in vus))
os.environ['BETA_TOOL_JETON'] = 'bt_faux'
pont.CACHE.clear()
code, a = get('/api/agenda?days=7')
check('jeton refusé : erreur lisible', code == 200 and any('Jeton invalide' in x for x in a['errors']))

srv.shutdown()
tool.shutdown()
print('TOUT VA BIEN' if ok else 'DES TESTS ÉCHOUENT')
sys.exit(0 if ok else 1)
