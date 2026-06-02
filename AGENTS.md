# AGENTS.md

## Goal

Keep `agent-review-map` a small, dependency-free Python CLI that routes coding-agent diffs to concrete review lanes, owners, questions, and handoff order.

## Constraints

- Prefer standard-library Python only.
- Keep lane rules deterministic and easy to inspect.
- Preserve stable JSON keys for downstream automation.
- Keep examples realistic but sanitized. Never commit secrets, tokens, private paths, virtualenvs, or generated package metadata.

## Verification

Run these before committing behavior changes:

```sh
make test
make lint
make build
make smoke
git diff --check
```

Use `repo-flightcheck` before public promotion:

```sh
node /Users/manuelsampedro/Documents/Codex/2026-05-21/repo-flightcheck/bin/repo-flightcheck.js . --check-remote --strict --threshold 80
```
