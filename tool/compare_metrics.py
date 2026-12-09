"""Shows and compares the warning-threshold metrics of the on-device YOLO.

Reads the reports of ``model_quality_gate.py --tune-thresholds`` (recall,
precision, F2 and counts of every class at each threshold 0.10..0.70), so it
needs neither the model nor the dataset. Compares two sets of per-class
thresholds (by default the last commit against the working tree) on every
report, and the splits against each other.

    python tool/compare_metrics.py                      # HEAD vs working tree, valid and test
    python tool/compare_metrics.py --before 0.55        # vs one threshold for every class
    python tool/compare_metrics.py --before HEAD~1      # vs the thresholds of another commit
    python tool/compare_metrics.py --before old_safety_service.dart
    python tool/compare_metrics.py --curve Person       # the whole curve of one class
    python tool/compare_metrics.py --csv metrics.csv    # every number, for a spreadsheet
    python tool/compare_metrics.py --reports a.json b.json

Metrics are per single image. The app also needs 2 of 3 frames to confirm a
warning, so its false alarms on the street are fewer than FP here.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import model_quality_gate as gate  # noqa: E402

DEFAULT_REPORTS = (gate.QUALITY / "thresholds.json", gate.QUALITY / "thresholds_test.json")
SAFETY_RULES_PATH = "lib/services/safety_service.dart"  # thresholds before the shared config
CONFIG_PATH = "assets/config/safety_thresholds.json"
# Splits disagreeing by more than this (recall or precision) are flagged.
SPLIT_GAP = 0.10


def thresholds_from(spec: str) -> tuple[dict[str, float] | float, str]:
    """Per-class thresholds and a label. ``spec``: a number (every class),
    ``now`` (the working tree), a safety_thresholds.json or safety_service.dart
    path, or a git revision (its config file, or its Dart rules if older)."""
    try:
        value = float(spec)
    except ValueError:
        pass
    else:
        if not any(abs(value - point) < 1e-6 for point in gate.SWEEP):
            raise ValueError(f"{spec} is not on the sweep grid: {', '.join(f'{t:.2f}' for t in gate.SWEEP)}")
        return value, f"{value:.2f} for all"
    if spec == "now":
        return gate.app_thresholds(), "working tree"
    path = Path(spec)
    if path.is_file():
        text = path.read_text(encoding="utf-8")
        parse = gate.parse_config_thresholds if path.suffix == ".json" else gate.parse_app_thresholds
        return parse(text), str(path)

    def show(file):
        return subprocess.run(["git", "show", f"{spec}:{file}"], cwd=gate.ROOT, capture_output=True,
                              text=True, encoding="utf-8", check=True).stdout

    try:
        return gate.parse_config_thresholds(show(CONFIG_PATH)), f"git {spec}"
    except (OSError, subprocess.CalledProcessError):
        pass
    try:
        text = show(SAFETY_RULES_PATH)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"not a number, file or git revision: {spec}") from exc
    return gate.parse_app_thresholds(text), f"git {spec}"


def threshold_for(thresholds: dict[str, float] | float, name: str) -> float | None:
    return thresholds if isinstance(thresholds, float) else thresholds.get(name)


def row_at(entry: dict, threshold: float | None) -> dict | None:
    """The curve point of ``threshold``; None off the sweep grid."""
    if threshold is None:
        return None
    return next((row for row in entry["curve"] if abs(row["threshold"] - threshold) < 1e-6), None)


def best_usable(entry: dict, floor: float) -> dict | None:
    """Best F2 the app can actually use (boxes below the decode floor never reach it)."""
    return gate.recommend([row for row in entry["curve"] if row["threshold"] >= floor - 1e-6])


def totals(rows: list[dict | None]) -> dict | None:
    """Micro average over classes, each at its own threshold."""
    if not rows or any(row is None for row in rows):
        return None
    tp, fp, fn = (sum(row[key] for row in rows) for key in ("tp", "fp", "fn"))
    value = gate.f2(tp, fp, fn)
    return {"threshold": None, "tp": tp, "fp": fp, "fn": fn,
            "recall": round(tp / (tp + fn), 4) if tp + fn else None,
            "precision": round(tp / (tp + fp), 4) if tp + fp else None,
            "f2": None if value is None else round(value, 4)}


def compare_report(report: dict, before, now) -> list[dict]:
    """One row per class (most ground truth first) plus the micro total."""
    floor = report["app_decode_threshold"]
    rows = []
    for name, entry in sorted(report["classes"].items(), key=lambda item: -item[1]["gt"]):
        usable = best_usable(entry, floor)
        rows.append({
            "class": name, "gt": entry["gt"], "low_support": entry["low_support"],
            "before": row_at(entry, threshold_for(before, name)),
            "now": row_at(entry, threshold_for(now, name)),
            "best_usable": usable, "best": entry["recommended"],
            "best_below_floor": bool(entry["recommended"] and usable
                                     and entry["recommended"]["f2"] > usable["f2"]),
        })
    rows.append({"class": "all classes", "gt": sum(row["gt"] for row in rows), "low_support": False,
                 "before": totals([row["before"] for row in rows]),
                 "now": totals([row["now"] for row in rows]),
                 "best_usable": totals([row["best_usable"] for row in rows]),
                 "best": totals([row["best"] for row in rows]), "best_below_floor": False})
    return rows


def number(value, width=5, digits=2, sign=False) -> str:
    if value is None:
        return "-".rjust(width)
    return f"{value:+.{digits}f}".rjust(width) if sign else f"{value:.{digits}f}".rjust(width)


def cell(row: dict | None) -> str:
    """thr  rec  prec  F2   FP"""
    if row is None:
        return f"{'n/a':>5} {'':5} {'':5} {'':5} {'':5}"
    threshold = "mixed" if row["threshold"] is None else number(row["threshold"])
    return (f"{threshold:>5} {number(row['recall'])} {number(row['precision'])} "
            f"{number(row['f2'])} {row['fp']:5}")


def delta(before: dict | None, now: dict | None, key: str) -> str:
    if before is None or now is None or before[key] is None or now[key] is None:
        return number(None, 6)
    return number(now[key] - before[key], 6, sign=True)


def print_report(report: dict, rows: list[dict], before_label: str, now_label: str) -> None:
    print(f"\n{report['split']}: {report['images']} images ({report['subset']}), "
          f"model {report['model_sha256'][:12]}; before = {before_label}, now = {now_label}")
    head = f"{'thr':>5} {'rec':>5} {'prec':>5} {'F2':>5} {'FP':>5}"
    print(f"{'':16} {'':5} | {'before':^29} | {'now':^29} | {'change':^20} | best F2 >= "
          f"{report['app_decode_threshold']:.2f}")
    print(f"{'class':16} {'gt':>5} | {head} | {head} | {'rec':>6} {'prec':>6} {'F2':>6} | "
          f"{'thr':>5} {'F2':>5}  flags")
    for row in rows:
        if row["class"] == "all classes":
            print("-" * 120)
        flags = [flag for flag, on in (("low support", row["low_support"]),
                                       (f"best < {report['app_decode_threshold']:.2f}", row["best_below_floor"])) if on]
        usable = row["best_usable"]
        usable_cell = (f"{'mixed' if usable and usable['threshold'] is None else number(usable and usable['threshold'])} "
                       f"{number(usable and usable['f2'])}")
        print(f"{row['class']:16} {row['gt']:5} | {cell(row['before'])} | {cell(row['now'])} | "
              f"{delta(row['before'], row['now'], 'recall')} {delta(row['before'], row['now'], 'precision')} "
              f"{delta(row['before'], row['now'], 'f2')} | {usable_cell}  {', '.join(flags)}")
    missing = [row["class"] for row in rows[:-1] if row["before"] is None or row["now"] is None]
    if missing:
        print(f"n/a: threshold not on the sweep grid {gate.SWEEP[0]}..{gate.SWEEP[-1]} "
              f"or class without a rule: {', '.join(missing)}")


def print_splits(reports: list[dict], tables: list[list[dict]]) -> None:
    """The current thresholds on every split side by side: a large gap means
    the class has too few examples to trust either number."""
    names = [report["split"] for report in reports]
    print(f"\nnow, split against split (gap > {SPLIT_GAP:.2f} flagged)")
    print(f"{'class':16} " + " | ".join(f"{name:^23}" for name in names) + " | flags")
    print(f"{'':16} " + " | ".join(f"{'gt':>5} {'rec':>5} {'prec':>5} {'F2':>5}" for _ in names))
    by_class = [{row["class"]: row for row in table} for table in tables]
    for name in [row["class"] for row in tables[0]]:
        cells, values = [], []
        for rows in by_class:
            row = rows.get(name)
            now = row and row["now"]
            values.append(now)
            cells.append(f"{row['gt'] if row else 0:5} {number(now and now['recall'])} "
                         f"{number(now and now['precision'])} {number(now and now['f2'])}")
        gaps = [key for key in ("recall", "precision")
                if all(v and v[key] is not None for v in values)
                and max(v[key] for v in values) - min(v[key] for v in values) > SPLIT_GAP]
        print(f"{name:16} " + " | ".join(cells) + (f" | unstable {', '.join(gaps)}" if gaps else ""))


def print_curve(reports: list[dict], name: str, before, now) -> None:
    for report in reports:
        entry = next((value for key, value in report["classes"].items() if key.lower() == name.lower()), None)
        if entry is None:
            raise ValueError(f"no class {name!r}; known: {', '.join(report['classes'])}")
        key = next(key for key in report["classes"] if key.lower() == name.lower())
        marks = {threshold_for(before, key): "before", threshold_for(now, key): "now"}
        best = entry["recommended"]["threshold"] if entry["recommended"] else None
        print(f"\n{key}, {report['split']} (gt={entry['gt']})")
        print(f"{'thr':>5} {'rec':>5} {'prec':>5} {'F2':>5} {'TP':>5} {'FP':>5} {'FN':>5}")
        for row in entry["curve"]:
            notes = [label for threshold, label in marks.items()
                     if threshold is not None and abs(threshold - row["threshold"]) < 1e-6]
            if best is not None and abs(best - row["threshold"]) < 1e-6:
                notes.append("best F2")
            if row["threshold"] < report["app_decode_threshold"] - 1e-6:
                notes.append("below decode floor")
            print(f"{number(row['threshold'])} {number(row['recall'])} {number(row['precision'])} "
                  f"{number(row['f2'])} {row['tp']:5} {row['fp']:5} {row['fn']:5}  {', '.join(notes)}")


def write_csv(path: Path, reports: list[dict], tables: list[list[dict]]) -> None:
    columns = ["split", "class", "gt", "low_support"]
    for which in ("before", "now", "best_usable", "best"):
        columns += [f"{which}_{key}" for key in ("threshold", "recall", "precision", "f2", "tp", "fp", "fn")]
    with path.open("w", newline="", encoding="utf-8") as target:
        writer = csv.writer(target)
        writer.writerow(columns)
        for report, rows in zip(reports, tables):
            for row in rows:
                line = [report["split"], row["class"], row["gt"], row["low_support"]]
                for which in ("before", "now", "best_usable", "best"):
                    point = row[which] or {}
                    line += [point.get(key) for key in ("threshold", "recall", "precision", "f2", "tp", "fp", "fn")]
                writer.writerow(line)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reports", type=Path, nargs="+",
                        help="--tune-thresholds JSON reports (default: tool/quality/thresholds*.json)")
    parser.add_argument("--before", default="HEAD",
                        help="number, git revision, safety_thresholds.json or old safety_service.dart path (default: HEAD)")
    parser.add_argument("--now", default="now",
                        help="same forms; default: the working tree's assets/config/safety_thresholds.json")
    parser.add_argument("--curve", metavar="CLASS", help="print the whole curve of one class")
    parser.add_argument("--csv", type=Path, help="write every number to this CSV file")
    args = parser.parse_args(argv)

    paths = args.reports or [path for path in DEFAULT_REPORTS if path.is_file()]
    if not paths:
        print("No reports. Create them with: python tool/model_quality_gate.py --tune-thresholds "
              "--split valid", file=sys.stderr)
        return 2
    try:
        reports = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
        before, before_label = thresholds_from(args.before)
        now, now_label = thresholds_from(args.now)
        if args.curve:
            print_curve(reports, args.curve, before, now)
            return 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    tables = [compare_report(report, before, now) for report in reports]
    for report, rows in zip(reports, tables):
        print_report(report, rows, before_label, now_label)
    if len(reports) > 1:
        print_splits(reports, tables)
    if len({report["model_sha256"] for report in reports}) > 1:
        print("\nwarning: the reports come from different models")
    print(f"\n{reports[0]['note']}")
    if args.csv:
        write_csv(args.csv, reports, tables)
        print(f"Written: {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
