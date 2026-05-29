"""MinIO wrapper with simple traffic accounting."""

from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
from typing import Dict, List, Optional

from minio import Minio
from minio.error import S3Error

from .config import MinioConfig


@dataclass
class TrafficCounter:
    requests: int = 0
    bytes_sent: int = 0
    bytes_received: int = 0

    @property
    def total_bytes(self) -> int:
        return self.bytes_sent + self.bytes_received

    def as_dict(self) -> Dict[str, int]:
        return {
            "requests": self.requests,
            "bytes_sent": self.bytes_sent,
            "bytes_received": self.bytes_received,
            "total_bytes": self.total_bytes,
        }


@dataclass
class MinioStorageClient:
    config: MinioConfig
    traffic: TrafficCounter = field(default_factory=TrafficCounter)

    def __post_init__(self) -> None:
        self.client = Minio(
            self.config.endpoint,
            access_key=self.config.access_key,
            secret_key=self.config.secret_key,
            secure=self.config.secure,
        )
        self.bucket = self.config.bucket_name

    def upload_text(self, object_key: str, content: str) -> None:
        payload = content.encode("utf-8")
        self.client.put_object(
            self.bucket,
            object_key,
            BytesIO(payload),
            len(payload),
            content_type="text/plain; charset=utf-8",
        )
        self.traffic.requests += 1
        self.traffic.bytes_sent += len(payload)
        self.traffic.bytes_received += 64

    def list_objects(self, prefix: str) -> List[str]:
        objs = [obj.object_name for obj in self.client.list_objects(self.bucket, prefix=prefix, recursive=True)]
        self.traffic.requests += 1
        self.traffic.bytes_sent += 64
        self.traffic.bytes_received += sum(len(x.encode("utf-8")) for x in objs)
        return sorted(objs)

    def get_text(self, object_key: str) -> str:
        try:
            resp = self.client.get_object(self.bucket, object_key)
            body = resp.read()
            return body.decode("utf-8")
        finally:
            self.traffic.requests += 1
            self.traffic.bytes_sent += len(object_key.encode("utf-8"))
            # approximate response length if read succeeded
            try:
                self.traffic.bytes_received += len(body)  # type: ignore[name-defined]
            except Exception:
                self.traffic.bytes_received += 0
            try:
                resp.close()  # type: ignore[name-defined]
                resp.release_conn()  # type: ignore[name-defined]
            except Exception:
                pass

    def get_text_or_none(self, object_key: str) -> Optional[str]:
        try:
            return self.get_text(object_key)
        except S3Error as e:
            if e.code in {"NoSuchKey", "NoSuchObject", "NoSuchBucket"}:
                return None
            raise

    def copy_object(self, source_key: str, target_key: str) -> None:
        from minio.commonconfig import CopySource

        self.client.copy_object(
            self.bucket,
            target_key,
            CopySource(self.bucket, source_key),
        )
        self.traffic.requests += 1
        self.traffic.bytes_sent += len(source_key.encode("utf-8")) + len(target_key.encode("utf-8"))
        self.traffic.bytes_received += 64

    def delete_object(self, object_key: str) -> None:
        self.client.remove_object(self.bucket, object_key)
        self.traffic.requests += 1
        self.traffic.bytes_sent += len(object_key.encode("utf-8"))
        self.traffic.bytes_received += 32

    def move_object(self, source_key: str, target_key: str) -> None:
        self.copy_object(source_key, target_key)
        self.delete_object(source_key)
