<p align="center">
  <img src="assets/logo.svg" width="140" alt="pdf-to-markdown logo">
</p>

<h1 align="center">pdf-to-markdown</h1>

<p align="center">
  <em>Turn dense, multi-column PDFs into clean Markdown — without ever
  asking a model to look at a single page.</em>
</p>

<p align="center">
  <img alt="License" src="https://img.shields.io/badge/license-Apache--2.0-blue.svg">
  <img alt="Python" src="https://img.shields.io/badge/python-3.8%2B-blue.svg">
  <img alt="Model calls in conversion path" src="https://img.shields.io/badge/model%20calls%20in%20conversion-0-brightgreen.svg">
  <img alt="Claude Code skill" src="https://img.shields.io/badge/Claude%20Code-skill-5A45FF.svg">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#why-this-exists">Why</a> ·
  <a href="#what-you-get">What you get</a> ·
  <a href="#performance">Performance</a> ·
  <a href="#reading-cost-what-the-scoping-options-save">Reading cost</a> ·
  <a href="#features">Features</a> ·
  <a href="#installing-this-skill-in-claude-code">Install</a> ·
  <a href="#usage">Usage</a> ·
  <a href="#limitations">Limitations</a>
</p>

---

A Claude Code **skill**: a `SKILL.md` that tells Claude when to reach for the
bundled script, plus the script itself (`scripts/pdf_to_markdown.py`) — a
**deterministic, standalone Python tool with no model anywhere in the
conversion path**. Point it at a PDF, get real Markdown back: headings,
tables and reading order intact, for the cost of running Python, not tokens.

One of a family doing the same for the other office formats —
[pptx](https://github.com/DalCorsoMarco/pptx-to-markdown) ·
[docx](https://github.com/DalCorsoMarco/docx-to-markdown) ·
[xlsx](https://github.com/DalCorsoMarco/xlsx-to-markdown) — each adapted to
how much real structure its format actually exposes.

## Quick start

```bash
# One PDF, one Markdown file, next to the original
python3 scripts/pdf_to_markdown.py manual.pdf

# Just the index of a long one -- every heading, a few KB
python3 scripts/pdf_to_markdown.py manual.pdf --toc-only

# Just one section of it
python3 scripts/pdf_to_markdown.py manual.pdf --section "Maintenance Schedule"

# A specific fact? Don't read the conversion -- search it
grep -n "torque" manual.md
```

**How much you actually read** — the same commands, cheapest first.
Measured on a real 125-page manual (see [Reading cost](#reading-cost-what-the-scoping-options-save)):

| Your question | What you read | Size |
|---|---|---|
| "What's the torque spec?" | the lines grep matched | a handful of lines |
| "How does maintenance work?" | one `--section` file | 25 KB (~6k tokens) |
| "What's in this manual?" | the index | 30 KB (~7k tokens) |
| "Summarize the whole thing" | the full conversion | 533 KB (~133k tokens) |

Converting is free either way — the script uses no model tokens at all. The
only thing you ever pay for is what you then read.

## Why this exists

Hand an LLM a PDF and, under the hood, every page usually gets rendered as
an image and read back in as pixels — even when the PDF is nothing but
ordinary text. That's slow, it burns tokens on content that was text all
along, and on a real multi-column layout it still doesn't reliably get the
reading order right, because "read this image top to bottom" and "this
document actually has two columns" are different problems.

This skill started out doing exactly that — an LLM reading each page and
using judgment to structure it — and was rebuilt from the ground up as a
fully deterministic Python script with zero model calls anywhere in the
conversion path. The point was to stop paying image-reading prices for
what is, underneath the formatting, plain text: real extraction from the
PDF's own text layer, column-aware reading order, font-size-based heading
detection, and table reconstruction, all inferred by code instead of read
by a model.

## What you get

- **It's free and instant, not just "cheaper."** The conversion itself
  costs 0 tokens, always — see [Performance](#performance) below for real,
  measured numbers rather than a marketing claim.
- **Every run is reproducible.** Same PDF in, same Markdown out, byte for
  byte (aside from the timestamp) — nothing to second-guess between runs.
- **It remembers what it's already done.** Re-running on an unchanged PDF
  is an instant no-op, so pointing it at a growing folder over and over
  only ever pays for the files that actually changed.
- **Everything stays traceable to its source.** Every heading in the
  Contents block carries both a line number and the PDF page it starts
  on, and the body itself is threaded with page markers throughout — any
  paragraph or table can be traced back to exactly where it came from in
  the original document.
- **It scales to a whole library, not just one document.** Point it at a
  folder — even a deeply nested one — and every PDF converts through one
  shared worker pool at once, instead of waiting on files one at a time.
- **It knows what it doesn't know.** Scanned pages fall back to local OCR
  automatically, and content the heuristics can't confidently structure
  (an irregular table shape, for instance) is left as plain prose instead
  of being guessed at and silently wrong.

## Performance

Measured on two real-world test documents — a couple of data points, not a
rigorous multi-trial benchmark, so treat this as illustrative rather than a
guaranteed ratio. Both columns below are the actual cost of reading the PDF
and producing the Markdown, measured the same way for each: "reads the PDF
directly" is a fresh, isolated agent transcribing the PDF's pages as
images; "uses this skill" is the script itself, timed with `time` on an
**Apple M4, 10 cores** (single-process, `--jobs 1`, forced for a clean
baseline), averaged
over 3 runs. Wall-clock times are naturally tied to this hardware — slower
or faster on different CPUs — while the token counts and the "0 tokens"
result aren't, since they don't depend on the machine running the script.

| Document | Reads the PDF directly (no skill) | Uses this skill |
|---|---|---|
| 2-page document | ~52,000 tokens / ~193s | 0 tokens / ~1.5s* |
| 20-page document (sample) | ~88,800 tokens / ~436s (~7.3 min) | 0 tokens / ~0.6s |

\* This particular 2-page document's own cover page has no real text layer
(it's essentially a full-page image), so this run includes a real local
Tesseract OCR pass on that one page, not just text extraction — that OCR
pass is most of the ~1.5s. A same-size document with a real text layer on
every page converts faster than this.

> [!IMPORTANT]
> **Honest numbers, not marketing ones.**
> - **0 tokens is exact, not rounded** — the conversion runs entirely in
>   Python (plus local OCR when needed), with no model call anywhere in
>   that path, regardless of document size.
> - **The gap widens on longer documents**, as expected: the script's own
>   cost stays roughly flat (well under a second here) regardless of page
>   count, while reading a PDF directly scales with it, since every
>   additional page is another image to render and read.
> - **The 20-page row is a fresh 20-page sample** (pages 1–20) of the same
>   source document used for the original "no skill" measurement above,
>   not necessarily the exact same slice byte-for-byte — a representative
>   proxy, not a controlled A/B on identical input.
> - **A folder of many PDFs converts even faster per document**, since one
>   shared worker pool serves every file's pages at once (`--jobs N` in
>   folder mode) — see [Usage](#usage) below.
> - **This table measures the conversion, not the reading.** Converting is
>   free; reading the result is not, and on a long document that's the only
>   cost left. That's a different measurement — see
>   [Reading cost](#reading-cost-what-the-scoping-options-save) below.

### `--jobs` on a real 322-page document

The table above uses short documents, too small to show what page-level
parallelism actually buys on something long. Measured on a real 322-page
PDF (a full rulebook, ~98MB) on the same **Apple M4, 10 cores**, same
`time` methodology:

| Mode | Wall-clock |
|---|---|
| `--jobs 1` (sequential, one process) | ~30.8s |
| default (`--jobs` = 10, the CPU count) | ~5.9s |

**~5.2x faster**, and the two runs' output is byte-for-byte identical
aside from the front matter's timestamp — parallelizing doesn't change
what gets extracted, only how long it takes.

> [!NOTE]
> This particular source PDF has a broken glyph-to-Unicode mapping in its
> own embedded font (visible as substitutions like "levei" for "level" and
> "OUNGEONS" for "DUNGEONS" in the output) — the "real text layer can
> still come out garbled" limitation described below. That's a defect in
> the source file, not something `--jobs` or this script caused, and it
> doesn't affect the timing comparison above: extraction speed and
> byte-identical parallel output don't depend on whether the recovered
> text is legible.

## Reading cost: what the scoping options save

The table above is about producing the Markdown. This one is about what a
reader — a model, in practice — takes in afterwards. It's the cost that
actually recurs: a conversion is paid for once, but every turn that needs
the document pays to read it again.

Measured on three real documents, comparing the bytes of Markdown each mode
writes. Bytes, not tokens, because bytes are exact and tokenisation isn't;
divide by ~4 for a rough token estimate. "One section" is the **median**
section of that document (via `--split`), not a hand-picked small one.

```text
Share of the full conversion a reader actually takes in
(scale: 48 chars = the full conversion)

125-page sourcebook, real text layer
  full conversion   ████████████████████████████████████████████████  100%   533 KB
  --toc-only        ███                                                5.6%    30 KB
  one --section     ██                                                 4.8%    25 KB

54-page sourcebook, fully scanned (every page OCR'd)
  full conversion   ████████████████████████████████████████████████  100%   214 KB
  --toc-only        █                                                  2.4%   5.1 KB
  one --section     █                                                  3.0%   6.4 KB

460-page scanned print file, very little recoverable text *
  full conversion   ████████████████████████████████████████████████  100%    36 KB
  --toc-only        ██████████                                        20.5%   7.3 KB
  one --section     █                                                  2.8%   1.0 KB
```

\* The asterisked document is the honest outlier, and it's here rather than
dropped: OCR recovered very little text from its 460 pages, so its "full"
conversion is only 36 KB while its index still has to list every heading it
found. An index is a fixed cost per heading — it shrinks a fat document
dramatically and a thin one hardly at all.

| Document | Full | `--toc-only` | Median `--section` |
|---|---|---|---|
| 125 pages, text layer | 533 KB (~133k tokens) | 30 KB (**−94%**) | 25 KB (**−95%**) |
| 54 pages, scanned | 214 KB (~54k tokens) | 5.1 KB (**−98%**) | 6.4 KB (**−97%**) |
| 460 pages, sparse text | 36 KB (~9k tokens) | 7.3 KB (**−80%**) | 1.0 KB (**−97%**) |

The two-step approach — index first, then the one section it points to —
costs the sum of two small numbers rather than the big one. On the 125-page
document that's about 55 KB read instead of 533 KB, for a question about one
section.

### Noise removal is the small win, and that's expected

`--strip-running-heads` and `--no-page-markers` remove repetition rather
than content, so they scale with *page count relative to body size*, not
with document length. On a text-dense document that's a rounding error; it
only becomes visible when there are many pages and little text on each.

```text
--strip-running-heads --no-page-markers, size reduction
(own scale — note this is 0-15%, not 0-100% like the chart above)

125-page, real text layer   ▏                                  −0.4%
54-page, scanned            ▏                                  −0.4%
460-page, sparse text       ███████████████                   −11.2%
```

Reach for these when a document is long and thin, not as a default. They are
opt-in for a stronger reason too: `--strip-running-heads` removes content on
a heuristic, and a heuristic that's wrong is wrong silently.

## Features

- **Column-aware reading order** — text lines are clustered into
  left-to-right columns by position, then read top-to-bottom within each,
  instead of the scrambled order you'd get from naively reading a
  two-column PDF top-to-bottom.
- **Heading detection from font size and boldness** — no manual tagging;
  the script infers heading tiers (H1/H2/...) from which font sizes recur
  most often relative to the document's own body text size, plus a
  same-size bold line (e.g. a bold feature name that was never enlarged) —
  common in real PDFs, and something size alone would miss.
- **"Label: value" lines** (`Category: Electronics, Appliances`) become
  `**Label:** value`, including for a handful of common field names that
  some templates render without a colon at all (`Manufacturer`,
  `Warranty`, etc.) — see `KNOWN_NOCOLON_LABELS` in the script if you want
  to extend this list for a different document family.
- **Numbered/lettered reference tables** (`d8 Common Causes` + numbered
  entries) and **level-indexed reference tables** (`Membership Level
  Perks` + `1st free shipping, priority support`, `3rd ...`) both become
  real 2-column Markdown tables. Rows wrapping across multiple source
  lines get rejoined correctly, and a table knows to stop rather than
  absorb whatever comes after it (a new all-caps subsection title ends it,
  not just a heading or a new table). Multi-column numeric progression
  tables are deliberately left as prose rather than guessed at, since
  getting that wrong would misrepresent the data.
- **Contents block with page tracking** — every output starts with a table
  of contents listing every heading, the exact line number it starts on,
  and the source PDF page it starts on, so a long document can be
  navigated without reading it end to end. The body itself carries the
  same page information throughout, via an invisible `<!-- page N -->`
  marker before each page's content — any paragraph or table, not just
  headings, can be traced back to its source page.
- **Convert a part, not the whole document** — the conversion is free, but
  *reading* the result isn't, and on a long manual that's the only cost
  left. `--toc-only` writes just the index (front matter + Contents, no
  body), `--section "<heading>"` writes one heading and everything under
  it, `--pages 40-52` writes a page range, and `--split` writes a folder of
  one file per section with a linking `index.md`. The intended sequence for
  a long PDF is index first, then the one section it points to — measured at
  94–98% less to read on real documents, see
  [Reading cost](#reading-cost-what-the-scoping-options-save). All opt-in:
  with no options the output is byte-for-byte what it always was.
- **Optional noise removal** — `--strip-running-heads` drops headers and
  footers that repeat in the page margins (detected by position and
  frequency, never by content; never applied to a line that reads as a
  heading, and inert below 5 pages), and `--no-page-markers` omits the
  `<!-- page N -->` comments while the Contents block keeps reporting each
  heading's source page. Worth a fraction of a percent on a text-dense
  document and ~11% on a long thin one — the small win, deliberately not the
  default.
- **Built-in memory** — every output's front matter records the source
  PDF's CRC32 checksum, page count, and what the file actually holds
  (`content_scope`, and the section title or page range where that
  applies). Re-running the script on an unchanged PDF with the same scope
  is an instant no-op instead of redoing the work; a *different* scope
  reconverts, so an index is never mistaken for a full conversion.
  `--force` overrides this. `--list-cache` (or
  `/pdf-to-markdown:list-cache`) reads that memory back — every
  already-converted file in a folder, its page count, scope, last-read
  date, and whether it's still up to date — without converting anything.
- **Single file or whole folders**, optionally recursive, with per-file
  failure isolation (one bad PDF doesn't stop a batch).
- **Multi-process by default** (`--jobs`, defaults to the machine's CPU
  count) — splits a PDF's pages across worker processes. Real processes,
  not threads (Python's GIL makes threads useless for this CPU-bound
  work). `--jobs 1` forces sequential; output is byte-identical either
  way.
- **OCR fallback for scanned pages** — pages with no real text layer at all
  are run through local OCR (Tesseract) automatically, only when needed.
  Pages with real text never pay for this.

## Installing this skill in Claude Code

This repo *is* the skill — Claude Code discovers a skill by finding a
`SKILL.md` at the top of a folder in one of a few specific locations.
There are two ways to install it:

### Option A: plugin marketplace (recommended)

This repo doubles as its own single-plugin marketplace, via
`.claude-plugin/marketplace.json`:

```
/plugin marketplace add DalCorsoMarco/pdf-to-markdown
/plugin install pdf-to-markdown@pdf-to-markdown-repo
```

Run both from inside Claude Code.

> [!IMPORTANT]
> **This pins the skill to the commit it was installed at.** New commits
> pushed to this repo do **not** reach an install made this way on their
> own — you get a frozen snapshot, not a live copy. To pick up updates:
> ```
> /plugin marketplace update pdf-to-markdown-repo   # refresh what's available
> /plugin update pdf-to-markdown                    # actually update your install
> ```
> then restart Claude Code — the update only applies after a restart.

### Option B: manual clone

Put this whole `pdf-to-markdown/` folder in one of these locations
yourself:

| Scope | Location | Available in |
|---|---|---|
| Personal | `~/.claude/skills/pdf-to-markdown/` | Every project, on this machine only |
| Project | `<your-project>/.claude/skills/pdf-to-markdown/` | Just that project, but shareable via git |

```bash
# Personal (works in any project on this machine)
git clone <this-repo-url> ~/.claude/skills/pdf-to-markdown

# OR project-specific (commit .claude/skills/ so teammates get it too)
git clone <this-repo-url> /path/to/your-project/.claude/skills/pdf-to-markdown
```

Claude Code watches these folders while a session is running, so a skill
added to an *existing* `~/.claude/skills/` or `.claude/skills/` directory is
picked up immediately — no restart needed. The one exception: if
`~/.claude/skills/` doesn't exist yet on your machine and this is the first
skill you're adding, restart Claude Code once after creating it so it
starts watching the new folder.

Because this is a live git clone rather than a pinned install, it's the
opposite of Option A: `git pull` inside the cloned folder is all it takes
to get the latest commits, and — being a plain file change in a watched
folder — it applies immediately, no restart needed either.

> [!TIP]
> To confirm it's there, just ask Claude directly — *"what skills are
> available?"* — or use the `/skills` command to browse everything
> installed. Once installed, Claude uses it automatically when it looks
> relevant (per the `description` in `SKILL.md`'s frontmatter) — you don't
> need to invoke it by name, though asking to "convert this PDF to
> Markdown" works too.

> [!NOTE]
> **Cowork / cloud sessions** don't read `~/.claude/skills/` from your
> machine — only project skills committed to the repo (as above) or skills
> enabled for your claude.ai account carry over. If you only need this for
> your local CLI, the personal install above is all you need.

## Requirements

| Purpose | Package | Install |
|---|---|---|
| Core conversion (always required) | [PyMuPDF](https://pypi.org/project/PyMuPDF/) (`fitz`) | `pip install pymupdf` |
| OCR fallback for scanned PDFs (optional) | [pytesseract](https://pypi.org/project/pytesseract/) | `pip install pytesseract` |
| OCR fallback for scanned PDFs (optional) | [Pillow](https://pypi.org/project/Pillow/) | `pip install pillow` |
| OCR fallback for scanned PDFs (optional) | [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) (system binary, not a pip package) | see below |

Python 3.8+ is otherwise all standard library (`re`, `zlib`,
`concurrent.futures`, etc.) — nothing else to install for the core
text-extraction path.

### Installing Tesseract (only needed for scanned/image-only PDFs)

```bash
# macOS (via Homebrew)
brew install tesseract

# Debian/Ubuntu
sudo apt-get install tesseract-ocr

# Windows
# Download the installer from:
# https://github.com/UB-Mannheim/tesseract/wiki
```

Without Tesseract installed, scanned pages simply come out empty and the
script prints a one-line warning to stderr — it doesn't fail the rest of
the conversion.

### One-shot install (everything, including OCR)

```bash
pip install pymupdf pytesseract pillow
brew install tesseract   # or apt-get / the Windows installer above
```

## Uninstalling

Removing the skill itself is just deleting its folder — there's no
installer, registry entry, or system state beyond that:

```bash
rm -rf /path/to/pdf-to-markdown
```

The Python packages and Tesseract are regular system-wide installs, though,
so only remove them if nothing else on the machine depends on them —
`pymupdf`, `pytesseract`, and `pillow` in particular are common general-
purpose libraries other tools may also use.

```bash
# Python packages
pip uninstall pymupdf pytesseract pillow

# Tesseract itself (only needed if you installed it for this skill's OCR
# fallback and nothing else uses it)
brew uninstall tesseract          # macOS
sudo apt-get remove tesseract-ocr # Debian/Ubuntu
# Windows: remove it from "Add or Remove Programs", same as any installer
```

If you're unsure whether something else depends on a package, just leave it
— an unused pip package or Tesseract install sitting on disk doesn't cause
harm, it just takes up some space.

## Usage

### As a skill (the normal way)

Once installed, just talk to Claude — no commands, no flags, no terminal.
Ask it to *"convert this PDF to Markdown"*, hand it a PDF and ask a
question about its contents, or point it at a folder of manuals. Claude
decides when this skill applies (per the trigger conditions in
`SKILL.md`) and runs the script for you in the background, then reads or
shares the resulting `.md` file. Everything below this point — the exact
CLI, its flags — is what Claude is running under the hood; you don't need
to know it to use the skill day to day. It's here for reference, and for
running the script directly if you ever want to (see below).

### Running the script directly

Useful outside Claude Code entirely — your own terminal, a CI pipeline,
or any time you'd rather skip the agent and call the same script Claude
uses.

**Single file:**
```bash
python3 scripts/pdf_to_markdown.py input.pdf [output.md] [--force] [--jobs N] [--no-ocr]
```
If `output.md` is omitted, it's written next to the input PDF with the same
base name (`manual.pdf` → `manual.md`).

**A whole folder of PDFs:**
```bash
python3 scripts/pdf_to_markdown.py folder/ [output_folder] [--recursive] [--force] [--jobs N] [--no-ocr]
```
Converts every `.pdf` directly inside `folder/`. Without `output_folder`,
each `.md` is written next to its source PDF. With it, all outputs go there
instead, mirroring the subfolder structure. Add `--recursive` to also
descend into subfolders.

For a question that spans several of the converted files rather than any
one of them, pipe the output folder into the
[graphify](https://github.com/Graphify-Labs/graphify) skill
(`/graphify folder/`) to build a queryable knowledge graph instead of
reading every file in full.

Both modes print progress as they go — which page is being extracted,
which is being converted, and a final `Wrote: ...` per file — instead of
staying silent until the whole run finishes. Useful both at a terminal and
when Claude is the one running it: it (and you) can see the run is
actually progressing on a large batch, not just hanging.

**Just the index of a long document:**
```bash
python3 scripts/pdf_to_markdown.py manual.pdf --toc-only
```
Writes `manual.toc.md` — front matter plus the Contents block, no body.
The line numbers in it are the ones the *full* conversion uses, so an index
read now still addresses a conversion produced later.

**Just one section:**
```bash
python3 scripts/pdf_to_markdown.py manual.pdf --section "Maintenance Schedule"
```
Writes `manual.maintenance-schedule.md` — that heading and everything under
it. The title is matched exactly first, then case-insensitively, then as a
substring; a title matching nothing or several headings exits `2` and
prints the candidates instead of converting the wrong one.

**Just a page range, or one file per section:**
```bash
python3 scripts/pdf_to_markdown.py manual.pdf --pages 40-52
python3 scripts/pdf_to_markdown.py manual.pdf --split
```
`--pages` writes `manual.p40-52.md` (1-based, inclusive, matching the
`<!-- page N -->` markers). `--split` writes a `manual/` folder: an
`index.md` linking to one file per section, each entry carrying the line it
starts on in that file.

**What's already been converted:**
```bash
python3 scripts/pdf_to_markdown.py --list-cache folder/ [--recursive]
```
Reports every `.md` in `folder/` that has this script's front matter —
page count, scope, last-read (conversion) date, and whether it's still up
to date with its source PDF (`up to date`, `stale (PDF changed)`, or
`source PDF missing`) — without converting anything. As a skill, this is
also exposed as `/pdf-to-markdown:list-cache <folder>`.

### Flags

| Flag | Effect |
|---|---|
| `--force` | Reconvert even if the PDF's CRC32 and scope already match the existing `.md` |
| `--jobs N` | Split a PDF's pages across N worker processes (default: CPU count; `--jobs 1` forces sequential) |
| `--no-ocr` | Skip the OCR fallback entirely, even for pages with no text layer |
| `--list-cache` | List already-converted files instead of converting (see above) |
| `--toc-only` | Write only the Contents block — an index of a long document |
| `--section "<heading>"` | Write only that heading and everything under it |
| `--no-subsections` | With `--section`: stop at the next heading of any level |
| `--pages N` / `N-M` / `N-` | Write only those pages (1-based, inclusive) |
| `--fast-stats` | With `--pages`: measure font statistics on the requested pages only — faster, but heading levels may differ from a full conversion |
| `--split` | Write a folder of one file per section, plus a linking `index.md` |
| `--split-level N` | With `--split`: cut on headings down to level N (default 1) |
| `--strip-running-heads` | Drop headers/footers repeated in the page margins |
| `--no-page-markers` | Omit the `<!-- page N -->` comments from the body |

`--toc-only`, `--section`, `--pages` and `--split` are mutually exclusive —
each names a different thing to write. The first two are also exposed as
slash commands: `/pdf-to-markdown:toc <pdf>` and
`/pdf-to-markdown:section <pdf> "<heading>"`.

### Tests

```bash
python3 tests/run_tests.py
```
Plain asserts, no test framework, no dependency beyond the PyMuPDF the
script already needs. Fixture PDFs are generated by
`tests/make_fixtures.py` into a temp directory rather than committed as
binaries. The load-bearing one is the regression test: the plain
`pdf_to_markdown.py input.pdf` invocation is compared against a committed
baseline, so the scoping options can't quietly change what a default
conversion produces.

## Output format

```markdown
---
source_pdf: /Users/you/Downloads/manual.pdf
source_crc32: 8758ed3e
source_pages: 3
converted_at: 2026-07-29T21:33:03
---

## Contents
- Model X200 (line 14, page 1)
  - Specifications (line 26, page 2)
  - Maintenance Schedule (line 30, page 3)

<!-- page 1 -->

# Model X200

This is the reference manual for the Model X200 unit...

<!-- page 2 -->

**Manufacturer:** Acme Corp, Beta Industries
...

| d8 | Common Causes |
|---|---|
| 1 | Worn drive belt or misaligned pulley. |
...
```

The `<!-- page N -->` markers are HTML comments: invisible in a rendered
preview, but there in the raw text so anything reading the file — a person
or a model — can trace any piece of content back to its source PDF page.

## Limitations

- **Text only.** Images are never embedded in the output. A cover page
  whose title/credits are baked into an image rather than real text will
  lose that text (unless OCR recovers it, if the whole page has no text
  layer at all).
- **Heuristics, not comprehension.** Reading order, heading levels, and
  table detection come from font size, position, and text patterns — not
  from understanding the page. They're tuned against real multi-column
  reference documents with numbered lists and label-style fields; unusual
  templates (sidebars, 3+ column spreads, non-standard tables) may not come
  out right. Skim the output against the source before trusting it fully,
  especially the first time you run this on a new document family.
- **OCR is a proxy, not a substitute for real text.** Font-size-based
  heading detection is less reliable on OCR'd pages, since it relies on
  recognized glyph height rather than actual font metadata.
- **A "real" text layer can still come out garbled.** Some PDFs embed a
  decorative or custom font whose glyph-to-Unicode mapping is broken or
  non-standard in the file itself — PyMuPDF (and any other text-extraction
  library) then pulls out the wrong characters even though a text layer
  genuinely exists, no OCR involved. This is rare, affects only the
  specific text styled with that font, and isn't something this script can
  detect or work around; if a section of the output looks like garbage
  characters, check it against the source PDF directly.

See `SKILL.md` for the full design rationale and how Claude Code uses this
skill.
