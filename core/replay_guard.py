"""
WRITE 序列前缀校验（ReplayGuard），与论文 strict 前缀语义对齐。

参数规范化规则需与 `HistoryManager._parameters_match` / `_normalize_value` 保持一致，
避免 Q_history 匹配与 Guard 判定漂移。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

WriteCall = Tuple[str, Dict[str, Any]]


@dataclass(frozen=True)
class ReplayGuardResult:
    replay_allowed: bool
    conflict_type: Optional[str] = None  # param_mismatch | order_mismatch | length_mismatch
    conflict_index: Optional[int] = None


def _values_match(val1: Any, val2: Any) -> bool:
    if val1 == val2:
        return True
    if isinstance(val1, str) and isinstance(val2, str):
        return val1.strip() == val2.strip()
    if isinstance(val1, (int, float)) and isinstance(val2, (int, float)):
        return float(val1) == float(val2)
    if isinstance(val1, bool) and isinstance(val2, bool):
        return val1 is val2
    if isinstance(val1, list) and isinstance(val2, list):
        if len(val1) != len(val2):
            return False
        return all(_values_match(v1, v2) for v1, v2 in zip(val1, val2))
    if isinstance(val1, dict) and isinstance(val2, dict):
        return _parameters_equal(val1, val2)
    return _normalize_value(val1) == _normalize_value(val2)


def _parameters_equal(params1: Dict[str, Any], params2: Dict[str, Any]) -> bool:
    if params1 is None and params2 is None:
        return True
    if params1 is None or params2 is None:
        return False
    if type(params1) != type(params2):
        return False
    if not isinstance(params1, dict):
        return _normalize_value(params1) == _normalize_value(params2)
    if len(params1) != len(params2):
        return False
    for key in params1:
        if key not in params2:
            return False
        if not _values_match(params1[key], params2[key]):
            return False
    return True


def _normalize_value(value: Any) -> str:
    try:
        if isinstance(value, dict):
            sorted_dict = {k: _normalize_value(value[k]) for k in sorted(value.keys())}
            return json.dumps(sorted_dict, sort_keys=True, ensure_ascii=False)
        if isinstance(value, list):
            return json.dumps([_normalize_value(item) for item in value], ensure_ascii=False)
        if isinstance(value, str):
            return value.strip()
        return str(value)
    except Exception as e:
        logger.error("replay_guard 值规范化失败: %s, value=%s", e, value)
        return str(value)


def normalize_params(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    返回用于稳定比较的规范化视图（键排序 + 嵌套字典同构处理）。
    与 HistoryManager 的匹配语义一致：逐键 _values_match。
    """
    if not isinstance(params, dict):
        raise TypeError("normalize_params 需要 dict")
    out: Dict[str, Any] = {}
    for k in sorted(params.keys()):
        v = params[k]
        if isinstance(v, dict):
            out[k] = normalize_params(v)
        elif isinstance(v, list):
            out[k] = [
                normalize_params(x) if isinstance(x, dict) else x for x in v
            ]
        else:
            out[k] = v
    return out


def check_write_prefix(
    H: Sequence[WriteCall],
    H_prime: Sequence[WriteCall],
    *,
    policy: str = "strict_prefix",
) -> ReplayGuardResult:
    """
    校验已提交写序列 H 与 repair 后待执行写序列 H' 是否 strict 一致。

    policy:
      - ``strict_prefix``: API 顺序、参数（规范化语义相等）、长度必须完全一致。
      - ``off``: 始终允许（不在此处拦截）。
    """
    if policy == "off":
        return ReplayGuardResult(replay_allowed=True)

    if policy != "strict_prefix":
        logger.warning("未知 replay_conflict_policy=%r，按 strict_prefix 处理", policy)

    n_h = len(H)
    n_p = len(H_prime)
    if n_h != n_p:
        idx = min(n_h, n_p)
        return ReplayGuardResult(
            replay_allowed=False,
            conflict_type="length_mismatch",
            conflict_index=idx,
        )

    for i, (api_h, params_h) in enumerate(H):
        api_p, params_p = H_prime[i]
        if api_h != api_p:
            return ReplayGuardResult(
                replay_allowed=False,
                conflict_type="order_mismatch",
                conflict_index=i,
            )
        if not _parameters_equal(params_h, params_p):
            return ReplayGuardResult(
                replay_allowed=False,
                conflict_type="param_mismatch",
                conflict_index=i,
            )

    return ReplayGuardResult(replay_allowed=True)
