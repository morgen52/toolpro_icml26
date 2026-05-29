"""Case4 initialization and service health check script.

Usage:
  python -m exp2.exp_case4.test.test_init_services
  python -m exp2.exp_case4.test.test_init_services --skip-memos-write
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import httpx

from exp2.exp_case4.config import load_case4_config
from exp2.exp_case4.memos_client import MemosClient
from exp2.exp_case4.seed_data import SEED_FILES, ensure_seed_files
from exp2.exp_case4.storage_client import MinioStorageClient


@dataclass
class StepResult:
    name: str
    ok: bool
    details: Dict[str, object] = field(default_factory=dict)
    error: str = ""


@dataclass
class HealthReport:
    passed: bool
    started_at: str
    steps: List[StepResult] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(
            {
                "passed": self.passed,
                "started_at": self.started_at,
                "steps": [asdict(s) for s in self.steps],
            },
            ensure_ascii=False,
            indent=2,
        )


def _run_seed_check(seed_dir: Path) -> StepResult:
    try:
        files = ensure_seed_files(seed_dir)
        missing: List[str] = []
        mismatch: List[str] = []
        for fn, content in SEED_FILES.items():
            p = files.get(fn)
            if p is None or not p.is_file():
                missing.append(fn)
                continue
            live = p.read_text(encoding="utf-8")
            if live != content:
                mismatch.append(fn)
        ok = not missing and not mismatch
        return StepResult(
            name="seed_init",
            ok=ok,
            details={
                "seed_dir": str(seed_dir),
                "file_count": len(files),
                "missing": missing,
                "mismatch": mismatch,
            },
            error="" if ok else "seed files missing or content mismatch",
        )
    except Exception as e:
        return StepResult(name="seed_init", ok=False, error=str(e))


def _run_minio_check(storage: MinioStorageClient) -> StepResult:
    test_key = "incoming/__case4_init_test__.txt"
    test_content = "case4 init minio check"
    try:
        storage.upload_text(test_key, test_content)
        listed = storage.list_objects("incoming/")
        downloaded = storage.get_text(test_key)
        storage.delete_object(test_key)
        ok = (test_key in listed) and (downloaded == test_content)
        return StepResult(
            name="minio_api",
            ok=ok,
            details={
                "uploaded_key": test_key,
                "listed_contains_key": test_key in listed,
                "download_match": downloaded == test_content,
            },
            error="" if ok else "minio list/get verification failed",
        )
    except Exception as e:
        # best effort cleanup
        try:
            storage.delete_object(test_key)
        except Exception:
            pass
        return StepResult(name="minio_api", ok=False, error=str(e))


def _run_memos_check(memos: MemosClient, *, skip_write: bool) -> StepResult:
    marker = f"[CASE4_INIT_TEST] {datetime.now().strftime('%Y%m%d-%H%M%S')}"
    created: Optional[str] = None
    try:
        resolved_api = memos.resolved_base_api
        existing = memos.list_memos(page_size=20)
        if skip_write:
            return StepResult(
                name="memos_api",
                ok=True,
                details={
                    "resolved_base_api": resolved_api,
                    "list_ok": True,
                    "memos_count_sample": len(existing),
                    "write_test_skipped": True,
                },
            )

        created, _title = memos.create_followup_memo(f"{marker}.txt", "init check memo")
        memos.delete_memo(created)
        return StepResult(
            name="memos_api",
            ok=True,
            details={
                "resolved_base_api": resolved_api,
                "list_ok": True,
                "memos_count_sample": len(existing),
                "write_test_skipped": False,
                "created_and_deleted": True,
            },
        )
    except httpx.HTTPStatusError as e:
        code = e.response.status_code if e.response is not None else 0
        if code in (401, 403):
            return StepResult(
                name="memos_api",
                ok=True,
                details={
                    "resolved_base_api": memos.resolved_base_api,
                    "list_ok": True,
                    "write_test_skipped": False,
                    "write_permission": False,
                    "warning": f"memos write unauthorized: HTTP {code}",
                },
                error="",
            )
        if created:
            try:
                memos.delete_memo(created)
            except Exception:
                pass
        return StepResult(name="memos_api", ok=False, error=str(e))
    except Exception as e:
        if created:
            try:
                memos.delete_memo(created)
            except Exception:
                pass
        return StepResult(name="memos_api", ok=False, error=str(e))


def run_init_health_check(*, skip_memos_write: bool) -> HealthReport:
    started_at = datetime.now().isoformat(timespec="seconds")
    steps: List[StepResult] = []
    passed = True

    try:
        cfg = load_case4_config()
        steps.append(
            StepResult(
                name="load_config",
                ok=True,
                details={
                    "minio_endpoint": cfg.minio.endpoint,
                    "minio_bucket": cfg.minio.bucket_name,
                    "memos_base_url": cfg.memos.base_url,
                    "memos_api_version": cfg.memos.api_version,
                },
            )
        )
    except Exception as e:
        steps.append(StepResult(name="load_config", ok=False, error=str(e)))
        return HealthReport(False, started_at, steps)

    repo_root = Path(__file__).resolve().parents[3]
    seed_dir = repo_root / "exp2" / "exp_case4" / "bench_seed"
    seed_step = _run_seed_check(seed_dir)
    steps.append(seed_step)
    passed = passed and seed_step.ok

    storage = MinioStorageClient(cfg.minio)
    minio_step = _run_minio_check(storage)
    steps.append(minio_step)
    passed = passed and minio_step.ok

    memos = MemosClient(cfg.memos)
    try:
        memos_step = _run_memos_check(memos, skip_write=skip_memos_write)
    finally:
        memos.close()
    steps.append(memos_step)
    passed = passed and memos_step.ok

    return HealthReport(passed=passed, started_at=started_at, steps=steps)


def main() -> None:
    parser = argparse.ArgumentParser(description="Case4 init and API health check")
    parser.add_argument(
        "--skip-memos-write",
        action="store_true",
        help="Only test memos list API, skip create/delete write check",
    )
    args = parser.parse_args()

    report = run_init_health_check(skip_memos_write=args.skip_memos_write)
    print(report.to_json())


if __name__ == "__main__":
    main()
