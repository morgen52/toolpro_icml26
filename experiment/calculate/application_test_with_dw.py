"""
应用测试脚本 - application_test_with_dw
测试三种应用（Memos、Directus、MinIO）的工作流，记录详细的性能数据
"""

import asyncio
import json
import sys
import time
import os
import logging
import toml
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Any, Optional, Tuple
from core.path_utils import PathUtils

# 添加项目根目录到Python路径
project_root = PathUtils.get_project_root()
sys.path.insert(0, str(project_root))

# 添加experiment目录到Python路径
experiment_path = PathUtils.get_experiment_dir()
sys.path.insert(0, str(experiment_path))

# 导入agent模块
from agent import IntelligentAgent

# 导入全局开销统计器
from core.global_cost_tracker import get_global_cost_tracker, start_stage_tracking, end_stage_tracking, get_stage_stats, get_all_stats

# 导入invocation scheduler相关
from client.invocation_scheduler import InvocationScheduler

# 设置日志
logger = logging.getLogger(__name__)


class ApplicationTestWithDW:
    """应用测试类"""
    
    def __init__(self):
        """初始化测试类"""
        self.agent = None
        self.scheduler = None
        self.results_dir = PathUtils.get_experiment_dir() / "calculate" / "results"
        self.results_dir.mkdir(parents=True, exist_ok=True)
        self.debug_mode = False  # 添加debug模式标志
        self.route_selection = "dynamic_select"  # 添加路线选择策略标志
        self.save_all_data = False  # 添加保存全部数据标志
        
        # 测试配置（备忘录名称将在使用时动态获取）
        self.applications = {
            "1": {
                "name": "Memos",
                "read_only_queries": [
                    "获取所有备忘录列表5次"
                ],
                "read_write_queries": [
                    None  # 将在get_queries方法中动态生成
                ]
            },
            "2": {
                "name": "Directus",
                "read_only_queries": [
                    "获取所有文章信息5次"
                ],
                "read_write_queries": [
                    "更改article_ids为1的文章的作者为author_id:1，进行5次"
                ]
            },
            "3": {
                "name": "MinIO",
                "read_only_queries": [
                    "下载文件'hello.txt'5次"
                ],
                "read_write_queries": [
                    "上传文件'hello.txt'，内容为'Hello MinIO from MCP Server Test!'5次"
                ]
            }
        }
        
        self.workflows = {
            "1": "只读阶段",
            "2": "读写阶段"
        }
    
    def _load_mcp_server_config(self) -> Dict[str, Any]:
        """加载MCP Server配置文件"""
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
    
    async def initialize(self) -> bool:
        """初始化测试环境"""
        try:
            print("正在初始化测试环境...")
            
            # 初始化agent
            self.agent = IntelligentAgent()
            if not await self.agent.initialize():
                print("Agent初始化失败")
                return False
            
            # 初始化scheduler
            self.scheduler = InvocationScheduler()
            
            print("测试环境初始化成功")
            return True
            
        except Exception as e:
            print(f"初始化失败: {e}")
            return False
    
    def select_application(self) -> Optional[str]:
        """选择应用"""
        print("\n" + "=" * 60)
        print("请选择要测试的应用:")
        print("1. Memos")
        print("2. Directus") 
        print("3. MinIO")
        print("0. 退出")
        
        while True:
            choice = input("请输入选择 (0-3): ").strip()
            if choice == "0":
                return None
            elif choice in self.applications:
                app_name = self.applications[choice]["name"]
                print(f"已选择应用: {app_name}")
                return choice
            else:
                print("无效选择，请重新输入")
    
    def select_workflow(self) -> Optional[str]:
        """选择工作流"""
        print("\n" + "=" * 60)
        print("请选择测试工作流:")
        print("1. 只读阶段")
        print("2. 读写阶段")
        print("0. 返回")
        
        while True:
            choice = input("请输入选择 (0-2): ").strip()
            if choice == "0":
                return None
            elif choice in self.workflows:
                workflow_name = self.workflows[choice]
                print(f"已选择工作流: {workflow_name}")
                return choice
            else:
                print("无效选择，请重新输入")
    
    def select_debug_mode(self) -> bool:
        """选择是否开启debug模式"""
        print("\n" + "=" * 60)
        print("是否关闭debug相关功能?")
        print("1. 是 (force_read_mode=True)")
        print("2. 否 (force_read_mode=False)")
        
        while True:
            choice = input("请输入选择 (1-2): ").strip()
            if choice == "1":
                self.debug_mode = True
                print("已关闭debug模式")
                return True
            elif choice == "2":
                self.debug_mode = False
                print("已开启debug模式")
                return False
            else:
                print("无效选择，请重新输入")
    
    def select_route_selection(self) -> str:
        """选择路线选择策略"""
        print("\n" + "=" * 60)
        print("请选择路线选择策略:")
        print("1. 使用动态选择算法 (根据性能预测自动选择)")
        print("2. 强制选择Direct路线")
        print("3. 强制选择Wasm路线")
        
        while True:
            choice = input("请输入选择 (1-3): ").strip()
            if choice == "1":
                route_selection = "dynamic_select"
                print("已选择动态选择算法")
                return route_selection
            elif choice == "2":
                route_selection = "direct"
                print("已强制选择Direct路线")
                return route_selection
            elif choice == "3":
                route_selection = "wasm"
                print("已强制选择Wasm路线")
                return route_selection
            else:
                print("无效选择，请重新输入")
    
    def select_save_all_data(self) -> bool:
        """选择是否保存全部数据"""
        print("\n" + "=" * 60)
        print("是否保存全部数据?")
        print("1. 是 (保存所有阶段详细数据)")
        print("2. 否 (只保存汇总统计数据)")
        
        while True:
            choice = input("请输入选择 (1-2): ").strip()
            if choice == "1":
                self.save_all_data = True
                print("已选择保存全部数据")
                return True
            elif choice == "2":
                self.save_all_data = False
                print("已选择只保存汇总数据")
                return False
            else:
                print("无效选择，请重新输入")
    
    def select_test_rounds(self, workflow_name: str) -> int:
        """选择测试轮次，提供5/10/15/20四档选择"""
        print(f"\n请选择{workflow_name}的轮次数量:")
        print("1. 1轮")
        print("2. 10轮") 
        print("3. 15轮")
        print("4. 20轮")
        
        while True:
            try:
                rounds_input = input("请选择轮次数量 (1-4, 默认1): ").strip()
                if not rounds_input:
                    return 1
                
                rounds_choice = int(rounds_input)
                if rounds_choice == 1:
                    rounds = 1
                    print(f"已选择1轮测试")
                    return rounds
                elif rounds_choice == 2:
                    rounds = 10
                    print(f"已选择10轮测试")
                    return rounds
                elif rounds_choice == 3:
                    rounds = 15
                    print(f"已选择15轮测试")
                    return rounds
                elif rounds_choice == 4:
                    rounds = 20
                    print(f"已选择20轮测试")
                    return rounds
                else:
                    print("❌ 无效的选择，请输入1-4之间的数字")
                    continue
                    
            except ValueError:
                print("❌ 请输入有效的数字")
            except KeyboardInterrupt:
                print("\n👋 用户中断")
                return 1
    
    def select_test_batches(self, workflow_name: str) -> int:
        """选择测试批次数量"""
        print(f"\n请输入{workflow_name}的测试批次数量:")
        print("(例如：选择5批次意味着会执行5轮完整的测试)")
        
        while True:
            try:
                batch_input = input("批次数量 (1-20, 默认1): ").strip()
                if not batch_input:
                    return 1
                
                batch_count = int(batch_input)
                if batch_count <= 0:
                    print("❌ 批次数量必须大于0，请重新输入")
                    continue
                elif batch_count > 20:
                    print("❌ 批次数量不能超过20，请重新输入")
                    continue
                
                print(f"已选择{batch_count}个测试批次")
                return batch_count
            except ValueError:
                print("❌ 请输入有效的数字")
            except KeyboardInterrupt:
                print("\n👋 用户中断")
                return 1
    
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
    
    def get_queries(self, app_choice: str, workflow_choice: str, rounds: int = 1) -> List[str]:
        """获取测试查询列表，根据轮次数拼接查询"""
        app_config = self.applications[app_choice]
        base_queries = app_config["read_only_queries"] if workflow_choice == "1" else app_config["read_write_queries"]
        
        # 智能轮次拼接：替换各种轮次模式
        processed_queries = []
        for query in base_queries:
            # 如果查询为None，需要动态生成（用于Memos读写查询）
            if query is None and app_choice == "1" and workflow_choice == "2":
                # 动态获取备忘录名称并生成查询
                test_memo_name = self.get_test_memo_name()
                query = f"修改名称为'{test_memo_name}'的备忘录状态为公开5次"
            
            if query:
                # 替换 "X次" 模式（包括5次、15次等）
                import re
                processed_query = re.sub(r'(\d+)次', f'{rounds}次', query)
                processed_queries.append(processed_query)
        
        return processed_queries
    
    async def collect_performance_data(self, round_num: int, scheduler_response: Dict[str, Any] = None) -> Dict[str, Any]:
        """收集性能数据"""
        try:
            # 获取全局统计数据
            all_stats = get_all_stats()
            
            # 获取stages数据
            stages_data = all_stats.get("stages", {})
            
            # 如果有scheduler响应，优先使用其中的统计数据
            if scheduler_response and "stats_diff" in scheduler_response:
                stats_diff = scheduler_response["stats_diff"]
                logger.info(f"使用scheduler返回的统计数据: {stats_diff}")
                
                # 使用scheduler返回的统计数据
                performance_data = {
                    "round": round_num,
                    "timestamp": datetime.now().isoformat(),
                    "agent_llm": {
                        "duration": stages_data.get("agent_llm", {}).get("total_duration", 0.0),
                        "request_bytes": stages_data.get("agent_llm", {}).get("total_request_bytes", 0),
                        "response_bytes": stages_data.get("agent_llm", {}).get("total_response_bytes", 0),
                        "total_bytes": stages_data.get("agent_llm", {}).get("total_bytes", 0),
                        "count": stages_data.get("agent_llm", {}).get("count", 0)
                    },
                    "invocation_scheduler_llm": {
                        "duration": stats_diff.get("invocation_scheduler_llm", {}).get("duration_diff", 0.0),
                        "request_bytes": stats_diff.get("invocation_scheduler_llm", {}).get("request_bytes_diff", 0),
                        "response_bytes": stats_diff.get("invocation_scheduler_llm", {}).get("response_bytes_diff", 0),
                        "total_bytes": stats_diff.get("invocation_scheduler_llm", {}).get("total_bytes_diff", 0),
                        "count": stats_diff.get("invocation_scheduler_llm", {}).get("count_diff", 0)
                    },
                    "invocation_scheduler_direct_server": {
                        "duration": stats_diff.get("invocation_scheduler_direct_server", {}).get("duration_diff", 0.0),
                        "request_bytes": stats_diff.get("invocation_scheduler_direct_server", {}).get("request_bytes_diff", 0),
                        "response_bytes": stats_diff.get("invocation_scheduler_direct_server", {}).get("response_bytes_diff", 0),
                        "total_bytes": stats_diff.get("invocation_scheduler_direct_server", {}).get("total_bytes_diff", 0),
                        "count": stats_diff.get("invocation_scheduler_direct_server", {}).get("count_diff", 0)
                    },
                    "invocation_scheduler_wasm_server": {
                        "duration": stats_diff.get("invocation_scheduler_wasm_server", {}).get("duration_diff", 0.0),
                        "request_bytes": stats_diff.get("invocation_scheduler_wasm_server", {}).get("request_bytes_diff", 0),
                        "response_bytes": stats_diff.get("invocation_scheduler_wasm_server", {}).get("response_bytes_diff", 0),
                        "total_bytes": stats_diff.get("invocation_scheduler_wasm_server", {}).get("total_bytes_diff", 0),
                        "count": stats_diff.get("invocation_scheduler_wasm_server", {}).get("count_diff", 0)
                    },
                    "wasm_compile": {
                        "duration": stats_diff.get("wasm_compile", {}).get("duration_diff", 0.0),
                        "request_bytes": stats_diff.get("wasm_compile", {}).get("request_bytes_diff", 0),
                        "response_bytes": stats_diff.get("wasm_compile", {}).get("response_bytes_diff", 0),
                        "total_bytes": stats_diff.get("wasm_compile", {}).get("total_bytes_diff", 0),
                        "count": stats_diff.get("wasm_compile", {}).get("count_diff", 0)
                    },
                    "wasm_api": {
                        "duration": stats_diff.get("wasm_api", {}).get("duration_diff", 0.0),
                        "request_bytes": stats_diff.get("wasm_api", {}).get("request_bytes_diff", 0),
                        "response_bytes": stats_diff.get("wasm_api", {}).get("response_bytes_diff", 0),
                        "total_bytes": stats_diff.get("wasm_api", {}).get("total_bytes_diff", 0),
                        "count": stats_diff.get("wasm_api", {}).get("count_diff", 0)
                    },
                    "scheduler_summary": stats_diff.get("summary", {}),  # 添加scheduler汇总数据
                    "wasm_compile_stats": scheduler_response.get("wasm_compile_stats", {}),  # 添加Wasm编译阶段统计数据
                    "wasm_api_stats": scheduler_response.get("wasm_api_stats", {}),  # 添加Wasm API阶段统计数据
                    "commontime": {
                        "total": stats_diff.get("summary", {}).get("commontime", 0.0),
                        "average": stats_diff.get("summary", {}).get("commontime", 0.0)  # 单次测试的平均值就是总延迟
                    }
                }
            else:
                # 回退到使用全局统计数据
                logger.warning("未获取到scheduler统计数据，使用全局统计数据")
                performance_data = {
                    "round": round_num,
                    "timestamp": datetime.now().isoformat(),
                    "agent_llm": {
                        "duration": stages_data.get("agent_llm", {}).get("total_duration", 0.0),
                        "request_bytes": stages_data.get("agent_llm", {}).get("total_request_bytes", 0),
                        "response_bytes": stages_data.get("agent_llm", {}).get("total_response_bytes", 0),
                        "total_bytes": stages_data.get("agent_llm", {}).get("total_bytes", 0),
                        "count": stages_data.get("agent_llm", {}).get("count", 0)
                    },
                    "invocation_scheduler_llm": {
                        "duration": stages_data.get("invocation_scheduler_llm", {}).get("total_duration", 0.0),
                        "request_bytes": stages_data.get("invocation_scheduler_llm", {}).get("total_request_bytes", 0),
                        "response_bytes": stages_data.get("invocation_scheduler_llm", {}).get("total_response_bytes", 0),
                        "total_bytes": stages_data.get("invocation_scheduler_llm", {}).get("total_bytes", 0),
                        "count": stages_data.get("invocation_scheduler_llm", {}).get("count", 0)
                    },
                    "invocation_scheduler_direct_server": {
                        "duration": stages_data.get("invocation_scheduler_direct_server", {}).get("total_duration", 0.0),
                        "request_bytes": stages_data.get("invocation_scheduler_direct_server", {}).get("total_request_bytes", 0),
                        "response_bytes": stages_data.get("invocation_scheduler_direct_server", {}).get("total_response_bytes", 0),
                        "total_bytes": stages_data.get("invocation_scheduler_direct_server", {}).get("total_bytes", 0),
                        "count": stages_data.get("invocation_scheduler_direct_server", {}).get("count", 0)
                    },
                    "invocation_scheduler_wasm_server": {
                        "duration": stages_data.get("invocation_scheduler_wasm_server", {}).get("total_duration", 0.0),
                        "request_bytes": stages_data.get("invocation_scheduler_wasm_server", {}).get("total_request_bytes", 0),
                        "response_bytes": stages_data.get("invocation_scheduler_wasm_server", {}).get("total_response_bytes", 0),
                        "total_bytes": stages_data.get("invocation_scheduler_wasm_server", {}).get("total_bytes", 0),
                        "count": stages_data.get("invocation_scheduler_wasm_server", {}).get("count", 0)
                    },
                    "wasm_compile": {
                        "duration": stages_data.get("wasm_compile", {}).get("total_duration", 0.0),
                        "request_bytes": stages_data.get("wasm_compile", {}).get("total_request_bytes", 0),
                        "response_bytes": stages_data.get("wasm_compile", {}).get("total_response_bytes", 0),
                        "total_bytes": stages_data.get("wasm_compile", {}).get("total_bytes", 0),
                        "count": stages_data.get("wasm_compile", {}).get("count", 0)
                    },
                    "wasm_api": {
                        "duration": stages_data.get("wasm_api", {}).get("total_duration", 0.0),
                        "request_bytes": stages_data.get("wasm_api", {}).get("total_request_bytes", 0),
                        "response_bytes": stages_data.get("wasm_api", {}).get("total_response_bytes", 0),
                        "total_bytes": stages_data.get("wasm_api", {}).get("total_bytes", 0),
                        "count": stages_data.get("wasm_api", {}).get("count", 0)
                    },
                    "scheduler_summary": {},  # 回退情况下没有scheduler汇总数据
                    "wasm_compile_stats": {},  # 回退情况下没有Wasm编译阶段统计数据
                    "wasm_api_stats": {},  # 回退情况下没有Wasm API阶段统计数据
                    "commontime": {
                        "total": 0.0,
                        "average": 0.0
                    }  # 回退情况下没有端到端延迟数据
                }
            
            return performance_data
            
        except Exception as e:
            print(f"收集性能数据失败: {e}")
            return {}
    
    def calculate_statistics(self, all_rounds_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """计算统计数据"""
        if not all_rounds_data:
            return {}
        
        # 计算各阶段的总和
        total_traffic = 0
        total_llm_traffic = 0
        total_communication_traffic = 0
        total_time = 0
        total_llm_time = 0
        total_communication_time = 0
        successful_rounds = 0
        total_commontime = 0.0
        
        for round_data in all_rounds_data:
            # 成功率统计
            if round_data.get("success", False):
                successful_rounds += 1
            
            # 优先使用scheduler_summary中的数据，如果没有则使用各阶段数据
            scheduler_summary = round_data.get("scheduler_summary", {})
            if scheduler_summary:
                # 使用scheduler汇总数据
                agent_llm_bytes = round_data.get("agent_llm", {}).get("total_bytes", 0)
                scheduler_total_bytes = scheduler_summary.get("total_bytes", 0)
                scheduler_llm_bytes = scheduler_summary.get("total_llm_bytes", 0)
                scheduler_communication_bytes = scheduler_summary.get("total_communication_bytes", 0)
                
                scheduler_total_time = scheduler_summary.get("total_time", 0.0)
                scheduler_llm_time = scheduler_summary.get("total_llm_time", 0.0)
                scheduler_communication_time = scheduler_summary.get("total_communication_time", 0.0)
                
                total_traffic += agent_llm_bytes + scheduler_total_bytes
                total_llm_traffic += agent_llm_bytes + scheduler_llm_bytes
                total_communication_traffic += scheduler_communication_bytes
                
                total_time += round_data.get("agent_llm", {}).get("duration", 0.0) + scheduler_total_time
                total_llm_time += round_data.get("agent_llm", {}).get("duration", 0.0) + scheduler_llm_time
                total_communication_time += scheduler_communication_time
                
                # 累加commontime
                commontime_data = round_data.get("commontime", {})
                if isinstance(commontime_data, dict):
                    total_commontime += commontime_data.get("total", 0.0)
                else:
                    total_commontime += commontime_data if isinstance(commontime_data, (int, float)) else 0.0
            else:
                # 回退到使用各阶段数据
                agent_llm_bytes = round_data.get("agent_llm", {}).get("total_bytes", 0)
                scheduler_llm_bytes = round_data.get("invocation_scheduler_llm", {}).get("total_bytes", 0)
                direct_bytes = round_data.get("invocation_scheduler_direct_server", {}).get("total_bytes", 0)
                wasm_bytes = round_data.get("invocation_scheduler_wasm_server", {}).get("total_bytes", 0)
                
                total_traffic += agent_llm_bytes + scheduler_llm_bytes + direct_bytes + wasm_bytes
                total_llm_traffic += agent_llm_bytes + scheduler_llm_bytes
                total_communication_traffic += direct_bytes + wasm_bytes
                
                # 总时间统计
                agent_llm_time = round_data.get("agent_llm", {}).get("duration", 0.0)
                scheduler_llm_time = round_data.get("invocation_scheduler_llm", {}).get("duration", 0.0)
                direct_time = round_data.get("invocation_scheduler_direct_server", {}).get("duration", 0.0)
                wasm_time = round_data.get("invocation_scheduler_wasm_server", {}).get("duration", 0.0)
                
                total_time += agent_llm_time + scheduler_llm_time + direct_time + wasm_time
                total_llm_time += agent_llm_time + scheduler_llm_time
                total_communication_time += direct_time + wasm_time
                
                # 累加commontime（回退情况下为0）
                commontime_data = round_data.get("commontime", {})
                if isinstance(commontime_data, dict):
                    total_commontime += commontime_data.get("total", 0.0)
                else:
                    total_commontime += commontime_data if isinstance(commontime_data, (int, float)) else 0.0
        
        # 计算平均值
        rounds_count = len(all_rounds_data)
        success_rate = (successful_rounds / rounds_count * 100) if rounds_count > 0 else 0
        
        statistics = {
            "summary": {
                "total_rounds": rounds_count,
                "successful_rounds": successful_rounds,
                "success_rate": success_rate,
                "total_traffic": total_traffic,
                "total_llm_traffic": total_llm_traffic,
                "total_communication_traffic": total_communication_traffic,
                "avg_total_traffic": total_traffic / rounds_count if rounds_count > 0 else 0,
                "avg_llm_traffic": total_llm_traffic / rounds_count if rounds_count > 0 else 0,
                "avg_communication_traffic": total_communication_traffic / rounds_count if rounds_count > 0 else 0,
                "total_time": total_time,
                "total_llm_time": total_llm_time,
                "total_communication_time": total_communication_time,
                "avg_total_time": total_time / rounds_count if rounds_count > 0 else 0,
                "avg_llm_time": total_llm_time / rounds_count if rounds_count > 0 else 0,
                "avg_communication_time": total_communication_time / rounds_count if rounds_count > 0 else 0,
                "commontime": {
                    "total": total_commontime,
                    "average": total_commontime / rounds_count if rounds_count > 0 else 0
                }
            },
            "rounds_data": all_rounds_data
        }
        
        return statistics
    
    async def run_test_round(self, query: str, round_num: int) -> Dict[str, Any]:
        """运行单轮测试"""
        print(f"\n--- 第 {round_num} 轮测试 ---")
        print(f"查询: {query}")
        if self.debug_mode:
            print("Debug模式: force_read_mode=True")
        print(f"路线选择策略: {self.route_selection}")
        
        # 重置全局统计器
        get_global_cost_tracker().reset()
        
        # 记录开始时间
        start_time = time.time()
        
        try:
            # 处理用户查询，传递debug参数和路线选择策略
            result = await self.agent.process_user_query(query, debug_mode=self.debug_mode, route_selection=self.route_selection)
            
            # 记录结束时间
            end_time = time.time()
            execution_time = end_time - start_time
            
            # 收集性能数据，传递scheduler响应
            scheduler_response = result.get("scheduler_response")
            performance_data = await self.collect_performance_data(round_num, scheduler_response)
            performance_data["query"] = query
            performance_data["execution_time"] = execution_time
            performance_data["success"] = result.get("success", False)
            performance_data["result"] = result
            performance_data["debug_mode"] = self.debug_mode
            performance_data["route_selection"] = self.route_selection
            performance_data["save_all_data"] = self.save_all_data
            
            if result.get("success"):
                print(f"✓ 第 {round_num} 轮测试成功完成")
            else:
                print(f"✗ 第 {round_num} 轮测试失败: {result.get('error', '未知错误')}")
            
            return performance_data
            
        except Exception as e:
            print(f"✗ 第 {round_num} 轮测试异常: {e}")
            return {
                "round": round_num,
                "query": query,
                "success": False,
                "error": str(e),
                "execution_time": time.time() - start_time,
                "timestamp": datetime.now().isoformat(),
                "debug_mode": self.debug_mode,
                "route_selection": self.route_selection
            }
    
    async def run_application_test(self, app_choice: str, workflow_choice: str, test_rounds: int = 1, request_rounds: int = 5) -> Dict[str, Any]:
        """运行应用测试"""
        app_name = self.applications[app_choice]["name"]
        workflow_name = self.workflows[workflow_choice]
        queries = self.get_queries(app_choice, workflow_choice, request_rounds)
        
        print(f"\n开始测试: {app_name} - {workflow_name}")
        print(f"测试批次: {test_rounds}")
        print(f"每批次请求次数: {request_rounds}")
        print(f"每批次查询数量: {len(queries)}")
        
        # 存储所有轮次的数据
        all_rounds_data = []
        
        # 执行多批次测试
        for batch_num in range(1, test_rounds + 1):
            print(f"\n{'='*60}")
            print(f"开始第 {batch_num}/{test_rounds} 批次测试")
            print(f"{'='*60}")
            
            # 执行每批次中的每个查询
            batch_data = []
            for query_index, query in enumerate(queries, 1):
                print(f"\n--- 第 {batch_num} 批次，查询 {query_index}/{len(queries)} ---")
                print(f"查询: {query}")
                if self.debug_mode:
                    print("Debug模式: force_read_mode=True")
                print(f"路线选择策略: {self.route_selection}")
                
                # 重置全局统计器
                get_global_cost_tracker().reset()
                
                # 记录开始时间
                start_time = time.time()
                
                try:
                    # 处理用户查询，传递debug参数和路线选择策略
                    result = await self.agent.process_user_query(query, debug_mode=self.debug_mode, route_selection=self.route_selection)
                    
                    # 记录结束时间
                    end_time = time.time()
                    execution_time = end_time - start_time
                    
                    # 收集性能数据，传递scheduler响应
                    scheduler_response = result.get("scheduler_response")
                    performance_data = await self.collect_performance_data(batch_num, scheduler_response)
                    performance_data["query"] = query
                    performance_data["execution_time"] = execution_time
                    performance_data["success"] = result.get("success", False)
                    performance_data["result"] = result
                    performance_data["debug_mode"] = self.debug_mode
                    performance_data["route_selection"] = self.route_selection
                    performance_data["save_all_data"] = self.save_all_data
                    performance_data["query_index"] = query_index
                    
                    if result.get("success"):
                        print(f"✓ 第 {batch_num} 批次，查询 {query_index} 成功完成")
                    else:
                        print(f"✗ 第 {batch_num} 批次，查询 {query_index} 失败: {result.get('error', '未知错误')}")
                    
                    batch_data.append(performance_data)
                    
                except Exception as e:
                    print(f"✗ 第 {batch_num} 批次，查询 {query_index} 异常: {e}")
                    error_data = {
                        "round": batch_num,
                        "query": query,
                        "success": False,
                        "error": str(e),
                        "execution_time": time.time() - start_time,
                        "timestamp": datetime.now().isoformat(),
                        "debug_mode": self.debug_mode,
                        "route_selection": self.route_selection,
                        "save_all_data": self.save_all_data,
                        "query_index": query_index
                    }
                    batch_data.append(error_data)
            
            # 将本批次数据添加到总数据中
            all_rounds_data.extend(batch_data)
            
            # 批次间暂停（除了最后一批次）
            if batch_num < test_rounds:
                print(f"\n第 {batch_num} 批次完成，等待2秒后开始下一批次...")
                await asyncio.sleep(2)
        
        # 计算统计数据
        statistics = self.calculate_statistics(all_rounds_data)
        
        # 保存结果
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{app_name}_{workflow_name}_{test_rounds}批次_{request_rounds}次请求_{timestamp}.json"
        filepath = self.results_dir / filename
        
        # 分离响应结果和统计数据
        response_results = []
        detailed_statistics = []
        
        for round_data in all_rounds_data:
            # 响应结果
            response_results.append({
                "round": round_data.get("round"),
                "query": round_data.get("query"),
                "success": round_data.get("success"),
                "error": round_data.get("error"),
                "execution_time": round_data.get("execution_time"),
                "debug_mode": round_data.get("debug_mode"),
                "route_selection": round_data.get("route_selection"),
                "query_index": round_data.get("query_index")
            })
            
            # 详细统计数据
            detailed_statistics.append({
                "round": round_data.get("round"),
                "query_index": round_data.get("query_index"),
                "agent_llm": round_data.get("agent_llm", {}),
                "invocation_scheduler_llm": round_data.get("invocation_scheduler_llm", {}),
                "invocation_scheduler_direct_server": round_data.get("invocation_scheduler_direct_server", {}),
                "invocation_scheduler_wasm_server": round_data.get("invocation_scheduler_wasm_server", {}),
                "wasm_compile": round_data.get("wasm_compile", {}),
                "wasm_api": round_data.get("wasm_api", {}),
                "scheduler_summary": round_data.get("scheduler_summary", {})
            })
        
        test_result = {
            "application": app_name,
            "workflow": workflow_name,
            "test_rounds": test_rounds,
            "request_rounds": request_rounds,  # 添加请求轮次信息
            "debug_mode": self.debug_mode,
            "route_selection": self.route_selection,
            "save_all_data": self.save_all_data,
            "timestamp": timestamp,
            "response_results": response_results,  # 响应结果单独保存
            "detailed_statistics": detailed_statistics,  # 详细统计数据
            "summary_statistics": statistics.get("summary", {})  # 汇总统计数据
        }
        
        # 如果选择保存全部数据，添加所有阶段的详细数据
        if self.save_all_data:
            test_result["all_stage_data"] = []
            for round_data in all_rounds_data:
                stage_data = {
                    "round": round_data.get("round"),
                    "query_index": round_data.get("query_index"),
                    "query": round_data.get("query"),
                    "success": round_data.get("success"),
                    "execution_time": round_data.get("execution_time"),
                    "timestamp": round_data.get("timestamp"),
                    "agent_llm": round_data.get("agent_llm", {}),
                    "invocation_scheduler_llm": round_data.get("invocation_scheduler_llm", {}),
                    "invocation_scheduler_direct_server": round_data.get("invocation_scheduler_direct_server", {}),
                    "invocation_scheduler_wasm_server": round_data.get("invocation_scheduler_wasm_server", {}),
                    "wasm_compile": round_data.get("wasm_compile", {}),
                    "wasm_api": round_data.get("wasm_api", {}),
                    "scheduler_summary": round_data.get("scheduler_summary", {}),
                    "wasm_compile_stats": round_data.get("wasm_compile_stats", {}),
                    "wasm_api_stats": round_data.get("wasm_api_stats", {}),
                    "commontime": round_data.get("commontime", 0.0)
                }
                test_result["all_stage_data"].append(stage_data)
        
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(test_result, f, ensure_ascii=False, indent=2)
        
        print(f"\n测试完成! 结果已保存到: {filepath}")
        
        # 显示统计摘要
        self.display_statistics_summary(statistics.get("summary", {}), request_rounds, test_rounds)
        
        return test_result
    
    def display_statistics_summary(self, summary: Dict[str, Any], request_rounds: int = 5, test_batches: int = 1):
        """显示统计摘要"""
        print("\n" + "=" * 60)
        print("测试统计摘要:")
        print("=" * 60)
        print(f"测试批次: {test_batches}")
        print(f"每批次请求次数: {request_rounds}")
        print(f"总查询数: {summary.get('total_rounds', 0)}")
        print(f"成功查询数量: {summary.get('successful_rounds', 0)}")
        print(f"成功率: {summary.get('success_rate', 0):.1f}%")
        print(f"总流量: {summary.get('total_traffic', 0):,} bytes")
        print(f"  - LLM流量: {summary.get('total_llm_traffic', 0):,} bytes")
        print(f"  - 通讯流量: {summary.get('total_communication_traffic', 0):,} bytes")
        print(f"平均流量: {summary.get('avg_total_traffic', 0):,.0f} bytes/查询")
        print(f"  - 平均LLM流量: {summary.get('avg_llm_traffic', 0):,.0f} bytes/查询")
        print(f"  - 平均通讯流量: {summary.get('avg_communication_traffic', 0):,.0f} bytes/查询")
        print(f"总时间: {summary.get('total_time', 0):.3f} 秒")
        print(f"  - LLM时间: {summary.get('total_llm_time', 0):.3f} 秒")
        print(f"  - 通讯时间: {summary.get('total_communication_time', 0):.3f} 秒")
        print(f"平均时间: {summary.get('avg_total_time', 0):.3f} 秒/查询")
        print(f"  - 平均LLM时间: {summary.get('avg_llm_time', 0):.3f} 秒/查询")
        print(f"  - 平均通讯时间: {summary.get('avg_communication_time', 0):.3f} 秒/查询")
        
        # 显示端到端延迟统计
        commontime_data = summary.get('commontime', {})
        if isinstance(commontime_data, dict):
            print(f"端到端延迟:")
            print(f"  - 总延迟: {commontime_data.get('total', 0):.3f} 秒")
            print(f"  - 平均延迟: {commontime_data.get('average', 0):.3f} 秒/查询")
        else:
            print(f"端到端延迟: {commontime_data:.3f} 秒")
        
        print("=" * 60)
    
    async def run(self):
        """运行测试主循环"""
        try:
            # 初始化
            if not await self.initialize():
                return
            
            while True:
                # 选择应用
                app_choice = self.select_application()
                if app_choice is None:
                    break
                
                # 选择工作流
                workflow_choice = self.select_workflow()
                if workflow_choice is None:
                    continue
                
                # 选择debug模式
                self.select_debug_mode()
                
                # 选择路线选择策略
                self.route_selection = self.select_route_selection()
                
                # 选择是否保存全部数据
                self.select_save_all_data()
                
                # 选择请求轮次（5/15/25）
                request_rounds = self.select_test_rounds(self.workflows[workflow_choice])
                
                # 选择测试批次
                test_batches = self.select_test_batches(self.workflows[workflow_choice])
                
                # 运行测试
                await self.run_application_test(app_choice, workflow_choice, test_batches, request_rounds)
                
                # 询问是否继续
                print("\n" + "-" * 60)
                continue_choice = input("是否继续测试其他应用? (y/n): ").strip().lower()
                if continue_choice not in ['y', 'yes']:
                    break
        
        except KeyboardInterrupt:
            print("\n用户中断测试")
        except Exception as e:
            print(f"测试过程中发生错误: {e}")
        finally:
            # 清理资源
            if self.agent:
                await self.agent.shutdown()
            print("测试环境已清理")


async def main():
    """主函数"""
    print("=" * 60)
    print("ToolPro 应用测试脚本")
    print("=" * 60)
    
    tester = ApplicationTestWithDW()
    await tester.run()


if __name__ == "__main__":
    asyncio.run(main())
