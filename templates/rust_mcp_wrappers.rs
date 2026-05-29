use serde::{Deserialize, Serialize};
use std::collections::HashMap;

// 外部函数声明 - 这些将由Python端的Host Functions实现
extern "C" {
    fn call_mcp_tool_host(tool_name_ptr: *const u8, tool_name_len: u32, parameters_ptr: *const u8, parameters_len: u32, response_ptr: *mut u8, response_len_ptr: *mut u32) -> i32;
    fn malloc(size: u32) -> *mut u8;
    fn free(ptr: *mut u8);
}

// MCP工具调用错误类型
#[derive(Debug)]
pub enum McpError {
    ToolCallFailed(String),
    InvalidResponse(String),
    MemoryError(String),
}

// 实现 Display trait 以便能够格式化错误信息
impl std::fmt::Display for McpError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            McpError::ToolCallFailed(msg) => write!(f, "MCP tool call failed: {}", msg),
            McpError::InvalidResponse(msg) => write!(f, "Invalid response: {}", msg),
            McpError::MemoryError(msg) => write!(f, "Memory error: {}", msg),
        }
    }
}

// MCP工具调用函数
pub fn call_mcp_tool(tool_name: &str, parameters: &serde_json::Value) -> Result<serde_json::Value, McpError> {
    unsafe {
        let tool_name_bytes = tool_name.as_bytes();
        let tool_name_ptr = tool_name_bytes.as_ptr();
        let tool_name_len = tool_name_bytes.len() as u32;
        
        let parameters_json = serde_json::to_string(parameters).unwrap_or_else(|_| "{}".to_string());
        let parameters_bytes = parameters_json.as_bytes();
        let parameters_ptr = parameters_bytes.as_ptr();
        let parameters_len = parameters_bytes.len() as u32;
        
        let response_buffer_size = 64 * 1024;
        let response_ptr = malloc(response_buffer_size);
        if response_ptr.is_null() {
            return Err(McpError::MemoryError("Failed to allocate response buffer".to_string()));
        }
        
        let mut response_len = 0u32;
        let response_len_ptr = &mut response_len as *mut u32;
        
        let result = call_mcp_tool_host(tool_name_ptr, tool_name_len, parameters_ptr, parameters_len, response_ptr, response_len_ptr);
        
        if result == 0 {
            free(response_ptr);
            return Err(McpError::ToolCallFailed("MCP tool call failed".to_string()));
        }
        
        if response_len > 0 && response_len <= response_buffer_size {
            let response_bytes = std::slice::from_raw_parts(response_ptr, response_len as usize);
            let response_str = String::from_utf8_lossy(response_bytes);
            
            match serde_json::from_str::<serde_json::Value>(&response_str) {
                Ok(response_value) => {
                    free(response_ptr);
                    Ok(response_value)
                },
                Err(e) => {
                    free(response_ptr);
                    Err(McpError::InvalidResponse(format!("Failed to parse response JSON: {}", e)))
                }
            }
        } else {
            free(response_ptr);
            Err(McpError::InvalidResponse("Invalid response data length".to_string()))
        }
    }
}

// 导出函数供WASM运行时调用
#[no_mangle]
pub extern "C" fn execute(input_ptr: *const u8, input_len: u32) -> *mut u8 {
    unsafe {
        let input_bytes = std::slice::from_raw_parts(input_ptr, input_len as usize);
        let input_str = String::from_utf8_lossy(input_bytes);
        
        let result = execute_internal(&input_str);
        let result_json = match result {
            Ok(data) => serde_json::to_string(&data).unwrap_or_else(|_| "{}".to_string()),
            Err(e) => serde_json::to_string(&HashMap::from([("error", e)])).unwrap_or_else(|_| "{}".to_string())
        };
        
        let result_bytes = result_json.into_bytes();
        let result_ptr = malloc(result_bytes.len() as u32);
        if !result_ptr.is_null() {
            std::ptr::copy_nonoverlapping(result_bytes.as_ptr(), result_ptr, result_bytes.len());
        }
        result_ptr
    }
}

    // 内部执行函数
    fn execute_internal(input: &str) -> Result<HashMap<String, serde_json::Value>, String> {
        // 解析输入参数
        let request: serde_json::Value = serde_json::from_str(input)
            .map_err(|e| format!("Failed to parse input parameters: {}", e))?;
        
        // 执行业务逻辑
        let mut result = HashMap::new();
        
        {rust_code}
        
        // 确保result包含必要的字段
        if !result.contains_key("done") {
            result.insert("done".to_string(), serde_json::Value::Bool(true));
        }
        if !result.contains_key("success") {
            result.insert("success".to_string(), serde_json::Value::Bool(true));
        }
        
        Ok(result)
    }
