"""
WRITE 路径 replay 策略（§3.2.7）：端点元数据 + 幂等键等，与 ReplayGuard 组合使用。

当前由引擎在关键决策点调用；``tool_meta`` 为 ``None`` 时视为未走 write 策略（允许）。
通常由 ``WasmRuntime.get_mcp_tool_meta_for_write_replay`` 合并内置表后传入非空 ``dict``。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class ReplayPolicyResult:
    replay_allowed: bool
    reason: Optional[str] = None


def evaluate_write_replay_policy(
    tool_meta: Optional[Dict[str, Any]],
    normalized_params: Dict[str, Any],
    *,
    allow_nondeterministic_writes: bool = False,
) -> ReplayPolicyResult:
    """
    :param tool_meta: 字段 ``nondeterministic``、``requires_idempotency_for_replay``、``replay_disabled``；
        传 ``None`` 时视为跳过策略（内部兼容）；正常路径由运行时传入合并后的 ``dict``。
    :param normalized_params: 已与运行时对齐的参数字典
    """
    if tool_meta is None:
        return ReplayPolicyResult(True, None)
    if bool(tool_meta.get("replay_disabled")):
        return ReplayPolicyResult(False, "replay_disabled_by_tool_policy")
    nd = bool(tool_meta.get("nondeterministic"))
    req_idem = bool(tool_meta.get("requires_idempotency_for_replay"))
    has_key = (
        "idempotency_key" in normalized_params
        or "idempotencyKey" in normalized_params
    )
    if nd and req_idem and not has_key:
        # 第二分支的 allow_nd 历史上只管「req_idem=False」的 ND 端点；
        # ToolPro / 消融路径在显式放开时，应同时允许「req_idem=True 但未带幂等键」的 ND 写
        #（否则 Case3 post_items、Case4 prepare_bench_seed/minio_upload 等在 write_mode 下永被短路）。
        if not allow_nondeterministic_writes:
            return ReplayPolicyResult(False, "replay_nondeterministic_no_idempotency")
    if nd and (not req_idem) and not allow_nondeterministic_writes:
        return ReplayPolicyResult(False, "replay_nondeterministic_no_idempotency")
    return ReplayPolicyResult(True, None)
