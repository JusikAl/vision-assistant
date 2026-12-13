"""Offline replay of the pedestrian field logs in three warning modes.

  A  base thresholds tau(c), an object is accepted after two frames at least
     120 ms apart (the app's uniform mode; also what the logs recorded, since
     the phone received no map data and every frame was in zone "other")
  B  tau(c, z) = max(tau0, tau(c) - Delta(c, z)), two-frame confirmation
     (geo.strategy "threshold")
  C  base thresholds; a class dangerous in the zone is accepted on its first
     frame (geo.strategy "confirm", geo.zone_confirmation_frames = 1)

Baselines without the zone (the fair comparison: is the zone needed at all,
or would a lower threshold everywhere do the same?):
  B-all  the lowered threshold of B on every frame, whatever the zone, for
         every class that is dangerous in some zone (the union of geo.lowered)
  C-all  the first-frame confirmation of C on every frame for the same classes
They exist only in this replay; the app has no such mode.

Forced zones (default). B and C run with the whole log placed in one zone
(roadway, crossing, stop, entrance), one zone at a time. This is an upper
bound: on a real walk only part of the time is spent near such places.

Real zones (--real-zones). B and C take the zone each frame was logged with
(the app's own estimate from GPS and map data), or with --zones-dir the zone
the app's rules give for the logged GPS fix and the map data fetched after the
walk (tool/geo_fetch_zones.py). The zone distribution and the map requests of
every log are reported as well. Every object is then also tagged by where it
was first warned (or, if lost, where A warned it): "zone" when its class is
dangerous in the real zone of that frame, otherwise "elsewhere", and the
summaries are split by it ("by_place"). A geo mode should gain in "zone" and
add little "elsewhere"; B-all and C-all show what lowering everywhere costs.

Safety loop: tool/safety_loop.py, the frame-exact port of
lib/services/safety_service.dart (checked against the Dart service on
test/fixtures/safety_loop_replay.json), driven by tool/geo_replay.py. Before
anything is counted, the replay in the mode the log was recorded in must give
the alerts the phone logged on every frame; otherwise the script stops. With
forced zones, mode A itself is that check.

Objects. A threshold drops boxes before the tracker, so track ids differ
between modes. A track of mode X and a track of mode A are the same object
when they share a detection: the same box of the same frame that passed both
thresholds (fallback: same class, same frame, IoU >= 0.5). B and C never
raise a threshold, so every object warned in A has a counterpart.

Metrics, all from the safety loop's decisions, which replay exactly:
  objects_warned   objects that appear in at least one alert
  first warning    the first frame whose alerts include the object
  gain             t_A - t_X for objects warned in both modes; s, and m at 1.4 m/s
  new_objects      warned in X, never warned in A
  lost_objects     warned in A, never in X
  single_frame     proxy of false alarms: objects with no box above their
                   threshold in the frame right after their first alert
                   (objects whose next frame was dropped as stale or is past
                   the end of the log are left out)
  spoken           warnings spoken by the replay's speech model (14 chars/s
                   + 0.3 s). The real speech engine's timing is not logged, so
                   this is a model: in mode A it matches 56 of the phone's 59
                   spoken warnings (same key within 1.5 s)

    python tool/review/geo_modes_replay.py --out results/review_fixes_v3/geo_modes
    python tool/review/geo_modes_replay.py --real-zones --logs <log.jsonl> ... --out <dir>
"""
import argparse
import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
import geo_replay as gr  # noqa: E402
import safety_config  # noqa: E402

WALKS = ["experiments/field/2026-12-09/geo-20261209-084558Z.jsonl",
         "experiments/field/2026-12-10/geo-20261210-113428Z.jsonl",
         "experiments/field/2026-12-10/geo-20261210-113600Z.jsonl"]
ZONES = ("roadway", "crossing", "stop", "entrance")
MODES = {"A": "uniform", "B": "geo-threshold", "C": "geo-confirm",
         "B-all": "geo-threshold", "C-all": "geo-confirm"}
PLACES = ("zone", "elsewhere")
SPEED = 1.4
SPEECH_CPS = 14.0
STALE_MS = 1500


def pct(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def spread(values) -> dict:
    if not values:
        return {"n": 0}
    return {"n": len(values), "median_s": round(statistics.median(values), 3), "p90_s": round(pct(values, 0.9), 3),
            "median_m": round(statistics.median(values) * SPEED, 2), "p90_m": round(pct(values, 0.9) * SPEED, 2)}


def everywhere_config(config: dict) -> dict:
    """The config of B-all and C-all: every zone, "other" included, lists every
    class that is dangerous in some zone, so the geo rule applies on every frame."""
    union = sorted({key for keys in config["geo"]["lowered"].values() for key in keys})
    return {**config, "geo": {**config["geo"], "lowered": {zone: union for zone in safety_config.ZONES}}}


def place_of(config: dict, zone_of):
    """Frame, class -> "zone" if the class is dangerous in the frame's (real) zone, else "elsewhere"."""
    return lambda frame, name: "zone" if safety_config.dangerous(config, name, zone_of(frame)) else "elsewhere"


def box_key(box) -> tuple:
    return tuple(round(v, 6) for v in box)


def iou(a, b) -> float:
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = w * h
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


class Run:
    """One replay of one log in one mode: objects, their boxes and first alerts."""

    def __init__(self, frames, zone_of, mode: str, config: dict, detail: str, offset: int = 0):
        self.frames = frames
        # Track ids start where the app's did (stairs and manhole keys carry the id).
        self.result = gr.replay(frames, zone_of, mode, config, SPEECH_CPS, detail, offset)
        self.objects: dict[int, dict] = {}
        self.owner: dict[tuple, int] = {}
        for i, replayed in enumerate(self.result["frames"]):
            for tid, (name, *box) in replayed["seen"].items():
                obj = self.objects.setdefault(tid, {"class": name, "boxes": {}, "first_alert": None,
                                                    "first_camera_us": replayed["tracks"][tid]})
                obj["boxes"][i] = box
                self.owner[(i, name, box_key(box))] = tid
            for tracks in replayed["evidence_tracks"]:
                for tid in tracks:
                    if self.objects[tid]["first_alert"] is None:
                        self.objects[tid]["first_alert"] = i

    def warned(self) -> dict[int, dict]:
        return {tid: o for tid, o in self.objects.items() if o["first_alert"] is not None}

    def t_s(self, i: int) -> float:
        return self.frames[i].loop_us / 1e6

    def counterparts(self, obj: dict) -> set[int]:
        """Tracks of this run that share a detection with ``obj`` (a track of another run)."""
        found = set()
        for i, box in obj["boxes"].items():
            tid = self.owner.get((i, obj["class"], box_key(box)))
            if tid is None:
                best = max(((iou(box, o["boxes"][i]), t) for t, o in self.objects.items()
                            if o["class"] == obj["class"] and i in o["boxes"]), default=(0.0, None))
                tid = best[1] if best[0] >= 0.5 else None
            if tid is not None:
                found.add(tid)
        return found

    def single_frame(self, obj: dict) -> bool | None:
        i = obj["first_alert"]
        if i + 1 >= len(self.frames) or self.frames[i + 1].frame_age_ms > STALE_MS:
            return None
        return (i + 1) not in obj["boxes"]


def compare(base: Run, other: Run) -> list[dict]:
    """One row per object warned in either run: first alert in each and the gain."""
    rows, claimed = [], set()
    for tid, obj in base.warned().items():
        mates = other.counterparts(obj)
        claimed |= mates
        firsts = [other.objects[m]["first_alert"] for m in mates if other.objects[m]["first_alert"] is not None]
        t_base = base.t_s(obj["first_alert"])
        t_other = other.t_s(min(firsts)) if firsts else None
        rows.append({"class": obj["class"], "status": "matched" if firsts else "lost",
                     "i_a": obj["first_alert"], "i_x": min(firsts) if firsts else None,
                     "t_a_s": round(t_base, 3), "t_x_s": None if t_other is None else round(t_other, 3),
                     "gain_s": None if t_other is None else round(t_base - t_other, 3),
                     "delay_a_s": round(t_base - obj["first_camera_us"] / 1e6, 3),
                     "single_frame_x": (None if not firsts else
                                        other.single_frame(other.objects[min(
                                            (m for m in mates if other.objects[m]["first_alert"] is not None),
                                            key=lambda m: other.objects[m]["first_alert"])]))})
    for tid, obj in other.warned().items():
        if tid not in claimed:
            rows.append({"class": obj["class"], "status": "new", "t_a_s": None,
                         "i_a": None, "i_x": obj["first_alert"],
                         "t_x_s": round(other.t_s(obj["first_alert"]), 3), "gain_s": None, "delay_a_s": None,
                         "single_frame_x": other.single_frame(obj)})
    return rows


def tag(rows: list[dict], frames, place) -> list[dict]:
    """Drop the frame indices of compare(); with real zones, add where the row happened."""
    for r in rows:
        i_a, i_x = r.pop("i_a"), r.pop("i_x")
        r["where"] = place(frames[i_x if i_x is not None else i_a], r["class"]) if place else ""
    return rows


def by_place(rows: list[dict], run_objects: list[dict]) -> dict:
    out = {}
    for where in PLACES:
        objs = [o for o in run_objects if o.get("where") == where]
        singles = [o["single"] for o in objs if o["single"] is not None]
        part = [r for r in rows if r.get("where") == where]
        out[where] = {"objects_warned": len(objs),
                      "earlier": sum(r["status"] == "matched" and r["gain_s"] > 0 for r in part),
                      "new_objects": sum(r["status"] == "new" for r in part),
                      "lost_objects": sum(r["status"] == "lost" for r in part),
                      "single_frame": sum(singles), "single_frame_checked": len(singles)}
    return out


def summarize(rows: list[dict], run_objects: list[dict], spoken: int) -> dict:
    matched = [r for r in rows if r["status"] == "matched"]
    gains = [r["gain_s"] for r in matched]
    earlier = [g for g in gains if g > 0]
    singles = [s for s in (o["single"] for o in run_objects) if s is not None]
    return {"objects_warned": len(run_objects), "spoken_model": spoken,
            "matched": len(matched), "earlier": len(earlier),
            "new_objects": sum(r["status"] == "new" for r in rows),
            "lost_objects": sum(r["status"] == "lost" for r in rows),
            "gain_all_matched": spread(gains), "gain_earlier_only": spread(earlier),
            "single_frame": sum(singles), "single_frame_checked": len(singles),
            "single_frame_share": round(sum(singles) / len(singles), 4) if singles else None,
            **({"by_place": by_place(rows, run_objects)} if any(o.get("where") for o in run_objects) else {})}


def frame_zone_logged(frame) -> str:
    return (frame.logged or {}).get("zone", "other")


def load(path: Path, config: dict, zones_dir: Path | None):
    records = gr.load_jsonl(path)
    frames = gr.frames_from_log(records)
    session = next((r for r in records if r.get("type") == "session"), {})
    log_config = safety_config.with_strategy(config, session.get("strategy", "threshold"))
    timeline = gr.ZoneTimeline(gr.gps_from_log(records), gr.zones_from_log(records), config["geo"])
    check = gr.parity(frames, records, log_config, timeline, SPEECH_CPS)
    if check["alerts_identical_rate"] != 1.0:
        raise SystemExit(f"{path}: the replay differs from the phone's alerts "
                         f"({check['alerts_identical']} of {check['frames']} frames); first: "
                         f"{json.dumps(check['first_mismatches'][:3], ensure_ascii=False)}")
    zone_of = frame_zone_logged
    if zones_dir is not None:
        fetched = zones_dir / f"{path.stem}.zones.jsonl"
        if not fetched.is_file():
            raise SystemExit(f"{fetched} not found (tool/geo_fetch_zones.py)")
        extra = [(gr.parse_time_ms(r["t"]), gr.features_from(r.get("response") or r)) for r in gr.load_jsonl(fetched)]
        after = gr.ZoneTimeline(gr.gps_from_log(records), extra, config["geo"])
        cache = {f.seq: after.at(f.t_ms)[0] for f in frames}
        zone_of = lambda f: cache[f.seq]  # noqa: E731
    return records, frames, session, check, zone_of


def zone_report(records, frames, zone_of) -> dict:
    logged = [r for r in records if r.get("type") == "frame"]
    used = Counter(zone_of(f) for f in frames)
    return {"frames": len(frames), "duration_s": round((frames[-1].t_ms - frames[0].t_ms) / 1000, 1),
            "zone_used": dict(used.most_common()),
            "logged_reason": dict(Counter(f"{r.get('zone', 'other')}:{r.get('zone_reason')}" for r in logged)
                                  .most_common()),
            "map_requests": dict(Counter((r.get("error") or "ok") for r in records if r.get("type") == "zones")),
            "map_features_max": max((len((r.get("response") or {}).get("features") or [])
                                     for r in records if r.get("type") == "zones"), default=0)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True, help="output folder")
    parser.add_argument("--logs", nargs="+", default=WALKS, help="pedestrian logs (default: the three walks)")
    parser.add_argument("--real-zones", action="store_true", help="B and C use the logged zones, not forced ones")
    parser.add_argument("--zones-dir", type=Path, help="with --real-zones: <log>.zones.jsonl fetched after the walk")
    args = parser.parse_args(argv)
    config = safety_config.load_config()
    config_all = everywhere_config(config)
    scenarios = [("logged" if args.zones_dir is None else "fetched", None)] if args.real_zones \
        else [(z, z) for z in ZONES]

    logs, rows_out = [], []
    per = {}  # (mode, zone) -> {"rows": [], "objects": [], "spoken": 0}
    for name in args.logs:
        path = Path(name) if Path(name).is_absolute() else ROOT / name
        records, frames, session, check, logged_zone_of = load(path, config, args.zones_dir if args.real_zones else None)
        detail, offset = check["detail"], check["track_offset"]
        # The stairs cooldown of the build that wrote the log (spoken counts).
        rules, rules_all = gr.log_config(records, config), gr.log_config(records, config_all)
        base_zone_of = logged_zone_of if args.real_zones else (lambda f: "other")
        a = Run(frames, base_zone_of, MODES["A"], rules, detail, offset)
        place = place_of(config, logged_zone_of) if args.real_zones else None

        def objects_of(run: Run) -> list[dict]:
            return [{"class": o["class"], "single": run.single_frame(o),
                     **({"where": place(frames[o["first_alert"]], o["class"])} if place else {})}
                    for o in run.warned().values()]
        if not args.real_zones:
            same = sum([{"key": x["key"], "priority": x["priority"]} for x in (f.logged or {}).get("alerts", [])]
                       == r["alerts"] for f, r in zip(frames, a.result["frames"]))
            if same != len(frames):
                raise SystemExit(f"{path}: mode A differs from the phone's alerts on {len(frames) - same} frames")
        app_speech = [r for r in records if r.get("type") == "speech"]
        entry = {"log": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
                 "recorded_mode": check["mode"], "recorded_strategy": session.get("strategy", "threshold (no flag yet)"),
                 "detail": detail, "parity_alerts_identical": f"{check['alerts_identical']}/{check['frames']}",
                 "parity_speech_matched": f"{check['speech_matched']}/{check['speech_app']}",
                 **zone_report(records, frames, logged_zone_of if args.real_zones else frame_zone_logged)}
        logs.append(entry)
        a_objects = objects_of(a)
        cell = per.setdefault(("A", "-"), {"rows": [], "objects": [], "spoken": 0})
        cell["objects"] += a_objects
        cell["spoken"] += len(a.result["warnings"])
        cell["rows"] += [{"status": "matched", "class": o["class"], "gain_s": 0.0} for o in a.warned().values()]
        cell.setdefault("delays", []).extend(a.t_s(o["first_alert"]) - o["first_camera_us"] / 1e6
                                             for o in a.warned().values())
        cell.setdefault("app_spoken", 0)
        cell["app_spoken"] += len(app_speech)
        runs = [(label, mode, logged_zone_of if zone is None else (lambda f, z=zone: z), rules)
                for label, zone in scenarios for mode in ("B", "C")]
        # without the zone: the same rules on every frame (the zone function no longer matters)
        runs += [("everywhere", mode, base_zone_of, rules_all) for mode in ("B-all", "C-all")]
        for label, mode, zone_of, mode_config in runs:
            x = Run(frames, zone_of, MODES[mode], mode_config, detail, offset)
            rows = tag(compare(a, x), frames, place)
            cell = per.setdefault((mode, label), {"rows": [], "objects": [], "spoken": 0})
            cell["rows"] += rows
            cell["objects"] += objects_of(x)
            cell["spoken"] += len(x.result["warnings"])
            rows_out += [{"log": path.stem, "mode": mode, "zone": label, **r} for r in rows]

    table, classes = [], []
    for (mode, label), cell in per.items():
        summary = summarize(cell["rows"], cell["objects"], cell["spoken"])
        if mode == "A":
            summary = {k: summary[k] for k in ("objects_warned", "spoken_model", "single_frame",
                                               "single_frame_checked", "single_frame_share", "by_place")
                       if k in summary}
            summary["spoken_app"] = cell["app_spoken"]
            summary["delay_first_frame_to_alert"] = spread(cell["delays"])
        table.append({"mode": mode, "zone": label, **summary})
        for cls in sorted({o["class"] for o in cell["objects"]} | {r["class"] for r in cell["rows"]}):
            rows = [r for r in cell["rows"] if r["class"] == cls]
            objs = [o for o in cell["objects"] if o["class"] == cls]
            earlier = [r["gain_s"] for r in rows if r["status"] == "matched" and r["gain_s"] > 0]
            singles = [o["single"] for o in objs if o["single"] is not None]
            classes.append({"mode": mode, "zone": label, "class": cls, "objects_warned": len(objs),
                            "new_objects": sum(r["status"] == "new" for r in rows),
                            "lost_objects": sum(r["status"] == "lost" for r in rows),
                            "earlier": len(earlier),
                            "gain_earlier_median_s": round(statistics.median(earlier), 3) if earlier else None,
                            "single_frame": sum(singles), "single_frame_checked": len(singles)})

    args.out.mkdir(parents=True, exist_ok=True)
    report = {"speed_m_s": SPEED, "zones": "real" if args.real_zones else "forced, one zone for the whole log",
              "matching": "shared detection (same frame, class and box), fallback IoU >= 0.5",
              "logs": logs, "modes": table}
    (args.out / "geo_modes.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with (args.out / "per_class.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(classes[0]))
        writer.writeheader()
        writer.writerows(classes)
    with (args.out / "objects.csv").open("w", encoding="utf-8", newline="") as f:
        fields = ["log", "mode", "zone", "class", "status", "t_a_s", "t_x_s", "gain_s", "delay_a_s", "single_frame_x",
                  "where"]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows_out)
    for e in logs:
        print(e["log"], e["parity_alerts_identical"], "speech", e["parity_speech_matched"], e["zone_used"])
    for row in table:
        g = row.get("gain_earlier_only", {})
        print(f"{row['mode']:5} {row['zone']:10} warned {row['objects_warned']:3} spoken {row['spoken_model']:3} "
              f"new {row.get('new_objects', '-')!s:3} earlier {row.get('earlier', '-')!s:3} "
              f"gain med/p90 {g.get('median_s', '-')}/{g.get('p90_s', '-')} s "
              f"single {row['single_frame']}/{row['single_frame_checked']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
