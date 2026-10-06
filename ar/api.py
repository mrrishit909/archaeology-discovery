"""Public API (modular monolith). Blueprint services map to: raster-ingestion (register a survey raster), anomaly-detector,
geospatial-feature-service (fusion into candidate areas), excavation-record-service, artifact-catalog, knowledge-graph-service,
reconstruction-engine, provenance-service (who recorded what, when) and the research API. Not built: real LiDAR or imagery,
segmentation models, 3D tiles.

    uvicorn ar.api:app          python -m core.jobs ar.api      # the worker
"""
import datetime
import functools
import uuid
from typing import Literal

import numpy as np
from fastapi import Depends, Header, Query
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from core import audit, db, jobs
from core.app import Ctx, Problem, create_app, run

from . import engine, world

READ = {"site:read", "jobs:read"}
WORK = READ | {"surveys:write", "excavation:write", "hypotheses:write"}
PERMISSIONS = {"viewer": READ, "surveyor": WORK, "director": WORK | {"site:load", "audit:read"}}
app = create_app("archaeology-discovery", PERMISSIONS)
auth = app.state.auth
IdemKey = Header(None, alias="Idempotency-Key")
SURVEY_SEED = 1
TYPES = {"lidar": "lidar_relief", "multispectral": "crop_mark"}


def worker_ctx(job):
    return Ctx(job["tenant_id"], uuid.UUID(job["payload"]["actor_id"]), "worker", "system")


def site(c):
    s = c.execute("SELECT * FROM sites").fetchone()
    if not s:
        raise Problem(409, "no_site", "load a site first: POST /v1/site:load")
    return s, world.build(s["model_seed"])


def rasters(c, site_id):
    """Analyzed surveys as arrays, by type."""
    return {r["survey_type"]: (r["id"], np.array(r["raster"], dtype=float)) for r in c.execute("SELECT id, survey_type, raster FROM surveys WHERE site_id = %s AND analyzed", [site_id])}


def posterior(c, s, w):
    """Fuse whatever has been analyzed. -> (posterior, z maps, contributions, survey ids)"""
    ids = {r["survey_type"]: r["id"] for r in c.execute("SELECT id, survey_type FROM surveys WHERE site_id = %s AND analyzed", [s["id"]])}
    if not ids:
        raise Problem(409, "nothing_analyzed", "analyze at least one survey first: POST /v1/surveys/{id}/analyze")
    return *_fused(s["id"], tuple(sorted(ids.items()))), ids


@functools.lru_cache(maxsize=8)
def _fused(site_id, ids):
    """The rasters change only when a survey is registered or analyzed, so the fusion is computed once per set of analyzed surveys."""
    with db.tx() as c:
        s = c.execute("SELECT * FROM sites WHERE id = %s", [site_id]).fetchone()
        rs = {r["survey_type"]: np.array(r["raster"], dtype=float) for r in c.execute("SELECT survey_type, raster FROM surveys WHERE id = ANY(%s)", [[v for _, v in ids]])}
    w = world.build(s["model_seed"])
    zl = engine.lidar_anomaly(rs["lidar"]) if "lidar" in rs else np.zeros((s["ny"], s["nx"]))
    zs = engine.spectral_anomaly(rs["multispectral"], w["crops"]) if "multispectral" in rs else np.full((s["ny"], s["nx"]), np.nan)
    post, parts = engine.fuse(zl, zs)
    return post, {"lidar": zl, "multispectral": zs}, parts


def relate(c, ctx, a_type, a_id, rel, b_type, b_id, detail=None):
    c.execute("INSERT INTO relations (id, tenant_id, from_type, from_id, relation, to_type, to_id, detail) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", [uuid.uuid7(), ctx.tenant_id, a_type, a_id, rel, b_type, b_id, Jsonb(detail or {})])


def wall_cells(wl):
    xs = range(min(wl["x0"], wl["x1"]), max(wl["x0"], wl["x1"]) + 1)
    ys = range(min(wl["y0"], wl["y1"]), max(wl["y0"], wl["y1"]) + 1)
    return [(x, y) for x in xs for y in ys]


def trench_cells(u):
    """The grid cells a trench occupies: it runs east-west from (x, y) for length_m."""
    return {(u["x"] + k, u["y"]) for k in range(-int(u["length_m"]) // (2 * world.CELL_M) - 1, int(u["length_m"]) // (2 * world.CELL_M) + 2)}


# ---------------------------------------------------------------- site and raster-ingestion

class LoadIn(BaseModel):
    seed: int = Field(17, ge=0, le=10 ** 6)


@app.post("/v1/site:load", status_code=202, tags=["site"], summary="(+) Load a synthetic valley: the site, its LiDAR survey, and one trench laid out but not yet dug")
def load_site(body: LoadIn, ctx: Ctx = Depends(auth("site:load")), idem: str | None = IdemKey):
    def work(c):
        if c.execute("SELECT 1 FROM sites LIMIT 1").fetchone():
            raise Problem(409, "site_exists")
        return 202, jobs.enqueue(c, ctx, "site.load", body.model_dump())
    return run(ctx, idem, body, work)


@jobs.handler("site.load")
def load_job(c, job):
    t, w = job["tenant_id"], world.build(job["payload"]["seed"])
    sid = uuid.uuid5(t, "site")
    c.execute("INSERT INTO sites (id, tenant_id, name, country, period_range, model_seed, nx, ny, cell_m) VALUES (%s,%s,'Riverbend Valley','Invented',NULL,%s,%s,%s,%s)", [sid, t, w["seed"], world.NX, world.NY, world.CELL_M])
    dem = world.lidar(w, SURVEY_SEED)
    lid = uuid.uuid5(t, "survey-lidar")
    c.execute("INSERT INTO surveys (id, tenant_id, site_id, survey_type, captured_at, uri, crs, metadata, raster, recorded_by) VALUES (%s,%s,%s,'lidar',%s,%s,'EPSG:32630',%s,%s,%s)",
              [lid, t, sid, datetime.date(2026, 3, 14), "s3://surveys/riverbend/lidar_dtm_1m.tif", Jsonb({"product": "ground model", "resolution_m": world.CELL_M, "units": "m above datum", "noise_m": 0.04}), Jsonb(dem.tolist()), uuid.UUID(job["payload"]["actor_id"])])
    unit, _, _ = world.trench(w, SURVEY_SEED)
    uid = uuid.uuid5(t, "unit-TR1")
    c.execute("INSERT INTO excavation_units (id, tenant_id, site_id, code, x, y, length_m, width_m, orientation) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", [uid, t, sid, unit["code"], unit["x"], unit["y"], unit["length_m"], unit["width_m"], unit["orientation"]])
    relate(c, worker_ctx(job), "site", sid, "has_survey", "survey", lid)
    relate(c, worker_ctx(job), "site", sid, "has_unit", "unit", uid)
    out = {"site_id": sid, "name": "Riverbend Valley", "grid": [world.NX, world.NY], "cell_m": world.CELL_M, "hectares": world.NX * world.NY * world.CELL_M ** 2 / 10000, "surveys": [{"survey_id": lid, "type": "lidar", "captured_at": "2026-03-14"}], "trench": {"unit_id": uid, **unit},
           "dem": {"min_m": round(float(dem.min()), 1), "max_m": round(float(dem.max()), 1)}, "simulation_truth": {"what": "the generator buried an enclosure with two buildings and a road, and left four field terraces and a stream as distractions", "enclosure_cells": {"x0": w["enclosure"][0], "y0": w["enclosure"][1], "x1": w["enclosure"][0] + w["enclosure"][2], "y1": w["enclosure"][1] + w["enclosure"][3]}, "structure_cells": int(w["structure"].sum())}}
    audit.record(c, worker_ctx(job), "site.loaded", "site", sid, {"surveys": 1, "cells": world.NX * world.NY})
    return out


class SurveyIn(BaseModel):
    site_id: uuid.UUID
    survey_type: Literal["lidar", "multispectral"]
    captured_at: datetime.date
    uri: str = Field(max_length=200)
    crs: str = Field("EPSG:32630", max_length=20)
    metadata: dict = {}
    raster: list[list[float]] = Field(description=f"{world.NY} rows of {world.NX} values")


@app.post("/v1/surveys", status_code=201, tags=["surveys"], summary="Register a survey raster for the site")
def register_survey(body: SurveyIn, ctx: Ctx = Depends(auth("surveys:write")), idem: str | None = IdemKey):
    def work(c):
        s, w = site(c)
        if s["id"] != body.site_id:
            raise Problem(404, "site_not_found")
        if len(body.raster) != world.NY or any(len(r) != world.NX for r in body.raster):
            raise Problem(422, "bad_raster", f"expected {world.NY} rows of {world.NX} values")
        arr = np.array(body.raster, dtype=float)
        if not np.isfinite(arr).all() or (body.survey_type == "multispectral" and not ((arr >= 0) & (arr <= 1)).all()):
            raise Problem(422, "bad_raster", "values must be finite; a vegetation index lies between 0 and 1")
        if c.execute("SELECT 1 FROM surveys WHERE site_id = %s AND survey_type = %s", [s["id"], body.survey_type]).fetchone():
            raise Problem(409, "survey_exists", f"a {body.survey_type} survey is already registered")
        vid = uuid.uuid7()
        c.execute("INSERT INTO surveys (id, tenant_id, site_id, survey_type, captured_at, uri, crs, metadata, raster, recorded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", [vid, ctx.tenant_id, s["id"], body.survey_type, body.captured_at, body.uri, body.crs, Jsonb(body.metadata), Jsonb(arr.round(4).tolist()), ctx.actor_id])
        relate(c, ctx, "site", s["id"], "has_survey", "survey", vid)
        audit.record(c, ctx, "survey.registered", "survey", vid, {"type": body.survey_type, "uri": body.uri})
        return 201, {"survey_id": vid, "survey_type": body.survey_type, "cells": int(arr.size), "value_range": [round(float(arr.min()), 3), round(float(arr.max()), 3)], "status": "registered"}
    return run(ctx, idem, body, work)


# ---------------------------------------------------------------- anomaly-detector and fusion

@app.post("/v1/surveys/{survey_id}/analyze", tags=["surveys"], summary="Detect anomalies in one survey: microrelief ridges in LiDAR, crop marks in a vegetation index; writes them as anomalies")
def analyze_survey(survey_id: uuid.UUID, ctx: Ctx = Depends(auth("surveys:write")), idem: str | None = IdemKey):
    def work(c):
        s, w = site(c)
        sv = c.execute("SELECT * FROM surveys WHERE id = %s", [survey_id]).fetchone()
        if not sv:
            raise Problem(404, "survey_not_found")
        arr = np.array(sv["raster"], dtype=float)
        z = engine.lidar_anomaly(arr) if sv["survey_type"] == "lidar" else engine.spectral_anomaly(arr, w["crops"])
        found = engine.single_sensor_zones(z)
        c.execute("DELETE FROM anomalies WHERE survey_id = %s", [survey_id])
        for a in found:
            c.execute("INSERT INTO anomalies (id, tenant_id, survey_id, site_id, anomaly_type, score, cells, evidence, rank, model_version) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      [uuid.uuid7(), ctx.tenant_id, survey_id, s["id"], TYPES[sv["survey_type"]], a["score"], Jsonb(a["cell_list"]), Jsonb({"cells": a["cells"], "bbox": a["bbox"], "elongation": a["elongation"], "mean_z": round(float(np.mean([engine.line_filter(np.nan_to_num(z))[y, x] for x, y in a["cell_list"]])), 2)}), a["rank"], engine.VERSION])
        c.execute("UPDATE surveys SET analyzed = true WHERE id = %s", [survey_id])
        truth = engine.match(found, w["structure"])
        audit.record(c, ctx, "survey.analyzed", "survey", survey_id, {"type": sv["survey_type"], "anomalies": len(found)})
        return 200, {"survey_id": survey_id, "survey_type": sv["survey_type"], "anomaly_type": TYPES[sv["survey_type"]], "anomalies": len(found), "method": "residual against a smoothed surface in robust noise units, averaged along short lines in four directions; steep ground masked for LiDAR, non-crop ground for the index",
                     "z": [[round(float(v), 1) for v in row] for row in engine.line_filter(np.nan_to_num(z))[::2, ::2]], "items": [{k: a[k] for k in ("rank", "cells", "score", "bbox", "elongation")} for a in found[:12]],
                     "simulation_truth": {"what": "this survey alone, against the buried structure", **truth}}
    return run(ctx, idem, {}, work)


@app.get("/v1/sites/{site_id}/candidate-areas", tags=["sites"], summary="Fuse every analyzed survey into a posterior per cell; connected areas above the threshold, ranked, each with the evidence behind it")
def candidate_areas(site_id: uuid.UUID, ctx: Ctx = Depends(auth("site:read"))):
    with db.tx(ctx.tenant_id) as c:
        s, w = site(c)
        if s["id"] != site_id:
            raise Problem(404, "site_not_found")
        post, zs, parts, ids = posterior(c, s, w)
        found = engine.zones(post)
        stale = c.execute("SELECT count(*) AS n FROM anomalies WHERE anomaly_type = 'fused_zone' AND evidence->'surveys' = %s", [Jsonb(sorted(ids))]).fetchone()["n"] != len(found)
        if stale:
            c.execute("DELETE FROM anomalies WHERE anomaly_type = 'fused_zone'")
        existing = {r["rank"]: r["id"] for r in c.execute("SELECT id, rank FROM anomalies WHERE anomaly_type = 'fused_zone'")}
        items = []
        for a in found:
            cells = a["cell_list"]
            ev = {"cells": a["cells"], "bbox": a["bbox"], "elongation": a["elongation"], "mean_posterior": a["mean_posterior"], "prior": engine.PRIOR,
                  "lidar_logit": round(float(np.mean([parts["lidar_logit"][y, x] for x, y in cells])), 2), "spectral_logit": round(float(np.mean([parts["spectral_logit"][y, x] for x, y in cells])), 2), "surveys": sorted(ids)}
            zid = existing.get(a["rank"]) or uuid.uuid7()
            if stale:
                c.execute("INSERT INTO anomalies (id, tenant_id, survey_id, site_id, anomaly_type, score, cells, evidence, rank, model_version) VALUES (%s,%s,NULL,%s,'fused_zone',%s,%s,%s,%s,%s)", [zid, ctx.tenant_id, s["id"], a["score"], Jsonb(cells), Jsonb(ev), a["rank"], engine.VERSION])
                for sv in ids.values():
                    relate(c, ctx, "zone", zid, "supported_by", "survey", sv)
            items.append({"zone_id": zid, "rank": a["rank"], "score": a["score"], **ev, "cells_list": cells})
        truth = engine.match(found, w["structure"])
        single = {k: engine.match(engine.single_sensor_zones(z), w["structure"]) for k, z in zs.items() if k in ids}
    return jsonable_encoder({"site_id": site_id, "surveys_fused": list(ids), "threshold": engine.ZONE_T, "prior": engine.PRIOR, "zones": items, "posterior": [[round(float(v), 2) for v in row] for row in post[::2, ::2]],
                             "how": "per cell, prior odds of masonry times each survey's likelihood ratio (a Gaussian shifted by one noise unit, so weak signals add a little and strong ones a lot); zones are connected cells above the threshold",
                             "simulation_truth": {"what": "zones against the buried structure, within one cell", "fused": truth, "single_survey": single}})


# ---------------------------------------------------------------- excavation-record-service and artifact-catalog

class ContextIn(BaseModel):
    context_no: str = Field(pattern=r"^\d{3,5}$")
    stratigraphic_type: Literal["deposit", "cut", "structure", "fill"]
    description: str = Field(min_length=3, max_length=300)
    depth_m: float = Field(ge=0, le=5)
    period: str | None = None


class ArtifactIn(BaseModel):
    context_no: str
    category: str = Field(max_length=30)
    material: str = Field(max_length=30)
    description: str = Field(min_length=3, max_length=300)
    date_from: int = Field(ge=-3000, le=2026)
    date_to: int = Field(ge=-3000, le=2026)
    x_m: float = Field(ge=0, le=50)
    y_m: float = Field(ge=0, le=10)


class ExcavationIn(BaseModel):
    unit_code: str
    contexts: list[ContextIn] = Field(min_length=1, max_length=50)
    artifacts: list[ArtifactIn] = Field([], max_length=200)


@app.post("/v1/excavation/contexts", status_code=201, tags=["excavation"], summary="Record a trench's contexts and finds, with who recorded them and when; links them to the candidate zones they sit in")
def excavation(body: ExcavationIn, ctx: Ctx = Depends(auth("excavation:write")), idem: str | None = IdemKey):
    def work(c):
        s, w = site(c)
        u = c.execute("SELECT * FROM excavation_units WHERE code = %s", [body.unit_code]).fetchone()
        if not u:
            raise Problem(404, "unit_not_found")
        nos = {x.context_no for x in body.contexts}
        if any(a.context_no not in nos for a in body.artifacts):
            raise Problem(422, "unknown_context", "every find must belong to a context in this record")
        if any(a.date_from > a.date_to for a in body.artifacts):
            raise Problem(422, "bad_dating", "date_from must not be after date_to")
        if any(x.stratigraphic_type == "structure" and x.period is None for x in body.contexts):
            raise Problem(422, "period_required", "a structure context needs a period")
        ids = {}
        for x in body.contexts:
            cid = ids[x.context_no] = uuid.uuid5(ctx.tenant_id, f"ctx-{u['code']}-{x.context_no}")
            c.execute("""INSERT INTO contexts (id, tenant_id, unit_id, context_no, stratigraphic_type, period, notes, depth_m, recorded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (unit_id, context_no) DO UPDATE SET stratigraphic_type = EXCLUDED.stratigraphic_type, period = EXCLUDED.period, notes = EXCLUDED.notes, depth_m = EXCLUDED.depth_m""", [cid, ctx.tenant_id, u["id"], x.context_no, x.stratigraphic_type, x.period, x.description, x.depth_m, ctx.actor_id])
            relate(c, ctx, "unit", u["id"], "has_context", "context", cid)
        seq = sorted(body.contexts, key=lambda x: x.depth_m)
        for above, below in zip(seq, seq[1:]):
            relate(c, ctx, "context", ids[above.context_no], "above", "context", ids[below.context_no])
        c.execute("DELETE FROM artifacts WHERE context_id = ANY(%s)", [list(ids.values())])
        for a in body.artifacts:
            aid = uuid.uuid7()
            c.execute("INSERT INTO artifacts (id, tenant_id, context_id, category, material, description, dating, x_m, y_m, recorded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", [aid, ctx.tenant_id, ids[a.context_no], a.category, a.material, a.description, Jsonb({"from": a.date_from, "to": a.date_to, "basis": "typology"}), a.x_m, a.y_m, ctx.actor_id])
            relate(c, ctx, "context", ids[a.context_no], "contains", "artifact", aid)
        # which candidate zones the trench cuts, and the terminus post quem each context's finds give
        cells = trench_cells(u)
        zones_hit = [z for z in c.execute("SELECT id, rank FROM anomalies WHERE anomaly_type = 'fused_zone'") if any(tuple(xy) in cells for xy in c.execute("SELECT cells FROM anomalies WHERE id = %s", [z["id"]]).fetchone()["cells"])]
        for z in zones_hit:
            relate(c, ctx, "unit", u["id"], "cuts", "zone", z["id"])
        tpq = {}
        for a in body.artifacts:
            tpq[a.context_no] = max(tpq.get(a.context_no, -9999), a.date_from)
        audit.record(c, ctx, "excavation.recorded", "unit", u["id"], {"contexts": len(body.contexts), "artifacts": len(body.artifacts)})
        return 201, {"unit": u["code"], "contexts": len(body.contexts), "artifacts": len(body.artifacts), "zones_cut": [z["rank"] for z in zones_hit], "sequence": [x.context_no for x in seq], "terminus_post_quem": tpq,
                     "structures": [x.context_no for x in body.contexts if x.stratigraphic_type == "structure"], "recorded_by": ctx.actor_name, "recorded_at": datetime.datetime.now(datetime.UTC)}
    return run(ctx, idem, body, work)


# ---------------------------------------------------------------- reconstruction-engine

class HypothesisIn(BaseModel):
    label: Literal["enclosure", "fields"]


@app.post("/v1/hypotheses", status_code=201, tags=["hypotheses"], summary="A reconstruction under stated assumptions, with a confidence; if a trench has cut a reconstructed wall, the confidence is updated by what it found")
def hypothesis(body: HypothesisIn, ctx: Ctx = Depends(auth("hypotheses:write")), idem: str | None = IdemKey):
    def work(c):
        s, w = site(c)
        post, zs, parts, ids = posterior(c, s, w)
        rec = engine.reconstruct(post, body.label)
        if not rec["walls"]:
            raise Problem(409, "nothing_to_reconstruct", "no wall segments found in the evidence")
        units = c.execute("SELECT * FROM excavation_units").fetchall()
        structures = {u["id"]: c.execute("SELECT context_no, notes, period FROM contexts WHERE unit_id = %s AND stratigraphic_type = 'structure'", [u["id"]]).fetchall() for u in units}
        confirmed, contradicted = 0, 0
        for wl in rec["walls"]:
            hits = [u for u in units if trench_cells(u) & set(wall_cells(wl))]
            wl["trenches"] = [u["code"] for u in hits]
            wl["excavated"] = "wall found" if any(structures[u["id"]] for u in hits) else ("no wall found" if hits else "not excavated")
            confirmed += wl["excavated"] == "wall found"
            contradicted += wl["excavated"] == "no wall found"
        after = rec["confidence"]
        if body.label == "enclosure":
            after = min(0.95, after + 0.35) if confirmed else (after * 0.5 if contradicted else after)      # a mortared wall where a wall was predicted is strong evidence
        else:
            after = after * 0.4 if confirmed else after                                   # a 0.9 m mortared wall is not a field boundary
        hid = uuid.uuid7()
        c.execute("INSERT INTO hypotheses (id, tenant_id, site_id, label, confidence, assumptions, model_uri, created_by, walls, confidence_after_excavation) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                  [hid, ctx.tenant_id, s["id"], body.label, rec["confidence"], Jsonb(rec["assumptions"]), f"inline://hypotheses/{hid}/walls", ctx.actor_id, Jsonb(rec["walls"]), after])
        relate(c, ctx, "site", s["id"], "has_hypothesis", "hypothesis", hid)
        for u in units:
            if any(trench_cells(u) & set(wall_cells(wl)) for wl in rec["walls"]):
                relate(c, ctx, "hypothesis", hid, "tested_by", "unit", u["id"])
        audit.record(c, ctx, "hypothesis.created", "hypothesis", hid, {"label": body.label, "confidence": rec["confidence"], "after_excavation": round(after, 3)})
        return 201, {"hypothesis_id": hid, "label": body.label, "confidence_from_surveys": rec["confidence"], "confidence_after_excavation": round(after, 3), "walls_confirmed_by_excavation": confirmed, "walls_contradicted": contradicted, "assumptions": rec["assumptions"], "segments_used": rec["segments_used"],
                     "walls": [{"index": k, **wl} for k, wl in enumerate(rec["walls"])], "confidence_rule": "surveys: mean posterior of the walls weighted by how much of each was seen (the enclosure pays 15% for closing a circuit; a field system pays for lines that run across it); excavation: a wall found where one was predicted raises the enclosure sharply and lowers the field reading to 40%"}
    return run(ctx, idem, body, work)


@app.get("/v1/hypotheses/{hypothesis_id}/evidence", tags=["hypotheses"], summary="One reconstructed wall's evidence chain: the cells, each survey's contribution, the posterior, the zones, and any trench and finds across it")
def evidence(hypothesis_id: uuid.UUID, wall: int = Query(0, ge=0), ctx: Ctx = Depends(auth("site:read"))):
    with db.tx(ctx.tenant_id) as c:
        s, w = site(c)
        h = c.execute("SELECT * FROM hypotheses WHERE id = %s", [hypothesis_id]).fetchone()
        if not h:
            raise Problem(404, "hypothesis_not_found")
        if wall >= len(h["walls"]):
            raise Problem(404, "wall_not_found", f"this hypothesis has {len(h['walls'])} walls")
        wl = h["walls"][wall]
        post, zs, parts, ids = posterior(c, s, w)
        cells = wall_cells(wl)
        zone_rows = [z for z in c.execute("SELECT id, rank, score, cells FROM anomalies WHERE anomaly_type = 'fused_zone'") if any(tuple(xy) in set(cells) for xy in z["cells"])]
        units = [u for u in c.execute("SELECT * FROM excavation_units") if trench_cells(u) & set(cells)]
        contexts = [dict(x) for u in units for x in c.execute("SELECT context_no, stratigraphic_type, period, notes, depth_m, recorded_at FROM contexts WHERE unit_id = %s ORDER BY depth_m", [u["id"]])]
        finds = [dict(a) for u in units for a in c.execute("SELECT a.category, a.material, a.description, a.dating, cx.context_no FROM artifacts a JOIN contexts cx ON cx.id = a.context_id WHERE cx.unit_id = %s", [u["id"]])]
    xs, ys = zip(*cells)
    xs, ys = np.array(xs), np.array(ys)
    per_cell = post[ys, xs]
    tpq = max((a["dating"]["from"] for a in finds if a["context_no"] in {x["context_no"] for x in contexts if x["stratigraphic_type"] in ("structure", "cut")}), default=None)
    return jsonable_encoder({"hypothesis_id": hypothesis_id, "label": h["label"], "wall": {"index": wall, **wl}, "cells": len(cells), "posterior": {"mean": round(float(per_cell.mean()), 3), "min": round(float(per_cell.min()), 3), "max": round(float(per_cell.max()), 3), "share_above_threshold": round(float((per_cell > engine.SEG_T).mean()), 2)},
                             "contributions": {"prior_logit": round(float(parts["prior_logit"]), 2), "lidar_logit_mean": round(float(parts["lidar_logit"][ys, xs].mean()), 2), "spectral_logit_mean": round(float(parts["spectral_logit"][ys, xs].mean()), 2), "lidar_z_mean": round(float(engine.line_filter(zs["lidar"])[ys, xs].mean()), 2), "spectral_z_mean": round(float(engine.line_filter(np.nan_to_num(zs["multispectral"]))[ys, xs].mean()), 2), "spectral_cells_under_crop": int(np.sum(~np.isnan(zs["multispectral"][ys, xs])))},
                             "zones": [{"zone_id": z["id"], "rank": z["rank"], "score": float(z["score"])} for z in zone_rows], "trenches": [u["code"] for u in units], "contexts": contexts, "finds": finds, "terminus_post_quem": tpq,
                             "uncertainty": "inferred: no survey evidence on most of this line; it is drawn because the hypothesis closes the circuit" if wl["inferred"] else "seen in the surveys" + (", confirmed in the trench" if wl.get("excavated") == "wall found" else ""),
                             "simulation_truth": {"what": "share of this wall's cells that really hold buried masonry (within one cell)", "share": round(float(np.mean([bool(np.any(w["structure"][max(0, y - 1):y + 2, max(0, x - 1):x + 2])) for x, y in cells])), 2)}})


@app.get("/v1/graph", tags=["knowledge graph"], summary="(+) The site's knowledge graph: node counts by type and every edge")
def graph(ctx: Ctx = Depends(auth("site:read"))):
    with db.tx(ctx.tenant_id) as c:
        site(c)
        edges = c.execute("SELECT from_type, from_id, relation, to_type, to_id FROM relations ORDER BY from_type, relation").fetchall()
    nodes = {}
    for e in edges:
        for k in ("from", "to"):
            nodes.setdefault(e[k + "_type"], set()).add(str(e[k + "_id"]))
    return jsonable_encoder({"nodes": {k: len(v) for k, v in sorted(nodes.items())}, "edges": len(edges), "relations": {r: sum(e["relation"] == r for e in edges) for r in sorted({e["relation"] for e in edges})}, "items": edges})


@app.get("/v1/tiles/3d/{site_id}", tags=["hypotheses"], summary="(+ simplified) Every hypothesis's walls as boxes in metres, for a viewer to draw; not a 3D Tiles set")
def tiles(site_id: uuid.UUID, ctx: Ctx = Depends(auth("site:read"))):
    with db.tx(ctx.tenant_id) as c:
        s, w = site(c)
        if s["id"] != site_id:
            raise Problem(404, "site_not_found")
        hs = c.execute("SELECT id, label, confidence_after_excavation, walls FROM hypotheses ORDER BY created_at").fetchall()
    return jsonable_encoder({"site_id": site_id, "units": "metres, origin at the grid's north-west corner, y south", "hypotheses": [{"hypothesis_id": h["id"], "label": h["label"], "confidence": h["confidence_after_excavation"],
                             "boxes": [{"name": wl["name"], "x": min(wl["x0"], wl["x1"]) * world.CELL_M, "y": min(wl["y0"], wl["y1"]) * world.CELL_M, "length_m": wl["length_m"], "width_m": 1.0 if wl["height_m"] > 1 else 0.6, "height_m": wl["height_m"], "opacity": round(0.3 + 0.7 * wl["mean_posterior"] * wl["share_seen"], 2), "inferred": wl["inferred"]} for wl in h["walls"]]} for h in hs]})
