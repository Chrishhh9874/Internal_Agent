# Internal_Agent

# Agent + RAG + React + FASTAPI

## Sample data

The RAG demo uses two kinds of documents:

- `data/sample/`: documents for Northbridge Learning, a fictional company, written for this project (rendered from `data/sample-src/` by `scripts/generate_dataset.py`). All names and personal details in them are invented.
- Selected pages from the [GitLab Handbook](https://handbook.gitlab.com/) support section, listed in `data/gitlab_pages.txt` and downloaded by `scripts/fetch_gitlab_pages.py` into `data/gitlab/`. They are used only as supplementary reading material for this personal learning project, credited to GitLab, and not redistributed in this repository.

## Running the RAG ingest locally

1. Start pgvector (choose your own password; keep it in your shell, not in a file in this repo):

   ```bash
   docker run -d --name pgvector -e POSTGRES_PASSWORD="$PGDEV_PASSWORD" \
     -p 127.0.0.1:5432:5432 -v pgdata:/var/lib/postgresql/data pgvector/pgvector:pg16
   docker exec pgvector psql -U postgres -c "CREATE DATABASE rag"
   ```

2. Run the sync job against the bucket (after `aws login`):

   ```bash
   export DATABASE_URL="postgresql://postgres:$PGDEV_PASSWORD@127.0.0.1:5432/rag"
   export RAW_DOCS_SOURCE="s3://internal-agent-raw-docs-5341"   # or a local folder such as data/sample
   python -m src.rag.ingest
   ```

   The schema is created on the first run. Database tests run with `TEST_DATABASE_URL` pointing at a separate database; slow tests that load the real model run with `RUN_SLOW=1`.
