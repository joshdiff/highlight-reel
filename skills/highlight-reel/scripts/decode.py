"""How analysis steps decode footage. Survey, segment and subject all sample a few frames per second from
4K files, so decoding every frame is nearly all of their cost. This module holds the two shortcuts:

  hardware decode  — VideoToolbox on a Mac, software elsewhere; a failed hardware run is retried in software.
  keyframes only   — cameras store a complete frame every 0.5–1 s. When that is often enough for the sampling
                     rate, the frames in between are not decoded.

Never use keyframes for output or for anything that needs exact frames (vcam, vgrid, track don't).

Usage: python3 decode.py FILE...    keyframe spacing of each file and which steps can use keyframes"""
import functools, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrstate

KEYS = ['-skip_frame', 'nokey']      # not `-discard nokey`: it also skips the disk reads, but shifts frame times
SLACK = 1.02        # 15 frames at 29.97 fps is 0.5005 s: still "every 0.5 s"


@functools.lru_cache(None)
def hwaccel():
    if sys.platform != 'darwin' or os.environ.get('HR_NO_HWACCEL'):
        return ()
    p = subprocess.run([hrstate.tool('ffmpeg'), '-v', 'error', '-hwaccels'], capture_output=True, text=True)
    return ('-hwaccel', 'videotoolbox') if 'videotoolbox' in p.stdout else ()


def run(args, capture=False, hw=True, log=False):
    """ffmpeg with hardware decode, then in software if that fails. Returns stdout when capture is set, or
    ffmpeg's info log as text when log is set.
    `args` must start with input options, because the hardware flag goes in front of them."""
    base = [hrstate.tool('ffmpeg'), '-nostdin', '-hide_banner', '-v', 'info' if log else 'error', '-y']
    for accel in dict.fromkeys((hwaccel() if hw else (), ())):
        p = subprocess.run(base + list(accel) + args, stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE)
        if p.returncode == 0:
            return p.stderr.decode(errors='replace') if log else p.stdout
    raise RuntimeError(f"ffmpeg failed: {p.stderr.decode(errors='replace')[-600:]}\n  {' '.join(args)}")


@functools.lru_cache(None)
def key_gap(path, duration=0):
    """Longest time between keyframes in seconds, from 6 s at the start and, for longer files, 6 s in the
    middle. inf when it can't be measured (then callers decode everything)."""
    at = ['%+6'] + ([f'{duration / 2:.2f}%+6'] if duration > 30 else [])
    worst = 0.0
    for iv in at:
        p = subprocess.run([hrstate.tool('ffprobe'), '-v', 'error', '-read_intervals', iv, '-select_streams', 'v:0',
                            '-show_entries', 'packet=pts_time,flags', '-of', 'csv=p=0', path],
                           capture_output=True, text=True)
        rows = [r.split(',') for r in p.stdout.split()]
        rows = [(float(r[0]), 'K' in r[1]) for r in rows if len(r) > 1 and r[0] not in ('', 'N/A')]
        keys = sorted(t for t, k in rows if k)
        if not keys:
            return float('inf')
        ends = keys + [max(t for t, _ in rows)]       # a gap that runs past the probe still counts
        worst = max([worst] + [b - a for a, b in zip(ends, ends[1:])])
    return worst


def keys_every(path, step, duration=0):
    """Input options that decode keyframes only, or [] when they are further apart than `step` seconds."""
    return list(KEYS) if key_gap(path, duration) <= step * SLACK else []



def stamped(fps, width):
    """Filter + output options that keep the first frame of every 1/fps seconds and name each file by its
    true time: OUT/%08d.jpg = milliseconds after the seek point (ffmpeg's fps filter instead labels frames
    up to half an interval early, which puts a player box on the wrong moment)."""
    return (f"select='isnan(prev_selected_t)+gt(floor(t*{fps}+0.001),floor(prev_selected_t*{fps}+0.001))',"
            f'scale={width}:-2,settb=1/1000',
            ['-fps_mode', 'passthrough', '-enc_time_base', '1:1000', '-frame_pts', '1', '-strict', 'unofficial', '-q:v', '3'])


if __name__ == '__main__':
    for p in sys.argv[1:]:
        g = key_gap(p)
        print(f"{os.path.basename(p)}: keyframe every {g:.2f}s — "
              + ('survey and segment read keyframes only' if g <= 0.5 * SLACK else
                 'segment reads keyframes only; survey decodes every frame' if g <= SLACK else 'every frame is decoded'))
