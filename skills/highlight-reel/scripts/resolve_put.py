"""Put a package from moments.py into the open DaVinci Resolve project: its timelines, and what is known about every moment
on the source clips themselves, so it can be searched and filtered there.

Usage: python3 resolve_put.py PACKAGE.json --project NAME [--dry]
  --project  must be the name of the project that is open; this never opens, closes or creates one

One clip can hold several moments, and a Smart Bin shows whole clips, so keywords on the clip would mix up their players and types.
Every moment therefore gets a subclip of its own, in the bin MOMENTS: named after the play, with its keywords ("Goal", "#22", "Checked",
"5 stars"), its reason as description, and a colour for the kind of play. Smart Bins work on those. With Preferences > User > Editing >
Automatic Smart Bins > Keywords on, Resolve makes a bin per keyword by itself (the scripting API can't make Smart Bins).
The source clips get duration markers over the same moments, and a red one on the key instant (the shot, the save) for speed ramps and stills.
Flags are left to the person. Timelines are cut from the full originals, not from the subclips, so every edge can be pulled out.
Sources go in FOOTAGE and timelines in _SEQUENCES. Safe to repeat: only what was made here is updated, a person's markers, keywords, colours
and timelines are left alone, and a timeline name already taken gets " v2".
Needs Resolve Studio with Preferences > System > General > External scripting set to Local."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import moments, timeline_export as te

COLOUR = {**dict.fromkeys(('goal', 'assist'), 'Green'), **dict.fromkeys(('save', 'keeper claim'), 'Yellow'), 'celebration': 'Pink',
          **dict.fromkeys(('tackle', 'interception', 'block', 'clearance'), 'Purple')}      # other attacking play Blue, key instant Red; the names are marker AND clip colours
OURS = 'hr:'                                     # customData of the markers made here
MOMENT, NOTED = 'highlight-reel moment', 'highlight-reel keywords'       # on our subclips: which moment and range, which keywords we wrote
HANDLE_S = 1.0                                   # extra at both ends of a subclip, so it can be trimmed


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
    """path → {markers: {frame: (colour, name, note, frames, id)}, subclips: [...]}. A moment over two clips is marked on both.
    Clips of the package get every moment the library knows on them, so a second package doesn't erase the first one's markers."""
    out = {}; used = {x['path'] for m in d['moments'] for x in m['parts']}
    for m in d.get('on_clips') or d['moments']:
        for i, x in enumerate(m['parts']):
            if x['path'] not in used:
                continue
            fps = float(info(x['path'])['fps']); c = out.setdefault(x['path'], {'markers': {}, 'subclips': []})

            def put(t, *what):
                n = max(0, round(t * fps))
                while n in c['markers']:         # Resolve keeps one marker per frame
                    n += 1
                c['markers'][n] = what
            put(x['start'], COLOUR.get(m['type'], 'Blue'), moments.label(m) + (' +' if i else ''), moments.note(m), max(1, round((x['end'] - x['start']) * fps)), OURS + m['id'])
            if m['key'] is not None and x['clip'] == m['clip'] and x['start'] < m['key'] <= x['end']:
                put(m['key'], 'Red', f"{m['type'].capitalize()}: key instant", '', 1, OURS + m['id'] + '#key')
            words = [m['type'].capitalize(), m['game'], f"{m['rating']} stars", 'Checked' if m['checked'] else 'To check',
                     *(f"#{p['number']}" for p in m['people'] if p['number'] and m['team'] == 'ours'), *(p['name'] for p in m['people'] if p['name']),
                     *(['Opponents'] if m['team'] == 'opponents' else [])]
            last = max(0, int(float(info(x['path'])['duration']) * fps) - 1)
            c['subclips'].append({'id': m['id'] + (f'+{i}' if i else ''), 'name': f"{moments.label(m)}{' +' if i else ''} - {os.path.splitext(x['clip'])[0]}",
                                  'from': max(0, round((x['start'] - HANDLE_S) * fps)), 'to': min(last, round((x['end'] + HANDLE_S) * fps)),
                                  'colour': COLOUR.get(m['type'], 'Blue'), 'note': moments.note(m), 'keywords': list(dict.fromkeys(words))})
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
    return bad


split = lambda x: [k.strip() for k in (x or '').split(',') if k.strip()]


def subclip(storage, path, x, have):
    """Make or update one moment's subclip in the current bin → what Resolve refused."""
    stamp = f"{x['id']}|{x['from']}|{x['to']}"; item = have.get(x['id'])
    if item and item.GetThirdPartyMetadata(MOMENT) != stamp:         # the person moved its edges: it may be in use, so it isn't deleted
        item.SetMetadata('Keywords', 'Replaced'); item.SetThirdPartyMetadata(MOMENT, 'replaced'); item = None
    if not item:
        made = storage.AddItemListToMediaPool([{'media': path, 'startFrame': x['from'], 'endFrame': x['to']}])
        if not made:
            return ['subclip ' + x['name']]
        item = made[0]; item.SetThirdPartyMetadata(MOMENT, stamp); item.SetClipColor(x['colour'])
    old = split(item.GetMetadata('Keywords')); mine = split(item.GetThirdPartyMetadata(NOTED)); old = [k for k in old if k not in mine]
    done = [item.SetName(x['name']), item.SetMetadata('Keywords', ', '.join(dict.fromkeys(old + x['keywords']))), item.SetMetadata('Description', x['note']),
            item.SetThirdPartyMetadata(NOTED, ', '.join(k for k in x['keywords'] if k not in old))]
    return [] if all(done) else ['details of subclip ' + x['name']]


def put(resolve, d, project):
    p = resolve.GetProjectManager().GetCurrentProject()
    if not p or p.GetName() != project:
        sys.exit(f"resolve_put: the open project is \"{p.GetName() if p else 'none'}\", not \"{project}\". Open the right one first")
    pool = p.GetMediaPool(); before = p.GetCurrentTimeline(); was = pool.GetCurrentFolder(); footage, sequences = folder(pool, 'FOOTAGE'), folder(pool, '_SEQUENCES'); subs = folder(pool, 'MOMENTS')
    is_sub = lambda i: bool(i.GetThirdPartyMetadata(MOMENT))          # a subclip has its source's file path too
    have = lambda: {i.GetClipProperty('File Path'): i for i in clips(pool.GetRootFolder()) if i.GetClipProperty('File Path') and not is_sub(i)}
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
    stray = [i for i in sequences.GetClipList() or [] if i.GetClipProperty('File Path') and not is_sub(i)]
    if stray:
        pool.MoveClips(stray, footage)
    pool.SetCurrentFolder(subs)                  # last, so that the timelines can only link to the full clips
    known_subs = {i.GetThirdPartyMetadata(MOMENT).split('|')[0]: i for i in clips(pool.GetRootFolder()) if is_sub(i)}
    for f, c in want.items():
        for x in c['subclips']:
            bad += [f'{os.path.basename(f)}: {y}' for y in subclip(resolve.GetMediaStorage(), f, x, known_subs)]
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
            print(os.path.basename(f))
            for n, m in sorted(c['markers'].items()):
                print(f'  marker at frame {n}: {m[0]}, {m[1]}, {m[3]} frames')
            for x in c['subclips']:
                print(f"  subclip {x['from']}-{x['to']}: {x['colour']}, {x['name']} | {', '.join(x['keywords'])}")
        return
    made, n, bad = put(connect(), d, a[a.index('--project') + 1])
    print(f"Marked {n} clips. Timelines: {', '.join(made) or 'none'}")
    if bad:
        sys.exit('Resolve refused:\n  ' + '\n  '.join(bad))


if __name__ == '__main__':
    main(sys.argv[1:])
