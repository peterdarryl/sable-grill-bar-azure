"""Where files live: a local folder for development, ADLS Gen2 in Azure. Same four verbs."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol


class Storage(Protocol):
    def read(self, path: str) -> bytes: ...
    def write(self, path: str, data: bytes) -> None: ...
    def list(self, prefix: str) -> list[str]: ...
    def delete(self, path: str) -> None: ...


class LocalStorage:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def read(self, path: str) -> bytes:
        return (self.root / path).read_bytes()

    def write(self, path: str, data: bytes) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def list(self, prefix: str) -> list[str]:
        base = self.root / prefix
        return sorted(p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file())

    def delete(self, path: str) -> None:
        (self.root / path).unlink(missing_ok=True)


class BlobStorage:
    """One container of the data lake, reached with a managed identity (no keys)."""

    def __init__(self, account_url: str, container: str, credential=None):
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import ContainerClient

        self.client = ContainerClient(account_url, container, credential or DefaultAzureCredential())

    def read(self, path: str) -> bytes:
        return self.client.download_blob(path).readall()

    def write(self, path: str, data: bytes) -> None:
        self.client.upload_blob(path, data, overwrite=True)

    def list(self, prefix: str) -> list[str]:
        # A hierarchical namespace also lists folders: they have no size.
        prefix = prefix.rstrip("/") + "/"
        return sorted(b.name for b in self.client.list_blobs(name_starts_with=prefix) if b.size)

    def delete(self, path: str) -> None:
        self.client.delete_blob(path)

    @contextmanager
    def lock(self, path: str = "_lock", wait: float = 5.0, timeout: float = 600.0) -> Iterator[None]:
        """Two workbooks dropped together must not rebuild gold at the same time.

        The lock is a one-minute blob lease renewed while we work, so a crash frees it.
        """
        from azure.core.exceptions import ResourceExistsError

        blob = self.client.get_blob_client(path)
        if not blob.exists():
            try:
                blob.upload_blob(b"", overwrite=False)
            except ResourceExistsError:
                pass
        deadline = time.monotonic() + timeout
        while True:
            try:
                lease = blob.acquire_lease(lease_duration=60)
                break
            except ResourceExistsError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(wait)
        done = threading.Event()

        def keep() -> None:
            while not done.wait(25):
                lease.renew()

        threading.Thread(target=keep, daemon=True).start()
        try:
            yield
        finally:
            done.set()
            lease.release()
