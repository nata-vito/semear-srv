from app.core.config import get_settings
from app.core.storage.base import StorageProvider
from app.core.storage.local import LocalStorageProvider


def get_storage_provider() -> StorageProvider:
    """Factory selecting LocalStorageProvider (dev) or S3-compatible provider (prod)."""
    settings = get_settings()
    if settings.STORAGE_BACKEND.lower() == "s3":
        from app.core.storage.s3 import S3StorageProvider

        return S3StorageProvider()
    return LocalStorageProvider(base_dir=settings.LOCAL_STORAGE_PATH)
