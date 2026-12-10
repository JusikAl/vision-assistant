"""Depth Anything V2 Metric Indoor-Small: AbsRel and ranking quality.

Reads the per-object samples of backend/scripts/depth_research.py
(backend/experiments/results/depth_research/samples_indoor-small.csv) with the
estimate the article uses (eroded_p25, METHOD of that script) and first checks
that the MAE equals models.csv (0.496 NYU, 0.56 DIODE indoor, 0.477 phone).

  abs_rel           mean |d - d*| / d*
  spearman          rank correlation of d and d* over all objects of the set
  pair_accuracy     pairs of objects on the same image (sample_id without its
                    last part) whose true distances differ: share ordered
                    correctly (nearer object predicted nearer); also for pairs
                    >= 0.5 m apart. The phone set has one object per frame and
                    one distance per recording session: its pairs are frames of
                    the same scene (scene_id) at different distances, not
                    objects of one frame.

    python tool/review/depth_ranking.py --out results/review_fixes/depth_ranking.json
"""
import argparse
import csv
import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "backend/experiments/results/depth_research"
METHOD = "eroded_p25"
SETS = {"nyu_v2/indoor": 0.496, "diode/indoor": 0.56, "own_phone_tape/indoor": 0.477}


def ranks(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def spearman(x, y):
    rx, ry = ranks(x), ranks(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = sum((a - mx) ** 2 for a in rx) ** 0.5
    sy = sum((b - my) ** 2 for b in ry) ** 0.5
    return cov / (sx * sy)


def pairs(rows, min_gap):
    by_scene = {}
    for r in rows:
        by_scene.setdefault(r["group"], []).append(r)
    total = right = 0
    for objects in by_scene.values():
        for a, b in itertools.combinations(objects, 2):
            if abs(a["gt"] - b["gt"]) < max(min_gap, 1e-9):
                continue
            total += 1
            right += (a["gt"] < b["gt"]) == (a["pred"] < b["pred"])
    return {"pairs": total, "groups": sum(len(o) > 1 for o in by_scene.values()),
            "accuracy": round(right / total, 4) if total else None}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    samples = list(csv.DictReader((RESULTS / "samples_indoor-small.csv").open(encoding="utf-8")))
    report = {"model": "Depth Anything V2 Metric Indoor-Small", "estimate": METHOD, "sets": {}}
    for name, article_mae in SETS.items():
        source, scene_type = name.split("/")
        rows = [{"gt": float(r["gt"]), "pred": float(r[METHOD]),
                 "group": r["scene_id"] if source == "own_phone_tape" else r["sample_id"].rsplit("/", 1)[0]}
                for r in samples if r["source"] == source and r["scene_type"] == scene_type and r[METHOD]]
        mae = sum(abs(r["pred"] - r["gt"]) for r in rows) / len(rows)
        if round(mae, 3) != article_mae:
            raise SystemExit(f"{name}: MAE {mae:.3f} does not reproduce models.csv {article_mae}")
        report["sets"][name] = {
            "objects": len(rows), "mae_m": round(mae, 3),
            "abs_rel": round(sum(abs(r["pred"] - r["gt"]) / r["gt"] for r in rows) / len(rows), 3),
            "spearman": round(spearman([r["gt"] for r in rows], [r["pred"] for r in rows]), 3),
            "pairs_within": "frames of one scene" if source == "own_phone_tape" else "one image",
            "pair_accuracy": pairs(rows, 0.0),
            "pair_accuracy_ge_0_5m": pairs(rows, 0.5),
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
