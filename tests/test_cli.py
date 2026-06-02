import io
import json
import unittest
from contextlib import redirect_stdout

from agent_review_map.cli import build_review_map, lanes_for_path, main, parse_unified_diff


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


class ReviewMapTests(unittest.TestCase):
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

    def test_cli_json_output(self):
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(["examples/mixed.diff", "--format", "json"])

        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["schema_version"], "agent-review-map.v1")
        self.assertIn("handoff_order", payload)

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
