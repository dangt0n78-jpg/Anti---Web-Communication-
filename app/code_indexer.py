"""Zero-dependency symbol outline extractor, line formatter, and token estimator."""

from __future__ import annotations

import ast
import re
from pathlib import Path

PY_FALLBACK_RE = re.compile(
    r"^[ \t]*(async[ \t]+def|def|class)[ \t]+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)

JS_PATTERNS = [
    ("class", re.compile(r"^[ \t]*(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)", re.MULTILINE)),
    ("function", re.compile(r"^[ \t]*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\(", re.MULTILINE)),
    ("handler", re.compile(r"^[ \t]*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>", re.MULTILINE)),
    ("route", re.compile(r"\b(?:app|router)\.(get|post|put|delete|patch)\s*\(\s*['\"]([^'\"]+)['\"]", re.MULTILINE)),
]

GD_PATTERNS = [
    ("class", re.compile(r"^[ \t]*class_name\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)),
    ("function", re.compile(r"^[ \t]*(?:static\s+)?func\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.MULTILINE)),
    ("signal", re.compile(r"^[ \t]*signal\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)),
]

CPP_PATTERNS = [
    ("class", re.compile(r"^[ \t]*(?:class|struct)\s+([A-Za-z_][A-Za-z0-9_]*)\b", re.MULTILINE)),
    ("function", re.compile(r"^[ \t]*(?:[A-Za-z_][A-Za-z0-9_:<>*&\s]+\s+)([A-Za-z_][A-Za-z0-9_:~]*)\s*\([^;{}]*\)\s*(?:const\s*)?\{", re.MULTILINE)),
]

CSS_SELECTOR_RE = re.compile(
    r"^[ \t]*((?:@media\b[^{]+|:[A-Za-z_-]+|[.#][A-Za-z0-9_-][^{,\n]*|[a-z][a-z0-9-]*(?:\[[^\]]+\])?)[^{]*)\{",
    re.MULTILINE,
)

HTML_ID_RE = re.compile(r"<([a-zA-Z0-9-]+)\b[^>]*\bid\s*=\s*['\"]([^'\"]+)['\"]", re.IGNORECASE)


def estimate_tokens(text: str) -> int:
    """Fast character-based token estimate (~4 chars per token)."""
    if not text:
        return 0
    return max(1, len(text) // 4)


def format_line_numbered(content: str, max_lines: int | None = None) -> str:
    """Format file content with L0001-style line prefixes for unambiguous line references."""
    if not content:
        return ""
    lines = content.splitlines()
    total = len(lines)
    truncated = False
    if max_lines is not None and max_lines > 0 and total > max_lines:
        lines = lines[:max_lines]
        truncated = True
    width = max(4, len(str(total)))
    formatted = [f"L{idx:0{width}d}: {line}" for idx, line in enumerate(lines, start=1)]
    if truncated:
        formatted.append(f"... [truncated after {max_lines}/{total} lines]")
    return "\n".join(formatted)


def _line_from_offset(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _extract_python_ast(content: str) -> list[dict]:
    tree = ast.parse(content)
    items: list[dict] = []

    def visit_body(nodes: list[ast.stmt], prefix: str = "") -> None:
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                items.append(
                    {
                        "kind": "class",
                        "name": f"{prefix}{node.name}",
                        "line": node.lineno,
                        "end_line": getattr(node, "end_lineno", node.lineno),
                    }
                )
                visit_body(node.body, prefix=f"{prefix}{node.name}.")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                kind = "method" if prefix else "function"
                decorators = []
                for dec in node.decorator_list:
                    try:
                        decorators.append(ast.unparse(dec))
                    except Exception:
                        continue
                entry = {
                    "kind": kind,
                    "name": f"{prefix}{node.name}",
                    "line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                }
                if decorators:
                    entry["decorators"] = decorators[:3]
                items.append(entry)

    visit_body(tree.body)
    return items


def extract_file_outline(file_path: Path | str, content: str) -> list[dict]:
    """Extract classes, functions, handlers, routes, CSS selectors, or HTML IDs with line numbers."""
    path = Path(file_path)
    ext = path.suffix.lower()

    if ext == ".py":
        try:
            return _extract_python_ast(content)
        except SyntaxError:
            return [
                {
                    "kind": "class" if m.group(1) == "class" else "function",
                    "name": m.group(2),
                    "line": _line_from_offset(content, m.start()),
                    "end_line": _line_from_offset(content, m.start()),
                }
                for m in PY_FALLBACK_RE.finditer(content)
            ]

    items: list[dict] = []
    if ext in {".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"}:
        for kind, pattern in JS_PATTERNS:
            for m in pattern.finditer(content):
                name = f"{m.group(1).upper()} {m.group(2)}" if kind == "route" else m.group(1)
                line = _line_from_offset(content, m.start())
                items.append({"kind": kind, "name": name, "line": line, "end_line": line})
    elif ext == ".gd":
        for kind, pattern in GD_PATTERNS:
            for m in pattern.finditer(content):
                line = _line_from_offset(content, m.start())
                items.append({"kind": kind, "name": m.group(1), "line": line, "end_line": line})
    elif ext in {".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"}:
        for kind, pattern in CPP_PATTERNS:
            for m in pattern.finditer(content):
                line = _line_from_offset(content, m.start())
                items.append({"kind": kind, "name": m.group(1), "line": line, "end_line": line})
    elif ext == ".css":
        for m in CSS_SELECTOR_RE.finditer(content):
            selector = " ".join(m.group(1).split())
            if selector:
                line = _line_from_offset(content, m.start())
                items.append({"kind": "selector", "name": selector[:80], "line": line, "end_line": line})
    elif ext in {".html", ".htm"}:
        for m in HTML_ID_RE.finditer(content):
            line = _line_from_offset(content, m.start())
            items.append({"kind": "dom_id", "name": f"#{m.group(2)} (<{m.group(1)}>)", "line": line, "end_line": line})

    items.sort(key=lambda item: (item["line"], item["name"]))
    return items


def format_outline_summary(rel_path: str, content: str, max_items: int = 40) -> str:
    """Format a compact symbol outline block for one file."""
    symbols = extract_file_outline(Path(rel_path), content)
    if not symbols:
        return ""
    lines = [f"### `{rel_path}`"]
    for item in symbols[:max_items]:
        start = item["line"]
        end = item.get("end_line", start)
        loc = f"L{start}-L{end}" if end and end > start else f"L{start}"
        dec = f" [{', '.join(item['decorators'])}]" if item.get("decorators") else ""
        lines.append(f"- `{loc}` `{item['kind']}` `{item['name']}`{dec}")
    if len(symbols) > max_items:
        lines.append(f"- ... ({len(symbols) - max_items} symbols omitted)")
    return "\n".join(lines)
