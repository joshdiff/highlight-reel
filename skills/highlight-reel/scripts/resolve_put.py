"""Put a package from moments.py into the open DaVinci Resolve project: its timelines, and what is known about every moment
on the source clips themselves, so it can be searched and filtered there.

Usage: python3 resolve_put.py PACKAGE.json --project NAME [--dry]
  --project  must be the name of the project that is open; this never opens, closes or creates one

On each source clip: a marker per moment (its length is the play; the note says result, rating, evidence), a small marker on the
key instant (the shot, the save) for speed ramps and stills, and Keywords such as "Goal", "#22", "Checked", "5 stars" for Smart Bins.
Clips go in FOOTAGE and timelines in _SEQUENCES. Safe to repeat: only markers made here are replaced, a person's markers,
keywords, colours and timelines are left alone, and a timeline name already taken gets " v2".
Needs Resolve Studio with Preferences > System > General > External scripting set to Local."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import moments, timeline_export as te

COLOUR = {'goal': 'Green', 'assist': 'Mint', 'save': 'Yellow', 'keeper claim': 'Yellow', 'shot': 'Sky', 'tackle': 'Purple', 'interception': 'Purple',
          'block': 'Purple', 'clearance': 'Purple', 'celebration': 'Pink'}       # everything else Blue; key instant Red
NOTED = 'highlight-reel keywords'                # which keywords were added here, kept on the clip
OURS = 'hr:'                                     # customData of the markers made here


def connect():
    base = '/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting'
    os.environ.setdefault('RESOLVE_SCRIPT_API', base)
    os.environ.setdefault('RESOLVE_SCRIPT_LIB', '/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so')
    sys.path.append(os.path.join(os.environ['RESOLVE_SCRIPT_API'], 'Modules'))
    try:
        import DaVinciResolveScript as dvr
        r = dvr.scriptapp('Resolve')
    except ImportError:
        r = None
    if not r:
        sys.exit('resolve_put: Resolve is not answering. Is it open, and is External scripting set to Local?')
    return r


def folder(pool, name):
    root = pool.GetRootFolder()
    return next((f for f in root.GetSubFolderList() if f.GetName() == name), None) or pool.AddSubFolder(root, name)


def clips(f):
    """Every item in a bin and the bins inside it."""
    out = list(f.GetClipList() or [])
    for sub in f.GetSubFolderList() or []:
        out += clips(sub)
    return out


def wanted(d, info=te.media_info):
    """path → {markers: {frame: (colour, name, note, frames, id)}, keywords}. A moment over two clips is marked on both.
    Clips of the package get every moment the library knows on them, so a second package doesn't erase the first one's markers."""
    out = {}; used = {x['path'] for m in d['moments'] for x in m['parts']}
    for m in d.get('on_clips') or d['moments']:
        for i, x in enumerate(m['parts']):
            if x['path'] not in used:
                continue
            fps = float(info(x['path'])['fps']); c = out.setdefault(x['path'], {'markers': {}, 'keywords': []})

            def put(t, *what):
                n = max(0, round(t * fps))
                while n in c['markers']:         # Resolve keeps one marker per frame
                    n += 1
                c['markers'][n] = what
            put(x['start'], COLOUR.get(m['type'], 'Blue'), moments.label(m) + (' +' if i else ''), moments.note(m), max(1, round((x['end'] - x['start']) * fps)), OURS + m['id'])
            if m['key'] is not None and x['clip'] == m['clip'] and x['start'] < m['key'] <= x['end']:
                put(m['key'], 'Red', f"{m['type'].capitalize()}: key instant", '', 1, OURS + m['id'] + '#key')
            c['keywords'] += [m['type'].capitalize(), m['game'], f"{m['rating']} stars", 'Checked' if m['checked'] else 'To check',
                              *(f"#{p['number']}" for p in m['people'] if p['number'] and m['team'] == 'ours'), *(p['name'] for p in m['people'] if p['name']),
                              *(['Opponents'] if m['team'] == 'opponents' else [])]
    for c in out.values():
        c['keywords'] = list(dict.fromkeys(c['keywords']))
    return out


def mark(item, c):
    """→ what Resolve refused."""
    bad = []; theirs = {}
    for n, x in (item.GetMarkers() or {}).items():
        if str(x.get('customData', '')).startswith(OURS):
            item.DeleteMarkerByCustomData(x['customData'])
        else:
            theirs[int(n)] = x
    for n, (colour, name, text, frames, key) in sorted(c['markers'].items()):
        while n in theirs or n in (item.GetMarkers() or {}):
            n += 1
        if not item.AddMarker(n, colour, name, text, frames, key):
            bad.append(name)
    split = lambda x: [k.strip() for k in (x or '').split(',') if k.strip()]
    mine = split(item.GetThirdPartyMetadata(NOTED))          # written by an earlier run, and perhaps corrected since
    old = [k for k in split(item.GetMetadata('Keywords')) if k not in mine]
    if not item.SetMetadata('Keywords', ', '.join(dict.fromkeys(old + c['keywords']))):
        return bad + ['keywords']
    if not item.SetThirdPartyMetadata(NOTED, ', '.join(k for k in c['keywords'] if k not in old)):
        bad.append('the note of which keywords were added here')
    return bad


def put(resolve, d, project):
    p = resolve.GetProjectManager().GetCurrentProject()
    if not p or p.GetName() != project:
        sys.exit(f"resolve_put: the open project is \"{p.GetName() if p else 'none'}\", not \"{project}\". Open the right one first")
    pool = p.GetMediaPool(); before = p.GetCurrentTimeline(); was = pool.GetCurrentFolder(); footage, sequences = folder(pool, 'FOOTAGE'), folder(pool, '_SEQUENCES')
    have = lambda: {i.GetClipProperty('File Path'): i for i in clips(pool.GetRootFolder()) if i.GetClipProperty('File Path')}
    want = wanted(d); known = have(); missing = [f for f in want if f not in known]
    if missing:
        pool.SetCurrentFolder(footage); pool.ImportMedia(missing); known = have()
    bad = [f'{os.path.basename(f)}: not imported' for f in want if f not in known]
    for f, c in want.items():
        if f in known:
            bad += [f'{os.path.basename(f)}: {x}' for x in mark(known[f], c)]
    taken = {p.GetTimelineByIndex(i + 1).GetName() for i in range(p.GetTimelineCount())}; made = []
    pool.SetCurrentFolder(sequences)
    for name, f in d['timelines'].items():
        free, n = name, 2
        while free in taken:
            free = f'{name} v{n}'; n += 1
        t = pool.ImportTimelineFromFile(f, {'timelineName': free, 'importSourceClips': True})
        if t:
            made.append(free); taken.add(free)
        else:
            bad.append(f'{free}: timeline not imported')
    stray = [i for i in sequences.GetClipList() or [] if i.GetClipProperty('File Path')]
    if stray:
        pool.MoveClips(stray, footage)
    pool.SetCurrentFolder(was)
    if before:
        p.SetCurrentTimeline(before)
    resolve.GetProjectManager().SaveProject()
    return made, len([f for f in want if f in known]), bad


def main(a):
    if not a or '--project' not in a and '--dry' not in a:
        sys.exit(__doc__)
    d = json.load(open(a[0]))
    if '--dry' in a:
        for f, c in wanted(d).items():
            print(os.path.basename(f), '|', ', '.join(c['keywords']))
            for n, m in sorted(c['markers'].items()):
                print(f'  frame {n}: {m[0]}, {m[1]}, {m[3]} frames')
        return
    made, n, bad = put(connect(), d, a[a.index('--project') + 1])
    print(f"Marked {n} clips. Timelines: {', '.join(made) or 'none'}")
    if bad:
        sys.exit('Resolve refused:\n  ' + '\n  '.join(bad))


if __name__ == '__main__':
    main(sys.argv[1:])
