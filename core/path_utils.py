"""
跨平台路径工具模块
提供统一的路径管理功能，确保跨平台兼容性
"""
import os
from pathlib import Path
from typing import Union, Optional

class PathUtils:
    """跨平台路径工具类"""
    
    @staticmethod
    def get_project_root() -> Path:
        """获取项目根目录"""
        return Path(__file__).parent.parent
    
    @staticmethod
    def get_experiment_dir() -> Path:
        """获取experiment目录"""
        return PathUtils.get_project_root() / "experiment"
    
    @staticmethod
    def get_mcp_client_dir() -> Path:
        """获取MCP客户端目录"""
        return PathUtils.get_experiment_dir() / "mcp-client"
    
    @staticmethod
    def get_mcp_server_dir() -> Path:
        """获取MCP服务器目录"""
        return PathUtils.get_experiment_dir() / "mcp-server"
    
    @staticmethod
    def get_temp_dir() -> Path:
        """获取临时目录"""
        temp_dir = PathUtils.get_project_root() / "temp"
        temp_dir.mkdir(exist_ok=True)
        return temp_dir
    
    @staticmethod
    def get_cache_dir() -> Path:
        """获取缓存目录"""
        cache_dir = PathUtils.get_project_root() / "cache"
        cache_dir.mkdir(exist_ok=True)
        return cache_dir
    
    @staticmethod
    def get_results_dir(subdir: str = "") -> Path:
        """获取结果目录"""
        results_dir = PathUtils.get_project_root() / "results"
        if subdir:
            results_dir = results_dir / subdir
        results_dir.mkdir(parents=True, exist_ok=True)
        return results_dir
    
    @staticmethod
    def get_templates_dir() -> Path:
        """获取模板目录"""
        return PathUtils.get_project_root() / "templates"
    
    @staticmethod
    def safe_join(*paths: Union[str, Path]) -> Path:
        """安全的路径拼接"""
        return Path(*paths)
    
    @staticmethod
    def get_config_file(config_name: str) -> Path:
        """获取配置文件路径"""
        if config_name == "client_config":
            return PathUtils.get_mcp_client_dir() / "client_config.toml"
        elif config_name == "server_settings":
            return PathUtils.get_mcp_server_dir() / "settings.toml"
        elif config_name == "performance_config":
            return PathUtils.get_project_root() / "client" / "performance_config.json"
        else:
            return PathUtils.get_project_root() / config_name
    
    @staticmethod
    def ensure_dir_exists(path: Union[str, Path]) -> Path:
        """确保目录存在，如果不存在则创建"""
        path_obj = Path(path)
        path_obj.mkdir(parents=True, exist_ok=True)
        return path_obj
    
    @staticmethod
    def get_relative_path(from_path: Union[str, Path], to_path: Union[str, Path]) -> Path:
        """获取相对路径"""
        return Path(to_path).relative_to(Path(from_path))
    
    @staticmethod
    def is_subpath(parent: Union[str, Path], child: Union[str, Path]) -> bool:
        """检查child是否是parent的子路径"""
        try:
            Path(child).relative_to(Path(parent))
            return True
        except ValueError:
            return False
