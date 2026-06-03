import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from agent_review_map.cli import audit_proof_packet, build_review_map, lanes_for_path, main, parse_unified_diff


SAMPLE_DIFF = """diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml
index 1111111..2222222 100644
--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
@@ -1,2 +1,4 @@
 name: CI
-run: old
+run: new
+permissions: read-all
diff --git a/src/auth/token_store.py b/src/auth/token_store.py
index 3333333..4444444 100644
--- a/src/auth/token_store.py
+++ b/src/auth/token_store.py
@@ -1,2 +1,4 @@
 def save(token):
-    pass
+    assert token
+    return token
diff --git a/tests/test_token_store.py b/tests/test_token_store.py
new file mode 100644
--- /dev/null
+++ b/tests/test_token_store.py
@@ -0,0 +1,3 @@
+def test_save():
+    assert True
+    assert True
diff --git a/README.md b/README.md
index 5555555..6666666 100644
--- a/README.md
+++ b/README.md
@@ -1 +1,2 @@
 old
+new claim
"""


SAMPLE_CHANGED_FILES = [".github/workflows/ci.yml", "README.md", "src/auth/token_store.py", "tests/test_token_store.py"]


class ReviewMapTests(unittest.TestCase):
    def run_main_output(self, args):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = main(args)
        return code, stdout.getvalue()

    def write_proof_packet(self, root, *, changed_files=None, verdict="complete", checks=None, missing_evidence=None):
        payload = {
            "schema_version": "agent-proof-packet.v1",
            "title": "Review-map evidence",
            "verdict": verdict,
            "changed_files": [{"path": path} for path in (changed_files or SAMPLE_CHANGED_FILES)],
            "checks": checks or [{"name": "make test", "status": "pass", "detail": "unit suite passed"}],
            "missing_evidence": missing_evidence or [],
            "open_questions": [],
        }
        path = Path(root) / "proof-packet.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_lanes_for_path_detects_security_and_application(self):
        lanes = lanes_for_path("src/auth/token_store.py")

        self.assertIn("security", lanes)
        self.assertIn("application", lanes)

    def test_parse_unified_diff_counts_files_and_lanes(self):
        files = parse_unified_diff(SAMPLE_DIFF)

        self.assertEqual(len(files), 4)
        self.assertEqual(files[0].path, ".github/workflows/ci.yml")
        self.assertIn("release", files[0].lanes)
        self.assertIn("automation", files[0].lanes)

    def test_build_review_map_groups_by_lane(self):
        review_map = build_review_map(parse_unified_diff(SAMPLE_DIFF))

        self.assertEqual(review_map["summary"]["files"], 4)
        self.assertIn("security", review_map["lanes"])
        self.assertIn("tests", review_map["lanes"])
        self.assertIn("product-docs", review_map["lanes"])
        self.assertEqual(review_map["handoff_order"][0], "security")
        self.assertEqual(review_map["proof_packets"], [])

    def test_cli_json_output(self):
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(["examples/mixed.diff", "--format", "json"])

        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["schema_version"], "agent-review-map.v1")
        self.assertIn("handoff_order", payload)

    def test_proof_packet_marks_lane_evidence_without_removing_lanes(self):
        with tempfile.TemporaryDirectory() as tmp:
            proof_path = self.write_proof_packet(tmp)
            proof = audit_proof_packet(str(proof_path), SAMPLE_CHANGED_FILES)
            review_map = build_review_map(parse_unified_diff(SAMPLE_DIFF), proof_packets=[proof])

        self.assertEqual(proof["status"], "pass")
        self.assertIn("security", review_map["lanes"])
        self.assertIn("release", review_map["lanes"])
        self.assertIn("product-docs", review_map["lanes"])
        security_evidence = review_map["lanes"]["security"]["proof_packet_evidence"]
        self.assertEqual(security_evidence[0]["path"], str(proof_path))
        self.assertIn("src/auth/token_store.py", security_evidence[0]["files"])
        self.assertIn("make test - unit suite passed", security_evidence[0]["passing_checks"])

    def test_incomplete_proof_packet_fails_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diff_path = root / "mixed.diff"
            diff_path.write_text(SAMPLE_DIFF, encoding="utf-8")
            proof_path = self.write_proof_packet(root, verdict="incomplete", missing_evidence=["review run URL"])

            code, output = self.run_main_output([str(diff_path), "--proof-packet", str(proof_path), "--format", "json"])

        payload = json.loads(output)
        self.assertEqual(code, 1)
        self.assertEqual(payload["proof_packets"][0]["status"], "fail")
        self.assertTrue(any(issue["code"] == "proof-packet-incomplete" for issue in payload["proof_packets"][0]["issues"]))

    def test_proof_packet_must_match_diff_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diff_path = root / "mixed.diff"
            diff_path.write_text(SAMPLE_DIFF, encoding="utf-8")
            proof_path = self.write_proof_packet(root, changed_files=["src/auth/token_store.py"])

            code, output = self.run_main_output([str(diff_path), "--proof-packet", str(proof_path), "--format", "json"])

        payload = json.loads(output)
        self.assertEqual(code, 1)
        self.assertTrue(any(issue["code"] == "proof-packet-diff-mismatch" for issue in payload["proof_packets"][0]["issues"]))

    def test_cli_markdown_output_names_review_lanes(self):
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(["examples/mixed.diff"])

        self.assertEqual(code, 0)
        output = stdout.getvalue()
        self.assertIn("# Agent Review Map", output)
        self.assertIn("## Review Lanes", output)
        self.assertIn("### security", output)


if __name__ == "__main__":
    unittest.main()
