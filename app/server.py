"""Local HTTP server for the Communicate (Gemini Web -> Antigravity) bridge app."""

from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from app.context_collector import collect_context_bundle, scan_project
from app.prompt_compiler import (
    WORKFLOW_MODES,
    compile_antigravity_brief,
    compile_gemini_plan_prompt,
)
from app.storage import SessionStorage
from app.verifier import collect_git_delta, run_verify_command

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
HISTORY_DIR = BASE_DIR / "history"
EXPORTS_DIR = BASE_DIR / "exports"

GEMINI_WEB_URL = "https://gemini.google.com/app"


def _run_tk_helper(script: str, stdin_text: str | None = None, timeout: int = 120) -> str:
    """Run short-lived Tkinter dialog/clipboard helper outside HTTP worker thread."""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "Lỗi thao tác hệ thống.")
    return proc.stdout


def pick_folder_dialog() -> str:
    script = (
        "import tkinter as tk\n"
        "from tkinter import filedialog\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "root.attributes('-topmost', True)\n"
        "path = filedialog.askdirectory(title='Chọn thư mục dự án')\n"
        "root.destroy()\n"
        "print(path or '', end='')\n"
    )
    return _run_tk_helper(script, timeout=180).strip()


def read_clipboard() -> str:
    script = (
        "import tkinter as tk\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "try:\n"
        "    text = root.clipboard_get()\n"
        "except tk.TclError:\n"
        "    text = ''\n"
        "root.destroy()\n"
        "print(text, end='')\n"
    )
    return _run_tk_helper(script, timeout=10)


def write_clipboard(text: str) -> None:
    script = (
        "import sys, tkinter as tk\n"
        "data = sys.stdin.read()\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "root.clipboard_clear()\n"
        "root.clipboard_append(data)\n"
        "root.update()\n"
        "root.destroy()\n"
    )
    _run_tk_helper(script, stdin_text=text, timeout=10)


def _format_verify_output(verify_payload: dict | str | None) -> str:
    if not verify_payload:
        return ""
    if isinstance(verify_payload, str):
        return verify_payload.strip()
    cmd = verify_payload.get("command", "")
    rc = verify_payload.get("returncode", "")
    stdout = str(verify_payload.get("stdout", "")).strip()
    stderr = str(verify_payload.get("stderr", "")).strip()
    parts = [f"Lệnh: `{cmd}` (exit code: {rc})"]
    if stdout:
        parts.append(f"**stdout:**\n```text\n{stdout}\n```")
    if stderr:
        parts.append(f"**stderr:**\n```text\n{stderr}\n```")
    return "\n\n".join(parts)


class CommunicateHandler(BaseHTTPRequestHandler):
    server_version = "CommunicateBridge/2.0"
    storage = SessionStorage(HISTORY_DIR)

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_json(self, payload: dict | list, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_error_json(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        self._send_json({"ok": False, "error": message}, status=status)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        if length > 10_000_000:
            raise ValueError("Payload vượt quá 10 MB.")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, rel_path: str) -> None:
        target = (STATIC_DIR / rel_path).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        mime, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            self._serve_static("index.html")
            return
        if path.startswith("/static/"):
            self._serve_static(path[len("/static/"):])
            return
        if path == "/api/health":
            self._send_json(
                {
                    "ok": True,
                    "modes": [
                        {"id": k, "label": v["label"], "goal": v["goal"]}
                        for k, v in WORKFLOW_MODES.items()
                    ],
                    "agy_available": shutil.which("agy") is not None,
                    "app_dir": str(BASE_DIR),
                }
            )
            return
        if path == "/api/history":
            self._send_json({"ok": True, "sessions": self.storage.list_sessions()})
            return
        if path.startswith("/api/history/"):
            session_id = path[len("/api/history/"):].strip("/")
            try:
                item = self.storage.get_session(session_id)
            except ValueError as exc:
                self._send_error_json(str(exc))
                return
            if not item:
                self._send_error_json("Không tìm thấy phiên.", HTTPStatus.NOT_FOUND)
                return
            self._send_json({"ok": True, "session": item})
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/history/"):
            session_id = path[len("/api/history/"):].strip("/")
            try:
                deleted = self.storage.delete_session(session_id)
            except ValueError as exc:
                self._send_error_json(str(exc))
                return
            if not deleted:
                self._send_error_json("Không tìm thấy phiên.", HTTPStatus.NOT_FOUND)
                return
            self._send_json({"ok": True})
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_error_json(f"Dữ liệu JSON không hợp lệ: {exc}")
            return

        try:
            if path == "/api/browse-folder":
                selected = pick_folder_dialog()
                self._send_json({"ok": True, "path": selected})
                return

            if path == "/api/clipboard/read":
                self._send_json({"ok": True, "text": read_clipboard()})
                return

            if path == "/api/clipboard/write":
                text = str(body.get("text", ""))
                write_clipboard(text)
                self._send_json({"ok": True})
                return

            if path == "/api/scan-project":
                project_path = str(body.get("project_path", "")).strip()
                result = scan_project(project_path)
                self._send_json({"ok": True, **result})
                return

            if path == "/api/compile-stage1":
                project_path = str(body.get("project_path", "")).strip()
                mode = str(body.get("mode", "architecture")).strip()
                context_mode = str(body.get("context_mode", "smart")).strip().lower()
                user_task = str(body.get("user_task", ""))
                extra_notes = str(body.get("extra_notes", ""))
                verify_output = _format_verify_output(body.get("verify_output"))
                selected_files = body.get("selected_files") or []
                include_tree = bool(body.get("include_tree", True))
                include_git_diff = bool(body.get("include_git_diff", False))
                save_bundle_file = bool(body.get("save_bundle_file", False))
                copy_to_clipboard = bool(body.get("copy_to_clipboard", False))
                max_tokens = int(body.get("max_tokens") or 16000)

                tree_text = ""
                outline_md = ""
                files_md = ""
                git_delta_md = ""
                bundle_raw = ""
                included_files: list[str] = []
                skipped_files: list[str] = []
                git_changed_files: list[str] = []
                warnings: list[str] = []

                if project_path:
                    bundle = collect_context_bundle(
                        project_path=project_path,
                        context_mode=context_mode,
                        selected_files=[str(f) for f in selected_files],
                        include_tree=include_tree,
                        include_git_diff=include_git_diff,
                        max_tokens=max_tokens,
                    )
                    tree_text = bundle["tree"]
                    outline_md = bundle["outline_markdown"]
                    files_md = bundle["files_markdown"]
                    git_delta_md = bundle["git_diff_markdown"]
                    bundle_raw = bundle["context_markdown"]
                    included_files = bundle["included_files"]
                    skipped_files = bundle["skipped_files"]
                    git_changed_files = bundle["git_changed_files"]
                    warnings = bundle["warnings"]

                bundle_path = ""
                bundle_content = bundle_raw or extra_notes.strip()
                if save_bundle_file and bundle_content:
                    if project_path:
                        bundle_dir = Path(project_path).expanduser().resolve() / ".communicate"
                    else:
                        bundle_dir = EXPORTS_DIR
                    bundle_dir.mkdir(parents=True, exist_ok=True)
                    target_bundle = bundle_dir / "GEMINI_CONTEXT.md"
                    target_bundle.write_text(bundle_content + "\n", encoding="utf-8")
                    bundle_path = str(target_bundle)

                compiled = compile_gemini_plan_prompt(
                    mode=mode,
                    user_task=user_task,
                    project_tree=tree_text,
                    outline_markdown=outline_md,
                    context_markdown=files_md,
                    git_delta_markdown=git_delta_md,
                    verify_output_markdown=verify_output,
                    extra_notes=extra_notes,
                    use_bundle_file=bool(bundle_path),
                    context_mode=context_mode,
                )

                if copy_to_clipboard:
                    write_clipboard(compiled["prompt"])

                self._send_json(
                    {
                        "ok": True,
                        **compiled,
                        "context_mode": context_mode,
                        "included_files": included_files,
                        "skipped_files": skipped_files,
                        "git_changed_files": git_changed_files,
                        "warnings": warnings,
                        "bundle_path": bundle_path,
                    }
                )
                return

            if path == "/api/compile-stage2":
                gemini_output = str(body.get("gemini_output", ""))
                project_path = str(body.get("project_path", "")).strip()
                execution_style = str(body.get("execution_style", "strict")).strip()
                save_to_project = bool(body.get("save_to_project", True))
                copy_to_clipboard = bool(body.get("copy_to_clipboard", False))
                save_history = bool(body.get("save_history", True))

                compiled = compile_antigravity_brief(
                    gemini_output=gemini_output,
                    project_path=project_path,
                    execution_style=execution_style,
                    save_to_project=save_to_project,
                )

                if copy_to_clipboard:
                    write_clipboard(compiled["antigravity_prompt"])

                session_record = None
                if save_history:
                    session_record = self.storage.save_session(
                        {
                            "title": body.get("title") or str(body.get("user_task", ""))[:80] or "Plan -> Execute",
                            "mode": body.get("mode", "architecture"),
                            "context_mode": body.get("context_mode", "smart"),
                            "project_path": project_path,
                            "selected_files": body.get("selected_files") or [],
                            "estimated_tokens": body.get("estimated_tokens") or compiled["estimated_tokens"],
                            "user_task": str(body.get("user_task", "")),
                            "stage1_prompt": str(body.get("stage1_prompt", "")),
                            "gemini_output": gemini_output,
                            "antigravity_prompt": compiled["antigravity_prompt"],
                            "handoff_prompt": compiled["handoff_prompt"],
                            "standalone_prompt": compiled["standalone_prompt"],
                            "saved_plan_path": compiled["saved_plan_path"],
                            "last_verify": body.get("last_verify"),
                        }
                    )

                self._send_json({"ok": True, **compiled, "session": session_record})
                return

            if path == "/api/handoff":
                gemini_output = str(body.get("gemini_output", ""))
                project_path = str(body.get("project_path", "")).strip()
                strict_mode = bool(body.get("strict_mode", True))
                save_to_project = bool(body.get("save_to_project", True))
                copy_to_clipboard = bool(body.get("copy_to_clipboard", False))
                execution_style = "strict" if strict_mode else "verify"

                compiled = compile_antigravity_brief(
                    gemini_output=gemini_output,
                    project_path=project_path,
                    execution_style=execution_style,
                    save_to_project=save_to_project,
                )

                if copy_to_clipboard:
                    write_clipboard(compiled["handoff_prompt"])

                self._send_json({"ok": True, **compiled})
                return

            if path == "/api/verify":
                project_path = str(body.get("project_path") or body.get("repo_path") or "").strip()
                if not project_path:
                    raise ValueError("Vui lòng chọn thư mục dự án trước khi chạy Verify.")
                command = str(body.get("command", "")).strip()
                timeout_sec = int(body.get("timeout_sec") or 45)
                verify_res = run_verify_command(project_path, command, timeout_sec=timeout_sec)
                git_delta = collect_git_delta(project_path)
                self._send_json({**verify_res, "git_delta": git_delta})
                return

            if path == "/api/shutdown":
                self._send_json({"ok": True, "message": "Đang tắt Communicate Bridge..."})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            if path == "/api/open-action":
                target_type = str(body.get("target", "")).strip()
                if target_type == "gemini":
                    webbrowser.open(GEMINI_WEB_URL, new=2)
                    self._send_json({"ok": True, "opened": GEMINI_WEB_URL})
                    return
                if target_type == "communicate_folder":
                    project_path = str(body.get("project_path", "")).strip()
                    if project_path:
                        folder = Path(project_path).expanduser().resolve() / ".communicate"
                    else:
                        folder = EXPORTS_DIR
                    folder.mkdir(parents=True, exist_ok=True)
                    if sys.platform == "win32":
                        os.startfile(str(folder))  # type: ignore[attr-defined]
                    self._send_json({"ok": True, "opened": str(folder)})
                    return
                if target_type == "launch_agy":
                    agy_bin = shutil.which("agy")
                    if not agy_bin:
                        self._send_error_json(
                            "Máy chưa cài lệnh `agy` trong PATH. Hãy bấm Copy Prompt rồi dán trực tiếp vào Antigravity App/IDE."
                        )
                        return
                    project_path = str(body.get("project_path", "")).strip()
                    cwd = str(Path(project_path).expanduser().resolve()) if project_path else str(BASE_DIR)
                    if sys.platform == "win32":
                        subprocess.Popen(
                            ["cmd.exe", "/c", "start", "Antigravity CLI", agy_bin],
                            cwd=cwd,
                        )
                    self._send_json({"ok": True, "launched": agy_bin, "cwd": cwd})
                    return

                self._send_error_json("Hành động không hợp lệ.")
                return

            self.send_error(HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(f"Lỗi xử lý: {exc}", HTTPStatus.INTERNAL_SERVER_ERROR)


def start_server(port: int = 8765, open_browser: bool = True) -> None:
    """Start the local HTTP server bound strictly to 127.0.0.1."""
    chosen_port = port
    httpd: ThreadingHTTPServer | None = None
    for candidate in range(port, port + 20):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", candidate), CommunicateHandler)
            chosen_port = candidate
            break
        except OSError:
            continue

    if httpd is None:
        raise RuntimeError("Không tìm thấy cổng local trống từ 8765 đến 8784.")

    url = f"http://127.0.0.1:{chosen_port}/"
    print(f"Communicate Bridge đang chạy tại: {url}")
    print("Nhấn Ctrl+C để tắt server.")

    if open_browser:
        webbrowser.open(url, new=2)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nĐang tắt server...")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    start_server()
