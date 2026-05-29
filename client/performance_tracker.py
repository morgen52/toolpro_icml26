"""
性能跟踪器
用于记录和更新API调用开销，支持动态算法选择路线
"""

import json
import os
import time
import logging
from typing import Dict, Any, Optional
from pathlib import Path

logger = logging.getLogger(__name__)


class PerformanceTracker:
    """性能跟踪器类"""
    
    def __init__(self, config_file: str = "client/performance_config.json"):
        """
        初始化性能跟踪器
        
        Args:
            config_file: 配置文件路径
        """
        self.config_file = config_file
        self.config = self._load_config()
        
        # 默认配置参数
        self.threshold = self.config.get("threshold", 100)  # 置信度阈值
        self.buffer_factor = self.config.get("buffer_factor", 0.4)  # 缓冲系数
        
        logger.info(f"性能跟踪器初始化完成，配置文件: {self.config_file}")
        logger.info(f"阈值: {self.threshold}, 缓冲系数: {self.buffer_factor}")
    
    def _load_config(self) -> Dict[str, Any]:
        """加载配置文件"""
        try:
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    logger.info(f"从 {self.config_file} 加载配置")
                    return config
            else:
                # 创建默认配置
                default_config = self._create_default_config()
                self._save_config(default_config)
                logger.info(f"创建默认配置文件: {self.config_file}")
                return default_config
        except Exception as e:
            logger.error(f"加载配置文件失败: {e}")
            return self._create_default_config()
    
    def _create_default_config(self) -> Dict[str, Any]:
        """创建默认配置"""
        return {
            "threshold": 100,
            "buffer_factor": 0.4,
            "performance_data": {
                # Direct API Access 性能数据
                "mcp_direct_call_time": 0.0,
                "direct_call_count": 0,
                
                # Custom API Access (Wasm) 性能数据
                "wasm_generate_time": 0.0,
                "wasm_compilation_time": 0.0,
                "wasm_call_time": 0.0,
                "wasm_compilation_count": 0,
                "wasm_generate_count": 0,
                "wasm_call_count": 0
            }
        }
    
    def _save_config(self, config: Dict[str, Any]):
        """保存配置文件"""
        try:
            # 确保目录存在
            os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
            
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(config, f, ensure_ascii=False, indent=2)
            logger.debug(f"配置已保存到: {self.config_file}")
        except Exception as e:
            logger.error(f"保存配置文件失败: {e}")
    
    def update_direct_api_performance(self, call_time: float, call_count: int = 1):
        """
        更新Direct API Access性能数据
        
        Args:
            call_time: 单次调用时间（秒）
            call_count: 调用次数增量（默认为1）
        """
        try:
            perf_data = self.config["performance_data"]
            
            # 更新累计时间和调用次数
            perf_data["mcp_direct_call_time"] += call_time
            perf_data["direct_call_count"] += call_count
            
            # 保存配置
            self._save_config(self.config)
            
            logger.info(f"Direct API性能更新: 调用时间+{call_time:.3f}s, 调用次数+{call_count}, 总时间={perf_data['mcp_direct_call_time']:.3f}s, 总次数={perf_data['direct_call_count']}")
            
        except Exception as e:
            logger.error(f"更新Direct API性能数据失败: {e}")
    
    def update_wasm_performance(self, generate_time: float, compilation_time: float, call_time: float,
                               generate_count: int = 1, compilation_count: int = 1, call_count: int = 1):
        """
        更新Custom API Access (Wasm)性能数据
        
        Args:
            generate_time: 代码生成时间（秒）
            compilation_time: 代码编译时间（秒）
            call_time: 调用时间（秒）
            generate_count: 生成次数增量（默认为1）
            compilation_count: 编译次数增量（默认为1）
            call_count: 调用次数增量（默认为1）
        """
        try:
            perf_data = self.config["performance_data"]
            
            # 更新累计时间和调用次数
            perf_data["wasm_generate_time"] += generate_time
            perf_data["wasm_compilation_time"] += compilation_time
            perf_data["wasm_call_time"] += call_time
            
            # 更新计数（使用传入的增量值）
            perf_data["wasm_generate_count"] += generate_count
            perf_data["wasm_compilation_count"] += compilation_count
            perf_data["wasm_call_count"] += call_count
            
            # 保存配置
            self._save_config(self.config)
            
            logger.info(f"Wasm性能更新: 生成+{generate_time:.3f}s, 编译+{compilation_time:.3f}s, 调用+{call_time:.3f}s")
            logger.info(f"Wasm计数更新: 生成+{generate_count}, 编译+{compilation_count}, 调用+{call_count}")
            logger.info(f"Wasm累计: 生成={perf_data['wasm_generate_time']:.3f}s, 编译={perf_data['wasm_compilation_time']:.3f}s, 调用={perf_data['wasm_call_time']:.3f}s")
            
        except Exception as e:
            logger.error(f"更新Wasm性能数据失败: {e}")
    
    def calculate_route_performance(self, expected_calls: int) -> Dict[str, Any]:
        """
        计算路线性能预测
        
        Args:
            expected_calls: 预计调用次数
            
        Returns:
            包含性能预测的字典
        """
        try:
            perf_data = self.config["performance_data"]
            
            # 计算置信度
            direct_confidence = min(1.0, (perf_data["direct_call_count"] + perf_data["wasm_call_count"]) / self.threshold)
            wasm_confidence = min(1.0, (
                perf_data["wasm_compilation_count"]+
                perf_data["wasm_generate_count"]
            ) / self.threshold)
            
            # 计算平均通信时间
            total_calls = perf_data["direct_call_count"] + perf_data["wasm_call_count"]
            if total_calls > 0:
                avg_communication_time = (perf_data["mcp_direct_call_time"] + perf_data["wasm_call_time"]) / total_calls
            else:
                avg_communication_time = 0.0
            
            # 计算预计时间
            # 处理expected_calls的特殊情况
            if expected_calls < 1:
                logger.error(f"无效的预期调用次数: {expected_calls}，必须大于等于1")
                return {
                    "direct_confidence": 0.0,
                    "wasm_confidence": 0.0,
                    "avg_communication_time": 0.0,
                    "direct_avg_time": 0.0,
                    "wasm_avg_time": 0.0,
                    "expected_calls": expected_calls,
                    "performance_data": {},
                    "error": f"无效的预期调用次数: {expected_calls}，必须大于等于1"
                }
            
            # 直接计算direct_avg_time
            direct_avg_time = avg_communication_time * 2 * expected_calls * (1 + (1 - direct_confidence) * self.buffer_factor)
            
            # 直接计算wasm_avg_time
            wasm_avg_time = (
                perf_data["wasm_generate_time"] / max(perf_data["wasm_generate_count"], 1) +
                perf_data["wasm_compilation_time"] / max(perf_data["wasm_compilation_count"], 1) +
                avg_communication_time
            ) * (1 + (1 - wasm_confidence) * self.buffer_factor)
            
            result = {
                "direct_confidence": direct_confidence,
                "wasm_confidence": wasm_confidence,
                "avg_communication_time": avg_communication_time,
                "direct_avg_time": direct_avg_time,
                "wasm_avg_time": wasm_avg_time,
                "expected_calls": expected_calls,
                "performance_data": perf_data.copy()
            }
            
            logger.info(f"性能预测计算完成:")
            logger.info(f"  Direct置信度: {direct_confidence:.3f}, 预计时间: {direct_avg_time:.3f}s")
            logger.info(f"  Wasm置信度: {wasm_confidence:.3f}, 预计时间: {wasm_avg_time:.3f}s")
            logger.info(f"  平均通信时间: {avg_communication_time:.3f}s")
            
            return result
            
        except Exception as e:
            logger.error(f"计算路线性能失败: {e}")
            return {
                "direct_confidence": 0.0,
                "wasm_confidence": 0.0,
                "avg_communication_time": 0.0,
                "direct_avg_time": 0.0,
                "wasm_avg_time": 0.0,
                "expected_calls": expected_calls,
                "performance_data": {}
            }
    
    def get_performance_stats(self) -> Dict[str, Any]:
        """获取性能统计信息"""
        try:
            perf_data = self.config["performance_data"]
            
            stats = {
                "threshold": self.threshold,
                "buffer_factor": self.buffer_factor,
                "direct_api": {
                    "total_time": perf_data["mcp_direct_call_time"],
                    "call_count": perf_data["direct_call_count"],
                    "avg_time": perf_data["mcp_direct_call_time"] / max(perf_data["direct_call_count"], 1)
                },
                "wasm_api": {
                    "generate_time": perf_data["wasm_generate_time"],
                    "compilation_time": perf_data["wasm_compilation_time"],
                    "call_time": perf_data["wasm_call_time"],
                    "generate_count": perf_data["wasm_generate_count"],
                    "compilation_count": perf_data["wasm_compilation_count"],
                    "call_count": perf_data["wasm_call_count"],
                    "avg_generate_time": perf_data["wasm_generate_time"] / max(perf_data["wasm_generate_count"], 1),
                    "avg_compilation_time": perf_data["wasm_compilation_time"] / max(perf_data["wasm_compilation_count"], 1),
                    "avg_call_time": perf_data["wasm_call_time"] / max(perf_data["wasm_call_count"], 1)
                }
            }
            
            return stats
            
        except Exception as e:
            logger.error(f"获取性能统计失败: {e}")
            return {}
    
    def reset_performance_data(self):
        """重置性能数据"""
        try:
            self.config["performance_data"] = {
                "mcp_direct_call_time": 0.0,
                "direct_call_count": 0,
                "wasm_generate_time": 0.0,
                "wasm_compilation_time": 0.0,
                "wasm_call_time": 0.0,
                "wasm_compilation_count": 0,
                "wasm_generate_count": 0,
                "wasm_call_count": 0
            }
            
            self._save_config(self.config)
            logger.info("性能数据已重置")
            
        except Exception as e:
            logger.error(f"重置性能数据失败: {e}")
    
    def update_config(self, threshold: Optional[int] = None, buffer_factor: Optional[float] = None):
        """
        更新配置参数
        
        Args:
            threshold: 置信度阈值
            buffer_factor: 缓冲系数
        """
        try:
            if threshold is not None:
                self.config["threshold"] = threshold
                self.threshold = threshold
                logger.info(f"阈值更新为: {threshold}")
            
            if buffer_factor is not None:
                self.config["buffer_factor"] = buffer_factor
                self.buffer_factor = buffer_factor
                logger.info(f"缓冲系数更新为: {buffer_factor}")
            
            self._save_config(self.config)
            
        except Exception as e:
            logger.error(f"更新配置参数失败: {e}")
