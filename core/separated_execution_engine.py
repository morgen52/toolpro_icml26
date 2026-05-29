"""
分离执行引擎
重构版本：移除以模拟执行为主的策略，采用历史缓存+错误重启的新策略
"""

import logging
import asyncio
import json
import time
from typing import Dict, Any, List, Optional, Tuple, Callable
from datetime import datetime
import hashlib

from .execution_mode_detector import ExecutionMode, ExecutionModeDetector, NetworkOperation
from .atomicity_manager import AtomicityManager
from .error_handler import ErrorHandler
from .wasm_runtime import WasmRuntime
from .compilation_engine import CompilationEngine
from .interface_program_projection import project_tool_program
from .transaction_context import TransactionContextManager
from .global_cost_tracker import get_global_cost_tracker, start_stage_tracking, end_stage_tracking

logger = logging.getLogger(__name__)

class SeparatedExecutionEngine:
    """分离执行引擎（重构版本：历史缓存+错误重启策略）"""
    
    def __init__(self, wasm_runtime: WasmRuntime, compilation_engine: CompilationEngine = None):
        self.wasm_runtime = wasm_runtime
        self.compilation_engine = compilation_engine or CompilationEngine()
        self.mode_detector = ExecutionModeDetector()
        
        # 重构：使用新的原子性管理器和事务上下文管理器
        self.atomicity_manager = AtomicityManager()
        self.transaction_context = TransactionContextManager(self.atomicity_manager)
        
        # 初始化Debug引擎和代码生成器
        from .debug_engine import DebugEngine
        from .code_generator import CodeGenerator
        self.debug_engine = DebugEngine()
        self.code_generator = CodeGenerator()
        
        # 初始化错误处理器
        self.error_handler = ErrorHandler(debug_engine=self.debug_engine, code_generator=self.code_generator)
        self.execution_history: List[Dict[str, Any]] = []
        self._stepwise_external_handler: Optional[Callable[..., Any]] = None
        
        logger.info("SeparatedExecutionEngine 重构版本已初始化")

    def register_stepwise_handler(
        self,
        handler: Optional[Callable[..., Any]],
    ) -> None:
        """
        注册可选的异步 stepwise 降级实现::

            async def handler(
                *, wasm_runtime, user_query, input_data, module_id,
                fallback_reason, prior_result,
            ) -> dict:
                ...
        若设置且返回 dict，则 ``_fallback_to_stepwise`` 优先使用该结果；
        若 ``success`` 为假或 handler 抛错，且 ``input_data`` 中含 ``stepwise_plan``，
        会再尝试内置静态顺序执行作为兜底（见 ``_fallback_to_stepwise``）。
        """
        self._stepwise_external_handler = handler

    def _begin_reliability_scope(
        self,
        *,
        replay_enabled: bool,
        replay_conflict_policy: str,
        repair_attempt_budget: Optional[int],
        replay_allow_nondeterministic_writes: bool = False,
    ) -> Dict[str, Any]:
        hm = self.wasm_runtime.history_manager
        eh = self.error_handler
        snap: Dict[str, Any] = {
            "hm_replay": hm.replay_enabled,
            "eh_retries": eh.default_max_retries,
            "wasm_replay": getattr(self.wasm_runtime, "replay_enabled", True),
            "wasm_policy": getattr(
                self.wasm_runtime, "replay_conflict_policy", "strict_prefix"
            ),
            "wasm_allow_nd": bool(
                getattr(self.wasm_runtime, "replay_allow_nondeterministic_writes", False)
            ),
        }
        self.wasm_runtime.set_replay_runtime_options(
            replay_enabled=replay_enabled,
            replay_conflict_policy=replay_conflict_policy,
            replay_allow_nondeterministic_writes=replay_allow_nondeterministic_writes,
        )
        if repair_attempt_budget is not None:
            eh.default_max_retries = max(0, int(repair_attempt_budget))
        return snap

    def _end_reliability_scope(self, snap: Dict[str, Any]) -> None:
        hm = self.wasm_runtime.history_manager
        hm.replay_enabled = snap["hm_replay"]
        self.wasm_runtime.replay_enabled = snap["wasm_replay"]
        self.wasm_runtime.replay_conflict_policy = snap["wasm_policy"]
        self.wasm_runtime.replay_allow_nondeterministic_writes = snap["wasm_allow_nd"]
        self.error_handler.default_max_retries = snap["eh_retries"]

    @staticmethod
    def _attach_reliability_fields(
        result: Dict[str, Any],
        *,
        intent_instance_id: Optional[str],
        replay_enabled: bool,
        fallback_policy: str,
        replay_conflict_policy: str,
        repair_attempt_budget: Optional[int],
        replay_allow_nondeterministic_writes: bool = False,
    ) -> Dict[str, Any]:
        merged = dict(result)
        ci = (intent_instance_id or "").strip()
        merged["intent_instance_id"] = ci if ci else None
        merged["replay_enabled"] = bool(replay_enabled)
        merged["fallback_policy"] = fallback_policy
        merged["replay_conflict_policy"] = replay_conflict_policy
        merged["replay_allow_nondeterministic_writes"] = bool(
            replay_allow_nondeterministic_writes
        )
        if repair_attempt_budget is not None:
            merged["repair_attempt_budget"] = int(repair_attempt_budget)
        SeparatedExecutionEngine._finalize_fallback_audit_fields(merged)
        return merged

    @staticmethod
    def _finalize_fallback_audit_fields(merged: Dict[str, Any]) -> None:
        """§10.0.6：保证 final_mode / fallback_reason / fallback_to_stepwise_success 等可审计字段存在。"""
        merged.setdefault("fallback_triggered", bool(merged.get("fallback_triggered")))
        if "fallback_reason" not in merged:
            merged["fallback_reason"] = None
        if "fallback_to_stepwise_success" not in merged:
            merged["fallback_to_stepwise_success"] = None
        if merged.get("final_mode") not in ("program", "stepwise", "none"):
            ex = str(merged.get("execution_mode") or "")
            st = str(merged.get("strategy") or "")
            if ex == "stepwise" or st.startswith("stepwise"):
                merged["final_mode"] = "stepwise"
            elif merged.get("success") is False and merged.get("error") == "intent_instance_id_required":
                merged["final_mode"] = "none"
            else:
                merged["final_mode"] = "program"
        
    async def execute_with_mode_detection(self, 
                                        module_id: str,
                                        source_code: str,
                                        input_data: str,
                                        user_query: Optional[str] = None,
                                        timeout: Optional[int] = None,
                                        force_read_mode: Optional[bool] = False,
                                        *,
                                        replay_enabled: bool = True,
                                        fallback_policy: str = "safe_stepwise",
                                        replay_conflict_policy: str = "strict_prefix",
                                        repair_attempt_budget: Optional[int] = None,
                                        intent_instance_id: Optional[str] = None,
                                        replay_allow_nondeterministic_writes: bool = False) -> Dict[str, Any]:
        """
        根据检测到的模式执行代码（重构版本）
        
        Args:
            module_id: 模块ID
            source_code: 源代码
            input_data: 输入数据
            user_query: 用户查询（可选）
            timeout: 超时时间（可选）
            force_read_mode: 是否强制读取模式（可选）：当为True时，无论代码分析检测结果如何，都强制进入读取模式
            replay_enabled: 为 False 时关闭 Q_history 写路径复用（与 HistoryManager / WasmRuntime 同步）
            fallback_policy: safe_stepwise 时编译调试仍失败则尝试 ``_fallback_to_stepwise``
            （先 ``register_stepwise_handler``，失败或异常后再尝试 ``input_data.stepwise_plan`` 静态顺序执行）
            replay_conflict_policy: 前缀校验策略名，供后续 ReplayGuard 接入
            repair_attempt_budget: 若设置则覆盖 ErrorHandler.default_max_retries
            intent_instance_id: **必填**非空字符串；绑定 / 复用 ``HistoryManager``（§3.2.8 方案 A）；写入响应 dict
            replay_allow_nondeterministic_writes: 为 True 时放宽 §3.2.7 对非确定性 WRITE 的 replay 限制（消融用）
        """
        canon_intent = (intent_instance_id or "").strip()
        if not canon_intent:
            return self._attach_reliability_fields(
                {
                    "success": False,
                    "error": "intent_instance_id_required",
                    "strategy": "intent_instance_id_required",
                    "execution_mode": "none",
                    "data": None,
                    "final_mode": "none",
                    "fallback_triggered": False,
                    "fallback_reason": None,
                    "fallback_to_stepwise_success": None,
                },
                intent_instance_id=None,
                replay_enabled=replay_enabled,
                fallback_policy=fallback_policy,
                replay_conflict_policy=replay_conflict_policy,
                repair_attempt_budget=repair_attempt_budget,
                replay_allow_nondeterministic_writes=replay_allow_nondeterministic_writes,
            )

        self.wasm_runtime.begin_intent_history_scope(canon_intent)
        snap = self._begin_reliability_scope(
            replay_enabled=replay_enabled,
            replay_conflict_policy=replay_conflict_policy,
            repair_attempt_budget=repair_attempt_budget,
            replay_allow_nondeterministic_writes=replay_allow_nondeterministic_writes,
        )
        out: Optional[Dict[str, Any]] = None
        try:
            logger.info(
                "execute_with_mode_detection intent_instance_id=%s",
                canon_intent,
            )
            try:
                logger.info(f"开始执行模块 {module_id}，输入数据长度: {len(input_data)}")
                
                # 记录传入的参数
                if force_read_mode:
                    logger.info("强制读取模式已启用：即使代码包含写入操作也将使用读取模式执行")
                
                # 确保WasmRuntime的SessionManager已初始化（同步调用）
                if not self.wasm_runtime.is_session_manager_available():
                    logger.warning("SessionManager不可用，尝试延迟初始化...")
                    init_success = self.wasm_runtime.initialize_session_manager_if_needed()
                    if not init_success:
                        logger.warning("SessionManager延迟初始化失败")
                    else:
                        logger.info("SessionManager延迟初始化成功")
                
                # 编译 Rust 代码为 WASM（含服务端 Π projection）
                compilation_result = await self._compile_source_code(source_code, module_id)
                if not compilation_result["success"]:
                    if compilation_result.get("projection_rejected"):
                        logger.warning("Π projection 拒绝，跳过编译期 LLM 修复")
                        out = {
                            "success": False,
                            "error": compilation_result.get("error"),
                            "execution_mode": "none",
                            "data": None,
                            "strategy": "projection_rejected",
                            "final_mode": "none",
                            "projection_rejected": True,
                            "projection_errors": compilation_result.get("projection_errors"),
                            "projection_diagnostics": compilation_result.get(
                                "projection_diagnostics"
                            ),
                        }
                    else:
                        logger.info("编译失败，进入调试流程...")
                        debug_result = await self._handle_compilation_failure(
                            module_id, source_code, compilation_result, input_data, user_query
                        )

                        # 如果编译调试成功，使用修复后的代码继续执行
                        if debug_result.get("success", False) and debug_result.get("strategy") == "compilation_debug_success":
                            logger.info("  编译调试成功，使用修复后的代码继续执行...")
                            fixed_code = debug_result.get("fixed_code", source_code)
                            source_code = fixed_code  # 使用修复后的代码

                            # 重新检测执行模式（使用修复后的代码）
                            execution_mode, network_operations = self.mode_detector.detect_execution_mode(source_code)
                            logger.info(f"修复后检测到执行模式: {execution_mode.value}")

                            # 如果强制读取模式，覆盖检测结果
                            if force_read_mode:
                                logger.info(f"强制读取模式已激活，覆盖检测结果：{execution_mode.value} -> READ_MODE")
                                execution_mode = ExecutionMode.READ_MODE
                                network_operations = []

                            # 根据模式执行新的策略
                            if execution_mode == ExecutionMode.READ_MODE:
                                result = await self._execute_read_mode_refactored(
                                    module_id, source_code, input_data, user_query, timeout,
                                    fallback_policy=fallback_policy,
                                )
                            else:
                                result = await self._execute_write_mode_refactored(module_id, source_code, input_data,
                                                                           network_operations, user_query, timeout,
                                                                           fallback_policy=fallback_policy)
                                result = await self._maybe_stepwise_on_replay_guard_failure(
                                    result,
                                    module_id=module_id,
                                    user_query=user_query or input_data,
                                    input_data=input_data,
                                    fallback_policy=fallback_policy,
                                )

                            # 合并调试信息
                            if "debug_info" in debug_result:
                                result["debug_info"] = debug_result["debug_info"]
                                result["debug_info"]["compilation_debug"] = True

                            out = result
                        else:
                            # 编译调试失败，返回错误（可选 safe_stepwise 降级）
                            out = debug_result
                            out = await self._try_stepwise_after_program_failure(
                                out,
                                module_id=module_id,
                                user_query=user_query or input_data,
                                input_data=input_data,
                                fallback_policy=fallback_policy,
                                fallback_reason="compile_failed",
                            )
                
                else:
                    # 检测执行模式
                    execution_mode, network_operations = self.mode_detector.detect_execution_mode(source_code)
                    logger.info(f"检测到执行模式: {execution_mode.value}")
                    
                    # 如果强制读取模式，覆盖检测结果
                    if force_read_mode:
                        logger.info(f"强制读取模式已激活，覆盖检测结果：{execution_mode.value} -> READ_MODE")
                        execution_mode = ExecutionMode.READ_MODE
                        network_operations = []  # 读取模式无需网络操作
                    
                    # 根据模式执行新的策略
                    if execution_mode == ExecutionMode.READ_MODE:
                        out = await self._execute_read_mode_refactored(
                            module_id, source_code, input_data, user_query, timeout,
                            fallback_policy=fallback_policy,
                        )
                    else:
                        out = await self._execute_write_mode_refactored(module_id, source_code, input_data, 
                                                       network_operations, user_query, timeout,
                                                       fallback_policy=fallback_policy)
                        out = await self._maybe_stepwise_on_replay_guard_failure(
                            out,
                            module_id=module_id,
                            user_query=user_query or input_data,
                            input_data=input_data,
                            fallback_policy=fallback_policy,
                        )
                    
            except Exception as e:
                logger.error(f"执行失败: {e}")
                out = {
                    "success": False,
                    "error": str(e),
                    "execution_mode": "unknown",
                    "data": None
                }
        finally:
            self._end_reliability_scope(snap)
            self.wasm_runtime.end_intent_history_scope()

        base = out or {
            "success": False,
            "error": "execute_with_mode_detection: empty result",
            "execution_mode": "unknown",
            "data": None,
        }
        return self._attach_reliability_fields(
            base,
            intent_instance_id=canon_intent,
            replay_enabled=replay_enabled,
            fallback_policy=fallback_policy,
            replay_conflict_policy=replay_conflict_policy,
            repair_attempt_budget=repair_attempt_budget,
            replay_allow_nondeterministic_writes=replay_allow_nondeterministic_writes,
        )

    async def _maybe_stepwise_on_replay_guard_failure(
        self,
        out: Dict[str, Any],
        *,
        module_id: str,
        user_query: str,
        input_data: str,
        fallback_policy: str,
    ) -> Dict[str, Any]:
        """首轮 / 增量等路径上 ReplayGuard 拒绝后，在 safe_stepwise 下尝试 stepwise。"""
        if not isinstance(out, dict) or out.get("success"):
            return out
        if out.get("error") != "replay_prefix_guard_failed":
            return out
        st = str(out.get("strategy") or "")
        if not st.startswith("replay_guard_"):
            return out
        if fallback_policy == "fail_fast":
            audit = dict(out)
            audit["fail_fast_short_circuit"] = True
            audit.setdefault("final_mode", "program")
            audit.setdefault("fallback_reason", audit.get("fallback_reason") or "replay_conflict")
            audit.setdefault("fallback_to_stepwise_success", None)
            self._finalize_fallback_audit_fields(audit)
            return audit
        return await self._try_stepwise_after_program_failure(
            out,
            module_id=module_id,
            user_query=user_query,
            input_data=input_data,
            fallback_policy=fallback_policy,
            fallback_reason="replay_conflict",
        )

    async def _maybe_stepwise_after_debug_replay_guard(
        self,
        replay_failure: Dict[str, Any],
        *,
        module_id: str,
        user_query: str,
        input_data: str,
        fallback_policy: str,
        finalize_write_debug: bool = False,
    ) -> Dict[str, Any]:
        """调试路径上 ReplayGuard 失败后：可选先收尾写模式调试历史，再尝试 stepwise。"""
        if finalize_write_debug:
            try:
                self._finalize_debug_history()
            except Exception:
                pass
        return await self._maybe_stepwise_on_replay_guard_failure(
            replay_failure,
            module_id=module_id,
            user_query=user_query or input_data,
            input_data=input_data,
            fallback_policy=fallback_policy,
        )

    def _replay_guard_for_source(self, source_code: str):
        """已提交写序列 H 与源码静态抽取的 H' 做 strict 前缀比对（见 replay_guard）。"""
        from .replay_guard import ReplayGuardResult, check_write_prefix

        pol = getattr(self.wasm_runtime, "replay_conflict_policy", "strict_prefix") or "strict_prefix"
        if pol == "off":
            return ReplayGuardResult(replay_allowed=True)
        if not getattr(self.wasm_runtime, "replay_enabled", True):
            return ReplayGuardResult(replay_allowed=True)
        hm = self.wasm_runtime.history_manager
        if hm is None:
            return ReplayGuardResult(replay_allowed=True)
        H = hm.get_committed_write_sequence()
        if not H:
            return ReplayGuardResult(replay_allowed=True)
        H_prime = self.mode_detector.extract_write_mcp_tool_sequence(source_code)
        return check_write_prefix(H, H_prime, policy="strict_prefix")

    def _replay_guard_failure_dict(
        self,
        gr,
        *,
        strategy_suffix: str,
        transaction_id: Optional[str] = None,
        extra_debug: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        dbg = {
            "replay_allowed": False,
            "replay_conflict_type": gr.conflict_type,
            "prefix_conflict_at_index": gr.conflict_index,
            "fallback_reason": "replay_conflict",
        }
        if extra_debug:
            dbg.update(extra_debug)
        out: Dict[str, Any] = {
            "success": False,
            "error": "replay_prefix_guard_failed",
            "execution_mode": "write_mode",
            "strategy": f"replay_guard_{strategy_suffix}",
            "replay_allowed": False,
            "replay_conflict_type": gr.conflict_type,
            "prefix_conflict_at_index": gr.conflict_index,
            "fallback_reason": "replay_conflict",
            "debug_info": dbg,
        }
        if transaction_id is not None:
            out["transaction_id"] = transaction_id
        return out

    async def _prepare_stepwise_context(self) -> None:
        hm = getattr(self.wasm_runtime, "history_manager", None)
        if hm is not None:
            if hasattr(hm, "clear_q_working"):
                hm.clear_q_working()
            hm.clear_q_history()
        try:
            self.wasm_runtime.set_execution_mode("read_only")
        except Exception as e:
            logger.warning("stepwise 准备阶段 set_execution_mode(read_only) 失败: %s", e)

    async def _run_static_stepwise_from_input(
        self,
        common: Dict[str, Any],
        input_data: str,
    ) -> Optional[Dict[str, Any]]:
        """若 ``input_data`` 中无 ``stepwise_plan`` 返回 ``None``；否则返回与旧版静态路径相同形态的结果 dict。"""
        from .stepwise_executor import StepwiseExecutor, parse_stepwise_plan_from_input

        plan = parse_stepwise_plan_from_input(input_data)
        if not plan:
            return None
        executor = StepwiseExecutor(self.wasm_runtime)
        run = await executor.run_sequence(plan)
        ok = run.success
        return {
            **common,
            "success": ok,
            "strategy": "stepwise_sequence_complete" if ok else "stepwise_sequence_failed",
            "data": {"stepwise_trace": run.trace},
            "error": run.error,
            "fallback_to_stepwise_success": ok,
        }

    async def _fallback_to_stepwise(
        self,
        *,
        module_id: str,
        user_query: str,
        input_data: str,
        fallback_reason: str,
        prior_result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        await self._prepare_stepwise_context()
        common: Dict[str, Any] = {
            "fallback_triggered": True,
            "fallback_reason": fallback_reason,
            "final_mode": "stepwise",
            "execution_mode": "stepwise",
            "module_id": module_id,
        }
        ps = (prior_result or {}).get("strategy")
        if ps is not None:
            common["program_prior_strategy"] = ps

        agent_attempt: Optional[Dict[str, Any]] = None
        agent_from_exception = False

        if self._stepwise_external_handler is not None:
            try:
                maybe = await self._stepwise_external_handler(
                    wasm_runtime=self.wasm_runtime,
                    user_query=user_query,
                    input_data=input_data,
                    module_id=module_id,
                    fallback_reason=fallback_reason,
                    prior_result=prior_result or {},
                )
                if isinstance(maybe, dict):
                    if maybe.get("success"):
                        out = dict(common)
                        out.update(maybe)
                        out.setdefault(
                            "fallback_to_stepwise_success",
                            bool(maybe.get("success", False)),
                        )
                        return out
                    agent_attempt = maybe
            except Exception as e:
                logger.exception("stepwise 外部 handler 失败: %s", e)
                agent_from_exception = True
                agent_attempt = {
                    "success": False,
                    "error": str(e),
                    "strategy": "stepwise_external_exception",
                    "data": None,
                }

        if agent_attempt is not None:
            static_out = await self._run_static_stepwise_from_input(common, input_data)
            if static_out is not None and static_out.get("success"):
                merged = dict(common)
                merged.update(static_out)
                d = dict(static_out.get("data") or {})
                d["stepwise_agent_attempt"] = {
                    "strategy": agent_attempt.get("strategy"),
                    "error": agent_attempt.get("error"),
                    "data": agent_attempt.get("data"),
                    "from_exception": agent_from_exception,
                }
                merged["data"] = d
                merged["strategy"] = (
                    "stepwise_static_recovered_after_agent_exception"
                    if agent_from_exception
                    else "stepwise_static_recovered_after_agent_fail"
                )
                merged["error"] = static_out.get("error")
                merged.setdefault(
                    "fallback_to_stepwise_success",
                    bool(static_out.get("success", False)),
                )
                return merged
            if static_out is not None:
                out = dict(common)
                out.update(agent_attempt)
                out.setdefault(
                    "fallback_to_stepwise_success",
                    bool(agent_attempt.get("success", False)),
                )
                dd: Dict[str, Any] = {}
                ad = agent_attempt.get("data")
                if isinstance(ad, dict):
                    dd.update(ad)
                dd["stepwise_static_attempt"] = {
                    "strategy": static_out.get("strategy"),
                    "error": static_out.get("error"),
                    "trace": (static_out.get("data") or {}).get("stepwise_trace"),
                }
                out["data"] = dd if dd else {"stepwise_static_attempt": dd["stepwise_static_attempt"]}
                return out
            out = dict(common)
            out.update(agent_attempt)
            out.setdefault(
                "fallback_to_stepwise_success",
                bool(agent_attempt.get("success", False)),
            )
            return out

        static_out = await self._run_static_stepwise_from_input(common, input_data)
        if static_out is None:
            return {
                **common,
                "success": False,
                "strategy": "stepwise_no_plan",
                "error": "no_stepwise_plan_in_input_data",
                "fallback_to_stepwise_success": False,
                "data": None,
            }
        return static_out

    async def _try_stepwise_after_program_failure(
        self,
        prior: Dict[str, Any],
        *,
        module_id: str,
        user_query: str,
        input_data: str,
        fallback_policy: str,
        fallback_reason: str,
    ) -> Dict[str, Any]:
        if fallback_policy != "safe_stepwise":
            audit = dict(prior)
            audit.setdefault("fail_fast_short_circuit", True)
            audit.setdefault("final_mode", "program")
            if audit.get("fallback_reason") is None:
                audit["fallback_reason"] = fallback_reason
            audit.setdefault("fallback_to_stepwise_success", None)
            SeparatedExecutionEngine._finalize_fallback_audit_fields(audit)
            return audit
        if prior.get("success"):
            return prior
        fb = await self._fallback_to_stepwise(
            module_id=module_id,
            user_query=user_query,
            input_data=input_data,
            fallback_reason=fallback_reason,
            prior_result=prior,
        )
        if fb.get("fallback_to_stepwise_success"):
            return fb
        merged = dict(prior)
        merged["stepwise_fallback"] = fb
        merged["fallback_triggered"] = True
        return merged

    async def _execute_incremental_execution(self, module_id: str, source_code: str, 
                                           input_data: str, execution_point: str,
                                           fixed_api_params: Dict[str, Any],
                                           user_query: Optional[str] = None) -> Dict[str, Any]:
        """增量执行 - 按照设计要求：从失败点继续执行，不重新编译
        
        真正的增量执行策略：
        1. API调用错误：只修复API参数，从失败的API调用点继续执行
        2. 使用Q_history缓存机制避免重复API调用
        3. 不重新编译整个Wasm模块
        """
        try:
            logger.info(f"🔄 开始真正的增量执行: {execution_point}")
            logger.info(f"修复的API参数: {fixed_api_params}")
            
            logger.info("🔄 启用Q_history缓存复用机制，避免重复API调用")
            self.wasm_runtime.history_manager.rollback_to_q_history()

            gr = self._replay_guard_for_source(source_code)
            if not gr.replay_allowed:
                logger.warning(
                    "ReplayGuard 拒绝增量执行: type=%s index=%s",
                    gr.conflict_type,
                    gr.conflict_index,
                )
                return self._replay_guard_failure_dict(
                    gr,
                    strategy_suffix="incremental_blocked",
                    extra_debug={
                        "incremental_execution": True,
                        "execution_point": execution_point,
                    },
                )
            
            # 设置增量执行模式
            self.wasm_runtime.set_execution_mode("write_mode")
            
            # 创建新的事务ID用于增量执行
            import uuid
            incremental_transaction_id = f"incremental_{uuid.uuid4()}"
            
            # 开始新事务
            self.atomicity_manager.create_transaction_with_id(
                incremental_transaction_id, source_code, user_query or input_data
            )
            self.atomicity_manager.start_transaction(incremental_transaction_id)
            
            try:
                # 真正的增量执行：使用修复后的API参数，但不重新编译
                logger.info("🔄 执行真正的增量执行策略")
                
                # 关键修复：对于API调用错误，我们不需要重新编译整个模块
                # 而是使用修复后的参数，让WasmRuntime从Q_history中获取缓存结果
                # 这样可以从失败的API调用点继续执行，而不需要重新编译
                
                # 设置修复后的API参数到WasmRuntime中
                if fixed_api_params:
                    logger.info(f"🔧 应用修复后的API参数: {fixed_api_params}")
                    # 将修复后的参数存储到WasmRuntime中，供后续API调用使用
                    self.wasm_runtime.set_fixed_api_params(fixed_api_params)
                
                # 关键：直接调用WASM运行时的call_function方法
                # WasmRuntime内部会使用Q_history缓存机制和修复后的参数
                logger.info("🚀 从失败点继续执行Wasm代码（不重新编译）")
                result = self.wasm_runtime.call_function(module_id, "execute", [input_data])
                logger.info(f"✅ 增量执行WASM函数调用成功: {result}")
                
                # 处理结果
                processed_data = self._process_execution_result(result)
                
                # 提交事务
                await self.atomicity_manager.commit_transaction(incremental_transaction_id)
                
                logger.info("  真正的增量执行完成 - 未重新编译整个模块")
                return {
                    "success": True,
                    "execution_mode": "incremental",
                    "execution_point": execution_point,
                    "data": processed_data,
                    "transaction_id": incremental_transaction_id,
                    "debug_info": {
                        "q_history_status": self.wasm_runtime.history_manager.get_q_history_status(),
                        "fixed_api_params": fixed_api_params,
                        "cache_reuse_enabled": True,
                        "incremental_execution": True,
                        "no_recompilation": True
                    }
                }
                
            except Exception as execution_error:
                logger.error(f"❌ 增量执行过程中出错: {execution_error}")
                
                # 回滚事务
                await self.atomicity_manager.rollback_transaction(incremental_transaction_id)
                
                # 如果增量执行失败，返回错误信息
                return {
                    "success": False,
                    "error": f"增量执行失败: {execution_error}",
                    "execution_mode": "incremental",
                    "execution_point": execution_point,
                    "transaction_id": incremental_transaction_id,
                    "debug_info": {
                        "q_history_status": self.wasm_runtime.history_manager.get_q_history_status(),
                        "fixed_api_params": fixed_api_params,
                        "execution_error": str(execution_error),
                        "incremental_execution": True
                    }
                }
            
        except Exception as e:
            logger.error(f"❌ 增量执行失败: {e}")
            return {
                "success": False,
                "error": f"增量执行失败: {e}",
                "execution_mode": "incremental",
                "data": None
            }
    async def _execute_read_mode_refactored(self, module_id: str, source_code: str, input_data: str, 
                                           user_query: Optional[str] = None, timeout: Optional[int] = None,
                                           *,
                                           fallback_policy: str = "safe_stepwise") -> Dict[str, Any]:
        """执行读取模式（重构版本：直接执行+错误调试）"""
        try:
            logger.info("使用读取模式执行：直接执行+错误调试")
            
            # 设置读取模式
            self.wasm_runtime.set_execution_mode("read_only")
            
            # 创建事务记录
            transaction_id = self.atomicity_manager.create_transaction(source_code, user_query or input_data)
            self.atomicity_manager.start_transaction(transaction_id)
            
            try:
                # 直接调用WASM运行时的call_function方法
                result = self.wasm_runtime.call_function(module_id, "execute", [input_data])
                logger.info(f"WASM函数调用结果: {result}")
                
                # 处理结果
                processed_data = self._process_execution_result(result)
                
                # 提交事务
                await self.atomicity_manager.commit_transaction(transaction_id)
                
                final_result = {
                    "success": True,
                    "data": processed_data,
                    "execution_mode": "read_mode",
                    "strategy": "direct_execution_refactored",
                    "transaction_id": transaction_id,
                    "raw_result": result
                }
                    
                # 记录执行历史
                self._record_execution_history(module_id, "read_mode", final_result)
                
                return final_result
                
            except Exception as execution_error:
                # 执行失败，进入调试
                logger.error(f"读取模式执行失败: {execution_error}")
                
                # 创建调试会话（与写模式相同）
                debug_session_id = f"debug_{transaction_id}_{int(time.time())}"
                self.atomicity_manager.mark_debugging(transaction_id, debug_session_id)
                
                # 创建历史备份（即使读模式无写，也为一致性）
                # if hasattr(self.wasm_runtime, 'history_manager') and self.wasm_runtime.history_manager:
                #     # 新版本HistoryManager (Q_history/Q_working机制)
                #     logger.info(f"新版本HistoryManager，跳过备份快照创建: {transaction_id}")
                
                #  调试循环（复制写模式逻辑，调整日志为"读取模式"）
                max_debug_retries = 3
                current_error = execution_error
                current_source_code = source_code
                
                for debug_attempt in range(max_debug_retries):
                    try:
                        logger.warning(f"🔧 读取模式调试尝试 {debug_attempt + 1}/{max_debug_retries}，会话 {debug_session_id}")
                        
                        # 检查是否是MCP调用错误
                        mcp_error_info = self._extract_mcp_error_info(current_error, current_source_code)
                        if self._is_mcp_call_error(current_error):
                            logger.info(f"🔧 检测到MCP调用错误，进入专用MCP调试...")
                            if hasattr(self.wasm_runtime, 'mcp_debug_manager') and self.wasm_runtime.mcp_debug_manager:
                                mcp_debug_result = await self.wasm_runtime.mcp_debug_manager.debug_mcp_call(
                                    tool_name=mcp_error_info["tool_name"],
                                    parameters=mcp_error_info.get("parameters", {}),
                                    error_message=str(current_error),
                                    user_input=user_query or input_data
                                )
                                if mcp_debug_result and mcp_debug_result.get("success", False):
                                    # MCP调试成功，重新执行
                                    logger.info(f"✅ MCP调试成功，重试执行...")
                                    try:
                                        result = self.wasm_runtime.call_function(module_id, "execute", [input_data])
                                        processed_data = self._process_execution_result(result)
                                        
                                        await self.atomicity_manager.commit_transaction(transaction_id)
                                        
                                        return {
                                            "success": True,
                                            "data": processed_data,
                                            "execution_mode": "read_mode",
                                            "strategy": "mcp_debug_retry_success",
                                            "transaction_id": transaction_id,
                                            "debug_session_id": debug_session_id,
                                            "retry_attempt": debug_attempt + 1,
                                            "raw_result": result
                                        }
                                    except Exception as retry_error:
                                        logger.warning(f"❌ MCP调试后重新执行失败: {retry_error}")
                                        current_error = retry_error
                                else:
                                    logger.warning(f"❌ MCP调试失败，转到常规debug流程")
                        else:
                            logger.info("使用常规debug流程")
                        
                        #  常规debug流程：生成代码、编译、执行
                        logger.info(f"📝 常规debug流程：尝试 {debug_attempt + 1}")
                        debug_result = await self.error_handler.handle_execution_failure(
                            module_id=module_id,
                            source_code=current_source_code,
                            execution_error=str(current_error),
                            input_data=input_data,
                            user_query=user_query,
                            transaction_id=transaction_id
                        )
                        
                        if not debug_result or not debug_result.get("success", False):
                            logger.warning(f"⏭️ 调试尝试 {debug_attempt + 1} 代码生成失败")
                            if debug_attempt == max_debug_retries - 1:
                                logger.error(f"❌ 所有调试尝试代码生成都失败")
                                await self.atomicity_manager.rollback_transaction(transaction_id)
                                return {
                                    "success": False,
                                    "error": str(current_error),
                                    "execution_mode": "read_mode",
                                    "strategy": "debug_all_code_gen_failed",
                                    "transaction_id": transaction_id,
                                    "debug_session_id": debug_session_id,
                                    "debug_info": {
                                        "attempts": debug_attempt + 1,
                                        "max_retries": max_debug_retries,
                                        "last_error": debug_result.get('error', '代码生成失败') if debug_result else '无响应'
                                    }
                                }
                            current_error = Exception("代码生成失败，继续下次尝试")
                            continue
                        
                        if debug_result.get("action") == "incremental_execution":
                            logger.info("🔄 读取模式调试：采用增量执行策略")
                            incremental_result = await self._execute_incremental_execution(
                                module_id=module_id,
                                source_code=current_source_code,
                                input_data=input_data,
                                execution_point=debug_result.get("execution_point", "从失败点继续"),
                                fixed_api_params=debug_result.get("fixed_api_params", {}),
                                user_query=user_query,
                            )
                            if incremental_result.get("success", False):
                                logger.info("✅ 读取模式调试增量执行成功")
                                await self.atomicity_manager.commit_transaction(transaction_id)
                                return incremental_result
                            logger.warning(
                                "⚠️ 读取模式调试增量执行失败: %s",
                                incremental_result.get("error", "未知错误"),
                            )
                            if incremental_result.get("error") == "replay_prefix_guard_failed":
                                try:
                                    await self.atomicity_manager.rollback_transaction(transaction_id)
                                except Exception as e:
                                    logger.warning(
                                        "rollback before read-debug incremental replay→stepwise: %s",
                                        e,
                                    )
                                return await self._maybe_stepwise_after_debug_replay_guard(
                                    incremental_result,
                                    module_id=module_id,
                                    user_query=user_query or input_data,
                                    input_data=input_data,
                                    fallback_policy=fallback_policy,
                                    finalize_write_debug=False,
                                )
                            continue
                        
                        #  调试成功，新代码生成
                        new_source_code = (
                            debug_result.get("new_source_code")
                            or debug_result.get("fixed_code")
                            or current_source_code
                        )
                        self.atomicity_manager.update_source_code(transaction_id, new_source_code)
                        logger.info(f"✅ 调试尝试 {debug_attempt + 1} 生成了新代码，长度: {len(new_source_code)} 字符")
                        
                        if debug_result.get("enable_q_history_cache", False):
                            logger.info("🔄 读取模式调试：启用 Q_history 缓存复用，执行回滚")
                            self.wasm_runtime.history_manager.rollback_to_q_history()
                            gr = self._replay_guard_for_source(new_source_code)
                            if not gr.replay_allowed:
                                logger.warning(
                                    "ReplayGuard 拒绝读取模式调试重编译路径: type=%s index=%s",
                                    gr.conflict_type,
                                    gr.conflict_index,
                                )
                                try:
                                    await self.atomicity_manager.rollback_transaction(transaction_id)
                                except Exception as e:
                                    logger.warning(
                                        "rollback before read-debug recompile replay→stepwise: %s",
                                        e,
                                    )
                                rep = self._replay_guard_failure_dict(
                                    gr,
                                    strategy_suffix="read_debug_recompile_blocked",
                                    transaction_id=transaction_id,
                                    extra_debug={
                                        "debug_session_id": debug_session_id,
                                        "retry_attempt": debug_attempt + 1,
                                    },
                                )
                                return await self._maybe_stepwise_after_debug_replay_guard(
                                    rep,
                                    module_id=module_id,
                                    user_query=user_query or input_data,
                                    input_data=input_data,
                                    fallback_policy=fallback_policy,
                                    finalize_write_debug=False,
                                )
                        
                        #  重新编译代码
                        compilation_result = await self._compile_source_code(new_source_code, module_id)
                        if not compilation_result.get("success", False):
                            logger.warning(f"❌ 调试尝试 {debug_attempt + 1} 编译失败")
                            if debug_attempt == max_debug_retries - 1:
                                logger.error(f"❌ 所有调试尝试编译都失败")
                                await self.atomicity_manager.rollback_transaction(transaction_id)
                                return {
                                    "success": False,
                                    "error": str(current_error),
                                    "execution_mode": "read_mode",
                                    "strategy": "debug_compilation_failed",
                                    "transaction_id": transaction_id,
                                    "debug_session_id": debug_session_id,
                                    "debug_info": {
                                        "attempts": debug_attempt + 1,
                                        "max_retries": max_debug_retries,
                                        "compilation_error": compilation_result.get('error', '未知错误')
                                    }
                                }
                            # 更新错误继续下次尝试
                            current_error = Exception(f"编译失败: {compilation_result.get('error', '未知错误')}")
                            current_source_code = new_source_code
                            continue
                        
                        #  重新执行
                        logger.info(f"🔄 调试尝试 {debug_attempt + 1} 编译成功，开始重新执行...")
                        try:
                            result = self.wasm_runtime.call_function(module_id, "execute", [input_data])
                            processed_data = self._process_execution_result(result)
                            
                            #  执行成功
                            logger.info(f"  读取模式调试尝试 {debug_attempt + 1} 执行成功！")
                            await self.atomicity_manager.commit_transaction(transaction_id)
                            
                            return {
                                "success": True,
                                "data": processed_data,
                                "execution_mode": "read_mode",
                                "strategy": "debug_retry_success",
                                "transaction_id": transaction_id,
                                "debug_session_id": debug_session_id,
                                "retry_source_code": new_source_code,
                                "retry_attempt": debug_attempt + 1,
                                "raw_result": result
                            }
                            
                        except Exception as retry_error:
                            logger.warning(f"❌ 调试尝试 {debug_attempt + 1} 执行失败: {retry_error}")
                            # 更新错误供下次循环使用
                            current_error = retry_error
                            current_source_code = new_source_code
                            
                            if debug_attempt == max_debug_retries - 1:
                                logger.error(f"❌ 所有调试尝试执行都失败")
                                await self.atomicity_manager.rollback_transaction(transaction_id)
                                return {
                                    "success": False,
                                    "error": str(retry_error),
                                    "execution_mode": "read_mode",
                                    "strategy": "debug_execution_failed",
                                    "transaction_id": transaction_id,
                                    "debug_session_id": debug_session_id,
                                    "debug_info": {
                                        "attempts": debug_attempt + 1,
                                        "max_retries": max_debug_retries,
                                        "execution_error": str(retry_error),
                                        "last_generated_code": new_source_code
                                    }
                                }
                            # 继续下一次尝试
                            
                    except Exception as debug_exception:
                        logger.error(f"💥 读取模式调试尝试 {debug_attempt + 1} 异常: {debug_exception}")
                        if debug_attempt == max_debug_retries - 1:
                            await self.atomicity_manager.rollback_transaction(transaction_id)
                            return {
                                "success": False,
                                "error": str(execution_error),
                                "execution_mode": "read_mode",
                                "strategy": "debug_exception",
                                "transaction_id": transaction_id,
                                "debug_session_id": debug_session_id,
                                "debug_info": {
                                    "attempts": debug_attempt + 1,
                                    "max_retries": max_debug_retries,
                                    "debug_exception": str(debug_exception)
                                }
                            }
                
                #  安全措施：理论上不应到达这里
                await self.atomicity_manager.rollback_transaction(transaction_id)
                return {
                    "success": False,
                    "error": str(execution_error),
                    "execution_mode": "read_mode",
                    "strategy": "debug_unexpected_end",
                    "transaction_id": transaction_id,
                    "debug_session_id": debug_session_id,
                    "debug_info": {"error": "调试循环意外结束"}
                }
                
        except Exception as e:
            logger.error(f"读取模式执行异常: {e}")
            return {
                "success": False,
                "error": str(e),
                "execution_mode": "read_mode",
                "strategy": "direct_execution_refactored"
            }
    
    async def _execute_write_mode_refactored(self, module_id: str, source_code: str, input_data: str, 
                                            network_operations: List[NetworkOperation], 
                                            user_query: Optional[str] = None, timeout: Optional[int] = None,
                                            *,
                                            fallback_policy: str = "safe_stepwise") -> Dict[str, Any]:
        """执行写入模式（重构版本：历史缓存+错误重启）"""
        
        # 在事务上下文创建前做 ReplayGuard：避免 _start_new_transaction_for_context 清空 Q_history 后 H 恒为空
        gr = self._replay_guard_for_source(source_code)
        if not gr.replay_allowed:
            return self._replay_guard_failure_dict(
                gr,
                strategy_suffix="initial_write_guard",
                extra_debug={"initial_write_mode_guard": True},
            )

        # 使用事务上下文管理器确保原子性
        with self.transaction_context.transaction(source_code, user_query or input_data, self.wasm_runtime) as transaction_data:
            transaction_id = None  # 提前初始化，避免异常处理时变量未定义
            try:
                logger.info("使用写入模式执行：历史缓存+错误重启")
                
                # 设置写入模式
                self.wasm_runtime.set_execution_mode("write_mode")
                
                # 直接调用WASM运行时的call_function方法
                result = self.wasm_runtime.call_function(module_id, "execute", [input_data])
                logger.info(f"WASM函数调用结果: {result}")
                
                #  关键修复：安全获取事务ID，避免在上下文内过早验证事务状态
                transaction_id = transaction_data["transaction_id"]
                
                #  移除过早的事务状态验证，以免在事务上下文中直接验证造成状态不一致
                
                # 处理结果（在事务上下文中）
                processed_data = self._process_execution_result(result)
                
                final_result = {
                    "success": True,
                    "data": processed_data,
                    "execution_mode": "write_mode",
                    "strategy": "history_cache_execution_refactored",
                    "transaction_id": transaction_id,
                    "network_operations": network_operations,
                    "raw_result": result
                }
                
                #  修复事务状态泄露：使用异步安全的事务状态验证
                def increment_mcp_callback():
                    """事务成功后的回调，异步安全地更新MCP调用计数"""
                    try:
                        #  关键修复：使用异步调度避免阻塞事务提交
                        self._safe_increment_mcp_count(transaction_id)
                        logger.debug(f"事务 {transaction_id} MCP计数更新已安排")
                    except Exception as e:
                        logger.error(f"MCP调用计数更新安排失败: {e}")
                
                #  确保回调机制健壮性：强制初始化回调列表
                callbacks = self._ensure_post_commit_callbacks(transaction_data)
                callbacks.append(increment_mcp_callback)
                logger.debug(f"事务 {transaction_id} MCP计数回调已成功注册")
                
                # 记录执行历史
                self._record_execution_history(module_id, "write_mode", final_result)
                
                return final_result
                
            except Exception as execution_error:
                # 执行失败，记录错误信息
                logger.error(f"写入模式执行失败: {execution_error}")
                
                # 安全获取事务ID，避免变量未定义错误
                if transaction_id is None:
                    try:
                        transaction_id = transaction_data["transaction_id"]
                    except Exception as id_error:
                        logger.warning(f"无法从事务数据获取ID: {id_error}")
                        transaction_id = f"fallback_{int(time.time())}"
                
                # 标记调试状态
                debug_session_id = f"debug_write_mode_{int(time.time())}"
                self.atomicity_manager.mark_debugging(transaction_id, debug_session_id)
                
                # 创建历史备份（与读模式保持一致）
                # if hasattr(self.wasm_runtime, 'history_manager') and self.wasm_runtime.history_manager:
                #     # 新版本HistoryManager (Q_history/Q_working机制)
                #     logger.info(f"新版本HistoryManager，跳过备份快照创建: {transaction_id}")
                
                #  修复：使用写入模式的完整debug循环，支持MCP错误检测和多次重试
                logger.info(f"🚀 开始写入模式debug循环，调试会话 {debug_session_id}")
                return await self._execute_write_mode_debug_loop(
                    module_id=module_id,
                    source_code=source_code,
                    execution_error=execution_error,
                    input_data=input_data,
                    user_query=user_query,
                    transaction_id=transaction_id,
                    debug_session_id=debug_session_id,
                    max_retries=3,
                    fallback_policy=fallback_policy,
                )
                
                #  注意：原有的debug流程已被新的debug循环替代
                # (旧代码已删除)
                
            except Exception as e:
                logger.error(f"写入模式执行异常: {e}")
                return {
                    "success": False,
                    "error": str(e),
                    "execution_mode": "write_mode",
                    "strategy": "write_mode_exception"
                }
    
    def _process_execution_result(self, result: Any) -> Any:
        """处理执行结果"""
        return result
    
    def _record_execution_history(self, module_id: str, execution_mode: str, 
                                result: Dict[str, Any]) -> None:
        """记录执行历史"""
        logger.info(f"记录执行历史: module_id={module_id}, mode={execution_mode}, success={result.get('success', False)}")

    def _safe_increment_mcp_count(self, transaction_id: str):
        """  安全地增加MCP调用计数，避免事务上下文冲突"""
        try:
            #  异步调度，延迟验证以避免事务上下文冲突
            asyncio.create_task(self._async_increment_mcp_count(transaction_id))
            logger.debug(f"事务 {transaction_id} MCP计数异步更新已安排")
        except Exception as e:
            logger.error(f"MCP计数更新安排失败: {e}")
    
    async def _async_increment_mcp_count(self, transaction_id: str):
        """ 异步增加MCP调用计数，安全的事务状态验证"""
        try:
            #  短暂延迟，等待事务提交完成
            await asyncio.sleep(0.1)
            
            #  现在安全地验证事务状态
            if self.atomicity_manager.validate_transaction_state(transaction_id):
                #  修复：检查事务是否还在活跃状态
                if transaction_id in self.atomicity_manager.active_transactions:
                    self.atomicity_manager.increment_mcp_call_count(transaction_id)
                    logger.debug(f"事务 {transaction_id} MCP计数已更新")
                else:
                    logger.info(f"事务 {transaction_id} 已完成，跳过MCP计数更新")
            else:
                logger.warning(f"事务 {transaction_id} 状态验证失败，跳过MCP计数更新")
        except Exception as e:
            import traceback
            logger.error(f"MCP计数更新失败: {e}")
            logger.error(f"MCP计数更新详细错误: {traceback.format_exc()}")
    
    def _ensure_post_commit_callbacks(self, transaction_data: dict) -> list:
        """ 确保post_commit_callbacks存在，防止状态泄漏"""
        try:
            # 强制初始化回调列表
            if "post_commit_callbacks" not in transaction_data:
                transaction_data["post_commit_callbacks"] = []
                logger.debug("初始化post_commit_callbacks列表")
            
            # 确保回调和列表可以正常使用
            callbacks = transaction_data["post_commit_callbacks"]
            if not isinstance(callbacks, list):
                logger.warning("post_commit_callbacks不是列表类型，重新初始化")
                callbacks = []
                transaction_data["post_commit_callbacks"] = callbacks
            
            logger.debug(f"回调列表状态正常，当前回调数量: {len(callbacks)}")
            return callbacks
            
        except Exception as e:
            logger.error(f"确保回调列表存在时出错: {e}")
            # 返回空列表作为fallback
            return []
    
    async def _compile_source_code(self, source_code: str, module_id: str) -> Dict[str, Any]:
        """编译 Rust 源代码为 WASM（编译前先经服务端 Π projection）。"""
        try:
            logger.info(f"开始编译模块 {module_id} 的源代码")

            semantic_info_pre = {
                "module_id": module_id,
                "source_type": "rust",
                "compilation_target": "wasm",
                "features": ["std", "serde", "serde_json"],
            }
            proj = project_tool_program(source_code, semantic_info_pre)
            if not proj.ok:
                err_text = "Π(projection) 拒绝: " + "; ".join(proj.errors)
                logger.warning(err_text)
                return {
                    "success": False,
                    "error": err_text,
                    "wasm_bytes": None,
                    "projection_rejected": True,
                    "projection_errors": proj.errors,
                    "projection_diagnostics": proj.diagnostics,
                }

            source_code = proj.projected_source

            semantic_info = {
                "module_id": module_id,
                "source_type": "rust",
                "compilation_target": "wasm",
                "features": ["std", "serde", "serde_json"],
                "projection_diagnostics": proj.diagnostics,
            }

            compilation_result = await self.compilation_engine.compile_rust_to_wasm(
                source_code=source_code,
                semantic_info=semantic_info
            )
            
            if compilation_result["success"]:
                wasm_data = compilation_result.get("wasm_bytes")
                if wasm_data:
                    load_success = self.wasm_runtime.instantiate_module(module_id, wasm_data)
                    if load_success:
                        logger.info(f"WASM 模块 {module_id} 加载成功")
                    else:
                        return {"success": False, "error": f"WASM 模块加载失败"}
            
            return compilation_result
            
        except Exception as e:
            logger.error(f"编译过程出错: {e}")
            return {"success": False, "error": f"编译过程出错: {e}"}
    
    async def _handle_compilation_failure(self, module_id: str, source_code: str, 
                                        compilation_result: Dict[str, Any], input_data: str, user_query: Optional[str] = None) -> Dict[str, Any]:
        """处理编译失败 - 使用LLM重新生成代码（支持多次重试）"""
        try:
            logger.info("🔧 编译失败，使用LLM重新生成代码...")
            
            # 设置最大重试次数
            max_compilation_retries = 3
            current_source_code = source_code
            current_compilation_result = compilation_result
            
            for retry_attempt in range(max_compilation_retries):
                try:
                    logger.warning(f"🔧 编译调试尝试 {retry_attempt + 1}/{max_compilation_retries}")
                    
                    # 创建编译错误异常
                    compilation_error = Exception(f"编译失败: {current_compilation_result.get('error', '未知错误')}")
                    
                    # 使用ErrorHandler处理编译错误
                    error_context = self.error_handler.analyze_error(compilation_error, {
                        "module_id": module_id,
                        "source_code": current_source_code,
                        "input_data": input_data,
                        "user_query": user_query,
                        "compilation_result": current_compilation_result,
                        "retry_attempt": retry_attempt + 1,
                        "max_retries": max_compilation_retries
                    })
                    
                    # 调用ErrorHandler的编译错误处理方法
                    debug_result = await self.error_handler._handle_compilation_error(
                        error_context, 
                        {
                            "module_id": module_id,
                            "source_code": current_source_code,
                            "input_data": input_data,
                            "user_query": user_query,
                            "compilation_result": current_compilation_result,
                            "retry_attempt": retry_attempt + 1,
                            "max_retries": max_compilation_retries
                        }
                    )
                    
                    if not debug_result.get("success", False):
                        logger.warning(f"⏭️ 编译调试尝试 {retry_attempt + 1} 代码生成失败")
                        if retry_attempt == max_compilation_retries - 1:
                            logger.error(f"❌ 所有编译调试尝试代码生成都失败")
                            return {
                                "success": False,
                                "error": debug_result.get("error", "编译错误处理失败"),
                                "execution_mode": "unknown",
                                "strategy": "compilation_debug_all_code_gen_failed",
                                "debug_info": {
                                    "attempts": retry_attempt + 1,
                                    "max_retries": max_compilation_retries,
                                    "last_error": debug_result.get('error', '代码生成失败')
                                }
                            }
                        continue  # 继续下一次尝试
                    
                    # 如果重新生成代码成功，尝试重新编译
                    fixed_code = debug_result.get("fixed_code", current_source_code)
                    logger.info(f"✅ 编译调试尝试 {retry_attempt + 1} 代码重新生成完成，长度: {len(fixed_code)} 字符")
                    
                    # 重新编译修复后的代码
                    logger.info(f"🔄 编译调试尝试 {retry_attempt + 1} 开始重新编译...")
                    new_compilation_result = await self._compile_source_code(fixed_code, module_id)
                    
                    if new_compilation_result.get("success", False):
                        logger.info(f"  编译调试尝试 {retry_attempt + 1} 重新编译成功！")
                        return {
                            "success": True,
                            "data": None,  # 需要进一步执行
                            "execution_mode": "unknown",  # 需要重新检测
                            "strategy": "compilation_debug_success",
                            "fixed_code": fixed_code,
                            "retry_attempt": retry_attempt + 1,
                            "debug_info": {
                                **debug_result.get("debug_info", {}),
                                "compilation_retry_attempt": retry_attempt + 1,
                                "max_compilation_retries": max_compilation_retries
                            }
                        }
                    else:
                        logger.warning(f"❌ 编译调试尝试 {retry_attempt + 1} 重新编译失败")
                        if retry_attempt == max_compilation_retries - 1:
                            logger.error(f"❌ 所有编译调试尝试重新编译都失败")
                            return {
                                "success": False,
                                "error": f"重新编译失败: {new_compilation_result.get('error', '未知错误')}",
                                "execution_mode": "unknown",
                                "strategy": "compilation_debug_all_recompilation_failed",
                                "debug_info": {
                                    "attempts": retry_attempt + 1,
                                    "max_retries": max_compilation_retries,
                                    "compilation_error": new_compilation_result.get('error', '未知错误'),
                                    "last_generated_code": fixed_code
                                }
                            }
                        # 更新当前状态，继续下一次尝试
                        current_source_code = fixed_code
                        current_compilation_result = new_compilation_result
                        continue
                        
                except Exception as debug_exception:
                    logger.error(f"💥 编译调试尝试 {retry_attempt + 1} 异常: {debug_exception}")
                    if retry_attempt == max_compilation_retries - 1:
                        return {
                            "success": False,
                            "error": f"编译调试异常: {debug_exception}",
                            "execution_mode": "unknown",
                            "strategy": "compilation_debug_exception",
                            "debug_info": {
                                "attempts": retry_attempt + 1,
                                "max_retries": max_compilation_retries,
                                "debug_exception": str(debug_exception)
                            }
                        }
                    continue
                
        except Exception as e:
            logger.error(f"编译失败处理异常: {e}")
            return {
                "success": False,
                "error": f"编译失败处理异常: {e}",
                "execution_mode": "unknown",
                "strategy": "compilation_debug_exception"
            }
    
    def clear_execution_data(self) -> None:
        """清空执行数据"""
        self.execution_history.clear()
        self.atomicity_manager.cleanup_old_transactions()
        logger.info("执行数据已清空")

    def get_execution_stats(self) -> Dict[str, Any]:
        """获取执行统计信息"""
        total_executions = len(self.execution_history)
        successful_executions = sum(1 for entry in self.execution_history if entry["success"])
        failed_executions = total_executions - successful_executions
        
        read_mode_count = sum(1 for entry in self.execution_history if entry["execution_mode"] == "read_mode")
        write_mode_count = sum(1 for entry in self.execution_history if entry["execution_mode"] == "write_mode")
        
        return {
            "total_executions": total_executions,
            "successful_executions": successful_executions,
            "failed_executions": failed_executions,
            "read_mode_count": read_mode_count,
            "write_mode_count": write_mode_count,
            "error_stats": self.error_handler.get_error_stats(),
            "atomicity_stats": self.atomicity_manager.get_atomicity_stats()
        }
    
    
    def _is_mcp_call_error(self, error: Exception) -> bool:
        """ 检测是否是MCP调用错误"""
        error_str = str(error).lower()
        error_type = type(error).__name__
        
        # MCP相关错误关键词
        mcp_error_keywords = [
            "mcp", "tool", "call_tool", "session_manager", 
            "call_mcp_tool_host", "invalid tool", "unknown tool",
            "tool not found", "parameter", "schema", "validation"
        ]
        
        # 检查错误消息是否包含MCP关键词
        is_mcp_error = any(keyword in error_str for keyword in mcp_error_keywords)
        
        logger.debug(f"错误类型: {error_type}, 包含MCP关键词: {is_mcp_error}")
        return is_mcp_error
    
    def _extract_mcp_error_info(self, error: Exception, source_code: str) -> Dict[str, Any]:
        """ 从错误信息中提取MCP调用相关信息"""
        error_str = str(error)
        import re
        
        # 定义常见的MCP工具名称模式
        tool_name_patterns = [
            r'tool["\']?\s*:\s*["\']([^"\']+)["\']',  # JSON格式
            r'call_tool\s*\(\s*["\']([^"\']+)["\']',  # 函数调用格式
            r'mcp_tool["\']?\s*:\s*["\']([^"\']+)["\']', # MCP相关
            r'tool_name["\']?\s*:\s*["\']([^"\']+)["\']' # 字段格式
        ]
        
        extracted_info = {
            "tool_name": "unknown_tool",
            "parameters": {},
            "error_type": type(error).__name__
        }
        
        # 尝试从错误信息中提取工具名称
        for pattern in tool_name_patterns:
            match = re.search(pattern, error_str, re.IGNORECASE)
            if match:
                extracted_info["tool_name"] = match.group(1)
                break
        
        # 如果没找到，尝试从源代码中分析
        if extracted_info["tool_name"] == "unknown_tool":
            extracted_info["tool_name"] = self._extract_tool_name_from_source(source_code)
        
        logger.info(f"提取MCP错误信息: {extracted_info}")
        return extracted_info
    
    def _extract_tool_name_from_source(self, source_code: str) -> str:

        """提取源代码中的工具名称"""
        import re
        
        # 常见的工具调用模式
        patterns = [
            r'call_mcp_tool\s*\(\s*["\']([^"\']+)["\']',  # WASM host function
            r'tool["\']?\s*:\s*["\']([^"\']+)["\']',       # JSON格式
            r'fetch\s*\(',          # HTTP工具
            r'read_file\s*\(',      # 文件工具
            r'search_files\s*\(',   # 搜索工具
            r'run_terminal_cmd\s*\('  # 终端工具
        ]
        
        for pattern in patterns:
            match = re.search(pattern, source_code, re.IGNORECASE)
            if match:
                if len(match.groups()) > 0:
                    return match.group(1)
                else:
                    # 对于需要单独定义的模式，提取工具名称
                    matched_text = match.group(0).lower()
                    if "fetch" in matched_text:
                        return "fetch"
                    elif "read_file" in matched_text:
                        return "read_file"
                    elif "search_files" in matched_text:
                        return "search_files"
                    elif "run_terminal_cmd" in matched_text:
                        return "run_terminal_cmd"
        
        return "unknown_tool"
    
    async def _execute_debug_loop(self, module_id: str, source_code: str, execution_error: Exception, 
                                 input_data: str, user_query: Optional[str], transaction_id: str, 
                                 debug_session_id: str, max_retries: int = 3,
                                 *,
                                 fallback_policy: str = "safe_stepwise") -> Dict[str, Any]:
        """ 完整的debug循环：多次重试直到成功或达到最大重试次数"""
        current_source_code = source_code
        
        for debug_attempt in range(max_retries):
            try:
                logger.warning(f"🔧 调试尝试 {debug_attempt + 1}/{max_retries}，会话 {debug_session_id}")
                logger.info(f"📝 当前源代码长度: {len(current_source_code)} 字符")
                
                # 调用error_handler处理错误 - 支持增量执行
                debug_result = await self.error_handler.handle_error(
                    error_context=self.error_handler.analyze_error(
                        execution_error,
                        {
                            "module_id": module_id,
                            "source_code": current_source_code,
                            "input_data": input_data,
                            "user_query": user_query,
                            "transaction_id": transaction_id,
                        },
                    ),
                    execution_context={
                        "module_id": module_id,
                        "source_code": current_source_code,
                        "input_data": input_data,
                        "user_query": user_query,
                        "transaction_id": transaction_id
                    }
                )
                
                if not debug_result or not debug_result.get("success", False):
                    logger.warning(f"⏭️  调试尝试 {debug_attempt + 1} 代码生成失败: {debug_result.get('error', '未知错误') if debug_result else '无响应'}")
                    if debug_attempt == max_retries - 1:
                        # 最后一次尝试也失败了
                        logger.error(f"❌ 所有 {max_retries} 次调试尝试代码生成都失败")
                        await self.atomicity_manager.rollback_transaction(transaction_id)
                        return {
                            "success": False,
                            "error": str(execution_error),
                            "execution_mode": "read_mode",
                            "strategy": "debug_all_code_gen_failed",
                            "transaction_id": transaction_id,
                            "debug_session_id": debug_session_id,
                            "debug_info": {
                                "attempts": debug_attempt + 1,
                                "max_retries": max_retries,
                                "last_error": debug_result.get('error', '代码生成失败') if debug_result else '无响应'
                            }
                        }
                    execution_error = Exception("代码生成失败，继续下次尝试")
                    continue  # 继续下一次尝试
                
                # 根据调试结果选择执行策略
                if debug_result.get("action") == "incremental_execution":
                    # 增量执行：不重新编译，从失败点继续
                    logger.info("🔄 采用增量执行策略")
                    incremental_result = await self._execute_incremental_execution(
                        module_id=module_id,
                        source_code=current_source_code,
                        input_data=input_data,
                        execution_point=debug_result.get("execution_point", "从失败点继续"),
                        fixed_api_params=debug_result.get("fixed_api_params", {}),
                        user_query=user_query
                    )
                    
                    if incremental_result.get("success", False):
                        logger.info("✅ 增量执行成功")
                        return incremental_result
                    logger.warning(
                        "⚠️ 增量执行失败: %s",
                        incremental_result.get("error", "未知错误"),
                    )
                    if incremental_result.get("error") == "replay_prefix_guard_failed":
                        try:
                            await self.atomicity_manager.rollback_transaction(transaction_id)
                        except Exception as e:
                            logger.warning("rollback before debug-loop incremental replay→stepwise: %s", e)
                        return await self._maybe_stepwise_after_debug_replay_guard(
                            incremental_result,
                            module_id=module_id,
                            user_query=user_query or input_data,
                            input_data=input_data,
                            fallback_policy=fallback_policy,
                            finalize_write_debug=False,
                        )
                    continue
                
                # 调试成功，更新源代码
                new_source_code = debug_result.get("fixed_code", debug_result.get("new_source_code", current_source_code))
                self.atomicity_manager.update_source_code(transaction_id, new_source_code)
                logger.info(f"✅ 调试尝试 {debug_attempt + 1} 生成了新代码，长度: {len(new_source_code)} 字符")
                
                # 关键修复：如果启用了Q_history缓存复用，先执行回滚操作
                if debug_result.get("enable_q_history_cache", False):
                    logger.info("🔄 启用Q_history缓存复用，执行回滚操作")
                    self.wasm_runtime.history_manager.rollback_to_q_history()
                    logger.info("✅ Q_history缓存复用已启用，重新执行时将复用已记录的API调用结果")
                    gr = self._replay_guard_for_source(new_source_code)
                    if not gr.replay_allowed:
                        logger.warning(
                            "ReplayGuard 拒绝修复后重编译路径: type=%s index=%s",
                            gr.conflict_type,
                            gr.conflict_index,
                        )
                        await self.atomicity_manager.rollback_transaction(transaction_id)
                        rep = self._replay_guard_failure_dict(
                            gr,
                            strategy_suffix="debug_recompile_blocked",
                            transaction_id=transaction_id,
                            extra_debug={
                                "debug_session_id": debug_session_id,
                                "retry_attempt": debug_attempt + 1,
                            },
                        )
                        return await self._maybe_stepwise_after_debug_replay_guard(
                            rep,
                            module_id=module_id,
                            user_query=user_query or input_data,
                            input_data=input_data,
                            fallback_policy=fallback_policy,
                            finalize_write_debug=False,
                        )
                
                # 重新编译代码
                compilation_result = await self._compile_source_code(new_source_code, module_id)
                if not compilation_result.get("success", False):
                    logger.warning(f"❌ 调试尝试 {debug_attempt + 1} 编译失败: {compilation_result.get('error', '未知错误')}")
                    if debug_attempt == max_retries - 1:
                        # 最后一次尝试编译也失败了
                        logger.error(f"❌ 所有调试尝试编译都失败")
                        await self.atomicity_manager.rollback_transaction(transaction_id)
                        return {
                            "success": False,
                            "error": str(execution_error),
                            "execution_mode": "read_mode",
                            "strategy": "debug_compilation_failed",
                            "transaction_id": transaction_id,
                            "debug_session_id": debug_session_id,
                            "debug_info": {
                                "attempts": debug_attempt + 1,
                                "max_retries": max_retries,
                                "compilation_error": compilation_result.get('error', '未知错误')
                            }
                        }
                    # 更新错误并继续下一次尝试
                    execution_error = Exception(f"编译失败: {compilation_result.get('error', '未知错误')}")
                    current_source_code = new_source_code  # 保存新生成的代码供下次使用
                    continue
                
                # 重新执行
                logger.info(f"🔄 调试尝试 {debug_attempt + 1} 编译成功，开始重新执行...")
                try:
                    result = self.wasm_runtime.call_function(module_id, "execute", [input_data])
                    processed_data = self._process_execution_result(result)
                    
                    # 执行成功
                    logger.info(f"  调试尝试 {debug_attempt + 1} 执行成功！")
                    
                    # 提交事务
                    await self.atomicity_manager.commit_transaction(transaction_id)
                    
                    return {
                        "success": True,
                        "data": processed_data,
                        "execution_mode": "read_mode",
                        "strategy": "debug_retry_success",
                        "transaction_id": transaction_id,
                        "debug_session_id": debug_session_id,
                        "retry_source_code": new_source_code,
                        "retry_attempt": debug_attempt + 1,
                        "raw_result": result
                    }
                    
                except Exception as retry_error:
                    logger.warning(f"❌ 调试尝试 {debug_attempt + 1} 执行失败: {retry_error}")
                    # 更新错误信息供下次循环使用
                    execution_error = retry_error
                    current_source_code = new_source_code  # 保存生成的代码供下次使用
                    
                    if debug_attempt == max_retries - 1:
                        # 最后一次尝试执行也失败了
                        logger.error(f"❌ 所有调试尝试执行都失败")
                        await self.atomicity_manager.rollback_transaction(transaction_id)
                        return {
                            "success": False,
                            "error": str(retry_error),
                            "execution_mode": "read_mode",
                            "strategy": "debug_execution_failed",
                            "transaction_id": transaction_id,
                            "debug_session_id": debug_session_id,
                            "debug_info": {
                                "attempts": debug_attempt + 1,
                                "max_retries": max_retries,
                                "execution_error": str(retry_error),
                                "last_generated_code": new_source_code
                            }
                        }
                    # 继续下一次尝试
                    
            except Exception as debug_error:
                logger.error(f"💥 调试尝试 {debug_attempt + 1} 异常: {debug_error}")
                if debug_attempt == max_retries - 1:
                    await self.atomicity_manager.rollback_transaction(transaction_id)
                    return {
                        "success": False,
                        "error": str(execution_error),
                        "execution_mode": "read_mode",
                        "strategy": "debug_exception",
                        "transaction_id": transaction_id,
                        "debug_session_id": debug_session_id,
                        "debug_info": {
                            "attempts": debug_attempt + 1,
                            "max_retries": max_retries,
                            "debug_exception": str(debug_error)
                        }
                    }
        
        # 理论上不应该到达这里，但作为安全措施
        await self.atomicity_manager.rollback_transaction(transaction_id)
        return {
            "success": False,
            "error": str(execution_error),
            "execution_mode": "read_mode",
            "strategy": "debug_unexpected_end",
            "transaction_id": transaction_id,
            "debug_session_id": debug_session_id,
            "debug_info": {"error": "调试循环意外结束"}
        }
    
    async def _execute_write_mode_debug_loop(self, module_id: str, source_code: str, execution_error: Exception, 
                                           input_data: str, user_query: Optional[str], transaction_id: str, 
                                           debug_session_id: str, max_retries: int = 3,
                                           *,
                                           fallback_policy: str = "safe_stepwise") -> Dict[str, Any]:
        """ 写入模式的完整debug循环：支持MCP错误检测和常规debug循环"""
        max_debug_retries = 3
        current_source_code = source_code
        original_error = execution_error
        
        # 在进入调试循环时，将本事务中已产生的@WRITE结果从Q_working回滚到Q_history，
        # 以便后续重试可以复用历史结果，避免重复API调用
        try:
            # 关键修复：重置Q_history中所有记录的executed标志为False
            self.wasm_runtime.history_manager.reset_all_executed_flags()
            
            # 将Q_working内容转移到Q_history
            self.wasm_runtime.history_manager.rollback_to_q_history()
            
            # 设置运行时保护标志：在调试会话期间，不要由_end_transaction提前清空Q_history
            setattr(self.wasm_runtime, '_preserve_history_during_debug', True)
            logger.info("🔒 已启用调试期间历史保护，并完成Q_working -> Q_history回滚")
        except Exception as _:
            # 回滚失败不应阻断调试流程，仅记录
            logger.warning("回滚Q_working到Q_history时出现异常，继续调试流程")
        
        for debug_attempt in range(max_debug_retries):
            try:
                logger.warning(f"🔧 写入模式调试尝试 {debug_attempt + 1}/{max_debug_retries}，会话 {debug_session_id}")
                
                #  每次重试都检查最新的错误情况
                current_error = original_error
                error_str = str(current_error).lower()
                
                #  检查是否是MCP调用错误，如果是则优先使用MCP调试
                if self._is_mcp_call_error(current_error):
                    logger.info(f"MCP调用错误检测，尝试 {debug_attempt + 1}")
                    
                    if hasattr(self.wasm_runtime, 'mcp_debug_manager') and self.wasm_runtime.mcp_debug_manager:
                        # 提取MCP错误信息
                        mcp_error_info = self._extract_mcp_error_info(current_error, current_source_code)
                        
                        logger.info(f"🔧 MCP调试：工具={mcp_error_info.get('tool_name')}")
                        mcp_debug_result = await self.wasm_runtime.mcp_debug_manager.debug_mcp_call(
                            tool_name=mcp_error_info.get("tool_name", "unknown_tool"),
                            parameters=mcp_error_info.get("parameters", {}),
                            error_message=str(current_error),
                            user_input=user_query or input_data
                        )
                        
                        if mcp_debug_result and mcp_debug_result.get("success", False):
                            # MCP调试成功，重新执行
                            logger.info(f"✅ MCP调试成功，重试执行...")
                            try:
                                result = self.wasm_runtime.call_function(module_id, "execute", [input_data])
                                processed_data = self._process_execution_result(result)
                                
                                await self.atomicity_manager.commit_transaction(transaction_id)
                                
                                return {
                                    "success": True,
                                    "data": processed_data,
                                    "execution_mode": "write_mode",
                                    "strategy": "mcp_debug_retry_success",
                                    "transaction_id": transaction_id,
                                    "debug_session_id": debug_session_id,
                                    "retry_attempt": debug_attempt + 1,
                                    "raw_result": result
                                }
                            except Exception as retry_error:
                                logger.warning(f"❌ MCP调试后重新执行失败: {retry_error}")
                                # 更新错误继续常规debug流程
                                current_error = retry_error
                        else:
                            logger.warning(f"❌ MCP调试失败，转到常规debug流程")
                            # MCP调试失败，使用常规debug流程
                else:
                    logger.warning("MCP调试管理器不可用，使用常规debug流程")
                
                #  常规debug流程：生成代码、编译、执行
                logger.info(f"📝 常规debug流程：尝试 {debug_attempt + 1}")
                
                # 创建错误上下文
                error_context = self.error_handler.analyze_error(current_error, {
                    "module_id": module_id,
                    "source_code": current_source_code,
                    "input_data": input_data,
                    "user_query": user_query,
                    "transaction_id": transaction_id
                })
                
                # 调用正确的错误处理方法
                debug_result = await self.error_handler.handle_error(
                    error_context=error_context,
                    execution_context={
                        "module_id": module_id,
                        "source_code": current_source_code,
                        "input_data": input_data,
                        "user_query": user_query,
                        "transaction_id": transaction_id
                    }
                )
                
                if not debug_result or not debug_result.get("success", False):
                    logger.warning(f"⏭️ 调试尝试 {debug_attempt + 1} 代码生成失败")
                    if debug_attempt == max_debug_retries - 1:
                        logger.error(f"❌ 所有调试尝试代码生成都失败")
                        await self.atomicity_manager.rollback_transaction(transaction_id)
                        # 调试会话结束，清理历史并移除保护
                        try:
                            self._finalize_debug_history()
                        except Exception:
                            pass
                        return {
                            "success": False,
                            "error": str(current_error),
                            "execution_mode": "write_mode",
                            "strategy": "debug_all_code_gen_failed",
                            "transaction_id": transaction_id,
                            "debug_session_id": debug_session_id,
                            "debug_info": {
                                "attempts": debug_attempt + 1,
                                "max_retries": max_debug_retries,
                                "last_error": debug_result.get('error', '代码生成失败') if debug_result else '无响应'
                            }
                        }
                    current_error = Exception("代码生成失败，继续下次尝试")
                    continue
                
                if debug_result.get("action") == "incremental_execution":
                    logger.info("🔄 写入模式调试：采用增量执行策略")
                    incremental_result = await self._execute_incremental_execution(
                        module_id=module_id,
                        source_code=current_source_code,
                        input_data=input_data,
                        execution_point=debug_result.get("execution_point", "从失败点继续"),
                        fixed_api_params=debug_result.get("fixed_api_params", {}),
                        user_query=user_query,
                    )
                    if incremental_result.get("success", False):
                        logger.info("✅ 写入模式调试增量执行成功")
                        try:
                            self._finalize_debug_history()
                        except Exception:
                            pass
                        await self.atomicity_manager.commit_transaction(transaction_id)
                        return incremental_result
                    logger.warning(
                        "⚠️ 写入模式调试增量执行失败: %s",
                        incremental_result.get("error", "未知错误"),
                    )
                    if incremental_result.get("error") == "replay_prefix_guard_failed":
                        try:
                            await self.atomicity_manager.rollback_transaction(transaction_id)
                        except Exception as e:
                            logger.warning(
                                "rollback before write-debug incremental replay→stepwise: %s",
                                e,
                            )
                        return await self._maybe_stepwise_after_debug_replay_guard(
                            incremental_result,
                            module_id=module_id,
                            user_query=user_query or input_data,
                            input_data=input_data,
                            fallback_policy=fallback_policy,
                            finalize_write_debug=True,
                        )
                    continue
                
                #  调试成功，新代码生成
                new_source_code = (
                    debug_result.get("new_source_code")
                    or debug_result.get("fixed_code")
                    or current_source_code
                )
                self.atomicity_manager.update_source_code(transaction_id, new_source_code)
                logger.info(f"✅ 调试尝试 {debug_attempt + 1} 生成了新代码，长度: {len(new_source_code)} 字符")
                
                if debug_result.get("enable_q_history_cache", False):
                    logger.info("🔄 写入模式调试：启用 Q_history 缓存复用，执行回滚")
                    self.wasm_runtime.history_manager.rollback_to_q_history()
                    gr = self._replay_guard_for_source(new_source_code)
                    if not gr.replay_allowed:
                        logger.warning(
                            "ReplayGuard 拒绝写入模式调试重编译路径: type=%s index=%s",
                            gr.conflict_type,
                            gr.conflict_index,
                        )
                        try:
                            await self.atomicity_manager.rollback_transaction(transaction_id)
                        except Exception as e:
                            logger.warning(
                                "rollback before write-debug recompile replay→stepwise: %s",
                                e,
                            )
                        rep = self._replay_guard_failure_dict(
                            gr,
                            strategy_suffix="write_debug_recompile_blocked",
                            transaction_id=transaction_id,
                            extra_debug={
                                "debug_session_id": debug_session_id,
                                "retry_attempt": debug_attempt + 1,
                            },
                        )
                        return await self._maybe_stepwise_after_debug_replay_guard(
                            rep,
                            module_id=module_id,
                            user_query=user_query or input_data,
                            input_data=input_data,
                            fallback_policy=fallback_policy,
                            finalize_write_debug=True,
                        )
                
                #  重新编译代码
                compilation_result = await self._compile_source_code(new_source_code, module_id)
                if not compilation_result.get("success", False):
                    logger.warning(f"❌ 调试尝试 {debug_attempt + 1} 编译失败")
                    if debug_attempt == max_debug_retries - 1:
                        logger.error(f"❌ 所有调试尝试编译都失败")
                        await self.atomicity_manager.rollback_transaction(transaction_id)
                        # 调试会话结束，清理历史并移除保护
                        try:
                            self._finalize_debug_history()
                        except Exception:
                            pass
                        return {
                            "success": False,
                            "error": str(current_error),
                            "execution_mode": "write_mode",
                            "strategy": "debug_compilation_failed",
                            "transaction_id": transaction_id,
                            "debug_session_id": debug_session_id,
                            "debug_info": {
                                "attempts": debug_attempt + 1,
                                "max_retries": max_debug_retries,
                                "compilation_error": compilation_result.get('error', '未知错误')
                            }
                        }
                    # 更新错误继续下次尝试
                    current_error = Exception(f"编译失败: {compilation_result.get('error', '未知错误')}")
                    current_source_code = new_source_code
                    continue
                
                #  重新执行
                logger.info(f"🔄 调试尝试 {debug_attempt + 1} 编译成功，开始重新执行...")
                try:
                    result = self.wasm_runtime.call_function(module_id, "execute", [input_data])
                    processed_data = self._process_execution_result(result)
                    
                    #  执行成功
                    logger.info(f"  写入模式调试尝试 {debug_attempt + 1} 执行成功！")
                    await self.atomicity_manager.commit_transaction(transaction_id)
                    # 调试会话成功结束，清理历史并移除保护
                    try:
                        self._finalize_debug_history()
                    except Exception:
                        pass
                    
                    return {
                        "success": True,
                        "data": processed_data,
                        "execution_mode": "write_mode",
                        "strategy": "debug_retry_success",
                        "transaction_id": transaction_id,
                        "debug_session_id": debug_session_id,
                        "retry_source_code": new_source_code,
                        "retry_attempt": debug_attempt + 1,
                        "raw_result": result
                    }
                    
                except Exception as retry_error:
                    logger.warning(f"❌ 调试尝试 {debug_attempt + 1} 执行失败: {retry_error}")
                    # 更新错误供下次循环使用
                    current_error = retry_error
                    current_source_code = new_source_code
                    
                    if debug_attempt == max_debug_retries - 1:
                        logger.error(f"❌ 所有调试尝试执行都失败")
                        await self.atomicity_manager.rollback_transaction(transaction_id)
                        # 调试会话结束，清理历史并移除保护
                        try:
                            self._finalize_debug_history()
                        except Exception:
                            pass
                        return {
                            "success": False,
                            "error": str(retry_error),
                            "execution_mode": "write_mode",
                            "strategy": "debug_execution_failed",
                            "transaction_id": transaction_id,
                            "debug_session_id": debug_session_id,
                            "debug_info": {
                                "attempts": debug_attempt + 1,
                                "max_retries": max_debug_retries,
                                "execution_error": str(retry_error),
                                "last_generated_code": new_source_code
                            }
                        }
                    # 继续下一次尝试
                    
            except Exception as debug_exception:
                logger.error(f"💥 写入模式调试尝试 {debug_attempt + 1} 异常: {debug_exception}")
                if debug_attempt == max_debug_retries - 1:
                    await self.atomicity_manager.rollback_transaction(transaction_id)
                    # 调试会话结束，清理历史并移除保护
                    try:
                        self._finalize_debug_history()
                    except Exception:
                        pass
                    return {
                        "success": False,
                        "error": str(original_error),
                        "execution_mode": "write_mode",
                        "strategy": "debug_exception",
                        "transaction_id": transaction_id,
                        "debug_session_id": debug_session_id,
                        "debug_info": {
                            "attempts": debug_attempt + 1,
                            "max_retries": max_debug_retries,
                            "debug_exception": str(debug_exception)
                        }
                    }
        
        #  安全措施：理论上不应到达这里
        await self.atomicity_manager.rollback_transaction(transaction_id)
        # 调试会话结束，清理历史并移除保护
        try:
            self._finalize_debug_history()
        except Exception:
            pass
        return {
            "success": False,
            "error": str(original_error),
            "execution_mode": "write_mode",
            "strategy": "debug_unexpected_end",
            "transaction_id": transaction_id,
            "debug_session_id": debug_session_id,
            "debug_info": {"error": "调试循环意外结束"}
        }

    def _finalize_debug_history(self) -> None:
        """调试会话收尾：按需清除Q_history并移除保护标志"""
        try:
            if hasattr(self.wasm_runtime, 'history_manager') and self.wasm_runtime.history_manager:
                self.wasm_runtime.history_manager.clear_q_history()
            if hasattr(self.wasm_runtime, '_preserve_history_during_debug'):
                setattr(self.wasm_runtime, '_preserve_history_during_debug', False)
            logger.info("🧹 调试会话结束：已清空Q_history并移除保护标志")
        except Exception as e:
            logger.warning(f"调试历史收尾失败: {e}")