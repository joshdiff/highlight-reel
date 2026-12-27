"""Live review: tag a folder of clips and judge them in the browser while the rest are still processing.

Usage: python3 review.py CLIPS_DIR [--player "TEXT"] [--tagger gemini|none] [--no-open] [--port 8765] [tag.py options]
       python3 review.py CLIPS_DIR --no-tag        open an earlier review without processing anything

Starts tag.py on the folder and opens a page served from this computer only. Each clip appears as soon as it is
tagged and plays from its small copy, so the originals can sit on a slow drive (or be unplugged once the
copies exist). --tagger none skips the model: every clip is listed for you to judge.

Everything is kept in $HR_HOME/review/<folder>-<id>/ :
  proxies/      small copies            tags.json, progress.json   written by tag.py, never by this script
  review.json   your choices            written here only, on every click: tagging again can't change them
  picks.json    the result, written by "Finish review": approved plays in order, each with its full original clip and a suggested trim, plus
                the undecided ones under "maybe". Nothing reads it yet; the Resolve step will."""
import hashlib, json, os, re, subprocess, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrstate, tag

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET_S = 60
MIN_S = 0.3
DECISIONS = (None, 'approved', 'must', 'denied', 'not_player')
IN_REEL = ('approved', 'must')
ACTIONS = tag.SCHEMA['properties']['moments']['items']['properties']['action']['enum']


class Review:
    """tags.json (the model) + review.json (the person) → one list of plays. The person's record holds a full
    copy of the play it is about, so it survives tagging again with other settings."""

    def __init__(self, out):
        self.out = out; self.lock = threading.RLock(); self.undo_stack = []
        self.mine = hrstate._read(os.path.join(out, 'review.json'), {'plays': {}, 'order': []})

    def _save(self):
        hrstate._write(os.path.join(self.out, 'review.json'), self.mine)

    def plays(self):
        tags = hrstate._read(os.path.join(self.out, 'tags.json'), {})
        chosen = self.mine['plays']; out = {}
        for pid, p in chosen.items():
            t = tags.get(p['clip'], {})
            out[pid] = {**p, 'duration': t.get('duration', p['duration']), 'proxies': t.get('proxies') or p['proxies']}
        for clip, t in tags.items():
            if not t.get('proxies'):
                continue
            nothing = {'action': 'other', 'start': 0, 'end': t['duration'], 'confidence': None, 'decision': 'drop',
                       'evidence': 'No play by this player found' if t.get('visible') else 'Player not seen in this clip'}
            for m in t.get('moments') or [nothing]:
                pid = f"{clip}@{m['start']:.2f}"
                if pid in out or any(p['clip'] == clip and min(p['found'][1], m['end']) - max(p['found'][0], m['start'])
                                     > 0.5 * min(p['found'][1] - p['found'][0], m['end'] - m['start']) for p in chosen.values()):
                    continue
                end = min(t['duration'], max(m['end'], m['start'] + MIN_S))
                out[pid] = {'id': pid, 'clip': clip, 'path': t['path'], 'duration': t['duration'], 'proxies': t['proxies'],
                            'start': max(0, min(m['start'], end - MIN_S)), 'end': end, 'found': [m['start'], end],
                            'action': m['action'] or 'other', 'model': m['decision'], 'confidence': m['confidence'],
                            'evidence': m['evidence'], 'decision': None}
        for p in out.values():        # play from the small copy that covers most of the play
            p['proxy'] = max(p['proxies'], key=lambda x: min(x['at'] + x['length'], p['end']) - max(x['at'], p['start']))
        return out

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
            p.pop('proxy'); was = p['decision']
            if 'decision' in new:
                if new['decision'] not in DECISIONS:
                    raise ValueError('unknown decision')
                p['decision'] = new['decision']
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
            if sorted(ids) != sorted(self.mine['order']):
                raise ValueError('the reel changed meanwhile, try again')
            self._remember(); self.mine['order'] = list(ids); self._save()

    def undo(self):
        with self.lock:
            if self.undo_stack:
                self.mine = json.loads(self.undo_stack.pop()); self._save()

    def finish(self):
        with self.lock:
            plays = self.plays(); ids, over, total = self.reel(plays)
            row = lambda p: {k: p[k] for k in ('id', 'clip', 'path', 'duration', 'start', 'end', 'action', 'decision', 'evidence')}
            maybe = [p for p in plays.values() if p['decision'] is None and p['model'] != 'drop']
            f = os.path.join(self.out, 'picks.json')
            hrstate._write(f, {'finished': hrstate._now(), 'total_s': round(total, 2),
                               'reel': [row(plays[i]) for i in ids if i not in over],
                               'maybe': [row(plays[i]) for i in ids if i in over] + [row(p) for p in maybe]})
            return {'file': f, 'reel': len(ids) - len(over), 'maybe': len(maybe) + len(over), 'total': total}


class Tagging:
    """The tag.py run this page started."""

    def __init__(self, args, out):
        self.log = os.path.join(out, 'tag.log'); self.p = None
        if args is not None:
            self.p = subprocess.Popen([sys.executable, os.path.join(HERE, 'tag.py'), *args, '--out', out, '--keep',
                                       os.path.join(out, 'proxies')], stdout=open(self.log, 'w'), stderr=subprocess.STDOUT)

    def state(self, out):
        g = hrstate._read(os.path.join(out, 'progress.json'), {'clips': {}})
        alive = bool(self.p and self.p.poll() is None)
        g['running'] = alive; g['now'] = time.time() if alive else g.get('now')
        if self.p and not alive and self.p.returncode and not any(c['stage'] == 'failed' for c in g['clips'].values()):
            g['error'] = open(self.log).read().strip()[-400:] or 'Processing stopped unexpectedly'
        return g


def handler(rv, tagging, port, title):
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
            if self.path == '/state':
                with rv.lock:
                    plays = rv.plays(); ids, over, total = rv.reel(plays)
                    for p in plays.values():
                        p.pop('proxies'); p.pop('path')
                    return self.send({'title': title, 'target': TARGET_S, 'actions': ACTIONS, 'plays': list(plays.values()),
                                      'order': ids, 'over': over, 'total': total, 'undo': len(rv.undo_stack),
                                      'progress': tagging.state(rv.out)})
            m = re.fullmatch(r'/media/([a-z0-9-]+\.mp4)', unquote(self.path))
            f = m and os.path.join(rv.out, 'proxies', m.group(1))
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
                d = json.loads(body or b'{}'); done = {}
                if self.path == '/change':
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


def main(a):
    if not a or a[0].startswith('-'):
        sys.exit(__doc__)
    src = os.path.abspath(a[0]); rest = a[1:]; port = 8765
    no_tag, no_open = '--no-tag' in rest, '--no-open' in rest
    rest = [x for x in rest if x not in ('--no-tag', '--no-open')]
    if '--port' in rest:
        i = rest.index('--port'); port = int(rest[i + 1]); del rest[i:i + 2]
    out = os.path.join(hrstate.HOME, 'review', f'{hrstate.slug(os.path.basename(src))}-{hashlib.sha1(src.encode()).hexdigest()[:6]}')
    if not no_tag and not os.path.isdir(src):
        sys.exit(f'review: no folder at {src} (is the drive connected?)')
    if no_tag and not os.path.isdir(out):
        sys.exit('review: nothing to open, this folder has not been processed yet')
    os.makedirs(os.path.join(out, 'proxies'), exist_ok=True)
    try:
        srv = ThreadingHTTPServer(('127.0.0.1', port), BaseHTTPRequestHandler)
    except OSError:
        srv = ThreadingHTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler)     # port taken, e.g. another review
    srv.daemon_threads = True; port = srv.server_address[1]
    if not no_tag and os.path.exists(os.path.join(out, 'progress.json')):
        os.remove(os.path.join(out, 'progress.json'))                           # don't show the last run's
    tagging = Tagging(None if no_tag else [src, *rest], out)
    srv.RequestHandlerClass = handler(Review(out), tagging, port, os.path.basename(src))
    url = f'http://127.0.0.1:{port}/'; print(f'Review page: {url}\nChoices are saved in {out}\nCtrl-C to stop.', flush=True)
    if not no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if tagging.p and tagging.p.poll() is None:
            tagging.p.terminate()


if __name__ == '__main__':
    main(sys.argv[1:])
