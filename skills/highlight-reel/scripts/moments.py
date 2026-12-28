"""The moment library: who did what, when and how good it was, for every game. Videos are packages picked from it.

Usage: python3 moments.py add REEL_DIR [--game "2026-12-13 vs Scorpions"]
       python3 moments.py list [--game TEXT] [--from DATE] [--to DATE] [--player NUMBER|NAME] [--type goal,save] [--min 1-5]
       python3 moments.py package postgame|weekend|season|recruiting [the filters above] [--seconds N] [--name NAME] [--out DIR] [--checked] [--no-denied]
       python3 moments.py package pick [filters]       every match, for choosing from by hand
  add        takes a reviewed game (review.py) into the library. Again = replaces that game with its current answers.
             --game defaults to the name of the folder the clips are in; it must start with the date
  --player   number or name; needed for recruiting. Only moments where that player's identity is settled are used
  --checked  only moments a person has confirmed
  --no-denied  leave out plays that were denied on the review page. A denied goal is never used: that means it wasn't one
Library: $HR_HOME/library/moments/<game>.json, on this computer only. Packages write <name> wide.fcpxml and
<name> vertical.fcpxml (originals trimmed in the timeline, never copied) and <name>.json, which resolve_put.py reads.

One moment: type, result, team, people [{role, number, name}], start / key / end, rating 1-5, evidence,
player_sure (settled, maybe), checked (a person confirmed it), turned_down (denied for that game's reel; still open to other videos unless --no-denied), parts (a goal can span two clips)."""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import closer, goals_timeline, hrstate, review, setup

DIR = os.path.join(hrstate.LIB, 'moments')
MAKER = {'goal': 'scorer', 'save': 'goalkeeper', 'keeper claim': 'goalkeeper'}
USUAL = {'goal': 5, 'assist': 4, 'save': 4}      # rating when the scan gave none (games scanned before it was asked)
KEY = ('goal', 'assist', 'save')
STORY = ('celebration', 'other')                 # kept in the library, but not a play
PACKAGES = {                                     # seconds, order, what gets in
    'postgame': {'seconds': 90, 'order': 'time', 'take': lambda m: m['type'] in KEY or m['rating'] >= 4},
    'weekend': {'seconds': 120, 'order': 'time', 'take': lambda m: m['type'] in KEY or m['rating'] >= 4},
    'season': {'seconds': 180, 'order': 'time', 'take': lambda m: m['type'] in KEY or m['rating'] >= 5},
    'recruiting': {'seconds': 240, 'order': 'best', 'take': lambda m: m['rating'] >= 3},
    'pick': {'seconds': None, 'order': 'time', 'take': lambda m: True}}


def names(team):
    """number → name, from the saved players of that team."""
    return {str(p['number']): p['name'] for p in setup.options()['players'] if p['number'] and p['team'].casefold() == (team or '').casefold()}


def from_review(rv, game):
    s = rv.setup; plays = rv.plays(); known = names(s.get('team')); mine = str(s.get('number') or ''); out = []
    if s.get('kind') == 'player' and mine:
        known[mine] = s.get('title') or known.get(mine, '')
    good = [p for p in plays.values() if p['tag'] != 'wrong' and p['model_action'] is not None and p['action'] != 'other'
            and not (p['model_action'] == 'goal' and p['decision'] == 'denied')
            and not (p['action'] == 'goal' and p['tag'] is None and p['decision'] is None and p.get('second') and p['second']['outcome'] != 'goal')]
    sure = lambda p: (p['tag'] == 'right' or p['decision'] in review.IN_REEL, bool(p.get('second')), p.get('sure') or 0)
    goals = []
    for p in sorted((p for p in good if p['action'] == 'goal'), key=sure, reverse=True):      # one goal can be listed twice
        if not any(g['team'] == p['team'] and g['clip'] == p['clip'] and min(g['end'], p['end']) > max(g['start'], p['start']) for g in goals):
            goals.append(p)
    good = [p for p in good if p['action'] != 'goal' or any(p is g for g in goals)]
    no_goal = [p for p in plays.values() if 'goal' in (p['action'], p['model_action']) and (p['tag'] == 'wrong' or p['decision'] == 'denied')]      # a person said it wasn't one
    for p in good:
        with_goal = next((g for g in goals if g is not p and g['team'] == p['team'] and review.near(p, g, 1)), None)
        if with_goal and p['action'] in ('assist', 'shot', 'celebration'):
            continue                             # it is part of that goal, and its maker is named there
        if p['action'] == 'assist' and not sure(p)[0] and any(g['team'] == p['team'] and g['start'] >= p['start'] and review.near(p, g, 5) for g in no_goal):
            continue                             # a pass before something that wasn't a goal is no assist
        ours = p['team'] == 'ours'; people = []

        def person(role, number):
            number = str(number or '')
            if number and any(x['number'] == number for x in people):
                return
            people.append({'role': role, 'number': number, 'name': known.get(number, '') if ours else ''})
        is_player = p['who'] == 'player' and s.get('kind') == 'player' and p['decision'] != 'not_player'
        if p['action'] == 'goal':
            told = str(p.get('assist') or ''); involved = is_player and not told and not p.get('role') and p['number'] and p['number'] != mine
            helper = told or (closer.numbers(p['second'], s).get('passer') if p.get('second') and p['second']['outcome'] == 'goal' else '') or next(
                (q['number'] for q in good if q['action'] == 'assist' and q['team'] == p['team'] and q['number'] and review.near(p, q, 1)), '')
            if p.get('role') == 'assist' and not told:
                helper = mine
            person('scorer', p['number'] if p['number'] and p['number'] != helper else (mine if is_player and not p.get('role') and helper != mine else ''))
            if helper:
                person('assist', helper)
            if involved:
                person('involved', mine)         # part of the goal, but nothing settles how: not called an assist
        else:
            person(MAKER.get(p['action'], 'player'), p['number'] or (mine if is_player else ''))
        for x in p.get('others') or []:
            if x.get('number') and p['action'] != 'goal':
                person(x['role'], x['number'])
        parts = [{k: x[k] for k in ('clip', 'path', 'start', 'end')} for x in p.get('parts') or [p]]
        out.append({'id': f"{hrstate.slug(game)}/{p['id']}", 'game': game, 'date': game[:10], 'type': p['action'],
                    'result': 'goal' if p['action'] == 'goal' else p.get('result') or '', 'team': p['team'], 'people': people,
                    'clip': p['clip'], 'start': p['start'], 'key': p.get('key') if p.get('key') is not None else p.get('in_net'), 'end': p['end'],
                    'recorded': hrstate._read(os.path.join(rv.out, 'tags.json'), {}).get(p['clip'], {}).get('recorded'),
                    'rating': 5 if p['decision'] == 'must' else p.get('quality') or USUAL.get(p['action'], 3),
                    'player_sure': {'player': 'settled', 'maybe': 'maybe'}.get(p['who'], '') if s.get('kind') == 'player' else '',
                    'player': mine if s.get('kind') == 'player' and p['who'] in ('player', 'maybe') else '',
                    'look': setup.looks(s) + (f"; not number {', '.join(map(str, s['lookalikes']))}" if s.get('lookalikes') else '') if s.get('kind') == 'player' else '',
                    'net': p.get('in_net') if p['action'] == 'goal' else None, 'turned_down': p['decision'] == 'denied' and p['tag'] != 'right',
                    'checked': p['tag'] == 'right' or p['decision'] in review.IN_REEL,
                    'evidence': p['evidence'], 'parts': parts})
    return sorted(out, key=lambda m: (m['recorded'] or 0, m['clip'], m['start']))


def add(reel, game=None):
    s = hrstate._read(os.path.join(reel, 'setup.json'), None); tags = hrstate._read(os.path.join(reel, 'tags.json'), {})
    if not s or not tags:
        sys.exit('moments: that is not a reel folder from the review page (no setup.json or tags.json)')
    if not game:
        d = os.path.dirname(next(iter(tags.values()))['path']); game = os.path.basename(d)
        if not re.match(r'\d{4}-\d\d-\d\d', game):
            game = os.path.basename(os.path.dirname(d))
    if not re.match(r'\d{4}-\d\d-\d\d', game):
        sys.exit('moments: give --game "YYYY-MM-DD vs Opponent"')
    f = os.path.join(DIR, hrstate.slug(game) + '.json'); new = from_review(review.Review(reel, s), game); reel_id = os.path.basename(os.path.abspath(reel))
    old = [m for m in hrstate._read(f, {}).get('moments', []) if m['reel'] != reel_id]      # another player's review of the same game
    new = [{**m, 'reel': reel_id} for m in new]
    same = lambda a, b: a['clip'] == b['clip'] and a['type'] == b['type'] and min(a['end'], b['end']) - max(a['start'], b['start']) > 0.5 * min(
        a['end'] - a['start'], b['end'] - b['start'])
    for m in old:                                # one moment, however many reviews saw it: keep the confirmed one, and who either knew
        twin = next((n for n in new if same(m, n)), None)
        if twin is None:
            new.append(m); continue
        a, b = (m, twin) if m['checked'] and not twin['checked'] else (twin, m)
        known = {x['number'] for x in a['people']}; a['people'] += [x for x in b['people'] if x['number'] and x['number'] not in known and x['role'] not in {y['role'] for y in a['people']}]
        new[new.index(twin)] = a
    new.sort(key=lambda m: (m['recorded'] or 0, m['clip'], m['start']))
    hrstate._write(f, {'game': game, 'team': s.get('team'), 'moments': new}); return f, new


def find(game=None, since=None, until=None, player=None, types=None, least=1, checked=False, ours=True):
    out = []
    for n in sorted(os.listdir(DIR)) if os.path.isdir(DIR) else []:
        if n.endswith('.json'):
            out += hrstate._read(os.path.join(DIR, n), {}).get('moments', [])

    def made(m):
        """The player is named in it. A play that only might be theirs doesn't count."""
        named = [x for x in m['people'] if player == x['number'] or player.casefold() in x['name'].casefold() and x['name']]
        return bool(named) and not (m['player_sure'] == 'maybe' and any(x['number'] == m['player'] for x in named) and not m['checked'])
    return [m for m in out if (not game or game.casefold() in m['game'].casefold()) and (not since or m['date'] >= since) and (not until or m['date'] <= until)
            and (not player or made(m)) and (not types or m['type'] in types) and m['rating'] >= least and (m['checked'] or not checked)
            and (m['team'] == 'ours' or not ours)]


length = lambda m: sum(x['end'] - x['start'] for x in m['parts'])


def choose(kind, found, seconds=None):
    """The moments of a package in running order. A goal needs a person's yes first, because a false one spoils the video. Over the limit, the lowest rated go first; goals never do."""
    k = PACKAGES[kind]; picked = [m for m in found if k['take'](m) and (kind == 'pick' or m['type'] not in STORY and (m['checked'] or m['type'] != 'goal'))]; limit = seconds or k['seconds']
    if limit:
        total = sum(map(length, picked))
        for m in sorted((m for m in picked if m['type'] != 'goal'), key=lambda m: (m['type'] in KEY, m['rating'], m['checked'])):
            if total <= limit:
                break
            picked.remove(m); total -= length(m)
    if k['order'] == 'best':                     # strongest first, and not the same kind of play twice in a row if it can be helped
        rest = sorted(picked, key=lambda m: (-m['rating'], m['type'] not in KEY, m['date'])); picked = []
        while rest:
            top = [m for m in rest if m['rating'] == rest[0]['rating']]
            m = next((m for m in top if not picked or m['type'] != picked[-1]['type']), top[0]); rest.remove(m); picked.append(m)
    return picked


def label(m):
    who = [f"#{x['number']}" + (f" {x['name']}" if x['name'] else '') + (f" ({x['role']})" if x['role'] in ('assist', 'passer', 'involved') else '') for x in m['people'] if x['number']]
    return m['type'].capitalize() + (' ' + ', '.join(who) if who else '')


def note(m):
    return ' · '.join(x for x in (m['game'], m['result'], f"{m['rating']}/5", 'checked' if m['checked'] else 'denied before' if m.get('turned_down') else 'not checked yet',
                                  'player not certain' if m['player_sure'] == 'maybe' and not m['checked'] else '', m['evidence']) if x)


def pieces(picked):
    """Timeline rows. Two moments that overlap in a clip and follow each other become one piece, so nothing plays twice."""
    out = []
    for m in picked:
        maker = next((x['number'] for x in m['people'] if x['role'] not in ('assist', 'passer', 'involved')), '')
        helper = next((x['number'] for x in m['people'] if x['role'] == 'assist'), '')
        beats = lambda x: [{'type': m['type'], 'key': m['key'], 'net': m.get('net'), 'number': maker,
                             'look': m.get('look', '') if maker and maker == m['player'] else '', 'helper': helper}] if x['clip'] == m['clip'] else []
        for i, x in enumerate(m['parts']):
            last = out[-1] if out else None
            if last and last['path'] == x['path'] and x['start'] < last['end'] and x['end'] > last['start']:
                last['start'] = min(last['start'], x['start']); last['end'] = max(last['end'], x['end'])
                last['beats'] += beats(x)
                if i == 0:
                    last['mark'] += ' / ' + label(m); last['note'] += '\n' + note(m)
                continue
            out.append({**x, 'more': i > 0, 'mark': label(m) + (' +' if i else ''), 'note': note(m), 'beats': beats(x)})
    return out


def package(kind, picked, name, out, player=None):
    rows = pieces(picked); gone = sorted({r['path'] for r in rows if not os.path.exists(r['path'])})
    if gone:
        sys.exit('moments: these originals are missing (is the drive connected?):\n  ' + '\n  '.join(gone))
    os.makedirs(out, exist_ok=True); files = {}
    for shape, asp in goals_timeline.SHAPES.items():
        if shape == 'vertical' and kind in ('pick', 'recruiting'):       # coaches and choosing both want the whole width
            continue
        title = f'{name} - {shape.capitalize()}'; xml, total = goals_timeline.build(rows, title, asp); f = os.path.join(out, f'{title}.fcpxml')
        open(f, 'w', encoding='utf-8').write(xml); files[title] = f
    used = {r['path'] for r in rows}; also = [m for m in find(ours=False) if any(x['path'] in used for x in m['parts'])]
    f = os.path.join(out, f'{name}.json'); hrstate._write(f, {'name': name, 'kind': kind, 'timelines': files, 'player': player, 'moments': picked, 'rows': rows, 'on_clips': also})
    return f, total


def title(kind, picked, player):
    """'2026-12-13 Scorpions - Postgame', '2026-12-12 Weekend - Highlights', '2026-27 Season - #22 Recruiting'. The shape is added at the end."""
    games = sorted({m['game'] for m in picked}); first = games[0][:10]; year = int(first[:4]) - (first[5:7] < '08')      # a season starts in August
    when = f'{year}-{(year + 1) % 100:02d} Season' if kind in ('season', 'recruiting') else re.sub(r'^(\S+) vs\.? ', r'\1 ', games[0]) if len(games) == 1 else f'{first} Weekend' if kind == 'weekend' else first
    what = {'postgame': 'Postgame', 'recruiting': 'Recruiting', 'pick': 'All moments'}.get(kind, 'Highlights')
    return f"{when} - {('#' if player.isdigit() else '') + player + ' ' if player else ''}{what}"


def main(a):
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else d
    if len(a) < 1 or a[0] not in ('add', 'list', 'package') or a[0] != 'list' and len(a) < 2:
        sys.exit(__doc__)
    if a[0] == 'add':
        f, new = add(a[1], opt('--game')); count = {}
        for m in new:
            count[m['type']] = count.get(m['type'], 0) + 1
        return print(f"{len(new)} moments ({sum(m['checked'] for m in new)} checked by a person) → {f}\n  " + ', '.join(f'{n} {t}' for t, n in sorted(count.items())))
    kinds = opt('--type'); player = (opt('--player') or '').lstrip('#') or None
    found = find(opt('--game'), opt('--from'), opt('--to'), player, kinds and kinds.split(','), int(opt('--min', 1)), '--checked' in a, a[0] == 'package' and a[1] != 'pick')
    if '--no-denied' in a:
        found = [m for m in found if not m.get('turned_down')]
    if a[0] == 'list':
        for m in found:
            print(f"{m['date']} {m['clip']} {m['start']:.1f}-{m['end']:.1f}  {label(m)}  {note(m)}")
        return print(f'{len(found)} moments')
    kind = a[1]
    if kind not in PACKAGES:
        sys.exit(f"moments: packages are {', '.join(PACKAGES)}")
    if kind == 'recruiting' and not player:
        sys.exit('moments: recruiting needs --player')
    if kind == 'postgame' and len({m['game'] for m in found}) > 1:
        sys.exit('moments: postgame is one game, give --game')
    picked = choose(kind, found, float(opt('--seconds')) if opt('--seconds') else None)
    if not picked:
        sys.exit('moments: nothing in the library fits')
    name = opt('--name') or title(kind, picked, player)
    f, total = package(kind, picked, name.replace('/', '-'), opt('--out') or os.path.join(hrstate.HOME, 'packages'), player)
    print(f'{len(picked)} of {len(found)} moments, {total:.0f} s → {f}')
    waiting = [m for m in found if m['type'] == 'goal' and not m['checked']] if kind != 'pick' else []
    if waiting:
        print('Left out until a person confirms them on the review page:\n  ' + '\n  '.join(f"{m['clip']} at {m['start']:.0f} s, {label(m)}" for m in waiting))
    loose = [m for m in picked if not m['checked']]
    if loose:
        print('Not checked by a person yet:\n  ' + '\n  '.join(f"{m['clip']} {label(m)}" for m in loose))


if __name__ == '__main__':
    main(sys.argv[1:])
