"""tool/replay_geocontext.py on a session written by the app's own code
(test/fixtures/test_session, see test/test_mode_test.dart) and on small
synthetic ones."""
import csv
import io
import json
import sys
import zipfile
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import replay_geocontext as rg  # noqa: E402
import safety_config  # noqa: E402
from session_files import Session, share  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "test" / "fixtures" / "test_session"
CONFIG = safety_config.load_config()
FRAME_COLUMNS = ["t_ms", "lat", "lon", "gps_acc_m", "gps_age_ms", "zone", "class", "conf", "x1", "y1", "x2", "y2",
                 "wall_ms", "seq", "img_w", "img_h", "frame_age_ms", "zone_reason", "jpeg"]
EVENT_COLUMNS = ["t_ms", "event", "object_track_id", "class", "zone", "threshold_used", "mode", "wall_ms",
                 "frame_seq", "conf", "priority", "reason", "text"]


def options(**kwargs):
    return Namespace(**{"radius": None, "map": None, "zones": "app", "config": safety_config.CONFIG_PATH, **kwargs})


def write_session(folder: Path, boxes_per_frame, zone="other", lat=10.0, lon=20.0, run=None, marks=()):
    folder.mkdir()
    (folder / "session.json").write_text(json.dumps({"name": folder.name, "run": {"mode": "uniform", **(run or {})}}),
                                         encoding="utf-8")

    def table(name, columns, rows):
        with (folder / name).open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerows([columns, *rows])
    rows = []
    for i, boxes in enumerate(boxes_per_frame):
        t = 10_000 + i * 200
        tail = [1_800_000_000_000 + t, i, 640, 480, 50.0, "map", ""]
        rows += [[t, lat, lon, 5, 300, zone, name, conf, 280, 160, 360, 320, *tail] for name, conf in boxes] or \
            [[t, lat, lon, 5, 300, zone, "", "", "", "", "", "", *tail]]
    table("frames.csv", FRAME_COLUMNS, rows)
    table("events.csv", EVENT_COLUMNS, [])
    table("gt_marks.csv", ["t_ms", "true_zone", "wall_ms", "app_zone", "lat", "lon", "gps_acc_m"],
          [[t, z, 0, zone, lat, lon, 5] for t, z in marks])
    return folder


def test_replay_repeats_every_event_the_app_wrote():
    # The Dart safety loop wrote events.csv in geo mode with the lowered
    # threshold; the Python replay of frames.csv must give the same ones.
    result = rg.replay_session(Session(FIXTURE), options())
    parity = result["parity"]
    assert parity["identical"], parity
    assert parity["events_logged"] == parity["events_same"] > 20
    assert parity["mode"] == "geo-threshold"
    assert result["frames"] == 130 and result["phone_spoken"] > 3
    assert result["zone_vs_marks"]["n"] > 0


def test_geo_modes_report_gains_new_objects_and_unconfirmed_ones():
    results = [rg.replay_session(Session(FIXTURE), options())]
    table = {(r["mode"], r["zone"]): r for r in rg.summarize(results)}
    assert table["A", "all"]["earlier"] == table["A", "all"]["new_objects"] == 0
    for mode in ("B", "C"):
        row = table[mode, "all"]
        assert row["objects_warned"] == row["same_objects_warned_in_a"] + row["new_objects"] > 0
        assert row["lost_objects"] == 0
        parts = [r for (m, z), r in table.items() if m == mode and z != "all"]
        for key in ("objects_warned", "earlier", "new_objects", "spoken"):
            assert sum(r[key] for r in parts) == table[mode, "all"][key]
    assert table["C", "all"]["earlier"] > 0


def test_first_frame_confirmation_gains_one_frame_only_near_danger(tmp_path):
    walk = [[("car", 0.6)]] * 4 + [[]] * 8
    near = rg.replay_session(Session(write_session(tmp_path / "near", walk, zone="roadway")), options())
    far = rg.replay_session(Session(write_session(tmp_path / "far", walk, zone="other")), options())
    gain = {r["name"]: [o["earlier_s"] for o in r["objects"] if o["mode"] == "C"] for r in (near, far)}
    assert gain == {"near": [0.2], "far": [0.0]}
    row = next(r for r in rg.summarize([near]) if (r["mode"], r["zone"]) == ("C", "roadway"))
    assert (row["earlier"], row["earlier_median_s"], row["new_objects"]) == (1, 0.2, 0)


def test_single_frame_object_is_new_in_c_and_not_confirmed_next_frame(tmp_path):
    result = rg.replay_session(Session(write_session(tmp_path / "s", [[], [("car", 0.6)], [], []], zone="roadway")),
                               options())
    row = next(r for r in rg.summarize([result]) if (r["mode"], r["zone"]) == ("C", "roadway"))
    assert row["new_objects"] == 1
    assert row["not_confirmed_new"] == {**share(1, 1)}


def test_a_second_track_of_one_object_is_not_a_gain(tmp_path):
    # A person at 0.2, then at 0.12 (below tau = 0.15, above the lowered 0.10)
    # for 2 s, then at 0.2 again: two tracks in A, one in B, both warned at once.
    walk = [[("person", 0.2)]] * 3 + [[("person", 0.12)]] * 10 + [[("person", 0.2)]] * 3
    result = rg.replay_session(Session(write_session(tmp_path / "s", walk, zone="crossing")), options())
    table = {(r["mode"], r["zone"]): r for r in rg.summarize([result])}
    assert table["A", "all"]["objects_warned"] == 2
    b = table["B", "all"]
    assert (b["objects_warned"], b["earlier"], b["new_objects"], b["lost_objects"]) == (1, 0, 0, 0)


def district(tmp_path, metres_north):
    """A map with one crossing north of (10, 20)."""
    path = tmp_path / "zones.json"
    path.write_text(json.dumps({"features": [{"type": "Feature", "zone": "crossing", "geometry": {
        "type": "Point", "coordinates": [20.0, 10.0 + metres_north / 111_195]}}]}), encoding="utf-8")
    return path


def test_radius_recomputes_the_zones(tmp_path):
    session = Session(write_session(tmp_path / "s", [[("car", 0.6)]] * 3))
    area = district(tmp_path, 40)
    for radius, zone in ((30, "other"), (50, "crossing")):
        result = rg.replay_session(session, options(radius=radius, map=area))
        assert {o["zone"] for o in result["objects"]} == {zone}, radius
    with pytest.raises(SystemExit, match="beyond"):
        rg.replay_session(session, options(radius=200, map=area))


def test_radius_uses_the_saved_map_the_phone_used_and_agrees_with_a_full_search(tmp_path):
    import geo_replay as gr
    data = json.loads(rg.SAVED_MAP.read_text(encoding="utf-8"))
    features = gr.features_from(data)
    lat, lon = 43.2400, 76.9250
    session = Session(write_session(tmp_path / "s", [[]] * 2, lat=lat, lon=lon, run={"zone_source": "saved_map"}))
    frames = rg.frames_of(session)
    for radius in (10, 30, 60, 120, 150):
        zones, _ = rg.zones_by_radius(session, frames, CONFIG, radius, None)
        expected = gr.classify_zone((lat, lon), features, {**CONFIG["geo"], "radius_m": radius})[0]
        assert zones[0] == expected, radius


def test_marks_hold_until_the_next_one(tmp_path):
    session = Session(write_session(tmp_path / "s", [[("car", 0.6)]] * 5, zone="other",
                                    marks=[(10_200, "roadway"), (10_700, "other")]))
    result = rg.replay_session(session, options(zones="marks"))
    frames = rg.frames_of(session)
    assert list(rg.zones_by_marks(session, frames).values()) == [None, "roadway", "roadway", "roadway", "other"]
    assert result["zones"] == "отметки человека"
    app = rg.replay_session(session, options())
    assert (app["zone_vs_marks"]["hits"], app["zone_vs_marks"]["n"]) == (1, 4)


def test_other_thresholds_than_the_phone_are_refused(tmp_path):
    session = Session(write_session(tmp_path / "s", [[]], run={"class_thresholds": {"car": 0.9}}))
    with pytest.raises(SystemExit, match="class thresholds"):
        rg.replay_session(session, options())


def test_exported_zip_reads_as_the_folder(tmp_path, capsys):
    archive = tmp_path / "session_x.zip"
    with zipfile.ZipFile(archive, "w") as out:
        for file in FIXTURE.iterdir():
            out.write(file, f"session_x/{file.name}")
        out.writestr("session_x/frames/1.jpg", b"\xff\xd8")
    assert Session(archive).rows("events.csv") == Session(FIXTURE).rows("events.csv")
    assert rg.main([str(archive), "--out", str(tmp_path / "out")]) == 0
    assert "без адаптации" in capsys.readouterr().out
    report = json.loads((tmp_path / "out" / "geocontext.json").read_text(encoding="utf-8"))
    assert {m["mode"] for m in report["modes"]} == {"A", "B", "C"}
    rows = list(csv.DictReader(io.StringIO((tmp_path / "out" / "objects.csv").read_text(encoding="utf-8"))))
    assert rows and rows[0]["session"] == "session_fixture"


def test_a_line_cut_by_a_crash_is_dropped(tmp_path):
    folder = write_session(tmp_path / "s", [[("car", 0.6)]] * 2)
    with (folder / "frames.csv").open("a", encoding="utf-8") as stream:
        stream.write("10400,10.0,20.")
    assert len(rg.frames_of(Session(folder))) == 2
