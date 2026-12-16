-- Workspace Self-Service 2.0.0-phase1.2: Tabellen und Indizes für PostgreSQL.
-- Erzeugt mit sql/generate_schema.py, nicht von Hand ändern.
-- Idempotent: kann bei jedem Update erneut eingespielt werden.
-- Bei gesetztem DATABASE_SCHEMA vorher: SET search_path TO <schema>;

BEGIN;

CREATE TABLE IF NOT EXISTS kb_selfservice_request (
	id TEXT NOT NULL, 
	user_id TEXT NOT NULL, 
	name TEXT NOT NULL, 
	description TEXT NOT NULL, 
	justification TEXT NOT NULL, 
	audience JSON NOT NULL, 
	status TEXT NOT NULL, 
	source TEXT NOT NULL, 
	decided_by TEXT, 
	decision_comment TEXT, 
	knowledge_id TEXT, 
	created_at BIGINT NOT NULL, 
	decided_at BIGINT, 
	kind TEXT, 
	target_type TEXT, 
	target_id TEXT, 
	payload JSON, 
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS selfservice_catalog (
	id TEXT NOT NULL, 
	item_type TEXT NOT NULL, 
	object_id TEXT NOT NULL, 
	title TEXT NOT NULL, 
	summary TEXT NOT NULL, 
	description TEXT NOT NULL, 
	category TEXT NOT NULL, 
	tags JSON, 
	provider_group_id TEXT, 
	visibility JSON NOT NULL, 
	open_for JSON, 
	version TEXT NOT NULL, 
	status TEXT NOT NULL, 
	created_by TEXT, 
	updated_by TEXT, 
	created_at BIGINT NOT NULL, 
	updated_at BIGINT NOT NULL, 
	baseline JSON, 
	review_reason TEXT, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_wss_catalog_object UNIQUE (item_type, object_id)
);

CREATE TABLE IF NOT EXISTS selfservice_connector_meta (
	connector_key TEXT NOT NULL, 
	data JSON NOT NULL, 
	updated_by TEXT, 
	updated_at BIGINT, 
	PRIMARY KEY (connector_key)
);

CREATE TABLE IF NOT EXISTS selfservice_responsibility (
	scope_type TEXT NOT NULL, 
	scope_id TEXT NOT NULL, 
	approver_group_id TEXT NOT NULL, 
	updated_by TEXT, 
	updated_at BIGINT, 
	PRIMARY KEY (scope_type, scope_id)
);

CREATE TABLE IF NOT EXISTS selfservice_state (
	key TEXT NOT NULL, 
	value JSON, 
	updated_at BIGINT, 
	PRIMARY KEY (key)
);

-- Spalten, die nach dem ersten Anlegen dazukamen (Anträge: vor 0.4, Katalog: 2.0.0-phase1)
ALTER TABLE kb_selfservice_request ADD COLUMN IF NOT EXISTS "kind" TEXT;
ALTER TABLE kb_selfservice_request ADD COLUMN IF NOT EXISTS "target_type" TEXT;
ALTER TABLE kb_selfservice_request ADD COLUMN IF NOT EXISTS "target_id" TEXT;
ALTER TABLE kb_selfservice_request ADD COLUMN IF NOT EXISTS "payload" JSON;
ALTER TABLE selfservice_catalog ADD COLUMN IF NOT EXISTS "baseline" JSON;
ALTER TABLE selfservice_catalog ADD COLUMN IF NOT EXISTS "review_reason" TEXT;

-- Indizes, darunter die partiellen Unique-Indizes auf offene Anträge (ab 0.7)
CREATE INDEX IF NOT EXISTS ix_kb_selfservice_request_status ON kb_selfservice_request (status);
CREATE INDEX IF NOT EXISTS ix_kb_selfservice_request_user_id ON kb_selfservice_request (user_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_wss_open_access ON kb_selfservice_request (kind, target_id, user_id) WHERE status IN ('pending', 'failed', 'approving') AND kind = 'access';
CREATE UNIQUE INDEX IF NOT EXISTS uq_wss_open_connector ON kb_selfservice_request (kind, target_id, user_id) WHERE status IN ('pending', 'failed', 'approving') AND kind = 'connector';
CREATE UNIQUE INDEX IF NOT EXISTS uq_wss_open_target ON kb_selfservice_request (kind, target_type, target_id) WHERE status IN ('pending', 'failed', 'approving') AND kind IN ('tool', 'skill', 'share');

COMMIT;
