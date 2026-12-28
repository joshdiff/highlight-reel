"""Photos from a package: for every moment the sharpest frame around its key instant (the shot, the save), from the original file.

Usage: python3 stills.py PACKAGE.json --out DIR [--type goal,save] [--clip 0123] [--around 0.3] [--at CLIP=X,Y]
  PACKAGE.json  from moments.py
  --around      how far from the key instant to look, in seconds each way
  --at          where the player is in that clip, 0 to 1 from the left and from the top: --at 0123=0.62,0.55

Writes <nn> <moment> - <clip>.png, the whole picture, and the same cropped to 16x9, 4x5 and 9x16 around the player. The crops need to know
where the player is: from --at, or from the framing follow.py put in the package. Without either only the whole picture is written.
Sharpness is measured around that place, else in the middle. LOOK at every one: the sharpest frame isn't always the best moment.
The colours are as shot (16-bit, nothing graded), so Log footage looks flat. Resolve's scripting can't hand out a group grade, so to have
it, put the picture in the project like a clip, in the game's colour group, or grab a still there at the time this prints."""
import argparse, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decode, hrstate, moments
import timeline_export as te

CROPS = {'16x9': (16 / 9, 0.72), '4x5': (4 / 5, 0.72), '9x16': (9 / 16, 0.72)}      # shape, share of the picture's height: players big enough, 4K still sharp
LOOK = 1920                                      # frames are compared at this width
FAR = 0.3                                        # a frame at the edge of the search has to be this much sharper than one on the key instant


def place(r, t, said):
    """Where the player is at t, as (x, y) from 0 to 1, or None."""
    hit = next((v for k, v in said.items() if k in r['clip']), None)
    if hit:
        return hit
    if not r.get('keys'):
        return None
    k = te.key_at(r['keys'], t); return 0.5 - k['pan'] / (te.OUT_SIZES['9:16'][0] * k['zoom']), 0.55      # Resolve's pan is in pixels of the vertical timeline


def sharpest(path, info, key, around, at):
    """(first second of the search, number of the frame in it, its time)."""
    import cv2, numpy as np
    fps = float(info['fps']); first = max(0, key - around); n = round((key + around - first) * fps); h = round(LOOK * info['height'] / info['width'] / 2) * 2
    raw = decode.run(['-ss', f'{first:.4f}', '-i', path, '-frames:v', str(n), '-vf', f'scale={LOOK}:{h}', '-pix_fmt', 'gray', '-f', 'rawvideo', '-'], capture=True)
    pics = np.frombuffer(raw, np.uint8).reshape(-1, h, LOOK); x, y = at or (0.5, 0.5); w, t = (0.14, 0.25) if at else (0.25, 0.25)
    box = (slice(int(max(0, y - t) * h), int(min(1, y + t) * h)), slice(int(max(0, x - w) * LOOK), int(min(1, x + w) * LOOK)))
    score = [cv2.Laplacian(cv2.GaussianBlur(p[box], (3, 3), 0), cv2.CV_64F).var() * (1 - FAR * min(1, abs(first + i / fps - key) / around)) for i, p in enumerate(pics)]
    if not score:
        raise RuntimeError('no picture at that time')
    i = int(np.argmax(score)); return first, i, first + i / fps


def crop(info, at, ratio, share):
    W, H = info['width'], info['height']; h = H * share; w = h * ratio
    if w > W:
        w, h = W, W / ratio
    w, h = int(w) // 2 * 2, int(h) // 2 * 2
    return f'crop={w}:{h}:{int(min(max(0, at[0] * W - w / 2), W - w))}:{int(min(max(0, at[1] * H - h / 2), H - h))}:exact=1'


def main():
    ap = argparse.ArgumentParser(usage=__doc__.split('Usage: ')[1]); ap.add_argument('package'); ap.add_argument('--out', required=True)
    ap.add_argument('--type'); ap.add_argument('--clip'); ap.add_argument('--around', type=float, default=0.3); ap.add_argument('--at', action='append', default=[])
    o = ap.parse_args(); d = hrstate._read(o.package, None)
    if not d or 'moments' not in d:
        sys.exit('stills: that is not a package from moments.py')
    try:
        said = {k: tuple(float(v) for v in xy.split(',')) for k, _, xy in (a.partition('=') for a in o.at)}; assert all(k and len(v) == 2 for k, v in said.items())
    except (ValueError, AssertionError):
        sys.exit('stills: --at should be CLIP=X,Y, such as 0123=0.62,0.55')
    todo = [m for m in d['moments'] if m['key'] is not None and (not o.type or m['type'] in o.type.split(',')) and (not o.clip or o.clip in m['clip'])]
    if not todo:
        sys.exit('stills: no moment with a key instant fits that')
    os.makedirs(o.out, exist_ok=True); failed = []
    for n, m in enumerate(todo, 1):
        path = next(x['path'] for x in m['parts'] if x['clip'] == m['clip']); name = f"{n:02d} {moments.label(m)} - {os.path.splitext(m['clip'])[0]}".replace('/', '-')
        try:
            r = next((r for r in d['rows'] if r['path'] == path and r['start'] <= m['key'] <= r['end']), {'clip': m['clip'], 'beats': []}); info = te.media_info(path)
            key = next((b['key'] for b in r['beats'] if b['type'] == m['type'] and b['key'] is not None and abs(b['key'] - m['key']) < 3), m['key'])      # --strike in follow.py corrects it
            first, i, t = sharpest(path, info, key, o.around, place(r, key, said)); at = place(r, t, said)
            for shape, cut in [('', '')] + [(' ' + s, ',' + crop(info, at, *c)) for s, c in (CROPS.items() if at else ())]:
                f = os.path.join(o.out, name + shape + '.png')
                if os.path.exists(f):
                    print(f'{os.path.basename(f)} is already there, left as it is'); continue
                decode.run(['-ss', f'{first:.4f}', '-i', path, '-frames:v', '1', '-vf', f"select=eq(n\\,{i}){',format=gbrp16le' + cut}", '-pix_fmt', 'rgb48be', '-update', '1', f])
            print(f"{name}: {t:.2f} s, {t - key:+.2f} from the key instant" + ('' if at else '. Whole picture only: add --at to get crops'), flush=True)
        except Exception as e:
            failed.append(f'{name}: {str(e)[:300]}')
    if failed:
        sys.exit('NOT WRITTEN:\n  ' + '\n  '.join(failed))


if __name__ == '__main__':
    main()
