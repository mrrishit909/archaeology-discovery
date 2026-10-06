# AI Archaeological Site Discovery & Reconstruction Platform

For an archaeological project: it reads a LiDAR ground model and a vegetation index, finds what each shows faintly, fuses the two
into ranked candidate areas with the evidence behind each, records a trench's contexts and finds with provenance, builds two competing
reconstructions of the same evidence with explicit assumptions and confidences, and lets anyone click a wall to see its chain of
evidence and how much of it is inferred.

Built from blueprint 6 of "Advanced Engineering Build Book, Volume III" as a **vertical slice**: the demo scenario end to end,
with the platform parts real and the rest listed under [Not built](#not-built-and-why).

**The valley, its surveys, the buried site and the trench come from a simulator in this repository. The hidden truth is shown
only to score the methods.**

## Run it

```bash
docker compose up --build        # migrates, seeds, serves http://localhost:8216/ui/ with one worker
docker compose run --rm test     # 12 tests against a throwaway database (about 5 s)
```

Open http://localhost:8216/ui/ and press **Run all steps** (about 2 seconds), or `make bootstrap demo`.
Demo tokens (local only): `dig-director-demo`, `dig-surveyor-demo`, `dig-viewer-demo`. Run `make reset` before a second demo run.

## The demo, step by step

1. An invented valley, 120 x 80 cells of 10 m: hills, a stream, four old field terraces. A LiDAR ground model is registered; one trench is laid out. The generator has buried a walled enclosure with two buildings and a road, part of the north wall robbed out.
2. A vegetation index is registered: 9,600 cells, checked for shape and range.
3. Each survey alone. LiDAR: 22 anomalies, 10 on masonry, 12 false (the terraces are real relief), covering 92% of the structure. The index: 7 anomalies, all on masonry, covering 46%.
4. Fused: 10 candidate areas, 8 on masonry, 2 false, covering 72%, each with its LiDAR and index log-odds. The terraces, strong in LiDAR and silent in the crop, are gone.
5. Trench TR1 across the east wall: six contexts from ploughsoil to natural, a mortared wall two courses high, seven dated finds; the sequence becomes edges in the knowledge graph, and a terminus post quem of AD 120 for the wall's construction.
6. Two reconstructions. Enclosure: the best-supported rectangle, closed, with the lines inside as buildings; confidence 38% from the surveys. Field system: the lines kept as boundaries, nothing extended; 28%. The trench found a wall where the enclosure reading drew one: 73% against 11%.
7. Click the east wall: 21 cells, posterior 48% along it, LiDAR 2.5 σ and index 2.1 σ, the trench with its contexts and finds, built after AD 120; the hidden truth says all of it is masonry. Click the north wall: 41% seen, the rest drawn to close the circuit, and it says so.
8. The knowledge graph (27 nodes, 46 edges), the walls as boxes for a viewer, and the audit log.

## Architecture

```mermaid
flowchart LR
  UI[Web UI: rasters, plans, evidence] --> API
  subgraph API[FastAPI monolith]
    RI[raster-ingestion]
    AD[anomaly-detector]
    GF[fusion: candidate areas]
    ER[excavation records + artifacts<br/>provenance]
    RE[reconstruction-engine]
    KG[knowledge graph]
  end
  subgraph W[worker]
    LD[site load]
  end
  API -->|tenant tx, RLS| PG[(PostgreSQL 16)]
  W --> PG
```

| Piece | How it works |
|---|---|
| Simulator (`ar/world.py`) | Terrain with a stream and terraces; buried walls raise the ground model by a few decimetres and lower the vegetation index where there is crop; noise on both. A trench's contexts and finds with dates. |
| Detectors | Residual against a smoothed surface in robust noise units (median absolute deviation), averaged along short lines in four directions because masonry is linear and noise is not; steep ground masked in LiDAR, non-crop ground in the index. |
| Fusion | Per cell, prior odds of masonry (2%) times each survey's likelihood ratio, a Gaussian shifted by one noise unit so a weak signal adds a little and a strong one a lot, and a flat crop over a strong ridge counts against. Connected cells above 0.35 are candidate areas, ranked by summed posterior. |
| Reconstruction | Straight segments from the posterior. The enclosure reading takes the pair of vertical and pair of horizontal segments with the most evidence on their sides, closes the rectangle and calls inner lines buildings; the field reading keeps lines as boundaries. Confidence from the surveys is the mean posterior weighted by how much of each wall was seen; closing a circuit costs 15%, lines across a field system cost the field reading. A wall found in a trench where one was drawn adds 0.35 to the enclosure and multiplies the field reading by 0.4. |
| Provenance and graph | Every survey, context, find and hypothesis carries who recorded it and when; relations (has_survey, above, contains, cuts, supported_by, tested_by) form the graph. |
| Platform | Row-level security per project, Postgres job queue, Idempotency-Key replay, hash-chained audit log, `/metrics`. |

## Data model

`migrations/002_site.sql` follows the blueprint (sites, surveys, anomalies, excavation_units, contexts, artifacts, hypotheses); additions are
marked `(+)`: the raster on each survey, cells instead of geometry, provenance columns, the reconstruction on each hypothesis, and relations.

## API

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/v1/surveys` | Register a survey raster |
| POST | `/v1/surveys/{id}/analyze` | Anomalies in one survey |
| GET | `/v1/sites/{id}/candidate-areas` | Fused posterior and ranked zones with evidence |
| POST | `/v1/excavation/contexts` | A trench's contexts and finds, with provenance |
| POST | `/v1/hypotheses` | A reconstruction under stated assumptions |
| GET | `/v1/hypotheses/{id}/evidence?wall=` | One wall's evidence chain |
| GET | `/v1/tiles/3d/{site}` | (simplified) Walls as boxes, not a 3D Tiles set |
| GET | `/v1/graph` | (+) The knowledge graph |
| POST | `/v1/site:load` | (+) 202 + job: load a synthetic valley |

Contract: [`docs/openapi.json`](docs/openapi.json).

## Measured

[`docs/evaluation.md`](docs/evaluation.md) (`python -m ar.evaluate`, twelve valleys the demo never uses) and
[`docs/performance.md`](docs/performance.md).

| Component | Result | Baseline |
|---|---|---|
| Candidate areas, false zones a valley | fused: 1.2 | LiDAR alone: 9.8; index alone: 0.0 |
| Structure covered | fused: 55.7% | LiDAR alone: 67.3%; index alone: 53.1% |
| Enclosure rectangle recovered exactly | 11 of 12 valleys | |
| Outer walls mostly inferred | 2.1 of 4 | |
| Enclosure reading scores higher than the field reading before digging | 4 of 12 | the generator buried an enclosure every time |

Three things these numbers say plainly. The index was the stronger survey, and fusion did not change that: it added a few points
of coverage for about one false zone a valley; what fusion really did was remove the terraces, which LiDAR alone flags every time
and the index's silence suppresses. The surveys alone do not settle which reconstruction is right; the field reading wins in most
valleys even though the truth is an enclosure, which is what a system that reports alternatives honestly should show. The trench
is what separates them.

## The hardest tradeoff

Whether a survey that sees nothing counts against. The first fusion treated "no crop mark" as evidence against masonry everywhere,
and it worked beautifully: the terraces vanished and so did the stream banks. It was also wrong, because outside the crop the index
sees nothing either way. Changing that to "no evidence" where there is no crop brought back fourteen false zones a valley, all on
the stream banks, which only LiDAR had ever judged. The fix that was honest was in LiDAR: mask steep ground and its neighbours
instead of leaning on a survey that had no business voting there. The lesson generalises: fusion only removes what one sensor can
positively contradict; where a sensor is blind, the other one has to be good on its own.

## Threat model (summary)

| Threat | Mitigation here | Gap |
|---|---|---|
| A reconstruction presented as fact | Every wall carries how much was seen and whether it is inferred; the hypothesis carries its assumptions and a confidence that the trench moves | Confidence rules are hand-set constants, not calibrated |
| Lost or altered provenance | Contexts, finds and hypotheses record author and time; relations and the audit chain record every change | No versioning of a context once recorded |
| A raster registered for the wrong site or in the wrong shape | Site, shape, finiteness and range are checked; one survey per type | No georeferencing check |
| One project seeing another's site | Row-level security on every table; tested through the API and directly in the database | |

## Not built, and why

- **Real LiDAR, imagery and historic maps**: rasters arrive as arrays; the valley is generated. The service rebuilds the truth from the generator's seed for the checks.
- **Segmentation and Siamese models**: detection is a statistical test on residual relief and index; walls are straight lines on a grid.
- **Procedural 3D and 3D Tiles**: walls are boxes with a height and an opacity; there is no mesh and no tile set.
- **Radiocarbon, typological dating beyond a range per find, Harris matrix tooling**: the sequence is depth order; dates are typology ranges.
- **Kafka, Redis, OpenTelemetry, Grafana, MLflow, Terraform, CI, SSO, a Next.js front end**: not needed to prove the slice; no cloud account used.

## Commercial sketch

Buyer: universities, heritage agencies and cultural-resource-management firms. Pricing shape from the blueprint: institution licences,
project subscriptions and hosted processing credits.

## Layout

```
core/        platform kit: db + RLS, jobs, audit chain, HTTP, scenario runner, load test
ar/          world (valley, surveys, trench), engine (detectors, fusion, reconstruction), api, seed, evaluate
migrations/  forward-only SQL          web/   UI, scenario.json, demo.json (recorded run)
tests/       12 tests                  docs/  evaluation.md, performance.md, openapi.json
```
