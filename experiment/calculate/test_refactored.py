#!/usr/bin/env python3
"""
重构的MCP工具测试脚本 - 使用简化流量统计
按照指定工作流进行测试，统计LLM和MCP工具调用的流量开销和时间开销
"""
import asyncio
import sys
import json
import argparse
import time
import toml
from pathlib import Path
from typing import Dict, Any, List, Optional
from datetime import datetime
import os
from core.path_utils import PathUtils
print("=== 环境诊断信息 ===")
print(f"当前工作目录: {os.getcwd()}")
print(f"脚本文件路径: {__file__}")
print(f"脚本绝对路径: {os.path.abspath(__file__)}")

# 检查mcp-client路径
mcp_client_dir = PathUtils.get_mcp_client_dir()
print(f"计算的mcp-client路径: {mcp_client_dir}")
print(f"mcp-client路径是否存在: {mcp_client_dir.exists()}")

# 检查Python路径
print(f"Python路径: {sys.path}")
print("===================")

# 添加mcp-client目录到Python路径
mcp_client_dir = PathUtils.get_mcp_client_dir()
sys.path.insert(0, str(mcp_client_dir))

# 导入简化的流量统计器
from simple_traffic_tracker import SimpleTrafficTracker

from main import MCPClient


class RefactoredMCPWorkflowTester:
    """重构的MCP工作流测试类 - 使用简化流量统计"""
    
    def __init__(self, config_path: str = None):
        # 使用默认配置文件路径
        if config_path is None:
            config_path = str(mcp_client_dir / "client_config.toml")
        
        # 初始化流量统计器
        self.traffic_tracker = SimpleTrafficTracker()
        
        # 初始化MCP客户端
        self.client = MCPClient(config_path)
        self.test_results = {}
        
        # 测试开始时间
        self.test_start_time = None
        
        # 结果保存目录
        self.results_dir = PathUtils.get_experiment_dir() / "calculate" / "results"
        self.results_dir.mkdir(parents=True, exist_ok=True)
    
    def _load_mcp_server_config(self) -> Dict[str, Any]:
        """加载MCP Server配置文件（每次调用都重新读取，确保获取最新配置）"""
        try:
            settings_file = PathUtils.get_mcp_server_dir() / "settings.toml"
            if settings_file.exists():
                with open(settings_file, 'r', encoding='utf-8') as f:
                    config = toml.load(f)
                return config
            else:
                print(f"MCP Server配置文件不存在: {settings_file}")
                return {}
        except Exception as e:
            print(f"加载MCP Server配置失败: {e}")
            return {}
    
    def get_test_memo_name(self) -> str:
        """动态获取测试用的备忘录名称（每次调用都重新读取配置文件）"""
        config = self._load_mcp_server_config()
        test_memo_name = config.get("memos", {}).get("test_memo_name")
        if not test_memo_name:
            raise ValueError(
                "配置文件中未找到 test_memo_name。"
                "请在 experiment/mcp-server/settings.toml 的 [memos] 部分添加 test_memo_name 配置项。"
            )
        return test_memo_name
    
    def print_separator(self, title: str = ""):
        """打印分隔线"""
        print("=" * 60)
        if title:
            print(f" {title} ")
            print("=" * 60)
    
    def print_result(self, test_name: str, result: Dict[str, Any]):
        """打印测试结果"""
        print(f"\n📋 {test_name} 测试结果:")
        print("-" * 40)
        
        if result.get("success"):
            print("✅ 测试成功")
            if "data" in result:
                print(f"📊 数据条数: {result.get('count', 0)}")
                if result.get('count', 0) > 0:
                    print("📄 数据预览:")
                    data = result["data"]
                    if isinstance(data, list) and len(data) > 0:
                        # 只显示前3条数据
                        for i, item in enumerate(data[:3]):
                            print(f"  {i+1}. {json.dumps(item, ensure_ascii=False, indent=2)}")
                        if len(data) > 3:
                            print(f"  ... 还有 {len(data) - 3} 条数据")
                    else:
                        print(f"  {json.dumps(data, ensure_ascii=False, indent=2)}")
            elif "message" in result:
                print(f"💬 {result['message']}")
        else:
            print("❌ 测试失败")
            print(f"🚨 错误信息: {result.get('error', '未知错误')}")
        
        # 添加流量统计信息
        if "traffic_stats" in result:
            self._print_traffic_summary(result["traffic_stats"])
        
        self.test_results[test_name] = result
        
        # 保存结果到JSON文件
        self.save_result_to_json(test_name, result)
    
    def _print_traffic_summary(self, traffic_stats: Dict[str, Any]):
        """打印流量统计摘要"""
        print(f"\n📊 流量统计摘要:")
        
        llm_stats = traffic_stats.get('llm', {})
        if llm_stats.get('requests', 0) > 0:
            print(f"  🤖 LLM: {llm_stats['requests']}次请求, "
                  f"{llm_stats['bytes_sent']:,}B发送, "
                  f"{llm_stats['bytes_received']:,}B接收, "
                  f"{llm_stats['total_time']:.3f}s总耗时")
        
        mcp_stats = traffic_stats.get('mcp', {})
        if mcp_stats.get('tool_calls', 0) > 0:
            print(f"  🔧 MCP: {mcp_stats['tool_calls']}次调用, "
                  f"{mcp_stats['bytes_sent']:,}B发送, "
                  f"{mcp_stats['bytes_received']:,}B接收, "
                  f"{mcp_stats['total_time']:.3f}s总耗时")
    
    def save_result_to_json(self, test_name: str, result: Dict[str, Any]):
        """保存测试结果到JSON文件"""
        try:
            # 生成文件名
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            application = result.get("application", "unknown")
            test_type = result.get("test_type", "unknown")
            
            filename = f"{application}_{test_type}_{timestamp}.json"
            filepath = self.results_dir / filename
            
            # 计算流量开销统计
            traffic_stats = result.get("traffic_stats", {})
            batch_count = self._get_batch_count_from_result(result)
            
            # 计算LLM统计
            llm_stats = traffic_stats.get('llm', {})
            llm_summary = self._calculate_llm_summary(llm_stats, batch_count)
            
            # 计算MCP工具调用统计
            mcp_stats = traffic_stats.get('mcp', {})
            mcp_summary = self._calculate_mcp_summary(mcp_stats, batch_count)
            
            # 计算总开销统计
            total_summary = self._calculate_total_summary(llm_stats, mcp_stats, batch_count)
            
            # 获取commontime统计
            commontime_total = traffic_stats.get("commontime", 0.0)
            commontime_avg = commontime_total / batch_count if batch_count > 0 else 0.0
            
            # 准备保存的数据
            save_data = {
                "test_info": {
                    "test_name": test_name,
                    "application": application,
                    "test_type": test_type,
                    "timestamp": timestamp,
                    "test_time": datetime.now().isoformat(),
                    "batch_count": batch_count
                },
                "traffic_summary": {
                    "llm": llm_summary,
                    "mcp": mcp_summary,
                    "total": total_summary,
                    "commontime": {
                        "total": commontime_total,
                        "average": commontime_avg
                    }
                },
                "detailed_result": result
            }
            
            # 保存到文件
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(save_data, f, ensure_ascii=False, indent=2)
            
            print(f"💾 测试结果已保存到: {filepath}")
            
        except Exception as e:
            print(f"⚠️ 保存结果时出错: {e}")
    
    def _get_batch_count_from_result(self, result: Dict[str, Any]) -> int:
        """从结果中获取批次数量"""
        # 尝试从不同字段获取批次数量
        if "batch_count" in result:
            return result["batch_count"]
        
        # 从测试名称中提取批次信息
        test_name = result.get("test_name", "")
        if "批次" in test_name:
            import re
            match = re.search(r'批次[：:]\s*(\d+)', test_name)
            if match:
                return int(match.group(1))
        
        # 默认返回1
        return 1
    
    def _calculate_llm_summary(self, llm_stats: Dict[str, Any], batch_count: int) -> Dict[str, Any]:
        """计算LLM统计摘要"""
        requests = llm_stats.get('requests', 0)
        bytes_sent = llm_stats.get('bytes_sent', 0)
        bytes_received = llm_stats.get('bytes_received', 0)
        total_time = llm_stats.get('total_time', 0.0)
        
        total_bytes = bytes_sent + bytes_received
        
        return {
            "total_traffic_bytes": total_bytes,
            "total_time_seconds": total_time,
            "average_traffic_per_batch": total_bytes / batch_count if batch_count > 0 else 0,
            "average_time_per_batch": total_time / batch_count if batch_count > 0 else 0,
            "requests": requests,
            "bytes_sent": bytes_sent,
            "bytes_received": bytes_received
        }
    
    def _calculate_mcp_summary(self, mcp_stats: Dict[str, Any], batch_count: int) -> Dict[str, Any]:
        """计算MCP工具调用统计摘要"""
        tool_calls = mcp_stats.get('tool_calls', 0)
        bytes_sent = mcp_stats.get('bytes_sent', 0)
        bytes_received = mcp_stats.get('bytes_received', 0)
        total_time = mcp_stats.get('total_time', 0.0)
        
        total_bytes = bytes_sent + bytes_received
        
        return {
            "total_traffic_bytes": total_bytes,
            "total_time_seconds": total_time,
            "average_traffic_per_batch": total_bytes / batch_count if batch_count > 0 else 0,
            "average_time_per_batch": total_time / batch_count if batch_count > 0 else 0,
            "tool_calls": tool_calls,
            "bytes_sent": bytes_sent,
            "bytes_received": bytes_received
        }
    
    def _calculate_total_summary(self, llm_stats: Dict[str, Any], mcp_stats: Dict[str, Any], batch_count: int) -> Dict[str, Any]:
        """计算总开销统计摘要"""
        # LLM统计
        llm_bytes_sent = llm_stats.get('bytes_sent', 0)
        llm_bytes_received = llm_stats.get('bytes_received', 0)
        llm_total_time = llm_stats.get('total_time', 0.0)
        
        # MCP统计
        mcp_bytes_sent = mcp_stats.get('bytes_sent', 0)
        mcp_bytes_received = mcp_stats.get('bytes_received', 0)
        mcp_total_time = mcp_stats.get('total_time', 0.0)
        
        # 总计
        total_bytes_sent = llm_bytes_sent + mcp_bytes_sent
        total_bytes_received = llm_bytes_received + mcp_bytes_received
        total_bytes = total_bytes_sent + total_bytes_received
        total_time = llm_total_time + mcp_total_time
        
        return {
            "total_traffic_bytes": total_bytes,
            "total_time_seconds": total_time,
            "average_traffic_per_batch": total_bytes / batch_count if batch_count > 0 else 0,
            "average_time_per_batch": total_time / batch_count if batch_count > 0 else 0,
            "bytes_sent": total_bytes_sent,
            "bytes_received": total_bytes_received,
            "llm_contribution": {
                "bytes": llm_bytes_sent + llm_bytes_received,
                "time": llm_total_time
            },
            "mcp_contribution": {
                "bytes": mcp_bytes_sent + mcp_bytes_received,
                "time": mcp_total_time
            }
        }
    
    async def _call_llm_with_tracking(self, user_message: str) -> str:
        """调用LLM并记录流量 - 使用完整的系统提示词和工具调用解析"""
        start_time = time.time()
        
        # 获取可用工具信息
        tools_info = self.client.session_manager.list_available_tools()
        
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
        
        # 调用LLM
        llm_result = await self.client.call_llm(messages)
        
        # LLM调用完成，立即记录结束时间和耗时（不包含工具调用时间）
        llm_end_time = time.time()
        llm_duration = llm_end_time - start_time
        
        if not llm_result.get("success"):
            error_msg = f"LLM调用失败: {llm_result.get('error', '未知错误')}"
            self.traffic_tracker.record_llm_request(messages, error_msg, llm_duration)
            return error_msg
        
        content = llm_result.get("content", "")
        
        # 记录LLM流量（使用LLM调用完成后的时间，不包含工具调用时间）
        self.traffic_tracker.record_llm_request(messages, content, llm_duration)
        
        # 解析工具调用
        tool_calls = self.client.parse_tool_calls(content)
        
        if tool_calls:
            # 执行工具调用并记录流量（这些会单独统计，不影响LLM时间统计）
            execution_results = await self._execute_tool_calls_with_tracking(tool_calls)
            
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
            
            response = "\n".join(result_parts)
        else:
            response = content
        
        return response
    
    async def _execute_tool_calls_with_tracking(self, tool_calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """执行工具调用并记录流量"""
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
            
            print(f"🔧 执行工具调用: {server_name}.{tool_name}({arguments})")
            
            # 使用我们的流量统计方法调用工具
            result = await self._call_mcp_tool_with_tracking(server_name, tool_name, arguments)
            results.append({
                "call": call,
                "result": result
            })
        
        return results
    
    async def _call_mcp_tool_with_tracking(self, server_name: str, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """调用MCP工具并记录流量"""
        start_time = time.time()
        
        # 调用MCP工具
        result = await self.client.session_manager.call_tool(server_name, tool_name, arguments)
        
        end_time = time.time()
        duration = end_time - start_time
        
        # 记录MCP工具调用流量
        self.traffic_tracker.record_mcp_tool_call(tool_name, arguments, result, duration, 0.0)
        
        return result
    
    def check_operation_success(self, response: str, operation_type: str = "general") -> bool:
        """检查操作是否成功 - 优化版本，使用更结构化的检测"""
        try:
            # 首先尝试从工具执行结果中检测成功
            if "=== 工具执行结果 ===" in response:
                result_start = response.find("=== 工具执行结果 ===")
                result_section = response[result_start:]
                
                if "结果:" in result_section:
                    result_start = result_section.find("结果:") + 3
                    next_tool_start = result_section.find("\n\n", result_start)
                    if next_tool_start == -1:
                        next_tool_start = len(result_section)
                    
                    result_text = result_section[result_start:next_tool_start].strip()
                    
                    # 尝试找到完整的JSON对象
                    json_start = result_text.find('{')
                    if json_start != -1:
                        # 计算大括号的匹配
                        brace_count = 0
                        json_end = json_start
                        for i, char in enumerate(result_text[json_start:], json_start):
                            if char == '{':
                                brace_count += 1
                            elif char == '}':
                                brace_count -= 1
                                if brace_count == 0:
                                    json_end = i + 1
                                    break
                        
                        if brace_count == 0:  # 找到了完整的JSON
                            json_text = result_text[json_start:json_end]
                            try:
                                result_data = json.loads(json_text)
                                success = result_data.get("success", False)
                                if success is not None:
                                    return success
                            except json.JSONDecodeError:
                                pass
            
            # 回退到文本匹配
            success_indicators = [
                "成功", "success", "Success", "SUCCESS",
                "Updated", "updated", "UPDATED",
                "Created", "created", "CREATED",
                "Completed", "completed", "COMPLETED"
            ]
            
            # 检查是否有成功指示器
            for indicator in success_indicators:
                if indicator in response:
                    return True
            
            # 检查是否有返回数据（对于查询操作）
            if operation_type in ["read", "query"]:
                if '"data":[' in response or '"data":{' in response:
                    return True
            
            # 检查是否有错误指示器
            error_indicators = [
                "错误", "error", "Error", "ERROR",
                "失败", "failed", "Failed", "FAILED",
                "异常", "exception", "Exception", "EXCEPTION"
            ]
            
            for indicator in error_indicators:
                if indicator in response:
                    return False
            
            # 默认返回False（保守策略）
            return False
            
        except Exception as e:
            print(f"⚠️ 检查操作成功状态时出错: {e}")
            return False
    
    def extract_data_from_response(self, response: str, data_type: str) -> List[Dict[str, Any]]:
        """从LLM响应中提取数据 - 优化版本，使用更结构化的解析"""
        try:
            print(f"🔍 调试信息 - 开始提取{data_type}数据")
            print(f"🔍 响应长度: {len(response)} 字符")
            
            # 首先尝试从工具执行结果中提取数据
            if "=== 工具执行结果 ===" in response:
                print("🔍 找到工具执行结果标记")
                # 查找工具执行结果部分
                result_start = response.find("=== 工具执行结果 ===")
                result_section = response[result_start:]
                
                # 查找结果JSON
                if "结果:" in result_section:
                    print("🔍 找到结果标记")
                    result_start = result_section.find("结果:") + 3
                    # 查找下一个工具调用或结束标记
                    next_tool_start = result_section.find("\n\n", result_start)
                    if next_tool_start == -1:
                        next_tool_start = len(result_section)
                    
                    result_text = result_section[result_start:next_tool_start].strip()
                    print(f"🔍 结果文本长度: {len(result_text)} 字符")
                    
                    # 尝试找到完整的JSON对象
                    json_start = result_text.find('{')
                    if json_start != -1:
                        print("🔍 找到JSON开始标记")
                        # 计算大括号的匹配
                        brace_count = 0
                        json_end = json_start
                        for i, char in enumerate(result_text[json_start:], json_start):
                            if char == '{':
                                brace_count += 1
                            elif char == '}':
                                brace_count -= 1
                                if brace_count == 0:
                                    json_end = i + 1
                                    break
                        
                        if brace_count == 0:  # 找到了完整的JSON
                            json_text = result_text[json_start:json_end]
                            print(f"🔍 提取的JSON长度: {len(json_text)} 字符")
                            
                            try:
                                # 解析结果JSON
                                result_data = json.loads(json_text)
                                print(f"🔍 解析JSON成功，包含字段: {list(result_data.keys())}")
                                
                                if data_type == "memos" and "data" in result_data:
                                    data_list = result_data["data"] if isinstance(result_data["data"], list) else [result_data["data"]]
                                    print(f"🔍 提取到{len(data_list)}个备忘录")
                                    return data_list
                                elif data_type == "articles" and "data" in result_data:
                                    data_list = result_data["data"] if isinstance(result_data["data"], list) else [result_data["data"]]
                                    print(f"🔍 提取到{len(data_list)}篇文章")
                                    return data_list
                                elif data_type == "minio" and "data" in result_data:
                                    return [{"content": result_data["data"], "object_name": result_data.get("object_name", "")}]
                                elif "error" in result_data:
                                    # 处理错误情况，返回空列表
                                    print(f"⚠️ 工具调用失败: {result_data.get('error', '未知错误')}")
                                    return []
                                else:
                                    print(f"⚠️ JSON中未找到期望的data字段，可用字段: {list(result_data.keys())}")
                                    return []
                                    
                            except json.JSONDecodeError as e:
                                print(f"⚠️ 解析工具执行结果JSON失败: {e}")
                                print(f"原始结果文本: {json_text[:200]}...")
                        else:
                            print(f"⚠️ 未找到完整的JSON对象")
                            print(f"原始结果文本: {result_text[:200]}...")
                    else:
                        print("🔍 未找到JSON开始标记")
            else:
                print("🔍 未找到工具执行结果标记")
            
            # 尝试从响应中提取JSON数据
            if "```json" in response:
                print("🔍 找到```json标记")
                json_start = response.find("```json") + 7
                json_end = response.find("```", json_start)
                if json_end > json_start:
                    json_str = response[json_start:json_end].strip()
                    try:
                        data = json.loads(json_str)
                        if isinstance(data, list):
                            return data
                        elif isinstance(data, dict) and "data" in data:
                            return data["data"] if isinstance(data["data"], list) else [data["data"]]
                    except json.JSONDecodeError:
                        pass
            
            # 尝试从响应中直接查找JSON数据
            print("🔍 尝试从响应中直接查找JSON数据")
            # 查找所有可能的JSON对象
            import re
            json_pattern = r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}'
            json_matches = re.findall(json_pattern, response)
            
            for json_str in json_matches:
                try:
                    data = json.loads(json_str)
                    if isinstance(data, dict):
                        # 检查是否包含期望的数据结构
                        if data_type == "articles" and "data" in data and isinstance(data["data"], list):
                            articles = data["data"]
                            if articles and len(articles) > 0 and "id" in articles[0]:
                                print(f"🔍 从直接JSON匹配中提取到{len(articles)}篇文章")
                                return articles
                        elif data_type == "memos" and "data" in data and isinstance(data["data"], list):
                            memos = data["data"]
                            if memos and len(memos) > 0 and "name" in memos[0]:
                                print(f"🔍 从直接JSON匹配中提取到{len(memos)}个备忘录")
                                return memos
                except json.JSONDecodeError:
                    continue
            
            # 如果没有找到JSON，尝试从文本中提取信息
            print("🔍 尝试从文本中提取信息")
            lines = response.split('\n')
            extracted_data = []
            
            # 检查是否有错误信息
            if "错误:" in response or "error" in response.lower() or "All connection attempts failed" in response:
                print(f"⚠️ 检测到错误信息，无法提取{data_type}数据")
                return []
            
            for line in lines:
                line = line.strip()
                if data_type == "memos" and ("name" in line.lower() or "memo" in line.lower()):
                    # 提取备忘录名称
                    if "name" in line.lower():
                        try:
                            # 尝试提取JSON格式的名称
                            if "{" in line and "}" in line:
                                json_part = line[line.find("{"):line.rfind("}")+1]
                                memo_data = json.loads(json_part)
                                if "name" in memo_data:
                                    extracted_data.append(memo_data)
                        except:
                            pass
                elif data_type == "articles" and ("id" in line.lower() and "draft" in line.lower()):
                    # 提取文章ID
                    try:
                        if "{" in line and "}" in line:
                            json_part = line[line.find("{"):line.rfind("}")+1]
                            article_data = json.loads(json_part)
                            if "id" in article_data and article_data.get("status") == "draft":
                                extracted_data.append(article_data)
                    except:
                        pass
            
            print(f"🔍 最终提取到{len(extracted_data)}条{data_type}数据")
            return extracted_data
            
        except Exception as e:
            print(f"⚠️ 提取数据时出错: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    async def test_memos_read_only(self, batch_count: int = 1, rounds: int = 1):
        """测试Memos只读工作流：获取所有备忘录指定轮次"""
        self.print_separator(f"Memos 只读工作流测试 (批次: {batch_count}, 轮次: {rounds})")
        
        # 重置流量统计
        self.traffic_tracker.reset_stats()
        
        # 只读阶段：获取所有备忘录指定轮次次数
        print(f"📝 只读阶段: 获取所有备忘录{rounds}次 (执行{batch_count}批次)...")
        read_query = "获取所有备忘录"
        
        all_memos_data = []
        for batch in range(batch_count):
            print(f"\n🔄 第{batch+1}批次:")
            for i in range(rounds):
                print(f"  第{i+1}次读取...")
                
                # 调用LLM并记录流量
                response = await self._call_llm_with_tracking(read_query)
                
                # 提取备忘录数据
                memos_data = self.extract_data_from_response(response, "memos")
                if memos_data:
                    all_memos_data.extend(memos_data)
                    print(f"    提取到 {len(memos_data)} 个备忘录")
                else:
                    print(f"    未能提取备忘录数据")
        
        print(f"📊 只读阶段完成，总共提取到 {len(all_memos_data)} 个备忘录记录")
        
        # 获取流量统计
        traffic_stats = self.traffic_tracker.get_stats()
        
        result = {
            "success": len(all_memos_data) > 0,
            "data": all_memos_data,
            "count": len(all_memos_data),
            "traffic_stats": traffic_stats,
            "test_type": "read_only",
            "application": "memos",
            "batch_count": batch_count,
            "rounds": rounds
        }
        
        self.print_result("Memos 只读", result)
        return result
    
    async def test_memos_read_write(self, batch_count: int = 1, rounds: int = 1):
        """测试Memos读写工作流：更改指定备忘录的可见性为PUBLIC"""
        self.print_separator(f"Memos 读写工作流测试 (批次: {batch_count}, 轮次: {rounds})")
        
        # 重置流量统计
        self.traffic_tracker.reset_stats()
        
        # 读写阶段：更改指定备忘录的可见性为PUBLIC
        print(f"🔄 读写阶段: 更改指定备忘录可见性为PUBLIC (执行{batch_count}批次，每批次{rounds}轮)...")
        
        # 动态从配置文件加载指定的备忘录名称（每次调用都重新读取）
        test_memo_name = self.get_test_memo_name()
        target_memo_names = [
            test_memo_name,
        ]
        
        updated_count = 0
        failed_count = 0
        
        for batch in range(batch_count):
            print(f"\n🔄 第{batch+1}批次:")
            for round_num in range  (rounds):
                print(f"  第{round_num+1}轮:")
                for i, memo_name in enumerate(target_memo_names):
                    print(f"    第{i+1}次更新: {memo_name}")
                    
                    # 去除memos/前缀
                    clean_name = memo_name[6:] if memo_name.startswith("memos/") else memo_name
                    
                    write_query = f"更改name={clean_name}的备忘录可见性为PUBLIC"
                    
                    # 调用LLM并记录流量
                    response = await self._call_llm_with_tracking(write_query)
                    
                    # 检查响应是否包含成功信息
                    success = self.check_operation_success(response, "write")
                    
                    if success:
                        updated_count += 1
                        print(f"      ✅ {clean_name} 更新成功")
                    else:
                        failed_count += 1
                        print(f"      ❌ {clean_name} 更新失败")
                        print(f"          响应: {response}")
        
        print(f"\n📊 读写阶段完成:")
        print(f"  ✅ 成功: {updated_count} 个")
        print(f"  ❌ 失败: {failed_count} 个")
        print(f"  📝 总计: {len(target_memo_names) * rounds * batch_count} 个")
        
        # 获取流量统计
        traffic_stats = self.traffic_tracker.get_stats()
        
        result = {
            "success": updated_count > 0,
            "updated": updated_count,
            "failed": failed_count,
            "traffic_stats": traffic_stats,
            "test_type": "read_write",
            "application": "memos",
            "batch_count": batch_count,
            "rounds": rounds
        }
        
        self.print_result("Memos 读写", result)
        return result
    
    async def test_directus_read_only(self, batch_count: int = 1, rounds: int = 1):
        """测试Directus只读工作流：获取所有文章信息指定轮次"""
        self.print_separator(f"Directus 只读工作流测试 (批次: {batch_count}, 轮次: {rounds})")
        
        # 重置流量统计
        self.traffic_tracker.reset_stats()
        
        # 只读阶段：获取所有文章信息指定轮次次数
        print(f"📄 只读阶段: 获取所有文章信息{rounds}次 (执行{batch_count}批次)...")
        read_query = "获取所有状态为Draft的文章信息"
        
        all_articles_data = []
        for batch in range(batch_count):
            print(f"\n🔄 第{batch+1}批次:")
            for i in range(rounds):
                print(f"  第{i+1}次读取...")
                
                # 调用LLM并记录流量
                response = await self._call_llm_with_tracking(read_query)
                
                # 提取文章数据
                articles_data = self.extract_data_from_response(response, "articles")
                if articles_data:
                    all_articles_data.extend(articles_data)
                    print(f"    提取到 {len(articles_data)} 篇文章")
                else:
                    print(f"    未能提取文章数据")
        
        print(f"📊 只读阶段完成，总共提取到 {len(all_articles_data)} 篇文章记录")
        
        # 获取流量统计
        traffic_stats = self.traffic_tracker.get_stats()
        
        result = {
            "success": len(all_articles_data) > 0,
            "data": all_articles_data,
            "count": len(all_articles_data),
            "traffic_stats": traffic_stats,
            "test_type": "read_only",
            "application": "directus",
            "batch_count": batch_count,
            "rounds": rounds
        }
        
        self.print_result("Directus 只读", result)
        return result
    
    async def test_directus_read_write(self, batch_count: int = 1, rounds: int = 1):
        """测试Directus读写工作流：更改指定文章的作者"""
        self.print_separator(f"Directus 读写工作流测试 (批次: {batch_count}, 轮次: {rounds})")
        
        # 重置流量统计
        self.traffic_tracker.reset_stats()
        
        # 读写阶段：更改指定文章的作者
        print(f"🔄 读写阶段: 更改指定文章的作者为ID=1 (执行{batch_count}批次，每批次{rounds}轮)...")
        
        # 指定的文章ID
        target_article_ids = [1]
        
        updated_count = 0
        failed_count = 0
        
        for batch in range(batch_count):
            print(f"\n🔄 第{batch+1}批次:")
            for round_num in range(rounds):
                print(f"  第{round_num+1}轮:")
                for i, article_id in enumerate(target_article_ids):
                    print(f"    第{i+1}次更新: 文章ID {article_id}")
                    
                    write_query = f"更改id={article_id}的文章作者为ID=1的作者"
                    
                    # 调用LLM并记录流量
                    response = await self._call_llm_with_tracking(write_query)
                    
                    # 检查响应是否包含成功信息
                    success = self.check_operation_success(response, "write")
                    
                    if success:
                        updated_count += 1
                        print(f"      ✅ 文章ID {article_id} 更新成功")
                    else:
                        failed_count += 1
                        print(f"      ❌ 文章ID {article_id} 更新失败")
                        print(f"          响应: {response}")
        
        print(f"\n📊 读写阶段完成:")
        print(f"  ✅ 成功: {updated_count} 个")
        print(f"  ❌ 失败: {failed_count} 个")
        print(f"  📝 总计: {len(target_article_ids) * rounds * batch_count} 个")
        
        # 获取流量统计
        traffic_stats = self.traffic_tracker.get_stats()
        
        result = {
            "success": updated_count > 0,
            "updated": updated_count,
            "failed": failed_count,
            "traffic_stats": traffic_stats,
            "test_type": "read_write",
            "application": "directus",
            "batch_count": batch_count,
            "rounds": rounds
        }
        
        self.print_result("Directus 读写", result)
        return result
    
    async def test_minio_upload(self, batch_count: int = 1, rounds: int = 1):
        """测试MinIO上传工作流：上传文件"""
        self.print_separator(f"MinIO 上传工作流测试 (批次: {batch_count}, 轮次: {rounds})")
        
        # 重置流量统计
        self.traffic_tracker.reset_stats()
        
        upload_success_count = 0
        
        for batch in range(batch_count):
            print(f"\n🔄 第{batch+1}批次:")
            
            # 上传阶段：每轮次上传一个文件
            for round_num in range(rounds):
                print(f"  第{round_num+1}轮: 文件上传")
                upload_query = f'上传"hello_{batch+1}_{round_num+1}.txt"，内容为"Hello MinIO from MCP Server Test! Batch {batch+1} Round {round_num+1},"'
                
                # 调用LLM并记录流量
                upload_response = await self._call_llm_with_tracking(upload_query)
                
                # 检查上传是否成功
                upload_success = self.check_operation_success(upload_response, "write")
                
                if upload_success:
                    upload_success_count += 1
                    print(f"    ✅ 文件上传成功")
                else:
                    print(f"    ❌ 文件上传失败")
        
        print(f"\n📊 上传工作流完成:")
        print(f"  ✅ 成功: {upload_success_count}/{rounds * batch_count}")
        print(f"  📝 总计操作: {rounds * batch_count} 个")
        
        # 获取流量统计
        traffic_stats = self.traffic_tracker.get_stats()
        
        result = {
            "success": upload_success_count > 0,
            "upload_success": upload_success_count,
            "count": upload_success_count,
            "traffic_stats": traffic_stats,
            "test_type": "upload",
            "application": "minio",
            "batch_count": batch_count,
            "rounds": rounds
        }
        
        self.print_result("MinIO 上传", result)
        return result
    
    async def test_minio_download(self, batch_count: int = 1, rounds: int = 1):
        """测试MinIO下载工作流：下载文件"""
        self.print_separator(f"MinIO 下载工作流测试 (批次: {batch_count}, 轮次: {rounds})")
        
        # 重置流量统计
        self.traffic_tracker.reset_stats()
        
        download_success_count = 0
        all_file_contents = []
        
        for batch in range(batch_count):
            print(f"\n🔄 第{batch+1}批次:")
            
            # 下载阶段：每轮次下载一个文件
            for round_num in range(rounds):
                print(f"  第{round_num+1}轮: 文件下载")
                download_query = f'下载文件"hello_{batch+1}_{round_num+1}.txt"'
                
                # 调用LLM并记录流量
                download_response = await self._call_llm_with_tracking(download_query)
                
                # 检查下载是否成功
                download_success = self.check_operation_success(download_response, "read")
                
                # 尝试从响应中提取文件内容
                file_content = ""
                if f"Hello MinIO from MCP Server Test! Batch {batch+1} Round {round_num+1}" in download_response:
                    file_content = f"Hello MinIO from MCP Server Test! Batch {batch+1} Round {round_num+1}"
                
                # 尝试从工具执行结果中提取文件内容
                if not file_content:
                    minio_data = self.extract_data_from_response(download_response, "minio")
                    if minio_data and len(minio_data) > 0:
                        file_content = minio_data[0].get("content", "")
                
                if download_success:
                    download_success_count += 1
                    all_file_contents.append(file_content)
                    print(f"    ✅ 文件下载成功")
                else:
                    print(f"    ❌ 文件下载失败")
        
        print(f"\n📊 下载工作流完成:")
        print(f"  ✅ 成功: {download_success_count}/{rounds * batch_count}")
        print(f"  📝 总计操作: {rounds * batch_count} 个")
        
        # 获取流量统计
        traffic_stats = self.traffic_tracker.get_stats()
        
        result = {
            "success": download_success_count > 0,
            "data": all_file_contents,
            "download_success": download_success_count,
            "count": download_success_count,
            "traffic_stats": traffic_stats,
            "test_type": "download",
            "application": "minio",
            "batch_count": batch_count,
            "rounds": rounds
        }
        
        self.print_result("MinIO 下载", result)
        return result
    
    def print_application_menu(self):
        """打印应用选择菜单"""
        self.print_separator("重构的MCP工作流测试工具")
        print("请选择要测试的应用:")
        print("1. Memos")
        print("2. Directus")
        print("3. MinIO")
        print("4. 显示详细流量统计")
        print("0. 退出")
        print("-" * 60)
    
    def print_operation_menu(self, application: str):
        """打印操作类型选择菜单"""
        self.print_separator(f"{application} 操作选择")
        if application == "Memos":
            print("请选择操作类型:")
            print("1. 只读操作 (获取所有备忘录)")
            print("2. 读写操作 (更改备忘录可见性)")
        elif application == "Directus":
            print("请选择操作类型:")
            print("1. 只读操作 (获取所有文章)")
            print("2. 读写操作 (更改文章作者)")
        elif application == "MinIO":
            print("请选择操作类型:")
            print("1. 上传操作 (上传文件)")
            print("2. 下载操作 (下载文件)")
        print("0. 返回上级菜单")
        print("-" * 60)
    
    def print_summary(self):
        """打印测试总结"""
        self.print_separator("测试总结")
        
        total_tests = len(self.test_results)
        successful_tests = sum(1 for result in self.test_results.values() if result.get("success"))
        failed_tests = total_tests - successful_tests
        
        print(f"📊 测试统计:")
        print(f"  总测试数: {total_tests}")
        print(f"  成功: {successful_tests}")
        print(f"  失败: {failed_tests}")
        print(f"  成功率: {(successful_tests/total_tests*100):.1f}%" if total_tests > 0 else "  成功率: 0%")
        
        if failed_tests > 0:
            print(f"\n❌ 失败的测试:")
            for test_name, result in self.test_results.items():
                if not result.get("success"):
                    print(f"  - {test_name}: {result.get('error', '未知错误')}")
        
        # 显示总体流量统计
        print(f"\n📊 总体流量统计:")
        self.traffic_tracker.print_stats()
    
    async def run_application_test(self, application: str, operation: str, batch_count: int, rounds: int):
        """运行指定的应用测试"""
        if application == "Memos":
            if operation == "1":  # 只读
                await self.test_memos_read_only(batch_count, rounds)
            elif operation == "2":  # 读写
                await self.test_memos_read_write(batch_count, rounds)
        elif application == "Directus":
            if operation == "1":  # 只读
                await self.test_directus_read_only(batch_count, rounds)
            elif operation == "2":  # 读写
                await self.test_directus_read_write(batch_count, rounds)
        elif application == "MinIO":
            if operation == "1":  # 上传
                await self.test_minio_upload(batch_count, rounds)
            elif operation == "2":  # 下载
                await self.test_minio_download(batch_count, rounds)
    
    def _get_operation_name(self, application: str, operation: str) -> str:
        """获取操作名称"""
        if application == "Memos":
            return "只读" if operation == "1" else "读写"
        elif application == "Directus":
            return "只读" if operation == "1" else "读写"
        elif application == "MinIO":
            return "上传" if operation == "1" else "下载"
        return "未知"
    
    async def run_test(self, choice: str):
        """运行指定的测试 - 向后兼容方法"""
        if choice == "1":
            # 询问轮次和批次数量
            rounds = self._get_rounds_count("Memos 只读")
            batch_count = self._get_batch_count("Memos 只读")
            await self.test_memos_read_only(batch_count, rounds)
        elif choice == "2":
            # 询问轮次和批次数量
            rounds = self._get_rounds_count("Directus 只读")
            batch_count = self._get_batch_count("Directus 只读")
            await self.test_directus_read_only(batch_count, rounds)
        elif choice == "3":
            # 询问轮次和批次数量
            rounds = self._get_rounds_count("MinIO 上传")
            batch_count = self._get_batch_count("MinIO 上传")
            await self.test_minio_upload(batch_count, rounds)
        elif choice == "4":
            # 询问轮次和批次数量
            rounds = self._get_rounds_count("所有工作流")
            batch_count = self._get_batch_count("所有工作流")
            await self.test_memos_read_only(batch_count, rounds)
            await self.test_directus_read_only(batch_count, rounds)
            await self.test_minio_upload(batch_count, rounds)
        elif choice == "5":
            self.traffic_tracker.print_detailed_stats()
        else:
            print("❌ 无效的选择")
    
    def _get_batch_count(self, workflow_name: str) -> int:
        """获取用户输入的批次数量"""
        while True:
            try:
                batch_input = input(f"\n请输入{workflow_name}工作流的测试批次数量 (默认1): ").strip()
                if not batch_input:
                    return 1
                
                batch_count = int(batch_input)
                if batch_count <= 0:
                    print("❌ 批次数量必须大于0，请重新输入")
                    continue
                elif batch_count > 10:
                    confirm = input(f"⚠️ 批次数量较大({batch_count})，确认继续? (y/n): ").strip().lower()
                    if confirm not in ['y', 'yes', '是']:
                        continue
                
                return batch_count
            except ValueError:
                print("❌ 请输入有效的数字")
            except KeyboardInterrupt:
                print("\n👋 用户中断")
                return 1
    
    def _get_rounds_count(self, workflow_name: str) -> int:
        """获取用户输入的轮次数量，提供5/10/15/20四档选择"""
        while True:
            try:
                print(f"\n请选择{workflow_name}工作流的轮次数量:")
                print("1. 5轮")
                print("2. 10轮")
                print("3. 15轮")
                print("4. 20轮")
                
                rounds_input = input("请选择轮次数量 (1-4, 默认1): ").strip()
                if not rounds_input:
                    return 1
                
                rounds_choice = int(rounds_input)
                if rounds_choice == 1:
                    return 5
                elif rounds_choice == 2:
                    return 10
                elif rounds_choice == 3:
                    return 15
                elif rounds_choice == 4:
                    return 20
                else:
                    print("❌ 无效的选择，请输入1-4之间的数字")
                    continue
                    
            except ValueError:
                print("❌ 请输入有效的数字")
            except KeyboardInterrupt:
                print("\n👋 用户中断")
                return 1
    
    async def run(self, test_choice: str = None, batch_count: int = None):
        """运行测试工具"""
        try:
            print("🚀 正在初始化MCP客户端...")
            
            if not await self.client.initialize():
                print("❌ MCP客户端初始化失败")
                return
            
            print("✅ 初始化完成")
            
            if test_choice:
                # 直接运行指定的测试 - 保持向后兼容
                if batch_count is not None:
                    # 使用命令行指定的批次数量，默认使用5轮
                    default_rounds = 5
                    if test_choice == "1":
                        await self.test_memos_read_only(batch_count, default_rounds)
                    elif test_choice == "2":
                        await self.test_directus_read_only(batch_count, default_rounds)
                    elif test_choice == "3":
                        await self.test_minio_upload(batch_count, default_rounds)
                    elif test_choice == "4":
                        await self.test_memos_read_only(batch_count, default_rounds)
                        await self.test_directus_read_only(batch_count, default_rounds)
                        await self.test_minio_upload(batch_count, default_rounds)
                    elif test_choice == "5":
                        self.traffic_tracker.print_detailed_stats()
                else:
                    # 使用交互式批次选择
                    await self.run_test(test_choice)
                self.print_summary()
            else:
                # 新的交互式模式
                while True:
                    # 第一步：选择应用
                    self.print_application_menu()
                    app_choice = input("请选择应用 (0-4): ").strip()
                    
                    if app_choice == "0":
                        print("👋 再见!")
                        break
                    elif app_choice == "4":
                        self.traffic_tracker.print_detailed_stats()
                        continue
                    elif app_choice in ["1", "2", "3"]:
                        # 确定应用名称
                        application_map = {"1": "Memos", "2": "Directus", "3": "MinIO"}
                        application = application_map[app_choice]
                        
                        # 第二步：选择操作类型
                        while True:
                            self.print_operation_menu(application)
                            op_choice = input("请选择操作类型 (0-2): ").strip()
                            
                            if op_choice == "0":
                                break  # 返回应用选择
                            elif op_choice in ["1", "2"]:
                                # 第三步：选择轮次数量
                                rounds = self._get_rounds_count(f"{application} {self._get_operation_name(application, op_choice)}")
                                
                                # 第四步：选择批次数量
                                batch_count = self._get_batch_count(f"{application} {self._get_operation_name(application, op_choice)}")
                                
                                # 运行测试
                                await self.run_application_test(application, op_choice, batch_count, rounds)
                                self.print_summary()
                                
                                # 询问是否继续
                                continue_choice = input(f"\n是否继续测试{application}? (y/n): ").strip().lower()
                                if continue_choice not in ['y', 'yes', '是']:
                                    break
                            else:
                                print("❌ 无效的选择，请重新输入")
                    else:
                        print("❌ 无效的选择，请重新输入")
                    
                    print("\n" + "="*60)
        
        except KeyboardInterrupt:
            print("\n\n👋 用户中断，再见!")
        except Exception as e:
            print(f"\n❌ 程序运行出错: {e}")
            import traceback
            traceback.print_exc()
        finally:
            await self.client.shutdown()


def main():
    """主函数"""
    parser = argparse.ArgumentParser(description="重构的MCP工作流测试工具")
    parser.add_argument(
        "--test", 
        choices=["1", "2", "3", "4", "5"], 
        help="直接运行指定的测试: 1=Memos, 2=Directus, 3=MinIO, 4=All, 5=Stats"
    )
    parser.add_argument(
        "--config", 
        help="MCP客户端配置文件路径"
    )
    parser.add_argument(
        "--batch", 
        type=int, 
        default=1,
        help="测试批次数量 (默认1)"
    )
    
    args = parser.parse_args()
    
    # 创建重构的测试器
    tester = RefactoredMCPWorkflowTester(args.config)
    
    # 运行测试
    asyncio.run(tester.run(args.test, args.batch))


if __name__ == "__main__":
    main()
