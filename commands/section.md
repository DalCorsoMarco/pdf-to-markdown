---
description: Convert only one section of a PDF -- a named heading and everything under it -- instead of the whole document. Use when the question is about one part of a long manual and the heading is known.
argument-hint: [pdf-path] "[heading]"
arguments: pdf, heading
allowed-tools: Bash(python3 scripts/pdf_to_markdown.py * --section *)
---

Convert only the named section of this PDF:

```
python3 scripts/pdf_to_markdown.py "$pdf" --section "$heading"
```

That writes `<name>.<slug>.md` next to the PDF, holding that heading and
everything under it (nested subsections included; add `--no-subsections` to
stop at the next heading of any level). Read that file and answer from it.

The title is matched exactly first, then case-insensitively, then as a
substring.

If the command exits `2`, it did not guess:

- `matches no heading` — the heading doesn't exist. The available titles are
  printed on stderr; pick one from that list and re-run. Don't invent a
  closer-sounding title.
- `matches N headings` — the query was ambiguous. The competing titles are
  printed; re-run with a longer, more specific one.

If you don't know the heading yet, run `/pdf-to-markdown:toc` first and pick
one from the index rather than guessing at a title.
