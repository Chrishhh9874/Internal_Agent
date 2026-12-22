# Internal_Agent

Chris's enterprise internal AI assistant (single agent + RAG), built in the SDE (AI Track) mentor course.

## Where things stand

- Built: a FastAPI app with `GET /api/health` and a placeholder `POST /api/chat` that echoes the message, plus CI/CD v1 and v2 (GitHub Actions, ECR and S3, CodePipeline, CodeDeploy to one EC2 host, automatic rollback).
- Built (RAG v1, 2026-12-22): a daily ingest job (`src/rag/ingest.py`: S3 → loaders → chunker → fastembed `BAAI/bge-small-en-v1.5` → pgvector) and retrieval in `POST /api/chat`, which returns the top 5 chunks as sources and answers without them if retrieval fails. On EC2 the database runs as the `pgvector` container and a systemd timer runs the ingest daily. Design: `docs/superpowers/specs/2026-12-18-rag-v1-design.md`; first recall@k numbers: `docs/rag-v1-baseline.md`.
- Not built yet: an LLM answer, permission filtering by `allowed_groups`, and model routing by sensitivity.
- The target design and the learning notes live in the Obsidian vault at `~/knowledge-base/projects/Internal-Agent/`. `Decisions/Decision Log.md` is the source of truth for what has been decided; `Concepts/System Architecture.md` and `Concepts/RAG.md` describe the plan. Anything the vault marks as planned or undecided is not built yet, so do not describe it as implemented.
- This repo's `docs/` record what was built and how it was verified.

## Commands

Run from the repo root. The virtualenv is `.venv` (Python 3.12).

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt   # runtime deps + pytest and httpx
pytest                                # pyproject.toml puts the repo root on sys.path
RUN_SLOW=1 TEST_DATABASE_URL=... pytest   # also the real-model and database tests (local pgvector: README)
DATABASE_URL=... RAW_DOCS_SOURCE=data/sample python -m src.rag.ingest   # sync a folder or s3:// prefix
DATABASE_URL=... python -m scripts.evaluate   # recall@k over data/eval/questions.json
uvicorn src.main:app --reload         # http://localhost:8000/api/health
docker build -t internal-agent . && docker run --rm -p 8000:8000 internal-agent
```

Run `pytest` after every change. CI runs the same tests (the slow and database tests skip there), then builds the image and smoke-tests `/api/health` in a container. Before a change to `src/rag/` or `src/db/` lands, also run the slow and database tests against the local pgvector.

## Layout rules

- `requirements.txt` is what goes into the image. Test-only tools go in `requirements-dev.txt`.
- Config files and scripts stay outside `src/` (the mentor's guidance). Everything CodeDeploy needs lives in `deploy/`, which CI zips whole into `bundle.zip`.
- `Dockerfile` and `requirements.txt` stay at the root because the build context is the root.
- When you add or move top-level files or folders, update the layout tree in `docs/ci-cd-design.md` §4.

## How changes land

- `main` is protected: every change goes through a pull request from a `user/chris/<topic>` branch, and the `test` and `build` checks must pass. Never push to `main` or force-push.
- One topic per branch and pull request. Commit messages are English, imperative and sentence case with no prefix, for example "Add a POST /api/chat echo endpoint" or "Record automatic rollback results and mark CI/CD v2 done".
- Edit files and run checks freely. Create branches, commit, push and open pull requests only after Chris says go. Chris merges.
- A merge to `main` deploys to the live EC2 host. A green Actions run only proves that the image and the bundle were delivered; whether the deploy worked shows in CodeDeploy and in a request to the host (see `docs/ci-cd-design.md` §9).
- When a change exercises the pipeline or verifies infrastructure, write the results into the matching doc in `docs/` in the same pull request.

## AWS and GitHub settings

- Chris makes every change in the AWS console and in GitHub settings. Claude may check them with read-only commands (`gh api`, `aws ... describe`, `get` or `list`) and `curl`, and never runs commands that create, modify or delete AWS resources.
- Region: `us-east-2`. The workflow reads `AWS_ROLE_ARN`, `AWS_REGION`, `ECR_REPOSITORY` and `BUNDLE_BUCKET` from GitHub repository variables. One-time setup is in `docs/aws-setup.md`.

## Explain what you generate

Chris is learning this stack, and the mentor's rule is that you only use AI for what you understand. So:

- When you add or change a workflow step, script, Dockerfile line or piece of config, say in plain words what each part does and why it is needed. Put the reason for non-obvious lines in a comment, as the existing files do: comments say why, not what.
- Prefer small steps Chris can run and check over one large generated change.
- Add only the tools and services the current step needs.

## Secrets

- Never put keys, tokens or passwords in code, config, tests or commit messages; read them from environment variables. Do not open or print `.env` files.
- The repo is public: never commit the GitLab handbook pages (`data/gitlab/` is gitignored). Local database passwords come from your shell, not from files in the repo.
- On the EC2 host, `/opt/internal-agent/app.env` (mode 600, created by hand, `docs/aws-setup.md` §12) holds the database password and URL. Never print it.
- `.dockerignore` keeps `.env` out of the image, because anyone who can pull from ECR can read every file in it. Keep it that way when the build context changes.
- CI writes `deploy/image.env` on each deploy. It is gitignored; never commit it.
