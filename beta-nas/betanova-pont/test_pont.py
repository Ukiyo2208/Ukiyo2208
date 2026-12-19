"""Tests du pont avec de faux serveurs CalDAV / ICS et un faux IMAP (aucun accès réseau)."""
import json
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))
import pont  # noqa: E402

PARIS = ZoneInfo('Europe/Paris')
today = datetime.now(PARIS).date()
d = lambda n: (today + timedelta(days=n)).strftime('%Y%m%d')  # noqa: E731

# ---------- faux iCloud CalDAV ----------
ICAL_PERSO = f"""BEGIN:VCALENDAR\r
VERSION:2.0\r
BEGIN:VTIMEZONE\r
TZID:Europe/Paris\r
BEGIN:STANDARD\r
DTSTART:19701025T030000\r
TZOFFSETFROM:+0200\r
TZOFFSETTO:+0100\r
END:STANDARD\r
END:VTIMEZONE\r
BEGIN:VEVENT\r
UID:sport-1\r
SUMMARY:Sport\\, salle\r
DTSTART;TZID=Europe/Paris:{d(-7)}T183000\r
DTEND;TZID=Europe/Paris:{d(-7)}T193000\r
RRULE:FREQ=DAILY;INTERVAL=1;COUNT=30\r
EXDATE;TZID=Europe/Paris:{d(1)}T183000\r
BEGIN:VALARM\r
TRIGGER:-PT15M\r
ACTION:DISPLAY\r
SUMMARY:ne doit pas apparaître\r
END:VALARM\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:sport-1\r
RECURRENCE-ID;TZID=Europe/Paris:{d(2)}T183000\r
SUMMARY:Sport (décalé)\r
DTSTART;TZID=Europe/Paris:{d(2)}T200000\r
DTEND;TZID=Europe/Paris:{d(2)}T210000\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:anniv\r
SUMMARY:Anniversaire de Léa\r
DTSTART;VALUE=DATE:{d(3)}\r
DTEND;VALUE=DATE:{d(4)}\r
LOCATION:Lyon\r
END:VEVENT\r
END:VCALENDAR\r
"""


class FakeCalDAV(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype='application/xml'):
        b = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _auth_ok(self):
        import base64
        return self.headers.get('Authorization') == 'Basic ' + base64.b64encode(b'marc@icloud.com:abcd-efgh-ijkl-mnop').decode()

    def do_PROPFIND(self):
        self.rfile.read(int(self.headers.get('Content-Length', 0)))
        if not self._auth_ok():
            return self._send(401, '')
        if self.path == '/':
            return self._send(207, '<d:multistatus xmlns:d="DAV:"><d:response><d:href>/</d:href><d:propstat><d:prop><d:current-user-principal><d:href>/123/principal/</d:href></d:current-user-principal></d:prop></d:propstat></d:response></d:multistatus>')
        if self.path == '/123/principal/':
            # iCloud renvoie un autre hôte (p42-caldav...) : on simule par une URL absolue
            return self._send(207, f'<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response><d:href>/123/principal/</d:href><d:propstat><d:prop><c:calendar-home-set><d:href>http://127.0.0.1:{PORT_CAL}/123/calendars/</d:href></c:calendar-home-set></d:prop></d:propstat></d:response></d:multistatus>')
        if self.path == '/123/calendars/':
            return self._send(207, '''<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:a="http://apple.com/ns/ical/">
<d:response><d:href>/123/calendars/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>
<d:response><d:href>/123/calendars/home/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/><c:calendar/></d:resourcetype><d:displayname>Perso</d:displayname><a:calendar-color>#34AADCFF</a:calendar-color><c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set></d:prop></d:propstat></d:response>
<d:response><d:href>/123/calendars/tasks/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/><c:calendar/></d:resourcetype><d:displayname>Rappels</d:displayname><c:supported-calendar-component-set><c:comp name="VTODO"/></c:supported-calendar-component-set></d:prop></d:propstat></d:response>
</d:multistatus>''')
        return self._send(404, '')

    def do_REPORT(self):
        body = self.rfile.read(int(self.headers.get('Content-Length', 0))).decode()
        assert 'time-range' in body, 'REPORT sans plage horaire'
        if self.path == '/123/calendars/tasks/':
            raise AssertionError('la liste de rappels ne doit pas être interrogée')
        cdata = ICAL_PERSO.replace('&', '&amp;').replace('<', '&lt;')
        return self._send(207, f'<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response><d:href>/123/calendars/home/a.ics</d:href><d:propstat><d:prop><c:calendar-data>{cdata}</c:calendar-data></d:prop></d:propstat></d:response></d:multistatus>')

    def do_GET(self):  # lien ICS publié par Outlook (fuseau Windows, retour à la ligne « plié »)
        if self.path != '/owa/calendar/abc/reachcalendar.ics':
            return self._send(404, '')
        ics = ("BEGIN:VCALENDAR\r\nMETHOD:PUBLISH\r\nBEGIN:VTIMEZONE\r\nTZID:Romance Standard Time\r\nEND:VTIMEZONE\r\n"
               f"BEGIN:VEVENT\r\nUID:w1\r\nSUMMARY:Réunion d'équipe hebdomadaire avec le service\r\n  technique\r\n"
               f"DTSTART;TZID=Romance Standard Time:{d(-14)}T090000\r\nDTEND;TZID=Romance Standard Time:{d(-14)}T100000\r\n"
               f"RRULE:FREQ=WEEKLY;UNTIL={d(60)}T090000Z;INTERVAL=1;BYDAY={['MO','TU','WE','TH','FR','SA','SU'][today.weekday()]}\r\n"
               "LOCATION:Salle B\r\nEND:VEVENT\r\n"
               f"BEGIN:VEVENT\r\nUID:w2\r\nSUMMARY:Annulé\r\nSTATUS:CANCELLED\r\nDTSTART:{d(1)}T080000Z\r\nDTEND:{d(1)}T090000Z\r\nEND:VEVENT\r\n"
               "END:VCALENDAR\r\n")
        return self._send(200, ics, 'text/calendar')


# ---------- faux IMAP ----------
MAILS = {
    b'101': (b'(\\Seen)', b'From: =?utf-8?q?Banque_Populaire?= <info@banque.fr>\r\nSubject: Votre relev\xc3\xa9\r\nDate: Tue, 15 Dec 2026 08:00:00 +0100\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nBonjour,\r\nvotre relev\xc3\xa9 est disponible.\r\n'),
    b'102': (b'()', b'From: "L\xc3\xa9a Martin" <lea@gmail.com>\r\nSubject: =?utf-8?b?RMOubmVyIHNhbWVkaSA/?=\r\nDate: Wed, 16 Dec 2026 09:30:00 +0100\r\nMIME-Version: 1.0\r\nContent-Type: multipart/alternative; boundary=XX\r\n\r\n--XX\r\nContent-Type: text/html; charset=utf-8\r\n\r\n<html><head><style>p{color:red}</style></head><body><p>Salut !</p><p>Tu es dispo samedi soir &agrave; 20h ?</p></body></html>\r\n--XX--\r\n'),
}
CALLS = []


class FakeIMAP:
    def __init__(self, host, port, timeout=None):
        CALLS.append(('connect', host))

    def login(self, u, p):
        if p != 'app-pass':
            import imaplib
            raise imaplib.IMAP4.error('[AUTHENTICATIONFAILED] Invalid credentials')
        return 'OK', [b'']

    def select(self, folder, readonly=False):
        CALLS.append(('select', folder, readonly))
        return 'OK', [b'2']

    def uid(self, cmd, *args):
        CALLS.append(('uid', cmd) + args)
        if cmd == 'search':
            return 'OK', [b'101 102']
        if cmd == 'fetch':
            uids, what = args[0].split(','), args[1]
            assert 'PEEK' in what, 'doit lire sans marquer comme lu'
            data = []
            for u in uids:
                fl, raw = MAILS[u.encode()]
                data.append((b'1 (UID ' + u.encode() + b' FLAGS ' + fl + b' BODY[] {' + str(len(raw)).encode() + b'}', raw))
                data.append(b')')
            return 'OK', data
        if cmd == 'store':
            raise AssertionError('le pont ne doit jamais modifier une boîte')

    def logout(self):
        return 'BYE', []


def get(path, token='t' * 32):
    req = urllib.request.Request(f'http://127.0.0.1:{PORT_PONT}{path}', headers={'Authorization': 'Bearer ' + token, 'Origin': 'http://localhost:8000'})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read()), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), dict(e.headers)


if __name__ == '__main__':
    import urllib.error
    cal = ThreadingHTTPServer(('127.0.0.1', 0), FakeCalDAV)
    PORT_CAL = cal.server_address[1]
    threading.Thread(target=cal.serve_forever, daemon=True).start()
    cfg = {
        'token': 't' * 32, 'timezone': 'Europe/Paris', 'port': 0, 'allowed_origins': ['http://localhost:8000'],
        'calendars': [
            {'name': 'iCloud', 'type': 'caldav', 'url': f'http://127.0.0.1:{PORT_CAL}/', 'user': 'marc@icloud.com', 'password': 'abcd-efgh-ijkl-mnop'},
            {'name': 'Outlook', 'type': 'ics', 'url': f'http://127.0.0.1:{PORT_CAL}/owa/calendar/abc/reachcalendar.ics', 'color': '#0078d4'},
        ],
        'mailboxes': [
            {'name': 'Gmail', 'host': 'imap.gmail.com', 'user': 'marc@gmail.com', 'password': 'app-pass'},
            {'name': 'iCloud', 'host': 'imap.mail.me.com', 'user': 'marc@icloud.com', 'password': 'faux'},
        ],
    }
    path = '/tmp/pont-test-config.json'
    json.dump(cfg, open(path, 'w'))
    os.environ['PONT_CONFIG'] = path
    pont.imaplib.IMAP4_SSL = FakeIMAP
    pont.CFG = pont.load_config()
    pont.TZ = ZoneInfo('Europe/Paris')
    srv = ThreadingHTTPServer(('127.0.0.1', 0), pont.Handler)
    PORT_PONT = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    ok = True

    def check(cond, label):
        global ok
        print(('OK  ' if cond else 'ÉCHEC ') + label)
        ok = ok and cond

    code, body, h = get('/api/health', token='mauvais')
    check(code == 401, 'jeton refusé si faux')
    code, body, h = get('/api/health')
    check(code == 200 and body['ok'], 'santé OK avec le bon jeton')
    check(h.get('Access-Control-Allow-Origin') == 'http://localhost:8000', 'CORS limité à l’origine autorisée')

    code, body, _ = get('/api/agenda?days=7')
    ev = body['events']
    titles = [(e['start'][:16], e['title'], e['cal']) for e in ev]
    for t in titles:
        print('     ', t)
    check(not body['errors'], 'aucune erreur d’agenda')
    sport = [e for e in ev if e['title'].startswith('Sport')]
    check(any(e['title'] == 'Sport, salle' for e in sport), 'événement récurrent développé + texte « \\, » décodé')
    check(not any(e['start'][:10] == (today + timedelta(days=1)).isoformat() and e['title'] == 'Sport, salle' for e in sport), 'date exclue (EXDATE) absente')
    moved = [e for e in sport if e['title'] == 'Sport (décalé)']
    check(len(moved) == 1 and moved[0]['start'][11:16] == '20:00', 'occurrence modifiée (RECURRENCE-ID) déplacée à 20:00')
    check(not any(e['title'] == 'Sport, salle' and e['start'][:10] == (today + timedelta(days=2)).isoformat() for e in sport), 'pas de doublon pour l’occurrence modifiée')
    an = [e for e in ev if e['title'] == 'Anniversaire de Léa']
    check(len(an) == 1 and an[0]['allDay'] and an[0]['location'] == 'Lyon', 'événement « journée entière » avec lieu')
    reu = [e for e in ev if e['title'].startswith('Réunion')]
    check(len(reu) == 1 and reu[0]['start'][11:16] == '09:00' and reu[0]['title'].endswith('service technique'), 'Outlook : fuseau Windows, ligne pliée, récurrence hebdo')
    check(not any(e['title'] == 'Annulé' for e in ev), 'événement annulé ignoré')
    check(not any('ne doit pas' in e['title'] for e in ev), 'contenu des alarmes ignoré')
    check(all('#' in e['color'] for e in ev) and any(e['cal'] == 'iCloud · Perso' for e in ev), 'nom et couleur du calendrier iCloud')
    check(ev == sorted(ev, key=lambda e: (e['start'], not e['allDay'])), 'événements triés par heure')

    code, body, _ = get('/api/mails?limit=20')
    for m in body['mails']:
        print('     ', m['box'], m['from'], '|', m['subject'], '| non lu' if m['unread'] else '', '|', m['snippet'][:50])
    check(len(body['mails']) == 2 and len(body['errors']) == 1 and 'iCloud' in body['errors'][0], 'Gmail lu, erreur iCloud signalée sans tout bloquer')
    lea = next(m for m in body['mails'] if m['fromAddr'] == 'lea@gmail.com')
    check(lea['subject'] == 'Dîner samedi ?' and lea['from'] == 'Léa Martin' and lea['unread'], 'en-têtes encodés décodés, non lu détecté')
    check('dispo samedi soir à 20h' in lea['snippet'] and 'color' not in lea['snippet'], 'HTML converti en texte (sans le CSS)')
    check(body['mails'][0]['uid'] == '102', 'mails triés du plus récent au plus ancien')
    check(all(c[2] is True for c in CALLS if c[0] == 'select'), 'boîte ouverte en lecture seule (EXAMINE)')

    code, body, _ = get('/api/mail?box=Gmail&uid=102')
    check(code == 200 and body['text'].startswith('Salut !'), 'lecture d’un mail complet')
    code, body, _ = get('/api/mail?box=Gmail&uid=1;DROP')
    check(code == 404, 'identifiant de mail invalide refusé')
    # Événement avec DURATION (sans DTEND) : la durée doit être lue
    evs = pont.parse_events(f"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:dur-1\r\nSUMMARY:Dentiste\r\nDTSTART;TZID=Europe/Paris:{d(1)}T100000\r\nDURATION:PT1H30M\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    w0 = datetime.now(PARIS).replace(hour=0, minute=0, second=0, microsecond=0)
    out = pont.expand(evs, w0, w0 + timedelta(days=7), 'Test', '#000000')
    check(len(out) == 1 and out[0]['end'][11:16] == '11:30', 'événement avec DURATION : fin à 11:30')
    # Les adresses du réseau local et du tailnet sont refusées pour les podcasts
    pont.CFG['allow_private_feeds'] = False
    for bad in ('http://127.0.0.1/x', 'http://192.168.1.10/x', 'http://100.101.102.103/x', 'http://[::ffff:192.168.1.1]/x'):
        try:
            pont.public_url(bad); refuse = False
        except PermissionError:
            refuse = True
        check(refuse, f'adresse non publique refusée : {bad}')
    print('\nRÉSULTAT :', 'tout est bon' if ok else 'des tests échouent')
    sys.exit(0 if ok else 1)
