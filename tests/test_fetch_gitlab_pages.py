import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "fetch_gitlab_pages.py"
spec = importlib.util.spec_from_file_location("fetch_gitlab_pages", SCRIPT)
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)

PAGE = "https://handbook.gitlab.com/handbook/support/workflows/ticket_triage/"


def test_raw_url_points_at_the_markdown_source():
    assert fetch.raw_url_for(PAGE) == (
        "https://gitlab.com/gitlab-com/content-sites/handbook/-/raw/main/"
        "content/handbook/support/workflows/ticket_triage.md"
    )


def test_slug_flattens_the_path():
    assert fetch.slug_for(PAGE) == "workflows--ticket_triage"


def test_yaml_front_matter_is_stripped_and_title_returned():
    text = "---\ntitle: Ticket triage\ndescription: x\n---\n\n## Body\nText"
    assert fetch.split_front_matter(text) == ("Ticket triage", "## Body\nText")


def test_hugo_shortcodes_are_removed():
    assert fetch.clean_body('Before {{< alert type="note" >}}Inside{{< /alert >}} after') == "Before Inside after"


def test_text_without_front_matter_is_kept():
    assert fetch.split_front_matter("Just text") == (None, "Just text")


def test_manifest_entry_marks_handbook_pages_public():
    assert fetch.manifest_entry(PAGE, "workflows--ticket_triage", "Ticket Triage") == {
        "title": "GitLab Support Handbook: Ticket Triage",
        "allowed_groups": ["support"],
        "sensitivity": "public",
        "version_date": None,
        "source_url": PAGE,
    }


def test_manifest_entry_falls_back_to_the_slug_for_the_title():
    assert fetch.manifest_entry(PAGE, "workflows--ticket_triage", None)["title"] == (
        "GitLab Support Handbook: workflows--ticket_triage"
    )
