"""The Python safety loop must say exactly what the Dart SafetyService says.

test/fixtures/safety_loop_replay.json is written by
test/safety_loop_fixture_test.dart from the real Dart code."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import safety_config  # noqa: E402
from safety_loop import MS, Alert, SafetyLoop, SpeechModel  # noqa: E402

FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "test" / "fixtures" / "safety_loop_replay.json")
                     .read_text(encoding="utf-8"))


def test_fixture_uses_the_current_thresholds():
    assert FIXTURE["config_sha_classes"] == safety_config.load_config()["classes"]


@pytest.mark.parametrize("run", FIXTURE["runs"],
                         ids=lambda r: f"{r['mode']}-{r['detail']}-{r.get('strategy', 'threshold')}")
def test_port_matches_dart_frame_by_frame(run):
    width, height = FIXTURE["image"]
    config = safety_config.with_strategy(safety_config.load_config(), run.get("strategy", "threshold"))
    loop = SafetyLoop(config=config, detail=run["detail"])
    for frame, expected in zip(FIXTURE["frames"], run["alerts"], strict=True):
        alerts = loop.evaluate(frame["detections"], width, height, frame["t_us"], frame["frame_age_ms"],
                               zone=frame["zone"], mode=run["mode"], frame_seq=frame["seq"])
        assert [{**a.to_json(), "cooldown_keys": a.cooldown_keys} for a in alerts] == expected, f"frame {frame['seq']}"


def test_stairs_share_a_cooldown_only_with_the_gap_rule():
    """Logs of older builds are replayed with gap 0: one cooldown per track."""
    def identities(gap_ms):
        config = safety_config.load_config()
        config = {**config, "safety_loop": {**config["safety_loop"], "same_stairs_gap_ms": gap_ms}}
        loop, seen = SafetyLoop(config=config), []
        for i, x in enumerate((37, 37, 53, 53)):  # the box jumps: a second track
            box = {"class_name": "Stairs", "confidence": 0.9, "bbox": [x, 10, x + 10, 80]}
            for alert in loop.evaluate([box], 100, 100, (i + 1) * 300 * MS):
                seen += alert.cooldown_keys
        return seen

    assert identities(5000) == ["stairs:scene:1:center:3"] * 2
    assert identities(0) == ["stairs:track:1:center:3", "stairs:track:2:center:3"]


def alert(key, priority, t, text="Впереди человек"):
    return Alert(key=key, text=text, priority=priority, observed_at=t, confidence=0.9,
                 identities=[f"{key}:{priority}"], risk_score=priority * 100)


def test_speech_respects_cooldown_priority_and_interruption():
    speech = SpeechModel(chars_per_second=10, start_delay_ms=0)
    t = 10_000 * MS
    speech.on_frame([alert("person:left", 1, t)], t)
    assert [s["key"] for s in speech.spoken] == ["person:left"]
    # Still visible a second later: no repeat inside the 30 s P3 cooldown.
    for step in range(1, 20):
        now = t + step * 500 * MS
        speech.on_frame([alert("person:left", 1, now)], now)
    assert len(speech.spoken) == 1
    # A P1 warning interrupts at once; a P2 waits for the P1 to finish.
    now = t + 11_000 * MS
    speech.on_frame([alert("car:right", 2, now), alert("stairs:track:1", 3, now, "Впереди лестница")], now)
    assert [s["key"] for s in speech.spoken][-1] == "stairs:track:1"
    later = now + 5_000 * MS
    speech.on_frame([alert("car:right", 2, later)], later)
    assert [s["key"] for s in speech.spoken][-1] == "car:right"
    # After the cooldown the same warning is spoken again.
    again = t + 31_000 * MS
    speech.on_frame([alert("person:left", 1, again)], again)
    assert [s["key"] for s in speech.spoken].count("person:left") == 2


def test_strategy_flag_switches_threshold_and_confirmation():
    config = safety_config.load_config()
    threshold = safety_config.with_strategy(config, "threshold")
    confirm = safety_config.with_strategy(config, "confirm")
    # threshold: bus near a road drops by the whole delta (0.25 -> 0.15), a person at a stop
    # by only 0.05 (0.15 -> decode floor 0.10), car not at all (already at the floor).
    assert safety_config.class_threshold(threshold, "bus", zone="roadway", mode="geo") == 0.15
    assert safety_config.effective_delta(threshold, "bus", "roadway") == 0.1
    assert safety_config.class_threshold(threshold, "person", zone="stop", mode="geo") == 0.1
    assert safety_config.effective_delta(threshold, "person", "stop") == 0.05
    assert safety_config.class_threshold(threshold, "car", zone="roadway", mode="geo") == 0.1
    assert safety_config.effective_delta(threshold, "car", "roadway") == 0.0
    assert safety_config.effective_delta(threshold, "person", "roadway") == 0.0  # not a pair
    # confirm: tau unchanged, the pair is confirmed early instead.
    assert safety_config.class_threshold(confirm, "bus", zone="roadway", mode="geo") == 0.25
    assert safety_config.fast_confirm(confirm, "car", zone="roadway", mode="geo")
    assert not safety_config.fast_confirm(confirm, "car", zone="other", mode="geo")
    assert not safety_config.fast_confirm(confirm, "car", zone="roadway", mode="uniform")
    assert not safety_config.fast_confirm(threshold, "car", zone="roadway", mode="geo")


def test_confirm_strategy_warns_on_the_first_frame_in_a_dangerous_zone():
    config = safety_config.with_strategy(safety_config.load_config(), "confirm")
    car = [{"class_name": "Car", "confidence": 0.5, "bbox": [220, 100, 420, 300]}]
    near_road = SafetyLoop(config=config).evaluate(car, 640, 480, 1_000_000, zone="roadway", mode="geo")
    elsewhere = SafetyLoop(config=config).evaluate(car, 640, 480, 1_000_000, zone="other", mode="geo")
    assert [a.key for a in near_road] == ["car:center"] and elsewhere == []
