# research-notes

Raw output of the multi-agent research run of 11 September 2026 that produced `../AI-Task-Optimisation-Research.md`. These files are agent output, not reviewed prose: they contain UNVERIFIED tags, search logs and lens-specific caveats. Use them to trace a claim to its source.

| File | What it is |
|---|---|
| `sweep-*.md` (9 files) | One file per research lens: executive findings, technique entries, what was not found, search log, citation table |
| `master-mappings.md` | The merge of all lenses: 158 mappings (M001 to M158) and 285 citations (C001 to C285) |
| `joined-mappings.md` | Every mapping with its two adversarial verdicts (structural soundness; actionability) and revised statement |
| `citations-joined.md` | Every citation with its verification verdict and canonical URL |
| `merged.json`, `verdicts-citations.json`, `verdicts-refutations.json` | The same data as machine-readable JSON |

Nine mappings (M121 to M128, M142) received no adversarial verdict because the run hit a rate limit; they were reviewed by hand in the synthesis. The final consolidation step of the run also failed on the limit; the research document is that consolidation, done by hand.
