"""Second look: check the plays that matter most again, closer up, before a person sees them.

The first pass (tag.py) watches everything once at a small size and answers a dozen questions at the same time, so it
calls near misses goals and mixes up who passed and who scored. This asks one narrow question about one short stretch:
where did the ball end up, who struck it, who passed? It isn't told what the first pass said, so it can't just agree.
Then it cuts full-size pictures of those players out of the ORIGINAL file and asks only for the shirt number.

Usage: python3 closer.py REEL_DIR [--fps 12] [--model gemini-3.8-flash] [--jobs 6] [--only 3568,3669] [--redo] [--dry]
       python3 closer.py REEL_DIR --score      how often each pass agreed with your own answers; sends nothing
  REEL_DIR   the reel's folder in $HR_HOME/review/<game>/reels/ (review.py)
  --dry      list what would be checked and the estimated tokens; send nothing

Checked: every goal, our shots with no goal beside them (a missed goal hides there), and plays that are only "possibly"
the player. Writes REEL_DIR/closer.json, which the review page shows as "Second look". It never changes tags.json or
review.json: a play the person has already judged keeps their answer. Needs GEMINI_API_KEY and the originals."""
import argparse, base64, hashlib, json, os, shutil, sys, tempfile, threading
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decode, hrstate, tag

BEFORE, AFTER, LONGEST = 3.0, 5.0, 24.0         # seconds around the play; a longer stretch keeps its end, where the ball goes in
OUTCOMES = ['goal', 'saved', 'wide_or_over', 'hit_post', 'blocked', 'no_shot', 'unclear']
YNU = {'type': 'string', 'enum': ['yes', 'no', 'unsure']}
TIMES = ('pass_start', 'contact', 'in_net', 'scorer_back')
SCHEMA = {'type': 'object', 'required': ['outcome', 'proof', 'team', 'striker_is_player', 'passer_is_player', 'player_does', 'looks'], 'properties': {
    'proof': {'type': 'string', 'description': 'what you see that settles where the ball ended up, one sentence'},
    'outcome': {'type': 'string', 'enum': OUTCOMES, 'description': 'where the ball ended up after the last shot in this video'},
    'team': {'type': 'string', 'enum': ['ours', 'opponents', 'unsure'], 'description': 'the side that took that shot'},
    'pass_start': {'type': 'number', 'description': 'when the last pass before the shot is struck, if seen'},
    'contact': {'type': 'number', 'description': 'when the shot is struck (foot or head meets the ball), if seen'},
    'in_net': {'type': 'number', 'description': 'goals only: when the ball is first seen in the net'},
    'scorer_back': {'type': 'number', 'description': 'goals only: when the scorer is first clearly seen again after that'},
    'striker_is_player': {**YNU, 'description': 'is the one who took the shot the described player?'},
    'passer_is_player': {**YNU, 'description': 'is the one who made the last pass the described player?'},
    'player_does': {'type': 'string', 'description': 'what the described player does in this video, one sentence; empty if not seen'},
    'looks': {'type': 'array', 'description': 'up to 3 moments each for striker, passer and described player when the shirt number '
                                              'is largest and most square to the camera',
              'items': {'type': 'object', 'required': ['who', 't', 'box'], 'properties': {
                  'who': {'type': 'string', 'enum': ['striker', 'passer', 'player']}, 't': {'type': 'number'},
                  'box': {'type': 'array', 'items': {'type': 'integer'}, 'description': '[ymin, xmin, ymax, xmax] of that player, 0 to 1000'}}}}}}
NUMBERS = {'type': 'object', 'required': ['number', 'seen_in'], 'properties': {
    'number': {'type': 'string', 'description': 'the shirt number, digits only; empty unless you can read it'},
    'seen_in': {'type': 'integer', 'description': 'how many of the pictures show it clearly'}}}


def question(s, dur):
    kit = ', '.join(x for x in (s.get('shirt') and f"{s['shirt']} shirts", s.get('shorts') and f"{s['shorts']} shorts") if x)
    ask = [f'This is {dur:.1f} seconds of a soccer game.',
           f'"ours" is the side in {kit or "the described uniform"}.' + (f" The opponents wear {s['opponent']}." if s.get('opponent') else '')
           + (f" Our goalkeeper wears {s['keeper']}." if s.get('keeper') else '')
           + (f" The opponents' goalkeeper wears {s['their_keeper']}." if s.get('their_keeper') else '')]
    if s['kind'] == 'player':
        facts = [f"number {s['number']}" if s.get('number') else '', f"{s['sleeves']} undersleeves" if s.get('sleeves') else '',
                 *(f'{w}: {s[k]}' for k, w in (('hair', 'hair'), ('footwear', 'boots'), ('build', 'build')) if s.get(k)), s.get('other') or '']
        ask.append(f"The described player is on that side: {'; '.join(f for f in facts if f)}. Teammates look alike: answer \"unsure\" unless "
                   'the number or another feature settles it.')
    else:
        ask.append('There is no described player: answer "unsure" where asked about one and leave player_does empty.')
    ask.append('Follow the ball frame by frame. Most shots do not go in. Call it a goal only if you see the ball inside the net, or the shooting side '
               'celebrates or the game restarts from the centre. A net that moves is not proof: the ball can hit it from outside. '
               'Watch the ball as it crosses the line of the nearest post: in front of the post and then inside the net is a goal, behind the post is wide, '
               'even if you then see the ball through the netting. '
               'The one who passes and the one who shoots are different people: work out each separately. '
               'Give times in seconds from the start of this video, to a tenth, and leave out any you cannot see.')
    return '\n\n'.join(ask)


def candidates(plays):
    goals = [p for p in plays.values() if p['model_action'] == 'goal']
    beside = lambda p: any(g['clip'] == p['clip'] and min(g['end'], p['end']) - max(g['start'], p['start']) >= -3 for g in goals)
    return goals + [p for p in plays.values() if p['model_action'] not in ('goal', None) and p['tagger'] != 'none' and (
        p['model_action'] == 'shot' and p['team'] != 'opponents' and not beside(p) or p['who'] == 'maybe' and p['model'] != 'drop')]


def window(p):
    a = max(0.0, p['found'][0] - BEFORE); b = min(p['duration'], p['found'][1] + AFTER)
    return (max(a, b - LONGEST), b)


def pictures(p, a, looks, tmp):
    """Full-size cut-outs of each player from the original: a wide margin, because the box can be a little off."""
    out = {}
    for i, x in enumerate(looks):
        if len(x['box']) != 4 or len(out.get(x['who'], [])) >= 3:
            continue
        y0, x0, y1, x1 = (min(1000, max(0, v)) / 1000 for v in x['box'])
        if x1 <= x0 or y1 <= y0:
            continue
        w = min(1.0, max(0.10, (x1 - x0) * 2.5)); h = min(1.0, max(0.25, (y1 - y0) * 1.5))
        left, top = min(1 - w, max(0, (x0 + x1 - w) / 2)), min(1 - h, max(0, (y0 + y1 - h) / 2))
        t = min(max(0.0, a + float(x['t'])), p['duration'] - 0.1); f = os.path.join(tmp, f'{i}.jpg')
        decode.run(['-ss', f'{t:.3f}', '-i', p['path'], '-frames:v', '1', '-vf', f'crop=iw*{w:.4f}:ih*{h:.4f}:iw*{left:.4f}:ih*{top:.4f}',
                    '-pix_fmt', 'yuvj420p', '-q:v', '2', '-strict', 'unofficial', f])
        if os.path.exists(f):
            out.setdefault(x['who'], []).append(base64.b64encode(open(f, 'rb').read()).decode())
    return out


def look(p, s, o):
    a, b = window(p); tmp = tempfile.mkdtemp(prefix='hrclose_')
    try:
        clip = os.path.join(tmp, 'clip.mp4'); tag.make_proxy(p['path'], a, b - a, 60, clip)
        r, tokens = tag.ask_gemini([tag.video_part(clip, o.fps), {'text': question(s, b - a)}], SCHEMA, o)
        out = {k: r.get(k) for k in ('outcome', 'proof', 'team', 'striker_is_player', 'passer_is_player', 'player_does')}
        for k in TIMES:                          # back to seconds of the whole clip; a time outside the stretch is a mistake
            out[k] = round(a + r[k], 2) if isinstance(r.get(k), (int, float)) and 0 <= r[k] <= b - a + 0.2 else None
        if r['outcome'] != 'goal':
            out['in_net'] = out['scorer_back'] = None
        out['numbers'] = {}
        for who, jpgs in pictures(p, a, r['looks'], tmp).items():
            n, t = tag.ask_gemini([*({'inlineData': {'mimeType': 'image/jpeg', 'data': j}} for j in jpgs), {'text':
                'These pictures should show the same soccer player, in the middle, moments apart. Read that player\'s shirt number. '
                'Other players may be in view: ignore their numbers. Leave it empty if any digit is hidden or blurred. Never guess.'}], NUMBERS, o)
            tokens += t; digits = str(n['number']).strip()
            if n['seen_in'] and digits.isdigit() and len(digits) <= 2:
                out['numbers'][who] = digits
        return out, tokens
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def numbers(second, s):
    """The shirt numbers it read, without those that may be half of the player's: a 2 can be a half-hidden 22."""
    mine = str(s.get('number') or '')
    return {k: v for k, v in second['numbers'].items() if v == mine or v not in mine}


def reads(second, s):
    """(scorer's number, who the player is in this goal: 'scorer', 'assist' or None). A number that was read outranks an impression."""
    n = numbers(second, s); mine = str(s.get('number') or '')
    def is_player(who, said):
        return n[who] == mine if mine and who in n else said == 'yes'
    if s.get('kind') != 'player':
        return n.get('striker', ''), None
    role = 'scorer' if is_player('striker', second['striker_is_player']) else 'assist' if is_player('passer', second['passer_is_player']) else None
    return n.get('striker') or (mine if role == 'scorer' else ''), role


def score(rv):
    """Goals only: what each pass said against what the person answered."""
    rows = {'first': [0, 0], 'second': [0, 0]}; missed = {'first': [], 'second': []}; judged = 0; blind = 0
    for p in rv.plays().values():
        answer = 'goal' if p['action'] == 'goal' and (p['tag'] == 'right' or p['decision'] in ('approved', 'must')) else \
            'no' if p['tag'] == 'wrong' or p['model_action'] == 'goal' and (p['action'] != 'goal' or p['decision'] == 'denied') else None
        if answer is None:
            continue
        judged += 1
        said = {'first': p['model_action'] == 'goal', 'second': p['second']['outcome'] == 'goal' if p.get('second') else None}
        if said['second'] is None:
            blind += 1
        for k, v in said.items():
            if v:
                rows[k][answer != 'goal'] += 1
            elif v is False and answer == 'goal':
                missed[k].append(p['clip'])
    print(f'{judged} plays you answered as a goal or not a goal' + (f', {blind} of them without a second look' if blind else ''))
    for k, name in (('first', 'First pass'), ('second', 'Second look')):
        print(f"{name}: {rows[k][0]} real goals, {rows[k][1]} wrong calls, missed {', '.join(missed[k]) or 'none'}")


def main():
    ap = argparse.ArgumentParser(usage=__doc__.split('Usage: ')[1])
    ap.add_argument('reel'); ap.add_argument('--fps', type=float, default=12); ap.add_argument('--model', default='gemini-3.8-flash')
    ap.add_argument('--jobs', type=int, default=6); ap.add_argument('--only', default='')
    for flag in ('--redo', '--dry', '--score'):
        ap.add_argument(flag, action='store_true')
    o = ap.parse_args(); o.detail = 'high'; o.key = os.environ.get('GEMINI_API_KEY', '')
    import review
    s = hrstate._read(os.path.join(o.reel, 'setup.json'), None)
    if not s or not os.path.isfile(os.path.join(o.reel, 'tags.json')):
        sys.exit('closer: that is not a reel folder from the review page (no setup.json or tags.json)')
    rv = review.Review(o.reel, s)
    if o.score:
        return score(rv)
    if not 0 < o.fps <= 24:
        sys.exit('closer: --fps between 0 and 24')
    f = os.path.join(o.reel, 'closer.json'); done = hrstate._read(f, {})
    setting = hashlib.sha1(json.dumps([question(s, 0), SCHEMA, NUMBERS, o.model, o.fps]).encode()).hexdigest()[:12]
    stamp = lambda p: [setting, *p['found']]
    only = [c for c in o.only.split(',') if c]; every = [p for p in candidates(rv.plays()) if not only or any(c in p['clip'] for c in only)]
    todo = [p for p in every if o.redo or done.get(p['id'], {}).get('stamp') != stamp(p)]
    seconds = sum(b - a for a, b in map(window, todo)); estimate = seconds * (o.fps * 280 + 32) + len(todo) * 6 * 1120
    print(f'{len(todo)} plays to check ({len(every) - len(todo)} done), {seconds:.0f} s of video, about {estimate / 1e6:.2f} million tokens')
    if o.dry:
        return print('\n'.join(f"  {p['clip']} {p['found'][0]:.1f}-{p['found'][1]:.1f} {p['model_action']}" for p in todo))
    if not todo:
        return
    if not o.key:
        sys.exit('closer: set GEMINI_API_KEY')
    gone = sorted({p['path'] for p in todo if not os.path.exists(p['path'])})
    if gone:
        sys.exit('closer: these originals are missing (is the drive connected?):\n  ' + '\n  '.join(gone))
    lock, used, failed = threading.Lock(), 0, []
    with ThreadPoolExecutor(max(1, o.jobs)) as ex:
        jobs = {ex.submit(look, p, s, o): p for p in todo}
        for j in as_completed(jobs):
            p = jobs[j]
            try:
                r, tokens = j.result()
            except Exception as e:
                failed.append(f"{p['clip']}: {str(e)[:300]}"); continue
            with lock:
                used += tokens; done[p['id']] = {**r, 'clip': p['clip'], 'stamp': stamp(p)}; hrstate._write(f, done)
            print(f"  {p['clip']} {p['model_action']} → {r['outcome']} {r['numbers'] or ''}", flush=True)
    print(f'{used:,} tokens → {f}')
    if failed:
        sys.exit('FAILED (run again to retry these):\n  ' + '\n  '.join(failed))


if __name__ == '__main__':
    main()
