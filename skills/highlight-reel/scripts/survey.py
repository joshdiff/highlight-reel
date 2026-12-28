"""Survey every usable clip (segment) of the current game: 5 frames at 10/25/50/75/90% of the segment
(frames/<clip>/ 1280w, frames_4k/<clip>/ full-res), 2 fps thumbnails over the segment (src2fps/<clip>/) and
one 1920w frame per second (view/<clip>/<ms after in>.jpg), which subject.py reads instead of decoding again.
Thumbnails and views come from one pass over the clip, on keyframes only when they are close enough (decode.py).

Usage: python3 survey.py [--only CLIP...] [--keep]
  Runs `cameras.py assign` first if the game has no clips yet; skips clips with use=false (export renders)
  and clips already surveyed (unless they're listed with --only). --keep keeps old output for other clips.
"""
import glob, json, os, re, shutil, sys
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decode, hrstate

FR, F4, S2, VW = (hrstate.sub(d) for d in ('frames', 'frames_4k', 'src2fps', 'view'))
FRACS = (0.10, 0.25, 0.50, 0.75, 0.90)


def samples(cid, c, a, dur):
    """src2fps/ and view/ from a single decode."""
    vf, out = decode.stamped(1, 1920)
    fast = decode.keys_every(c['path'], 0.5, float(c.get('out') or 0))
    for keys in ([fast, []] if fast else [[]]):
        decode.run(keys + ['-ss', f'{a:.3f}', '-t', f'{dur:.3f}', '-i', c['path'], '-an', '-filter_complex',
                           f'[0:v:0]split[p][q];[p]fps=2:start_time=0,scale=480:-2[thumb];[q]{vf}[view]',
                           '-map', '[thumb]', '-q:v', '5', os.path.join(S2, cid, 't_%04d.jpg'),
                           '-map', '[view]', *out, os.path.join(VW, cid, '%08d.jpg')])
        if len(glob.glob(os.path.join(VW, cid, '*.jpg'))) >= int(dur) - 1:
            return                                    # else keyframes turned out sparser than measured
        for f in glob.glob(os.path.join(VW, cid, '*.jpg')) + glob.glob(os.path.join(S2, cid, '*.jpg')):
            os.remove(f)
    raise RuntimeError(f'{cid}: could not read frames across the whole clip')


def still(c, t, big, small):
    """One full-res and one 1280w still. With keyframes at least every 0.5 s, takes the keyframe at or just
    before t (one decoded frame instead of up to fifteen). Returns the still's true source time."""
    snap = bool(decode.keys_every(c['path'], 0.5, float(c.get('out') or 0)))
    log = decode.run((['-noaccurate_seek'] if snap else []) + ['-ss', f'{t:.3f}', '-i', c['path'],
                     '-filter_complex', '[0:v:0]trim=end_frame=1,showinfo=checksum=0,split[a][b];[b]scale=1280:-2[s]',
                     '-map', '[a]', '-fps_mode', 'passthrough', '-q:v', '2', '-update', '1', big,
                     '-map', '[s]', '-fps_mode', 'passthrough', '-q:v', '3', '-update', '1', small], hw=False, log=True)
    m = re.search(r'pts_time:\s*(-?[\d.]+)', log)
    return round(max(0.0, t + float(m.group(1))), 3) if m else round(t, 3)


def one(item):
    cid, c = item
    a, b = float(c.get('in', 0)), float(c.get('out') or c.get('duration') or 0)
    for d in (FR, F4, S2, VW):
        os.makedirs(os.path.join(d, cid), exist_ok=True)
    samples(cid, c, a, b - a)                          # before the stills: frame_4.jpg marks a clip as surveyed
    times = []
    for k, f in enumerate(FRACS):
        big = os.path.join(F4, cid, f'frame_{k}.jpg')
        times.append(still(c, a + (b - a) * f, big, os.path.join(FR, cid, f'frame_{k}.jpg')))
    json.dump(times, open(os.path.join(FR, cid, 'times.json'), 'w'))      # crops.py labels its boxes with these
    return cid


def main(a):
    only = a[a.index('--only') + 1:] if '--only' in a else None
    if not hrstate.get('media.clips'):
        import cameras
        cameras.assign()
    clips = {k: v for k, v in (hrstate.get('media.clips') or {}).items() if v.get('use', True)}
    unknown = [k for k, v in clips.items() if not v.get('camera')]
    if unknown:
        sys.exit(f'survey: {len(unknown)} clips from unknown cameras (e.g. {unknown[0]}) — add camera profiles first')
    if only:
        todo = {k: clips[k] for k in only}
        for k in todo:
            for d in (FR, F4, S2, VW):
                shutil.rmtree(os.path.join(d, k), ignore_errors=True)
    else:
        if '--keep' not in a:
            for d in (FR, F4, S2, VW):
                for k in os.listdir(d):
                    if k not in clips:
                        shutil.rmtree(os.path.join(d, k), ignore_errors=True)
        todo = {k: v for k, v in clips.items() if not os.path.exists(os.path.join(FR, k, 'frame_4.jpg'))}
    with ThreadPoolExecutor(6) as ex:
        for i, cid in enumerate(ex.map(one, todo.items()), 1):
            if i % 25 == 0:
                print(f'  {i}/{len(todo)}', flush=True)
    print(f'surveyed {len(todo)} clips ({len(clips)} usable in game) → {hrstate.game_dir()}')


if __name__ == '__main__':
    main(sys.argv[1:])
