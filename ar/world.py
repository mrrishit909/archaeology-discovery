"""An invented valley: a 120 x 80 grid of 10-metre cells with hills, a stream and old field terraces; buried under it an
enclosure wall with buildings inside and a road, which show faintly as microrelief in a LiDAR model and as crop marks in a
multispectral index. One trench's stratigraphy and finds. Everything is a pure function of a seed."""
import functools

import numpy as np
from scipy import ndimage

NX, NY = 120, 80
CELL_M = 10
PERIODS = {"Iron Age": (-800, -50), "Roman": (-50, 410), "Early medieval": (410, 1066)}


def _smooth(r, shape, sigma, scale):
    return ndimage.gaussian_filter(r.normal(0, 1, shape), sigma) * scale


def _line(mask, x0, y0, x1, y1, width=1):
    n = int(max(abs(x1 - x0), abs(y1 - y0)) * 2 + 1)
    for t in np.linspace(0, 1, n):
        x, y = int(round(x0 + (x1 - x0) * t)), int(round(y0 + (y1 - y0) * t))
        mask[max(0, y - width + 1):y + width, max(0, x - width + 1):x + width] = True


@functools.lru_cache(maxsize=8)
def build(seed=17):
    r = np.random.default_rng(seed)
    terrain = 120 + _smooth(r, (NY, NX), 12, 25) + np.linspace(0, 8, NX)[None, :]
    ys, xs = np.mgrid[0:NY, 0:NX]
    stream_y = 55 + 6 * np.sin(xs[0] / 17.0) + _smooth(r, (NX,), 6, 2)
    stream = np.exp(-((ys - stream_y[None, :]) ** 2) / 8.0)
    terrain -= 2.5 * stream
    terraces = np.zeros((NY, NX), bool)                                            # old field terraces: real, but not what we are after
    for k in range(4):
        y = 10 + k * 9 + int(r.integers(-2, 3))
        _line(terraces, 5, y, 60, y + int(r.integers(-3, 4)))
    terrain += 0.25 * terraces
    # the buried site: an enclosure with two buildings and a road leading out
    walls, buildings, road = np.zeros((NY, NX), bool), np.zeros((NY, NX), bool), np.zeros((NY, NX), bool)
    x0, y0, w, h = 68 + int(r.integers(-4, 5)), 18 + int(r.integers(-3, 4)), 28, 20
    for a, b in (((x0, y0), (x0 + w, y0)), ((x0 + w, y0), (x0 + w, y0 + h)), ((x0 + w, y0 + h), (x0, y0 + h)), ((x0, y0 + h), (x0, y0))):
        _line(walls, *a, *b)
    for bx, by, bw, bh in ((x0 + 5, y0 + 4, 8, 6), (x0 + 17, y0 + 10, 7, 6)):
        for a, b in (((bx, by), (bx + bw, by)), ((bx + bw, by), (bx + bw, by + bh)), ((bx + bw, by + bh), (bx, by + bh)), ((bx, by + bh), (bx, by))):
            _line(buildings, *a, *b)
    _line(road, x0 - 1, y0 + h // 2, 20, y0 + h // 2 + 12)
    structure = walls | buildings
    gap = np.zeros((NY, NX), bool)                                                  # part of the north wall is robbed out: no signal there
    gap[y0 - 1:y0 + 2, x0 + 9:x0 + 15] = True
    structure &= ~gap
    return {"seed": seed, "terrain": terrain, "terraces": terraces, "walls": walls & ~gap, "buildings": buildings, "road": road, "structure": structure, "enclosure": (x0, y0, w, h), "stream_y": stream_y,
            "crops": (ys > 8) & (ys < 50)}                                          # the arable land north of the stream, where crop marks can show


def lidar(w, seed, noise=0.04):
    """A LiDAR ground model: the terrain plus a faint ridge over buried masonry, with sensor noise."""
    r = np.random.default_rng([w["seed"], seed, 1])
    ridge = ndimage.gaussian_filter(w["structure"].astype(float), 0.7) * 0.4 + ndimage.gaussian_filter(w["road"].astype(float), 0.8) * -0.06
    return (w["terrain"] + ridge + r.normal(0, noise, (NY, NX))).round(3)


def multispectral(w, seed, noise=0.03):
    """A vegetation index: crops over buried walls dry out and show lower values, only where there are crops."""
    r = np.random.default_rng([w["seed"], seed, 2])
    base = 0.62 + _smooth(r, (NY, NX), 8, 0.05) - 0.15 * (~w["crops"]) + 0.1 * np.exp(-((np.mgrid[0:NY, 0:NX][0] - w["stream_y"][None, :]) ** 2) / 30.0)
    mark = ndimage.gaussian_filter(w["structure"].astype(float), 0.6) * -0.15 * w["crops"] + ndimage.gaussian_filter(w["terraces"].astype(float), 0.6) * -0.02
    return (base + mark + r.normal(0, noise, (NY, NX))).clip(0.05, 0.95).round(3)


def trench(w, seed):
    """One 10 x 2 m trench across the enclosure's east wall: the contexts from topsoil to natural, and the finds in each."""
    r = np.random.default_rng([w["seed"], seed, 3])
    x0, y0, wd, ht = w["enclosure"]
    unit = {"code": "TR1", "x": x0 + wd, "y": y0 + ht // 2 + 2, "length_m": 10, "width_m": 2, "orientation": "east-west across the east wall"}
    contexts = [{"context_no": "1001", "type": "deposit", "description": "ploughsoil", "depth_m": 0.0, "period": None},
                {"context_no": "1002", "type": "deposit", "description": "dark silty loam, abandonment", "depth_m": 0.35, "period": "Early medieval"},
                {"context_no": "1003", "type": "structure", "description": "mortared limestone wall, two courses surviving, 0.9 m wide", "depth_m": 0.5, "period": "Roman"},
                {"context_no": "1004", "type": "deposit", "description": "rubble collapse against the wall's east face", "depth_m": 0.55, "period": "Roman"},
                {"context_no": "1005", "type": "cut", "description": "foundation trench for 1003", "depth_m": 0.8, "period": "Roman"},
                {"context_no": "1006", "type": "deposit", "description": "orange clay, natural", "depth_m": 1.1, "period": None}]
    finds = [{"context_no": "1001", "category": "pottery", "material": "ceramic", "description": "glazed medieval sherd, residual", "date": (1200, 1400)},
             {"context_no": "1002", "category": "pottery", "material": "ceramic", "description": "grass-tempered ware", "date": (450, 700)},
             {"context_no": "1002", "category": "coin", "material": "copper alloy", "description": "nummus, illegible", "date": (330, 400)},
             {"context_no": "1004", "category": "pottery", "material": "ceramic", "description": "samian form 37, stamped", "date": (120, 200)},
             {"context_no": "1004", "category": "tile", "material": "ceramic", "description": "tegula fragment with signature", "date": (80, 300)},
             {"context_no": "1004", "category": "coin", "material": "silver", "description": "denarius of Hadrian", "date": (117, 138)},
             {"context_no": "1005", "category": "pottery", "material": "ceramic", "description": "black-burnished ware rim", "date": (120, 250)}]
    for f in finds:
        f["x"], f["y"] = round(float(r.uniform(0, 10)), 2), round(float(r.uniform(0, 2)), 2)
    return unit, contexts, finds
