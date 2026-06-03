from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Iterable

PASS_CHECK_STATUSES = {"pass", "passed", "success", "ok"}
FAIL_CHECK_STATUSES = {"fail", "failed", "failure", "error", "blocked"}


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


def proof_issue(severity: str, code: str, message: str, evidence: str) -> dict[str, str]:
    return {
        "severity": severity,
        "code": code,
        "message": message,
        "evidence": evidence[:220],
    }


def proof_packet_failure(path: str, code: str, message: str, evidence: str) -> dict[str, object]:
    return {
        "path": path,
        "status": "fail",
        "verdict": "",
        "changed_files": [],
        "passing_checks": [],
        "issues": [proof_issue("high", code, message, evidence)],
    }


def audit_proof_packet(path: str, diff_paths: Iterable[str]) -> dict[str, object]:
    issues: list[dict[str, str]] = []
    packet_files: list[str] = []
    passing_checks: list[str] = []
    check_statuses: list[str] = []

    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except OSError as exc:
        return proof_packet_failure(path, "proof-packet-unreadable", f"Proof packet could not be read: {exc}", path)
    except json.JSONDecodeError as exc:
        return proof_packet_failure(path, "proof-packet-invalid-json", f"Proof packet is not valid JSON: {exc}", path)

    if not isinstance(payload, dict):
        return proof_packet_failure(path, "proof-packet-invalid-shape", "Proof packet must be a JSON object.", path)

    if payload.get("schema_version") != "agent-proof-packet.v1":
        issues.append(proof_issue("high", "proof-packet-wrong-schema", "Proof packet schema_version is not agent-proof-packet.v1.", path))

    verdict = str(payload.get("verdict", "")).strip()
    if verdict != "complete":
        issues.append(proof_issue("high", "proof-packet-incomplete", f"Proof packet verdict is {verdict or 'missing'}, not complete.", path))

    raw_changed_files = payload.get("changed_files")
    if not isinstance(raw_changed_files, list) or not raw_changed_files:
        issues.append(proof_issue("high", "proof-packet-missing-changed-files", "Proof packet has no changed-file evidence.", path))
    else:
        for item in raw_changed_files:
            if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip():
                packet_files.append(normalize_diff_path(item["path"]))
            else:
                issues.append(proof_issue("high", "proof-packet-invalid-changed-file", "Proof packet contains an invalid changed_files entry.", path))

    raw_checks = payload.get("checks")
    if not isinstance(raw_checks, list) or not raw_checks:
        issues.append(proof_issue("high", "proof-packet-missing-checks", "Proof packet has no checks.", path))
    else:
        for item in raw_checks:
            if not isinstance(item, dict):
                issues.append(proof_issue("high", "proof-packet-invalid-check", "Proof packet contains an invalid check entry.", path))
                continue
            name = str(item.get("name", "")).strip()
            status = str(item.get("status", "")).strip().lower()
            detail = str(item.get("detail", "")).strip()
            if not name or not status:
                issues.append(proof_issue("high", "proof-packet-invalid-check", "Proof packet contains a nameless or statusless check.", path))
                continue
            check_statuses.append(status)
            if status in PASS_CHECK_STATUSES:
                passing_checks.append(name + (f" - {detail}" if detail else ""))
            elif status not in FAIL_CHECK_STATUSES:
                issues.append(proof_issue("medium", "proof-packet-unknown-check-status", f"Proof packet check `{name}` uses an unrecognized status.", status))

    if any(status in FAIL_CHECK_STATUSES for status in check_statuses):
        issues.append(proof_issue("high", "proof-packet-failing-checks", "Proof packet includes failing checks.", path))
    if not any(status in PASS_CHECK_STATUSES for status in check_statuses):
        issues.append(proof_issue("high", "proof-packet-no-passing-checks", "Proof packet has no passing checks.", path))

    missing_evidence = payload.get("missing_evidence")
    if isinstance(missing_evidence, list) and missing_evidence:
        issues.append(proof_issue("high", "proof-packet-missing-evidence", "Proof packet still has missing evidence.", ", ".join(str(item) for item in missing_evidence[:5])))
    elif missing_evidence is not None and not isinstance(missing_evidence, list):
        issues.append(proof_issue("high", "proof-packet-invalid-missing-evidence", "Proof packet missing_evidence must be a list when present.", path))

    open_questions = payload.get("open_questions")
    if isinstance(open_questions, list) and open_questions:
        issues.append(proof_issue("medium", "proof-packet-open-questions", "Proof packet still has open questions.", ", ".join(str(item) for item in open_questions[:5])))
    elif open_questions is not None and not isinstance(open_questions, list):
        issues.append(proof_issue("medium", "proof-packet-invalid-open-questions", "Proof packet open_questions should be a list when present.", path))

    diff_file_set = {normalize_diff_path(diff_path) for diff_path in diff_paths}
    packet_file_set = set(packet_files)
    if diff_file_set and packet_file_set and diff_file_set != packet_file_set:
        issues.append(
            proof_issue(
                "high",
                "proof-packet-diff-mismatch",
                "Proof packet changed files do not match the provided diff.",
                f"diff={sorted(diff_file_set)} packet={sorted(packet_file_set)}",
            )
        )

    status = "fail" if any(issue["severity"] == "high" for issue in issues) else "pass"
    return {
        "path": path,
        "status": status,
        "verdict": verdict,
        "changed_files": packet_files,
        "passing_checks": passing_checks,
        "issues": issues,
    }


def build_review_map(changes: Iterable[FileChange], rules: Iterable[LaneRule] = DEFAULT_RULES, proof_packets: Iterable[dict[str, object]] = ()) -> dict[str, object]:
    files = list(changes)
    packet_list = list(proof_packets)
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
                    "proof_packet_evidence": [],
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
    attach_proof_packet_evidence(ordered_lanes, packet_list)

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
        "proof_packets": packet_list,
    }


def attach_proof_packet_evidence(lanes: dict[str, dict[str, object]], proof_packets: Iterable[dict[str, object]]) -> None:
    for packet in proof_packets:
        if packet.get("status") != "pass":
            continue
        packet_path = str(packet.get("path", ""))
        packet_files = {str(path) for path in packet.get("changed_files", [])}
        passing_checks = [str(check) for check in packet.get("passing_checks", [])]
        for entry in lanes.values():
            lane_files = {str(path) for path in entry["files"]}
            matched_files = sorted(lane_files & packet_files)
            if not matched_files:
                continue
            entry["proof_packet_evidence"].append(
                {
                    "path": packet_path,
                    "files": matched_files,
                    "passing_checks": passing_checks,
                }
            )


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
        if entry["proof_packet_evidence"]:
            lines.extend(["", "Proof-packet evidence:"])
            for evidence in entry["proof_packet_evidence"]:
                checks = ", ".join(evidence["passing_checks"]) if evidence["passing_checks"] else "none"
                files = ", ".join(f"`{path}`" for path in evidence["files"])
                lines.append(f"- `{evidence['path']}` checks: {checks}; files: {files}")
        lines.extend(["", "Questions:"])
        lines.extend(f"- {question}" for question in entry["questions"])
        lines.append("")

    if review_map["proof_packets"]:
        lines.extend(["## Proof Packets", ""])
        for packet in review_map["proof_packets"]:
            checks = ", ".join(packet["passing_checks"]) if packet["passing_checks"] else "none"
            lines.append(f"- `{packet['path']}` status: {packet['status']}; verdict: {packet['verdict'] or 'unknown'}; passing checks: {checks}")
            for issue in packet["issues"]:
                lines.append(f"- [{issue['severity']}] {issue['code']}: {issue['message']} Evidence: `{issue['evidence']}`")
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
    parser.add_argument("--proof-packet", action="append", default=[], help="Optional agent-proof-packet.v1 JSON evidence to verify against the diff.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    changes = parse_unified_diff(read_diff(args.diff))
    proof_packets = [audit_proof_packet(path, [change.path for change in changes]) for path in args.proof_packet]
    review_map = build_review_map(changes, proof_packets=proof_packets)

    if args.format == "json":
        print(json.dumps(review_map, indent=2, sort_keys=True))
    else:
        print(render_markdown(review_map), end="")

    has_blocking_packet = any(packet["status"] == "fail" for packet in proof_packets)
    return 1 if has_blocking_packet else 0
