"""Reads the SMA Sunny Remote Control home screen from a photo.

The display is a dot-matrix LCD with a 5x7 font. Instead of general OCR,
each character is sampled as a 5x7 grid of dots and matched against the
font, which is far more reliable for this kind of screen.
Needs only numpy and Pillow.
"""
import re
import numpy as np
from PIL import Image, ImageFilter

# 5x7 font (HD44780 style, which the SRC display uses). '1' = dot on.
FONT = {
    '0': ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    '1': ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    '2': ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    '3': ["11111", "00010", "00100", "00010", "00001", "10001", "01110"],
    '4': ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    '5': ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    '6': ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    '7': ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    '8': ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    '9': ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    '.': ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    ':': ["00000", "01100", "01100", "00000", "01100", "01100", "00000"],
    '-': ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    '%': ["11000", "11001", "00010", "00100", "01000", "10011", "00011"],
    'k': ["10000", "10000", "10010", "10100", "11000", "10100", "10010"],
    'W': ["10001", "10001", "10001", "10101", "10101", "10101", "01010"],
    'V': ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    'h': ["10000", "10000", "10110", "11001", "10001", "10001", "10001"],
    'A': ["01110", "10001", "10001", "10001", "11111", "10001", "10001"],
}


def _trim(rows):
    """Return the font glyph as a float array cut down to its inked columns."""
    a = np.array([[c == '1' for c in r] for r in rows], dtype=np.float32)
    cols = np.where(a.any(axis=0))[0]
    return a[:, cols.min():cols.max() + 1]


TEMPLATES = {ch: _trim(g) for ch, g in FONT.items()}


def _runs(mask, min_len=1):
    out, start = [], None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if i - start >= min_len:
                out.append((start, i))
            start = None
    if start is not None and len(mask) - start >= min_len:
        out.append((start, len(mask)))
    return out


def _otsu(values):
    hist, _ = np.histogram(values, bins=256, range=(0, 1))
    p = hist / max(hist.sum(), 1)
    w = np.cumsum(p)
    mu = np.cumsum(p * np.arange(256))
    sb = (mu[-1] * w - mu) ** 2 / np.maximum(w * (1 - w), 1e-9)
    return (np.argmax(sb) + 0.5) / 256


def prepare(img, box):
    """Crop to the LCD box (fractions x0,y0,x1,y1), flatten lighting.

    Returns 'ink' (0 = background, 1 = darkest dot) as a float array.
    """
    W, H = img.size
    x0, y0, x1, y1 = box
    crop = img.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H))).convert('L')
    # work at a fixed width so the filters behave the same for any camera
    target_w = 900
    scale = target_w / crop.width
    crop = crop.resize((target_w, max(40, int(crop.height * scale))), Image.BILINEAR)
    smooth = crop.filter(ImageFilter.GaussianBlur(1.5))
    background = smooth.filter(ImageFilter.MaxFilter(21)).filter(ImageFilter.GaussianBlur(12))
    g = np.asarray(smooth, np.float32)
    b = np.asarray(background, np.float32)
    ratio = g / np.maximum(b, 1.0)          # 1 = background, lower = darker
    ink = np.clip(1.0 - ratio, 0, 1)
    lo, hi = np.percentile(ink, 50), np.percentile(ink, 99.5)
    ink = np.clip((ink - lo) / max(hi - lo, 1e-3), 0, 1)
    # ignore the bezel edges that sneak into the box
    my, mx = max(2, int(ink.shape[0] * 0.03)), max(2, int(ink.shape[1] * 0.015))
    ink[:my, :] = 0
    ink[-my:, :] = 0
    ink[:, :mx] = 0
    ink[:, -mx:] = 0
    return _deskew(ink)


def _deskew(ink):
    """Straighten a slightly rotated photo: pick the angle that makes the
    text rows sharpest in the horizontal profile."""
    im = Image.fromarray((ink * 255).astype(np.uint8))
    small = im.resize((im.width // 2, im.height // 2), Image.BILINEAR)

    def score(ang):
        r = np.asarray(small.rotate(ang, resample=Image.BILINEAR), np.float32)
        return np.var(r.mean(axis=1))

    best = max((score(a), a) for a in np.arange(-3.0, 3.01, 0.5))
    best = max((score(a), a) for a in np.arange(best[1] - 0.375, best[1] + 0.38, 0.125))
    if best[1] != 0:
        ink = np.asarray(im.rotate(best[1], resample=Image.BILINEAR), np.float32) / 255
    # bezel edges show up as solid lines across the box: text never covers
    # that much of a row or column, so blank those lines out
    m = ink > 0.5
    ink = ink.copy()
    ink[_longest_runs(m) > 0.2 * m.shape[1], :] = 0
    ink[:, _longest_runs(m.T) > 0.5 * m.shape[0]] = 0
    return ink


def _longest_runs(m):
    """Length of the longest run of True in each row of a 2-D bool array."""
    out = np.zeros(m.shape[0], np.int32)
    padded = np.zeros((m.shape[0], m.shape[1] + 2), np.int8)
    padded[:, 1:-1] = m
    d = np.diff(padded, axis=1)
    for i in range(m.shape[0]):
        starts = np.where(d[i] == 1)[0]
        ends = np.where(d[i] == -1)[0]
        if len(starts):
            out[i] = (ends - starts).max()
    return out


def find_rows(ink, nrows=4):
    """The home screen has 4 evenly spaced text rows. Fit the spacing."""
    H = ink.shape[0]
    mask = ink > 0.5
    prof = mask.mean(axis=1)
    prof = np.convolve(prof, np.ones(3) / 3, mode='same')
    best = None
    for period in np.arange(H / 4.8, H / 3.6, 0.5):
        h = 0.7 * period
        for off in np.arange(0, H - (nrows - 1) * period - h, 1.0):
            inside = []
            for k in range(nrows):
                a = int(off + k * period)
                inside.append(prof[a:int(a + h)].mean())
            gaps = []
            for k in range(nrows - 1):
                a = int(off + k * period + h)
                gaps.append(prof[a:int(off + (k + 1) * period)].mean())
            score = np.mean(inside) - 2 * np.mean(gaps)
            if best is None or score > best[0]:
                best = (score, period, off)
    _, period, off = best
    rows = []
    for k in range(nrows):
        a = int(off + k * period - 0.1 * period)
        b = int(off + k * period + 0.8 * period)
        a, b = max(a, 0), min(b, H)
        p = prof[a:b]
        on = np.where(p > 0.25 * max(p.max(), 1e-6))[0]
        if len(on) == 0:
            rows.append(None)
            continue
        rows.append((a + on.min(), a + on.max() + 1))
    return rows


def read_row(ink, top, bottom):
    """Turn one text row into a string; unknown shapes become '?'."""
    band = ink[top:bottom]
    h = bottom - top
    pitch = h / 6.8                     # 7 dots minus the last gap
    mask = band > 0.5
    # merge the small gaps between dots so each character is one blob
    k = max(1, int(round(pitch * 0.45)))
    colink = mask.any(axis=0).astype(np.float32)
    colink = np.convolve(colink, np.ones(k), mode='same') > 0
    blobs = [(a, b) for a, b in _runs(colink) if (b - a) > pitch * 0.4]
    text, prev_end = '', None
    for a, b in blobs:
        if prev_end is not None and a - prev_end > pitch * 1.9:
            text += ' '
        text += _match(band[:, a:b], pitch)
        prev_end = b
    return text


def _sample(glyph, ncols, dy=0.0):
    h, w = glyph.shape
    cells = np.zeros((7, ncols), np.float32)
    for i in range(7):
        y0 = int(np.clip(h * (i + 0.25 + dy) / 7, 0, h - 1))
        y1 = int(np.clip(h * (i + 0.75 + dy) / 7, y0 + 1, h)) + 1
        for j in range(ncols):
            x0, x1 = int(w * (j + 0.25) / ncols), int(w * (j + 0.75) / ncols) + 1
            cells[i, j] = glyph[y0:y1, x0:x1].mean()
    return cells


def _match(glyph, pitch):
    est = (glyph.shape[1] + pitch * 0.35) / pitch
    best_ch, best_err = '?', 1e9
    for ch, t in TEMPLATES.items():
        if abs(t.shape[1] - est) > 1.0:
            continue
        for dy in (-0.5, -0.25, 0.0, 0.25, 0.5):
            cells = _sample(glyph, t.shape[1], dy)
            err = np.abs(cells - t).mean()
            if err < best_err:
                best_ch, best_err = ch, err
    return best_ch if best_err < 0.3 else '?'


NUM = r'(-?\d{1,3}\.\d)'


def parse(lines):
    """Pick the values out of the home screen text."""
    out = {}
    joined = [l.replace(' ', '') for l in lines]
    for raw in joined:
        m = re.search(r'(\d{1,2}):(\d{2}):(\d{2})', raw)
        if m and 'display_time' not in out:
            out['display_time'] = ':'.join(m.groups())
    if len(joined) >= 2:
        nums = re.findall(NUM + r'k?W?', joined[1])
        if len(nums) >= 2:
            out['gen_kw'] = float(nums[0])
            out['load_kw'] = float(nums[-1])
    if len(joined) >= 4:
        m = re.search(r'(\d{1,3})%', joined[3])
        if m and 0 <= int(m.group(1)) <= 100:
            out['soc'] = int(m.group(1))
        tail = joined[3][m.end():] if m else joined[3]
        nums = re.findall(NUM + r'k?W?', tail)
        if nums:
            out['batt_kw'] = float(nums[-1])
    return out


def read_display(img, box):
    """Return (values dict, list of row strings, ink array, row positions).
    Row 3 is the line diagram, so it is located but not read."""
    ink = prepare(img, box)
    rows = find_rows(ink)
    lines = []
    for i, r in enumerate(rows):
        lines.append(read_row(ink, *r) if r and i != 2 else '')
    return sanity(parse(lines)), lines, ink, rows


def sanity(values):
    """Drop readings that cannot be right for this system."""
    out = dict(values)
    for k in ('gen_kw', 'load_kw', 'batt_kw'):
        if k in out and abs(out[k]) > 20:
            del out[k]
    if 'soc' in out and not 0 <= out['soc'] <= 100:
        del out['soc']
    return out


def score(values, lines):
    """How complete and clean a reading is (higher is better)."""
    s = 10 * sum(k in values for k in ('soc', 'batt_kw', 'load_kw', 'gen_kw'))
    s += 5 * ('display_time' in values)
    for line in (lines[1:2] + lines[3:4]):
        s += sum(c not in '? ' for c in line) - 2 * line.count('?')
    return s


def _adjust(box, inset_x=0.0, inset_y=0.0, shift_y=0.0):
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    b = (x0 + inset_x * w, y0 + (inset_y + shift_y) * h,
         x1 - inset_x * w, y1 - (inset_y - shift_y) * h)
    return tuple(min(max(v, 0.0), 1.0) for v in b)


def auto_fit(img, box):
    """Nudge the box (height, then vertical position, then width) and keep
    whichever version reads best. Returns (score, box, values, lines)."""
    def trial(b):
        try:
            values, lines, _, _ = read_display(img, b)
        except Exception:
            return None
        return (score(values, lines), b, values, lines)

    best = trial(box)
    for kw, steps in (('inset_x', (-0.02, 0.02, 0.04, 0.07)),
                      ('inset_y', (-0.06, -0.03, 0.03, 0.06, 0.09)),
                      ('shift_y', (-0.03, 0.03)),
                      ('inset_x', (-0.01, 0.01))):
        base = best[1]
        for s in steps:
            t = trial(_adjust(base, **{kw: s}))
            if t and t[0] > best[0]:
                best = t
    return best


def overlay(ink, rows, lines):
    """Picture of what the reader saw: cleaned display, found rows, text."""
    from PIL import ImageDraw
    h, w = ink.shape
    im = Image.fromarray((255 - ink * 255).astype(np.uint8)).convert('RGB')
    canvas = Image.new('RGB', (w, h + 30 * len(rows)), 'white')
    canvas.paste(im, (0, 0))
    d = ImageDraw.Draw(canvas)
    for i, r in enumerate(rows):
        if r:
            d.rectangle([2, r[0], w - 3, r[1]], outline=(220, 60, 40), width=2)
        txt = lines[i] if i < len(lines) else ''
        d.text((8, h + 8 + 30 * i), f'Row {i + 1}: {txt}' if i != 2 else 'Row 3: (diagram, not read)',
               fill=(20, 20, 20))
    return canvas
