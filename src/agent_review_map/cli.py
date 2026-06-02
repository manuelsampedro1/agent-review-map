from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Iterable


@dataclass(frozen=True)
class FileChange:
    path: str
    additions: int = 0
    deletions: int = 0
    lanes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def total(self) -> int:
        return self.additions + self.deletions


@dataclass(frozen=True)
class LaneRule:
    lane: str
    owner: str
    patterns: tuple[str, ...]
    questions: tuple[str, ...]


DEFAULT_RULES: tuple[LaneRule, ...] = (
    LaneRule(
        lane="security",
        owner="security reviewer",
        patterns=("*auth*", "*secret*", "*token*", "*permission*", "*security*", ".env*", "*policy*"),
        questions=(
            "Does this change alter auth, permission, token, or secret handling?",
            "Has the diff been scanned for committed secrets and unsafe examples?",
        ),
    ),
    LaneRule(
        lane="data",
        owner="data/backend reviewer",
        patterns=("*migration*", "migrations/*", "*.sql", "*schema*", "*database*", "*db/*"),
        questions=(
            "Is there a rollback path for schema or persistence changes?",
            "Are data migrations idempotent and safe on production-like data?",
        ),
    ),
    LaneRule(
        lane="release",
        owner="release/ops reviewer",
        patterns=("*deploy*", "*release*", "*production*", "Dockerfile", "docker-compose*", ".github/workflows/*"),
        questions=(
            "Can this change affect deploy, packaging, or production behavior?",
            "Are rollout and rollback steps explicit before merge?",
        ),
    ),
    LaneRule(
        lane="automation",
        owner="automation/tooling reviewer",
        patterns=("scripts/*", "*.sh", "*.bash", "*.zsh", "Makefile", "justfile", ".github/workflows/*"),
        questions=(
            "Do script or workflow changes still match the documented runbook?",
            "Were shell scripts syntax-checked or exercised with representative inputs?",
        ),
    ),
    LaneRule(
        lane="agent-instructions",
        owner="agent workflow reviewer",
        patterns=("AGENTS.md", "*runbook*", "*prompt*", "templates/*", "*codex*", "*agent*"),
        questions=(
            "Does this change alter future agent behavior or task scope?",
            "Should DECISIONS.md or TODO.md capture the new operating rule?",
        ),
    ),
    LaneRule(
        lane="product-docs",
        owner="product/docs reviewer",
        patterns=("README.md", "docs/*", "*.md", "PRODUCT*", "ROADMAP*", "TODO.md"),
        questions=(
            "Do docs describe behavior that is actually implemented and verified?",
            "Could any public claim overstate what currently exists?",
        ),
    ),
    LaneRule(
        lane="tests",
        owner="test/quality reviewer",
        patterns=("tests/*", "test/*", "*_test.*", "test_*.py", "*.spec.*"),
        questions=(
            "Do the tests cover the behavior changed by this diff?",
            "Did any tests become weaker, broader, or more dependent on timing?",
        ),
    ),
    LaneRule(
        lane="application",
        owner="application reviewer",
        patterns=("src/*", "app/*", "lib/*", "*.py", "*.ts", "*.tsx", "*.js", "*.swift"),
        questions=(
            "Is the implementation path consistent with existing repo patterns?",
            "Is the changed behavior covered by a targeted verification command?",
        ),
    ),
)


def normalize_diff_path(raw_path: str) -> str:
    path = raw_path.strip()
    if path == "/dev/null":
        return path
    for prefix in ("a/", "b/"):
        if path.startswith(prefix):
            return path[len(prefix) :]
    return path


def path_matches(path: str, pattern: str) -> bool:
    lower_path = path.lower()
    lower_pattern = pattern.lower()
    if "/" not in lower_pattern and "*" not in lower_pattern:
        return PurePosixPath(lower_path).name == lower_pattern or lower_pattern in lower_path
    return fnmatch.fnmatch(lower_path, lower_pattern)


def lanes_for_path(path: str, rules: Iterable[LaneRule] = DEFAULT_RULES) -> tuple[str, ...]:
    lanes = [rule.lane for rule in rules if any(path_matches(path, pattern) for pattern in rule.patterns)]
    return tuple(dict.fromkeys(lanes or ["application"]))


def parse_unified_diff(text: str) -> list[FileChange]:
    changes: dict[str, dict[str, int]] = {}
    current_path: str | None = None

    for line in text.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            current_path = normalize_diff_path(parts[-1]) if len(parts) >= 4 else None
            if current_path and current_path != "/dev/null":
                changes.setdefault(current_path, {"additions": 0, "deletions": 0})
            continue

        if line.startswith("+++ "):
            path = normalize_diff_path(line[4:])
            if path != "/dev/null":
                current_path = path
                changes.setdefault(current_path, {"additions": 0, "deletions": 0})
            continue

        if line.startswith("--- "):
            path = normalize_diff_path(line[4:])
            if current_path is None and path != "/dev/null":
                current_path = path
                changes.setdefault(current_path, {"additions": 0, "deletions": 0})
            continue

        if current_path is None or current_path == "/dev/null":
            continue

        if line.startswith("+") and not line.startswith("+++"):
            changes[current_path]["additions"] += 1
        elif line.startswith("-") and not line.startswith("---"):
            changes[current_path]["deletions"] += 1

    return [
        FileChange(
            path=path,
            additions=counts["additions"],
            deletions=counts["deletions"],
            lanes=lanes_for_path(path),
        )
        for path, counts in sorted(changes.items())
    ]


def build_review_map(changes: Iterable[FileChange], rules: Iterable[LaneRule] = DEFAULT_RULES) -> dict[str, object]:
    files = list(changes)
    rule_map = {rule.lane: rule for rule in rules}
    lanes: dict[str, dict[str, object]] = {}

    for change in files:
        for lane in change.lanes:
            rule = rule_map.get(lane)
            lane_entry = lanes.setdefault(
                lane,
                {
                    "owner": rule.owner if rule else "application reviewer",
                    "files": [],
                    "additions": 0,
                    "deletions": 0,
                    "questions": list(rule.questions if rule else ()),
                },
            )
            lane_entry["files"].append(change.path)
            lane_entry["additions"] += change.additions
            lane_entry["deletions"] += change.deletions

    ordered_lanes = {
        lane: {
            **entry,
            "files": sorted(entry["files"]),
            "total": entry["additions"] + entry["deletions"],
        }
        for lane, entry in sorted(lanes.items())
    }

    return {
        "schema_version": "agent-review-map.v1",
        "summary": {
            "files": len(files),
            "additions": sum(change.additions for change in files),
            "deletions": sum(change.deletions for change in files),
            "review_lanes": len(ordered_lanes),
        },
        "files": [
            {
                "path": change.path,
                "additions": change.additions,
                "deletions": change.deletions,
                "total": change.total,
                "lanes": list(change.lanes),
            }
            for change in files
        ],
        "lanes": ordered_lanes,
        "handoff_order": rank_handoff_order(ordered_lanes),
    }


def rank_handoff_order(lanes: dict[str, dict[str, object]]) -> list[str]:
    priority = ["security", "data", "release", "automation", "agent-instructions", "tests", "application", "product-docs"]
    known = [lane for lane in priority if lane in lanes]
    unknown = [lane for lane in sorted(lanes) if lane not in known]
    return known + unknown


def render_markdown(review_map: dict[str, object]) -> str:
    summary = review_map["summary"]
    lines = [
        "# Agent Review Map",
        "",
        "## Summary",
        "",
        f"- Files: {summary['files']}",
        f"- Additions: {summary['additions']}",
        f"- Deletions: {summary['deletions']}",
        f"- Review lanes: {summary['review_lanes']}",
        "",
        "## Handoff Order",
        "",
    ]
    lines.extend(f"- {lane}" for lane in review_map["handoff_order"])
    lines.extend(["", "## Review Lanes", ""])

    for lane in review_map["handoff_order"]:
        entry = review_map["lanes"][lane]
        lines.extend(
            [
                f"### {lane}",
                "",
                f"- Owner: {entry['owner']}",
                f"- Files: {len(entry['files'])}",
                f"- Changed lines: {entry['total']}",
                "",
                "Files:",
            ]
        )
        lines.extend(f"- `{path}`" for path in entry["files"])
        lines.extend(["", "Questions:"])
        lines.extend(f"- {question}" for question in entry["questions"])
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def read_diff(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Map a coding-agent diff into review lanes.")
    parser.add_argument("diff", help="Unified diff path, or '-' for stdin.")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown", help="Output format.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    review_map = build_review_map(parse_unified_diff(read_diff(args.diff)))

    if args.format == "json":
        print(json.dumps(review_map, indent=2, sort_keys=True))
    else:
        print(render_markdown(review_map), end="")

    return 0
