"""
代码生成器
使用LLM根据自然语言查询和API规范生成WebAssembly代码
"""

import openai
import logging
import subprocess
import tempfile
import os
import hashlib
from typing import Dict, Any, Optional, List
import json
from datetime import datetime
from config import Config
from core.path_utils import PathUtils

logger = logging.getLogger(__name__)

class CodeGenerator:
    """代码生成器"""
    
    def __init__(self, model: str = None):
        self.model = model or Config.LLM_MODEL
        llm_config = Config.get_llm_config()
        self.client = openai.OpenAI(
            base_url=llm_config["base_url"],
            api_key=llm_config["api_key"]  
        )
        # 添加失败尝试历史记录
        self.failed_attempts: Dict[str, List[Dict[str, Any]]] = {}
        self.error_patterns: Dict[str, int] = {}
        
    async def generate_code(self, 
                          query: str) -> Dict[str, Any]:
        """生成WebAssembly代码"""
        try:
            # 构建提示词
            prompt = self._build_prompt(query)
            
            # 调用LLM生成代码
            response = await self._call_llm(prompt)
            
            # 解析响应
            generated_code = self._extract_code_from_response(response)
            
            # 验证生成的代码
            self._validate_generated_code(generated_code)
            
            # 编译为WebAssembly
            wasm_bytes = await self._compile_to_wasm(generated_code)
            
            return {
                "source_code": generated_code,
                "wasm_bytes": wasm_bytes,
                "success": True
            }
            
        except Exception as e:
            logger.error(f"代码生成失败: {e}")
            # 记录失败尝试
            self._record_failed_attempt(query, str(e), "")
            return {
                "source_code": "",
                "wasm_bytes": b"",
                "success": False,
                "error": str(e)
            }
    
    def _build_prompt(self, query: str) -> str:
        """构建LLM提示词"""
        
        # 添加学习信息
        learning_info = self._build_learning_prompt_addition(query)
        
        prompt = f"""
你是一个专家级Rust程序员，专门编写能够编译为纯WebAssembly的代码。

⚠️ 重要警告：必须严格遵循以下约束，违反任何一条都会导致编译失败！

任务：根据用户查询，编写Rust代码来通过调用MCP工具来完成指定的操作，注意要考虑编写的代码是否符合被编译成wasm的规范。

用户查询：{query}

{learning_info}

重要说明：
- 代码将被插入到execute_internal函数中
- 不需要编写use语句，这些会自动处理
- 不需要定义main函数或导出函数
- 直接编写业务逻辑代码
- 使用纯WASM环境，不使用wasm-bindgen
- 使用提供的MCP工具调用接口：call_mcp_tool(tool_name: &str, parameters: &serde_json::Value) -> Result<serde_json::Value, McpError>
- MCP工具调用返回的是SessionManager.call_tool的实际结果
- 生成的代码在语法中需要用到return的情景下都需要改为使用result.insert，例如不要使用result.success、result.error等result字段语法，只能使用result.insert(key, value)
- 构造函数需要String类型而非&str类型，例如Value::String("字符串字面量".to_string())
- serde_json::Value::Object 需要 serde_json::Map 类型，不是 std::collections::HashMap！
- 用 serde_json::json! 宏可以自动创建正确类型的Map。

警告：
- 不要直接使用"return;"或"return"语句，必须使用result.insert()方法设置结果
- if result == 0 是错误的， Result<Value, McpError> 不能与整数比较
- 相关返回结果使用 HashMap<String, Value>类型，相关代码部分不要使用serde_json::Map<String, Value>，如果有的话都需要进行类型转换

🔍 MCP工具调用要求：
- 根据传入的API Access Tasks信息，使用call_mcp_tool函数调用相应的MCP工具
- 每个API Access Task包含：mcp_tool_name（工具名称）和parameters（参数列表）
- 对于每个参数集合，调用call_mcp_tool(tool_name, &parameters)
- "has_dependency"和"dependency_api"解释了是否工具调用间存在依赖关系，帮助你理解执行的先后顺序
- 将MCP工具调用的结果整合到最终的结果中
- MCP工具调用返回的Result<serde_json::Value, McpError>需要正确处理：
  - Ok(response) 包含SessionManager.call_tool的实际结果
  - Err(error) 包含McpError类型的错误信息

📝 读写标记要求（重要）：
- 必须为每个MCP工具调用添加读写标记注释
- 如果MCP工具调用是读取操作（如查询、获取数据），在调用前添加：// @READ_OPERATION
- 如果MCP工具调用是写入操作（如创建、更新、删除数据），在调用前添加：// @WRITE_OPERATION

⚠️ 不能使用的语法（违反将导致编译失败）：
- ❌ 外部HTTP库、result.field=语法、return语句、模拟响应
- ❌ serde_json::Number::from(f64) - 使用serde_json::Value::from(f64)替代
- ❌ serde_json::Value::String("字面量") - 必须使用serde_json::Value::String("字面量".to_string())
- ❌ 临时值借用错误 - 禁止使用 &vec![]、&String::new() 等临时值引用
- ❌ 悬垂引用 - 禁止在unwrap_or()中使用临时值的引用

✅ 必须使用：
- call_mcp_tool()等MCP工具调用接口
- result.insert()方法设置结果
- serde_json::Value::String("文本".to_string()) 或 String::from("文本")
- serde_json::Value::from(f64) 处理数值

🦀 Rust内存安全规则（必须严格遵守）：
1. **禁止临时值借用**：
   ❌ 错误：`let users = data.unwrap_or(&vec![]);`
   ✅ 正确：`let users = data.unwrap_or(&[]);` 或 `let users = data.cloned().unwrap_or_default();`

2. **数组/向量处理**：
   ❌ 错误：`let arr = json.get("data").unwrap_or(&vec![]);`
   ✅ 正确：`let empty: &[Value] = &[]; let arr = json.get("data").unwrap_or(empty);`
   ✅ 正确：`let arr = json.get("data").and_then(|v| v.as_array()).cloned().unwrap_or_default();`

3. **字符串处理**：
   ❌ 错误：`let s = option.unwrap_or(&String::new());`
   ✅ 正确：`let s = option.unwrap_or("");` 或 `let s = option.unwrap_or_default();`

4. **Option/Result链式调用**：
   ✅ 推荐：使用 `.cloned().unwrap_or_default()` 而不是 `.unwrap_or(&临时值)`
   ✅ 推荐：使用 `.map(|x| x.clone()).unwrap_or_default()` 处理引用类型
   
5. **serde_json 约束**：
   ❌ 错误：`let empty: &[serde_json::Value] = &[];`
   ✅ 正确：`let empty: Vec<serde_json::Value> = Vec::new();`

代码生成前必须检查：
1. ✅ 使用了call_mcp_tool()等MCP工具调用接口
2. ✅ 使用了result.insert()而不是result.field = 
3. ✅ 没有使用return语句
4. ✅ 没有使用硬编码的模拟响应
5. ✅ 没有使用外部HTTP库
6. ✅ 实际调用了MCP工具
7. ✅ 设置了result["done"] = true
8. ✅ 正确处理f64到JSON数值的转换（使用serde_json::Value::from()或serde_json::json!()）
9. ✅ 为每个MCP工具调用添加了正确的读写标记（@READ_OPERATION 或 @WRITE_OPERATION）
10. ✅ 根据操作类型正确标记：读取操作用@READ_OPERATION，写入操作用@WRITE_OPERATION
11. ✅ 没有使用临时值借用（如&vec![]、&String::new()等）
12. ✅ 正确处理Option/Result链式调用，使用cloned().unwrap_or_default()
13. ✅ 数组/向量处理使用静态引用或克隆，避免悬垂引用
14. ✅ 字符串处理使用字面量或unwrap_or_default()，避免临时值引用
15. ✅ 所有 JSON 对象都使用 serde_json::Map<String, Value>

请只返回Rust代码，不要包含任何解释或注释。
"""
        return prompt
    
    async def _call_llm(self, prompt: str) -> str:
        """调用LLM生成代码"""
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": "你是一个专家级Rust程序员。"},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.1,
                max_tokens=2000
            )
            
            return response.choices[0].message.content
            
        except Exception as e:
            logger.error(f"LLM调用失败: {e}")
            raise
    
    def _extract_code_from_response(self, response: str) -> str:
        """从LLM响应中提取代码"""
        # 查找代码块
        lines = response.split('\n')
        code_lines = []
        in_code_block = False
        
        for line in lines:
            if line.strip().startswith('```rust') or line.strip().startswith('```'):
                in_code_block = not in_code_block
                continue
            
            if in_code_block:
                code_lines.append(line)
        
        if not code_lines:
            # 如果没有找到代码块，尝试提取整个响应
            code_lines = lines
        
        return '\n'.join(code_lines).strip()
    
    def _validate_generated_code(self, code: str) -> None:
        """验证生成的代码是否符合要求"""
        forbidden_patterns = [
            "http::client",
            "reqwest::",
            "hyper::",
            "tokio::",
            "result.error =",
            "result.success =", 
            "result.done =",
            "return;",
            "use reqwest",
            "use http",
            "use hyper",
            "use tokio",
            # 新增的违禁模式
            "b\"{",
            "let response_body = b",
            "serde_json::from_slice(&response_body)",
            "response_body = b",
            "模拟",
            "mock",
            "fake",
            "test_data",
            "hardcoded",
            "static response"
        ]
        
        for pattern in forbidden_patterns:
            if pattern in code:
                raise Exception(f"生成的代码包含违禁模式: {pattern}")
        
        # 检查serde_json::Number::from(f64)错误模式
        if "serde_json::Number::from(" in code:
            # 检查是否与f64类型一起使用
            lines = code.split('\n')
            for i, line in enumerate(lines):
                if "serde_json::Number::from(" in line:
                    # 检查前后几行是否有f64相关的内容
                    context_lines = lines[max(0, i-2):min(len(lines), i+3)]
                    context = '\n'.join(context_lines)
                    if any(f64_indicator in context for f64_indicator in ["f64", "total", "sum", "result", "value"]):
                        raise Exception(
                            "❌ 禁止使用serde_json::Number::from(f64_value)\n"
                            "✅ 应该使用以下替代方案之一：\n"
                            "1. serde_json::Value::from(f64_value)\n"
                            "2. serde_json::json!(f64_value)\n"
                            "3. serde_json::Number::from_f64(f64_value) 配合错误处理"
                        )
        
        # 检查是否使用了模拟响应
        if "b\"" in code and "response_body" in code:
            raise Exception("生成的代码不能使用硬编码的模拟响应")
        
        # 检查是否使用了错误的result语法
        if "result." in code and "=" in code:
            raise Exception("生成的代码不能使用result字段语法，必须使用result.insert()")
        
        # 检查是否使用了return语句
        if "return;" in code or "return " in code:
            raise Exception("生成的代码不能使用return语句")
        
        required_patterns = [
            "result.insert",
            "serde_json::Value::Bool(true)"
        ]
        
        for pattern in required_patterns:
            if pattern not in code:
                raise Exception(f"生成的代码缺少必需模式: {pattern}")
        
        # 检查是否使用了正确的MCP工具调用接口
        if not any(mcp_call in code for mcp_call in ["call_mcp_tool"]):
            raise Exception("生成的代码必须使用call_mcp_tool函数调用MCP工具")
        
        # 检查是否实际调用了MCP工具
        if not any(mcp_call in code for mcp_call in ["call_mcp_tool("]):
            raise Exception("生成的代码必须实际调用MCP工具")
        
        # 检查是否包含读写标记
        has_read_operation = "@READ_OPERATION" in code
        has_write_operation = "@WRITE_OPERATION" in code
        has_mcp_calls = "call_mcp_tool(" in code
        
        if has_mcp_calls and not has_read_operation and not has_write_operation:
            raise Exception("生成的代码包含MCP工具调用但缺少读写标记，必须为每个MCP工具调用添加@READ_OPERATION或@WRITE_OPERATION标记")
    
    async def _compile_to_wasm(self, rust_code: str) -> bytes:
        """将Rust代码编译为WebAssembly"""
        try:
            # 使用编译引擎来编译代码
            from .compilation_engine import CompilationEngine
            compilation_engine = CompilationEngine()
            
            # 使用编译引擎编译代码
            result = await compilation_engine.compile_rust_to_wasm(rust_code, {})
            
            if not result["success"]:
                raise Exception(f"编译失败: {result.get('error', '未知错误')}")
            
            return result["wasm_bytes"]
                
        except Exception as e:
            logger.error(f"编译WebAssembly失败: {e}")
            raise
    
    
    
    async def regenerate_code_with_debug(self, 
                                       original_code: str,
                                       debug_info: Dict[str, Any],
                                       semantic_info: Dict[str, Any],
                                       user_query: Optional[str] = None) -> Dict[str, Any]:
        """根据debug信息重新生成代码"""
        try:
            # 构建重新生成的提示词
            prompt = self._build_regeneration_prompt(original_code, debug_info, semantic_info, user_query)
            
            # 调用LLM重新生成代码
            response = await self._call_llm(prompt)
            
            # 解析响应
            regenerated_code = self._extract_code_from_response(response)
            
            # 更新语义信息
            updated_semantic_info = self._update_semantic_info_with_debug(
                semantic_info, debug_info, regenerated_code
            )
            
            # 构建结果
            result = {
                "source_code": regenerated_code,
                "semantic_info": updated_semantic_info,
                "success": True,
                "original_code": original_code,
                "debug_info": debug_info,
                "regeneration_timestamp": datetime.now().isoformat()
            }
            
            # 保存重新生成的代码到本地
            await self._save_regenerated_code_to_temp(result, user_query or semantic_info.get('original_query', ''))
            
            return result
            
        except Exception as e:
            logger.error(f"重新生成代码失败: {e}")
            # 记录失败尝试
            query = semantic_info.get('original_query', '')
            self._record_failed_attempt(query, str(e), original_code)
            return {
                "source_code": original_code,
                "semantic_info": semantic_info,
                "success": False,
                "error": str(e)
            }
    
    def _build_regeneration_prompt(self, 
                                 original_code: str,
                                 debug_info: Dict[str, Any],
                                 semantic_info: Dict[str, Any],
                                 user_query: Optional[str] = None) -> str:
        """构建重新生成的提示词"""
        
        # 添加学习信息
        query = semantic_info.get('original_query', '')
        learning_info = self._build_learning_prompt_addition(query)
        
        prompt = f"""
你是一个专家级Rust程序员，专门修复和优化WebAssembly代码。

任务：根据原始代码、错误信息和debug分析，重新生成修复后的Rust代码。

原始代码：
```rust
{original_code}
```

错误信息：
{debug_info.get('error', '未知错误')}

Debug分析：
{json.dumps(debug_info.get('analysis', {}), indent=2, ensure_ascii=False)}

语义信息：
{json.dumps(semantic_info, indent=2, ensure_ascii=False)}

{f"用户原始查询：{user_query}" if user_query else ""}

{learning_info}

⚠️ 修复必须严格遵守主提示词约束：

- 完全禁止use语句 - 所有类型显式构建
- 代码将被插入到execute_internal函数中
- 不需要定义main函数或导出函数
- 直接编写业务逻辑代码
- 使用纯WASM环境，不使用wasm-bindgen

🔧 类型分离原则：
- 参数构建：使用 serde_json::Map<String, Value>（临时过程）
- 最终结果：使用 HashMap<String, serde_json::Value>（结果容器）

关键修复规则：
- serde_json::Value::Object() 必须传入 serde_json::Map<String, Value>
- 数值使用 serde_json::Value::from(f64) 而不是 Number::from()
- 字符串使用 Value::String("text".to_string()) 而不是字面量
- 避免临时值借用和悬垂引用
- 使用 result.insert() - 禁止return语句
- 保持 result.done = true 的设置

🎯 特别注意：
- 修复编译错误，保持业务逻辑不变
- 确保WASM兼容性
- 正确使用MCP工具调用接口：call_mcp_tool(tool_name: &str, parameters: &serde_json::Value) -> Result<serde_json::Value, McpError>
- 为每个工具调用添加读写标记（@READ_OPERATION 或 @WRITE_OPERATION）
- 遵循所有权安全规则

⚠️ 需要避免的错误语法（违反将导致编译失败）：
- ❌ 外部HTTP库、result.field=语法、return语句、模拟响应
- ❌ 在最终结果中使用serde_json::Map - 应该使用HashMap<String, serde_json::Value>
- ❌ serde_json::Number::from(f64) - 使用serde_json::Value::from(f64)替代
- ❌ 临时值借用错误 - 禁止使用 &vec![]、&String::new() 等临时值引用
- ❌ 悬垂引用 - 禁止在unwrap_or()中使用临时值的引用

✅ 必须使用：
- call_mcp_tool()等MCP工具调用接口
- result.insert()方法设置结果
- serde_json::Value::String("文本".to_string()) 或 String::from("文本")
- serde_json::Value::from(f64) 处理数值

请只返回修复后的Rust代码，不要包含任何解释或注释。
"""
        return prompt
    
    def _update_semantic_info_with_debug(self, 
                                       original_semantic_info: Dict[str, Any],
                                       debug_info: Dict[str, Any],
                                       regenerated_code: str) -> Dict[str, Any]:
        """根据debug信息更新语义信息"""
        updated_info = original_semantic_info.copy()
        
        # 添加debug信息
        updated_info["debug_applied"] = True
        updated_info["debug_error"] = debug_info.get("error", "")
        updated_info["debug_analysis"] = debug_info.get("analysis", {})
        updated_info["regeneration_timestamp"] = datetime.now().isoformat()
        
        # 更新代码相关的语义信息
        if "function_purpose" not in updated_info:
            updated_info["function_purpose"] = "根据debug信息重新生成的代码"
        
        # 检查是否包含done()要求
        updated_info["done_requirement"] = "done" in regenerated_code.lower()
        
        return updated_info
    
    def _record_failed_attempt(self, query: str, error: str, generated_code: str):
        """记录失败的尝试"""
        query_hash = hashlib.md5(query.encode()).hexdigest()
        
        if query_hash not in self.failed_attempts:
            self.failed_attempts[query_hash] = []
        
        attempt = {
            "timestamp": datetime.now().isoformat(),
            "error": error,
            "generated_code": generated_code,
            "query": query
        }
        
        self.failed_attempts[query_hash].append(attempt)
        
        # 限制每个查询的失败尝试记录数量
        if len(self.failed_attempts[query_hash]) > 5:
            self.failed_attempts[query_hash] = self.failed_attempts[query_hash][-5:]
        
        # 记录错误模式
        error_key = self._extract_error_pattern(error)
        self.error_patterns[error_key] = self.error_patterns.get(error_key, 0) + 1
        
        logger.warning(f"记录失败尝试，查询: {query[:50]}..., 错误模式: {error_key}")
    
    def _extract_error_pattern(self, error: str) -> str:
        """提取错误模式"""
        if "serde_json::Number::from" in error and "f64" in error:
            return "serde_json_number_from_f64_error"
        elif "trait bound" in error and "not satisfied" in error:
            return "trait_bound_error"
        elif "cannot find" in error:
            return "not_found_error"
        elif "expected" in error and "found" in error:
            return "type_mismatch_error"
        else:
            return "unknown_error"
    
    def _get_previous_failures(self, query: str) -> List[Dict[str, Any]]:
        """获取之前的失败尝试"""
        query_hash = hashlib.md5(query.encode()).hexdigest()
        return self.failed_attempts.get(query_hash, [])
    
    def _build_learning_prompt_addition(self, query: str) -> str:
        """构建学习提示词补充"""
        previous_failures = self._get_previous_failures(query)
        
        if not previous_failures:
            return ""
        
        failure_summary = "之前的失败尝试：\n"
        for i, failure in enumerate(previous_failures[-3:], 1):  # 只显示最近3次失败
            failure_summary += f"{i}. 错误: {failure['error'][:100]}...\n"
            failure_summary += f"   生成的代码包含: {failure['generated_code'][:100]}...\n\n"
        
        # 添加常见错误模式的警告
        common_errors = []
        for pattern, count in self.error_patterns.items():
            if count >= 2:  # 如果某种错误模式出现2次或以上
                if pattern == "serde_json_number_from_f64_error":
                    common_errors.append("⚠️ 特别注意：之前多次出现serde_json::Number::from(f64)错误，请使用serde_json::Value::from()或serde_json::json!()")
                elif pattern == "trait_bound_error":
                    common_errors.append("⚠️ 特别注意：之前多次出现trait bound错误，请检查类型转换")
        
        if common_errors:
            failure_summary += "常见错误警告：\n" + "\n".join(common_errors) + "\n\n"
        
        return failure_summary
    
    def get_learning_stats(self) -> Dict[str, Any]:
        """获取学习统计信息"""
        total_queries = len(self.failed_attempts)
        total_failures = sum(len(attempts) for attempts in self.failed_attempts.values())
        
        return {
            "total_queries_with_failures": total_queries,
            "total_failure_attempts": total_failures,
            "error_patterns": self.error_patterns.copy(),
            "most_common_error": max(self.error_patterns.items(), key=lambda x: x[1]) if self.error_patterns else None
        }
    
    def clear_learning_data(self):
        """清空学习数据"""
        self.failed_attempts.clear()
        self.error_patterns.clear()
        logger.info("学习数据已清空")
    
    async def _save_regenerated_code_to_temp(self, result: Dict[str, Any], query: str):
        """保存重新生成的代码到temp目录"""
        try:
            # 确保temp目录存在
            temp_dir = PathUtils.get_temp_dir()
            
            # 生成文件名（包含时间戳和重新生成标记）
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            # 从查询中提取前20个字符作为文件名的一部分
            query_safe = "".join(c for c in query[:20] if c.isalnum() or c in (' ', '-', '_')).rstrip()
            query_safe = query_safe.replace(' ', '_')
            filename = f"regenerated_code_{timestamp}_{query_safe}.txt"
            filepath = temp_dir / filename
            
            # 准备保存的内容
            save_content = {
                "timestamp": result.get("regeneration_timestamp", datetime.now().isoformat()),
                "query": query,
                "success": result.get("success", False),
                "source_code": result.get("source_code", ""),
                "original_code": result.get("original_code", ""),
                "semantic_info": result.get("semantic_info", {}),
                "debug_info": result.get("debug_info", {}),
                "error": result.get("error", "")
            }
            
            # 保存到文件
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(f"=== 重新生成的代码文件 ===\n")
                f.write(f"时间: {save_content['timestamp']}\n")
                f.write(f"查询: {save_content['query']}\n")
                f.write(f"成功: {save_content['success']}\n")
                f.write(f"错误: {save_content['error']}\n")
                f.write(f"\n=== 原始代码 ===\n")
                f.write(save_content['original_code'])
                f.write(f"\n\n=== 重新生成的源代码 ===\n")
                f.write(save_content['source_code'])
                f.write(f"\n\n=== 语义信息 ===\n")
                f.write(json.dumps(save_content['semantic_info'], indent=2, ensure_ascii=False))
                f.write(f"\n\n=== Debug信息 ===\n")
                f.write(json.dumps(save_content['debug_info'], indent=2, ensure_ascii=False))
            
            logger.info(f"重新生成的代码已保存到: {filepath}")
            
        except Exception as e:
            logger.error(f"保存重新生成代码失败: {e}")