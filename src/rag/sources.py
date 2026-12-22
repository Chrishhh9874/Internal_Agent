"""Where raw documents come from: an S3 bucket or a local folder.

Keys are relative to the source root (for example "support/refund-sop-2025.docx"),
so the first path segment is the department. manifest.json at the root holds
metadata and is not a document, so list_objects skips it.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

MANIFEST_KEY = "manifest.json"


@dataclass(frozen=True)
class SourceObject:
    key: str
    etag: str


class Source(Protocol):
    def list_objects(self) -> list[SourceObject]: ...

    def read(self, key: str) -> bytes:
        """Raise FileNotFoundError when the key does not exist."""
        ...


class LocalFolderSource:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def list_objects(self) -> list[SourceObject]:
        objects = []
        for path in sorted(self.root.rglob("*")):
            key = path.relative_to(self.root).as_posix()
            if path.is_file() and key != MANIFEST_KEY:
                objects.append(SourceObject(key, hashlib.md5(path.read_bytes()).hexdigest()))
        return objects

    def read(self, key: str) -> bytes:
        return (self.root / key).read_bytes()  # FileNotFoundError when missing


class S3Source:
    def __init__(self, bucket: str, prefix: str = "", client=None, region: str = "us-east-2") -> None:
        if client is None:
            import boto3

            client = boto3.client("s3", region_name=region)
        self.bucket, self.prefix, self._client = bucket, prefix.strip("/"), client

    def _full_key(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def list_objects(self) -> list[SourceObject]:
        start = len(self.prefix) + 1 if self.prefix else 0
        objects = []
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=self.prefix):
            for item in page.get("Contents", []):
                key = item["Key"][start:]
                if key and not key.endswith("/") and key != MANIFEST_KEY:
                    objects.append(SourceObject(key, item["ETag"].strip('"')))
        return objects

    def read(self, key: str) -> bytes:
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=self._full_key(key))
        except self._client.exceptions.NoSuchKey as err:
            raise FileNotFoundError(key) from err
        return response["Body"].read()


def source_from_env(value: str, client=None, region: str = "us-east-2") -> Source:
    """RAW_DOCS_SOURCE: "s3://bucket[/prefix]" or a local folder path."""
    if value.startswith("s3://"):
        bucket, _, prefix = value.removeprefix("s3://").partition("/")
        return S3Source(bucket, prefix, client=client, region=region)
    return LocalFolderSource(Path(value))
