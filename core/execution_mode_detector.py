"""
执行模式检测器
负责分析生成的Rust代码，识别读写操作并决定执行模式
"""

import json
import re
import logging
from typing import Dict, Any, List, Tuple, Optional
from enum import Enum

logger = logging.getLogger(__name__)

class ExecutionMode(Enum):
    """执行模式枚举"""
    READ_MODE = "read_mode"      # 读取模式：仅读取操作，直接执行+就地调试
    WRITE_MODE = "write_mode"    # 写入模式：包含写入操作，分离截取策略

class NetworkOperation:
    """网络操作信息（简化版本 - 仅用于向后兼容）"""
    def __init__(self, operation_type: str = "", api_call: str = "", line_number: int = 0):
        self.operation_type = operation_type
        self.api_call = api_call
        self.line_number = line_number

class ExecutionModeDetector:
    """执行模式检测器"""
    
    def __init__(self):
        # 读写标记模式
        self.read_marker_pattern = r'//\s*@READ_OPERATION'
        self.write_marker_pattern = r'//\s*@WRITE_OPERATION'
    
    def detect_execution_mode(self, source_code: str) -> Tuple[ExecutionMode, List[NetworkOperation]]:
        """
        简化的执行模式检测 - 仅基于读写标记
        
        Args:
            source_code: Rust源代码
            
        Returns:
            Tuple[ExecutionMode, List[NetworkOperation]]: 执行模式和网络操作列表
        """
        try:
            logger.info("开始检测执行模式...")
            
            # 检查读写标记
            has_read_markers, has_write_markers = self._check_read_write_markers(source_code)
            
            # 根据标记决定执行模式
            if has_write_markers:
                execution_mode = ExecutionMode.WRITE_MODE
                logger.info("检测到写入标记，使用写入模式")
            elif has_read_markers:
                execution_mode = ExecutionMode.READ_MODE
                logger.info("检测到读取标记，使用读取模式")
            else:
                # 默认使用读取模式
                execution_mode = ExecutionMode.READ_MODE
                logger.info("未检测到标记，默认使用读取模式")
            
            return execution_mode, []  # 不再需要网络操作列表
            
        except Exception as e:
            logger.error(f"执行模式检测失败: {e}")
            return ExecutionMode.READ_MODE, []
    
    
    def _check_read_write_markers(self, source_code: str) -> Tuple[bool, bool]:
        """检查代码中的读写标记"""
        lines = source_code.split('\n')
        has_read_markers = False
        has_write_markers = False
        
        for line in lines:
            line = line.strip()
            if re.search(self.read_marker_pattern, line):
                has_read_markers = True
            if re.search(self.write_marker_pattern, line):
                has_write_markers = True
        
        logger.info(f"读写标记检查: 读取标记={has_read_markers}, 写入标记={has_write_markers}")
        return has_read_markers, has_write_markers

    @staticmethod
    def extract_write_mcp_tool_sequence(source_code: str) -> List[Tuple[str, Dict[str, Any]]]:
        """
        从源码中按出现顺序提取「@WRITE_OPERATION 之后首次出现的 call_mcp_tool」序列，作为 ReplayGuard 的 H' 近似。

        参数对象：若同一行可解析 ``serde_json::json!(...)`` / ``json!(...)`` 内联 JSON 则解析；否则 ``{}``。
        """
        seq: List[Tuple[str, Dict[str, Any]]] = []
        lines = source_code.splitlines()
        i = 0
        while i < len(lines):
            raw = lines[i]
            stripped = raw.strip()
            if "@WRITE_OPERATION" in raw and (
                stripped.startswith("//")
                or stripped.startswith("--")
                or "//" in raw
            ):
                matched = False
                for j in range(i + 1, min(i + 120, len(lines))):
                    L = lines[j]
                    if "call_mcp_tool" not in L:
                        continue
                    m = re.search(r'call_mcp_tool\s*\(\s*"([^"]+)"\s*,', L)
                    if not m:
                        break
                    api = m.group(1)
                    params = ExecutionModeDetector._try_parse_json_arg_from_call_line(L)
                    seq.append((api, params))
                    i = j + 1
                    matched = True
                    break
                if not matched:
                    i += 1
                continue
            i += 1
        logger.debug("extract_write_mcp_tool_sequence: count=%s apis=%s", len(seq), [a for a, _ in seq])
        return seq

    @staticmethod
    def _try_parse_json_arg_from_call_line(line: str) -> Dict[str, Any]:
        start = line.find("json!(")
        if start < 0:
            return {}
        i = start + len("json!(")
        while i < len(line) and line[i] in " \t":
            i += 1
        if i >= len(line) or line[i] != "{":
            return {}
        brace_start = i
        depth = 0
        for k in range(brace_start, len(line)):
            c = line[k]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    blob = line[brace_start : k + 1]
                    try:
                        return json.loads(blob)
                    except json.JSONDecodeError:
                        logger.debug("json parse fail for MCP params snippet: %s", blob[:120])
                    return {}
        return {}
    
    def get_execution_strategy(self, mode: ExecutionMode) -> Dict[str, Any]:
        """获取执行策略配置"""
        if mode == ExecutionMode.READ_MODE:
            return {
                "strategy": "direct_execution",
                "debug_mode": "in_place",
                "network_handling": "immediate",
                "error_recovery": "immediate_retry",
                "max_retries": 3
            }
        else:  # WRITE_MODE
            return {
                "strategy": "separated_execution",
                "debug_mode": "history_based",
                "network_handling": "queued",
                "error_recovery": "rollback_and_retry",
                "max_retries": 3,
                "atomicity": True
            }
