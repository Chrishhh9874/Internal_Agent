# RAG Service Repo (Plan 1 of 6) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new repo, `Internal_Agent_RAG`, that owns the whole index: schema v2 with migrations, the v2 ingest job, and a permission-filtered `POST /v1/search` API, deployed to the existing EC2 host beside v1.

**Architecture:** The v1 pipeline pieces (loaders, chunker, embedder, sources) are ported unchanged. Everything that touches the database is rewritten for schema v2: a superuser bootstrap, Alembic migrations, an ingest store and sync algorithm that follow the design's decision rules, and a search function behind FastAPI. The deploy is deliberately simple (one `rag-api` container on `rag-net`, no host port); plan 3 replaces it with blue/green for both services. The main service keeps using v1 until plan 2.

**Tech Stack:** Python 3.12, FastAPI, Uvicorn, psycopg 3 + psycopg_pool + pgvector, Alembic + SQLAlchemy (migrations only), fastembed `BAAI/bge-small-en-v1.5`, pypdf, python-docx, boto3, PostgreSQL 16 + pgvector 1.0.0, Docker, GitHub Actions, CodePipeline + CodeDeploy, systemd.

**Spec:** `/Users/chris/Projects/Internal_Agent/docs/superpowers/specs/2026-12-23-rag-service-design.md`. Sections 1, 2 and 5–11 are this plan's spec; §5 "How an update works", §7 and §10 are the ones the code must follow line by line.

**Execution:** subagent-driven (Chris, 2026-12-24). Chris reviews this plan before Task 1 starts; the design doc and this plan are committed to `Internal_Agent` (docs-only PR, after Chris says go) before execution.

**Repos:** new code goes in `/Users/chris/Projects/Internal_Agent_RAG` (GitHub `Chrishhh9874/Internal_Agent_RAG`, created by Chris). The v1 repo `/Users/chris/Projects/Internal_Agent` is read from, never changed by this plan.

## Global Constraints

- Runtime versions as in v1's `requirements.txt`: `fastapi==0.165.0`, `uvicorn==0.54.0`, `pypdf==7.4.1`, `python-docx==1.2.0`, `fastembed==0.10.0`, `boto3==1.45.5`, `numpy==2.5.5`, `psycopg[binary]==3.3.10`, `psycopg-pool==3.3.4`, `pgvector==0.5.1`. Add `alembic` and `sqlalchemy`, pinned to the latest release on the day Task 4 runs.
- Database image everywhere (tests, CI, deploy): `pgvector/pgvector:1.0.0-pg16`.
- Database `rag_service`; accounts `rag_migrator` (owns the tables, migrations only), `rag_ingest` (SELECT/INSERT/UPDATE/DELETE), `rag_api` (SELECT). No app connects as `postgres`.
- DDL: spec §10, verbatim (bootstrap and migration 0001).
- Embedding: model `BAAI/bge-small-en-v1.5`, 384 dimensions, column `embedding_bge_small_en_v15`. The column name only ever comes from the whitelist `EMBEDDING_COLUMNS` and is composed with `psycopg.sql.Identifier`; every value is a bind parameter.
- `PIPELINE_VERSION = 1`. Raise it whenever loaders or chunker output changes.
- Manual one-run switches (never set by the timer): `ALLOW_MASS_DELETE=1` and `RETRY_PERMANENT=1` (spec §7 rule 6, decided 2026-12-28).
- Constants: `MAX_ATTEMPTS = 3`; in-run retry delays `(1, 4, 16)` seconds; mass-deletion guard holds back tombstones when more than 5 **and** more than 20% of live documents would go; purge after 30 days; migration `lock_timeout` 5 s with 3 attempts; ingest lock wait 30 minutes; ingest run limit 3600 s.
- Permissions: the manifest is the only source. Every file needs an entry with a non-empty `allowed_groups` list and a valid `sensitivity`; nothing is defaulted. A missing or unparseable `manifest.json` stops the run before any write. Search adds `all` to the caller's groups, in one place.
- Logs are JSON lines on stdout. They never contain document text, chunk text or vectors. The user's question is logged (spec §8).
- Config only from environment variables. Passwords are generated on the host; none appear in code, tests, fixtures, CI files, commit messages or logs.
- The repo is public: never commit `data/gitlab/` (GitLab page bodies).
- Work on branch `user/chris/rag-service-v1`. Commit messages are English, imperative, sentence case, no prefix ("Port the v1 loaders and chunker"). Commit locally per task; push and open the PR only after Chris says go. Chris makes every AWS and GitHub change; Claude only runs read-only AWS commands.

## Review Focus

1. A manifest key that differs from the S3 key only by case or a leading `./` counts as a missing entry: the file is not indexed (or is hidden) and an error is logged. Never a silent match, never a default.
2. A publish that fails half-way (for example on its third chunk) leaves the old version current with all its chunks. Because `publish` is one transaction, a search running at the same time sees the old version or the new one, never zero chunks.
3. `POST /v1/search` with a whitespace-only query, more than 50 groups, or a group longer than 100 characters returns 422, not 500 and not a search.
4. `k` larger than the number of visible chunks returns fewer hits with 200, not an error.
5. A query string containing SQL (`'; DROP TABLE chunks; --`) is searched as text and changes nothing.

Each line has a test in the owning task (Tasks 5, 6, 12, 11, 11).

## Not in this plan

- The main service calling `/v1/search`, its "retrieval unavailable" reply, and handing over the `pgvector` container: plan 2.
- nginx, blue/green, two replicas, ingest CPU and memory limits, the on-host failure tests (including D15 and D16) and the measurements: plan 3. Until then a failed validation is undone by CodeDeploy's rollback, which also puts the previous `image.env` (and so the previous ingest image) back.
- CloudWatch logs and alarms: plan 4. Evaluation v2: plan 5.
- A second embedding model and the switch procedure (spec §6), the immediate compliance hard delete (spec §6), parsing in a separate process (spec §7 rule 5).

---

### Task 1: New repo with the ported pipeline

**Files:**
- Create: `/Users/chris/Projects/Internal_Agent_RAG/` with `src/__init__.py`, `src/pipeline/{__init__,loaders,chunker,embedder,sources}.py`, `tests/pipeline/test_{loaders,chunker,embedder,sources}.py`, `tests/fakes.py`, `requirements.txt`, `requirements-dev.txt`, `pyproject.toml`, `.gitignore`, `.dockerignore`, `README.md`, `CLAUDE.md`
- Source of the copies: v1 `src/rag/{loaders,chunker,embedder,sources}.py`, `tests/rag/test_{loaders,chunker,embedder,sources}.py`, `tests/rag/fakes.py` (only `FakeEmbedder`)

**Interfaces:**
- Produces: `src.pipeline.loaders.{load_text, format_of, LoadError, UnsupportedFormat}`, `src.pipeline.chunker.{chunk_text, Chunk, without_overlap}`, `src.pipeline.embedder.{Embedder, FastEmbedEmbedder}`, `src.pipeline.sources.{Source, SourceObject, LocalFolderSource, S3Source, source_from_env, MANIFEST_KEY}`, `tests.fakes.FakeEmbedder` (all with v1 signatures).
- Produces: `src.pipeline.PIPELINE_VERSION = 1`; `src.pipeline.embedder.EMBEDDING_COLUMNS = {"BAAI/bge-small-en-v1.5": "embedding_bge_small_en_v15"}` and `embedding_column(model: str) -> str` (raises `ValueError` for a model not in the dict).

- [ ] **Step 1:** `git init` the new folder on `main`; first commit holds only `README.md` and `.gitignore` (v1's, including `data/gitlab/` and `deploy/image.env`, plus `deploy/config.env`). Then `git switch -c user/chris/rag-service-v1`.
- [ ] **Step 2:** Copy the four modules and their tests, rewriting imports from `src.rag.` to `src.pipeline.`. Copy `pyproject.toml` (markers `slow`, `db`), `requirements.txt`, `requirements-dev.txt`, `.dockerignore`.
- [ ] **Step 3: Write the failing test** in `tests/pipeline/test_embedder.py`:

```python
def test_embedding_column_is_whitelisted():
    assert embedding_column("BAAI/bge-small-en-v1.5") == "embedding_bge_small_en_v15"
    with pytest.raises(ValueError):
        embedding_column("x; DROP TABLE chunks")
```

- [ ] **Step 4:** Run `pytest tests/pipeline -v`. Expected: only the new test fails (`embedding_column` not defined).
- [ ] **Step 5:** Add `EMBEDDING_COLUMNS`, `embedding_column` and `PIPELINE_VERSION`.
- [ ] **Step 6:** Write `CLAUDE.md` from v1's, changed for this repo: what it owns (spec §1), the commands (including the test database container from Task 4), the layout, the same "How changes land", "AWS and GitHub settings", "Explain what you generate" and "Secrets" sections, and a link to the spec and this plan.
- [ ] **Step 7:** Run `pytest`. Expected: all pass (slow tests skip).
- [ ] **Step 8:** Commit: "Start the RAG service repo from the v1 pipeline code".

### Task 2: Sample data with one path per document

**Files:**
- Copy then modify: `data/sample-src/`, `data/sample/`, `data/eval/questions.json`, `scripts/generate_dataset.py`, `scripts/fetch_gitlab_pages.py`, `scripts/upload_dataset.sh`, `tests/test_dataset.py`, `tests/test_fetch_gitlab_pages.py`
- Create: `data/sample-src-history/1/all/refund-policy.md`, `data/sample-src-history/1/support/refund-sop.md`, `data/sample-history/1/…` (rendered)

**Interfaces:**
- Produces: the dataset layout later tasks and the upload rely on: `data/sample/` holds the current file per path, `data/sample-history/<n>/` holds earlier contents of the same paths, uploaded in ascending `n` before `data/sample/`.

- [ ] **Step 1: Write the failing tests** in `tests/test_dataset.py`:
  - `test_refund_documents_have_one_path_each`: `data/sample/all/refund-policy.pdf` and `data/sample/support/refund-sop.docx` exist; no file under `data/sample/` has `2024` or `2025` in its name.
  - `test_history_holds_the_2024_versions`: `data/sample-history/1/all/refund-policy.pdf` and `data/sample-history/1/support/refund-sop.docx` exist.
  - `test_every_sample_file_has_an_explicit_entry`: every file under `data/sample/` except `manifest.json` has a manifest entry with a non-empty `allowed_groups` list and a `sensitivity` in `public`, `internal`, `confidential`; no entry is left without a file.
  - `test_titles_carry_no_dates`: no manifest title contains `20` followed by two digits.
  - `test_eval_expected_keys_exist`: every `expected_keys` value in `data/eval/questions.json` is a key of the manifest or starts with `gitlab-handbook/`.
- [ ] **Step 2:** Run `pytest tests/test_dataset.py -v`. Expected: the new tests fail.
- [ ] **Step 3:** Move `all/refund-policy-2025.md` → `all/refund-policy.md` and `support/refund-sop-2025.md` → `support/refund-sop.md` in `data/sample-src/`; move the 2024 files to `data/sample-src-history/1/` under the same new names. Teach `generate_dataset.py` to render `data/sample-src-history/<n>/` into `data/sample-history/<n>/` with the same per-path format rules, then rerun it. Manifest: rename the two keys, drop the two 2024 entries, titles "Refund Policy" and "Refund Handling Procedure", `version_date` `2025-07-01`. Eval: q01–q04 expect `all/refund-policy.pdf`, q05–q06 expect `support/refund-sop.docx`.
- [ ] **Step 4:** `upload_dataset.sh`: upload each `data/sample-history/<n>/` in ascending order, then `data/sample/`, then GitLab pages, then the merged manifest last. Comment why the order matters (S3 versioning keeps the history; the latest upload is current).
- [ ] **Step 5:** Run `pytest`. Expected: all pass.
- [ ] **Step 6:** Commit: "Store each document at one path with its history".

### Task 3: Settings and JSON logs

**Files:**
- Create: `src/config.py`, `src/logs.py`, `tests/test_config.py`, `tests/test_logs.py`

**Interfaces:**
- Produces: `Settings` (frozen dataclass: `database_url: str | None`, `raw_docs_source: str | None`, `aws_region: str` default `us-east-2`, `embedding_model: str` default `BAAI/bge-small-en-v1.5`, `embedding_cache_dir: str | None`, `allow_mass_delete: bool` true only for `ALLOW_MASS_DELETE=1`, `retry_permanent: bool` true only for `RETRY_PERMANENT=1`, `image: str | None` from `IMAGE`), `load_settings() -> Settings`.
- Produces: `request_id_var: ContextVar[str | None]`, `run_id_var: ContextVar[str | None]`, `setup_logging(service: str) -> None`. Structured fields go in `extra={"fields": {...}}`.

- [ ] **Step 1: Write the failing tests:**
  - `test_defaults` and `test_switches_need_exactly_1` (for both `ALLOW_MASS_DELETE` and `RETRY_PERMANENT`: `"true"` → False, `"1"` → True).
  - `test_log_line_is_one_json_object`: after `setup_logging("rag-api")` and `run_id_var.set("r1")`, `logging.getLogger("x").info("search", extra={"fields": {"k": 5}})` writes one line to stdout that parses as JSON with `level == "INFO"`, `service == "rag-api"`, `msg == "search"`, `run_id == "r1"`, `request_id is None`, `k == 5`, and a `ts` field.
  - `test_exception_is_one_line`: `log.exception` inside `except` yields a single JSON line whose `exc` field holds the traceback.
- [ ] **Step 2:** Run them. Expected: FAIL (modules missing).
- [ ] **Step 3:** Implement with the stdlib `logging` and a `json.dumps` formatter; no new dependency.
- [ ] **Step 4:** Run `pytest`. Expected: PASS.
- [ ] **Step 5:** Commit: "Add settings and JSON log lines".

### Task 4: Bootstrap, migration 0001 and database tests

**Files:**
- Create: `deploy/db/bootstrap.sql` (spec §10, verbatim), `alembic.ini`, `migrations/env.py`, `migrations/script.py.mako`, `migrations/versions/0001_initial.py` (spec §10 migration, verbatim, through `op.execute`), `tests/conftest.py`, `tests/db/test_schema.py`
- Modify: `requirements.txt` (alembic, sqlalchemy), `CLAUDE.md` (test database commands)

**Interfaces:**
- Produces: `migrations/env.py` reads `DATABASE_URL` (rewrites `postgresql://` to `postgresql+psycopg://`), takes `pg_advisory_lock(MIGRATION_LOCK_KEY)` with `MIGRATION_LOCK_KEY = 7_265_301`, runs `SET lock_timeout = '5s'`, and runs all pending migrations in one transaction.
- Produces (fixtures in `tests/conftest.py`, all marked `db`, skipped unless `TEST_PG_CONTAINER` and `TEST_PG_PORT` are set):
  - `pg` (session): starts nothing. Runs `deploy/db/bootstrap.sql` via `docker exec -i $TEST_PG_CONTAINER psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres`, passing random passwords as `\set` lines at the top of stdin (never on the command line). Then runs `alembic upgrade head` in-process as `rag_migrator`. Returns `PgUrls(migrator: str, ingest: str, api: str)`.
  - `clean_db` (function): `TRUNCATE documents, document_versions, chunks RESTART IDENTITY CASCADE` as `rag_migrator`.
- Test database (CLAUDE.md and CI): `docker run -d --name rag-test-pg -e POSTGRES_HOST_AUTH_METHOD=trust -p 127.0.0.1:55432:5432 pgvector/pgvector:1.0.0-pg16`, then `TEST_PG_CONTAINER=rag-test-pg TEST_PG_PORT=55432 pytest`. Trust auth means no password exists for this throwaway container; it listens on 127.0.0.1 only.

- [ ] **Step 1: Write the failing tests** in `tests/db/test_schema.py`. These are the checks already run by hand in spec §10, now permanent:
  - `test_api_cannot_write` (INSERT and DELETE as `rag_api` raise `psycopg.errors.InsufficientPrivilege`);
  - `test_ingest_cannot_change_schema` (CREATE TABLE and DROP TABLE as `rag_ingest` raise);
  - `test_migrator_cannot_create_vector_extension` (in a second database owned by `rag_migrator`, created by the fixture through `docker exec`);
  - `test_constraints` (parametrized: empty `allowed_groups`, missing `sensitivity`, missing `pipeline_version`, unknown status, `failed_transient` marked current, a second current version, the same content twice for one document; each raises `psycopg.errors.IntegrityError` or a subclass);
  - `test_swap_unset_then_set_works_both_ways` (a revert to an older row with two statements in one transaction succeeds) and `test_single_statement_revert_fails` (documents the trap: `UPDATE … SET is_current = (version_no = 1)` raises `UniqueViolation`);
  - `test_later_tables_are_granted` (a table created by `rag_migrator` is writable by `rag_ingest`, readable by `rag_api`);
  - `test_bootstrap_and_upgrade_are_idempotent` (running both again changes nothing and raises nothing).
- [ ] **Step 2:** Start the test container (command above) and run `TEST_PG_CONTAINER=rag-test-pg TEST_PG_PORT=55432 pytest tests/db -v`. Expected: errors (no bootstrap file, no migrations).
- [ ] **Step 3:** Write `bootstrap.sql`, the Alembic files and the fixtures.
- [ ] **Step 4:** Run the same command. Expected: PASS. Run plain `pytest`. Expected: the `db` tests skip, the rest pass.
- [ ] **Step 5:** Commit: "Add the database bootstrap and the first migration".

### Task 5: Strict manifest

**Files:**
- Create: `src/ingest/__init__.py`, `src/ingest/manifest.py`, `tests/ingest/test_manifest.py`

**Interfaces:**
- Consumes: `Source`, `MANIFEST_KEY` (Task 1).
- Produces: `SENSITIVITY_LEVELS = ("public", "internal", "confidential")`; `class ManifestMissing(RuntimeError)`; `class ManifestError(ValueError)`; `@dataclass(frozen=True) DocMeta(key: str, title: str, allowed_groups: tuple[str, ...], sensitivity: str, version_date: date | None, source_url: str | None)`; `load_manifest(source: Source) -> dict[str, dict]`; `meta_for(key: str, manifest: dict[str, dict]) -> DocMeta`.

- [ ] **Step 1: Write the failing tests:**
  - `load_manifest` raises `ManifestMissing` for a missing file, invalid JSON, and JSON that is not an object.
  - `meta_for` raises `ManifestError` for: no entry; `allowed_groups` missing, `[]`, `null`, a string, or containing `""`; `sensitivity` missing or `"secret"`; `version_date` `"2025-1-15"`.
  - Review Focus 1: `meta_for("Support/Refund-SOP.docx", {"support/refund-sop.docx": {...}})` and `meta_for("support/x.md", {"./support/x.md": {...}})` raise `ManifestError`.
  - Success: a full entry returns the `DocMeta` with `allowed_groups` as a tuple; a missing `title` falls back to the file name without extension (titles are not a permission).
- [ ] **Step 2:** Run `pytest tests/ingest/test_manifest.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. No folder-derived defaults anywhere.
- [ ] **Step 4:** Run `pytest`. Expected: PASS.
- [ ] **Step 5:** Commit: "Make the manifest the only source of permissions".

### Task 6: Ingest store

**Files:**
- Create: `src/ingest/store.py`, `tests/db/test_store.py`

**Interfaces:**
- Consumes: `DocMeta` (Task 5), `Chunk` (Task 1), fixtures `pg`, `clean_db` (Task 4).
- Produces: `open_ingest_pool(database_url: str) -> ConnectionPool` (registers the pgvector type); `@dataclass(frozen=True) Version(id: int, version_no: int, content_sha256: str, status: str, failed_attempts: int, pipeline_version: int, is_current: bool, version_date: date | None)`; `@dataclass(frozen=True) Document(id: int, s3_key: str, deleted_at: datetime | None, versions: tuple[Version, ...])` with property `current -> Version | None`; and `class PgStore(pool, embedding_column: str)` with:
  - `documents() -> dict[str, Document]` — every document, tombstoned ones included, by `s3_key`;
  - `save_metadata(meta: DocMeta) -> int` — upsert by `s3_key` in its own transaction; returns the id; leaves `deleted_at` alone;
  - `record_attempt(document_id: int, content_sha256: str, version_date: date | None, pipeline_version: int) -> Version` — own transaction. Existing row with that hash: `failed_attempts + 1`, `pipeline_version` set, and `status = 'failed_transient'` unless the row is current (spec §5 step 3). No such row: insert the next `version_no` as `failed_transient` with `failed_attempts = 1`;
  - `publish(version_id: int, chunks: list[Chunk], vectors: list[list[float]]) -> None` — one transaction, in this order: delete this version's chunks; insert the new ones; set `indexed`, `failed_attempts = 0`; delete the old current version's chunks; unset the old current; set this one current;
  - `mark_permanent(version_id: int) -> None` — `failed_attempts = GREATEST(failed_attempts, 3)`, and `status = 'failed_permanent'` unless the row is current;
  - `hide(document_id: int) -> None` and `tombstone(document_id: int) -> None` — one transaction each: delete the current version's chunks and unset it; `tombstone` also sets `deleted_at = now()`;
  - `restore(document_id: int) -> None`; `set_version_date(version_id: int, version_date: date | None) -> None`;
  - `purge(older_than: timedelta) -> int` — deletes documents tombstoned before `now() - older_than`; returns the count.

- [ ] **Step 1: Write the failing tests** (marked `db`; connect as `rag_ingest`), one per method above, asserting the rows afterwards. Include:
  - `test_publish_moves_current_and_deletes_old_chunks`: after publishing v2 over v1, only v2 has chunks and only v2 is current.
  - `test_record_attempt_on_current_keeps_it_indexed`.
  - `test_failed_publish_leaves_the_old_version_untouched` (Review Focus 2): publish v2 with three chunks whose third vector has 383 dimensions; the call raises, and v1 is still current with all its chunks, while v2 has no chunks and is not current.
- [ ] **Step 2:** Run `TEST_PG_CONTAINER=rag-test-pg TEST_PG_PORT=55432 pytest tests/db/test_store.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. The vector column is composed with `sql.Identifier(embedding_column)`.
- [ ] **Step 4:** Run the same command, then plain `pytest`. Expected: PASS.
- [ ] **Step 5:** Commit: "Add the ingest store for schema v2".

### Task 7: Sync, part 1 — what to do with each file

**Files:**
- Create: `src/ingest/sync.py`, `tests/db/test_sync_versions.py`, `tests/sources.py` (an in-memory `DictSource(files: dict[str, bytes], manifest: dict | None)`)
- Modify: `src/pipeline/sources.py`, `tests/pipeline/test_sources.py` (add `read_versioned`)

**Interfaces:**
- Consumes: `PgStore` (Task 6), `meta_for`, `load_manifest` (Task 5), `load_text`, `format_of`, `chunk_text`, `LoadError` (Task 1), `FakeEmbedder`.
- Produces: `@dataclass(frozen=True) SourceFile(data: bytes, version_id: str | None)` and `read_versioned(key: str) -> SourceFile` on every `Source` (S3: the `VersionId` that `get_object` returns; local folder and `DictSource`: `None`).
- Produces: `@dataclass(frozen=True) Decision(action: Literal["skip", "process", "give_up"], version: Version | None, report_field: str)` and `decide(document: Document | None, content_sha256: str, pipeline_version: int, retry_permanent: bool = False) -> Decision`.
- Produces: one log line per file that is not skipped, `msg="document"`, with `key`, `version_no`, `s3_version_id`, `outcome` (the report field) and, on failure, `error` (the exception's class and message; spec §7).
- Produces: `@dataclass SyncReport(added=0, updated=0, reverted=0, reprocessed=0, skipped=0, failed=0, hidden=0, deleted=0, restored=0, held_back=0, purged=0)`; `sync(source: Source, store: PgStore, embedder: Embedder, *, pipeline_version: int, allow_mass_delete: bool = False, retry_permanent: bool = False, sleep: Callable[[float], None] = time.sleep) -> SyncReport`. Tasks 8 and 9 extend this same function.

The decision table for a file whose manifest entry is valid, with content hash H (spec §5 steps 1–5). "Process" means: `record_attempt`, then load, chunk (`LoadError("no text to index")` if no chunks), embed, `publish`.

| The document's versions | Action | Report field |
|---|---|---|
| none has H | process as a new version | `added` (new document) or `updated` |
| the current one has H, `pipeline_version` up to date | skip; if the manifest's `version_date` differs, `set_version_date` | `skipped` |
| the current one has H, `pipeline_version` lower, `failed_attempts < 3` | process into that row | `reprocessed` |
| the current one has H, `pipeline_version` lower, `failed_attempts >= 3` | skip; with `retry_permanent`, process into that row once | `skipped` / `reprocessed` |
| another row has H, `indexed` | process into that row (a revert) | `reverted` |
| another row has H, `failed_transient`, `failed_attempts < 3` | process into that row | `updated` |
| another row has H, `failed_transient`, `failed_attempts >= 3` | `mark_permanent`, log an error | `failed` |
| another row has H, `failed_permanent`, its `pipeline_version` lower | process into that row (the one retry) | `updated` |
| another row has H, `failed_permanent`, up to date | skip; with `retry_permanent`, process into that row once | `skipped` / `updated` |

On a processing error in this task: `LoadError` → `mark_permanent`, log an error, `failed += 1`. (Task 9 adds the transient path.)

- [ ] **Step 1: Write the failing tests**, one per table row, each built from `DictSource` contents and asserting the version rows and the current version afterwards. Plus:
  - `test_revert_after_new_version`: upload A, then B, then A again → three runs end with A's row current, its chunks present, B without chunks, and two version rows in total.
  - `test_broken_new_version_keeps_the_old_one_searchable` (R11): A indexed; a truncated PDF at the same path → its row `failed_permanent`, A still current with chunks; a fixed file then becomes current.
  - `test_pipeline_bump_reprocesses_once`: same content, `pipeline_version=2` → `reprocessed == 1`; a second run with 2 → `skipped`.
  - `test_retry_permanent_retries_once` (spec §7 rule 6): a `failed_permanent` file whose cause is now gone is skipped without the switch; with `retry_permanent=True` it is processed and becomes current; a file that still fails goes back to `failed_permanent`, and the next run without the switch skips it.
- [ ] **Step 2:** Run with the test database. Expected: FAIL.
- [ ] **Step 3:** Implement `read_versioned`, then `decide` (pure; also unit-tested without a database, one case per table row) and the loop that applies it. The hash is SHA-256 of `SourceFile.data`, lowercase hex.
- [ ] **Step 4:** Run the database tests and plain `pytest`. Expected: PASS.
- [ ] **Step 5:** Commit: "Decide each file's fate from its content hash".

### Task 8: Sync, part 2 — manifest first, deletions, purge

**Files:**
- Modify: `src/ingest/sync.py`
- Create: `tests/db/test_sync_documents.py`

**Interfaces:**
- Consumes: Task 7's `sync`.
- Produces: `class EmptySourceError(RuntimeError)`; module constants `MASS_DELETE_MIN = 5`, `MASS_DELETE_SHARE = 0.20`, `PURGE_AFTER = timedelta(days=30)`.

The order inside `sync` (spec §5 step 0, §6):
1. `load_manifest` (raises `ManifestMissing` before any write); list objects (`EmptySourceError` if none); `store.documents()`.
2. Per file: `meta_for`. On `ManifestError`: if the document exists and has a current version, `hide` it (`hidden += 1`); otherwise nothing is written (`failed += 1`); log an error with the key and the reason either way. On success: `save_metadata` (its own transaction, before any content work); if the document is tombstoned, `restore` it (`restored += 1`); then Task 7's table.
3. Deletions: live documents whose key was not listed. If more than `MASS_DELETE_MIN` and more than `MASS_DELETE_SHARE` of live documents, and not `allow_mass_delete`: tombstone none, `held_back = n`, log an error. Otherwise `tombstone` each (`deleted += 1`); with the override, log a warning naming the count.
4. `purged = store.purge(PURGE_AFTER)`.

- [ ] **Step 1: Write the failing tests:**
  - `test_missing_manifest_writes_nothing`.
  - `test_bad_entry_hides_a_searchable_document` (R13): an entry that tightens the groups and has a bad date → hidden, no current version; the next run with a valid entry brings it back with the new groups (through the revert row of the table).
  - `test_new_file_without_entry_is_not_indexed`.
  - `test_valid_permission_change_applies_even_if_content_fails`: groups tightened and a truncated file uploaded in the same run → `documents.allowed_groups` is the new value, the old version is still current.
  - `test_tombstone_then_failed_restore_stays_hidden` (R14).
  - `test_restore_with_same_content_comes_back` (through the revert row, reprocessed).
  - `test_mass_deletion_holds_back_only_tombstones` (R16): a `DictSource` with 19 indexed documents; 6 removed and one new file added → `held_back == 6`, `added == 1`; with `allow_mass_delete=True` → `deleted == 6`. And 5 of 19 removed → deleted without the override (more than 5 is required).
  - `test_purge_after_30_days` (set `deleted_at` back 31 days through the migrator connection).
  - `test_version_date_fix_reaches_the_current_row` (spec round 5c, finding 12).
- [ ] **Step 2:** Run with the test database. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the database tests and plain `pytest`. Expected: PASS.
- [ ] **Step 5:** Commit: "Apply the manifest first and guard mass deletions".

### Task 9: Sync, part 3 — transient errors and retries

**Files:**
- Modify: `src/ingest/sync.py`
- Create: `tests/db/test_sync_retries.py`

**Interfaces:**
- Produces: `classify(err: BaseException) -> Literal["permanent", "transient"]` — `LoadError` (with its subclasses) and `ManifestError` are permanent; everything else is transient (spec §7 rule 3); constants `MAX_ATTEMPTS = 3`, `RETRY_DELAYS = (1, 4, 16)`.

Rules (spec §7): within a run, a transient error during load, embed or publish is retried after each delay in `RETRY_DELAYS`, calling `sleep(delay)`, without changing `failed_attempts`. When the retries run out, the row stays `failed_transient`; if its `failed_attempts` (already counted by `record_attempt`) is now `>= MAX_ATTEMPTS`, `mark_permanent` and log an error. One document's failure never stops the run.

- [ ] **Step 1: Write the failing tests** with an embedder that raises `ConnectionError` a set number of times and a recording `sleep`:
  - fails twice then succeeds → indexed, `sleep` called with `[1, 4]`, `failed_attempts == 0`;
  - fails every time → after one run: `failed_transient`, `failed_attempts == 1`, sleeps `[1, 4, 16]`; after the third run: `failed_permanent`;
  - `test_crash_counts_as_an_attempt` (R7, R12): simulate a killed process by calling `record_attempt` three times for the same content without finishing (as three crashed runs would); the fourth `sync` marks it `failed_permanent`, does not process it, and processes the files listed after it;
  - a `LoadError` is never retried (`sleep` not called).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the database tests and plain `pytest`. Expected: PASS.
- [ ] **Step 5:** Commit: "Retry transient errors and stop after three failed attempts".

### Task 10: The ingest command

**Files:**
- Create: `src/ingest/__main__.py`, `tests/db/test_ingest_main.py`

**Interfaces:**
- Consumes: `load_settings`, `setup_logging`, `run_id_var` (Task 3), `open_ingest_pool`, `PgStore` (Task 6), `sync` (Tasks 7–9), `source_from_env`, `FastEmbedEmbedder`, `embedding_column`, `PIPELINE_VERSION`.
- Produces: `python -m src.ingest`; `INGEST_LOCK_KEY = 7_265_302`; `LOCK_WAIT = "30min"`; `main() -> int`.

Behavior:
1. `setup_logging("rag-ingest")`, `run_id_var` set to a new `uuid4().hex`. First line: `msg="ingest start"` with `image`, `pipeline_version`, `embedding_model`, `allow_mass_delete`, `retry_permanent`. When either switch is on, also a warning naming it.
2. Missing `DATABASE_URL` or `RAW_DOCS_SOURCE`: log an error, return 1.
3. On a dedicated connection: `SET lock_timeout` to `LOCK_WAIT`, then `pg_advisory_lock(INGEST_LOCK_KEY)` (`lock_timeout` does cut off an advisory-lock wait; checked 2026-12-24). A lock timeout logs a warning ("another ingest run held the lock for 30 minutes") and returns 0.
4. `sync(..., allow_mass_delete=settings.allow_mass_delete, retry_permanent=settings.retry_permanent)`; last line `msg="sync done"` with every `SyncReport` field. Return 0, even when documents failed (their errors were logged, and plan 4 alarms on them).
5. `ManifestMissing`, `EmptySourceError` or any error before or outside per-document handling: `log.exception`, return 1.

- [ ] **Step 1: Write the failing tests:** exit code 1 without settings; `test_second_run_waits_for_the_first` (hold the lock on another connection, start `main()` in a thread, release after 1 s; it then completes); `test_lock_wait_limit` (patch `LOCK_WAIT` to `'1s'`, hold the lock: returns 0 and logs the warning); the start and summary lines parse as JSON with `run_id`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run, then also run a real ingest against `data/sample` locally with the real model: `RUN_SLOW=1 … python -m src.ingest` with `DATABASE_URL` as `rag_ingest`. Expected: `sync done` with `added == 17`, `failed == 0`; a second run: `skipped == 17`.
- [ ] **Step 5:** Commit: "Add the ingest command with its lock and run log".

### Task 11: The search function

**Files:**
- Create: `src/search/__init__.py`, `src/search/query.py`, `tests/db/test_search.py`

**Interfaces:**
- Consumes: `embedding_column` (Task 1), the database from Tasks 4 and 6.
- Produces: `open_search_pool(database_url: str, timeout: float = 2.0) -> ConnectionPool` (as v1: does not wait for the database at startup); `@dataclass(frozen=True) Hit(s3_key: str, version: str, version_no: int, chunk_index: int, title: str, heading: str | None, version_date: date | None, sensitivity: str, source_url: str | None, content: str, distance: float)`; `@dataclass(frozen=True) SearchResult(index_version: str, hits: list[Hit])`; `search(pool: ConnectionPool, embedder: Embedder, column: str, query: str, groups: Sequence[str], k: int) -> SearchResult`.

The SQL is spec §10's search query; `groups` is the caller's list plus `"all"`, deduplicated; `index_version` is the column name; `version` is `left(content_sha256, 12)`.

- [ ] **Step 1: Write the failing tests** (as `rag_api`, data written through `PgStore` with `FakeEmbedder`):
  - support-only caller gets no hr chunk; caller with `[]` gets only `all` documents; hr caller gets hr and `all`;
  - a tombstoned document and a hidden document are not returned;
  - `version` has 12 characters and equals the start of the row's hash;
  - Review Focus 4: `k=20` with 3 visible chunks returns 3;
  - Review Focus 5: query `"'; DROP TABLE chunks; --"` returns normally and `chunks` still has its rows.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the database tests and plain `pytest`. Expected: PASS.
- [ ] **Step 5:** Commit: "Add permission-filtered search".

### Task 12: The search API

**Files:**
- Create: `src/search/api.py`, `tests/test_api.py`, `tests/db/test_api_db.py`

**Interfaces:**
- Consumes: `search`, `SearchResult`, `open_search_pool` (Task 11), `setup_logging`, `request_id_var` (Task 3).
- Produces: `create_app(*, embedder: Embedder | None = None, pool: ConnectionPool | None = None) -> FastAPI` and module-level `app = create_app()` for uvicorn. Without injected parts, the lifespan loads `FastEmbedEmbedder` and opens the pool from `DATABASE_URL` (as `rag_api`); if either fails, the app still starts and `/readyz` returns 503. Without `DATABASE_URL` it loads nothing and logs a warning, so CI's smoke test and the tests never load the real model.

Contract (agreed 2026-12-24):
- `POST /v1/search`, body `{"query": str, "groups": list[str], "user_id": str, "k": int = 5}`. `query` is stripped and must then be 1–2000 characters; `groups` at most 50 items, each 1–100 characters; `user_id` 1–200 characters; `k` 1–20. Response `{"index_version": str, "hits": [Hit fields]}`.
- `X-Request-ID`: kept if it matches `^[A-Za-z0-9._-]{1,64}$`, otherwise replaced by `uuid4().hex`; echoed on every response; set in `request_id_var`.
- One log line per search: `msg="search"` with `user_id`, `groups`, `k`, `query`, `latency_ms`, and `hits` as `[s3_key, version, chunk_index, distance rounded to 4 places]`. No chunk text, no vectors.
- `psycopg.Error` or a pool timeout during a search → 503 `{"detail": "retrieval unavailable"}` and `log.exception`. Not ready → the same 503.
- `GET /healthz` → 200 `{"status": "ok"}`. `GET /readyz` → 200 when the embedder is loaded and the pool is open, else 503.

- [ ] **Step 1: Write the failing tests:**
  - `tests/test_api.py` (no database; inject `FakeEmbedder` and a stub pool whose connection raises `psycopg.OperationalError`): 422 for a missing field, an empty or whitespace-only query, 51 groups, a 101-character group, `k=0` and `k=21` (Review Focus 3); request ID kept, replaced when invalid, generated when missing; 503 on a database error; `/healthz` 200; `/readyz` 503 when nothing is injected and `DATABASE_URL` is unset; the search log line has no `content` key and its `hits` hold no text.
  - `tests/db/test_api_db.py`: a real search through `TestClient` returns the support document's hit with all response fields.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the database tests and plain `pytest`. Expected: PASS.
- [ ] **Step 5:** Commit: "Serve search at POST /v1/search".

### Task 13: Evaluation, ported

**Files:**
- Copy then modify: `scripts/evaluate.py`, `tests/test_evaluate.py`; update `docs/` with a short `rag-v2-baseline.md` stub to be filled in Task 17

**Interfaces:**
- Consumes: `search`, `open_search_pool` (Task 11), the manifest (Task 2).
- Produces: `python -m scripts.evaluate` with the same report format as v1. Until plan 5 adds per-question groups, it searches with every group that appears in the manifest, so the permission filter never hides an expected document; say so in the report header.

- [ ] **Step 1:** Port the tests; add `test_eval_uses_every_manifest_group`.
- [ ] **Step 2:** Run. Expected: the new test fails.
- [ ] **Step 3:** Port `evaluate.py` onto `search()`.
- [ ] **Step 4:** Run `pytest`. Expected: PASS. With the local database filled in Task 10, run the evaluation and keep the output for Task 17.
- [ ] **Step 5:** Commit: "Port the recall evaluation to the search function".

### Task 14: Image and CI

**Files:**
- Create: `Dockerfile`, `.github/workflows/ci-cd.yml`

**Interfaces:**
- Produces: an image whose default command is `uvicorn src.search.api:app --host 0.0.0.0 --port 8000`, which also runs `alembic upgrade head` and `timeout … python -m src.ingest` when given those commands. The model is baked in, as in v1.
- Produces (CI, on a merge to `main`): image pushed to ECR; `deploy/image.env` with `IMAGE=<registry>/<repo>@<digest>` (by digest, so the ingest job runs exactly the code that was deployed); `deploy/config.env` with `RAW_DOCS_SOURCE=s3://${{ vars.RAW_DOCS_BUCKET }}` and `AWS_REGION`; `deploy/` zipped and uploaded to `s3://${{ vars.BUNDLE_BUCKET }}/${{ vars.BUNDLE_KEY }}`.

- [ ] **Step 1:** Dockerfile: v1's, plus `COPY alembic.ini` and `migrations/`, with the new CMD. `docker build -t rag-service .` locally; `docker run --rm -p 8000:8000 rag-service` → `/healthz` 200, `/readyz` 503 (no database), `POST /v1/search` 503. Expected: exactly those codes.
- [ ] **Step 2:** Workflow, from v1's: the test job starts the test database with the Task 4 command, then runs `TEST_PG_CONTAINER=rag-test-pg TEST_PG_PORT=55432 pytest` (database tests run in CI; slow tests still skip), and `shellcheck deploy/scripts/*.sh scripts/*.sh`. The build job builds, smoke-tests the three codes above, and on `push` checks the variables `AWS_ROLE_ARN`, `AWS_REGION`, `ECR_REPOSITORY`, `BUNDLE_BUCKET`, `BUNDLE_KEY`, `RAW_DOCS_BUCKET`, then pushes and uploads.
- [ ] **Step 3:** Validate the workflow file with `python -c "import yaml,sys; yaml.safe_load(open(sys.argv[1]))" .github/workflows/ci-cd.yml` and re-read every `${{ }}` expression against the variable list. The first real run happens on the PR (Task 17).
- [ ] **Step 4:** Commit: "Build the service image and run CI with the test database".

### Task 15: Deploy bundle

**Files:**
- Create: `deploy/appspec.yml`, `deploy/scripts/{pull,start,validate}.sh`, `deploy/systemd/rag-ingest.{service,timer}`

**Interfaces:**
- Consumes: `deploy/db/bootstrap.sql` (Task 4), the image commands (Task 14), `image.env` and `config.env` written by CI.
- Produces on the host (all under `/opt/internal-agent-rag/`, root-only `600` for every `.env`): `deploy/` (the bundle), `postgres.env` (only if this deploy creates the database container), `migrator.env`, `ingest.env`, `api.env`, each holding `DATABASE_URL=postgresql://rag_<role>:<password>@pgvector:5432/rag_service`. Docker network `rag-net`; containers `pgvector` (shared with v1 until plan 2) and `rag-api` (no host port); units `rag-ingest.service` and `rag-ingest.timer`.

`start.sh`, in order (spec §8, §9; every step safe to repeat):
1. Source `image.env` and `config.env`. Create `rag-net` if missing.
2. `pgvector`: if missing, create it from `pgvector/pgvector:1.0.0-pg16` with a generated superuser password in `postgres.env`, the `pgdata` volume, `--restart unless-stopped` and `rag-net`. If present, start it if stopped and connect it to `rag-net` if not connected; log its image and warn if it is not the pinned one (today's host runs v1's container; plan 2 hands it over).
3. Write each missing role env file with `openssl rand -hex 24`. Never print a password.
4. Wait for `pg_isready` through `docker exec`.
5. Bootstrap: `docker exec -i pgvector psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres`, with the three `\set …_password '…'` lines read from the env files and prepended on stdin, followed by `bootstrap.sql`.
6. Migrations: `docker run --rm --network rag-net --env-file migrator.env "$IMAGE" alembic upgrade head`, up to 3 attempts, waiting 1 s, 4 s, 16 s.
7. `docker rm -f rag-api`, then `docker run -d --name rag-api --restart unless-stopped --network rag-net --env-file api.env --env-file deploy/config.env "$IMAGE"`.
8. Install the units, `daemon-reload`, `enable --now rag-ingest.timer`.

`rag-ingest.service`: `Type=oneshot`; `EnvironmentFile=` the bundle's `image.env`; `ExecStart=docker run --rm --name rag-ingest --network rag-net --env-file …/ingest.env --env-file …/deploy/config.env -e IMAGE=${IMAGE} ${IMAGE} timeout --kill-after=60 3600 python -m src.ingest`; `TimeoutStartSec=70min` as a backstop; `ExecStopPost=-/usr/bin/docker rm -f rag-ingest` so a timed-out run never leaves its container behind (spec §7 rule 5). The timer: `OnCalendar=daily`, `Persistent=true`.

`validate.sh`: first fail if `docker port rag-api` prints anything (no RAG container may publish a host port; spec §8). Then a one-off `docker run --rm --network rag-net "$IMAGE" python -c …` that polls `http://rag-api:8000/readyz` (10 tries, 3 s apart), then posts `{"query": "refund", "groups": [], "user_id": "deploy-check", "k": 1}` and requires 200. On failure, print `docker logs --tail 50 rag-api` and exit 1.

- [ ] **Step 1:** Write the files, each line's reason in a comment as v1 does. Add a "Manual ingest runs" section to `README.md`: the one-off `docker run` (the same network, env files and image as the service) with `-e RETRY_PERMANENT=1` or `-e ALLOW_MASS_DELETE=1`, and when to use each.
- [ ] **Step 2:** `shellcheck deploy/scripts/*.sh`. Expected: no findings.
- [ ] **Step 3: Local dry run** on the Mac with Docker: a throwaway copy of `start.sh` with paths pointed at a temporary directory and the locally built image, run twice. Expected: both runs succeed; the second creates nothing new; `validate.sh` passes; `docker ps` shows `rag-api` without published ports. Remove the throwaway containers, network and volume afterwards.
- [ ] **Step 4:** Commit: "Add the deploy bundle for the RAG service".

### Task 16: AWS and GitHub setup (Chris)

**Files:**
- Create: `docs/aws-setup.md` (this repo's steps, written as Chris does them, as in v1's `docs/aws-setup.md`)

Chris does each step in the console or GitHub settings; Claude prepares the exact values and checks the result with read-only commands (`aws … describe/get/list`, `gh api`), never printing the account ID.

- [ ] GitHub: create the public repo `Internal_Agent_RAG` (no README). After the first push: protect `main` (pull request required, checks `test` and `build`).
- [ ] S3 raw-documents bucket: turn on versioning (spec round 1).
- [ ] ECR: repository `internal-agent-rag`.
- [ ] IAM: role `internal-agent-rag-github-actions`, trusted only for this repo's `main` branch with the immutable OIDC subject (look it up with `gh api repos/Chrishhh9874/Internal_Agent_RAG/actions/oidc/customization/sub`, as v1 did); allowed to push to `internal-agent-rag` and to put `rag/bundle.zip` in the bundle bucket.
- [ ] CodeDeploy: application `internal-agent-rag`, deployment group on the same EC2 instance, automatic rollback on failure. CodePipeline `internal-agent-rag-pipeline`: S3 source `rag/bundle.zip` → CodeDeploy. Confirm the instance role can read the pipeline's artifact bucket.
- [ ] GitHub variables: `AWS_ROLE_ARN`, `AWS_REGION`, `ECR_REPOSITORY`, `BUNDLE_BUCKET`, `BUNDLE_KEY=rag/bundle.zip`, `RAW_DOCS_BUCKET`.
- [ ] Data: run `scripts/upload_dataset.sh <bucket>` (history first, then current), then remove the four old keys `all/refund-policy-2024.pdf`, `all/refund-policy-2025.pdf`, `support/refund-sop-2024.docx`, `support/refund-sop-2025.docx`. Check with `aws s3api list-object-versions` that each of the two new keys has two versions.
- [ ] Commit `docs/aws-setup.md`: "Record the AWS setup for the RAG service".

### Task 17: Rollout and results

**Files:**
- Create: `docs/rollout-v1.md` (what was run, the outputs, what failed and how it was fixed), `docs/rag-v2-baseline.md` (filled in)

- [ ] **Step 1:** Chris says go; push `main` (first commit) and the branch; open the PR. CI must pass `test` (including the database tests) and `build`.
- [ ] **Step 2:** Chris merges. Check CodeDeploy, then on the host: `docker ps` (`rag-api` running, no ports), `systemctl list-timers rag-ingest.timer`, `sudo ls -l /opt/internal-agent-rag/*.env` (`-rw------- root`).
- [ ] **Step 3:** `sudo systemctl start rag-ingest.service`; `journalctl -u rag-ingest -n 5`. Expected: a `sync done` line with `added == 49` (17 company documents + 32 GitLab pages), `failed == 0`. Run it again: `skipped == 49`.
- [ ] **Step 4:** On the host, through a one-off container on `rag-net`: a search as a support-only user returns no hr document; `rag_api` cannot INSERT (`psql` in the `pgvector` container as `rag_api`).
- [ ] **Step 5:** v1 still works: `curl http://<host>/api/chat` returns sources as before (plan 2 switches it).
- [ ] **Step 6:** Run the evaluation on the Mac against a local database built from the same data; fill in `docs/rag-v2-baseline.md` and compare with v1's `docs/rag-v1-baseline.md`, noting that the version questions now have no 2024 distractors in the index (spec §11, finding 15).
- [ ] **Step 7:** Commit both docs: "Record the RAG service rollout and its first numbers".
