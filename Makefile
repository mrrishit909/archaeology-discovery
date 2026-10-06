export DATABASE_URL ?= postgresql://app:app-dev-only@127.0.0.1:55216/app
PY = ./venv/bin/python
BASE = http://127.0.0.1:8216

bootstrap:      ## local virtualenv + database container
	python3 -m venv venv && ./venv/bin/pip install -q -r requirements-dev.txt
	docker compose up -d db
seed:           ## migrate and load the synthetic world (no-op if already seeded)
	$(PY) -m ar.seed --if-empty
dev:            ## API with reload on :8216, jobs run by a local worker
	($(PY) -m core.jobs ar.api &) && $(PY) -m uvicorn ar.api:app --reload --port 8216
test:
	$(PY) -m pytest --cov=ar --cov=core --cov-report=term-missing
demo:           ## the full stack in Docker, then the demo scenario against it
	docker compose up --build -d --wait && $(PY) -m core.scenario $(BASE)
load-test:      ## run `make demo` first
	$(PY) -m core.loadtest $(BASE) dig-viewer-demo 32 10 "GET /v1/sites/289057d3-d8f6-54f6-bf2d-eb4154c9256f/candidate-areas" "GET /v1/graph" "GET /v1/tiles/3d/289057d3-d8f6-54f6-bf2d-eb4154c9256f" 
reset:          ## drop all data (volume included)
	docker compose down -v
.PHONY: bootstrap seed dev test demo load-test reset
