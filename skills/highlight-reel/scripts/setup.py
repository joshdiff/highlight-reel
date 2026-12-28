"""What a run looks for: one player or a whole team, in which uniform, and which plays.

The review page asks this before any clip is checked. Lasting facts (name, number, look, team) are saved in the
player and team profiles (hrprofile.py, only on this computer); uniform colours belong to one game, so they stay in
that run's setup.json. describe() turns the answers into the model's instructions. It never includes a name."""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrprofile, hrstate

PLAYS = ['goal', 'assist', 'shot', 'save', 'dribble', 'pass', 'cross', 'tackle', 'interception', 'header', 'block', 'clearance', 'keeper claim', 'celebration', 'other']
FIRST_HIGHLIGHTS = ['goal', 'assist', 'shot', 'save', 'dribble', 'pass', 'cross', 'tackle', 'interception', 'header']      # reels made before the list grew
HIGHLIGHTS = FIRST_HIGHLIGHTS + ['block', 'clearance', 'keeper claim']
EVERYONE = {'good': HIGHLIGHTS, 'main': ['goal', 'assist', 'save'], 'none': []}     # also tagged for the whole game, whoever makes them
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
    return {'players': players, 'plays': PLAYS, 'highlights': HIGHLIGHTS, 'everyone': EVERYONE,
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
         'everyone': EVERYONE.get(d.get('everyone'), []),
         **{k: _text(d.get(k)) for k in ('shorts', 'sleeves', 'keeper', 'opponent', 'their_keeper')}}
    if {'save', 'keeper claim'} & {*plays, *s['everyone']} and not s['keeper']:      # without it the model picks a keeper, and it picked the wrong one
        raise ValueError("Enter your goalkeeper's kit color for this game, so the other keeper's saves aren't counted as yours")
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
    plays = 'highlights' if s['plays'] in (HIGHLIGHTS, FIRST_HIGHLIGHTS) else '-'.join(s['plays'])
    return f'{who}--{plays}'


def looks(s):
    """What singles the player out in the picture, without a name."""
    kit = (f"{s['shirt']} shirt" if s.get('shirt') else '') + (f", {s['shorts']} shorts" if s.get('shorts') else '')
    facts = [f"number {s['number']}" if s.get('number') else '', kit, f"{s['sleeves']} undersleeves" if s.get('sleeves') else '',
             s.get('position') or '', *(f'{w}: {s[k]}' for k, w in LOOK.items() if s.get(k)), s.get('accessories') or '', s.get('other') or '']
    return '; '.join(f for f in facts if f)


def describe(s):
    """The model's instructions for this run. No names: the model needs what it can see, not who it is."""
    kit = (f"{s['shirt']} shirt" if s['shirt'] else '') + (f", {s['shorts']} shorts" if s.get('shorts') else '')
    other = f" The opponents wear {s['opponent']}." if s.get('opponent') else ''
    if s.get('keeper'):
        other += f" That side's goalkeeper wears {s['keeper']}."
    if s.get('their_keeper'):
        other += f" The opponents' goalkeeper wears {s['their_keeper']}."
    plays, every = ', '.join(s['plays']), s.get('everyone') or []
    if s['kind'] == 'player':
        target = 'this player'
        who = f"The player to look for: {looks(s)}.{other}"
        how = ('Identify the player by what you can see (number, kit, hair, boots, build). Teammates wear the same kit, so if the '
               'number is not readable and nothing else singles the player out, answer "unsure" for involved with a low confidence. Do not guess. When something you see rules the player out, '
               'such as another number or different hair, answer "no".')
        if s.get('lookalikes'):
            how += f" Easily confused with number {', '.join(s['lookalikes'])}: check the number before you answer \"yes\"."
    else:
        target = 'this team'
        who = f'The team to look for: {kit}. Any of its players counts.{other}'
        how = ('Answer "yes" for involved only when that team makes the play, and "no" when the other team does. If the shirt colour '
               'is not clear, answer "unsure" with a low confidence. Do not guess.')
    ask = f"{who}\n\nReport " + (f'both of these:\n1. Every play where {target} does one of these: {plays}.\n'
                                 f"2. Every one of these by anyone else, on either team: {', '.join(every)}. Never leave out a goal, assist or save. "
                                 'Leave out others too routine for a highlight reel. When it is not ' + target + ', answer "no" for involved.\nList a play once, even if it fits both.' if every else
                                 f'every play where {target} does one of these: {plays}.') + ' If there are none, return no plays.'
    kinds = {*s['plays'], *every}
    return '\n\n'.join([ask, RULES + ' ' + how, ' '.join([
        *(['A goal counts only when the ball goes into the net, or when what follows (celebration, kick-off) proves it did. '
           'Report the whole goal as one play: start when the assisting player starts the pass (or the run-up, or the solo run, if there is no assist), but not before the camera has found the play, and end when '
           'the celebration is over, after the last hug or high five, or when the camera leaves it. Never stop at the shot. '
           'Give assist_start, in_net and scorer_back only if you can see them in this video. '
           'If players celebrate a goal that is not in this video, because it was filmed just before, report that as a celebration.'] if 'goal' in kinds else []),
        *(['An assist is the last pass before a goal by the same team.'] if 'assist' in kinds else []),
        *(['A save is a goalkeeper stopping a shot that was on target, not just picking up a loose ball. '
           'Report only saves by the goalkeeper of the side described above, never by the opposing one. If you cannot tell whose goalkeeper it is, report it with team "unsure".'] if 'save' in kinds else []),
        *(['A block stops a shot or cross with the body. A clearance counts only when it ends real danger near the goal. '
           'A keeper claim is a goalkeeper catching a cross or taking the ball off an attacker who is through on goal.'] if kinds & {'block', 'clearance', 'keeper claim'} else []),
        'Report a pass only when it opens up a chance; an ordinary pass is not a highlight.',
        'For others, list teammates who clearly helped make the play (such as the one who passed), with their number if you can read it.',
        'Be strict with quality: most plays are a 2 or 3, and a game has only a few 5s.',
        'For number, give the shirt number of whoever makes the play only if you can read it at some point in this clip. '
        'Otherwise leave it empty. Never guess it.',
        'For team, "ours" is the side ' + ('the player is on' if s['kind'] == 'player' else 'described above') +
        '. A goalkeeper wears a different colour from the rest of the side, so go by the kit described above, and by the goal they defend. When a goalkeeper matches neither description, answer "unsure".'])])
