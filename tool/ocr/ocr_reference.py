"""Reference of OcrEngine.kt in numpy: the same steps without Android.

Used by ocr_bench.py to compare reading quality on a PC. Angles are degrees
clockwise on the picture (y down): text turned to the right has angle > 0.
A phone turned counter-clockwise by `roll` (CompassMath.roll > 0) sees level
text at angle +roll.
"""
from pathlib import Path

import numpy as np
import onnxruntime as ort

ASSETS = Path(__file__).resolve().parents[2] / "android/app/src/main/assets/ocr"
DET_LIMIT, REC_HEIGHT, REC_MAX_WIDTH = 960, 48, 3200


def load(threads=2):
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    det = ort.InferenceSession(str(ASSETS / "det.onnx"), options, providers=["CPUExecutionProvider"])
    rec = ort.InferenceSession(str(ASSETS / "rec_cyrillic.onnx"), options, providers=["CPUExecutionProvider"])
    labels = (ASSETS / "rec_cyrillic_dict.txt").read_text(encoding="utf-8").split("\n")
    return det, rec, [""] + [c for c in labels if c] + [" "]


def sample(image, xs, ys):
    """Bilinear, no antialiasing, edge pixels repeated (as Skia's filter)."""
    h, w = image.shape[:2]
    x0, y0 = np.floor(xs).astype(int), np.floor(ys).astype(int)
    fx, fy = (xs - x0)[..., None], (ys - y0)[..., None]
    xa, xb = np.clip(x0, 0, w - 1), np.clip(x0 + 1, 0, w - 1)
    ya, yb = np.clip(y0, 0, h - 1), np.clip(y0 + 1, 0, h - 1)
    top = image[ya, xa] * (1 - fx) + image[ya, xb] * fx
    bottom = image[yb, xa] * (1 - fx) + image[yb, xb] * fx
    return top * (1 - fy) + bottom * fy


def resize(image, w, h):
    """The same interpolation on a regular grid, rows first (fast)."""
    def axis(n, size):
        at = (np.arange(n) + 0.5) * size / n - 0.5
        low = np.floor(at).astype(int)
        return np.clip(low, 0, size - 1), np.clip(low + 1, 0, size - 1), (at - low).astype(np.float32)

    a, b, f = axis(h, image.shape[0])
    image = image[a] * (1 - f)[:, None, None] + image[b] * f[:, None, None]
    a, b, f = axis(w, image.shape[1])
    return image[:, a] * (1 - f)[None, :, None] + image[:, b] * f[None, :, None]


def det_size(w, h):
    s = min(1.0, DET_LIMIT / max(h, w))
    return max(32, round(w * s / 32) * 32), max(32, round(h * s / 32) * 32)


def det_prob(det, rgb):
    dw, dh = det_size(rgb.shape[1], rgb.shape[0])
    x = resize(rgb, dw, dh)[:, :, ::-1] / 255.0
    x = (x - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    x = x.transpose(2, 0, 1)[None].astype(np.float32)
    return det.run(None, {det.get_inputs()[0].name: x})[0][0, 0]


def components(prob, thresh=0.3):
    """4-connected regions above the threshold: (ys, xs, mean probability)."""
    from scipy import ndimage  # OcrEngine.kt: a queue, the same regions

    labels, count = ndimage.label(prob > thresh)
    for i, where in enumerate(ndimage.find_objects(labels, count), 1):
        ys, xs = np.nonzero(labels[where] == i)
        ys, xs = ys + where[0].start, xs + where[1].start
        yield ys, xs, float(prob[ys, xs].mean())


def hull(points):
    """Andrew's monotone chain."""
    points = sorted(set(map(tuple, points)))
    if len(points) < 3:
        return points

    def half(ps):
        out = []
        for p in ps:
            while len(out) > 1 and (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1]) - (
                out[-1][1] - out[-2][1]
            ) * (p[0] - out[-2][0]) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]

    return half(points) + half(points[::-1])


def turn(angle, expected):
    """`angle` of an edge, moved by quarter turns to within 45 of `expected`."""
    return expected + (angle - expected + 45) % 90 - 45


def rect(ys, xs, sx, sy, expected, rotated=True):
    """Smallest rectangle around a region, in image pixels:
    (cx, cy, width along the text, height, angle)."""
    rows = {}
    for y, x in zip(ys.tolist(), xs.tolist()):
        a, b = rows.get(y, (x, x))
        rows[y] = (min(a, x), max(b, x))
    points = [(x / sx, yy / sy) for y, (a, b) in rows.items() for x in (a, b + 1) for yy in (y, y + 1)]
    points = np.array(hull(points), float)
    edges = np.roll(points, -1, 0) - points
    angles = [0.0]
    if rotated:
        angles = [turn(a, expected) for a in np.degrees(np.arctan2(edges[:, 1], edges[:, 0]))]
    best = None
    for angle in angles:
        t = np.radians(angle)
        u, v = points @ [np.cos(t), np.sin(t)], points @ [-np.sin(t), np.cos(t)]
        w, h = np.ptp(u), np.ptp(v)
        if best is None or w * h < best[0] - 1e-6:
            cu, cv = (u.max() + u.min()) / 2, (v.max() + v.min()) / 2
            best = (w * h, (cu * np.cos(t) - cv * np.sin(t), cu * np.sin(t) + cv * np.cos(t), w, h, angle))
    return best[1]


def crop(rgb, box):
    cx, cy, w, h, angle = box
    t = np.radians(angle)
    ow, oh = max(1, int(np.ceil(w))), max(1, int(np.ceil(h)))
    u, v = np.meshgrid(np.arange(ow) + 0.5 - ow / 2, np.arange(oh) + 0.5 - oh / 2)
    return sample(rgb, cx + u * np.cos(t) - v * np.sin(t) - 0.5, cy + u * np.sin(t) + v * np.cos(t) - 0.5)


def recognize(rec, labels, image):
    nw = max(8, min(REC_MAX_WIDTH, round(REC_HEIGHT * image.shape[1] / image.shape[0])))
    x = resize(image, nw, REC_HEIGHT)[:, :, ::-1] / 127.5 - 1
    x = x.transpose(2, 0, 1)[None].astype(np.float32)
    probs = rec.run(None, {rec.get_inputs()[0].name: x})[0][0]
    text, scores, previous = "", [], -1
    for k, p in zip(probs.argmax(1), probs.max(1)):
        if k != 0 and k != previous:
            text += labels[k]
            scores.append(p)
        previous = k
    return text, float(np.mean(scores)) if scores else 0.0


def read(models, rgb, expected=0.0, rotated=True, min_score=0.5, box_thresh=0.6, unclip=1.5, min_size=3, prob=None,
         quarters=False):
    """Lines as dicts: text, score, cx, cy, w, h, angle (image pixels).

    quarters: first turn the picture back by the quarter turns nearest to
    `expected`, as the app does; the detector misses large vertical lines.
    """
    det, rec, labels = models
    rgb = np.asarray(rgb, np.float32)
    turns = int(np.floor(expected / 90 + 0.5)) if quarters else 0
    if turns:
        rgb, prob, expected = np.ascontiguousarray(np.rot90(rgb, turns)), None, expected - 90 * turns
    prob = det_prob(det, rgb) if prob is None else prob
    sx, sy = prob.shape[1] / rgb.shape[1], prob.shape[0] / rgb.shape[0]
    lines = []
    for ys, xs, mean in components(prob):
        if mean < box_thresh:
            continue
        cx, cy, w, h, angle = rect(ys, xs, sx, sy, expected, rotated)
        if min(w, h) * min(sx, sy) < min_size:
            continue
        d = w * h * unclip / (2 * (w + h))
        box = (cx, cy, w + 2 * d, h + 2 * d, angle)
        if min(box[2:4]) < 4:
            continue
        text, score = recognize(rec, labels, crop(rgb, box))
        if text.strip() and score >= min_score:
            lines.append(dict(text=text.strip(), score=score, cx=cx, cy=cy, width=box[2], height=box[3], angle=angle))
    return lines

