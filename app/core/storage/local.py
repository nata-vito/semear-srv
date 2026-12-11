from pathlib import Path

from app.core.config import get_settings
from app.core.storage.base import StorageProvider, StoredObject


class LocalStorageProvider(StorageProvider):
    """Zero-dependency local filesystem storage for development."""

    def __init__(self, base_dir: str | None = None) -> None:
        settings = get_settings()
        self.base_path = Path(base_dir or settings.LOCAL_STORAGE_PATH).resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, key: str) -> Path:
        clean_key = key.lstrip("/\\")
        target = (self.base_path / clean_key).resolve()
        if not str(target).startswith(str(self.base_path)):
            raise ValueError("Invalid storage key path traversal detected.")
        return target

    async def upload(self, key: str, data: bytes, content_type: str) -> StoredObject:
        target = self._safe_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return StoredObject(key=key, content_type=content_type, size_bytes=len(data))

    async def get_presigned_url(self, key: str, expires_in_seconds: int = 300) -> str:
        return f"/api/v1/storage/local/{key.lstrip('/')}"

    async def delete(self, key: str) -> None:
        target = self._safe_path(key)
        if target.exists():
            target.unlink()
