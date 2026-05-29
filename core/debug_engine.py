"""
Debug引擎
基于LLM进行就地debug分析
"""

import openai
import logging
import json
from typing import Dict, Any, Optional, List
from datetime import datetime
from config import Config

logger = logging.getLogger(__name__)

class DebugEngine:
    """Debug引擎"""
    
    def __init__(self, model: str = None):
        self.model = model or Config.LLM_MODEL
        llm_config = Config.get_llm_config()
        self.client = openai.OpenAI(
            base_url=llm_config["base_url"],
            api_key=llm_config["api_key"]  
        )
        self.debug_history: Dict[str, List[Dict[str, Any]]] = {}
        
    async def analyze_error(self, 
                          execution_id: str,
                          source_code: str,
                          semantic_info: Dict[str, Any],
                          error_info: Dict[str, Any],
                          input_data: str,
                          user_query: Optional[str] = None) -> Dict[str, Any]:
        """分析执行错误并提供debug建议"""
        try:
            # 构建debug提示词
            prompt = self._build_debug_prompt(
                source_code, semantic_info, error_info, input_data, user_query
            )
            
            # 调用LLM进行debug分析
            response = await self._call_llm(prompt)
            
            # 解析debug结果
            debug_result = self._parse_debug_response(response)
            
            # 打印第一个LLM的错误分析结果
            if debug_result.get("success", False):
                logger.info("=" * 80)
                logger.info("第一个LLM错误分析完成 - Debug引擎")
                logger.info(f"执行ID: {execution_id}")
                logger.info(f"错误类型: {debug_result.get('error_type', 'unknown')}")
                logger.info(f"根本原因: {debug_result.get('root_cause', 'unknown')}")
                logger.info(f"错误分析: {debug_result.get('error_analysis', 'unknown')}")
                logger.info(f"调试建议: {debug_result.get('debug_suggestions', [])}")
                logger.info("=" * 80)
            else:
                logger.error("第一个LLM错误分析失败 - Debug引擎")
                logger.error(f"分析结果: {debug_result}")
            
            # 记录debug历史
            self._record_debug_history(execution_id, debug_result)
            
            return debug_result
            
        except Exception as e:
            logger.error(f"Debug分析失败: {e}")
            return {
                "success": False,
                "error": str(e),
                "debug_suggestions": [],
                "fixed_code": None
            }
    
    def _build_debug_prompt(self, 
                          source_code: str,
                          semantic_info: Dict[str, Any],
                          error_info: Dict[str, Any],
                          input_data: str,
                          user_query: Optional[str] = None) -> str:
        """构建debug提示词"""
        
        prompt = f"""
你是一个专家级Rust程序员和调试专家。请分析以下代码的执行错误并提供修复建议。

原始代码：
```rust
{source_code}
```

语义信息：
{json.dumps(semantic_info, indent=2, ensure_ascii=False)}

输入数据：
{input_data}

{f"用户原始查询：{user_query}" if user_query else ""}

错误信息：
{json.dumps(error_info, indent=2, ensure_ascii=False)}

请分析以下内容：
1. 错误原因分析
2. 错误类型分类（编译错误、运行时错误、逻辑错误等）
3. 具体的修复建议
4. 修复后的完整代码（如果需要）
5. 预防类似错误的建议

请以JSON格式返回分析结果：
{{
    "error_analysis": "详细的错误原因分析",
    "error_type": "错误类型",
    "root_cause": "根本原因",
    "debug_suggestions": [
        "具体的修复建议1",
        "具体的修复建议2"
    ],
    "fixed_code": "修复后的完整代码",
}}
"""
        return prompt
    
    async def _call_llm(self, prompt: str) -> str:
        """调用LLM进行debug分析"""
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": "你是一个专家级Rust程序员和调试专家。"},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.1,
                max_tokens=4000
            )
            
            return response.choices[0].message.content
            
        except Exception as e:
            logger.error(f"LLM调用失败: {e}")
            raise
    
    def _parse_debug_response(self, response: str) -> Dict[str, Any]:
        """解析debug响应"""
        try:
            # 尝试提取JSON部分
            lines = response.split('\n')
            json_start = -1
            json_end = -1
            
            for i, line in enumerate(lines):
                if line.strip().startswith('{'):
                    json_start = i
                elif line.strip().endswith('}') and json_start != -1:
                    json_end = i
                    break
            
            if json_start != -1 and json_end != -1:
                json_str = '\n'.join(lines[json_start:json_end + 1])
                
                # 尝试修复常见的JSON格式问题
                json_str = self._fix_json_format(json_str)
                
                try:
                    debug_result = json.loads(json_str)
                    debug_result["success"] = True
                    return debug_result
                except json.JSONDecodeError as e:
                    logger.error(f"修复后的JSON仍然解析失败: {e}")
                    logger.error(f"JSON字符串: {json_str}")
                    # 尝试更激进的修复
                    json_str = self._aggressive_json_fix(json_str)
                    try:
                        debug_result = json.loads(json_str)
                        debug_result["success"] = True
                        return debug_result
                    except json.JSONDecodeError as e2:
                        logger.error(f"激进修复后仍然失败: {e2}")
                        # 返回文本分析
                        return self._create_fallback_response(response)
            else:
                # 如果没有找到JSON，返回文本分析
                return self._create_fallback_response(response)
                
        except Exception as e:
            logger.error(f"解析debug响应失败: {e}")
            return {
                "success": False,
                "error": f"解析响应失败: {e}",
                "debug_suggestions": [],
                "fixed_code": None
            }
    
    def _fix_json_format(self, json_str: str) -> str:
        """修复常见的JSON格式问题"""
        try:
            # 移除可能的markdown代码块标记
            json_str = json_str.strip()
            if json_str.startswith('```json'):
                json_str = json_str[7:]
            if json_str.startswith('```'):
                json_str = json_str[3:]
            if json_str.endswith('```'):
                json_str = json_str[:-3]
            
            # 移除可能的markdown格式
            json_str = json_str.strip()
            
            return json_str
        except Exception as e:
            logger.error(f"修复JSON格式时出错: {e}")
            return json_str
    
    def _aggressive_json_fix(self, json_str: str) -> str:
        """更激进的JSON修复"""
        try:
            # 尝试找到第一个完整的JSON对象
            start_idx = json_str.find('{')
            if start_idx == -1:
                return json_str
            
            # 从第一个{开始，尝试找到匹配的}
            brace_count = 0
            end_idx = start_idx
            
            for i in range(start_idx, len(json_str)):
                if json_str[i] == '{':
                    brace_count += 1
                elif json_str[i] == '}':
                    brace_count -= 1
                    if brace_count == 0:
                        end_idx = i
                        break
            
            if brace_count == 0:
                # 找到了完整的JSON对象
                json_str = json_str[start_idx:end_idx + 1]
            
            # 尝试修复常见的引号问题
            # 替换可能的问题字符
            json_str = json_str.replace('"', '"').replace('"', '"')
            json_str = json_str.replace(''', "'").replace(''', "'")
            
            return json_str
        except Exception as e:
            logger.error(f"激进JSON修复时出错: {e}")
            return json_str
    
    def _create_fallback_response(self, response: str) -> Dict[str, Any]:
        """创建回退响应"""
        return {
            "success": True,
            "error_analysis": response,
            "error_type": "unknown",
            "root_cause": "无法解析错误类型",
            "debug_suggestions": ["请检查代码语法和逻辑"],
            "fixed_code": None,
            "prevention_tips": "建议使用更详细的错误信息"
        }
    
    def _record_debug_history(self, execution_id: str, debug_result: Dict[str, Any]):
        """记录debug历史"""
        if execution_id not in self.debug_history:
            self.debug_history[execution_id] = []
        
        debug_entry = {
            "timestamp": datetime.now().isoformat(),
            "result": debug_result
        }
        
        self.debug_history[execution_id].append(debug_entry)
        
        # 限制历史记录数量
        if len(self.debug_history[execution_id]) > 10:
            self.debug_history[execution_id] = self.debug_history[execution_id][-10:]
    
    def get_debug_history(self, execution_id: str) -> List[Dict[str, Any]]:
        """获取debug历史"""
        return self.debug_history.get(execution_id, [])
    
    async def analyze_compilation_error(self, 
                                      source_code: str,
                                      compilation_error: str,
                                      semantic_info: Dict[str, Any]) -> Dict[str, Any]:
        """分析编译错误并提供修复建议"""
        try:
            # 构建编译错误分析的提示词
            prompt = self._build_compilation_error_prompt(
                source_code, compilation_error, semantic_info
            )
            
            # 调用LLM进行编译错误分析
            response = await self._call_llm(prompt)
            
            # 解析分析结果
            analysis_result = self._parse_compilation_error_response(response)
            
            # 打印第一个LLM的编译错误分析结果
            if analysis_result.get("success", False):
                logger.info("=" * 80)
                logger.info("第一个LLM错误分析完成 - 编译错误分析")
                logger.info(f"错误类型: {analysis_result.get('error_type', 'unknown')}")
                logger.info(f"根本原因: {analysis_result.get('root_cause', 'unknown')}")
                logger.info(f"错误分析: {analysis_result.get('error_analysis', 'unknown')}")
                logger.info(f"调试建议: {analysis_result.get('debug_suggestions', [])}")
                logger.info("=" * 80)
            else:
                logger.error("第一个LLM编译错误分析失败")
                logger.error(f"分析结果: {analysis_result}")
            
            return analysis_result
            
        except Exception as e:
            logger.error(f"编译错误分析失败: {e}")
            return {
                "success": False,
                "error": str(e),
                "analysis": {
                    "error_type": "compilation_error",
                    "suggestion": "检查语法错误和依赖项"
                }
            }
    
    def _build_compilation_error_prompt(self, 
                                      source_code: str,
                                      compilation_error: str,
                                      semantic_info: Dict[str, Any]) -> str:
        """构建编译错误分析的提示词"""
        
        prompt = f"""
你是一个专家级Rust程序员和编译错误分析专家。请分析以下Rust代码的编译错误并提供修复建议。

原始代码：
```rust
{source_code}
```

编译错误信息：
{compilation_error}

语义信息：
{json.dumps(semantic_info, indent=2, ensure_ascii=False)}

请分析以下内容：
1. 编译错误的具体原因
2. 错误类型分类（语法错误、类型错误、导入错误等）
3. 具体的修复建议
4. 修复后的代码片段（如果需要）
5. 预防类似错误的建议

请以JSON格式返回分析结果：
{{
    "error_analysis": "详细的错误原因分析",
    "error_type": "错误类型",
    "root_cause": "根本原因",
    "debug_suggestions": [
        "具体的修复建议1",
        "具体的修复建议2"
    ],
    "fixed_code": "修复后的代码片段（如果需要）",
    "prevention_tips": "预防建议"
}}
"""
        return prompt
    
    def _parse_compilation_error_response(self, response: str) -> Dict[str, Any]:
        """解析编译错误分析响应"""
        try:
            logger.info(f"开始解析编译错误分析响应，响应长度: {len(response)}")
            logger.debug(f"原始响应内容: {response[:500]}...")
            
            # 尝试多种方法提取JSON
            json_str = None
            
            # 方法1: 查找完整的JSON对象
            lines = response.split('\n')
            json_start = -1
            json_end = -1
            brace_count = 0
            
            for i, line in enumerate(lines):
                stripped_line = line.strip()
                if stripped_line.startswith('{'):
                    json_start = i
                    brace_count = stripped_line.count('{') - stripped_line.count('}')
                elif json_start != -1:
                    brace_count += stripped_line.count('{') - stripped_line.count('}')
                    if brace_count == 0 and stripped_line.endswith('}'):
                        json_end = i
                        break
            
            if json_start != -1 and json_end != -1:
                json_str = '\n'.join(lines[json_start:json_end + 1])
                logger.info(f"找到JSON块，行数: {json_end - json_start + 1}")
            
            # 方法2: 如果方法1失败，尝试正则表达式
            if not json_str:
                import re
                json_pattern = r'\{.*\}'
                json_matches = re.findall(json_pattern, response, re.DOTALL)
                if json_matches:
                    json_str = json_matches[0]
                    logger.info("使用正则表达式找到JSON")
            
            # 方法3: 如果还是没找到，尝试从响应中提取关键信息
            if not json_str:
                logger.warning("未找到JSON格式，尝试从文本中提取信息")
                return self._extract_info_from_text_response(response)
            
            # 解析JSON
            analysis_result = json.loads(json_str)
            analysis_result["success"] = True
            
            # 验证必要字段
            required_fields = ["error_analysis", "error_type", "root_cause", "debug_suggestions"]
            for field in required_fields:
                if field not in analysis_result:
                    analysis_result[field] = f"缺少{field}字段"
            
            logger.info(f"成功解析编译错误分析，错误类型: {analysis_result.get('error_type', 'unknown')}")
            return analysis_result
                
        except json.JSONDecodeError as e:
            logger.error(f"JSON解析失败: {e}")
            logger.error(f"尝试解析的JSON字符串: {json_str[:200] if json_str else 'None'}...")
            return self._extract_info_from_text_response(response)
        except Exception as e:
            logger.error(f"解析编译错误分析响应时发生未知错误: {e}")
            return {
                "success": False,
                "error": f"解析响应失败: {e}",
                "analysis": {
                    "error_type": "compilation_error",
                    "suggestion": "检查语法错误和依赖项"
                }
            }
    
    def _extract_info_from_text_response(self, response: str) -> Dict[str, Any]:
        """从文本响应中提取信息"""
        logger.info("从文本响应中提取信息")
        
        # 尝试从文本中提取关键信息
        error_analysis = response
        error_type = "compilation_error"
        root_cause = "无法确定具体原因"
        debug_suggestions = []
        
        # 检查是否包含serde_json::Number::from错误
        if "serde_json::Number::from" in response and "f64" in response:
            error_type = "type_conversion_error"
            root_cause = "serde_json::Number不支持从f64类型转换"
            debug_suggestions = [
                "使用serde_json::Value::from(f64_value)替代serde_json::Number::from(f64_value)",
                "使用serde_json::json!(f64_value)宏",
                "使用serde_json::Number::from_f64(f64_value)方法"
            ]
        elif "trait bound" in response and "not satisfied" in response:
            error_type = "trait_bound_error"
            root_cause = "类型不满足trait约束"
            debug_suggestions = ["检查类型转换和trait实现"]
        elif "cannot find" in response:
            error_type = "not_found_error"
            root_cause = "找不到指定的类型或函数"
            debug_suggestions = ["检查导入语句和依赖项"]
        
        return {
            "success": True,
            "error_analysis": error_analysis,
            "error_type": error_type,
            "root_cause": root_cause,
            "debug_suggestions": debug_suggestions,
            "fixed_code": None,
            "prevention_tips": "建议使用更详细的错误信息"
        }

    async def analyze_network_error(self, 
                                  execution_id: str,
                                  source_code: str,
                                  semantic_info: Dict[str, Any],
                                  error_info: Dict[str, Any],
                                  input_data: str,
                                  user_query: Optional[str] = None,
                                  network_debug_info: Dict[str, Any] = None) -> Dict[str, Any]:
        """分析网络请求错误并提供修复建议"""
        try:
            # 构建网络错误调试提示词
            prompt = self._build_network_error_prompt(
                source_code, semantic_info, error_info, input_data, user_query, network_debug_info
            )
            
            # 调用LLM进行网络错误分析
            response = await self._call_llm(prompt)
            
            # 解析分析结果
            analysis_result = self._parse_network_error_response(response)
            
            # 打印第一个LLM的网络错误分析结果
            if analysis_result.get("success", False):
                logger.info("=" * 80)
                logger.info("第一个LLM错误分析完成 - 网络错误分析")
                logger.info(f"执行ID: {execution_id}")
                logger.info(f"错误类型: {analysis_result.get('error_type', 'unknown')}")
                logger.info(f"根本原因: {analysis_result.get('root_cause', 'unknown')}")
                logger.info(f"错误分析: {analysis_result.get('error_analysis', 'unknown')}")
                logger.info(f"调试建议: {analysis_result.get('debug_suggestions', [])}")
                logger.info("=" * 80)
            else:
                logger.error("第一个LLM网络错误分析失败")
                logger.error(f"分析结果: {analysis_result}")
            
            # 记录debug历史
            self._record_debug_history(execution_id, analysis_result)
            
            return analysis_result
            
        except Exception as e:
            logger.error(f"网络错误分析失败: {e}")
            return {
                "success": False,
                "error": str(e),
                "debug_suggestions": [],
                "fixed_code": None
            }
    
    def _build_network_error_prompt(self, 
                                  source_code: str,
                                  semantic_info: Dict[str, Any],
                                  error_info: Dict[str, Any],
                                  input_data: str,
                                  user_query: Optional[str] = None,
                                  network_debug_info: Dict[str, Any] = None) -> str:
        """构建网络错误调试提示词"""
        
        # 构建网络操作详情
        network_ops_info = ""
        if network_debug_info and network_debug_info.get("network_operations"):
            network_ops_info = "\n网络操作详情：\n"
            for i, op in enumerate(network_debug_info["network_operations"], 1):
                network_ops_info += f"操作 {i}:\n"
                network_ops_info += f"  - 类型: {op.get('operation_type', 'unknown')}\n"
                network_ops_info += f"  - API调用: {op.get('api_call', 'unknown')}\n"
                network_ops_info += f"  - URL: {op.get('url', 'unknown')}\n"
                network_ops_info += f"  - 方法: {op.get('method', 'unknown')}\n"
                network_ops_info += f"  - 预期影响: {op.get('expected_impact', 'unknown')}\n"
                if op.get('headers'):
                    network_ops_info += f"  - 请求头: {op['headers']}\n"
                if op.get('body'):
                    network_ops_info += f"  - 请求体: {op['body'][:200]}...\n"
                network_ops_info += "\n"
        
        # 构建失败请求详情
        failed_requests_info = ""
        if network_debug_info and network_debug_info.get("failed_requests"):
            failed_requests_info = "\n失败请求详情：\n"
            for i, req in enumerate(network_debug_info["failed_requests"], 1):
                failed_requests_info += f"失败请求 {i}:\n"
                failed_requests_info += f"  - 序号: {req.get('sequence_number', 'unknown')}\n"
                failed_requests_info += f"  - URL: {req.get('url', 'unknown')}\n"
                failed_requests_info += f"  - 方法: {req.get('method', 'unknown')}\n"
                failed_requests_info += f"  - 错误: {req.get('error', 'unknown')}\n"
                failed_requests_info += f"  - 重试次数: {req.get('retry_count', 0)}\n"
                failed_requests_info += "\n"
        
        # 构建执行统计信息
        execution_stats_info = ""
        if network_debug_info and network_debug_info.get("execution_stats"):
            stats = network_debug_info["execution_stats"]
            execution_stats_info = f"\n执行统计信息：\n"
            execution_stats_info += f"  - 总请求数: {stats.get('total_requests', 0)}\n"
            execution_stats_info += f"  - 成功请求数: {stats.get('successful', 0)}\n"
            execution_stats_info += f"  - 失败请求数: {stats.get('failed', 0)}\n"
            execution_stats_info += f"  - 重试次数: {network_debug_info.get('retry_count', 0)}\n"
        
        prompt = f"""
你是一个专家级Rust程序员和网络请求调试专家。请分析以下Rust代码的网络请求失败问题并提供修复建议。

原始代码：
```rust
{source_code}
```

语义信息：
{json.dumps(semantic_info, indent=2, ensure_ascii=False)}

输入数据：
{input_data}

{f"用户原始查询：{user_query}" if user_query else ""}

错误信息：
{json.dumps(error_info, indent=2, ensure_ascii=False)}

{network_ops_info}

{failed_requests_info}

{execution_stats_info}

请分析以下内容：
1. 网络请求失败的具体原因（连接问题、认证问题、API端点问题、参数问题等）
2. 错误类型分类（网络连接错误、HTTP状态码错误、超时错误、认证错误等）
3. 具体的修复建议（修改URL、调整请求头、修复参数格式、添加错误处理等）
4. 修复后的完整代码（如果需要）
5. 预防类似网络请求错误的建议

请以JSON格式返回分析结果：
{{
    "error_analysis": "详细的网络请求失败原因分析",
    "error_type": "错误类型",
    "root_cause": "根本原因",
    "debug_suggestions": [
        "具体的修复建议1",
        "具体的修复建议2"
    ],
    "fixed_code": "修复后的完整代码（如果需要）",
    "prevention_tips": "预防建议"
}}
"""
        return prompt
    
    def _parse_network_error_response(self, response: str) -> Dict[str, Any]:
        """解析网络错误分析响应"""
        try:
            logger.info(f"开始解析网络错误分析响应，响应长度: {len(response)}")
            logger.debug(f"原始响应内容: {response[:500]}...")
            
            # 尝试多种方法提取JSON
            json_str = None
            
            # 方法1: 查找完整的JSON对象
            lines = response.split('\n')
            json_start = -1
            json_end = -1
            brace_count = 0
            
            for i, line in enumerate(lines):
                stripped_line = line.strip()
                if stripped_line.startswith('{'):
                    json_start = i
                    brace_count = stripped_line.count('{') - stripped_line.count('}')
                elif json_start != -1:
                    brace_count += stripped_line.count('{') - stripped_line.count('}')
                    if brace_count == 0 and stripped_line.endswith('}'):
                        json_end = i
                        break
            
            if json_start != -1 and json_end != -1:
                json_str = '\n'.join(lines[json_start:json_end + 1])
                logger.info(f"找到JSON块，行数: {json_end - json_start + 1}")
            
            # 方法2: 如果方法1失败，尝试正则表达式
            if not json_str:
                import re
                json_pattern = r'\{.*\}'
                json_matches = re.findall(json_pattern, response, re.DOTALL)
                if json_matches:
                    json_str = json_matches[0]
                    logger.info("使用正则表达式找到JSON")
            
            # 方法3: 如果还是没找到，尝试从响应中提取关键信息
            if not json_str:
                logger.warning("未找到JSON格式，尝试从文本中提取信息")
                return self._extract_network_info_from_text_response(response)
            
            # 解析JSON
            analysis_result = json.loads(json_str)
            analysis_result["success"] = True
            
            # 验证必要字段
            required_fields = ["error_analysis", "error_type", "root_cause", "debug_suggestions"]
            for field in required_fields:
                if field not in analysis_result:
                    analysis_result[field] = f"缺少{field}字段"
            
            logger.info(f"成功解析网络错误分析，错误类型: {analysis_result.get('error_type', 'unknown')}")
            return analysis_result
                
        except json.JSONDecodeError as e:
            logger.error(f"JSON解析失败: {e}")
            logger.error(f"尝试解析的JSON字符串: {json_str[:200] if json_str else 'None'}...")
            return self._extract_network_info_from_text_response(response)
        except Exception as e:
            logger.error(f"解析网络错误分析响应时发生未知错误: {e}")
            return {
                "success": False,
                "error": f"解析响应失败: {e}",
                "analysis": {
                    "error_type": "network_failure",
                    "suggestion": "检查网络连接和API端点"
                }
            }
    
    def _extract_network_info_from_text_response(self, response: str) -> Dict[str, Any]:
        """从文本响应中提取网络错误信息"""
        logger.info("从文本响应中提取网络错误信息")
        
        # 尝试从文本中提取关键信息
        error_analysis = response
        error_type = "network_failure"
        root_cause = "无法确定具体原因"
        debug_suggestions = []
        
        # 检查常见的网络错误模式
        if "connection" in response.lower() or "连接" in response:
            error_type = "connection_error"
            root_cause = "网络连接问题"
            debug_suggestions = ["检查网络连接", "验证API端点URL", "检查防火墙设置"]
        elif "timeout" in response.lower() or "超时" in response:
            error_type = "timeout_error"
            root_cause = "请求超时"
            debug_suggestions = ["增加超时时间", "检查网络延迟", "优化请求大小"]
        elif "401" in response or "unauthorized" in response.lower():
            error_type = "authentication_error"
            root_cause = "认证失败"
            debug_suggestions = ["检查API密钥", "验证认证头", "更新访问令牌"]
        elif "404" in response or "not found" in response.lower():
            error_type = "endpoint_error"
            root_cause = "API端点不存在"
            debug_suggestions = ["检查API端点URL", "验证API版本", "确认资源路径"]
        elif "500" in response or "server error" in response.lower():
            error_type = "server_error"
            root_cause = "服务器内部错误"
            debug_suggestions = ["稍后重试", "联系API提供商", "检查请求参数"]
        
        return {
            "success": True,
            "error_analysis": error_analysis,
            "error_type": error_type,
            "root_cause": root_cause,
            "debug_suggestions": debug_suggestions,
            "fixed_code": None,
            "prevention_tips": "建议添加更详细的错误处理和重试机制"
        }

    def get_all_debug_stats(self) -> Dict[str, Any]:
        """获取debug统计信息"""
        total_executions = len(self.debug_history)
        total_debug_entries = sum(len(entries) for entries in self.debug_history.values())
        
        return {
            "total_executions": total_executions,
            "total_debug_entries": total_debug_entries,
            "average_debug_per_execution": total_debug_entries / total_executions if total_executions > 0 else 0
        }
