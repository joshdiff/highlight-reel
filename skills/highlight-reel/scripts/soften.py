"""Lower loud screams near the camera, keep the crowd and the game: a softened copy of each clip's sound.

Usage: python3 soften.py CLIP... --out DIR [--cut 14] [--above 8] [--loud -32] [--ranges FILE] [--dry]
  --cut      most dB any part of a scream is lowered; lower = gentler
  --above    how many dB over the usual sound of the clip counts as a scream near the camera; higher = fewer
  --loud     how loud its loudest moment must be (dBFS, 500 to 5000 Hz); separates voices near the microphone from the rest.
             Set on one game with one camera: raise it (-28) if it picks up too much, lower it (-36) if it misses screams
  --ranges   JSON {"<clip>": [[from, to], ...]}: treat only screams that touch these seconds
  --dry      list what it finds, write no sound

A scream is a loud voice with clear harmonics on a base of 400 to 2200 Hz. Only those harmonics are lowered, and only while
it lasts, and never to below the usual sound, so the crowd between them stays. A whistle (one narrow tone above 2.4 kHz), kicks and a crowd's roar are left alone.
It can't tell who screams: a player close to the camera is treated the same.

Writes <out>/<clip>_soft.wav (48 kHz, 24-bit, as long as the clip, so it lines up from 0) and <out>/soften.json with every
scream: start, end, cut_db, and "left_db", how far it still stands above the usual sound. The originals are only read."""
import argparse, json, os, subprocess, sys
import numpy as np
from scipy import ndimage, signal
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrstate

SR, N, HOP = 48000, 2048, 512
FREQ = np.fft.rfftfreq(N, 1 / SR)
STEP = HOP / SR
FLOOR_DB = 2                    # a scream is not lowered to less than this above the usual sound: that would sound like a hole
LEFT_DB = 6                     # a scream still this far above the usual sound is reported as not fully separable


def read(path):
    p = subprocess.run([hrstate.tool('ffmpeg'), '-v', 'error', '-i', path, '-map', '0:a:0', '-ac', '2', '-ar', str(SR), '-f', 'f32le', '-'],
                       capture_output=True)
    if p.returncode or not p.stdout:
        raise RuntimeError(f'no readable sound in {path}: {p.stderr.decode(errors="replace")[:200]}')
    return np.frombuffer(p.stdout, np.float32).reshape(-1, 2).T


def write(path, x):
    part = path + '.part.wav'
    subprocess.run([hrstate.tool('ffmpeg'), '-v', 'error', '-y', '-f', 'f32le', '-ar', str(SR), '-ac', '2', '-i', '-', '-c:a', 'pcm_s24le', part],
                   input=np.clip(x, -1, 1).T.astype(np.float32).tobytes(), check=True)
    os.replace(part, path)


def level(power):
    band = (FREQ >= 500) & (FREQ <= 5000)
    return 10 * np.log10(power[band].sum(0) + 1e-12)


def runs(on):
    edge = np.flatnonzero(np.diff(np.concatenate([[0], on.astype(int), [0]])))
    return list(zip(edge[::2], edge[1::2]))


def find(power, above):
    """[(first frame, end frame)] of screams, plus the tonal excess per bin and the clip's usual level per frame."""
    db = 10 * np.log10(power + 1e-12)
    tone = db - ndimage.median_filter(db, size=(41, 1), mode='nearest')            # how far a bin stands out from its neighbours
    usual = ndimage.percentile_filter(level(power), 40, size=int(8 / STEP), mode='nearest')
    loud = level(power) - usual >= above
    peak = ndimage.maximum_filter1d(tone, 3, axis=0); base = (FREQ >= 400) & (FREQ <= 2200)
    on = np.zeros(power.shape[1], bool); first = np.flatnonzero(base)[0]
    for t in np.flatnonzero(loud):
        tops = [i + first for i in signal.find_peaks(tone[base, t], height=12)[0]]
        on[t] = any(peak[min(len(FREQ) - 2, round(m * i)), t] >= 8 for i in tops for m in (2, 3))
    on = ndimage.binary_closing(np.pad(on, 20), np.ones(17))[20:-20]                # bridge gaps up to about 0.17 s
    return [(max(0, a - 4), min(len(on), b + 12)) for a, b in runs(on) if (b - a) * STEP >= 0.15], tone, usual


def near(x, power, events, loud):
    """Only what is loud at the microphone and isn't a whistle (most of its energy above 2.4 kHz)."""
    band = signal.sosfiltfilt(signal.butter(4, [500, 5000], 'band', fs=SR, output='sos'), x.mean(0)); n = SR // 20
    rms = 10 * np.log10(ndimage.uniform_filter1d(band ** 2, n) + 1e-12); mid = (FREQ >= 500) & (FREQ <= 5000); high = mid & (FREQ > 2400)
    out = []
    for a, b in events:
        p = power[:, a:b]; top = p[:, np.argsort(p[mid].sum(0))[-max(1, (b - a) // 4):]]
        if rms[a * HOP:b * HOP].max(initial=-120) >= loud and top[high].sum() < 0.5 * top[mid].sum():
            out.append((a, b))
    return out


def soften(x, cut=14, above=8, ranges=None, loud=-32):
    """→ (sound, [{start, end, cut_db, left_db}])"""
    _, _, Z = signal.stft(x, SR, nperseg=N, noverlap=N - HOP); power = (np.abs(Z) ** 2).mean(0)
    events, tone, usual = find(power, above); gain = np.zeros_like(power); out = []
    events = near(x, power, events, loud)
    if ranges is not None:
        events = [(a, b) for a, b in events if any(a * STEP < r[1] and b * STEP > r[0] for r in ranges)]
    if not events:
        return x, []
    voice = (FREQ >= 350) & (FREQ <= 10000)
    for a, b in events:
        p = power[:, a:b]; top = np.argsort(level(p))[-max(1, (b - a) // 4):]
        for most in np.arange(cut, 0, -1.0):
            g = ndimage.maximum_filter1d(np.clip(tone[:, a:b] - 2, 0, most), 5, axis=0) * voice[:, None]
            if (level(p * 10 ** (-g / 10)) - usual[a:b])[top].mean() >= FLOOR_DB:
                break
        fade = np.minimum(1, np.minimum(np.arange(1, b - a + 1) / 4, np.arange(b - a, 0, -1) / 8))
        gain[:, a:b] = np.maximum(gain[:, a:b], g * fade)
    gain = np.minimum(cut, ndimage.uniform_filter1d(ndimage.maximum_filter1d(gain, 3, axis=1), 3, axis=1))
    lower = 10 ** (-gain / 20); after = level(power * lower ** 2); before = level(power)
    for a, b in events:
        s = slice(a, b); top = np.argsort(before[s])[-max(1, (b - a) // 4):]          # its loudest quarter
        out.append({'start': round(a * STEP, 2), 'end': round(b * STEP, 2), 'cut_db': round(float((before[s] - after[s])[top].mean()), 1),
                    'left_db': round(float((after[s] - usual[s])[top].mean()), 1)})
    _, y = signal.istft(Z * lower, SR, nperseg=N, noverlap=N - HOP)
    y = y[:, :x.shape[1]]
    return np.pad(y, ((0, 0), (0, x.shape[1] - y.shape[1]))), out


def main():
    p = argparse.ArgumentParser(usage=__doc__.split('Usage: ')[1])
    p.add_argument('clips', nargs='+'); p.add_argument('--out', required=True); p.add_argument('--cut', type=float, default=14)
    p.add_argument('--above', type=float, default=8); p.add_argument('--loud', type=float, default=-32); p.add_argument('--ranges'); p.add_argument('--dry', action='store_true')
    o = p.parse_args(); ranges = json.load(open(o.ranges)) if o.ranges else {}
    os.makedirs(o.out, exist_ok=True); report = {}
    for f in o.clips:
        name = os.path.basename(f); x = read(f); y, found = soften(x, o.cut, o.above, ranges.get(name) if o.ranges else None, o.loud)
        wav = os.path.join(o.out, os.path.splitext(name)[0] + '_soft.wav')
        if not o.dry:
            write(wav, y)
        report[name] = {'file': None if o.dry else wav, 'cut': o.cut, 'above': o.above, 'loud': o.loud, 'screams': found}
        print(f'{name}: {len(found)} screams' + ''.join(
            f"\n  {e['start']:7.2f} to {e['end']:.2f} s, lowered {e['cut_db']} dB" + (', still stands out' if e['left_db'] > LEFT_DB else '') for e in found))
    hrstate._write(os.path.join(o.out, 'soften.json'), report)


if __name__ == '__main__':
    main()
