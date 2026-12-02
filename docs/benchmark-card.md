# Benchmark card: Long Context — Literature Intelligence Observatory

## Status

This is the proposed benchmark specification, not a released question set. There are currently zero approved questions, zero scored model runs, and no leaderboard.

## Intended use

Evaluate evidence-grounded retrieval and reasoning over long literary narratives: single fact retrieval, character and alias tracking, cross-chapter reasoning, relationship and object tracking, event sequencing, long-range callbacks, evidence synthesis, exact quotation, contradiction detection, and abstention.

## Construction safeguards

Questions should be generated under a protocol established on training books. Test questions are built only for the frozen suite and are excluded from prompt, retrieval, threshold, and judge tuning. Every item must retain answerability, acceptable answers, required and alternate evidence, source offsets, split, construction metadata, validation results, reviewer decisions, and release ID. Machine-generated candidates remain provisional until human review.

## Reporting

Report results by task and distance dimensions, include missing or failed items, and identify dataset revision, benchmark release, scoring version, model, context assembly, and filters. Distinguish fixture smoke runs, imported records, and measured model execution. Do not treat subjective interpretation as uniquely answerable without an explicit rubric.
