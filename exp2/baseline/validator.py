"""
Baseline 验证器：GET Directus 当前数据，与 expectations/caseN.json 对比。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

# 校验结果 metrics 中附带实况摘要，便于区分「引擎返回成功但库未变」与期望偏差。
_ORDER_DIAG_KEYS: Tuple[str, ...] = (
    "id",
    "order_number",
    "customer_id",
    "status",
    "items",
    "total",
    "shipping_address",
)
_CUSTOMER_DIAG_KEYS: Tuple[str, ...] = (
    "id",
    "first_name",
    "last_name",
    "zip_code",
    "postal_code",
    "primary_address",
    "preferred_payment_method",
)

from ._directus import connect_directus_from_env

_BASELINE_DIR = Path(__file__).resolve().parent
_DEFAULT_EXPECTATIONS = _BASELINE_DIR / "expectations"


@dataclass
class ValidationResult:
    case_id: int
    passed: bool
    errors: List[str] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        status = "PASS" if self.passed else "FAIL"
        lines = [f"[{status}] case {self.case_id}"]
        lines.extend(f"  - {e}" for e in self.errors)
        return "\n".join(lines)


def load_expectations(
    case_id: int, expectations_dir: Optional[Path] = None
) -> Dict[str, Any]:
    root = expectations_dir or _DEFAULT_EXPECTATIONS
    path = root / f"case{case_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"缺少预期文件: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _json_list_normalize(val: Any) -> List[Any]:
    if val is None:
        return []
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return []
        try:
            parsed = json.loads(s)
            if isinstance(parsed, list):
                return parsed
            return [parsed]
        except json.JSONDecodeError:
            return [s]
    if isinstance(val, list):
        return list(val)
    return [val]


def _str_list_normalized(val: Any) -> Tuple[str, ...]:
    return tuple(str(x).strip() for x in _json_list_normalize(val))


def _exchange_triple(row: Mapping[str, Any]) -> Tuple[str, Tuple[str, ...], Tuple[str, ...]]:
    on = str(row.get("order_number", "")).strip()
    return (
        on,
        _str_list_normalized(row.get("old_items")),
        _str_list_normalized(row.get("new_items")),
    )


def _coerce_record_id(raw: Any) -> Optional[int]:
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    return None


def _values_equal(expected: Any, live: Any) -> bool:
    if expected is None and live is None:
        return True
    if expected is None or live is None:
        return False
    if isinstance(expected, (int, float)) and isinstance(live, (int, float)):
        if isinstance(expected, bool) or isinstance(live, bool):
            return expected is live
        return math.isclose(float(expected), float(live), rel_tol=0.0, abs_tol=1e-9)
    if type(expected) is type(live):
        if isinstance(expected, str):
            return expected.strip() == str(live).strip()
        if isinstance(expected, list):
            if len(expected) != len(live):
                return False
            return all(_values_equal(a, b) for a, b in zip(expected, live))
        if isinstance(expected, dict):
            if set(expected.keys()) != set(live.keys()):
                return False
            return all(_values_equal(expected[k], live[k]) for k in expected)
        return expected == live
    # 类型不同：尝试数值
    if isinstance(expected, (int, float)) and isinstance(live, str):
        try:
            return _values_equal(expected, float(live))
        except ValueError:
            return False
    if isinstance(expected, str) and isinstance(live, (int, float)):
        return expected.strip() == str(live).strip()
    return False


def _compare_collection_by_id(
    collection: str,
    expected_rows: Sequence[Mapping[str, Any]],
    live_rows: Sequence[Mapping[str, Any]],
    errors: List[str],
) -> None:
    exp_by_id: Dict[int, Dict[str, Any]] = {}
    for row in expected_rows:
        rid = _coerce_record_id(row.get("id"))
        if rid is None:
            errors.append(f"{collection}: 期望行缺少整数 id: {row!r}")
            continue
        exp_by_id[rid] = dict(row)

    live_by_id: Dict[int, Dict[str, Any]] = {}
    for row in live_rows:
        rid = _coerce_record_id(row.get("id"))
        if rid is not None:
            live_by_id[rid] = dict(row)

    exp_ids = set(exp_by_id.keys())
    live_ids = set(live_by_id.keys())

    missing = exp_ids - live_ids
    if missing:
        errors.append(f"{collection}: 缺少 id: {sorted(missing)}")

    extra = live_ids - exp_ids
    if extra:
        errors.append(f"{collection}: 多余 id（相对期望）: {sorted(extra)}")

    for rid in sorted(exp_ids & live_ids):
        er = exp_by_id[rid]
        lr = live_by_id[rid]
        for key, ev in er.items():
            if key == "id":
                continue
            if key not in lr:
                errors.append(f"{collection} id={rid}: 实况缺少字段 {key!r}")
                continue
            lv = lr[key]
            ok = (
                _str_list_normalized(ev) == _str_list_normalized(lv)
                if key == "items"
                else _values_equal(ev, lv)
            )
            if not ok:
                errors.append(
                    f"{collection} id={rid}: 字段 {key!r} 期望 {ev!r} 实际 {lv!r}"
                )


def _snapshot_row_by_id(
    rows: Sequence[Mapping[str, Any]],
    rid: int,
    keys: Tuple[str, ...],
) -> Optional[Dict[str, Any]]:
    for row in rows:
        if _coerce_record_id(row.get("id")) == rid:
            out: Dict[str, Any] = {}
            for k in keys:
                if k in row:
                    out[k] = row.get(k)
            return out if out else {"id": rid}
    return None


def _collect_directus_case_metrics(
    *,
    exp_cust: Sequence[Mapping[str, Any]],
    exp_orders: Sequence[Mapping[str, Any]],
    live_cust: Sequence[Mapping[str, Any]],
    live_orders: Sequence[Mapping[str, Any]],
    live_logs: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    """每次 Case1–3 校验附带实况摘要（与 passed 无关，写入 ToolPro run JSON 便于排障）。"""
    cust_ids = {
        i
        for i in (_coerce_record_id(r.get("id")) for r in exp_cust)
        if isinstance(i, int)
    }
    order_ids = {
        i
        for i in (_coerce_record_id(r.get("id")) for r in exp_orders)
        if isinstance(i, int)
    }
    metrics: Dict[str, Any] = {
        "exchange_logs_count": len(live_logs),
        "live_orders_id_1": _snapshot_row_by_id(live_orders, 1, _ORDER_DIAG_KEYS),
    }
    om: Dict[str, Any] = {}
    for oid in sorted(order_ids)[:16]:
        snap = _snapshot_row_by_id(live_orders, oid, _ORDER_DIAG_KEYS)
        if snap is not None:
            om[str(oid)] = snap
    metrics["live_orders_by_expected_id"] = om
    cm: Dict[str, Any] = {}
    for cid in sorted(cust_ids)[:16]:
        snap = _snapshot_row_by_id(live_cust, cid, _CUSTOMER_DIAG_KEYS)
        if snap is not None:
            cm[str(cid)] = snap
    metrics["live_customers_by_expected_id"] = cm
    return metrics


def _validate_exchange_logs(
    expected_rows: Sequence[Mapping[str, Any]],
    live_rows: Sequence[Mapping[str, Any]],
    errors: List[str],
) -> None:
    exp_triples = []
    for r in expected_rows:
        exp_triples.append(
            _exchange_triple(
                {
                    "order_number": r.get("order_number"),
                    "old_items": r.get("old_items"),
                    "new_items": r.get("new_items"),
                }
            )
        )

    live_triples = []
    for r in live_rows:
        live_triples.append(
            _exchange_triple(
                {
                    "order_number": r.get("order_number"),
                    "old_items": r.get("old_items"),
                    "new_items": r.get("new_items"),
                }
            )
        )

    if len(expected_rows) == 0:
        if len(live_rows) != 0:
            errors.append(
                f"exchange_logs: 期望 0 条，实际 {len(live_rows)} 条: {live_triples!r}"
            )
        return

    if len(live_rows) != len(expected_rows):
        errors.append(
            f"exchange_logs: 期望总条数 {len(expected_rows)}，实际 {len(live_rows)}（忽略 id/时间戳后仍要求总数一致以保证答案唯一）"
        )

    for exp_t in exp_triples:
        matches = sum(1 for lt in live_triples if lt == exp_t)
        if matches != 1:
            errors.append(
                f"exchange_logs: 三元组 {exp_t!r} 应恰好匹配 1 条实况，实际匹配 {matches} 条"
            )


def validate_case(
    case_id: int,
    *,
    expectations_dir: Optional[Path] = None,
    client: Any = None,
) -> ValidationResult:
    """
    拉取 customers / orders / exchange_logs 与 caseN.json 对比。

    :param client: 若传入已登录的 DirectusClient，则使用之且**不会** close；否则自建并 close。
    """
    if case_id == 4:
        from exp2.exp_case4.cleanup import cleanup_memos
        from exp2.exp_case4.config import load_case4_config
        from exp2.exp_case4.memos_client import MemosClient
        from exp2.exp_case4.prompt_templates import CASE4_EXPECTED
        from exp2.exp_case4.seed_data import SEED_FILES
        from exp2.exp_case4.storage_client import MinioStorageClient
        from exp2.exp_case4.validator import (
            validate_case4_state,
            _followup_basename_from_memo_title,
        )

        cfg = load_case4_config()
        storage = MinioStorageClient(cfg.minio)
        memos = MemosClient(cfg.memos)
        print("[Case4][Validator] 开始获取 MinIO/Memos 状态用于验证...", flush=True)
        extra_errors: List[str] = []
        try:
            vr = validate_case4_state(storage, memos)
        except Exception as e:
            vr = ValidationResult(case_id, False, [str(e)], metrics={})
        try:
            # 验证后执行清理：删除本次实验文件与 FOLLOWUP memos
            all_keys: List[str] = []
            for fn in SEED_FILES:
                all_keys.extend(
                    [
                        f"incoming/{fn}",
                        f"processed/finance/{fn}",
                        f"processed/followup/{fn}",
                        f"processed/review/{fn}",
                    ]
                )
            for key in all_keys:
                try:
                    storage.delete_object(key)
                except Exception:
                    pass
            target_titles = {f"[FOLLOWUP] {fn}" for fn in CASE4_EXPECTED["followup"]}
            followup_expected = set(CASE4_EXPECTED["followup"])
            memo_ids: List[str] = []
            try:
                for memo in memos.list_memos(page_size=200):
                    prop = (
                        memo.get("property")
                        if isinstance(memo.get("property"), dict)
                        else {}
                    )
                    title = str(memo.get("title") or prop.get("title") or "").strip()
                    content = str(memo.get("content") or "").strip()
                    first = content.splitlines()[0].strip() if content else ""
                    base = _followup_basename_from_memo_title(
                        title
                    ) or _followup_basename_from_memo_title(first)
                    if (
                        title in target_titles
                        or first in target_titles
                        or (base and base in followup_expected)
                    ):
                        memo_ids.append(str(memo.get("name") or memo.get("id") or ""))
            except Exception as e:
                extra_errors.append(f"cleanup_memos_list_failed: {e}")
            cleanup_memos(memos, [x for x in memo_ids if x])
        except Exception as e:
            extra_errors.append(f"cleanup_failed: {e}")
        finally:
            try:
                memos.close()
            except Exception:
                pass
        all_errors = list(vr.errors) + extra_errors
        metrics = {
            "success_rate": 1.0 if vr.passed and not extra_errors else 0.0,
            "fallback_rate": 0.0,
            "validator_state": getattr(vr, "app_state", {}),
            "validator_checks": getattr(vr, "checks", []),
            "validator_passed_before_cleanup": bool(getattr(vr, "passed", False)),
            "cleanup_extra_errors": extra_errors,
        }
        print(
            f"[Case4][Validator] 校验完成: passed={vr.passed and not extra_errors}, "
            f"errors={len(all_errors)}",
            flush=True,
        )
        return ValidationResult(case_id, vr.passed and not extra_errors, all_errors, metrics=metrics)

    try:
        payload = load_expectations(case_id, expectations_dir)
    except FileNotFoundError as e:
        return ValidationResult(case_id, False, [str(e)])

    errors: List[str] = []
    own_client = False
    if client is None:
        client = connect_directus_from_env()
        own_client = True
    try:
        collections = payload.get("collections") or {}
        exp_cust = collections.get("customers") or []
        exp_orders = collections.get("orders") or []
        exp_logs = collections.get("exchange_logs") or []

        try:
            live_cust = client.get_items("customers", fields="*", bypass_cache=True)
            live_orders = client.get_items("orders", fields="*", bypass_cache=True)
            live_logs = client.get_items("exchange_logs", fields="*", bypass_cache=True)
        except Exception as e:
            return ValidationResult(case_id, False, [f"GET Directus 失败: {e}"])

        _compare_collection_by_id("customers", exp_cust, live_cust, errors)
        _compare_collection_by_id("orders", exp_orders, live_orders, errors)
        _validate_exchange_logs(exp_logs, live_logs, errors)

        metrics = _collect_directus_case_metrics(
            exp_cust=exp_cust,
            exp_orders=exp_orders,
            live_cust=live_cust,
            live_orders=live_orders,
            live_logs=live_logs,
        )
        return ValidationResult(case_id, len(errors) == 0, errors, metrics=metrics)
    finally:
        if own_client:
            client.close()
