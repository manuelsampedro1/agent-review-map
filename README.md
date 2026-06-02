# Agent Review Map

Map coding-agent diffs into review lanes, owners, and reviewer questions.

Agents can leave reviewers with one flat diff and a polished closeout. `agent-review-map` turns the diff into a handoff map: which lanes are touched, who should review each lane, which files belong there, and what questions need an answer before merge.

## What It Checks

- Changed files, additions, deletions, and total changed lines.
- Review lanes such as security, data, release, automation, agent instructions, product/docs, tests, and application code.
- Suggested reviewer owner per lane.
- Handoff order that puts high-risk review before general implementation review.
- Lane-specific questions for the reviewer.

The tool is dependency-free and local-first. It does not call GitHub, infer private team ownership, or pretend to replace code review.

## Install

```sh
python -m pip install --upgrade pip
python -m pip install -e .
```

Or run without installing:

```sh
PYTHONPATH=src python -m agent_review_map examples/mixed.diff
```

## Usage

```sh
git diff -- . | agent-review-map -
agent-review-map examples/mixed.diff
agent-review-map examples/mixed.diff --format json
```

## Example Output

```md
# Agent Review Map

## Summary

- Files: 4
- Additions: 8
- Deletions: 2
- Review lanes: 6

## Handoff Order

- security
- release
- automation
- tests
- application
- product-docs
```

## Review Lanes

- `security`: auth, token, permission, secret, security, policy, and env-like paths.
- `data`: migrations, SQL, schema, database, and persistence paths.
- `release`: deploy, production, release, Docker, and GitHub workflow paths.
- `automation`: scripts, shell files, Makefiles, justfiles, and workflows.
- `agent-instructions`: AGENTS.md, runbooks, prompts, templates, and agent workflow files.
- `product-docs`: README, docs, product, roadmap, and TODO files.
- `tests`: test directories and test/spec files.
- `application`: source/app/lib files and common implementation extensions.

## Development

```sh
PYTHONPATH=src python -m unittest discover -s tests
PYTHONPATH=src python -m agent_review_map examples/mixed.diff --format json
```

## Fit With The Agent Workflow Stack

- `agent-diff-budget`: block diffs that are too broad for review.
- `agent-change-risk`: classify which gates the change needs.
- `agent-review-map`: route the diff to the right review lanes and questions.
- `agent-proof-packet`: package the final evidence for reviewers.
