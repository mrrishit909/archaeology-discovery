-- Domain model. Names follow the blueprint's schema; additions are marked (+). Grid cells (10 m) stand in for PostGIS geometry.

CREATE TABLE sites (id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants UNIQUE, name text NOT NULL, country text NOT NULL, period_range daterange, model_seed int NOT NULL, nx int NOT NULL, ny int NOT NULL, cell_m int NOT NULL);
SELECT enable_tenant_rls('sites');

CREATE TABLE surveys (id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants, site_id uuid NOT NULL REFERENCES sites ON DELETE CASCADE, survey_type text NOT NULL, captured_at date NOT NULL, uri text NOT NULL, crs text NOT NULL, metadata jsonb NOT NULL,
  raster jsonb NOT NULL, analyzed boolean NOT NULL DEFAULT false, recorded_by uuid NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now());   -- (+) the raster itself, provenance
SELECT enable_tenant_rls('surveys');

CREATE TABLE anomalies (id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants, survey_id uuid REFERENCES surveys ON DELETE CASCADE, site_id uuid NOT NULL REFERENCES sites ON DELETE CASCADE, anomaly_type text NOT NULL, score numeric NOT NULL, cells jsonb NOT NULL,
  evidence jsonb NOT NULL, rank int, model_version text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());   -- (+) cells instead of geom; fused zones have no single survey
SELECT enable_tenant_rls('anomalies');

CREATE TABLE excavation_units (id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants, site_id uuid NOT NULL REFERENCES sites ON DELETE CASCADE, code text NOT NULL, x int NOT NULL, y int NOT NULL, length_m numeric NOT NULL, width_m numeric NOT NULL, orientation text NOT NULL,
  UNIQUE (site_id, code));
SELECT enable_tenant_rls('excavation_units');

CREATE TABLE contexts (id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants, unit_id uuid NOT NULL REFERENCES excavation_units ON DELETE CASCADE, context_no text NOT NULL, stratigraphic_type text NOT NULL, period text, notes text NOT NULL, depth_m numeric NOT NULL,
  recorded_by uuid NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now(), UNIQUE (unit_id, context_no));   -- (+) depth, provenance
SELECT enable_tenant_rls('contexts');

CREATE TABLE artifacts (id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants, context_id uuid NOT NULL REFERENCES contexts ON DELETE CASCADE, category text NOT NULL, material text NOT NULL, description text NOT NULL, dating jsonb NOT NULL, media_uri text,
  x_m numeric NOT NULL, y_m numeric NOT NULL, recorded_by uuid NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now());   -- (+) position in the trench, provenance
SELECT enable_tenant_rls('artifacts');

CREATE TABLE hypotheses (id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants, site_id uuid NOT NULL REFERENCES sites ON DELETE CASCADE, label text NOT NULL, confidence numeric NOT NULL, assumptions jsonb NOT NULL, model_uri text NOT NULL, created_by uuid NOT NULL,
  walls jsonb NOT NULL, confidence_after_excavation numeric, created_at timestamptz NOT NULL DEFAULT now());   -- (+) the reconstruction itself, the updated confidence
SELECT enable_tenant_rls('hypotheses');

CREATE TABLE relations (id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants, from_type text NOT NULL, from_id uuid NOT NULL, relation text NOT NULL, to_type text NOT NULL, to_id uuid NOT NULL, detail jsonb NOT NULL DEFAULT '{}',
  UNIQUE (from_id, relation, to_id));   -- (+) the knowledge graph's edges
SELECT enable_tenant_rls('relations');
