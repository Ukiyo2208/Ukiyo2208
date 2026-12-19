#!/usr/bin/env python3
"""
Betanova – pont NAS (lecture seule)

Lit l'agenda (CalDAV iCloud, lien ICS Outlook/Exchange) et les mails
(IMAP Gmail, iCloud) et les met à disposition de Betanova en JSON.

Rien n'est jamais modifié : les boîtes mail sont ouvertes en lecture seule
(EXAMINE) et les messages lus avec BODY.PEEK, donc ils restent « non lus ».

Configuration : config.json (voir config.example.json), à garder sur le NAS.
"""
import base64
import email
import email.policy
import email.utils
import hashlib
import hmac
import html
import html.parser
import csv
import gzip
import imaplib
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import struct
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr

VERSION = '1.6'
CONFIG_PATH = os.environ.get('PONT_CONFIG', '/config/config.json')


def load_config():
    with open(os.environ.get('PONT_CONFIG', CONFIG_PATH), encoding='utf-8') as f:
        cfg = json.load(f)
    if not cfg.get('token') or len(cfg['token']) < 24:
        sys.exit('config.json : « token » manquant ou trop court (24 caractères minimum).')
    cfg.setdefault('timezone', 'Europe/Paris')
    cfg.setdefault('allowed_origins', ['*'])
    cfg.setdefault('calendars', [])
    cfg.setdefault('mailboxes', [])
    cfg.setdefault('port', 8790)
    # exemples laissés tels quels dans config.json (ton-adresse@…, xxxx-xxxx…) : ignorés plutôt qu'affichés en erreur
    exemple = lambda x: re.search(r'ton-adresse|xxxx-xxxx|…', json.dumps(x, ensure_ascii=False))
    cfg['calendars'] = [c for c in cfg['calendars'] if not exemple(c)]
    cfg['mailboxes'] = [b for b in cfg['mailboxes'] if not exemple(b)]
    cfg.setdefault('files_root', '')
    cfg.setdefault('max_upload_mb', 200)
    cfg.setdefault('immich', {})
    cfg.setdefault('valhalla', '')            # ex. http://192.168.1.50:8002
    cfg.setdefault('map_pmtiles', '')         # ex. /cartes/france.pmtiles
    cfg.setdefault('irve', True)
    cfg.setdefault('irve_static_url', 'https://transport.data.gouv.fr/resources/84013/download')
    cfg.setdefault('irve_dynamic_url', 'https://transport.data.gouv.fr/resources/84098/download')
    cfg.setdefault('irve_dynamic_minutes', 5)
    return cfg


CFG = None
TZ = None

# ---------------------------------------------------------------- utilitaires


def log(*a):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)


class Cache:
    """Petit cache mémoire pour ne pas interroger iCloud/Gmail à chaque ouverture."""

    def __init__(self):
        self.d, self.lock = {}, threading.Lock()

    def get(self, key, ttl, fn):
        with self.lock:
            hit = self.d.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        val = fn()
        with self.lock:
            self.d[key] = (time.time(), val)
        return val

    def clear(self):
        with self.lock:
            self.d.clear()

    def drop(self, key):
        with self.lock:
            self.d.pop(key, None)


CACHE = Cache()

# Fuseaux Windows utilisés par Outlook/Exchange dans les fichiers ICS
WIN_TZ = {
    'Romance Standard Time': 'Europe/Paris', 'W. Europe Standard Time': 'Europe/Berlin',
    'Central Europe Standard Time': 'Europe/Budapest', 'Central European Standard Time': 'Europe/Warsaw',
    'GMT Standard Time': 'Europe/London', 'Greenwich Standard Time': 'Atlantic/Reykjavik',
    'UTC': 'UTC', 'Coordinated Universal Time': 'UTC', 'E. Europe Standard Time': 'Europe/Chisinau',
    'FLE Standard Time': 'Europe/Kiev', 'GTB Standard Time': 'Europe/Bucharest',
    'Morocco Standard Time': 'Africa/Casablanca', 'Eastern Standard Time': 'America/New_York',
    'Pacific Standard Time': 'America/Los_Angeles', 'Central Standard Time': 'America/Chicago',
    'Reunion Standard Time': 'Indian/Reunion', 'SA Western Standard Time': 'America/La_Paz',
}


def zone(tzid):
    if not tzid:
        return TZ
    tzid = tzid.strip('"')
    try:
        return ZoneInfo(WIN_TZ.get(tzid, tzid))
    except Exception:
        # ex. « /freeassociation.sourceforge.net/Europe/Paris »
        m = re.search(r'([A-Za-z]+/[A-Za-z_]+)$', tzid)
        if m:
            try:
                return ZoneInfo(m.group(1))
            except Exception:
                pass
        return TZ


# ---------------------------------------------------------------- ICS


def unfold(text):
    return re.sub(r'\r?\n[ \t]', '', text.replace('\r\n', '\n'))


def unescape(v):
    return re.sub(r'\\([\\;,nN])', lambda m: '\n' if m.group(1) in 'nN' else m.group(1), v)


def parse_prop(line):
    """« DTSTART;TZID=Europe/Paris:20261218T143000 » -> ('DTSTART', {'TZID': ...}, valeur)"""
    i, q = 0, False
    while i < len(line):
        ch = line[i]
        if ch == '"':
            q = not q
        elif ch == ':' and not q:
            break
        i += 1
    head, val = line[:i], line[i + 1:]
    parts = head.split(';')
    params = {}
    for p in parts[1:]:
        if '=' in p:
            k, v = p.split('=', 1)
            params[k.upper()] = v
    return parts[0].upper(), params, val


def parse_dt(val, params):
    """Renvoie (datetime « aware » ou date, journée_entière)."""
    val = val.strip()
    if params.get('VALUE') == 'DATE' or re.fullmatch(r'\d{8}', val):
        return date(int(val[:4]), int(val[4:6]), int(val[6:8])), True
    m = re.fullmatch(r'(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z?)', val)
    if not m:
        raise ValueError('date illisible : ' + val)
    y, mo, d, h, mi, s, z = m.groups()
    dt = datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0))
    if z:
        return dt.replace(tzinfo=timezone.utc), False
    return dt.replace(tzinfo=zone(params.get('TZID'))), False


def parse_duration(v):
    m = re.fullmatch(r'([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?', v.strip())
    if not m:
        return None
    sign, w, d, h, mi, s = m.groups()
    td = timedelta(weeks=int(w or 0), days=int(d or 0), hours=int(h or 0), minutes=int(mi or 0), seconds=int(s or 0))
    return -td if sign == '-' else td


def parse_events(ics_text):
    """Extrait les VEVENT d'un calendrier ICS (sans les VALARM ni VTIMEZONE)."""
    events, cur, depth_skip = [], None, 0
    for raw in unfold(ics_text).split('\n'):
        line = raw.strip('\r')
        if not line:
            continue
        up = line.upper()
        if up == 'BEGIN:VEVENT':
            cur = {'exdates': []}
            continue
        if cur is None:
            continue
        if up.startswith('BEGIN:'):
            depth_skip += 1
            continue
        if up.startswith('END:') and depth_skip:
            depth_skip -= 1
            continue
        if up == 'END:VEVENT':
            events.append(cur)
            cur = None
            continue
        if depth_skip:
            continue
        name, params, val = parse_prop(line)
        try:
            if name == 'DTSTART':
                cur['start'], cur['allday'] = parse_dt(val, params)
            elif name == 'DTEND':
                cur['end'], _ = parse_dt(val, params)
            elif name == 'DURATION':
                cur['duration'] = parse_duration(val)
            elif name == 'SUMMARY':
                cur['title'] = unescape(val)
            elif name == 'LOCATION':
                cur['location'] = unescape(val)
            elif name == 'UID':
                cur['uid'] = val
            elif name == 'RRULE':
                cur['rrule'] = val
            elif name == 'EXDATE':
                for v in val.split(','):
                    cur['exdates'].append(parse_dt(v, params)[0])
            elif name == 'RECURRENCE-ID':
                cur['recid'], _ = parse_dt(val, params)
            elif name == 'STATUS':
                cur['status'] = val.upper()
            elif name == 'TRANSP':
                cur['transp'] = val.upper()
        except Exception as e:  # une propriété illisible ne doit pas tout casser
            log('ICS : propriété ignorée', name, e)
    return [e for e in events if 'start' in e]


def as_dt(x):
    """date -> datetime local à minuit (pour comparer avec la fenêtre)."""
    if isinstance(x, datetime):
        return x
    return datetime(x.year, x.month, x.day, tzinfo=TZ)


def key(x):
    return as_dt(x).astimezone(timezone.utc).replace(microsecond=0) if isinstance(x, datetime) else x


def expand(events, win_start, win_end, cal_name, color):
    """Développe les récurrences et ne garde que ce qui touche la fenêtre."""
    overrides = {}
    for e in events:
        if 'recid' in e:
            overrides.setdefault(e.get('uid'), {})[key(e['recid'])] = e
    out = []
    for e in events:
        if 'recid' in e or e.get('status') == 'CANCELLED':
            continue
        start, allday = e['start'], e.get('allday', False)
        if 'end' in e:
            length = as_dt(e['end']) - as_dt(start)
        elif e.get('duration'):
            length = e['duration']
        else:
            length = timedelta(days=1) if allday else timedelta(0)
        starts = [start]
        if e.get('rrule'):
            rule = e['rrule']
            if allday or start.tzinfo is None:
                rule = re.sub(r'(UNTIL=\d{8})(T\d{6}Z?)?', r'\1', rule)  # UNTIL doit être « naïf » ici
                base = datetime(start.year, start.month, start.day)
                lo, hi = (win_start - length).replace(tzinfo=None), win_end.replace(tzinfo=None)
            else:
                # avec une heure « aware », UNTIL doit être en UTC (suffixe Z)
                rule = re.sub(r'UNTIL=(\d{8})(?=;|$)', r'UNTIL=\1T235959Z', rule)
                rule = re.sub(r'UNTIL=(\d{8}T\d{6})(?=;|$)', r'UNTIL=\1Z', rule)
                base, lo, hi = start, win_start - length, win_end
            try:
                rr = rrulestr(rule, dtstart=base, forceset=True)
                exk = {key(x) if isinstance(x, datetime) else x for x in e['exdates']}
                starts = []
                for occ in rr.between(lo, hi, inc=True):
                    o = occ.date() if allday else occ
                    if (o if allday else key(o)) not in exk:
                        starts.append(o)
                    if len(starts) > 500:
                        break
            except Exception as err:
                log('Récurrence ignorée', e.get('title'), err)
                starts = [start]
        ov = overrides.get(e.get('uid'), {})
        for s in starts:
            ev = ov.get(key(s), e)
            if ev is not e:
                if ev.get('status') == 'CANCELLED':
                    continue
                s2 = ev['start']
                l2 = (as_dt(ev['end']) - as_dt(s2)) if 'end' in ev else ev.get('duration') or length
            else:
                s2, l2 = s, length
            st = as_dt(s2)
            en = st + l2
            if en < win_start or st > win_end or (en == st and st < win_start):
                continue
            ad = isinstance(s2, date) and not isinstance(s2, datetime)
            out.append({
                'cal': cal_name, 'color': color, 'title': ev.get('title') or '(sans titre)',
                'location': ev.get('location', ''), 'allDay': ad,
                'start': st.astimezone(TZ).isoformat(), 'end': en.astimezone(TZ).isoformat(),
            })
    # les occurrences modifiées déplacées dans la fenêtre depuis l'extérieur
    for uid, ovs in overrides.items():
        for k, ev in ovs.items():
            if ev.get('status') == 'CANCELLED':
                continue
            st = as_dt(ev['start'])
            en = as_dt(ev['end']) if 'end' in ev else st + (ev.get('duration') or timedelta(0))
            if st <= win_end and en >= win_start and not any(o['title'] == ev.get('title') and o['start'] == st.astimezone(TZ).isoformat() for o in out):
                out.append({'cal': cal_name, 'color': color, 'title': ev.get('title') or '(sans titre)', 'location': ev.get('location', ''),
                            'allDay': not isinstance(ev['start'], datetime), 'start': st.astimezone(TZ).isoformat(), 'end': en.astimezone(TZ).isoformat()})
    return out


# ---------------------------------------------------------------- HTTP / CalDAV


def http(method, url, user=None, password=None, body=None, headers=None, timeout=25):
    h = {'User-Agent': 'Betanova-pont/' + VERSION}
    h.update(headers or {})
    if user:
        h['Authorization'] = 'Basic ' + base64.b64encode(f'{user}:{password}'.encode()).decode()
    data = body.encode('utf-8') if isinstance(body, str) else body
    for _ in range(4):  # suit les redirections, y compris pour PROPFIND/REPORT
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
                return r.status, r.read().decode('utf-8', 'replace'), r.geturl()
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 307, 308) and e.headers.get('Location'):
                url = urllib.parse.urljoin(url, e.headers['Location'])
                continue
            if e.code == 207:
                return 207, e.read().decode('utf-8', 'replace'), url
            raise RuntimeError(f'{method} {urllib.parse.urlsplit(url).netloc} : erreur {e.code}'
                               + (' (identifiant ou mot de passe d’app refusé)' if e.code in (401, 403) else ''))
    raise RuntimeError('trop de redirections')


NS = {'d': 'DAV:', 'c': 'urn:ietf:params:xml:ns:caldav', 'a': 'http://apple.com/ns/ical/'}


def propfind(url, user, pw, props, depth='0'):
    body = '<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:a="http://apple.com/ns/ical/"><d:prop>' + props + '</d:prop></d:propfind>'
    _, text, final = http('PROPFIND', url, user, pw, body, {'Depth': depth, 'Content-Type': 'application/xml; charset=utf-8'})
    return ET.fromstring(text), final


def caldav_calendars(c):
    """Découverte standard : principal -> calendar-home-set -> calendriers d'événements."""
    url, user, pw = c['url'], c['user'], c['password']
    root, url = propfind(url, user, pw, '<d:current-user-principal/>')
    href = root.find('.//d:current-user-principal/d:href', NS)
    principal = urllib.parse.urljoin(url, href.text.strip()) if href is not None else url
    root, principal = propfind(principal, user, pw, '<c:calendar-home-set/>')
    href = root.find('.//c:calendar-home-set/d:href', NS)
    home = urllib.parse.urljoin(principal, href.text.strip()) if href is not None else principal
    root, home = propfind(home, user, pw, '<d:resourcetype/><d:displayname/><c:supported-calendar-component-set/><a:calendar-color/>', depth='1')
    cals = []
    for resp in root.findall('d:response', NS):
        if resp.find('.//d:resourcetype/c:calendar', NS) is None:
            continue
        comps = [x.get('name') for x in resp.findall('.//c:supported-calendar-component-set/c:comp', NS)]
        if comps and 'VEVENT' not in comps:
            continue  # listes de rappels (VTODO)
        name = (resp.findtext('.//d:displayname', default='', namespaces=NS) or '').strip()
        color = (resp.findtext('.//a:calendar-color', default='', namespaces=NS) or '').strip()[:7]
        cals.append({'href': urllib.parse.urljoin(home, resp.findtext('d:href', namespaces=NS).strip()), 'name': name, 'color': color})
    return cals


def caldav_events(c, start, end):
    out = []
    only = {n.lower() for n in c.get('only', [])}
    for cal in caldav_calendars(c):
        if only and cal['name'].lower() not in only:
            continue
        body = ('<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                '<d:prop><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
                f'<c:time-range start="{start.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}" end="{end.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"/>'
                '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
        _, text, _ = http('REPORT', cal['href'], c['user'], c['password'], body, {'Depth': '1', 'Content-Type': 'application/xml; charset=utf-8'})
        evs = []
        for node in ET.fromstring(text).findall('.//c:calendar-data', NS):
            if node.text:
                evs += parse_events(node.text)
        label = c.get('name', 'Agenda') + (' · ' + cal['name'] if cal['name'] else '')
        out += expand(evs, start, end, label, c.get('color') or cal['color'] or '#8b5cf6')
    return out


def ics_events(c, start, end):
    url = c['url'].replace('webcal://', 'https://', 1)
    _, text, _ = http('GET', url)
    if 'BEGIN:VCALENDAR' not in text:
        raise RuntimeError('le lien ne renvoie pas un calendrier ICS')
    return expand(parse_events(text), start, end, c.get('name', 'Agenda'), c.get('color') or '#0891b2')


# ---------------------------------------------------------------- Agenda de l'iPhone (raccourci)
# Un raccourci iOS lit l'app Calendrier (Exchange, iCloud, Google… tout ce que l'iPhone affiche) et envoie
# les événements ici : aucun mot de passe d'application. Le fichier est aussi lu par Bêta Tool (Bêta Hub).

ETAT_DIR = os.environ.get('PONT_ETAT') or '/etat'
IPHONE_MAX = 5000
OUI = {'oui', 'yes', 'true', '1', 'vrai'}


def iphone_fichier():
    return os.path.join(ETAT_DIR, 'agenda-iphone.json')


def _quand(v):
    """Date ISO 8601 du raccourci (« 2026-12-19T09:00:00+01:00 », « 2026-12-19 09:00 », « 2026-12-19 »)."""
    v = str(v or '').strip()
    if not v:
        raise ValueError('date vide')
    v = v.replace('Z', '+00:00')
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', v):
        return datetime.fromisoformat(v + 'T00:00:00').replace(tzinfo=TZ)
    d = datetime.fromisoformat(v.replace(' ', 'T', 1) if 'T' not in v else v)
    return d if d.tzinfo else d.replace(tzinfo=TZ)


def iphone_lire_envoi(corps):
    """Corps du raccourci → événements. JSON (liste d'objets) ou une ligne par événement :
    titre ;; début ;; fin ;; journée entière (oui/non) ;; lieu ;; calendrier"""
    texte = corps.decode('utf-8', 'replace').lstrip('\ufeff').strip()
    if texte.startswith('[') or texte.startswith('{'):
        brut = json.loads(texte)
        if isinstance(brut, dict):
            brut = brut.get('events') or brut.get('evenements') or []
        lignes = [[e.get('title') or e.get('titre'), e.get('start') or e.get('debut'), e.get('end') or e.get('fin'),
                   e.get('allDay', e.get('journee')), e.get('location') or e.get('lieu'), e.get('calendar') or e.get('calendrier')]
                  for e in brut if isinstance(e, dict)]
    else:
        lignes = [[x.strip() for x in l.split(';;')] for l in texte.splitlines() if ';;' in l]
    out, refus = [], 0
    for l in lignes[:IPHONE_MAX]:
        l = (list(l) + [''] * 6)[:6]
        try:
            st = _quand(l[1])
            en = _quand(l[2]) if str(l[2] or '').strip() else st + timedelta(hours=1)
        except (ValueError, TypeError):
            refus += 1
            continue
        jour = str(l[3]).strip().lower() in OUI if not isinstance(l[3], bool) else l[3]
        if jour:  # journée entière : de minuit à minuit (l'iPhone donne parfois 23:59 comme fin)
            st = st.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
            fin = en.astimezone(TZ)
            en = fin.replace(hour=0, minute=0, second=0, microsecond=0)
            if en <= st or fin != en:
                en += timedelta(days=1)
        if en < st:
            en = st
        out.append({'title': str(l[0] or '').strip()[:200] or '(sans titre)', 'start': st.astimezone(TZ).isoformat(),
                    'end': en.astimezone(TZ).isoformat(), 'allDay': jour, 'location': str(l[4] or '').strip()[:200],
                    'calendar': str(l[5] or '').strip()[:80] or 'iPhone'})
    return out, refus


def iphone_enregistrer(evs):
    os.makedirs(ETAT_DIR, exist_ok=True)
    tmp = iphone_fichier() + '.part'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'at': datetime.now(TZ).isoformat(), 'events': evs}, f, ensure_ascii=False)
    os.chmod(tmp, 0o644)  # Bêta Tool le lit (lecture seule)
    os.replace(tmp, iphone_fichier())


def iphone_couleur(nom):
    tons = ['#0ea5e9', '#f97316', '#22c55e', '#e11d48', '#a855f7', '#eab308', '#14b8a6', '#6366f1']
    return tons[int(hashlib.sha1(nom.encode()).hexdigest(), 16) % len(tons)]


def iphone_evenements(start, end):
    """(événements de la fenêtre, alerte éventuelle) ; rien si le raccourci n'a jamais envoyé."""
    try:
        with open(iphone_fichier(), encoding='utf-8') as f:
            d = json.load(f)
    except (OSError, ValueError):
        return [], None
    out = []
    for e in d.get('events', []):
        try:
            st, en = datetime.fromisoformat(e['start']), datetime.fromisoformat(e['end'])
        except (KeyError, ValueError):
            continue
        if en < start or st > end:
            continue
        out.append({'cal': e.get('calendar') or 'iPhone', 'color': iphone_couleur(e.get('calendar') or 'iPhone'), 'title': e.get('title') or '(sans titre)',
                    'location': e.get('location', ''), 'allDay': bool(e.get('allDay')), 'start': e['start'], 'end': e['end']})
    alerte = None
    try:
        age = datetime.now(TZ) - datetime.fromisoformat(d['at'])
        if age > timedelta(days=2):
            alerte = f"Agenda de l'iPhone : dernier envoi du raccourci il y a {age.days} jours"
    except (KeyError, ValueError):
        pass
    return out, alerte


# ---------------------------------------------------------------- comptes de Bêta Hub (Bêta Tool)
# Les boîtes mail et agendas ajoutés dans Bêta Hub (iCloud, Gmail, Outlook, pro, CalDAV, .ics…) sont lus par l'API
# de Bêta Tool avec un jeton en lecture seule (mails:read, agenda:read) créé par l'installateur : rien à remplir deux fois.

def tool_conf():
    url = (os.environ.get('BETA_TOOL_URL') or (CFG.get('beta_tool') or {}).get('url') or '').rstrip('/')
    jeton = os.environ.get('BETA_TOOL_JETON') or (CFG.get('beta_tool') or {}).get('token') or ''
    return (url, jeton) if url and jeton.startswith('bt_') else (None, None)


def tool_get(path, **params):
    url, jeton = tool_conf()
    q = ('?' + urllib.parse.urlencode(params)) if params else ''
    req = urllib.request.Request(url + path + q, headers={'Authorization': 'Bearer ' + jeton, 'User-Agent': 'Betanova-pont/' + VERSION})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read() or b'null')
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read() or b'{}').get('error')
        except ValueError:
            msg = None
        raise RuntimeError(msg or f'Bêta Tool : erreur {e.code}') from None
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f'Bêta Tool injoignable ({e.__class__.__name__})') from None


def _local(v):
    """Date de Bêta Tool (heure locale sans fuseau, ou avec) → ISO avec le fuseau du pont."""
    d = datetime.fromisoformat(str(v).replace('Z', '+00:00'))
    return (d if d.tzinfo else d.replace(tzinfo=TZ)).astimezone(TZ)


def tool_agenda(start, end):
    cals = {c['id']: c for c in tool_get('/api/v1/calendars') or []}
    evs = tool_get('/api/v1/events', start=start.date().isoformat(), end=(end + timedelta(days=1)).date().isoformat()) or []
    out = []
    for e in evs:
        c = cals.get(e.get('cal')) or {}
        if c.get('provider') == 'iphone':  # déjà lu dans le fichier du raccourci
            continue
        try:
            st, en = _local(e['start']), _local(e.get('end') or e['start'])
        except (KeyError, ValueError):
            continue
        if en < start or st > end:
            continue
        out.append({'cal': c.get('name') or 'Bêta Hub', 'color': e.get('color') or c.get('color') or '#8b5cf6', 'title': e.get('title') or '(sans titre)',
                    'location': e.get('location') or '', 'allDay': bool(e.get('allday')), 'start': st.isoformat(), 'end': en.isoformat()})
    return out


def _qui(v):
    v = (v or [{}])[0] if isinstance(v, list) else (v or {})
    return (v.get('name') or v.get('email') or '', v.get('email') or '') if isinstance(v, dict) else (str(v), '')


def _date_mail(v):
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v, TZ).isoformat() if v else ''
        return _local(v).isoformat()
    except (ValueError, OSError):
        return ''


def tool_comptes_mail():
    return {a['label'] or a.get('email') or a['id']: a['id'] for a in tool_get('/api/v1/mail/accounts') or []}


def tool_mails(limit):
    out, errors = [], []
    for label, acc in tool_comptes_mail().items():
        try:
            d = tool_get('/api/v1/mail/messages', account=acc, limit=min(limit, 50))
        except RuntimeError as e:
            errors.append(f'{label} : {e}')
            continue
        for m in d.get('messages', []):
            nom, adr = _qui(m.get('from'))
            out.append({'box': label, 'uid': str(m.get('uid') or m.get('id') or ''), 'from': nom, 'fromAddr': adr,
                        'subject': m.get('subject') or '(sans objet)', 'date': _date_mail(m.get('date')),
                        'unread': not m.get('seen', m.get('isRead', True)), 'snippet': (m.get('preview') or m.get('snippet') or '')[:180]})
    return out, errors


def tool_mail_detail(box, uid):
    acc = tool_comptes_mail().get(box)
    if not acc or not re.fullmatch(r'\d+', uid or ''):
        raise KeyError('message introuvable')
    m = tool_get(f'/api/v1/mail/messages/{urllib.parse.quote(acc)}/{uid}')  # jamais marqué comme lu
    nom, adr = _qui(m.get('from'))
    to = ', '.join(x.get('email', '') for x in m.get('to') or [] if isinstance(x, dict))
    atts = [a.get('name') or a.get('filename') for a in m.get('attachments') or [] if isinstance(a, dict) and (a.get('name') or a.get('filename'))]
    return {'box': box, 'uid': uid, 'from': nom, 'fromAddr': adr, 'to': to, 'subject': m.get('subject') or '(sans objet)',
            'date': _date_mail(m.get('date')), 'text': (m.get('text') or '')[:60000], 'attachments': atts}


def agenda(days):
    now = datetime.now(TZ)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=days)
    events, errors = [], []
    for c in CFG['calendars']:
        try:
            fn = caldav_events if c.get('type') == 'caldav' else ics_events
            events += CACHE.get(('cal', c.get('name'), days), 300, lambda c=c, fn=fn: fn(c, start, end))
        except Exception as e:
            log('Agenda', c.get('name'), e)
            errors.append(f"{c.get('name', 'Agenda')} : {e}")
    if tool_conf()[0]:
        try:
            events += CACHE.get(('cal-hub', days), 300, lambda: tool_agenda(start, end))
        except Exception as e:
            log('Agenda Bêta Hub', e)
            errors.append(f'Bêta Hub : {e}')
    evs, alerte = iphone_evenements(start, end)
    events += evs
    if alerte:
        errors.append(alerte)
    events.sort(key=lambda e: (e['start'], not e['allDay']))
    return {'events': events, 'errors': errors, 'from': start.isoformat(), 'to': end.isoformat(), 'at': now.isoformat()}


# ---------------------------------------------------------------- IMAP (lecture seule)


class TextOnly(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'head'):
            self.skip += 1
        elif tag in ('br', 'p', 'div', 'tr', 'li', 'h1', 'h2', 'h3'):
            self.out.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'head') and self.skip:
            self.skip -= 1

    def handle_data(self, d):
        if not self.skip:
            self.out.append(d)


def html_to_text(h):
    p = TextOnly()
    try:
        p.feed(h)
    except Exception:
        return re.sub(r'<[^>]+>', ' ', h)
    return html.unescape(''.join(p.out))


def body_text(msg):
    plain, htm = None, None
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        if part.get_content_disposition() == 'attachment':
            continue
        ct = part.get_content_type()
        try:
            content = part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b''
            content = payload.decode(part.get_content_charset() or 'utf-8', 'replace')
        if ct == 'text/plain' and plain is None and isinstance(content, str):
            plain = content
        elif ct == 'text/html' and htm is None and isinstance(content, str):
            htm = content
    text = plain if plain and plain.strip() else html_to_text(htm or '')
    text = re.sub(r'[ \t ]+', ' ', text)
    return re.sub(r'\n\s*\n\s*\n+', '\n\n', text).strip()


def addr(v):
    name, a = email.utils.parseaddr(str(v or ''))
    return name or a, a


def imap_open(b):
    M = imaplib.IMAP4_SSL(b['host'], int(b.get('port', 993)), timeout=25)
    M.login(b['user'], b['password'])
    typ, _ = M.select(b.get('folder', 'INBOX'), readonly=True)  # EXAMINE : aucune modification possible
    if typ != 'OK':
        raise RuntimeError('dossier introuvable : ' + b.get('folder', 'INBOX'))
    return M


def imap_list(b, limit):
    M = imap_open(b)
    try:
        typ, data = M.uid('search', None, 'ALL')
        uids = (data[0] or b'').split()[-limit:]
        if not uids:
            return []
        typ, data = M.uid('fetch', b','.join(uids).decode(), '(FLAGS BODY.PEEK[]<0.16384>)')
        out = []
        for item in data:
            if not isinstance(item, tuple):
                continue
            meta = item[0].decode('utf-8', 'replace')
            m_uid = re.search(r'UID (\d+)', meta)
            m_fl = re.search(r'FLAGS \(([^)]*)\)', meta)
            msg = email.message_from_bytes(item[1], policy=email.policy.default)
            name, a = addr(msg['from'])
            try:
                dt = email.utils.parsedate_to_datetime(msg['date']).astimezone(TZ).isoformat()
            except Exception:
                dt = ''
            snip = re.sub(r'\s+', ' ', body_text(msg))[:180]
            out.append({'box': b['name'], 'uid': m_uid.group(1) if m_uid else '', 'from': name, 'fromAddr': a,
                        'subject': str(msg['subject'] or '(sans objet)'), 'date': dt,
                        'unread': '\\Seen' not in (m_fl.group(1) if m_fl else ''), 'snippet': snip})
        return out
    finally:
        try:
            M.logout()
        except Exception:
            pass


def mails(limit):
    allm, errors = [], []
    for b in CFG['mailboxes']:
        try:
            allm += CACHE.get(('mail', b['name'], limit), 120, lambda b=b: imap_list(b, limit))
        except Exception as e:
            log('Mails', b.get('name'), e)
            errors.append(f"{b.get('name', 'Boîte')} : {e}")
    if tool_conf()[0]:
        try:
            hub, errs = CACHE.get(('mail-hub', limit), 120, lambda: tool_mails(limit))
            allm += hub
            errors += errs
        except Exception as e:
            log('Mails Bêta Hub', e)
            errors.append(f'Bêta Hub : {e}')
    allm.sort(key=lambda m: m['date'], reverse=True)
    return {'mails': allm, 'errors': errors, 'at': datetime.now(TZ).isoformat()}


def mail_detail(box, uid):
    b = next((x for x in CFG['mailboxes'] if x['name'] == box), None)
    if not b and tool_conf()[0]:
        return tool_mail_detail(box, uid)
    if not b or not re.fullmatch(r'\d+', uid or ''):
        raise KeyError('message introuvable')
    M = imap_open(b)
    try:
        typ, data = M.uid('fetch', uid, '(BODY.PEEK[])')
        raw = next((x[1] for x in data if isinstance(x, tuple)), None)
        if not raw:
            raise KeyError('message introuvable')
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        name, a = addr(msg['from'])
        try:
            dt = email.utils.parsedate_to_datetime(msg['date']).astimezone(TZ).isoformat()
        except Exception:
            dt = ''
        atts = [p.get_filename() for p in msg.walk() if p.get_content_disposition() == 'attachment' and p.get_filename()]
        return {'box': box, 'uid': uid, 'from': name, 'fromAddr': a, 'to': str(msg['to'] or ''), 'subject': str(msg['subject'] or '(sans objet)'),
                'date': dt, 'text': body_text(msg)[:60000], 'attachments': atts}
    finally:
        try:
            M.logout()
        except Exception:
            pass


# ---------------------------------------------------------------- fichiers du NAS

HIDDEN = re.compile(r'^(\.|@eaDir$|#recycle$|#snapshot$|\$RECYCLE\.BIN$|Thumbs\.db$|desktop\.ini$)', re.I)
MIME = {'.pdf': 'application/pdf', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.gif': 'image/gif', '.webp': 'image/webp',
        '.heic': 'image/heic', '.txt': 'text/plain; charset=utf-8', '.md': 'text/plain; charset=utf-8', '.csv': 'text/csv; charset=utf-8',
        '.json': 'application/json', '.log': 'text/plain; charset=utf-8', '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', '.mp4': 'video/mp4', '.mov': 'video/quicktime', '.mp3': 'audio/mpeg', '.zip': 'application/zip',
        '.m4a': 'audio/mp4', '.aac': 'audio/aac', '.flac': 'audio/flac', '.ogg': 'audio/ogg', '.opus': 'audio/ogg', '.wav': 'audio/wav',
        '.aif': 'audio/aiff', '.aiff': 'audio/aiff', '.alac': 'audio/mp4', '.m4v': 'video/mp4', '.webm': 'video/webm'}


def files_root():
    root = CFG.get('files_root')
    if not root:
        raise PermissionError('dossier du NAS non configuré (files_root dans config.json)')
    return os.path.realpath(root)


def safe_path(rel):
    """Chemin relatif → chemin réel, sans jamais pouvoir sortir du dossier partagé."""
    root = files_root()
    rel = (rel or '').replace('\\', '/').strip('/')
    if any(part in ('..',) or HIDDEN.match(part) for part in rel.split('/') if part):
        raise PermissionError('chemin refusé')
    full = os.path.realpath(os.path.join(root, rel))
    if full != root and not full.startswith(root + os.sep):
        raise PermissionError('chemin refusé')
    return root, full


def rel_of(root, full):
    r = os.path.relpath(full, root)
    return '' if r == '.' else r.replace(os.sep, '/')


def list_dir(rel):
    root, full = safe_path(rel)
    if not os.path.isdir(full):
        raise KeyError('dossier introuvable')
    dirs, files = [], []
    with os.scandir(full) as it:
        for e in it:
            if HIDDEN.match(e.name):
                continue
            real = os.path.realpath(e.path)
            if real != root and not real.startswith(root + os.sep):
                continue  # lien qui pointe hors du dossier partagé : invisible
            try:
                st = e.stat()
            except OSError:
                continue
            if e.is_dir():
                dirs.append({'name': e.name, 'mtime': int(st.st_mtime)})
            elif e.is_file():
                files.append({'name': e.name, 'size': st.st_size, 'mtime': int(st.st_mtime),
                              'type': MIME.get(os.path.splitext(e.name)[1].lower(), 'application/octet-stream').split(';')[0]})
    dirs.sort(key=lambda d: d['name'].lower())
    files.sort(key=lambda f: -f['mtime'])
    return {'path': rel_of(root, full), 'dirs': dirs, 'files': files}


def sign(rel, exp):
    """Signature d'un lien de lecture : le lecteur audio de Safari ne sait pas envoyer le jeton,
    donc on lui donne un lien qui ne vaut que pour CE fichier et quelques heures."""
    return hmac.new(CFG['token'].encode(), f'{rel}\n{exp}'.encode(), hashlib.sha256).hexdigest()


def parse_range(h, size):
    m = re.match(r'bytes=(\d*)-(\d*)$', (h or '').strip())
    if not m or (not m.group(1) and not m.group(2)):
        return None
    if m.group(1):
        start = int(m.group(1)); end = int(m.group(2)) if m.group(2) else size - 1
    else:
        start = max(0, size - int(m.group(2))); end = size - 1
    end = min(end, size - 1)
    return (start, end) if start <= end else 'bad'


# ---------------------------------------------------------------- podcasts (et téléchargements pour le hors-ligne)

def public_url(url):
    """N'accepte que des adresses web publiques : le pont ne doit pas servir à fouiller ton réseau local."""
    u = urllib.parse.urlsplit(url or '')
    if u.scheme not in ('http', 'https') or not u.hostname:
        raise PermissionError('adresse refusée')
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == 'https' else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise KeyError('adresse introuvable')
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split('%')[0])
        # is_global écarte aussi 100.64.0.0/10 : les appareils Tailscale (le pont tourne dans le réseau de Tailscale)
        if not ip.is_global or ip.is_multicast:
            if not CFG.get('allow_private_feeds'):
                raise PermissionError('adresse locale refusée')
    return url


class NoLocalRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_url(newurl)  # une redirection ne doit pas non plus mener vers le réseau local
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(NoLocalRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))


def fetch_public(url, limit=8 * 1024 * 1024, timeout=20):
    req = urllib.request.Request(public_url(url), headers={'User-Agent': 'Betanova-pont/' + VERSION + ' (podcasts)'})
    with OPENER.open(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError('flux trop gros')
    return data


def duree_episode(t):
    t = (t or '').strip()
    if not t:
        return 0
    if t.isdigit():
        return int(t)
    try:
        parts = [int(float(x)) for x in t.split(':')]
    except ValueError:
        return 0
    sec = 0
    for x in parts:
        sec = sec * 60 + x
    return sec


ITUNES = '{http://www.itunes.com/dtds/podcast-1.0.dtd}'


def strip_html(t, n=280):
    t = re.sub(r'<[^>]+>', ' ', t or '')
    t = html.unescape(re.sub(r'\s+', ' ', t)).strip()
    return t[:n]


def podcast_feed(url):
    raw = fetch_public(url)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise RuntimeError('ce lien n’est pas un flux de podcast (RSS)')
    ch = root.find('channel')
    if ch is None:
        raise RuntimeError('ce lien n’est pas un flux de podcast (RSS)')
    img = ch.find(ITUNES + 'image')
    image = (img.get('href') if img is not None else '') or (ch.findtext('image/url') or '')
    eps = []
    for it in ch.findall('item')[:200]:
        enc = it.find('enclosure')
        if enc is None or not enc.get('url'):
            continue
        try:
            pub = email.utils.parsedate_to_datetime(it.findtext('pubDate') or '')
            when = pub.isoformat() if pub else ''
        except (TypeError, ValueError):
            when = ''
        im = it.find(ITUNES + 'image')
        eps.append({'guid': (it.findtext('guid') or enc.get('url')).strip(), 'title': (it.findtext('title') or 'Épisode').strip(),
                    'date': when, 'url': enc.get('url'), 'type': enc.get('type') or 'audio/mpeg',
                    'size': int(enc.get('length') or 0) if (enc.get('length') or '').isdigit() else 0,
                    'duration': duree_episode(it.findtext(ITUNES + 'duration')),
                    'image': im.get('href') if im is not None else '',
                    'summary': strip_html(it.findtext(ITUNES + 'summary') or it.findtext('description'))})
    eps.sort(key=lambda e: e['date'], reverse=True)
    return {'url': url, 'title': (ch.findtext('title') or 'Podcast').strip(), 'author': (ch.findtext(ITUNES + 'author') or '').strip(),
            'image': image, 'description': strip_html(ch.findtext('description'), 400), 'episodes': eps}


def podcast_search(q):
    url = 'https://itunes.apple.com/search?' + urllib.parse.urlencode({'media': 'podcast', 'term': q, 'limit': 25, 'country': 'FR'})
    data = json.loads(fetch_public(url, 2 * 1024 * 1024).decode('utf-8', 'replace'))
    return {'results': [{'title': r.get('collectionName'), 'author': r.get('artistName'), 'feed': r.get('feedUrl'),
                         'image': r.get('artworkUrl600') or r.get('artworkUrl100'), 'count': r.get('trackCount')}
                        for r in data.get('results', []) if r.get('feedUrl')]}


# ---------------------------------------------------------------- Immich (photos), la clé reste ici

UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


def immich_cfg():
    im = CFG.get('immich') or {}
    if not im.get('url') or not im.get('api_key'):
        raise PermissionError('Immich n’est pas configuré (immich.url et immich.api_key dans config.json)')
    return im['url'].rstrip('/'), im['api_key']


def immich(method, path, body=None):
    base, key = immich_cfg()
    req = urllib.request.Request(base + '/api' + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={'x-api-key': key, 'Accept': 'application/json', 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read() or b'null')
    except urllib.error.HTTPError as e:
        raise RuntimeError('Immich : ' + ('clé d’API refusée' if e.code in (401, 403) else f'erreur {e.code}'))
    except urllib.error.URLError:
        raise RuntimeError('Immich ne répond pas (adresse dans config.json ?)')


def photo_links(aid):
    exp = (int(time.time()) // 3600 + 12) * 3600  # même lien pendant une heure : le navigateur peut garder la miniature en cache
    out = {}
    for size in ('thumbnail', 'preview', 'original', 'video'):
        k = f'photo:{aid}:{size}'
        out[size] = '/api/photo?' + urllib.parse.urlencode({'id': aid, 's': size, 'exp': exp, 'sig': sign(k, exp)})
    return out


def asset_out(a):
    return {'id': a['id'], 'type': a.get('type', 'IMAGE'), 'date': a.get('fileCreatedAt') or a.get('localDateTime') or '',
            'name': a.get('originalFileName', ''), 'duration': a.get('duration') or '', 'fav': bool(a.get('isFavorite')),
            **photo_links(a['id'])}


def photos_albums():
    albums = immich('GET', '/albums')
    albums.sort(key=lambda a: a.get('endDate') or a.get('updatedAt') or '', reverse=True)
    return {'albums': [{'id': a['id'], 'name': a.get('albumName') or 'Album', 'count': a.get('assetCount', 0),
                        'cover': photo_links(a['albumThumbnailAssetId'])['thumbnail'] if a.get('albumThumbnailAssetId') else '',
                        'start': a.get('startDate') or '', 'end': a.get('endDate') or ''} for a in albums]}


def photos_album(aid):
    if not UUID_RE.match(aid or ''):
        raise KeyError('album introuvable')
    a = immich('GET', f'/albums/{aid}')
    assets = sorted(a.get('assets') or [], key=lambda x: x.get('fileCreatedAt') or '', reverse=True)
    return {'id': aid, 'name': a.get('albumName') or 'Album', 'assets': [asset_out(x) for x in assets]}


def photos_recent(page, fav=False):
    body = {'page': max(1, page), 'size': 120, 'order': 'desc', 'withExif': False}
    if fav:
        body['isFavorite'] = True
    r = immich('POST', '/search/metadata', body)
    items = (r.get('assets') or {}).get('items') or []
    return {'assets': [asset_out(x) for x in items], 'next': (r.get('assets') or {}).get('nextPage')}


# ---------------------------------------------------------------- notes et liste de courses (fusion élément par élément)

NOTES_LOCK = threading.Lock()


def notes_paths():
    root = files_root()
    d = os.path.join(root, 'Betanova')
    os.makedirs(d, exist_ok=True)
    return d, os.path.join(d, 'notes.json')


def notes_read():
    _, f = notes_paths()
    try:
        with open(f, encoding='utf-8') as h:
            return json.load(h).get('items', [])
    except (FileNotFoundError, ValueError):
        return []


def notes_clean(it):
    if not isinstance(it, dict) or not re.match(r'^[A-Za-z0-9_-]{4,40}$', str(it.get('id', ''))):
        return None
    out = {'id': it['id'], 'kind': 'course' if it.get('kind') == 'course' else 'note', 'upd': int(it.get('upd') or 0), 'del': bool(it.get('del'))}
    if not out['del']:
        out.update({'text': str(it.get('text', ''))[:500], 'title': str(it.get('title', ''))[:200], 'body': str(it.get('body', ''))[:50000],
                    'done': bool(it.get('done')), 'at': int(it.get('at') or out['upd'])})
    return out


def notes_merge(incoming):
    """Pour chaque élément, la version modifiée le plus récemment gagne (les suppressions aussi)."""
    with NOTES_LOCK:
        cur = {x['id']: x for x in notes_read()}
        for it in incoming[:5000]:
            it = notes_clean(it)
            if it and (it['id'] not in cur or it['upd'] >= cur[it['id']].get('upd', 0)):
                cur[it['id']] = it
        week = (time.time() - 30 * 86400) * 1000
        items = [x for x in cur.values() if not (x.get('del') and x.get('upd', 0) < week)]  # on oublie les suppressions de plus d'un mois
        d, f = notes_paths()
        tmp = f + '.part'
        with open(tmp, 'w', encoding='utf-8') as h:
            json.dump({'items': items, 'at': int(time.time())}, h, ensure_ascii=False)
        os.replace(tmp, f)
        live = [x for x in items if not x.get('del')]
        courses = sorted([x for x in live if x['kind'] == 'course'], key=lambda x: (x.get('done'), x.get('at', 0)))
        md = '# Liste de courses\n\n' + ''.join(f"- [{'x' if x.get('done') else ' '}] {x.get('text', '')}\n" for x in courses)
        with open(os.path.join(d, 'Liste de courses.md'), 'w', encoding='utf-8') as h:
            h.write(md)
        notes = sorted([x for x in live if x['kind'] == 'note'], key=lambda x: -x.get('upd', 0))
        md = '# Notes\n\n' + '\n\n---\n\n'.join(f"## {x.get('title') or 'Sans titre'}\n\n{x.get('body', '')}" for x in notes)
        with open(os.path.join(d, 'Notes.md'), 'w', encoding='utf-8') as h:
            h.write(md + '\n')
        return {'items': items}


# ---------------------------------------------------------------- itinéraires (Valhalla sur le NAS)

def route(body):
    base = (CFG.get('valhalla') or '').rstrip('/')
    if not base:
        raise PermissionError('calcul d’itinéraire non configuré (valhalla dans config.json)')
    req = urllib.request.Request(base + '/route', data=json.dumps(body).encode(), method='POST', headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get('error') or f'erreur {e.code}'
        except ValueError:
            msg = f'erreur {e.code}'
        raise RuntimeError('itinéraire : ' + msg)
    except urllib.error.URLError:
        raise RuntimeError('Valhalla ne répond pas (est-il démarré ? adresse dans config.json ?)')


# ---------------------------------------------------------------- carte : lecture d'un fichier PMTiles (v3)

def tile_id(z, x, y):
    acc = ((1 << (2 * z)) - 1) // 3
    d, s = 0, (1 << z) >> 1
    while s > 0:
        rx = 1 if x & s else 0
        ry = 1 if y & s else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        s >>= 1
    return acc + d


def read_varint(b, pos):
    shift = val = 0
    while True:
        c = b[pos]
        pos += 1
        val |= (c & 0x7F) << shift
        if c < 0x80:
            return val, pos
        shift += 7


class PMTiles:
    def __init__(self, path):
        self.path, self.lock, self.dirs = path, threading.Lock(), {}
        self.f = open(path, 'rb')
        h = self.f.read(127)
        if h[:7] != b'PMTiles' or h[7] != 3:
            raise RuntimeError('fichier de carte invalide (PMTiles v3 attendu)')
        (self.root_off, self.root_len, self.meta_off, self.meta_len, self.leaf_off, self.leaf_len,
         self.data_off, self.data_len) = struct.unpack('<8Q', h[8:72])
        self.internal_comp, self.tile_comp, self.tile_type, self.minz, self.maxz = h[97], h[98], h[99], h[100], h[101]
        self.bounds = [v / 1e7 for v in struct.unpack('<4i', h[102:118])]

    def read(self, off, n):
        with self.lock:
            self.f.seek(off)
            return self.f.read(n)

    def directory(self, off, n):
        key = (off, n)
        d = self.dirs.get(key)
        if d is None:
            raw = self.read(off, n)
            if self.internal_comp == 2:
                raw = gzip.decompress(raw)
            cnt, pos = read_varint(raw, 0)
            ids, runs, lens, offs = [], [], [], []
            last = 0
            for _ in range(cnt):
                v, pos = read_varint(raw, pos)
                last += v
                ids.append(last)
            for _ in range(cnt):
                v, pos = read_varint(raw, pos)
                runs.append(v)
            for _ in range(cnt):
                v, pos = read_varint(raw, pos)
                lens.append(v)
            for i in range(cnt):
                v, pos = read_varint(raw, pos)
                offs.append(offs[i - 1] + lens[i - 1] if v == 0 and i > 0 else v - 1)
            d = (ids, runs, lens, offs)
            if len(self.dirs) > 512:
                self.dirs.clear()
            self.dirs[key] = d
        return d

    def tile(self, z, x, y):
        if z < self.minz or z > self.maxz or not (0 <= x < (1 << z) and 0 <= y < (1 << z)):
            return None
        tid = tile_id(z, x, y)
        off, n = self.root_off, self.root_len
        for _ in range(4):
            ids, runs, lens, offs = self.directory(off, n)
            lo, hi = 0, len(ids) - 1
            i = -1
            while lo <= hi:
                mid = (lo + hi) // 2
                if ids[mid] <= tid:
                    i, lo = mid, mid + 1
                else:
                    hi = mid - 1
            if i < 0:
                return None
            if runs[i] == 0:
                off, n = self.leaf_off + offs[i], lens[i]
                continue
            if tid < ids[i] + runs[i]:
                return self.read(self.data_off + offs[i], lens[i])
            return None
        return None


_PM = {}


def pmtiles():
    path = CFG.get('map_pmtiles')
    if not path:
        raise PermissionError('carte non configurée (map_pmtiles dans config.json)')
    if path not in _PM:
        if not os.path.isfile(path):
            raise KeyError('fichier de carte introuvable : ' + path)
        _PM[path] = PMTiles(path)
    return _PM[path]


# ---------------------------------------------------------------- bornes de recharge (IRVE) : statique + temps réel

def num(v, default=0.0):
    try:
        return float(str(v).replace(',', '.'))
    except (TypeError, ValueError):
        return default


def truthy(v):
    return str(v).strip().lower() in ('true', '1', 'oui', 'vrai', 't')


class Irve:
    def __init__(self):
        self.lock = threading.Lock()
        self.stations, self.grid, self.pdc_station, self.status = {}, {}, {}, {}
        self.static_at = self.dyn_at = 0
        self.err = ''

    @staticmethod
    def cell(lon, lat):
        return (int((lon + 180) * 10), int((lat + 90) * 10))  # cases de 0,1°

    def load_static(self, fh):
        stations, pdc = {}, {}
        rd = csv.DictReader(fh)
        for r in rd:
            try:
                lon = num(r.get('consolidated_longitude'), None)
                lat = num(r.get('consolidated_latitude'), None)
                if lon is None or lat is None:
                    xy = (r.get('coordonneesXY') or '').strip('[] ').split(',')
                    lon, lat = num(xy[0], None), num(xy[1], None)
                if lon is None or lat is None or not (-180 <= lon <= 180 and -90 <= lat <= 90):
                    continue
            except (IndexError, ValueError):
                continue
            sid = r.get('id_station_itinerance') or r.get('id_station_local') or f'{lon:.5f},{lat:.5f}'
            st = stations.get(sid)
            if st is None:
                st = stations[sid] = {'id': sid, 'lon': round(lon, 6), 'lat': round(lat, 6), 'name': (r.get('nom_station') or '').strip(),
                                      'addr': (r.get('adresse_station') or '').strip(), 'op': (r.get('nom_operateur') or '').strip(),
                                      'brand': (r.get('nom_enseigne') or '').strip(), 'amen': (r.get('nom_amenageur') or '').strip(),
                                      'hours': (r.get('horaires') or '').strip(), 'access': (r.get('condition_acces') or '').strip(),
                                      'free': truthy(r.get('gratuit')), 'cb': truthy(r.get('paiement_cb')), 'price': (r.get('tarification') or '').strip()[:200],
                                      'pdc': []}
            kw = num(r.get('puissance_nominale'))
            if kw > 1000:
                kw /= 1000  # certains producteurs donnent des watts
            plugs = [n for k, n in (('prise_type_2', 'T2'), ('prise_type_combo_ccs', 'CCS'), ('prise_type_chademo', 'CHAdeMO'), ('prise_type_ef', 'EF'), ('prise_type_autre', 'autre')) if truthy(r.get(k))]
            pid = (r.get('id_pdc_itinerance') or '').strip()
            st['pdc'].append({'id': pid, 'kw': round(kw, 1), 'plugs': plugs})
            if pid:
                pdc[pid] = sid
        grid = {}
        for sid, st in stations.items():
            grid.setdefault(self.cell(st['lon'], st['lat']), []).append(sid)
        with self.lock:
            self.stations, self.grid, self.pdc_station, self.static_at = stations, grid, pdc, time.time()

    def load_dynamic(self, fh):
        status = {}
        for r in csv.DictReader(fh):
            pid = (r.get('id_pdc_itinerance') or '').strip()
            if pid:
                status[pid] = ((r.get('etat_pdc') or 'inconnu').strip(), (r.get('occupation_pdc') or 'inconnu').strip(), (r.get('horodatage') or '').strip())
        with self.lock:
            self.status, self.dyn_at = status, time.time()

    def summary(self, st, detail=False):
        free = busy = down = unknown = 0
        pts = []
        for p in st['pdc']:
            e, o, ts = self.status.get(p['id'], ('inconnu', 'inconnu', ''))
            if e == 'hors_service':
                down += 1; state = 'hs'
            elif o == 'libre' and e != 'hors_service':
                free += 1; state = 'libre'
            elif o in ('occupe', 'reserve'):
                busy += 1; state = 'occupe'
            else:
                unknown += 1; state = 'inconnu'
            if detail:
                pts.append({**p, 'state': state, 'at': ts})
        out = {k: st[k] for k in ('id', 'lon', 'lat', 'name', 'op', 'brand')}
        out.update({'n': len(st['pdc']), 'free': free, 'busy': busy, 'down': down, 'unknown': unknown,
                    'kw': max((p['kw'] for p in st['pdc']), default=0), 'plugs': sorted({x for p in st['pdc'] for x in p['plugs']})})
        if detail:
            out.update({k: st[k] for k in ('addr', 'amen', 'hours', 'access', 'free', 'cb', 'price')})
            out['free_pdc'] = free
            out['points'] = pts
        return out

    @staticmethod
    def label(st):
        return st['brand'] or st['op'] or st['amen'] or 'Autre'

    def query(self, bbox, ops=None, min_kw=0, plug='', only_free=False, limit=400):
        w, s_, e, n = bbox
        if (e - w) * (n - s_) > 16:
            raise PermissionError('zone trop grande : zoome un peu')
        c0, c1 = self.cell(w, s_), self.cell(e, n)
        res = []
        with self.lock:
            for cx in range(c0[0], c1[0] + 1):
                for cy in range(c0[1], c1[1] + 1):
                    for sid in self.grid.get((cx, cy), ()):
                        st = self.stations[sid]
                        if not (w <= st['lon'] <= e and s_ <= st['lat'] <= n):
                            continue
                        if ops and self.label(st) not in ops:
                            continue
                        sm = self.summary(st)
                        if sm['kw'] < min_kw or (plug and plug not in sm['plugs']) or (only_free and not sm['free']):
                            continue
                        res.append(sm)
        cx, cy = (w + e) / 2, (s_ + n) / 2
        res.sort(key=lambda x: (x['lon'] - cx) ** 2 + (x['lat'] - cy) ** 2)
        return {'stations': res[:limit], 'total': len(res), 'static_at': int(self.static_at), 'dynamic_at': int(self.dyn_at), 'error': self.err}

    def station(self, sid):
        with self.lock:
            st = self.stations.get(sid)
            if not st:
                raise KeyError('borne introuvable')
            return self.summary(st, True)

    def operators(self):
        cnt = {}
        with self.lock:
            for st in self.stations.values():
                k = self.label(st)
                cnt[k] = cnt.get(k, 0) + 1
            live = {}
            for pid, sid in self.pdc_station.items():
                if pid in self.status:
                    live[self.label(self.stations[sid])] = True
        ops = sorted(({'name': k, 'stations': v, 'live': k in live} for k, v in cnt.items()), key=lambda x: -x['stations'])
        return {'operators': ops, 'static_at': int(self.static_at), 'dynamic_at': int(self.dyn_at)}

    @staticmethod
    def fetch(url):
        req = urllib.request.Request(url, headers={'User-Agent': 'Betanova-pont/' + VERSION})
        r = urllib.request.urlopen(req, timeout=120)
        fh = io.BufferedReader(r, 1024 * 1024)
        if fh.peek(2)[:2] == b'\x1f\x8b':
            fh = gzip.GzipFile(fileobj=fh)
        return io.TextIOWrapper(fh, encoding='utf-8-sig', errors='replace', newline='')

    def refresh_static(self):
        with self.fetch(CFG['irve_static_url']) as fh:
            self.load_static(fh)
        log(f'bornes : {len(self.stations)} stations chargées')

    def refresh_dynamic(self):
        with self.fetch(CFG['irve_dynamic_url']) as fh:
            self.load_dynamic(fh)

    def loop(self):
        while True:
            try:
                if time.time() - self.static_at > 24 * 3600:
                    self.refresh_static()
                self.refresh_dynamic()
                self.err = ''
            except Exception as e:  # noqa: BLE001 - on réessaie au tour suivant
                self.err = str(e)
                log('bornes : ' + str(e))
            time.sleep(max(60, CFG['irve_dynamic_minutes'] * 60))


IRVE = Irve()


def clean_name(name, default='document'):
    name = os.path.basename((name or '').replace('\\', '/'))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '', name).strip(' .')
    return (name or default)[:180]


def unique(full):
    if not os.path.exists(full):
        return full
    base, ext = os.path.splitext(full)
    for i in range(2, 1000):
        cand = f'{base} ({i}){ext}'
        if not os.path.exists(cand):
            return cand
    raise RuntimeError('trop de fichiers du même nom')


# ---------------------------------------------------------------- serveur

# L'appli Betanova Mobile, servie à la racine (https://betanova-pont.xxxx.ts.net/) : même adresse que le pont.
APP_DIR = os.environ.get('PONT_APP') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mobile')
APP_TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.webmanifest': 'application/manifest+json',
             '.json': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.webp': 'image/webp'}


class Handler(BaseHTTPRequestHandler):
    server_version = 'BetanovaPont/' + VERSION

    def log_message(self, fmt, *args):
        log(self.address_string(), fmt % args)

    def cors(self):
        origin = self.headers.get('Origin', '')
        allowed = CFG['allowed_origins']
        if '*' in allowed:
            self.send_header('Access-Control-Allow-Origin', '*')
        elif origin in allowed:
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Vary', 'Origin')
        self.send_header('Access-Control-Allow-Headers', 'Authorization, Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Max-Age', '600')

    def reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.cors()
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def app_file(self, path):
        """Un fichier de l'appli (pas de jeton : ce sont les mêmes fichiers pour tout le monde, les données restent derrière /api/)."""
        base = os.path.realpath(APP_DIR)
        rel = urllib.parse.unquote(path).lstrip('/') or 'index.html'
        full = os.path.realpath(os.path.join(base, rel))
        ext = os.path.splitext(full)[1].lower()
        if not full.startswith(base + os.sep) or ext not in APP_TYPES or not os.path.isfile(full) \
                or any(p.startswith('.') for p in os.path.relpath(full, base).split(os.sep)):
            return self.reply(404, {'error': 'introuvable'})
        with open(full, 'rb') as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header('Content-Type', APP_TYPES[ext])
        self.send_header('Cache-Control', 'no-cache')  # le service worker de l'appli garde la copie hors ligne
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        if ext == '.js':
            self.send_header('Service-Worker-Allowed', '/')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def refuse(self, code, obj):
        """Refuse un envoi sans l'avoir lu : on lit (et jette) le corps d'abord, sinon le téléphone voit une connexion
        coupée (« NAS injoignable ») au lieu du message. Au-delà de 256 Mo, on coupe."""
        reste = 0 if getattr(self, 'corps_lu', True) else int(self.headers.get('Content-Length') or 0)
        if reste <= 256 * 1024 * 1024:
            while reste > 0:
                bloc = self.rfile.read(min(reste, 1024 * 1024))
                if not bloc:
                    break
                reste -= len(bloc)
        self.close_connection = True
        return self.reply(code, obj)

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.end_headers()

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if not u.path.startswith('/api/'):
            return self.app_file(u.path)
        if u.path == '/api/stream':
            return self.stream(q)
        if u.path == '/api/photo':
            return self.photo(q)
        tok = self.headers.get('Authorization', '').removeprefix('Bearer ').strip()
        if not hmac.compare_digest(tok.encode(), CFG['token'].encode()):
            time.sleep(0.5)  # ralentit les essais au hasard
            return self.reply(401, {'error': 'jeton invalide'})
        try:
            if u.path == '/api/health':
                return self.reply(200, {'ok': True, 'version': VERSION, 'calendars': [c.get('name') for c in CFG['calendars']], 'mailboxes': [b.get('name') for b in CFG['mailboxes']], 'files': bool(CFG.get('files_root')), 'immich': bool((CFG.get('immich') or {}).get('url')), 'route': bool(CFG.get('valhalla')), 'map': bool(CFG.get('map_pmtiles')), 'irve': len(IRVE.stations)})
            if u.path == '/api/agenda':
                if q.get('fresh') == '1':
                    CACHE.clear()
                return self.reply(200, agenda(max(1, min(62, int(q.get('days', 14))))))
            if u.path == '/api/mails':
                if q.get('fresh') == '1':
                    CACHE.clear()
                return self.reply(200, mails(max(5, min(100, int(q.get('limit', 40))))))
            if u.path == '/api/mail':
                return self.reply(200, mail_detail(q.get('box', ''), q.get('uid', '')))
            if u.path == '/api/podcast/search':
                return self.reply(200, CACHE.get(('pcs', q.get('q', '')), 3600, lambda: podcast_search(q.get('q', '')[:100])))
            if u.path == '/api/podcast/feed':
                if q.get('fresh') == '1':
                    CACHE.drop(('pcf', q.get('url', '')))
                return self.reply(200, CACHE.get(('pcf', q.get('url', '')), 900, lambda: podcast_feed(q.get('url', ''))))
            if u.path == '/api/podcast/get':
                return self.proxy_public(q.get('url', ''))
            if u.path == '/api/photos/albums':
                return self.reply(200, CACHE.get(('pha',), 120, photos_albums) if q.get('fresh') != '1' else photos_albums())
            if u.path == '/api/photos/album':
                return self.reply(200, photos_album(q.get('id', '')))
            if u.path == '/api/photos/recent':
                return self.reply(200, photos_recent(int(q.get('page', '1') or 1), q.get('fav') == '1'))
            if u.path == '/api/notes':
                return self.reply(200, {'items': notes_read()})
            if u.path.startswith('/api/tiles/'):
                m = re.match(r'^/api/tiles/(\d+)/(\d+)/(\d+)(?:\.\w+)?$', u.path)
                if not m:
                    raise KeyError('tuile invalide')
                pm = pmtiles()
                data = pm.tile(*map(int, m.groups()))
                if data is None:
                    self.send_response(204); self.cors(); self.send_header('Cache-Control', 'public, max-age=86400'); self.end_headers(); return
                self.send_response(200)
                self.cors()
                self.send_header('Content-Type', 'application/x-protobuf' if pm.tile_type == 1 else 'application/octet-stream')
                if pm.tile_comp == 2:
                    self.send_header('Content-Encoding', 'gzip')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'public, max-age=604800')
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == '/api/map':
                pm = pmtiles()
                return self.reply(200, {'minzoom': pm.minz, 'maxzoom': pm.maxz, 'bounds': pm.bounds})
            if u.path == '/api/irve':
                try:
                    bbox = [float(v) for v in q.get('bbox', '').split(',')]
                    assert len(bbox) == 4
                except (ValueError, AssertionError):
                    raise KeyError('bbox attendue : ouest,sud,est,nord')
                ops = [o for o in q.get('op', '').split('|') if o]
                return self.reply(200, IRVE.query(bbox, ops, num(q.get('kw')), q.get('plug', ''), q.get('libre') == '1'))
            if u.path == '/api/irve/station':
                return self.reply(200, IRVE.station(q.get('id', '')))
            if u.path == '/api/irve/operators':
                return self.reply(200, IRVE.operators())
            if u.path == '/api/sign':
                root, full = safe_path(q.get('path', ''))
                if not os.path.isfile(full):
                    raise KeyError('fichier introuvable')
                rel = rel_of(root, full); exp = int(time.time()) + 6 * 3600
                return self.reply(200, {'url': '/api/stream?' + urllib.parse.urlencode({'path': rel, 'exp': exp, 'sig': sign(rel, exp)})})
            if u.path == '/api/files':
                return self.reply(200, list_dir(q.get('path', '')))
            if u.path == '/api/file':
                root, full = safe_path(q.get('path', ''))
                if not os.path.isfile(full):
                    raise KeyError('fichier introuvable')
                size = os.path.getsize(full)
                self.send_response(200)
                self.cors()
                self.send_header('Content-Type', MIME.get(os.path.splitext(full)[1].lower(), 'application/octet-stream'))
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Length', str(size))
                self.send_header('Content-Disposition', "inline; filename*=UTF-8''" + urllib.parse.quote(os.path.basename(full)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                with open(full, 'rb') as f:
                    shutil.copyfileobj(f, self.wfile, 256 * 1024)
                return
            return self.reply(404, {'error': 'adresse inconnue'})
        except PermissionError as e:
            return self.reply(403, {'error': str(e)})
        except KeyError as e:
            return self.reply(404, {'error': str(e).strip("'")})
        except Exception as e:
            traceback.print_exc()
            return self.reply(502, {'error': str(e)})

    def proxy_public(self, url):
        """Télécharge un épisode pour le hors-ligne (les sites de podcasts n'autorisent pas Betanova à le faire directement)."""
        req = urllib.request.Request(public_url(url), headers={'User-Agent': 'Betanova-pont/' + VERSION + ' (podcasts)'})
        with OPENER.open(req, timeout=30) as r:
            self.send_response(200)
            self.cors()
            self.send_header('Content-Type', r.headers.get('Content-Type') or 'audio/mpeg')
            if r.headers.get('Content-Length'):
                self.send_header('Content-Length', r.headers['Content-Length'])
            self.end_headers()
            try:
                shutil.copyfileobj(r, self.wfile, 256 * 1024)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def photo(self, q):
        """Miniature, aperçu, original ou vidéo d'Immich, par lien signé (une balise <img> n'envoie pas de jeton)."""
        aid, size, exp = q.get('id', ''), q.get('s', ''), int(q.get('exp', '0') or 0)
        if size not in ('thumbnail', 'preview', 'original', 'video') or not UUID_RE.match(aid) or exp < time.time() \
                or not hmac.compare_digest(sign(f'photo:{aid}:{size}', exp), q.get('sig', '')):
            time.sleep(0.3)
            return self.reply(403, {'error': 'lien expiré ou invalide'})
        try:
            base, key = immich_cfg()
        except PermissionError as e:
            return self.reply(403, {'error': str(e)})
        path = {'thumbnail': f'/assets/{aid}/thumbnail?size=thumbnail', 'preview': f'/assets/{aid}/thumbnail?size=preview',
                'original': f'/assets/{aid}/original', 'video': f'/assets/{aid}/video/playback'}[size]
        h = {'x-api-key': key}
        if self.headers.get('Range'):
            h['Range'] = self.headers['Range']
        try:
            r = urllib.request.urlopen(urllib.request.Request(base + '/api' + path, headers=h), timeout=30)
        except urllib.error.HTTPError as e:
            r = e
            if e.code not in (206,):
                return self.reply(404 if e.code == 404 else 502, {'error': f'Immich : erreur {e.code}'})
        except urllib.error.URLError:
            return self.reply(502, {'error': 'Immich ne répond pas'})
        with r:
            self.send_response(r.status if hasattr(r, 'status') else 200)
            self.cors()
            for k in ('Content-Type', 'Content-Length', 'Content-Range', 'Accept-Ranges'):
                if r.headers.get(k):
                    self.send_header(k, r.headers[k])
            self.send_header('Cache-Control', 'private, max-age=86400')
            self.end_headers()
            try:
                shutil.copyfileobj(r, self.wfile, 256 * 1024)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def stream(self, q):
        """Lecture d'un fichier par lien signé, avec reprise (Range) pour avancer dans un morceau."""
        try:
            rel, exp = q.get('path', ''), int(q.get('exp', '0') or 0)
            if exp < time.time() or not hmac.compare_digest(sign(rel, exp), q.get('sig', '')):
                time.sleep(0.3)
                return self.reply(403, {'error': 'lien expiré ou invalide'})
            root, full = safe_path(rel)
            if not os.path.isfile(full):
                return self.reply(404, {'error': 'fichier introuvable'})
            size = os.path.getsize(full)
            rng = parse_range(self.headers.get('Range'), size)
            if rng == 'bad':
                self.send_response(416); self.send_header('Content-Range', f'bytes */{size}'); self.end_headers(); return
            start, end = rng or (0, size - 1)
            self.send_response(206 if rng else 200)
            self.cors()
            self.send_header('Content-Type', MIME.get(os.path.splitext(full)[1].lower(), 'application/octet-stream'))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(end - start + 1))
            if rng:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.send_header('Cache-Control', 'private, max-age=3600')
            self.end_headers()
            with open(full, 'rb') as f:
                f.seek(start); left = end - start + 1
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk); left -= len(chunk)
        except PermissionError as e:
            return self.reply(403, {'error': str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass  # le lecteur a coupé (morceau suivant, avance rapide) : normal

    def do_POST(self):
        self.corps_lu = False
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        tok = self.headers.get('Authorization', '').removeprefix('Bearer ').strip()
        if not hmac.compare_digest(tok.encode(), CFG['token'].encode()):
            time.sleep(0.5)
            return self.refuse(401, {'error': 'jeton invalide'})
        try:
            if u.path == '/api/mkdir':
                root, parent = safe_path(q.get('path', ''))
                name = clean_name(q.get('name', ''), '')
                if not name or not os.path.isdir(parent):
                    raise KeyError('dossier introuvable')
                _, full = safe_path(rel_of(root, parent) + '/' + name)
                os.makedirs(full, exist_ok=True)
                return self.reply(200, {'path': rel_of(root, full)})
            if u.path == '/api/agenda/iphone':
                length = int(self.headers.get('Content-Length') or 0)
                if length > 4 * 1024 * 1024:
                    return self.refuse(413, {'error': 'envoi trop gros : réduis la période du raccourci'})
                self.corps_lu = True
                evs, refus = iphone_lire_envoi(self.rfile.read(length))
                if not evs and refus:
                    return self.reply(400, {'error': f"aucune date lisible ({refus} lignes) : dans le raccourci, mets les dates au format ISO 8601"})
                iphone_enregistrer(evs)
                CACHE.clear()
                cals = sorted({e['calendar'] for e in evs})
                return self.reply(200, {'ok': True, 'events': len(evs), 'ignored': refus, 'calendars': cals,
                                        'message': f"{len(evs)} événements reçus ({', '.join(cals) or 'aucun agenda'})"})
            if u.path == '/api/route':
                length = int(self.headers.get('Content-Length') or 0)
                if length > 200000:
                    return self.refuse(413, {'error': 'demande trop grosse'})
                self.corps_lu = True
                return self.reply(200, route(json.loads(self.rfile.read(length) or b'{}')))
            if u.path == '/api/notes':
                length = int(self.headers.get('Content-Length') or 0)
                if length > 5 * 1024 * 1024:
                    return self.refuse(413, {'error': 'trop de notes'})
                self.corps_lu = True
                body = json.loads(self.rfile.read(length) or b'{}')
                return self.reply(200, notes_merge(body.get('items') or []))
            if u.path == '/api/save':
                length = int(self.headers.get('Content-Length') or 0)
                if length <= 0:
                    return self.refuse(400, {'error': 'fichier vide'})
                if length > CFG['max_upload_mb'] * 1024 * 1024:
                    return self.refuse(413, {'error': 'fichier trop gros'})
                root, folder = safe_path(q.get('path', ''))
                if not os.path.isdir(folder):
                    if os.path.exists(folder) or q.get('create') != '1':
                        raise KeyError('dossier introuvable')
                    os.makedirs(folder, exist_ok=True)  # dossier renommé/supprimé entre-temps : on le recrée (toujours dans le partage)
                name = clean_name(q.get('name', ''))
                _, target = safe_path(rel_of(root, folder) + '/' + name)
                target = unique(target)
                tmp = target + '.part'
                left = length
                self.corps_lu = True
                with open(tmp, 'wb') as f:
                    while left > 0:
                        chunk = self.rfile.read(min(left, 256 * 1024))
                        if not chunk:
                            break
                        f.write(chunk)
                        left -= len(chunk)
                if left:
                    os.remove(tmp)
                    return self.reply(400, {'error': 'envoi interrompu'})
                os.replace(tmp, target)
                log('Fichier enregistré :', rel_of(root, target))
                return self.reply(200, {'path': rel_of(root, target), 'name': os.path.basename(target), 'size': length})
            return self.refuse(404, {'error': 'adresse inconnue'})
        except PermissionError as e:
            return self.refuse(403, {'error': str(e)})
        except KeyError as e:
            return self.refuse(404, {'error': str(e).strip("'")})
        except Exception as e:
            traceback.print_exc()
            return self.refuse(502, {'error': str(e)})


def main():
    global CFG, TZ
    CFG = load_config()
    TZ = ZoneInfo(CFG['timezone'])
    socket.setdefaulttimeout(30)
    if CFG.get('irve'):
        threading.Thread(target=IRVE.loop, daemon=True).start()
    srv = ThreadingHTTPServer(('0.0.0.0', int(CFG['port'])), Handler)
    log(f"Pont Betanova {VERSION} prêt sur le port {CFG['port']} · agendas : {len(CFG['calendars'])} · boîtes mail : {len(CFG['mailboxes'])} · comptes de Bêta Hub : {'oui' if tool_conf()[0] else 'non'}")
    srv.serve_forever()


if __name__ == '__main__':
    main()
