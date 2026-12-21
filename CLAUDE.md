# History Channel Manager

Read MASTER_PROMPT.md before changing anything; it is the spec, the monetization rules and the milestone plan.

- Python package in `src/hcm`, CLI entry `hcm` (Typer). Tests: `pytest -q`.
- Everything must run with free tools: no stage may require a paid key. Paid services are optional upgrades.
- Publishing stays dry-run by default and behind the review gate (`hcm review --approve`).
- Skills for the content workflow are in `.claude/skills/`.
