"""
客户端代码生成器
负责在服务器端进行自然语言到Rust代码的转换
迁移自static/js/client-code-generator.js
"""

import json
import re
from typing import Dict, List, Optional, Any
import httpx
import logging
from config import Config
from core.path_utils import PathUtils
from core.tool_program_validator import collect_structural_violations

logger = logging.getLogger(__name__)


class ClientCodeGenerator:
    """客户端代码生成器类"""
    
    def __init__(self):
        self.cache = {}
        self.llm_config = Config.get_llm_config()
        self._session_agent_instance = None  # 单次生成流程中的agent实例
        self._agent_in_generation = False  # 标记是否在生成流程中
    
    def set_llm_config(self, api_key: str, base_url: str, model: str):
        """设置LLM配置"""
        self.llm_config = {
            "api_key": api_key,
            "base_url": base_url,
            "model": model
        }
    
    async def _create_session_agent(self):
        """为当前生成流程创建agent实例"""
        try:
            # 如果已有实例，先清理
            if self._session_agent_instance is not None:
                await self._cleanup_session_agent()
            
            logger.info("为代码生成流程创建agent实例...")
            
            # 动态导入agent模块
            import importlib.util
            
            project_root = PathUtils.get_project_root()
            agent_file = project_root / "experiment" / "agent.py"
            
            if not agent_file.exists():
                logger.error(f"Agent文件不存在: {agent_file}")
                return None
                
            spec = importlib.util.spec_from_file_location("agent", agent_file)
            agent_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(agent_module)
            
            self._session_agent_instance = agent_module.IntelligentAgent()
            if await self._session_agent_instance.initialize():
                logger.info("Session agent实例创建成功")
                return self._session_agent_instance
            else:
                logger.warning("Session agent初始化失败")
                self._session_agent_instance = None
                return None
        except Exception as e:
            logger.error(f"创建session agent实例失败: {e}")
            self._session_agent_instance = None
            return None
    
    async def _cleanup_session_agent(self):
        """清理session agent实例"""
        if self._session_agent_instance is not None:
            try:
                if hasattr(self._session_agent_instance, 'shutdown'):
                    await self._session_agent_instance.shutdown()
                    logger.info("Session agent实例已关闭")
            except Exception as e:
                logger.error(f"关闭session agent失败: {e}")
            finally:
                self._session_agent_instance = None
                self._agent_in_generation = False
    
    async def generate_code_from_natural_language(self, query: str, force_read_mode: bool = False, api_tasks: List[Dict[str, Any]] = None, agent_instance = None) -> Dict[str, Any]:
        """从自然语言生成Rust代码"""
        max_retries = 3
        retry_count = 0
        validation_errors = []  # 存储验证错误信息
        
        # 标记开始生成流程
        self._agent_in_generation = True
        session_agent_created = False  # 标记是否创建了session agent
        
        try:
            # 确定使用的agent实例
            current_agent = agent_instance
            if current_agent is None:
                # 创建新的session agent
                current_agent = await self._create_session_agent()
                if current_agent is None:
                    return {
                        "success": False,
                        "error": "无法创建agent实例",
                        "source_code": "",
                        "semantic_info": {},
                        "api_tasks": api_tasks,
                        "retry_count": 0
                    }
                session_agent_created = True
                logger.info("使用新创建的session agent进行代码生成流程")
            else:
                logger.info("使用外部传入的agent实例")
            
            while retry_count <= max_retries:
                try:
                    logger.info(f'开始代码生成流程... (尝试 {retry_count + 1}/{max_retries + 1})')
                    
                    # 打印参数详情
                    print(f"[ClientCodeGenerator] force_read_mode: {force_read_mode}")
                    
                    # 1. 构建LLM提示词（包含之前的验证错误信息）
                    prompt = self.build_prompt(query, api_tasks, validation_errors, retry_count)
                    logger.info('提示词构建完成')
                    
                    # 2. 调用LLM生成代码
                    generation_result = await self.call_llm(prompt)
                    logger.info('LLM代码生成完成')
                    
                    # 3. 解析生成的代码
                    source_code = self.extract_code_from_response(generation_result)
                    logger.info('代码解析完成')
                    
                    # 4. 验证生成的代码（包括MCP工具调用检查）
                    await self.validate_generated_code(source_code, query, current_agent)
                    logger.info('代码验证通过')
                    
                    # 5. 生成语义信息
                    semantic_info = self.extract_semantic_info(source_code, query)
                    logger.info('语义信息提取完成')
                    
                    return {
                        "success": True,
                        "source_code": source_code,
                        "semantic_info": semantic_info,
                        "query": query,
                        "api_tasks": api_tasks,
                        "retry_count": retry_count
                    }
                    
                except Exception as error:
                    # 检查是否是验证错误
                    if "代码验证失败" in str(error):
                        validation_errors.append(str(error))
                        logger.warning(f'代码验证失败 (尝试 {retry_count + 1}/{max_retries + 1}): {error}')
                    else:
                        logger.warning(f'代码生成失败 (尝试 {retry_count + 1}/{max_retries + 1}): {error}')
                    
                    # 在强制读取模式下，直接返回失败
                    if force_read_mode:
                        logger.error(f'强制读取模式下检测到错误，直接返回: {error}')
                        return {
                            "success": False,
                            "error": str(error),
                            "source_code": source_code if 'source_code' in locals() else "",
                            "semantic_info": {},
                            "api_tasks": api_tasks,
                            "retry_count": retry_count
                        }
                    
                    retry_count += 1
                    
                    if retry_count > max_retries:
                        logger.error(f'代码生成失败，已达到最大重试次数 {max_retries}: {error}')
                        return {
                            "success": False,
                            "error": str(error),
                            "source_code": source_code if 'source_code' in locals() else "",
                            "semantic_info": {},
                            "api_tasks": api_tasks,
                            "retry_count": retry_count - 1
                        }
                    else:
                        logger.info(f'准备进行第 {retry_count + 1} 次重试...')
                        # 继续循环进行重试
        
        except Exception as e:
            logger.error(f"代码生成流程出现异常: {e}")
            return {
                "success": False,
                "error": f"代码生成流程异常: {str(e)}",
                "source_code": "",
                "semantic_info": {},
                "api_tasks": api_tasks,
                "retry_count": retry_count
            }
        
        finally:
            # 确保清理资源
            self._agent_in_generation = False
            if session_agent_created:
                try:
                    await self._cleanup_session_agent()
                    logger.info("代码生成流程完成，session agent已清理")
                except Exception as e:
                    logger.error(f"清理session agent时出错: {e}")
    
    def build_prompt(self, query: str, api_tasks: List[Dict[str, Any]] = None, validation_errors: List[str] = None, retry_count: int = 0) -> str:
        """构建LLM提示词"""
        
        # 构建API Access Tasks信息
        api_tasks_info = ""
        if api_tasks:
            api_tasks_info = f"""
API访问任务信息：
{json.dumps(api_tasks, indent=2, ensure_ascii=False)}

这些任务已经由智能代理分析生成，包含了具体的MCP工具调用信息。
"""
        
        # 构建验证错误信息
        validation_error_info = ""
        if validation_errors and retry_count > 0:
            validation_error_info = f"""

🚨 代码生成重试阶段 (第 {retry_count + 1} 次尝试)
上次生成的代码验证失败，具体错误如下：
{chr(10).join(validation_errors)}

请仔细分析上述错误，确保本次生成的代码能够通过所有验证检查。
特别注意：
- 不要使用任何违禁的模式或语法
- 必须使用 result.insert() 而不是 result.error/result.success/result.done
- 必须为每个MCP工具调用添加 @READ_OPERATION 或 @WRITE_OPERATION 标记
- 不要使用 return 语句，必须使用 result.insert() 设置结果
- 确保代码包含所有必需的组件
"""
        
        return f"""你是一个专家级Rust程序员，专门编写能够编译为纯WebAssembly的代码，注意绝对不能直接使用任何return语法的语句。

⚠️ 重要警告：必须严格遵循以下约束，违反任何一条都会导致编译失败！
- 代码插入到execute_internal函数中，不写main函数
- 使用纯WASM环境，不使用wasm-bindgen
- 必须使用result.insert(key, value)而不是return语句
- 使用call_mcp_tool(tool_name: &str, parameters: &serde_json::Value)调用MCP工具

任务：根据用户查询，编写Rust代码来通过调用MCP工具来完成指定的操作,注意要考虑编写的代码是否符合被编译成wasm的规范。
特别注意要使用 result.insert()而不是其他的return语句
用户查询：{query}

任务列表:{api_tasks_info}
纠错信息：{validation_error_info}
重要说明：
- 代码将被插入到execute_internal函数中
- 完全禁止use语句，所有类型显式构建
- 不需要定义main函数或导出函数
- 直接编写业务逻辑代码
- 使用纯WASM环境，不使用wasm-bindgen
- 使用提供的MCP工具调用接口：call_mcp_tool(tool_name: &str, parameters: &serde_json::Value) -> Result<serde_json::Value, McpError>
- 生成的代码在语法中需要用到return的情景下都需要改为使用result.insert，例如不要使用result.success、result.error等result字段语法，只能使用result.insert(key, value)
- 构造函数需要String类型而非&str类型，例如Value::String("字符串字面量".to_string())
- serde_json::Value::Object 需要 serde_json::Map 类型（临时构建过程），不是 std::collections::HashMap！
- 最终结果使用HashMap<String, serde_json::Value>（结果类型）

警告：
- 不要直接使用"return;"或"return"语句，必须使用result.insert()方法设置结果
- if result == 0 是错误的， Result<Value, McpError> 不能与整数比较,不要由类似的代码部分出现
- 避免Rust所有权错误:
错误示例：
// ❌ 错误写法 - 移动后借用
let data = get_data();
result.insert("key".to_string(), data);  // 移动所有权
process_data(&data);  // 错误：借用已移动的值


🔍 MCP工具调用要求：
- 根据传入的任务列表信息，使用call_mcp_tool函数调用相应的MCP工具
- 每个API Access Task包含：mcp_tool_name（工具名称）和parameters（参数列表）
- 对于每个参数集合，调用call_mcp_tool(tool_name, &parameters)
- "has_dependency"和"dependency_api"解释了是否工具调用间存在依赖关系，帮助你理解执行的先后顺序
- 将MCP工具调用的结果整合到最终的结果中
- MCP工具调用返回的Result<serde_json::Value, McpError>需要正确处理：
  - Ok(response) 包含SessionManager.call_tool的实际结果
  - Err(error) 包含McpError类型的错误信息
- 如果后续的mcp工具调用依赖前面的mcp工具的响应返回结果，需要严格参照任务列表中相应工具的"examples"字段的实例来构建代码读取返回结果，不要出现将包含 data、success、count 字段的对象当作一个数组读取

📝 读写标记要求（重要）：
- 必须为每个MCP工具调用添加读写标记注释
- 如果MCP工具调用是读取操作（如查询、获取数据），在调用前添加：// @READ_OPERATION
- 如果MCP工具调用是写入操作（如创建、更新、删除数据），在调用前添加：// @WRITE_OPERATION

注意事项：
【类型安全】
❌ let mut result = HashMap::new(); // 类型推断失败
✅ let mut result: HashMap<String, serde_json::Value> = HashMap::new();
✅ let mut result: HashMap<String, Value> = HashMap::new();

❌ let result = HashMap; ... let result = Value::Object(...); // 危险shadowing
✅ let mut result_map = Map::new(); ... let final_result = Value::Object(result_map);

【正确类型使用】
- serde_json::Value::Object 需要 serde_json::Map，不是 HashMap！
- 构造函数需要String：Value::String("字符串".to_string())

【JSON兼容性】
❌ MCP工具返回包含bytes的不可序列化数据
✅ 确保所有传递给MCP工具的参数和返回值都是JSON兼容类型
✅ 二进制数据需先编码为Base64字符串

【所有权安全】
❌ result.insert("k", data); process(&data); // 移动后借用
✅ process(&data); result.insert("k".to_string(), data);

【避免导入问题】
❌ json!()  // 需要use serde_json::json
✅ Value::Object(Map::new())  // 无需额外导入

// ❌ 错误：类型混用
let mut result: serde_json::Map<String, Value> = ...;
// 但函数要求返回 HashMap<String, Value>
// ✅ 正确：类型统一  
let mut result: HashMap<String, Value> = HashMap::new();

🚫 禁止：
- 直接return语句
- 比较Result与整数
- HashMap/serde_json::Map混用
- 重复声明改变类型的同名变量
- 使用未定义的api_access_tasks变量


请根据用户查询和任务列表生成相应的Rust代码，并确保为每个MCP工具调用添加正确的读写标记，再次确认绝对不能直接使用return语句。"""
    
    async def call_llm(self, prompt: str) -> str:
        """调用LLM生成代码"""
        try:
            # 检查API密钥配置
            if not self.llm_config.get("api_key"):
                raise Exception("请先配置LLM API密钥")
            
            # 添加调试信息
            print(f"🔍 调试: 开始调用LLM，URL: {self.llm_config['base_url']}/chat/completions")
            
            async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
                response = await client.post(
                    f"{self.llm_config['base_url']}/chat/completions",
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {self.llm_config['api_key']}"
                    },
                    json={
                        "model": self.llm_config["model"],
                        "messages": [
                            {
                                "role": "system",
                                "content": "你是一个专家级Rust程序员，专门编写能够编译为纯WebAssembly的代码。"
                            },
                            {
                                "role": "user",
                                "content": prompt
                            }
                        ],
                        "temperature": 0.1,
                        "max_tokens": 3000
                    }
                )
                
                response.raise_for_status()
                result = response.json()
                
                if not result.get("choices") or not result["choices"][0].get("message"):
                    raise Exception("LLM响应格式错误")
                
                return result["choices"][0]["message"].get("content", "")
                
        except Exception as error:
            logger.error(f'LLM调用失败: {error}')
            raise Exception(f"LLM调用失败: {error}")
    
    def extract_code_from_response(self, response: str) -> str:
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
            return '\n'.join(lines).strip()
        
        return '\n'.join(code_lines).strip()
    
    async def validate_generated_code(self, code: str, query: str = "", agent_instance = None):
        """验证生成的代码是否符合要求"""
        validation_errors = []

        for msg in collect_structural_violations(code):
            validation_errors.append(
                ("生成的" + msg) if msg.startswith("代码") else f"生成的代码: {msg}"
            )

        has_mcp_calls = "call_mcp_tool(" in code

        # 如果包含MCP工具调用，通过agent进行工具调用规范性检查
        if has_mcp_calls:
            try:
                logger.info("正在进行MCP工具调用规范性检查...")
                
                # 确定使用的agent实例
                current_check_agent = agent_instance
                if current_check_agent is None:
                    current_check_agent = self._session_agent_instance
                
                if current_check_agent is not None:
                    check_result = await current_check_agent.check_mcp_tool_calls(code, query)
                    
                    if check_result.get("success") and not check_result.get("is_valid"):
                        mcp_error_details = check_result.get("error_details", "MCP工具调用不符合规范")
                        validation_errors.append(f"MCP工具调用检查失败: {mcp_error_details}")
                    elif not check_result.get("success"):
                        logger.warning(f"MCP工具调用检查失败: {check_result.get('error')}")
                        validation_errors.append(f"MCP工具调用检查失败: {check_result.get('error')}")
                    else:
                        logger.info("MCP工具调用规范性检查通过")
                else:
                    # ✅ 修改：当确实需要检查但没有agent时才报错
                    logger.warning("没有可用的agent实例进行MCP工具调用检查")
                    validation_errors.append("无法进行MCP工具调用检查：agent实例不可用")
                    
            except Exception as e:
                logger.error(f"MCP工具调用检查过程中出错: {e}")
                validation_errors.append(f"MCP工具调用检查失败: {str(e)}")
        
        # 如果有验证错误，抛出包含详细信息的异常
        if validation_errors:
            error_message = "代码验证失败:\n" + "\n".join(f"- {error}" for error in validation_errors)
            raise Exception(error_message)
    
    def extract_semantic_info(self, code: str, query: str) -> Dict[str, Any]:
        """从代码中提取语义信息"""
        semantic_info = {
            "query": query,
            "function_purpose": "",
            "parameters": [],
            "expected_behavior": "",
            "error_handling": "",
            "business_logic": "",
            "done_requirement": False
        }
        
        # 简单的语义信息提取
        lines = code.split('\n')
        for line in lines:
            trimmed_line = line.strip()
            
            # 提取函数目的
            if trimmed_line.startswith('///') and '目的' in trimmed_line:
                semantic_info["function_purpose"] = trimmed_line.replace('///', '').strip()
            
            # 提取参数说明
            if trimmed_line.startswith('///') and '参数' in trimmed_line:
                semantic_info["parameters"].append(trimmed_line.replace('///', '').strip())
            
            # 提取预期行为
            if trimmed_line.startswith('///') and '预期' in trimmed_line:
                semantic_info["expected_behavior"] = trimmed_line.replace('///', '').strip()
            
            # 提取错误处理
            if trimmed_line.startswith('///') and '错误' in trimmed_line:
                semantic_info["error_handling"] = trimmed_line.replace('///', '').strip()
            
            # 检查done()要求
            if 'done' in trimmed_line.lower():
                semantic_info["done_requirement"] = True
        
        return semantic_info
