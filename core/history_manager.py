"""
MCP工具调用历史管理器
负责记录和重用MCP工具调用的历史缓存，实现安全的代码回退机制
"""

import logging
import json
import time
import threading
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime
from collections import defaultdict, deque
import hashlib

logger = logging.getLogger(__name__)

class MCPCallRecord:
    """MCP工具调用记录"""
    
    def __init__(self, tool_name: str, parameters: Dict[str, Any], response: Dict[str, Any], 
                 timestamp: float = None, call_order: int = 0):
        self.tool_name = tool_name
        self.parameters = parameters
        self.response = response
        self.timestamp = timestamp or time.time()
        self.call_order = call_order
        self.call_id = f"{tool_name}_{timestamp}_{call_order}"
        
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "tool_name": self.tool_name,
            "parameters": self.parameters,
            "response": self.response,
            "timestamp": self.timestamp,
            "call_order": self.call_order,
            "call_id": self.call_id
        }

class QHistoryRecord:
    """Q_history队列记录 - 按照设计要求实现"""
    
    def __init__(self, api_name: str, parameters: Dict[str, Any], result: Any, executed: bool = False):
        self.api_name = api_name
        self.parameters = parameters
        self.result = result
        self.executed = executed  # 已执行标志
        self.timestamp = datetime.now()
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "api_name": self.api_name,
            "parameters": self.parameters,
            "result": self.result,
            "executed": self.executed,
            "timestamp": self.timestamp.isoformat()
        }

class QWorkingRecord:
    """Q_working队列记录 - 按照设计要求实现"""
    
    def __init__(self, api_name: str, parameters: Dict[str, Any], result: Any):
        self.api_name = api_name
        self.parameters = parameters
        self.result = result
        self.timestamp = datetime.now()
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "api_name": self.api_name,
            "parameters": self.parameters,
            "result": self.result,
            "timestamp": self.timestamp.isoformat()
        }
    
    @staticmethod
    def from_dict(data: Dict[str, Any]) -> 'QWorkingRecord':
        """从字典创建实例"""
        return QWorkingRecord(
            api_name=data["api_name"],
            parameters=data["parameters"],
            result=data["result"]
        )

class MCPCallRecord:
    """MCP工具调用记录"""
    
    def __init__(self, tool_name: str, parameters: Dict[str, Any], response: Dict[str, Any], 
                 timestamp: float = None, call_order: int = 0):
        self.tool_name = tool_name
        self.parameters = parameters
        self.response = response
        self.timestamp = timestamp or time.time()
        self.call_order = call_order
        self.call_id = f"{tool_name}_{timestamp}_{call_order}"
        
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "tool_name": self.tool_name,
            "parameters": self.parameters,
            "response": self.response,
            "timestamp": self.timestamp,
            "call_order": self.call_order,
            "call_id": self.call_id
        }
    
    @staticmethod
    def from_dict(data: Dict[str, Any]) -> 'MCPCallRecord':
        """从字典创建实例"""
        return MCPCallRecord(
            tool_name=data["tool_name"],
            parameters=data["parameters"],
            response=data["response"],
            timestamp=data.get("timestamp"),
            call_order=data.get("call_order", 0)
        )

class HistorySnapshot:
    """历史快照"""
    
    def __init__(self, snapshot_id: str, transaction_id: str, created_at: float = None):
        self.snapshot_id = snapshot_id
        self.transaction_id = transaction_id
        self.created_at = created_at or time.time()
        self.call_history: List[MCPCallRecord] = []
        self.call_counter: Dict[str, int] = defaultdict(int)  # 按工具名称计数
        self.status = "active"  # active, backup, discarded
        
    def add_call_record(self, tool_name: str, parameters: Dict[str, Any], 
                       response: Dict[str, Any]) -> MCPCallRecord:
        """添加调用记录"""
        call_order = self.call_counter[tool_name]
        self.call_counter[tool_name] += 1
        
        record = MCPCallRecord(
            tool_name=tool_name,
            parameters=parameters,
            response=response,
            call_order=call_order
        )
        
        self.call_history.append(record)
        logger.debug(f"添加调用记录到快照 {self.snapshot_id}: {tool_name} (第{call_order}次)")
        return record
    
    def find_matching_record(self, tool_name: str, parameters: Dict[str, Any]) -> Optional[MCPCallRecord]:
        """查找匹配的调用记录"""
        for record in self.call_history:
            if record.tool_name == tool_name and self._parameters_match(record.parameters, parameters):
                logger.debug(f"找到匹配的调用记录: {tool_name}, 调用顺序: {record.call_order}")
                return record
        
        logger.debug(f"未找到匹配的调用记录: {tool_name}")
        return None
    
    def _parameters_match(self, params1: Dict[str, Any], params2: Dict[str, Any]) -> bool:
        """智能参数匹配 - 支持容错和相似性检测"""
        try:
            # 处理None参数
            if params1 is None and params2 is None:
                return True
            if params1 is None or params2 is None:
                return False
            
            # 基本类型检查
            if type(params1) != type(params2):
                return False
            
            # 如果是字典，进行深度匹配
            if isinstance(params1, dict):
                if len(params1) != len(params2):
                    return False
                
                # 检查所有键和值
                for key in params1:
                    if key not in params2:
                        return False
                    
                    # 递归检查值
                    if not self._values_match(params1[key], params2[key]):
                        return False
                
                return True
            
            # 对于其他类型，使用标准化比较
            return self._normalize_value(params1) == self._normalize_value(params2)
            
        except Exception as e:
            logger.error(f"参数匹配失败: {e}")
            return False
    
    def _values_match(self, val1: Any, val2: Any) -> bool:
        """比较两个值是否匹配，支持容错"""
        if val1 == val2:
            return True
        
        # 字符串容错匹配（忽略空白字符差异）
        if isinstance(val1, str) and isinstance(val2, str):
            return val1.strip() == val2.strip()
        
        # 数字容错匹配（整数和浮点数）
        if isinstance(val1, (int, float)) and isinstance(val2, (int, float)):
            return float(val1) == float(val2)
        
        # 布尔值容错匹配
        if isinstance(val1, bool) and isinstance(val2, bool):
            return val1 is val2
        
        # 列表容错匹配
        if isinstance(val1, list) and isinstance(val2, list):
            if len(val1) != len(val2):
                return False
            return all(self._values_match(v1, v2) for v1, v2 in zip(val1, val2))
        
        # 字典容错匹配
        if isinstance(val1, dict) and isinstance(val2, dict):
            return self._parameters_match(val1, val2)
        
        # 默认使用规范化比较
        return self._normalize_value(val1) == self._normalize_value(val2)
    
    def _normalize_value(self, value: Any) -> str:
        """规范化值用于比较"""
        try:
            if isinstance(value, dict):
                # 深度规范化字典
                sorted_dict = {}
                for key in sorted(value.keys()):
                    sorted_dict[key] = self._normalize_value(value[key])
                return json.dumps(sorted_dict, sort_keys=True, ensure_ascii=False)
            elif isinstance(value, list):
                # 规范化列表（保持顺序敏感性）
                normalized_list = [self._normalize_value(item) for item in value]
                return json.dumps(normalized_list, ensure_ascii=False)
            elif isinstance(value, str):
                # 字符串规范化（移除多余空白）
                return value.strip()
            else:
                # 其他类型直接转换为字符串
                return str(value)
        except Exception as e:
            logger.error(f"值规范化失败: {e}, value={value}")
            return str(value)
    
    def mark_as_backup(self) -> None:
        """标记为备份状态"""
        self.status = "backup"
        logger.info(f"历史快照 {self.snapshot_id} 已标记为备份状态")
    
    def discard_snapshot(self) -> None:
        """丢弃快照 - 完全清空缓存数据防止污染"""
        self.status = "discarded"
        # 完全清空缓存数据，防止跨事务污染
        self.call_history.clear()
        self.call_counter.clear()
        logger.info(f"历史快照 {self.snapshot_id} 已丢弃并完全清空缓存数据")
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "snapshot_id": self.snapshot_id,
            "transaction_id": self.transaction_id,
            "created_at": self.created_at,
            "call_history": [record.to_dict() for record in self.call_history],
            "call_counter": dict(self.call_counter),
            "status": self.status
        }

class HistoryManager:
    """历史管理器 - 重构版本：实现Q_history和Q_working队列机制"""
    
    def __init__(self):
        # Q_history: 持久记录所有之前成功执行的@WRITE操作
        self.q_history: List[QHistoryRecord] = []
        
        # Q_working: 临时记录当前执行中已完成的@WRITE操作
        self.q_working: List[QWorkingRecord] = []
        
        # 线程安全锁
        self._lock = threading.Lock()
        
        # 配置
        self.max_history_records = 1000
        # Program-mode replay：关闭时不走 Q_history 命中复用（仍可向 Q_working 记账，由上层语义决定）
        self.replay_enabled: bool = True
        
        logger.info("HistoryManager已初始化（Q_history/Q_working队列版本）")
    
    def add_to_q_working(self, api_name: str, parameters: Dict[str, Any], result: Any) -> None:
        """添加记录到Q_working队列"""
        with self._lock:
            record = QWorkingRecord(api_name, parameters, result)
            self.q_working.append(record)
            logger.info(f"添加到Q_working: {api_name}")
    
    def find_in_q_history(self, api_name: str, parameters: Dict[str, Any]) -> Optional[QHistoryRecord]:
        """在Q_history中查找匹配的记录"""
        with self._lock:
            if not self.replay_enabled:
                logger.info(f"⏭️ replay 已关闭，跳过 Q_history 查找: {api_name}")
                return None
            logger.info(f"🔍 在Q_history中查找: {api_name}")
            logger.info(f"📊 Q_history总记录数: {len(self.q_history)}")
            
            for i, record in enumerate(self.q_history):
                logger.debug(f"🔍 检查记录 {i}: {record.api_name} (executed={record.executed})")
                
                # 检查API名称匹配
                if record.api_name != api_name:
                    continue
                
                # 检查参数匹配
                if not self._parameters_match(record.parameters, parameters):
                    logger.debug(f"❌ 参数不匹配: {record.parameters} vs {parameters}")
                    continue
                
                # 检查执行状态
                if record.executed:
                    logger.debug(f"⏭️ 记录已执行，跳过: {api_name}")
                    continue
                
                logger.info(f"✅ 找到匹配的未执行记录: {api_name} (索引={i})")
                return record
            
            logger.info(f"❌ 未找到匹配的未执行记录: {api_name}")
            return None
    
    def _parameters_match(self, params1: Dict[str, Any], params2: Dict[str, Any]) -> bool:
        """智能参数匹配 - 支持容错和相似性检测"""
        try:
            # 处理None参数
            if params1 is None and params2 is None:
                return True
            if params1 is None or params2 is None:
                return False
            
            # 基本类型检查
            if type(params1) != type(params2):
                return False
            
            # 如果是字典，进行深度匹配
            if isinstance(params1, dict):
                if len(params1) != len(params2):
                    return False
                
                # 检查所有键和值
                for key in params1:
                    if key not in params2:
                        return False
                    
                    # 递归检查值
                    if not self._values_match(params1[key], params2[key]):
                        return False
                
                return True
            
            # 对于其他类型，使用标准化比较
            return self._normalize_value(params1) == self._normalize_value(params2)
            
        except Exception as e:
            logger.error(f"参数匹配失败: {e}")
            return False
    
    def _values_match(self, val1: Any, val2: Any) -> bool:
        """比较两个值是否匹配，支持容错"""
        if val1 == val2:
            return True
        
        # 字符串容错匹配（忽略空白字符差异）
        if isinstance(val1, str) and isinstance(val2, str):
            return val1.strip() == val2.strip()
        
        # 数字容错匹配（整数和浮点数）
        if isinstance(val1, (int, float)) and isinstance(val2, (int, float)):
            return float(val1) == float(val2)
        
        # 布尔值容错匹配
        if isinstance(val1, bool) and isinstance(val2, bool):
            return val1 is val2
        
        # 列表容错匹配
        if isinstance(val1, list) and isinstance(val2, list):
            if len(val1) != len(val2):
                return False
            return all(self._values_match(v1, v2) for v1, v2 in zip(val1, val2))
        
        # 字典容错匹配
        if isinstance(val1, dict) and isinstance(val2, dict):
            return self._parameters_match(val1, val2)
        
        # 默认使用规范化比较
        return self._normalize_value(val1) == self._normalize_value(val2)
    
    def _normalize_value(self, value: Any) -> str:
        """规范化值用于比较"""
        try:
            if isinstance(value, dict):
                # 深度规范化字典
                sorted_dict = {}
                for key in sorted(value.keys()):
                    sorted_dict[key] = self._normalize_value(value[key])
                return json.dumps(sorted_dict, sort_keys=True, ensure_ascii=False)
            elif isinstance(value, list):
                # 规范化列表（保持顺序敏感性）
                normalized_list = [self._normalize_value(item) for item in value]
                return json.dumps(normalized_list, ensure_ascii=False)
            elif isinstance(value, str):
                # 字符串规范化（移除多余空白）
                return value.strip()
            else:
                # 其他类型直接转换为字符串
                return str(value)
        except Exception as e:
            logger.error(f"值规范化失败: {e}, value={value}")
            return str(value)
    
    def mark_as_executed(self, record: QHistoryRecord) -> None:
        """标记Q_history中的记录为已执行"""
        with self._lock:
            if record in self.q_history:
                record.executed = True
                logger.info(f"✅ 标记Q_history记录为已执行: {record.api_name}")
                
                # 记录执行后的状态
                executed_count = sum(1 for r in self.q_history if r.executed)
                pending_count = len(self.q_history) - executed_count
                logger.info(f"📊 执行后状态: 已执行={executed_count}, 待执行={pending_count}")
            else:
                logger.warning(f"⚠️ 尝试标记不存在的记录: {record.api_name}")
    
    def reset_all_executed_flags(self) -> None:
        """重置Q_history中所有记录的executed标志为False"""
        with self._lock:
            reset_count = 0
            for record in self.q_history:
                if record.executed:
                    record.executed = False
                    reset_count += 1
            
            logger.info(f"🔄 重置了{reset_count}条记录的executed标志为False")
            logger.info(f"📊 Q_history总记录数: {len(self.q_history)}")
    
    def rollback_to_q_history(self) -> None:
        """回滚机制：将Q_working内容追加到Q_history，清空Q_working"""
        with self._lock:
            logger.info(f"🔄 开始回滚：Q_working({len(self.q_working)}) -> Q_history")
            
            # 将Q_working中的所有记录追加到Q_history
            for working_record in self.q_working:
                history_record = QHistoryRecord(
                    working_record.api_name,
                    working_record.parameters,
                    working_record.result,
                    executed=False  # 关键：初始化为未执行状态
                )
                self.q_history.append(history_record)
                logger.info(f"📝 添加记录到Q_history: {working_record.api_name} (executed=False)")
            
            # 清空Q_working
            self.q_working.clear()
            
            # 记录回滚后的状态
            executed_count = sum(1 for record in self.q_history if record.executed)
            pending_count = len(self.q_history) - executed_count
            
            logger.info(f"✅ 回滚完成：Q_history现在有{len(self.q_history)}条记录")
            logger.info(f"📊 回滚后状态: 已执行={executed_count}, 待执行={pending_count}")
    
    def get_q_history_status(self) -> Dict[str, Any]:
        """获取Q_history状态"""
        with self._lock:
            executed_count = sum(1 for record in self.q_history if record.executed)
            return {
                "total_records": len(self.q_history),
                "executed_records": executed_count,
                "pending_records": len(self.q_history) - executed_count,
                "working_records": len(self.q_working)
            }

    def get_committed_write_sequence(self) -> List[Tuple[str, Dict[str, Any]]]:
        """
        已提交（已执行）写调用的只读快照，顺序与 ``q_history`` 中一致。
        供 ReplayGuard 等组件构造 H；仅包含 ``executed=True`` 的记录。
        """
        with self._lock:
            return [
                (r.api_name, dict(r.parameters))
                for r in self.q_history
                if r.executed
            ]
    
    def clear_q_history(self) -> None:
        """清空Q_history（用于事务成功完成后的清理）"""
        with self._lock:
            self.q_history.clear()
            logger.info("Q_history已清空")

    def clear_q_working(self) -> None:
        """清空 Q_working（用于 stepwise 降级前丢弃未提交写缓存）"""
        with self._lock:
            self.q_working.clear()
            logger.info("Q_working已清空")
    

# 全局历史管理器实例 - 使用新的Q_history/Q_working机制
global_history_manager = HistoryManager()