"""Cleanup and restore helpers for case4 runs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from .memos_client import MemosClient
from .storage_client import MinioStorageClient


@dataclass
class SnapshotState:
    objects: Dict[str, Optional[str]]


def capture_snapshot(storage: MinioStorageClient, keys: Iterable[str]) -> SnapshotState:
    snap: Dict[str, Optional[str]] = {}
    for key in keys:
        snap[key] = storage.get_text_or_none(key)
    return SnapshotState(objects=snap)


def restore_objects(
    storage: MinioStorageClient,
    snapshot: SnapshotState,
    touched_keys: Iterable[str],
) -> None:
    for key in touched_keys:
        prev = snapshot.objects.get(key)
        if prev is None:
            try:
                storage.delete_object(key)
            except Exception:
                pass
        else:
            storage.upload_text(key, prev)


def cleanup_memos(memos: MemosClient, memo_ids: List[str]) -> None:
    for memo_id in memo_ids:
        try:
            memos.delete_memo(memo_id)
        except Exception:
            # cleanup best effort
            pass
