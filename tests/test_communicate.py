"""Unit and integration tests for Communicate Bridge."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from app.context_collector import collect_selected_files, scan_project
from app.prompt_compiler import (
    PLAN_END_MARKER,
    PLAN_START_MARKER,
    WORKFLOW_MODES,
    compile_antigravity_brief,
    compile_gemini_plan_prompt,
    extract_execution_plan,
)
from app.server import CommunicateHandler
from app.storage import SessionStorage


class ContextCollectorTests(unittest.TestCase):
    def test_scan_and_collect_filters_ignored_and_binary_and_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "main.py").write_text("print('hello')\n", encoding="utf-8")
            (root / "node_modules" / "pkg").mkdir(parents=True)
            (root / "node_modules" / "pkg" / "index.js").write_text("ignored\n", encoding="utf-8")
            (root / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")

            scanned = scan_project(str(root))
            rels = [f["rel_path"] for f in scanned["files"]]
            self.assertEqual(rels, ["src/main.py"])

            collected = collect_selected_files(
                str(root),
                ["src/main.py", "../outside.txt", "image.png"],
            )
            self.assertEqual(collected["included_files"], ["src/main.py"])
            self.assertEqual(len(collected["skipped_files"]), 2)
            self.assertIn("print('hello')", collected["context_markdown"])


class PromptCompilerTests(unittest.TestCase):
    def test_all_five_modes_compile(self) -> None:
        for mode in WORKFLOW_MODES:
            res = compile_gemini_plan_prompt(
                mode=mode,
                user_task="Phân tích và đề xuất phương án.",
                project_tree="demo/\n  app.py",
                context_markdown="### File: `app.py`\n```python\nx = 1\n```",
            )
            self.assertIn(PLAN_START_MARKER, res["prompt"])
            self.assertIn(PLAN_END_MARKER, res["prompt"])
            self.assertIn("app.py", res["prompt"])

    def test_bundle_mode_references_attachment(self) -> None:
        res = compile_gemini_plan_prompt(
            mode="long_doc",
            user_task="Đọc spec này",
            context_markdown="very long content",
            use_bundle_file=True,
        )
        self.assertIn("GEMINI_CONTEXT.md", res["prompt"])
        self.assertNotIn("very long content", res["prompt"])

    def test_extract_and_compile_stage2_writes_plan_file(self) -> None:
        gemini_reply = (
            "Đây là phần giải thích dài...\n\n"
            "```markdown\n"
            f"{PLAN_START_MARKER}\n"
            "## Mục tiêu thực thi\nSửa lỗi timeout.\n"
            "## Phạm vi file cần tác động\n- `src/api.py`: tăng timeout\n"
            f"{PLAN_END_MARKER}\n"
            "```\n"
        )
        plan_text, used_markers = extract_execution_plan(gemini_reply)
        self.assertTrue(used_markers)
        self.assertIn("Sửa lỗi timeout.", plan_text)
        self.assertNotIn("giải thích dài", plan_text)

        with tempfile.TemporaryDirectory() as tmp:
            brief = compile_antigravity_brief(
                gemini_output=gemini_reply,
                project_path=tmp,
                execution_style="strict",
                save_to_project=True,
            )
            self.assertTrue(brief["used_structured_markers"])
            self.assertTrue(Path(brief["saved_plan_path"]).is_file())
            self.assertTrue(brief["antigravity_prompt"].startswith("@.communicate/EXECUTION_PLAN.md"))


class StorageAndServerTests(unittest.TestCase):
    def test_storage_crud_and_safe_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStorage(Path(tmp))
            saved = store.save_session({"title": "Bug fix", "mode": "debug_log"})
            self.assertEqual(len(store.list_sessions()), 1)
            loaded = store.get_session(saved["id"])
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["title"], "Bug fix")
            self.assertTrue(store.delete_session(saved["id"]))
            self.assertEqual(len(store.list_sessions()), 0)

            with self.assertRaises(ValueError):
                store.get_session("../secret")

    def test_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_hist, tempfile.TemporaryDirectory() as tmp_proj:
            (Path(tmp_proj) / "hello.py").write_text("def hi():\n    return 1\n", encoding="utf-8")

            class TestHandler(CommunicateHandler):
                storage = SessionStorage(Path(tmp_hist))

            server = ThreadingHTTPServer(("127.0.0.1", 0), TestHandler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(f"{base}/api/health") as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health["ok"])
                self.assertEqual(len(health["modes"]), 5)

                with urllib.request.urlopen(f"{base}/") as resp:
                    html = resp.read().decode("utf-8")
                self.assertIn("Communicate Bridge", html)

                for asset in ("styles.css", "app.js"):
                    with urllib.request.urlopen(f"{base}/static/{asset}") as resp:
                        self.assertEqual(resp.status, 200)

                req_bundle = urllib.request.Request(
                    f"{base}/api/compile-stage1",
                    data=json.dumps(
                        {
                            "project_path": tmp_proj,
                            "mode": "long_doc",
                            "user_task": "Đọc tài liệu này",
                            "extra_notes": "Nội dung tài liệu rất dài...",
                            "save_bundle_file": True,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_bundle) as resp:
                    sb = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(sb["ok"])
                self.assertTrue(Path(sb["bundle_path"]).is_file())
                self.assertIn("GEMINI_CONTEXT.md", sb["prompt"])

                req1 = urllib.request.Request(
                    f"{base}/api/compile-stage1",
                    data=json.dumps(
                        {
                            "project_path": tmp_proj,
                            "mode": "explain",
                            "user_task": "Giải thích hàm hi",
                            "selected_files": ["hello.py"],
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req1) as resp:
                    s1 = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(s1["ok"])
                self.assertIn("def hi():", s1["prompt"])

                req2 = urllib.request.Request(
                    f"{base}/api/compile-stage2",
                    data=json.dumps(
                        {
                            "project_path": tmp_proj,
                            "gemini_output": f"{PLAN_START_MARKER}\n1. Đổi return 1 -> 2\n{PLAN_END_MARKER}",
                            "user_task": "Sửa hello.py",
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req2) as resp:
                    s2 = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(s2["ok"])
                self.assertTrue(Path(tmp_proj, ".communicate", "EXECUTION_PLAN.md").is_file())

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/static/../../app/server.py")
                self.assertIn(ctx.exception.code, (403, 404))
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
