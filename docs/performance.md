# Performance

Docker stack (one uvicorn process, one worker, Postgres 16) after the demo: 2 surveys of 9,600 cells, 39 anomalies, 2 hypotheses.
Reproduce with `make demo`, then `make load-test`.

## Reads: candidate areas, the graph, the 3D boxes, in rotation, closed loop, 10 s per level

| Concurrency | Requests | Throughput | p50 | p95 | p99 | Errors |
|---|---|---|---|---|---|---|
| 1 | 2042 | 204.2 req/s | 3.0 ms | 9.6 ms | 10.5 ms | 0.00% |
| 8 | 1855 | 184.6 req/s | 19.8 ms | 96.6 ms | 102.0 ms | 0.00% |
| 32 | 1476 | 144.9 req/s | 154.4 ms | 270.7 ms | 293.1 ms | 0.00% |

Target from the blueprint: p95 under 500 ms for reads: met. The fusion is computed once per set of analyzed surveys and cached;
before that, a first version recomputed it and rewrote the zone rows on every read, and the load test found 16,000 stray graph
edges after ten seconds.

## Compute (in-process, one core)

| Work | Time |
|---|---|
| Generate the valley and both surveys | 0.05 s |
| Detect anomalies in one survey (9,600 cells, four line directions) | about 20 ms |
| Fuse and extract zones | about 30 ms |
| Reconstruct both readings | about 50 ms |
| Evaluation: twelve valleys | about 5 s |

Not measured: rasters at real resolution. A 1 m LiDAR tile of this valley would be 100 times the cells; the methods are linear in
cells but the fit and the zone extraction would need tiling.
