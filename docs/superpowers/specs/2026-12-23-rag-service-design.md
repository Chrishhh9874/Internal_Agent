# RAG Service Split and Single-host Availability: Design (Draft)

**Status:** draft. Brainstorming started 2026-12-23; schema v2 was decided on 2026-12-24 (sections 5–11). The open questions below are still open. Nothing here is built yet.
**Source:** mentor review on 2026-12-22. Notes are in the knowledge base: `Sessions/2026-12-22 RAG v1 Review - Schema, Logs & Service Split`.

## Why

The mentor's review of RAG v1 found these problems:

- The offline job, the online retrieval and the chat API live in one repo, one image and one deploy. Changing one line of ingest redeploys the whole service, and a failed deploy takes both down.
- The current `start.sh` runs `docker rm -f` on the old container before the new one is ready. Every deploy has a gap with no service. If the new container never gets healthy, the service stays down until CodeDeploy rolls back.
- The chat service talks to the database directly. The mentor wants the RAG side to expose an API that other services call.

## Principle: automate, then make failures easy to diagnose

Decided 2026-12-23. CI/CD exists to remove manual work.

- **Deploys, rollbacks and recovery need no person on the host.** When a step fails, the script undoes it by itself; nobody switches traffic back by hand.
- **Every automatic action leaves a trace.** That covers a rollback, a restart or a skipped switch. The trace is a log line with the request or deploy ID, and later a CloudWatch alarm, so the cause can be found without logging in to guess.

## Decided so far

### 1. Split: one RAG service owns both offline and online (approach B)

- A new repo is the RAG service. It holds the ingest job, the retrieval API (`/v1/search`), the schema, the embedding model and pgvector.
- The main service only calls the API. It no longer connects to the database and no longer loads the model.
- Why:
  - The vector index is a contract: the same model version, the same preprocessing, and the schema. One owner should hold it.
  - Only the RAG service knows the table layout.
  - This matches the mentor's points on the RAG service exposing an API.
  - Other agents can call the same API later, for example through an MCP server wrapped around it.
- Rejected:
  - **Split only the offline job.** The index contract would then live in two repos, and the main service would still connect to the database.
  - **Three repos** (ingest, retrieval, main). This splits the contract again and adds a pipeline.
  - **A monorepo with per-directory deploys.** The mentor asked for a separate repo.
- Not the reason: "every enterprise builds its own RAG service". Teams with a single consumer often call a search engine, or a managed knowledge base, directly.

### 2. Additions to v1

1. **Fail visibly.** If retrieval fails, the main service tells the user that retrieval is unavailable. It must not answer without sources as if nothing happened. This becomes critical once an LLM is attached.
2. **Filter by permission.** Retrieval filters by permission before ranking. Today `src/db/search.sql` does not filter by `allowed_groups` at all. The filter and who proves the caller's groups are decided in section 8.
3. **Version the contract.** The API path is versioned (`/v1/...`), and the schema records which embedding model produced each vector.
4. **Request ID.** Every request carries a request ID, and every hop logs it: nginx-main, main, nginx-rag, rag.

### 3. Availability: everything on the single EC2, with every claim measured (option 1)

- Ingest gets CPU and memory limits.
- Deploys bring up the new replicas first and switch traffic only once they are ready.
- The main service and rag-api each run 2 replicas.
- A new host can be brought up by automation.
- Rejected:
  - **Multiple hosts:** ALB + 2 EC2 in 2 AZs + RDS + ingest on Fargate or Lambda. It costs money every hour it runs. It stays in this document as the production path.
  - **Moving only ingest off the host:** for now, because it needs extra IAM, extra networking, and the database reachable inside the VPC.

### 4. Implementation: deploy scripts plus one nginx per service, blue/green (option A)

- Rejected:
  - **Docker Swarm:** rarely used in industry, and the ingest schedule would still need systemd.
  - **k3s:** a new tool to learn now and about 2–3 extra days. Revisit after 2027-01-13.
- In production this would be ECS or EKS. Here we build the same mechanisms by hand so each one can be explained.

### 5. Schema v2, round 1: document identity, versions, IDs (decided 2026-12-24)

**Requirements behind it**
- From the mentor:
  - Document uniqueness is by design: name + version.
  - Decide whether old and new versions are both stored.
  - A retry must not write a document twice.
  - Chunks reference the document key.
- From Chris:
  - An older version can still matter, so it stays in the database.
  - No manual version review.
  - No UUIDs yet, but keep the door open.
  - No duplicated facts.
  - Updating a file should not touch fields in two tables.

**`documents`: one row per document, holding facts shared by all its versions**
- `id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY`. Numbers come from the database, are never set by hand and are never reused.
- `s3_key text NOT NULL UNIQUE`. The path is the identity: new content uploaded to the same path is a new version of the same document.
- `title`, `allowed_groups`. A permission change edits this one row, and every version follows. (Later rounds add `sensitivity`, `source_url` and `deleted_at`; round 5b dropped `department`, which is derived from the path.)
- Changes only when a document first appears, when its manifest-level attributes change, or when it is deleted.

**`document_versions`: one row per distinct content at a path, never overwritten with other content**
- How "an older version stays in the database" is met (changed in round 5c, section 11): the version row stays, and the original file stays in the S3 bucket's version history. Only the current version keeps chunks.
- `id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY`.
- `document_id bigint NOT NULL REFERENCES documents (id)`.
- `version_no integer NOT NULL`: 1, 2, 3, … assigned by the ingest job.
- `content_sha256 text NOT NULL`: same content means same version, so a retry or a re-upload adds no row.
- `s3_version_id` was dropped in round 5b (section 10): no code reads it, and the S3 version ID goes to the ingest log instead.
- `status`: `indexed`, `failed_transient` or `failed_permanent` (round 5c merged `failure_kind` into it).
- `pipeline_version integer NOT NULL`: the loader and chunker version that produced the chunks (round 5c). Ingest reprocesses a current version whose number is lower than the code's.
- `is_current boolean NOT NULL`: the version that search uses. Which version is current is decided by the round-3 rule (section 7), not by the highest number.
- Constraints:
  - `UNIQUE (document_id, version_no)`
  - `UNIQUE (document_id, content_sha256)`
  - a partial unique index `UNIQUE (document_id) WHERE is_current`, so each document has at most one current version.

**How an update works** (revised in round 5c, section 11)
0. **Manifest first.** A missing or unparseable `manifest.json` stops the run before any write. Every file needs an entry with a non-empty `allowed_groups` and a `sensitivity`; nothing is defaulted. Valid metadata is written to `documents` in its own transaction, before any content work, so a permission change applies even if the content then fails. An invalid or missing entry takes an already searchable document out of search (its current version is unset and its chunks deleted) and raises the document-failure alarm; a new file with an invalid entry is not indexed. Once the entry is fixed, step 1's revert path brings the document back.
1. Hash the downloaded file.
   - It matches the **current** version, and that version's `pipeline_version` is up to date: skip.
   - It matches **another indexed** version of this document: a revert. Reprocess that version into its existing row (it has no chunks, because only the current version keeps them) and make it current.
   - It matches a **failed** version: apply the round-3 retry rules to that row.
   - (Corrected 2026-12-24: the first draft said to skip on any match, which would ignore a revert and leave the index disagreeing with S3.)
2. Otherwise this is new content and gets the next `version_no`.
3. Before processing, the version row is written (or updated) as `failed_transient` with `failed_attempts + 1`, and committed. A crash or a kill therefore still counts as a failed attempt. The current version is the exception, since it must stay `indexed` (a pipeline reprocess): only its `failed_attempts` goes up, and giving up on it means setting `failed_attempts` to 3 while it stays current with its old chunks (plan-time ruling, 2026-12-24).
4. On success, one transaction writes the chunks, marks the version `indexed` with `failed_attempts = 0`, unsets the old current version, deletes the old version's chunks, then sets the new version current. Unset comes before set, as two statements: the partial unique index is checked row by row and cannot be deferred, so a single `UPDATE … SET is_current = (id = X)` fails.
5. On failure, the version stays `failed_transient` or becomes `failed_permanent` (round-3 rules), and the previous version stays current and searchable. This removes today's behavior, where `mark_failed` drops the old chunks.

To read "current version per document", join the two tables. There is no view: the one search function writes the join (round 5b).

**Rejected**
- **Filename as identity:** the same filename can exist in different folders, and those documents would merge.
- **A manifest `doc_key`:** someone has to fill it in for every file. The path already identifies a document when a new version is uploaded to the same place.
- **One table with a row per version:** document-level facts, such as permissions, would repeat on every version row.
- **A current-version pointer on `documents`:** every update would touch two tables, and two places would have to agree.
- **`etag` as the version:** it is not a content hash for multipart or SSE-KMS uploads. (Round 5c: there is no ETag column either. Every run downloads and hashes every object, which is cheap at today's 51 files; add a last-seen ETag column when the daily download gets expensive.)
- **UUID primary keys:** nothing outside the database stores IDs today, and uniqueness comes from the constraints. To add one later, use expand/contract: add a `public_id uuid` column beside the `bigint` key and backfill it, so the primary key and foreign keys stay as they are.

**Follow-on changes**
- Turn on versioning for the raw-documents S3 bucket.
- Restructure the sample data: the 2024 and 2025 refund policies, and the two refund SOPs, become successive uploads to one path each, and their titles lose the dates, which would be wrong once one path holds both versions (round 5c).
- The RAG API returns stable business identifiers, never internal `bigint` IDs: `s3_key`, `version` (the first 12 hex characters of `content_sha256`, the same on every host) and `chunk_index`. `version_no` is for display only, because it is numbered per database and a rebuilt host renumbers it (round 5c).
- Ranking of identity sources: a source-system ID > the path > the filename. S3 offers no ID other than the key, so a rename or move counts as a new document; accepted for now.

**Still open, for later rounds**
- **Round 2:** the chunk and embedding tables; whether `sensitivity` belongs to the document or the version; deletion as a hard delete or a tombstone (which decides whether a re-added path gets its old ID back).
- **Round 3:** ingest runs, retries, concurrency and where errors go; whether "current" follows the effective date (`version_date`) or the latest successful version.
- **Round 4:** security.
- **Round 5:** migrations and the full DDL.

**How the three tables relate**
- `chunks.version_id` → `document_versions.id` → `documents.id`: one document has many versions, and one version has many chunks. This is the common page → revision → content layout; MediaWiki, for example, stores pages, revisions and revision content this way.
- Each level holds facts that exist once at that level:
  - which document it is and who may see it;
  - which content, and whether it succeeded;
  - which piece of that content.
- A two-level layout would repeat version facts on every chunk. Switching the current version would then rewrite every chunk of two versions instead of two rows, and a failed version with no chunks would have nowhere to be recorded.
- PostgreSQL does not index foreign-key columns automatically. Here the unique constraints `(document_id, version_no)` and `(version_id, chunk_index)` start with the foreign-key column, so their indexes also serve the joins.
- If search ever needs fewer joins at large scale, the read path gets a denormalized search table or a vector store, rebuilt from these tables. The tables themselves stay the source of truth.

### 6. Schema v2, round 2: embeddings, permissions, deletion (2026-12-24)

**Permissions and sensitivity live only on `documents` (decided)**
- `allowed_groups` and `sensitivity` are stored once, on `documents`. Chunks no longer carry copies, and search joins chunk → version → document.
- Why:
  - Round 1 put permissions in one place.
  - A copy on every chunk of every version means a permission change must touch all of them, and one missed row can leak an old version.
  - At a few thousand chunks the join costs milliseconds; R6 measures it.
  - If scale ever demands it, build a dedicated search table rebuilt in one transaction, or move to a search engine that keeps metadata on the vector.
- `sensitivity` is the human label from the manifest, which is a statement about the whole document. Its reader: the search API returns it, and the main service's sensitivity-based model routing (Decision Log) reads it once an LLM is attached (round 5c). When an SLM classifier arrives, add a version-level `classified_sensitivity` column (expand/contract), and use the stricter of the two.

**Deletion is a tombstone first, a purge later (decided)**
- `documents.deleted_at timestamptz`. A source file that disappears sets it, and the same transaction unsets the current version and deletes its chunks (round 5c), so a later failed restore cannot bring withdrawn content back. Version rows stay.
- If the file comes back at the same path, the next run clears `deleted_at`: the same `id` and its history return. Identical content goes through the revert path (reprocessed); other content becomes a new version.
- A purge hard-deletes documents tombstoned for more than 30 days, cascading to versions and chunks. It runs inside the ingest run, under the same advisory lock (round 5c), so it cannot race an ingest of a path that just came back.
- The same path handles an immediate hard delete when compliance requires it (for example personal data), together with every S3 object version.
- Mass-deletion guard (revised in round 5c): if a run would tombstone more than 5 documents and more than 20% of them, it holds back the tombstones only, applies every other change (new files, new versions, permission changes) and alarms. A one-run override (`ALLOW_MASS_DELETE=1` on a manual run) is logged. Mass deletion is the one place where a person confirms. This generalizes today's empty-listing guard; a wrong prefix is also stopped earlier, because the manifest is then missing (round 1, step 0).
- This matches S3: deleting an object in a versioned bucket adds a delete marker, and the old versions stay.

**Embeddings: a column per model on `chunks` (decided 2026-12-24)**
- Three rules for any model switch. They are the common pattern behind index-alias swaps in Elasticsearch and OpenSearch and new indexes or namespaces in vector databases:
  1. Never overwrite in place: the new set is built beside the old one.
  2. Switch in one place, atomically: the RAG service changes the query encoder and the column it reads in the same deploy.
  3. Keep the old set until the new one is confirmed: rollback means changing the setting back.
- **The rule behind it:** one search uses one model. The question and every vector it is compared with must come from the same model, so a search never mixes models.
- The design question is how to move from one model's vectors to another's without a period where search is broken or silently wrong. Rebuilding in place takes about 70 s at today's size, but hours at enterprise size. So build the new set beside the old one, then switch: the same blue/green idea as deploys.
- **Today:** the vector stays a column on `chunks`, and the column name says which model produced it: `embedding_bge_small_en_v15 vector(384)`. No vector index for now; round 4 says when to add HNSW.
  - Every column has a fixed dimension, and the query names the column, so two models cannot be mixed in one search.
  - The RAG service reads the column named by its active-model setting (checked against a whitelist), and the API reports it as `index_version`.
- Switching models:
  1. A migration adds a nullable column for the new model, plus its index if the old column has one.
  2. A backfill fills it while search keeps using the old column. From this migration on, ingest writes every model column that exists, until the old one is dropped, so switching back still finds the old column filled. The backfill runs inside the ingest run, under the same lock (round 5c).
  3. Once no chunk has the new column empty, the active-model setting and the query encoder change together in one deploy. Only current versions have chunks (round 5c), so this covers everything a search can reach; a later revert is reprocessed and gets every column.
  4. Later, a contract migration drops the old column and sets the new one `NOT NULL`.
- **Rejected for now:**
  - **A separate 1:1 embeddings table** (a table per model, keyed by `chunk_id`). With one model it is the same primary key as `chunks`, so it only adds a join. Revisit when the backfill's row rewrites start to bloat `chunks` at large scale, or when vectors move to a dedicated vector store.
  - **One `chunk_embeddings` table with a `model` column.** A query that forgets `WHERE model = …` compares vectors from different models. With same-size vectors that gives wrong results with no error.
  - **A temporary table for the new vectors, then copying them back over `chunks`.** It breaks all three rules:
    - The switch is split between the database (the copy) and the service (the encoder), so for a while one model's question vectors meet the other model's document vectors.
    - A new dimension needs `ALTER COLUMN TYPE`, which rewrites and locks the table and rebuilds the index.
    - The old vectors are gone, so a rollback means recomputing them.
    - It does not save space either: old rows, new row versions and the temporary table coexist until VACUUM.

    The good half of the idea, building beside the old set, is kept. Reading from a new table instead of copying back would also follow the rules; a new column was chosen so the search SQL keeps one shape.
- A change of loader or chunking code needs no side-by-side copies. The code raises `pipeline_version` (round 5c); ingest then reprocesses each current version with a lower number, replacing its chunks in one transaction, and retries each `failed_permanent` version once. The query side does not depend on how the text was split, only on which model encodes the question.

### 7. Schema v2, round 3: failures, retries, concurrency, current version (2026-12-24)

**Rule for what goes in the database (decided):** a table or column exists only if code reads it to make a decision, or a user queries it. Things only a human reads while debugging go to logs.

**Where failures are recorded (decided)**
- No `ingest_runs` table. It would repeat what the logs already say:
  - Run timing and counts are in the existing `sync done: added=… failed=…` line.
  - "Which run processed this version" is a log search by path.
  - Freshness is a CloudWatch metric.
  - Concurrency uses an advisory lock, not a row.
- Add the table only when code reads run history: an admin page, a "last updated" time shown in the UI, or checkpoints for multi-hour runs.
- `last_error` is dropped. Full error text goes only to structured JSON logs. Every line carries `run_id`, the path, `version_no` and the S3 version ID; each run's first line carries the image digest and `pipeline_version` (round 5c).
- `document_versions` keeps only the state the next run reads (revised in round 5c):
  - `status`: `indexed`, `failed_transient` or `failed_permanent`;
  - `failed_attempts` (consecutive failed attempts);
  - `pipeline_version`.
  - Dropped in round 5c: `failure_kind` (merged into `status`) and `processed_at` (only a person debugging read it; the logs carry the time).
- Alarms:
  1. A run fails or crashes.
  2. One or more documents fail, including a document taken out of search by a manifest error.
  3. Heartbeat: no "run succeeded" metric for 26 hours, with missing data treated as breaching.
- The heartbeat answers "what if the error happens before anything is written". A job that cannot reach the database still logs, but a job that never starts logs nothing, and only the missing heartbeat shows it.
- CloudWatch log retention is set (proposed: 30 days). Longer audit needs go to an S3 archive, not the database.

**Retries (decided)**
1. Within a run, a transient error (connection drop, timeout) is retried up to 3 times, after 1 s, 4 s and 16 s (exponential backoff). Permanent errors (a corrupt file, a bad manifest entry) are not retried.
2. Across runs, transient failures are retried automatically. A permanent failure is retried only after the file's content or its manifest entry changes, or once after `pipeline_version` rises, so one bad file does not alarm every day.
3. An error that cannot be classified counts as transient. After 3 consecutive failed attempts on the same version it becomes permanent and raises an alarm, so nothing retries forever. The attempt row is committed before processing (round 1, step 3), so a crash or an out-of-memory kill counts too.
4. Retries never duplicate data: the round-1 unique constraints guarantee it.
5. Every run has a time limit of 1 hour, enforced inside the container (`timeout 3600 python -m …`). systemd's `RuntimeMaxSec` does not apply to a oneshot service, and its `TimeoutStartSec` only kills the `docker run` client while the container keeps running; so `TimeoutStartSec` is a backstop with `ExecStopPost` removing the container (plan-time ruling, 2026-12-24). A hung parse is killed, counts as a failed attempt and releases the lock. Parsing in a separate process with its own time and memory limits is postponed until a real crash or hang, or until files come from outside the company (round 5c).
6. A manual switch retries what was given up (decided 2026-12-28). When the cause was on our side, for example three days of S3 timeouts or a broken model, the files are fine but stay `failed_permanent`: their content, manifest entry and `pipeline_version` have not changed, so rules 2 and 3 never retry them. A manual ingest run with `RETRY_PERMANENT=1` processes every given-up version once (a `failed_permanent` row, or a current version whose reprocess was given up), and logs a warning with the count. A version that fails again goes back to `failed_permanent`. Like `ALLOW_MASS_DELETE`, the scheduled run never sets it; a person sets it for one run after fixing the cause, instead of editing the database by hand.

**Concurrency: runs queue up (decided 2026-12-24, after Chris's suggestion)**
- Two runs must take turns; they do not happen to take turns on their own.
  - Each run is started by a different trigger and does not know about the other.
  - Without coordination, both list S3 and both see the same new version, so both compute the embeddings (double CPU). Both then insert the same `version_no`, and one hits the unique constraint, which shows up as a false failure and an alarm.
- **Queue, do not skip.** The job takes a blocking PostgreSQL advisory lock (`pg_advisory_lock` with a fixed key) on a dedicated connection that it holds for the whole run.
  - A second run waits, then runs after the first. It finds almost nothing to do, because hashes are compared first, but it still catches any file that changed after the first run listed S3.
  - Skipping instead would leave such a change waiting for the next day, and would drop an event outright once event-based ingest exists.
  - The wait has a limit (proposed: 30 minutes). After that the job logs a warning and exits, so waiting runs cannot pile up.
- The lock belongs to the database session. If a process dies, its connection closes and the lock is released, so no stale lock is left behind.
- Second layer: even without the lock, the round-1 unique constraints stop two runs from writing duplicate or conflicting rows.
- **When event-based ingest arrives** (S3 event → SQS → worker), the unit to serialize is one document, not the whole job: an SQS FIFO message group per path. Two uploads of the same file are then processed in order, and different files still run in parallel.

**Current version rule (decided 2026-12-24)**
- **Current = the version whose content matches the latest S3 object at that path, provided it processed successfully and its manifest entry is valid (round 5c).** If the newest content failed, the previous current version stays and the failure alarm fires.
- S3 is the source of truth, and the index mirrors what S3 says is latest. This rule decides by S3's order, not by which processing happened to finish last. Two quick uploads therefore cannot leave the older content current.
- A revert (uploading content identical to an older version) makes that older version current again.
- **Who decides that a text is history:** the person who publishes. Uploading new content to a path declares the previous content there superseded. The system defines history mechanically as any version that is not current at its path, and never guesses from content whether an older text is still in force. Guessing wrong would hide a valid policy with no error. A wrong upload is undone by uploading the previous content again (a revert).
- **One path has one "latest".** If an older text must stay in use and be edited on its own (for example a policy that still applies to an older customer cohort), it is not an old version: it is a separate document at its own path. Uploading the corrected old text to the shared path would make it the latest in S3 too, so the index following it is correct behavior, not a bug.
- `version_date` is copied from the manifest onto the version row for display only (for example "effective 2025-07-01" in sources). It does not decide which version is current. A manifest change to `version_date` updates the current version's row; it is part of manifest-change detection (round 5c).
- Process rule: a new version is uploaded when it takes effect. If the business needs to upload ahead of time, add `effective_from` and let the daily job switch on that date (expand/contract).
- Rejected for now: switching on an effective date filled in by hand. Somebody has to enter a correct date for every upload, which goes against the automation principle, and a wrong date would hide the policy actually in force with no error.

### 8. Schema v2, round 4: security (decided 2026-12-24)

**Database accounts: one per job, and no app uses the superuser (decided)**
- Today both the API and ingest connect as `postgres`, the superuser (`docs/aws-setup.md`). A superuser can read or drop anything. It can also run shell commands with `COPY … TO PROGRAM`: they run inside the database container as the `postgres` OS user, not on the EC2 host, but they can reach the data files and the container's network.
- Accounts:

  | Account | Rights | Used by |
  |---|---|---|
  | `rag_migrator` | Owns the tables; runs DDL | Deploy-time migrations only |
  | `rag_ingest` | SELECT, INSERT, UPDATE, DELETE on the tables; no DDL | The ingest job |
  | `rag_api` | SELECT only | The retrieval API |
  | `postgres` | Everything | The bootstrap step only |

- Grants are part of the migrations. `ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator` grants new tables automatically, so a new table cannot be left without grants.
- Why ingest is separate from the migrator: ingest parses PDF and DOCX files it did not create (pypdf and python-docx in `src/rag/loaders.py`). If a malicious file compromises it, it can change rows but cannot change the schema or reach a shell in the database container.
- Fallback if three accounts prove too costly: merge the migrator and ingest into one owner account. The two main gains, a read-only API and no superuser in the apps, remain.
- **What this protects, and what it does not:**
  - It protects integrity against app-level failures: a code bug, SQL injection or a compromised container. The API cannot change or delete data, and ingest cannot change the schema.
  - It does not protect confidentiality. `rag_api` can still read every document; that rests on the permission filter below and on parameterized queries.
  - It does not protect against root on the EC2 host, where every password lives in root-only env files.
- **Consequences:**
  - Ingest no longer applies the schema when it starts (`apply_schema` in `src/rag/pg_store.py`). Schema changes become deploy-time migrations run as `rag_migrator` (round 5).
  - `CREATE EXTENSION vector` needs the superuser. The extension is not marked trusted: `vector.control` in `pgvector/pgvector:pg16` (pgvector 1.0.0, PostgreSQL 16.16) has no `trusted = true`. The bootstrap therefore creates the database, the extension and the three accounts with no manual step. It runs at the start of every RAG deploy and every step is idempotent (round 5c), so an interrupted bootstrap repairs itself on the next deploy. `rag_migrator` owns the database, so it can create tables in its `public` schema.
- Mentor questions:
  - "Can a compromised API change data?" No. It can only read.
  - "And a compromised ingest?" It can change document rows, but not the schema or the accounts.
  - "Why not use `postgres`?" It is a superuser and can run commands inside the database container.

**Permission filter: in the one search function, with tests (decided)**
- Retrieval goes through one function, the only code that reads chunks. Its SQL has three conditions: the caller's groups overlap `allowed_groups`, the document has no `deleted_at`, and the version is current.
- **`all` means every signed-in user.** It is not a group that SSO sends. The search function adds `all` to the caller's groups, in this one place. A signed-in user with no department group sees only `all` documents, so a missing group fails closed. Unauthenticated requests never reach the RAG service. Today 8 of the 19 sample documents are `["all"]`.
- `allowed_groups` must not be empty (`CHECK (cardinality(allowed_groups) > 0)`). An empty list would hide the document from everyone, so ingest rejects that manifest entry as a permanent error. More generally, the manifest is the only source of permissions (round 5c): every file needs an entry with explicit `allowed_groups` and `sensitivity`, nothing is defaulted from the folder, and a missing `manifest.json` stops the run (round 1, step 0).
- Tests:
  1. `rag_api` cannot INSERT, UPDATE or DELETE.
  2. `rag_ingest` cannot CREATE TABLE.
  3. A support-only user gets no hr chunk.
  4. A user with no groups gets only `all` documents.
  5. A tombstoned document is not returned.
  6. Chunks of a version that is not current are not returned.
- **Rejected for now: PostgreSQL row-level security (RLS).**
  - What it would add: a query written later that forgets the filter is still filtered by the database.
  - What it would not add: protection against SQL injection. The usual design passes the user's groups in a session setting, and `rag_api` can change that setting itself. Parameterized queries are the defense against injection.
  - Superusers and table owners bypass it, so it only works once the accounts above exist.
  - Costs: the groups must be set per transaction (`SET LOCAL`) because pooled connections are reused; chunks need a policy that joins to documents; an empty result does not show whether the policy or the data caused it.
  - Add it when a second query path appears, or a second caller that queries the database directly.

**Vector index: none until a measured need (decided 2026-12-24; replaces "with an HNSW index" in round 2)**
- Today there is no vector index. Search computes the distance to every chunk (287 in `docs/rag-v1-baseline.md`), so the filter is exact.
- HNSW filters after the index scan: pgvector takes `hnsw.ef_search` candidates (default 40) from the index, then applies WHERE. Since round 5c only current versions keep chunks, so the permission filter is the one that removes rows. A user who can see only a few documents could still get fewer than k results, or none, with no error.
- Rule: add HNSW when search latency exceeds a budget set from the R6 measurement. When it is added, turn on iterative scans (`SET LOCAL hnsw.iterative_scan = strict_order`, pgvector 0.8.0 or later), which keep scanning until enough rows pass, up to `hnsw.max_scan_tuples`. Add a test that a user who can see only a few documents still gets k results.
- Pin the pgvector image to a version (`pgvector/pgvector:1.0.0-pg16`, the version in today's local image; checked 2026-12-24) instead of the moving `pg16` tag, so every host runs the same pgvector. Iterative scans need 0.8.0 or later; this is also part of new-host reproducibility.

**Who the caller is: the main service vouches, and only it can reach RAG (decided)**
- The chain:
  1. The user signs in with company SSO (Cognito in the demo, per the Decision Log).
  2. The main service verifies the token and reads the user's groups.
  3. Main calls RAG with the user ID and the groups.
  4. RAG filters by those groups.
- RAG trusts the groups main sends, because only main can reach it:
  - The RAG nginx and replicas publish no host port.
  - There are two Docker networks. One holds nginx-main and the main replicas. The other holds the main replicas, nginx-rag, the RAG replicas, ingest and pgvector. Only the main replicas join both, so nginx-main cannot reach RAG.
  - Deploy validation fails if any RAG container publishes a port.
- Why this is enough on one host: apart from main and RAG's own nginx, the only containers on the RAG network are ingest and pgvector. Both can already read the database directly, so forged groups would give them nothing more.
- Until login exists, the main service uses one demo identity from its configuration (for example only `support`). A request can never choose its own groups. Tests call RAG directly with different groups to prove the filter. Once login exists, main reads the groups from the verified token.
- **Rejected for now:**
  - A shared service token between main and RAG. On one host it guards nothing the networks do not.
  - RAG verifying the user's token itself (main forwards the JWT). It needs login first.
- Trigger: when RAG moves to another host or gets a second caller (for example another agent), RAG verifies the user's token itself. This is preferred over a service token, because RAG then takes no caller's word for the groups.

**Database passwords: generated on the host at bootstrap (decided)**
- Today `app.env` is typed by hand from `docs/aws-setup.md`. It is the remaining manual step for secrets, and with the 4a accounts there are four passwords.
- The new-host bootstrap generates each password at random and writes root-only env files (mode 600). Each service gets only its own account's password, and nobody needs to know any of them. An existing env file is kept, and the bootstrap sets each account's password from it (`ALTER ROLE … PASSWORD`), so a rerun changes nothing.
- Why this is enough: a new host starts with an empty database that ingest rebuilds from S3, the source of truth, so no password has to outlive its host.
- Passwords never appear in the repo, the image or the logs.
- Rejected for now: SSM Parameter Store. Trigger: the first secret that cannot be generated on the host (most likely an LLM API key), or a database that moves off the host (RDS) or is shared by several hosts.

**Rules (decided)**
- Logs never contain document text, chunk text or vectors. A retrieval log line carries the request ID, the user, the groups, the returned `s3_key` / `version` / `chunk_index` with distances, and the latency. Today's code already logs none of the forbidden items.
- The user's question is logged, kept for the CloudWatch retention from round 3 (proposed: 30 days).
  - Reproducing a wrong answer needs it, and evaluation v2 needs real questions.
  - Questions can contain personal information (for example someone asking about their own sick leave), so read access to the logs is limited to the people who operate the service.
- Vectors are as sensitive as the text. Morris et al. (2023), "Text Embeddings Reveal (Almost) As Much As Text", recovered 92% of 32-token inputs exactly from their embeddings. Vectors are never logged or exported, and backups are protected like the text.
- SQL uses parameters only. The one name that cannot be a parameter, the embedding column, comes from the whitelist and is composed with `psycopg.sql.Identifier`.

**Encryption: current state**
- S3 encrypts new objects by default (SSE-S3, since January 2023).
- EBS, checked 2026-12-24 (`aws ec2 describe-volumes`, `aws ec2 get-ebs-encryption-by-default`): today's root volume is not encrypted, and EBS encryption by default is off in us-east-2.
  - An existing volume cannot be encrypted in place, so this one is not migrated. Migrating means a snapshot, an encrypted copy and a root-volume swap with downtime, and this host is replaced by an automated one when R9 runs. Its data is rebuildable: the documents are samples, and the database is rebuilt from S3.
  - EBS encryption by default was turned on for us-east-2 on 2026-12-24 (`get-ebs-encryption-by-default` returns `true`). It affects only volumes created afterwards. New-host automation checks that it is on, and R9 checks that the new host's volumes are encrypted.
  - What it protects: the disk and its snapshots, for example a snapshot shared by mistake or copied by someone with AWS access. It does not protect a running host: the operating system and the containers read decrypted data as usual.
- Inside the host, main → RAG and RAG → database traffic never leaves the machine, so there is no TLS for now. Add it when traffic crosses hosts or the database moves to RDS.
- Public traffic is plain HTTP on port 80. Login requires HTTPS: tokens sent over plain HTTP can be captured, and Cognito callback URLs must use HTTPS (only localhost is exempt). HTTPS usually needs a domain, which reopens the "no domain" choice in the Decision Log (see Open questions).

**Known gap, accepted for now**
- The metadata hop limit is 2 so that the ingest container can get the instance role's credentials. As a result every container on the host can get them, including the RAG API, which needs no AWS access. The role can read the raw-documents bucket and the deploy bundles, and pull images.
- A compromised API could read every raw document from S3. It can already read every document from the database, so no new document is exposed.
- Closing the gap means blocking the metadata address for each container that needs no AWS access, a rule that is easy to get wrong. Revisit if the role gains any write permission.
- **Not in this round** (each has its trigger above): RAG verifying tokens, a service token, mTLS, SSM, customer-managed KMS keys, database TLS, blocking the metadata address.

**Mentor questions (round 4b)**
- "How does RAG know the user is in HR?" Main verifies the SSO token and passes the groups. RAG trusts only main, because only main can reach it. Once RAG has other callers, it verifies the token itself.
- "What if someone calls RAG directly and claims to be in HR?" They cannot reach it: RAG has no host port and is not on nginx-main's network, and deploy validation checks this.
- "Are vectors sensitive?" Yes. Text can be recovered from them, so they are treated like the text.
- "Where are the passwords?" Generated at random when a host is set up, kept only in root-only files, never in the repo, the image or the logs.

### 9. Schema v2, round 5a: migrations (decided 2026-12-24)

**Why `CREATE TABLE IF NOT EXISTS` is not enough:** it creates missing tables but never changes an existing one. Round 2's model switch adds a column to `chunks`; on a host where `chunks` exists, the whole statement is skipped, the column never appears, and nothing reports an error. It also leaves no record of what changed when.

**Tool: Alembic, with migrations written as plain SQL (decided)**
- Each migration is a file in the repo, reviewed in a PR. Its body is SQL run through `op.execute`; there are no ORM models. pgvector types and partial unique indexes are written by hand anyway.
- Alembic orders the migrations and records the applied revision in `alembic_version`.
- Added in `env.py` (about 10 lines): an advisory lock, so two migration runs never overlap (same mechanism as ingest in round 3, different key), and `SET lock_timeout = '5s'`.
- New dependencies: `alembic` and `sqlalchemy`, used only by migrations. The service itself keeps using psycopg.
- Rule: a migration that has been applied is never edited. A change is a new migration. Alembic does not detect edits, so review enforces this.
- **Rejected:**
  - A hand-written runner (about 80 lines). No dependencies and every line is ours, but transaction and locking edge cases would need our own tests, and it is not a tool a reviewer recognizes.
  - dbmate. Plain SQL files, but a separate Go binary in the image, less widely known, and no lock either.

**Forward only, expand then contract (decided)**
- During a blue/green switch, old and new code run against the same database. So one deploy only adds: tables, nullable columns or columns with defaults, indexes. Dropping or renaming happens in a later deploy, once the old code is gone. A rename takes three steps: add the new column, switch the code to it, drop the old column in a later deploy.
- No downgrade migrations. A code rollback is the blue/green switch back, and the old code runs on the expanded schema. Undoing a schema change is a new forward migration. Downgrade scripts are rarely run, so they are rarely correct, and dropping a column also drops the data written since.

**Rules (decided)**
1. Migrations run only in the RAG deploy, before the new replicas start, as `rag_migrator`, in a one-off container on `rag-net`. If they fail, the deploy stops and the old replicas keep serving.
2. One deploy's migrations run in one transaction (Alembic's default on PostgreSQL), so a failure leaves nothing half-applied. The exception is `CREATE INDEX CONCURRENTLY` (for HNSW later), which cannot run in a transaction and is marked with Alembic's `autocommit_block`.
3. `lock_timeout` is 5 s. DDL needs the strongest table lock, and while it waits in the queue every later query on that table waits behind it, so a migration stuck behind ingest would stall search. On a timeout the step is retried with the round-3 rule: up to 3 attempts with growing waits, then the deploy fails and alarms.
4. CI builds an empty database with every migration, then runs the database tests. The tests use the production schema, and this also proves a new host can start from nothing.
5. The bootstrap (superuser: database, extension, accounts) is separate and runs first, on every RAG deploy, idempotently (round 5c). Migrations handle tables, indexes and grants.
6. Data: small transformations go in the same migration; large backfills run as separate batched jobs (round 2's embedding backfill). Everything can be rebuilt from S3 as a last resort. v1 is not migrated: the new service starts with a new, empty database, ingest rebuilds it from S3 (about 70 s today), and the v1 database is dropped after the switch.

**Not now:** downgrade migrations, tools that automate expand/contract (for example pgroll), squashing old migrations, manual approval of migrations before deploy.

**Mentor questions (round 5a)**
- "The schema changed. What about existing data?" Rule 6. In the worst case everything is rebuilt from S3.
- "What if a migration fails half-way?" One transaction: it rolls back, the deploy stops, the old version keeps serving, and an alarm fires.
- "Old and new code run together during a deploy. Does the schema fit both?" Expand then contract: a deploy only adds.
- "How do you roll back?" Code by switching blue/green back; the schema only moves forward, with a new migration to undo a change.
- "Why Alembic without an ORM?" The vector type and partial indexes need hand-written SQL anyway. Alembic only orders migrations and records which ones ran.

### 10. Schema v2, round 5b: full DDL (decided 2026-12-24, revised after the round-5c review)

Rounds 1–5c written out as SQL. Both versions were run in throwaway `pgvector/pgvector:pg16` containers (results below).

**Bootstrap (superuser, at the start of every RAG deploy)**

```sql
-- Runs at the start of every RAG deploy as the superuser; every statement is safe to repeat.
-- The bootstrap script keeps the generated passwords in root-only env files and passes them
-- in as psql variables; they never appear in the repo.
SELECT format('CREATE ROLE %I LOGIN', r)
FROM unnest(ARRAY['rag_migrator', 'rag_ingest', 'rag_api']) AS r
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r) \gexec
ALTER ROLE rag_migrator PASSWORD :'migrator_password';
ALTER ROLE rag_ingest   PASSWORD :'ingest_password';
ALTER ROLE rag_api      PASSWORD :'api_password';
SELECT 'CREATE DATABASE rag_service OWNER rag_migrator'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'rag_service') \gexec
\connect rag_service
CREATE EXTENSION IF NOT EXISTS vector;  -- not marked trusted, so only the superuser can create it
```

**Migration 0001 (`rag_migrator`)**

```sql
-- One row per path in the raw-documents bucket. Facts that hold for every version.
-- Every value comes from the file's manifest entry; nothing is defaulted (round 5c).
CREATE TABLE documents (
    id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    s3_key         text        NOT NULL UNIQUE,                 -- document identity (round 1)
    title          text        NOT NULL,
    allowed_groups text[]      NOT NULL CHECK (cardinality(allowed_groups) > 0),  -- empty = nobody could see it
    sensitivity    text        NOT NULL CHECK (sensitivity IN ('public', 'internal', 'confidential')),
    source_url     text,                                        -- returned for citations
    deleted_at     timestamptz                                  -- tombstone (round 2)
);

-- One row per distinct content at a path. The next run reads status, failed_attempts
-- and pipeline_version. The row is written before processing, so a crash still counts.
CREATE TABLE document_versions (
    id               bigint  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id      bigint  NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    version_no       integer NOT NULL CHECK (version_no > 0),     -- display only; a rebuilt host renumbers
    content_sha256   text    NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),  -- the API's version: first 12 chars
    version_date     date,                                        -- display only (round 3)
    status           text    NOT NULL CHECK (status IN ('indexed', 'failed_transient', 'failed_permanent')),
    failed_attempts  integer NOT NULL DEFAULT 0 CHECK (failed_attempts >= 0),
    pipeline_version integer NOT NULL CHECK (pipeline_version > 0),  -- loader and chunker version
    is_current       boolean NOT NULL DEFAULT false,
    UNIQUE (document_id, version_no),        -- also serves the foreign key
    UNIQUE (document_id, content_sha256),    -- a retry or re-upload cannot add a row
    CHECK (NOT is_current OR status = 'indexed')
);

-- At most one current version per document. Checked row by row and not deferrable,
-- so a swap unsets the old current version before setting the new one.
CREATE UNIQUE INDEX document_versions_one_current
    ON document_versions (document_id) WHERE is_current;

-- One row per chunk. Only the current version of a document keeps chunks (round 5c).
-- One vector column per embedding model (round 2).
CREATE TABLE chunks (
    id                         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version_id                 bigint      NOT NULL REFERENCES document_versions (id) ON DELETE CASCADE,
    chunk_index                integer     NOT NULL CHECK (chunk_index >= 0),
    heading                    text,                            -- returned for citations
    content                    text        NOT NULL,
    embedding_bge_small_en_v15 vector(384) NOT NULL,            -- no vector index yet (round 4)
    UNIQUE (version_id, chunk_index)         -- also serves the foreign key
);

GRANT SELECT, INSERT, UPDATE, DELETE ON documents, document_versions, chunks TO rag_ingest;
GRANT SELECT ON documents, document_versions, chunks TO rag_api;
ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO rag_ingest;
ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator IN SCHEMA public
    GRANT SELECT ON TABLES TO rag_api;
```

**Search (the one function that reads chunks, as `rag_api`)**

```sql
-- {embedding} is the active model's column from the whitelist, composed with
-- psycopg.sql.Identifier. Every value is a parameter. %(groups)s already includes 'all'.
SELECT d.s3_key, left(v.content_sha256, 12) AS version, v.version_no, c.chunk_index,
       d.title, c.heading, v.version_date, d.sensitivity, d.source_url,
       c.content,
       c.{embedding} <=> %(query)s AS distance
FROM chunks c
JOIN document_versions v ON v.id = c.version_id
JOIN documents d         ON d.id = v.document_id
WHERE v.is_current
  AND d.deleted_at IS NULL
  AND d.allowed_groups && %(groups)s
ORDER BY distance
LIMIT %(k)s;
```

The `is_current` and `deleted_at` conditions remove nothing in normal operation, because only current, untombstoned versions keep chunks. They stay as a second layer against an ingest bug.

**Checked in the containers (2026-12-24)**
- Bootstrap:
  - after an interrupted first attempt (one account and the database exist, the extension does not), a rerun completes it;
  - a second rerun changes nothing and does not fail.
- Migration 0001 and seeding as `rag_ingest` succeed. `rag_ingest` inserts into identity columns without any grant on their sequences.
- Refused, as intended:
  - `rag_api` INSERT and DELETE: permission denied;
  - `rag_ingest` CREATE TABLE (permission denied for schema public), DROP TABLE (must be owner) and `COPY … TO PROGRAM`;
  - `rag_migrator` CREATE EXTENSION vector (permission denied; `trusted = false`);
  - constraints: an empty `allowed_groups`, a missing `sensitivity` or `pipeline_version`, an unknown status, a `failed_transient` version marked current, a second current version, the same content twice for one document.
- Current-version swap:
  - the attempt row is inserted as `failed_transient`, then flipped to `indexed` and made current in one transaction (unset, then set, with the old chunks deleted);
  - a single `UPDATE … SET is_current = (version_no = N)` succeeded when the newer row became current, but failed with a unique violation for a revert to an older row. Whether it works depends on the physical row order, so the swap is always unset-then-set.
- Search as `rag_api`:
  - groups `{support,all}`: the current refund version only, the handbook and the engineering+support document; no hr document, no tombstoned document;
  - `{all}`: only the handbook;
  - `{hr,all}`: the hr document and the handbook.
  - The `version` column shows the first 12 characters of the hash.
- Default privileges: a table added later by `rag_migrator` is writable by `rag_ingest` and readable by `rag_api` with no extra grant.
- `rag_ingest` can take and release an advisory lock.
- Query plan (first version): documents are filtered first, then the partial index finds each current version and the unique index finds its chunks. Distances are computed only for chunks the caller may see.

**Calls made while writing (minor; change if wrong)**
- The new database is `rag_service`, so v1's `rag` database stays until the switch and is then dropped.
- `content_sha256` is lowercase hex text with a format CHECK, readable in logs and psql, rather than `bytea`.
- Extra CHECKs: `version_no > 0`, `chunk_index >= 0`, `pipeline_version > 0`, only an indexed version can be current.
- `ON DELETE CASCADE` down the chain, used only by the purge (round 2).
- The first model column is `NOT NULL`. A later model's column is added nullable for its backfill and set `NOT NULL` by the contract migration (round 2).
- The run time limit is 1 hour (round 3, rule 5).

**Column decisions made while writing (decided 2026-12-24)** (the round-3 rule: a column exists only if code reads it or a user queries it)
- Dropped `department` and `format`. Both are derived from `s3_key` (the first path segment, the extension), and no code reads the stored values.
- Dropped `s3_version_id` (round 1). No code reads it: reverts are detected by the hash, and a compliance delete lists the S3 versions itself. It goes in the ingest log line with `run_id`, path and `version_no`.
- Dropped the `current_documents` view (round 2). The one search function is the only reader of chunks; a view would be a second path.
- Kept `heading` and `source_url`, with a reader: the search API returns them for citations. `source_url` also links each GitLab handbook page back to its source (their license is not confirmed yet; see the main repo's `.gitignore`).

### 11. Schema v2, round 5c: fresh review (decided 2026-12-24)

A fresh agent reviewed sections 5–10 against the 7-item self-check list (uniqueness, relations, failure, reproducibility, coupling, trustworthy numbers, every field). It saw only this document, the v1 code and the list, not the discussion. It walked concrete scenarios and ran the DDL in a throwaway container. It reported 15 findings; each was checked against the code, all 15 were real, and Chris decided the fixes below. The sections above are updated in place and marked "round 5c".

| # | Finding | Severity | Decision | Where |
|---|---|---|---|---|
| 1 | A bad manifest entry left an already searchable document at its old, possibly looser, permissions (v1 failed closed) | must-fix | Metadata is applied in its own transaction first; an invalid or missing entry takes the document out of search and alarms | §5 step 0, §7, R13 |
| 2 | Permission defaults failed open: a missing `manifest.json` was read as empty, a root-level file became `all`, an empty list became the folder, a missing sensitivity became `internal` | must-fix | The manifest is the only source: every file needs explicit groups and sensitivity; a missing manifest stops the run | §5 step 0, §8 |
| 3 | After a model switch, a revert made a version current whose new-model column was empty, so it dropped out of search with no error | must-fix | Only the current version keeps chunks; a revert reprocesses (about 1 s); ingest writes every model column until the old one is dropped | §5, §6, R15 |
| 4 | A tombstone left the version current, so a failed restore brought withdrawn content back | should-fix | A tombstone unsets the current version and deletes its chunks | §6, R14 |
| 5 | A file that crashes or hangs the parser left no row, so it was retried forever and blocked the files after it | should-fix | The attempt row is committed before processing; a 1-hour run limit inside the container. Subprocess parsing with its own limits is postponed | §5 step 3, §7 rule 5, R7, R12 |
| 6 | No branch for "the hash matches a failed version"; a single-statement current swap can violate the partial unique index | should-fix | Branch on status; the swap is unset-then-set | §5 steps 1 and 4, §10 |
| 7 | `version_no` is renumbered on a rebuilt host, so logs and evaluation labels that cite it break | should-fix | The API's version is the first 12 hex characters of the hash; `version_no` is for display only | §5 follow-on changes, §10 |
| 8 | The mass-deletion guard stopped every change, including permission tightening, with no override | should-fix | Hold back only the tombstones; threshold: more than 5 and more than 20%; a logged one-run override | §6, R16 |
| 9 | Nothing records which loader and chunker produced a version, so code changes never reprocess and fixed permanent failures never retry | should-fix | `pipeline_version` on versions; ingest reprocesses lower numbers and retries permanent failures once | §5, §6, §7 |
| 10 | Ingest runs outside blue/green but writes the shared index | should-fix | The ingest timer moves to a new image only after the smoke test passes, and back on a switch-back | Deploy steps |
| 11 | The bootstrap was not idempotent, so an interrupted run needed a manual fix | should-fix | Runs on every deploy; every step is idempotent | §8, §9, §10 |
| 12 | `version_date` comes from a per-path manifest but is stored per version, so a later manifest fix never reached it | should-fix | A manifest `version_date` change updates the current version's row; sample titles lose their dates | §5, §7 |
| 13 | Fields without a reader: `processed_at`; `status` duplicated by `failure_kind`; an ETag check with no column | minor | Dropped `processed_at`; merged `failure_kind` into `status`; every run downloads and hashes. `sensitivity` kept (not as the reviewer suggested): the API returns it and model routing reads it later | §5, §6, §7 |
| 14 | The purge and the backfill were not under the ingest lock | minor | Both run inside the ingest run | §6 |
| 15 | Evaluation numbers would move for reasons unrelated to ranking once search filters by permission | minor | Groups on every question, "nothing you may see" questions, and a caveat on the version-trap jump | Related work: Evaluation v2 |

Held up under review: the three-table layout with its unique constraints; permissions stored once and joined at search; no HNSW yet; the claims about v1 code; the queued advisory lock, expand/contract migrations with `lock_timeout`, and the heartbeat alarm.

## Single-host layout

```
client ──► nginx-main (only container with a host port, 80)
              ├─► main-<color>-1:8000
              └─► main-<color>-2:8000
                     │ /v1/search
                     ▼
           nginx-rag (no host port)
              ├─► rag-<color>-1:8000 ──┐
              └─► rag-<color>-2:8000 ──┴─► pgvector (no host port, pgdata volume)

rag-ingest: systemd timer → docker run --cpus/--memory → writes to pgvector
<color> alternates between blue and green on each deploy
```

Each repo deploys only its own replicas and its own nginx.

Two Docker networks: `main-net` (nginx-main, main replicas) and `rag-net` (main replicas, nginx-rag, rag replicas, rag-ingest, pgvector). Only the main replicas join both, so nothing that faces the internet can reach RAG directly (section 8).

### Deploy steps (the same for both services)

1. Find the active color, and clean up leftovers from an interrupted run.
   - RAG only: run the bootstrap (idempotent, section 10), then the migrations in a one-off container (section 9). If either fails, exit non-zero; nothing else has changed.
2. Start the other color's 2 replicas. The old replicas keep serving.
3. Poll `/readyz` on each new replica. Give up after a timeout (proposed: 60 s). On timeout, remove the new replicas, leave nginx alone and exit non-zero.
4. Write the new upstream, run `nginx -t`, then reload. If any step fails, remove the new replicas and exit non-zero.
5. Run a smoke test through the nginx entry point with a real request.
   - RAG only: after the smoke test passes, point the ingest timer at the new image, by digest. A switch-back (D5) points it back too, so tonight's ingest never runs code that failed the smoke test (round 5c).
6. Keep the old replicas for a grace period, then `docker stop` them (SIGTERM first) and remove them.

### Health endpoints

- `/healthz`: liveness. The process is up.
- `/readyz`: readiness. It checks only what this service needs to do its own work.
  - **rag:** the model is loaded, and the database pool is open.
  - **main:** its own startup has finished. It must **not** depend on RAG. Otherwise one RAG outage marks every main replica as not ready.
- **Image HEALTHCHECK:** `python:3.12-slim` has no curl, so the HEALTHCHECK uses Python's `urllib`.

### Facts checked against the repo

- The Dockerfile `CMD` is in exec form, so uvicorn is PID 1 and receives SIGTERM from `docker stop`. In-flight requests can finish.
- `docker stop` waits 10 s by default before it sends SIGKILL. The stop timeout must be longer than the longest request, especially once LLM answers stream for tens of seconds.
- Docker `--restart` restarts a container only when its process exits. It ignores `unhealthy`.
- Open-source nginx only does passive health checks (`max_fails`, `fail_timeout`). Active checks are an NGINX Plus feature.

## Failure test catalog

**Shared setup:** each test runs a request loop through the public entry point and counts the status codes it gets back (`sort codes.txt | uniq -c`). A pass means the expected result holds and the loop shows no failures, unless the row says otherwise. Test IDs are stable: the plan and the test scripts refer to them.

### Deploy

| ID | Scenario | How to cause it | Expected |
|---|---|---|---|
| D1 | Normal main deploy | Deploy main while the loop hits `/api/health` | All 200. Baseline with today's `start.sh`: record how many `000`. |
| D2 | Normal RAG deploy | Deploy RAG while the loop hits `/api/chat` (goes through RAG) | All 200, and sources are present |
| D3 | New version never ready | Image whose `/readyz` never returns 200 | Times out. New replicas removed, nginx unchanged, old version keeps serving. Script exits non-zero and CodeDeploy marks the deploy failed. |
| D4 | New version crashes on start | Image that exits immediately | Same as D3 |
| D5 | Ready but wrong | `/readyz` passes but `/api/chat` returns 500 | Smoke test fails. The script switches traffic back to the old replicas by itself (no manual step); they are kept for the grace period. Deploy marked failed, and the rollback is logged. Record how many requests failed in the window. |
| D6 | Bad nginx config | Generated upstream does not parse | `nginx -t` fails, no reload. New replicas removed, old keep serving. |
| D7 | Ready too early | Delay model loading on purpose | `/readyz` stays non-200 until the model and the database pool are up. The first request after the switch has normal latency. |
| D8 | Readiness checks too much | Stop RAG, then deploy main | Main deploy succeeds. `/api/chat` returns the explicit "retrieval unavailable" reply. |
| D9 | In-flight request at switch time | Start a slow request just before the switch | It completes with 200. The old replica exits on SIGTERM, within the stop timeout. |
| D10 | Name or port clash | Deploy 3 times in a row (blue → green → blue) | Names rotate. Only nginx has a host port. No conflicts. |
| D11 | Script stopped half-way | Kill the script after step 2, and again after step 4 | The next deploy finds the active color, cleans up and finishes. Running the script twice gives the same end state. |
| D12 | Memory peak during deploy | 4 replicas of one service + 2 of the other + ingest running | No container is OOM-killed (exit 137, `OOMKilled=true`). Record the peak from `docker stats`. |
| D13 | Both services deploy at once | Start the main and RAG deploys together | Both succeed, all 200 |
| D14 | nginx keeps an old IP | Recreate a replica (new IP) without reloading nginx; also let `--restart` bring one back | Shows whether 502s appear. Then verify the chosen fix: reload on every change, or nginx re-resolving through Docker DNS. |
| D15 | Migration fails | Deploy an image with a migration that errors | The whole migration rolls back and `alembic_version` is unchanged. No new replica starts, the old version keeps serving, and the script exits non-zero. |
| D16 | Migration cannot get its lock | Hold a long transaction on `chunks`, then deploy RAG | The DDL gives up after 5 s and is retried; search keeps answering meanwhile. If the lock never frees, the deploy fails and alarms. |

### Runtime

| ID | Scenario | How to cause it | Expected |
|---|---|---|---|
| R1 | One replica dies | `docker kill main-<color>-1`; repeat for RAG | nginx routes to the other replica, and `--restart` brings the dead one back. Record the failed requests (a few at most, then none). |
| R2 | One replica hangs | `docker pause` a replica | `max_fails` and `fail_timeout` route around it. Record the failed requests. Docker does not restart an unhealthy container, so under the automation principle something else must restart it (open question). |
| R3 | nginx itself dies | `docker kill nginx-main` | `--restart` brings it back. Record the downtime: nginx is a single point on the host. |
| R4 | RAG fully down | Stop both rag replicas | `/api/chat` returns the explicit "retrieval unavailable" reply. No 500, no answer without sources. |
| R5 | Database down | Stop pgvector, then start it again | rag returns 503, and main gives the explicit reply. After restart, rag recovers without being restarted, because the pool reconnects. |
| R6 | Ingest under load | Run ingest while the loop sends `/api/chat` | p95 latency with limits vs. without limits vs. idle. The target is set after the first measurement. |
| R7 | Ingest dies mid-run | Kill the ingest container (`docker kill`, no clean shutdown) while it writes a document | rag keeps serving the old index. The interrupted document's chunks are rolled back; its version row stays as `failed_transient` with `failed_attempts = 1` (the attempt row, round 5c). The next run skips documents already committed, redoes the interrupted one and ends with exactly one version row for it, `indexed`. |
| R11 | Broken file uploaded | Upload a truncated PDF to an existing path | The new version is recorded as failed, and the previous version stays current and searchable. After a fixed file is uploaded to the same path, it becomes the next version and is made current. The failed version stays as history. |
| R8 | Host reboot | Reboot the EC2 | All containers and the timer come back with no manual step, and the loop returns to 200. |
| R9 | New host from scratch | Launch a fresh EC2 and deploy both services | Record the time to serving (RTO) and list every step that is still manual. Every volume of the new host is encrypted. |
| R10 | Request ID end to end | Send one request with a known ID | The ID appears in the logs of nginx-main, main, nginx-rag and rag. |
| R12 | A file kills the parser every time | Upload a file that makes ingest exceed its memory limit; separately, one that hangs until the run's time limit | Each crash counts as a failed attempt. Within 3 runs the version is `failed_permanent` and alarms; after that it is skipped and the files after it are processed. |
| R13 | Bad manifest entry on a searchable document | Tighten a document's groups and, in the same entry, write an invalid date | The document leaves search and the alarm fires. After the entry is fixed, the next run brings it back with the new groups. |
| R14 | Withdrawn document restored with a broken file | Delete a document's file, let one run tombstone it, then upload a file that fails to parse at the same path | The withdrawn content does not come back. The new version is failed and the document stays out of search. |
| R15 | Model switch, then a revert | Add a second model column, backfill, switch; then re-upload a document's older content | The reverted version is reprocessed, every model column is filled, and search finds it. |
| R16 | Mass deletion | Remove 6 of the 19 sample files in one go (more than 5 and more than 20%) | The tombstones are held back, every other change is applied, and the alarm fires. A manual run with the override applies the deletions and logs it. |

## Measurements for the mentor (and the resume)

- **Failed requests during a deploy:** today's deploy vs. option A (D1, D2).
- **p95 search and chat latency while ingest runs:** with and without limits (R6).
- **Failed requests when a replica is killed** (R1).
- **Time to recover on a new host** (R9).
- **Memory peak during a deploy** (D12).

## Open questions (to decide before the spec is final)

- **RAG API details:** the request and response fields. Who proves the caller's groups is decided in section 8.
- **Schema v2:** rounds 1–4 are decided (sections 5–8). Round 5 is decided too: migrations (section 9), the full DDL (section 10) and the fresh review with its fixes (section 11). Next: the implementation plan.
- **New-host automation:** the goal is zero manual steps. Secrets are generated at bootstrap (section 8). Still open: how each of the other manual steps gets automated (IAM S3 read, IMDS hop limit, disk size). EBS encryption by default is already on (section 8); the automation only checks it.
- **HTTPS before login goes live:** login needs HTTPS (section 8), and HTTPS usually needs a domain, which reopens the "no domain" choice in the Decision Log. Decide together with the frontend and login work.
- **D5 grace period:** the switch-back is automatic (decided 2026-12-23). Still open: how long the old replicas are kept (proposed: a few minutes).
- **D14 fix:** reload on every change, or Docker DNS re-resolution. Note that `--restart` can bring a replica back without the script knowing.
- **R2 auto-restart:** what restarts a hung (unhealthy) replica, since Docker does not.
- **Frontend:** whether it lives in this repo (`web/`) or its own repo; decide together with Frontend Hosting.
- **Calendar to 2027-01-12,** and what gets cut.

## Related work with its own design (not in this document)

- **Evaluation v2.** recall@5 = 0.96 (25/26) is too optimistic, because:
  - every question is a single, simple question;
  - nothing tests several questions in one message, or a follow-up that depends on the earlier conversation;
  - only 5 candidates are taken;
  - the same AI wrote the documents and the questions.

  Needed:
  - a `groups` field on every question, since search now filters by permission; some questions whose right answer is "nothing you may see" (round 5c);
  - expected keys updated for the sample-data restructure; report the jump in the version-trap questions with the caveat that filtering, not ranking, removed the 2024 distractors (round 5c);
  - a confusion matrix: relevant retrieved or missed, irrelevant retrieved or not;
  - multi-question and conversation-context questions;
  - harder distractors;
  - more candidates.

  Two layers:
  - **Retrieval only:** the RAG repo, through `/v1/search`.
  - **End to end with conversation context:** needs the main service to rewrite a follow-up into a standalone query, so it can only run fully after the LLM is attached.
- **Performance metrics research** for RAG and agent systems.
- **Frontend + LLM API.**
- **Sensitivity-based routing** (if time allows).
