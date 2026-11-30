# Communicate Bridge — Gemini Web Plan → Antigravity Execute

Ứng dụng cục bộ giúp tự động hóa quy trình 2 bước để tiết kiệm tối đa **5h limit** trên Antigravity bằng cách đẩy phần **suy luận & lập kế hoạch** sang **Gemini Web** (`gemini.google.com`):

1. **Bước 1 (Gemini Web — Planning):**
   - Chọn thư mục dự án, quét cây thư mục / file code liên quan / `git diff` hoặc dán log lỗi / tài liệu dài.
   - Chọn 1 trong 5 chế độ: **Giải pháp kiến trúc**, **Giải thích code**, **Đọc tài liệu dài**, **Tìm bug từ log lỗi**, **Phác thảo ý tưởng**.
   - Bấm **Tạo + Copy + Mở Gemini Web** (có tùy chọn xuất `GEMINI_CONTEXT.md` để kéo thả vào Gemini Web khi ngữ cảnh quá dài).
2. **Bước 2 (Antigravity — Execution Only):**
   - Copy câu trả lời từ Gemini Web → bấm **Lấy từ Clipboard** → bấm **Tạo & Copy Lệnh Antigravity**.
   - App lọc lấy phần kế hoạch thực thi, lưu thành `<project>/.communicate/EXECUTION_PLAN.md` và copy câu lệnh siêu gọn (`@.communicate/EXECUTION_PLAN.md ...`) để bạn dán thẳng vào Antigravity thực thi với mức thinking nhẹ (`Low`/`Medium`).

## Cách chạy

- **Cách 1:** Nhấp đúp `start_communicate.bat` (hoặc `start_communicate.pyw` để chạy nền không hiện cửa sổ CMD).
- **Cách 2 (Terminal):**
  ```powershell
  cd C:\Users\admin\OneDrive\Desktop\communicate
  python -m app.server
  ```

## Chạy kiểm tra (Unit Tests)

```powershell
cd C:\Users\admin\OneDrive\Desktop\communicate
python -m unittest discover -s tests -v
```
