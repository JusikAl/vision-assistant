"""Async depth: frame matching, staleness, failures and bounded queues."""
import asyncio
import threading

import pytest

from depth_pipeline import AsyncDepthWorker, DepthResult, DepthStats, attach


def det(cls, box, distance=None):
    d = {"class_name": cls, "confidence": 0.9, "bbox": list(box)}
    if distance is not None:
        d.update(raw_distance_m=distance * 4, calibrated_distance_m=distance,
                 distance_m=distance, track_id=7)
    return d


def result(dets, frame_id=1, received_at=10.0):
    return DepthResult(frame_id, received_at, dets, depth_ms=25.0)


def test_fresh_matching_box_gets_distance_and_age():
    depth = result([det("Person", (100, 100, 200, 400), 2.5)])
    current = [det("Person", (105, 102, 205, 398))]
    attach(current, depth, now=10.2)
    assert current[0]["distance_m"] == 2.5
    assert current[0]["distance_age_ms"] == pytest.approx(200)
    assert current[0]["distance_frame_id"] == 1
    assert current[0]["track_id"] == 7


def test_stale_depth_is_never_attached():
    depth = result([det("Person", (100, 100, 200, 400), 2.5)])
    current = [det("Person", (100, 100, 200, 400))]
    stats = DepthStats()
    attach(current, depth, now=10.401, max_age_ms=400, stats=stats)
    assert current[0]["distance_m"] is None and "distance_age_ms" not in current[0]
    assert stats.stale == 1


def test_result_from_the_future_is_rejected():
    # Clock or frame-order mix-up must not produce a distance.
    depth = result([det("Car", (0, 0, 100, 100), 4.0)], received_at=11.0)
    current = [det("Car", (0, 0, 100, 100))]
    attach(current, depth, now=10.0)
    assert current[0]["distance_m"] is None


def test_other_class_or_moved_box_gets_no_distance():
    depth = result([det("Person", (100, 100, 200, 400), 2.5)])
    current = [det("Car", (100, 100, 200, 400)),  # same place, other class
               det("Person", (300, 100, 400, 400))]  # other person elsewhere
    attach(current, depth, now=10.1)
    assert [d["distance_m"] for d in current] == [None, None]


def test_matching_is_one_to_one_and_best_overlap_wins():
    depth = result([det("Person", (100, 0, 200, 300), 1.5),
                    det("Person", (180, 0, 280, 300), 6.0)])
    current = [det("Person", (182, 0, 282, 300)),  # the far one moved slightly
               det("Person", (102, 0, 202, 300))]
    attach(current, depth, now=10.1)
    assert [d["distance_m"] for d in current] == [6.0, 1.5]
    # A third person cannot reuse an already matched depth box.
    current = [det("Person", (100, 0, 200, 300)), det("Person", (101, 0, 201, 300))]
    attach(current, depth, now=10.1)
    assert sorted(d["distance_m"] is None for d in current) == [False, True]


def test_previous_distances_are_cleared_when_nothing_matches():
    current = [det("Person", (0, 0, 10, 10), 3.0)]
    current[0]["distance_age_ms"] = 5
    attach(current, None, now=10.0)
    assert current[0]["distance_m"] is None and "distance_age_ms" not in current[0]


def test_depth_entries_without_distance_are_not_matched():
    depth = result([det("Person", (0, 0, 100, 100))])  # depth failed for it
    depth.detections[0]["distance_m"] = None
    current = [det("Person", (0, 0, 100, 100))]
    attach(current, depth, now=10.1)
    assert current[0]["distance_m"] is None


def test_malformed_boxes_are_skipped():
    depth = result([det("Person", (0, 0, 100, 100), 2.0)])
    current = [{"class_name": "Person", "bbox": [1, 2]}, det("Person", (0, 0, 100, 100))]
    attach(current, depth, now=10.1)
    assert current[0]["distance_m"] is None and current[1]["distance_m"] == 2.0


def run(coro):
    return asyncio.run(coro)


def test_worker_keeps_only_the_latest_frame_and_never_queues():
    gate = threading.Event()
    seen = []

    def compute(image_bytes, detections):
        gate.wait(5)
        seen.append(image_bytes)
        for d in detections:
            d["distance_m"] = 1.0
        return detections, 20.0

    async def scenario():
        worker = AsyncDepthWorker(compute).start()
        worker.offer(1, 1.0, b"f1", [det("Car", (0, 0, 10, 10))])
        await asyncio.sleep(0.05)  # f1 is now being computed (blocked)
        for i in range(2, 30):  # camera keeps producing frames
            worker.offer(i, float(i), b"f%d" % i, [])
        gate.set()
        for _ in range(100):
            await asyncio.sleep(0.01)
            if worker.latest and worker.latest.frame_id == 29:
                break
        await worker.close()
        return worker

    worker = run(scenario())
    assert seen == [b"f1", b"f29"]  # everything in between was replaced
    assert worker.stats.dropped == 27 and worker.stats.max_pending == 1
    assert worker.latest.frame_id == 29


def test_worker_survives_cuda_errors_and_keeps_serving():
    calls = []

    def compute(image_bytes, detections):
        calls.append(image_bytes)
        if image_bytes == b"bad":
            raise RuntimeError("CUDA error: out of memory")
        for d in detections:
            d["distance_m"] = 2.0
        return detections, 20.0

    async def scenario():
        worker = AsyncDepthWorker(compute).start()
        worker.offer(1, 1.0, b"bad", [det("Car", (0, 0, 10, 10))])
        await asyncio.sleep(0.05)
        worker.offer(2, 2.0, b"good", [det("Car", (0, 0, 10, 10))])
        await asyncio.sleep(0.05)
        await worker.close()
        return worker

    worker = run(scenario())
    assert worker.stats.failed == 1 and worker.stats.computed == 1
    assert worker.latest.frame_id == 2


def test_reported_depth_failure_keeps_old_result_until_it_expires():
    outputs = iter([([det("Car", (0, 0, 10, 10), 3.0)], 20.0), ([], None)])

    async def scenario():
        worker = AsyncDepthWorker(lambda b, d: next(outputs), max_age_ms=400).start()
        worker.offer(1, 100.0, b"a", [])
        await asyncio.sleep(0.05)
        worker.offer(2, 100.1, b"b", [])
        await asyncio.sleep(0.05)
        await worker.close()
        return worker

    worker = run(scenario())
    assert worker.latest.frame_id == 1 and worker.stats.failed == 1
    current = [det("Car", (0, 0, 10, 10))]
    worker.attach(current, now=100.2)
    assert current[0]["distance_m"] == 3.0
    worker.attach(current, now=100.5)  # 500 ms old -> expired
    assert current[0]["distance_m"] is None


def test_older_result_never_replaces_a_newer_one():
    async def scenario():
        worker = AsyncDepthWorker(lambda b, d: (d, 10.0)).start()
        worker.latest = DepthResult(5, 5.0, [], 10.0)
        worker.offer(3, 3.0, b"old", [])
        await asyncio.sleep(0.05)
        await worker.close()
        return worker

    assert run(scenario()).latest.frame_id == 5


def test_closed_worker_ignores_new_frames():
    async def scenario():
        worker = AsyncDepthWorker(lambda b, d: (d, 10.0)).start()
        await worker.close()
        worker.offer(1, 1.0, b"x", [])
        return worker

    worker = run(scenario())
    assert worker.stats.offered == 0 and worker.latest is None


def test_scene_change_blocks_distance_even_for_a_matching_box():
    import numpy as np
    from PIL import Image

    from depth_pipeline import frame_signature

    rng = np.random.default_rng(0)
    street = Image.fromarray(rng.integers(0, 255, (120, 160, 3), dtype=np.uint8))
    other = Image.fromarray(rng.integers(0, 255, (120, 160, 3), dtype=np.uint8))
    same = street.point(lambda v: min(255, v + 3))  # tiny exposure change
    depth = result([det("Person", (100, 100, 200, 400), 2.5)])
    depth.signature = frame_signature(street)
    stats = DepthStats()

    current = [det("Person", (100, 100, 200, 400))]
    attach(current, depth, now=10.1, signature=frame_signature(other), stats=stats)
    assert current[0]["distance_m"] is None and stats.scene_changed == 1

    attach(current, depth, now=10.1, signature=frame_signature(same))
    assert current[0]["distance_m"] == 2.5


def test_worker_passes_the_signature_through():
    import numpy as np

    sig = np.ones((16, 16), dtype=np.float32)

    async def scenario():
        worker = AsyncDepthWorker(lambda b, d: ([det("Car", (0, 0, 10, 10), 3.0)], 10.0)).start()
        worker.offer(1, 100.0, b"a", [], signature=sig)
        await asyncio.sleep(0.05)
        await worker.close()
        return worker

    worker = run(scenario())
    current = [det("Car", (0, 0, 10, 10))]
    worker.attach(current, now=100.1, signature=-sig)
    assert current[0]["distance_m"] is None
    worker.attach(current, now=100.1, signature=sig)
    assert current[0]["distance_m"] == 3.0


def test_depth_times_are_bounded_for_long_connections():
    stats = DepthStats()
    for i in range(5000):
        stats.depth_ms.append(float(i))
    assert len(stats.depth_ms) == 1000
    assert stats.snapshot()["depth_ms_median"] == 4500.0
