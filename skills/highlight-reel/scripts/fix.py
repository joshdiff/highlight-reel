"""Small fixes on single clips, on top of the grade a person gave the whole game in its colour group. The group is never touched.

Usage: python3 fix.py check   --project NAME --timeline NAME [--like NAME] [--sport S] [--grade pre|post] --out DIR
       python3 fix.py preview --project NAME --out DIR --clips 0123,0145 [--stops 0145=-0.4]
       python3 fix.py apply   --project NAME --out DIR --clips 0123 [--also TIMELINE]
       python3 fix.py remove  --project NAME --timeline NAME --clips 0123
  check    measures every clip of the timeline as it looks now and lists the ones that differ from the game's other clips. Changes nothing
  preview  works out a fix, saves pictures of before and after in DIR, and takes the fix out again
  apply    puts in exactly the fix that preview worked out, only on the clips named. --also: the same clips in another timeline, such as the vertical one
  remove   takes it out again
  --like   take "normal" from another timeline of the project, when this one has few clips of the game
  --grade  which place holds the grade, when both of a group's places have nodes. Else it is read from the project
  --stops  use this much instead of what was worked out

Resolve works through Group Pre-Clip, then the clip, then Group Post-Clip. The person's grade is the base for the whole game and belongs in Group Pre-Clip,
Group Post-Clip stays empty, and a fix is one node, labelled FIX, in the clip's own graph, right after the grade. It holds exposure and, if a clip is clearly
off, white balance, and can be switched off on the Color page. A clip that has any node of its own is refused. Games graded in Group Post-Clip work too: the fix then comes before
the grade. The aim is the median of the game's other clips under the person's grade, never a fixed number, and the picture decides how far a fix goes: the field, the whites, the sky, the blacks.
Resolve must be open with that project (it is never opened or closed here) and can't be used meanwhile."""
import argparse, json, math, os, subprocess, sys, tempfile, time
import cv2, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrstate, look, resolve_put as rp, sports, timeline_export as te

NODE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'reference', 'fix.drx')      # one node labelled FIX, nothing else in it
LABEL = 'FIX'; OURS = {'Primary Balance', 'Primary Offset', 'Saturation, Hue & Lum Mix'}         # what SetCDL turns on in a node
AT = (0.2, 0.5, 0.8)                             # where in a clip to look
MOST = {'pre': 3.0, 'post': 1.0}                 # stops, only a stop for a search gone wrong. After the grade the same number does less, so it may be larger
STEP = {'pre': 0.2, 'post': 0.1}
INK = 5.0                                        # % more of the picture that may go black when it gets darker
HAZE = 0.03                                      # how much the darkest parts may lift (0 to 1 on screen) before a brighter picture looks milky
ODD = 0.3                                        # a clip this far from the others (doublings of the field's brightness on screen) is worth a look
CAST = 0.035                                     # and this far in red or blue against green, on whites and greys
WHITE = 3.0                                      # % more of the picture gone white than in the game's other clips. The top third doesn't count: a white sky is normal, white shirts aren't
STATE = 'fix.json'


def opened(name):
    r = rp.connect(); p = r.GetProjectManager().GetCurrentProject()
    if not p or p.GetName() != name:
        sys.exit(f"fix: the open project is \"{p.GetName() if p else 'none'}\", not \"{name}\". Open the right one first")
    if p.IsRenderingInProgress():
        sys.exit('fix: Resolve is rendering. Try again when it is done')
    return r, p


def timeline(p, name):
    all_ = {t.GetName(): t for t in (p.GetTimelineByIndex(i + 1) for i in range(p.GetTimelineCount())) if t}
    return all_.get(name) or sys.exit(f'fix: there is no timeline "{name}". It has: ' + ', '.join(sorted(all_)))


def nodes(graph):
    return [(graph.GetNodeLabel(i), graph.GetToolsInNode(i) or [], graph.GetLUT(i) or '') for i in range(1, (graph.GetNumNodes() or 0) + 1)] if graph else []


def bare(item):
    n = nodes(item.GetNodeGraph()); return len(n) == 1 and not any(n[0])


def ours(item):
    n = nodes(item.GetNodeGraph()); return len(n) == 1 and n[0][0] == LABEL and set(n[0][1]) <= OURS and not n[0][2]


def groups(p):
    return {g.GetName(): (nodes(g.GetPreClipNodeGraph()), nodes(g.GetPostClipNodeGraph())) for g in p.GetColorGroupsList() or []}


def place(graphs):
    """Which of a group's two graphs holds the grade: pre, post, both or none."""
    used = [len(n) > 1 or any(any(x) for x in n) for n in graphs]; return {(1, 0): 'pre', (0, 1): 'post', (1, 1): 'both', (0, 0): 'none'}[tuple(map(int, used))]


def pieces(t):
    """Every clip that shows in the timeline: item, file, colour group, source range in seconds."""
    out = []
    for track in range(1, t.GetTrackCount('video') + 1):
        for i in t.GetItemListInTrack('video', track) or []:
            m = i.GetMediaPoolItem(); f = m and m.GetClipProperty('File Path'); g = i.GetColorGroup()
            if f and i.GetClipEnabled():
                fps = float(te.media_info(f)['fps'])
                out.append({'item': i, 'file': f, 'clip': os.path.splitext(os.path.basename(f))[0], 'group': g.GetName() if g else '', 'a': i.GetSourceStartFrame() / fps, 'b': i.GetSourceEndFrame() / fps})
    return out


class Eye:
    """Takes pictures of the timeline as Resolve shows it, and puts the person's page, timeline and playhead back at the end."""

    def __init__(self, r, p):
        self.r, self.p, self.last, self.tmp = r, p, None, tempfile.mkdtemp(prefix='hrfix_'); t = p.GetCurrentTimeline()
        self.was = (t, t.GetCurrentTimecode() if t else None, r.GetCurrentPage())

    def __enter__(self):
        self.r.OpenPage('color'); time.sleep(1); return self

    def __exit__(self, *_):
        t, tc, page = self.was
        if t:
            self.p.SetCurrentTimeline(t); t.SetCurrentTimecode(tc)
        self.r.OpenPage(page); subprocess.run(['rm', '-rf', self.tmp])

    def show(self, t):
        self.p.SetCurrentTimeline(t); time.sleep(1.5); self.t = t; self.last = None; self._take()

    def _take(self):
        f = os.path.join(self.tmp, 'x.png')
        if not self.p.ExportCurrentFrameAsStill(f):
            sys.exit('fix: Resolve gave no picture')
        return cv2.imread(f)

    def frame(self, item, at, changed=False):
        """Resolve can hand back the picture from before a move or a change, so it is taken until it stops changing."""
        n = int(item.GetStart() + round((item.GetEnd() - 1 - item.GetStart()) * at)); fps = round(float(self.t.GetSetting('timelineFrameRate')))
        if self.t.GetSetting('timelineDropFrameTimecode') in ('1', 1, True):
            d, m = divmod(n, 17982 * fps // 30); n += (18 * d + 2 * max(0, (m - 2 * fps // 30) // (1798 * fps // 30))) * fps // 30
        self.t.SetCurrentTimecode(f'{n // (3600 * fps):02}:{n // (60 * fps) % 60:02}:{n // fps % 60:02}:{n % fps:02}')
        if changed:
            time.sleep(0.4)
        a = self._take()
        for _ in range(8):
            if self.last is None or self.last.shape != a.shape or np.abs(a[::8, ::8].astype(int) - self.last[::8, ::8]).mean() > 0.5:
                break
            time.sleep(0.15); a = self._take()
        b = self._take()
        for _ in range(20):
            if np.abs(a[::8, ::8].astype(int) - b[::8, ::8]).mean() <= 0.05:
                break
            a = b; time.sleep(0.15); b = self._take()
        self.last = b; return b


def measured(pics, surface, tmp):
    """Middle values over the pictures of one clip, all on the picture as shown."""
    rows = []; f = os.path.join(tmp, 'm.png')
    for a in pics:
        cv2.imwrite(f, cv2.resize(a, (a.shape[1] // 2, a.shape[0] // 2), interpolation=cv2.INTER_AREA)); m = look.measure(f, surface); rgb = m['neutral_rgb']
        rows.append({'field': m['surface_luma'] if m['surface_frac'] > 0.08 else None, 'all': m['frame_luma'], 'white': 100 * float((a[len(a) // 3:].min(axis=2) >= 250).mean()), 'sky': 100 * float((a.min(axis=2) >= 250).mean()),
                     'black': 100 * float((a.max(axis=2) <= 6).mean()), 'dark': float(np.percentile(a[::4, ::4].max(axis=2), 2)) / 255, 'red': rgb[0] - rgb[1] if rgb and m['neutral_frac'] > 0.003 else None, 'blue': rgb[2] - rgb[1] if rgb and m['neutral_frac'] > 0.003 else None})
    mid = lambda k: float(np.median([x[k] for x in rows if x[k] is not None])) if any(x[k] is not None for x in rows) else None
    return {**{k: mid(k) for k in rows[0]}, 'white': max(x['white'] for x in rows), 'sky': max(x['sky'] for x in rows)}


def lost(path, times):
    """% of the original that sits at the camera's upper limit, at worst. There is nothing in there to bring back."""
    out = [0.0]
    for t in times:
        raw = subprocess.run([hrstate.tool('ffmpeg'), '-v', 'error', '-ss', f'{t:.3f}', '-i', path, '-frames:v', '1', '-vf', 'scale=960:-2:flags=neighbor', '-pix_fmt', 'gray10le', '-f', 'rawvideo', '-'], capture_output=True).stdout
        a = np.frombuffer(raw, np.uint16)
        if a.size:                               # clipped light piles up in the last few values; recorded light thins out
            out.append(100 * float((a >= np.percentile(a, 99.995) - 4).mean()))
    return max(out)


def normal(rows):
    """The middle of the game's clips and how far they usually lie from it."""
    mid = lambda v: float(np.median(v)) if len(v) else None; f = [r['now']['field'] for r in rows if r['now']['field']]
    return {'field': mid(f), 'all': mid([r['now']['all'] for r in rows]), 'white': mid([r['now']['white'] for r in rows]), 'red': mid([r['now']['red'] for r in rows if r['now']['red'] is not None]),
            'sky': mid([r['now']['sky'] for r in rows]), 'dark': mid([r['now']['dark'] for r in rows]), 'black': mid([r['now']['black'] for r in rows]), 'blue': mid([r['now']['blue'] for r in rows if r['now']['blue'] is not None]), 'clips': len(rows), 'usual': mid([abs(math.log2(x / mid(f))) for x in f]) if f else None}


def off(m, n):
    """What is odd about a clip, in words."""
    k = 'field' if m['field'] and n['field'] else 'all'; d = math.log2(max(m[k], 0.01) / n[k]); out = []
    if abs(d) > ODD:
        out.append(('dark' if d < 0 else 'bright', f"{'darker' if d < 0 else 'brighter'} than the others ({m[k]:.2f}, usually {n[k]:.2f})"))
    if m['white'] > n['white'] + WHITE:
        out.append(('white', f"{m['white']:.1f}% below the sky is pure white (usually {n['white']:.1f}%)"))
    for c in ('red', 'blue'):
        if m[c] is not None and n[c] is not None and abs(m[c] - n[c]) > CAST:
            out.append(('cast', f"whites and greys are {'more' if m[c] > n[c] else 'less'} {c} than usual"))
    return out


def scan(eye, t, surface, only=None):
    """Measure the clips of a timeline. Only for comparing: 40 of them at most, one picture each."""
    out = []; eye.show(t); every = [x for x in pieces(t) if not only or x['group'] in only]
    for x in every[::max(1, -(-len(every) // 40))] if only else every:
        pics = [eye.frame(x['item'], a) for a in (AT[1:2] if only else AT)]
        out.append({**{k: x[k] for k in ('clip', 'file', 'group', 'a', 'b')}, 'own': [] if bare(x['item']) else nodes(x['item'].GetNodeGraph()), 'now': measured(pics, surface, eye.tmp)})
    return out


def check(o):
    r, p = opened(o.project); t = timeline(p, o.timeline); surface = sports.surface(sports.load(o.sport)); at = {}; graphs = groups(p)
    for g in sorted({x['group'] for x in pieces(t)} - {''}):
        at[g] = place(graphs[g])
        print(f"{g}: " + {'pre': 'graded in Group Pre-Clip, so a fix comes after the grade', 'post': 'graded in Group Post-Clip, so a fix comes before the grade', 'both': 'nodes in Group Pre-Clip AND Group Post-Clip', 'none': 'no grade in the group yet'}[at[g]])
        if at[g] == 'both':
            at[g] = o.grade or sys.exit('fix: ask which of the two is the grade, then say so with --grade pre or --grade post')
        if at[g] == 'none':
            sys.exit('fix: grade the game first')
    os.makedirs(o.out, exist_ok=True)
    with Eye(r, p) as eye:
        rows = scan(eye, t, surface); like = scan(eye, timeline(p, o.like), surface, {x['group'] for x in rows}) if o.like else rows
    usual = {}
    for g in sorted({x['group'] for x in rows}):
        n = normal([x for x in like if x['group'] == g and not (x['now']['white'] > 15)])
        if n['clips'] < 5:
            print(f"{g or 'No group'}: only {n['clips']} clips to compare with. Give --like with a timeline that has more of this game"); continue
        usual[g] = n; print(f"{g or 'No group'}: {n['clips']} clips, field usually {n['field'] or 0:.2f}, white {n['white']:.1f}%")
        for x in (x for x in rows if x['group'] == g):
            x['odd'] = off(x['now'], n)
            if x['odd']:
                print(f"  {x['clip']} {x['a']:.1f}-{x['b']:.1f} s: " + '; '.join(w for _, w in x['odd']) + (' (has nodes of its own, left alone)' if x['own'] else ''))
        print(f"  {sum(not x['odd'] for x in rows if x['group'] == g)} clips look like the others")
    hrstate._write(os.path.join(o.out, STATE), {'project': o.project, 'timeline': o.timeline, 'sport': o.sport, 'usual': usual, 'grade': at, 'clips': rows, 'fixes': {}})


def cdl(stops, red=0.0, blue=0.0):
    return {'NodeIndex': '1', **look.resolve_cdl({'stops': stops, 'r': red, 'b': blue, 'sat': 1.0})}


def put(item, fix):
    """Our node with these numbers. The clip's graph must be empty or ours."""
    if not (bare(item) or ours(item)):
        raise RuntimeError('it has nodes of its own')
    if bare(item) and not (item.GetNodeGraph().ApplyGradeFromDRX(NODE, 0) and ours(item)):
        raise RuntimeError('Resolve did not take the node')
    if not item.SetCDL(cdl(**fix)):
        raise RuntimeError('Resolve did not take the numbers')


def pick(rows, wanted):
    names = [c for c in wanted.split(',') if c]; none = [c for c in names if not any(c in x['clip'] for x in rows)]
    if none or not names:
        sys.exit(f"fix: not in the timeline: {', '.join(none) or 'name the clips with --clips'}")
    return [x for x in rows if any(c in x['clip'] for c in names)]


def same(x, y):
    return x['file'] == y['file'] and min(x['b'], y['b']) - max(x['a'], y['a']) > 0.5 * min(x['b'] - x['a'], y['b'] - y['a'])


def solve(eye, item, now, n, surface, where, stops=None):
    """The fix, and the clip measured with it. The first step is a guess; the next ones use how this clip answered."""
    k = 'field' if now['field'] and n['field'] else 'all'; see = lambda: measured([eye.frame(item, a, True) for a in AT], surface, eye.tmp)
    fix = {'stops': 0.0}; m = now; most = MOST[where]; step = STEP[where]; tried = [(0.0, math.log2(max(now[k], 0.01)))]

    def at(s):
        put(item, {'stops': s}); return {'stops': s}, see()
    if stops is not None:
        fix, m = at(stops)
    else:
        aim = math.log2(n[k])
        for _ in range(4):
            (s0, l0), slope = tried[-1], 0.5
            if len(tried) > 1 and abs(s0 - tried[-2][0]) > 0.01:
                slope = float(np.clip((l0 - tried[-2][1]) / (s0 - tried[-2][0]), 0.15, 1.5))
            s = float(np.clip(s0 + (aim - l0) / slope, -most, most))
            if abs(s - s0) < 0.03:
                break
            fix, m = at(s); tried.append((s, math.log2(max(m[k] or now[k], 0.01))))
        while fix['stops'] > 0.05 and (m['white'] > max(now['white'], n['white']) + 1.5 or m['sky'] > max(now['sky'], n['sky']) + 5 or m['dark'] > max(now['dark'], n['dark']) + HAZE):
            fix, m = at(fix['stops'] - step)     # brighter, but not at the price of the whites or the blacks
        ink = max(now['black'], n['black']) + INK
        while fix['stops'] < -0.05 and m['black'] > ink:
            fix, m = at(min(0.0, fix['stops'] + step))
        while now['white'] > n['white'] + WHITE and m['white'] > n['white'] + 1 and fix['stops'] > -most:
            f2, m2 = at(max(-most, fix['stops'] - 1.5 * step))          # white shirts burnt out: go on down, as long as the field doesn't get dull or the shadows fill in
            if (m2[k] or 0) < 0.8 * n[k] or m2['black'] > ink:
                put(item, fix); break
            fix, m = f2, m2
    for c in ('red', 'blue'):
        if m[c] is not None and n[c] is not None and abs(m[c] - n[c]) > CAST:
            fix[c] = float(np.clip((n[c] - m[c]) * 3, -0.3, 0.3))
    if len(fix) > 1:
        put(item, fix); m = see()
    return {c: round(v, 3) for c, v in fix.items()}, m


def preview(o):
    f = os.path.join(o.out, STATE); d = hrstate._read(f, None)
    if not d or d['project'] != o.project:
        sys.exit('fix: run check first, with the same --project and --out')
    r, p = opened(o.project); t = timeline(p, d['timeline']); surface = sports.surface(sports.load(d['sport'])); told = dict(x.split('=') for x in o.stops); before = groups(p)
    with Eye(r, p) as eye:
        eye.show(t); here = pieces(t)
        for x in pick(d['clips'], o.clips):
            y = next((y for y in here if same(x, y)), None); name = f"{x['clip']} {x['a']:.0f}s"; n = d['usual'].get(x['group'])
            if not y or not bare(y['item']) or not n:
                print(f"{name}: left alone, " + ('it is not in the timeline any more' if not y else 'it has nodes of its own' if not bare(y['item']) else 'no clips to compare it with')); continue
            now = [eye.frame(y['item'], a) for a in AT]; m0 = measured(now, surface, eye.tmp); own = next((float(v) for k, v in told.items() if k in x['clip']), None)
            try:
                fix, m1 = solve(eye, y['item'], m0, n, surface, d['grade'].get(x['group'], 'post'), own); then = [eye.frame(y['item'], a) for a in AT]
            finally:
                if not bare(y['item']):
                    y['item'].GetNodeGraph().ResetAllGrades()
            for i, (a, b) in enumerate(zip(now, then), 1):
                cv2.imwrite(os.path.join(o.out, f'{name} {i} before.png'), a); cv2.imwrite(os.path.join(o.out, f'{name} {i} after.png'), b)
            d['fixes'][name] = {'file': x['file'], 'a': x['a'], 'b': x['b'], 'fix': fix, 'before': m0, 'after': m1}; hrstate._write(f, d)
            k = 'field' if m0['field'] and n['field'] else 'all'; gone = lost(x['file'], [x['a'] + (x['b'] - x['a']) * a for a in AT]) if m1['white'] > n['white'] + 1 else 0
            print(f"{name}: {fix['stops']:+.2f} stops" + ''.join(f', {c} {fix[c]:+.2f}' for c in ('red', 'blue') if c in fix) + f"; {'field' if k == 'field' else 'picture'} {m0[k]:.2f} → {m1[k]:.2f} (usually {n[k]:.2f}), pure white {m0['white']:.1f}% → {m1['white']:.1f}%"
                  + ('; stopped early, or the whites or blacks would suffer' if fix['stops'] > 0 and m1[k] < n[k] * 0.9 else '') + (f'; {gone:.1f}% is burnt out in the camera and stays white' if gone > 1 else '') + ('; clean again' if bare(y['item']) else '; THE FIX IS STILL IN: use remove'))
    print('group grades untouched' if groups(p) == before else 'fix: A GROUP GRADE LOOKS DIFFERENT, check it')


def apply(o):
    d = hrstate._read(os.path.join(o.out, STATE), None) or {}; r, p = opened(o.project); before = groups(p)
    if d.get('project') != o.project:
        sys.exit('fix: run check and preview first')
    chosen = [{**x, 'clip': k} for k, x in d['fixes'].items()]
    for name in [d['timeline'], *o.also]:
        here = pieces(timeline(p, name))
        for x in pick(chosen, o.clips):
            hit = [y for y in here if same(x, y)]
            for y in hit:
                try:
                    put(y['item'], x['fix']); print(f"{name}: {x['clip']} {x['fix']['stops']:+.2f} stops")
                except RuntimeError as e:
                    print(f"{name}: {x['clip']} left alone, {e}")
            if not hit:
                print(f"{name}: {x['clip']} is not in it")
    print('group grades untouched' if groups(p) == before else 'fix: A GROUP GRADE LOOKS DIFFERENT, check it')


def remove(o):
    r, p = opened(o.project)
    for x in pick(pieces(timeline(p, o.timeline)), o.clips):
        print(x['clip'], ('taken out' if x['item'].GetNodeGraph().ResetAllGrades() and bare(x['item']) else 'NOT taken out') if ours(x['item']) else 'left alone: no fix from here, or it was changed by hand')


def main():
    a = argparse.ArgumentParser(usage=__doc__.split('Usage: ')[1]); s = a.add_subparsers(dest='do', required=True)
    for n, fn, want in (('check', check, ('timeline', 'out')), ('preview', preview, ('out', 'clips')), ('apply', apply, ('out', 'clips')), ('remove', remove, ('timeline', 'clips'))):
        q = s.add_parser(n); q.set_defaults(fn=fn); q.add_argument('--project', required=True); [q.add_argument('--' + w, required=True) for w in want]
        if n == 'check':
            q.add_argument('--like'); q.add_argument('--grade', choices=['pre', 'post']); q.add_argument('--sport', default='soccer')
        if n == 'preview':
            q.add_argument('--stops', action='append', default=[])
        if n == 'apply':
            q.add_argument('--also', action='append', default=[])
    o = a.parse_args(); o.fn(o)


if __name__ == '__main__':
    main()
