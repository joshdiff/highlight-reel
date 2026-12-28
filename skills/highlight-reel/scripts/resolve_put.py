"""Put a package from moments.py into the open DaVinci Resolve project: its timelines, and what is known about every moment
on the source clips themselves, so it can be searched and filtered there.

Usage: python3 resolve_put.py PACKAGE.json --project NAME [--dry]
  --project  must be the name of the project that is open; this never opens, closes or creates one

One clip can hold several moments, and a Smart Bin shows whole clips, so keywords on the clip would mix up their players and types.
Every moment therefore gets a subclip of its own, named after the play, with its keywords ("Goal", "#22", "Checked",
"5 stars"), its reason as description, and a colour for the kind of play. Smart Bins work on those. With Preferences > User > Editing >
Automatic Smart Bins > Keywords on, Resolve makes a bin per keyword by itself (the scripting API can't make Smart Bins).
The source clips get duration markers over the same moments, and a red one on the key instant (the shot, the save) for speed ramps and stills.
Flags are left to the person. Timelines are cut from the full originals, not from the subclips, so every edge can be pulled out.
Bins: 01 GAMES has one per game, with FOOTAGE, MOMENTS and _SEQUENCES in it, so one project can hold a season. Packages over several games
and recruiting tapes go in 02 PACKAGES. Smart Bins only search the open project, so a player's season needs its games in one project.
Every clip in a new timeline goes into its game's colour group, named like the game's bin, so one grade covers all of that game's sequences, also in
packages that mix games. The group starts empty; the person grades it on the Color page, in Group Pre-Clip, so fixes on
single clips come after the grade. Group Post-Clip stays empty.
Safe to repeat, and to add a game to a project that has others: a clip already in the project is used where it is, only what was made here is
updated, a person's markers, keywords, colours and timelines are left alone, and a timeline name already taken gets " v2".
Needs Resolve Studio with Preferences > System > General > External scripting set to Local."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import moments, timeline_export as te
from goals_timeline import SHAPES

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


def folder(pool, name, parent):
    return next((f for f in parent.GetSubFolderList() or [] if f.GetName() == name), None) or pool.AddSubFolder(parent, name)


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
            words = [m['type'].capitalize(), m['game'], f"{m['rating']} stars", 'Checked' if m['checked'] else 'Denied before' if m.get('turned_down') else 'To check',
                     *(f"#{p['number']}" for p in m['people'] if p['number'] and m['team'] == 'ours'), *(p['name'] for p in m['people'] if p['name']),
                     *(['Opponents'] if m['team'] == 'opponents' else [])]
            last = max(0, int(float(info(x['path'])['duration']) * fps) - 1)
            step = max(1, round(fps / 29.97)); a = max(0, round((x['start'] - HANDLE_S) * fps))      # an odd first frame sits half a timeline frame off
            c['subclips'].append({'id': m['id'] + (f'+{i}' if i else ''), 'name': f"{moments.label(m)}{' +' if i else ''} - {os.path.splitext(x['clip'])[0]}",
                                  'play': [round(x['start'] * fps), min(last, round(x['end'] * fps))], 'from': a - a % step, 'to': min(last, round((x['end'] + HANDLE_S) * fps)),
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
    a, b = map(int, item.GetThirdPartyMetadata(MOMENT).split('|')[1:3]) if item else (0, 0)
    if item and not (a <= x['play'][0] and b >= x['play'][1]):       # it no longer holds the whole play. It may be in use, so it isn't deleted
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


def colours(p, t):
    """A timeline with a size of its own keeps its own colour settings too, and a grade made under the project's then looks dull: copy them."""
    for k in ('colorScienceMode', 'rcmPresetMode', 'colorSpaceTimeline', 'colorSpaceOutput'):      # in this order: the first decides which others exist
        v = p.GetSetting(k)
        if v and t.GetSetting(k) != v:
            t.SetSetting(k, v)
    k = 'colorScienceMode'; return [f'{t.GetName()}: colour settings differ from the project'] if p.GetSetting(k) and t.GetSetting(k) != p.GetSetting(k) else []


def group(p, t, rows, game):
    """Put the timeline's clips in the colour group of the game they are from → what Resolve refused. Group grades are left as they are."""
    have = {g.GetName(): g for g in p.GetColorGroupsList() or []}; bad = []; got = t.GetItemListInTrack('video', 1) or []
    if len(got) != len(rows):
        return [f'{t.GetName()}: colour groups not set, {len(got)} of {len(rows)} pieces are there']
    for i, r in zip(got, rows):
        name = game[r['path']]
        if name not in have:
            have[name] = p.AddColorGroup(name)
        if not have[name] or not i.AssignToColorGroup(have[name]):
            bad.append(f"{t.GetName()}: {r['mark']} not in the colour group {name}")
    return bad


def timeline(p, pool, name, rows, items, asp):
    """One timeline from the full source clips already in the project → (timeline, what Resolve refused). Built through the API, not
    from the FCPXML: an import adds every source clip again, follows the project's shape and drops the markers."""
    W, H = te.OUT_SIZES[asp]; t = pool.CreateEmptyTimeline(name); bad = []
    if not t:
        return None, [f'{name}: timeline not created']
    p.SetCurrentTimeline(t)
    for k, v in (('useCustomSettings', '1'), ('timelineResolutionWidth', str(W)), ('timelineResolutionHeight', str(H)), ('timelineFrameRate', '29.97')):
        t.SetSetting(k, v)
    if (str(t.GetSetting('timelineResolutionWidth')), str(t.GetSetting('timelineResolutionHeight'))) != (str(W), str(H)):
        bad.append(f'{name}: size is not {W}x{H}')
    if not str(t.GetSetting('timelineFrameRate')).startswith('29.97'):
        bad.append(f"{name}: runs at {t.GetSetting('timelineFrameRate')} fps, not 29.97")
    for r in rows:
        m = te.media_info(r['path']); fps = float(m['fps']); a = round(r['start'] * fps)
        made = pool.AppendToTimeline([{'mediaPoolItem': items[r['path']], 'startFrame': a, 'endFrame': max(a, round(r['end'] * fps) - 1)}])
        if not made or not made[0]:
            bad.append(f"{name}: {r['mark']} not added"); continue
        fill = max(W / m['width'], H / m['height']) / min(W / m['width'], H / m['height'])      # over "fit": no bars
        if fill > 1.001 and not (made[0].SetProperty('ZoomX', fill) and made[0].SetProperty('ZoomY', fill)):
            bad.append(f"{name}: {r['mark']} not enlarged to fill the frame")
        if not t.AddMarker(made[0].GetStart() - t.GetStartFrame(), COLOUR.get(r['mark'].split(' ')[0].lower(), 'Blue'), r['mark'], r['note'], 1, OURS + 'timeline'):
            bad.append(f"{name}: marker {r['mark']}")
    return t, bad


def followed(p, pool, name, f, rows, items, folders, asp):
    """The vertical timeline with follow.py's keyframes. Only an import can carry those (the API can't write them). It has to link to
    the clips that are already here; when it doesn't, it is taken out again and → (None, why)."""
    W, H = te.OUT_SIZES[asp]; every = lambda: {i.GetUniqueId(): i for i in clips(pool.GetRootFolder())}; before = every(); ours = {items[r['path']].GetUniqueId() for r in rows}
    shape = {k: p.GetSetting(k) for k in ('timelineResolutionWidth', 'timelineResolutionHeight')}
    t = pool.ImportTimelineFromFile(f, {'timelineName': name, 'importSourceClips': False, 'sourceClipsFolders': folders}); why = 'not imported'
    if t:
        for k, v in (('useCustomSettings', '1'), ('timelineResolutionWidth', str(W)), ('timelineResolutionHeight', str(H))):
            t.SetSetting(k, v)
        got = t.GetItemListInTrack('video', 1) or []; linked = [i.GetMediaPoolItem() for i in got]
        why = f'{len(got)} of {len(rows)} pieces came in' if len(got) != len(rows) else 'not linked to the clips in the project' if not all(
            m and m.GetUniqueId() in ours for m in linked) else 'wrong size' if (str(t.GetSetting('timelineResolutionWidth')), str(t.GetSetting('timelineResolutionHeight'))) != (str(W), str(H)) \
            else 'wrong frame rate' if not str(t.GetSetting('timelineFrameRate')).startswith('29.97') else ''
    for k, v in shape.items():                   # the import gives the whole project the vertical size
        if v and str(p.GetSetting(k)) != str(v):
            p.SetSetting(k, str(v))
    if why:
        if t:
            pool.DeleteTimelines([t])
        extra = [i for k, i in every().items() if k not in before]
        if extra:
            pool.DeleteClips(extra)              # only what this import brought in
        return None, why
    t.SetStartTimecode('01:00:00:00')            # like the timelines Resolve makes itself
    for i, r in zip(got, rows):
        t.AddMarker(i.GetStart() - t.GetStartFrame(), COLOUR.get(r['mark'].split(' ')[0].lower(), 'Blue'), r['mark'], r['note'], 1, OURS + 'timeline')
    return t, ''


def put(resolve, d, project):
    p = resolve.GetProjectManager().GetCurrentProject()
    if not p or p.GetName() != project:
        sys.exit(f"resolve_put: the open project is \"{p.GetName() if p else 'none'}\", not \"{project}\". Open the right one first")
    if not p.GetTimelineCount():                 # Resolve only takes 29.97 on a project that has no timeline yet
        p.SetSetting('timelineFrameRate', '29.97')
    rate = p.GetSetting('timelineFrameRate')
    if not str(rate).startswith('29.97'):
        sys.exit(f'resolve_put: "{project}" runs at {rate} fps, not 29.97, and that can\'t be changed once it has timelines. Nothing was added. Use a new project')
    pool = p.GetMediaPool(); before = p.GetCurrentTimeline(); was = pool.GetCurrentFolder(); root = pool.GetRootFolder()
    is_sub = lambda i: bool(i.GetThirdPartyMetadata(MOMENT))          # a subclip has its source's file path too
    every = clips(root); known = {}
    for i in every:                              # a copy already in the project is used where it is, whichever bin that is
        f = i.GetClipProperty('File Path')
        if f and not is_sub(i):
            known.setdefault(f, i)
    subs = {i.GetThirdPartyMetadata(MOMENT).split('|')[0]: i for i in every if is_sub(i)}
    want = wanted(d); games = {}; bad = []
    for m in d['moments']:
        for x in m['parts']:
            games.setdefault(m['game'], set()).add(x['path'])
    for game, paths in sorted(games.items()):
        home = folder(pool, game, folder(pool, '01 GAMES', root)); missing = sorted(f for f in paths if f not in known)
        if missing:
            pool.SetCurrentFolder(folder(pool, 'FOOTAGE', home))
            for i in pool.ImportMedia(missing) or []:
                known[i.GetClipProperty('File Path')] = i
        pool.SetCurrentFolder(folder(pool, 'MOMENTS', home))
        for f in sorted(paths):
            if f not in known:
                bad.append(f'{os.path.basename(f)}: not imported'); continue
            bad += [f'{os.path.basename(f)}: {x}' for x in mark(known[f], want[f])]
            for x in want[f]['subclips']:
                bad += [f'{os.path.basename(f)}: {y}' for y in subclip(resolve.GetMediaStorage(), f, x, subs)]
    taken = {p.GetTimelineByIndex(i + 1).GetName() for i in range(p.GetTimelineCount())}; made = []
    if len(games) == 1 and d['kind'] not in ('recruiting', 'season'):
        bin_ = folder(pool, '_SEQUENCES', folder(pool, next(iter(games)), folder(pool, '01 GAMES', root)))
    else:
        bin_ = folder(pool, {'recruiting': 'Recruiting', 'season': 'Season'}.get(d['kind'], 'Weekend'), folder(pool, '02 PACKAGES', root))
        if d['kind'] == 'recruiting':
            who = next((x for m in d['moments'] for x in m['people'] if x['number'] == d['player'] or d['player'].casefold() in x['name'].casefold()), {'number': d['player'], 'name': ''})
            bin_ = folder(pool, f"#{who['number']} {who['name']}".strip(), bin_)
    pool.SetCurrentFolder(bin_)
    rows = [r for r in d['rows'] if r['path'] in known]
    for name in d['timelines']:
        free, n = name, 2
        while free in taken:
            free = f'{name} v{n}'; n += 1
        asp = SHAPES[name.rsplit(' ', 1)[-1].lower()]; t = None
        if asp == '9:16' and len(rows) == len(d['rows']) and any(r.get('keys') for r in rows):
            t, why = followed(p, pool, free, d['timelines'][name], rows, known, [b for g in games for b in [folder(pool, 'FOOTAGE', folder(pool, g, folder(pool, '01 GAMES', root)))]], asp)
            if not t:
                bad.append(f'{free}: the framing that follows the play did not come in ({why}), so this one is a centred crop')
        if not t:
            t, refused = timeline(p, pool, free, rows, known, asp); bad += refused
        if t:
            made.append(free); taken.add(free); bad += colours(p, t) + group(p, t, rows, {x['path']: m['game'] for m in d['moments'] for x in m['parts']})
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
