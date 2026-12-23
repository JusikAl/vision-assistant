"""Python port of the app's safety loop, for replaying video and app logs.

Mirrors, line for line where it matters:
  * SafetyService.evaluate (lib/services/safety_service.dart): per-class
    thresholds tau(c) or tau(c, z), tracks, 2 observations over >= 120 ms,
    evidence no older than 1500 ms, sides, approach, priorities P0-P3;
  * SmartSceneAnalyzer.analyze (lib/services/smart_scene_analyzer.dart):
    grouping, wording hysteresis, ordering;
  * SafetyTtsService (lib/services/safety_tts_service.dart): which alert is
    spoken and the per-priority cooldowns. Speech duration is modelled
    (characters per second), so speech times are approximate; alerts are exact.

Times are integer microseconds, as Dart's DateTime. Metric depth is not
replayed (no P0): the field app has no calibrated depth either.
test/fixtures/safety_loop_replay.json (written by
test/safety_loop_fixture_test.dart from the Dart code) checks the port.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import safety_config

MS = 1000
P0, P1, P2, P3 = 4, 3, 2, 1
PRIORITY_LABEL = {P0: "P0", P1: "P1", P2: "P2", P3: "P3"}

# name -> (spoken name, rule priority); SafetyService._rules.
RULES = {
    "stairs": ("лестница", 3), "manhole": ("люк", 3),
    "car": ("автомобиль", 2), "bus": ("автобус", 2), "truck": ("грузовик", 2), "motorcycle": ("мотоцикл", 2),
    "bike": ("велосипед", 2), "electrical pole": ("столб", 2), "traffic cone": ("дорожный конус", 2),
    "guard rail": ("ограждение", 2), "traffic barrel": ("дорожное ограждение", 2),
    "person": ("человек", 1), "dog": ("собака", 1), "tree": ("дерево", 1), "dustbin": ("мусорный бак", 1),
    "bench": ("скамейка", 1), "fire hydrant": ("гидрант", 1), "plant pot": ("цветочный горшок", 1),
    "electrical box": ("электрический шкаф", 1), "chair": ("стул", 1), "bicycle rack": ("велосипедная стойка", 1),
}
GROUPS = {"obstacle": "препятствие", "vehicle": "транспорт"}
BRIEF_GROUPS = {
    **{name: "vehicle" for name in ("car", "bus", "truck", "motorcycle", "bike")},
    **{name: "obstacle" for name in ("electrical pole", "traffic cone", "guard rail", "traffic barrel", "tree",
                                     "dustbin", "bench", "fire hydrant", "plant pot", "electrical box", "chair",
                                     "bicycle rack")},
}
PLURALS = {
    "person": "человек", "chair": "стульев", "car": "автомобилей", "bus": "автобусов", "truck": "грузовиков",
    "motorcycle": "мотоциклов", "bike": "велосипедов", "dog": "собак", "tree": "деревьев",
    "dustbin": "мусорных баков", "bench": "скамеек", "fire hydrant": "гидрантов",
    "plant pot": "цветочных горшков", "electrical box": "электрических шкафов",
    "bicycle rack": "велосипедных стоек", "electrical pole": "столбов", "traffic cone": "дорожных конусов",
    "guard rail": "ограждений", "traffic barrel": "дорожных ограждений",
}
APPROACH_WINDOW = 1600 * MS
MIN_APPROACH_SPAN = 600 * MS
MIN_APPROACH_SAMPLES = 4
APPROACH_GROWTH = 1.2
APPROACH_RELEASE = 1.05


def dart_round(value: float) -> int:
    """Dart's double.round(): half away from zero."""
    return int(math.floor(value + 0.5)) if value >= 0 else -int(math.floor(-value + 0.5))


def position(side: str) -> str:
    return {"left": "Слева", "right": "Справа"}.get(side, "Впереди")


def round4(value: float) -> float:
    """double.parse(v.toStringAsFixed(4))."""
    return float(f"{value:.4f}")


@dataclass
class Box:
    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def cx(self):
        return (self.x1 + self.x2) / 2

    @property
    def cy(self):
        return (self.y1 + self.y2) / 2

    @property
    def area(self):
        return (self.x2 - self.x1) * (self.y2 - self.y1)

    def overlap(self, other: "Box") -> float:
        intersection = (max(0.0, min(self.x2, other.x2) - max(self.x1, other.x1))
                        * max(0.0, min(self.y2, other.y2) - max(self.y1, other.y1)))
        return intersection / (self.area + other.area - intersection)

    def follows(self, previous: "Box") -> bool:
        if self.overlap(previous) >= 0.35:
            return True
        ratio = self.area / previous.area
        return (0.5 <= ratio <= 2
                and abs(self.cx - previous.cx) <= min(0.06, (self.x2 - self.x1) * 0.4)
                and abs(self.cy - previous.cy) <= min(0.06, (self.y2 - self.y1) * 0.4))


@dataclass
class Track:
    id: int
    name: str
    box: Box
    side: str
    first_seen: int
    last_seen: int
    first_camera_at: int
    confirmed_at: int | None = None
    frames: int = 1
    missed: int = 0
    approaching: bool = False
    best: float = 0.0  # highest confidence so far, for speech_min_confidence
    sizes: list = field(default_factory=list)


@dataclass
class Alert:
    key: str
    text: str
    priority: int
    observed_at: int
    confidence: float
    identities: list
    approaching: bool = False
    named_text: str | None = None
    qualitative_text: str | None = None
    risk_score: float = 0.0
    frame_seq: int | None = None
    evidence: list = field(default_factory=list)

    @property
    def cooldown_keys(self):
        return self.identities if self.identities else [self.key]

    def to_json(self) -> dict:
        return {"key": self.key, "text": self.text, "priority": self.priority, "approaching": self.approaching,
                "evidence": self.evidence}


@dataclass
class SceneObject:
    track_id: int
    class_name: str
    side: str
    stability: int
    alert: Alert
    group: str | None = None

    @property
    def score(self) -> float:
        return (self.alert.priority * 100 + (20 if self.side == "center" else 0) + self.alert.confidence * 10
                + max(0, min(10, self.stability)))


class SceneAnalyzer:
    def __init__(self, loop_config: dict):
        self.left = loop_config["side_left"]
        self.right = loop_config["side_right"]
        self.hysteresis = loop_config["side_hysteresis"]
        self.max_gap = loop_config["max_frame_gap_ms"] * MS
        self.recent: dict[int, SceneObject] = {}
        self.wording: dict[str, tuple] = {}
        self.wording_evidence: dict[str, int] = {}

    def side(self, x: float, previous: str | None = None) -> str:
        if previous == "left" and x < self.left + self.hysteresis:
            return "left"
        if previous == "right" and x > self.right - self.hysteresis:
            return "right"
        if previous == "center" and self.left - self.hysteresis <= x <= self.right + self.hysteresis:
            return "center"
        return "left" if x < self.left else "right" if x > self.right else "center"

    def reset(self):
        self.recent.clear()
        self.wording.clear()
        self.wording_evidence.clear()

    def analyze(self, objects: list[SceneObject], now: int) -> list[Alert]:
        def fresh(o):
            return now >= o.alert.observed_at and now - o.alert.observed_at <= self.max_gap

        current = {}
        for o in objects:
            if fresh(o):
                current[o.track_id] = o
        visible = {}
        if current:
            for key, value in self.recent.items():
                if fresh(value):
                    visible[key] = value
        visible.update(current)
        self.recent = dict(current)
        groups: dict[str, list[SceneObject]] = {}
        for o in visible.values():
            if o.alert.priority >= 4 or o.class_name in ("stairs", "manhole"):
                key = f"{o.class_name}:track:{o.track_id}"
            elif o.group is not None:
                key = f"{o.group}:{o.side}"
            else:
                key = o.class_name
            groups.setdefault(key, []).append(o)
        wording_keys = set()
        for key, members in groups.items():
            ordered = sorted(members, key=lambda o: -o.score)
            wording_keys.add(f"{key}:{','.join(str(o.track_id) for o in ordered)}")
        self.wording = {k: v for k, v in self.wording.items() if k in wording_keys}
        self.wording_evidence = {k: v for k, v in self.wording_evidence.items() if k in wording_keys}
        result = []
        for key, members in groups.items():
            members.sort(key=lambda o: -o.score)
            best = members[0]
            a = best.alert
            text, named = a.text, a.named_text
            where = position(best.side)
            collective = best.group == "vehicle"
            if len(members) > 1 and best.group is not None:
                text = f"{where} {'транспорт' if collective else 'несколько препятствий'}"
                names = []
                for o in members:
                    spoken = RULES.get(o.class_name, (None,))[0]
                    if spoken is not None and spoken not in names:
                        names.append(spoken)
                named = f"{where} {', '.join(names)}"
            elif len(members) > 1:
                noun = PLURALS.get(best.class_name)
                sides = []
                for o in members:
                    if o.side not in sides:
                        sides.append(o.side)
                where = position(sides[0]) if len(sides) == 1 else "Впереди"
                if best.class_name == "person" and len(members) >= 5:
                    text = f"{where} группа людей"
                else:
                    text = f"{where} несколько {noun or 'объектов класса ' + best.class_name}"
                if (best.class_name == "person" and len(members) < 5 and len(sides) > 1
                        and sum(o.side == "center" for o in members) == 1):
                    text += ", один по центру"
            wording_key = f"{key}:{','.join(str(o.track_id) for o in members)}"
            if a.priority < 4 and "метра" not in text:
                old = self.wording.get(wording_key)
                if (old is None or old[0] == text or not old[0].startswith(where)
                        or now - self.wording_evidence[wording_key] > self.max_gap):
                    self.wording[wording_key] = (text, text, 0)
                    self.wording_evidence[wording_key] = min(o.alert.observed_at for o in members)
                else:
                    count = old[2] + 1 if old[1] == text else 1
                    self.wording[wording_key] = (text, text, 0) if count >= 2 else (old[0], text, count)
                    text = self.wording[wording_key][0]
                    if count >= 2:
                        self.wording_evidence[wording_key] = a.observed_at
            approaching = sum(1 for o in members if o.alert.approaching)
            if approaching == 0:
                suffix = ""
            elif len(members) == 1 or collective:
                suffix = ", приближается"
            elif approaching == len(members):
                suffix = ", приближаются"
            elif approaching == 1:
                suffix = ", один приближается"
            else:
                suffix = ", некоторые приближаются"
            text += suffix
            if named is not None:
                named += suffix
            if a.priority >= 4 or best.class_name in ("stairs", "manhole") or best.group is not None:
                alert_key = key
            elif len(members) > 1:
                alert_key = f"{key}:group"
            else:
                alert_key = a.key
            seqs = [o.alert.frame_seq for o in members if o.alert.frame_seq is not None]
            result.append(Alert(
                key=alert_key, text=text, priority=a.priority,
                observed_at=min(o.alert.observed_at for o in members),
                confidence=a.confidence,
                identities=[k for o in members for k in o.alert.cooldown_keys],
                approaching=approaching > 0, named_text=named,
                qualitative_text=(a.qualitative_text + suffix
                                  if len(members) == 1 and a.qualitative_text is not None else None),
                risk_score=best.score, frame_seq=max(seqs) if seqs else None,
                evidence=[e for o in members for e in o.alert.evidence],
            ))
        result.sort(key=lambda alert: (-alert.risk_score, alert.key))
        return result


class SafetyLoop:
    """SafetyService.evaluate for one stream of frames."""

    def __init__(self, config: dict | None = None, detail: str = "detailed"):
        self.config = config or safety_config.load_config()
        loop = self.config["safety_loop"]
        self.confirmation_frames = loop["confirmation_frames"]
        self.min_confirmation = loop["min_confirmation_ms"] * MS
        self.max_gap = loop["max_frame_gap_ms"] * MS
        self.max_missed_unconfirmed = loop["max_missed_unconfirmed"]
        self.max_missed_confirmed = loop["max_missed_confirmed"]
        # 0: every stairs track has its own cooldown, as in the builds whose
        # logs have no same_stairs_gap_ms (geo_replay.log_config).
        self.same_stairs_gap = loop.get("same_stairs_gap_ms", 0) * MS
        # 0: no floor, as in the builds whose logs have no speech_min_confidence.
        self.speech_min = loop.get("speech_min_confidence", 0)
        self.stairs_scene = 0
        self.stairs_seen_at: int | None = None
        self.detail = detail
        self.analyzer = SceneAnalyzer(loop)
        self.tracks: list[Track] = []
        self.next_track_id = 0
        self.width = self.height = 0

    def threshold(self, name: str, zone: str, mode: str) -> float | None:
        return safety_config.class_threshold(self.config, name, zone=zone, mode=mode)

    def reset(self):
        self.tracks.clear()
        self.analyzer.reset()
        self.width = self.height = 0

    def _update_approach(self, track: Track, now: int):
        sizes = track.sizes
        if not sizes or now > sizes[-1][0]:
            sizes.append((now, math.sqrt(track.box.area)))
        sizes[:] = [s for s in sizes if not now - s[0] > APPROACH_WINDOW]
        was = track.approaching
        if len(sizes) < MIN_APPROACH_SAMPLES or sizes[-1][0] - sizes[0][0] < MIN_APPROACH_SPAN:
            track.approaching = False
        else:
            half = len(sizes) // 2

            def mean(items):
                total = 0.0
                for _, size in items:
                    total += size
                return total / half

            ratio = mean(sizes[len(sizes) - half:]) / mean(sizes[:half])
            track.approaching = ratio >= (APPROACH_RELEASE if was else APPROACH_GROWTH)

    def evaluate(self, detections, width: int, height: int, now: int, frame_age_ms: float = 0.0,
                 zone: str = "other", mode: str = "uniform", frame_seq: int | None = None) -> list[Alert]:
        """``detections``: [{"class_name", "confidence", "bbox": [x1, y1, x2, y2]}] in image pixels."""
        if (width <= 0 or height <= 0 or not math.isfinite(frame_age_ms) or frame_age_ms < 0
                or frame_age_ms > 1500):
            self.reset()
            return []
        if self.width != width or self.height != height:
            self.reset()
        self.width, self.height = width, height
        age_us = dart_round(frame_age_ms * 1000)
        previous = list(self.tracks)
        self.tracks = []
        observations = []
        for detection in list(detections)[:80]:
            if not isinstance(detection, dict):
                continue
            name = str(detection.get("class_name") or "").strip().lower()
            if name == "teraffic barrel":
                name = "traffic barrel"
            rule = RULES.get(name)
            threshold = 1.0 if rule is None else self.threshold(name, zone, mode)
            confidence = detection.get("confidence")
            raw = detection.get("bbox")
            if (rule is None or isinstance(confidence, bool) or not isinstance(confidence, (int, float))
                    or not math.isfinite(confidence) or confidence < threshold or confidence > 1
                    or not isinstance(raw, (list, tuple)) or len(raw) != 4
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                           for v in raw)):
                continue
            x1, y1, x2, y2 = raw[0] / width, raw[1] / height, raw[2] / width, raw[3] / height
            if x1 < 0 or y1 < 0 or x2 > 1 or y2 > 1 or x2 <= x1 or y2 <= y1:
                continue
            box = Box(x1, y1, x2, y2)
            if any(t.name == name and box.overlap(t.box) > .85 for t in self.tracks):
                continue
            match, best_overlap = None, -1.0
            for track in previous:
                gap = now - track.last_seen
                if track.name != name or gap < 0 or gap > self.max_gap or not box.follows(track.box):
                    continue
                overlap = box.overlap(track.box)
                if overlap > best_overlap:
                    match, best_overlap = track, overlap
            if match is not None:
                previous.remove(match)
                track = match
                track.missed = 0
                track.side = self.analyzer.side(box.cx, track.side)
                track.box = box
                if now > track.last_seen:
                    track.frames += 1
                track.last_seen = now
            else:
                self.next_track_id += 1
                track = Track(self.next_track_id, name, box, self.analyzer.side(box.cx), now, now, now - age_us)
            track.best = max(track.best, float(confidence))
            self._update_approach(track, now)
            self.tracks.append(track)
            fast = safety_config.fast_confirm(self.config, name, zone=zone, mode=mode)
            frames_needed = self.config["geo"].get("zone_confirmation_frames", 1) if fast else self.confirmation_frames
            time_needed = 0 if fast else self.min_confirmation
            if track.frames < frames_needed or now - track.first_seen < time_needed:
                continue
            if track.confirmed_at is None:
                track.confirmed_at = now
            if track.best < self.speech_min:
                continue
            group = BRIEF_GROUPS.get(name) if self.detail == "brief" else None
            key = f"{group or name}:{track.side}"
            text = f"{position(track.side)} {GROUPS[group] if group else rule[0]}"
            named = None if group is None else f"{position(track.side)} {rule[0]}"
            priority = P1 if track.side == "center" else (P2 if rule[1] >= 2 else P3)
            source = f"track:{track.id}"
            if name == "stairs" and self.same_stairs_gap:
                if self.stairs_seen_at is None or now - self.stairs_seen_at > self.same_stairs_gap:
                    self.stairs_scene += 1
                self.stairs_seen_at = now
                source = f"scene:{self.stairs_scene}"
            alert = Alert(
                key=key, text=text, priority=priority,
                identities=[f"{name}:{source}:{track.side}:{priority}"
                            + (":approaching" if track.approaching else "")],
                approaching=track.approaching, observed_at=now - age_us, confidence=float(confidence),
                qualitative_text=text, named_text=named, frame_seq=frame_seq,
                evidence=[{"c": name, "p": round4(float(confidence)), "thr": threshold, "track": track.id,
                           "side": track.side}],
            )
            observations.append(SceneObject(track.id, name, track.side, track.frames, alert, group))
        for track in previous:
            age = now - track.last_seen
            max_missed = self.max_missed_unconfirmed if track.confirmed_at is None else self.max_missed_confirmed
            if track.missed >= max_missed or age < 0 or age > self.max_gap:
                continue
            track.missed += 1
            self.tracks.append(track)
        return self.analyzer.analyze(observations, now)


class SpeechModel:
    """SafetyTtsService.onFrame/_pickAlert with a modelled speech duration:
    one warning at a time, priority first, then enqueue order; P1/P0 (>= 3)
    interrupt lower ones; cooldowns per identity (12/12/20/30 s)."""

    def __init__(self, config: dict | None = None, chars_per_second: float = 14.0, start_delay_ms: float = 150):
        config = config or safety_config.load_config()
        cooldowns = config["safety_loop"]["cooldown_s"]
        self.cooldown = {P0: cooldowns["P0"] * 1_000_000, P1: cooldowns["P1"] * 1_000_000,
                         P2: cooldowns["P2"] * 1_000_000, P3: cooldowns["P3"] * 1_000_000}
        self.max_age = config["safety_loop"]["max_frame_gap_ms"] * MS
        self.chars_per_second = chars_per_second
        self.start_delay = int(start_delay_ms * MS)
        self.last_spoken: dict[str, int] = {}
        self.enqueued: dict[str, int] = {}
        self.visible: list[Alert] = []
        self.active: tuple[Alert, int] | None = None  # (alert, end time)
        self.spoken: list[dict] = []

    def _duration(self, alert: Alert) -> int:
        return int(len(alert.text) / self.chars_per_second * 1_000_000) + 300_000

    def _fresh(self, alert: Alert, now: int) -> bool:
        age = now - alert.observed_at
        return 0 <= age < self.max_age

    def _cooling(self, alert: Alert, now: int) -> bool:
        return all(key in self.last_spoken and now - self.last_spoken[key] < self.cooldown[alert.priority]
                   for key in alert.cooldown_keys)

    def _pick(self, now: int) -> Alert | None:
        best = None
        for alert in self.visible:
            if (not self._fresh(alert, now) or self._cooling(alert, now)
                    or (self.active is not None and self.active[0].key == alert.key)):
                continue
            if best is None or alert.priority > best.priority:
                best = alert
            elif alert.priority == best.priority:
                queued = self.enqueued.get(alert.key, now) - self.enqueued.get(best.key, now)
                if queued < 0 or (queued == 0 and (alert.risk_score > best.risk_score or (
                        alert.risk_score == best.risk_score and alert.confidence > best.confidence))):
                    best = alert
        return best

    def _start(self, alert: Alert, now: int, frame_time: int):
        start = now + self.start_delay
        for key in alert.cooldown_keys:
            self.last_spoken[key] = start
        self.active = (alert, start + self._duration(alert))
        self.spoken.append({"t_us": start, "frame_t_us": frame_time, "key": alert.key, "text": alert.text,
                            "priority": alert.priority, "approaching": alert.approaching,
                            "frame_seq": alert.frame_seq, "evidence": alert.evidence,
                            "classes": sorted({e["c"] for e in alert.evidence})})

    def advance(self, now: int):
        """Lets the current warning finish and starts queued ones up to ``now``."""
        while self.active is not None and self.active[1] <= now:
            end = self.active[1]
            self.active = None
            candidate = self._pick(end)
            if candidate is not None:
                self._start(candidate, end, end)

    def on_frame(self, alerts: list[Alert], now: int):
        self.advance(now)
        self.visible = sorted((a for a in alerts if 1 <= a.priority <= 4 and a.key and a.text
                               and self._fresh(a, now)), key=lambda a: (-a.priority, -a.risk_score))
        keys = {a.key for a in self.visible}
        self.enqueued = {k: v for k, v in self.enqueued.items() if k in keys}
        for alert in self.visible:
            if self.active is not None and self.active[0].key == alert.key:
                continue
            if self._cooling(alert, now):
                continue
            self.enqueued.setdefault(alert.key, now)
        self.last_spoken = {k: v for k, v in self.last_spoken.items() if now - v <= 300_000_000}
        candidate = self._pick(now)
        if candidate is None:
            return
        if self.active is None:
            self._start(candidate, now, now)
        elif candidate.priority >= 3 and candidate.priority > self.active[0].priority:
            self._start(candidate, now, now)
