CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS documents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  sha256 text NOT NULL UNIQUE, filename text NOT NULL, page_count int NOT NULL,
  status text NOT NULL DEFAULT 'processing',  -- processing | ready | ready_with_warnings | failed
  company text, title text, doc_type text, fiscal_year int, period_end date, entities jsonb NOT NULL DEFAULT '[]',
  pipeline_version text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz);

CREATE TABLE IF NOT EXISTS pages (
  document_id uuid REFERENCES documents ON DELETE CASCADE, page_no int,
  width real, height real, kind text, label text, ocr_confidence real, text text NOT NULL DEFAULT '',
  PRIMARY KEY (document_id, page_no));

CREATE TABLE IF NOT EXISTS regions (
  id bigserial PRIMARY KEY, document_id uuid REFERENCES documents ON DELETE CASCADE, page_no int NOT NULL, seq int NOT NULL,
  kind text NOT NULL, bbox real[] NOT NULL, text text NOT NULL DEFAULT '', method text NOT NULL);
CREATE INDEX IF NOT EXISTS regions_doc ON regions (document_id, page_no, seq);

CREATE TABLE IF NOT EXISTS logical_tables (
  id bigserial PRIMARY KEY, document_id uuid REFERENCES documents ON DELETE CASCADE, title text NOT NULL DEFAULT '',
  scale numeric, units_note text, first_page int, last_page int, n_rows int, n_cols int, headers jsonb NOT NULL DEFAULT '[]');
CREATE INDEX IF NOT EXISTS tables_doc ON logical_tables (document_id);

-- One piece of a table on one page. grid is the raw extraction: rows of {t: text, b: bbox, h: is header}.
CREATE TABLE IF NOT EXISTS table_fragments (
  id bigserial PRIMARY KEY, document_id uuid REFERENCES documents ON DELETE CASCADE, page_no int NOT NULL, seq int NOT NULL,
  table_id bigint REFERENCES logical_tables ON DELETE SET NULL, bbox real[] NOT NULL, context text NOT NULL DEFAULT '', grid jsonb NOT NULL);
CREATE INDEX IF NOT EXISTS fragments_doc ON table_fragments (document_id, page_no, seq);
CREATE INDEX IF NOT EXISTS fragments_table ON table_fragments (table_id);

-- Every number in every table, tied to the cell it came from.
CREATE TABLE IF NOT EXISTS facts (
  id bigserial PRIMARY KEY, document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
  table_id bigint NOT NULL REFERENCES logical_tables ON DELETE CASCADE, fragment_id bigint NOT NULL REFERENCES table_fragments ON DELETE CASCADE,
  page_no int NOT NULL, row_no int NOT NULL, col_no int NOT NULL, label text NOT NULL, section text NOT NULL DEFAULT '', metric text,
  col_label text NOT NULL, fiscal_year int, quarterly boolean NOT NULL DEFAULT false,
  value numeric NOT NULL, unit text NOT NULL, scale numeric NOT NULL, raw text NOT NULL, bbox real[] NOT NULL);
CREATE INDEX IF NOT EXISTS facts_doc ON facts (document_id, metric, fiscal_year);
CREATE INDEX IF NOT EXISTS facts_label ON facts USING gin (label gin_trgm_ops);
CREATE INDEX IF NOT EXISTS facts_words ON facts USING gin ((section || ' ' || label) gin_trgm_ops);  -- the same expression as in fact_rows, or it is not used
CREATE INDEX IF NOT EXISTS facts_metric ON facts (metric) WHERE metric IS NOT NULL;
CREATE INDEX IF NOT EXISTS facts_name ON facts (left(lower(regexp_replace(label, '\s*\(\d\)$', '')), 200)) WHERE metric IS NULL;  -- the same expression as in labels_in

CREATE TABLE IF NOT EXISTS chunks (
  id bigserial PRIMARY KEY, document_id uuid REFERENCES documents ON DELETE CASCADE, unit int NOT NULL, page_no int NOT NULL,
  kind text NOT NULL, heading text NOT NULL DEFAULT '', text text NOT NULL, spans jsonb NOT NULL,  -- [{page, bbox, text}]
  embedding vector(384), tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', heading || ' ' || text)) STORED);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks (document_id, unit);
CREATE INDEX IF NOT EXISTS chunks_tsv ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_vec ON chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS issues (
  id bigserial PRIMARY KEY, document_id uuid REFERENCES documents ON DELETE CASCADE, stage text NOT NULL, page_no int,
  type text NOT NULL, severity text NOT NULL DEFAULT 'warning', message text NOT NULL, bbox real[]);
CREATE INDEX IF NOT EXISTS issues_doc ON issues (document_id, page_no);

-- The checkpoint: one row per stage and unit.
CREATE TABLE IF NOT EXISTS tasks (
  id bigserial PRIMARY KEY, document_id uuid REFERENCES documents ON DELETE CASCADE, stage text NOT NULL, unit int NOT NULL,
  status text NOT NULL DEFAULT 'pending',  -- pending | running | done | failed
  attempts int NOT NULL DEFAULT 0, crashes int NOT NULL DEFAULT 0, next_run_at timestamptz NOT NULL DEFAULT now(),
  lease_token uuid, lease_until timestamptz, waiting_for text, error text, started_at timestamptz, finished_at timestamptz, ms int,
  UNIQUE (document_id, stage, unit));
CREATE INDEX IF NOT EXISTS tasks_ready ON tasks (next_run_at, id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS tasks_running ON tasks (lease_until) WHERE status = 'running';

CREATE TABLE IF NOT EXISTS task_attempts (
  id bigserial PRIMARY KEY, task_id bigint REFERENCES tasks ON DELETE CASCADE, document_id uuid, stage text, unit int,
  outcome text NOT NULL, error text, ms int, at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS attempts_doc ON task_attempts (document_id);

CREATE TABLE IF NOT EXISTS queries (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), question text NOT NULL, document_ids uuid[] NOT NULL, status text NOT NULL DEFAULT 'running',
  outcome text, plan jsonb, evidence jsonb, created_at timestamptz NOT NULL DEFAULT now(), ms int, error text);
CREATE TABLE IF NOT EXISTS query_events (
  query_id uuid REFERENCES queries ON DELETE CASCADE, seq int, event jsonb NOT NULL, PRIMARY KEY (query_id, seq));

CREATE TABLE IF NOT EXISTS llm_calls (
  id bigserial PRIMARY KEY, document_id uuid REFERENCES documents ON DELETE SET NULL, query_id uuid REFERENCES queries ON DELETE SET NULL,
  model text NOT NULL, purpose text NOT NULL, tokens_in int NOT NULL DEFAULT 0, tokens_out int NOT NULL DEFAULT 0, ms int NOT NULL DEFAULT 0,
  outcome text NOT NULL, error text, at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS calls_doc ON llm_calls (document_id);
CREATE INDEX IF NOT EXISTS calls_query ON llm_calls (query_id);
CREATE INDEX IF NOT EXISTS calls_at ON llm_calls (model, at);
CREATE TABLE IF NOT EXISTS llm_cache (key text PRIMARY KEY, response text NOT NULL, at timestamptz NOT NULL DEFAULT now());
-- Shared by every worker and the API. A row is a reservation made before a call.
CREATE TABLE IF NOT EXISTS llm_reservations (
  id bigserial PRIMARY KEY, model text NOT NULL, tokens int NOT NULL, at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS reservations_at ON llm_reservations (model, at);
CREATE TABLE IF NOT EXISTS llm_blocks (model text PRIMARY KEY, until timestamptz NOT NULL, reason text);

CREATE TABLE IF NOT EXISTS users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL, email text NOT NULL UNIQUE,  -- stored in lower case
  password_hash text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS sessions (
  token_hash text PRIMARY KEY, user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE, expires_at timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS login_failures (email text NOT NULL, at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS failures_email ON login_failures (email, at);
-- Questions belong to the person who asked. Those from before accounts existed have no owner and everyone sees them.
ALTER TABLE queries ADD COLUMN IF NOT EXISTS user_id uuid REFERENCES users ON DELETE CASCADE;

-- Who may see a document. Uploading a file that is already stored adds a person here, so it is read only once.
-- Shared documents are visible to everyone. Those from before accounts existed are shared and have no owner.
CREATE TABLE IF NOT EXISTS document_users (
  document_id uuid REFERENCES documents ON DELETE CASCADE, user_id uuid REFERENCES users ON DELETE CASCADE, PRIMARY KEY (document_id, user_id));
CREATE INDEX IF NOT EXISTS document_users_user ON document_users (user_id);
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'documents' AND column_name = 'shared') THEN
    ALTER TABLE documents ADD COLUMN shared boolean NOT NULL DEFAULT false;
    UPDATE documents SET shared = true;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'users' AND column_name = 'email_verified') THEN
    ALTER TABLE users ADD COLUMN email_verified boolean NOT NULL DEFAULT false;
    UPDATE users SET email_verified = true;
  END IF;
END $$;
-- Links sent by email. Only a hash is stored, and each link works once.
CREATE TABLE IF NOT EXISTS email_links (
  token_hash text PRIMARY KEY, user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE, purpose text NOT NULL,  -- verify | reset
  created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, used boolean NOT NULL DEFAULT false);
CREATE INDEX IF NOT EXISTS email_links_user ON email_links (user_id, purpose, created_at);
