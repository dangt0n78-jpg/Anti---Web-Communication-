"""JSON file-based history storage for Plan -> Execute sessions."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")


class SessionStorage:
    """Stores and retrieves workflow session history as JSON files."""

    def __init__(self, history_dir: Path) -> None:
        self.history_dir = history_dir
        self.history_dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, session_id: str) -> Path:
        if not SAFE_ID_RE.match(session_id):
            raise ValueError("Mã phiên không hợp lệ.")
        return self.history_dir / f"{session_id}.json"

    def save_session(self, payload: dict) -> dict:
        session_id = payload.get("id") or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
        record = {
            "id": session_id,
            "created_at": payload.get("created_at") or datetime.now(timezone.utc).isoformat(),
            "title": (payload.get("title") or "Phiên làm việc chưa đặt tên").strip()[:120],
            "mode": payload.get("mode", "architecture"),
            "project_path": payload.get("project_path", ""),
            "user_task": payload.get("user_task", ""),
            "stage1_prompt": payload.get("stage1_prompt", ""),
            "gemini_output": payload.get("gemini_output", ""),
            "antigravity_prompt": payload.get("antigravity_prompt", ""),
            "standalone_prompt": payload.get("standalone_prompt", ""),
            "saved_plan_path": payload.get("saved_plan_path", ""),
        }
        target = self._path_for(session_id)
        target.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        return record

    def list_sessions(self, limit: int = 50) -> list[dict]:
        items: list[dict] = []
        for path in sorted(self.history_dir.glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                items.append(data)
            except (OSError, json.JSONDecodeError):
                continue
            if len(items) >= limit:
                break
        items.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        return items

    def get_session(self, session_id: str) -> dict | None:
        target = self._path_for(session_id)
        if not target.is_file():
            return None
        return json.loads(target.read_text(encoding="utf-8"))

    def delete_session(self, session_id: str) -> bool:
        target = self._path_for(session_id)
        if not target.is_file():
            return False
        target.unlink()
        return True
