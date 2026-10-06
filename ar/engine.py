"""Anomaly detection on each survey, Bayesian fusion into candidate zones, and procedural reconstruction with alternatives."""
import numpy as np
from scipy import ndimage

from . import world

VERSION = "fusion-1"
PRIOR = 0.02                  # share of the valley expected to hold buried masonry
SLOPE_MAX = 0.04              # cells steeper than this (the stream banks), and their neighbours, are not judged by relief
ZONE_MIN = 4                  # cells
ZONE_T, SEG_T = 0.35, 0.3     # posterior needed for a candidate zone, and for a cell to join a wall segment


def zscore(x, sigma):
    """Local residual against a smoothed surface, in robust noise units."""
    res = x - ndimage.gaussian_filter(x, sigma)
    mad = np.median(np.abs(res - np.median(res))) * 1.4826
    return res / max(mad, 1e-6)


def lidar_anomaly(dem):
    """Microrelief: positive residuals are ridges, as over buried walls. Steep ground is masked."""
    gy, gx = np.gradient(dem, world.CELL_M)
    z = zscore(dem, 1.5)
    steep = ndimage.binary_dilation(np.hypot(gx, gy) > SLOPE_MAX, iterations=2)
    z[steep] = 0
    return z


def spectral_anomaly(index, crops):
    """Crop marks: negative residuals where the crop is stressed, only judged where there are crops."""
    z = -zscore(index, 3.0)
    return np.where(crops, z, np.nan)                                         # no crop, no evidence either way


def likelihood_ratio(z, width=1.0):
    """How much more likely this z-score is over masonry than over plain ground: a Gaussian shifted by `width`, so weak
    signals add a little and strong ones a lot. Negative z counts against."""
    return np.exp(width * z - width * width / 2)


def line_filter(z, length=5):
    """Average z along short straight lines in four directions and keep the best: masonry is linear, noise is not."""
    k = np.zeros((length, length))
    kernels = [k.copy() for _ in range(4)]
    kernels[0][length // 2, :] = 1
    kernels[1][:, length // 2] = 1
    np.fill_diagonal(kernels[2], 1)
    np.fill_diagonal(np.fliplr(kernels[3]), 1)
    return np.max([ndimage.convolve(z, kk / length, mode="nearest") for kk in kernels], axis=0)


def fuse(z_lidar, z_spec, prior=PRIOR):
    """Bayesian fusion per cell: prior odds times each survey's likelihood ratio, each z first averaged along lines. Where a
    survey has nothing to say (no crop), its ratio is one. -> posterior [NY, NX], contributions"""
    lo = np.log(prior / (1 - prior))
    has = ~np.isnan(z_spec)
    zl, zs = line_filter(z_lidar), line_filter(np.nan_to_num(z_spec))
    l1, l2 = np.log(likelihood_ratio(zl, 1.0)), np.where(has, np.log(likelihood_ratio(zs, 1.2)), 0.0)
    post = 1 / (1 + np.exp(-(lo + l1 + l2)))
    return post, {"prior_logit": lo, "lidar_logit": l1, "spectral_logit": l2}


def zones(post, threshold=ZONE_T, min_cells=ZONE_MIN):
    """Connected areas of high posterior, ranked by their summed posterior. -> list of dicts"""
    lab, n = ndimage.label(post > threshold, structure=np.ones((3, 3)))
    out = []
    for k in range(1, n + 1):
        cells = np.argwhere(lab == k)
        if len(cells) < min_cells:
            continue
        ys, xs = cells[:, 0], cells[:, 1]
        cov = np.cov(cells.T) if len(cells) > 2 else np.eye(2)
        ev = np.linalg.eigvalsh(cov)
        out.append({"cells": int(len(cells)), "score": round(float(post[lab == k].sum()), 1), "mean_posterior": round(float(post[lab == k].mean()), 3), "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
                    "elongation": round(float(np.sqrt(max(ev) / max(min(ev), 1 / 12))), 1), "cell_list": [[int(x), int(y)] for y, x in cells]})      # 1/12 is the variance of a single cell
    out.sort(key=lambda z: -z["score"])
    for i, z in enumerate(out):
        z["rank"] = i + 1
    return out


def single_sensor_zones(z, threshold=2.0):
    """The obvious rule: one survey, smoothed the same way, above a fixed threshold."""
    return zones(np.where(line_filter(np.nan_to_num(z)) > threshold, 0.9, 0.0), 0.5)


def match(zones_, truth, margin=1):
    """How many zones sit on buried structure (within `margin` cells), and how much of the structure the zones cover."""
    near = ndimage.binary_dilation(truth, iterations=margin)
    hits = [np.mean([near[y, x] for x, y in z["cell_list"]]) > 0.5 for z in zones_]
    covered = np.zeros_like(truth)
    for z in zones_:
        for x, y in z["cell_list"]:
            covered[y, x] = True
    cov = ndimage.binary_dilation(covered, iterations=margin)
    return {"zones": len(zones_), "on_structure": int(sum(hits)), "false_zones": int(len(zones_) - sum(hits)), "structure_covered": round(float(cov[truth].mean()), 3) if truth.any() else None}


def segments(post, threshold=SEG_T):
    """Straight wall segments fitted to the high-posterior cells: rows and columns where many cells in a run are confident.
    -> [{x0, y0, x1, y1, cells, mean_posterior}]"""
    hot = post > threshold
    out = []
    for axis, name in ((0, "row"), (1, "col")):
        n_lines = hot.shape[axis]
        for i in range(n_lines):
            line = hot[i, :] if axis == 0 else hot[:, i]
            vals = post[i, :] if axis == 0 else post[:, i]
            j = 0
            while j < len(line):
                if line[j]:
                    k = j
                    while k + 1 < len(line) and (line[k + 1] or (k + 2 < len(line) and line[k + 2]) or (k + 3 < len(line) and line[k + 3])):
                        k += 1
                    if k - j + 1 >= 5:
                        seg = {"x0": j if axis == 0 else i, "y0": i if axis == 0 else j, "x1": k if axis == 0 else i, "y1": i if axis == 0 else k, "cells": int(line[j:k + 1].sum()), "length_m": (k - j + 1) * world.CELL_M, "mean_posterior": round(float(vals[j:k + 1][line[j:k + 1]].mean()), 3)}
                        out.append(seg)
                    j = k + 1
                else:
                    j += 1
    return out


def best_rectangle(segs):
    """The pair of vertical and pair of horizontal segments that best enclose each other: most evidence cells lying on the
    four sides. -> (x0, y0, x1, y1, support cells) or None"""
    cols = [s for s in segs if s["x0"] == s["x1"] and s["length_m"] >= 50]
    rows = [s for s in segs if s["y0"] == s["y1"] and s["length_m"] >= 50]
    best = None
    for a in cols:
        for b in cols:
            if b["x0"] - a["x0"] < 8:
                continue
            for c in rows:
                for d in rows:
                    if d["y0"] - c["y0"] < 8:
                        continue
                    x0, x1, y0, y1 = a["x0"], b["x0"], c["y0"], d["y0"]
                    on_side = lambda s_: (s_["x0"] == s_["x1"] and s_["x0"] in (x0, x1) and s_["y0"] >= y0 - 2 and s_["y1"] <= y1 + 2) or (s_["y0"] == s_["y1"] and s_["y0"] in (y0, y1) and s_["x0"] >= x0 - 2 and s_["x1"] <= x1 + 2)      # noqa: E731
                    support = sum(s_["cells"] for s_ in segs if on_side(s_))
                    if best is None or support > best[4]:
                        best = (x0, y0, x1, y1, support)
    return best


def reconstruct(post, hypothesis):
    """Two readings of the same evidence.
    'enclosure': the segments are walls; the best-supported rectangle closes into an enclosure (gaps filled, corners squared)
    and the lines inside it are buildings. 'fields': the segments are field boundaries and terraces; parallel lines are kept,
    nothing is closed. -> {walls, assumptions, confidence}"""
    segs = segments(post)
    if hypothesis == "enclosure":
        walls, rect = [], best_rectangle(segs)
        if rect:
            x0, y0, x1, y1, _ = rect
            for a, b, kind in (((x0, y0), (x1, y0), "north wall"), ((x1, y0), (x1, y1), "east wall"), ((x0, y1), (x1, y1), "south wall"), ((x0, y0), (x0, y1), "west wall")):
                support = [s for s in segs if (s["x0"] == s["x1"] == a[0] == b[0] and s["y0"] >= y0 - 2 and s["y1"] <= y1 + 2) or (s["y0"] == s["y1"] == a[1] == b[1] and s["x0"] >= x0 - 2 and s["x1"] <= x1 + 2)]
                seen = sum(s["cells"] for s in support)
                length = max(abs(b[0] - a[0]), abs(b[1] - a[1])) + 1
                walls.append({"name": kind, "x0": a[0], "y0": a[1], "x1": b[0], "y1": b[1], "length_m": length * world.CELL_M, "cells_with_evidence": seen, "share_seen": round(min(1.0, seen / length), 2), "inferred": seen < length * 0.8, "mean_posterior": round(float(np.mean([s["mean_posterior"] for s in support])), 3) if support else 0.0, "height_m": 1.5})
            inner = [s for s in segs if x0 < s["x0"] <= s["x1"] < x1 and y0 < s["y0"] <= s["y1"] < y1]
            for k, s in enumerate(inner):
                walls.append({"name": f"building wall {k + 1}", **{q: s[q] for q in ("x0", "y0", "x1", "y1", "length_m")}, "cells_with_evidence": s["cells"], "share_seen": 1.0, "inferred": False, "mean_posterior": s["mean_posterior"], "height_m": 1.0})
        assumptions = ["long straight anomalies are masonry walls", "walls meet at right angles and close into a circuit", "a gap in a wall line is robbing or erosion, not a real opening", "shorter lines inside the circuit are buildings"]
        conf = float(np.mean([w_["mean_posterior"] * w_["share_seen"] for w_ in walls])) * 0.85 if walls else 0.0          # closing a circuit is an extra assumption, and it costs confidence
    else:
        keep = [s for s in segs if s["length_m"] >= 60]
        horizontal = sum(s["y0"] == s["y1"] for s in keep)
        share = max(horizontal, len(keep) - horizontal) / len(keep) if keep else 0        # a field system runs one way; lines across it are unexplained
        walls = [{"name": f"boundary {k + 1}", **{q: s[q] for q in ("x0", "y0", "x1", "y1", "length_m")}, "cells_with_evidence": s["cells"], "share_seen": 1.0, "inferred": False, "mean_posterior": s["mean_posterior"], "height_m": 0.3} for k, s in enumerate(keep)]
        assumptions = ["linear anomalies are field boundaries or lynchets", "boundaries run one way across the slope; lines across them are unexplained", "nothing is extended beyond what the surveys show"]
        conf = float(np.mean([w_["mean_posterior"] for w_ in walls])) * share if walls else 0.0
    return {"walls": walls, "assumptions": assumptions, "confidence": round(conf, 3), "segments_used": len(segs)}
