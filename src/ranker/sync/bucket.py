"""Artifacts in an S3-compatible bucket.

    <prefix>blobs/<sha256>                  file contents, stored once whatever version holds them
    <prefix><kind>/<version>/manifest.json  the version's manifest (``files``: name -> sha256)
    <prefix><kind>/LATEST                   the published version
    <prefix>canary.json                     the running canary's spec, if any

A publish uploads blobs first, then the manifest, then moves ``LATEST``, so a reader
that sees a pointer finds everything it names.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import boto3
from botocore.exceptions import ClientError
from pydantic_settings import BaseSettings, SettingsConfigDict

from ranker.common.config import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

# Pulled in this order, so a ranker never arrives before the retriever it was built on.
KINDS = ("popularity", "retrieval", "als", "ranker", "ranker_als")
POPULARITY_FILE = "popularity.json"
MISSING = ("404", "NoSuchKey", "NotFound")


class SyncSettings(BaseSettings):
    """Where artifacts are published and how often servers pull them (``RANKER_SYNC_*``)."""

    model_config = SettingsConfigDict(env_prefix="RANKER_SYNC_", extra="ignore")

    bucket: str = "ranker-artifacts"
    prefix: str = "ranker/"
    # Empty means AWS; set it for MinIO or another S3-compatible store.
    endpoint_url: str = ""
    region: str = "us-east-1"
    interval_s: float = 30.0
    # Versions kept on local disk per kind, the one serving included.
    keep_versions: int = 3
    # Port for the puller's Prometheus metrics; 0 serves none.
    metrics_port: int = 9100


def local_paths(cfg: Settings) -> dict[str, Path]:
    """Where each kind lives on a server: the popularity file and four artifact roots."""
    return {
        "popularity": cfg.popularity_path,
        "retrieval": cfg.retrieval_dir,
        "als": cfg.als_dir,
        "ranker": cfg.ranker_dir,
        "ranker_als": cfg.als_ranker_dir,
    }


@dataclass(frozen=True)
class Bucket:
    """Keys and transfers for artifacts under ``prefix`` in one bucket."""

    client: S3Client
    name: str
    prefix: str = "ranker/"

    @classmethod
    def from_settings(cls, sync: SyncSettings) -> Bucket:
        """A bucket over boto3's default credentials and ``sync``'s endpoint."""
        client = boto3.client("s3", endpoint_url=sync.endpoint_url or None, region_name=sync.region)
        return cls(client, sync.bucket, sync.prefix)

    def blob_key(self, sha: str) -> str:
        """Key of the blob with SHA-256 ``sha``."""
        return f"{self.prefix}blobs/{sha}"

    def manifest_key(self, kind: str, version: str) -> str:
        """Key of ``version``'s manifest."""
        return f"{self.prefix}{kind}/{version}/manifest.json"

    def latest_key(self, kind: str) -> str:
        """Key of ``kind``'s pointer."""
        return f"{self.prefix}{kind}/LATEST"

    def canary_key(self) -> str:
        """Key of the canary spec."""
        return f"{self.prefix}canary.json"

    def get(self, key: str) -> bytes | None:
        """The object's bytes; ``None`` if there is none."""
        try:
            body: bytes = self.client.get_object(Bucket=self.name, Key=key)["Body"].read()
        except ClientError as exc:
            if _code(exc) in MISSING:
                return None
            raise
        return body

    def put(self, key: str, data: bytes) -> None:
        """Write ``data`` at ``key``."""
        self.client.put_object(Bucket=self.name, Key=key, Body=data)

    def delete(self, key: str) -> None:
        """Remove the object at ``key``, if any."""
        self.client.delete_object(Bucket=self.name, Key=key)

    def exists(self, key: str) -> bool:
        """True if an object exists at ``key``."""
        try:
            self.client.head_object(Bucket=self.name, Key=key)
        except ClientError as exc:
            if _code(exc) in MISSING:
                return False
            raise
        return True

    def listing(self, sub: str) -> dict[str, tuple[int, datetime]]:
        """Every object under ``prefix + sub``: key -> (size, last modified)."""
        found: dict[str, tuple[int, datetime]] = {}
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.name, Prefix=f"{self.prefix}{sub}"
        )
        for page in pages:
            for obj in page.get("Contents", []):
                found[obj["Key"]] = (obj["Size"], obj["LastModified"])
        return found

    def upload_to(self, path: Path, key: str) -> None:
        """Store the file at ``path`` under ``key``."""
        self.client.upload_file(str(path), self.name, key)

    def download_from(self, key: str, dest: Path) -> None:
        """Write the object at ``key`` to ``dest``."""
        self.client.download_file(self.name, key, os.fspath(dest))

    def upload(self, path: Path, sha: str) -> None:
        """Store the file at ``path`` as the blob ``sha``."""
        self.client.upload_file(str(path), self.name, self.blob_key(sha))

    def download(self, sha: str, dest: Path) -> None:
        """Write the blob ``sha`` to ``dest``."""
        self.client.download_file(self.name, self.blob_key(sha), os.fspath(dest))


def _code(exc: ClientError) -> Any:
    """The S3 error code of ``exc``."""
    return exc.response.get("Error", {}).get("Code")
