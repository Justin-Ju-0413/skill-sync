# Paper-Related Capability Map

This map keeps paper work from becoming a pile of overlapping skills.

## Core installed local skills

- `humanizer`: natural formal rewrites, anti-AI cleanup, removing prompt-like text.
- `pdf`: PDF reading, extraction, rendering, layout/page checks.
- `paperjsx`: structured reports, academic visual artifacts, PPTX/DOCX-style generation when suitable.
- `jupyter-notebook`: reproducible calculations, tables, and experiment notebooks.
- `transcribe`: recorded meetings, oral defense practice, and spoken notes to actions.
- `meeting-notes-and-actions`: advisor meeting summaries and revision task lists.
- `email-draft-polish`: advisor/journal/admin emails related to paper submission.

## Available plugin skills

- `documents:documents`: DOCX/Word editing and creation.
- `presentations:Presentations`: PowerPoint/slide deck creation and repair.
- `spreadsheets:Spreadsheets`: tables, charts, and analysis workbooks.
- `latex:latex-compile`: compile TeX projects and reports.
- `latex:latex-doctor`: diagnose TeX runtime and missing packages.
- `zotero:Zotero`: local Zotero search, citations, PDFs, BibTeX, and reference export.
- `notion:notion-research-documentation`: synthesize research notes when Notion is the source of truth.
- `hugging-face:huggingface-papers`: inspect Hugging Face paper pages when relevant to ML papers.
- `life-science-research:research-router-skill`: route biology/medical research questions to domain databases.

## Recommended routing by user request

- "论文是否符合要求": read local requirement files, inspect the real artifact, render/check PDF where possible, then give a direct judgment.
- "帮我改论文": back up or preserve the source, edit the real DOCX/LaTeX/Markdown artifact, then verify output.
- "去 AI 味/更像人话": use `humanizer`; preserve technical facts, figures, tables, and layout unless asked otherwise.
- "找文献/引用/参考文献": use Zotero first when local library matters; use web only for current or missing sources.
- "外文翻译/原文附件": verify the selected source has a usable original PDF and meets school quantity/length rules.
- "答辩包/PPT": coordinate thesis evidence boundaries with `presentations:Presentations` or `paperjsx`.
- "实验表格/图": use notebooks or spreadsheets so numbers can be regenerated and checked.
- "LaTeX 报错/模板": use LaTeX skills before manual edits.

## Third-party skill stance

Public academic-writing skills change quickly and vary in quality. Prefer the local integrated workflow above unless a third-party skill is clearly trusted, readable, low-permission, and aligned with the user's exact field or template. Avoid installing integration-heavy skills that require new external accounts or hidden services unless explicitly requested.
