"""Measure detection, fusion and reconstruction on valleys the demo never uses. Writes docs/evaluation.md.

    python -m ar.evaluate
"""
import pathlib

import numpy as np

from . import engine, world

OUT = pathlib.Path(__file__).resolve().parents[1] / "docs" / "evaluation.md"
SEEDS = tuple(range(101, 113))


def table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows])


def pct(x):
    return f"{100 * x:.1f}%"


def main():
    rows, rect_ok, enc_conf, fld_conf, inferred = [], 0, [], [], []
    for seed in SEEDS:
        w = world.build(seed)
        zl, zs = engine.lidar_anomaly(world.lidar(w, 1)), engine.spectral_anomaly(world.multispectral(w, 1), w["crops"])
        post, _ = engine.fuse(zl, zs)
        f, l, s = engine.match(engine.zones(post), w["structure"]), engine.match(engine.single_sensor_zones(zl), w["structure"]), engine.match(engine.single_sensor_zones(zs), w["structure"])
        rows.append((seed, f, l, s))
        enc, fld = engine.reconstruct(post, "enclosure"), engine.reconstruct(post, "fields")
        outer = [x for x in enc["walls"] if x["name"].endswith("wall") and "building" not in x["name"]]
        x0, y0, wd, ht = w["enclosure"]
        rect_ok += bool(outer) and {(x["x0"], x["y0"]) for x in outer} >= {(x0, y0), (x0 + wd, y0), (x0, y0 + ht)}
        enc_conf.append(enc["confidence"])
        fld_conf.append(fld["confidence"])
        inferred.append(sum(x["inferred"] for x in outer))
    agg = lambda i, k: np.mean([r[i][k] for r in rows])          # noqa: E731
    doc = f"""# Evaluation

Everything here is measured on {len(SEEDS)} synthetic valleys generated with seeds the demo does not use (`{SEEDS[0]}` to `{SEEDS[-1]}`). Reproduce with
`python -m ar.evaluate` (a few seconds). The numbers say how well the methods recover what the generator buried. They are not a claim
about a real landscape: real LiDAR has trees, ploughing and modern drains in it, real crop marks depend on the season, and the
buried structures here are straight lines on a grid.

## 1. Candidate areas: one survey against two

Each valley holds an enclosure with two buildings (about 140 cells of masonry), four field terraces that show in LiDAR but not in the
crop, and a stream. A zone counts as "on structure" when more than half its cells lie within one cell of masonry.

{table(["method", "zones found (mean)", "on structure", "false zones", "structure covered"],
       [[n, f"{agg(i, 'zones'):.1f}", f"{agg(i, 'on_structure'):.1f}", f"{agg(i, 'false_zones'):.1f}", pct(agg(i, "structure_covered"))] for i, n in ((1, "fused posterior"), (2, "LiDAR alone"), (3, "index alone"))])}

By valley (false zones / structure covered):

{table(["valley", "fused", "LiDAR alone", "index alone"], [[sd, f"{f['false_zones']} / {pct(f['structure_covered'])}", f"{l['false_zones']} / {pct(l['structure_covered'])}", f"{s['false_zones']} / {pct(s['structure_covered'])}"] for sd, f, l, s in rows])}

LiDAR alone covers the most masonry and raises the most false zones, because the terraces are real relief. The index alone is
clean. Fusion keeps nearly all of the index's cleanness and adds the places where a faint ridge and a faint crop mark coincide, which
here is a few points of coverage for about one false zone a valley: the index was the stronger survey, and fusion did not change
that. Where fusion earns its keep is the terraces, which LiDAR alone flags every time and the index's silence suppresses.

## 2. Reconstruction

{table(["", "result"], [["enclosure rectangle recovered exactly", f"{rect_ok} of {len(SEEDS)}"], ["outer walls drawn mostly by inference (mean per valley)", f"{np.mean(inferred):.1f} of 4"],
                        ["confidence from surveys, enclosure reading (mean)", f"{np.mean(enc_conf):.2f}"], ["confidence from surveys, field-system reading (mean)", f"{np.mean(fld_conf):.2f}"], ["valleys where the enclosure reading scores higher before any digging", f"{sum(e > f_ for e, f_ in zip(enc_conf, fld_conf))} of {len(SEEDS)}"]])}

The surveys alone do not settle which reading is right: the two confidences sit close, and the field reading sometimes wins even
though the generator buried an enclosure every time. That is the intended behaviour of a system that reports alternatives with
their assumptions rather than one rendering; it is the trench that moves the confidences apart, and the demo shows it doing so.
"""
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(doc)
    print(doc)


if __name__ == "__main__":
    main()
