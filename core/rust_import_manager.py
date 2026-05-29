"""
Rust导入管理器
负责管理Rust代码的导入策略，防止重复导入和类型冲突
"""

import re
import logging
from typing import Dict, List, Set, Tuple, Optional
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)

class ImportType(Enum):
    """导入类型枚举"""
    STD = "std"  # 标准库
    EXTERNAL = "external"  # 外部crate
    LOCAL = "local"  # 本地模块

@dataclass
class ImportInfo:
    """导入信息"""
    module: str
    items: List[str]
    import_type: ImportType
    alias: Optional[str] = None
    is_glob: bool = False  # 是否使用通配符导入

class RustImportManager:
    """Rust导入管理器"""
    
    def __init__(self):
        # 预定义的标准导入集合
        self.standard_imports = {
            "serde": {"Deserialize", "Serialize"},
            "serde_json": {"Value"},
            "std::collections": {"HashMap"},
            "std::ffi": {"CStr", "CString"},
            "std::os::raw": {"c_char"},
            "std::alloc": {"alloc", "dealloc", "Layout"},
            "std::ptr": {"null_mut"},
            "std::string": {"String"},
            "std::vec": {"Vec"},
            "std::option": {"Option"},
            "std::result": {"Result"},
        }
        
        # 外部crate导入
        self.external_imports = {
            "wasm_bindgen": {"prelude::*"},
            "js_sys": {"Object", "Array"},
        }
        
        # 已解析的导入
        self.parsed_imports: Dict[str, ImportInfo] = {}
        
    def parse_imports_from_code(self, code: str) -> List[ImportInfo]:
        """从代码中解析导入语句"""
        imports = []
        
        # 匹配use语句的正则表达式
        use_pattern = r'use\s+([^;]+);'
        
        for match in re.finditer(use_pattern, code, re.MULTILINE):
            import_line = match.group(1).strip()
            import_info = self._parse_single_import(import_line)
            if import_info:
                imports.append(import_info)
                
        return imports
    
    def _parse_single_import(self, import_line: str) -> Optional[ImportInfo]:
        """解析单个导入语句"""
        try:
            # 处理别名导入 use module as alias
            if ' as ' in import_line:
                module_part, alias = import_line.split(' as ', 1)
                alias = alias.strip()
            else:
                module_part = import_line
                alias = None
            
            # 处理通配符导入 use module::*
            if module_part.endswith('::*'):
                module = module_part[:-3]
                is_glob = True
                items = []
            else:
                # 处理花括号导入 use module::{item1, item2}
                if '{' in module_part and '}' in module_part:
                    module = module_part.split('{')[0].strip()
                    items_str = module_part.split('{')[1].split('}')[0].strip()
                    items = [item.strip() for item in items_str.split(',') if item.strip()]
                else:
                    # 处理单个项目导入 use module::item
                    parts = module_part.split('::')
                    if len(parts) > 1:
                        module = '::'.join(parts[:-1])
                        items = [parts[-1]]
                    else:
                        module = parts[0]
                        items = []
                
                is_glob = False
            
            # 确定导入类型
            import_type = self._determine_import_type(module)
            
            return ImportInfo(
                module=module,
                items=items,
                import_type=import_type,
                alias=alias,
                is_glob=is_glob
            )
            
        except Exception as e:
            logger.warning(f"解析导入语句失败: {import_line}, 错误: {e}")
            return None
    
    def _determine_import_type(self, module: str) -> ImportType:
        """确定导入类型"""
        if module.startswith('std::') or module == 'std':
            return ImportType.STD
        elif module in self.external_imports or module.startswith('wasm_bindgen') or module.startswith('js_sys'):
            return ImportType.EXTERNAL
        else:
            return ImportType.LOCAL
    
    def merge_imports(self, existing_imports: List[ImportInfo], new_imports: List[ImportInfo]) -> List[ImportInfo]:
        """合并导入，去除重复"""
        merged = {}
        
        # 添加现有导入
        for imp in existing_imports:
            key = f"{imp.module}::{imp.alias or ''}"
            merged[key] = imp
        
        # 合并新导入
        for imp in new_imports:
            key = f"{imp.module}::{imp.alias or ''}"
            
            if key in merged:
                # 合并项目列表
                existing = merged[key]
                if existing.import_type == imp.import_type:
                    # 合并items
                    all_items = set(existing.items) | set(imp.items)
                    existing.items = sorted(list(all_items))
                    # 保持通配符状态
                    if imp.is_glob:
                        existing.is_glob = True
                else:
                    # 类型不同，保留新的
                    merged[key] = imp
            else:
                merged[key] = imp
        
        return list(merged.values())
    
    def generate_import_statements(self, imports: List[ImportInfo]) -> str:
        """生成导入语句"""
        statements = []
        
        # 按类型分组
        std_imports = [imp for imp in imports if imp.import_type == ImportType.STD]
        external_imports = [imp for imp in imports if imp.import_type == ImportType.EXTERNAL]
        local_imports = [imp for imp in imports if imp.import_type == ImportType.LOCAL]
        
        # 生成标准库导入
        for imp in sorted(std_imports, key=lambda x: x.module):
            statements.append(self._format_import(imp))
        
        # 生成外部crate导入
        for imp in sorted(external_imports, key=lambda x: x.module):
            statements.append(self._format_import(imp))
        
        # 生成本地模块导入
        for imp in sorted(local_imports, key=lambda x: x.module):
            statements.append(self._format_import(imp))
        
        return '\n'.join(statements)
    
    def _format_import(self, imp: ImportInfo) -> str:
        """格式化单个导入语句"""
        if imp.is_glob:
            return f"use {imp.module}::*;"
        elif imp.items:
            if len(imp.items) == 1:
                item = imp.items[0]
                if imp.alias:
                    return f"use {imp.module}::{item} as {imp.alias};"
                else:
                    return f"use {imp.module}::{item};"
            else:
                items_str = ', '.join(imp.items)
                if imp.alias:
                    return f"use {imp.module}::{{{items_str}}} as {imp.alias};"
                else:
                    return f"use {imp.module}::{{{items_str}}};"
        else:
            if imp.alias:
                return f"use {imp.module} as {imp.alias};"
            else:
                return f"use {imp.module};"
    
    def clean_code_imports(self, code: str) -> str:
        """清理代码中的重复导入"""
        # 解析现有导入
        existing_imports = self.parse_imports_from_code(code)
        
        # 去重
        unique_imports = self.merge_imports([], existing_imports)
        
        # 生成新的导入语句
        new_imports = self.generate_import_statements(unique_imports)
        
        # 移除代码中的use语句
        cleaned_code = re.sub(r'use\s+[^;]+;', '', code)
        cleaned_code = re.sub(r'\n\s*\n\s*\n', '\n\n', cleaned_code)  # 清理多余空行
        
        # 在代码开头添加导入语句
        if new_imports:
            return f"{new_imports}\n\n{cleaned_code}"
        else:
            return cleaned_code
    
    def get_standard_template_imports(self) -> List[ImportInfo]:
        """获取标准模板导入"""
        imports = []
        
        # 只导入模板中实际使用的模块
        imports.append(ImportInfo(
            module="serde",
            items=["Deserialize", "Serialize"],
            import_type=ImportType.STD
        ))
        
        imports.append(ImportInfo(
            module="serde_json",
            items=["Value"],
            import_type=ImportType.STD
        ))
        
        # 添加HashMap导入，这是必需的
        imports.append(ImportInfo(
            module="std::collections",
            items=["HashMap"],
            import_type=ImportType.STD
        ))
        
        return imports
    
    def validate_imports(self, imports: List[ImportInfo]) -> List[str]:
        """验证导入的有效性"""
        errors = []
        
        for imp in imports:
            # 检查重复导入
            if imp.import_type == ImportType.STD:
                if imp.module in self.standard_imports:
                    expected_items = self.standard_imports[imp.module]
                    for item in imp.items:
                        if item not in expected_items and not imp.is_glob:
                            errors.append(f"标准库 {imp.module} 中没有项目 {item}")
        
        return errors
