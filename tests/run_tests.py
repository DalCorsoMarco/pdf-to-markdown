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
import make_fixtures  # noqa: E402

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


@test
def test_unknown_option_is_rejected(work):
    proc = run(os.path.join(work, "simple.pdf"), "--nope")
    assert proc.returncode != 0
    assert "Unknown option" in proc.stderr, proc.stderr


def main(selectors):
    work = tempfile.mkdtemp(prefix="pdf2md-tests-")
    try:
        make_fixtures.build_all(work)
        selected = [t for t in TESTS if not selectors or any(s in t.__name__ for s in selectors)]
        failures = []
        for t in selected:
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
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
