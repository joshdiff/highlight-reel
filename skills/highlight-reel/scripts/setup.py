"""What a run looks for: one player or a whole team, in which uniform, and which plays.

The review page asks this before any clip is checked. Lasting facts (name, number, look, team) are saved in the
player and team profiles (hrprofile.py, only on this computer); uniform colours belong to one game, so they stay in
that run's setup.json. describe() turns the answers into the model's instructions. It never includes a name."""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrprofile, hrstate

PLAYS = ['goal', 'assist', 'shot', 'save', 'dribble', 'pass', 'cross', 'tackle', 'interception', 'header', 'celebration', 'other']
HIGHLIGHTS = ['goal', 'assist', 'shot', 'save', 'dribble', 'cross', 'tackle', 'interception', 'header']
LOOK = {'hair': 'hair', 'footwear': 'boots', 'build': 'build'}         # profile field → word used for it

RULES = """Report a play from its first touch to its outcome, with start and end in seconds from the start of the video."""


def _text(v, limit=200):
    return ' '.join(str(v or '').split())[:limit]


def _list(v):
    return [str(x) for x in v] if isinstance(v, list) else [str(v)] if v else []


def _lookalikes(p, number):
    """Shirt numbers in the profile's warnings (their text can hold names, so only the numbers are used)."""
    found = {n for d in _list(p.get('decoys')) for n in re.findall(r'#\s?(\d{1,2})\b', d)}
    return sorted(found - {str(number)}, key=int)


def options():
    """Saved profiles for the form."""
    teams = hrprofile.all_('team'); players = []
    for pid, p in hrprofile.all_('player').items():
        m = hrprofile.membership(p) or {}; a = p.get('appearance') or {}
        players.append({'id': pid, 'name': p.get('name') or pid, 'number': m.get('number'), 'position': m.get('position'),
                        'team': (teams.get(m.get('team_id')) or {}).get('name') or '', 'last': hrprofile.last_game(p),
                        'other': ', '.join(_list(a.get('other'))), **{k: a.get(k) for k in LOOK},
                        'footwear': a.get('footwear') or a.get('boots')})
    players.sort(key=lambda p: p['name'].lower()); players.sort(key=lambda p: p['last'], reverse=True)
    return {'players': players, 'plays': PLAYS, 'highlights': HIGHLIGHTS,
            'teams': [{'name': t.get('name') or i, 'shirts': [k['shirt'] for k in (t.get('kits') or {}).values() if k.get('shirt')]}
                      for i, t in teams.items()]}


def _new_id(kind, name):
    base = hrstate.slug(name) or kind; i, n = base, 2
    while hrprofile.exists(kind, i):
        i = f'{base}-{n}'; n += 1
    return i


def _team(name, sport='soccer'):
    for i, t in hrprofile.all_('team').items():
        if (t.get('name') or '').casefold() == name.casefold():
            return i
    i = _new_id('team', name); hrprofile.new_team(i, name, sport=sport); return i


def accept(d):
    """Check the form, save the profile, → the setup for this run. Raises ValueError with a message for the person."""
    kind = d.get('kind'); shirt = _text(d.get('shirt')); team = _text(d.get('team')); plays = [p for p in PLAYS if p in (d.get('plays') or [])]
    if kind not in ('player', 'team'):
        raise ValueError('Choose one player or the whole team')
    if not plays:
        raise ValueError('Choose at least one kind of play')
    if not shirt:
        raise ValueError('Enter the shirt color for this game')
    s = {'kind': kind, 'team': team, 'shirt': shirt, 'plays': plays,
         **{k: _text(d.get(k)) for k in ('shorts', 'sleeves', 'opponent')}}
    if kind == 'team':
        if not team:
            raise ValueError('Enter the team name')
        s['team_id'] = _team(team); return {**s, 'title': team}
    name, number = _text(d.get('name')), _text(d.get('number'), 4).lstrip('#')
    look = {k: _text(d.get(k)) for k in (*LOOK, 'other', 'position')}
    if not name:
        raise ValueError("Enter the player's name")
    if not number and not any(look[k] for k in (*LOOK, 'other')):
        raise ValueError('Enter a shirt number or something that makes the player easy to spot')
    pid = d.get('player_id'); team_id = _team(team) if team else None
    if pid and pid in hrprofile.all_('player'):
        p = hrprofile.load('player', pid)
    else:
        pid = _new_id('player', name); p = hrprofile.new_player(pid, name, sport='soccer')
    p['name'] = name; a = p.setdefault('appearance', {})
    for k in LOOK:
        a[k] = look[k] or None
    if look['other'] != ', '.join(_list(a.get('other'))):
        a['other'] = [look['other']] if look['other'] else []
    teams = p.setdefault('teams', []); m = max((t for t in teams if t.get('team_id') == team_id), key=lambda t: bool(t.get('active')), default=None)
    if m is None:
        m = {'team_id': team_id, 'number': None, 'position': None, 'seasons': [], 'active': True}
        for t in teams:
            t['active'] = False                       # the team they were last set up with is offered next time
        teams.append(m)
    m['number'] = int(number) if number.isdigit() else number or None; m['position'] = look['position'] or None
    hrprofile.save('player', pid, p)
    return {**s, **look, 'player_id': pid, 'number': number, 'accessories': ', '.join(_list(a.get('accessories'))),
            'lookalikes': _lookalikes(p, number), 'title': name}


def reel_id(s):
    """One folder of choices per reel, so a team reel and a player's reel of the same game stay apart."""
    who = s['player_id'] if s['kind'] == 'player' else 'team-' + s['team_id']
    plays = 'highlights' if s['plays'] == HIGHLIGHTS else '-'.join(s['plays'])
    return f'{who}--{plays}'


def describe(s):
    """The model's instructions for this run. No names: the model needs what it can see, not who it is."""
    kit = (f"{s['shirt']} shirt" if s['shirt'] else '') + (f", {s['shorts']} shorts" if s.get('shorts') else '')
    other = f" The opponents wear {s['opponent']}." if s.get('opponent') else ''
    if s['kind'] == 'player':
        facts = [f"number {s['number']}" if s.get('number') else '', kit, f"{s['sleeves']} undersleeves" if s.get('sleeves') else '', s.get('position') or '',
                 *(f'{w}: {s[k]}' for k, w in LOOK.items() if s.get(k)), s.get('accessories') or '', s.get('other') or '']
        who = (f"Find every play that involves this player: {'; '.join(f for f in facts if f)}.{other}\n\n{RULES}\n"
               'Identify the player by what you can see (number, kit, hair, boots, build). Teammates wear the same kit, so if the '
               'number is not readable and nothing else singles the player out, answer "unsure" with a low confidence. Do not guess.')
        if s.get('lookalikes'):
            who += f" Easily confused with number {', '.join(s['lookalikes'])}: check the number before you answer \"yes\"."
    else:
        who = (f'Find every play made by the team in the {kit}, whichever player makes it.{other}\n\n{RULES}\n'
               'Answer "yes" only when that team makes the play, and "no" when the other team does. If the shirt colour '
               'is not clear, answer "unsure" with a low confidence. Do not guess.')
    return (f"{who}\n\nReport only these kinds of play: {', '.join(s['plays'])}. If the clip has none of them, return no plays."
            + (' A goal counts only when the ball goes into the net, or when what follows (celebration, kick-off) proves it did.'
               if 'goal' in s['plays'] else '')
            + ('' if 'pass' in s['plays'] else ' An ordinary pass is not a highlight.'))
