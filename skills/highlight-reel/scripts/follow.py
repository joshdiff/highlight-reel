"""Vertical framing that follows the play: where the ball and the player are, turned into Inspector keyframes.

Usage: python3 follow.py PACKAGE.json [--fps 5] [--model gemini-3.8-flash] [--detail medium|high] [--dry]
                         [--who CLIP="TEXT"] [--strike CLIP=SECONDS]
  PACKAGE.json  from moments.py; its vertical timeline is rewritten with the framing, and resolve_put.py then uses it
  --who         who to follow in that clip, when it followed the wrong one: "number 14, blonde ponytail, not number 20"
  --strike      when the ball is struck, in seconds of the clip, when the frame leaves the player too early or late

Gemini gets still pictures of each piece (--fps a second, twice as many around the strike) and points at the ball and at the player.
The frame shows the player up to the strike, then the ball until it is in the net, then goes back to the player at a calm speed (or stays on
the net when there is no time for that). vcam.py turns
those points into a calm operator's movement and as few keyframes as possible, which stay editable in Resolve.
Prints how often player and ball are inside the frame when they should be and when the ball wasn't seen, and writes <package> framing/<n>.jpg: LOOK at every one,
because a wrong point gives a wrong frame. A piece it couldn't follow stays a centred crop and is listed.
Points are kept in $HR_HOME/library/framing/, so doing a package again sends nothing. Needs GEMINI_API_KEY and the originals."""
import argparse, base64, glob, hashlib, json, os, shutil, statistics, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decode, goals_timeline, hrstate, tag, vcam
import timeline_export as te

CACHE = os.path.join(hrstate.LIB, 'framing')
BATCH = 20
BACK_S = 0.8                                     # the swing from the net back to the scorer takes at least this
EARLY = 0.45                                     # before the strike: at most this much of the picture a second, by setting off sooner
PAN = 0.3                                        # and goes no faster than this much of the picture a second
TOKENS = {'medium': 1200, 'high': 2200}          # measured per picture, answer included
AFTER_S = 0.5                                    # hold on the net
SCHEMA = {'type': 'array', 'items': {'type': 'object', 'required': ['picture'], 'properties': {
    'picture': {'type': 'integer'},
    'ball': {'type': 'array', 'items': {'type': 'integer'}, 'description': '[y, x] of the centre of the ball, 0 to 1000; leave out if you cannot see it'},
    'player': {'type': 'array', 'items': {'type': 'integer'}, 'description': '[ymin, xmin, ymax, xmax] of the whole body of the player described, 0 to 1000; leave out if not in view'}}}}
WHO = {'goal': 'the one whose foot or head sends the ball into the net, not a team mate or opponent running alongside: follow that same player before and after the shot', 'save': 'the goalkeeper who makes the save',
       'keeper claim': 'the goalkeeper who takes the ball'}


def times(r, fps):
    """Sample times of a piece: fps a second, twice that from a second before each strike until the ball is in."""
    out = set(); t = 0.0
    while r['start'] + t < r['end'] - 0.05:
        x = r['start'] + t; near = any(b['key'] is not None and b['key'] - 1 <= x <= (b['net'] or b['key'] + 1) + 0.3 for b in r['beats'])
        out.add(round(x, 3)); t += 1 / fps / (2 if near else 1)
    return sorted(out)


def points(r, o):
    """[{t, ball, player}] in the picture's 0 to 1 coordinates, and the tokens used."""
    ts = times(r, o.fps); tmp = tempfile.mkdtemp(prefix='hrfollow_')
    beat = next((b for b in r['beats']), {'type': 'play', 'key': None, 'number': ''})
    look = beat.get('look') or (f"number {beat['number']}" if beat['number'] else '')
    who = beat.get('who') or WHO.get(beat['type'], 'the one who makes the play with the ball') + (f'. What to look for: {look}' if look else '') + (
        f". Number {beat['helper']} makes the pass before it and is not the one to follow" if beat.get('helper') else '')
    try:
        def still(i):
            f = os.path.join(tmp, f'{i:04d}.jpg')
            decode.run(['-ss', f'{ts[i]:.3f}', '-i', r['path'], '-frames:v', '1', '-vf', 'scale=1280:-2', '-pix_fmt', 'yuvj420p', '-q:v', '3', '-strict', 'unofficial', f])
            return base64.b64encode(open(f, 'rb').read()).decode()
        with ThreadPoolExecutor(4) as ex:
            stills = list(ex.map(still, range(len(ts))))

        def ask(a):
            some = range(a, min(a + BATCH, len(ts))); parts = []
            for i in some:
                when = '' if beat['key'] is None else f", {abs(ts[i] - beat['key']):.1f} s {'before' if ts[i] < beat['key'] else 'after'} the {'shot' if beat['type'] == 'goal' else 'play'}"
                parts += [{'text': f'Picture {i}{when}:'}, {'inlineData': {'mimeType': 'image/jpeg', 'data': stills[i]}}]
            return tag.ask_gemini([*parts, {'text': f'These are moments of one soccer play ({beat["type"]}), in order. The player to follow is {who}. '
                                   'For every picture give the ball and that player. Use the pictures before and after to tell the ball from white boots, socks, lines and spare balls. '
                                   'Leave out what you cannot see. Never guess a position, and never give another player because the right one is hidden.'}], SCHEMA, o)
        with ThreadPoolExecutor(4) as ex:
            answers = list(ex.map(ask, range(0, len(ts), BATCH)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    seen = {x['picture']: x for a, _ in answers for x in a}; out = []
    for i, t in enumerate(ts):
        x = seen.get(i, {}); b, p = x.get('ball') or [], x.get('player') or []
        out.append({'t': t, 'ball': [b[1] / 1000, b[0] / 1000] if len(b) == 2 else None,
                    'player': [p[1] / 1000, p[0] / 1000, p[3] / 1000, p[2] / 1000] if len(p) == 4 and p[3] > p[1] and p[2] > p[0] else None})
    return out, sum(n for _, n in answers)


def clean(track, value, limit=0.12, around=None):
    """{t: value} without points far from what their neighbours say (two each side, or all within `around` seconds). Steady movement, however fast, passes."""
    rows = [(x['t'], value(x)) for x in track if value(x) is not None]; out = {}
    for i, (t, v) in enumerate(rows):
        near = [w for s, w in rows if abs(s - t) <= around] if around else [w for _, w in rows[max(0, i - 2):i + 3]]
        if len(near) < 3 or abs(v - statistics.median(near)) <= limit:
            out[t] = v
    return out


def back(x, seen, a, b, half):
    """From the net (at x) back to the player between a and b: [(t, x)] and when the frame is on the player, None if it stays on the net.
    The player's own positions are smoothed, so one wrong point can't pull the frame."""
    seen = [(t, v) for t, v in seen if a < t <= b]; seen = [(t, statistics.median(w for s, w in seen if abs(s - t) <= 0.5)) for t, _ in seen]
    if not seen:
        return [(b, x)], None
    land = a if abs(seen[0][1] - x) < 0.6 * half else next((t for t, v in seen if t - a >= max(BACK_S, abs(v - x) / PAN) and b - t >= 0.5), None)
    if land is None:
        return [(b, x)], None
    out = []; to = next(v for t, v in seen if t >= land); n = round((land - a) * 10)
    for i in range(1, n):                        # ease out of the net and into the player
        u = i / n; out.append((a + (land - a) * u, x + (to - x) * u * u * (3 - 2 * u)))
    last, at = (land, to) if n else (a, x)
    for t, v in seen:
        if t >= land:
            v = min(max(v, at - PAN * (t - last)), at + PAN * (t - last)); out.append((t, v)); last, at = t, v
    return out, land


def ahead(look, key):
    """The path up to the strike, slowed down from its end: the frame sets off early enough to be on the player when it counts."""
    before = [k for k in look if key is None or k[0] <= key + 0.05]
    if len(before) < 2:
        return look
    out = [before[-1]]
    for (t, x), (t2, _) in zip(before[-2::-1], before[:0:-1]):
        n = max(1, round((t2 - t) / 0.1)); last = out[-1][1]; far = EARLY * (t2 - t); to = min(max(x, last - far), last + far)
        out += [(t2 - (t2 - t) * i / n, last + (to - last) * i / n) for i in range(1, n + 1)]
    return out[::-1] + look[len(before):]


def between(ball, beats):
    """Where the ball was while nobody saw it in flight: on a straight line between the points on either side."""
    ts = sorted(ball); out = dict(ball)
    for a, b in zip(ts, ts[1:]):
        if b - a > 0.11 and any(k['key'] - 0.1 <= a and b <= landed(k) + AFTER_S for k in beats):
            n = round((b - a) / 0.05); out.update({round(a + (b - a) * i / n, 3): ball[a] + (ball[b] - ball[a]) * i / n for i in range(1, n)})
    return out


def landed(b):
    """When the ball is in the net or the play is over; a guess when nobody saw it."""
    return b['net'] or b['key'] + (1.5 if b['type'] in ('goal', 'shot', 'pass', 'cross') else 0.3)


def aim(r, track, half):
    """Where the frame should look: [(t, x)], x 0 to 1 across the picture, and [(from, until, on the player again)] of each shot.
    half = half the frame's width in the same units."""
    ball = clean(track, lambda x: x['ball'] and x['ball'][0]); mid = clean(track, lambda x: x['player'] and (x['player'][0] + x['player'][2]) / 2, 0.15, 0.6)
    box = {x['t']: x['player'] for x in track if x['player'] and x['t'] in mid}; out = []
    beats = sorted((b for b in r['beats'] if b['key'] is not None), key=lambda b: b['key']); shots = []
    ball = between(ball, beats)
    for x in sorted(track + [{'t': t} for t in ball if t not in {x['t'] for x in track}], key=lambda x: x['t']):
        t = x['t']; b, p = ball.get(t), mid.get(t); shot = next((k for k in reversed(beats) if t > k['key'] + 0.05), None)
        until = shot and landed(shot) + AFTER_S
        if shot and t <= until:
            v = b if b is not None else None     # in flight: the ball; unseen = move on to where it is seen next
        elif shot:
            if not shots or shots[-1][0] != shot['key']:
                end = next((k['key'] for k in beats if k['key'] > shot['key']), r['end'])
                way, on = back(out[-1][1] if out else 0.5, sorted(mid.items()), until, end, half); shots.append((shot['key'], until, on)); out += way
            continue
        elif p is None:
            v = b
        elif b is None:
            v = p
        else:                                    # player and ball together when both fit, else the player
            v = (p + b) / 2 if abs(p - b) < 1.3 * half else p + (half * 0.35 if b > p else -half * 0.35)
            left, right = box[t][0] - 0.12 * half, box[t][2] + 0.12 * half
            if right - left < 2 * half:
                v = min(max(v, right - half), left + half)       # the whole body, with some air
        if v is not None:
            out.append((t, min(1.0, max(0.0, v))))
    shots += [(k['key'], landed(k) + AFTER_S, landed(k) + AFTER_S) for k in beats if k['key'] not in [x[0] for x in shots]]    # cut, or followed by the next one, before it was over
    return ahead(out, beats[0]['key'] if beats else None), sorted(shots)


def frame(r, track):
    """→ (Inspector keyframes, share of samples with the right thing in frame, what to check)."""
    W, H, _ = vcam.probe(r['path']); half = H * 9 / 16 / W / 2; look, shots = aim(r, track, half)
    if W / H <= 9 / 16 + 0.05:
        return [], 1.0, []                       # already vertical
    if len(look) < max(3, 0.35 * len(track)):
        return None, 0.0, ['too few points seen']
    d = tempfile.mkdtemp(prefix='hrframe_')
    try:
        spec = os.path.join(d, 's.json')
        json.dump({'src': r['path'], 'in': r['start'], 'out_t': r['end'], 'aspect': '9:16', 'keys': [{'t': t, 'x': x * 100} for t, x in look]}, open(spec, 'w'))
        pl = vcam.plan(spec)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    at = lambda t: pl['wins'][min(len(pl['wins']) - 1, max(0, round((t - pl['t0']) * pl['fps'])))]
    r['_centre'] = {x['t']: at(x['t'])[0] / W for x in track}; ok = n = 0; missed, unseen = [], []
    for x in track:                              # against what was seen, not against the smoothed path
        t = x['t']; s = next((s for s in reversed(shots) if s[0] < t), None); flight = s and t <= s[1]
        if s and not flight and (s[2] is None or t < s[2]):
            continue                             # on the net, or on the way back
        seen = x['ball'] and x['ball'][0] if flight else x['player'] and (x['player'][0] + x['player'][2]) / 2
        if seen is None:
            if flight:
                unseen.append(f'{t:.1f}')
            continue
        n += 1
        if abs(seen - r['_centre'][t]) <= half * 0.95:
            ok += 1
        else:
            missed.append(f'{t:.1f}')
    notes = [f"out of frame at {', '.join(missed)} s"] * bool(missed) + [f"ball not seen at {', '.join(unseen)} s"] * bool(unseen)
    notes += ['stays where the ball ended up: no time to go back to the player, or not seen again' for s in shots if s[2] is None]
    return vcam.resolve_keys(pl, tol_px=12), ok / max(n, 1), notes


def sheet(r, track, keys, f):
    """What the vertical frame shows, about 5 a second, for a person to check."""
    W, H, _ = vcam.probe(r['path']); cw = H * 9 / 16; tmp = tempfile.mkdtemp(prefix='hrsheet_')
    try:
        for i, x in enumerate(track):
            left = min(max(r['_centre'][x['t']] * W - cw / 2, 0), W - cw)
            decode.run(['-ss', f"{x['t']:.3f}", '-i', r['path'], '-frames:v', '1', '-vf', f'crop={int(cw)}:{H}:{int(left)}:0,scale=162:288', '-pix_fmt', 'yuvj420p',
                        '-strict', 'unofficial', os.path.join(tmp, f'{i:04d}.jpg')])
        decode.run(['-framerate', '1', '-i', os.path.join(tmp, '%04d.jpg'), '-vf', f'tile=10x{-(-len(track) // 10)}', '-frames:v', '1', '-strict', 'unofficial', f], hw=False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(usage=__doc__.split('Usage: ')[1])
    ap.add_argument('package'); ap.add_argument('--fps', type=float, default=5); ap.add_argument('--model', default='gemini-3.8-flash')
    ap.add_argument('--detail', choices=['medium', 'high'], default='medium'); ap.add_argument('--dry', action='store_true')
    ap.add_argument('--who', action='append', default=[]); ap.add_argument('--strike', action='append', default=[])
    o = ap.parse_args(); o.key = os.environ.get('GEMINI_API_KEY', ''); d = hrstate._read(o.package, None)
    name = next((n for n in (d or {}).get('timelines', {}) if n.lower().endswith('vertical')), None)
    if not name:
        sys.exit('follow: that is not a package with a vertical timeline (moments.py)')

    for k, said in [('who', x) for x in o.who] + [('key', x) for x in o.strike]:      # kept in the package, so a later run knows it too
        clip, _, v = said.partition('='); hit = [b for r in d['rows'] if clip and clip in r['clip'] for b in r['beats']]
        if not hit or not v:
            sys.exit(f'follow: "{said}" should be CLIP=..., with a clip that is in this package')
        for b in hit:
            b[k] = v if k == 'who' else float(v)

    def cache(r):
        s = os.stat(r['path']); return os.path.join(CACHE, hashlib.sha1(json.dumps([r['path'], s.st_size, r['start'], r['end'], r['beats'], o.fps, o.detail, o.model]).encode()).hexdigest()[:16] + '.json')
    gone = [r['path'] for r in d['rows'] if not os.path.exists(r['path'])]
    if gone:
        sys.exit('follow: these originals are missing (is the drive connected?):\n  ' + '\n  '.join(gone))
    new = [r for r in d['rows'] if not os.path.exists(cache(r))]; n = sum(len(times(r, o.fps)) for r in new)
    print(f"{len(new)} of {len(d['rows'])} pieces to look at, {n} pictures, about {n * TOKENS[o.detail] / 1e6:.2f} million tokens")
    if o.dry:
        return
    if new and not o.key:
        sys.exit('follow: set GEMINI_API_KEY')
    used, failed = 0, []; sheets = o.package[:-5] + ' framing'; os.makedirs(sheets, exist_ok=True)
    for i, r in enumerate(d['rows'], 1):
        try:
            track = hrstate._read(cache(r), None)
            if track is None:
                track, tokens = points(r, o); used += tokens; hrstate._write(cache(r), track)
            r.pop('keys', None); keys, share, missed = frame(r, track)
            if keys is None:
                failed.append(f"{r['clip']} {r['mark']}: {missed[0]}"); continue
            if '_centre' in r:
                sheet(r, track, keys, os.path.join(sheets, f'{i:02d}.jpg'))
            r['keys'] = keys
            print(f"  {i:02d} {r['clip']} {r['mark']}: {len(keys)} keyframes, in frame {share:.0%}" + (f". Check: {'; '.join(missed)}" if missed else ''), flush=True)
        except Exception as e:
            failed.append(f"{r['clip']} {r['mark']}: {str(e)[:300]}")
        finally:
            r.pop('_centre', None)
    xml, _ = goals_timeline.build(d['rows'], name, '9:16'); open(d['timelines'][name], 'w', encoding='utf-8').write(xml); hrstate._write(o.package, d)
    print(f'{used:,} tokens → {d["timelines"][name]}\nLook at the pictures in {sheets}')
    if failed:
        sys.exit('STAYED CENTRED:\n  ' + '\n  '.join(failed))


if __name__ == '__main__':
    main()
