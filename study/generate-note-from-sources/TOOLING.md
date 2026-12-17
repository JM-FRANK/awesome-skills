# Tool Evaluation

Read this file only after repeated material-processing work, observed processing risk, or an explicit request for additional deterministic tooling. Return to [SKILL.md](SKILL.md) afterward.

The schema v3 validator, style tool, title tool, source-view tool, and required path, naming, time, frontmatter, hash, and atomic-write helpers are mandated control-layer infrastructure. Implement and maintain them directly; do not run a candidate evaluation first. Source views remain technical readability caches and never decide source priority or content semantics.

Keep the sibling workflow link: content rules, subject style evolution, and note-type decisions belong to [evolve-note-workflow](../evolve-note-workflow/SKILL.md), not this file.

## Evaluate A Later Candidate

Store evidence under `<subject>/.workflow-runs/<run-id>/tool-evaluation/<candidate-id>/`. Freeze the safe baseline, then run baseline and candidate with identical admitted sources, parameters, and checks. Compare coverage, ordering, source identity, native-locator accuracy, repeatability, malformed-input behavior, runtime/correction effort when useful, and writes outside the candidate output path.

Promote only reusable code that demonstrably reduces repeated work or material-processing risk without weakening safety or evidence accuracy. Keep failed candidates inactive.

## Gates

- Use identical sources, parameters, and checks.
- Reconcile source identities and native locators.
- Retain evaluation inputs, outputs, logs, checks, and decision under the current run.
- Never let this process decide note content, transformation semantics, subject style, or note type.
