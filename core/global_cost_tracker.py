"""
全局开销统计器
用于统计各个阶段的流量和时间开销
"""

import time
import json
import logging
from typing import Dict, Any, Optional, List
from dataclasses import dataclass, asdict
from datetime import datetime
import threading

logger = logging.getLogger(__name__)

@dataclass
class StageCostData:
    """阶段开销数据结构"""
    stage_name: str
    start_time: float
    end_time: float
    duration: float
    request_bytes: int
    response_bytes: int
    total_bytes: int
    count: int
    timestamp: str

class GlobalCostTracker:
    """全局开销统计器"""
    
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        """单例模式"""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super(GlobalCostTracker, cls).__new__(cls)
        return cls._instance
    
    def __init__(self):
        """初始化统计器"""
        if not hasattr(self, '_initialized'):
            self._initialized = True
            self.reset()
    
    def reset(self):
        """重置统计器（在每次启动时调用）"""
        self.stage_stats: Dict[str, Dict[str, Any]] = {
            "agent_llm": {
                "total_duration": 0.0,
                "total_request_bytes": 0,
                "total_response_bytes": 0,
                "total_bytes": 0,
                "count": 0,
                "avg_duration": 0.0,
                "avg_bytes": 0.0,
                "records": []
            },
            "invocation_scheduler_llm": {
                "total_duration": 0.0,
                "total_request_bytes": 0,
                "total_response_bytes": 0,
                "total_bytes": 0,
                "count": 0,
                "avg_duration": 0.0,
                "avg_bytes": 0.0,
                "records": []
            },
            "invocation_scheduler_direct_server": {
                "total_duration": 0.0,
                "total_request_bytes": 0,
                "total_response_bytes": 0,
                "total_bytes": 0,
                "count": 0,
                "avg_duration": 0.0,
                "avg_bytes": 0.0,
                "records": []
            },
            "invocation_scheduler_wasm_server": {
                "total_duration": 0.0,
                "total_request_bytes": 0,
                "total_response_bytes": 0,
                "total_bytes": 0,
                "count": 0,
                "avg_duration": 0.0,
                "avg_bytes": 0.0,
                "records": []
            },
            "wasm_compile": {
                "total_duration": 0.0,
                "total_request_bytes": 0,
                "total_response_bytes": 0,
                "total_bytes": 0,
                "count": 0,
                "avg_duration": 0.0,
                "avg_bytes": 0.0,
                "records": []
            },
            "wasm_api": {
                "total_duration": 0.0,
                "total_request_bytes": 0,
                "total_response_bytes": 0,
                "total_bytes": 0,
                "count": 0,
                "avg_duration": 0.0,
                "avg_bytes": 0.0,
                "records": []
            }
        }
        self.start_time = time.time()
        logger.info("全局开销统计器已重置")
    
    def start_stage_tracking(self, stage_name: str) -> float:
        """开始阶段跟踪，返回开始时间戳"""
        start_time = time.time()
        logger.debug(f"开始跟踪阶段: {stage_name}")
        return start_time
    
    def end_stage_tracking(self, stage_name: str, start_time: float, 
                          request_bytes: int = 0, response_bytes: int = 0, count_increment: int = None) -> StageCostData:
        """结束阶段跟踪，记录统计数据"""
        end_time = time.time()
        duration = end_time - start_time
        total_bytes = request_bytes + response_bytes
        
        # 确定计数增量
        if count_increment is None:
            if stage_name == "invocation_scheduler_wasm_server":
                count_increment = 2
            elif stage_name == "invocation_scheduler_direct_server":
                # direct_server的计数由调用方传入实际的MCP工具调用次数
                count_increment = 1  # 默认值，实际应该由调用方传入
            else:
                count_increment = 1
        
        # 创建阶段开销数据
        cost_data = StageCostData(
            stage_name=stage_name,
            start_time=start_time,
            end_time=end_time,
            duration=duration,
            request_bytes=request_bytes,
            response_bytes=response_bytes,
            total_bytes=total_bytes,
            count=count_increment,
            timestamp=datetime.now().isoformat()
        )
        
        # 更新统计数据
        self._update_stage_stats(stage_name, cost_data)
        
        logger.info(f"阶段 {stage_name} 完成: 耗时 {duration:.3f}s, 流量 {total_bytes} bytes, 计数 +{count_increment}")
        
        return cost_data
    
    def _update_stage_stats(self, stage_name: str, cost_data: StageCostData):
        """更新阶段统计数据"""
        if stage_name not in self.stage_stats:
            logger.warning(f"未知的阶段名称: {stage_name}")
            return
        
        stats = self.stage_stats[stage_name]
        
        # 更新累计数据
        stats["total_duration"] += cost_data.duration
        stats["total_request_bytes"] += cost_data.request_bytes
        stats["total_response_bytes"] += cost_data.response_bytes
        stats["total_bytes"] += cost_data.total_bytes
        stats["count"] += cost_data.count
        
        # 计算平均值
        if stats["count"] > 0:
            stats["avg_duration"] = stats["total_duration"] / stats["count"]
            stats["avg_bytes"] = stats["total_bytes"] / stats["count"]
        
        # 添加记录
        stats["records"].append(asdict(cost_data))
        
        # 限制记录数量，只保留最近100条
        if len(stats["records"]) > 100:
            stats["records"] = stats["records"][-100:]
    
    def get_stage_stats(self, stage_name: str) -> Optional[Dict[str, Any]]:
        """获取指定阶段的统计数据"""
        return self.stage_stats.get(stage_name)
    
    def get_all_stats(self) -> Dict[str, Any]:
        """获取所有阶段的统计数据"""
        total_runtime = time.time() - self.start_time
        
        return {
            "summary": {
                "total_runtime": total_runtime,
                "reset_time": datetime.fromtimestamp(self.start_time).isoformat(),
                "current_time": datetime.now().isoformat()
            },
            "stages": self.stage_stats,
            "overview": {
                "total_stages": len(self.stage_stats),
                "total_operations": sum(stats["count"] for stats in self.stage_stats.values()),
                "total_duration": sum(stats["total_duration"] for stats in self.stage_stats.values()),
                "total_bytes": sum(stats["total_bytes"] for stats in self.stage_stats.values())
            }
        }
    
    def get_stage_summary(self) -> Dict[str, Any]:
        """获取各阶段摘要信息"""
        summary = {}
        for stage_name, stats in self.stage_stats.items():
            summary[stage_name] = {
                "count": stats["count"],
                "total_duration": stats["total_duration"],
                "avg_duration": stats["avg_duration"],
                "total_bytes": stats["total_bytes"],
                "avg_bytes": stats["avg_bytes"],
                "total_request_bytes": stats["total_request_bytes"],
                "total_response_bytes": stats["total_response_bytes"]
            }
        return summary
    
    
    def print_stats_summary(self):
        """打印统计摘要"""
        print("\n" + "="*80)
        print("全局开销统计摘要")
        print("="*80)
        
        all_stats = self.get_all_stats()
        overview = all_stats["overview"]
        
        print(f"总运行时间: {overview['total_runtime']:.2f} 秒")
        print(f"总操作次数: {overview['total_operations']}")
        print(f"总耗时: {overview['total_duration']:.3f} 秒")
        print(f"总流量: {overview['total_bytes']} bytes ({overview['total_bytes']/1024:.2f} KB)")
        
        print("\n各阶段详情:")
        print("-" * 80)
        
        for stage_name, stats in self.stage_stats.items():
            if stats["count"] > 0:
                print(f"\n{stage_name}:")
                print(f"  total_duration: {stats['total_duration']:.3f} 秒")
                print(f"  total_bytes: {stats['total_bytes']} bytes ({stats['total_bytes']/1024:.2f} KB)")
                print(f"  count: {stats['count']}")
            else:
                print(f"\n{stage_name}: 无数据")
        
        print("\n" + "="*80)

# 全局实例
global_cost_tracker = GlobalCostTracker()

def get_global_cost_tracker() -> GlobalCostTracker:
    """获取全局开销统计器实例"""
    return global_cost_tracker

def reset_global_cost_tracker():
    """重置全局开销统计器"""
    global_cost_tracker.reset()

def start_stage_tracking(stage_name: str) -> float:
    """开始阶段跟踪"""
    return global_cost_tracker.start_stage_tracking(stage_name)

def end_stage_tracking(stage_name: str, start_time: float, 
                      request_bytes: int = 0, response_bytes: int = 0, count_increment: int = None) -> StageCostData:
    """结束阶段跟踪"""
    return global_cost_tracker.end_stage_tracking(stage_name, start_time, request_bytes, response_bytes, count_increment)

def get_stage_stats(stage_name: str) -> Optional[Dict[str, Any]]:
    """获取阶段统计数据"""
    return global_cost_tracker.get_stage_stats(stage_name)

def get_all_stats() -> Dict[str, Any]:
    """获取所有统计数据"""
    return global_cost_tracker.get_all_stats()

def print_stats_summary():
    """打印统计摘要"""
    global_cost_tracker.print_stats_summary()
