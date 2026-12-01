"""Unit and HTTP integration tests for Communicate Bridge (Zero-Discovery Architecture)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from app.code_indexer import estimate_tokens, extract_file_outline, format_line_numbered
from app.context_collector import collect_context_bundle, collect_selected_files, scan_project
from app.prompt_compiler import (
    PLAN_END_MARKER,
    PLAN_START_MARKER,
    WORKFLOW_MODES,
    compile_antigravity_brief,
    compile_antigravity_handoff,
    compile_gemini_plan_prompt,
    extract_execution_plan,
)
from app.server import CommunicateHandler
from app.storage import SessionStorage
from app.verifier import collect_git_delta, run_verify_command


class CodeIndexerTests(unittest.TestCase):
    def test_estimate_tokens_and_line_numbering(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("hi"), 1)
        self.assertEqual(estimate_tokens("a" * 40), 10)

        numbered = format_line_numbered("alpha\nbeta\ngamma", max_lines=2)
        self.assertIn("L0001: alpha", numbered)
        self.assertIn("L0002: beta", numbered)
        self.assertIn("truncated after 2/3 lines", numbered)

    def test_python_ast_and_syntax_fallback_and_js_html_outlines(self) -> None:
        py_src = (
            "class Greeter:\n"
            "    def say_hi(self):\n"
            "        return 'hi'\n\n"
            "async def fetch_data():\n"
            "    return 1\n"
        )
        py_outline = extract_file_outline(Path("sample.py"), py_src)
        names = [item["name"] for item in py_outline]
        self.assertIn("Greeter", names)
        self.assertIn("Greeter.say_hi", names)
        self.assertIn("fetch_data", names)

        broken_py = "def ok_before():\n    pass\n\ndef broken(:\n"
        fallback = extract_file_outline(Path("broken.py"), broken_py)
        self.assertEqual([item["name"] for item in fallback], ["ok_before", "broken"])

        js_src = "export function initApp() {}\nconst handleClick = () => {};\napp.get('/api/ping', fn);\n"
        js_names = [item["name"] for item in extract_file_outline(Path("app.js"), js_src)]
        self.assertIn("initApp", js_names)
        self.assertIn("handleClick", js_names)
        self.assertIn("GET /api/ping", js_names)

        html_src = "<section id='hero-panel'><button id=\"btn-go\">Go</button></section>"
        html_names = [item["name"] for item in extract_file_outline(Path("index.html"), html_src)]
        self.assertTrue(any("#hero-panel" in n for n in html_names))
        self.assertTrue(any("#btn-go" in n for n in html_names))


class VerifierTests(unittest.TestCase):
    def test_run_verify_command_success_timeout_and_truncation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ok_res = run_verify_command(tmp, f'"{sys.executable}" -c "print(\'verified\')"')
            self.assertTrue(ok_res["ok"])
            self.assertEqual(ok_res["returncode"], 0)
            self.assertIn("verified", ok_res["stdout"])

            long_res = run_verify_command(
                tmp,
                f'"{sys.executable}" -c "print(\'x\' * 500)"',
                max_output_chars=80,
            )
            self.assertTrue(long_res["truncated"])
            self.assertIn("[truncated]", long_res["stdout"])

            timeout_res = run_verify_command(
                tmp,
                f'"{sys.executable}" -c "import time; time.sleep(3)"',
                timeout_sec=1,
            )
            self.assertFalse(timeout_res["ok"])
            self.assertEqual(timeout_res["returncode"], -1)
            self.assertTrue(timeout_res.get("timed_out"))
            self.assertIn("timed out", timeout_res["stderr"])

    def test_collect_git_delta_non_git_and_real_git_repo(self) -> None:
        with tempfile.TemporaryDirectory() as non_git:
            res = collect_git_delta(non_git)
            self.assertFalse(res["is_git_repo"])
            self.assertEqual(res["changed_files"], [])

        with tempfile.TemporaryDirectory() as git_dir:
            root = Path(git_dir)
            subprocess.run(["git", "init"], cwd=git_dir, capture_output=True, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=git_dir, capture_output=True, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=git_dir, capture_output=True, check=True)
            target = root / "demo.py"
            target.write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "demo.py"], cwd=git_dir, capture_output=True, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=git_dir, capture_output=True, check=True)
            target.write_text("x = 2\n", encoding="utf-8")

            delta = collect_git_delta(root)
            self.assertTrue(delta["is_git_repo"])
            self.assertIn("demo.py", delta["changed_files"])
            self.assertIn("+x = 2", delta["diff_excerpt"])


class ContextCollectorTests(unittest.TestCase):
    def test_scan_gitignore_and_token_budget_trimming(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("*.log\nsecret_dir/\n", encoding="utf-8")
            (root / "secret_dir").mkdir()
            (root / "secret_dir" / "token.txt").write_text("secret\n", encoding="utf-8")
            (root / "debug.log").write_text("ignored log\n", encoding="utf-8")
            (root / ".godot").mkdir()
            (root / ".godot" / "cache.txt").write_text("ignored\n", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "main.py").write_text("def run_app():\n    return 1\n", encoding="utf-8")
            (root / "src" / "helper.py").write_text("def help_one():\n    return 2\n" * 60, encoding="utf-8")
            (root / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")

            scanned = scan_project(str(root))
            rels = [f["rel_path"] for f in scanned["files"]]
            self.assertIn("src/main.py", rels)
            self.assertIn("src/helper.py", rels)
            self.assertNotIn("debug.log", rels)
            self.assertNotIn("secret_dir/token.txt", rels)
            self.assertNotIn(".godot/cache.txt", rels)

            collected = collect_selected_files(str(root), ["src/main.py", "../outside.txt", "image.png"])
            self.assertEqual(collected["included_files"], ["src/main.py"])
            self.assertIn("L0001: def run_app():", collected["context_markdown"])
            self.assertEqual(len(collected["skipped_files"]), 2)

            smart = collect_context_bundle(
                str(root),
                context_mode="smart",
                selected_files=["src/main.py"],
                max_tokens=16000,
            )
            self.assertIn("run_app", smart["outline_markdown"])
            self.assertIn("L0001: def run_app():", smart["files_markdown"])

            tight = collect_context_bundle(
                str(root),
                context_mode="smart",
                selected_files=["src/main.py"],
                max_tokens=50,
            )
            self.assertTrue(len(tight["warnings"]) >= 1)


class PromptCompilerTests(unittest.TestCase):
    def test_all_five_modes_compile_with_outline_and_verify(self) -> None:
        for mode in WORKFLOW_MODES:
            res = compile_gemini_plan_prompt(
                mode=mode,
                user_task="Phân tích và đề xuất phương án.",
                project_tree="demo/\n  app.py",
                outline_markdown="### `app.py`\n- `L1` `function` `x`",
                context_markdown="### File: `app.py`\n```python\nL0001: x = 1\n```",
                verify_output_markdown="Command failed",
            )
            self.assertIn(PLAN_START_MARKER, res["prompt"])
            self.assertIn(PLAN_END_MARKER, res["prompt"])
            self.assertIn("L0001: x = 1", res["prompt"])
            self.assertIn("Command failed", res["prompt"])

    def test_extract_plan_fenced_unfenced_nested_missing_and_handoff(self) -> None:
        fenced_reply = (
            "Phân tích dài...\n"
            "```markdown\n"
            f"{PLAN_START_MARKER}\n"
            "## Mục tiêu thực thi\nSửa lỗi timeout.\n"
            "## Phạm vi file cần tác động\n- `src/api.py`: sửa `fetch()` tại `L0010`\n"
            "## Các bước triển khai cụ thể\n1. Cài đặt hàm parse giữa `=== ANTIGRAVITY EXECUTION PLAN ===` và `=== END EXECUTION PLAN ===`.\n"
            "## Lệnh kiểm tra / Verify sau khi sửa\n- `pytest -v tests/test_communicate.py`\n"
            f"{PLAN_END_MARKER}\n"
            "```\n"
        )
        parsed = extract_execution_plan(fenced_reply)
        self.assertTrue(parsed["found"])
        self.assertEqual(parsed["missing_sections"], [])
        self.assertEqual(parsed["suggested_verify_cmd"], "pytest -v tests/test_communicate.py")
        self.assertIn("Sửa lỗi timeout.", parsed["plan_text"])
        self.assertIn("Lệnh kiểm tra / Verify", parsed["plan_text"])

        incomplete = f"{PLAN_START_MARKER}\n## Mục tiêu thực thi\nChỉ ghi mục tiêu.\n{PLAN_END_MARKER}"
        parsed_incomplete = extract_execution_plan(incomplete)
        self.assertTrue(parsed_incomplete["found"])
        self.assertIn("Phạm vi file cần tác động", parsed_incomplete["missing_sections"])
        self.assertIn("Lệnh kiểm tra / Verify sau khi sửa", parsed_incomplete["missing_sections"])

        handoff_strict = compile_antigravity_handoff(parsed["plan_text"], strict_mode=True, plan_file_ref="@.communicate/EXECUTION_PLAN.md")
        self.assertIn("ANTIGRAVITY USAGE-SAVER GUARDRAILS", handoff_strict)
        self.assertIn("@.communicate/EXECUTION_PLAN.md", handoff_strict)

        with tempfile.TemporaryDirectory() as tmp:
            brief = compile_antigravity_brief(fenced_reply, project_path=tmp, execution_style="strict", save_to_project=True)
            self.assertTrue(Path(brief["saved_plan_path"]).is_file())
            self.assertEqual(brief["suggested_verify_cmd"], "pytest -v tests/test_communicate.py")


class StorageAndServerTests(unittest.TestCase):
    def test_storage_new_metadata_and_legacy_backwards_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStorage(Path(tmp))
            legacy_file = Path(tmp) / "20261130_legacy_abc123.json"
            legacy_file.write_text(
                json.dumps(
                    {
                        "id": "20261130_legacy_abc123",
                        "created_at": "2026-11-30T10:00:00+00:00",
                        "title": "Old session",
                        "mode": "architecture",
                        "antigravity_prompt": "@.communicate/EXECUTION_PLAN.md Run",
                    }
                ),
                encoding="utf-8",
            )
            loaded_legacy = store.get_session("20261130_legacy_abc123")
            self.assertIsNotNone(loaded_legacy)
            self.assertEqual(loaded_legacy["context_mode"], "smart")
            self.assertEqual(loaded_legacy["selected_files"], [])
            self.assertEqual(loaded_legacy["handoff_prompt"], "@.communicate/EXECUTION_PLAN.md Run")

            saved = store.save_session(
                {
                    "title": "New bridge session",
                    "mode": "debug_log",
                    "context_mode": "outline",
                    "selected_files": ["app/server.py"],
                    "estimated_tokens": 1234,
                    "last_verify": {"ok": False, "returncode": 1},
                }
            )
            self.assertEqual(store.get_session(saved["id"])["estimated_tokens"], 1234)
            self.assertTrue(store.delete_session(saved["id"]))

            with self.assertRaises(ValueError):
                store.get_session("../secret")

    def test_http_endpoints_including_verify_and_handoff(self) -> None:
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

                for asset in ("styles.css", "app.js"):
                    with urllib.request.urlopen(f"{base}/static/{asset}") as resp:
                        self.assertEqual(resp.status, 200)

                req1 = urllib.request.Request(
                    f"{base}/api/compile-stage1",
                    data=json.dumps(
                        {
                            "project_path": tmp_proj,
                            "mode": "explain",
                            "context_mode": "smart",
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
                self.assertIn("L0001: def hi():", s1["prompt"])
                self.assertIn("`function` `hi`", s1["prompt"])

                req_handoff = urllib.request.Request(
                    f"{base}/api/handoff",
                    data=json.dumps(
                        {
                            "project_path": tmp_proj,
                            "gemini_output": (
                                f"{PLAN_START_MARKER}\n"
                                "## Mục tiêu thực thi\nĐổi return 1 thành 2.\n"
                                "## Phạm vi file cần tác động\n- `hello.py`\n"
                                "## Các bước triển khai cụ thể\n1. Sửa `hi`.\n"
                                "## Lệnh kiểm tra / Verify sau khi sửa\n- `python -c \"import hello\"`\n"
                                f"{PLAN_END_MARKER}"
                            ),
                            "strict_mode": True,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_handoff) as resp:
                    ho = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(ho["ok"])
                self.assertTrue(ho["found"])
                self.assertEqual(ho["missing_sections"], [])
                self.assertIn("ANTIGRAVITY USAGE-SAVER GUARDRAILS", ho["handoff_prompt"])
                self.assertTrue(Path(tmp_proj, ".communicate", "EXECUTION_PLAN.md").is_file())

                req_verify = urllib.request.Request(
                    f"{base}/api/verify",
                    data=json.dumps(
                        {
                            "project_path": tmp_proj,
                            "command": f'"{sys.executable}" -c "import hello; print(hello.hi())"',
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_verify) as resp:
                    vr = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(vr["ok"])
                self.assertEqual(vr["returncode"], 0)
                self.assertIn("1", vr["stdout"])

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/static/../../app/server.py")
                self.assertIn(ctx.exception.code, (403, 404))
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
