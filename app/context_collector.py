"""Scan workspace files, git state, and logs into compact Gemini Web context."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    "out",
    "target",
    ".next",
    ".nuxt",
    ".cache",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".idea",
    ".vs",
    ".communicate",
}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg", ".bmp",
    ".pdf", ".zip", ".tar", ".gz", ".7z", ".rar",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".pyd", ".pyc", ".pyo",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".mkv",
    ".db", ".sqlite", ".sqlite3", ".lock",
}

MAX_SINGLE_FILE_BYTES = 250_000
MAX_TREE_ENTRIES = 350


@dataclass
class FileEntry:
    rel_path: str
    size_bytes: int
    language: str


def _detect_language(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    mapping = {
        "py": "python",
        "js": "javascript",
        "ts": "typescript",
        "tsx": "tsx",
        "jsx": "jsx",
        "ps1": "powershell",
        "sh": "bash",
        "md": "markdown",
        "yml": "yaml",
        "yaml": "yaml",
        "json": "json",
        "html": "html",
        "css": "css",
        "sql": "sql",
        "rs": "rust",
        "go": "go",
        "java": "java",
        "cs": "csharp",
        "cpp": "cpp",
        "c": "c",
        "h": "c",
    }
    return mapping.get(ext, ext or "text")


def _is_likely_text(path: Path) -> bool:
    if path.suffix.lower() in BINARY_EXTENSIONS:
        return False
    try:
        with path.open("rb") as fh:
            chunk = fh.read(2048)
        return b"\x00" not in chunk
    except OSError:
        return False


def _run_git(project_dir: Path, args: list[str]) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def scan_project(project_path: str) -> dict:
    """Return file list, directory tree summary, and git status/diff for a folder."""
    root = Path(project_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Thư mục không tồn tại: {project_path}")

    files: list[FileEntry] = []
    tree_lines: list[str] = [f"{root.name}/"]

    git_files_raw = _run_git(root, ["ls-files", "--cached", "--others", "--exclude-standard"])
    candidate_paths: list[Path] = []

    if git_files_raw:
        for line in git_files_raw.splitlines():
            line = line.strip()
            if not line:
                continue
            p = root / line
            if any(part in IGNORED_DIRS for part in Path(line).parts):
                continue
            if p.is_file():
                candidate_paths.append(p)
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS and not d.startswith("."))
            for fname in sorted(filenames):
                candidate_paths.append(Path(dirpath) / fname)

    for p in sorted(candidate_paths, key=lambda x: str(x).lower()):
        try:
            rel = p.relative_to(root).as_posix()
            size = p.stat().st_size
        except OSError:
            continue
        if len(tree_lines) < MAX_TREE_ENTRIES:
            tree_lines.append(f"  {rel} ({size} B)")
        if size <= MAX_SINGLE_FILE_BYTES and _is_likely_text(p):
            files.append(FileEntry(rel_path=rel, size_bytes=size, language=_detect_language(p)))

    if len(candidate_paths) >= MAX_TREE_ENTRIES:
        tree_lines.append(f"  ... (đã cắt bớt, tổng {len(candidate_paths)} files)")

    git_status = _run_git(root, ["status", "--short"])
    git_diff = _run_git(root, ["diff", "--stat"])

    return {
        "project_path": str(root),
        "project_name": root.name,
        "tree": "\n".join(tree_lines),
        "files": [
            {"rel_path": f.rel_path, "size_bytes": f.size_bytes, "language": f.language}
            for f in files
        ],
        "git_status": git_status,
        "git_diff_stat": git_diff,
        "total_scanned": len(files),
    }


def collect_selected_files(project_path: str, selected_rel_paths: list[str], include_git_diff: bool = False) -> dict:
    """Read selected workspace files and optional git diff into formatted markdown."""
    root = Path(project_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Thư mục không tồn tại: {project_path}")

    blocks: list[str] = []
    included_files: list[str] = []
    skipped_files: list[str] = []

    for rel in selected_rel_paths:
        clean_rel = rel.strip().replace("\\", "/")
        if not clean_rel:
            continue
        candidate = (root / clean_rel).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            skipped_files.append(f"{clean_rel} (ngoài thư mục dự án)")
            continue
        if not candidate.is_file() or not _is_likely_text(candidate):
            skipped_files.append(f"{clean_rel} (không phải file văn bản)")
            continue
        try:
            content = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            skipped_files.append(f"{clean_rel} (lỗi đọc: {exc})")
            continue

        lang = _detect_language(candidate)
        blocks.append(f"### File: `{clean_rel}`\n```{lang}\n{content}\n```")
        included_files.append(clean_rel)

    git_diff_full = ""
    if include_git_diff:
        diff_text = _run_git(root, ["diff"])
        if diff_text:
            # Cap extremely long diffs so prompt stays responsive.
            if len(diff_text) > 60_000:
                diff_text = diff_text[:60_000] + "\n... [git diff đã được cắt gọn ở 60.000 ký tự]"
            git_diff_full = f"### Git Diff hiện tại\n```diff\n{diff_text}\n```"

    combined = "\n\n".join([*blocks, *([git_diff_full] if git_diff_full else [])])
    return {
        "context_markdown": combined,
        "included_files": included_files,
        "skipped_files": skipped_files,
        "char_count": len(combined),
        "approx_tokens": max(1, len(combined) // 4) if combined else 0,
    }
