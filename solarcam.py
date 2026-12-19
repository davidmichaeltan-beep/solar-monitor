#!/usr/bin/env python3
"""Solar display camera.

Takes photos of the SMA Sunny Remote Control screen, reads the numbers,
keeps a log on the Pi, and publishes the latest values, a 7-day history and
a cropped photo of the screen to a `data` branch of your GitHub repository.
The phone dashboard (docs/index.html on GitHub Pages) reads from there, so it
works from anywhere, including overseas.

It also runs a small setup page on the Pi (http://solarcam.local:8080) for
lining up the camera and marking where the screen is in the picture.

Usage:
  python3 solarcam.py                 normal service mode
  python3 solarcam.py --once          one capture + publish, then exit
  python3 solarcam.py --test-push     push a test file to GitHub and exit
  python3 solarcam.py --mock pic.jpg  use a photo instead of the camera
  python3 solarcam.py --no-push       never publish (local testing)
"""
import argparse
import collections
import copy
import csv
import datetime as dt
import glob
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

import lcdreader

VERSION = '1.0'
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, 'config.json')
WORK = '/dev/shm/solarcam' if os.path.isdir('/dev/shm') else os.path.join(HERE, '.work')
KEYS = ('soc', 'batt_kw', 'load_kw', 'gen_kw')

DEFAULTS = {
    'github_owner': '',
    'github_repo': '',
    'token_file': '~/.solarcam_token',
    'data_dir': '~/solarcam-data',
    'capture_every_s': 60,          # how often to read the screen
    'publish_every_s': 300,         # how often to send to GitHub
    'history_days': 7,
    'box': None,                    # screen position in the photo, as fractions [x0, y0, x1, y1]
    'width': 2304,
    'height': 1296,
    'shots': 4,                     # photos per reading (the screen can change mid-reading)
    'shot_gap_ms': 800,
    'lens_position': None,          # None = autofocus; or dioptres (1 / distance in metres)
    'rotate_180': False,
    'extra_camera_args': [],
    'battery_negative_means': 'discharging',
    'publish_photo': True,
    'port': 8080,
}

state_lock = threading.Lock()
camera_lock = threading.Lock()
wake = threading.Event()
STATE = {
    'started': time.time(),
    'last_reading': None,          # dict written to latest.json
    'last_lines': [],
    'last_error': None,
    'last_publish': None,
    'last_publish_ok': None,
    'last_publish_error': None,
    'force_publish': False,
    'busy': '',
}


def log(*a):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)


# ---------------------------------------------------------------- config

def load_config():
    cfg = copy.deepcopy(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH) as f:
            cfg.update(json.load(f))
    return cfg


def save_config(changes):
    cfg = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
    cfg.update(changes)
    tmp = CONFIG_PATH + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, CONFIG_PATH)


def path(p):
    return os.path.expanduser(p)


# ---------------------------------------------------------------- camera

def capture(cfg, shots, mock=None):
    """Return a list of PIL images from the camera (or the mock photo)."""
    os.makedirs(WORK, exist_ok=True)
    if mock:
        im = Image.open(mock)
        im.load()
        return [im.convert('RGB')] * shots
    for f in glob.glob(os.path.join(WORK, 'shot*.jpg')):
        os.remove(f)
    out = os.path.join(WORK, 'shot%02d.jpg')
    cmd = ['rpicam-still', '-n', '--width', str(cfg['width']), '--height', str(cfg['height']),
           '-q', '92', '-o', out]
    if shots > 1:
        gap = int(cfg['shot_gap_ms'])
        cmd += ['-t', str(1500 + gap * shots), '--timelapse', str(gap)]
    else:
        cmd += ['-t', '1500']
    if cfg.get('lens_position') is not None:
        cmd += ['--autofocus-mode', 'manual', '--lens-position', str(cfg['lens_position'])]
    else:
        cmd += ['--autofocus-mode', 'continuous']
    if cfg.get('rotate_180'):
        cmd += ['--rotation', '180']
    cmd += [str(a) for a in cfg.get('extra_camera_args', [])]
    with camera_lock:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    files = sorted(glob.glob(os.path.join(WORK, 'shot*.jpg')))
    if not files:
        msg = (r.stderr or r.stdout or '').strip().splitlines()
        raise RuntimeError('camera gave no picture: ' + (msg[-1] if msg else f'exit {r.returncode}'))
    images = []
    for f in files[-shots:]:
        im = Image.open(f)
        im.load()
        images.append(im.convert('RGB'))
    return images


def save_frame(im):
    """Keep the newest full photo (smaller copy) for the setup page."""
    os.makedirs(WORK, exist_ok=True)
    small = im.copy()
    small.thumbnail((1600, 1600))
    small.save(os.path.join(WORK, 'frame.jpg.tmp'), 'JPEG', quality=88)
    os.replace(os.path.join(WORK, 'frame.jpg.tmp'), os.path.join(WORK, 'frame.jpg'))
    im.save(os.path.join(WORK, 'frame_full.jpg'), 'JPEG', quality=92)


def screen_photo(im, box):
    """Crop to the screen with a small margin, for the dashboard."""
    if box:
        x0, y0, x1, y1 = box
        mx, my = (x1 - x0) * 0.08, (y1 - y0) * 0.12
        W, H = im.size
        im = im.crop((int(max(0, x0 - mx) * W), int(max(0, y0 - my) * H),
                      int(min(1, x1 + mx) * W), int(min(1, y1 + my) * H)))
    im = im.copy()
    im.thumbnail((900, 900))
    buf = io.BytesIO()
    im.save(buf, 'JPEG', quality=78)
    return buf.getvalue()


# ---------------------------------------------------------------- reading

def read_images(images, box):
    """Read every photo of the burst and combine them.
    Each value is the one seen most often across the photos."""
    results = []
    for im in images:
        try:
            values, lines, ink, rows = lcdreader.read_display(im, box)
        except Exception as e:                     # a bad frame should not stop the rest
            log('read failed on one frame:', e)
            continue
        results.append((lcdreader.score(values, lines), values, lines, ink, rows, im))
    if not results:
        return {}, [], images[-1], None
    merged = {}
    for k in KEYS:
        seen = [r[1][k] for r in results if k in r[1]]
        if seen:
            merged[k] = collections.Counter(seen).most_common(1)[0][0]
    best = max(results, key=lambda r: r[0])
    if 'display_time' in best[1]:
        merged['display_time'] = best[1]['display_time']
    merged['frames_read'] = sum(1 for r in results if any(k in r[1] for k in KEYS))
    merged['frames'] = len(results)
    try:
        lcdreader.overlay(best[3], best[4], best[2]).save(os.path.join(WORK, 'overlay.png'))
    except Exception:
        pass
    return merged, best[2], best[5], best


def battery_state(kw, cfg):
    if kw is None:
        return None
    if abs(kw) < 0.05:
        return 'idle'
    neg = cfg.get('battery_negative_means', 'discharging')
    if kw < 0:
        return neg
    return 'charging' if neg == 'discharging' else 'discharging'


# ---------------------------------------------------------------- log + history

def log_reading(cfg, t, v):
    d = path(cfg['data_dir'])
    os.makedirs(d, exist_ok=True)
    fn = os.path.join(d, 'readings-' + time.strftime('%Y-%m', time.localtime(t)) + '.csv')
    new = not os.path.exists(fn)
    with open(fn, 'a', newline='') as f:
        w = csv.writer(f)
        if new:
            w.writerow(['epoch', 'local_time', 'soc', 'batt_kw', 'load_kw', 'gen_kw',
                        'display_time', 'frames_read'])
        w.writerow([int(t), time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t)),
                    v.get('soc', ''), v.get('batt_kw', ''), v.get('load_kw', ''),
                    v.get('gen_kw', ''), v.get('display_time', ''), v.get('frames_read', 0)])


def load_rows(cfg, since):
    rows = []
    files = sorted(glob.glob(os.path.join(path(cfg['data_dir']), 'readings-*.csv')))[-3:]
    for fn in files:
        with open(fn, newline='') as f:
            for r in csv.DictReader(f):
                try:
                    t = int(r['epoch'])
                except (KeyError, ValueError):
                    continue
                if t < since:
                    continue
                row = {'t': t}
                for k in KEYS:
                    try:
                        row[k] = float(r[k]) if r.get(k, '') != '' else None
                    except ValueError:
                        row[k] = None
                rows.append(row)
    rows.sort(key=lambda r: r['t'])
    return rows


def build_history(cfg, now):
    """5-minute averages for the last N days, as compact arrays."""
    step = 300
    since = now - cfg['history_days'] * 86400
    rows = load_rows(cfg, since)
    t0 = int(since // step * step)
    n = int((now - t0) // step) + 1
    sums = {k: [0.0] * n for k in KEYS}
    cnts = {k: [0] * n for k in KEYS}
    for r in rows:
        i = int((r['t'] - t0) // step)
        if 0 <= i < n:
            for k in KEYS:
                if r[k] is not None:
                    sums[k][i] += r[k]
                    cnts[k][i] += 1
    out = {'t0': t0, 'step': step, 'n': n}
    for k in KEYS:
        nd = 0 if k == 'soc' else 2
        out[k] = [round(sums[k][i] / cnts[k][i], nd) if cnts[k][i] else None for i in range(n)]
        if k == 'soc':
            out[k] = [int(x) if x is not None else None for x in out[k]]
    return out, rows


def today_stats(cfg, rows, now):
    """Totals for today (Pi local time, which is Brisbane time)."""
    start = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    rows = [r for r in rows if r['t'] >= start]
    out = {'soc_min': None, 'soc_max': None, 'load_kwh': 0.0, 'gen_kwh': 0.0,
           'charged_kwh': 0.0, 'discharged_kwh': 0.0}
    socs = [r['soc'] for r in rows if r['soc'] is not None]
    if socs:
        out['soc_min'], out['soc_max'] = int(min(socs)), int(max(socs))
    for a, b in zip(rows, rows[1:]):
        hours = min(b['t'] - a['t'], 600) / 3600
        if a['load_kw'] is not None:
            out['load_kwh'] += abs(a['load_kw']) * hours
        if a['gen_kw'] is not None:
            out['gen_kwh'] += abs(a['gen_kw']) * hours
        if a['batt_kw'] is not None:
            s = battery_state(a['batt_kw'], cfg)
            if s == 'charging':
                out['charged_kwh'] += abs(a['batt_kw']) * hours
            elif s == 'discharging':
                out['discharged_kwh'] += abs(a['batt_kw']) * hours
    for k in ('load_kwh', 'gen_kwh', 'charged_kwh', 'discharged_kwh'):
        out[k] = round(out[k], 1)
    return out


def pi_health():
    h = {'version': VERSION}
    try:
        with open('/sys/class/thermal/thermal_zone0/temp') as f:
            h['cpu_temp_c'] = round(int(f.read()) / 1000, 1)
    except Exception:
        pass
    try:
        with open('/proc/uptime') as f:
            h['uptime_s'] = int(float(f.read().split()[0]))
    except Exception:
        pass
    try:
        with open('/proc/net/wireless') as f:
            for line in f.readlines()[2:]:
                parts = line.split()
                h['wifi_dbm'] = int(float(parts[3]))
    except Exception:
        pass
    return h


# ---------------------------------------------------------------- publish to GitHub

def git(args, cwd, env=None, timeout=90):
    r = subprocess.run(['git', '-c', 'user.name=solarcam', '-c', 'user.email=solarcam@localhost'] + args,
                       cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout)
                           else f'git {args[0]} failed')
    return r.stdout


def publish(cfg, files):
    """Replace the `data` branch with a single fresh commit holding `files`.
    The history never grows, so the repository stays small."""
    owner, repo = cfg['github_owner'], cfg['github_repo']
    token_file = path(cfg['token_file'])
    if not owner or not repo:
        raise RuntimeError('GitHub owner/repo not set (run install.sh)')
    if not os.path.exists(token_file):
        raise RuntimeError(f'token file {token_file} missing (run install.sh)')
    d = os.path.join(WORK, 'publish')
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for name, data in files.items():
        with open(os.path.join(d, name), 'wb') as f:
            f.write(data if isinstance(data, bytes) else data.encode())
    env = dict(os.environ, GIT_ASKPASS=os.path.join(HERE, 'askpass.sh'),
               SOLARCAM_TOKEN_FILE=token_file, GIT_TERMINAL_PROMPT='0')
    git(['init', '-q'], d)
    git(['checkout', '-q', '-b', 'data'], d)
    git(['add', '-A'], d)
    git(['commit', '-q', '-m', 'update ' + time.strftime('%Y-%m-%d %H:%M')], d)
    url = cfg.get('push_url') or f'https://x-access-token@github.com/{owner}/{repo}.git'
    git(['push', '-q', '--force', url, 'data:data'], d, env=env, timeout=120)
    shutil.rmtree(d, ignore_errors=True)


def make_files(cfg, reading, photo_jpg, now):
    history, rows = build_history(cfg, now)
    reading = dict(reading)
    reading['today'] = today_stats(cfg, rows, now)
    files = {
        'latest.json': json.dumps(reading, separators=(',', ':')),
        'history.json': json.dumps(history, separators=(',', ':')),
        'README.md': 'Published automatically by the solar camera. Do not edit; '
                     'this branch is replaced every few minutes.\n',
    }
    if photo_jpg and cfg.get('publish_photo', True):
        files['display.jpg'] = photo_jpg
    return files


# ---------------------------------------------------------------- one cycle

def cycle(cfg, args, do_publish):
    now = time.time()
    reading = {
        'updated': int(now),
        'updated_iso': dt.datetime.fromtimestamp(now).astimezone().isoformat(timespec='seconds'),
        'interval_s': cfg['publish_every_s'],
        'battery_negative_means': cfg.get('battery_negative_means', 'discharging'),
        'camera_ok': True,
        'box_set': bool(cfg.get('box')),
        'pi': pi_health(),
    }
    photo = None
    try:
        with state_lock:
            STATE['busy'] = 'taking photos'
        images = capture(cfg, max(1, int(cfg['shots'])), args.mock)
        save_frame(images[-1])
        if cfg.get('box'):
            with state_lock:
                STATE['busy'] = 'reading the screen'
            values, lines, best_im, _ = read_images(images, cfg['box'])
        else:
            values, lines, best_im = {}, [], images[-1]
        photo = screen_photo(best_im, cfg.get('box'))
        reading.update(values)
        reading['photo_time'] = int(now)
        reading['read_ok'] = all(k in values for k in ('soc', 'batt_kw'))
        reading['batt_state'] = battery_state(values.get('batt_kw'), cfg)
        log_reading(cfg, now, values)
        with state_lock:
            STATE['last_lines'] = lines
            STATE['last_error'] = None
        log('read', {k: values.get(k) for k in KEYS + ('display_time',)},
            f"({values.get('frames_read', 0)}/{values.get('frames', 0)} photos read)")
    except Exception as e:
        reading['camera_ok'] = False
        reading['read_ok'] = False
        reading['error'] = str(e)[:200]
        with state_lock:
            STATE['last_error'] = str(e)
        log('ERROR', e)
        if args.verbose:
            traceback.print_exc()
    finally:
        with state_lock:
            STATE['busy'] = ''
    with state_lock:
        STATE['last_reading'] = reading
        if photo:
            STATE['last_photo'] = photo

    if do_publish and not args.no_push:
        with state_lock:
            STATE['busy'] = 'sending to GitHub'
            photo = photo or STATE.get('last_photo')
        try:
            publish(cfg, make_files(cfg, reading, photo, now))
            with state_lock:
                STATE['last_publish'] = time.time()
                STATE['last_publish_ok'] = True
                STATE['last_publish_error'] = None
            log('published to GitHub')
        except Exception as e:
            with state_lock:
                STATE['last_publish'] = time.time()
                STATE['last_publish_ok'] = False
                STATE['last_publish_error'] = str(e)
            log('PUBLISH ERROR', e)
        finally:
            with state_lock:
                STATE['busy'] = ''
    elif do_publish and args.no_push:
        out = os.path.join(WORK, 'out')
        os.makedirs(out, exist_ok=True)
        for name, data in make_files(cfg, reading, photo, now).items():
            with open(os.path.join(out, name), 'wb') as f:
                f.write(data if isinstance(data, bytes) else data.encode())
        log('(no-push) files written to', out)
    return reading


# ---------------------------------------------------------------- setup web page

class Setup(BaseHTTPRequestHandler):
    args = None

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype='application/json'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _file(self, fn, ctype):
        if not os.path.exists(fn):
            return self._send(404, {'error': 'not yet'})
        with open(fn, 'rb') as f:
            self._send(200, f.read(), ctype)

    def do_GET(self):
        p = self.path.split('?')[0]
        if p == '/':
            return self._file(os.path.join(HERE, 'setup.html'), 'text/html; charset=utf-8')
        if p == '/frame.jpg':
            return self._file(os.path.join(WORK, 'frame.jpg'), 'image/jpeg')
        if p == '/overlay.png':
            return self._file(os.path.join(WORK, 'overlay.png'), 'image/png')
        if p == '/api/status':
            cfg = load_config()
            with state_lock:
                s = {k: v for k, v in STATE.items() if k != 'last_photo'}
            s['config'] = {k: cfg.get(k) for k in ('box', 'lens_position', 'rotate_180', 'github_owner',
                                                   'github_repo', 'capture_every_s', 'publish_every_s')}
            if cfg.get('github_owner') and cfg.get('github_repo'):
                s['dashboard'] = f"https://{cfg['github_owner']}.github.io/{cfg['github_repo']}/"
            return self._send(200, s)
        self._send(404, {'error': 'not found'})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        try:
            body = json.loads(self.rfile.read(n) or b'{}')
        except ValueError:
            return self._send(400, {'error': 'bad json'})
        p = self.path.split('?')[0]
        try:
            if p == '/api/photo':
                cfg = load_config()
                if 'lens_position' in body:
                    cfg['lens_position'] = body['lens_position']
                if 'rotate_180' in body:
                    cfg['rotate_180'] = bool(body['rotate_180'])
                im = capture(cfg, 1, self.args.mock)[0]
                save_frame(im)
                return self._send(200, {'ok': True})
            if p == '/api/test':
                box = _clean_box(body.get('box'))
                fn = os.path.join(WORK, 'frame_full.jpg')
                if not os.path.exists(fn):
                    return self._send(400, {'error': 'take a photo first'})
                im = Image.open(fn)
                im.load()
                if body.get('autofit'):
                    _, box, _, _ = lcdreader.auto_fit(im, box)
                values, lines, ink, rows = lcdreader.read_display(im, box)
                lcdreader.overlay(ink, rows, lines).save(os.path.join(WORK, 'overlay.png'))
                return self._send(200, {'ok': True, 'box': box, 'values': values, 'lines': lines})
            if p == '/api/save':
                changes = {}
                if 'box' in body:
                    changes['box'] = _clean_box(body['box'])
                if 'lens_position' in body:
                    lp = body['lens_position']
                    changes['lens_position'] = None if lp in (None, '') else float(lp)
                if 'rotate_180' in body:
                    changes['rotate_180'] = bool(body['rotate_180'])
                save_config(changes)
                with state_lock:
                    STATE['force_publish'] = True
                wake.set()
                return self._send(200, {'ok': True})
            if p == '/api/publish':
                with state_lock:
                    STATE['force_publish'] = True
                wake.set()
                return self._send(200, {'ok': True})
        except Exception as e:
            return self._send(500, {'error': str(e)})
        self._send(404, {'error': 'not found'})


def _clean_box(b):
    if not b or len(b) != 4:
        raise ValueError('box must be [x0, y0, x1, y1]')
    x0, y0, x1, y1 = [min(max(float(v), 0.0), 1.0) for v in b]
    if x1 - x0 < 0.02 or y1 - y0 < 0.02:
        raise ValueError('box is too small')
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def start_setup_server(cfg, args):
    Setup.args = args
    srv = ThreadingHTTPServer(('0.0.0.0', int(cfg.get('port', 8080))), Setup)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"setup page on port {cfg.get('port', 8080)}")
    return srv


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--once', action='store_true', help='one capture + publish, then exit')
    ap.add_argument('--test-push', action='store_true', help='push a test file to GitHub and exit')
    ap.add_argument('--mock', help='use this photo instead of the camera')
    ap.add_argument('--no-push', action='store_true', help='do not publish to GitHub')
    ap.add_argument('--no-web', action='store_true', help='do not start the setup page')
    ap.add_argument('-v', '--verbose', action='store_true')
    args = ap.parse_args()
    cfg = load_config()
    os.makedirs(WORK, exist_ok=True)

    if args.test_push:
        now = time.time()
        publish(cfg, {'latest.json': json.dumps({'updated': int(now), 'test': True,
                                                 'camera_ok': True, 'read_ok': False}),
                      'README.md': 'Test push from the solar camera.\n'})
        print('OK: pushed to the data branch of', f"{cfg['github_owner']}/{cfg['github_repo']}")
        return

    if args.once:
        cycle(cfg, args, True)
        return

    if not args.no_web:
        start_setup_server(cfg, args)
    log(f'solarcam {VERSION} running: reading every {cfg["capture_every_s"]} s, '
        f'publishing every {cfg["publish_every_s"]} s')
    next_publish = 0
    while True:
        cfg = load_config()
        with state_lock:
            force = STATE['force_publish']
            STATE['force_publish'] = False
        do_pub = force or time.time() >= next_publish
        cycle(cfg, args, do_pub)
        if do_pub:
            next_publish = time.time() + cfg['publish_every_s'] - 5
        wake.wait(timeout=max(5, cfg['capture_every_s']))
        wake.clear()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
