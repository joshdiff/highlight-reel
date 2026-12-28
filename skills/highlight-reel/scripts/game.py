"""Where a game stands on its way to a video, and whose turn it is. Only reads: it sends nothing and changes nothing.

Usage: python3 game.py CLIPS_DIR       one game
       python3 game.py                 every game that was reviewed on this computer

Prints each step with "x" when it is done, then NEXT with "you" or "claude". It can't see into Resolve: whether the package is in the project,
graded or exported is for the person to say."""
import glob, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cameras, closer, hrstate, moments, review, setup

ALIVE_S = 300                                    # a scan that wrote nothing for this long has stopped


def goals_open(plays):
    """Goals that are ours, or might be, and that the person hasn't answered. Not a second entry of a goal they did answer, nor one that only
    might be ours and that the second look saw miss."""
    said = [p for p in plays.values() if p['action'] == 'goal' and (p['tag'] or p['decision'])]
    return [p for p in plays.values() if p['action'] == 'goal' and p not in said and (p['team'] == 'ours' or p['doubt'] and (p['second'] or {}).get('outcome', 'goal') == 'goal')
            and not any(p['clip'] == q['clip'] and min(p['end'], q['end']) > max(p['start'], q['start']) for q in said)]


def game_of(reel, src=None):
    """The game's name in the library: moments.py takes it from the folder the clips are in, or the one above."""
    d = src or os.path.dirname(next(iter(hrstate._read(os.path.join(reel, 'tags.json'), {}).values()), {}).get('path', ''))
    names = (os.path.basename(d), os.path.basename(os.path.dirname(d)))
    return next((n for n in names if n[:4].isdigit() and n[4:5] == '-'), names[0])


def saved(lib, new, rid):
    """Does the library hold this review's answers? A play another review of the game confirmed may stand in for one of these."""
    bare = lambda m: {k: v for k, v in m.items() if k not in ('reel', 'people')}; have = {m['id']: m for m in lib}; alone = all(m['reel'] == rid for m in lib)
    return all(m['id'] in have and bare(have[m['id']]) == bare(m) and (not alone or have[m['id']]['people'] == m['people']) or not alone and m['id'] not in have
               for m in new) and {m['id'] for m in lib if m['reel'] == rid} <= {m['id'] for m in new}


def status(base, src=None):
    """([(done, text)], who is next, what)"""
    out = []; step = lambda ok, text: out.append((bool(ok), text)); s = hrstate._read(os.path.join(base, 'last.json'), None)
    files = [os.path.basename(f) for f in cameras.files_in([src])] if src and os.path.isdir(src) else []
    if src and not files:
        return out, 'you', f'Put the clips in {src} (or connect the drive)'
    if not s:
        step(False, 'game filled in on the review page')
        return out, 'claude' if not os.path.isdir(base) else 'you', 'Open the review page (review.py)' if not os.path.isdir(base) else 'Fill in the review page and press Start'
    reel = os.path.join(base, 'reels', setup.reel_id(s)); at = lambda n: os.path.join(reel, n)
    step(True, f"game filled in: {s.get('title') or s.get('team') or s.get('kind')}")
    tags = hrstate._read(at('tags.json'), {}); run = hrstate._read(at('progress.json'), {}); names = files or list(run.get('clips') or tags)
    seen = [n for n in names if review.checked(tags.get(n, {}))]; bad = [n for n, c in (run.get('clips') or {}).items() if c['stage'] == 'failed']
    step(names and len(seen) == len(names), f'{len(seen)} of {len(names)} clips scanned' + (f", failed: {', '.join(bad)}" if bad else ''))
    if len(seen) < len(names):
        if run.get('running') and time.time() - run.get('now', 0) < ALIVE_S:
            return out, 'wait', 'The scan is running'
        new = len(names) - len(seen)
        return out, 'you', f'{new} clip{"s" * (new > 1)} not scanned. Pressing Start on the review page scans what is missing; with changed answers it sends everything again'
    rv = review.Review(reel, s); plays = rv.plays(); second = hrstate._read(at('closer.json'), {})
    left = [p for p in closer.candidates(plays) if p['id'] not in second and not p['tag'] and not p['decision']]
    step(not left, 'second look done' if not left else f'second look: {len(left)} plays left')
    if left:
        return out, 'claude', f'Run the second look: closer.py "{reel}"'
    waiting = goals_open(plays); done = os.path.exists(at('picks.json'))
    step(done and not waiting, f"review: {sum(p['action'] == 'goal' and (p['tag'] == 'right' or p['decision'] in review.IN_REEL) for p in plays.values())} goals confirmed"
         + (f", {len(waiting)} without an answer: " + ', '.join(f"{p['clip']} at {p['start']:.0f} s" for p in waiting) if waiting else '') + ('' if done else ', "Finish review" not pressed'))
    if waiting or not done:
        return out, 'you', 'Answer the goals on the review page, then press Finish review'
    game = game_of(reel, src); f = os.path.join(moments.DIR, hrstate.slug(game) + '.json'); rid = os.path.basename(reel)
    lib = hrstate._read(f, {}).get('moments', []); mine = any(m['reel'] == rid for m in lib); fresh = saved(lib, moments.from_review(rv, game), rid)
    step(mine and fresh, f'{len(lib)} moments in the library' if mine and fresh else 'library: your answers changed since it was saved' if mine else 'not in the library yet')
    if not mine or not fresh:
        return out, 'claude', f'Save it to the library: moments.py add "{reel}"'
    packs = []
    for p in sorted(glob.glob(os.path.join(hrstate.HOME, 'packages', '*.json'))):
        d = hrstate._read(p, {})
        if d.get('kind') != 'pick' and any(m['game'] == game for m in d.get('moments', [])):
            tall = any('ertical' in t for t in d.get('timelines', {})); keys = any(r.get('keys') for r in d['rows'])
            now = {m['id']: m for m in lib}; old = any(m['game'] == game and now.get(m['id']) != m for m in d['moments']); packs.append(p); step(True, f"package: {d['name']}" + ('' if not tall else ', vertical follows the play' if keys else ', vertical is a centred crop (follow.py not run)')
                                  + (', made before your last changes' if old else ''))
    if not packs:
        step(False, 'no package yet')
    return out, 'you', 'Say which video you want: postgame, weekend, season or recruiting' if not packs else 'Say what is next: another video, putting a package in Resolve, or stills for one you are about to export'


def show(name, base, src=None):
    out, who, what = status(base, src); print(name)
    for ok, text in out:
        print(f"  [{'x' if ok else ' '}] {text}")
    print(f'  NEXT ({who}): {what}\n')


def main(a):
    if a and a[0].startswith('-'):
        sys.exit(__doc__)
    if a:
        src = os.path.abspath(a[0]); return show(os.path.basename(src), review.folder(src), src)
    found = [b for b in sorted(glob.glob(os.path.join(hrstate.HOME, 'review', '*'))) if os.path.isdir(b)]
    for b in found:
        show(os.path.basename(b), b)
    if not found:
        print('No game has been reviewed on this computer yet')


if __name__ == '__main__':
    main(sys.argv[1:])
