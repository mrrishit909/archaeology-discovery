"""Integration, end-to-end and security tests against a real Postgres."""
import uuid

import pytest

from core import db, jobs, scenario
from ar import world

from .conftest import bearer

DIRECTOR, SURVEYOR, VIEWER, OTHER = bearer("dig", "director"), bearer("dig", "surveyor"), bearer("dig", "viewer"), bearer("other", "director")
ZERO = "00000000-0000-0000-0000-000000000000"


def test_nothing_works_before_a_site_is_loaded(client):
    assert client.get(f"/v1/sites/{ZERO}/candidate-areas", headers=VIEWER).json()["code"] == "no_site" and client.post("/v1/hypotheses", headers=SURVEYOR, json={"label": "enclosure"}).json()["code"] == "no_site"


@pytest.fixture(scope="module")
def demo(client):
    results, _ = scenario.run(client, drain=jobs.drain)
    return results


def one(sql, params=(), tenant=None):
    with db.tx(tenant) as c:
        return c.execute(sql, params).fetchone()


def test_demo_journey(demo):
    load = demo["load"]["result"]
    truth = load["simulation_truth"]["enclosure_cells"]
    assert load["grid"] == [120, 80] and demo["ms"]["cells"] == 9600 and one("SELECT count(*) AS n FROM surveys")["n"] == 2
    a1, a2 = demo["an1"]["simulation_truth"], demo["an2"]["simulation_truth"]
    z = demo["zones"]
    assert z["surveys_fused"] == ["lidar", "multispectral"] and z["simulation_truth"]["fused"]["false_zones"] <= 2 and z["simulation_truth"]["fused"]["structure_covered"] > 0.5 and a1["false_zones"] > z["simulation_truth"]["fused"]["false_zones"]
    assert len(z["zones"]) == one("SELECT count(*) AS n FROM anomalies WHERE anomaly_type = 'fused_zone'")["n"] and z["zones"][0]["rank"] == 1
    e = demo["exc"]
    assert e["contexts"] == 6 and e["artifacts"] == 7 and e["structures"] == ["1003"] and e["terminus_post_quem"]["1004"] == 120 and one("SELECT count(*) AS n FROM relations WHERE relation = 'above'")["n"] == 5
    h1, h2 = demo["h1"], demo["h2"]
    assert h1["label"] == "enclosure" and h1["walls_confirmed_by_excavation"] == 1 and h1["confidence_after_excavation"] > h1["confidence_from_surveys"] and h2["confidence_after_excavation"] < h2["confidence_from_surveys"]
    outer = [w for w in h1["walls"] if w["name"].endswith("wall") and "building" not in w["name"]]
    assert {(w["x0"], w["y0"]) for w in outer} >= {(truth["x0"], truth["y0"]), (truth["x1"], truth["y0"])}
    ev1, ev0 = demo["ev1"], demo["ev0"]
    assert ev1["wall"]["name"] == "east wall" and ev1["trenches"] == ["TR1"] and ev1["terminus_post_quem"] == 120 and ev1["simulation_truth"]["share"] > 0.8 and len(ev1["finds"]) == 7
    assert ev0["wall"]["inferred"] and ev0["trenches"] == [] and "inferred" in ev0["uncertainty"]
    g = demo["graph"]
    assert g["nodes"]["artifact"] == 7 and g["nodes"]["hypothesis"] == 2 and g["relations"]["tested_by"] >= 1
    assert len(demo["tiles"]["hypotheses"]) == 2 and demo["audit"]["chain_valid"] and {"site.loaded", "survey.registered", "survey.analyzed", "excavation.recorded", "hypothesis.created"} <= {x["action"] for x in demo["audit"]["events"]}


def test_survey_validation(client, demo, seeded):
    sid = str(uuid.uuid5(seeded["dig"], "site"))
    post = lambda **kw: client.post("/v1/surveys", headers=SURVEYOR, json={"site_id": sid, "survey_type": "multispectral", "captured_at": "2026-07-01", "uri": "s3://x", "raster": [[0.5] * world.NX for _ in range(world.NY)], **kw})     # noqa: E731
    assert post(raster=[[0.5] * 10]).json()["code"] == "bad_raster" and post(raster=[[1.5] * world.NX for _ in range(world.NY)]).json()["code"] == "bad_raster" and post().json()["code"] == "survey_exists"
    assert post(site_id=ZERO).json()["code"] == "site_not_found" and post(survey_type="magnetometry").status_code == 422
    assert client.post(f"/v1/surveys/{ZERO}/analyze", headers=SURVEYOR).status_code == 404


def test_excavation_validation(client, demo):
    base = {"unit_code": "TR1", "contexts": [{"context_no": "2001", "stratigraphic_type": "deposit", "description": "topsoil", "depth_m": 0}], "artifacts": []}
    assert client.post("/v1/excavation/contexts", headers=SURVEYOR, json={**base, "unit_code": "TR9"}).json()["code"] == "unit_not_found"
    assert client.post("/v1/excavation/contexts", headers=SURVEYOR, json={**base, "artifacts": [{"context_no": "9999", "category": "pot", "material": "ceramic", "description": "sherd", "date_from": 100, "date_to": 200, "x_m": 1, "y_m": 1}]}).json()["code"] == "unknown_context"
    assert client.post("/v1/excavation/contexts", headers=SURVEYOR, json={**base, "artifacts": [{"context_no": "2001", "category": "pot", "material": "ceramic", "description": "sherd", "date_from": 300, "date_to": 200, "x_m": 1, "y_m": 1}]}).json()["code"] == "bad_dating"
    assert client.post("/v1/excavation/contexts", headers=SURVEYOR, json={**base, "contexts": [{"context_no": "2002", "stratigraphic_type": "structure", "description": "wall", "depth_m": 0.5}]}).json()["code"] == "period_required"


def test_hypothesis_and_evidence(client, demo):
    hid = demo["h1"]["hypothesis_id"]
    assert client.get(f"/v1/hypotheses/{hid}/evidence?wall=99", headers=VIEWER).json()["code"] == "wall_not_found" and client.get(f"/v1/hypotheses/{ZERO}/evidence", headers=VIEWER).status_code == 404
    e = client.get(f"/v1/hypotheses/{hid}/evidence?wall=2", headers=VIEWER).json()
    assert e["wall"]["name"] == "south wall" and e["contributions"]["prior_logit"] < 0 and 0 <= e["posterior"]["mean"] <= 1
    assert client.post("/v1/hypotheses", headers=SURVEYOR, json={"label": "villa"}).status_code == 422


def test_roles(client, demo, seeded):
    sid = str(uuid.uuid5(seeded["dig"], "site"))
    assert client.get("/v1/graph").status_code == 401 and client.get("/v1/graph", headers={"Authorization": "Bearer nope"}).status_code == 401
    for path, payload in (("/v1/surveys", {}), ("/v1/excavation/contexts", {}), ("/v1/hypotheses", {"label": "fields"})):
        assert client.post(path, headers=VIEWER, json=payload).status_code == 403, path
    assert client.post("/v1/site:load", headers=SURVEYOR, json={}).status_code == 403 and client.get("/v1/audit", headers=SURVEYOR).status_code == 403 and client.get("/v1/audit", headers=DIRECTOR).status_code == 200
    assert client.get(f"/v1/sites/{sid}/candidate-areas", headers=VIEWER).status_code == 200


def test_another_project_sees_nothing(client, demo, seeded):
    sid = str(uuid.uuid5(seeded["dig"], "site"))
    assert client.get(f"/v1/sites/{sid}/candidate-areas", headers=OTHER).json()["code"] == "no_site" and client.get("/v1/graph", headers=OTHER).json()["code"] == "no_site"
    for table in ("sites", "surveys", "anomalies", "excavation_units", "contexts", "artifacts", "hypotheses", "relations"):
        assert one(f"SELECT count(*) AS n FROM {table}", tenant=seeded["other"])["n"] == 0 < one(f"SELECT count(*) AS n FROM {table}", tenant=seeded["dig"])["n"], table
    with pytest.raises(Exception, match="row-level security"), db.tx(seeded["other"]) as c:
        c.execute("INSERT INTO sites (id, tenant_id, name, country, model_seed, nx, ny, cell_m) VALUES (%s,%s,'x','y',1,1,1,1)", [uuid.uuid4(), seeded["dig"]])


def test_idempotent_writes(client, demo):
    again = client.post("/v1/hypotheses", headers={**SURVEYOR, "Idempotency-Key": "demo-1:h1"}, json={"label": "enclosure"})
    assert again.status_code == 201 and again.headers["Idempotent-Replay"] == "true" and again.json()["hypothesis_id"] == demo["h1"]["hypothesis_id"]
    assert client.post("/v1/hypotheses", headers={**SURVEYOR, "Idempotency-Key": "demo-1:h1"}, json={"label": "fields"}).json()["code"] == "idempotency_key_reused"
    assert client.post("/v1/site:load", headers=DIRECTOR, json={"seed": 17}).json()["code"] == "site_exists"
