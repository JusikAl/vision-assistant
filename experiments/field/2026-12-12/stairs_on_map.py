"""Spoken stairs warnings of the two walks against the map (2026-12-12).

For each stairs phrase: metres from the GPS position to the nearest mapped
steps (osm_steps.json, highway=steps) and to the nearest mapped crossing
(osm_area.json). A map check, not ground truth: there is no video, steps
inside buildings are not mapped, GPS is accurate to several metres.

    .venv\\Scripts\\python.exe experiments/field/2026-12-12/stairs_on_map.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tool"))
import geo_replay as gr  # noqa: E402

NEAR_M = 15


def lines(name, keep):
    elements = json.loads((HERE / name).read_text(encoding="utf-8"))["elements"]
    return [[(p["lat"], p["lon"]) for p in e.get("geometry") or [e]] for e in elements if keep(e.get("tags", {}))]


steps = lines("osm_steps.json", lambda t: True)
crossings = lines("osm_area.json", lambda t: t.get("highway") == "crossing" or t.get("footway") == "crossing")
report = {"near_m": NEAR_M, "logs": []}
for path in sorted(HERE.glob("geo-*.jsonl")):
    records = gr.load_jsonl(path)
    fixes = gr.gps_from_log(records)

    def metres(t_ms, shapes):
        fix = next((f for f in reversed(fixes) if f.t_ms <= t_ms), None)
        return None if fix is None else round(min(gr.distance_to_polyline((fix.lat, fix.lon), s) for s in shapes), 1)

    phrases = [{"s": round(r["mono_ms"] / 1000, 1), "text": r["text"], "p": r["evidence"][0]["p"],
                "steps_m": metres(r["t"], steps), "crossing_m": metres(r["t"], crossings)}
               for r in records if r["type"] == "speech" and r["key"].startswith("stairs")]
    frames = [r for r in records if r["type"] == "frame" and r["lat"] is not None]
    known = [p for p in phrases if p["steps_m"] is not None]
    report["logs"].append({
        "log": path.name, "stairs_phrases": len(phrases), "without_gps": len(phrases) - len(known),
        "near_steps": sum(p["steps_m"] <= NEAR_M for p in known),
        "on_a_crossing": sum(p["crossing_m"] <= NEAR_M and p["steps_m"] > NEAR_M for p in known),
        "frames_near_steps_share": round(sum(metres(r["t"], steps) <= NEAR_M for r in frames) / len(frames), 2),
        "phrases": phrases})
(HERE / "stairs_on_map.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
for log in report["logs"]:
    print({k: v for k, v in log.items() if k != "phrases"})
    print([(p["s"], p["steps_m"], p["crossing_m"], p["p"]) for p in log["phrases"]])
