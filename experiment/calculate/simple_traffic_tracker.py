#!/usr/bin/env python3
"""
简化的流量统计器 - 不使用Monkey Patching
直接统计LLM和MCP工具调用的请求与响应字节数
"""
import time
import json
import threading
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field


@dataclass
class TrafficStats:
    """流量统计数据"""
    llm_requests: int = 0
    llm_bytes_sent: int = 0
    llm_bytes_received: int = 0
    llm_total_time: float = 0.0
    
    mcp_tool_calls: int = 0
    mcp_bytes_sent: int = 0
    mcp_bytes_received: int = 0
    mcp_total_time: float = 0.0
    
    # 端到端延迟统计
    commontime: float = 0.0
    
    # 详细记录
    llm_details: List[Dict[str, Any]] = field(default_factory=list)
    mcp_details: List[Dict[str, Any]] = field(default_factory=list)


class SimpleTrafficTracker:
    """简化的流量统计器"""
    
    def __init__(self):
        self.stats = TrafficStats()
        self.lock = threading.Lock()
    
    def reset_stats(self):
        """重置统计数据"""
        with self.lock:
            self.stats = TrafficStats()
    
    def get_stats(self) -> Dict[str, Any]:
        """获取统计数据"""
        with self.lock:
            return {
                "llm": {
                    "requests": self.stats.llm_requests,
                    "bytes_sent": self.stats.llm_bytes_sent,
                    "bytes_received": self.stats.llm_bytes_received,
                    "total_time": self.stats.llm_total_time,
                    "avg_time": self.stats.llm_total_time / max(self.stats.llm_requests, 1),
                    "details": self.stats.llm_details.copy()
                },
                "mcp": {
                    "tool_calls": self.stats.mcp_tool_calls,
                    "bytes_sent": self.stats.mcp_bytes_sent,
                    "bytes_received": self.stats.mcp_bytes_received,
                    "total_time": self.stats.mcp_total_time,
                    "avg_time": self.stats.mcp_total_time / max(self.stats.mcp_tool_calls, 1),
                    "details": self.stats.mcp_details.copy()
                },
                "commontime": self.stats.commontime
            }
    
    def record_llm_request(self, messages: List[Dict[str, str]], response_content: str, duration: float, 
                          mcp_traffic_subtract: Optional[Dict[str, int]] = None):
        """记录LLM请求
        
        Args:
            messages: LLM请求消息列表
            response_content: LLM响应内容
            duration: LLM请求耗时
            mcp_traffic_subtract: 要减去的MCP工具流量，格式为 {"bytes_sent": int, "bytes_received": int}
        """
        with self.lock:
            # 计算请求大小
            request_data = json.dumps(messages, ensure_ascii=False)
            request_size = len(request_data.encode('utf-8'))
            
            # 计算响应大小
            response_size = len(response_content.encode('utf-8'))
            
            # 如果有MCP工具流量需要减去，则调整统计
            if mcp_traffic_subtract:
                mcp_bytes_sent = mcp_traffic_subtract.get("bytes_sent", 0)
                mcp_bytes_received = mcp_traffic_subtract.get("bytes_received", 0)
                
                # 减去MCP工具的流量开销
                request_size = max(0, request_size - mcp_bytes_sent)
                response_size = max(0, response_size - mcp_bytes_received)
            
            # 更新统计
            self.stats.llm_requests += 1
            self.stats.llm_bytes_sent += request_size
            self.stats.llm_bytes_received += response_size
            self.stats.llm_total_time += duration
            
            # 记录详细信息
            detail = {
                "timestamp": time.time(),
                "request_size": request_size,
                "response_size": response_size,
                "duration": duration,
                "messages_count": len(messages),
                "mcp_traffic_subtracted": mcp_traffic_subtract,
                "request_preview": request_data[:200] + "..." if len(request_data) > 200 else request_data,
                "response_preview": response_content[:200] + "..." if len(response_content) > 200 else response_content
            }
            self.stats.llm_details.append(detail)
    
    def record_mcp_tool_call(self, tool_name: str, arguments: Dict[str, Any], 
                           result: Dict[str, Any], duration: float, commontime: float = 0.0):
        """记录MCP工具调用"""
        with self.lock:
            # 计算请求大小
            request_data = json.dumps({
                "tool": tool_name,
                "arguments": arguments
            }, ensure_ascii=False)
            request_size = len(request_data.encode('utf-8'))
            
            # 计算响应大小
            response_data = json.dumps(result, ensure_ascii=False)
            response_size = len(response_data.encode('utf-8'))
            
            # 更新统计
            self.stats.mcp_tool_calls += 1
            self.stats.mcp_bytes_sent += request_size
            self.stats.mcp_bytes_received += response_size
            self.stats.mcp_total_time += duration
            self.stats.commontime += commontime
            
            # 记录详细信息
            detail = {
                "timestamp": time.time(),
                "tool_name": tool_name,
                "request_size": request_size,
                "response_size": response_size,
                "duration": duration,
                "commontime": commontime,
                "success": result.get("success", True),
                "request_preview": request_data[:200] + "..." if len(request_data) > 200 else request_data,
                "response_preview": response_data[:200] + "..." if len(response_data) > 200 else response_data
            }
            self.stats.mcp_details.append(detail)
    
    def print_stats(self):
        """打印统计数据"""
        stats = self.get_stats()
        
        print("\n" + "="*60)
        print("📊 简化流量统计")
        print("="*60)
        
        # LLM统计
        llm_stats = stats['llm']
        print(f"\n🤖 LLM交互:")
        print(f"  请求次数: {llm_stats['requests']}")
        print(f"  发送字节: {llm_stats['bytes_sent']:,}")
        print(f"  接收字节: {llm_stats['bytes_received']:,}")
        print(f"  总耗时: {llm_stats['total_time']:.3f}s")
        print(f"  平均耗时: {llm_stats['avg_time']:.3f}s")
        
        # MCP统计
        mcp_stats = stats['mcp']
        print(f"\n🔧 MCP工具调用:")
        print(f"  调用次数: {mcp_stats['tool_calls']}")
        print(f"  发送字节: {mcp_stats['bytes_sent']:,}")
        print(f"  接收字节: {mcp_stats['bytes_received']:,}")
        print(f"  总耗时: {mcp_stats['total_time']:.3f}s")
        print(f"  平均耗时: {mcp_stats['avg_time']:.3f}s")
        
        # 总计
        total_sent = llm_stats['bytes_sent'] + mcp_stats['bytes_sent']
        total_received = llm_stats['bytes_received'] + mcp_stats['bytes_received']
        total_time = llm_stats['total_time'] + mcp_stats['total_time']
        commontime = stats['commontime']
        
        print(f"\n📊 总计:")
        print(f"  发送字节: {total_sent:,}")
        print(f"  接收字节: {total_received:,}")
        print(f"  总字节: {total_sent + total_received:,}")
        print(f"  总耗时: {total_time:.3f}s")
        print(f"  端到端延迟: {commontime:.3f}s")
        
        print("="*60)
    
    def print_detailed_stats(self):
        """打印详细统计"""
        stats = self.get_stats()
        
        print("\n" + "="*80)
        print("📊 详细流量统计")
        print("="*80)
        
        # LLM详细统计
        llm_details = stats['llm']['details']
        if llm_details:
            print(f"\n🤖 LLM交互详情 ({len(llm_details)}次):")
            for i, detail in enumerate(llm_details, 1):
                print(f"  {i}. 请求: {detail['request_size']:,}B | "
                      f"响应: {detail['response_size']:,}B | "
                      f"耗时: {detail['duration']:.3f}s | "
                      f"消息数: {detail['messages_count']}")
        
        # MCP详细统计
        mcp_details = stats['mcp']['details']
        if mcp_details:
            print(f"\n🔧 MCP工具调用详情 ({len(mcp_details)}次):")
            for i, detail in enumerate(mcp_details, 1):
                status = "✅" if detail['success'] else "❌"
                print(f"  {i}. {status} {detail['tool_name']} | "
                      f"请求: {detail['request_size']:,}B | "
                      f"响应: {detail['response_size']:,}B | "
                      f"耗时: {detail['duration']:.3f}s")
        
        print("="*80)
