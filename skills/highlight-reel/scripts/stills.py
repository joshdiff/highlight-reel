"""Photos from a package, once the game is graded: a few frames around every key instant (the shot, the save) to pick from, then crops.

Usage: python3 stills.py PACKAGE.json --out DIR --project NAME [--type goal,save] [--sequence NAME] [--clip 0123,0145] [--count 5] [--around 0.5] [--at CLIP=X,Y] [--dry]
       python3 stills.py PACKAGE.json --out DIR --as-shot [...]          without Resolve and without a grade
       python3 stills.py crop DIR 01=2,4 [03=1] [--at 01=X,Y]            16x9, 4x5 and 9x16 of the ones you picked
  PACKAGE.json  from moments.py
  --project     the name of the project that is open in Resolve, with the game in it (resolve_put.py) and its colour group graded
  --sequence    only the plays that are in this timeline of the open project, as it is cut now: the one that is about to be exported
  --clip        only these clips
  --dry         only list the plays it would take
  --around      how far from the key instant to look, in seconds each way
  --at          where the player is, 0 to 1 from the left and from the top. Else the framing follow.py put in the package is used

Writes, for every moment, "<nn> <moment> - <clip> <1 to 5>.png" at the size of the original and one "... - pick.jpg" with all of them, the whole
picture above and closer on the player below. Each is the sharpest frame of its part of the search, so they are different moments of the play. Only
a person can tell which is the good one: sharp can still mean a hidden face. Then crop the numbers you like.
The grade is that of the game's colour group in Resolve, wherever it sits in the group. With --sequence, a clip's own nodes, such as a fix from fix.py, are in its pictures too. The pictures are exported from a temporary timeline, which is taken out again; no grade,
render setting or other timeline is changed. Resolve shows its Color page meanwhile, so don't use it until this is done. --as-shot keeps the
colours of the file (16-bit), and Log footage then looks flat."""
import argparse, functools, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decode, hrstate, moments
import timeline_export as te

CROPS = {'16x9': 16 / 9, '4x5': 4 / 5, '9x16': 9 / 16}
SHARE = 0.72                                     # a crop's height in the picture: players big enough, 4K still sharp
LOOK = 960                                       # frames are compared at this width
GAP_S = 0.1                                      # at least this long between two pictures
TEMP = 'highlight-reel stills (temporary)'
NOTES = 'stills.json'                            # in DIR: which picture is which frame, for the crops


def place(r, t, at):
    """Where the player is at t, as (x, y) from 0 to 1, or None."""
    if at or not r.get('keys'):
        return at
    k = te.key_at(r['keys'], t); return 0.5 - k['pan'] / (te.OUT_SIZES['9:16'][0] * k['zoom']), 0.55      # Resolve's pan is in pixels of the vertical timeline


def candidates(path, info, key, around, count, where):
    """[(frame number, its small grey picture)]: the sharpest of each part of the search, in order."""
    import cv2, numpy as np
    fps = float(info['fps']); step = max(1, round(fps / 29.97)); first = max(0, round((key - around) * fps)) // step * step
    last = min(round((key + around) * fps), int(float(info['duration']) * fps) - 1); h = round(LOOK * info['height'] / info['width'] / 2) * 2
    raw = decode.run(['-ss', f'{max(0, first - 0.5) / fps:.5f}', '-i', path, '-frames:v', str(last - first + 1), '-vf', f'scale={LOOK * 2}:{h * 2},setpts=N/FRAME_RATE/TB', '-pix_fmt', 'gray', '-f', 'rawvideo', '-'], capture=True)
    # setpts: else ffmpeg can repeat the first frame, and every number after it is one off
    pics = np.frombuffer(raw, np.uint8).reshape(-1, h * 2, LOOK * 2)[::step]; score = []
    for i, p in enumerate(pics):
        x, y = where((first + i * step) / fps) or (0.5, 0.5); w = 0.14 if where(key) else 0.25
        box = p[int(max(0, y - 0.25) * h * 2):int(min(1, y + 0.25) * h * 2), int(max(0, x - w) * LOOK * 2):int(min(1, x + w) * LOOK * 2)]
        score.append(cv2.Laplacian(cv2.GaussianBlur(box, (3, 3), 0), cv2.CV_64F).var())
    out = []
    for part in np.array_split(np.arange(len(pics)), count):
        ok = [i for i in part if not out or (i - out[-1]) * step / fps >= GAP_S]
        if ok:
            out.append(max(ok, key=lambda i: score[i]))
    if not out:
        raise RuntimeError('no picture at that time')
    return [(first + int(i) * step, cv2.resize(pics[i], (LOOK, h), interpolation=cv2.INTER_AREA)) for i in out]


def alike(a, b):
    """How well two grey pictures match in their outlines, whatever the grade: 1 is the same frame."""
    import cv2, numpy as np
    e = [cv2.Laplacian(cv2.GaussianBlur(x, (5, 5), 0), cv2.CV_32F).ravel() for x in (a, b)]
    return float(np.corrcoef(np.sign(e[0]) * np.sqrt(abs(e[0])), np.sign(e[1]) * np.sqrt(abs(e[1])))[0, 1])


def as_shot(jobs):
    for j in jobs:
        for f, n, _ in j['frames']:
            decode.run(['-ss', f"{max(0, n - 0.5) / float(j['info']['fps']):.5f}", '-i', j['path'], '-frames:v', '1', '-pix_fmt', 'rgb48be', '-update', '1', f])
    return []


def graded(jobs, project, own=()):
    """Export every frame from Resolve in its game's colour group → what went wrong. Everything is put back as it was.
    own: clips of the sequence with nodes of their own (item, file, from, to in seconds); their pictures get those nodes too."""
    import cv2, resolve_put as rp
    resolve, p = opened(project); bad = []
    if p.IsRenderingInProgress():
        sys.exit('stills: Resolve is rendering. Try again when it is done')
    pool = p.GetMediaPool(); groups = {g.GetName(): g for g in p.GetColorGroupsList() or []}; items = {}
    for i in rp.clips(pool.GetRootFolder()):
        if i.GetClipProperty('File Path') and not i.GetThirdPartyMetadata(rp.MOMENT):
            items.setdefault(i.GetClipProperty('File Path'), i)
    todo = {}
    for j in jobs:
        why = f"{os.path.basename(j['path'])} is not in the project" if j['path'] not in items else f"there is no colour group \"{j['game']}\"" if j['game'] not in groups else ''
        if why:
            bad.append(f"{j['name']}: {why}")
        else:
            todo.setdefault((j['info']['width'], j['info']['height']), []).append(j)
    page, was, bin_ = resolve.GetCurrentPage(), p.GetCurrentTimeline(), pool.GetCurrentFolder(); at = was and was.GetCurrentTimecode()
    for (W, H), some in todo.items():
        t = pool.CreateEmptyTimeline(TEMP)
        if not t:
            bad.append(f'{some[0]["name"]}: Resolve did not make the temporary timeline. Is there one named "{TEMP}" left?'); continue
        try:
            p.SetCurrentTimeline(t)
            for k, v in (('useCustomSettings', '1'), ('timelineResolutionWidth', str(W)), ('timelineResolutionHeight', str(H)), ('timelineFrameRate', '29.97')):
                t.SetSetting(k, v)
            wrong = rp.colours(p, t)
            if wrong or str(t.GetSetting('timelineResolutionWidth')) != str(W):
                bad += wrong or [f'the temporary timeline is not {W}x{H}']; continue
            resolve.OpenPage('color'); time.sleep(1.5)
            for j in some:
                for f, n, small in j['frames']:
                    step = max(1, round(float(j['info']['fps']) / 29.97)); made = pool.AppendToTimeline([{'mediaPoolItem': items[j['path']], 'startFrame': n, 'endFrame': n + 2 * step - 1, 'mediaType': 1}])
                    if not made or not made[0] or not made[0].AssignToColorGroup(groups[j['game']]):
                        bad.append(f'{os.path.basename(f)}: not placed in the colour group'); continue
                    at_s = n / float(j['info']['fps']); mine = next((i for i, path, a, b in own if path == j['path'] and a - 0.05 <= at_s <= b + 0.05), None)
                    if mine and not mine.CopyGrades(made):
                        bad.append(f"{os.path.basename(f)}: without the clip's own nodes")
                    others = [s for g, _, s in j['frames'] if g != f]
                    for tries in range(6):          # right after a jump the export can still be the picture before it
                        t.SetCurrentTimecode(timecode(made[0].GetStart())); time.sleep(0.15 + 0.1 * tries)
                        p.ExportCurrentFrameAsStill(f); got = cv2.imread(f, cv2.IMREAD_GRAYSCALE)
                        if got is not None:
                            got = cv2.resize(got, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_AREA); same = alike(got, small)
                            if same > 0.25 and all(same > alike(got, s) for s in others):
                                break
                    else:
                        bad.append(f'{os.path.basename(f)}: Resolve kept giving another frame')
                        if os.path.exists(f):
                            os.remove(f)
        finally:
            if was:
                p.SetCurrentTimeline(was)
            if not pool.DeleteTimelines([t]):
                bad.append(f'the timeline "{TEMP}" could not be taken out again: delete it yourself')
    pool.SetCurrentFolder(bin_); resolve.OpenPage(page)
    if was:
        was.SetCurrentTimecode(at)
    return bad


def in_sequence(p, name, moments_):
    """The moments whose key instant is in that timeline as it is cut now, the names of its clips that hold none of them, and its clips with nodes of their own.
    Clips and tracks that are switched off don't count. A compound clip can't be looked into, so it is named too."""
    t = next((t for t in (p.GetTimelineByIndex(i + 1) for i in range(p.GetTimelineCount())) if t and t.GetName() == name), None)
    if not t:
        sys.exit(f'stills: there is no timeline "{name}" in "{p.GetName()}". It has: ' + ', '.join(sorted(p.GetTimelineByIndex(i + 1).GetName() for i in range(p.GetTimelineCount()))))
    used, own, closed = [], [], set(); now = p.GetCurrentTimeline(); shown_now = bool(now) and now.GetUniqueId() == t.GetUniqueId()
    if not shown_now and t.GetTrackCount('video') > 1:
        print(f'Resolve only says which tracks are switched off for the timeline that is open. If one is off in "{name}", open it first')
    for track in range(1, t.GetTrackCount('video') + 1):
        if shown_now and not t.GetIsTrackEnabled('video', track):          # for any other timeline Resolve calls every track off
            continue
        for i in t.GetItemListInTrack('video', track) or []:
            m = i.GetMediaPoolItem(); f = m and m.GetClipProperty('File Path')
            if m and not f and i.GetClipEnabled():
                closed.add(i.GetName())
            if f and i.GetClipEnabled():
                fps = float(te.media_info(f)['fps']); used.append((f, i.GetSourceStartFrame() / fps, (i.GetSourceEndFrame() + 1) / fps)); g = i.GetNodeGraph()
                if g and (g.GetNumNodes() > 1 or g.GetToolsInNode(1) or g.GetLUT(1)):
                    own.append((i, *used[-1]))
    path = lambda m: next(x['path'] for x in m['parts'] if x['clip'] == m['clip']); inside = lambda m, u: path(m) == u[0] and u[1] - 0.05 <= m['key'] <= u[2] + 0.05
    keep = [m for m in moments_ if m['key'] is not None and any(inside(m, u) for u in used)]
    shown = lambda u: any(inside(m, u) or any(x['path'] == u[0] and x['start'] < u[2] and x['end'] > u[1] for x in m['parts']) for m in keep)      # a goal can go on in the clip beside it
    return keep, sorted({os.path.basename(u[0]) for u in used if not shown(u)} | closed), own


@functools.lru_cache(maxsize=1)
def opened(project):          # once: Resolve doesn't copy nodes between clips that were asked for over two connections
    import resolve_put as rp
    resolve = rp.connect(); p = resolve.GetProjectManager().GetCurrentProject()
    if not p or p.GetName() != project:
        sys.exit(f"stills: the open project is \"{p.GetName() if p else 'none'}\", not \"{project}\". Open the right one first")
    return resolve, p


def timecode(f):
    """A frame count of a 29.97 non-drop timeline as Resolve writes it."""
    return f'{f // 108000:02}:{f // 1800 % 60:02}:{f // 30 % 60:02}:{f % 30:02}'


def box(W, H, at, ratio):
    """left, top, width, height of a crop around the player, inside the picture."""
    h = H * SHARE; w = h * ratio
    if w > W:
        w, h = W, W / ratio
    w, h = int(w) // 2 * 2, int(h) // 2 * 2
    return int(min(max(0, at[0] * W - w / 2), W - w)), int(min(max(0, at[1] * H - h / 2), H - h)), w, h


def sheet(j, out):
    from PIL import Image, ImageDraw, ImageFont
    w, h = 640, round(640 * j['info']['height'] / j['info']['width']); o = Image.new('RGB', (len(j['frames']) * (w + 6), h + w + 36), (20, 20, 20)); d = ImageDraw.Draw(o)
    for i, (f, n, _) in enumerate(j['frames']):
        if not os.path.exists(f):
            continue
        im = Image.open(f).convert('RGB') if j['graded'] else read16(f); W, H = im.size; x, y = j['where'](n / float(j['info']['fps'])) or (0.5, 0.55); s = H * 0.45
        a, b = min(max(0, x * W - s / 2), W - s), min(max(0, y * H - s / 2), H - s); left = i * (w + 6)
        o.paste(im.resize((w, h)), (left, 36)); o.paste(im.crop((int(a), int(b), int(a + s), int(b + s))).resize((w, w)), (left, 36 + h))
        d.text((left + 8, 4), f"{f[:-4].rsplit(' ', 1)[1]}   {n / float(j['info']['fps']) - j['key']:+.2f} s", font=ImageFont.load_default(26), fill='white')
    o.save(out, quality=90)


def read16(f):
    import cv2
    from PIL import Image
    return Image.fromarray(cv2.cvtColor(cv2.imread(f), cv2.COLOR_BGR2RGB))


def pairs(given, what):
    """'01=0.6,0.5' → {'01': (0.6, 0.5)}"""
    try:
        out = {k: tuple(float(v) for v in xy.split(',')) for k, _, xy in (a.partition('=') for a in given)}; assert all(k and v for k, v in out.items())
        return out
    except (ValueError, AssertionError):
        sys.exit(f'stills: that should be {what}')


def crop(a):
    ap = argparse.ArgumentParser(usage=__doc__.split('Usage: ')[1]); ap.add_argument('dir'); ap.add_argument('picks', nargs='+'); ap.add_argument('--at', action='append', default=[])
    o = ap.parse_args(a); notes = hrstate._read(os.path.join(o.dir, NOTES), {}); said = pairs(o.at, '--at 01=0.62,0.55'); failed = []
    for k, nums in pairs(o.picks, 'the number of the moment and of the pictures, such as 01=2,4').items():
        for n in (int(x) for x in nums):
            x = notes.get(f'{k} {n}'); f = x and os.path.join(o.dir, x['file']); at = said.get(k) or x and x['at']
            if not x or not os.path.exists(f):
                failed.append(f'{k}={n}: there is no such picture in {o.dir}'); continue
            if not at:
                failed.append(f'{k}={n}: say where the player is, --at {k}=X,Y'); continue
            for shape, ratio in CROPS.items():
                l, t, w, h = box(x['width'], x['height'], at, ratio); decode.run(['-i', f, '-vf', f'crop={w}:{h}:{l}:{t}', '-update', '1', f'{f[:-4]} {shape}.png'], hw=False)
            print(f"{x['file'][:-4]}: {', '.join(CROPS)}")
    if failed:
        sys.exit('NOT CROPPED:\n  ' + '\n  '.join(failed))


def main():
    if sys.argv[1:2] == ['crop']:
        return crop(sys.argv[2:])
    ap = argparse.ArgumentParser(usage=__doc__.split('Usage: ')[1]); ap.add_argument('package'); ap.add_argument('--out', required=True); how = ap.add_mutually_exclusive_group(required=True)
    how.add_argument('--project'); how.add_argument('--as-shot', action='store_true'); ap.add_argument('--type'); ap.add_argument('--clip'); ap.add_argument('--sequence'); ap.add_argument('--dry', action='store_true')
    ap.add_argument('--count', type=int, default=5); ap.add_argument('--around', type=float, default=0.5); ap.add_argument('--at', action='append', default=[])
    o = ap.parse_args(); d = hrstate._read(o.package, None); said = pairs(o.at, '--at CLIP=X,Y, such as 0123=0.62,0.55')
    if not d or 'moments' not in d:
        sys.exit('stills: that is not a package from moments.py')
    if o.sequence and not o.project:
        sys.exit('stills: --sequence needs --project, because the timeline is read from Resolve')
    keep, without, own = in_sequence(opened(o.project)[1], o.sequence, d['moments']) if o.sequence else (d['moments'], [], [])
    if without:
        print(f"In the sequence, but with no play from this package: {', '.join(without)}")
    todo = [(n, m) for n, m in enumerate((m for m in d['moments'] if m['key'] is not None), 1) if (not o.type or m['type'] in o.type.split(',')) and (not o.clip or any(c and c in m['clip'] for c in o.clip.split(','))) and m in keep]
    if not todo:
        sys.exit('stills: no moment with a key instant fits that')
    if o.dry:
        return print('\n'.join(f"{n:02d} {moments.label(m)} - {m['clip']} at {m['key']:.1f} s" for n, m in todo))
    os.makedirs(o.out, exist_ok=True); notes = hrstate._read(os.path.join(o.out, NOTES), {}); jobs, failed = [], []
    for n, m in todo:
        path = next(x['path'] for x in m['parts'] if x['clip'] == m['clip']); name = f"{n:02d} {moments.label(m)} - {os.path.splitext(m['clip'])[0]}".replace('/', '-')
        if any(x['file'].startswith(name + ' ') for x in notes.values()):
            failed.append(f'{name}: already in {o.out}. Give another folder to do it again'); continue
        try:
            r = next((r for r in d['rows'] if r['path'] == path and r['start'] <= m['key'] <= r['end']), {'beats': []}); info = te.media_info(path)
            key = next((b['key'] for b in r['beats'] if b['type'] == m['type'] and b['key'] is not None and abs(b['key'] - m['key']) < 3), m['key'])      # --strike in follow.py corrects it
            at = next((v for k, v in said.items() if k in m['clip']), None); where = lambda t, r=r, at=at: place(r, t, at)
            frames = [(os.path.join(o.out, f'{name} {i}.png'), f, small) for i, (f, small) in enumerate(candidates(path, info, key, o.around, max(1, o.count), where), 1)]
            jobs.append({'n': n, 'name': name, 'path': path, 'info': info, 'game': m['game'], 'key': key, 'where': where, 'frames': frames, 'graded': not o.as_shot})
        except Exception as e:
            failed.append(f'{name}: {str(e)[:300]}')
    failed += as_shot(jobs) if o.as_shot else graded(jobs, o.project, own) if jobs else []
    for j in jobs:
        have = [(i, f, n) for i, (f, n, _) in enumerate(j['frames'], 1) if os.path.exists(f)]
        for i, f, n in have:
            notes[f"{j['n']:02d} {i}"] = {'file': os.path.basename(f), 'at': j['where'](n / float(j['info']['fps'])), 'width': j['info']['width'], 'height': j['info']['height'], 'time': round(n / float(j['info']['fps']), 3)}
        if have:
            sheet(j, os.path.join(o.out, j['name'] + ' - pick.jpg')); print(f"{j['name']}: {len(have)} to pick from", flush=True)
    hrstate._write(os.path.join(o.out, NOTES), notes)
    if failed:
        sys.exit('NOT WRITTEN:\n  ' + '\n  '.join(failed))


if __name__ == '__main__':
    main()
