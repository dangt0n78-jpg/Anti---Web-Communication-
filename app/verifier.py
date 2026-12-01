"""Local verification runner and Git delta collector."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path


def _truncate_text(text: str, max_chars: int) -> tuple[str, bool]:
    if max_chars > 0 and len(text) > max_chars:
        return text[:max_chars].rstrip() + "\n... [truncated]", True
    return text, False


def _decode_stream(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _run_git(repo_root: Path, args: list[str], timeout: int = 8) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _parse_porcelain_paths(output: str) -> list[str]:
    paths: list[str] = []
    for raw_line in output.splitlines():
        if len(raw_line) < 4:
            continue
        path_part = raw_line[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip()
        if path_part.startswith('"') and path_part.endswith('"'):
            path_part = path_part[1:-1]
        clean = path_part.replace("\\", "/")
        if clean and clean not in paths:
            paths.append(clean)
    return paths


def collect_git_delta(repo_root: Path | str, max_diff_chars: int = 8000) -> dict:
    """Inspect git status and diff excerpt safely; handles non-git folders gracefully."""
    root = Path(repo_root).expanduser().resolve()
    empty = {
        "is_git_repo": False,
        "changed_files": [],
        "status_short": "",
        "diff_stat": "",
        "diff_excerpt": "",
        "truncated": False,
    }
    if not root.exists() or not root.is_dir():
        return empty

    top_proc = _run_git(root, ["rev-parse", "--show-toplevel"])
    if top_proc is None or top_proc.returncode != 0 or not top_proc.stdout.strip():
        return empty

    toplevel = Path(top_proc.stdout.strip()).resolve()
    if toplevel == Path.home().resolve() and root != Path.home().resolve():
        return empty

    porcelain_proc = _run_git(root, ["status", "--porcelain"])
    porcelain_out = porcelain_proc.stdout if porcelain_proc and porcelain_proc.returncode == 0 else ""
    changed_files = _parse_porcelain_paths(porcelain_out)

    stat_proc = _run_git(root, ["diff", "--stat"])
    diff_stat = stat_proc.stdout.strip() if stat_proc and stat_proc.returncode == 0 else ""

    diff_proc = _run_git(root, ["diff"])
    raw_diff = diff_proc.stdout if diff_proc and diff_proc.returncode == 0 else ""
    if not raw_diff.strip():
        cached_proc = _run_git(root, ["diff", "--cached"])
        if cached_proc and cached_proc.returncode == 0:
            raw_diff = cached_proc.stdout

    diff_excerpt, truncated = _truncate_text(raw_diff.strip(), max_diff_chars)
    return {
        "is_git_repo": True,
        "changed_files": changed_files,
        "status_short": porcelain_out.strip(),
        "diff_stat": diff_stat,
        "diff_excerpt": diff_excerpt,
        "truncated": truncated,
    }


def run_verify_command(
    repo_root: Path | str,
    command: str,
    timeout_sec: int = 45,
    max_output_chars: int = 6000,
) -> dict:
    """Run a local test/lint/build command in repo_root with timeout and capped output."""
    root = Path(repo_root).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Thư mục kiểm tra không tồn tại: {repo_root}")

    clean_cmd = command.strip()
    if not clean_cmd:
        raise ValueError("Vui lòng nhập lệnh verify (ví dụ: pytest tests/test_communicate.py).")

    started = time.perf_counter()
    try:
        proc = subprocess.run(
            clean_cmd,
            cwd=str(root),
            shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1, int(timeout_sec)),
        )
        duration_ms = int((time.perf_counter() - started) * 1000)
        stdout, out_trunc = _truncate_text(proc.stdout or "", max_output_chars)
        stderr, err_trunc = _truncate_text(proc.stderr or "", max_output_chars)
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "duration_ms": duration_ms,
            "stdout": stdout,
            "stderr": stderr,
            "truncated": out_trunc or err_trunc,
            "command": clean_cmd,
        }
    except subprocess.TimeoutExpired as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        stdout, out_trunc = _truncate_text(_decode_stream(exc.stdout), max_output_chars)
        raw_err = _decode_stream(exc.stderr).strip()
        timeout_msg = f"Command timed out after {timeout_sec}s"
        combined_err = f"{raw_err}\n{timeout_msg}".strip() if raw_err else timeout_msg
        stderr, err_trunc = _truncate_text(combined_err, max_output_chars)
        return {
            "ok": False,
            "returncode": -1,
            "duration_ms": duration_ms,
            "stdout": stdout,
            "stderr": stderr,
            "truncated": out_trunc or err_trunc,
            "command": clean_cmd,
            "timed_out": True,
        }
