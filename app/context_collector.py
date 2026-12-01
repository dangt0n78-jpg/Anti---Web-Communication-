"""Scan workspace files with .gitignore filtering, symbol outlines, line numbers, and token budget."""

from __future__ import annotations

import fnmatch
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.code_indexer import estimate_tokens, format_line_numbered, format_outline_summary
from app.verifier import collect_git_delta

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
    ".godot",
    ".tox",
    ".eggs",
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

OUTLINE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs",
    ".gd", ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp",
    ".css", ".html", ".htm",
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
        "gd": "gdscript",
        "ps1": "powershell",
        "sh": "bash",
        "md": "markdown",
        "yml": "yaml",
        "yaml": "yaml",
        "json": "json",
        "html": "html",
        "htm": "html",
        "css": "css",
        "sql": "sql",
        "rs": "rust",
        "go": "go",
        "java": "java",
        "cs": "csharp",
        "cpp": "cpp",
        "cc": "cpp",
        "c": "c",
        "h": "c",
        "hpp": "cpp",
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


def _load_gitignore_rules(root: Path) -> list[str]:
    gi = root / ".gitignore"
    if not gi.is_file():
        return []
    try:
        lines = gi.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rules: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        rules.append(line)
    return rules


def _matches_gitignore(rel_posix: str, is_dir: bool, rules: list[str]) -> bool:
    if not rules:
        return False
    parts = rel_posix.split("/")
    name = parts[-1]
    for rule in rules:
        dir_only = rule.endswith("/")
        pattern = rule.rstrip("/")
        if not pattern:
            continue
        if dir_only and not is_dir:
            if any(fnmatch.fnmatch(part, pattern.lstrip("/")) for part in parts[:-1]):
                return True
            continue
        anchored = pattern.startswith("/")
        clean_pat = pattern.lstrip("/")
        if anchored:
            if fnmatch.fnmatch(rel_posix, clean_pat) or rel_posix.startswith(clean_pat + "/"):
                return True
        elif "/" in clean_pat:
            if fnmatch.fnmatch(rel_posix, clean_pat):
                return True
        else:
            if fnmatch.fnmatch(name, clean_pat) or any(fnmatch.fnmatch(p, clean_pat) for p in parts):
                return True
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
    """Return file list, directory tree summary, and git status/changed files for a folder."""
    root = Path(project_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Thư mục không tồn tại: {project_path}")

    files: list[FileEntry] = []
    tree_lines: list[str] = [f"{root.name}/"]
    gi_rules = _load_gitignore_rules(root)

    git_delta = collect_git_delta(root)
    git_files_raw = _run_git(root, ["ls-files", "--cached", "--others", "--exclude-standard"]) if git_delta["is_git_repo"] else ""
    candidate_paths: list[Path] = []

    if git_files_raw:
        for line in git_files_raw.splitlines():
            line = line.strip()
            if not line:
                continue
            rel_posix = line.replace("\\", "/")
            if any(part in IGNORED_DIRS for part in Path(rel_posix).parts):
                continue
            if _matches_gitignore(rel_posix, False, gi_rules):
                continue
            p = root / line
            if p.is_file():
                candidate_paths.append(p)
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            kept_dirs: list[str] = []
            for d in sorted(dirnames):
                if d in IGNORED_DIRS or d.startswith("."):
                    continue
                rel_d = (Path(dirpath) / d).relative_to(root).as_posix()
                if _matches_gitignore(rel_d, True, gi_rules):
                    continue
                kept_dirs.append(d)
            dirnames[:] = kept_dirs
            for fname in sorted(filenames):
                fp = Path(dirpath) / fname
                rel_f = fp.relative_to(root).as_posix()
                if _matches_gitignore(rel_f, False, gi_rules):
                    continue
                candidate_paths.append(fp)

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

    return {
        "project_path": str(root),
        "project_name": root.name,
        "tree": "\n".join(tree_lines),
        "files": [
            {"rel_path": f.rel_path, "size_bytes": f.size_bytes, "language": f.language}
            for f in files
        ],
        "git_status": git_delta["status_short"],
        "git_diff_stat": git_delta["diff_stat"],
        "git_changed_files": git_delta["changed_files"],
        "is_git_repo": git_delta["is_git_repo"],
        "total_scanned": len(files),
    }


def collect_selected_files(project_path: str, selected_rel_paths: list[str], include_git_diff: bool = False) -> dict:
    """Read selected workspace files (with line numbers) and optional git diff."""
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
        numbered = format_line_numbered(content)
        blocks.append(f"### File: `{clean_rel}`\n```{lang}\n{numbered}\n```")
        included_files.append(clean_rel)

    git_diff_full = ""
    if include_git_diff:
        delta = collect_git_delta(root, max_diff_chars=16_000)
        if delta["diff_excerpt"]:
            git_diff_full = f"### Git Diff hiện tại\n```diff\n{delta['diff_excerpt']}\n```"

    combined = "\n\n".join([*blocks, *([git_diff_full] if git_diff_full else [])])
    tokens = estimate_tokens(combined)
    return {
        "context_markdown": combined,
        "included_files": included_files,
        "skipped_files": skipped_files,
        "char_count": len(combined),
        "approx_tokens": tokens,
        "estimated_tokens": tokens,
    }


def collect_context_bundle(
    project_path: str,
    context_mode: str = "smart",
    selected_files: list[str] | None = None,
    include_tree: bool = True,
    include_git_diff: bool = False,
    max_tokens: int = 16000,
) -> dict:
    """Pack project context using tree, AST/regex outline, line-numbered files, and token budget."""
    mode = (context_mode or "smart").strip().lower()
    if mode not in {"smart", "outline", "full", "tree"}:
        raise ValueError(f"context_mode không hợp lệ: {context_mode}")

    scan_data = scan_project(project_path)
    root = Path(scan_data["project_path"])
    warnings: list[str] = []

    tree_text = scan_data["tree"] if include_tree else ""
    selected_list = [str(f).strip().replace("\\", "/") for f in (selected_files or []) if str(f).strip()]

    files_markdown = ""
    included_files: list[str] = []
    skipped_files: list[str] = []
    if mode in {"smart", "full"} and selected_list:
        collected = collect_selected_files(str(root), selected_list, include_git_diff=False)
        files_markdown = collected["context_markdown"]
        included_files = collected["included_files"]
        skipped_files = collected["skipped_files"]

    outline_blocks: list[str] = []
    if mode in {"smart", "outline"}:
        changed_set = set(scan_data["git_changed_files"])
        selected_set = set(selected_list)
        ordered_entries = sorted(
            scan_data["files"],
            key=lambda item: (
                0 if item["rel_path"] in selected_set else (1 if item["rel_path"] in changed_set else 2),
                item["rel_path"].lower(),
            ),
        )
        for entry in ordered_entries:
            rel = entry["rel_path"]
            if Path(rel).suffix.lower() not in OUTLINE_EXTENSIONS:
                continue
            target = root / rel
            try:
                content = target.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            block = format_outline_summary(rel, content)
            if block:
                outline_blocks.append(block)

    outline_markdown = "\n\n".join(outline_blocks)

    git_diff_markdown = ""
    if include_git_diff:
        delta = collect_git_delta(root)
        parts: list[str] = []
        if delta["status_short"]:
            parts.append(f"**Git status:**\n```text\n{delta['status_short']}\n```")
        if delta["diff_stat"]:
            parts.append(f"**Diff stat:**\n```text\n{delta['diff_stat']}\n```")
        if delta["diff_excerpt"]:
            parts.append(f"```diff\n{delta['diff_excerpt']}\n```")
        git_diff_markdown = "\n\n".join(parts)

    budget = int(max_tokens) if max_tokens and int(max_tokens) > 0 else 0

    def _total_tokens() -> int:
        return (
            estimate_tokens(tree_text)
            + estimate_tokens(outline_markdown)
            + estimate_tokens(files_markdown)
            + estimate_tokens(git_diff_markdown)
        )

    if budget and _total_tokens() > budget and git_diff_markdown:
        git_diff_markdown = ""
        warnings.append(f"Vượt ngân sách {budget:,} tokens: đã lược bỏ Git diff để giữ nguyên file trọng tâm.")

    if budget and _total_tokens() > budget and outline_markdown:
        remaining = max(0, budget - estimate_tokens(tree_text) - estimate_tokens(files_markdown))
        if remaining < 120:
            outline_markdown = ""
            warnings.append(f"Vượt ngân sách {budget:,} tokens: đã bỏ bản đồ Symbol (Outline) để giữ nguyên file đã chọn.")
        else:
            kept: list[str] = []
            used = 0
            for blk in outline_blocks:
                t = estimate_tokens(blk)
                if used + t > remaining:
                    break
                kept.append(blk)
                used += t
            if len(kept) < len(outline_blocks):
                outline_markdown = "\n\n".join(kept) + f"\n\n... [đã cắt {len(outline_blocks) - len(kept)} file outline theo ngân sách token]"
                warnings.append(f"Đã cắt bớt {len(outline_blocks) - len(kept)} file khỏi Outline để nằm trong {budget:,} tokens.")

    if budget and _total_tokens() > budget and tree_text:
        remaining_tree_chars = max(300, (budget - estimate_tokens(files_markdown)) * 4)
        if len(tree_text) > remaining_tree_chars:
            tree_text = tree_text[:remaining_tree_chars].rstrip() + "\n  ... [tree truncated by token budget]"
            warnings.append("Đã thu gọn cây thư mục để vừa ngân sách token.")

    if budget and estimate_tokens(files_markdown) > budget:
        max_chars = budget * 4
        files_markdown = files_markdown[:max_chars].rstrip() + "\n... [files content truncated at max_tokens]"
        warnings.append(f"Nội dung các file đã chọn tự nó vượt {budget:,} tokens nên đã được cắt ở cuối.")

    combined_parts = [p for p in (tree_text, outline_markdown, files_markdown, git_diff_markdown) if p]
    combined = "\n\n".join(combined_parts)
    est_tokens = _total_tokens()

    return {
        "context_mode": mode,
        "tree": tree_text,
        "outline_markdown": outline_markdown,
        "files_markdown": files_markdown,
        "git_diff_markdown": git_diff_markdown,
        "context_markdown": combined,
        "included_files": included_files,
        "skipped_files": skipped_files,
        "git_changed_files": scan_data["git_changed_files"],
        "is_git_repo": scan_data["is_git_repo"],
        "estimated_tokens": est_tokens,
        "char_count": len(combined),
        "warnings": warnings,
    }
