"""Effective threshold drop of the geo "threshold" strategy per (class, zone).

tau(c, z) = max(decode, tau(c) - delta): where tau(c) is already at the decode
floor, the drop is 0. Reads assets/config/safety_thresholds.json.

    python tool/review/geo_delta_table.py --out results/review_fixes/geo_delta.csv
"""
import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import safety_config  # noqa: E402


def rows(config: dict) -> list[dict]:
    out = []
    for zone, classes in config["geo"]["lowered"].items():
        for name in classes:
            base = config["classes"][name]
            out.append({"zone": zone, "class": name, "tau_base": base,
                        "tau_zone": safety_config.class_threshold(config, name, zone=zone, mode="geo")
                        if safety_config.geo_strategy(config) == "threshold" else
                        safety_config.class_threshold(safety_config.with_strategy(config, "threshold"),
                                                      name, zone=zone, mode="geo"),
                        "effective_delta": safety_config.effective_delta(config, name, zone)})
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    config = safety_config.load_config()
    table = rows(config)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(table[0]))
        writer.writeheader()
        writer.writerows(table)
    for value in (0.0, 0.05, 0.1):
        pairs = [f"{r['class']}@{r['zone']}" for r in table if abs(r["effective_delta"] - value) < 1e-9]
        print(f"effective delta {value:.2f}: {len(pairs)} pairs: {', '.join(pairs)}")
    print(f"decode floor {safety_config.decode_threshold(config)}, delta {config['geo']['delta']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
