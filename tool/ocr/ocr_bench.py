"""Reading quality on drawn signs: text size x phone tilt x variant.

Drawn signs, not photos: good for comparing variants, not for quoting an
accuracy in the field.  python tool/ocr/ocr_bench.py [--full] [--json out]
"""
import argparse
import io
import json
import re
import unicodedata
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import ocr_reference as ref
import ocr_text

BOLD, PLAIN, SERIF = "arialbd.ttf", "arial.ttf", "timesbd.ttf"
W, H = 720, 1280  # the upright camera frame
# (rows of words; a word gap over 1.5 em separates boxes), font, text, sign
SIGNS = {
    "аптека": (["АПТЕКА 24"], BOLD, (255, 255, 255), (20, 110, 60)),
    "дәріхана": (["Дәріхана", "Қош келдіңіз"], PLAIN, (20, 20, 20), (235, 235, 225)),
    "выход": (["ВЫХОД"], BOLD, (255, 255, 255), (0, 120, 50)),
    "осторожно": (["Осторожно,", "скользкий пол"], BOLD, (0, 0, 0), (245, 205, 0)),
    "касса": (["КАССА     БУФЕТ"], BOLD, (30, 30, 90), (225, 230, 240)),
    "часы": (["Режим работы", "09:00 - 18:00"], PLAIN, (40, 40, 40), (250, 250, 250)),
    "улица": (["улица Абая, 52"], SERIF, (255, 255, 255), (20, 60, 150)),
    "ремонт": (["Ремонт обуви", "2 этаж"], PLAIN, (180, 30, 30), (240, 240, 240)),
}
BUSES = {"32": "32", "141": "141", "12А": "12А", "7": "7", "206": "206", "95": "95"}


def scene(name, size, tilt, seed):
    """Frame with the sign centred, the phone turned by `tilt`."""
    rng = np.random.default_rng(seed)
    side = 1700
    noise = rng.integers(150, 200, (side // 40, side // 40, 3), np.uint8)
    img = Image.fromarray(noise).resize((side, side), Image.BICUBIC)
    draw = ImageDraw.Draw(img)
    if name in BUSES:
        texts, font, ink, sign = [BUSES[name]], BOLD, (255, 190, 40), (15, 15, 15)
    else:
        texts, font, ink, sign = SIGNS[name]
    face = ImageFont.truetype(f"C:/Windows/Fonts/{font}", round(size / 0.72))  # size = capital height
    boxes = [draw.textbbox((0, 0), t, font=face) for t in texts]
    tw, pitch = max(b[2] for b in boxes), round(size * 2)
    x, y = side // 2 - tw // 2, side // 2 - pitch * len(texts) // 2
    pad = size
    draw.rectangle((x - pad, y - pad // 2, x + tw + pad, y + pitch * len(texts) + pad // 2), fill=sign)
    for i, t in enumerate(texts):
        draw.text((x, y + i * pitch), t, font=face, fill=ink)
    img = img.rotate(-tilt, Image.BICUBIC)  # PIL turns counter-clockwise
    left, top = (side - W) // 2, (side - H) // 2
    img = img.crop((left, top, left + W, top + H)).filter(ImageFilter.GaussianBlur(0.7))
    shot = np.asarray(img, np.float32) + rng.normal(0, 4, (H, W, 3))
    return Image.fromarray(np.clip(shot, 0, 255).astype(np.uint8)), " ".join(" ".join(texts).split())


def level(img, roll):
    """Whole frame turned back by the sensor angle; nothing is cut off."""
    return img.rotate(roll, Image.BILINEAR, expand=True, fillcolor=(128, 128, 128))


# (models, picture, detector output, roll as the phone reports it) -> lines
# in reading order
VARIANTS = {
    "before": lambda m, img, prob, roll: sorted(
        ref.read(m, img, 0, rotated=False, prob=prob), key=lambda l: (l["cy"] - l["height"] / 2, l["cx"])),
    "level": lambda m, img, prob, roll: flat(ref.read(m, level(img, roll), 0, rotated=False)),
    "boxes": lambda m, img, prob, roll: flat(ref.read(m, img, 0, prob=prob)),
    "boxes+sensor": lambda m, img, prob, roll: flat(ref.read(m, img, roll, prob=prob)),
    # What the app does: OcrEngine.kt, then lib/services/ocr_text.dart.
    "app": lambda m, img, prob, roll: [
        dict(text=t) for t in ocr_text.phrases(ref.read(m, img, roll, prob=prob, quarters=True))],
}


def flat(lines):
    return [line for row in ocr_text.rows(lines) for line in row]


def plain(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (ca != cb))
    return row[-1]


MODELS = None


def job(task):
    global MODELS
    MODELS = MODELS or ref.load(threads=1)
    name, size, tilt, jpeg, variants, seed = task
    img, truth = scene(name, size, tilt, seed)
    if jpeg:
        data = io.BytesIO()
        img.save(data, "JPEG", quality=jpeg)
        img = Image.open(data).convert("RGB")
    roll = tilt + np.random.default_rng(seed + 1).normal(0, 2)  # sensor error
    prob = ref.det_prob(MODELS[0], np.asarray(img, np.float32))
    out = []
    for variant in variants:
        got = plain(" ".join(line["text"] for line in VARIANTS[variant](MODELS, img, prob, roll)))
        out.append(dict(sign=name, size=size, tilt=tilt, jpeg=jpeg, variant=variant, truth=truth, got=got,
                        exact=got == truth, cer=min(1.0, distance(got, truth) / len(truth))))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tilts", type=float, nargs="*", default=[0, -10, 20, -45, 90])
    parser.add_argument("--sizes", type=int, nargs="*", default=[14, 24, 48])
    parser.add_argument("--variants", nargs="*", default=["before", "app"])
    parser.add_argument("--jpeg", type=int, nargs="*", default=[78], help="quality; 0: no JPEG")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--json")
    parser.add_argument("--show", type=int, default=0, help="print this many wrong answers per variant")
    args = parser.parse_args()
    tasks = [(name, size, tilt, jpeg, args.variants, 1000 * i + size)
             for i, name in enumerate([*SIGNS, *BUSES])
             for size in args.sizes for tilt in args.tilts for jpeg in args.jpeg]
    with ProcessPoolExecutor(args.workers) as pool:
        results = [r for part in pool.map(job, tasks, chunksize=4) for r in part]
    for label, names in (("signs", SIGNS), ("bus numbers", BUSES)):
        print(f"\n{label}: exact answers, % (mean character error, %); {len(names) * len(args.sizes)} pictures per cell")
        print(f"{'variant':>14} {'jpeg':>4} " + " ".join(f"{t:>9g}°" for t in args.tilts) + f" {'all':>10}")
        for variant in args.variants:
            for jpeg in args.jpeg:
                def cell(tilt=None):
                    part = [r for r in results if r["sign"] in names and r["variant"] == variant
                            and r["jpeg"] == jpeg and tilt in (None, r["tilt"])]
                    return f"{100 * np.mean([r['exact'] for r in part]):3.0f} ({100 * np.mean([r['cer'] for r in part]):3.0f})"
                print(f"{variant:>14} {jpeg:>4} " + " ".join(f"{cell(t):>10}" for t in args.tilts) + f" {cell():>10}")
    for variant in args.variants if args.show else []:
        wrong = [r for r in results if r["variant"] == variant and not r["exact"]]
        print(f"\n{variant}: {len(wrong)} wrong")
        for r in wrong[:: max(1, len(wrong) // args.show)][: args.show]:
            print(f"  {r['size']:>3}px {r['tilt']:>4g}° {r['truth']!r} -> {r['got']!r}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
