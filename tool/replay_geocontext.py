"""Replays a walk recorded in the app's test mode through the safety loop in
three modes and compares when and what each would have warned about.

  A  no adaptation: threshold tau(c), confirmation by two frames >= 120 ms apart
  B  lowered threshold near danger: max(0.10, tau(c) - delta)  (geo.strategy "threshold")
  C  confirmation by the first frame near danger               (geo.strategy "confirm")

Input: session folders, or the zips sent by «Экспорт сессии». frames.csv gives
the boxes (all from 0.10 up, so a lower threshold can be replayed) and the zone
of every frame, events.csv what the phone itself did.

Threshold logic is not written again here. It is the app's:
  lib/services/safety_service.dart  SafetyService.evaluate
  lib/services/smart_scene_analyzer.dart
  lib/core/safety_config.dart       SafetyConfig.threshold / fastConfirm
through their Python port tool/safety_loop.py + tool/safety_config.py, which
reads the app's own assets/config/safety_thresholds.json and is checked
against the Dart code on test/fixtures/safety_loop_replay.json. Before the
comparison, the mode the phone ran in is replayed and its events
(above_threshold_first, confirm) are compared with events.csv: "parity".

One object is everything linked by shared boxes: when the box of one thing is
lost for a moment, a mode with a higher threshold sees two tracks where a lower
one sees a single track. Both are then compared by their first warning, so a
warning repeated for the second track is not counted as a gain
(tool/review/geo_modes_replay.py compares track by track and would count it).

Reported, per mode and zone:
  earlier        objects warned sooner than in A, and by how much
  new            objects warned in this mode and never in A
  not confirmed  objects with no box above their threshold in the frame right
                 after the first warning (a proxy of a false alarm)
  per minute     spoken warnings (speech model: 14 characters/s + 0.3 s)

The zone is the one the app logged. --radius R recomputes it from the GPS of
each frame and the map objects; --zones marks takes the tester's own marks
(gt_marks.csv, a mark holds until the next one).

    python tool/replay_geocontext.py session_2026-12-14_10-15-00.zip
    python tool/replay_geocontext.py session_A session_B --radius 20 --out build/replay
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "review"))

import geo_modes_replay as gm  # noqa: E402
import geo_replay as gr  # noqa: E402
import safety_config  # noqa: E402
from session_files import Session, number, percentile, share, share_text  # noqa: E402

MODES = {"A": "uniform", "B": "geo-threshold", "C": "geo-confirm"}
TITLES = {"A": "без адаптации", "B": "снижение порога", "C": "подтверждение по первому кадру"}
ZONE_TITLES = {"crossing": "переход", "roadway": "проезжая часть", "stop": "остановка",
               "entrance": "вход", "other": "прочее"}
SAVED_MAP = Path(__file__).resolve().parents[1] / "assets" / "test_map" / "zones.json"


def frames_of(session: Session) -> list[gr.Frame]:
    """One Frame per ``seq``; its rows are the detections in the app's order."""
    frames: dict[int, gr.Frame] = {}
    for row in session.rows("frames.csv"):
        seq = int(row["seq"])
        frame = frames.get(seq)
        if frame is None:
            frame = frames[seq] = gr.Frame(
                t_ms=number(row["wall_ms"]), loop_us=int(row["t_ms"]) * 1000,
                width=int(row["img_w"]), height=int(row["img_h"]),
                frame_age_ms=number(row["frame_age_ms"]) or 0.0, detections=[], seq=seq, logged=row)
        if row["class"] is not None:
            frame.detections.append({"class_name": row["class"], "confidence": number(row["conf"]),
                                     "bbox": [number(row[k]) for k in ("x1", "y1", "x2", "y2")]})
    return [frames[seq] for seq in sorted(frames)]


def config_of(session: Session, path: Path = safety_config.CONFIG_PATH) -> dict:
    """The thresholds of the repository, if the phone ran with the same."""
    config = safety_config.load_config(path)
    run = session.run
    for name, mine, theirs in (("class thresholds", config["classes"], run.get("class_thresholds")),
                               ("geo.delta", config["geo"]["delta"], run.get("delta")),
                               ("detector", config.get("model_sha256"), run.get("model_sha256"))):
        if theirs is not None and theirs != mine:
            raise SystemExit(f"{session.name}: the phone ran with other {name} than {path}; "
                             "pass the file of that build with --config")
    return {**config, "safety_loop": {**config["safety_loop"],
                                      "speech_min_confidence": run.get("speech_min_confidence", 0),
                                      "same_stairs_gap_ms": run.get("same_stairs_gap_ms", 0)}}


# ---------------------------------------------------------------- zones

def map_objects(session: Session, map_file: Path | None):
    """Frame -> map objects known at that moment, and where they come from."""
    if map_file is None and session.run.get("zone_source") == "saved_map":
        map_file = SAVED_MAP
    if map_file is not None:
        features = gr.features_from({"features": json.loads(Path(map_file).read_text(encoding="utf-8"))["features"]})
        # Only the objects around each frame: the whole district is slow.
        cells: dict[tuple, list] = {}
        for feature in features:
            for cell in _cells(feature.points):
                cells.setdefault(cell, []).append(feature)

        def near(frame, position):
            row, col = _cell(position)
            found = {id(f): f for r in (-1, 0, 1) for c in (-1, 0, 1) for f in cells.get((row + r, col + c), [])}
            return list(found.values())
        return near, f"карта {Path(map_file).name}", CELL_M
    answers = sorted(((r["t_ms"], gr.features_from(r.get("response") or {}), r.get("radius_m") or 0)
                      for r in session.jsonl() if r.get("type") == "zones" and r.get("ok") and r.get("t_ms")),
                     key=lambda a: a[0])
    if not answers:
        raise SystemExit(f"{session.name}: no map answers in the session; pass --map zones.json")

    def latest(frame, position):
        at = frame.loop_us / 1000
        return next((features for t, features, _ in reversed(answers) if t <= at), None)
    return latest, "ответы карты из журнала", min(a[2] for a in answers)


CELL_DEG = 0.002  # 222 m north-south, about 160 m east-west in Almaty
CELL_M = 150


def _cell(position) -> tuple[int, int]:
    return math.floor(position[0] / CELL_DEG), math.floor(position[1] / CELL_DEG)


def _cells(points) -> set:
    """Cells an object crosses, sampled along its line finer than a cell."""
    found = {_cell(points[0])}
    for a, b in zip(points, points[1:]):
        steps = max(1, math.ceil(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / (CELL_DEG / 4)))
        found |= {_cell((a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps))
                  for i in range(1, steps + 1)}
    return found


def zones_by_radius(session: Session, frames, config: dict, radius: float, map_file: Path | None):
    objects, source, limit = map_objects(session, map_file)
    if radius > limit:
        raise SystemExit(f"{session.name}: --radius {radius:g} m is beyond the {limit:g} m of map data kept "
                         "around each point; pass --map with a district map (up to 150 m)")
    geo = {**config["geo"], "radius_m": radius}
    zones = {}
    for frame in frames:
        row = frame.logged
        lat, lon, accuracy = (number(row[k]) for k in ("lat", "lon", "gps_acc_m"))
        zones[frame.seq] = "other"
        # The same GPS rules as GeoZoneService.estimate().
        if (lat is None or lon is None or accuracy is None or accuracy > geo["max_gps_accuracy_m"]
                or (number(row["gps_age_ms"]) or 0) > geo["max_fix_age_s"] * 1000):
            continue
        features = objects(frame, (lat, lon))
        if features is not None:
            zones[frame.seq] = gr.classify_zone((lat, lon), features, geo)[0]
    return zones, f"радиус {radius:g} м, {source}"


def marks_of(session: Session) -> list[tuple[int, str]]:
    return sorted((int(r["t_ms"]), r["true_zone"]) for r in session.rows("gt_marks.csv"))


def zones_by_marks(session: Session, frames):
    """True zone of every frame after the first mark; None before it."""
    marks = marks_of(session)
    return {f.seq: next((zone for t, zone in reversed(marks) if t * 1000 <= f.loop_us), None) for f in frames}


def zone_accuracy(used: dict, true: dict) -> dict:
    pairs = Counter((true[seq], zone) for seq, zone in used.items() if true.get(seq))
    n = sum(pairs.values())
    return {**share(sum(c for (t, u), c in pairs.items() if t == u), n),
            "by_true_zone": {zone: {u: c for (t, u), c in sorted(pairs.items()) if t == zone}
                             for zone in safety_config.ZONES if any(t == zone for t, _ in pairs)}}


# ---------------------------------------------------------------- replay

def compare_objects(base: gm.Run, other: gm.Run) -> list[dict]:
    """One row per object warned in either run. Tracks of the two runs that
    share a box belong to one object, also through a common third track."""
    links: dict[tuple, set] = {("a", tid): set() for tid in base.objects}
    links |= {("x", tid): set() for tid in other.objects}
    for tid, obj in base.objects.items():
        for mate in other.counterparts(obj):
            links["a", tid].add(("x", mate))
            links["x", mate].add(("a", tid))
    rows, seen = [], set()
    for start in links:
        if start in seen:
            continue
        group, queue = set(), [start]
        while queue:
            node = queue.pop()
            if node not in group:
                group.add(node)
                queue += links[node]
        seen |= group

        def first(run, side):
            alerts = [(run.objects[tid]["first_alert"], tid) for s, tid in group
                      if s == side and run.objects[tid]["first_alert"] is not None]
            return min(alerts) if alerts else None
        a, x = first(base, "a"), first(other, "x")
        if a is None and x is None:
            continue
        side, tid = min(group)
        rows.append({"class": (base if side == "a" else other).objects[tid]["class"],
                     "status": "new" if a is None else "lost" if x is None else "matched",
                     "i_a": a and a[0], "i_x": x and x[0],
                     "gain_s": round(base.t_s(a[0]) - other.t_s(x[0]), 3) if a and x else None,
                     "single_frame_x": other.single_frame(other.objects[x[1]]) if x else None})
    return rows


def parity(session: Session, frames, config: dict) -> dict:
    """The phone's own mode and zones, against events.csv: object by object."""
    logged = {("above_threshold_first", int(r["frame_seq"]), r["class"]): int(r["object_track_id"])
              for r in session.rows("events.csv") if r["event"] == "above_threshold_first"}
    counts = Counter((r["event"], int(r["frame_seq"]), r["class"]) for r in session.rows("events.csv")
                     if r["event"] in ("above_threshold_first", "confirm"))
    run = gm.Run(frames, lambda f: f.logged["zone"] or "other", session.run.get("mode", "uniform"), config,
                 session.run.get("warning_detail", "brief"))
    mine = Counter()
    for obj in run.objects.values():
        mine[("above_threshold_first", frames[min(obj["boxes"])].seq, obj["class"])] += 1
        if obj["first_alert"] is not None:
            mine[("confirm", frames[obj["first_alert"]].seq, obj["class"])] += 1
    same = sum((counts & mine).values())
    return {"mode": session.run.get("mode", "uniform"), "objects_logged": len(logged),
            "events_logged": sum(counts.values()), "events_replayed": sum(mine.values()), "events_same": same,
            "identical": counts == mine,
            "only_phone": [list(k) for k in (counts - mine)][:10], "only_replay": [list(k) for k in (mine - counts)][:10]}


def phone_spoken(session: Session) -> int:
    """Warnings the phone started to say: one speech_start row per object, one time per warning."""
    return len({r["t_ms"] for r in session.rows("events.csv") if r["event"] == "speech_start"})


def replay_session(session: Session, args) -> dict:
    frames = frames_of(session)
    if not frames:
        raise SystemExit(f"{session.name}: no frames (detection was not started)")
    config = config_of(session, args.config)
    logged = {f.seq: f.logged["zone"] or "other" for f in frames}
    true = zones_by_marks(session, frames)
    zones, source = logged, "как на телефоне"
    if args.radius is not None:
        zones, source = zones_by_radius(session, frames, config, args.radius, args.map)
    elif args.zones == "marks":
        if not any(true.values()):
            raise SystemExit(f"{session.name}: no zone marks in gt_marks.csv")
        zones, source = {seq: zone or "other" for seq, zone in true.items()}, "отметки человека"

    def zone_of(frame):
        return zones[frame.seq]

    detail = session.run.get("warning_detail", "brief")
    runs = {m: gm.Run(frames, zone_of, name, config, detail) for m, name in MODES.items()}
    objects = []
    for mode, run in runs.items():
        for row in compare_objects(runs["A"], run):
            i = row["i_x"] if row["i_x"] is not None else row["i_a"]
            objects.append({"session": session.name, "mode": mode, "zone": zone_of(frames[i]),
                            "frame_seq": frames[i].seq, "t_ms": frames[i].loop_us // 1000, "class": row["class"],
                            "status": row["status"],
                            "earlier_s": row["gain_s"], "not_confirmed_next_frame": row["single_frame_x"]})
    by_seq = {f.seq: f for f in frames}
    spoken = [{"mode": mode, "zone": zone_of(by_seq[w["frame_seq"]])}
              for mode, run in runs.items() for w in run.result["warnings"]]
    return {"name": session.name, "frames": len(frames), "minutes": sum(gr.zone_minutes(frames, zone_of).values()),
            "zone_minutes": gr.zone_minutes(frames, zone_of), "zones": source,
            "parity": parity(session, frames, config), "phone_spoken": phone_spoken(session),
            "phone_mode": session.run.get("mode"),
            "zone_vs_marks": zone_accuracy(zones, true) if any(true.values()) else None,
            "objects": objects, "spoken": spoken}


def summarize(results: list[dict]) -> list[dict]:
    """Rows per mode, for all zones together ("all") and for each zone."""
    table = []
    for mode in MODES:
        for zone in ("all", *safety_config.ZONES):
            here = [o for r in results for o in r["objects"]
                    if o["mode"] == mode and zone in ("all", o["zone"])]
            minutes = sum(r["minutes"] if zone == "all" else r["zone_minutes"].get(zone, 0.0) for r in results)
            if not here and not minutes:
                continue
            warned = [o for o in here if o["status"] != "lost"]
            new = [o for o in here if o["status"] == "new"]
            earlier = [o["earlier_s"] for o in here if o["status"] == "matched" and o["earlier_s"] > 0]

            def unconfirmed(rows):
                checked = [o["not_confirmed_next_frame"] for o in rows if o["not_confirmed_next_frame"] is not None]
                return share(sum(checked), len(checked))
            spoken = sum(s["mode"] == mode and zone in ("all", s["zone"]) for r in results for s in r["spoken"])
            table.append({
                "mode": mode, "zone": zone, "minutes": round(minutes, 2), "objects_warned": len(warned),
                "same_objects_warned_in_a": sum(o["status"] != "new" for o in here),
                "earlier": len(earlier),
                "earlier_median_s": round(statistics.median(earlier), 3) if earlier else None,
                "earlier_p90_s": round(percentile(earlier, 0.9), 3) if earlier else None,
                "new_objects": len(new), "lost_objects": sum(o["status"] == "lost" for o in here),
                "not_confirmed_all": unconfirmed(warned), "not_confirmed_new": unconfirmed(new),
                "spoken": spoken, "spoken_per_min": round(spoken / minutes, 2) if minutes else None})
    return table


def print_report(results: list[dict], table: list[dict]):
    for r in results:
        p = r["parity"]
        print(f"{r['name']}: кадров {r['frames']}, {r['minutes']:.1f} мин, зоны: {r['zones']}")
        print(f"  сверка с телефоном (режим {p['mode']}): совпало {p['events_same']} из {p['events_logged']} событий"
              + ("" if p["identical"] else f"; только телефон {p['only_phone']}, только прогон {p['only_replay']}"))
        print(f"  телефон произнёс предупреждений: {r['phone_spoken']}")
        if r["zone_vs_marks"]:
            print(f"  зона совпала с отметками человека: {share_text(r['zone_vs_marks'])}")
    print()
    for row in table:
        place = "все зоны" if row["zone"] == "all" else ZONE_TITLES[row["zone"]]
        if row["zone"] == "all":
            print(f"{row['mode']} ({TITLES[row['mode']]})")
        gain = (f", раньше {row['earlier']} (медиана {row['earlier_median_s']} с, p90 {row['earlier_p90_s']} с)"
                if row["earlier"] else "")
        new = (f", добавлено {row['new_objects']}, из них не подтвердились в следующем кадре "
               f"{row['not_confirmed_new']['hits']}/{row['not_confirmed_new']['n']}" if row["new_objects"] else "")
        in_a = "" if row["mode"] == "A" else f" (в A {row['same_objects_warned_in_a']})"
        print(f"  {place:15} {row['minutes']:5.1f} мин: объектов {row['objects_warned']}{in_a}{gain}{new}, "
              f"не подтвердились в следующем кадре {row['not_confirmed_all']['hits']}/{row['not_confirmed_all']['n']}, "
              f"предупреждений в минуту {row['spoken_per_min'] if row['spoken_per_min'] is not None else '–'}")


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sessions", nargs="+", type=Path, help="session folders or exported zips")
    parser.add_argument("--radius", type=float, help="recompute the zones with this radius, metres")
    parser.add_argument("--map", type=Path, help="district map for --radius (tool/make_test_map.py); "
                                                 "default: the one the phone used")
    parser.add_argument("--zones", choices=("app", "marks"), default="app", help="marks: the tester's gt_marks.csv")
    parser.add_argument("--config", type=Path, default=safety_config.CONFIG_PATH, help="the app's thresholds file")
    parser.add_argument("--out", type=Path, help="folder for geocontext.json and objects.csv")
    args = parser.parse_args(argv)
    if args.radius is not None and args.zones == "marks":
        parser.error("--radius and --zones marks exclude each other")
    results = [replay_session(Session(path), args) for path in args.sessions]
    table = summarize(results)
    print_report(results, table)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        report = {"sessions": [{k: v for k, v in r.items() if k not in ("objects", "spoken")} for r in results],
                  "modes": table}
        (args.out / "geocontext.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                                  encoding="utf-8")
        with (args.out / "objects.csv").open("w", encoding="utf-8", newline="") as stream:
            rows = [o for r in results for o in r["objects"]]
            writer = csv.DictWriter(stream, fieldnames=["session", "mode", "zone", "frame_seq", "t_ms", "class",
                                                        "status", "earlier_s", "not_confirmed_next_frame"])
            writer.writeheader()
            writer.writerows(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
