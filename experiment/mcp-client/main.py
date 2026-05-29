"""
MCP Client 主程序
调用 SessionManager 启动并连接所有配置的Server，实现用户交互和LLM调用
"""
import asyncio
import json
import logging
import sys
from typing import Dict, Any, List
import httpx
from session_manager import SessionManager

# 配置日志
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler('mcp_client.log', encoding='utf-8')
    ]
)

logger = logging.getLogger(__name__)

class MCPClient:
    """MCP客户端主类"""
    
    def __init__(self, config_path: str = "client_config.toml", network_monitor=None):
        self.session_manager = SessionManager(config_path)
        self.llm_config = self.session_manager.get_llm_config()
        self.running = False
        self.network_monitor = network_monitor  # 网络监控器引用
        
    async def initialize(self) -> bool:
        """初始化客户端"""
        try:
            logger.info("正在初始化MCP客户端...")
            
            # 启动所有服务器
            if not await self.session_manager.start_all_servers():
                logger.error("启动服务器失败")
                return False
            
            # 初始化连接
            if not await self.session_manager.initialize_connections():
                logger.error("初始化连接失败")
                return False
            
            # 显示可用工具
            tools_info = self.session_manager.list_available_tools()
            logger.info(f"可用工具:\n{tools_info}")
            
            logger.info("MCP客户端初始化完成")
            return True
            
        except Exception as e:
            logger.error(f"初始化失败: {e}")
            return False
    
    async def call_llm(self, messages: List[Dict[str, str]]) -> Dict[str, Any]:
        """调用LLM API"""
        try:
            headers = {
                "Authorization": f"Bearer {self.llm_config.get('api_key')}",
                "Content-Type": "application/json"
            }
            
            data = {
                "model": self.llm_config.get("model"),
                "messages": messages,
                "temperature": 0.7,
                "max_tokens": 2000
            }
            
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{self.llm_config.get('base_url')}/chat/completions",
                    headers=headers,
                    json=data
                )
                
                if response.status_code == 200:
                    result = response.json()
                    return {
                        "success": True,
                        "content": result.get("choices", [{}])[0].get("message", {}).get("content", ""),
                        "usage": result.get("usage", {})
                    }
                else:
                    return {
                        "success": False,
                        "error": f"LLM API调用失败: {response.status_code} - {response.text}"
                    }
                    
        except Exception as e:
            logger.error(f"调用LLM失败: {e}")
            return {
                "success": False,
                "error": f"LLM调用失败: {str(e)}"
            }
    
    def parse_tool_calls(self, content: str) -> List[Dict[str, Any]]:
        """解析LLM响应中的工具调用"""
        tool_calls = []
        
        try:
            # 尝试解析JSON格式的工具调用
            if "```json" in content:
                json_start = content.find("```json") + 7
                json_end = content.find("```", json_start)
                if json_end > json_start:
                    json_str = content[json_start:json_end].strip()
                    try:
                        parsed = json.loads(json_str)
                        if isinstance(parsed, list):
                            tool_calls = parsed
                        elif isinstance(parsed, dict) and "tool_calls" in parsed:
                            tool_calls = parsed["tool_calls"]
                    except json.JSONDecodeError:
                        pass
            
            # 如果没有找到JSON格式，尝试解析文本格式
            if not tool_calls:
                lines = content.split('\n')
                current_call = None
                
                for line in lines:
                    line = line.strip()
                    if line.startswith('工具调用:'):
                        if current_call:
                            tool_calls.append(current_call)
                        current_call = {"tool": "", "server": "", "arguments": {}}
                    elif line.startswith('服务器:') and current_call:
                        current_call["server"] = line.split(':', 1)[1].strip()
                    elif line.startswith('工具:') and current_call:
                        current_call["tool"] = line.split(':', 1)[1].strip()
                    elif line.startswith('参数:') and current_call:
                        try:
                            args_str = line.split(':', 1)[1].strip()
                            current_call["arguments"] = json.loads(args_str)
                        except:
                            pass
                
                if current_call and current_call.get("tool"):
                    tool_calls.append(current_call)
            
        except Exception as e:
            logger.error(f"解析工具调用失败: {e}")
        
        return tool_calls
    
    async def execute_tool_calls(self, tool_calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """执行工具调用"""
        results = []
        
        for call in tool_calls:
            server_name = call.get("server", "")
            tool_name = call.get("tool", "")
            arguments = call.get("arguments", {})
            
            if not server_name or not tool_name:
                results.append({
                    "success": False,
                    "error": "缺少服务器名称或工具名称",
                    "call": call
                })
                continue
            
            logger.info(f"执行工具调用: {server_name}.{tool_name}({arguments})")
            
            result = await self.session_manager.call_tool(server_name, tool_name, arguments)
            results.append({
                "call": call,
                "result": result
            })
        
        return results
    
    async def process_user_message(self, user_message: str) -> str:
        """处理用户消息"""
        try:
            # 获取可用工具信息
            tools_info = self.session_manager.list_available_tools()
            
            # 构建系统消息
            system_message = f"""你是一个智能助手，可以通过调用各种工具来帮助用户完成任务。

可用工具:
{tools_info}

当用户需要调用工具时，请按照以下JSON格式返回工具调用信息：
```json
[
    {{
        "server": "local_apis",
        "tool": "工具名称",
        "arguments": {{"参数名": "参数值"}}
    }}
]
```

重要提示：
- 所有工具都通过 "local_apis" 服务器调用
- 服务器名称必须是 "local_apis"，不能是工具名称
- 工具名称是具体的功能名称，如 "minio_upload_object"

请根据用户的需求，选择合适的工具并返回相应的调用信息。如果不需要调用工具，请直接回答用户的问题。"""
            
            # 构建消息列表
            messages = [
                {"role": "system", "content": system_message},
                {"role": "user", "content": user_message}
            ]
            
            # 开始LLM交互阶段监控
            if self.network_monitor:
                self.network_monitor.start_llm_monitoring()
            
            # 调用LLM
            llm_result = await self.call_llm(messages)
            
            # 停止LLM交互阶段监控
            if self.network_monitor:
                self.network_monitor.stop_llm_monitoring()
            
            if not llm_result.get("success"):
                return f"LLM调用失败: {llm_result.get('error', '未知错误')}"
            
            content = llm_result.get("content", "")
            
            # 解析工具调用
            tool_calls = self.parse_tool_calls(content)
            
            if tool_calls:
                # 开始API交互阶段监控（在LLM调用完成之后）
                if self.network_monitor:
                    self.network_monitor.start_api_monitoring()
                
                # 执行工具调用
                execution_results = await self.execute_tool_calls(tool_calls)
                
                # 停止API交互阶段监控
                if self.network_monitor:
                    self.network_monitor.stop_api_monitoring()
                
                # 构建结果消息
                result_parts = [content]
                result_parts.append("\n\n=== 工具执行结果 ===")
                
                for i, result in enumerate(execution_results, 1):
                    call = result["call"]
                    tool_result = result["result"]
                    
                    result_parts.append(f"\n{i}. {call['server']}.{call['tool']}")
                    result_parts.append(f"   参数: {call['arguments']}")
                    
                    if tool_result.get("success", True):
                        result_parts.append(f"   结果: {json.dumps(tool_result, ensure_ascii=False, indent=2)}")
                    else:
                        result_parts.append(f"   错误: {tool_result.get('error', '未知错误')}")
                
                
                return "\n".join(result_parts)
            else:
                return content
                
        except Exception as e:
            logger.error(f"处理用户消息失败: {e}")
            return f"处理消息时出错: {str(e)}"
    
    async def get_server_traffic_stats(self) -> Dict[str, Any]:
        """获取服务器端流量统计"""
        try:
            # 调用get_traffic_stats工具
            result = await self.session_manager.call_tool("local_apis", "get_traffic_stats", {})
            if result and result.get("success"):
                return result.get("traffic_stats", {})
            else:
                logger.warning("获取服务器端流量统计失败")
                return {}
        except Exception as e:
            logger.error(f"获取服务器端流量统计失败: {e}")
            return {}
    
    async def reset_server_traffic_stats(self) -> bool:
        """重置服务器端流量统计"""
        try:
            # 调用reset_traffic_stats工具
            result = await self.session_manager.call_tool("local_apis", "reset_traffic_stats", {})
            return result and result.get("success", False)
        except Exception as e:
            logger.error(f"重置服务器端流量统计失败: {e}")
            return False
    
    async def run_interactive(self):
        """运行交互式模式"""
        try:
            self.running = True
            logger.info("进入交互式模式，输入 'quit' 或 'exit' 退出")
            
            while self.running:
                try:
                    user_input = input("\n用户: ").strip()
                    
                    if user_input.lower() in ['quit', 'exit', '退出']:
                        break
                    
                    if not user_input:
                        continue
                    
                    print("助手: 正在处理...")
                    response = await self.process_user_message(user_input)
                    print(f"助手: {response}")
                    
                except KeyboardInterrupt:
                    break
                except EOFError:
                    break
                except Exception as e:
                    logger.error(f"处理输入时出错: {e}")
                    print(f"错误: {str(e)}")
            
        except Exception as e:
            logger.error(f"运行交互式模式失败: {e}")
        finally:
            self.running = False
    
    async def run_single_message(self, message: str) -> str:
        """运行单次消息处理"""
        try:
            return await self.process_user_message(message)
        except Exception as e:
            logger.error(f"处理单次消息失败: {e}")
            return f"处理消息时出错: {str(e)}"
    
    async def shutdown(self):
        """关闭客户端"""
        try:
            logger.info("正在关闭MCP客户端...")
            await self.session_manager.shutdown()
            logger.info("MCP客户端已关闭")
        except Exception as e:
            logger.error(f"关闭客户端失败: {e}")

async def main():
    """主函数"""
    client = MCPClient()
    
    try:
        # 初始化客户端
        if not await client.initialize():
            logger.error("客户端初始化失败")
            return
        
        # 检查命令行参数
        if len(sys.argv) > 1:
            # 单次消息模式
            message = " ".join(sys.argv[1:])
            response = await client.run_single_message(message)
            print(response)
        else:
            # 交互式模式
            await client.run_interactive()
    
    except KeyboardInterrupt:
        logger.info("用户中断")
    except Exception as e:
        logger.error(f"运行失败: {e}")
    finally:
        await client.shutdown()

if __name__ == "__main__":
    asyncio.run(main())
