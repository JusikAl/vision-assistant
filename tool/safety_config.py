"""Shared safety configuration for the evaluation scripts.

The same JSON file is read by the app (lib/core/safety_config.dart), so the
scripts and the phone never use different thresholds:

    from safety_config import load_config, class_threshold
    config = load_config()
    class_threshold(config, "Person")            # model class name or app key
    class_threshold(config, "car", zone="roadway", mode="geo")
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "assets" / "config" / "safety_thresholds.json"

# Model class names (lib/services/yolo_postprocessor.dart), in output order.
CLASS_NAMES = ["Bike", "Building", "Car", "Person", "Stairs", "Traffic sign", "Electrical Pole", "Road",
               "Motorcycle", "Dustbin", "Dog", "Manhole", "Tree", "Guard rail", "Pedestrian crosswalk",
               "Truck", "Bus", "Bench", "Traffic Cone", "Fire hydrant", "Teraffic Barrel", "Plant Pot",
               "Electrical Box", "Chair", "Bicycle Rack"]

ZONES = ("crossing", "roadway", "stop", "entrance", "other")
MODES = ("uniform", "geo")
# geo.strategy: what "geo" mode changes for the dangerous pairs of geo.lowered
# (GeoStrategy in lib/core/safety_config.dart).
STRATEGIES = ("threshold", "confirm")


def app_key(name: str) -> str:
    """Model class name -> the app's class key ('Teraffic Barrel' -> 'traffic barrel')."""
    key = name.strip().lower()
    return "traffic barrel" if key == "teraffic barrel" else key


def model_name(key: str) -> str:
    """App class key -> model class name."""
    by_key = {app_key(name): name for name in CLASS_NAMES}
    return by_key[app_key(key)]


def load_config(path: Path = CONFIG_PATH) -> dict:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if config.get("schema") != 1:
        raise ValueError(f"{path}: unsupported schema {config.get('schema')}")
    decode = config["decode"]["confidence"]
    for key, value in config["classes"].items():
        if key not in {app_key(n) for n in CLASS_NAMES}:
            raise ValueError(f"{path}: unknown class {key!r}")
        if not decode <= value <= 1:
            raise ValueError(f"{path}: {key} threshold {value} outside [{decode}, 1]")
    for zone in config["geo"]["lowered"]:
        if zone not in ZONES:
            raise ValueError(f"{path}: unknown zone {zone!r}")
    if geo_strategy(config) not in STRATEGIES:
        raise ValueError(f"{path}: geo.strategy must be one of {STRATEGIES}")
    if config["geo"].get("zone_confirmation_frames", 1) not in (1, 2):
        raise ValueError(f"{path}: geo.zone_confirmation_frames must be 1 or 2")
    return config


def geo_strategy(config: dict) -> str:
    return config["geo"].get("strategy", "threshold")


def with_strategy(config: dict, strategy: str) -> dict:
    """A copy of the config with another geo.strategy (the one flag)."""
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy must be one of {STRATEGIES}")
    return {**config, "geo": {**config["geo"], "strategy": strategy}}


def dangerous(config: dict, name: str, zone: str) -> bool:
    return app_key(name) in config["geo"]["lowered"].get(zone, ())


def decode_threshold(config: dict) -> float:
    return float(config["decode"]["confidence"])


def class_threshold(config: dict, name: str, *, zone: str = "other", mode: str = "uniform",
                    server_model: bool = False) -> float | None:
    """Warning threshold tau(c, z) for a class, or None for a context class
    (road, building, traffic sign, crosswalk) that never produces a warning.

    Mirrors SafetyConfig.threshold in lib/core/safety_config.dart."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    key = app_key(name)
    base = config["classes"].get(key)
    if base is None:
        return None
    if server_model:
        server = config["server_model"]
        return max(base, server["classes"].get(key, server["default"]))
    if mode == "geo" and geo_strategy(config) == "threshold" and dangerous(config, key, zone):
        return round(max(decode_threshold(config), base - config["geo"]["delta"]), 4)
    return base


def fast_confirm(config: dict, name: str, *, zone: str = "other", mode: str = "uniform",
                 server_model: bool = False) -> bool:
    """GeoStrategy.confirm: a dangerous pair is confirmed after
    geo.zone_confirmation_frames results with no minimum time.
    Mirrors SafetyConfig.fastConfirm."""
    return (not server_model and mode == "geo" and geo_strategy(config) == "confirm"
            and dangerous(config, name, zone))


def zone_delta(config: dict, name: str, zone: str) -> float:
    """Delta(c, z) of the geo table (before the decode floor)."""
    return config["geo"]["delta"] if dangerous(config, name, zone) else 0.0


def effective_delta(config: dict, name: str, zone: str) -> float:
    """How much "threshold" strategy really lowers tau(c) in the zone:
    tau(c) - max(decode, tau(c) - delta)."""
    base = config["classes"].get(app_key(name))
    if base is None or not dangerous(config, name, zone):
        return 0.0
    return round(base - max(decode_threshold(config), base - config["geo"]["delta"]), 4)
