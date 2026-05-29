"""
MCP Client 核心模块
处理与MCP Server底层的数据交换，实现MCP协议的具体细节
"""
import json
import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass
import subprocess
import sys
import uuid

logger = logging.getLogger(__name__)

@dataclass
class MCPMessage:
    """MCP消息结构"""
    jsonrpc: str = "2.0"
    id: Optional[str] = None
    method: Optional[str] = None
    params: Optional[Dict[str, Any]] = None
    result: Optional[Any] = None
    error: Optional[Dict[str, Any]] = None

class MCPClientCore:
    """MCP客户端核心类，处理与单个MCP Server的通信"""
    
    def __init__(self, server_name: str, *, request_timeout: float = 120.0):
        self.server_name = server_name
        self._request_timeout = float(request_timeout)
        self.process: Optional[subprocess.Popen] = None
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self.pending_requests: Dict[str, asyncio.Future] = {}
        self.server_capabilities: Dict[str, Any] = {}
        self.available_tools: List[Dict[str, Any]] = []
        self.listen_task: Optional[asyncio.Task] = None
        
    async def start_server(self, command: List[str], working_directory: str = None) -> bool:
        """启动MCP服务器进程"""
        try:
            logger.info(f"启动服务器 {self.server_name}: {' '.join(command)}")
            
            # 创建子进程
            self.process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=working_directory,
                text=True,
                encoding='utf-8',
                errors='ignore',
                bufsize=0
            )
            
            # 检查进程是否成功启动
            if self.process.poll() is not None:
                logger.error(f"服务器进程启动失败，退出码: {self.process.returncode}")
                return False
            
            # 启动消息监听任务
            self.listen_task = asyncio.create_task(self._listen_for_messages())
            
            # 等待服务器启动和消息监听任务就绪
            await asyncio.sleep(2)
            
            # 检查进程是否仍在运行
            if self.process.poll() is not None:
                logger.error(f"服务器进程意外退出，退出码: {self.process.returncode}")
                return False
            
            # 初始化连接
            await self._initialize_connection()
            
            return True
            
        except Exception as e:
            logger.error(f"启动服务器 {self.server_name} 失败: {e}")
            return False
    
    async def _initialize_connection(self):
        """初始化MCP连接"""
        try:
            logger.debug(f"开始初始化连接到 {self.server_name}")
            
            # 发送初始化请求
            init_request = MCPMessage(
                id=str(uuid.uuid4()),
                method="initialize",
                params={
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {
                        "name": "mcp-client",
                        "version": "1.0.0"
                    }
                }
            )
            
            logger.debug(f"发送初始化请求: {init_request}")
            logger.debug(f"请求ID: {init_request.id}")
            
            response = await self._send_request(init_request)
            
            logger.debug(f"收到初始化响应: {response}")
            
            if response and not response.error:
                self.server_capabilities = response.result.get("capabilities", {})
                logger.info(f"服务器 {self.server_name} 初始化成功")
                logger.debug(f"服务器能力: {self.server_capabilities}")
                
                # 发送 initialized 通知
                await self._send_initialized_notification()
                
                # 获取可用工具列表
                logger.debug(f"开始获取工具列表")
                await self._get_tools()
            else:
                error_msg = response.error if response else 'No response'
                logger.error(f"服务器 {self.server_name} 初始化失败: {error_msg}")
                logger.debug(f"完整响应: {response}")
                
        except Exception as e:
            logger.error(f"初始化连接失败: {e}")
            import traceback
            logger.error(f"详细错误信息: {traceback.format_exc()}")
    
    async def _send_initialized_notification(self):
        """发送 initialized 通知"""
        try:
            logger.debug(f"发送 initialized 通知到 {self.server_name}")
            
            # 发送通知（不需要响应）
            notification = MCPMessage(
                method="notifications/initialized"
            )
            
            if self.process and self.process.stdin:
                message_data = json.dumps({
                    "jsonrpc": notification.jsonrpc,
                    "method": notification.method
                }, ensure_ascii=False)
                
                logger.debug(f"发送通知: {message_data}")
                self.process.stdin.write(message_data + "\n")
                self.process.stdin.flush()
                
        except Exception as e:
            logger.error(f"发送 initialized 通知失败: {e}")
    
    async def _get_tools(self):
        """获取服务器提供的工具列表"""
        try:
            tools_request = MCPMessage(
                id=str(uuid.uuid4()),
                method="tools/list",
                params={}
            )
            
            response = await self._send_request(tools_request)
            
            if response and not response.error:
                self.available_tools = response.result.get("tools", [])
                logger.info(f"服务器 {self.server_name} 提供 {len(self.available_tools)} 个工具")
            else:
                logger.error(f"获取工具列表失败: {response.error if response else 'No response'}")
                
        except Exception as e:
            logger.error(f"获取工具列表失败: {e}")
    
    async def _send_request(self, message: MCPMessage) -> Optional[MCPMessage]:
        """发送请求并等待响应"""
        if not self.process or not self.process.stdin:
            logger.error("服务器连接未建立")
            return None
        
        # 检查进程是否仍在运行
        if self.process.poll() is not None:
            logger.error(f"服务器进程已退出，退出码: {self.process.returncode}")
            return None
        
        try:
            # 发送消息
            message_data = json.dumps({
                "jsonrpc": message.jsonrpc,
                "id": message.id,
                "method": message.method,
                "params": message.params
            }, ensure_ascii=False)
            
            logger.debug(f"发送消息到 {self.server_name}: {message_data}")
            
            # 直接写入到子进程的stdin
            self.process.stdin.write(message_data + "\n")
            self.process.stdin.flush()
            
            logger.debug(f"消息已发送，等待响应...")
            logger.debug(f"当前待处理请求: {list(self.pending_requests.keys())}")
            logger.debug(f"服务器进程状态: {self.process.poll()}")
            
            # 等待响应
            if message.id:
                future = asyncio.Future()
                self.pending_requests[message.id] = future
                
                logger.debug(f"创建等待任务，ID: {message.id}")
                
                try:
                    logger.debug(f"开始等待响应，超时时间: {self._request_timeout}秒")
                    response = await asyncio.wait_for(future, timeout=self._request_timeout)
                    logger.debug(f"收到响应: {response}")
                    return response
                except asyncio.TimeoutError:
                    logger.error(f"请求超时: {message.id}")
                    logger.error(f"当前待处理请求: {list(self.pending_requests.keys())}")
                    logger.error(f"服务器进程状态: {self.process.poll()}")
                    logger.error(f"消息内容: {message_data}")
                    
                    # 尝试读取stderr输出用于调试
                    if self.process and self.process.stderr:
                        try:
                            stderr_output = self.process.stderr.read()
                            if stderr_output:
                                logger.error(f"服务器stderr输出: {stderr_output}")
                        except:
                            pass
                    
                    return None
                finally:
                    self.pending_requests.pop(message.id, None)
                    logger.debug(f"清理等待任务，ID: {message.id}")
            
            return None
            
        except Exception as e:
            logger.error(f"发送请求失败: {e}")
            logger.error(f"服务器进程状态: {self.process.poll() if self.process else 'None'}")
            return None
    
    async def _listen_for_messages(self):
        """监听服务器消息"""
        try:
            logger.debug(f"开始监听 {self.server_name} 的消息")
            while self.process and self.process.poll() is None:
                try:
                    logger.debug(f"等待从 {self.server_name} 读取数据...")
                    # 读取一行数据，设置超时
                    line = await asyncio.wait_for(
                        asyncio.get_event_loop().run_in_executor(
                            None, self.process.stdout.readline
                        ),
                        timeout=max(30.0, self._request_timeout),
                    )
                    
                    logger.debug(f"读取到原始数据: {repr(line)}")
                    
                    if not line:
                        logger.debug(f"没有更多数据，退出监听循环")
                        break
                    
                    line = line.strip()
                    if not line:
                        logger.debug(f"空行，跳过")
                        continue
                    
                    # 过滤掉非JSON格式的调试信息
                    if not line.startswith('{') and not line.startswith('['):
                        logger.debug(f"跳过非JSON格式的输出: {line}")
                        continue
                    
                    logger.debug(f"收到消息从 {self.server_name}: {line}")
                    
                    try:
                        data = json.loads(line)
                        message = MCPMessage(**data)
                        logger.debug(f"解析后的消息: {message}")
                        
                        # 处理响应
                        if message.id and message.id in self.pending_requests:
                            logger.debug(f"处理响应消息，ID: {message.id}")
                            future = self.pending_requests[message.id]
                            if not future.done():
                                logger.debug(f"设置响应结果: {message}")
                                future.set_result(message)
                            else:
                                logger.debug(f"Future 已完成，忽略重复响应")
                        else:
                            logger.debug(f"消息ID {message.id} 不在待处理请求中")
                        
                        # 处理通知
                        if message.method:
                            logger.debug(f"处理通知消息: {message.method}")
                            await self._handle_notification(message)
                            
                    except json.JSONDecodeError as e:
                        logger.debug(f"跳过无效JSON: {e}, 原始数据: {repr(line)}")
                        continue
                    except Exception as e:
                        logger.error(f"处理消息失败: {e}")
                        
                except asyncio.TimeoutError:
                    # 超时是正常的，继续监听
                    logger.debug(f"读取超时，继续监听...")
                    continue
                except Exception as e:
                    logger.error(f"读取消息时出错: {e}")
                    break
                    
        except Exception as e:
            logger.error(f"监听消息失败: {e}")
        finally:
            logger.debug(f"消息监听结束，关闭连接")
            await self.shutdown()
    
    async def _handle_notification(self, message: MCPMessage):
        """处理服务器通知"""
        logger.info(f"收到通知: {message.method}")
    
    async def call_tool(self, tool_name: str, arguments: Dict[str, Any] = None) -> Dict[str, Any]:
        """调用工具"""
        print(f"[MCP客户端调试] call_tool 开始执行: {tool_name}")
        print(f"[MCP客户端调试] 参数: {arguments}")
        print(f"[MCP客户端调试] 服务器进程状态: {self.process.poll() if self.process else 'None'}")
        
        # 检查进程状态，如果进程不存在或已退出，返回错误
        if not self.process or self.process.poll() is not None:
            print(f"[MCP客户端调试] 检测到进程异常，进程状态: {self.process.poll() if self.process else 'None'}")
            logger.error(f"MCP服务器进程异常，需要重启: poll={self.process.poll() if self.process else None}")
            return {
                "success": False,
                "error": f"服务器进程 {self.server_name} 已退出，需要重启SessionManager",
                "process_exit": True,
                "restart_required": True
            }
        
        try:
            call_request = MCPMessage(
                id=str(uuid.uuid4()),
                method="tools/call",
                params={
                    "name": tool_name,
                    "arguments": arguments or {}
                }
            )
            
            print(f"[MCP客户端调试] 构建请求: {call_request}")
            print(f"[MCP客户端调试] 开始发送请求")
            response = await self._send_request(call_request)
            print(f"[MCP客户端调试] 收到响应: {response}")
            
            if response and not response.error:
                result = response.result
                print(f"[MCP客户端调试] 响应结果: {result}")
                if isinstance(result, dict) and "content" in result:
                    # 提取文本内容
                    content = result["content"]
                    print(f"[MCP客户端调试] 响应内容: {content}")
                    if content and len(content) > 0:
                        text_content = content[0].get("text", "")
                        print(f"[MCP客户端调试] 文本内容长度: {len(text_content)}")
                        try:
                            parsed_result = json.loads(text_content)
                            print(f"[MCP客户端调试] JSON解析成功: {parsed_result}")
                            return parsed_result
                        except json.JSONDecodeError as e:
                            print(f"[MCP客户端调试] JSON解析失败: {e}")
                            return {"result": text_content}
                
                print(f"[MCP客户端调试] 返回原始结果")
                return {"result": result}
            else:
                error_msg = response.error.get("message", "Unknown error") if response and response.error else "No response"
                print(f"[MCP客户端调试] 响应错误: {error_msg}")
                return {
                    "success": False,
                    "error": error_msg
                }
                
        except Exception as e:
            print(f"[MCP客户端调试] 调用工具异常: {e}")
            import traceback
            print(f"[MCP客户端调试] 异常详情: {traceback.format_exc()}")
            logger.error(f"调用工具失败: {e}")
            return {
                "success": False,
                "error": f"Tool call failed: {str(e)}"
            }
    
    def get_tools(self) -> List[Dict[str, Any]]:
        """获取可用工具列表"""
        return self.available_tools
    
    def get_server_capabilities(self) -> Dict[str, Any]:
        """获取服务器能力"""
        return self.server_capabilities
    
    async def shutdown(self):
        """关闭连接"""
        try:
            # 取消监听任务
            if self.listen_task and not self.listen_task.done():
                self.listen_task.cancel()
                try:
                    await self.listen_task
                except asyncio.CancelledError:
                    pass
            
            # 关闭进程
            if self.process:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            
            logger.info(f"服务器 {self.server_name} 已关闭")
            
        except Exception as e:
            logger.error(f"关闭服务器失败: {e}")
        finally:
            self.process = None
            self.reader = None
            self.writer = None
            self.listen_task = None
