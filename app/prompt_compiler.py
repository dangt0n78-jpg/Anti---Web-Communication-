"""Prompt compilers for Stage 1 (Gemini Web Planning) and Stage 2 (Antigravity Execution)."""

from __future__ import annotations

import re
from pathlib import Path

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


def compile_gemini_plan_prompt(
    mode: str,
    user_task: str,
    project_tree: str = "",
    context_markdown: str = "",
    extra_notes: str = "",
    use_bundle_file: bool = False,
) -> dict:
    """Build a structured planning prompt designed for Gemini Web (Stage 1)."""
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
        if context_markdown.strip():
            sections.extend(
                [
                    "",
                    "## Ngữ cảnh mã nguồn / tài liệu đính kèm",
                    "(Tôi đã đính kèm file `GEMINI_CONTEXT.md` kèm theo tin nhắn này — hãy đọc file đó trước khi kết luận.)",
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
    else:
        if extra_notes.strip():
            sections.extend(["", "## Log lỗi / Tài liệu / Ghi chú bổ sung", extra_notes.strip()])
        if project_tree.strip():
            sections.extend(["", "## Cấu trúc thư mục dự án", f"```text\n{project_tree.strip()}\n```"])
        if context_markdown.strip():
            sections.extend(["", "## Ngữ cảnh mã nguồn / tài liệu liên quan", context_markdown.strip()])

    if use_bundle_file and project_tree.strip():
        sections.extend(["", "## Cấu trúc thư mục dự án", f"```text\n{project_tree.strip()}\n```"])

    sections.extend(
        [
            "",
            "## YÊU CẦU ĐỊNH DẠNG ĐẦU RA (BẮT BUỘC)",
            "1. Phần trên: Trình bày phân tích/giải thích ngắn gọn, rõ ràng cho tôi đọc.",
            "2. Cuối câu trả lời: BẮT BUỘC tạo một khối chốt phương án nằm giữa đúng 2 thẻ đánh dấu sau "
            "để tôi chuyển sang agent thực thi (Antigravity) sửa code ngay mà không phải suy luận lại:",
            "",
            "```markdown",
            PLAN_START_MARKER,
            "## Mục tiêu thực thi",
            "<1-2 câu tóm tắt chính xác việc cần làm>",
            "",
            "## Phạm vi file cần tác động",
            "- `<đường/dẫn/file_1>`: <làm gì>",
            "- `<đường/dẫn/file_2>`: <làm gì>",
            "",
            "## Các bước triển khai cụ thể",
            "1. <Bước 1: mô tả kỹ thuật chính xác, tên hàm/class/logic cần sửa>",
            "2. <Bước 2: ...>",
            "",
            "## Ràng buộc & Edge cases cần giữ",
            "- <Ràng buộc quan trọng>",
            "",
            "## Lệnh kiểm tra / Verify sau khi sửa",
            "- `<lệnh test / build / lint>`",
            PLAN_END_MARKER,
            "```",
        ]
    )

    prompt = "\n".join(sections).strip()
    return {
        "prompt": prompt,
        "mode": mode,
        "mode_label": cfg["label"],
        "char_count": len(prompt),
        "approx_tokens": max(1, len(prompt) // 4),
    }


def extract_execution_plan(gemini_output: str) -> tuple[str, bool]:
    """Extract the structured execution plan block if Gemini followed the markers."""
    text = gemini_output.strip()
    if not text:
        raise ValueError("Vui lòng dán nội dung kế hoạch / câu trả lời từ Gemini Web.")

    pattern = re.compile(
        re.escape(PLAN_START_MARKER) + r"(.*?)" + re.escape(PLAN_END_MARKER),
        re.DOTALL,
    )
    match = pattern.search(text)
    if match:
        extracted = match.group(1).strip()
        # Strip accidental wrapping markdown fences if Gemini nested them.
        extracted = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", extracted)
        extracted = re.sub(r"\s*```$", "", extracted)
        return extracted.strip(), True

    return text, False


def compile_antigravity_brief(
    gemini_output: str,
    project_path: str = "",
    execution_style: str = "strict",
    save_to_project: bool = True,
) -> dict:
    """Compile Gemini Web output into a lean, quota-saving Antigravity execution brief."""
    extracted_plan, used_markers = extract_execution_plan(gemini_output)

    if execution_style == "strict":
        directive = (
            "Kế hoạch kỹ thuật dưới đây ĐÃ ĐƯỢC CHỐT qua bước phân tích trước. "
            "Hãy thực thi THẲNG theo kế hoạch này:\n"
            "- KHÔNG mở rộng phạm vi, KHÔNG tái thiết kế lại từ đầu, KHÔNG đọc lan man các file ngoài phạm vi trừ khi thực sự cần thiết.\n"
            "- Nếu gặp mâu thuẫn kỹ thuật rõ ràng với code thực tế khiến không thể làm theo kế hoạch, hãy dừng lại và báo ngắn gọn điểm vướng.\n"
            "- Giữ suy luận ở mức gọn nhẹ (Low/Medium), ưu tiên sửa code chính xác và chạy lệnh kiểm tra thực tế."
        )
    else:
        directive = (
            "Thực thi kế hoạch kỹ thuật dưới đây vào mã nguồn hiện tại:\n"
            "- Bám sát phạm vi file và các bước đã liệt kê.\n"
            "- Sau khi sửa xong, chạy đầy đủ các lệnh kiểm tra/test được nêu (hoặc test liên quan) và báo cáo kết quả thực tế."
        )

    plan_doc = "\n".join(
        [
            "# EXECUTION PLAN (From Gemini Web Planning)",
            "",
            "## Nguyên tắc thực thi (Tiết kiệm Quota)",
            directive,
            "",
            "---",
            "",
            extracted_plan,
        ]
    ).strip()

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
        antigravity_prompt = (
            "@.communicate/EXECUTION_PLAN.md Thực hiện đúng kế hoạch trong file này. "
            "Không cần phân tích lại từ đầu; sửa thẳng các file được chỉ định, chạy lệnh verify và báo kết quả ngắn gọn."
        )
    else:
        antigravity_prompt = plan_doc

    return {
        "used_structured_markers": used_markers,
        "extracted_plan_markdown": plan_doc,
        "antigravity_prompt": antigravity_prompt,
        "standalone_prompt": plan_doc,
        "saved_plan_path": saved_plan_path,
        "char_count": len(antigravity_prompt),
        "approx_tokens": max(1, len(antigravity_prompt) // 4),
    }
