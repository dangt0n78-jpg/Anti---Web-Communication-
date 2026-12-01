"""Prompt compilers for Stage 1 (Gemini Web Planning) and Stage 2 (Antigravity Execution)."""

from __future__ import annotations

import re
from pathlib import Path

from app.code_indexer import estimate_tokens

WORKFLOW_MODES: dict[str, dict[str, str]] = {
    "architecture": {
        "label": "Giải pháp kiến trúc",
        "goal": (
            "Phân tích bài toán, đề xuất phương án kiến trúc rõ ràng, đánh đổi giữa các lựa chọn, "
            "cấu trúc module/file và kế hoạch triển khai từng bước."
        ),
        "focus": (
            "- Xác định kiến trúc tối ưu, luồng dữ liệu, ranh giới module và interface chính.\n"
            "- Nêu rõ các file cần tạo mới hoặc sửa đổi, tránh làm thay đổi dư thừa.\n"
            "- Chỉ ra rủi ro kỹ thuật và cách kiểm chứng sau khi code."
        ),
    },
    "explain": {
        "label": "Giải thích code",
        "goal": (
            "Giải thích chi tiết luồng hoạt động của codebase/đoạn code đính kèm, "
            "vai trò từng thành phần và chỉ ra điểm dễ gây lỗi nếu muốn chỉnh sửa."
        ),
        "focus": (
            "- Tóm tắt luồng chạy end-to-end từ điểm vào đến kết quả.\n"
            "- Giải thích rõ trách nhiệm từng file/hàm quan trọng.\n"
            "- Nếu người dùng có yêu cầu thay đổi kèm theo, lập kế hoạch sửa an toàn."
        ),
    },
    "long_doc": {
        "label": "Đọc tài liệu dài",
        "goal": (
            "Đọc, tổng hợp tài liệu/spec dài, trích xuất toàn bộ yêu cầu kỹ thuật, "
            "ràng buộc nghiệp vụ và chuyển hóa thành danh sách việc cần làm cụ thể."
        ),
        "focus": (
            "- Tóm tắt yêu cầu cốt lõi, input/output, edge cases và điều kiện biên.\n"
            "- Liệt kê rõ các điểm còn mơ hồ cần chốt trước khi code.\n"
            "- Chuyển các yêu cầu đã rõ thành checklist triển khai cho lập trình viên."
        ),
    },
    "debug_log": {
        "label": "Tìm nguyên nhân bug từ log lỗi",
        "goal": (
            "Phân tích log lỗi và ngữ cảnh code liên quan để tìm đúng nguyên nhân gốc (root cause), "
            "giải thích vì sao lỗi xảy ra và đưa ra bản vá tối thiểu, an toàn."
        ),
        "focus": (
            "- Truy vết chính xác dòng gây lỗi, điều kiện kích hoạt và giả thuyết loại trừ.\n"
            "- Đề xuất hướng sửa triệt để thay vì chữa triệu chứng.\n"
            "- Nêu rõ test/lệnh cần chạy để xác nhận bug đã hết hoàn toàn."
        ),
    },
    "ideate": {
        "label": "Phác thảo ý tưởng",
        "goal": (
            "Brainstorm các phương án khả thi, chọn ra hướng MVP gọn và hiệu quả nhất, "
            "sau đó phác thảo kế hoạch triển khai thực tế."
        ),
        "focus": (
            "- Đưa ra 2–3 hướng tiếp cận kèm ưu/nhược điểm ngắn gọn.\n"
            "- Chọn 1 phương án đề xuất tốt nhất (MVP) và phác thảo cấu trúc file/tính năng.\n"
            "- Đóng gói thành kế hoạch thực thi cụ thể để đưa sang agent lập trình."
        ),
    },
}

PLAN_START_MARKER = "=== ANTIGRAVITY EXECUTION PLAN ==="
PLAN_END_MARKER = "=== END EXECUTION PLAN ==="

REQUIRED_PLAN_SECTIONS = [
    ("Mục tiêu thực thi", ("mục tiêu thực thi", "mục tiêu")),
    ("Phạm vi file cần tác động", ("phạm vi file", "file cần tác động", "files to modify")),
    ("Các bước triển khai cụ thể", ("các bước triển khai", "bước thực hiện", "implementation steps")),
    ("Lệnh kiểm tra / Verify sau khi sửa", ("lệnh kiểm tra", "verify", "kiểm thử")),
]


def compile_gemini_plan_prompt(
    mode: str,
    user_task: str,
    project_tree: str = "",
    outline_markdown: str = "",
    context_markdown: str = "",
    git_delta_markdown: str = "",
    verify_output_markdown: str = "",
    extra_notes: str = "",
    use_bundle_file: bool = False,
    context_mode: str = "smart",
) -> dict:
    """Build a structured Zero-Discovery planning prompt designed for Gemini Web (Stage 1)."""
    if mode not in WORKFLOW_MODES:
        raise ValueError(f"Chế độ không hợp lệ: {mode}")

    clean_task = user_task.strip()
    if not clean_task:
        raise ValueError("Vui lòng nhập yêu cầu hoặc câu hỏi cần Gemini Web xử lý.")

    cfg = WORKFLOW_MODES[mode]

    sections: list[str] = [
        f"# VAI TRÒ & MỤC TIÊU ({cfg['label'].upper()})",
        cfg["goal"],
        "",
        "## Yêu cầu của tôi",
        clean_task,
        "",
        "## Trọng tâm phân tích",
        cfg["focus"],
    ]

    if use_bundle_file:
        if context_markdown or outline_markdown or git_delta_markdown:
            sections.extend(
                [
                    "",
                    "## Ngữ cảnh mã nguồn đính kèm",
                    f"(Chế độ ngữ cảnh `{context_mode}`: đã xuất file `GEMINI_CONTEXT.md` — hãy đọc file đó trước khi kết luận.)",
                ]
            )
            if extra_notes.strip():
                sections.extend(["", "## Log lỗi / Tài liệu / Ghi chú bổ sung", extra_notes.strip()])
        elif extra_notes.strip():
            sections.extend(
                [
                    "",
                    "## Tài liệu / Log dài đính kèm",
                    "(Tôi đã đính kèm toàn bộ tài liệu/log trong file `GEMINI_CONTEXT.md` — hãy đọc file đó trước khi kết luận.)",
                ]
            )
        if project_tree.strip():
            sections.extend(["", "## Cấu trúc thư mục", f"```text\n{project_tree.strip()}\n```"])
    else:
        if extra_notes.strip():
            sections.extend(["", "## Log lỗi / Tài liệu / Ghi chú bổ sung", extra_notes.strip()])
        if project_tree.strip():
            sections.extend(["", "## Cấu trúc thư mục", f"```text\n{project_tree.strip()}\n```"])
        if outline_markdown.strip():
            sections.extend(["", "## Bản đồ Symbol (Outline)", outline_markdown.strip()])
        if context_markdown.strip():
            sections.extend(["", "## Nội dung file trọng tâm (có số dòng L0001:)", context_markdown.strip()])
        if git_delta_markdown.strip():
            sections.extend(["", "## Git Delta", git_delta_markdown.strip()])

    if verify_output_markdown.strip():
        sections.extend(["", "## Kết quả Verify / Lỗi gần nhất", verify_output_markdown.strip()])

    sections.extend(
        [
            "",
            "## YÊU CẦU ĐỊNH DẠNG ĐẦU RA (BẮT BUỘC)",
            "1. Phần trên: Trình bày phân tích/giải thích ngắn gọn, rõ ràng cho tôi đọc.",
            "2. Cuối câu trả lời: BẮT BUỘC tạo một khối chốt phương án nằm giữa đúng 2 thẻ đánh dấu sau "
            "(mỗi thẻ nằm trên 1 dòng riêng) để chuyển sang Antigravity sửa code trực tiếp mà KHÔNG phải dò lại repo:",
            "- **Bắt buộc chỉ rõ:** đường dẫn file chính xác, tên hàm/class/method và khoảng số dòng (`L0001`) dự kiến sửa, cùng **1 lệnh verify cụ thể**.",
            "",
            "```markdown",
            PLAN_START_MARKER,
            "## Mục tiêu thực thi",
            "<1-2 câu tóm tắt chính xác việc cần làm>",
            "",
            "## Phạm vi file cần tác động",
            "- `<đường/dẫn/file_1>`: <làm gì ở hàm/dòng nào>",
            "- `<đường/dẫn/file_2>`: <làm gì>",
            "",
            "## Các bước triển khai cụ thể",
            "1. <Bước 1: mô tả kỹ thuật chính xác, tên file, hàm/class và số dòng cần sửa>",
            "2. <Bước 2: ...>",
            "",
            "## Ràng buộc & Edge cases cần giữ",
            "- <Ràng buộc quan trọng>",
            "",
            "## Lệnh kiểm tra / Verify sau khi sửa",
            "- `<1 lệnh test / build / lint cụ thể>`",
            PLAN_END_MARKER,
            "```",
        ]
    )

    prompt = "\n".join(sections).strip()
    tokens = estimate_tokens(prompt)
    return {
        "prompt": prompt,
        "mode": mode,
        "mode_label": cfg["label"],
        "char_count": len(prompt),
        "approx_tokens": tokens,
        "estimated_tokens": tokens,
    }


def _strip_outer_code_fence(text: str) -> str:
    cleaned = text.strip()
    cleaned = re.sub(r"^```[a-zA-Z0-9_-]*[ \t]*\r?\n?", "", cleaned)
    cleaned = re.sub(r"\r?\n?```[ \t]*$", "", cleaned)
    return cleaned.strip()


def _detect_missing_sections(plan_text: str) -> list[str]:
    lowered = plan_text.lower()
    missing: list[str] = []
    for display_name, aliases in REQUIRED_PLAN_SECTIONS:
        if not any(alias in lowered for alias in aliases):
            missing.append(display_name)
    return missing


def _extract_suggested_verify_cmd(plan_text: str) -> str:
    verify_section_re = re.compile(
        r"##\s*[^\n]*(?:lệnh kiểm tra|verify|kiểm thử)[^\n]*\n(.*?)(?=\n##\s|\Z)",
        re.IGNORECASE | re.DOTALL,
    )
    sec_match = verify_section_re.search(plan_text)
    search_space = sec_match.group(1) if sec_match else plan_text

    for cmd_match in re.finditer(r"`([^`\n]{3,160})`", search_space):
        candidate = cmd_match.group(1).strip()
        if any(
            candidate.lower().startswith(prefix)
            for prefix in ("pytest", "python", "py ", "npm ", "pnpm ", "yarn ", "npx ", "uv ", "ruff", "mypy", "cargo ", "go ")
        ) or ("test" in candidate.lower() and " " in candidate):
            return candidate

    if sec_match:
        for line in search_space.splitlines():
            stripped = line.strip().lstrip("-*").strip().strip("`")
            if stripped and not stripped.startswith("<"):
                return stripped[:160]
    return ""


def extract_execution_plan(raw_text: str) -> dict:
    """Extract the execution plan between markers, validate sections, and infer verify command."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Vui lòng dán nội dung kế hoạch / câu trả lời từ Gemini Web.")

    standalone_re = re.compile(
        r"^[ \t]*===[ \t]*ANTIGRAVITY EXECUTION PLAN[ \t]*===[ \t]*\r?\n(.*)"
        r"^[ \t]*===[ \t]*END EXECUTION PLAN[ \t]*===[ \t]*$",
        re.MULTILINE | re.DOTALL,
    )
    matches = list(standalone_re.finditer(text))
    found = False
    if matches:
        inner = matches[-1].group(1)
        last_start = re.search(
            r"^[ \t]*===[ \t]*ANTIGRAVITY EXECUTION PLAN[ \t]*===[ \t]*\r?\n",
            inner,
            re.MULTILINE,
        )
        while last_start:
            inner = inner[last_start.end():]
            last_start = re.search(
                r"^[ \t]*===[ \t]*ANTIGRAVITY EXECUTION PLAN[ \t]*===[ \t]*\r?\n",
                inner,
                re.MULTILINE,
            )
        plan_text = _strip_outer_code_fence(inner)
        found = True
    else:
        start_idx = text.rfind(PLAN_START_MARKER)
        end_idx = text.rfind(PLAN_END_MARKER)
        if start_idx != -1 and end_idx > start_idx:
            inner = text[start_idx + len(PLAN_START_MARKER):end_idx]
            plan_text = _strip_outer_code_fence(inner)
            found = True
        else:
            plan_text = _strip_outer_code_fence(text)

    missing_sections = _detect_missing_sections(plan_text)
    suggested_verify_cmd = _extract_suggested_verify_cmd(plan_text)
    return {
        "found": found,
        "plan_text": plan_text,
        "missing_sections": missing_sections,
        "suggested_verify_cmd": suggested_verify_cmd,
    }


def compile_antigravity_handoff(
    plan_text: str,
    strict_mode: bool = True,
    plan_file_ref: str = "",
) -> str:
    """Attach Antigravity Usage-Saver Guardrails around a pre-approved plan."""
    clean_plan = plan_text.strip()
    if not clean_plan:
        raise ValueError("Nội dung kế hoạch không được để trống.")

    if strict_mode:
        guardrails = (
            "[ANTIGRAVITY USAGE-SAVER GUARDRAILS]\n"
            "1. Chỉ đọc và sửa đúng các file nằm trong phạm vi kế hoạch; CẤM quét toàn repo hoặc đọc thêm file ngoài phạm vi trừ khi gặp lỗi import trực tiếp.\n"
            "2. Gộp chỉnh sửa theo từng file (batch edits) để giảm số lượt tool-call.\n"
            "3. Chạy đúng lệnh verify tối đa 2 lần; nếu vẫn lỗi thì DỪNG ngay và trả nguyên log lỗi gốc về cho Planner (Gemini Web) thay vì tự đoán sửa thử sai nhiều vòng."
        )
    else:
        guardrails = (
            "[ANTIGRAVITY EXECUTION INSTRUCTIONS]\n"
            "Thực thi bám sát phạm vi file và các bước trong kế hoạch, chạy đầy đủ lệnh verify sau khi sửa và báo kết quả thực tế."
        )

    if plan_file_ref:
        return (
            f"{plan_file_ref} Thực hiện đúng kế hoạch trong file này.\n\n"
            f"{guardrails}"
        )

    return (
        "# EXECUTION PLAN (From Gemini Web Planning)\n\n"
        f"{guardrails}\n\n"
        "---\n\n"
        f"{clean_plan}"
    )


def compile_antigravity_brief(
    gemini_output: str,
    project_path: str = "",
    execution_style: str = "strict",
    save_to_project: bool = True,
) -> dict:
    """Compile Gemini Web output into a lean, quota-saving Antigravity execution brief."""
    parsed = extract_execution_plan(gemini_output)
    strict_mode = execution_style == "strict"
    plan_doc = compile_antigravity_handoff(parsed["plan_text"], strict_mode=strict_mode)

    saved_plan_path = ""
    if save_to_project and project_path.strip():
        root = Path(project_path).expanduser().resolve()
        if root.exists() and root.is_dir():
            out_dir = root / ".communicate"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / "EXECUTION_PLAN.md"
            out_file.write_text(plan_doc + "\n", encoding="utf-8")
            saved_plan_path = str(out_file)

    if saved_plan_path:
        antigravity_prompt = compile_antigravity_handoff(
            parsed["plan_text"],
            strict_mode=strict_mode,
            plan_file_ref="@.communicate/EXECUTION_PLAN.md",
        )
    else:
        antigravity_prompt = plan_doc

    tokens = estimate_tokens(antigravity_prompt)
    return {
        "found": parsed["found"],
        "used_structured_markers": parsed["found"],
        "missing_sections": parsed["missing_sections"],
        "suggested_verify_cmd": parsed["suggested_verify_cmd"],
        "plan_text": parsed["plan_text"],
        "extracted_plan_markdown": plan_doc,
        "antigravity_prompt": antigravity_prompt,
        "handoff_prompt": antigravity_prompt,
        "standalone_prompt": plan_doc,
        "saved_plan_path": saved_plan_path,
        "char_count": len(antigravity_prompt),
        "approx_tokens": tokens,
        "estimated_tokens": tokens,
    }
