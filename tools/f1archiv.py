#!/usr/bin/env python3
"""Under Investigation – F1-Archiv

Lädt beendete Sessions von OpenF1 (kostenlos, nur außerhalb von Live-Sessions) und legt sie
als statische Dateien unter f1/ ab. Das Spiel liest zuerst aus diesem Archiv und fragt OpenF1
nur noch als Ersatz. Läuft automatisch über GitHub Actions (.github/workflows/f1-archiv.yml).

  f1/index.json            Übersicht: welche Sessions archiviert sind
  f1/<jahr>/meta.json      sessions + meetings eines Jahres (wie die OpenF1-Antworten)
  f1/s/<session_key>.json  Daten einer Session (Rennen/Sprint komplett, Qualifying für die Strecke)

Aufruf:  python tools/f1archiv.py [--jahr 2026] [--max 6] [--minuten 40]
"""
import argparse, json, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

API = 'https://api.openf1.org/v1/'
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'f1')
UA = 'UnderInvestigation-Archiv/1.0'
FULL = ('Race', 'Sprint')
QUAL = ('Qualifying', 'Sprint Qualifying', 'Sprint Shootout')
ENDP = ['drivers', 'laps', 'position', 'pit', 'stints', 'race_control', 'team_radio', 'session_result', 'intervals']


class Gesperrt(Exception):
    pass


class Api:
    def __init__(self):
        self.hist = []
        self.last = 0.0
        self.n = 0

    def get(self, path):
        for a in range(8):
            now = time.time()
            self.hist = [t for t in self.hist if now - t < 60]
            if len(self.hist) >= 26:
                time.sleep(60 - (now - self.hist[0]) + 0.2)
                continue
            w = self.last + 0.45 - now
            if w > 0:
                time.sleep(w)
            self.last = time.time()
            self.hist.append(self.last)
            self.n += 1
            req = urllib.request.Request(API + path, headers={'User-Agent': UA, 'Accept': 'application/json'})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    return json.loads(r.read().decode('utf-8'))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return []
                if e.code == 401:
                    body = e.read().decode('utf-8', 'replace')
                    raise Gesperrt(body[:200])
                if e.code == 429 or e.code >= 500:
                    time.sleep(10 + a * 10)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                time.sleep(5 + a * 5)
                continue
        raise RuntimeError('OpenF1 antwortet nicht: ' + path)


def ms(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp() * 1000


def iso(t):
    return datetime.fromtimestamp(t / 1000, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def pack_loc(rows):
    """location kompakt: je Fahrer Zeit-, x- und y-Differenzen als ganze Zahlen."""
    by = {}
    for p in rows:
        try:
            by.setdefault(p['driver_number'], []).append((ms(p['date']), int(round(p['x'])), int(round(p['y']))))
        except Exception:
            continue
    out = {}
    for d, L in by.items():
        L.sort()
        ded = []
        for q in L:
            if ded and q[0] == ded[-1][0]:
                continue
            ded.append(q)
        t0 = int(ded[0][0])
        T, X, Y = [], [], []
        pt, px, py = t0, 0, 0
        for t, x, y in ded:
            T.append(int(t) - pt); X.append(x - px); Y.append(y - py)
            pt, px, py = int(t), x, y
        out[str(d)] = {'t0': t0, 't': T, 'x': X, 'y': Y}
    return out


def load(p, d):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return d


def save(p, v):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(v, f, separators=(',', ':'), ensure_ascii=False)
    os.replace(tmp, p)


def location_all(api, sk, a, e, win=600000):
    rows = []
    t = a
    while t < e:
        b = min(e, t + win)
        rows += api.get(f'location?session_key={sk}&date>{iso(t)}&date<{iso(b + 500)}') or []
        t = b
    return rows


def archive_full(api, s, weather_cache):
    sk = s['session_key']
    out = {'v': 1, 'session': s, 'at': int(time.time() * 1000)}
    for ep in ENDP:
        out[ep] = api.get(f'{ep}?session_key={sk}') or []
    mk = s['meeting_key']
    if mk not in weather_cache:
        weather_cache[mk] = api.get(f'weather?meeting_key={mk}') or []
    out['weather'] = weather_cache[mk]
    a, e = ms(s['date_start']) - 20 * 60000, ms(s['date_end']) + 25 * 60000
    laps = [l for l in out['laps'] if l.get('date_start')]
    if laps:
        a = min(a, min(ms(l['date_start']) for l in laps) - 5 * 60000)
    out['location'] = pack_loc(location_all(api, sk, int(a), int(e)))
    return out


def archive_qual(api, s):
    sk = s['session_key']
    out = {'v': 1, 'session': s, 'at': int(time.time() * 1000), 'q': 1}
    out['drivers'] = api.get(f'drivers?session_key={sk}') or []
    out['session_result'] = api.get(f'session_result?session_key={sk}') or []
    laps = api.get(f'laps?session_key={sk}') or []
    out['laps'] = laps
    ok = [l for l in laps if l.get('lap_duration') and l.get('date_start') and not l.get('is_pit_out_lap') and l['lap_duration'] > 40]
    ok.sort(key=lambda l: l['lap_duration'])
    rows = []
    for b in ok[:2]:
        t = ms(b['date_start'])
        rows += api.get(f"location?session_key={sk}&driver_number={b['driver_number']}&date>{iso(t)}&date<{iso(t + b['lap_duration'] * 1000 + 300)}") or []
    out['location'] = pack_loc(rows)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--jahr', type=int, default=datetime.now(timezone.utc).year)
    ap.add_argument('--max', type=int, default=6, help='höchstens so viele neue Sessions pro Lauf')
    ap.add_argument('--minuten', type=float, default=40, help='Zeitbudget pro Lauf')
    args = ap.parse_args()
    t_end = time.time() + args.minuten * 60
    api = Api()
    idx_p = os.path.join(ROOT, 'index.json')
    idx = load(idx_p, {'v': 1, 'sessions': {}, 'years': []})
    neu = 0
    try:
        yrs = {}
        for y in (args.jahr, args.jahr - 1):
            ss = api.get(f'sessions?year={y}') or []
            mm = api.get(f'meetings?year={y}') or []
            if ss:
                mp = os.path.join(ROOT, str(y), 'meta.json')
                old = load(mp, {})
                if old.get('sessions') != ss or old.get('meetings') != mm:
                    save(mp, {'sessions': ss, 'meetings': mm})
                yrs[y] = ss
                if y not in idx['years']:
                    idx['years'].append(y)
        now = datetime.now(timezone.utc).timestamp() * 1000
        cur = yrs.get(args.jahr, [])
        done = lambda s: str(s['session_key']) in idx['sessions']
        fertig = lambda s: ms(s['date_end']) + 45 * 60000 < now
        todo = [s for s in cur if s['session_name'] in FULL + QUAL and fertig(s) and not done(s)]
        # Strecken für Kurse ohne Qualifying in diesem Jahr: letztes Qualifying aus dem Vorjahr
        have_q = {s['circuit_key'] for s in cur if s['session_name'] in QUAL and fertig(s)}
        prev = yrs.get(args.jahr - 1, [])
        for ck in {s['circuit_key'] for s in cur} - have_q:
            c = [s for s in prev if s['circuit_key'] == ck and s['session_name'] in QUAL]
            c.sort(key=lambda s: s['date_start'])
            if c and not done(c[-1]):
                todo.append(c[-1])
        todo.sort(key=lambda s: (0 if s['session_name'] in QUAL else 1, s['date_start']), reverse=False)
        # neueste Rennen zuerst, Qualifyings sind klein und kommen vorher
        todo.sort(key=lambda s: (s['session_name'] not in QUAL, -ms(s['date_start'])))
        weather = {}
        for s in todo:
            if neu >= args.max or time.time() > t_end:
                break
            sk = s['session_key']
            print(f"-> {s.get('year')} {s.get('circuit_short_name')} {s['session_name']} ({sk})", flush=True)
            data = archive_full(api, s, weather) if s['session_name'] in FULL else archive_qual(api, s)
            p = os.path.join(ROOT, 's', f'{sk}.json')
            save(p, data)
            idx['sessions'][str(sk)] = {'k': 'full' if s['session_name'] in FULL else 'q', 'mk': s['meeting_key'], 'ck': s['circuit_key'],
                                        'n': s['session_name'], 'y': s.get('year'), 'b': os.path.getsize(p)}
            idx['at'] = int(time.time() * 1000)
            save(idx_p, idx)
            neu += 1
            print(f"   gespeichert: {os.path.getsize(p) // 1024} KB, {api.n} Anfragen bisher", flush=True)
    except Gesperrt as e:
        print('OpenF1 ist gerade gesperrt (Live-Session). Nächster Versuch beim nächsten Lauf.', e, flush=True)
    idx['at'] = int(time.time() * 1000) if neu else idx.get('at', 0)
    save(idx_p, idx)
    print(f'Fertig: {neu} neue Sessions, {api.n} Anfragen.')


if __name__ == '__main__':
    main()
