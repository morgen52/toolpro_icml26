"""
MCP Client 会话管理器
作为Client的核心，负责启动、维护和终止与一个或多个MCP Server的连接
"""
import asyncio
import logging
import toml
from typing import Dict, List, Any, Optional
from pathlib import Path
from client_core import MCPClientCore

logger = logging.getLogger(__name__)

class SessionManager:
    """MCP会话管理器"""
    
    def __init__(self, config_path: str = "client_config.toml"):
        self.config_path = config_path
        self.config = self._load_config()
        self.servers: Dict[str, MCPClientCore] = {}
        self.all_tools: Dict[str, List[Dict[str, Any]]] = {}
        
    def _load_config(self) -> Dict[str, Any]:
        """加载配置文件"""
        try:
            config_file = Path(self.config_path)
            if not config_file.exists():
                raise FileNotFoundError(f"配置文件不存在: {self.config_path}")
            
            with open(config_file, 'r', encoding='utf-8') as f:
                config = toml.load(f)
            
            logger.info(f"配置文件加载成功: {self.config_path}")
            return config
            
        except Exception as e:
            logger.error(f"加载配置文件失败: {e}")
            raise
    
    async def start_all_servers(self) -> bool:
        """根据配置启动所有指定的Server子进程"""
        try:
            servers_config = self.config.get("servers", {})
            if not servers_config:
                logger.warning("配置文件中没有找到服务器配置")
                return False
            
            success_count = 0
            total_count = 0
            
            for server_name, server_config in servers_config.items():
                if not server_config.get("enabled", True):
                    logger.info(f"服务器 {server_name} 已禁用，跳过")
                    continue
                
                total_count += 1
                
                try:
                    # 创建客户端核心（超时与 client_config [client].timeout 对齐）
                    client_timeout = float(
                        self.config.get("client", {}).get("timeout", 120) or 120
                    )
                    client_timeout = max(10.0, min(client_timeout, 600.0))
                    client_core = MCPClientCore(
                        server_name, request_timeout=client_timeout
                    )
                    
                    # 获取服务器配置
                    command = server_config.get("command", [])
                    working_directory = server_config.get("working_directory")
                    
                    # 处理相对路径
                    if working_directory and not Path(working_directory).is_absolute():
                        # 将相对路径转换为相对于配置文件目录的绝对路径
                        config_dir = Path(self.config_path).parent
                        working_directory = str(config_dir / working_directory)
                    
                    if not command:
                        logger.error(f"服务器 {server_name} 缺少启动命令")
                        continue
                    
                    # 启动服务器
                    if await client_core.start_server(command, working_directory):
                        self.servers[server_name] = client_core
                        self.all_tools[server_name] = client_core.get_tools()
                        success_count += 1
                        logger.info(f"服务器 {server_name} 启动成功")
                    else:
                        logger.error(f"服务器 {server_name} 启动失败")
                        
                except Exception as e:
                    logger.error(f"启动服务器 {server_name} 时出错: {e}")
            
            logger.info(f"服务器启动完成: {success_count}/{total_count} 成功")
            return success_count > 0
            
        except Exception as e:
            logger.error(f"启动服务器失败: {e}")
            return False
    
    async def initialize_connections(self) -> bool:
        """与每个Server进行MCP协议的握手和初始化"""
        try:
            success_count = 0
            
            for server_name, client_core in self.servers.items():
                try:
                    # 检查连接状态
                    if client_core.get_server_capabilities():
                        self.all_tools[server_name] = client_core.get_tools()
                        success_count += 1
                        logger.info(f"服务器 {server_name} 连接正常")
                    else:
                        logger.error(f"服务器 {server_name} 连接异常")
                        
                except Exception as e:
                    logger.error(f"初始化服务器 {server_name} 连接失败: {e}")
            
            logger.info(f"连接初始化完成: {success_count}/{len(self.servers)} 成功")
            return success_count > 0
            
        except Exception as e:
            logger.error(f"初始化连接失败: {e}")
            return False
    
    def get_tools(self, server_name: str = None) -> List[Dict[str, Any]]:
        """获取某个Server提供的所有工具列表"""
        if server_name:
            return self.all_tools.get(server_name, [])
        else:
            # 返回所有服务器的工具
            all_tools = []
            for tools in self.all_tools.values():
                all_tools.extend(tools)
            return all_tools
    
    def get_all_tools_by_server(self) -> Dict[str, List[Dict[str, Any]]]:
        """获取所有服务器及其工具列表"""
        return self.all_tools.copy()
    
    async def call_tool(self, server_name: str, tool_name: str, arguments: Dict[str, Any] = None) -> Dict[str, Any]:
        """核心方法：向指定Server发送调用工具的请求，并返回结果"""
        try:
            if server_name not in self.servers:
                return {
                    "success": False,
                    "error": f"服务器 {server_name} 未连接"
                }
            
            client_core = self.servers[server_name]
            
            # 检查工具是否存在
            available_tools = client_core.get_tools()
            tool_exists = any(tool.get("name") == tool_name for tool in available_tools)
            
            if not tool_exists:
                return {
                    "success": False,
                    "error": f"工具 {tool_name} 在服务器 {server_name} 中不存在"
                }
            
            # 调用工具
            result = await client_core.call_tool(tool_name, arguments)
            
            # 添加服务器信息到结果
            if isinstance(result, dict):
                result["server"] = server_name
                result["tool"] = tool_name
            
            return result
            
        except Exception as e:
            logger.error(f"调用工具失败: {e}")
            return {
                "success": False,
                "error": f"Tool call failed: {str(e)}",
                "server": server_name,
                "tool": tool_name
            }
    
    def get_server_info(self) -> Dict[str, Dict[str, Any]]:
        """获取所有服务器信息"""
        server_info = {}
        
        for server_name, client_core in self.servers.items():
            server_info[server_name] = {
                "name": server_name,
                "capabilities": client_core.get_server_capabilities(),
                "tools_count": len(self.all_tools.get(server_name, [])),
                "tools": self.all_tools.get(server_name, [])
            }
        
        return server_info
    
    def list_available_tools(self) -> str:
        """列出所有可用工具（用于LLM）"""
        tools_info = []
        
        for server_name, tools in self.all_tools.items():
            if tools:
                tools_info.append(f"\n=== {server_name} 服务器 ===")
                for tool in tools:
                    name = tool.get("name", "unknown")
                    description = tool.get("description", "无描述")
                    input_schema = tool.get("inputSchema", {})
                    
                    tools_info.append(f"- {name}: {description}")
                    
                    # 添加参数信息
                    properties = input_schema.get("properties", {})
                    if properties:
                        tools_info.append("  参数:")
                        for param_name, param_info in properties.items():
                            param_type = param_info.get("type", "unknown")
                            param_desc = param_info.get("description", "")
                            required = param_name in input_schema.get("required", [])
                            required_mark = " (必需)" if required else " (可选)"
                            tools_info.append(f"    - {param_name} ({param_type}){required_mark}: {param_desc}")
        
        # 添加使用说明
        if tools_info:
            tools_info.append("\n=== 使用说明 ===")
            tools_info.append("- 所有工具都通过 'local_apis' 服务器调用")
            tools_info.append("- 服务器名称固定为 'local_apis'")
            tools_info.append("- 工具名称是上面列出的具体功能名称")
        
        return "\n".join(tools_info) if tools_info else "没有可用的工具"
    
    async def shutdown(self):
        """优雅地关闭所有Server连接和子进程"""
        try:
            logger.info("开始关闭所有服务器连接...")
            
            # 并行关闭所有服务器
            shutdown_tasks = []
            for server_name, client_core in self.servers.items():
                task = asyncio.create_task(client_core.shutdown())
                shutdown_tasks.append(task)
            
            if shutdown_tasks:
                await asyncio.gather(*shutdown_tasks, return_exceptions=True)
            
            self.servers.clear()
            self.all_tools.clear()
            
            logger.info("所有服务器连接已关闭")
            
        except Exception as e:
            logger.error(f"关闭服务器连接失败: {e}")
    
    def get_config(self) -> Dict[str, Any]:
        """获取配置信息"""
        return self.config.copy()
    
    def get_llm_config(self) -> Dict[str, Any]:
        """获取LLM配置"""
        return self.config.get("llm", {})
