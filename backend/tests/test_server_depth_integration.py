"""Server pipeline with a real YOLO and a fake depth model (local only).

Skipped where ultralytics or the YOLO weights are missing (e.g. CI).
"""
import asyncio
import os
from pathlib import Path

import numpy as np
import pytest

BACKEND = Path(__file__).resolve().parents[1]
FRAME = next(iter(sorted((BACKEND / "experiments/depth_benchmark/da2").glob("*/frames/00001.jpg"))), None)

pytest.importorskip("ultralytics")
if not (BACKEND / "models" / "yolo11n_rod.pt").exists() or FRAME is None:
    pytest.skip("YOLO weights or measured frames not available", allow_module_level=True)

os.environ["DEPTH_ENABLED"] = "false"  # never load the real depth model here
import server  # noqa: E402
from depth_stabilizer import DepthStabilizer  # noqa: E402

server.load_models()  # the app lifespan does this on a real start


class FakeDepth:
    device = "cpu"

    def __init__(self, fail=False, value=8.0):
        self.fail = fail
        self.value = value
        self.calls = 0

    def predict(self, image):
        self.calls += 1
        if self.fail:
            raise RuntimeError("CUDA error: out of memory")
        return np.full((image.height, image.width), self.value, dtype=np.float32), 25.0

    @staticmethod
    def object_distance(depth_map, bbox, other_boxes=()):
        import depth_roi

        return depth_roi.object_distance(depth_map, bbox, other_boxes)


@pytest.fixture
def frame():
    return FRAME.read_bytes()


@pytest.fixture
def depth(monkeypatch):
    fake = FakeDepth()
    monkeypatch.setattr(server, "depth_service", fake)
    return fake


def run(coro):
    return asyncio.run(coro)


def test_cuda_error_keeps_yolo_and_safety(frame, depth):
    depth.fail = True
    result = run(server.analyze(frame))
    assert result["detections"], "YOLO must still report the chair"
    assert all(d["distance_m"] is None for d in result["detections"])
    assert result["depth_ms"] is None
    assert result["safety_alerts"]  # visual-only safety still works


def test_live_stream_skips_server_safety_alerts(frame, depth):
    # The app builds warnings itself; the WebSocket path does not compute them.
    result = run(server.analyze(frame, with_safety=False))
    assert result["detections"]
    assert result["safety_alerts"] == []


def test_warm_up_runs_yolo_and_depth(depth):
    server.warm_up_models()
    assert depth.calls == 1
    depth.fail = True
    server.warm_up_models()  # a failing depth model only logs


def test_missing_depth_model_gives_no_distances(frame, monkeypatch):
    monkeypatch.setattr(server, "depth_service", None)
    result = run(server.analyze(frame))
    assert result["detections"] and all(d["distance_m"] is None for d in result["detections"])


def test_distances_are_never_marked_reliable(frame, depth):
    result = run(server.analyze(frame, stabilizer=DepthStabilizer()))
    assert any(d["distance_m"] is not None for d in result["detections"])
    for d in result["detections"]:
        assert d.get("distance_reliable") is not True
    # Safety on the server never reads distances.
    assert all(a["source"] == "yolo_visual_only" for a in result["safety_alerts"])


def test_async_mode_replies_without_waiting_and_attaches_next_frame(frame, depth):
    async def scenario():
        worker = server.make_depth_worker(DepthStabilizer())
        first = await server.analyze(frame, depth_worker=worker, frame_id=1)
        await asyncio.sleep(0.3)  # depth of frame 1 finishes in the background
        second = await server.analyze(frame, depth_worker=worker, frame_id=2)
        await worker.close()
        return first, second, worker

    first, second, worker = run(scenario())
    assert first["detections"] and all(d["distance_m"] is None for d in first["detections"])
    attached = [d for d in second["detections"] if d["distance_m"] is not None]
    assert attached and all(d["distance_frame_id"] == 1 for d in attached)
    assert all(0 <= d["distance_age_ms"] <= server.DEPTH_MAX_AGE_MS for d in attached)
    assert worker.stats.max_pending == 1


def test_async_depth_failure_does_not_stop_detection(frame, depth):
    depth.fail = True

    async def scenario():
        worker = server.make_depth_worker()
        results = []
        for i in range(1, 4):
            results.append(await server.analyze(frame, depth_worker=worker, frame_id=i))
            await asyncio.sleep(0.1)
        await worker.close()
        return results, worker

    results, worker = run(scenario())
    assert all(r["detections"] for r in results)
    assert all(d["distance_m"] is None for r in results for d in r["detections"])
    assert worker.stats.failed >= 2 and worker.stats.computed == 0


def test_async_stale_depth_is_not_reused(frame, depth, monkeypatch):
    monkeypatch.setattr(server, "DEPTH_MAX_AGE_MS", 50.0)

    async def scenario():
        worker = server.make_depth_worker()
        await server.analyze(frame, depth_worker=worker, frame_id=1)
        await asyncio.sleep(0.3)  # result of frame 1 is now older than 50 ms
        depth.fail = True  # and nothing newer arrives
        second = await server.analyze(frame, depth_worker=worker, frame_id=2)
        await worker.close()
        return second, worker

    second, worker = run(scenario())
    assert all(d["distance_m"] is None for d in second["detections"])
    assert worker.stats.stale >= 1
