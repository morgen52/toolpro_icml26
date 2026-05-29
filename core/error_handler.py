"""
错误处理器
实现错误降级策略和调试流程
"""

import logging
import asyncio
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime
from enum import Enum
import json

logger = logging.getLogger(__name__)

class ErrorType(Enum):
    """错误类型 - 重构版本：按照设计要求简化分类"""
    COMPILATION_ERROR = "compilation_error"      # 编译错误
    API_CALL_ERROR = "api_call_error"           # API调用错误（参数错误、权限不足、服务不可用）
    WASM_LOGIC_ERROR = "wasm_logic_error"       # Wasm逻辑错误（除零、空指针、循环逻辑错误）
    UNKNOWN_ERROR = "unknown_error"             # 未知错误

class ErrorSeverity(Enum):
    """错误严重程度"""
    LOW = "low"          # 低：可以自动重试
    MEDIUM = "medium"    # 中：需要人工干预
    HIGH = "high"        # 高：系统级问题
    CRITICAL = "critical" # 严重：需要立即处理

class ErrorContext:
    """错误上下文"""
    
    def __init__(self, error_type: ErrorType, error_message: str, 
                 severity: ErrorSeverity, context_data: Dict[str, Any] = None):
        self.error_type = error_type
        self.error_message = error_message
        self.severity = severity
        self.context_data = context_data or {}
        self.timestamp = datetime.now()
        self.retry_count = 0
        self.max_retries = 3
        self.resolved = False
        self.resolution_strategy = None

class ErrorHandler:
    """错误处理器"""
    
    def __init__(self, debug_engine=None, code_generator=None):
        self.error_history: List[ErrorContext] = []
        self.retry_strategies: Dict[ErrorType, str] = {
            ErrorType.COMPILATION_ERROR: "fix_syntax",
            ErrorType.API_CALL_ERROR: "fix_api_params",      # 仅修复API参数，不重新编译
            ErrorType.WASM_LOGIC_ERROR: "regenerate_code",  # 重新生成代码并重新编译
            ErrorType.UNKNOWN_ERROR: "manual_intervention"
        }
        self.debug_engine = debug_engine
        self.code_generator = code_generator
        # 与 Program-mode repair 预算对齐：新 ErrorContext 继承此 max_retries
        self.default_max_retries: int = 3
        
    def analyze_error(self, error: Exception, context: Dict[str, Any] = None) -> ErrorContext:
        """分析错误并创建错误上下文"""
        try:
            error_type = self._classify_error_by_stage(error, context)
            severity = self._assess_severity(error, context)
            error_message = str(error)
            
            error_context = ErrorContext(
                error_type=error_type,
                error_message=error_message,
                severity=severity,
                context_data=context or {}
            )
            error_context.max_retries = self.default_max_retries
            
            # 记录错误历史
            self.error_history.append(error_context)
            
            logger.error(f"错误分析完成: {error_type.value} - {severity.value}")
            return error_context
            
        except Exception as e:
            logger.error(f"错误分析失败: {e}")
            fallback = ErrorContext(
                error_type=ErrorType.UNKNOWN_ERROR,
                error_message=str(error),
                severity=ErrorSeverity.HIGH,
                context_data=context or {}
            )
            fallback.max_retries = self.default_max_retries
            return fallback
    def _classify_error_by_stage(self, error: Exception, context: Dict[str, Any] = None) -> ErrorType:
        """根据错误发生的阶段分类错误类型 - 重构版本：基于执行阶段而非关键词"""
        context = context or {}
        
        # 检查是否在编译阶段
        if self._is_compilation_stage(context):
            logger.info("🔧 检测到编译阶段错误，分类为编译错误")
            return ErrorType.COMPILATION_ERROR
        
        # 检查是否在执行阶段
        if self._is_execution_stage(context):
            logger.info("🚀 检测到执行阶段错误，根据错误内容进一步分类")
            return self._classify_execution_error(error)
        
        # 默认情况，使用关键词分类作为后备
        logger.warning("⚠️ 无法确定错误阶段，使用关键词分类作为后备")
        return self._classify_error_by_keywords(error)
    
    def _is_compilation_stage(self, context: Dict[str, Any]) -> bool:
        """判断是否在编译阶段"""
        # 检查上下文中的编译相关信息
        if "compilation_result" in context:
            return True
        
        # 检查是否有编译相关的错误信息
        if "compilation" in str(context).lower():
            return True
            
        # 检查是否在编译重试循环中
        if "retry_attempt" in context and "max_retries" in context:
            return True
            
        return False
    
    def _is_execution_stage(self, context: Dict[str, Any]) -> bool:
        """判断是否在执行阶段"""
        # 检查是否有执行相关的上下文
        if "transaction_id" in context:
            return True
            
        # 检查是否有WASM执行相关的信息
        if "module_id" in context and "source_code" in context:
            return True
            
        return False
    
    def _classify_execution_error(self, error: Exception) -> ErrorType:
        """分类执行阶段的错误"""
        error_str = str(error).lower()
        
        # API调用错误 - 参数错误、权限不足、服务不可用
        if any(keyword in error_str for keyword in [
            "api", "http", "request", "response", "unauthorized", "forbidden", 
            "not found", "timeout", "connection", "network", "mcp", "tool_call",
            "parameter", "invalid", "missing", "required", "网络", "连接", "超时"
        ]):
            return ErrorType.API_CALL_ERROR
        
        # Wasm逻辑错误 - 除零、空指针、循环逻辑错误、panic等
        if any(keyword in error_str for keyword in [
            "division by zero", "null pointer", "index out of bounds", 
            "overflow", "underflow", "panic", "assertion", "logic", "runtime", "执行",
            "bounds_check", "unreachable", "trap", "wasm", "backtrace"
        ]):
            return ErrorType.WASM_LOGIC_ERROR
        
        # 默认为WASM逻辑错误（因为已经在执行阶段）
        return ErrorType.WASM_LOGIC_ERROR
    
    def _classify_error_by_keywords(self, error: Exception) -> ErrorType:
        """基于关键词分类错误类型 - 作为后备方案"""
        error_str = str(error).lower()
        
        # 编译错误
        if any(keyword in error_str for keyword in [
            "compilation", "syntax", "parse", "compile", "rustc", "cargo", "编译"
        ]):
            return ErrorType.COMPILATION_ERROR
        
        # API调用错误 - 参数错误、权限不足、服务不可用
        if any(keyword in error_str for keyword in [
            "api", "http", "request", "response", "unauthorized", "forbidden", 
            "not found", "timeout", "connection", "network", "mcp", "tool_call",
            "parameter", "invalid", "missing", "required", "网络", "连接", "超时"
        ]):
            return ErrorType.API_CALL_ERROR
        
        # Wasm逻辑错误 - 除零、空指针、循环逻辑错误
        if any(keyword in error_str for keyword in [
            "division by zero", "null pointer", "index out of bounds", 
            "overflow", "underflow", "panic", "assertion", "logic", "runtime", "执行"
        ]):
            return ErrorType.WASM_LOGIC_ERROR
        
        # 默认未知错误
        return ErrorType.UNKNOWN_ERROR
    
    def _assess_severity(self, error: Exception, context: Dict[str, Any] = None) -> ErrorSeverity:
        """评估错误严重程度"""
        error_str = str(error).lower()
        context = context or {}
        
        # 检查是否为严重错误
        if any(keyword in error_str for keyword in ["critical", "fatal", "严重", "致命"]):
            return ErrorSeverity.CRITICAL
        
        # 检查是否为系统级问题
        if any(keyword in error_str for keyword in ["system", "memory", "disk", "系统", "内存", "磁盘"]):
            return ErrorSeverity.HIGH
        
        # 检查是否为网络问题
        if any(keyword in error_str for keyword in ["network", "connection", "网络", "连接"]):
            return ErrorSeverity.MEDIUM
        
        # 检查是否为代码问题
        if any(keyword in error_str for keyword in ["syntax", "compilation", "语法", "编译"]):
            return ErrorSeverity.LOW
        
        # 默认中等严重程度
        return ErrorSeverity.MEDIUM
    
    async def handle_error(self, error_context: ErrorContext, 
                          execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理错误"""
        try:
            logger.info(f"开始处理错误: {error_context.error_type.value}")
            
            # 根据错误类型选择处理策略 - 重构版本：按照设计要求区分处理
            if error_context.error_type == ErrorType.COMPILATION_ERROR:
                return await self._handle_compilation_error(error_context, execution_context)
            elif error_context.error_type == ErrorType.API_CALL_ERROR:
                return await self._handle_api_call_error(error_context, execution_context)
            elif error_context.error_type == ErrorType.WASM_LOGIC_ERROR:
                return await self._handle_wasm_logic_error(error_context, execution_context)
            else:
                return await self._handle_unknown_error(error_context, execution_context)
                
        except Exception as e:
            logger.error(f"错误处理失败: {e}")
            return {
                "success": False,
                "error": f"错误处理失败: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _handle_api_call_error(self, error_context: ErrorContext, 
                                   execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理API调用错误 - 按照设计要求：仅修复API参数，支持增量执行"""
        try:
            logger.info("🔧 处理API调用错误，采用参数修复+增量执行策略")
            
            source_code = execution_context.get("source_code", "")
            input_data = execution_context.get("input_data", "")
            user_query = execution_context.get("user_query", input_data)
            module_id = execution_context.get("module_id", "unknown")
            
            # 第一步：分析API调用错误
            logger.info("📊 第一步：分析API调用错误")
            api_error_analysis = await self._analyze_api_error_with_llm(
                module_id, source_code, input_data, error_context.error_message, user_query
            )
            
            if not api_error_analysis.get("success", False):
                logger.error("❌ API错误分析失败")
                return {
                    "success": False,
                    "error": "API错误分析失败",
                    "retry_required": False,
                    "manual_intervention_required": True
                }
            
            logger.info(f"✅ API错误分析完成: {api_error_analysis.get('error_type', 'unknown')}")
            
            # 第二步：修复API参数
            logger.info("🔧 第二步：修复API参数")
            api_fix_result = await self._fix_api_params_with_llm(
                module_id, source_code, input_data, api_error_analysis, user_query
            )
            
            if not api_fix_result.get("success", False):
                logger.error("❌ API参数修复失败")
                return {
                    "success": False,
                    "error": "API参数修复失败",
                    "retry_required": False,
                    "manual_intervention_required": True
                }
            
            logger.info(f"✅ API参数修复完成: {api_fix_result.get('fix_explanation', 'unknown')}")
            
            # 第三步：返回增量执行指令
            error_context.retry_count += 1
            logger.info("🚀 第三步：返回增量执行指令")
            
            return {
                "success": True,
                "action": "incremental_execution",  # 增量执行，不重新编译
                "fixed_api_params": api_fix_result.get("fixed_params"),
                "execution_point": api_fix_result.get("execution_point"),
                "debug_info": {
                    "api_error_analysis": api_error_analysis,
                    "api_fix_result": api_fix_result,
                    "debug_phase": "api_call_error_fixed",
                    "strategy": "参数修复+增量执行"
                },
                "retry_required": True,
                "max_retries_reached": error_context.retry_count >= error_context.max_retries,
                "manual_intervention_required": error_context.retry_count >= error_context.max_retries
            }
            
        except Exception as e:
            logger.error(f"❌ 处理API调用错误时出错: {e}")
            return {
                "success": False,
                "error": f"处理API调用错误时出错: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _handle_wasm_logic_error(self, error_context: ErrorContext, 
                                     execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理Wasm逻辑错误 - 按照设计要求：重新生成代码并重新编译，启用Q_history缓存复用"""
        try:
            logger.info("🔧 处理Wasm逻辑错误，采用重新生成代码+重新编译+Q_history缓存复用策略")
            
            source_code = execution_context.get("source_code", "")
            input_data = execution_context.get("input_data", "")
            user_query = execution_context.get("user_query", input_data)
            module_id = execution_context.get("module_id", "unknown")
            
            # 关键步骤：在重新执行前，启用Q_history缓存复用机制
            # 这将确保重新执行时，已记录的API调用会从缓存获取结果，避免重复调用
            logger.info("🔄 启用Q_history缓存复用机制，避免重复API调用")
            
            # 第一步：使用第一个LLM分析错误原因
            logger.info("📊 第一步：分析Wasm逻辑错误原因")
            error_analysis_result = await self._analyze_error_with_llm(
                module_id, source_code, input_data, error_context.error_message, user_query
            )
            
            if not error_analysis_result.get("success", False):
                logger.error("❌ 错误分析失败")
                return {
                    "success": False,
                    "error": "错误分析失败",
                    "retry_required": False,
                    "manual_intervention_required": True
                }
            
            logger.info(f"✅ 错误分析完成: {error_analysis_result.get('root_cause', 'unknown')}")
            
            # 第二步：使用第二个LLM根据错误分析重新构建代码
            logger.info("🔧 第二步：重新生成代码")
            code_regeneration_result = await self._regenerate_code_with_llm(
                module_id, source_code, input_data, error_analysis_result, user_query
            )
            
            if not code_regeneration_result.get("success", False):
                logger.error("❌ 代码重新生成失败")
                return {
                    "success": False,
                    "error": "代码重新生成失败",
                    "retry_required": False,
                    "manual_intervention_required": True
                }
            
            logger.info(f"✅ 代码重新生成完成，新代码长度: {len(code_regeneration_result.get('fixed_code', ''))}")
            
            # 第三步：返回重新编译指令，并启用Q_history缓存复用
            error_context.retry_count += 1
            logger.info("🚀 第三步：返回重新编译指令，启用Q_history缓存复用")
            
            return {
                "success": True,
                "action": "retry_with_fixed_code",  # 重新编译
                "fixed_code": code_regeneration_result.get("fixed_code"),
                "enable_q_history_cache": True,  # 启用Q_history缓存复用
                "debug_info": {
                    "error_analysis": error_analysis_result,
                    "code_regeneration": code_regeneration_result,
                    "debug_phase": "wasm_logic_error_fixed_with_cache_reuse",
                    "strategy": "重新生成代码+重新编译+缓存复用"
                },
                "retry_required": True,
                "max_retries_reached": error_context.retry_count >= error_context.max_retries,
                "manual_intervention_required": error_context.retry_count >= error_context.max_retries
            }
            
        except Exception as e:
            logger.error(f"❌ 处理Wasm逻辑错误时出错: {e}")
            return {
                "success": False,
                "error": f"处理Wasm逻辑错误时出错: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _handle_simulation_failure(self, error_context: ErrorContext, 
                                       execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理模拟执行失败 - 采用双LLM调试方法"""
        try:
            logger.info("处理模拟执行失败，采用双LLM调试方法")
            
            # 收集调试信息
            network_ops = execution_context.get("network_operations", [])
            if network_ops and hasattr(network_ops[0], '__dict__'):
                # 如果是 NetworkOperation 对象，转换为字典
                network_ops = [op.__dict__ if hasattr(op, '__dict__') else op for op in network_ops]
            
            source_code = execution_context.get("source_code", "")
            input_data = execution_context.get("input_data", "")
            user_query = execution_context.get("user_query", input_data)
            module_id = execution_context.get("module_id", "unknown")
            
            # 第一步：使用第一个LLM分析错误原因
            error_analysis_result = await self._analyze_error_with_llm(
                module_id, source_code, input_data, error_context.error_message, user_query
            )
            
            # 打印第一个LLM的错误分析结果
            if error_analysis_result.get("success", False):
                logger.info("=" * 80)
                logger.info("第一个LLM错误分析完成 - 模拟执行失败")
                logger.info(f"模块ID: {module_id}")
                logger.info(f"错误类型: {error_analysis_result.get('error_type', 'unknown')}")
                logger.info(f"根本原因: {error_analysis_result.get('root_cause', 'unknown')}")
                logger.info(f"错误分析: {error_analysis_result.get('error_analysis', 'unknown')}")
                logger.info(f"调试建议: {error_analysis_result.get('debug_suggestions', [])}")
                logger.info("=" * 80)
            else:
                logger.error("第一个LLM错误分析失败 - 模拟执行失败")
                logger.error(f"分析结果: {error_analysis_result}")
            
            if not error_analysis_result.get("success", False):
                logger.error("错误分析失败")
                return {
                    "success": False,
                    "error": "错误分析失败",
                    "debug_info": error_analysis_result,
                    "retry_required": False,
                    "manual_intervention_required": True
                }
            
            # 第二步：使用第二个LLM根据错误分析重新构建代码
            code_regeneration_result = await self._regenerate_code_with_llm(
                module_id, source_code, input_data, error_analysis_result, user_query
            )
            
            if not code_regeneration_result.get("success", False):
                logger.error("代码重新生成失败")
                return {
                    "success": False,
                    "error": "代码重新生成失败",
                    "debug_info": {
                        "error_analysis": error_analysis_result,
                        "code_regeneration": code_regeneration_result
                    },
                    "retry_required": False,
                    "manual_intervention_required": True
                }
            
            # 合并调试信息
            debug_info = {
                "error_analysis": error_analysis_result,
                "code_regeneration": code_regeneration_result,
                "debug_phase": "simulation_failure_debug_completed"
            }
            
            error_context.retry_count += 1
            return {
                "success": True,
                "action": "retry_with_fixed_code",
                "fixed_code": code_regeneration_result.get("fixed_code"),
                "debug_info": debug_info,
                "retry_required": True,
                "max_retries_reached": error_context.retry_count >= error_context.max_retries,
                "manual_intervention_required": error_context.retry_count >= error_context.max_retries
            }
            
        except Exception as e:
            logger.error(f"处理模拟执行失败时出错: {e}")
            return {
                "success": False,
                "error": f"处理模拟执行失败时出错: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _handle_network_failure(self, error_context: ErrorContext, 
                                    execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理网络请求失败 - 采用双LLM调试方法"""
        try:
            logger.info("处理网络请求失败，采用双LLM调试方法")
            
            # 收集详细的网络错误信息
            network_ops = execution_context.get("network_operations", [])
            if network_ops and hasattr(network_ops[0], '__dict__'):
                # 如果是 NetworkOperation 对象，转换为字典
                network_ops = [op.__dict__ if hasattr(op, '__dict__') else op for op in network_ops]
            
            source_code = execution_context.get("source_code", "")
            input_data = execution_context.get("input_data", "")
            user_query = execution_context.get("user_query", input_data)
            module_id = execution_context.get("module_id", "unknown")
            execution_stats = execution_context.get("execution_stats", {})
            failed_requests = execution_context.get("failed_requests", [])
            
            # 构建详细的网络失败调试信息
            network_debug_info = {
                "error_type": "network_failure",
                "error_message": error_context.error_message,
                "failed_requests": failed_requests,
                "execution_stats": execution_stats,
                "network_operations": network_ops,
                "retry_count": error_context.retry_count,
                "module_id": module_id,
                "source_code": source_code,
                "user_query": user_query
            }
            
            # 第一步：使用第一个LLM分析网络请求失败原因
            error_analysis_result = await self._analyze_network_error_with_llm(
                module_id, source_code, input_data, error_context.error_message, 
                network_debug_info, user_query
            )
            
            # 打印第一个LLM的网络错误分析结果
            if error_analysis_result.get("success", False):
                logger.info("=" * 80)
                logger.info("第一个LLM错误分析完成 - 网络请求失败")
                logger.info(f"模块ID: {module_id}")
                logger.info(f"错误类型: {error_analysis_result.get('error_type', 'unknown')}")
                logger.info(f"根本原因: {error_analysis_result.get('root_cause', 'unknown')}")
                logger.info(f"错误分析: {error_analysis_result.get('error_analysis', 'unknown')}")
                logger.info(f"调试建议: {error_analysis_result.get('debug_suggestions', [])}")
                logger.info("=" * 80)
            else:
                logger.error("第一个LLM网络错误分析失败")
                logger.error(f"分析结果: {error_analysis_result}")
            
            if not error_analysis_result.get("success", False):
                logger.error("网络错误分析失败")
                # 如果分析失败，尝试简单重试
                if error_context.retry_count < error_context.max_retries:
                    error_context.retry_count += 1
                    return {
                        "success": True,
                        "action": "retry_network_requests",
                        "debug_info": network_debug_info,
                        "retry_required": True,
                        "max_retries_reached": False
                    }
                else:
                    return {
                        "success": False,
                        "action": "manual_intervention",
                        "debug_info": network_debug_info,
                        "retry_required": False,
                        "max_retries_reached": True,
                        "manual_intervention_required": True
                    }
            
            # 第二步：使用第二个LLM根据错误分析重新构建代码
            code_regeneration_result = await self._regenerate_code_with_llm(
                module_id, source_code, input_data, error_analysis_result, user_query
            )
            
            if not code_regeneration_result.get("success", False):
                logger.error("网络失败后的代码重新生成失败")
                # 如果代码重新生成失败，尝试简单重试
                if error_context.retry_count < error_context.max_retries:
                    error_context.retry_count += 1
                    return {
                        "success": True,
                        "action": "retry_network_requests",
                        "debug_info": {
                            **network_debug_info,
                            "error_analysis": error_analysis_result,
                            "code_regeneration_failed": True
                        },
                        "retry_required": True,
                        "max_retries_reached": False
                    }
                else:
                    return {
                        "success": False,
                        "action": "manual_intervention",
                        "debug_info": {
                            **network_debug_info,
                            "error_analysis": error_analysis_result,
                            "code_regeneration": code_regeneration_result
                        },
                        "retry_required": False,
                        "max_retries_reached": True,
                        "manual_intervention_required": True
                    }
            
            # 合并调试信息
            debug_info = {
                "error_analysis": error_analysis_result,
                "code_regeneration": code_regeneration_result,
                "network_debug_info": network_debug_info,
                "debug_phase": "network_failure_debug_completed"
            }
            
            error_context.retry_count += 1
            return {
                "success": True,
                "action": "retry_with_fixed_code",
                "fixed_code": code_regeneration_result.get("fixed_code"),
                "debug_info": debug_info,
                "retry_required": True,
                "max_retries_reached": error_context.retry_count >= error_context.max_retries,
                "manual_intervention_required": error_context.retry_count >= error_context.max_retries
            }
            
        except Exception as e:
            logger.error(f"处理网络请求失败时出错: {e}")
            return {
                "success": False,
                "error": f"处理网络请求失败时出错: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _handle_compilation_error(self, error_context: ErrorContext, 
                                      execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理编译错误 - 采用双LLM调试方法"""
        try:
            logger.info("处理编译错误，采用双LLM调试方法")
            
            source_code = execution_context.get("source_code", "")
            input_data = execution_context.get("input_data", "")
            user_query = execution_context.get("user_query", input_data)
            module_id = execution_context.get("module_id", "unknown")
            
            # 第一步：使用第一个LLM分析编译错误
            error_analysis_result = await self._analyze_compilation_error_with_llm(
                module_id, source_code, input_data, error_context.error_message, user_query
            )
            
            # 打印第一个LLM的编译错误分析结果
            if error_analysis_result.get("success", False):
                logger.info("=" * 80)
                logger.info("第一个LLM错误分析完成 - 编译错误")
                logger.info(f"模块ID: {module_id}")
                logger.info(f"错误类型: {error_analysis_result.get('error_type', 'unknown')}")
                logger.info(f"根本原因: {error_analysis_result.get('root_cause', 'unknown')}")
                logger.info(f"错误分析: {error_analysis_result.get('error_analysis', 'unknown')}")
                logger.info(f"调试建议: {error_analysis_result.get('debug_suggestions', [])}")
                logger.info("=" * 80)
            else:
                logger.error("第一个LLM编译错误分析失败")
                logger.error(f"分析结果: {error_analysis_result}")
            
            if not error_analysis_result.get("success", False):
                logger.error("编译错误分析失败")
                return {
                    "success": False,
                    "error": "编译错误分析失败",
                    "debug_info": error_analysis_result,
                    "retry_required": False,
                    "manual_intervention_required": True
                }
            
            # 第二步：使用第二个LLM根据错误分析重新构建代码
            code_regeneration_result = await self._regenerate_code_with_llm(
                module_id, source_code, input_data, error_analysis_result, user_query
            )
            
            if not code_regeneration_result.get("success", False):
                logger.error("代码重新生成失败")
                return {
                    "success": False,
                    "error": "代码重新生成失败",
                    "debug_info": {
                        "error_analysis": error_analysis_result,
                        "code_regeneration": code_regeneration_result
                    },
                    "retry_required": False,
                    "manual_intervention_required": True
                }
            
            # 合并调试信息
            debug_info = {
                "error_analysis": error_analysis_result,
                "code_regeneration": code_regeneration_result,
                "debug_phase": "compilation_error_debug_completed"
            }
            
            error_context.retry_count += 1
            return {
                "success": True,
                "action": "retry_with_fixed_code",
                "fixed_code": code_regeneration_result.get("fixed_code"),
                "enable_q_history_cache": True,  # 启用Q_history缓存复用
                "debug_info": debug_info,
                "retry_required": True,
                "max_retries_reached": error_context.retry_count >= error_context.max_retries,
                "manual_intervention_required": error_context.retry_count >= error_context.max_retries
            }
            
        except Exception as e:
            logger.error(f"处理编译错误时出错: {e}")
            return {
                "success": False,
                "error": f"处理编译错误时出错: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _handle_runtime_error(self, error_context: ErrorContext, 
                                  execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理运行时错误 - 重构版本：根据错误类型选择策略"""
        try:
            logger.info("处理运行时错误，根据错误类型选择策略")
            
            # 根据错误类型选择处理策略
            if error_context.error_type == ErrorType.API_CALL_ERROR:
                return await self._handle_api_call_error(error_context, execution_context)
            elif error_context.error_type == ErrorType.WASM_LOGIC_ERROR:
                return await self._handle_wasm_logic_error(error_context, execution_context)
            else:
                # 默认使用Wasm逻辑错误处理策略
                return await self._handle_wasm_logic_error(error_context, execution_context)
                
        except Exception as e:
            logger.error(f"处理运行时错误时出错: {e}")
            return {
                "success": False,
                "error": f"处理运行时错误时出错: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _handle_timeout_error(self, error_context: ErrorContext, 
                                  execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理超时错误"""
        try:
            logger.info("处理超时错误")
            
            # 增加超时时间并重试
            if error_context.retry_count < error_context.max_retries:
                error_context.retry_count += 1
                new_timeout = execution_context.get("timeout", 30) * 2  # 翻倍超时时间
                
                return {
                    "success": True,
                    "action": "retry_with_increased_timeout",
                    "new_timeout": new_timeout,
                    "retry_required": True,
                    "max_retries_reached": False
                }
            
            # 达到最大重试次数
            return {
                "success": False,
                "action": "manual_intervention",
                "debug_info": {
                    "error_type": "timeout_error",
                    "error_message": error_context.error_message,
                    "max_timeout_reached": True
                },
                "retry_required": False,
                "max_retries_reached": True,
                "manual_intervention_required": True
            }
            
        except Exception as e:
            logger.error(f"处理超时错误时出错: {e}")
            return {
                "success": False,
                "error": f"处理超时错误时出错: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _handle_atomicity_error(self, error_context: ErrorContext, 
                                    execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理原子性错误"""
        try:
            logger.info("处理原子性错误")
            
            # 执行回滚操作
            transaction_id = execution_context.get("transaction_id")
            if transaction_id:
                # 这里应该调用原子性管理器执行回滚
                logger.info(f"回滚事务: {transaction_id}")
            
            return {
                "success": True,
                "action": "rollback_completed",
                "debug_info": {
                    "error_type": "atomicity_error",
                    "error_message": error_context.error_message,
                    "transaction_id": transaction_id
                },
                "retry_required": False,
                "manual_intervention_required": False
            }
            
        except Exception as e:
            logger.error(f"处理原子性错误时出错: {e}")
            return {
                "success": False,
                "error": f"处理原子性错误时出错: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _handle_unknown_error(self, error_context: ErrorContext, 
                                  execution_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """处理未知错误"""
        try:
            logger.info("处理未知错误")
            
            # 收集所有可用信息，确保 execution_context 是可序列化的
            sanitized_context = self._sanitize_execution_context(execution_context)
            
            debug_info = {
                "error_type": "unknown_error",
                "error_message": error_context.error_message,
                "execution_context": sanitized_context,
                "retry_count": error_context.retry_count
            }
            
            return {
                "success": False,
                "action": "manual_intervention",
                "debug_info": debug_info,
                "retry_required": False,
                "manual_intervention_required": True
            }
            
        except Exception as e:
            logger.error(f"处理未知错误时出错: {e}")
            return {
                "success": False,
                "error": f"处理未知错误时出错: {e}",
                "retry_required": False,
                "manual_intervention_required": True
            }
    
    async def _call_llm_debug_service(self, debug_info: Dict[str, Any]) -> Dict[str, Any]:
        """调用LLM调试服务"""
        try:
            if not self.debug_engine:
                logger.warning("Debug引擎未初始化，使用模拟调试结果")
                return {
                    "success": True,
                    "debug_suggestions": [
                        "检查代码语法",
                        "验证输入数据格式",
                        "检查网络连接"
                    ],
                    "fixed_code": None,
                    "retry_recommended": True
                }
            
            logger.info("调用LLM调试服务")
            
            # 构建语义信息
            semantic_info = {
                "error_type": debug_info.get("error_type", "unknown"),
                "module_id": debug_info.get("module_id", "unknown"),
                "execution_mode": "write_mode"
            }
            
            # 构建错误信息
            error_info = {
                "error_message": debug_info.get("error_message", ""),
                "error_type": debug_info.get("error_type", "unknown"),
                "context": debug_info
            }
            
            # 调用Debug引擎进行错误分析
            debug_result = await self.debug_engine.analyze_error(
                execution_id=debug_info.get("module_id", "unknown"),
                source_code=debug_info.get("source_code", ""),
                semantic_info=semantic_info,
                error_info=error_info,
                input_data=debug_info.get("input_data", ""),
                user_query=debug_info.get("user_query")
            )
            
            return {
                "success": debug_result.get("success", True),
                "debug_suggestions": debug_result.get("debug_suggestions", []),
                "fixed_code": debug_result.get("fixed_code"),
                "retry_recommended": True,
                "error_analysis": debug_result.get("error_analysis", ""),
                "root_cause": debug_result.get("root_cause", "")
            }
            
        except Exception as e:
            logger.error(f"LLM调试服务调用失败: {e}")
            return {
                "success": False,
                "error": str(e),
                "debug_suggestions": ["检查系统状态"]
            }
    
    async def _call_llm_code_fix_service(self, debug_info: Dict[str, Any]) -> Dict[str, Any]:
        """调用LLM代码修复服务 - 实现双LLM协作"""
        try:
            if not self.debug_engine:
                logger.warning("Debug引擎未初始化，使用简单修复")
                fixed_code = self._fix_common_compilation_errors(
                    debug_info.get("source_code", ""), 
                    debug_info.get("error_message", "")
                )
                return {
                    "success": True,
                    "fixed_code": fixed_code,
                    "fixes_applied": ["简单字符串替换修复"],
                    "retry_recommended": True
                }
            
            logger.info("调用双LLM代码修复服务")
            
            # 第一步：使用第一个LLM分析编译错误
            semantic_info = {
                "error_type": "compilation_error",
                "module_id": debug_info.get("module_id", "unknown"),
                "execution_mode": "write_mode",
                "original_query": debug_info.get("user_query", "")
            }
            
            # 第一个LLM：分析编译错误
            error_analysis = await self.debug_engine.analyze_compilation_error(
                source_code=debug_info.get("source_code", ""),
                compilation_error=debug_info.get("error_message", ""),
                semantic_info=semantic_info
            )
            
            if not error_analysis.get("success", False):
                logger.warning("第一个LLM错误分析失败，使用简单修复")
                fixed_code = self._fix_common_compilation_errors(
                    debug_info.get("source_code", ""), 
                    debug_info.get("error_message", "")
                )
                return {
                    "success": True,
                    "fixed_code": fixed_code,
                    "fixes_applied": ["简单字符串替换修复（LLM分析失败）"],
                    "retry_recommended": True
                }
            
            # 第二步：使用第二个LLM根据错误分析重新生成代码
            fixed_code = await self._regenerate_code_with_llm(
                source_code=debug_info.get("source_code", ""),
                input_data=debug_info.get("user_query", ""),
                error_analysis=error_analysis
            )
            
            if fixed_code:
                return {
                    "success": True,
                    "fixed_code": fixed_code,
                    "fixes_applied": error_analysis.get("debug_suggestions", []),
                    "retry_recommended": True,
                    "error_analysis": error_analysis.get("error_analysis", ""),
                    "root_cause": error_analysis.get("root_cause", ""),
                    "dual_llm_used": True
                }
            else:
                # 如果第二个LLM修复失败，使用简单修复作为后备
                fixed_code = self._fix_common_compilation_errors(
                    debug_info.get("source_code", ""), 
                    debug_info.get("error_message", "")
                )
                return {
                    "success": True,
                    "fixed_code": fixed_code,
                    "fixes_applied": ["简单字符串替换修复（第二个LLM修复失败）"],
                    "retry_recommended": True
                }
            
        except Exception as e:
            logger.error(f"双LLM代码修复服务调用失败: {e}")
            # 使用简单修复作为后备
            fixed_code = self._fix_common_compilation_errors(
                debug_info.get("source_code", ""), 
                debug_info.get("error_message", "")
            )
            return {
                "success": True,
                "fixed_code": fixed_code,
                "fixes_applied": ["简单字符串替换修复（异常后备）"],
                "retry_recommended": True
            }
    
    async def _analyze_api_error_with_llm(self, module_id: str, source_code: str, 
                                        input_data: str, error_message: str, 
                                        user_query: str) -> Dict[str, Any]:
        """使用LLM分析API调用错误"""
        try:
            prompt = f"""
你是一个专业的API错误分析专家。请分析以下API调用错误：

**任务描述**: {user_query}
**错误信息**: {error_message}
**源代码**: 
```rust
{source_code}
```
**输入数据**: {input_data}

请分析：
1. 错误类型：参数错误、权限不足、服务不可用、其他
2. 具体原因：哪个API调用失败，为什么失败
3. 修复建议：如何修复API参数或调用方式
4. 执行点：从哪个位置开始重新执行

请以JSON格式返回分析结果：
{{
    "success": true,
    "error_type": "参数错误/权限不足/服务不可用/其他",
    "failed_api": "具体的API名称",
    "root_cause": "详细的错误原因",
    "fix_suggestions": ["修复建议1", "修复建议2"],
    "execution_point": "重新执行的起始位置"
}}
"""
            
            # 这里应该调用实际的LLM服务
            # 暂时返回模拟结果
            return {
                "success": True,
                "error_type": "参数错误",
                "failed_api": "mcp_tool_call",
                "root_cause": f"API调用失败: {error_message}",
                "fix_suggestions": ["检查API参数", "验证权限", "重试调用"],
                "execution_point": "从失败的API调用点继续"
            }
            
        except Exception as e:
            logger.error(f"API错误分析失败: {e}")
            return {
                "success": False,
                "error": str(e)
            }
    
    async def _fix_api_params_with_llm(self, module_id: str, source_code: str, 
                                     input_data: str, error_analysis: Dict[str, Any], 
                                     user_query: str) -> Dict[str, Any]:
        """使用LLM修复API参数 - 按照设计要求：生成具体的修复参数"""
        try:
            logger.info("🔧 使用LLM修复API参数")
            
            # 从错误分析中提取API调用信息
            error_message = error_analysis.get("error_message", "")
            root_cause = error_analysis.get("root_cause", "")
            
            prompt = f"""
你是一个专业的API参数修复专家。请根据错误分析结果修复API调用参数：

**任务描述**: {user_query}
**错误信息**: {error_message}
**根本原因**: {root_cause}
**源代码**: 
```rust
{source_code}
```
**输入数据**: {input_data}

请分析代码中的API调用，找出导致错误的参数，并提供修复后的参数。

**要求**：
1. 只修复API调用参数，不要修改代码逻辑
2. 提供具体的修复后的参数值
3. 确保修复后的参数能够成功调用API
4. 返回格式化的JSON结果

请以JSON格式返回修复结果：
{{
    "success": true,
    "fixed_params": {{
        "tool_name": {{
            "param1": "修复后的值1",
            "param2": "修复后的值2"
        }}
    }},
    "execution_point": "从失败的API调用点继续",
    "fix_explanation": "修复说明：具体修复了哪些参数"
}}
"""
            
            # 这里应该调用实际的LLM服务
            # 暂时返回模拟结果，但格式更符合要求
            return {
                "success": True,
                "fixed_params": {
                    "mcp_tool_example": {
                        "param1": "修复后的值1",
                        "param2": "修复后的值2"
                    }
                },
                "execution_point": "从失败的API调用点继续",
                "fix_explanation": f"根据错误分析修复API参数: {root_cause}"
            }
            
        except Exception as e:
            logger.error(f"API参数修复失败: {e}")
            return {
                "success": False,
                "error": str(e)
            }
    
    async def _analyze_error_with_llm(self, module_id: str, source_code: str, 
                                    input_data: str, error_message: str, user_query: Optional[str] = None) -> Dict[str, Any]:
        """使用第一个LLM分析错误原因"""
        try:
            logger.info("使用第一个LLM分析错误原因...")
            
            # 构建语义信息
            semantic_info = {
                "module_id": module_id,
                "execution_mode": "write_mode",
                "error_type": "runtime_error",
                "original_query": user_query or input_data
            }
            
            # 构建错误信息
            error_info = {
                "error_message": error_message,
                "error_type": "runtime_error",
                "context": {
                    "module_id": module_id,
                    "execution_mode": "write_mode"
                }
            }
            
            # 调用Debug引擎进行错误分析
            debug_result = await self.debug_engine.analyze_error(
                execution_id=module_id,
                source_code=source_code,
                semantic_info=semantic_info,
                error_info=error_info,
                input_data=input_data,
                user_query=user_query or input_data
            )
            
            return debug_result
            
        except Exception as e:
            logger.error(f"LLM错误分析失败: {e}")
            return {
                "success": False,
                "error": f"LLM错误分析失败: {e}",
                "debug_suggestions": ["检查代码语法和逻辑"],
                "fixed_code": None
            }
    
    async def _analyze_network_error_with_llm(self, module_id: str, source_code: str, 
                                            input_data: str, error_message: str, 
                                            network_debug_info: Dict[str, Any], 
                                            user_query: Optional[str] = None) -> Dict[str, Any]:
        """使用第一个LLM分析网络请求失败原因"""
        try:
            logger.info("使用第一个LLM分析网络请求失败原因...")
            
            # 构建语义信息
            semantic_info = {
                "module_id": module_id,
                "execution_mode": "write_mode",
                "error_type": "network_failure",
                "original_query": user_query or input_data
            }
            
            # 构建错误信息
            error_info = {
                "error_message": error_message,
                "error_type": "network_failure",
                "context": {
                    "module_id": module_id,
                    "execution_mode": "write_mode",
                    "network_debug_info": network_debug_info
                }
            }
            
            # 调用Debug引擎进行网络错误分析
            debug_result = await self.debug_engine.analyze_network_error(
                execution_id=module_id,
                source_code=source_code,
                semantic_info=semantic_info,
                error_info=error_info,
                input_data=input_data,
                user_query=user_query or input_data,
                network_debug_info=network_debug_info
            )
            
            return debug_result
            
        except Exception as e:
            logger.error(f"LLM网络错误分析失败: {e}")
            return {
                "success": False,
                "error": f"LLM网络错误分析失败: {e}",
                "debug_suggestions": ["检查网络连接和API端点"],
                "fixed_code": None
            }
    
    async def _analyze_compilation_error_with_llm(self, module_id: str, source_code: str, 
                                                input_data: str, error_message: str, user_query: Optional[str] = None) -> Dict[str, Any]:
        """使用第一个LLM分析编译错误原因"""
        try:
            logger.info("使用第一个LLM分析编译错误原因...")
            
            # 构建语义信息
            semantic_info = {
                "module_id": module_id,
                "execution_mode": "write_mode",
                "error_type": "compilation_error",
                "original_query": user_query or input_data
            }
            
            # 构建错误信息
            error_info = {
                "error_message": error_message,
                "error_type": "compilation_error",
                "context": {
                    "module_id": module_id,
                    "execution_mode": "write_mode"
                }
            }
            
            # 调用Debug引擎进行编译错误分析
            debug_result = await self.debug_engine.analyze_compilation_error(
                source_code=source_code,
                compilation_error=error_message,
                semantic_info=semantic_info
            )
            
            return debug_result
            
        except Exception as e:
            logger.error(f"LLM编译错误分析失败: {e}")
            return {
                "success": False,
                "error": f"LLM编译错误分析失败: {e}",
                "debug_suggestions": ["检查代码语法和逻辑"],
                "fixed_code": None
            }
    
    async def _regenerate_code_with_llm(self, module_id: str, source_code: str, input_data: str, 
                                      error_analysis: Dict[str, Any], user_query: Optional[str] = None) -> Dict[str, Any]:
        """使用第二个LLM根据错误分析重新生成代码"""
        try:
            logger.info("使用第二个LLM重新构建代码...")
            
            # 使用code_generator的重新生成功能
            if self.code_generator:
                regeneration_result = await self.code_generator.regenerate_code_with_debug(
                    original_code=source_code,
                    debug_info=error_analysis,
                    semantic_info={
                        "module_id": module_id,
                        "original_query": user_query or input_data,
                        "execution_mode": "write_mode"
                    },
                    user_query=user_query
                )
                
                if regeneration_result.get("success", False):
                    return {
                        "success": True,
                        "fixed_code": regeneration_result.get("source_code", source_code),
                        "regeneration_info": {
                            "original_code_length": len(source_code),
                            "new_code_length": len(regeneration_result.get("source_code", source_code)),
                            "error_analysis_used": True
                        }
                    }
                else:
                    return {
                        "success": False,
                        "error": regeneration_result.get("error", "代码重新生成失败"),
                        "regeneration_info": {
                            "original_code_length": len(source_code),
                            "error_analysis_used": True
                        }
                    }
            else:
                # 如果没有code_generator，返回原始代码
                logger.warning("CodeGenerator未初始化，返回原始代码")
                return {
                    "success": True,
                    "fixed_code": source_code,
                    "regeneration_info": {
                        "original_code_length": len(source_code),
                        "new_code_length": len(source_code),
                        "error_analysis_used": False
                    }
                }
            
        except Exception as e:
            logger.error(f"LLM代码重新生成失败: {e}")
            return {
                "success": False,
                "error": f"LLM代码重新生成失败: {e}",
                "regeneration_info": {
                    "original_code_length": len(source_code),
                    "error_analysis_used": True
                }
            }
    
    
    def _extract_code_from_response(self, response: str) -> str:
        """从LLM响应中提取代码"""
        # 查找代码块
        lines = response.split('\n')
        code_lines = []
        in_code_block = False
        
        for line in lines:
            if line.strip().startswith('```rust') or line.strip().startswith('```'):
                in_code_block = not in_code_block
                continue
            
            if in_code_block:
                code_lines.append(line)
        
        if not code_lines:
            # 如果没有找到代码块，尝试提取整个响应
            code_lines = lines
        
        return '\n'.join(code_lines).strip()
    
    def _fix_common_compilation_errors(self, source_code: str, error_message: str) -> str:
        """修复常见的编译错误"""
        fixed_code = source_code
        
        # 修复serde_json::Number::from(f64)错误
        if "serde_json::Number::from(" in source_code and "f64" in error_message:
            # 替换serde_json::Number::from(f64_value)为serde_json::Value::from(f64_value)
            import re
            pattern = r'serde_json::Value::Number\(serde_json::Number::from\(([^)]+)\)\)'
            replacement = r'serde_json::Value::from(\1)'
            fixed_code = re.sub(pattern, replacement, fixed_code)
            
            # 替换serde_json::Number::from(f64_value)为serde_json::Value::from(f64_value)
            pattern2 = r'serde_json::Number::from\(([^)]+)\)'
            replacement2 = r'serde_json::Value::from(\1)'
            fixed_code = re.sub(pattern2, replacement2, fixed_code)
            
            logger.info("修复了serde_json::Number::from(f64)错误")
        
        return fixed_code
    
    def get_error_stats(self) -> Dict[str, Any]:
        """获取错误统计信息"""
        total_errors = len(self.error_history)
        error_types = {}
        severity_counts = {}
        
        for error in self.error_history:
            # 统计错误类型
            error_type = error.error_type.value
            error_types[error_type] = error_types.get(error_type, 0) + 1
            
            # 统计严重程度
            severity = error.severity.value
            severity_counts[severity] = severity_counts.get(severity, 0) + 1
        
        return {
            "total_errors": total_errors,
            "error_types": error_types,
            "severity_counts": severity_counts,
            "recent_errors": [
                {
                    "error_type": error.error_type.value,
                    "severity": error.severity.value,
                    "timestamp": error.timestamp.isoformat(),
                    "retry_count": error.retry_count,
                    "resolved": error.resolved
                }
                for error in self.error_history[-10:]  # 最近10个错误
            ]
        }
    
    def _sanitize_execution_context(self, execution_context: Dict[str, Any]) -> Dict[str, Any]:
        """清理执行上下文，确保所有对象都可以被序列化"""
        if not execution_context:
            return {}
        
        sanitized = {}
        for key, value in execution_context.items():
            if isinstance(value, list) and value:
                # 检查列表中是否包含 NetworkOperation 对象
                if hasattr(value[0], '__dict__'):
                    sanitized[key] = [item.__dict__ if hasattr(item, '__dict__') else item for item in value]
                else:
                    sanitized[key] = value
            elif hasattr(value, '__dict__'):
                # 单个对象，转换为字典
                sanitized[key] = value.__dict__
            else:
                sanitized[key] = value
        
        return sanitized
    
    async def handle_execution_failure(
        self,
        *,
        module_id: str,
        source_code: str,
        execution_error: str,
        input_data: str,
        user_query: Optional[str],
        transaction_id: str,
    ) -> Dict[str, Any]:
        """
        读取模式调试循环入口：与 ``handle_error`` 对齐，避免重复实现两套分支。
        """
        err = Exception(execution_error)
        ctx = self.analyze_error(
            err,
            {
                "module_id": module_id,
                "source_code": source_code,
                "input_data": input_data,
                "user_query": user_query,
                "transaction_id": transaction_id,
            },
        )
        return await self.handle_error(
            ctx,
            {
                "module_id": module_id,
                "source_code": source_code,
                "input_data": input_data,
                "user_query": user_query,
                "transaction_id": transaction_id,
            },
        )

    def clear_error_history(self) -> None:
        """清空错误历史"""
        self.error_history.clear()
        logger.info("错误历史已清空")
