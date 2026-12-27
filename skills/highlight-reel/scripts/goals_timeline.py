"""Draft Resolve timelines of a reviewed game's approved goals: one vertical (9:16), one wide (16:9).

Usage: python3 goals_timeline.py REVIEW_DIR [--name NAME] [--out DIR]
  REVIEW_DIR   the reel's folder in $HR_HOME/review/<game>/reels/ (review.py)
Writes <out>/<name> wide.fcpxml and <name> vertical.fcpxml (default out: REVIEW_DIR/timelines).

Each goal is the ORIGINAL file where it is, trimmed in the timeline to the reviewed start and end, so every edge can be
pulled out again in Resolve. A marker says who scored, if known. The vertical one starts as a centred crop that
fills the frame; reframing (Smart Reframe, or by hand) happens in Resolve. Colour stays as the camera recorded it.
Import like timeline_export.py's files: importSourceClips=True, a timeline name that doesn't exist yet."""
import json, os, sys
from fractions import Fraction
from urllib.parse import quote
from xml.sax.saxutils import quoteattr
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrstate, review, timeline_export as te

SHAPES = {'wide': '16:9', 'vertical': '9:16'}


def build(goals, name, asp):
    TW, TH = te.OUT_SIZES[asp]
    res = [f'<format id="tl" frameDuration="1001/30000s" width="{TW}" height="{TH}"/>']
    assets, spine, offset = {}, [], Fraction(0)
    for g in goals:
        if g['path'] not in assets:
            m = te.media_info(g['path']); i = len(assets); assets[g['path']] = (f'a{i}', f'f{i}', m)
            res.append(f'<format id="f{i}" frameDuration="{te.rt(m["frame"])}" width="{m["width"]}" height="{m["height"]}"/>'
                       f'<asset id="a{i}" name={quoteattr(g["clip"])} start="{te.rt(m["start"])}" duration="{te.rt(m["duration"])}" '
                       f'hasVideo="1" hasAudio="{int(m["audio"])}" format="f{i}">'
                       f'<media-rep kind="original-media" src="file://{quote(g["path"])}"/></asset>')
        aid, fid, m = assets[g['path']]
        snap = lambda t: Fraction(round(Fraction(t).limit_denominator(100000) / m['frame'])) * m['frame']
        a = snap(g['start']); dur = te.tl(snap(min(g['end'], float(m['duration']))) - a); at = te.rt(m['start'] + a)
        fill = max(TW / m['width'], TH / m['height']) / min(TW / m['width'], TH / m['height'])      # over "fit"
        keys = [{'t': 0, 'pan': 0, 'tilt': 0, 'zoom': fill}] if fill > 1.001 else []
        mark = 'Goal' + (f" #{g['number']}" if g.get('number') else '')
        spine.append(f'<asset-clip ref="{aid}" name={quoteattr(g["clip"])} offset="{te.rt(offset)}" start="{at}" '
                     f'duration="{te.rt(dur)}" format="{fid}" tcFormat="NDF"><marker start="{at}" duration="1001/30000s" '
                     f'value={quoteattr(mark)}/>{te.transform_xml(keys, m["start"], TH)}</asset-clip>')
        offset += dur
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.10">'
            f'<resources>{"".join(res)}</resources><library><event name={quoteattr(name)}><project name={quoteattr(name)}>'
            f'<sequence format="tl" duration="{te.rt(offset)}" tcStart="0s" tcFormat="NDF"><spine>{"".join(spine)}</spine>'
            '</sequence></project></event></library></fcpxml>\n'), float(offset)


def main(a):
    opt = lambda k: a[a.index(k) + 1] if k in a else None
    if not a or a[0].startswith('-') or not os.path.isfile(os.path.join(a[0], 'tags.json')):
        sys.exit(__doc__)
    s = hrstate._read(os.path.join(a[0], 'setup.json'), {}); rv = review.Review(a[0], s); goals = rv.goals(rv.plays())
    if not goals:
        sys.exit('goals_timeline: no approved goals by our team in this review')
    gone = [g['path'] for g in goals if not os.path.exists(g['path'])]
    if gone:
        sys.exit('goals_timeline: these originals are missing (is the drive connected?):\n  ' + '\n  '.join(gone))
    name = opt('--name') or 'Goals'; out = opt('--out') or os.path.join(a[0], 'timelines'); os.makedirs(out, exist_ok=True)
    for shape, asp in SHAPES.items():
        xml, total = build(goals, f'{name} {shape}', asp); f = os.path.join(out, f'{name} {shape}.fcpxml')
        open(f, 'w', encoding='utf-8').write(xml); print(f'{f}  {asp}, {len(goals)} goals, {total:.1f} s')
    print(json.dumps([{k: g[k] for k in ('clip', 'start', 'end', 'number')} for g in goals], indent=1))


if __name__ == '__main__':
    main(sys.argv[1:])
