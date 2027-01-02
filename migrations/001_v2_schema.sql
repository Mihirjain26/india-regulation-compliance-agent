-- V2 additive PostgreSQL migration for regagent (Neon Free pgvector, v2026.08 frozen corpus).
-- Safe and idempotent: never drops existing rows or embeddings.
-- Parent nodes store embedding = NULL so HNSW search hits only child/table nodes.

CREATE TABLE IF NOT EXISTS regagent_applicability (
    act_id            TEXT NOT NULL,
    section_scope     TEXT NOT NULL DEFAULT '*',
    entity_types      TEXT[] NOT NULL,
    effective_from    DATE NOT NULL,
    effective_to      DATE,
    legal_status      TEXT NOT NULL CHECK (legal_status IN (
                          'in_force',
                          'partially_in_force',
                          'not_yet_effective',
                          'not_yet_issued',
                          'superseded',
                          'withdrawn',
                          'expired',
                          'consolidated'
                      )),
    is_approximate    BOOLEAN NOT NULL DEFAULT FALSE,
    superseded_by     TEXT[] NOT NULL DEFAULT '{}',
    status_source     TEXT NOT NULL,
    source_url        TEXT NOT NULL,
    PRIMARY KEY (act_id, section_scope)
);

CREATE INDEX IF NOT EXISTS idx_app_entities ON regagent_applicability USING GIN (entity_types);
CREATE INDEX IF NOT EXISTS idx_app_window   ON regagent_applicability (effective_from, effective_to);
CREATE INDEX IF NOT EXISTS idx_app_status   ON regagent_applicability (legal_status);

ALTER TABLE regagent_chunks
    ADD COLUMN IF NOT EXISTS parent_chunk_id     TEXT REFERENCES regagent_chunks(chunk_id),
    ADD COLUMN IF NOT EXISTS node_type           TEXT NOT NULL DEFAULT 'child',
    ADD COLUMN IF NOT EXISTS chunk_order         INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS char_len            INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS canonical_body_hash TEXT,
    ADD COLUMN IF NOT EXISTS effective_from      DATE,
    ADD COLUMN IF NOT EXISTS effective_to        DATE,
    ADD COLUMN IF NOT EXISTS legal_status        TEXT,
    ADD COLUMN IF NOT EXISTS is_repeal_or_saving BOOLEAN NOT NULL DEFAULT FALSE;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'chk_regagent_chunks_node_type'
          AND conrelid = 'regagent_chunks'::regclass
    ) THEN
        ALTER TABLE regagent_chunks
            ADD CONSTRAINT chk_regagent_chunks_node_type
            CHECK (node_type IN ('parent', 'child', 'table'));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_chunks_parent    ON regagent_chunks (parent_chunk_id);
CREATE INDEX IF NOT EXISTS idx_chunks_sec_order ON regagent_chunks (act_id, section_path, chunk_order);
CREATE INDEX IF NOT EXISTS idx_chunks_eff       ON regagent_chunks (effective_from, effective_to, legal_status);
CREATE INDEX IF NOT EXISTS idx_chunks_node_type ON regagent_chunks (node_type);
CREATE INDEX IF NOT EXISTS idx_chunks_body_hash ON regagent_chunks (canonical_body_hash);
