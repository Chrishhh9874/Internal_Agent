"""Report recall@k for the questions in data/eval/questions.json.

Runs every question through the same Retriever the API uses, against the
database DATABASE_URL points at (ingest it first with `python -m src.rag.ingest`).
Prints a Markdown report: recall@1/3/5, recall per tag, every question whose
expected document is not ranked first, and how often a GitLab handbook page
ranked above the company document on the gitlab-overlap questions.

Errors are not caught: if the database is down the run stops with a traceback
instead of reporting a recall of zero.

Run from the repo root:  python -m scripts.evaluate
"""

import json
import logging
import sys
from collections import defaultdict
from pathlib import Path

QUESTIONS = Path(__file__).resolve().parent.parent / "data" / "eval" / "questions.json"
KS = (1, 3, 5)
DISTRACTOR_PREFIX = "gitlab-handbook/"

log = logging.getLogger(__name__)


def first_rank(keys: list[str], expected: list[str]) -> int | None:
    """1-based rank of the first hit whose key is expected; None if none is."""
    for rank, key in enumerate(keys, start=1):
        if key in expected:
            return rank
    return None


def _hits(results: list[list[str]], expected: list[list[str]], k: int) -> int:
    return sum(
        (rank := first_rank(keys, exp)) is not None and rank <= k
        for keys, exp in zip(results, expected, strict=True)
    )


def recall_at_k(results: list[list[str]], expected: list[list[str]], k: int) -> float:
    """Share of questions with at least one expected key among their top k hits."""
    return _hits(results, expected, k) / len(results)


def distractor_above(keys: list[str], expected: list[str]) -> bool:
    """True if a GitLab handbook page ranked above the first expected key (or the expected key never came back)."""
    rank = first_rank(keys, expected)
    above = keys if rank is None else keys[: rank - 1]
    return any(key.startswith(DISTRACTOR_PREFIX) for key in above)


def _recall_cell(results: list[list[str]], expected: list[list[str]], k: int) -> str:
    return f"{recall_at_k(results, expected, k):.2f} ({_hits(results, expected, k)}/{len(results)})"


def report(questions: list[dict], results: list[list[str]]) -> str:
    """The Markdown report for questions and the hit keys (in rank order) retrieved for each."""
    expected = [q["expected_keys"] for q in questions]
    lines = [f"## recall@k ({len(questions)} questions, top {max(KS)} chunks each)", "", "| k | recall |", "|---|---|"]
    lines += [f"| {k} | {_recall_cell(results, expected, k)} |" for k in KS]

    by_tag = defaultdict(list)
    for i, q in enumerate(questions):
        for tag in q["tags"] or ["(untagged)"]:
            by_tag[tag].append(i)
    lines += ["", "## By tag", "", "| tag | questions | " + " | ".join(f"@{k}" for k in KS) + " |", "|---|---|" + "---|" * len(KS)]
    for tag, idx in sorted(by_tag.items()):
        cells = " | ".join(f"{recall_at_k([results[i] for i in idx], [expected[i] for i in idx], k):.2f}" for k in KS)
        lines.append(f"| {tag} | {len(idx)} | {cells} |")

    lines += [
        "", "## Expected document not ranked first", "",
        f"Rank `-` means no expected document in the top {max(KS)}.", "",
        "| id | tags | question | rank | top 3 keys |", "|---|---|---|---|---|",
    ]
    for q, keys in zip(questions, results, strict=True):
        rank = first_rank(keys, q["expected_keys"])
        if rank != 1:
            lines.append(
                f"| {q['id']} | {', '.join(q['tags'])} | {q['question']} | {rank or '-'} | {'<br>'.join(keys[:3])} |"
            )

    overlap = [(q, keys) for q, keys in zip(questions, results, strict=True) if "gitlab-overlap" in q["tags"]]
    above = [q["id"] for q, keys in overlap if distractor_above(keys, q["expected_keys"])]
    lines += [
        "", "## GitLab pages as distractors", "",
        f"A GitLab handbook page ranked above the company document in {len(above)} of {len(overlap)}"
        f" gitlab-overlap questions{': ' + ', '.join(above) if above else ''}.",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from src.config import load_settings
    from src.rag.embedder import FastEmbedEmbedder
    from src.rag.pg_store import PgStore, open_search_pool
    from src.rag.retriever import Retriever

    settings = load_settings()
    if not settings.database_url:
        log.error("DATABASE_URL must be set")
        return 1
    questions = json.loads(QUESTIONS.read_text())
    embedder = FastEmbedEmbedder(settings.embedding_model, settings.embedding_cache_dir)
    with open_search_pool(settings.database_url) as pool:
        retriever = Retriever(embedder, PgStore(pool), max(KS))
        results = [[hit.s3_key for hit in retriever.search(q["question"])] for q in questions]
    print(report(questions, results), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
