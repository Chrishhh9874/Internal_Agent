-- RAG v1 schema. Safe to run repeatedly: every statement is IF NOT EXISTS.

CREATE EXTENSION IF NOT EXISTS vector;

-- One row per document in the raw-documents bucket.
CREATE TABLE IF NOT EXISTS documents (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    s3_key         text        NOT NULL UNIQUE,              -- the sync job upserts by key
    etag           text        NOT NULL,                     -- unchanged ETag => skip
    title          text        NOT NULL,
    format         text        NOT NULL,
    department     text        NOT NULL,
    allowed_groups text[]      NOT NULL,
    -- Where the content may be processed: public = any model, internal = self-hosted or
    -- inside our own cloud account, confidential = self-hosted only. Access is allowed_groups.
    sensitivity    text        NOT NULL CHECK (sensitivity IN ('public', 'internal', 'confidential')),
    version_date   date,
    source_url     text,
    status         text        NOT NULL CHECK (status IN ('indexed', 'failed')),
    last_error     text,
    indexed_at     timestamptz NOT NULL DEFAULT now()          -- time of the last ingest attempt
);

-- One row per chunk; deleting a document deletes its chunks.
CREATE TABLE IF NOT EXISTS chunks (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id    bigint      NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    chunk_index    integer     NOT NULL,
    content        text        NOT NULL,
    heading        text,
    embedding      vector(384) NOT NULL,                     -- bge-small-en-v1.5
    allowed_groups text[]      NOT NULL,                     -- copied from documents for filtering without a join
    sensitivity    text        NOT NULL,
    UNIQUE (document_id, chunk_index)
);
