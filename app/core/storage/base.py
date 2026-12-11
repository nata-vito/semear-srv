from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class StoredObject:
    key: str
    content_type: str
    size_bytes: int


class StorageProvider(ABC):
    """Abstract storage provider supporting local disk (dev) and S3/R2/Supabase Storage (prod)."""

    @abstractmethod
    async def upload(self, key: str, data: bytes, content_type: str) -> StoredObject:
        raise NotImplementedError

    @abstractmethod
    async def get_presigned_url(self, key: str, expires_in_seconds: int = 300) -> str:
        raise NotImplementedError

    @abstractmethod
    async def delete(self, key: str) -> None:
        raise NotImplementedError
