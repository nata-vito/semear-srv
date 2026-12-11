import asyncio

from app.core.config import get_settings
from app.core.storage.base import StorageProvider, StoredObject


class S3StorageProvider(StorageProvider):
    """S3-compatible storage provider (Cloudflare R2, Supabase Storage S3, MinIO, AWS S3).

    Requires optional `boto3` package (`pip install boto3`) when STORAGE_BACKEND=s3.
    """

    def __init__(self) -> None:
        import boto3  # type: ignore[import-not-found]

        settings = get_settings()
        self.bucket = settings.S3_BUCKET_NAME
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL or None,
            aws_access_key_id=settings.S3_ACCESS_KEY_ID,
            aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY,
            region_name=settings.S3_REGION,
        )

    async def upload(self, key: str, data: bytes, content_type: str) -> StoredObject:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return StoredObject(key=key, content_type=content_type, size_bytes=len(data))

    async def get_presigned_url(self, key: str, expires_in_seconds: int = 300) -> str:
        return await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_in_seconds,
        )

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(
            self._client.delete_object,
            Bucket=self.bucket,
            Key=key,
        )
