#!/usr/bin/env python3
"""Test suite for scripts/pdf_to_markdown.py.

Plain asserts, no framework -- the converter itself has no dependencies
beyond PyMuPDF and neither does this. Run it directly:

    python3 tests/run_tests.py [name-substring ...]

Fixtures are generated on the fly (see make_fixtures.py) into a temporary
directory, so a run never touches the repo or leaves artifacts behind.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SCRIPT = os.path.join(REPO, "scripts", "pdf_to_markdown.py")
BASELINE_DIR = os.path.join(HERE, "baseline")

sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "scripts"))
import make_fixtures  # noqa: E402
import pdf_to_markdown  # noqa: E402

# Front-matter fields that legitimately differ between two runs of the same
# conversion: the timestamp, and the absolute path/checksum of a fixture
# regenerated into a fresh temp directory. Everything else is compared
# byte for byte.
VOLATILE_FIELDS = ("converted_at", "source_pdf", "source_crc32")


def normalize(markdown):
    """Drop the front-matter fields that can't be stable across runs."""
    return "\n".join(
        line for line in markdown.splitlines()
        if not any(line.startswith(field + ":") for field in VOLATILE_FIELDS)
    )


def run(*args, **kwargs):
    """Invoke the converter. Returns the CompletedProcess; never raises on a
    non-zero exit, so tests can assert on exit codes and stderr."""
    cwd = kwargs.pop("cwd", None)
    return subprocess.run(
        [sys.executable, SCRIPT, *args],
        capture_output=True, text=True, cwd=cwd,
    )


def run_ok(*args, **kwargs):
    proc = run(*args, **kwargs)
    assert proc.returncode == 0, f"exit {proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    return proc


def read(path):
    with open(path) as f:
        return f.read()


def body_of(markdown):
    """Everything after the front matter and the Contents block -- the part
    that carries actual document content."""
    parts = markdown.split("---\n", 2)
    rest = parts[2] if len(parts) == 3 else markdown
    rest = rest.lstrip("\n")
    if rest.startswith("## Contents"):
        blank = rest.find("\n\n")
        rest = rest[blank + 2:] if blank != -1 else ""
    return rest.strip("\n")


TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


# --------------------------------------------------------------------------
# Regression: the default invocation must keep producing what it produced
# before any of the scoping options existed.
# --------------------------------------------------------------------------

@test
def test_simple_matches_baseline(work):
    out = os.path.join(work, "simple.md")
    run_ok(os.path.join(work, "simple.pdf"), out)
    expected = read(os.path.join(BASELINE_DIR, "simple.md"))
    assert normalize(read(out)) == normalize(expected), (
        "default conversion drifted from tests/baseline/simple.md\n"
        "--- got ---\n" + read(out)
    )


@test
def test_conversion_is_idempotent(work):
    first = os.path.join(work, "a.md")
    second = os.path.join(work, "b.md")
    run_ok(os.path.join(work, "simple.pdf"), first)
    run_ok(os.path.join(work, "simple.pdf"), second, "--force")
    assert normalize(read(first)) == normalize(read(second))


@test
def test_unchanged_pdf_is_a_noop(work):
    out = os.path.join(work, "simple.md")
    run_ok(os.path.join(work, "simple.pdf"), out)
    before = read(out)
    proc = run_ok(os.path.join(work, "simple.pdf"), out)
    assert "Up to date" in proc.stdout, proc.stdout
    assert read(out) == before, "a no-op run rewrote the file"


# --------------------------------------------------------------------------
# --toc-only
# --------------------------------------------------------------------------

def contents_block(markdown):
    lines = markdown.splitlines()
    start = lines.index("## Contents")
    out = [lines[start]]
    for line in lines[start + 1:]:
        if not line.strip():
            break
        out.append(line)
    return "\n".join(out)


@test
def test_toc_only_matches_full_line_numbers(work):
    pdf = os.path.join(work, "simple.pdf")
    full = os.path.join(work, "full.md")
    run_ok(pdf, full)
    run_ok(pdf, "--toc-only")

    toc = read(os.path.join(work, "simple.toc.md"))
    assert "content_scope: toc-only" in toc, toc
    assert contents_block(toc) == contents_block(read(full)), (
        "the index's line numbers must address the full conversion\n"
        f"--- toc-only ---\n{contents_block(toc)}\n--- full ---\n{contents_block(read(full))}"
    )


@test
def test_toc_only_omits_the_body(work):
    run_ok(os.path.join(work, "simple.pdf"), "--toc-only")
    toc = read(os.path.join(work, "simple.toc.md"))
    assert "Worn drive belt" not in toc, "body content leaked into the index"
    assert len(toc) < len(read(os.path.join(BASELINE_DIR, "simple.md")))


@test
def test_toc_only_without_headings_fails_loudly(work):
    out = os.path.join(work, "no_headings.toc.md")
    proc = run(os.path.join(work, "no_headings.pdf"), "--toc-only")
    assert proc.returncode != 0, "an empty index should not be reported as success"
    assert "no headings detected" in proc.stderr, proc.stderr
    assert not os.path.exists(out), "wrote an empty index file anyway"


# --------------------------------------------------------------------------
# --section
# --------------------------------------------------------------------------

PAGE_MARKER_RE = re.compile(r"^<!-- page \d+ -->$")


def content_chunks(markdown):
    """The body's chunks with page markers dropped -- the actual content,
    independent of how provenance markers happen to be re-emitted."""
    return [c for c in body_of(markdown).split("\n\n") if not PAGE_MARKER_RE.match(c)]


def top_level_titles(markdown):
    titles = []
    for line in body_of(markdown).splitlines():
        if line.startswith("# "):
            titles.append(line[2:])
    return titles


@test
def test_sections_cover_the_whole_body(work):
    """Property: extracting every top-level section one at a time and
    concatenating them reproduces the full body, with nothing lost and
    nothing repeated."""
    pdf = os.path.join(work, "simple.pdf")
    full_path = os.path.join(work, "full.md")
    run_ok(pdf, full_path)
    full = read(full_path)

    titles = top_level_titles(full)
    assert len(titles) >= 2, f"fixture needs several top-level sections, got {titles}"

    pieces = []
    for title in titles:
        out = os.path.join(work, f"section-{slug(title)}.md")
        run_ok(pdf, out, "--section", title)
        pieces.extend(content_chunks(read(out)))

    expected = content_chunks(full)
    first_heading = next(i for i, c in enumerate(expected) if c.startswith("#"))
    assert pieces == expected[first_heading:], (
        "sections don't tile the body\n"
        f"--- concatenated ---\n{pieces}\n--- expected ---\n{expected[first_heading:]}"
    )


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


@test
def test_section_records_its_source_lines(work):
    pdf = os.path.join(work, "simple.pdf")
    full_path = os.path.join(work, "full.md")
    run_ok(pdf, full_path)
    run_ok(pdf, "--section", "Specifications")

    section = read(os.path.join(work, "simple.specifications.md"))
    assert "content_scope: section" in section, section
    assert "section_title: Specifications" in section, section

    span = re.search(r"section_source_lines: (\d+)-(\d+)", section)
    assert span, section
    start = int(span.group(1))
    toc_line = re.search(r"- Specifications \(line (\d+)", read(full_path))
    assert toc_line and int(toc_line.group(1)) == start, (
        f"section starts at {start} but the Contents block says {toc_line and toc_line.group(1)}"
    )

    full_lines = read(full_path).splitlines()
    assert full_lines[start - 1] == "## Specifications", full_lines[start - 1]
    end = int(span.group(2))
    assert full_lines[end - 1].strip(), "source line range ends past the section's last line"


@test
def test_section_keeps_subsections_unless_told_otherwise(work):
    pdf = os.path.join(work, "simple.pdf")
    run_ok(pdf, os.path.join(work, "with.md"), "--section", "Model X200 Service Manual")
    run_ok(pdf, os.path.join(work, "without.md"), "--section", "Model X200 Service Manual",
           "--no-subsections")
    assert "## Overview" in read(os.path.join(work, "with.md"))
    assert "## Overview" not in read(os.path.join(work, "without.md"))


@test
def test_section_match_is_case_insensitive_and_substring(work):
    pdf = os.path.join(work, "simple.pdf")
    run_ok(pdf, os.path.join(work, "ci.md"), "--section", "maintenance schedule")
    assert "## Maintenance Schedule" in read(os.path.join(work, "ci.md"))
    run_ok(pdf, os.path.join(work, "sub.md"), "--section", "Appen")
    assert "# Appendix" in read(os.path.join(work, "sub.md"))


@test
def test_unmatched_section_lists_the_alternatives(work):
    proc = run(os.path.join(work, "simple.pdf"), "--section", "Nonexistent")
    assert proc.returncode == 2, proc.returncode
    assert "matches no heading" in proc.stderr, proc.stderr
    assert "Maintenance Schedule" in proc.stderr, proc.stderr


@test
def test_ambiguous_section_refuses_to_guess(work):
    # "e" is a substring of every heading in the fixture.
    proc = run(os.path.join(work, "simple.pdf"), "--section", "e")
    assert proc.returncode == 2, proc.returncode
    assert "be more specific" in proc.stderr, proc.stderr


# --------------------------------------------------------------------------
# --pages
# --------------------------------------------------------------------------

@test
def test_pages_extracts_only_the_requested_range(work):
    pdf = os.path.join(work, "simple.pdf")
    run_ok(pdf, "--pages", "2")
    out = read(os.path.join(work, "simple.p2.md"))
    assert "content_scope: pages" in out, out
    assert "page_range: 2-2" in out, out
    assert "## Specifications" in out
    assert "## Overview" not in out
    assert "# Appendix" not in out


@test
def test_pages_keeps_real_page_numbers(work):
    run_ok(os.path.join(work, "simple.pdf"), "--pages", "2-3")
    out = read(os.path.join(work, "simple.p2-3.md"))
    assert "<!-- page 2 -->" in out and "<!-- page 3 -->" in out, out
    assert "<!-- page 1 -->" not in out, "renumbered the slice from 1"


@test
def test_pages_matches_the_full_conversion_content(work):
    """A page range must produce the same markdown for those pages as a full
    conversion does -- same heading levels, same tables, same wording."""
    pdf = os.path.join(work, "simple.pdf")
    full_path = os.path.join(work, "full.md")
    run_ok(pdf, full_path)
    run_ok(pdf, "--pages", "2")

    sliced = content_chunks(read(os.path.join(work, "simple.p2.md")))
    full_body = body_of(read(full_path))
    page_two = full_body.split("<!-- page 2 -->")[1].split("<!-- page 3 -->")[0]
    expected = [c for c in page_two.strip("\n").split("\n\n") if c]
    assert sliced == expected, f"\n--- sliced ---\n{sliced}\n--- expected ---\n{expected}"


@test
def test_pages_open_ended_runs_to_the_end(work):
    run_ok(os.path.join(work, "simple.pdf"), "--pages", "2-")
    out = read(os.path.join(work, "simple.p2-end.md"))
    assert "page_range: 2-3" in out, out
    assert "# Appendix" in out


@test
def test_pages_past_the_end_is_an_error_not_an_empty_file(work):
    proc = run(os.path.join(work, "simple.pdf"), "--pages", "99")
    assert proc.returncode == 2, proc.returncode
    assert "has 3 page(s)" in proc.stderr, proc.stderr
    assert not os.path.exists(os.path.join(work, "simple.p99.md"))


@test
def test_malformed_page_spec_is_rejected(work):
    proc = run(os.path.join(work, "simple.pdf"), "--pages", "abc")
    assert proc.returncode == 1, proc.returncode
    assert "--pages expects" in proc.stderr, proc.stderr


@test
def test_scope_flags_are_mutually_exclusive(work):
    proc = run(os.path.join(work, "simple.pdf"), "--toc-only", "--pages", "1")
    assert proc.returncode == 1, proc.returncode
    assert "mutually exclusive" in proc.stderr, proc.stderr


# --------------------------------------------------------------------------
# --split
# --------------------------------------------------------------------------

def index_entries(index_markdown):
    """(title, filename, line) for every Contents entry in a split index."""
    return [(m.group(1), m.group(2), int(m.group(3)))
            for m in re.finditer(r"- \[(.+?)\]\((.+?)\) \(line (\d+)\)", index_markdown)]


@test
def test_split_writes_an_index_and_one_file_per_section(work):
    out = os.path.join(work, "split")
    run_ok(os.path.join(work, "simple.pdf"), out, "--split")
    names = sorted(os.listdir(out))
    assert names == ["01-model-x200-service-manual.md", "02-appendix.md", "index.md"], names

    index = read(os.path.join(out, "index.md"))
    assert "content_scope: split" in index and "split_level: 1" in index, index
    child = read(os.path.join(out, "02-appendix.md"))
    assert "parent_document: index.md" in child, child
    assert "section_title: Appendix" in child, child
    assert "section_pages: 3" in child, child


@test
def test_split_index_links_land_on_the_right_line(work):
    out = os.path.join(work, "split")
    run_ok(os.path.join(work, "simple.pdf"), out, "--split")
    entries = index_entries(read(os.path.join(out, "index.md")))
    assert len(entries) == 5, entries
    for title, name, line_no in entries:
        target = os.path.join(out, name)
        assert os.path.exists(target), f"index links to a missing file: {name}"
        lines = read(target).splitlines()
        assert lines[line_no - 1].lstrip("#").strip() == title, (
            f"{name} line {line_no} holds {lines[line_no - 1]!r}, not {title!r}"
        )


@test
def test_split_children_cover_the_whole_body(work):
    pdf = os.path.join(work, "simple.pdf")
    full_path = os.path.join(work, "full.md")
    out = os.path.join(work, "split")
    run_ok(pdf, full_path)
    run_ok(pdf, out, "--split")

    pieces = []
    for name in sorted(os.listdir(out)):
        if name != "index.md":
            pieces.extend(content_chunks(read(os.path.join(out, name))))
    expected = content_chunks(read(full_path))
    first_heading = next(i for i, c in enumerate(expected) if c.startswith("#"))
    assert pieces == expected[first_heading:], f"\n{pieces}\n!=\n{expected[first_heading:]}"


@test
def test_split_level_two_cuts_deeper(work):
    pdf = os.path.join(work, "simple.pdf")
    out = os.path.join(work, "split2")
    run_ok(pdf, out, "--split", "--split-level", "2")
    names = sorted(n for n in os.listdir(out) if n != "index.md")
    assert names == [
        "01-model-x200-service-manual.md",
        "02-overview.md",
        "03-specifications.md",
        "04-maintenance-schedule.md",
        "05-appendix.md",
    ], names


@test
def test_split_without_headings_fails_loudly(work):
    proc = run(os.path.join(work, "no_headings.pdf"), os.path.join(work, "split"), "--split")
    assert proc.returncode == 2, proc.returncode
    assert "nothing to cut on" in proc.stderr, proc.stderr


@test
def test_split_rerun_is_a_noop_but_a_deeper_split_is_not(work):
    pdf = os.path.join(work, "simple.pdf")
    out = os.path.join(work, "split")
    run_ok(pdf, out, "--split")
    again = run_ok(pdf, out, "--split")
    assert "Up to date" in again.stdout, again.stdout

    deeper = run_ok(pdf, out, "--split", "--split-level", "2")
    assert "Up to date" not in deeper.stdout, deeper.stdout
    assert "split_level: 2" in read(os.path.join(out, "index.md"))


# --------------------------------------------------------------------------
# --strip-running-heads
# --------------------------------------------------------------------------

@test
def test_running_heads_are_removed(work):
    pdf = os.path.join(work, "running_heads.pdf")
    plain = os.path.join(work, "plain.md")
    stripped = os.path.join(work, "stripped.md")
    run_ok(pdf, plain)
    run_ok(pdf, stripped, "--strip-running-heads")

    before, after = read(plain), read(stripped)
    assert "Acme Industrial Handbook" in before and "Page 1 of 8" in before, before
    assert "Acme Industrial Handbook" not in after, after
    assert "Page 1 of 8" not in after and "Page 5 of 8" not in after, after
    assert "removed_running_heads: 2" in after, after
    # ... and nothing else went with them.
    for n in range(1, 9):
        assert f"Section {n} covers routine operation" in after, f"lost body text on page {n}"


@test
def test_repeated_heading_survives_stripping(work):
    """"Chapter N" sits inside the top band and repeats on every page, so
    frequency and position both flag it -- but it reads as a heading, and a
    heading is never dropped."""
    out = os.path.join(work, "stripped.md")
    run_ok(os.path.join(work, "running_heads.pdf"), out, "--strip-running-heads")
    body = read(out)
    for n in range(1, 9):
        assert f"# Chapter {n}" in body, f"dropped the Chapter {n} heading"


@test
def test_stripping_is_inert_without_running_heads(work):
    pdf = os.path.join(work, "plain_long.pdf")
    plain = os.path.join(work, "plain.md")
    stripped = os.path.join(work, "stripped.md")
    run_ok(pdf, plain)
    run_ok(pdf, stripped, "--strip-running-heads")
    assert body_of(read(plain)) == body_of(read(stripped)), (
        "a document with no repeated margins came out different anyway"
    )
    assert "removed_running_heads: 0" in read(stripped)


@test
def test_stripping_is_a_noop_on_short_documents(work):
    pdf = os.path.join(work, "simple.pdf")  # 3 pages, below the 5-page floor
    plain = os.path.join(work, "plain.md")
    stripped = os.path.join(work, "stripped.md")
    run_ok(pdf, plain)
    run_ok(pdf, stripped, "--strip-running-heads")
    assert body_of(read(plain)) == body_of(read(stripped))


@test
def test_stripping_keeps_contents_line_numbers_honest(work):
    """removed_running_heads is a front-matter line like any other, so the
    Contents block has to count it when saying where the body starts."""
    out = os.path.join(work, "stripped.md")
    run_ok(os.path.join(work, "running_heads.pdf"), out, "--strip-running-heads")
    markdown = read(out)
    lines = markdown.splitlines()
    for entry in re.finditer(r"- (Chapter \d+) \(line (\d+)", markdown):
        title, line_no = entry.group(1), int(entry.group(2))
        assert lines[line_no - 1] == f"# {title}", (
            f"Contents points at line {line_no} for {title}, which holds "
            f"{lines[line_no - 1]!r}"
        )


# --------------------------------------------------------------------------
# --no-page-markers
# --------------------------------------------------------------------------

@test
def test_no_page_markers_keeps_the_contents_pages(work):
    pdf = os.path.join(work, "simple.pdf")
    plain = os.path.join(work, "plain.md")
    bare = os.path.join(work, "bare.md")
    run_ok(pdf, plain)
    run_ok(pdf, bare, "--no-page-markers")

    out = read(bare)
    assert "<!-- page" not in out, out
    assert "page_markers: false" in out, out
    # Coarse provenance survives: the Contents block still names the pages.
    assert re.search(r"- Specifications \(line \d+, page 2\)", out), contents_block(out)
    assert content_chunks(read(plain)) == content_chunks(out), "content changed, not just markers"


@test
def test_no_page_markers_line_numbers_are_still_right(work):
    out = os.path.join(work, "bare.md")
    run_ok(os.path.join(work, "simple.pdf"), out, "--no-page-markers")
    markdown = read(out)
    lines = markdown.splitlines()
    for entry in re.finditer(r"- +(.+?) \(line (\d+),", markdown):
        title, line_no = entry.group(1).strip(), int(entry.group(2))
        assert lines[line_no - 1].lstrip("#").strip() == title, (
            f"Contents points at line {line_no} for {title!r}, which holds "
            f"{lines[line_no - 1]!r}"
        )


@test
def test_no_page_markers_applies_to_sections_too(work):
    run_ok(os.path.join(work, "simple.pdf"), "--section", "Specifications", "--no-page-markers")
    out = read(os.path.join(work, "simple.specifications.md"))
    assert "<!-- page" not in out, out
    assert "## Specifications" in out


@test
def test_page_markers_are_part_of_cache_identity(work):
    pdf = os.path.join(work, "simple.pdf")
    out = os.path.join(work, "same-name.md")
    run_ok(pdf, out, "--no-page-markers")
    proc = run_ok(pdf, out)
    assert "Up to date" not in proc.stdout, proc.stdout
    assert "<!-- page 1 -->" in read(out)


# --------------------------------------------------------------------------
# Whitespace compression
# --------------------------------------------------------------------------

@test
def test_compress_whitespace_thins_blank_runs_and_trailing_spaces(_work):
    compress = pdf_to_markdown.compress_whitespace
    assert compress("a   \n\n\n\nb") == "a\n\nb"
    assert compress("| x | y |   \n|---|---|") == "| x | y |\n|---|---|"
    # Leading indentation is structure, not slack.
    assert compress("  - nested") == "  - nested"
    assert compress("a\n\nb") == "a\n\nb"


@test
def test_compress_chunks_drops_empty_chunks(_work):
    assert pdf_to_markdown.compress_chunks(["a", "   ", "", "b"]) == ["a", "b"]


# --------------------------------------------------------------------------
# Cache: CRC32 alone isn't identity any more
# --------------------------------------------------------------------------

@test
def test_strip_running_heads_is_part_of_cache_identity(work):
    pdf = os.path.join(work, "running_heads.pdf")
    out = os.path.join(work, "same-name.md")
    run_ok(pdf, out, "--strip-running-heads")
    proc = run_ok(pdf, out)
    assert "Up to date" not in proc.stdout, proc.stdout
    assert "Acme Industrial Handbook" in read(out), "the untrimmed conversion never happened"

@test
def test_different_scope_is_not_a_noop(work):
    """The bug the scoping options introduce: same PDF, same output path, but
    a request for different content. The CRC32 matches and the run must
    happen anyway."""
    pdf = os.path.join(work, "simple.pdf")
    out = os.path.join(work, "shared-name.md")
    run_ok(pdf, out, "--pages", "1")
    assert "page_range: 1-1" in read(out)

    proc = run_ok(pdf, out)
    assert "Up to date" not in proc.stdout, "an index/slice satisfied a full-conversion request"
    full = read(out)
    assert "content_scope" not in full, full
    assert "# Appendix" in full, "the full conversion never happened"


@test
def test_same_scope_is_still_a_noop(work):
    pdf = os.path.join(work, "simple.pdf")
    run_ok(pdf, "--section", "Appendix")
    proc = run_ok(pdf, "--section", "Appendix")
    assert "Up to date" in proc.stdout, proc.stdout


@test
def test_different_page_range_is_not_a_noop(work):
    pdf = os.path.join(work, "simple.pdf")
    out = os.path.join(work, "range.md")
    run_ok(pdf, out, "--pages", "1")
    proc = run_ok(pdf, out, "--pages", "2")
    assert "Up to date" not in proc.stdout, proc.stdout
    assert "page_range: 2-2" in read(out)


@test
def test_different_section_is_not_a_noop(work):
    pdf = os.path.join(work, "simple.pdf")
    out = os.path.join(work, "sec.md")
    run_ok(pdf, out, "--section", "Appendix")
    proc = run_ok(pdf, out, "--section", "Overview")
    assert "Up to date" not in proc.stdout, proc.stdout
    assert "section_title: Overview" in read(out)


@test
def test_list_cache_distinguishes_scopes(work):
    pdf = os.path.join(work, "simple.pdf")
    run_ok(pdf)
    run_ok(pdf, "--toc-only")
    run_ok(pdf, "--section", "Appendix")
    proc = run_ok("--list-cache", work)
    assert "toc-only" in proc.stdout, proc.stdout
    assert "section: Appendix" in proc.stdout, proc.stdout
    assert proc.stdout.count("up to date") == 3, proc.stdout


@test
def test_unknown_option_is_rejected(work):
    proc = run(os.path.join(work, "simple.pdf"), "--nope")
    assert proc.returncode != 0
    assert "Unknown option" in proc.stderr, proc.stderr


def main(selectors):
    root = tempfile.mkdtemp(prefix="pdf2md-tests-")
    try:
        fixtures = make_fixtures.build_all(os.path.join(root, "fixtures"))
        selected = [t for t in TESTS if not selectors or any(s in t.__name__ for s in selectors)]
        failures = []
        for t in selected:
            # Each test gets its own copy of the fixtures: conversions write
            # next to their source PDF by default, and --list-cache reports
            # every output in a folder, so a shared directory would make one
            # test's leftovers show up in another's assertions.
            work = os.path.join(root, t.__name__)
            shutil.copytree(fixtures, work)
            try:
                t(work)
            except AssertionError as exc:
                failures.append((t.__name__, str(exc)))
                print(f"FAIL {t.__name__}")
            except Exception as exc:  # noqa: BLE001 - report, don't abort the suite
                failures.append((t.__name__, f"{type(exc).__name__}: {exc}"))
                print(f"ERROR {t.__name__}")
            else:
                print(f"ok   {t.__name__}")
        print(f"---\n{len(selected) - len(failures)}/{len(selected)} passed")
        for name, message in failures:
            print(f"\n=== {name} ===\n{message}")
        return 1 if failures else 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
