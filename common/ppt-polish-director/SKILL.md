---
name: ppt-polish-director
description: Strengthen presentation creation, PPT/PPTX editing, defense decks, business decks, academic presentations, slide redesigns, and deck QA with story structure, visual direction, contact-sheet review, and delivery checks. Use alongside the official Presentations skill whenever Codex is asked to make, improve, polish, critique, or repair slides.
---

# PPT Polish Director

Use this skill as the quality layer around deck production. Pair it with the
official `presentations:Presentations` skill for PPTX creation/export and with
domain skills, such as `academic-paper-workflow`, when the deck is based on a
paper, thesis, defense, or report.

## Operating Rules

- Start by deciding the audience, use case, and delivery setting: defense,
  classroom, boardroom, pitch, product demo, report-out, or appendix handoff.
- Turn the user's material into a claim spine before building slides. Each
  slide must have one sentence that says what the audience should believe.
- Prefer a compact, editable deck over decorative complexity. Avoid filler
  cards, generic icon grids, and slides whose only job is to look balanced.
- Keep user-provided templates and brand systems intact unless the user asks to
  restyle. Polish inside the existing grammar.
- For thesis/academic decks, protect evidence and terminology. Simplify without
  making claims broader than the source supports.
- Render and inspect the deck before final delivery whenever a PPTX is created
  or substantially edited.

## Workflow

1. Classify the task.
   - `create`: build a new deck from prompt, paper, notes, data, or links.
   - `redesign`: improve story and visuals while preserving required content.
   - `targeted-edit`: change specific slides while preserving the deck system.
   - `critique`: review a deck and produce actionable fixes.

2. Build the claim spine.
   - Write a deck-level thesis.
   - Group slides into chapters with clear transitions.
   - For each slide, write `claim -> proof object -> takeaway`.
   - Remove slides that cannot earn their place through evidence, decision
     value, or useful context.

3. Choose the visual language.
   - Pick 2-3 layout rhythms before production, such as title/evidence,
     comparison, process, data focus, image-led, quote/implication, or appendix.
   - Use a restrained palette with one accent color, one neutral family, and
     clear hierarchy. Avoid making every slide the same color block.
   - Use real charts, diagrams, screenshots, or images when the audience needs
     proof. Do not substitute generic icons for missing evidence.
   - Keep titles short enough to scan in presenter view and on thumbnails.

4. Produce or edit with the official Presentations skill.
   - Use artifact-tool presentation JSX for new PPTX production.
   - For template following, duplicate/import the source deck and edit in place
     according to the official Presentations workflow.
   - Keep final deliverables in the output directory required by the active
     task or the Presentations skill.

5. Run the polish pass.
   - Check the contact sheet first: the deck should show chapter progression,
     not a repeated wall of same-looking slides.
   - Inspect readable previews for alignment, contrast, cropped media, chart
     labels, line breaks, footnotes, and slide-number consistency.
   - Replace vague headings with claims. Replace unsupported claims with
     sourced or narrower claims.
   - For dense slides, split content only if the audience needs to read it live.
     Otherwise move detail to appendix.

6. Deliver with a brief handoff.
   - State what was created or changed.
   - Mention the final PPTX path.
   - Mention any inputs that were missing, assumptions made, or QA that could
     not be run.

## Slide Quality Gates

Use these gates before considering a deck finished:

- Every slide has a clear job in the narrative.
- The title is a claim or useful label, not a vague topic.
- The proof object is visible within three seconds.
- The layout has one dominant focal point.
- Text can be read on a laptop screen without zooming.
- Charts show units, time period, labels, and source context where relevant.
- Images are high enough quality and are not decorative when evidence is needed.
- Similar slides use consistent spacing, type scale, and footer treatment.
- The contact sheet has visual rhythm across chapters.
- The final PPTX remains editable unless the user explicitly accepts flattened
  images.

## Defense Deck Defaults

For undergraduate, master, PhD, or project defense decks, default to this arc:

1. Problem and motivation.
2. Research question or project objective.
3. Method or system design.
4. Implementation or experiment setup.
5. Results with the strongest evidence first.
6. Contributions and limitations.
7. Conclusion and next work.
8. Backup appendix for details.

Keep defense decks calm and evidence-forward. Use diagrams for methods, tables
only for important comparisons, and screenshots only when they prove the system
works. Avoid overclaiming novelty.

## Critique Format

When asked to review a deck, lead with prioritized fixes:

- `P0`: factual, broken rendering, missing required content, unreadable slides.
- `P1`: story gaps, weak evidence, misleading charts, template inconsistency.
- `P2`: polish issues such as spacing, rhythm, title wording, media crops.

Include slide numbers when available and suggest concrete replacements rather
than generic advice.
