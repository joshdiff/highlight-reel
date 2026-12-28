"""The opening card of every video: both teams' logos on blue, the player, the kind of play and the date, in wide and vertical.

    python3 intro.py --ours riverside --theirs lakeside --play Goals --date 2026-01-31 --out <folder>
    python3 intro.py ... --play Goal --name "Full Name" --number 22      # long names shrink to fit one line
    python3 intro.py ... --photo <cutout.png>      # the player beside the title

A photo is a PNG of the player from about the hips up with the background already cut out, at least 1250 pixels tall.
A logo is a file, or the name of a folder in <work>/library/logos holding logo.svg or logo.png. Logos and photos stay on this
computer, never in the repo. Each shape gets a picture (.png) and a clip (.mov, ProRes 4444) that holds the card and
then fades to clear, so it can sit on the track above the first shot and dissolve into it."""
import argparse, base64, datetime, json, mimetypes, os, shutil, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrstate

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, '..', 'assets')
SHAPES = {'wide': (1920, 1080), 'vertical': (1080, 1920)}
BROWSERS = ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
            '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
            '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
            '/Applications/Chromium.app/Contents/MacOS/Chromium',
            'google-chrome', 'chromium', 'chromium-browser']


def data_url(path):
    kind = mimetypes.guess_type(path)[0] or 'application/octet-stream'
    with open(path, 'rb') as f:
        return f'data:{kind};base64,' + base64.b64encode(f.read()).decode()


def find_logo(name):
    if os.path.isfile(name):
        return name
    folder = os.path.join(hrstate.HOME, 'library', 'logos', name)
    for ext in ('svg', 'png'):
        if os.path.isfile(p := os.path.join(folder, 'logo.' + ext)):
            return p
    sys.exit(f'No logo for "{name}". Save it as {folder}/logo.png (or logo.svg), with a clear background.')


def find_browser():
    for b in filter(None, [os.environ.get('HR_BROWSER'), *BROWSERS]):
        if p := shutil.which(b):
            return p
    sys.exit('Drawing the card needs Chrome, Edge or Brave. Set HR_BROWSER to its program file if it is installed elsewhere.')


def page(card):
    with open(os.path.join(HERE, 'intro.html'), encoding='utf-8') as f:
        html = f.read()
    for weight, name in (('500', 'Medium'), ('800', 'ExtraBold')):
        html = html.replace(f'__FONT_{weight}__', data_url(os.path.join(ASSETS, f'BarlowCondensed-{name}.woff2')))
    html = html.replace('__FONT_PLAY__', data_url(os.path.join(ASSETS, 'Anton.woff2')))
    return html.replace('__CARD__', json.dumps(card).replace('<', '\\u003c'))


def ffmpeg(*args):
    subprocess.run(['ffmpeg', '-v', 'error', '-y', *args], check=True)


def draw(browser, html, size, out):
    w, h = size
    with tempfile.TemporaryDirectory() as tmp:
        src, shot = os.path.join(tmp, 'card.html'), os.path.join(tmp, 'shot.png')
        with open(src, 'w', encoding='utf-8') as f:
            f.write(html)
        # The window is taller than the card because some versions count their own toolbar in its height.
        subprocess.run([browser, '--headless', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1',
                        *(['--no-sandbox'] if sys.platform == 'linux' and os.geteuid() == 0 else []),
                        f'--user-data-dir={tmp}/profile', f'--window-size={w},{h + 200}', '--virtual-time-budget=20000',
                        f'--screenshot={shot}', 'file://' + src], check=True, timeout=90,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ffmpeg('-i', shot, '-vf', f'crop={w}:{h}:0:0', '-frames:v', '1', out)


def clip(png, out, fps, hold, fade):
    """Rec.709 clip: `hold` seconds solid, then `fade` seconds to clear."""
    ffmpeg('-loop', '1', '-framerate', fps, '-i', png, '-t', f'{hold + fade:.4f}',
           '-vf', f'format=rgba,fade=t=out:st={hold}:d={fade}:alpha=1,scale=out_color_matrix=bt709:out_range=tv,format=yuva444p10le',
           '-c:v', 'prores_ks', '-profile:v', '4444', '-alpha_bits', '16', '-color_primaries', 'bt709', '-color_trc', 'bt709',
           '-colorspace', 'bt709', out)


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('--ours', required=True); a.add_argument('--theirs', required=True)
    a.add_argument('--play', required=True, help='the big word: Goal, Goals, Assist, Save')
    a.add_argument('--name', default=''); a.add_argument('--number', default='')
    a.add_argument('--date', required=True, help='YYYY-MM-DD')
    a.add_argument('--photo', default='')
    a.add_argument('--out', required=True); a.add_argument('--fps', default='30000/1001')
    a.add_argument('--hold', type=float, default=2.0); a.add_argument('--fade', type=float, default=0.4)
    a = a.parse_args()
    day = datetime.date.fromisoformat(a.date)
    card = {'play': a.play, 'name': a.name, 'number': a.number.lstrip('#'), 'date': f'{day:%B} {day.day}, {day.year}',
            'ours': data_url(find_logo(a.ours)), 'theirs': data_url(find_logo(a.theirs))}
    if a.photo:
        card['photo'] = data_url(a.photo)
    browser = find_browser(); os.makedirs(a.out, exist_ok=True)
    name = 'intro-' + (hrstate.slug(f'{a.name} {a.play}' + (' photo' if a.photo else '')) or 'card')
    for shape, size in SHAPES.items():
        base = os.path.join(a.out, f'{name}-{shape}')
        draw(browser, page({**card, 'tall': shape == 'vertical'}), size, base + '.png')
        clip(base + '.png', base + '.mov', a.fps, a.hold, a.fade)
        print(base + '.mov')


if __name__ == '__main__':
    main()
