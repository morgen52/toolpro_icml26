"""
数据模型定义，用于API交互和MCP协议
"""
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field
from enum import Enum


class DirectusArticle(BaseModel):
    """Directus文章模型"""
    id: int
    title: Optional[str] = None
    status: Optional[str] = None
    author: Optional[int] = None


class DirectusArticlesResponse(BaseModel):
    """Directus文章列表响应模型"""
    data: List[DirectusArticle]


class MemosVisibility(str, Enum):
    """Memos可见性枚举"""
    VISIBILITY_UNSPECIFIED = "VISIBILITY_UNSPECIFIED"
    PRIVATE = "PRIVATE"
    PUBLIC = "PUBLIC"


class MemosMemo(BaseModel):
    """Memos备忘录模型"""
    name: str
    state: str = "STATE_UNSPECIFIED"
    creator: str
    createTime: str
    updateTime: str
    displayTime: str
    content: str
    visibility: MemosVisibility = MemosVisibility.VISIBILITY_UNSPECIFIED
    pinned: bool = False
    tags: List[str] = []
    parent: Optional[str] = None
    snippet: Optional[str] = None


class MemosResponse(BaseModel):
    """Memos响应模型"""
    memos: List[MemosMemo]
    nextPageToken: Optional[str] = None
    totalSize: int


class MemosUpdateRequest(BaseModel):
    """Memos更新请求模型"""
    name: Optional[str] = None
    state: Optional[str] = None
    displayTime: Optional[str] = None
    content: Optional[str] = None
    visibility: Optional[MemosVisibility] = None
    pinned: Optional[bool] = None


class MinioObjectInfo(BaseModel):
    """MinIO对象信息模型"""
    bucket_name: str
    object_name: str
    size: int
    etag: str
    last_modified: str


class ApiError(Exception):
    """API错误异常类"""
    def __init__(self, error: str, message: str, status_code: int):
        self.error = error
        self.message = message
        self.status_code = status_code
        super().__init__(f"{error}: {message} (Status: {status_code})")
