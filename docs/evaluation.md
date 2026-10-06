# Evaluation

Everything here is measured on 12 synthetic valleys generated with seeds the demo does not use (`101` to `112`). Reproduce with
`python -m ar.evaluate` (a few seconds). The numbers say how well the methods recover what the generator buried. They are not a claim
about a real landscape: real LiDAR has trees, ploughing and modern drains in it, real crop marks depend on the season, and the
buried structures here are straight lines on a grid.

## 1. Candidate areas: one survey against two

Each valley holds an enclosure with two buildings (about 140 cells of masonry), four field terraces that show in LiDAR but not in the
crop, and a stream. A zone counts as "on structure" when more than half its cells lie within one cell of masonry.

| method | zones found (mean) | on structure | false zones | structure covered |
|---|---|---|---|---|
| fused posterior | 8.5 | 7.3 | 1.2 | 55.7% |
| LiDAR alone | 19.3 | 9.5 | 9.8 | 67.3% |
| index alone | 7.7 | 7.7 | 0.0 | 53.1% |

By valley (false zones / structure covered):

| valley | fused | LiDAR alone | index alone |
|---|---|---|---|
| 101 | 2 / 55.6% | 6 / 56.9% | 0 / 54.2% |
| 102 | 3 / 59.7% | 5 / 72.9% | 0 / 47.2% |
| 103 | 1 / 61.1% | 12 / 69.4% | 0 / 68.8% |
| 104 | 0 / 56.9% | 10 / 56.2% | 0 / 55.6% |
| 105 | 2 / 48.6% | 10 / 77.1% | 0 / 38.2% |
| 106 | 2 / 47.2% | 10 / 68.1% | 0 / 52.8% |
| 107 | 0 / 44.4% | 9 / 64.6% | 0 / 44.4% |
| 108 | 2 / 73.6% | 10 / 75.7% | 0 / 64.6% |
| 109 | 0 / 52.8% | 12 / 62.5% | 0 / 45.8% |
| 110 | 1 / 52.1% | 10 / 63.9% | 0 / 52.1% |
| 111 | 1 / 66.0% | 13 / 66.7% | 0 / 66.7% |
| 112 | 0 / 50.0% | 11 / 73.6% | 0 / 46.5% |

LiDAR alone covers the most masonry and raises the most false zones, because the terraces are real relief. The index alone is
clean. Fusion keeps nearly all of the index's cleanness and adds the places where a faint ridge and a faint crop mark coincide, which
here is a few points of coverage for about one false zone a valley: the index was the stronger survey, and fusion did not change
that. Where fusion earns its keep is the terraces, which LiDAR alone flags every time and the index's silence suppresses.

## 2. Reconstruction

|  | result |
|---|---|
| enclosure rectangle recovered exactly | 11 of 12 |
| outer walls drawn mostly by inference (mean per valley) | 2.1 of 4 |
| confidence from surveys, enclosure reading (mean) | 0.29 |
| confidence from surveys, field-system reading (mean) | 0.33 |
| valleys where the enclosure reading scores higher before any digging | 4 of 12 |

The surveys alone do not settle which reading is right: the two confidences sit close, and the field reading sometimes wins even
though the generator buried an enclosure every time. That is the intended behaviour of a system that reports alternatives with
their assumptions rather than one rendering; it is the trench that moves the confidences apart, and the demo shows it doing so.
