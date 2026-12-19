# Internal_Agent

# Agent + RAG + React + FASTAPI

## Sample data

The RAG demo uses two kinds of documents:

- `data/sample/`: documents for Northbridge Learning, a fictional company, written for this project (rendered from `data/sample-src/` by `scripts/generate_dataset.py`). All names and personal details in them are invented.
- Selected pages from the [GitLab Handbook](https://handbook.gitlab.com/) support section, listed in `data/gitlab_pages.txt` and downloaded by `scripts/fetch_gitlab_pages.py` into `data/gitlab/`. They are used only as supplementary reading material for this personal learning project, credited to GitLab, and not redistributed in this repository.
