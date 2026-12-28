"""Tag every clip in a folder with a video model: is the player in it, are they involved, what happens and when.

The model sees at most a few hundred tokens per frame, so 4K files only make the upload slow. Each clip becomes a
small proxy (1280 px, at most 30 fps, H.264, audio kept) that travels inside the request itself: no file upload to
wait for and nothing stored at Google's end to clean up. Files longer than --chunk seconds are cut into
overlapping chunks, and times are always reported in seconds of the ORIGINAL file.

Usage: python3 tag.py CLIPS_DIR|FILE... --player "TEXT"|--setup FILE [--out DIR] [--model gemini-3.8-flash] [--fps 5]
         [--detail high|low] [--min-confidence 0.7] [--chunk 40] [--jobs 8] [--keep DIR] [--tagger gemini|none] [--dry]
  --player   number, kit, position, anything distinctive
  --setup    setup.json from the review page's first screen (setup.py): who, uniform and which plays
  --detail   high = 280 tokens per frame (reads shirt numbers better), low = 70 (about a quarter of the cost)
  --keep     save the proxies in DIR (review.py plays them); a proxy already there is reused
  --tagger   none = no model: only makes the small copies, so tagging later starts at once. review.py doesn't offer
             these clips for judging. A new model is one more function in TAGGERS
  --dry      make the proxies and report sizes; send nothing
The gemini tagger needs GEMINI_API_KEY in the environment.

Writes <out>/tags.json and tags.csv (default: next to the clips) after every clip, so a stopped run resumes and
only failed, new or changed clips are sent again. progress.json beside them says how far the run is. A person's
choices belong in review.json (review.py), which this script never writes, so tagging again can't undo them."""
import argparse, base64, csv, hashlib, json, math, os, random, shutil, sys, tempfile, threading, time
import urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cameras, decode, hrstate, setup

API = os.environ.get('GEMINI_API_BASE', 'https://generativelanguage.googleapis.com/v1beta')
OVERLAP = 5                     # seconds shared by neighbouring chunks, so a play on the cut is seen whole once
MAX_BYTES = 14_000_000          # base64 adds a third; keeps a request under the 20 MB the video docs advise
PROXY_FPS = 30                  # smooth enough to judge a play by eye; the model samples --fps of it
FIELDS = ['clip', 'decision', 'visible', 'involved', 'action', 'who', 'team', 'number', 'start', 'end', 'confidence', 'sure', 'evidence']

RESULTS = ['goal', 'on target', 'off target', 'chance created', 'ball won', 'ball kept', 'danger cleared', 'ball lost', 'unclear']
SCHEMA = {'type': 'object', 'required': ['visible', 'moments'], 'properties': {
    'visible': {'type': 'boolean', 'description': 'the described player or team can be seen at any point'},
    'moments': {'type': 'array', 'description': 'the requested plays, in time order; empty if none',
                'items': {'type': 'object',
                          'required': ['involved', 'action', 'team', 'number', 'start', 'end', 'confidence', 'sure', 'result', 'key', 'quality', 'others', 'evidence'], 'properties': {
        'involved': {'type': 'string', 'enum': ['yes', 'no', 'unsure']},
        'action': {'type': 'string', 'enum': setup.PLAYS},
        'team': {'type': 'string', 'enum': ['ours', 'opponents', 'unsure'], 'description': 'the side that makes the play'},
        'number': {'type': 'string', 'description': 'shirt number of whoever makes the play, empty if you cannot read it'},
        'start': {'type': 'number', 'description': 'seconds from the start of this video'},
        'end': {'type': 'number', 'description': 'seconds from the start of this video'},
        'assist_start': {'type': 'number', 'description': 'goals only: when the assisting player starts the pass, if it is in this video'},
        'in_net': {'type': 'number', 'description': 'goals only: when the ball is first seen in the net'},
        'scorer_back': {'type': 'number', 'description': 'goals only: when the scorer is first clearly seen again after that, celebrating'},
        'confidence': {'type': 'number', 'description': '0 to 1: that this is the described player or team doing this'},
        'sure': {'type': 'number', 'description': '0 to 1: that this kind of play really happens, whoever makes it'},
        'result': {'type': 'string', 'enum': RESULTS, 'description': 'how the play ended'},
        'key': {'type': 'number', 'description': 'the instant that matters most: the shot, the save, the tackle, the pass being struck'},
        'quality': {'type': 'integer', 'description': '1 routine, 2 decent, 3 good, 4 very good, 5 one of the best plays of a game'},
        'others': {'type': 'array', 'description': 'teammates who helped make the play', 'items': {'type': 'object', 'required': ['role', 'number'], 'properties': {
            'role': {'type': 'string', 'enum': ['passer', 'shooter', 'dribbler', 'defender', 'goalkeeper', 'other']},
            'number': {'type': 'string', 'description': 'shirt number, empty if you cannot read it'}}}},
        'evidence': {'type': 'string', 'description': 'what identifies the player or team, and the action, one sentence'}}}}}}

PROMPT = "This is {dur:.1f} seconds of a soccer game. "


def spans(dur, chunk):
    """[(start, length)] covering the file; a clip up to chunk + OVERLAP long stays whole."""
    if dur <= chunk + OVERLAP:
        return [(0.0, dur)]
    n = math.ceil((dur - OVERLAP) / (chunk - OVERLAP))
    return [(i * (chunk - OVERLAP), min(chunk, dur - i * (chunk - OVERLAP))) for i in range(n)]


def encoder():
    if decode.hwaccel():
        return ['-c:v', 'h264_videotoolbox', '-b:v', '2M', '-maxrate', '2.5M', '-bufsize', '5M']
    return ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '25', '-maxrate', '2.5M', '-bufsize', '5M']


def make_proxy(path, t0, dur, fps, out):
    rate = f'fps={PROXY_FPS},' if fps > PROXY_FPS + 1 else ''
    part = out + '.part'
    decode.run(['-ss', f'{t0:.3f}', '-t', f'{dur:.3f}', '-i', path, '-map', '0:v:0', '-map', '0:a:0?',
                '-vf', f"{rate}scale='if(gte(iw,ih),1280,-2)':'if(gte(iw,ih),-2,1280)',format=yuv420p",
                *encoder(), '-g', '15', '-c:a', 'aac', '-ac', '1', '-b:a', '48k', '-movflags', '+faststart', '-f', 'mp4', part])
    os.replace(part, out)


def video_part(proxy, fps):
    if os.path.getsize(proxy) > MAX_BYTES:
        raise RuntimeError(f'proxy is {os.path.getsize(proxy) / 1e6:.0f} MB, too big for one request: use a smaller --chunk')
    return {'inlineData': {'mimeType': 'video/mp4', 'data': base64.b64encode(open(proxy, 'rb').read()).decode()},
            'videoMetadata': {'fps': fps}}


def ask_gemini(parts, schema, o):
    """→ (answer following schema, tokens). Retries when the service is busy."""
    body = {'contents': [{'parts': parts}],
            'generationConfig': {'mediaResolution': f'MEDIA_RESOLUTION_{o.detail.upper()}',
                                 'responseFormat': {'text': {'mimeType': 'APPLICATION_JSON', 'schema': schema}}}}
    req = urllib.request.Request(f'{API}/models/{o.model}:generateContent', json.dumps(body).encode(),
                                 {'Content-Type': 'application/json', 'x-goog-api-key': o.key})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                d = json.load(r)
            break
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors='replace')[:300]
            if e.code not in (429, 500, 502, 503, 504) or attempt == 5:
                raise RuntimeError(f'Gemini answered {e.code}: {msg}')
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == 5:
                raise RuntimeError(f'could not reach Gemini: {e}')
        time.sleep(min(60, 2 ** (attempt + 1)) * random.uniform(0.7, 1.3))
    parts = ((d.get('candidates') or [{}])[0].get('content') or {}).get('parts') or []
    text = ''.join(p.get('text', '') for p in parts if not p.get('thought'))
    if not text:
        raise RuntimeError(f'Gemini gave no answer: {json.dumps(d)[:300]}')
    return json.loads(text), (d.get('usageMetadata') or {}).get('totalTokenCount', 0)


def gemini(proxy, dur, o):
    """→ (visible, moments, tokens). Every tagger has this signature; moments follow SCHEMA."""
    a, tokens = ask_gemini([video_part(proxy, o.fps), {'text': PROMPT.format(dur=dur) + o.ask}], SCHEMA, o)
    return bool(a['visible']), a['moments'], tokens


def no_model(proxy, dur, o):
    return True, [{'involved': 'unsure', 'action': 'other', 'start': 0, 'end': dur, 'confidence': 0, 'evidence': ''}], 0


TAGGERS = {'gemini': gemini, 'none': no_model}


def decide(visible, m, cutoff, plays):
    if not visible or m['involved'] == 'no' or m.get('team') == 'opponents' or m['action'] not in plays:
        return 'drop'
    return 'keep' if m['involved'] == 'yes' and m['confidence'] >= cutoff else 'review'


def who(visible, m, cutoff):
    """Is this the described player? player, maybe or other, whatever kind of play it is."""
    if not visible or m['involved'] == 'no' or m.get('team') == 'opponents':
        return 'other'
    return 'player' if m['involved'] == 'yes' and m['confidence'] >= cutoff else 'maybe'


GOAL_EDGES = ('assist_start', 'in_net', 'scorer_back')
JOY_S = 2.0                     # how much of a celebration a goal keeps: a brief beat before the next one


def whole_goal(g, moments):
    """From the assist to a brief look at the celebration, also when the model listed those as plays of their own."""
    for m in moments:
        if m.get('team') == g.get('team'):
            if m['action'] == 'assist' and m['start'] <= g['start'] <= m['end'] + 5:
                g['assist_start'] = min(m['start'], g.get('assist_start', m['start']))
            if m['action'] == 'celebration' and g['start'] <= m['start'] <= g['end'] + 10:
                g['scorer_back'] = min(m['start'], g.get('scorer_back', m['start']))
    g['start'] = min(g['start'], g.get('assist_start', g['start']))
    seen = [g[k] for k in ('in_net', 'scorer_back') if g.get(k, -1) >= g['start']]
    if seen:                    # in view again: hold for JOY_S. Ball in the net but no scorer yet: a little longer
        g['end'] = max(seen) + JOY_S * (1 if 'scorer_back' in g else 2)


def combine(parts, dur, cutoff, plays=setup.PLAYS):
    """One record per file from its chunks' answers. A play seen by two chunks is kept once (surer answer)."""
    moments = []
    for t0, length, visible, found, _ in parts:
        for m in found:
            s = min(max(0.0, float(m['start'])), length); e = min(max(s, float(m['end'])), length)
            m = {**m, 'start': round(t0 + s, 2), 'end': round(min(dur, t0 + e), 2)}
            if m.get('key') is not None:
                m['key'] = round(min(m['end'], max(m['start'], t0 + float(m['key']))), 2)
            for k in GOAL_EDGES:
                v = m.pop(k, None)
                if v is not None and m['action'] == 'goal':
                    m[k] = round(t0 + min(max(0.0, float(v)), length), 2)
            m['decision'] = decide(visible, m, cutoff, plays); m['who'] = who(visible, m, cutoff)
            twin = next((x for x in moments if min(x['end'], m['end']) - max(x['start'], m['start'])
                         > 0.5 * min(x['end'] - x['start'], m['end'] - m['start'])
                         and x['action'] == m['action']), None)
            if twin is None:
                moments.append(m)
            else:
                best = m if (m['confidence'], m.get('sure', 0)) > (twin['confidence'], twin.get('sure', 0)) else twin
                if m['action'] == 'goal':            # one chunk can hold the assist, the next the celebration
                    best = {**twin, **m, **best, 'start': min(twin['start'], m['start']), 'end': max(twin['end'], m['end'])}
                moments[moments.index(twin)] = best
    for g in moments:
        if g['action'] == 'goal':
            whole_goal(g, moments); g['end'] = round(min(dur, max(g['end'], g['start'] + 0.5)), 2)
    moments.sort(key=lambda m: m['start'])
    visible = any(p[2] for p in parts)
    rank = {'keep': 2, 'review': 1, 'drop': 0}
    best = max(moments, key=lambda m: (rank[m['decision']], m['confidence']), default=None)
    if best is None:            # seen but doing nothing, or not seen at all
        best = {'involved': 'no', 'action': None, 'start': None, 'end': None, 'confidence': None, 'evidence': '',
                'decision': 'drop'}
    return {'visible': visible, **best, 'moments': moments}


def save(out, tags):
    hrstate._write(os.path.join(out, 'tags.json'), dict(sorted(tags.items())))
    with open(os.path.join(out, 'tags.csv'), 'w', newline='') as f:
        w = csv.DictWriter(f, FIELDS, extrasaction='ignore'); w.writeheader()
        for c, t in sorted(tags.items()):
            for m in t.get('moments') or [t]:
                w.writerow({'visible': t.get('visible'), **m, 'clip': c,
                            'decision': t['decision'] if m is t or len(t['moments']) == 1 else m['decision']})


def main():
    p = argparse.ArgumentParser(usage=__doc__.split('Usage: ')[1])
    p.add_argument('src', nargs='+'); p.add_argument('--player', default=''); p.add_argument('--setup'); p.add_argument('--out')
    p.add_argument('--model', default='gemini-3.8-flash'); p.add_argument('--fps', type=float, default=5)
    p.add_argument('--detail', choices=['high', 'low'], default='high')
    p.add_argument('--min-confidence', type=float, default=0.7)
    p.add_argument('--chunk', type=float, default=40); p.add_argument('--jobs', type=int, default=8)
    p.add_argument('--keep'); p.add_argument('--tagger', choices=list(TAGGERS), default='gemini')
    p.add_argument('--dry', action='store_true')
    o = p.parse_args(); o.key = os.environ.get('GEMINI_API_KEY', '')
    s = hrstate._read(o.setup, None) if o.setup else None
    if o.setup and not s:
        sys.exit(f'tag: cannot read {o.setup}')
    s = s or {'kind': 'player', 'shirt': '', 'plays': setup.PLAYS, 'other': o.player}
    o.ask = setup.describe(s)
    if o.tagger == 'gemini' and not o.dry and not (o.key and (o.player or o.setup)):
        sys.exit('tag: set GEMINI_API_KEY and give --player "number, kit, position…" or --setup FILE (or use --dry)')
    if o.chunk <= OVERLAP or not 0 < o.fps <= 24:
        sys.exit(f'tag: --chunk must be over {OVERLAP} s and --fps between 0 and 24')
    files = cameras.files_in(o.src)
    if not files:
        sys.exit('tag: no video files there')
    names = [os.path.basename(f) for f in files]
    if len(set(names)) < len(names):
        sys.exit('tag: two clips share a name; tag their folders separately')
    out = o.out or os.path.dirname(os.path.abspath(files[0])); os.makedirs(out, exist_ok=True)
    tags = hrstate._read(os.path.join(out, 'tags.json'), {})
    setting = hashlib.sha1(json.dumps([o.tagger, o.ask, o.model, o.fps, o.detail, o.min_confidence, o.chunk]).encode()).hexdigest()[:12]

    def stamp(f):
        x = os.stat(f); return [x.st_size, int(x.st_mtime), setting]
    todo = [f for f in files if o.dry or tags.get(os.path.basename(f), {}).get('stamp') != stamp(f)]
    tmp = tempfile.mkdtemp(prefix='hrtag_'); gate = threading.Semaphore(3)      # 3 encodes at once, many requests
    sent = {'bytes': 0, 'tokens': 0}; lock = threading.Lock(); t_start = time.time()

    stages = {os.path.basename(f): {'stage': 'waiting' if f in todo else 'done'} for f in files}

    def progress(f=None, running=True, **kw):
        """progress.json: every clip's stage (waiting, shrinking, tagging, done, failed) and the totals so far."""
        if o.dry:
            return
        with lock:
            if f:
                stages[os.path.basename(f)].update(kw, at=round(time.time(), 1))
            hrstate._write(os.path.join(out, 'progress.json'), {
                'running': running, 'tagger': o.tagger, 'model': o.model if o.tagger == 'gemini' else None,
                'started': round(t_start, 1), 'now': round(time.time(), 1), 'fresh': len(todo), 'clips': stages,
                'bytes': sent['bytes'], 'tokens': sent['tokens']})

    def chunk(f, i, t0, length):
        s = os.stat(f); key = hashlib.sha1(f'{os.path.abspath(f)} {s.st_size} {s.st_mtime_ns} {t0} {length}'.encode()).hexdigest()[:10]
        proxy = os.path.join(o.keep or tmp, f'{hrstate.slug(os.path.splitext(os.path.basename(f))[0])}-{key}.mp4')
        try:
            if not os.path.exists(proxy):
                with gate:
                    progress(f, stage='shrinking')
                    make_proxy(f, t0, length, sigs[f]['fps'] or 0, proxy)
            with lock:
                sent['bytes'] += os.path.getsize(proxy)
            if o.dry:
                return t0, length, False, [], None
            progress(f, stage='tagging')
            visible, moments, tokens = TAGGERS[o.tagger](proxy, length, o)
            with lock:
                sent['tokens'] += tokens
            return t0, length, visible, moments, os.path.basename(proxy)
        finally:
            if not o.keep and os.path.exists(proxy):
                os.remove(proxy)

    if o.keep:
        os.makedirs(o.keep, exist_ok=True)
    failed = []; progress()
    try:
        with ThreadPoolExecutor(8) as ex:
            sigs = dict(zip(todo, ex.map(cameras.signature, todo)))
        durs = {f: s['duration'] for f, s in sigs.items()}
        with ThreadPoolExecutor(max(1, o.jobs)) as ex:
            jobs, parts = {}, {f: [] for f in todo}
            for f in todo:
                if not durs[f]:
                    failed.append((f, 'not a readable video')); progress(f, stage='failed', error='Not a readable video'); continue
                for i, (t0, length) in enumerate(spans(durs[f], o.chunk)):
                    jobs[ex.submit(chunk, f, i, t0, length)] = f
            left = {f: sum(1 for x in jobs.values() if x == f) for f in todo}; bad = set()
            for j in as_completed(jobs):
                f = jobs[j]; left[f] -= 1; name = os.path.basename(f)
                try:
                    parts[f].append(j.result())
                except Exception as e:
                    if f not in bad:
                        bad.add(f); failed.append((f, str(e))); progress(f, stage='failed', error=str(e)[:300])
                if left[f] or f in bad or o.dry:
                    continue
                ordered = sorted(parts[f], key=lambda x: x[0])
                tags[name] = {**combine(ordered, durs[f], o.min_confidence, s['plays']), 'path': os.path.abspath(f), 'tagger': o.tagger,
                              'duration': round(durs[f], 3), 'recorded': sigs[f]['recorded'], 'stamp': stamp(f)}
                if o.keep:
                    tags[name]['proxies'] = [{'file': p[4], 'at': p[0], 'length': round(p[1], 3)} for p in ordered]
                save(out, tags); progress(f, stage='done')
                print(f"  {name}: {tags[name]['decision']} {tags[name]['action'] or ''}", flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True); progress(running=False)
    size = sum(os.path.getsize(f) for f in todo)
    print(f"{len(todo)} clips ({len(files) - len(todo)} already tagged): {size / 1e6:.0f} MB of footage → "
          f"{sent['bytes'] / 1e6:.1f} MB {'to send' if o.dry else 'of small copies, nothing sent' if o.tagger == 'none' else 'sent'}, {time.time() - t_start:.0f} s"
          + (f", {sent['tokens']:,} tokens" if sent['tokens'] else ''))
    if not o.dry:
        n = {d: sum(1 for x in names if tags.get(x, {}).get('decision') == d) for d in ('keep', 'review', 'drop')}
        print(f"keep {n['keep']}, review {n['review']}, drop {n['drop']} → {os.path.join(out, 'tags.json')}")
    if failed:
        sys.exit('FAILED (run again to retry these):\n  ' + '\n  '.join(f'{os.path.basename(f)}: {e}' for f, e in failed))


if __name__ == '__main__':
    main()
