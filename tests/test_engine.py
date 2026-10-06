"""Unit tests for the valley generator, the detectors, the fusion and the reconstructions: no database."""
import numpy as np

from ar import engine, world

W = world.build()
DEM, NDVI = world.lidar(W, 1), world.multispectral(W, 1)


def test_world_is_deterministic_and_buries_what_it_says():
    assert np.array_equal(world.lidar(W, 1), DEM) and W["structure"].sum() > 100 and (W["walls"] & W["buildings"]).sum() == 0
    x0, y0, w, h = W["enclosure"]
    assert W["walls"][y0 + h, x0 + w // 2] and W["walls"][y0 + h // 2, x0] and not W["walls"][y0, x0 + 11]            # the robbed-out gap in the north wall
    assert (DEM - world.lidar(W, 1, noise=0.0))[W["structure"]].std() < 0.1 and NDVI.min() >= 0.05 and NDVI.max() <= 0.95


def test_each_detector_sees_its_signal():
    zl, zs = engine.lidar_anomaly(DEM), engine.spectral_anomaly(NDVI, W["crops"])
    assert zl[W["structure"]].mean() > 1.5 and zl[W["terraces"]].mean() > 1.5                      # LiDAR cannot tell walls from terraces
    assert np.nanmean(zs[W["structure"]]) > 1.5 and abs(np.nanmean(zs[W["terraces"]])) < 0.5 and np.isnan(zs[~W["crops"]]).all()
    assert engine.line_filter(np.eye(20)).max() > engine.line_filter(np.random.default_rng(0).normal(0, 1, (20, 20))).max() * 0.5


def test_fusion_finds_structure_and_not_terraces():
    post, parts = engine.fuse(engine.lidar_anomaly(DEM), engine.spectral_anomaly(NDVI, W["crops"]))
    assert post[W["structure"]].mean() > 1.5 * post[W["terraces"]].mean() and post[~(W["structure"] | W["terraces"])].mean() < 0.05
    zones = engine.zones(post)
    m = engine.match(zones, W["structure"])
    assert m["false_zones"] <= 2 and m["structure_covered"] > 0.5 and zones == sorted(zones, key=lambda z: -z["score"])
    lidar_only = engine.match(engine.single_sensor_zones(engine.lidar_anomaly(DEM)), W["structure"])
    assert lidar_only["false_zones"] > m["false_zones"]


def test_reconstructions():
    post, _ = engine.fuse(engine.lidar_anomaly(DEM), engine.spectral_anomaly(NDVI, W["crops"]))
    enc, fields = engine.reconstruct(post, "enclosure"), engine.reconstruct(post, "fields")
    x0, y0, w, h = W["enclosure"]
    outer = [wl for wl in enc["walls"] if wl["name"].endswith("wall") and "building" not in wl["name"]]
    assert len(outer) == 4 and {(wl["x0"], wl["y0"]) for wl in outer} >= {(x0, y0), (x0 + w, y0)} and any(wl["inferred"] for wl in outer)       # the north wall with its gap is partly inferred
    assert 0 < enc["confidence"] < 1 and 0 < fields["confidence"] < 1 and all(not wl["inferred"] for wl in fields["walls"])
    assert engine.best_rectangle([]) is None
