"""Live review: tag a folder of clips and judge them in the browser while the rest are still processing.

Usage: python3 review.py CLIPS_DIR [--player "TEXT"|--tagger none] [--no-open] [--port 8765] [tag.py options]
       python3 review.py CLIPS_DIR --no-tag        open the last review without processing anything

Opens a page served from this computer only. It first asks what to look for (setup.py): one player or the team, the
uniform, and which plays; small copies are made meanwhile. Start then runs tag.py with those answers. Each clip appears as soon as it is
tagged and plays from its small copy, so the originals can sit on a slow drive (or be unplugged once the
copies exist). A clip can only be judged once a model has checked it, and what the model found is shown beside it.
--player skips the questions. --tagger none only makes the small copies ahead of time; those clips stay locked until a run with a model.

Everything is kept in $HR_HOME/review/<folder>-<id>/ :
  proxies/      small copies, shared by every reel of this game          last.json   the last reel worked on
  reels/<who>--<plays>/  one per setup, each with its own setup.json and the files below (in the main folder with --player)
  tags.json, progress.json   written by tag.py, never by this script
  review.json   your choices            written here only, on every click: tagging again can't change them
  picks.json    the result, written by "Finish review": approved plays in order, each with its full original clip and a suggested trim, plus
                the undecided ones under "maybe", and the whole game's plays under "game" (also in
                plays.csv, for a spreadsheet). "goals" = our approved goals, all of them, from the assist to a brief celebration;
                goals_timeline.py puts them
                in Resolve timelines"""
import csv, hashlib, json, os, re, signal, subprocess, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrstate, setup, tag

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET_S = 60
MIN_S = 0.3
DECISIONS = (None, 'approved', 'must', 'denied', 'not_player')
IN_REEL = ('approved', 'must')


def near(p, q, gap=3):
    """Plays of the same clip that overlap or lie at most gap seconds apart."""
    return p['clip'] == q['clip'] and min(p['end'], q['end']) - max(p['start'], q['start']) >= -gap


EDGE_S = 1.5                    # a goal this close to the start or end of its clip may go on in the clip beside it
BUILD_UP = ('assist', 'pass', 'cross', 'shot', 'dribble', 'header', 'interception', 'tackle')


def goal_parts(p, tags):
    """(parts, missing) of one goal, from the assist to a brief celebration. Short clips can split a goal, so the clip recorded just before
    or after is joined when the goal touches that edge and the model saw the build-up or the celebration there.
    missing: 'assist', 'celebration', for a person to check; empty when the model wasn't asked."""
    t = tags.get(p['clip'], {}); clips = sorted((x for x in tags.items() if x[1].get('recorded')), key=lambda x: (x[1]['recorded'], x[0]))
    at = next((i for i, (c, _) in enumerate(clips) if c == p['clip']), None)
    part = lambda clip, x, a, b: {'clip': clip, 'path': x['path'], 'start': a, 'end': b, 'main': False,
                                  'proxy': max(x['proxies'], key=lambda q: min(q['at'] + q['length'], b) - max(q['at'], a))}
    parts = [{**{k: p[k] for k in ('clip', 'path', 'start', 'end', 'proxy')}, 'main': True}]
    has = {'assist': p.get('assist_start') is not None, 'celebration': p.get('scorer_back') is not None}
    if at is not None and not p.get('alone'):
        gap = lambda i: clips[i + 1][1]['recorded'] - clips[i][1]['recorded'] - clips[i][1]['duration']
        if at and not has['assist'] and p['start'] <= EDGE_S and -2 <= gap(at - 1) <= 15:
            c, x = clips[at - 1]
            m = [m for m in x.get('moments') or [] if m.get('team') == 'ours' and m['action'] in BUILD_UP and m['end'] >= x['duration'] - 5]
            if m and x.get('proxies'):
                parts.insert(0, part(c, x, max(0, m[-1]['start'] - 0.5), x['duration'])); has['assist'] = True
        if at + 1 < len(clips) and not has['celebration'] and p['end'] >= t['duration'] - EDGE_S and -2 <= gap(at) <= 30:
            c, x = clips[at + 1]; found = x.get('moments') or []
            m = next((m for m in found if m['action'] == 'celebration' and m.get('team') != 'opponents' and m['start'] <= 15), None)
            if m and x.get('proxies') and not any(g['action'] == 'goal' and g['start'] <= m['start'] for g in found):
                parts.append(part(c, x, max(0, m['start'] - 0.5), min(m['end'], m['start'] + tag.JOY_S))); has['celebration'] = True
    asked = 'assist_start' in p
    return parts, [k for k in has if asked and not has[k]]


def checked(t):
    """A model has looked at this clip (or at the clip this play came from)."""
    return t.get('tagger', 'none') != 'none'


ACTIONS = tag.SCHEMA['properties']['moments']['items']['properties']['action']['enum']


class Review:
    """tags.json (the model) + review.json (the person) → one list of plays. The person's record holds a full
    copy of the play it is about, so it survives tagging again with other settings."""

    def __init__(self, out, reel=None):
        self.out = out; self.setup = reel or {}; self.everyone = self.setup.get('everyone', [])       # plays tagged for the whole game, whoever makes them
        self.lock = threading.RLock(); self.undo_stack = []
        self.mine = hrstate._read(os.path.join(out, 'review.json'), {'plays': {}, 'order': []})

    def _save(self):
        hrstate._write(os.path.join(self.out, 'review.json'), self.mine)

    def plays(self):
        tags = hrstate._read(os.path.join(self.out, 'tags.json'), {})
        chosen = self.mine['plays']; out = {}; second = hrstate._read(os.path.join(self.out, 'closer.json'), {})
        chosen = {pid: p for pid, p in chosen.items() if checked(p)}
        for pid, p in chosen.items():
            t = tags.get(p['clip'], {})
            m = next((m for m in t.get('moments') or [] if m['action'] == p.get('model_action') and abs(m['start'] - p['found'][0]) < 0.05), {})
            out[pid] = {**{k: m.get(k) for k in ('result', 'key', 'quality', 'others')}, **p, 'duration': t.get('duration', p['duration']), 'proxies': t.get('proxies') or p['proxies']}
        for clip, t in tags.items():
            if not t.get('proxies') or not checked(t):
                continue
            nothing = {'involved': 'no', 'action': 'other', 'start': 0, 'end': t['duration'], 'confidence': None, 'decision': 'drop',
                       'evidence': 'None of the plays you asked for' if t.get('visible') else 'Not seen in this clip'}
            for m in t.get('moments') or [nothing]:
                pid = f"{clip}@{m['start']:.2f}-{m['action']}"
                if pid in out or any(p['clip'] == clip and p.get('model_action') == m['action'] and min(p['found'][1], m['end']) - max(p['found'][0], m['start'])
                                     > 0.5 * min(p['found'][1] - p['found'][0], m['end'] - m['start']) for p in chosen.values()):
                    continue
                end = min(t['duration'], max(m['end'], m['start'] + MIN_S))
                out[pid] = {'id': pid, 'clip': clip, 'path': t['path'], 'duration': t['duration'], 'proxies': t['proxies'],
                            'start': max(0, min(m['start'], end - MIN_S)), 'end': end, 'found': [m['start'], end],
                            'action': m['action'] or 'other', 'tagger': t['tagger'], 'visible': t['visible'],
                            'involved': m['involved'], 'model_action': m['action'], 'model': m['decision'], 'confidence': m['confidence'],
                            'evidence': m['evidence'], 'decision': None, 'team': m.get('team', 'unsure'),
                            'number': m.get('number') or '', 'sure': m.get('sure'), **({k: m.get(k) for k in tag.GOAL_EDGES} if 'recorded' in t and m['action'] == 'goal' else {}), 'who': m.get('who', 'other'), 'tag': None,
                            **{k: m.get(k) for k in ('result', 'key', 'quality', 'others')}}
        for pid, p in out.items():
            p['second'] = second.get(pid) or self._other_entry(p, second)
        self._second(out, chosen, tags)
        for p in out.values():
            if p.get('who_set'):                     # the person said who it is, which outranks the model
                p['who'] = p['who_set']
                p['model'] = 'keep' if p['who'] == 'player' and p['action'] in self.setup.get('plays', ACTIONS) else 'drop'
            p['game'] = p['action'] in self.everyone and p['model_action'] is not None and not (
                p['action'] == 'save' and p['team'] == 'opponents')           # the other keeper's saves are of no use
        for p in out.values():
            # a goal given to the other side right by our own shot is often ours: worth a look
            p['doubt'] = p['action'] == 'goal' and (p['team'] == 'unsure' or p['team'] == 'opponents' and any(
                near(p, q) and q['team'] == 'ours' and q['action'] == 'shot' for q in out.values()) and not any(
                near(p, q) and q['team'] == 'ours' and q['action'] == 'goal' for q in out.values()))
        for p in out.values():        # play from the small copy that covers most of the play
            p['proxy'] = max(p['proxies'], key=lambda x: min(x['at'] + x['length'], p['end']) - max(x['at'], p['start']))
            if p['action'] == 'goal':
                p['parts'], p['missing'] = goal_parts(p, tags)
        return out

    @staticmethod
    def _other_entry(p, second):
        """The same goal can be listed twice, and the person may have answered the entry that wasn't checked."""
        if p['action'] != 'goal':
            return None
        a, b = p['found']; hits = []
        for x in second.values():
            if x['clip'] != p['clip']:
                continue
            strike = x['contact'] if x['contact'] is not None else x['in_net']
            if min(b, x['stamp'][2]) - max(a, x['stamp'][1]) > 0.5 * min(b - a, x['stamp'][2] - x['stamp'][1]) or (
                    x['outcome'] == 'goal' and strike is not None and p['start'] <= strike <= p['end']):       # inside the person's cut
                hits.append(x)
        return max(hits, key=lambda x: x['outcome'] == 'goal', default=None)

    def _answered(self, p, x, tags):
        """A goal the person confirmed keeps its answer and its cut. The strike is added, and a number or player the person left as
        the first pass had it is corrected."""
        import closer
        if p['action'] != 'goal' or p['tag'] == 'wrong' or p['decision'] in ('denied', 'not_player') or x['outcome'] != 'goal':
            return
        if x['contact'] is not None and p['start'] <= x['contact'] <= p['end']:
            p['key'] = x['contact']
        if p.get('in_net') is None and x['in_net'] is not None and (p.get('key') or p['start']) <= x['in_net'] <= p['end']:
            p['in_net'] = x['in_net']
        first = next((m for m in tags.get(p['clip'], {}).get('moments') or [] if m['action'] == p['model_action'] and abs(m['start'] - p['found'][0]) < 0.05), None)
        number, role = closer.reads(x, self.setup)
        if first and number and p['number'] == (first.get('number') or ''):
            p['number'] = number
        if first and self.setup.get('kind') == 'player' and p['team'] == 'ours' and not p.get('who_set') and p['who'] == first.get('who') and role:
            p['who'] = 'player'; p['role'] = role

    def _second(self, out, chosen, tags):
        """What the second look (closer.py) found, for plays the person hasn't answered. Nothing is hidden: a goal it doubts
        stays in the list with its reason, and a shot it saw go in moves to the goals."""
        import closer
        for pid, p in out.items():
            x = p['second']
            if not x:
                continue
            if pid in chosen:
                self._answered(p, x, tags); continue
            goal = x['outcome'] == 'goal'
            if goal and p['action'] == 'shot':
                p['action'] = 'goal'; p['assist_start'] = p['in_net'] = p['scorer_back'] = None
            if p['action'] != 'goal' or not goal:
                continue
            if x['team'] != 'unsure':
                p['team'] = x['team']
            number, role = closer.reads(x, self.setup)
            p['number'] = number or p['number']
            if self.setup.get('kind') == 'player' and p['team'] == 'ours':
                p['who'] = 'player' if role else 'maybe' if 'unsure' in (x['striker_is_player'], x['passer_is_player']) else 'other'; p['role'] = role
                p['model'] = {'player': 'keep', 'maybe': 'review'}.get(p['who'], 'drop')
            edges = {k: x[v] for k, v in (('assist_start', 'pass_start'), ('in_net', 'in_net'), ('scorer_back', 'scorer_back')) if x[v] is not None}
            whole = {k: v for k, v in {**p, **edges}.items() if v is not None}; tag.whole_goal(whole, [])
            p.update(edges, start=whole['start'], end=min(p['duration'], max(whole['end'], whole['start'] + MIN_S)))
            if x['contact'] is not None:
                p['key'] = x['contact']

    def goals(self, plays):
        """Our approved goals in game order: the video made for every game. No length limit, so no goal is dropped.
        Approving one for the reel counts too. A number read in another entry of the same goal fills a blank."""
        ours = [p for p in plays.values() if p['action'] == 'goal' and p['team'] == 'ours']
        out = [dict(p) for p in ours if p['tag'] == 'right' or p['tag'] is None and p['decision'] in IN_REEL]
        for p in out:
            p['number'] = p['number'] or next((q['number'] for q in ours if q['number'] and near(p, q, 0)), '')
        return sorted(out, key=lambda p: (p['clip'], p['start']))

    def reel(self, plays):
        """Ids in running order, and those that don't fit: when it runs long, plays drop off from the end,
        never a must-have."""
        ids = [i for i in self.mine['order'] if i in plays and plays[i]['decision'] in IN_REEL]
        total = sum(plays[i]['end'] - plays[i]['start'] for i in ids); over = []
        for i in reversed(ids):
            if total <= TARGET_S:
                break
            if plays[i]['decision'] != 'must':
                over.append(i); total -= plays[i]['end'] - plays[i]['start']
        return ids, over, total

    def _remember(self):
        self.undo_stack.append(json.dumps(self.mine)); del self.undo_stack[:-100]

    def change(self, pid, new):
        with self.lock:
            p = self.plays().get(pid)
            if not p:
                raise ValueError('that play is not in the list any more')
            p.pop('proxy'); p.pop('game'); p.pop('doubt'); p.pop('parts', None); p.pop('missing', None); was = p['decision']
            if 'decision' in new:
                if new['decision'] not in DECISIONS:
                    raise ValueError('unknown decision')
                p['decision'] = new['decision']
            if 'tag' in new:                         # is the whole-game tag right? says nothing about the reel
                if new['tag'] not in (None, 'right', 'wrong'):
                    raise ValueError('unknown answer')
                p['tag'] = new['tag']
                if new['tag'] == 'right' and p['action'] == 'goal' and new.get('ours'):
                    p['team'] = 'ours'
            if 'alone' in new:                       # a goal's part in the clip beside it doesn't belong
                p['alone'] = bool(new['alone'])
            if 'team' in new:
                if new['team'] not in ('ours', 'opponents', 'unsure'):
                    raise ValueError('unknown team')
                p['team'] = new['team']
            if 'number' in new:
                if not re.fullmatch(r'\d{0,3}', str(new['number'])):
                    raise ValueError('a shirt number has up to 3 digits')
                p['number'] = str(new['number'])
            if 'assist' in new:                      # who made the last pass
                if not re.fullmatch(r'\d{0,3}', str(new['assist'])):
                    raise ValueError('a shirt number has up to 3 digits')
                p['assist'] = str(new['assist'])
            if 'who' in new:
                if new['who'] not in ('player', 'other'):
                    raise ValueError('unknown player')
                p['who_set'] = new['who']
                if new['who'] == 'player':
                    p['team'] = 'ours'; p['number'] = self.setup.get('number') or p['number']
            if 'action' in new:
                if new['action'] not in ACTIONS:
                    raise ValueError('unknown play type')
                p['action'] = new['action']
            if 'start' in new or 'end' in new:
                a, b = float(new.get('start', p['start'])), float(new.get('end', p['end']))
                a = max(0.0, min(a, p['duration'])); b = max(0.0, min(b, p['duration']))
                if not b - a >= MIN_S - 1e-6:            # also refuses NaN
                    raise ValueError(f'a play must be at least {MIN_S} s long')
                p['start'], p['end'] = round(a, 3), round(b, 3)
            self._remember(); self.mine['plays'][pid] = p; order = self.mine['order']
            if p['decision'] in IN_REEL:
                if p['decision'] == 'must' and was != 'must':       # after the must-haves already leading the reel
                    if pid in order:
                        order.remove(pid)
                    n = 0
                    while n < len(order) and self.mine['plays'].get(order[n], {}).get('decision') == 'must':
                        n += 1
                    order.insert(n, pid)
                elif pid not in order:
                    order.append(pid)
            elif pid in order:
                order.remove(pid)
            self._save()

    def reorder(self, ids):
        with self.lock:
            plays = self.plays(); hidden = [i for i in self.mine['order'] if i not in plays]
            if sorted([*ids, *hidden]) != sorted(self.mine['order']):
                raise ValueError('the reel changed meanwhile, try again')
            self._remember(); self.mine['order'] = [*ids, *hidden]; self._save()

    def undo(self):
        with self.lock:
            if self.undo_stack:
                self.mine = json.loads(self.undo_stack.pop()); self._save()

    def finish(self):
        with self.lock:
            plays = self.plays(); ids, over, total = self.reel(plays)
            row = lambda p: {k: p[k] for k in ('id', 'clip', 'path', 'duration', 'start', 'end', 'action', 'decision', 'evidence')}
            maybe = [p for p in plays.values() if p['decision'] is None and p['model'] != 'drop']
            f = os.path.join(self.out, 'picks.json'); self.sheet(plays)
            goals = self.goals(plays)
            hrstate._write(f, {'finished': hrstate._now(), 'total_s': round(total, 2),
                               'goals': [{**row(p), 'number': p['number'], 'missing': p['missing'],
                                          'parts': [{k: x[k] for k in ('clip', 'path', 'start', 'end')} for x in p['parts']]} for p in goals],
                               'reel': [row(plays[i]) for i in ids if i not in over],
                               'maybe': [row(plays[i]) for i in ids if i in over] + [row(p) for p in maybe],
                               'game': [{**row(p), **{k: p[k] for k in ('team', 'number', 'who', 'sure', 'tag')}} for p in sorted(
                                        plays.values(), key=lambda p: (p['clip'], p['start'])) if p['game'] and p['tag'] != 'wrong']})
            return {'file': f, 'reel': len(ids) - len(over), 'maybe': len(maybe) + len(over), 'total': total, 'goals': len(goals),
                    'game': sum(p['game'] and p['tag'] != 'wrong' for p in plays.values())}


    def sheet(self, plays):
        """plays.csv: the whole game's plays, for a spreadsheet."""
        names = {'ours': self.setup.get('team') or 'Our team', 'opponents': 'Opponents'}
        person = {'player': self.setup.get('title', ''), 'maybe': f"Possibly {self.setup.get('title', '')}"} if self.setup.get('kind') == 'player' else {}
        with open(os.path.join(self.out, 'plays.csv'), 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.writer(f); w.writerow(['Clip', 'Start (s)', 'End (s)', 'Play', 'Team', 'Number', 'Player', 'How sure', 'Checked by you', 'Why'])
            for p in sorted(plays.values(), key=lambda p: (p['clip'], p['start'])):
                if p['game'] and p['tag'] != 'wrong':
                    w.writerow([p['clip'], round(p['start'], 1), round(p['end'], 1), p['action'], names.get(p['team'], 'Not clear'), p['number'],
                                person.get(p['who'], ''), p['sure'], 'yes' if p['tag'] else '', p['evidence']])


class Tagging:
    """The tag.py run this page started, in its own process group so that stopping it stops its ffmpegs too."""

    def __init__(self, args, out, proxies):
        self.log = os.path.join(out, 'tag.log'); self.p = None
        if args is not None:
            self.p = subprocess.Popen([sys.executable, os.path.join(HERE, 'tag.py'), *args, '--out', out, '--keep',
                                       proxies], stdout=open(self.log, 'w'), stderr=subprocess.STDOUT, start_new_session=True)

    def stop(self):
        if self.p and self.p.poll() is None:
            os.killpg(self.p.pid, signal.SIGTERM); self.p.wait()

    def state(self, out):
        g = hrstate._read(os.path.join(out, 'progress.json'), {'clips': {}})
        alive = bool(self.p and self.p.poll() is None)
        g['running'] = alive; g['now'] = time.time() if alive else g.get('now')
        if self.p and not alive and self.p.returncode and not any(c['stage'] == 'failed' for c in g['clips'].values()):
            g['error'] = open(self.log).read().strip()[-400:] or 'Processing stopped unexpectedly'
        return g


class App:
    """One folder of clips: its small copies, and the reel being worked on."""

    def __init__(self, base, src, rest, ask, no_tag):
        self.base, self.src, self.rest, self.lock = base, src, rest, threading.Lock()
        self.proxies = os.path.join(base, 'proxies'); os.makedirs(self.proxies, exist_ok=True)
        self.last = hrstate._read(os.path.join(base, 'last.json'), None)
        self.asking = ask                                  # nothing is checked until the first screen is answered
        self.setup = self.last if no_tag else None
        out = self.reel_dir(self.last) if no_tag and self.last else base
        self.run(None if no_tag else [*rest, *(['--tagger', 'none'] if ask else [])], out)

    def reel_dir(self, s):
        return os.path.join(self.base, 'reels', setup.reel_id(s))

    def run(self, args, out):
        os.makedirs(out, exist_ok=True); f = os.path.join(out, 'progress.json')
        if args is not None and os.path.exists(f):
            os.remove(f)                                   # don't show the last run's
        self.rv = Review(out, self.setup); self.tagging = Tagging(None if args is None else [self.src, *args], out, self.proxies)

    def start(self, d):
        with self.lock:
            if self.src is None:
                raise ValueError('This review was opened without its clips. Start it again without --no-tag')
            if not os.environ.get('GEMINI_API_KEY'):
                raise ValueError('No Gemini key found. Set GEMINI_API_KEY, then start this page again')
            s = setup.accept(d); out = self.reel_dir(s); self.tagging.stop()
            hrstate._write(os.path.join(out, 'setup.json'), s); hrstate._write(os.path.join(self.base, 'last.json'), s)
            self.last = self.setup = s; self.asking = False
            self.run([*self.rest, '--setup', os.path.join(out, 'setup.json')], out)


def handler(app, port, title):
    hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}

    class H(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *a):
            pass

        def send(self, body, ctype='application/json', code=200, extra=()):
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code); self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body))); self.send_header('X-Content-Type-Options', 'nosniff')
            for k, v in extra:
                self.send_header(k, v)
            if not any(k == 'Cache-Control' for k, _ in extra):
                self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        def ok_host(self):              # other websites open in the same browser must not reach this server
            origin = self.headers.get('Origin')
            if self.headers.get('Host') in hosts and (not origin or origin.split('//')[-1] in hosts):
                return True
            self.close_connection = True; self.send({'error': 'forbidden'}, code=403); return False

        def do_GET(self):
            if not self.ok_host():
                return
            if self.path == '/':
                return self.send(open(os.path.join(HERE, 'review.html'), 'rb').read(), 'text/html; charset=utf-8')
            if self.path == '/setup':
                return self.send({**setup.options(), 'last': app.last, 'key': bool(os.environ.get('GEMINI_API_KEY'))})
            if self.path == '/state':
                rv, tagging = app.rv, app.tagging
                with rv.lock:
                    plays = rv.plays(); ids, over, total = rv.reel(plays)
                    for p in plays.values():
                        p.pop('proxies'); p.pop('path')
                        for x in p.get('parts', []):
                            x.pop('path')
                    return self.send({'title': title, 'asking': app.asking, 'setup': app.setup, 'can_ask': app.src is not None, 'target': TARGET_S, 'actions': ACTIONS, 'plays': list(plays.values()),
                                      'order': ids, 'over': over, 'goals': [p['id'] for p in rv.goals(plays)], 'total': total, 'undo': len(rv.undo_stack),
                                      'progress': tagging.state(rv.out)})
            m = re.fullmatch(r'/media/([a-z0-9-]+\.mp4)', unquote(self.path))
            f = m and os.path.join(app.proxies, m.group(1))
            if not f or not os.path.isfile(f):
                return self.send({'error': 'not found'}, code=404)
            size = os.path.getsize(f); r = re.fullmatch(r'bytes=(\d+)-(\d*)', self.headers.get('Range', ''))
            a = int(r.group(1)) if r else 0; b = min(size - 1, int(r.group(2)) if r and r.group(2) else size - 1)
            if a > b:
                return self.send(b'', 'video/mp4', 416, [('Content-Range', f'bytes */{size}')])
            with open(f, 'rb') as h:
                h.seek(a); data = h.read(b - a + 1)
            extra = [('Accept-Ranges', 'bytes'), ('Cache-Control', 'max-age=86400')]
            self.send(data, 'video/mp4', 206 if r else 200, extra + ([('Content-Range', f'bytes {a}-{b}/{size}')] if r else []))

        do_HEAD = do_GET

        def do_POST(self):
            body = self.rfile.read(min(int(self.headers.get('Content-Length') or 0), 1_000_000))
            if not self.ok_host():
                return
            try:
                d = json.loads(body or b'{}'); done = {}; rv = app.rv
                if self.path == '/start':
                    app.start(d)
                elif self.path == '/change':
                    rv.change(d['id'], d)
                elif self.path == '/order':
                    rv.reorder(d['order'])
                elif self.path == '/undo':
                    rv.undo()
                elif self.path == '/finish':
                    done = rv.finish()
                else:
                    return self.send({'error': 'not found'}, code=404)
                self.send({'ok': True, **done})
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                self.send({'error': str(e)}, code=400)

        def handle(self):
            try:
                super().handle()
            except (BrokenPipeError, ConnectionResetError):     # the browser stopped loading a video
                pass

    return H


def folder(src):
    """Where the review of a folder of clips is kept."""
    src = os.path.abspath(src)
    return os.path.join(hrstate.HOME, 'review', f'{hrstate.slug(os.path.basename(src))}-{hashlib.sha1(src.encode()).hexdigest()[:6]}')


def main(a):
    if not a or a[0].startswith('-'):
        sys.exit(__doc__)
    src = os.path.abspath(a[0]); rest = a[1:]; port = 8765
    no_tag, no_open = '--no-tag' in rest, '--no-open' in rest
    rest = [x for x in rest if x not in ('--no-tag', '--no-open')]
    if '--port' in rest:
        i = rest.index('--port'); port = int(rest[i + 1]); del rest[i:i + 2]
    out = folder(src)
    if not no_tag and not os.path.isdir(src):
        sys.exit(f'review: no folder at {src} (is the drive connected?)')
    if no_tag and not os.path.isdir(out):
        sys.exit('review: nothing to open, this folder has not been processed yet')
    try:
        srv = ThreadingHTTPServer(('127.0.0.1', port), BaseHTTPRequestHandler)
    except OSError:
        srv = ThreadingHTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler)     # port taken, e.g. another review
    srv.daemon_threads = True; port = srv.server_address[1]
    app = App(out, None if no_tag else src, rest, not no_tag and '--player' not in rest and '--tagger' not in rest, no_tag)
    srv.RequestHandlerClass = handler(app, port, os.path.basename(src))
    url = f'http://127.0.0.1:{port}/'; print(f'Review page: {url}\nChoices are saved in {out}\nCtrl-C to stop.', flush=True)
    if not no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.tagging.stop()


if __name__ == '__main__':
    main(sys.argv[1:])
