"""Download the GitLab handbook pages listed in data/gitlab_pages.txt.

The pages are supplementary support-practice documents for the RAG demo.
Their content license could not be confirmed, so they are saved under
data/gitlab/ (git-ignored) and uploaded to S3, never committed.

For each page URL the script downloads the page's Markdown source from the
handbook repository, strips the Hugo front matter and shortcodes, and saves
it as data/gitlab/<slug>.md. It also writes data/gitlab/manifest.json in
the same shape as data/sample/manifest.json.

Run from the repo root:  python scripts/fetch_gitlab_pages.py
"""

import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "data" / "gitlab_pages.txt"
OUT = ROOT / "data" / "gitlab"

HANDBOOK_PREFIX = "https://handbook.gitlab.com/"
RAW_PREFIX = "https://gitlab.com/gitlab-com/content-sites/handbook/-/raw/main/content/"
SUPPORT_PREFIX = "https://handbook.gitlab.com/handbook/support/"
USER_AGENT = "internal-agent-rag-dataset-fetch"
SHORTCODE = re.compile(r"\{\{[<%].*?[%>]\}\}", re.DOTALL)


def raw_url_for(page_url: str) -> str:
    path = page_url.removeprefix(HANDBOOK_PREFIX).strip("/")
    return f"{RAW_PREFIX}{path}.md"


def index_url_for(page_url: str) -> str:
    """Section pages live in <folder>/_index.md instead of <folder>.md."""
    path = page_url.removeprefix(HANDBOOK_PREFIX).strip("/")
    return f"{RAW_PREFIX}{path}/_index.md"


def slug_for(page_url: str) -> str:
    return page_url.removeprefix(SUPPORT_PREFIX).strip("/").replace("/", "--")


def split_front_matter(text: str) -> tuple[str | None, str]:
    """Return (title, body). Handles YAML (---) and TOML (+++) front matter."""
    for fence in ("---", "+++"):
        if text.startswith(fence + "\n"):
            end = text.find("\n" + fence, len(fence))
            if end == -1:
                break
            header = text[len(fence) + 1 : end]
            body = text[end + len(fence) + 1 :].lstrip("\n")
            match = re.search(r"^title\s*[:=]\s*[\"']?(.+?)[\"']?\s*$", header, re.MULTILINE)
            return (match.group(1) if match else None), body
    return None, text


def clean_body(text: str) -> str:
    return SHORTCODE.sub("", text)


def download(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def fetch_markdown(page_url: str) -> str:
    try:
        return download(raw_url_for(page_url))
    except urllib.error.HTTPError as err:
        if err.code != 404:
            raise
        return download(index_url_for(page_url))


def manifest_entry(url: str, slug: str, title: str | None) -> dict:
    """Handbook pages are published on the web, so they are public."""
    return {
        "title": f"GitLab Support Handbook: {title or slug}",
        "allowed_groups": ["support"],
        "sensitivity": "public",
        "version_date": None,
        "source_url": url,
    }


def main() -> int:
    urls = [line.strip() for line in PAGES.read_text().splitlines() if line.startswith("https://")]
    OUT.mkdir(parents=True, exist_ok=True)
    manifest, failed = {}, []
    for url in urls:
        slug = slug_for(url)
        try:
            title, body = split_front_matter(fetch_markdown(url))
        except (urllib.error.URLError, TimeoutError) as err:
            print(f"failed  {url}: {err}", file=sys.stderr)
            failed.append(url)
            continue
        (OUT / f"{slug}.md").write_text(clean_body(body), encoding="utf-8")
        manifest[f"gitlab-handbook/{slug}.md"] = manifest_entry(url, slug, title)
        print(f"saved   {slug}.md")
        time.sleep(0.5)  # one request at a time, gently
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"{len(manifest)} saved, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
