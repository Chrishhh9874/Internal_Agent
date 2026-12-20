# RAG v1 Design

Date: 2026-12-18. Status: draft, waiting for Chris's approval.

## 1. Intent

Internal Agent is an internal assistant for the customer-service staff of a fictional company of about 50 people. The company sells long-term services (multi-month coaching and training programs) to students. Customers stay in touch for the whole program and keep asking questions: schedules, payments, pausing, refunds, complaints. Staff use the agent to find the right policy or procedure quickly and answer consistently.

v1 is the first working RAG, as the mentor asked on 2026-12-15: build the simplest version that works end to end, then improve it. It has two halves:

- **Offline**: a daily job that reads raw documents from S3, turns them into chunks with embeddings, and stores them in pgvector.
- **Online**: `POST /api/chat` embeds the user's message, retrieves the most similar chunks, and returns them with the reply.

It will be demoed at the mentor class on 2026-12-22. The mentor is away from 12/27 to 1/13, so v1 should run end to end by then.

Who asks questions in the chat: **customer-service staff (internal)**, not customers. Chris decided this on 2026-12-18. Internal procedures and customer case notes may therefore be retrieved; later, permission filtering will limit what each staff group sees.

## 2. Goals

1. A daily ingestion job: S3 → load the file (PDF, DOCX, Markdown, TXT) → chunk → embed → upsert into pgvector, keeping metadata per document and chunk.
2. Online retrieval in `POST /api/chat`: embed the message, return the top-k chunks with their sources.
3. Graceful degradation: if retrieval fails (database down, model not loaded), chat still returns 200 with its reply and an empty source list, and the error is logged.
4. A sample dataset (fictional company documents plus selected GitLab handbook pages) and a test set of questions with expected documents, plus a script that reports recall@k. This gives a first number to answer "how do you know retrieval works?"
5. Runs on Chris's Mac for development and on the existing EC2 instance for the demo, at close to zero extra cost.

## 3. Non-goals for v1

- LLM answer generation, sensitivity-based model routing (the levels and the routing rule are fixed in 7.3; the routing itself is not built).
- Permission filtering at query time. The metadata is stored now; filtering waits until there is login and the app knows who the user is.
- Rerank, hybrid (keyword + vector) search, query rewriting, an ANN index.
- Event-based ingestion (S3 events + SQS). The mentor put the daily job first.
- RDS, Lambda, EventBridge.
- OCR for scanned PDFs, images, spreadsheets, slides, HTML exports from Confluence or Notion.
- Authentication.

## 4. Anti-goals (would make v1 a failure even if it runs)

- GitLab handbook content committed to this repository. The repository is public and the handbook content's license could not be confirmed (the handbook repo's LICENSE covers "the GitLab Software" under MIT and says nothing about the content).
- One bad or unsupported file stopping the whole ingestion run.
- Secrets (database password, AWS keys) in code, config files in the repo, tests or commit messages.
- An embedding model that needs a GPU.
- Breaking the existing pipeline: the CI smoke test and `deploy/scripts/validate.sh` both curl `/api/health` on a freshly started container with no database. The app must start and pass that check without a database.

## 5. Constraints

- EC2: m7i-flex.large (2 vCPU, 8 GiB, no GPU), us-east-2, Ubuntu, usually stopped when not in use, Elastic IP attached since 2026-12-17. Security group allows 22/80/443 from Chris's IP only.
- Disk: the root volume is 6.6 GB today and `pull.sh` never removes old images. Chris decided on 2026-12-18 to grow the EBS volume to 20 GB (about $1/month more at $0.08 per GB-month), done on 12/22 before the deploy.
- Current deploy: GitHub Actions builds the image and pushes to ECR on merge to main; CodePipeline + CodeDeploy run `deploy/scripts/pull.sh`, `start.sh` and `validate.sh`. `start.sh` runs one container: `docker run -d --name internal-agent --restart unless-stopped -p 80:8000 "$IMAGE"`.
- App: Python 3.12 (`python:3.12-slim`), FastAPI 0.165.0, Uvicorn 0.54.0, Pydantic v2. Dependencies are pinned in `requirements.txt`; test tools in `requirements-dev.txt`.
- The embedding model is self-hosted, like the LLM (project decision recorded in the vault's LLM Serving note).
- Budget: no new monthly AWS costs beyond small S3 storage and the larger EBS volume.
- Deadline: 2026-12-22.

## 6. Approaches considered

The three choices (where the vector store lives, which embedding model, where the daily job runs) depend on each other, so they were compared as packages.

| | A. Everything on the existing EC2 (**picked**) | B. Managed AWS services | C. RDS + cron on EC2 |
| --- | --- | --- | --- |
| Vector store | pgvector container next to the app | RDS PostgreSQL + pgvector | RDS |
| Embedding | small open-source model on CPU | model inside a Lambda image | small model on CPU |
| Daily job trigger | timer on the EC2 host | EventBridge Scheduler → Lambda | timer on the EC2 host |
| Extra cost | about zero | RDS runs by the hour, roughly $12+/month for the smallest size plus storage (estimate, not checked); stopped RDS restarts itself after 7 days | same RDS cost |
| Work before 12/22 | small | VPC, security groups, Lambda in a VPC, IAM: high risk | medium |

Chris picked **A** on 2026-12-18. Reasons:

- It matches the mentor's cost rule ("if EventBridge is free use it, otherwise do the same thing on EC2") and the 12/22 deadline.
- The vector store only holds data derived from S3, so it can always be rebuilt; it does not need managed backups yet.
- A is a step toward B, not a detour: the job body is separate from its trigger, and the database address comes from an environment variable. Moving to B later means changing the trigger and the address, not rewriting the job.

C was dropped because it pays for RDS without gaining B's independence from the instance.

The Decision Log's planned production choices (PostgreSQL on RDS, Lambda ingestion worker, event + cron updates) stay as they are; A is the v1 stage.

## 7. Design

### 7.1 Components

```
Mac (dev)                          EC2 (demo)
---------                          ----------
uvicorn --reload                   container: internal-agent (FastAPI, embedding model)
docker: pgvector                   container: pgvector (named volume, not published to the internet)
ingest command, run by hand        host timer → runs the ingest command daily
        \                                   /
         `---- S3 bucket: raw documents ---'
```

### 7.2 Vector store

- Image `pgvector/pgvector:pg16` (PostgreSQL 16 with the pgvector extension), the same on the Mac and on EC2.
- On EC2 it runs as a second container on a user-defined Docker network shared with the app container, with a named volume for data. Its port is not published on the host.
- The app reads the connection string from an environment variable (for example `DATABASE_URL`). On EC2 the value lives in an env file on the host, created once by hand and readable only by root; it is never in the repo.
- Cosine distance: `vector_cosine_ops` / the `<=>` operator. Queries use the index-friendly form `ORDER BY embedding <=> :q LIMIT :k`, even though v1 has no index yet.
- No ANN index in v1: a few thousand chunks are fast enough with exact search. Add HNSW when the data grows.

### 7.3 Schema (explained back by Chris)

The builder writes the `CREATE TABLE` statements and the top-k retrieval query. Chris then reads them line by line and explains each part back without looking at the code (why each constraint exists, why the query is written the way it is); anything he cannot explain is discussed before moving on. Chris chose this on 2026-12-18 over writing them by hand, to save time before 12/22.

The column names and types below are a fixed contract (builder's call, 2026-12-18). The code relies on the behaviors listed after the tables.

`documents`, one row per S3 object:

| Column | Type | Notes |
| --- | --- | --- |
| `id` | `bigint` (identity or `bigserial`) | |
| `s3_key` | `text` | |
| `etag` | `text` | |
| `title` | `text` | |
| `format` | `text` | `pdf`, `docx`, `md`, `txt` |
| `department` | `text` | `support`, `finance`, `engineering`, `hr`, `all`, `gitlab-handbook` |
| `allowed_groups` | `text[]` | |
| `sensitivity` | `text` | `public`, `internal` or `confidential`; see Sensitivity levels below |
| `version_date` | `date` | nullable |
| `source_url` | `text` | nullable |
| `status` | `text` | `indexed` or `failed` |
| `last_error` | `text` | nullable |
| `indexed_at` | `timestamptz` | |

`chunks`, one row per chunk:

| Column | Type | Notes |
| --- | --- | --- |
| `id` | `bigint` | |
| `document_id` | `bigint` | references `documents` |
| `chunk_index` | `integer` | position within the document, from 0 |
| `content` | `text` | |
| `heading` | `text` | nullable |
| `embedding` | `vector(384)` | |
| `allowed_groups` | `text[]` | copied from the document so a later permission filter needs no join |
| `sensitivity` | `text` | copied from the document |

Behaviors the code relies on: `s3_key` is unique; deleting a document deletes its chunks; `(document_id, chunk_index)` is unique; the required fields reject NULL.

**Sensitivity levels** (Chris, 2026-12-19). `sensitivity` answers only "where may this content be processed"; who may see it is `allowed_groups`.

| Level | May be processed by | Examples in the sample data |
| --- | --- | --- |
| `public` | any model, including external APIs | customer FAQ, service terms, the GitLab handbook pages |
| `internal` | self-hosted models, or a managed model inside our own cloud account (the exact rule is decided when routing is built) | policies, support procedures |
| `confidential` | self-hosted models only | customer case notes, pricing, employee handbook |

- A request is routed by the highest sensitivity among the chunks it retrieved.
- A document with no sensitivity in the manifest gets `internal` (fail closed: untagged content never reaches an external model).
- Two levels were not enough: with only `internal` and `confidential` nothing could ever go to an external model, so routing would have no choice to make. A fourth level (`restricted`) was rejected because it would not change any routing rule.
- Routing itself stays out of v1; v1 stores the level and the schema rejects any other value.

The storage code still sits behind a small interface with an in-memory fake, so the sync logic can be tested without a database.

### 7.4 Embedding model

- **BAAI/bge-small-en-v1.5**: English, 384 dimensions, small enough for CPU. The builder should confirm the dimension and the license on the model card before use.
- Called through a small `Embedder` interface. v1's implementation runs in-process. Later it can call a model server on a GPU machine instead; with the same model, vectors stay identical and nothing needs re-indexing.
- Normalize vectors so cosine and inner product rank the same.
- The same model embeds chunks (offline) and questions (online). Changing the model means re-embedding everything.

### 7.5 Ingestion job

- One command in this repo (for example `python -m src.ingest`), usable on the Mac and inside the app image on EC2.
- **Source**: an interface with two implementations, S3 (prefix-scoped) and a local folder. Tests and offline development use the local folder.
- **Loaders**: one per file extension, chosen from a registry: `.pdf`, `.docx`, `.md`, `.txt`. Each returns plain text, plus headings where cheap. An unknown extension or a parse error is logged, recorded on the document row, and skipped.
- **Chunking**: fixed size with overlap, roughly 300–500 tokens and 10–20% overlap, breaking at paragraph boundaries where easy. Exact numbers are the builder's call.
- **Sync** (idempotent):
  1. List objects in the source and compare with `documents` by key, ETag and manifest metadata.
  2. New or changed: load, chunk, embed, then in one transaction delete the document's old chunks, insert the new ones, and update its row.
  3. Gone from the source: delete the document and its chunks.
  4. Unchanged (same ETag and same manifest entry): skip. A change to the manifest alone, such as a new sensitivity or group list, counts as changed: the document is processed again so the copies in `chunks` are rewritten too (Chris, 2026-12-19; re-embedding one document is cheap at this size).
  5. End with one summary log line (added, updated, deleted, skipped, failed).
- **Metadata**: department comes from the top-level S3 prefix. Title, allowed groups, sensitivity, version date and source URL come from a manifest file at the bucket root; a key missing from the manifest gets defaults (allowed groups = its prefix's department, sensitivity = internal, which fails closed).
- **Trigger on EC2**: a systemd timer that runs the command daily inside a container from the current image. It should catch up after the instance was stopped (systemd `Persistent=true`), and there is a documented command to run it by hand. On the Mac it runs by hand.

### 7.6 Online retrieval

- `POST /api/chat` keeps its request body (`{"message": "..."}`).
- The response keeps `reply` (still the placeholder; no LLM yet) and adds a list of sources, each with document title, S3 key, chunk position, distance, and a short snippet. Field names are the builder's call.
- `top_k` defaults to 5, configurable by an environment variable.
- The model and the database pool are set up at startup but must not be required for startup. If either is unavailable, or a query fails, chat returns 200 with the reply and an empty source list; the exception is logged at ERROR level with its stack trace. Retrieval is wrapped in one place, not try/except everywhere.
- Queries are parameterized; no string-built SQL.
- `/api/health` stays a pure liveness check that does not touch the database, so the CI smoke test and `validate.sh` keep working.

### 7.7 Deployment changes

- `start.sh` (or a new hook) makes sure the pgvector container and the Docker network exist, idempotently, before replacing the app container, and starts the app with the env file.
- The EC2 instance role gets read access (`s3:ListBucket`, `s3:GetObject`) to the new raw-documents bucket only.
- The timer unit is installed on the host once (documented in `docs/aws-setup.md`), not on every deploy.
- Disk: Chris grows the EBS volume to 20 GB in the console and the partition and filesystem are extended on the host (steps documented in `docs/aws-setup.md`). The deploy scripts also prune app images other than the one being deployed and the one it replaces, so old images stop piling up (builder's call, 2026-12-18).
- Image size will grow with the embedding runtime and model; prefer a runtime without PyTorch if it keeps the image reasonable. Whether the model files are baked into the image or downloaded on first use is the builder's call; note the effect on CI time and cold start.

### 7.8 Tests

- Unit tests for each loader and for chunking, using small fixture files in the repo.
- A retrieval-failure test: with the database unreachable, `POST /api/chat` still returns 200 with an empty source list.
- Database-backed tests (ingest a fixture folder, query it) are welcome. Whether they run in CI with a pgvector service container is the builder's call; the existing CI must stay green.

## 8. Dataset

### 8.1 The fictional company

A company of about 50 people selling 6- and 12-month career-coaching and training programs to students. Departments and permission groups: **support** (customer service), **finance**, **engineering**, **hr**, plus **all** for company-wide documents. All documents are in English. The company name is the builder's call.

### 8.2 Generated documents (about 20, written for this project)

| Category | Examples | Format | Allowed groups | Sensitivity |
| --- | --- | --- | --- | --- |
| Customer-facing policies | service terms, refund and cancellation policy, payment plans, pausing or extending a program, response-time commitments | PDF | all | internal; service terms public |
| Support procedures | handling a refund request, approval thresholds, escalating complaints, reply templates and tone | DOCX | support | internal |
| FAQ | common customer questions with standard answers | Markdown | all | public |
| Customer case notes | email or ticket history for individual customers, with fake PII (names, emails, phone numbers) | TXT | support | confidential |
| Other departments | pricing and cost breakdown (finance), learner-platform troubleshooting with error codes (engineering), employee handbook with salary bands (hr) | mixed | own department | confidential where it makes sense |

Planted cases, so the test set can show where plain similarity search fails:

- Two versions of the refund policy with different refund windows (for example a 2024 and a 2025 version, both present).
- A near-duplicate pair that differs by a negation: refunds under a threshold "do not need" vs "need" supervisor approval, in different documents or versions.
- Learner-platform error codes (for example `ERR-` prefixed) that a support agent would look up.
- Case notes containing PII, for later permission-filter and sensitivity tests.

All PII is invented and marked as fictional. Generated documents are committed to the repo (they are ours), with their source text kept so they can be regenerated.

### 8.3 GitLab handbook pages (about 30, for variety)

- Only customer-support-related pages (ticket handling, escalation, communicating with customers), treated as general support practice. They describe GitLab's own product, so the manifest marks their source and they are supplementary material.
- Markdown, under the `gitlab-handbook/` prefix, allowed groups = support, sensitivity = public (the pages are published on the web), source URL recorded per page.
- **Not committed.** The repo holds the page list and a script that downloads the pages and uploads them to S3. The README credits the GitLab handbook as the source. Use is limited to this personal learning project because the content license is unconfirmed.

### 8.4 Topics must not collide

The GitLab support pages and the generated support procedures do overlap (escalation, communicating with customers, response times). Chris decided on 2026-12-18: **the company's own documents are the only correct answer**; GitLab pages on the same topic are distractors. The test set includes several of these overlapping questions with only the company document as expected, and the evaluation report shows how often a GitLab page ranks above it. Beyond that, avoid conflicting rules on the same topic within the generated documents, except the planted cases in 8.2.

### 8.5 Test set

20–30 questions a support agent would ask, each with the expected document(s) and, where useful, the expected answer snippet. Example: "A customer on a 12-month plan asks for a refund on day 45. What does the policy allow?" Stored as JSON in the repo. An evaluation script ingests the dataset, runs each question, and reports recall@k (k = 1, 3, 5) plus the misses, including how the planted cases did.

### 8.6 S3 layout

- New bucket in us-east-2, all public access blocked, name like `internal-agent-raw-docs-<suffix>`.
- Top-level prefixes: `support/`, `finance/`, `engineering/`, `hr/`, `all/`, `gitlab-handbook/`, plus `manifest.json` at the root.
- Chris creates the bucket and the IAM permission in the console (the AWS CLI login on the Mac expires). `docs/aws-setup.md` records both.

## 9. Order of work

| Date | Work |
| --- | --- |
| 12/18 | This design; generate the dataset and test set; create the bucket and upload |
| 12/19 | Offline: loaders, chunking, embedding, sync job against local Docker pgvector; Chris explains the schema SQL and the top-k query back |
| 12/20 | Rest day, nothing planned |
| 12/21 | Online: retrieval in `/api/chat`, graceful degradation, tests, recall@k baseline. **Milestone: the whole flow works on the Mac** (ingest the dataset from S3, query it through Postman, recall@k printed) |
| 12/22 | EC2: grow the disk to 20 GB, pgvector container, env file, IAM, timer, deploy and verify on the host; evening demo |

The demo is through Postman, as in the 12/15 class; v1 has no chat UI. All EC2 work stays on one day (12/22) because the instance is only started when needed. If the EC2 rollout is not finished by the evening, the demo runs from the Mac (the 12/21 milestone), and EC2 is finished before the mentor leaves on 12/27.

## 10. Later (not v1)

- **Where models run**: models that run on every request and are heavy (query rewriting, reranking many candidates with a generative model) go on the GPU tier with vLLM; light ones, or ones that can run in batch during ingestion (sensitivity classification of chunks), stay on the CPU tier. Keeping retrieval on the CPU tier also means it works while the GPU machine is off.
- Move the vector store to RDS and the trigger to EventBridge (Decision Log plan); add the event-based path.
- Permission filtering once login exists (watch the HNSW + filter "fewer than k" issue noted in the vault).
- Sensitivity tags feeding model routing, by the rule in 7.3 (highest level among the retrieved chunks).
- Rerank (the mentor's idea: take the top 500–1000, let a small model pick 5–10), hybrid search for exact terms like error codes, query rewriting for follow-up questions.
- Evaluation beyond recall@k: an AI judge per query, results reported to CloudWatch, user feedback.
- More formats: HTML and wiki exports, OCR.

## 11. Left to the builder

Library choices (PDF and DOCX parsing, embedding runtime, database driver and pool, migration tool), exact chunk size, response field names, module layout, the company name, test structure, and how the systemd timer invokes the container. Anything not decided above can be settled by the builder if it does not change what v1 does.
