---
name: academic-paper-workflow
description: Use when writing, revising, verifying, formatting, or preparing academic papers, theses, dissertations, literature reviews, research reports, journal/conference manuscripts, defense materials, or school submission packages. Coordinates paper writing with local requirements, evidence from project files, Zotero/literature, PDF/DOCX/LaTeX tooling, citations, anti-AI humanization, and final export checks.
---

# Academic Paper Workflow

Use this as the coordinating skill for thesis and paper work. It does not replace narrower skills; it decides which ones to activate and keeps the work evidence-backed, format-aware, and submission-ready.

## First Pass

1. Identify the deliverable: thesis chapter, full thesis, opening report, literature review, foreign translation, journal paper, PPT/defense pack, PDF/DOCX/LaTeX export, citation list, or compliance audit.
2. Locate the authority files before editing: school templates, rubric, submission checklist, prior final version, advisor comments, journal template, or conference instructions.
3. Locate evidence sources: project code, experiment logs, images, board/test outputs, datasets, notebooks, tables, Zotero items, PDFs, and prior validated claims.
4. Decide whether the user wants a judgment, direct edits, or a finished artifact. If unclear but safe, inspect first and then proceed with edits.
5. Preserve user-owned layout and assets unless the user asks for layout redesign. For content-only cleanup, avoid changing pagination, figures, tables, or formatting.

## Skill Routing

Use the narrow skill or plugin that matches the actual artifact:

- `documents:documents` for DOCX/Word creation, editing, comments, tracked-style review, and OOXML-level repairs.
- `pdf` for reading, rendering, page-count checks, layout inspection, extraction, and PDF-first validation.
- `latex:latex-compile` and `latex:latex-doctor` for LaTeX thesis/paper builds and missing-package diagnosis.
- `zotero:Zotero` for local library search, PDFs, BibTeX, citation metadata, and attachment checks.
- `humanizer` for removing AI-like, prompt-like, teacher-like, or over-polished prose while keeping formal academic tone.
- `paperjsx` or `presentations:Presentations` for defense decks, reports, and polished academic presentation artifacts.
- `spreadsheets:Spreadsheets` or `jupyter-notebook` for experimental tables, statistics, charts, and reproducible calculations.
- `transcribe` for turning advisor meetings, defense rehearsals, or recorded notes into thesis action items.
- `notion:notion-research-documentation` only when the user asks to use Notion or relevant research notes live there.
- Web search only when the user asks for current literature, newest rules, journal instructions, or a fact that may have changed.

See `references/integration-map.md` for the installed/available paper-writing capability map.

## Writing Rules

- Separate claims from evidence. Do not let code-level, simulation-level, software-reference, and hardware-board evidence blur together.
- For engineering theses, verify every performance, accuracy, resource, and compliance claim against local artifacts before strengthening it.
- Keep academic tone natural and author-facing: formal, specific, and readable. Avoid meta-writing such as "this section should", "it is recommended", "AI-generated", "as a student", or evaluator voice unless quoting a requirement.
- For Chinese theses, count the real body text separately from covers, abstracts, contents, references, appendices, and template text when a word/character minimum matters.
- For translated literature or foreign-source requirements, confirm both content relevance and source availability. A paper without an original PDF may fail a submission package even if the topic is suitable.
- For literature reviews, organize by technical problem and method lineage, not by one-paper-one-paragraph summaries unless the school template requires that style.

## Verification Checklist

Before calling a paper deliverable finished, run the relevant checks:

- Requirements: local school/journal template, page order, required signatures/placeholders, title/author/major/advisor metadata.
- Structure: abstract, keywords, contents, chapters/sections, references, appendices, acknowledgements, figures, tables, equations.
- Citations: every important factual/literature claim has a source; every cited item appears in references; reference style matches the required format.
- Evidence: experiment numbers, screenshots, logs, code paths, tables, and conclusions agree.
- Layout: render the output and inspect the PDF, not only the DOCX/LaTeX source.
- Counts: body characters/words, abstract length, translation length, number of references, foreign-language source count.
- Language: no prompt residue, no AI-disclosure phrasing unless required, no unsupported hype, no vague filler.
- Export: final DOCX/PDF/PPTX filenames are clear, current, and traceable to the source version.

## Output Style

For readiness checks, give a direct pass/fail or "basically ready but..." judgment first, then the evidence and fixes.

For edits, modify the real artifact when feasible and report the changed file plus the checks performed.

For defense answers, keep responses short, reusable, technically bounded, and honest about what was actually demonstrated.
