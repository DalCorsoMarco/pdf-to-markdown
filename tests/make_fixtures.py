#!/usr/bin/env python3
"""Build the small PDFs the test suite runs against.

Fixtures are generated, never committed: PyMuPDF is already a hard
requirement of the converter, so the repo carries the recipe instead of
binary artifacts.

Content is fixed, but the bytes are not: PyMuPDF writes a fresh file ID on
every save, so two runs produce PDFs with different CRC32s. Nothing depends
on cross-run byte stability -- the suite builds its fixtures once into a
temp directory and works within that -- but a test that compares a stored
checksum against a regenerated fixture would be wrong to expect a match.

    python3 tests/make_fixtures.py [output_dir]

Default output_dir is tests/fixtures/ next to this file.
"""
import os
import sys

import fitz

BODY_SIZE = 10.0
H1_SIZE = 20.0
H2_SIZE = 14.0

LEFT = 72.0
TOP = 72.0
LINE_GAP = 16.0


def _new_doc():
    doc = fitz.open()
    # Keeps the fixture free of a creation timestamp and producer string --
    # not enough for byte-stability (see the module docstring), just less
    # incidental noise in a file the tests read back.
    doc.set_metadata({})
    return doc


def _write_lines(page, lines, top=TOP):
    """lines: list of (text, font_size). Laid out one per line, single column."""
    y = top
    for text, size in lines:
        page.insert_text((LEFT, y), text, fontsize=size, fontname="helv")
        y += size + LINE_GAP


def _save(doc, path):
    doc.save(path, garbage=4, deflate=True, clean=True)
    doc.close()
    print(f"wrote {path}")


def make_simple(path):
    """3 pages, a clear H1/H2 heading hierarchy, a label line, and a dN table."""
    doc = _new_doc()

    page = doc.new_page()
    _write_lines(page, [
        ("Model X200 Service Manual", H1_SIZE),
        ("Overview", H2_SIZE),
        ("The X200 is a mid-range unit intended for continuous duty.", BODY_SIZE),
        ("It ships with a one-year limited warranty.", BODY_SIZE),
        ("Manufacturer: Acme Industrial", BODY_SIZE),
    ])

    page = doc.new_page()
    _write_lines(page, [
        ("Specifications", H2_SIZE),
        ("Rated voltage is 230 V at 50 Hz.", BODY_SIZE),
        ("Continuous output is 1.8 kW.", BODY_SIZE),
        ("d8 Common Causes", BODY_SIZE),
        ("1 Worn drive belt or misaligned pulley.", BODY_SIZE),
        ("2 Loose mounting bolt on the motor bracket.", BODY_SIZE),
        ("3 Blocked intake filter, restricting airflow.", BODY_SIZE),
    ])

    page = doc.new_page()
    _write_lines(page, [
        ("Maintenance Schedule", H2_SIZE),
        ("Inspect the drive belt every 500 operating hours.", BODY_SIZE),
        ("Replace the intake filter annually.", BODY_SIZE),
        ("Appendix", H1_SIZE),
        ("Torque figures are listed in newton-metres throughout.", BODY_SIZE),
    ])

    _save(doc, path)


def make_running_heads(path, pages=8):
    """8 pages carrying the same running head and footer on every page --
    the shape --strip-running-heads exists to remove."""
    doc = _new_doc()
    for n in range(1, pages + 1):
        page = doc.new_page()
        height = page.rect.height
        page.insert_text((LEFT, 30.0), "Acme Industrial Handbook", fontsize=BODY_SIZE, fontname="helv")
        _write_lines(page, [
            (f"Chapter {n}", H2_SIZE),
            (f"Section {n} covers routine operation of the unit.", BODY_SIZE),
            (f"Follow procedure {n} exactly as written before servicing.", BODY_SIZE),
        ], top=TOP)
        page.insert_text((LEFT, height - 30.0), f"Page {n} of {pages}", fontsize=BODY_SIZE, fontname="helv")
    _save(doc, path)


def make_plain_long(path, pages=8):
    """8 pages of the same shape as running_heads.pdf but with nothing
    repeated in the margins -- the control case, where running-head detection
    must find nothing at all."""
    doc = _new_doc()
    for n in range(1, pages + 1):
        page = doc.new_page()
        _write_lines(page, [
            (f"Chapter {n}", H2_SIZE),
            (f"Section {n} covers routine operation of the unit.", BODY_SIZE),
            (f"Follow procedure {n} exactly as written before servicing.", BODY_SIZE),
        ], top=TOP)
    _save(doc, path)


def make_no_headings(path):
    """2 pages of uniform body text -- nothing clears the heading threshold."""
    doc = _new_doc()
    for n in (1, 2):
        page = doc.new_page()
        _write_lines(page, [
            (f"This is page {n} of a document with no headings at all.", BODY_SIZE),
            ("Every line is set at the same size as every other line.", BODY_SIZE),
            ("There is nothing here for the heading heuristic to find.", BODY_SIZE),
        ])
    _save(doc, path)


def build_all(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    make_simple(os.path.join(out_dir, "simple.pdf"))
    make_running_heads(os.path.join(out_dir, "running_heads.pdf"))
    make_plain_long(os.path.join(out_dir, "plain_long.pdf"))
    make_no_headings(os.path.join(out_dir, "no_headings.pdf"))
    return out_dir


if __name__ == "__main__":
    default_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
    build_all(sys.argv[1] if len(sys.argv) > 1 else default_dir)
