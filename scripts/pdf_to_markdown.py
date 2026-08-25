#!/usr/bin/env python3
"""
Deterministic PDF -> Markdown converter for visually rich, multi-column
documents (manuals, sourcebooks, structured reference documents, and
similar layouts).

This is a pure, self-contained script: no model/LLM is involved in reading
or composing the output. Everything -- column-aware reading order, heading
levels, "Label: value" lines, and dN random/roll tables -- is inferred from
per-line font size, position, and text patterns alone. That trade-off means:

  - It's fast, free, and fully repeatable (same PDF in -> same Markdown out).
  - It only extracts text; images are never embedded in the output. Pages
    with no real text layer at all (scanned pages) are handled via local OCR
    instead (see below) -- but a normal page's own illustrations are always
    just skipped, OCR or not.
  - Heading levels, tables, and label lines are detected with heuristics
    tuned against real-world multi-column reference documents. Unusual
    templates (unlabeled sidebars, 3+ column layouts, unconventional
    tables) may not be recognized correctly -- always skim the output
    against the source before trusting it fully.

Detection works line-by-line, not block-by-block: PyMuPDF's own block
grouping sometimes merges a heading line together with the body text right
before or after it (e.g. a paragraph's last line and the next section's
heading end up in the same "block"). Classifying every line independently
by its own font size avoids inheriting one line's size for its neighbors.

Every output file starts with a small YAML front-matter block recording the
source PDF's path and CRC32 checksum, followed by a "Contents" table of
contents that lists every heading with the line number it starts on and,
right after it, the source PDF page it starts on (e.g. "(line 42, page
7)"). The body itself also carries an invisible `<!-- page N -->` marker
before each PDF page's content, so *any* piece of information -- not just
headings -- can be traced back to its source page by scanning up to the
nearest marker; it's an HTML comment, so it doesn't clutter a rendered
preview but is still there in the raw text. Two things fall out of the
front matter + Contents block specifically:

  - Re-running the script on a PDF that hasn't changed is a no-op: it
    recomputes the CRC32 (cheap), sees it matches what's recorded in the
    existing .md, and skips the reconversion instead of redoing the work.
    Pass --force to regenerate anyway (e.g. after changing this script).
  - Anything reading the resulting Markdown -- a person or a model -- can
    jump straight to the section it needs via the Contents block instead of
    reading the whole file top to bottom.

Pages with no real text layer (scanned/rasterized pages) fall back to local
OCR via Tesseract (through pytesseract), when it's installed -- still no
model/LLM involved, just a different piece of local software. Pages that
already have real text never pay for this; OCR only kicks in per-page, only
when needed. Recognized words are grouped back into lines with the same
{bbox, text, font_size} shape as real text, so OCR'd pages flow through the
exact same column/heading/table logic. If Tesseract isn't installed, those
pages just come out empty and a one-line hint is printed -- pass --no-ocr to
skip even trying.

Converting a document is already free; *reading* the result is not, and on a
long manual that's the whole remaining cost. So the output doesn't have to
be the whole document: --toc-only writes just the index, --section pulls out
one heading's content, --pages a page range, and --split a folder of one
file per section. The intended sequence for a long PDF is index first, then
one section -- a few KB instead of a few hundred. Every one of these is
opt-in; with no options the output is byte-for-byte what it always was.

Usage:
    python3 pdf_to_markdown.py <input.pdf> [output.md] [--force] [--jobs N] [--no-ocr]
    python3 pdf_to_markdown.py <folder> [output_folder] [--recursive] [--force] [--jobs N] [--no-ocr]
    python3 pdf_to_markdown.py <input.pdf> --toc-only
    python3 pdf_to_markdown.py <input.pdf> --section "<heading>" [--no-subsections]
    python3 pdf_to_markdown.py <input.pdf> --pages N | N-M | N- [--fast-stats]
    python3 pdf_to_markdown.py <input.pdf> [output_folder] --split [--split-level N]
    python3 pdf_to_markdown.py --list-cache <folder> [--recursive]

Any conversion also takes --strip-running-heads (drop repeated headers and
footers) and --no-page-markers (omit the <!-- page N --> comments). Both
change the body, so both are recorded in the front matter and both count as
part of what makes an existing output up to date -- see output_is_current.

Single-file mode: if output.md is omitted, it is written next to the input
PDF using the same base name (e.g. manual.pdf -> manual.md).

Folder mode (triggers automatically when the argument is a directory):
converts every .pdf found directly inside it. Without output_folder, each
.md is written next to its source PDF; with it, outputs go there instead,
mirroring the subfolder structure. Add --recursive to also descend into
subfolders.

Both modes print progress as they run -- which page is being extracted,
which is being converted, then a final "Wrote: ..." per file -- instead of
producing no output until the whole run finishes; useful both at a
terminal and for an agent running this script, so a long batch's progress
is visible rather than silent.

--list-cache <folder> [--recursive]: reports every .md in <folder> that
carries this script's front matter (see build_document) -- its source PDF,
page count, scope, and conversion timestamp -- plus whether it's still up to
date with that PDF's current CRC32. Pure lookup, no conversion happens. The
scope column matters because one PDF can now have several outputs (a full
conversion, an index, a section); without it they'd read as duplicates.

--jobs N (default: CPU count): splits work across N worker processes
instead of handling it one piece at a time. Real
processes, not threads -- Python's GIL means threads wouldn't actually
speed up this CPU-bound text/regex work, so processes are what deliver the
speedup --jobs is for. Output is byte-for-byte identical to --jobs 1
(aside from the front matter's timestamp); only wall-clock time changes.
In single-file mode this splits *that PDF's pages* across N workers, and
mainly pays off on longer documents where per-worker startup overhead is
small relative to the work. In folder mode with more than one PDF found,
every file's page-chunks -- from every PDF found, not just one at a time
-- are queued on the same shared pool of N workers, so a folder of many
PDFs converts concurrently instead of one after another, and one
page-heavy or OCR-heavy file among several small ones still gets most of
the available workers instead of being capped at a fixed per-file share.

OCR fallback: a page with zero extractable text (scanned/rasterized, no
real text layer at all) is rendered to an image and run through local
Tesseract OCR automatically -- pages that already have real text never pay
for this. Requires `pytesseract` + `Pillow` (pip) and the `tesseract`
binary itself (a system install: brew/apt/the Windows installer -- see
README.md). Without them, OCR is silently skipped and those pages come out
empty, same as before this feature existed. Pass --no-ocr to skip it even
when available. OCR text only has bounding boxes, not real font metadata,
so it's a serviceable but noisier proxy for heading detection than a real
text layer -- expect roll tables and paragraphs to still come out right,
but heading levels to occasionally need a manual look on OCR'd pages.
"""
import sys
import os
import re
import io
import math
import shutil
import zlib
import datetime
import functools
from concurrent.futures import ProcessPoolExecutor, as_completed

import fitz  # PyMuPDF

OCR_DPI = 200  # render resolution for OCR fallback; higher is slower but more accurate

TESSERACT_INSTALL_HINT = (
    "Tesseract OCR is not installed, so scanned/image-only pages can't be read.\n"
    "  macOS:   brew install tesseract\n"
    "  Linux:   apt-get install tesseract-ocr  (or your distro's equivalent)\n"
    "  Windows: https://github.com/UB-Mannheim/tesseract/wiki\n"
    "Then: pip install pytesseract pillow"
)

HEADING_SIZE_RATIO = 1.2      # a line's font size must be at least this much
                               # bigger than body text to count as a heading
MAX_HEADING_LEVELS = 4         # cap on how many distinct size tiers become
                               # H1..H4; anything smaller stays body text
COLUMN_GAP_RATIO = 0.08        # x-gap (relative to page width) that splits
                               # text into separate columns

TABLE_HEADER_RE = re.compile(r"^d(\d{1,3})\s+(.+)$")
TABLE_ROW_RE = re.compile(r"^(\d{1,3})\s+(.+)$")

# "Membership Level Perks", "Employee Level Benefits" -- the other common
# reference-table shape, pairing a level/tier column with a short
# one-word-ish category. Deliberately NOT used for multi-column progression
# tables (e.g. "Employee Level Base Salary Bonus Percent Vacation Days"),
# which happen to match this same header shape but need real multi-column
# parsing this script doesn't attempt -- see ROW_LOOKS_LIKE_PROSE_RE below
# for how those get told apart.
LEVEL_TABLE_HEADER_RE = re.compile(r"^([A-Za-z][A-Za-z ]{1,30}?)\s+(?:Level|LEVEL)\s+([A-Za-z][A-Za-z ]{1,30})$")
ORDINAL_ROW_RE = re.compile(r"^(\d{1,2}(?:st|nd|rd|th))\s+(.+)$", re.IGNORECASE)

# A genuine "Level | Spells" row's text is prose (spell names, usually
# comma-separated); a genuine multi-column numeric progression row's text is
# just a handful of short numbers/ordinals with no real words. Used only to
# decide, on the row right after a LEVEL_TABLE_HEADER_RE match, whether to
# commit to building a 2-column table at all -- if it doesn't look like
# prose, the header line is left as plain paragraph text instead, since
# forcing a numeric progression table into 2 columns would misrepresent it.
def row_looks_like_prose(text):
    return "," in text or len(re.findall(r"[A-Za-z]{3,}", text)) >= 2


# A run of 2+ consecutive all-caps words, or one all-caps word of 4+ letters,
# right at the start of a line strongly suggests a new named subsection
# (a bold/small-caps feature name like "EYES OF TWILIGHT" or "SOULSEEING")
# rather than a table row wrapping onto another line -- used to decide when a
# table is actually over, since a wrapped row's continuation is ordinary
# lowercase-led prose. This matters especially for OCR'd pages: this kind of
# subheading is sometimes rendered at the same recognized size as body text,
# so the font-size heading check upstream doesn't always catch it either.
NEW_CONTENT_RE = re.compile(r"^(?:[A-Z]{2,}(?:\s+[A-Z]{2,})+|[A-Z]{4,})(?:\s|$)")


def looks_like_new_content(text):
    return bool(NEW_CONTENT_RE.match(text))


HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
# Matches any "key: value" line in the YAML front matter -- used to read it
# back generically (source_pdf, source_crc32, source_pages, converted_at)
# rather than one regex per field.
FRONT_MATTER_FIELD_RE = re.compile(r"^([a-z0-9_]+):\s*(.*?)\s*$", re.MULTILINE)

# Marks which source PDF page the chunks right after it came from. An HTML
# comment so it's invisible in a rendered preview but still greppable in the
# raw text, and doesn't collide with HEADING_RE or any of the table/label
# line patterns above.
PAGE_MARKER_RE = re.compile(r"^<!-- page (\d+) -->$")

# Label ends in a colon, on its own line, short enough to be a field name
# rather than a full sentence that happens to contain a colon.
LABEL_COLON_RE = re.compile(r"^([A-Z][A-Za-z0-9 /'\-]{1,40}):\s*(.+)$")

# Common reference-document field names that templates often render
# WITHOUT a trailing colon (styled as bold labels visually, but with no
# colon character in the underlying text at all). This list is a pragmatic
# heuristic, extendable for other document families -- custom or unusual
# field names outside this list simply won't get bolded, which is a safe
# (if less polished) fallback, not a wrong answer.
KNOWN_NOCOLON_LABELS = [
    "Skill Proficiencies", "Tool Proficiencies", "Languages", "Equipment",
    "Saving Throws", "Skills", "Senses", "Damage Resistances",
    "Damage Immunities", "Damage Vulnerabilities", "Condition Immunities",
    "Challenge", "Proficiency Bonus", "Armor Class", "Hit Points", "Speed",
]
KNOWN_NOCOLON_LABELS.sort(key=len, reverse=True)  # match longest first


BOLD_FLAG = 1 << 4  # PyMuPDF span "flags" bit for bold, per its font-flags bitfield
BOLD_NAME_RE = re.compile(r"bold|black|heavy", re.IGNORECASE)


def _span_is_bold(span):
    return bool(span["flags"] & BOLD_FLAG) or bool(BOLD_NAME_RE.search(span.get("font", "")))


def extract_lines(page):
    """Flatten a page into individual text lines, each with its own bbox,
    font size, and whether it's (mostly) bold."""
    lines = []
    for b in page.get_text("dict")["blocks"]:
        if b.get("type") != 0:
            continue
        for line in b["lines"]:
            text = "".join(span["text"] for span in line["spans"]).strip()
            if not text:
                continue
            size = max((span["size"] for span in line["spans"]), default=0.0)
            # A line counts as bold if most of its *characters* are bold, not
            # just any single span -- one bolded word inside an otherwise
            # plain sentence shouldn't flip the whole line.
            total_chars = sum(len(span["text"]) for span in line["spans"])
            bold_chars = sum(len(span["text"]) for span in line["spans"] if _span_is_bold(span))
            is_bold = total_chars > 0 and bold_chars / total_chars > 0.5
            lines.append({
                "bbox": line["bbox"],
                "text": text,
                "font_size": round(size, 1),
                "bold": is_bold,
            })
    return lines


@functools.lru_cache(maxsize=1)
def tesseract_available():
    return shutil.which("tesseract") is not None


def ocr_extract_lines(page, dpi=OCR_DPI):
    """Fallback for pages with no real text layer (scanned/rasterized pages):
    render the page to an image and run local OCR (Tesseract, via
    pytesseract), then group recognized words into lines with the same
    {bbox, text, font_size} shape extract_lines() produces -- in PDF point
    coordinates, so OCR'd pages flow through the exact same column/heading/
    table logic as pages with a real text layer. font_size here is a proxy
    (each line's average recognized glyph height), not real font metadata,
    but it plays the same role for heading-tier detection."""
    import pytesseract
    from PIL import Image

    pix = page.get_pixmap(dpi=dpi)
    image = Image.open(io.BytesIO(pix.tobytes("png")))
    scale = dpi / 72.0  # pixels per PDF point, to convert OCR's pixel boxes back

    data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)

    groups = {}  # (block_num, par_num, line_num) -> list of word boxes
    for i in range(len(data["text"])):
        word = data["text"][i].strip()
        if not word:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        groups.setdefault(key, []).append((
            data["left"][i], data["top"][i], data["width"][i], data["height"][i], word,
        ))

    lines = []
    for words in groups.values():
        text = " ".join(w[4] for w in words)
        x0 = min(w[0] for w in words) / scale
        y0 = min(w[1] for w in words) / scale
        x1 = max(w[0] + w[2] for w in words) / scale
        y1 = max(w[1] + w[3] for w in words) / scale
        avg_height = sum(w[3] for w in words) / len(words) / scale
        # Rounded to the nearest whole point, much coarser than the real text
        # layer's round(size, 1) -- OCR's glyph-height proxy is noisy enough
        # that two lines in the exact same visual heading style rarely come
        # back with the same size to one decimal place, which breaks
        # compute_heading_levels' assumption of a few sizes that recur
        # exactly. Whole points collapse that jitter back into a small,
        # usable set of tiers.
        # OCR gives no reliable font-weight signal, so every OCR'd line is
        # "bold": False -- the bold-based heading boost in
        # classify_heading_level only ever applies to a real text layer.
        lines.append({"bbox": (x0, y0, x1, y1), "text": text, "font_size": round(avg_height), "bold": False})
    return lines


def extract_lines_or_ocr(page, use_ocr=True):
    """Try the real text layer first; only fall back to OCR for pages that
    genuinely have none (scanned pages), and only if Tesseract is actually
    available -- OCR is comparatively slow, so pages with real text never
    pay for it."""
    lines = extract_lines(page)
    if lines or not use_ocr or not tesseract_available():
        return lines
    try:
        return ocr_extract_lines(page)
    except Exception as exc:  # noqa: BLE001 - one page's OCR failure shouldn't kill the run
        print(f"OCR failed on a page: {exc}", file=sys.stderr)
        return []


def cluster_columns(lines, page_width, gap_ratio=COLUMN_GAP_RATIO):
    """Group lines into left-to-right columns based on their x0 gaps."""
    if not lines:
        return []
    xs = sorted(set(round(l["bbox"][0]) for l in lines))
    gap_threshold = page_width * gap_ratio
    groups = [[xs[0]]]
    for x in xs[1:]:
        if x - groups[-1][-1] > gap_threshold:
            groups.append([x])
        else:
            groups[-1].append(x)
    col_starts = [min(g) for g in groups]

    columns = [[] for _ in col_starts]
    for l in lines:
        x0 = l["bbox"][0]
        best = min(range(len(col_starts)), key=lambda i: abs(x0 - col_starts[i]))
        columns[best].append(l)

    order = sorted(range(len(col_starts)), key=lambda i: col_starts[i])
    return [columns[i] for i in order]


def compute_body_size(all_lines):
    """Body text size = font size with the most total characters across the doc."""
    char_count = {}
    for l in all_lines:
        char_count[l["font_size"]] = char_count.get(l["font_size"], 0) + len(l["text"])
    if not char_count:
        return 10.0
    return max(char_count, key=char_count.get)


def compute_heading_levels(all_lines, body_size):
    """Pick which font sizes above body size count as headings, and rank them
    into H1/H2/... A real heading style recurs throughout a document; a
    single freak line (OCR noise, a stray oversized glyph) does not -- so
    candidates are chosen by how often they occur, not by raw size, and only
    ranked by size afterward to decide which is H1 vs H2 vs ... This matters
    most for OCR'd pages, where a proxy "font size" (recognized glyph height)
    is a noisy float that rarely repeats exactly for a real text layer's
    handful of true font sizes, but matters just as much there: a document
    with only a couple of real heading sizes isn't hurt by this (there's
    nothing else competing for the top spots either way)."""
    threshold = body_size * HEADING_SIZE_RATIO
    counts = {}
    for l in all_lines:
        if l["font_size"] >= threshold:
            counts[l["font_size"]] = counts.get(l["font_size"], 0) + 1

    by_frequency = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    selected = sorted((size for size, _ in by_frequency[:MAX_HEADING_LEVELS]), reverse=True)
    return {size: i + 1 for i, size in enumerate(selected)}


BOLD_HEADING_MAX_CHARS = 80  # a bold *label* is heading-length; a bold
                              # *paragraph* someone emphasized for emphasis's
                              # sake is not -- length is what tells them apart


def classify_heading_level(line, size_to_level, body_size):
    """Decide a line's heading level from its font size primarily, falling
    back to boldness for lines that are styled as a heading (bold, no
    smaller than body text, and heading-length) without a distinct size of
    their own -- common in real PDFs where a feature name is bold but not
    enlarged. Returns None for body text. Bold-only headings always land one
    level deeper than any size-based tier, since a same-size-as-body bold
    label is the least visually distinct heading style a document is likely
    to use."""
    level = size_to_level.get(line["font_size"])
    if level:
        return level
    if (
        line["bold"]
        and line["font_size"] >= body_size
        and len(line["text"]) <= BOLD_HEADING_MAX_CHARS
    ):
        return max(size_to_level.values(), default=0) + 1
    return None


def match_label_line(line):
    """Return (label, value) if this line is a 'Label: value' or known no-colon field line."""
    m = LABEL_COLON_RE.match(line)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    for label in KNOWN_NOCOLON_LABELS:
        if line.startswith(label + " ") and len(line) > len(label) + 1:
            return label, line[len(label):].strip()
    return None


class TableBuilder:
    def __init__(self, col1_header, col2_header):
        self.col1_header = col1_header
        self.col2_header = col2_header
        self.rows = []  # list of [key, text]

    def start_row(self, key, text):
        self.rows.append([key, text])

    def continue_row(self, text):
        if self.rows:
            self.rows[-1][1] = (self.rows[-1][1] + " " + text).strip()
        else:
            # Continuation text with no row yet -- treat as part of the category name.
            self.col2_header = (self.col2_header + " " + text).strip()

    def to_markdown(self):
        out = [f"| {self.col1_header} | {self.col2_header} |", "|---|---|"]
        for key, text in self.rows:
            out.append(f"| {key} | {text} |")
        return "\n".join(out)


def flush_paragraph(buf, out):
    text = " ".join(buf).strip()
    if text:
        out.append(text)
    buf.clear()


def flush_table(table, out):
    if table is not None and table.rows:
        out.append(table.to_markdown())


def process_body_flow(texts, out):
    """Feed a run of body-text lines (spanning until the next heading in the
    same column) through the paragraph/label/table state machine."""
    para_buf = []
    table = None
    row_re = None
    row_cont_buffer = []  # not-yet-committed continuation line(s) for the
                            # table's current last row -- see below
    pending_label_idx = None  # index in `out` of the last label line emitted,
                                # as long as nothing else has been emitted since
                                # (lets a wrapped label value like "Equipment A
                                # set of ... / containing 10 gp" rejoin instead
                                # of becoming its own stray paragraph)
    pending_level_header = None  # (class_name, category, raw_line) waiting on
                                   # the next line to decide whether this is a
                                   # real "Level | Spells" table or a numeric
                                   # progression table this script shouldn't
                                   # try to tabulate -- see row_looks_like_prose

    def end_table(commit_pending=False):
        # Two different reasons a table ends need two different treatments
        # for whatever's sitting in row_cont_buffer:
        #  - commit_pending=True: we simply ran out of lines (the column/page
        #    ended) with no positive evidence either way -- the buffered
        #    line(s) are the last row's trailing wrap, so merge them in.
        #  - commit_pending=False (default): something positively signaled
        #    the table is over (a new table header, or looks_like_new_content)
        #    -- the buffered line(s) were never part of this table at all,
        #    so hand them back to the paragraph flow instead of losing them.
        nonlocal table, row_re
        if commit_pending and row_cont_buffer and table is not None:
            table.continue_row(" ".join(row_cont_buffer))
            row_cont_buffer.clear()
        flush_table(table, out)
        table = None
        row_re = None
        if row_cont_buffer:
            para_buf.extend(row_cont_buffer)
            row_cont_buffer.clear()

    for text in texts:
        if pending_level_header is not None:
            class_name, category, raw_line = pending_level_header
            pending_level_header = None
            ordinal_match = ORDINAL_ROW_RE.match(text)
            if ordinal_match and row_looks_like_prose(ordinal_match.group(2)):
                flush_paragraph(para_buf, out)
                end_table(commit_pending=True)
                table = TableBuilder(f"{class_name} Level", category)
                row_re = ORDINAL_ROW_RE
                table.start_row(ordinal_match.group(1), ordinal_match.group(2))
                continue
            # Didn't pan out -- the header line was just a normal sentence
            # (or the start of a table this script won't attempt); put it
            # back as plain text and fall through to process `text` normally.
            pending_label_idx = None
            para_buf.append(raw_line)

        header_match = TABLE_HEADER_RE.match(text)
        if header_match:
            flush_paragraph(para_buf, out)
            end_table(commit_pending=True)
            table = TableBuilder(f"d{header_match.group(1)}", header_match.group(2))
            row_re = TABLE_ROW_RE
            pending_label_idx = None
            continue

        level_header_match = LEVEL_TABLE_HEADER_RE.match(text)
        if level_header_match and table is None:
            pending_level_header = (
                level_header_match.group(1).strip(),
                level_header_match.group(2).strip(),
                text,
            )
            continue

        if table is not None:
            row_match = row_re.match(text)
            if row_match:
                if row_cont_buffer:
                    table.continue_row(" ".join(row_cont_buffer))
                    row_cont_buffer.clear()
                table.start_row(row_match.group(1), row_match.group(2))
                continue
            if looks_like_new_content(text):
                # Not a wrapped continuation -- a new subsection has started
                # right where the table left off, with nothing in between to
                # have already ended it (no heading-sized line, no new table
                # header). End the table now rather than absorbing this.
                end_table()
                para_buf.append(text)
                continue
            # Might be a genuine wrapped continuation of the last row -- hold
            # it rather than committing it yet. A row can wrap across more
            # than one extra line, so there's no fixed cap here; it keeps
            # buffering until either a new row confirms the table is still
            # going (committing everything buffered so far into that row) or
            # looks_like_new_content proves it wasn't a continuation at all.
            row_cont_buffer.append(text)
            continue

        label_match = match_label_line(text)
        if label_match:
            flush_paragraph(para_buf, out)
            label, value = label_match
            out.append(f"**{label}:** {value}")
            pending_label_idx = len(out) - 1
            continue

        if pending_label_idx is not None and not para_buf:
            out[pending_label_idx] += " " + text
            continue

        pending_label_idx = None
        para_buf.append(text)

    if pending_level_header is not None:
        para_buf.append(pending_level_header[2])

    end_table(commit_pending=True)
    flush_paragraph(para_buf, out)


def convert_lines_to_markdown(lines, page_width, size_to_level, body_size):
    """Turn one page's already-extracted lines into its share of markdown
    chunks. Pure data in, pure data out -- no fitz object involved -- so this
    can run in a worker process for --jobs > 1."""
    columns = cluster_columns(lines, page_width)

    out = []
    for col in columns:
        col_sorted = sorted(col, key=lambda l: l["bbox"][1])
        body_run = []
        for line in col_sorted:
            level = classify_heading_level(line, size_to_level, body_size)
            if level:
                process_body_flow(body_run, out)
                body_run = []
                out.append(f"{'#' * level} {line['text']}")
            else:
                body_run.append(line["text"])
        process_body_flow(body_run, out)
    return out


def _extract_page_range_worker(args):
    """Runs in a worker process: open the PDF independently (fitz page/doc
    objects can't cross process boundaries) and extract just this slice of
    pages, returning plain picklable data -- (lines, width, height) per page.
    Height is carried because running-head detection reasons about where a
    line sits relative to the page, not just its absolute coordinates."""
    pdf_path, start, end, use_ocr = args
    doc = fitz.open(pdf_path)
    return [(extract_lines_or_ocr(doc[i], use_ocr), doc[i].rect.width, doc[i].rect.height)
            for i in range(start, end)]


def _extract_all_parallel(ex, pdf_path, page_count, jobs, use_ocr=True, first=0, last=None):
    """Extract pages [first, last) -- the whole document by default -- across
    `jobs` worker processes. first/last are 0-based indices."""
    last = page_count if last is None else last
    span = last - first
    chunk_size = math.ceil(span / jobs)
    ranges = [
        (pdf_path, start, min(start + chunk_size, last), use_ocr)
        for start in range(first, last, chunk_size)
    ]
    print(f"Extracting {span} page(s) across {len(ranges)} worker(s)...")
    futures = {ex.submit(_extract_page_range_worker, r): r for r in ranges}
    chunks = []
    done_pages = 0
    for fut in as_completed(futures):
        _, start, end, _ = futures[fut]
        chunks.append((start, fut.result()))
        done_pages += end - start
        print(f"  extracted pages {start + 1}-{end} ({done_pages}/{span} done)")
    chunks.sort(key=lambda sc: sc[0])  # completion order != page order
    return [line for _, chunk in chunks for line in chunk]


def _convert_page_worker(args):
    lines, width, size_to_level, body_size = args
    return convert_lines_to_markdown(lines, width, size_to_level, body_size)


def _convert_all_parallel(ex, page_data, size_to_level, body_size):
    total = len(page_data)
    print(f"Converting {total} page(s)...")
    futures = {
        ex.submit(_convert_page_worker, (lines, width, size_to_level, body_size)): i
        for i, (lines, width, _height) in enumerate(page_data)
    }
    results = [None] * total
    done = 0
    milestone = max(1, total // 10)
    for fut in as_completed(futures):
        idx = futures[fut]
        results[idx] = fut.result()
        done += 1
        if done % milestone == 0 or done == total:
            print(f"  converted {done}/{total} pages")
    return results


def _extract_all_parallel_multi(ex, jobs, specs):
    """Folder-mode counterpart of _extract_all_parallel: specs is a list of
    (pdf_path, page_count, use_ocr) for *several* files, and every file's
    page-range chunks are submitted to the same shared pool `ex` instead of
    each file getting its own separate pool. That's what lets one page-heavy
    or OCR-heavy file among several small ones still soak up most of the
    available workers -- the small files' handful of chunks finish almost
    immediately and free their workers for whichever file still has chunks
    queued, rather than every file being capped at (jobs / file_count)
    workers regardless of how much work it actually has.
    Returns {pdf_path: page_data}, each page_data in original page order."""
    futures = {}
    for pdf_path, page_count, use_ocr in specs:
        file_chunks = max(1, min(jobs, page_count))
        chunk_size = math.ceil(page_count / file_chunks)
        for start in range(0, page_count, chunk_size):
            end = min(start + chunk_size, page_count)
            fut = ex.submit(_extract_page_range_worker, (pdf_path, start, end, use_ocr))
            futures[fut] = (pdf_path, start, end)

    total_pages = sum(page_count for _, page_count, _ in specs)
    print(f"Extracting {total_pages} page(s) across {len(specs)} file(s), {jobs} worker(s)...")
    chunks_by_file = {pdf_path: [] for pdf_path, _, _ in specs}
    done_pages = 0
    for fut in as_completed(futures):
        pdf_path, start, end = futures[fut]
        chunks_by_file[pdf_path].append((start, fut.result()))
        done_pages += end - start
        print(f"  extracted {os.path.basename(pdf_path)} pages {start + 1}-{end} ({done_pages}/{total_pages} done)")

    page_data_by_file = {}
    for pdf_path, chunks in chunks_by_file.items():
        chunks.sort(key=lambda sc: sc[0])  # completion order != page order
        page_data_by_file[pdf_path] = [line for _, chunk in chunks for line in chunk]
    return page_data_by_file


def _convert_all_parallel_multi(ex, page_data_by_file, stats_by_file):
    """Folder-mode counterpart of _convert_all_parallel: every file's
    per-page conversion tasks share the same pool `ex`, for the same reason
    extraction does above. stats_by_file is {pdf_path: (body_size,
    size_to_level)}. Returns {pdf_path: [markdown chunks per page, in order]}."""
    futures = {}
    for pdf_path, page_data in page_data_by_file.items():
        body_size, size_to_level = stats_by_file[pdf_path]
        for idx, (lines, width, _height) in enumerate(page_data):
            fut = ex.submit(_convert_page_worker, (lines, width, size_to_level, body_size))
            futures[fut] = (pdf_path, idx)

    total = len(futures)
    print(f"Converting {total} page(s) across {len(page_data_by_file)} file(s)...")
    chunks_by_file = {pdf_path: [None] * len(page_data) for pdf_path, page_data in page_data_by_file.items()}
    done = 0
    milestone = max(1, total // 10)
    for fut in as_completed(futures):
        pdf_path, idx = futures[fut]
        chunks_by_file[pdf_path][idx] = fut.result()
        done += 1
        if done % milestone == 0 or done == total:
            print(f"  converted {done}/{total} pages")
    return chunks_by_file


def compute_crc32(path):
    crc = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 16)
            if not chunk:
                break
            crc = zlib.crc32(chunk, crc)
    return format(crc & 0xFFFFFFFF, "08x")


def _read_front_matter(md_path):
    """Peek at an existing output file's YAML front matter (source_pdf,
    source_crc32, source_pages, converted_at) without reading the whole
    (possibly large) file. Returns a {field: value} dict of strings, or
    None if the file doesn't exist or has no front matter."""
    if not os.path.exists(md_path):
        return None
    try:
        with open(md_path, "r", errors="ignore") as f:
            head = f.read(2000)
    except OSError:
        return None
    if not head.startswith("---"):
        return None
    end = head.find("---", 3)
    if end == -1:
        return None
    return dict(FRONT_MATTER_FIELD_RE.findall(head[:end]))


def describe_scope(front_matter):
    """One-column summary of which slice of its source PDF an output holds --
    'full', 'toc-only', 'pages 5-12', 'section: Maintenance Schedule'."""
    scope = front_matter.get("content_scope", "full")
    if scope == "pages":
        return f"pages {front_matter.get('page_range', '?')}"
    if scope == "section":
        return f"section: {front_matter.get('section_title', '?')}"
    return scope


def output_is_current(md_path, crc32, options):
    """True when an existing .md already holds exactly what this run would
    produce, so the run can be skipped.

    CRC32 alone stopped being sufficient the moment one PDF could produce
    several different outputs: an index or a five-page slice carries the same
    source checksum as the full conversion, and treating it as up to date
    would hand back a file that answers a different question than the one
    asked. The scope has to match too."""
    fm = _read_front_matter(md_path)
    if not fm or fm.get("source_crc32") != crc32:
        return False

    scope = options.get("scope", "full")
    if fm.get("content_scope", "full") != scope:
        return False

    if scope == "section":
        # What's recorded is the heading that actually matched, which a
        # looser query (different case, a substring) won't equal literally --
        # so ask whether this query would still land on that heading.
        wanted = options["section_title"].strip().lower()
        if wanted not in fm.get("section_title", "").lower():
            return False

    # Content options change the body, so an output produced under
    # different ones isn't the file this run would write either.
    if (fm.get("removed_running_heads") is not None) != options.get("strip_running_heads", False):
        return False
    if (fm.get("page_markers") == "false") != (not options.get("page_markers", True)):
        return False

    if scope == "split" and fm.get("split_level") != str(options.get("split_level", 1)):
        return False

    if scope == "pages":
        source_pages = fm.get("source_pages", "")
        if not source_pages.isdigit():
            return False
        # Resolved against the page count recorded in the file rather than
        # the PDF's current one -- they're the same document here, the CRC32
        # matched -- which keeps an open-ended "5-" comparable without
        # reopening the PDF.
        try:
            first, last = resolve_page_range(options["pages"], int(source_pages), warn=False)
        except ScopeError:
            return False
        if fm.get("page_range") != f"{first}-{last}":
            return False

    return True


MARGIN_BAND_RATIO = 0.12        # top/bottom slice of the page a running head
                                 # or footer has to sit inside
MARGIN_DRIFT_TOLERANCE = 0.02    # how much its vertical position may wander
                                 # between pages, as a fraction of page height
RUNNING_HEAD_MIN_PAGES = 5       # below this, "appears on most pages" means
                                 # nothing -- see detect_repeated_margins
RUNNING_HEAD_THRESHOLD = 0.6     # fraction of pages a line must appear on

DIGIT_RUN_RE = re.compile(r"\d+")


def _margin_key(text):
    """Normalised form for comparing a line against the same line on other
    pages: runs of digits collapse to a placeholder, so "Page 12 of 300" and
    "Page 13 of 300" count as one recurring line rather than 300 unique
    ones. Comparison happens on this form; what gets dropped is the original
    line."""
    return DIGIT_RUN_RE.sub("#", " ".join(text.split()).lower())


def _margin_candidates(lines, page_height):
    """The lines on one page that could be a running head or footer: the
    topmost line if it sits inside the top band, and the bottommost if it
    sits inside the bottom band.

    Position in the band isn't enough on its own -- on a densely set page the
    first line of body text can fall inside it too, and body text that
    happens to be templated ("Section 1 covers...", "Section 2 covers...")
    normalises to the same key on every page and would otherwise clear the
    frequency test as well. A running head is by construction the outermost
    thing on the page; requiring that keeps the whole class of near-miss body
    lines out of the candidate set to begin with."""
    if not lines or not page_height:
        return []
    top = min(lines, key=lambda l: l["bbox"][1])
    bottom = max(lines, key=lambda l: l["bbox"][3])
    candidates = []
    if top["bbox"][1] / page_height <= MARGIN_BAND_RATIO:
        candidates.append(top)
    if bottom is not top and bottom["bbox"][3] / page_height >= 1 - MARGIN_BAND_RATIO:
        candidates.append(bottom)
    return candidates


def detect_repeated_margins(page_data, page_count, threshold=RUNNING_HEAD_THRESHOLD):
    """Identify lines that recur near the top or bottom margin on a majority
    of pages -- running heads and footers. Returns the set of normalised
    texts to drop.

    Purely positional and frequency-based, with three cumulative conditions:
    the line is the outermost one inside the page's top or bottom band (see
    _margin_candidates), its normalised text appears there on at least
    `threshold` of the pages, and its vertical position barely moves between
    those pages. Content is never consulted, so nothing here depends on
    recognising a particular document family.

    Below RUNNING_HEAD_MIN_PAGES pages this returns nothing at all: "appears
    on 2 of 3 pages" is not evidence of anything, and acting on it would
    delete real content on short documents."""
    if page_count < RUNNING_HEAD_MIN_PAGES:
        return set()

    seen = {}  # normalised text -> [(page index, relative y position)]
    for index, (lines, _width, height) in enumerate(page_data):
        for line in _margin_candidates(lines, height):
            seen.setdefault(_margin_key(line["text"]), []).append((index, line["bbox"][1] / height))

    drop = set()
    for key, occurrences in seen.items():
        pages = {index for index, _y in occurrences}
        if len(pages) < threshold * page_count:
            continue
        positions = [y for _index, y in occurrences]
        if max(positions) - min(positions) > MARGIN_DRIFT_TOLERANCE:
            continue
        drop.add(key)
    return drop


def strip_repeated_margins(page_data, drop_keys, size_to_level, body_size):
    """Remove the detected running heads and footers, and report which ones
    were actually removed.

    A line that would be classified as a heading is kept regardless of how
    often it repeats. A chapter title reprinted at the top of every page is
    noise, but a genuine heading that happens to start near the top margin is
    not, and no positional test can tell them apart -- so the ambiguous case
    keeps the content. Being verbose costs tokens; being lossy costs
    correctness, and only one of those is recoverable."""
    cleaned = []
    removed = set()
    for lines, width, height in page_data:
        candidates = _margin_candidates(lines, height)
        kept = []
        for line in lines:
            key = _margin_key(line["text"])
            if (key in drop_keys
                    and any(line is candidate for candidate in candidates)
                    and classify_heading_level(line, size_to_level, body_size) is None):
                removed.add(key)
                continue
            kept.append(line)
        cleaned.append((kept, width, height))
    return cleaned, removed


def _add_page_markers(per_page_chunks, first_page=1):
    """per_page_chunks: list of lists, one per source PDF page, in page
    order. Interleaves a `<!-- page N -->` marker before each page's first
    chunk, so page provenance survives into the flattened body text -- not
    just for headings picked up below, but for any paragraph or table row:
    scanning back from it to the nearest marker gives its source page.
    Pages with no extracted content (extraction/OCR came up empty) get no
    marker, since there's nothing on that page to attribute.

    first_page is the source page number of per_page_chunks[0], so a --pages
    slice keeps reporting real PDF page numbers rather than renumbering from
    1 and quietly lying about where its content came from."""
    doc_out = []
    for page_num, chunks in enumerate(per_page_chunks, start=first_page):
        if not chunks:
            continue
        doc_out.append(f"<!-- page {page_num} -->")
        doc_out.extend(chunks)
    return doc_out


def _walk_chunks(doc_out):
    """Yield (index, chunk, line_within_body, page) for every assembled body
    chunk, tracking the current source page from the `<!-- page N -->`
    markers interleaved into the same list.

    Line numbers are 1-based *within the body alone*; callers shift them by
    however many lines the front matter and Contents block occupy above it.
    Both the Contents block and section slicing count lines from here, so
    the two can't drift apart."""
    line_no = 1
    current_page = None
    for index, chunk in enumerate(doc_out):
        page_match = PAGE_MARKER_RE.match(chunk)
        if page_match:
            current_page = int(page_match.group(1))
        yield index, chunk, line_no, current_page
        line_no += chunk.count("\n") + 1 + 1  # chunk's own lines + trailing blank separator


def collect_headings(doc_out):
    """The heading list the Contents block is built from: (level, text,
    line_within_body, page) per heading."""
    headings = []
    for _index, chunk, line_no, page in _walk_chunks(doc_out):
        m = HEADING_RE.match(chunk)
        if m:
            headings.append((len(m.group(1)), m.group(2), line_no, page))
    return headings


def compress_whitespace(text):
    """Collapse runs of blank lines to a single blank line and strip trailing
    spaces.

    Structure-preserving by construction: only *trailing* whitespace goes, so
    the Contents block's nested-bullet indentation and any leading alignment
    inside a chunk are untouched, and a blank line is thinned rather than
    removed, so nothing that separates two blocks disappears."""
    compressed = []
    for line in text.split("\n"):
        line = line.rstrip()
        if not line and compressed and not compressed[-1]:
            continue
        compressed.append(line)
    return "\n".join(compressed)


def compress_chunks(doc_out):
    """compress_whitespace over every body chunk, dropping any that turn out
    to hold nothing but whitespace.

    Applied before the Contents block is built, never after: the line numbers
    it reports are counted from these chunks, so compressing the finished
    document instead would leave every one of them pointing a line or two
    past where it should."""
    compressed = [compress_whitespace(chunk) for chunk in doc_out]
    return [chunk for chunk in compressed if chunk.strip()]


def strip_page_markers(doc_out):
    return [chunk for chunk in doc_out if not PAGE_MARKER_RE.match(chunk)]


def collect_headings_unmarked(doc_out):
    """Headings for a body whose page markers have been removed: line numbers
    measured on the stripped body, but the source page still taken from the
    marked-up one.

    Suppressing the markers is about the body's bulk, not about throwing the
    provenance away -- the Contents block keeps reporting which page each
    heading starts on, so coarse-grained traceability survives even though
    per-paragraph traceability doesn't."""
    marked = collect_headings(doc_out)
    unmarked = collect_headings(strip_page_markers(doc_out))
    return [(level, text, line_no, page)
            for (level, text, line_no, _none), (_l, _t, _ln, page) in zip(unmarked, marked)]


class ScopeError(Exception):
    """A scoped conversion (--toc-only, --section, ...) can't be satisfied for
    this document -- e.g. no headings to index, or a section title that
    matches nothing. Carries a message meant for stderr; the caller decides
    whether to exit (single file) or move on to the next file (folder mode)."""


def _base_fields(pdf_path, crc32, page_count, content_fields=()):
    """The front-matter fields every output carries, scoped or not, plus any
    fields describing how the body itself was produced.

    Content fields belong here rather than alongside the scope fields because
    they'd be present in a full conversion done with the same options too --
    so they legitimately shift where the body starts, and the Contents
    block's line numbers have to account for them. Scope fields don't."""
    return [
        f"source_pdf: {os.path.abspath(pdf_path)}",
        f"source_crc32: {crc32}",
        f"source_pages: {page_count}",
        f"converted_at: {datetime.datetime.now().isoformat(timespec='seconds')}",
    ] + list(content_fields)


def _front_matter(fields):
    return "---\n" + "".join(f"{field}\n" for field in fields) + "---"


def _body_offset(base_field_count, heading_count):
    """Line number the body starts on in a full conversion: the front matter,
    a blank line, the Contents block, another blank line.

    Deliberately computed from the *base* field count rather than from
    whatever front matter a given file actually ends up with. A scoped output
    carries extra fields (content_scope, section_title, ...) that a full
    conversion of the same PDF wouldn't have, and the whole point of the
    Contents block's line numbers is that they address the full conversion --
    so those extra lines must not shift them."""
    front_matter_lines = base_field_count + 2  # opening and closing "---"
    toc_lines = 1 + heading_count  # "## Contents" + one bullet per heading
    return front_matter_lines + 1 + toc_lines + 1


def _toc_block(headings, offset):
    lines = ["## Contents"]
    for level, text, pos, page in headings:
        indent = "  " * (level - 1)
        page_part = f", page {page}" if page is not None else ""
        lines.append(f"{indent}- {text} (line {pos + offset}{page_part})")
    return "\n".join(lines)


def build_document(doc_out, pdf_path, crc32, page_count, scope_fields=(), content_fields=(),
                   page_markers=True):
    """Assemble front matter + a line-numbered Contents block + the body."""
    base = _base_fields(pdf_path, crc32, page_count, content_fields)
    front_matter = _front_matter(base + list(scope_fields))

    headings = collect_headings(doc_out) if page_markers else collect_headings_unmarked(doc_out)
    body_text = "\n\n".join(doc_out if page_markers else strip_page_markers(doc_out))

    if not headings:
        return front_matter + "\n\n" + body_text + "\n"

    offset = _body_offset(len(base), len(headings))
    return front_matter + "\n\n" + _toc_block(headings, offset) + "\n\n" + body_text + "\n"


SLUG_STRIP_RE = re.compile(r"[^a-z0-9]+")
MAX_SLUG_CHARS = 60
MAX_LISTED_TITLES = 30  # a "did you mean" list past this stops being helpful


def slugify(text):
    """Filename-safe form of a heading title, for naming a section's output."""
    slug = SLUG_STRIP_RE.sub("-", text.lower()).strip("-")
    return slug[:MAX_SLUG_CHARS].strip("-") or "section"


def _heading_chunks(doc_out):
    """(index, level, text) for every heading chunk, in document order."""
    found = []
    for index, chunk, _line_no, _page in _walk_chunks(doc_out):
        m = HEADING_RE.match(chunk)
        if m:
            found.append((index, len(m.group(1)), m.group(2)))
    return found


def find_section_heading(doc_out, section_title):
    """Locate the heading a --section request names, trying progressively
    looser matches: exact and case-sensitive, then exact case-insensitive,
    then case-insensitive substring. Returns (index, level, text).

    A substring query matching more than one heading raises instead of
    picking one -- silently converting the wrong section is worse than an
    error the caller can fix by being more specific. An *exact* query
    matching several identical titles is different: no more specific query
    exists, so the first is used and the duplication is reported on stderr."""
    headings = _heading_chunks(doc_out)
    if not headings:
        raise ScopeError("no headings detected; --section has nothing to match against")

    wanted = section_title.strip()
    tiers = (
        [h for h in headings if h[2] == wanted],
        [h for h in headings if h[2].lower() == wanted.lower()],
        [h for h in headings if wanted.lower() in h[2].lower()],
    )

    for tier_index, matches in enumerate(tiers):
        if not matches:
            continue
        if len(matches) > 1 and tier_index == 2:
            listed = "\n".join(f"  {text}" for _i, _lvl, text in matches)
            raise ScopeError(
                f"--section {wanted!r} matches {len(matches)} headings; "
                f"be more specific:\n{listed}"
            )
        if len(matches) > 1:
            print(
                f"--section {wanted!r} appears {len(matches)} times; using the first",
                file=sys.stderr,
            )
        return matches[0]

    listed = "\n".join(f"  {text}" for _i, _lvl, text in headings[:MAX_LISTED_TITLES])
    more = "" if len(headings) <= MAX_LISTED_TITLES else f"\n  ... and {len(headings) - MAX_LISTED_TITLES} more"
    raise ScopeError(f"--section {wanted!r} matches no heading. Available:\n{listed}{more}")


def slice_section(doc_out, section_title, include_subsections=True):
    """Return (chunks, first_line, last_line, title) for the named heading:
    the heading itself and everything after it, up to but not including the
    next heading that ends it.

    With include_subsections (the default) a section runs until the next
    heading at the same level or higher, so `## Foo` keeps its `###`
    children; without it, the next heading of any level ends the slice.

    Page markers inside the slice are kept as they are, and the marker in
    effect where the section starts is re-emitted at the top -- otherwise the
    slice would lose its page provenance, since the marker that established
    it sits above the heading and outside the cut.

    The returned line numbers are body-relative, in the same numbering
    collect_headings uses; the caller shifts them onto the full document."""
    start_index, level, title = find_section_heading(doc_out, section_title)

    selected = []  # (line_no, chunk)
    start_page = None
    for index, chunk, line_no, page in _walk_chunks(doc_out):
        if index < start_index:
            start_page = page
            continue
        if index > start_index:
            m = HEADING_RE.match(chunk)
            if m and (not include_subsections or len(m.group(1)) <= level):
                break
        selected.append((line_no, chunk))

    chunks, start_line, end_line = _finish_slice(selected, start_page)
    return chunks, start_line, end_line, title


def _finish_slice(selected, start_page):
    """Turn a run of (line_no, chunk) pairs into a self-contained slice.

    Two corrections, both about page provenance at the edges. A trailing page
    marker belongs to whatever follows the slice, not to it -- keeping it
    would leave a marker with no content under it and overstate the slice's
    page range by one. And the marker that established the slice's *first*
    page sits above its first chunk, outside the cut, so it is re-emitted at
    the top."""
    while len(selected) > 1 and PAGE_MARKER_RE.match(selected[-1][1]):
        selected.pop()

    chunks = [chunk for _line_no, chunk in selected]
    start_line = selected[0][0]
    end_line = selected[-1][0] + selected[-1][1].count("\n")

    if start_page is not None and not PAGE_MARKER_RE.match(chunks[0]):
        chunks.insert(0, f"<!-- page {start_page} -->")

    return chunks, start_line, end_line


def build_scoped_document(chunks, pdf_path, crc32, page_count, scope_fields, content_fields=()):
    """Front matter + a slice of the body, with no Contents block.

    A scoped output is already narrowed to one named section or page range,
    and its front matter says exactly which. Adding a second, file-local line
    numbering next to `section_source_lines` / `page_range` would only raise
    the question of which document a given line number addresses -- the one
    thing --toc-only's numbering is careful to answer."""
    base = _base_fields(pdf_path, crc32, page_count, content_fields)
    return _front_matter(base + scope_fields) + "\n\n" + "\n\n".join(chunks) + "\n"


def build_section_document(doc_out, pdf_path, crc32, page_count, section_title,
                           include_subsections=True, content_fields=()):
    chunks, start_line, end_line, title = slice_section(
        doc_out, section_title, include_subsections=include_subsections
    )
    offset = _body_offset(len(_base_fields(pdf_path, crc32, page_count, content_fields)),
                          len(collect_headings(doc_out)))
    scope_fields = [
        "content_scope: section",
        f"section_title: {title}",
        # Where this slice sits in the full conversion, so a reader knows
        # which part of the document they have -- and which part they don't.
        f"section_source_lines: {start_line + offset}-{end_line + offset}",
    ]
    return build_scoped_document(chunks, pdf_path, crc32, page_count, scope_fields, content_fields)


SPLIT_INDEX_NAME = "index.md"


def split_sections(doc_out, split_level):
    """Cut the body at every heading of `split_level` or shallower. Returns
    (preamble_chunks, [(title, chunks, pages), ...]).

    The cut follows the document's own structure rather than a size or token
    budget: splitting every N tokens would land in the middle of a table or a
    paragraph, and a piece that starts mid-sentence is worse than a large one
    that doesn't."""
    boundaries = [index for index, level, _text in _heading_chunks(doc_out) if level <= split_level]
    if not boundaries:
        return list(doc_out), []

    pieces = []
    for position, start_index in enumerate(boundaries):
        end_index = boundaries[position + 1] if position + 1 < len(boundaries) else len(doc_out)
        selected = []
        start_page = None
        pages = set()
        title = None
        for index, chunk, line_no, page in _walk_chunks(doc_out):
            if index < start_index:
                start_page = page
                continue
            if index >= end_index:
                break
            if title is None:
                title = HEADING_RE.match(chunk).group(2)
            if page is not None:
                pages.add(page)
            selected.append((line_no, chunk))
        chunks, _start_line, _end_line = _finish_slice(selected, start_page)
        if start_page is not None:
            pages.add(start_page)
        pieces.append((title, chunks, sorted(pages)))

    preamble = []
    first = boundaries[0]
    for index, chunk, _line_no, _page in _walk_chunks(doc_out):
        if index >= first:
            break
        preamble.append(chunk)
    return preamble, pieces


def _page_span(pages):
    if not pages:
        return "?"
    return str(pages[0]) if pages[0] == pages[-1] else f"{pages[0]}-{pages[-1]}"


def build_split_documents(doc_out, pdf_path, crc32, page_count, split_level=1, content_fields=()):
    """Build a whole folder's worth of files: an index plus one file per
    section. Returns [(filename, text), ...] with the index first.

    Complementary to --section rather than a replacement for it: --section
    answers one question now, --split prepares every answer in one pass, and
    the index's per-entry line numbers mean a reader still jumps straight to
    a heading instead of reading a file from the top."""
    preamble, pieces = split_sections(doc_out, split_level)
    if not pieces:
        raise ScopeError(
            f"no headings at level {split_level} or shallower; --split has nothing to cut on"
        )

    has_preamble = any(not PAGE_MARKER_RE.match(chunk) for chunk in preamble)
    width = max(2, len(str(len(pieces))))
    files = []
    entries = []  # (level, text, filename, line within that file)

    if has_preamble:
        name = "00-preamble.md"
        fields = _base_fields(pdf_path, crc32, page_count, content_fields) + [
            f"parent_document: {SPLIT_INDEX_NAME}",
            "section_title: (preamble)",
        ]
        files.append((name, _front_matter(fields) + "\n\n" + "\n\n".join(preamble) + "\n"))
        entries.append((1, "(preamble)", name, len(fields) + 4))

    for number, (title, chunks, pages) in enumerate(pieces, start=1):
        name = f"{number:0{width}d}-{slugify(title)}.md"
        fields = _base_fields(pdf_path, crc32, page_count, content_fields) + [
            f"parent_document: {SPLIT_INDEX_NAME}",
            f"section_title: {title}",
            # Not source_pages: that field already means "pages in the source
            # PDF" everywhere else, including --list-cache.
            f"section_pages: {_page_span(pages)}",
        ]
        offset = len(fields) + 3  # front matter, its two --- lines, one blank
        files.append((name, _front_matter(fields) + "\n\n" + "\n\n".join(chunks) + "\n"))
        for level, text, line_no, _page in collect_headings(chunks):
            entries.append((level, text, name, line_no + offset))

    index_fields = _base_fields(pdf_path, crc32, page_count, content_fields) + [
        "content_scope: split",
        f"split_level: {split_level}",
    ]
    toc = ["## Contents"]
    for level, text, name, line_no in entries:
        toc.append(f"{'  ' * (level - 1)}- [{text}]({name}) (line {line_no})")
    files.insert(0, (SPLIT_INDEX_NAME,
                     _front_matter(index_fields) + "\n\n" + "\n".join(toc) + "\n"))
    return files


def build_toc_only_document(doc_out, pdf_path, crc32, page_count, content_fields=(),
                            page_markers=True):
    """Same front matter + Contents block as a full conversion, but with the
    body omitted -- an index of a long document for a fraction of its size.

    The line numbers in the Contents block still refer to the positions those
    headings would have in the *full* conversion, not to positions in this
    much shorter file, so an index read now still addresses a full or
    sectioned conversion produced later."""
    headings = collect_headings(doc_out) if page_markers else collect_headings_unmarked(doc_out)
    if not headings:
        raise ScopeError("no headings detected; --toc-only would produce an empty index")

    base = _base_fields(pdf_path, crc32, page_count, content_fields)
    front_matter = _front_matter(base + ["content_scope: toc-only"])
    offset = _body_offset(len(base), len(headings))
    return front_matter + "\n\n" + _toc_block(headings, offset) + "\n"


def _warn_if_ocr_unavailable(pdf_path, page_count, use_ocr, page_data):
    if use_ocr and page_count > 0 and not tesseract_available() and not any(lines for lines, _w, _h in page_data):
        print(f"{pdf_path}: {TESSERACT_INSTALL_HINT}", file=sys.stderr)


def _compute_global_stats(page_data):
    all_lines = [l for lines, _w, _h in page_data for l in lines]
    body_size = compute_body_size(all_lines)
    size_to_level = compute_heading_levels(all_lines, body_size)
    return body_size, size_to_level


PAGE_SPEC_RE = re.compile(r"^(\d+)(?:(-)(\d+)?)?$")


def parse_page_spec(spec):
    """Parse a --pages argument into (first, last), 1-based and inclusive:
    "5" is a single page, "5-12" a closed range, "5-" page 5 to the end
    (last is None). The numbering matches the `<!-- page N -->` markers in
    the output, not a 0-based index."""
    m = PAGE_SPEC_RE.match(spec.strip())
    if not m:
        raise ValueError(f"--pages expects N, N-M or N- (got {spec!r})")
    first = int(m.group(1))
    if first < 1:
        raise ValueError("--pages is 1-based; there is no page 0")
    if m.group(2) is None:
        return first, first
    last = int(m.group(3)) if m.group(3) else None
    if last is not None and last < first:
        raise ValueError(f"--pages range runs backwards ({first}-{last})")
    return first, last


def page_spec_label(first, last):
    """Filename fragment for a page range, before it's resolved against the
    document -- "5", "5-12", "5-end"."""
    if last == first:
        return f"p{first}"
    return f"p{first}-{'end' if last is None else last}"


def resolve_page_range(spec, page_count, warn=True):
    """Turn a parsed (first, last) into concrete 1-based inclusive bounds for
    a document of page_count pages. A range that starts past the end is an
    error rather than a silently empty conversion; one that merely *ends*
    past it is clamped, since "pages 40 to the end" is a reasonable thing to
    ask of a shorter document than you thought."""
    if spec is None:
        return 1, page_count
    first, last = spec
    if first > page_count:
        raise ScopeError(f"--pages starts at {first} but the document has {page_count} page(s)")
    if last is None:
        return first, page_count
    if last > page_count and warn:
        print(f"--pages ends at {last}, past the document's {page_count} page(s); clamping",
              file=sys.stderr)
    return first, min(last, page_count)


def _apply_running_head_stripping(page_data, selected, size_to_level, body_size, options):
    """Detect running heads over every page that was extracted, then strip
    them from the pages actually being converted.

    Detection deliberately looks wider than the conversion does: a --pages
    slice of five pages has no way to tell a running head from ordinary
    repetition, while the document it came from does."""
    if not options.get("strip_running_heads"):
        return selected, ()
    drop_keys = detect_repeated_margins(page_data, len(page_data))
    cleaned, removed = strip_repeated_margins(selected, drop_keys, size_to_level, body_size)
    if removed:
        print(f"Removed {len(removed)} repeated header/footer line(s) from the margins")
    return cleaned, removed


def scope_suffix(options):
    """Filename suffix that keeps a scoped output from overwriting (or being
    mistaken for) the full conversion's plain <name>.md."""
    scope = options.get("scope")
    if scope == "toc-only":
        return ".toc"
    if scope == "section":
        return "." + slugify(options["section_title"])
    if scope == "pages":
        return "." + page_spec_label(*options["pages"])
    return ""


def default_output_path(pdf_path, options):
    base = os.path.splitext(pdf_path)[0]
    if options.get("scope") == "split":
        return base  # a folder of files, not a single .md
    return base + scope_suffix(options) + ".md"


def cache_probe_path(out_path, options):
    """The file whose front matter records what an output currently holds.
    For --split that's the index inside the folder; otherwise it's the output
    file itself."""
    if options.get("scope") == "split":
        return os.path.join(out_path, SPLIT_INDEX_NAME)
    return out_path


def convert(pdf_path, out_path=None, force=False, jobs=1, use_ocr=True, options=None):
    options = options or {}
    if out_path is None:
        out_path = default_output_path(pdf_path, options)

    crc32 = compute_crc32(pdf_path)
    if not force and output_is_current(cache_probe_path(out_path, options), crc32, options):
        return out_path, False  # same PDF, same scope -- nothing to do

    doc = fitz.open(pdf_path)
    page_count = len(doc)
    print(f"Reading {pdf_path} ({page_count} page(s))...")

    first_page, last_page = resolve_page_range(options.get("pages"), page_count)
    # Heading tiers are decided from the font sizes used across the *whole*
    # document (see _compute_global_stats). Extracting only the requested
    # pages would compute those thresholds from that sample instead, so the
    # same page could come out with different heading levels depending on
    # what else was converted alongside it. Coherence wins by default; the
    # cost is extraction (and OCR) of pages that get thrown away, which
    # --fast-stats trades back for speed, explicitly.
    fast_stats = options.get("fast_stats", False)
    extract_first = first_page - 1 if fast_stats else 0
    extract_last = last_page if fast_stats else page_count
    extract_span = extract_last - extract_first

    parallel = jobs > 1 and extract_span > 1
    if parallel:
        # One pool serves both the extract and convert phases below, instead
        # of spinning up and tearing down a separate ProcessPoolExecutor for
        # each -- halves the worker-process fork/spawn overhead per run.
        # Re-opens the PDF once per worker process instead of reusing `doc` --
        # fitz page/document objects aren't picklable, so each worker gets its
        # own handle onto its slice of pages.
        jobs = max(1, min(jobs, extract_span))
        with ProcessPoolExecutor(max_workers=jobs) as ex:
            page_data = _extract_all_parallel(ex, pdf_path, page_count, jobs, use_ocr=use_ocr,
                                              first=extract_first, last=extract_last)
            _warn_if_ocr_unavailable(pdf_path, extract_span, use_ocr, page_data)
            body_size, size_to_level = _compute_global_stats(page_data)
            selected = page_data[first_page - 1 - extract_first:last_page - extract_first]
            selected, removed_margins = _apply_running_head_stripping(
                page_data, selected, size_to_level, body_size, options)
            per_page_chunks = _convert_all_parallel(ex, selected, size_to_level, body_size)
    else:
        print(f"Extracting {extract_span} page(s)...")
        page_data = []
        for i in range(extract_first, extract_last):
            page = doc[i]
            page_data.append((extract_lines_or_ocr(page, use_ocr), page.rect.width, page.rect.height))
            print(f"  extracted page {i + 1}/{page_count}")
        _warn_if_ocr_unavailable(pdf_path, extract_span, use_ocr, page_data)
        body_size, size_to_level = _compute_global_stats(page_data)
        selected = page_data[first_page - 1 - extract_first:last_page - extract_first]
        selected, removed_margins = _apply_running_head_stripping(
            page_data, selected, size_to_level, body_size, options)
        print(f"Converting {len(selected)} page(s)...")
        per_page_chunks = []
        milestone = max(1, len(selected) // 10)
        for i, (lines, width, _height) in enumerate(selected):
            per_page_chunks.append(convert_lines_to_markdown(lines, width, size_to_level, body_size))
            if (i + 1) % milestone == 0 or i + 1 == len(selected):
                print(f"  converted {i + 1}/{len(selected)} pages")

    doc_out = _add_page_markers(per_page_chunks, first_page=first_page)

    _write_markdown(doc_out, pdf_path, crc32, out_path, page_count, options,
                    page_range=(first_page, last_page), removed_margins=removed_margins)
    return out_path, True


def content_fields(options, removed_margins=()):
    """Front-matter fields recording how the body was produced -- present
    only when the run departed from the defaults, so an ordinary conversion's
    front matter is exactly what it always was."""
    fields = []
    if not options.get("page_markers", True):
        fields.append("page_markers: false")
    if options.get("strip_running_heads"):
        fields.append(f"removed_running_heads: {len(removed_margins)}")
    return fields


def _write_markdown(doc_out, pdf_path, crc32, out_path, page_count, options=None,
                    page_range=None, removed_margins=()):
    options = options or {}
    scope = options.get("scope", "full")
    fields = content_fields(options, removed_margins)
    doc_out = compress_chunks(doc_out)
    page_markers = options.get("page_markers", True)
    if not page_markers and scope in ("section", "pages", "split"):
        # These outputs carry no Contents block, so there's no page column
        # that would need the markers to survive -- strip them up front and
        # every line number recorded downstream (section_source_lines, the
        # split index) is measured against the same body the reader gets.
        doc_out = strip_page_markers(doc_out)
    if scope == "toc-only":
        markdown = build_toc_only_document(doc_out, pdf_path, crc32, page_count, fields,
                                           page_markers=page_markers)
    elif scope == "pages":
        first, last = page_range
        markdown = build_scoped_document(
            doc_out, pdf_path, crc32, page_count,
            ["content_scope: pages", f"page_range: {first}-{last}"],
            fields,
        )
    elif scope == "section":
        markdown = build_section_document(
            doc_out, pdf_path, crc32, page_count,
            options["section_title"],
            include_subsections=options.get("subsections", True),
            content_fields=fields,
        )
    elif scope == "split":
        _write_split(doc_out, pdf_path, crc32, out_path, page_count, options, fields)
        return
    else:
        markdown = build_document(doc_out, pdf_path, crc32, page_count, content_fields=fields,
                                  page_markers=page_markers)
    with open(out_path, "w") as f:
        f.write(markdown)


def _write_split(doc_out, pdf_path, crc32, out_dir, page_count, options, fields):
    files = build_split_documents(doc_out, pdf_path, crc32, page_count,
                                  split_level=options.get("split_level", 1),
                                  content_fields=fields)
    os.makedirs(out_dir, exist_ok=True)
    for name, text in files:
        with open(os.path.join(out_dir, name), "w") as f:
            f.write(text)
    print(f"  wrote {len(files)} file(s) into {out_dir}")


def find_pdfs(folder, recursive=False):
    if recursive:
        matches = []
        for root, _dirs, files in os.walk(folder):
            for name in files:
                if name.lower().endswith(".pdf"):
                    matches.append(os.path.join(root, name))
        return sorted(matches)
    return sorted(
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if name.lower().endswith(".pdf")
    )


def find_markdown(folder, recursive=False):
    if recursive:
        matches = []
        for root, _dirs, files in os.walk(folder):
            for name in files:
                if name.lower().endswith(".md"):
                    matches.append(os.path.join(root, name))
        return sorted(matches)
    return sorted(
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if name.lower().endswith(".md")
    )


def list_cache(folder, recursive=False):
    """Report every .md in folder that carries this script's front matter --
    its source PDF, page count, and conversion timestamp -- plus whether
    it's still up to date with that PDF's current CRC32. Pure lookup, no
    conversion happens here: this reads the CRC32 "memory" the convert path
    (see build_document) already writes to every output, it doesn't add a
    separate cache index file of its own."""
    entries = []
    for md_path in find_markdown(folder, recursive=recursive):
        fm = _read_front_matter(md_path)
        if not fm or "source_crc32" not in fm:
            continue  # not one of this script's outputs
        source_pdf = fm.get("source_pdf", "?")
        if not os.path.exists(source_pdf):
            status = "source PDF missing"
        elif compute_crc32(source_pdf) == fm["source_crc32"]:
            status = "up to date"
        else:
            status = "stale (PDF changed)"
        entries.append({
            "md_path": md_path,
            "pages": fm.get("source_pages", "?"),
            "scope": describe_scope(fm),
            "status": status,
            "converted_at": fm.get("converted_at", "?"),
        })

    if not entries:
        print(f"No converted (.md) files found in {folder}", file=sys.stderr)
        return entries

    # Scope is reported per row because one PDF can legitimately have several
    # outputs now -- a full conversion, an index, a section -- and without it
    # they'd read as duplicates of each other.
    page_total = sum(int(e["pages"]) for e in entries if e["pages"].isdigit())
    print(f"{'Pages':>6}  {'Scope':<22}  {'Status':<20}  {'Last read':<19}  Markdown file")
    for e in entries:
        print(f"{e['pages']:>6}  {e['scope']:<22}  {e['status']:<20}  "
              f"{e['converted_at']:<19}  {e['md_path']}")
    print(f"---\n{len(entries)} output(s), {page_total} source page(s) "
          f"(a PDF with several scopes is counted once per output)")
    return entries


def _convert_folder_shared_pool(tasks, force, jobs, use_ocr):
    """Converts several PDFs through one shared worker pool instead of each
    file getting its own (see _extract_all_parallel_multi for why): files
    already up to date are resolved first, without touching the pool at
    all, then every remaining file's page-chunks -- extraction and
    conversion alike -- are submitted to the same pool so a single
    page-heavy or OCR-heavy file among several small ones still gets most
    of the available workers instead of being capped at its own fixed
    share."""
    pending = []  # (pdf_path, out_path, crc32, page_count)
    for pdf_path, out_path in tasks:
        resolved_out = out_path or (os.path.splitext(pdf_path)[0] + ".md")
        crc32 = compute_crc32(pdf_path)
        if not force and output_is_current(resolved_out, crc32, {}):
            print(f"Up to date, skipped: {resolved_out}")
            continue
        page_count = fitz.open(pdf_path).page_count
        pending.append((pdf_path, resolved_out, crc32, page_count))

    if not pending:
        return

    total_pages = sum(page_count for _, _, _, page_count in pending)
    print(f"Converting {len(pending)} PDF(s), {total_pages} page(s) total, with {jobs} worker(s)...")

    with ProcessPoolExecutor(max_workers=jobs) as ex:
        specs = [(pdf_path, page_count, use_ocr) for pdf_path, _, _, page_count in pending]
        page_data_by_file = _extract_all_parallel_multi(ex, jobs, specs)

        stats_by_file = {}
        for pdf_path, _, _, page_count in pending:
            page_data = page_data_by_file[pdf_path]
            _warn_if_ocr_unavailable(pdf_path, page_count, use_ocr, page_data)
            stats_by_file[pdf_path] = _compute_global_stats(page_data)

        chunks_by_file = _convert_all_parallel_multi(ex, page_data_by_file, stats_by_file)

    for pdf_path, out_path, crc32, page_count in pending:
        doc_out = _add_page_markers(chunks_by_file[pdf_path])
        try:
            _write_markdown(doc_out, pdf_path, crc32, out_path, page_count)
            print(f"Wrote: {out_path}")
        except OSError as exc:
            print(f"FAILED on {pdf_path}: {exc}", file=sys.stderr)


def convert_folder(folder, out_dir=None, recursive=False, force=False, jobs=1, use_ocr=True, options=None):
    options = options or {}
    pdfs = find_pdfs(folder, recursive=recursive)
    if not pdfs:
        print(f"No PDF files found in {folder}", file=sys.stderr)
        return

    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    tasks = []
    for pdf_path in pdfs:
        if out_dir:
            rel = os.path.relpath(pdf_path, folder)
            out_path = os.path.join(out_dir, os.path.splitext(rel)[0] + scope_suffix(options) + ".md")
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
        else:
            out_path = None
        tasks.append((pdf_path, out_path))

    scoped = options.get("scope", "full") != "full"
    if jobs > 1 and len(tasks) > 1 and not scoped:
        _convert_folder_shared_pool(tasks, force, jobs, use_ocr)
    else:
        # A single PDF, --jobs 1, or a scoped conversion: no benefit from (or,
        # for a scoped run, no support in) the shared multi-file pool, so fall
        # back to this one file's own page-level splitting.
        for pdf_path, out_path in tasks:
            try:
                result, written = convert(pdf_path, out_path, force=force, jobs=jobs, use_ocr=use_ocr, options=options)
                print(f"{'Wrote' if written else 'Up to date, skipped'}: {result}")
            except Exception as exc:  # noqa: BLE001 - one bad PDF shouldn't stop the batch
                print(f"FAILED on {pdf_path}: {exc}", file=sys.stderr)


BOOL_FLAGS = ("--recursive", "--force", "--no-ocr", "--list-cache", "--toc-only",
              "--no-subsections", "--fast-stats", "--strip-running-heads", "--split",
              "--no-page-markers")
VALUE_FLAGS = ("--jobs", "--section", "--pages", "--split-level")
SCOPE_FLAGS = ("--toc-only", "--section", "--pages", "--split")  # mutually exclusive

USAGE = (
    "Usage:\n"
    "  Single file:  pdf_to_markdown.py <input.pdf> [output.md] [--force] [--jobs N] [--no-ocr]\n"
    "  Whole folder: pdf_to_markdown.py <folder> [output_folder] [--recursive] [--force] [--jobs N] [--no-ocr]\n"
    "                (writes each <name>.md next to its source PDF if\n"
    "                 output_folder is omitted; --recursive also descends\n"
    "                 into subfolders; --force reconverts even if the PDF's\n"
    "                 CRC32 already matches the existing .md; --jobs N splits\n"
    "                 a PDF's pages across N worker processes, default: CPU\n"
    "                 count; --no-ocr disables the OCR fallback for scanned pages)\n"
    "  Index only:   pdf_to_markdown.py <input.pdf> --toc-only\n"
    "                (writes <name>.toc.md: front matter + the Contents block\n"
    "                 and nothing else, so a long document can be surveyed for\n"
    "                 a fraction of its size. The line numbers it reports are\n"
    "                 the ones the full conversion uses, so the index stays\n"
    "                 valid for a full conversion done afterwards)\n"
    "  One section:  pdf_to_markdown.py <input.pdf> --section \"<heading>\" [--no-subsections]\n"
    "                (writes <name>.<slug>.md holding just that heading and\n"
    "                 everything under it. The title is matched exactly first,\n"
    "                 then case-insensitively, then as a substring; an ambiguous\n"
    "                 or unmatched title exits 2 and lists the candidates rather\n"
    "                 than guessing. --no-subsections stops at the next heading\n"
    "                 of any level instead of keeping nested ones)\n"
    "  Page range:   pdf_to_markdown.py <input.pdf> --pages N | N-M | N- [--fast-stats]\n"
    "                (writes <name>.pN-M.md holding only those pages, 1-based\n"
    "                 and inclusive, matching the <!-- page N --> markers. Font\n"
    "                 statistics are still measured over the whole document so\n"
    "                 heading levels match a full conversion; --fast-stats\n"
    "                 measures them over the requested pages only -- faster,\n"
    "                 especially with OCR, but the levels can differ)\n"
    "  One file per\n"
    "  section:      pdf_to_markdown.py <input.pdf> --split [--split-level N]\n"
    "                (writes a <name>/ folder: index.md linking to one file per\n"
    "                 section, each entry carrying the line it starts on in that\n"
    "                 file. --split-level 2 also cuts on ## headings. Cuts follow\n"
    "                 the document's headings, never a size budget)\n"
    "  Drop markers: add --no-page-markers to any conversion\n"
    "                (omits the <!-- page N --> comments, ~8-10 tokens each.\n"
    "                 The Contents block still reports each heading's source\n"
    "                 page, so coarse provenance survives; per-paragraph\n"
    "                 provenance does not)\n"
    "  Trim margins: add --strip-running-heads to any conversion\n"
    "                (drops lines that repeat in the top/bottom margin of most\n"
    "                 pages -- running heads and footers. Off by default: it\n"
    "                 removes content on a heuristic. Never applied to a line\n"
    "                 that reads as a heading, and a no-op below 5 pages)\n"
    "  List cache:   pdf_to_markdown.py --list-cache <folder> [--recursive]\n"
    "                (reports every already-converted .md in <folder> --\n"
    "                 source PDF page count, last-read date, and whether\n"
    "                 it's still up to date with that PDF -- no conversion)"
)


def parse_args(raw):
    """Split argv into (flags dict, positional list). Unknown --options are
    rejected rather than silently treated as a filename, which would
    otherwise surface as a confusing 'no such file' much later."""
    flags = {name: False for name in BOOL_FLAGS}
    values = {}
    positional = []
    i = 0
    while i < len(raw):
        arg = raw[i]
        if arg in BOOL_FLAGS:
            flags[arg] = True
        elif arg in VALUE_FLAGS:
            if i + 1 >= len(raw):
                print(f"{arg} requires a value", file=sys.stderr)
                sys.exit(1)
            values[arg] = raw[i + 1]
            i += 1
        elif arg.startswith("--"):
            print(f"Unknown option: {arg}\n\n{USAGE}", file=sys.stderr)
            sys.exit(1)
        else:
            positional.append(arg)
        i += 1
    flags.update(values)
    return flags, positional


def main():
    flags, positional = parse_args(sys.argv[1:])
    recursive = flags["--recursive"]
    force = flags["--force"]
    use_ocr = not flags["--no-ocr"]

    jobs = os.cpu_count() or 1
    if "--jobs" in flags:
        try:
            jobs = max(1, int(flags["--jobs"]))
        except ValueError:
            print("--jobs requires an integer, e.g. --jobs 4", file=sys.stderr)
            sys.exit(1)

    requested_scopes = [name for name in SCOPE_FLAGS if flags.get(name)]
    if len(requested_scopes) > 1:
        print(f"{' and '.join(requested_scopes)} are mutually exclusive", file=sys.stderr)
        sys.exit(1)

    options = {
        "fast_stats": flags["--fast-stats"],
        "strip_running_heads": flags["--strip-running-heads"],
        "page_markers": not flags["--no-page-markers"],
    }
    if flags["--toc-only"]:
        options["scope"] = "toc-only"
    if "--section" in flags:
        options["scope"] = "section"
        options["section_title"] = flags["--section"]
        options["subsections"] = not flags["--no-subsections"]
    if flags["--split"]:
        options["scope"] = "split"
        try:
            options["split_level"] = int(flags.get("--split-level", 1))
        except ValueError:
            print("--split-level requires an integer, e.g. --split-level 2", file=sys.stderr)
            sys.exit(1)
    if "--pages" in flags:
        options["scope"] = "pages"
        try:
            options["pages"] = parse_page_spec(flags["--pages"])
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            sys.exit(1)

    if flags["--list-cache"]:
        if len(positional) != 1:
            print(USAGE, file=sys.stderr)
            sys.exit(1)
        list_cache(positional[0], recursive=recursive)
        return

    if len(positional) not in (1, 2):
        print(USAGE, file=sys.stderr)
        sys.exit(1)

    input_path = positional[0]
    second = positional[1] if len(positional) == 2 else None

    try:
        if os.path.isdir(input_path):
            convert_folder(input_path, out_dir=second, recursive=recursive, force=force,
                           jobs=jobs, use_ocr=use_ocr, options=options)
        else:
            result, written = convert(input_path, second, force=force, jobs=jobs,
                                      use_ocr=use_ocr, options=options)
            print(f"{'Wrote' if written else 'Up to date, skipped'}: {result}")
    except ScopeError as exc:
        print(f"{input_path}: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
