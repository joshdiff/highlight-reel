"""The cover of a video: a real picture from the game with the matchup beside it, wide for YouTube and vertical for Instagram.

    python3 cover.py --picture <still.png> --wide 40,422,1410 --vertical 575,60,870 --ours riverside --theirs lakeside \\
        --score 7-0 --play Goals --team "Club name" --date 2026-01-31 --out <folder>
    python3 cover.py ... --play Goal --name "Full Name" --number 22      # one player's video

--wide and --vertical are the part of the picture to show, as left,top,width in its own pixels; the height follows. The words
cover the left 45% of the wide one and everything below 56% of the vertical one, so place the players outside those.
A shape whose crop is left out is not drawn. Without --score it says VS. A score is our goals first and is marked FINAL.
A logo is a file, or the name of a folder in <work>/library/logos. Pictures and logos stay on this computer, never in the repo."""
import argparse, datetime, html, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrstate, intro

SHAPES = {'wide': (1280, 720), 'vertical': (1080, 1920)}


def picture_width(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width', '-of', 'csv=p=0', path],
                         check=True, capture_output=True, text=True).stdout
    return int(out.strip().strip(','))


def page(a, shape, crop, full):
    left, top, width = crop
    k = SHAPES[shape][0] / width
    day = datetime.date.fromisoformat(a.date)
    if a.score:
        ours, theirs = re.fullmatch(r'(\d+)\s*[-–]\s*(\d+)', a.score).groups()
        middle = f'{ours}&thinsp;–&thinsp;{theirs}<div class="final">Final</div>'
    else:
        middle = 'vs'
    if a.name:
        first, _, last = a.name.partition(' ')
        number = f'<span class="no">#{html.escape(a.number.lstrip("#"))}</span> ' if a.number else ''
        who = f'{number}{html.escape(first)} <br>{html.escape(last)}'
    else:
        who = f'<span class="team">{html.escape(a.team)}</span>' + (f' {html.escape(a.group)}' if a.group else '')
    parts = {'CLASS': ('tall' if shape == 'vertical' else 'wide') + (' scored' if a.score else ''),
             'PLACE': f'width:{full * k:.2f}px;left:{-left * k:.2f}px;top:{-top * k:.2f}px',
             'MIDDLE': middle, 'WHO': who, 'PLAY': html.escape(a.play), 'DATE': f'{day:%B} {day.day}, {day.year}',
             'OURS': intro.data_url(intro.find_logo(a.ours)), 'THEIRS': intro.data_url(intro.find_logo(a.theirs)),
             'PICTURE': intro.data_url(a.picture),
             'FONT_800': intro.data_url(os.path.join(intro.ASSETS, 'BarlowCondensed-ExtraBold.woff2')),
             'FONT_PLAY': intro.data_url(os.path.join(intro.ASSETS, 'Anton.woff2'))}
    with open(os.path.join(intro.HERE, 'cover.html'), encoding='utf-8') as f:
        return re.sub(r'__([A-Z0-9_]+?)__', lambda m: parts[m[1]], f.read())


def crop(text):
    left, top, width = map(int, text.split(','))
    if width <= 0:
        raise ValueError
    return left, top, width


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--picture', required=True); p.add_argument('--wide', type=crop); p.add_argument('--vertical', type=crop)
    p.add_argument('--ours', required=True); p.add_argument('--theirs', required=True); p.add_argument('--score', default='')
    p.add_argument('--play', required=True, help='the label: Goal, Goals, Big saves')
    p.add_argument('--name', default=''); p.add_argument('--number', default=''); p.add_argument('--team', default='')
    p.add_argument('--group', default='', help='age group beside the team, such as GU15')
    p.add_argument('--date', required=True, help='YYYY-MM-DD'); p.add_argument('--out', required=True)
    a = p.parse_args()
    if a.score and not re.fullmatch(r'\d+\s*[-–]\s*\d+', a.score):
        p.error('--score is our goals, a dash, their goals, such as 7-0')
    if not (a.wide or a.vertical):
        p.error('give --wide, --vertical or both')
    browser, full = intro.find_browser(), picture_width(a.picture); os.makedirs(a.out, exist_ok=True)
    name = 'cover-' + (hrstate.slug(f'{a.name or a.team} {a.play}') or 'video')
    for shape, part in (('wide', a.wide), ('vertical', a.vertical)):
        if part:
            base = os.path.join(a.out, f'{name}-{shape}')
            intro.draw(browser, page(a, shape, part, full), SHAPES[shape], base + '.png')
            intro.ffmpeg('-i', base + '.png', '-pix_fmt', 'yuvj444p', '-q:v', '2', base + '.jpg')   # YouTube takes 2 MB at most
            print(base + '.jpg')


if __name__ == '__main__':
    main()
