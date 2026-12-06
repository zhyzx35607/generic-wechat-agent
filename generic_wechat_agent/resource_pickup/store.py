from __future__ import annotations

import re
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

from G4W.core.storage import JsonStore


_LIST_COMMANDS = {"资料", "资料列表", "领取列表", "可领取资料", "资料目录"}
_RESERVED_KEYWORDS = _LIST_COMMANDS | {
    "预约", "预约服务", "我的预约", "查询预约", "查看预约", "取消", "取消预约",
    "查单", "人工", "客服", "人工客服", "真人客服", "评价", "反馈", "评分", "满意度",
}
_MAX_FILE_BYTES = 25 * 1024 * 1024


@contextmanager
def _exclusive_file_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lock_file:
        try:
            import fcntl
        except ImportError:
            yield
        else:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class ResourcePickupStore:
    """将资料、上下架状态和领取次数保存在应用状态目录。"""

    def __init__(self, state_dir: str | Path) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.files_dir = self.state_dir / "resource-pickup" / "files"
        self._store = JsonStore(self.state_dir / "resource-pickup.json", {"resources": [], "claim_requests": []})
        self._transaction_lock = self.state_dir / "resource-pickup.lock"
        self._lock = threading.RLock()

    def list_resources(self) -> list[dict]:
        resources = self._store.read().get("resources", [])
        return sorted((dict(item) for item in resources), key=lambda item: item.get("created_at", ""), reverse=True)

    def create_link(self, name: str, description: str, keyword: str, download_url: str) -> dict:
        normalized = self._metadata(name, description, keyword)
        url = self._url(download_url)
        now = self._now()
        resource = {
            "id": uuid.uuid4().hex,
            **normalized,
            "delivery_type": "link",
            "file_name": "",
            "file_path": "",
            "download_url": url,
            "active": True,
            "claim_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        self._add(resource)
        return dict(resource)

    def create_upload(
        self, name: str, description: str, keyword: str, file_name: str, content: bytes,
    ) -> dict:
        normalized = self._metadata(name, description, keyword)
        safe_name = self._filename(file_name)
        if not isinstance(content, bytes) or not content:
            raise ValueError("请选择非空文件。")
        if len(content) > _MAX_FILE_BYTES:
            raise ValueError("文件不能超过 25 MB。")

        resource_id = uuid.uuid4().hex
        relative_path = Path("resource-pickup") / "files" / resource_id / safe_name
        target = (self.state_dir / relative_path).resolve()
        if self.files_dir not in target.parents:
            raise ValueError("文件名无效。")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        temporary.write_bytes(content)
        temporary.replace(target)
        now = self._now()
        resource = {
            "id": resource_id,
            **normalized,
            "delivery_type": "file",
            "file_name": safe_name,
            "file_path": relative_path.as_posix(),
            "download_url": "",
            "active": True,
            "claim_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        try:
            self._add(resource)
        except Exception:
            target.unlink(missing_ok=True)
            target.parent.rmdir()
            raise
        return dict(resource)

    def publish(self, resource_id: str) -> dict:
        return self._set_active(resource_id, True)

    def unpublish(self, resource_id: str) -> dict:
        return self._set_active(resource_id, False)

    def update(
        self,
        resource_id: str,
        name: str,
        description: str,
        keyword: str,
        download_url: str | None = None,
    ) -> dict:
        normalized = self._metadata(name, description, keyword)
        url = self._url(download_url) if download_url is not None else None
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            resources = state.get("resources", [])
            resource = next((item for item in resources if item.get("id") == resource_id), None)
            if resource is None:
                raise KeyError(f"未找到资料：{resource_id}")
            self._ensure_unique_keyword(resources, normalized["keyword"], exclude_id=resource_id)
            if resource.get("delivery_type") == "link":
                if url is None:
                    raise ValueError("链接资料必须提供下载链接。")
                resource["download_url"] = url
            elif url is not None:
                raise ValueError("上传文件资料不能设置下载链接。")
            resource.update(normalized)
            resource["updated_at"] = self._now()
            self._store.write(state)
            return dict(resource)

    def get_active_resource(self, resource_id: str) -> dict | None:
        resource = next((item for item in self.list_resources() if item.get("id") == resource_id), None)
        return resource if resource and resource.get("active") else None

    def file_path(self, resource: dict) -> Path:
        relative = Path(str(resource.get("file_path") or ""))
        path = (self.state_dir / relative).resolve()
        if self.files_dir not in path.parents or not path.is_file():
            raise FileNotFoundError("资料文件不存在。")
        return path

    def handle_message(self, text: str, request_id: str = "") -> dict | None:
        message = str(text or "").strip()
        normalized = message.casefold()
        if normalized in _LIST_COMMANDS:
            active = [item for item in self.list_resources() if item.get("active")]
            if not active:
                reply = "目前没有已上架的资料。"
            else:
                lines = ["可领取资料："]
                lines.extend(f"{item['name']}（发送关键词：{item['keyword']}）" for item in active)
                lines.append("发送对应关键词即可领取。")
                reply = "\n".join(lines)
            return {"kind": "list", "reply": reply}

        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            resources = state.get("resources", [])
            resource = next(
                (
                    item for item in resources
                    if item.get("active") and str(item.get("keyword", "")).casefold() == normalized
                ),
                None,
            )
            if resource is None:
                return None

            request_key = str(request_id or "").strip()
            handled = state.setdefault("claim_requests", [])
            if not request_key or request_key not in handled:
                resource["claim_count"] = int(resource.get("claim_count", 0)) + 1
                resource["updated_at"] = self._now()
                if request_key:
                    handled.append(request_key)
                    del handled[:-2000]
                self._store.write(state)

            if resource.get("delivery_type") == "file":
                try:
                    path = self.file_path(resource)
                except FileNotFoundError:
                    return {
                        "kind": "file",
                        "reply": "这份资料文件暂时无法读取，请稍后再试。",
                        "resource_id": resource["id"],
                    }
                reply = f"已为您领取《{resource['name']}》。"
                if resource.get("description"):
                    reply += f"\n说明：{resource['description']}"
                reply += "\n文件将通过微信发送。"
                return {
                    "kind": "file", "reply": reply,
                    "resource_id": resource["id"], "file_path": str(path),
                    "name": resource["name"], "description": resource.get("description", ""),
                }

            reply = f"《{resource['name']}》"
            if resource.get("description"):
                reply += f"\n说明：{resource['description']}"
            reply += f"\n下载链接：{resource['download_url']}"
            return {"kind": "link", "reply": reply, "resource_id": resource["id"]}

    def _add(self, resource: dict) -> None:
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            self._ensure_unique_keyword(state.get("resources", []), resource["keyword"])
            state.setdefault("resources", []).append(resource)
            self._store.write(state)

    def _set_active(self, resource_id: str, active: bool) -> dict:
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            for item in state.get("resources", []):
                if item.get("id") == resource_id:
                    item["active"] = active
                    item["updated_at"] = self._now()
                    self._store.write(state)
                    return dict(item)
        raise KeyError(f"未找到资料：{resource_id}")

    @classmethod
    def _metadata(cls, name: str, description: str, keyword: str) -> dict:
        return {
            "name": cls._text(name, "资料名称", 120),
            "description": cls._text(description, "资料说明", 2000, optional=True),
            "keyword": cls._keyword(keyword),
        }

    @staticmethod
    def _text(value: str, label: str, limit: int, *, optional: bool = False) -> str:
        if not isinstance(value, str):
            raise ValueError(f"{label}必须是文本。")
        result = value.strip()
        if label == "资料说明":
            result = result.replace("\r\n", "\n").replace("\r", "\n")
        if not result and optional:
            return ""
        invalid_control = any(
            ord(char) < 32 and not (label == "资料说明" and char in "\n\t")
            for char in result
        )
        if not result or len(result) > limit or invalid_control:
            raise ValueError(f"{label}长度须为 1 到 {limit} 个字符。")
        return result

    @classmethod
    def _keyword(cls, value: str) -> str:
        result = cls._text(value, "领取关键词", 80)
        if (
            result.casefold() in _RESERVED_KEYWORDS
            or result.startswith("/")
            or result.isdecimal()
            or "预约" in result
            or result.casefold().startswith("查单")
        ):
            raise ValueError("该关键词与现有微信指令冲突，请更换关键词。")
        return result

    @staticmethod
    def _ensure_unique_keyword(
        resources: list[dict], keyword: str, *, exclude_id: str = "",
    ) -> None:
        folded = keyword.casefold()
        if any(
            item.get("id") != exclude_id and str(item.get("keyword", "")).casefold() == folded
            for item in resources
        ):
            raise ValueError("领取关键词已被使用，请设置唯一关键词。")

    @staticmethod
    def _url(value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("下载链接必须是文本。")
        result = value.strip()
        parts = urlsplit(result)
        if len(result) > 2000 or parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("下载链接必须是可访问的 HTTP 或 HTTPS 地址。")
        if any(ord(char) < 32 for char in result):
            raise ValueError("下载链接格式无效。")
        return result

    @staticmethod
    def _filename(value: str) -> str:
        candidate = PureWindowsPath(str(value or "")).name
        candidate = Path(candidate).name
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", candidate).strip(" .")
        if not safe or safe in {".", ".."}:
            raise ValueError("文件名无效。")
        return safe[:180]

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")
