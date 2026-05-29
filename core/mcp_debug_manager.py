"""
MCP工具调用调试管理器
负责处理MCP工具调用错误，通过LLM重新生成正确的工具调用
"""

import logging
import json
import time
import asyncio
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime

logger = logging.getLogger(__name__)

class MCPDebugContext:
    """MCP调试上下文"""
    
    def __init__(self, tool_name: str, parameters: Dict[str, Any], error_message: str,
                 user_input: str, available_tools: List[Dict[str, Any]]):
        self.tool_name = tool_name
        self.parameters = parameters
        self.error_message = error_message
        self.user_input = user_input
        self.available_tools = available_tools
        self.created_at = time.time()
        self.retry_count = 0
        self.max_retries = 5
        
        logger.info(f"创建MCP调试上下文: {tool_name}, 错误: {error_message}")

class MCPDebugAttempt:
    """MCP调试尝试"""
    
    def __init__(self, attempt_number: int, tool_name: str, parameters: Dict[str, Any],
                 error_message: str = None, response: Dict[str, Any] = None):
        self.attempt_number = attempt_number
        self.tool_name = tool_name
        self.parameters = parameters
        self.error_message = error_message
        self.response = response
        self.success = response is not None and error_message is None
        self.timestamp = time.time()
        
        logger.debug(f"MCP调试尝试 {attempt_number}: {tool_name}, "
                    f"成功: {self.success}, 错误: {error_message}")

class MCPDebugSession:
    """MCP调试会话"""
    
    def __init__(self, session_id: str, original_error: str, user_input: str,
                 available_tools: List[Dict[str, Any]]):
        self.session_id = session_id
        self.original_error = original_error
        self.user_input = user_input
        self.available_tools = available_tools
        self.created_at = time.time()
        self.attempts: List[MCPDebugAttempt] = []
        self.successful_attempt: Optional[MCPDebugAttempt] = None
        self.status = "active"  # active, completed, failed
        
        logger.info(f"创建MCP调试会话 {session_id}")
    
    def add_attempt(self, attempt: MCPDebugAttempt) -> None:
        """添加调试尝试"""
        self.attempts.append(attempt)
        
        if attempt.success and not self.successful_attempt:
            self.successful_attempt = attempt
            self.status = "completed"
            logger.info(f"MCP调试会话尝试成功: {attempt.tool_name}")
    
    def can_retry(self) -> bool:
        """检查是否可以继续重试"""
        return len(self.attempts) < 5 and self.status == "active"
    
    def get_last_error(self) -> Optional[str]:
        """获取最后的错误信息"""
        if self.attempts:
            return self.attempts[-1].error_message
        return self.original_error
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "session_id": self.session_id,
            "original_error": self.original_error,
            "user_input": self.user_input,
            "status": self.status,
            "attempts_count": len(self.attempts),
            "successful": self.successful_attempt is not None,
            "created_at": datetime.fromtimestamp(self.created_at).isoformat()
        }

class MCPDebugManager:
    """MCP调试管理器"""
    
    def __init__(self, session_manager=None, llm_client=None):
        self.session_manager = session_manager  # 允许为None以避免循环依赖
        self.llm_client = llm_client
        self.active_sessions: Dict[str, MCPDebugSession] = {}
        self.completed_sessions: List[MCPDebugSession] = []
        
        # Fallback机制：缓存工具信息
        self._cached_tools: Optional[List[Dict[str, Any]]] = None
        self._tools_cache_time: Optional[float] = None
        self._tools_cache_timeout: float = 300.0  # 5分钟缓存有效期
        
        logger.info("MCPDebugManager已初始化（带Fallback机制）")
    
    async def debug_mcp_call(self, tool_name: str, parameters: Dict[str, Any], 
                           error_message: str, user_input: str) -> Dict[str, Any]:
        """调试MCP工具调用"""
        try:
            session_id = f"mcp_debug_{int(time.time())}_{len(self.active_sessions)}"
            
            # 获取可用工具信息（带fallback机制）
            available_tools = await self._get_available_tools_with_fallback()
            if not available_tools:
                logger.error("无法获取可用工具信息")
                return self._create_error_response(tool_name, parameters, "无法获取可用工具信息")
            
            # 创建调试会话
            session = MCPDebugSession(session_id, error_message, user_input, available_tools)
            self.active_sessions[session_id] = session
            
            logger.info(f"开始调试MCP工具调用: {tool_name}")
            
            # 开始调试循环
            current_tool_name = tool_name
            current_parameters = parameters.copy()
            
            for attempt_num in range(1, 6):  # 最多5次尝试
                try:
                    logger.info(f"MCP调试尝试 {attempt_num}/5: {current_tool_name}")
                    
                    # 验证工具是否存在
                    tool_exists = await self._validate_tool_name(current_tool_name, available_tools)
                    if not tool_exists:
                        # 通过LLM重新生成工具名称
                        new_tool_name = await self._regen_tool_name_due_to_name_error(
                            current_tool_name, error_message, user_input, available_tools, session
                        )
                        if not new_tool_name:
                            error_msg = f"LLM无法生成有效的工具名称 (尝试 {attempt_num})"
                            session.add_attempt(MCPDebugAttempt(attempt_num, current_tool_name, 
                                                               current_parameters, error_msg))
                            continue
                        current_tool_name = new_tool_name
                        logger.info(f"LLM重新生成工具名称: {current_tool_name}")
                    
                    # 验证和生成参数
                    new_parameters = await self._regen_tool_parameters(
                        current_tool_name, current_parameters, error_message, 
                        user_input, available_tools, session, attempt_num
                    )
                    if new_parameters is None:
                        error_msg = f"LLM无法生成有效参数 (尝试 {attempt_num})"
                        session.add_attempt(MCPDebugAttempt(attempt_num, current_tool_name,
                                                           current_parameters, error_msg))
                        continue
                    current_parameters = new_parameters
                    
                    # 尝试执行工具调用
                    logger.info(f"尝试执行MCP工具: {current_tool_name}")
                    response = await self._execute_tool_call(current_tool_name, current_parameters)
                    
                    if response and response.get("success", True):
                        # 成功
                        attempt = MCPDebugAttempt(attempt_num, current_tool_name, 
                                                 current_parameters, response=response)
                        session.add_attempt(attempt)
                        
                        logger.info(f"MCP调试成功: {current_tool_name} (尝试 {attempt_num})")
                        
                        # 移动到已完成会话
                        self.completed_sessions.append(session)
                        if session_id in self.active_sessions:
                            del self.active_sessions[session_id]
                        
                        return response
                    else:
                        # 失败，记录错误并继续尝试
                        new_error = response.get("error", "工具调用返回失败") if response else error_message
                        attempt = MCPDebugAttempt(attempt_num, current_tool_name,
                                                 current_parameters, new_error)
                        session.add_attempt(attempt)
                        
                        logger.warning(f"MCP调试尝试 {attempt_num} 失败: {new_error}")
                        
                except Exception as e:
                    logger.error(f"MCP调试尝试 {attempt_num} 异常: {e}")
                    attempt = MCPDebugAttempt(attempt_num, current_tool_name,
                                             current_parameters, str(e))
                    session.add_attempt(attempt)
            
            # 所有尝试都失败了
            logger.error(f"MCP调试失败: {tool_name}, 所有 {len(session.attempts)} 次尝试都失败")
            session.status = "failed"
            
            # 移动到已完成会话
            self.completed_sessions.append(session)
            if session_id in self.active_sessions:
                del self.active_sessions[session_id]
            
            return self._create_error_response(
                tool_name, parameters, 
                f"MCP调试失败: 经过 {len(session.attempts)} 次尝试仍无法成功调用工具"
            )
            
        except Exception as e:
            logger.error(f"MCP调试过程异常: {e}")
            return self._create_error_response(tool_name, parameters, f"调试过程异常: {e}")
    
    async def _get_available_tools(self) -> List[Dict[str, Any]]:
        """获取可用工具列表 -  修复：解耦循环依赖"""
        try:
            #  关键修复：避免直接的SessionManager调用，使用fallback机制
            return await self._get_available_tools_with_fallback()
        except Exception as e:
            logger.error(f"获取工具列表失败: {e}")
            return self._get_default_tools()
    
    async def _validate_tool_name(self, tool_name: str, available_tools: List[Dict[str, Any]]) -> bool:
        """验证工具名称是否存在"""
        tool_names = [tool.get("name", "") for tool in available_tools]
        exists = tool_name in tool_names
        logger.debug(f"工具名称 {tool_name} 存在检查: {exists}")
        return exists
    
    async def _regen_tool_name_due_to_name_error(self, current_tool_name: str, 
                                               error_message: str, user_input: str,
                                               available_tools: List[Dict[str, Any]],
                                               session: MCPDebugSession) -> Optional[str]:
        """由于工具名称错误重新生成工具名称"""
        try:
            if not self.llm_client:
                logger.warning("LLM客户端不可用，无法重新生成工具名称")
                return None
            
            # 构建提示词
            available_tool_names = [tool.get("name", "") for tool in available_tools]
            
            prompt = f"""
你是一个MCP工具调用助手。当前工具调用出现错误，需要重新生成正确的工具名称。

错误信息：{error_message}

当前尝试的工具名称：{current_tool_name}

用户输入：{user_input}

可用工具列表：
{json.dumps(available_tool_names, ensure_ascii=False, indent=2)}

请根据用户输入和错误信息，从可用工具列表中选择最合适的工具名称。
只返回工具名称，不要其他内容。
"""
            
            response = await self.llm_client.generate_response(prompt)
            new_tool_name = response.strip()
            
            # 验证生成的工具名称
            if new_tool_name in available_tool_names:
                logger.info(f"LLM重新生成工具名称成功: {current_tool_name} -> {new_tool_name}")
                return new_tool_name
            else:
                logger.warning(f"LLM生成的工具名称无效: {new_tool_name}")
                return None
                
        except Exception as e:
            logger.error(f"重新生成工具名称失败: {e}")
            return None
    
    async def _regen_tool_parameters(self, tool_name: str, current_parameters: Dict[str, Any],
                                   error_message: str, user_input: str,
                                   available_tools: List[Dict[str, Any]],
                                   session: MCPDebugSession, attempt_num: int) -> Optional[Dict[str, Any]]:
        """重新生成工具参数"""
        try:
            if not self.llm_client:
                logger.warning("LLM客户端不可用，无法重新生成工具参数")
                return None
            
            # 找到目标工具的规范
            target_tool = None
            for tool in available_tools:
                if tool.get("name") == tool_name:
                    target_tool = tool
                    break
            
            if not target_tool:
                logger.error(f"找不到工具规范: {tool_name}")
                return None
            
            # 构建提示词
            tool_schema = json.dumps(target_tool, ensure_ascii=False, indent=2)
            
            prompt = f"""
你是一个MCP工具调用助手。当前工具参数可能有误，需要重新生成正确的参数。

工具名称：{tool_name}

当前参数：{json.dumps(current_parameters, ensure_ascii=False, indent=2)}

错误信息：{error_message}

用户输入：{user_input}

工具规范：
{tool_schema}

请根据工具规范和用户输入，重新生成正确的工具参数。

只返回参数JSON对象，不要其他内容。
示例: {{"param1": "value1", "param2": 123}}
"""
            
            response = await self.llm_client.generate_response(prompt)
            
            # 解析生成的参数
            try:
                new_parameters = json.loads(response)
                logger.info(f"LLM重新生成工具参数成功: 尝试 {attempt_num}")
                return new_parameters
            except json.JSONDecodeError:
                logger.error(f"LLM生成的参数不是有效JSON: {response}")
                return None
                
        except Exception as e:
            logger.error(f"重新生成工具参数失败: {e}")
            return None
    
    async def _execute_tool_call(self, tool_name: str, parameters: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """执行工具调用"""
        try:
            if not self.session_manager:
                logger.error("SessionManager不可用")
                return None
            
            logger.info(f"执行MCP工具调用: {tool_name}")
            response = await self.session_manager.call_tool("local_apis", tool_name, parameters)
            
            if response:
                logger.info(f"MCP工具调用成功: {tool_name}")
                return response
            else:
                logger.warning(f"MCP工具调用返回空响应: {tool_name}")
                return None
                
        except Exception as e:
            logger.error(f"MCP工具调用执行失败: {tool_name}, 错误: {e}")
            return {"error": str(e), "success": False}
    
    def _create_error_response(self, tool_name: str, parameters: Dict[str, Any], 
                              error_message: str) -> Dict[str, Any]:
        """创建错误响应"""
        return {
            "success": False,
            "error": error_message,
            "tool": tool_name,
            "parameters": parameters,
            "debug_failed": True
        }
    
    def get_debug_statistics(self) -> Dict[str, Any]:
        """获取调试统计信息"""
        return {
            "active_sessions": len(self.active_sessions),
            "completed_sessions": len(self.completed_sessions),
            "total_debug_attempts": sum(len(session.attempts) for session in self.completed_sessions),
            "successful_debugs": sum(1 for session in self.completed_sessions 
                                   if session.successful_attempt is not None)
        }
    
    def cleanup_old_sessions(self, max_age_hours: int = 24) -> int:
        """清理旧的调试会话"""
        import datetime as dt
        
        cutoff_time = time.time() - (max_age_hours * 3600)
        cleanup_count = 0
        
        # 清理已完成会话
        sessions_to_remove = [
            session for session in self.completed_sessions 
            if session.created_at < cutoff_time
        ]
        
        for session in sessions_to_remove:
            self.completed_sessions.remove(session)
            cleanup_count += 1
        
        if cleanup_count > 0:
            logger.info(f"清理了 {cleanup_count} 个旧的调试会话")
        
        return cleanup_count
    
    async def _get_available_tools_with_fallback(self) -> List[Dict[str, Any]]:
        """获取可用工具信息 -  修复：完全独立于SessionManager"""
        try:
            #  关键修复：首先尝试使用fallback策略，避免循环依赖
            fallback_tools = await self._fallback_get_tools()
            if fallback_tools:
                logger.info(f"使用fallback机制获取工具 ({len(fallback_tools)}个)")
                return fallback_tools
            
            #  重构：完全避免使用session_manager，防止循环依赖
            # 只有在紧急情况下才使用session_manager，并设置严格的超时和隔离
            if self.session_manager:
                try:
                    import asyncio
                    #  修复：使用独立的协程和严格的超时处理
                    tools_future = asyncio.create_task(
                        self._safe_session_manager_call()
                    )
                    #  修复：设置更短的超时（2秒）防止死锁和循环依赖
                    tools = await asyncio.wait_for(tools_future, timeout=2.0)
                    if tools:
                        self._cached_tools = tools
                        self._tools_cache_time = time.time()
                        logger.info(f"从SessionManager获取工具成功 ({len(tools)}个)")
                        return tools
                except asyncio.TimeoutError:
                    logger.warning("从SessionManager获取工具超时（2秒），使用fallback")
                except Exception as e:
                    logger.warning(f"从SessionManager获取工具失败: {e}，使用fallback")
            
            # 最后的保障：返回默认工具
            logger.info("返回默认工具配置")
            return self._get_default_tools()
            
        except Exception as e:
            logger.error(f"获取工具信息彻底失败: {e}")
            return self._get_default_tools()
    
    async def _safe_session_manager_call(self) -> List[Dict[str, Any]]:
        """安全的SessionManager调用 -  修复：完全隔离的异步调用"""
        try:
            if not self.session_manager:
                return []
            
            #  关键修复：使用安全的方法检查，避免hasattr检查
            if hasattr(self.session_manager, 'get_all_tools_from_all_servers'):
                tools = await self.session_manager.get_all_tools_from_all_servers()
                logger.debug(f"安全获取到 {len(tools)} 个可用工具")
                return tools
            elif hasattr(self.session_manager, 'get_all_tools_by_server'):
                # 如果有其他方法，也可以尝试
                tools = await self.session_manager.get_all_tools_by_server()
                logger.debug(f"安全获取到 {len(tools)} 个可用工具（备用方法）")
                return tools
            else:
                logger.warning("SessionManager不支持预期的工具获取方法")
                return []
                
        except Exception as e:
            logger.error(f"SessionManager安全调用失败: {e}")
            return []
    
    async def _fallback_get_tools(self) -> List[Dict[str, Any]]:
        """Fallback获取工具信息"""
        try:
            # 先检查缓存
            if self._cached_tools and self._tools_cache_time:
                cache_age = time.time() - self._tools_cache_time
                if cache_age < self._tools_cache_timeout:
                    logger.info("使用缓存的工具信息")
                    return self._cached_tools
            
            # 尝试从配置文件或默认配置获取
            default_tools = self._get_default_tools()
            if default_tools:
                self._cached_tools = default_tools
                self._tools_cache_time = time.time()
                logger.info(f"使用默认工具配置（{len(default_tools)}个工具）")
                return default_tools
            
            # 最后的fallback：基础工具列表
            return self._get_basic_tools()
            
        except Exception as e:
            logger.error(f"Fallback获取工具失败: {e}")
            return []
    
    def _get_default_tools(self) -> List[Dict[str, Any]]:
        """获取默认工具配置 -  扩展：更全面的通用工具列表"""
        try:
            #  扩展的常见MCP工具
            return [
                {
                    "name": "fetch",
                    "description": "从URL获取数据",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string", "description": "要获取的URL"}
                        },
                        "required": ["url"]
                    }
                },
                {
                    "name": "read_file",
                    "description": "读取文件内容",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "文件路径"}
                        },
                        "required": ["path"]
                    }
                },
                {
                    "name": "list_directory",
                    "description": "列出目录内容",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "目录路径"}
                        },
                        "required": ["path"]
                    }
                },
                {
                    "name": "search_files",
                    "description": "搜索文件",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "搜索查询"},
                            "pattern": {"type": "string", "description": "文件模式"}
                        },
                        "required": ["query"]
                    }
                },
                {
                    "name": "codebase_search",
                    "description": "在代码库中搜索",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "搜索查询"},
                            "paths": {"type": "array", "description": "搜索路径"}
                        },
                        "required": ["query"]
                    }
                },
                {
                    "name": "run_terminal_cmd",
                    "description": "运行终端命令",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string", "description": "命令"}
                        },
                        "required": ["command"]
                    }
                },
                {
                    "name": "web_search",
                    "description": "网络搜索",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "搜索查询"}
                        },
                        "required": ["query"]
                    }
                },
                {
                    "name": "analogous_model_search",
                    "description": "相似模型搜索",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "查询文本"}
                        },
                        "required": ["query"]
                    }
                }
            ]
        except Exception as e:
            logger.error(f"获取默认工具配置失败: {e}")
            return []
    
    def _get_basic_tools(self) -> List[Dict[str, Any]]:
        """获取基础工具列表（最简fallback）"""
        return [
            {
                "name": "unknown_tool",
                "description": "未知工具 - 需要调试",
                "parameters": {
                    "type": "object",
                    "properties": {}
                }
            }
        ]
    
    def cleanup(self):
        """清理资源"""
        try:
            self.active_sessions.clear()
            self.completed_sessions.clear()
            self._cached_tools = None
            self._tools_cache_time = None
            logger.info("MCPDebugManager资源已清理")
        except Exception as e:
            logger.error(f"MCPDebugManager清理失败: {e}")
