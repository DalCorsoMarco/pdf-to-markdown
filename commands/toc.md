---
description: Write only a PDF's table of contents (front matter + Contents block, no body), so a long document can be surveyed for a few KB instead of read in full. Use when the user wants to know what's in a PDF, or before pulling out one section of a long one.
argument-hint: [pdf-path]
arguments: pdf
allowed-tools: Bash(python3 scripts/pdf_to_markdown.py * --toc-only)
---

Write just the index of this PDF, without converting its body:

```
python3 scripts/pdf_to_markdown.py "$pdf" --toc-only
```

That writes `<name>.toc.md` next to the PDF: front matter plus the
`## Contents` block and nothing else. Read that file — it's small — and
report the document's structure back to the user.

The line numbers in it are the ones a *full* conversion of the same PDF
uses, not positions in the index file, so they stay valid for anything
converted afterwards.

If the user's real question is about one part of the document, don't stop at
reporting the index: pick the heading that answers it and follow up with
`/pdf-to-markdown:section "<that heading>"`, then answer from that file.
Converting the whole document is for genuinely document-wide requests.

A PDF with no detectable headings exits non-zero with `no headings
detected` — there's no index to give. Say so and offer a full conversion, or
`--pages N-M` if the user knows roughly where to look.
