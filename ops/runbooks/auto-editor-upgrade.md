# Runbook: auto-editor Upgrade Procedure

## Why this exists
auto-editor governs the trim quality of every recording. A behaviour change in `auto-editor` silently changes the output — bad for healthcare content (§9.3).

## Procedure
1. Branch: `feat/auto-editor-bump-X.Y.Z`.
2. Pin new version in `pyproject.toml` and regenerate `requirements.lock`.
3. Run regression suite: `tests/fixtures/recordings/` contains 12 fixtures of varying length, audio quality, and language (incl. Arabic).
4. For each fixture, the suite emits `input_duration / output_duration / trim_ratio` before and after.
5. Threshold: no fixture's trim_ratio may change by more than ±0.05 absolute.
6. If any fixture exceeds threshold: triage with Krishna. Possibly add a pinned argument override; do NOT roll forward silently.
7. Open PR with the before/after table in the description.
8. PR requires Krishna's review (per CLAUDE.md §14).

## Rollback
Pin previous version, push to ECR, redeploy.
