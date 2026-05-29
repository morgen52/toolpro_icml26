"""
编译引擎
负责将Rust代码编译为WebAssembly
"""

import subprocess
import sys
import tempfile
import threading
import time
import os
import logging
import hashlib
import re
import json
import shutil
from typing import Dict, Any, Optional, Tuple
from datetime import datetime
from pathlib import Path
from .rust_import_manager import RustImportManager
from .global_cost_tracker import start_stage_tracking, end_stage_tracking

logger = logging.getLogger(__name__)

_DEFAULT_CARGO_BUILD_TIMEOUT = 1200.0


def _cargo_build_timeout_seconds() -> float:
    raw = (os.environ.get("TOOLPRO_CARGO_BUILD_TIMEOUT") or "").strip()
    if not raw:
        return _DEFAULT_CARGO_BUILD_TIMEOUT
    try:
        return max(30.0, float(raw))
    except ValueError:
        return _DEFAULT_CARGO_BUILD_TIMEOUT


def _toolpro_env_flag(name: str) -> bool:
    v = (os.environ.get(name) or "").strip().lower()
    return v in ("1", "true", "yes", "on", "y")


def _run_cargo_wasm32_release_build(
    temp_dir: str, timeout_s: float
) -> subprocess.CompletedProcess:
    """
    wasm32-unknown-unknown release 构建。
    TOOLPRO_CARGO_STREAM_OUTPUT=1：合并 stdout/stderr 并逐行刷到 sys.stderr（仍受 timeout 约束）。
    TOOLPRO_CARGO_BUILD_VERBOSE=1：追加 cargo -v。
    """
    stream = _toolpro_env_flag("TOOLPRO_CARGO_STREAM_OUTPUT")
    extra_v = _toolpro_env_flag("TOOLPRO_CARGO_BUILD_VERBOSE")
    cmd = ["cargo", "build", "--target", "wasm32-unknown-unknown", "--release"]
    if extra_v:
        cmd.append("-v")

    if not stream:
        return subprocess.run(
            cmd,
            cwd=temp_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )

    proc = subprocess.Popen(
        cmd,
        cwd=temp_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    collected: list[str] = []

    def _drain_stdout() -> None:
        if proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                collected.append(line)
                sys.stderr.write(line)
                sys.stderr.flush()
        finally:
            try:
                proc.stdout.close()
            except OSError:
                pass

    reader = threading.Thread(target=_drain_stdout, daemon=True)
    reader.start()
    try:
        returncode = proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(15)
        except OSError:
            pass
        reader.join(120)
        raise subprocess.TimeoutExpired(cmd, timeout_s) from None

    reader.join(timeout=600)
    merged = "".join(collected)
    return subprocess.CompletedProcess(cmd, returncode, stdout=merged, stderr="")


def _format_cargo_process_failure(result: subprocess.CompletedProcess) -> str:
    err = (result.stderr or "").strip()
    out = (result.stdout or "").strip()
    if err and out:
        return f"{err}\n标准输出: {out}"
    if out:
        return out
    if err:
        return err
    return "(无 cargo 输出)"


class CompilationEngine:
    """编译引擎"""
    
    def __init__(self):
        self.compilation_cache: Dict[str, bytes] = {}
        self.import_manager = RustImportManager()
        
        # 模板缓存系统
        self.template_cache_dir = Path("wasm_template_cache")
        self.template_cache_dir.mkdir(exist_ok=True)
        self.template_cache: Dict[str, Dict[str, Any]] = {}
        self._load_template_cache()
        self.local_temp_root = Path("tmp") / "toolpro_temp"
        self.local_temp_root.mkdir(parents=True, exist_ok=True)

    def _temporary_workspace(self):
        """Use workspace-local temp dir to avoid system TEMP permission issues on Windows."""
        return tempfile.TemporaryDirectory(dir=str(self.local_temp_root))
        
    async def compile_rust_to_wasm(self, 
                                 source_code: str,
                                 semantic_info: Dict[str, Any]) -> Dict[str, Any]:
        """将Rust代码编译为WebAssembly"""
        try:
            # 首先尝试使用模板缓存系统
            template_result = await self.compile_with_template(source_code, semantic_info)
            if template_result:
                logger.info("使用模板缓存编译成功")
                return template_result
            
            # 生成代码哈希
            code_hash = hashlib.md5(source_code.encode()).hexdigest()
            
            # 检查常规缓存
            if code_hash in self.compilation_cache:
                logger.info(f"使用缓存的编译结果: {code_hash}")
                return {
                    "success": True,
                    "wasm_bytes": self.compilation_cache[code_hash],
                    "code_hash": code_hash,
                    "cached": True,
                    "template_hit": False
                }
            
            # 开始wasm_compile阶段统计
            logger.info(f"[统计验证] 开始wasm_compile阶段统计 - 模块: {semantic_info.get('module_id', 'unknown')}")
            compile_start_time = start_stage_tracking("wasm_compile")
            logger.info(f"[统计验证] start_stage_tracking返回时间戳: {compile_start_time}")
            
            # 创建临时目录
            with self._temporary_workspace() as temp_dir:
                # 创建Cargo.toml文件
                cargo_toml = self._create_cargo_toml()
                with open(os.path.join(temp_dir, "Cargo.toml"), "w", encoding='utf-8') as f:
                    f.write(cargo_toml)
                
                # 创建lib.rs文件
                lib_rs_content = self._create_lib_rs(source_code)
                os.makedirs(os.path.join(temp_dir, "src"), exist_ok=True)
                with open(os.path.join(temp_dir, "src", "lib.rs"), "w", encoding='utf-8') as f:
                    f.write(lib_rs_content)
                
                # 编译为WebAssembly
                wasm_bytes = await self._compile_to_wasm(temp_dir)
                
                # 缓存结果
                self.compilation_cache[code_hash] = wasm_bytes
                
                # 结束wasm_compile阶段统计
                request_bytes = len(source_code.encode('utf-8'))
                # 创建一个可序列化的响应对象来计算字节数，排除wasm_bytes字段
                serializable_result = {
                    "success": True,
                    "code_hash": code_hash,
                    "cached": False
                }
                response_bytes = len(json.dumps(serializable_result).encode('utf-8'))
                logger.info(f"[统计验证] 准备结束wasm_compile阶段统计 - 请求字节: {request_bytes}, 响应字节: {response_bytes}")
                logger.info(f"[统计验证] 调用end_stage_tracking - 开始时间: {compile_start_time}")
                end_stage_tracking("wasm_compile", compile_start_time, request_bytes, response_bytes, 1)
                logger.info(f"[统计验证] end_stage_tracking调用完成")
                
                return {
                    "success": True,
                    "wasm_bytes": wasm_bytes,
                    "code_hash": code_hash,
                    "cached": False
                }
                
        except Exception as e:
            # 结束wasm_compile阶段统计（异常情况）
            request_bytes = len(source_code.encode('utf-8'))
            error_result = {
                "success": False,
                "error": f"编译失败: {str(e)}",
                "wasm_bytes": None
            }
            response_bytes = len(json.dumps(error_result).encode('utf-8'))
            logger.info(f"[统计验证] 异常情况 - 准备结束wasm_compile阶段统计 - 请求字节: {request_bytes}, 响应字节: {response_bytes}")
            logger.info(f"[统计验证] 异常情况 - 调用end_stage_tracking - 开始时间: {compile_start_time}")
            end_stage_tracking("wasm_compile", compile_start_time, request_bytes, response_bytes, 1)
            logger.info(f"[统计验证] 异常情况 - end_stage_tracking调用完成")
            
            error_msg = f"编译失败: {str(e)}"
            logger.error(error_msg)
            return error_result
    
    def _create_cargo_toml(self) -> str:
        """创建Cargo.toml文件"""
        return """[package]
name = "dynamic_wasm"
version = "0.1.0"
edition = "2021"

[lib]
crate-type = ["cdylib"]

[dependencies]
serde = { version = "1.0", features = ["derive"] }
serde_json = "1.0"
"""
    
    def _create_lib_rs(self, source_code: str) -> str:
        """创建lib.rs文件"""
        # 清理用户代码中的重复导入
        cleaned_source = self.import_manager.clean_code_imports(source_code)
        
        # 获取标准导入
        standard_imports = self.import_manager.get_standard_template_imports()
        
        # 解析用户代码中的导入
        user_imports = self.import_manager.parse_imports_from_code(cleaned_source)
        
        # 合并导入
        all_imports = self.import_manager.merge_imports(standard_imports, user_imports)
        
        # 生成导入语句
        import_statements = self.import_manager.generate_import_statements(all_imports)
        
        # 移除用户代码中的导入语句（已经在上面处理了）
        user_code_without_imports = re.sub(r'use\s+[^;]+;', '', cleaned_source)
        user_code_without_imports = re.sub(r'\n\s*\n\s*\n', '\n\n', user_code_without_imports)
        
        return f"""{import_statements}

// 外部函数声明 - 这些将由Python端的Host Functions实现
extern "C" {{
    fn call_mcp_tool_host(tool_name_ptr: *const u8, tool_name_len: u32, 
                     parameters_ptr: *const u8, parameters_len: u32, 
                     response_ptr: *mut u8, response_len_ptr: *mut u32) -> i32;
    fn malloc(size: u32) -> *mut u8;
    fn free(ptr: *mut u8);
}}

// MCP工具调用错误类型
#[derive(Debug)]
pub enum McpError {{
    ToolCallFailed(String),
    InvalidResponse(String),
    MemoryError(String),
}}

// 实现 Display trait 以便能够格式化错误信息
impl std::fmt::Display for McpError {{
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {{
        match self {{
            McpError::ToolCallFailed(msg) => write!(f, "Tool call failed: {{}}", msg),
            McpError::InvalidResponse(msg) => write!(f, "Invalid response: {{}}", msg),
            McpError::MemoryError(msg) => write!(f, "Memory error: {{}}", msg),
        }}
    }}
}}

// 使用HashMap作为统一的响应结构

// 内存边界检查函数
#[no_mangle]
pub extern "C" fn check_memory_bounds(ptr: *const u8, len: usize) -> i32 {{
    unsafe {{
        if ptr.is_null() {{
            return 0; // 空指针
        }}
        
        // 这里可以添加更复杂的内存边界检查
        // 目前只是简单的空指针检查
        1 // 有效
    }}
}}

// 安全的结果存储结构 - 使用Rust标准内存管理
struct SafeResult {{
    data: Vec<u8>,  // 使用Vec而不是原始指针
}}

// 实现 Send 和 Sync trait 以支持线程安全
unsafe impl Send for SafeResult {{}}
unsafe impl Sync for SafeResult {{}}

impl SafeResult {{
    fn new(data: String) -> Option<Self> {{
        let len = data.len();
        if len > 1024 * 1024 {{
            return None; // 数据太大
        }}
        
        // 使用Vec::from将String转换为Vec<u8>
        let data_vec = data.into_bytes();
        
        Some(SafeResult {{ data: data_vec }})
    }}
    
    fn get_ptr(&self) -> *const u8 {{
        self.data.as_ptr()
    }}
    
    fn get_len(&self) -> usize {{
        self.data.len()
    }}
    
    fn get_data(&self) -> &[u8] {{
        &self.data
    }}
}}

// 不再需要手动实现Drop，Vec会自动管理内存

// 线程安全的结果存储
use std::sync::Mutex;
static RESULT_STORAGE: Mutex<Option<SafeResult>> = Mutex::new(None);

// 导出函数供WASM调用
#[no_mangle]
pub extern "C" fn execute(input_ptr: *const u8, input_len: usize) -> i32 {{
    // 输入验证
    if input_ptr.is_null() || input_len == 0 {{
        match RESULT_STORAGE.lock() {{
            Ok(mut storage) => {{
                *storage = None;
            }},
            Err(_) => {{}}
        }}
        return 1; // 返回长度1
    }}
    
    // 检查输入长度是否合理
    if input_len > 1024 * 1024 {{
        match RESULT_STORAGE.lock() {{
            Ok(mut storage) => {{
                *storage = None;
            }},
            Err(_) => {{}}
        }}
        return 1; // 返回长度1
    }}
    
    let input = unsafe {{
        std::slice::from_raw_parts(input_ptr, input_len)
    }};
    
    let input_str = match std::str::from_utf8(input) {{
        Ok(s) => s,
        Err(_) => {{
            match RESULT_STORAGE.lock() {{
                Ok(mut storage) => {{
                    *storage = None;
                }},
                Err(_) => {{}}
            }}
            return 1; // 返回长度1
        }}
    }};
    
    let result = match execute_internal(input_str) {{
        Ok(response) => {{
            match serde_json::to_string(&response) {{
                Ok(json_str) => {{
                    if json_str.len() > 1024 * 1024 {{
                        "{{}}".to_string()
                    }} else {{
                        json_str
                    }}
                }},
                Err(_) => "{{}}".to_string()
            }}
        }},
        Err(e) => {{
            let mut error_response = HashMap::new();
            error_response.insert("success".to_string(), serde_json::Value::Bool(false));
            error_response.insert("error".to_string(), serde_json::Value::String(e));
            error_response.insert("done".to_string(), serde_json::Value::Bool(true));
            match serde_json::to_string(&error_response) {{
                Ok(json_str) => {{
                    if json_str.len() > 1024 * 1024 {{
                        "{{}}".to_string()
                    }} else {{
                        json_str
                    }}
                }},
                Err(_) => "{{}}".to_string()
            }}
        }}
    }};
    
    // 使用安全的结果存储机制
    match RESULT_STORAGE.lock() {{
        Ok(mut storage) => {{
            // 清理之前的结果
            *storage = None;
            
            // 创建新的安全结果
            if let Some(safe_result) = SafeResult::new(result) {{
                *storage = Some(safe_result);
                return storage.as_ref().unwrap().get_len() as i32;
            }} else {{
                // 如果创建失败，返回错误
                return -1;
            }}
        }},
        Err(_) => {{
            // 锁获取失败
            return -1;
        }}
    }}
}}

// 获取结果字符串
#[no_mangle]
pub extern "C" fn get_result() -> *const u8 {{
    match RESULT_STORAGE.lock() {{
        Ok(storage) => {{
            match storage.as_ref() {{
                Some(safe_result) => safe_result.get_ptr(),
                None => std::ptr::null(),
            }}
        }},
        Err(_) => std::ptr::null(),
    }}
}}

// 清理结果存储
#[no_mangle]
pub extern "C" fn cleanup_result() -> i32 {{
    match RESULT_STORAGE.lock() {{
        Ok(mut storage) => {{
            *storage = None;
            1 // 成功
        }},
        Err(_) => 0, // 失败
    }}
}}

// 内部执行函数
fn execute_internal(input: &str) -> Result<HashMap<String, serde_json::Value>, String> {{
    // 输入验证
    if input.is_empty() {{
        return Err("输入参数为空".to_string());
    }}
    
    if input.len() > 1024 * 1024 {{
        return Err("输入参数过大".to_string());
    }}
    
    // 解析输入参数，使用更安全的错误处理
    let request: serde_json::Value = match serde_json::from_str(input) {{
        Ok(value) => value,
        Err(e) => {{
            return Err(format!("解析输入参数失败: {{}}", e));
        }}
    }};
    
    // 执行业务逻辑
    let mut result = HashMap::new();
    
    // 添加调试信息（限制大小）
    let debug_input = if input.len() > 1000 {{
        format!("{{}}...", &input[..1000])
    }} else {{
        input.to_string()
    }};
    
    result.insert("debug_input".to_string(), serde_json::Value::String(debug_input));
    
    // 安全地克隆request，避免内存问题
    match serde_json::to_string(&request) {{
        Ok(request_str) => {{
            match serde_json::from_str::<serde_json::Value>(&request_str) {{
                Ok(cloned_request) => {{
                    result.insert("debug_parsed".to_string(), cloned_request);
                }},
                Err(_) => {{
                    result.insert("debug_parsed".to_string(), serde_json::Value::String("解析失败".to_string()));
                }}
            }}
        }},
        Err(_) => {{
            result.insert("debug_parsed".to_string(), serde_json::Value::String("序列化失败".to_string()));
        }}
    }}
    
    // 为用户代码提供简化的MCP工具调用接口
    fn call_mcp_tool(tool_name: &str, parameters: &serde_json::Value) -> Result<serde_json::Value, McpError> {{
        unsafe {{
            // 准备工具名称
            let tool_name_bytes = tool_name.as_bytes();
            let tool_name_ptr = tool_name_bytes.as_ptr();
            let tool_name_len = tool_name_bytes.len() as u32;
            
            // 准备参数JSON - 与SessionManager.call_tool的parameters格式保持一致
            let parameters_json = match serde_json::to_string(parameters) {{
                Ok(json_str) => {{
                    if json_str.len() > 1024 * 1024 {{
                        return Err(McpError::MemoryError("参数JSON过大".to_string()));
                    }}
                    json_str
                }},
                Err(e) => {{
                    return Err(McpError::InvalidResponse(format!("参数序列化失败: {{}}", e)));
                }}
            }};
            let parameters_bytes = parameters_json.as_bytes();
            let parameters_ptr = parameters_bytes.as_ptr();
            let parameters_len = parameters_bytes.len() as u32;
            
            // 使用Vec来管理响应缓冲区，避免手动内存管理
            let mut response_buffer = vec![0u8; 64 * 1024];
            let mut response_len = 0u32;
            let response_len_ptr = &mut response_len as *mut u32;
            
            // 调用Host Function
            let result = call_mcp_tool_host(tool_name_ptr, tool_name_len, parameters_ptr, parameters_len, 
                                          response_buffer.as_mut_ptr(), response_len_ptr);
            
            if result == 0 {{
                return Err(McpError::ToolCallFailed("MCP工具调用失败".to_string()));
            }}
            
            // 读取响应数据
            if response_len > 0 && response_len <= response_buffer.len() as u32 {{
                let response_bytes = &response_buffer[..response_len as usize];
                let response_str = String::from_utf8_lossy(response_bytes);
                
                // 解析JSON响应 - 返回SessionManager.call_tool的实际结果
                match serde_json::from_str::<serde_json::Value>(&response_str) {{
                    Ok(response_value) => {{
                        // SessionManager.call_tool返回的是MCP工具的实际结果，不是包装格式
                        // 直接返回解析后的值
                        Ok(response_value)
                    }},
                    Err(e) => Err(McpError::InvalidResponse(format!("无法解析响应JSON: {{}}", e)))
                }}
            }} else {{
                Err(McpError::InvalidResponse("响应数据长度无效".to_string()))
            }}
        }}
    }}
    
    // 用户代码
{self._format_user_code(user_code_without_imports)}
    
    // 确保result包含必要的字段
    if !result.contains_key("done") {{
        result.insert("done".to_string(), serde_json::Value::Bool(true));
    }}
    if !result.contains_key("success") {{
        result.insert("success".to_string(), serde_json::Value::Bool(true));
    }}
    
    Ok(result)
}}
"""
    
    async def _compile_to_wasm(self, temp_dir: str) -> bytes:
        """编译为WebAssembly"""
        try:
            timeout_s = _cargo_build_timeout_seconds()
            t0 = time.perf_counter()
            progress = (
                f"[CompilationEngine] cargo build --release wasm32-unknown-unknown "
                f"starting (cwd={temp_dir}, timeout_s={int(timeout_s)})"
            )
            opts: list[str] = []
            if _toolpro_env_flag("TOOLPRO_CARGO_STREAM_OUTPUT"):
                opts.append("stream->stderr")
            if _toolpro_env_flag("TOOLPRO_CARGO_BUILD_VERBOSE"):
                opts.append("cargo -v")
            if opts:
                progress += f" [{'+'.join(opts)}]"
            logger.warning(progress)
            print(progress, flush=True, file=sys.stderr)

            try:
                result = _run_cargo_wasm32_release_build(temp_dir, timeout_s)
            except subprocess.TimeoutExpired as te:
                elapsed = time.perf_counter() - t0
                msg = (
                    f"cargo build 超时（>{int(timeout_s)}s，已运行 {elapsed:.1f}s）。"
                    f"可设置环境变量 TOOLPRO_CARGO_BUILD_TIMEOUT 延长等待（秒）。"
                )
                logger.error(msg)
                print(f"[CompilationEngine] {msg}", flush=True, file=sys.stderr)
                raise Exception(msg) from te

            elapsed = time.perf_counter() - t0
            done = (
                f"[CompilationEngine] cargo finished returncode={result.returncode} "
                f"elapsed_s={elapsed:.1f}"
            )
            logger.warning(done)
            print(done, flush=True, file=sys.stderr)

            if result.returncode != 0:
                error_msg = f"编译失败: {_format_cargo_process_failure(result)}"
                logger.error(error_msg)
                raise Exception(error_msg)
            
            # 读取生成的wasm文件
            wasm_path = os.path.join(
                temp_dir, 
                "target", 
                "wasm32-unknown-unknown", 
                "release", 
                "dynamic_wasm.wasm"
            )
            
            if not os.path.exists(wasm_path):
                release_dir = os.path.join(
                    temp_dir, "target", "wasm32-unknown-unknown", "release"
                )
                if os.path.isdir(release_dir):
                    names = os.listdir(release_dir)
                    hint = f"release 目录内文件（前 50 项）: {names[:50]!r}"
                else:
                    hint = f"release 目录不存在: {release_dir!r}"
                raise Exception(f"Wasm文件未生成，路径: {wasm_path}\n{hint}")
            
            # 直接读取生成的wasm文件，不使用wasm-bindgen
            with open(wasm_path, "rb") as f:
                wasm_bytes = f.read()
            
            logger.info(f"编译成功，生成Wasm文件大小: {len(wasm_bytes)} 字节")
            logger.info(f"[统计验证] _compile_to_wasm方法执行完成，准备返回wasm_bytes")
            return wasm_bytes
            
        except Exception as e:
            logger.error(f"编译WebAssembly失败: {e}")
            raise
    
    
    def get_cache_stats(self) -> Dict[str, Any]:
        """获取缓存统计信息"""
        template_stats = self.get_template_cache_stats()
        return {
            "regular_cache_size": len(self.compilation_cache),
            "regular_cache_bytes": sum(len(wasm) for wasm in self.compilation_cache.values()),
            "template_cache_stats": template_stats,
            "cache_hit_rate": 0.0  # 可以添加命中率统计
        }
    
    def clear_cache(self):
        """清空编译缓存"""
        self.compilation_cache.clear()
        self.clear_template_cache()
        logger.info("所有编译缓存已清空")
    
    def _format_user_code(self, user_code: str) -> str:
        """格式化用户代码，确保正确的缩进和语法"""
        if not user_code.strip():
            return "    // 没有用户代码"
        
        # 自动修复serde_json::Value::String()类型错误
        user_code = self._fix_string_literal_errors(user_code)
        
        # 移除用户代码中的return语句，因为函数会自动返回result
        user_code = re.sub(r'\breturn\s*;', '', user_code)
        user_code = re.sub(r'\breturn\s+[^;]+;', '', user_code)
        
        # 确保用户代码有正确的缩进
        lines = user_code.split('\n')
        indented_lines = []
        for line in lines:
            if line.strip():  # 非空行
                if not line.startswith('    '):  # 如果没有缩进
                    indented_lines.append('    ' + line)
                else:
                    indented_lines.append(line)
            else:
                indented_lines.append(line)
        
        return '\n'.join(indented_lines)
    
    def _fix_string_literal_errors(self, code: str) -> str:
        """
        使用AST分析来检测和修复serde_json::Value::String()类型错误
        """
        lines = code.split('\n')
        fixed_lines = []
        changes_made = False
        
        for i, line in enumerate(lines):
            # 检测模式：查找所有 serde_json::Value::String 调用
            if 'serde_json::Value::String(' in line and '"' in line:
                # 检查是否是字符串字面量而不是变量
                if re.search(r'serde_json::Value::String\("[^"]+"\)', line):
                    # 修复这一行
                    fixed_line = re.sub(
                        r'serde_json::Value::String\("([^"]+)"\)',
                        r'serde_json::Value::String("\1".to_string())',
                        line
                    )
                    if fixed_line != line:
                        fixed_lines.append(fixed_line)
                        changes_made = True
                        logger.info(f"自动修复字符串字面量类型错误: 第{i+1}行")
                        continue
            
            fixed_lines.append(line)
        
        if changes_made:
            logger.info("已自动修复serde_json::Value::String()类型错误")
        
        return '\n'.join(fixed_lines)
    
    # ==================== 模板缓存系统 ====================
    
    def _load_template_cache(self):
        """加载模板缓存"""
        try:
            cache_file = self.template_cache_dir / "cache_index.json"
            if cache_file.exists():
                with open(cache_file, 'r', encoding='utf-8') as f:
                    self.template_cache = json.load(f)
                logger.info(f"已加载 {len(self.template_cache)} 个模板缓存")
            else:
                logger.info("模板缓存文件不存在，将创建新的缓存")
        except Exception as e:
            logger.error(f"加载模板缓存失败: {e}")
            self.template_cache = {}
    
    def _save_template_cache(self):
        """保存模板缓存索引"""
        try:
            cache_file = self.template_cache_dir / "cache_index.json"
            with open(cache_file, 'w', encoding='utf-8') as f:
                json.dump(self.template_cache, f, ensure_ascii=False, indent=2)
            logger.info("模板缓存索引已保存")
        except Exception as e:
            logger.error(f"保存模板缓存失败: {e}")
    
    def extract_mcp_call_signature(self, code: str) -> Optional[str]:
        """从Rust代码中提取MCP函数调用签名，只返回单个工具调用"""
        # 查找所有 mcp_ 开头的函数调用
        patterns = [
            r"mcp_[a-zA-Z0-9_]+\s*\(",  # mcp_function_name(
            r"call_mcp_tool\s*\(\s*[\"']mcp_[a-zA-Z0-9_]+[\"']",  # call_mcp_tool("mcp_function_name"
        ]
        
        found_functions = set()
        
        for pattern in patterns:
            matches = re.finditer(pattern, code)
            for match in matches:
                func_call = match.group(0)
                if "call_mcp_tool" in func_call:
                    # 提取引号中的函数名
                    name_match = re.search(r'["\'](mcp_[a-zA-Z0-9_]+)["\']', func_call)
                    if name_match:
                        found_functions.add(name_match.group(1))
                else:
                    # 直接提取函数名
                    func_name = func_call.split("(")[0].strip()
                    found_functions.add(func_name)
        
        # 如果找到多个不同的MCP工具调用，返回None（复杂任务）
        if len(found_functions) > 1:
            logger.info(f"检测到多个MCP工具调用: {found_functions}，使用常规编译")
            return None
        
        # 如果只找到一个MCP工具调用，返回它
        if len(found_functions) == 1:
            return list(found_functions)[0]
        
        return None
    
    def make_semantic_key(self, func_name: str) -> str:
        """生成语义键"""
        return hashlib.sha256(func_name.encode()).hexdigest()
    
    
    def extract_template_parameters(self, code: str) -> Dict[str, Any]:
        """从代码中提取参数模式"""
        params = {}
        
        # 查找数字字面量
        number_matches = re.findall(r'\b(\d+)\b', code)
        if number_matches:
            params['numeric_literals'] = number_matches
        
        # 查找字符串字面量
        string_matches = re.findall(r'"([^"]*)"', code)
        if string_matches:
            params['string_literals'] = string_matches
        
        # 查找变量赋值
        var_matches = re.findall(r'let\s+(\w+)\s*=\s*([^;]+);', code)
        if var_matches:
            params['variables'] = dict(var_matches)
        
        return params
    
    def create_template_from_code(self, code: str, func_name: str) -> str:
        """将代码转换为模板，替换参数为占位符"""
        template_code = code
        
        # 替换数字字面量为占位符
        number_placeholders = {}
        number_matches = re.finditer(r'\b(\d+)\b', template_code)
        for i, match in enumerate(number_matches):
            placeholder = f"__NUM_{i}__"
            number_placeholders[placeholder] = match.group(1)
            template_code = template_code.replace(match.group(1), placeholder, 1)
        
        # 替换字符串字面量为占位符
        string_placeholders = {}
        string_matches = re.finditer(r'"([^"]*)"', template_code)
        for i, match in enumerate(string_matches):
            placeholder = f"__STR_{i}__"
            string_placeholders[placeholder] = match.group(1)
            template_code = template_code.replace(f'"{match.group(1)}"', placeholder, 1)
        
        return template_code, {
            'number_placeholders': number_placeholders,
            'string_placeholders': string_placeholders
        }
    
    def inject_parameters(self, template_code: str, parameters: Dict[str, Any]) -> str:
        """向模板注入参数"""
        injected_code = template_code
        
        # 注入数字参数
        if 'numeric_literals' in parameters:
            for i, value in enumerate(parameters['numeric_literals']):
                placeholder = f"__NUM_{i}__"
                injected_code = injected_code.replace(placeholder, str(value))
        
        # 注入字符串参数
        if 'string_literals' in parameters:
            for i, value in enumerate(parameters['string_literals']):
                placeholder = f"__STR_{i}__"
                injected_code = injected_code.replace(placeholder, f'"{value}"')
        
        return injected_code
    
    def get_template_cache_path(self, semantic_key: str) -> Path:
        """获取模板缓存路径"""
        return self.template_cache_dir / semantic_key
    
    def cache_template(self, semantic_key: str, func_name: str, template_code: str, 
                      wasm_bytes: bytes, parameters: Dict[str, Any]):
        """缓存模板"""
        try:
            template_dir = self.get_template_cache_path(semantic_key)
            template_dir.mkdir(exist_ok=True)
            
            # 保存模板代码
            template_file = template_dir / "template.rs"
            with open(template_file, 'w', encoding='utf-8') as f:
                f.write(template_code)
            
            # 保存编译后的WASM
            wasm_file = template_dir / "compiled.wasm"
            with open(wasm_file, 'wb') as f:
                f.write(wasm_bytes)
            
            # 保存参数模式
            params_file = template_dir / "parameters.json"
            with open(params_file, 'w', encoding='utf-8') as f:
                json.dump(parameters, f, ensure_ascii=False, indent=2)
            
            # 更新缓存索引
            self.template_cache[semantic_key] = {
                'func_name': func_name,
                'template_path': str(template_file),
                'wasm_path': str(wasm_file),
                'parameters_path': str(params_file),
                'created_at': datetime.now().isoformat(),
                'usage_count': 0
            }
            
            self._save_template_cache()
            logger.info(f"模板已缓存: {func_name} -> {semantic_key[:8]}")
            
        except Exception as e:
            logger.error(f"缓存模板失败: {e}")
    
    def get_cached_template(self, semantic_key: str) -> Optional[Dict[str, Any]]:
        """获取缓存的模板"""
        if semantic_key not in self.template_cache:
            return None
        
        template_info = self.template_cache[semantic_key]
        
        # 检查文件是否存在
        wasm_path = Path(template_info['wasm_path'])
        if not wasm_path.exists():
            logger.warning(f"模板WASM文件不存在: {wasm_path}")
            return None
        
        template_path = Path(template_info['template_path'])
        if not template_path.exists():
            logger.warning(f"模板代码文件不存在: {template_path}")
            return None
        
        # 更新使用计数
        template_info['usage_count'] += 1
        self._save_template_cache()
        
        return template_info
    
    async def compile_with_template(self, source_code: str, semantic_info: Dict[str, Any]) -> Dict[str, Any]:
        """使用模板进行编译"""
        # 提取MCP函数签名
        func_name = self.extract_mcp_call_signature(source_code)
        if not func_name:
            logger.info("未检测到单个MCP函数调用，使用常规编译")
            return None
        
        semantic_key = self.make_semantic_key(func_name)
        logger.info(f"检测到单个MCP函数: {func_name}, 语义键: {semantic_key[:8]}")
        
        # 检查是否有缓存的模板
        cached_template = self.get_cached_template(semantic_key)
        if cached_template:
            logger.info(f"命中模板缓存: {func_name}")
            
            # 读取缓存的WASM
            try:
                with open(cached_template['wasm_path'], 'rb') as f:
                    wasm_bytes = f.read()
                
                # 读取参数模式
                with open(cached_template['parameters_path'], 'r', encoding='utf-8') as f:
                    template_params = json.load(f)
                
                # 提取当前代码的参数
                current_params = self.extract_template_parameters(source_code)
                
                # 如果参数相同，直接返回缓存的WASM
                if self._parameters_match(template_params, current_params):
                    logger.info("参数匹配，直接使用缓存WASM")
                    return {
                        "success": True,
                        "wasm_bytes": wasm_bytes,
                        "code_hash": semantic_key,
                        "cached": True,
                        "template_hit": True,
                        "func_name": func_name
                    }
                else:
                    # 占位符注入对「字面量数量/顺序变化」极易破坏源码（曾出现 format! 残片导致编译失败）。
                    # 宁可走完整重编译，也不做不可靠的字符串替换。
                    logger.info(
                        "参数不匹配：跳过模板参数注入，回退完整重编译 "
                        f"(func={func_name})"
                    )
                    return None
                    
            except Exception as e:
                logger.error(f"读取缓存模板失败: {e}")
                return None
        
        # 没有缓存模板，创建新模板
        logger.info(f"创建新模板: {func_name}")
        
        # 开始wasm_compile阶段统计（新模板创建路径）
        logger.info(f"[统计验证] 开始新模板创建wasm_compile阶段统计 - 模块: {semantic_info.get('module_id', 'unknown')}")
        compile_start_time = start_stage_tracking("wasm_compile")
        logger.info(f"[统计验证] 新模板创建start_stage_tracking返回时间戳: {compile_start_time}")
        
        # 提取参数模式
        parameters = self.extract_template_parameters(source_code)
        
        # 创建模板代码
        template_code, placeholders = self.create_template_from_code(source_code, func_name)
        
        # 注入参数到模板代码中
        injected_code = self.inject_parameters(template_code, parameters)
        
        # 编译模板
        try:
            with self._temporary_workspace() as temp_dir:
                # 创建Cargo.toml文件
                cargo_toml = self._create_cargo_toml()
                with open(os.path.join(temp_dir, "Cargo.toml"), "w", encoding='utf-8') as f:
                    f.write(cargo_toml)
                
                # 创建lib.rs文件（使用注入参数后的代码）
                lib_rs_content = self._create_lib_rs(injected_code)
                os.makedirs(os.path.join(temp_dir, "src"), exist_ok=True)
                with open(os.path.join(temp_dir, "src", "lib.rs"), "w", encoding='utf-8') as f:
                    f.write(lib_rs_content)
                
                # 编译为WebAssembly
                wasm_bytes = await self._compile_to_wasm(temp_dir)
                
                # 缓存模板（使用原始模板代码和参数）
                self.cache_template(semantic_key, func_name, template_code, wasm_bytes, parameters)
                
                # 结束wasm_compile阶段统计（新模板创建路径）
                request_bytes = len(source_code.encode('utf-8'))
                # 创建一个可序列化的响应对象来计算字节数，排除wasm_bytes字段
                serializable_result = {
                    "success": True,
                    "code_hash": semantic_key,
                    "cached": False,
                    "template_hit": False,
                    "new_template": True
                }
                response_bytes = len(json.dumps(serializable_result).encode('utf-8'))
                logger.info(f"[统计验证] 新模板创建准备结束wasm_compile阶段统计 - 请求字节: {request_bytes}, 响应字节: {response_bytes}")
                logger.info(f"[统计验证] 新模板创建调用end_stage_tracking - 开始时间: {compile_start_time}")
                end_stage_tracking("wasm_compile", compile_start_time, request_bytes, response_bytes, 1)
                logger.info(f"[统计验证] 新模板创建end_stage_tracking调用完成")
                
                return {
                    "success": True,
                    "wasm_bytes": wasm_bytes,
                    "code_hash": semantic_key,
                    "cached": False,
                    "template_hit": False,
                    "func_name": func_name,
                    "new_template": True
                }
                
        except Exception as e:
            logger.error(f"模板编译失败: {e}")
            # 结束wasm_compile阶段统计（异常情况）
            request_bytes = len(source_code.encode('utf-8'))
            error_result = {
                "success": False,
                "error": f"模板编译失败: {str(e)}",
                "wasm_bytes": None
            }
            response_bytes = len(json.dumps(error_result).encode('utf-8'))
            logger.info(f"[统计验证] 新模板创建异常情况 - 准备结束wasm_compile阶段统计 - 请求字节: {request_bytes}, 响应字节: {response_bytes}")
            logger.info(f"[统计验证] 新模板创建异常情况 - 调用end_stage_tracking - 开始时间: {compile_start_time}")
            end_stage_tracking("wasm_compile", compile_start_time, request_bytes, response_bytes, 1)
            logger.info(f"[统计验证] 新模板创建异常情况 - end_stage_tracking调用完成")
            return None
    
    def _parameters_match(self, template_params: Dict[str, Any], current_params: Dict[str, Any]) -> bool:
        """检查参数是否匹配（两侧须同构；一侧缺键与另一侧有键视为不匹配）。"""
        for field in ("numeric_literals", "string_literals", "variables"):
            if template_params.get(field) != current_params.get(field):
                return False
        return True
    
    def get_template_cache_stats(self) -> Dict[str, Any]:
        """获取模板缓存统计信息"""
        total_size = 0
        for template_info in self.template_cache.values():
            wasm_path = Path(template_info['wasm_path'])
            if wasm_path.exists():
                total_size += wasm_path.stat().st_size
        
        return {
            "template_count": len(self.template_cache),
            "total_size_bytes": total_size,
            "cache_dir": str(self.template_cache_dir),
            "templates": list(self.template_cache.keys())
        }
    
    def clear_template_cache(self):
        """清空模板缓存"""
        try:
            if self.template_cache_dir.exists():
                shutil.rmtree(self.template_cache_dir)
                self.template_cache_dir.mkdir(exist_ok=True)
            
            self.template_cache.clear()
            self._save_template_cache()
            logger.info("模板缓存已清空")
        except Exception as e:
            logger.error(f"清空模板缓存失败: {e}")
