"""
MCP服务器实现
"""
import asyncio
import json
import logging
from typing import Any, Dict, List
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import (
    Resource, Tool, TextContent, ImageContent, EmbeddedResource,
    CallToolRequest, CallToolResult, ListToolsRequest, ListToolsResult,
    ListResourcesRequest, ListResourcesResult, ReadResourceRequest, ReadResourceResult
)
from tools import (
    initialize_tools,
    directus_get_draft_articles,
    directus_update_articles_author,
    memos_get_memos,
    memos_update_visibility,
    get_traffic_stats,
    reset_traffic_stats,
)
from baseline_tool_bridge import BASELINE_TOOL_NAMES, call_baseline_tool

_log = logging.getLogger("mcp_local_apis_server")

# 在模块级别初始化工具
initialize_tools()


def _baseline_mcp_tool_definitions() -> List[Tool]:
    """与 ``exp2/baseline/directus_tools.TOOL_LIST_DOC`` 一致，委托 ``DirectusToolRunner``。"""
    return [
        Tool(
            name="get_items",
            description="Directus GET /items/{collection}（Baseline DirectusToolRunner）",
            inputSchema={
                "type": "object",
                "properties": {
                    "collection": {"type": "string", "description": "集合名"},
                    "query": {"type": "object", "description": "查询参数（filter、fields、limit 等）"},
                },
                "required": ["collection"],
            },
        ),
        Tool(
            name="patch_item",
            description="Directus PATCH /items/{collection}/{id}",
            inputSchema={
                "type": "object",
                "properties": {
                    "collection": {"type": "string"},
                    "item_id": {"type": ["string", "integer"]},
                    "data": {"type": "object"},
                },
                "required": ["collection", "item_id", "data"],
            },
        ),
        Tool(
            name="post_items",
            description="Directus POST /items/{collection}",
            inputSchema={
                "type": "object",
                "properties": {
                    "collection": {"type": "string"},
                    "records": {"type": "array"},
                },
                "required": ["collection", "records"],
            },
        ),
        Tool(
            name="prepare_bench_seed",
            description="准备 Bench 种子数据（Baseline）",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="minio_upload_object",
            description="上传对象到 MinIO（Baseline，与 ToolPro 一致）",
            inputSchema={
                "type": "object",
                "properties": {
                    "object_name": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["object_name"],
            },
        ),
        Tool(
            name="minio_list_objects",
            description="列出 MinIO 对象键（按 prefix）",
            inputSchema={
                "type": "object",
                "properties": {"prefix": {"type": "string", "default": ""}},
                "required": [],
            },
        ),
        Tool(
            name="minio_get_object",
            description="从 MinIO 下载对象内容",
            inputSchema={
                "type": "object",
                "properties": {"object_name": {"type": "string"}},
                "required": ["object_name"],
            },
        ),
        Tool(
            name="minio_copy_object",
            description="MinIO 复制对象",
            inputSchema={
                "type": "object",
                "properties": {
                    "source_key": {"type": "string"},
                    "target_key": {"type": "string"},
                },
                "required": ["source_key", "target_key"],
            },
        ),
        Tool(
            name="minio_move_object",
            description="MinIO 移动对象",
            inputSchema={
                "type": "object",
                "properties": {
                    "source_key": {"type": "string"},
                    "target_key": {"type": "string"},
                },
                "required": ["source_key", "target_key"],
            },
        ),
        Tool(
            name="minio_delete_object",
            description="删除 MinIO 对象",
            inputSchema={
                "type": "object",
                "properties": {"object_name": {"type": "string"}},
                "required": ["object_name"],
            },
        ),
        Tool(
            name="memos_create",
            description="创建 Memos 备忘",
            inputSchema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "visibility": {"type": "string", "enum": ["PRIVATE", "PUBLIC"], "default": "PRIVATE"},
                },
                "required": ["title", "content"],
            },
        ),
        Tool(
            name="memos_list_recent",
            description="列出最近 Memos（可按标题子串过滤）",
            inputSchema={
                "type": "object",
                "properties": {
                    "title_contains": {"type": "string", "default": ""},
                    "limit": {"type": "integer", "default": 20},
                },
                "required": [],
            },
        ),
        Tool(
            name="memos_delete",
            description="按名称删除 Memos",
            inputSchema={
                "type": "object",
                "properties": {"memo_name": {"type": "string"}},
                "required": ["memo_name"],
            },
        ),
    ]


class LocalAPIsMCPServer:
    """本地APIs MCP服务器"""
    
    def __init__(self):
        self.server = Server("local-apis-mcp-server")
        self.setup_handlers()
    
    def setup_handlers(self):
        """设置MCP处理器"""
        
        @self.server.list_tools()
        async def handle_list_tools() -> List[Tool]:
            """列出所有可用工具"""
            return _baseline_mcp_tool_definitions() + [
                Tool(
                    name="directus_get_draft_articles",
                    description="获取Directus草稿文章列表",
                    inputSchema={
                        "type": "object",
                        "properties": {},
                        "required": []
                    },
                    examples=[
                        {
                            "success": True,
                            "data": [
                                {
                                    "id": 1,
                                    "title": "test1",
                                    "status": "Draft",
                                    "author": 1
                                }
                            ],
                            "count": 1
                        }
                    ]
                ),
                Tool(
                    name="directus_update_articles_author",
                    description="更新Directus文章作者",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "article_ids": {
                                "type": "array",
                                "items": {"type": "integer"},
                                "description": "文章ID列表"
                            },
                            "author_id": {
                                "type": "integer",
                                "description": "作者ID"
                            }
                        },
                        "required": ["article_ids", "author_id"]
                    },
                    examples=[
                        {
                            "success": True,
                            "data": [
                                {
                                    "id": 4,
                                    "title": "test4",
                                    "status": "Draft",
                                    "author": 1
                                }
                            ],
                            "count": 1,
                            "message": "作者更新成功"
                        }
                    ]
                ),
                Tool(
                    name="memos_get_memos",
                    description="获取Memos备忘录列表",
                    inputSchema={
                        "type": "object",
                        "properties": {},
                        "required": []
                    },
                    examples=[
                        {
                            "success": True,
                            "data": [
                                {
                                    "name": "memos/oKV55fH3cQqL46E3uA3zWk",
                                    "state": "NORMAL",
                                    "creator": "users/1",
                                    "createTime": "2025-09-29T06:55:07Z",
                                    "updateTime": "2025-09-29T06:55:07Z",
                                    "displayTime": "2025-09-29T06:55:07Z",
                                    "content": "999",
                                    "visibility": "PUBLIC",
                                    "pinned": False,
                                    "tags": [],
                                    "parent": None,
                                    "snippet": "999\n"
                                }
                            ],
                            "count": 1
                        }
                    ]
                ),
                Tool(
                    name="memos_update_visibility",
                    description="更新Memos备忘录可见性",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "memo_name": {
                                "type": "string",
                                "description": "备忘录名称"
                            },
                            "visibility": {
                                "type": "string",
                                "description": "可见性设置",
                                "enum": ["PRIVATE", "PUBLIC"],
                                "default": "PUBLIC"
                            }
                        },
                        "required": ["memo_name"]
                    },
                    examples=[
                        {
                            "success": True,
                            "message": "Memo memos/oKV55fH3cQqL46E3uA3zWk visibility updated to PUBLIC"
                        }
                    ]
                ),
                Tool(
                    name="get_traffic_stats",
                    description="获取当前网络流量统计",
                    inputSchema={
                        "type": "object",
                        "properties": {},
                        "required": []
                    },
                    examples=[
                        {
                            "success": True,
                            "traffic_stats": {
                                "total_requests": 10,
                                "total_bytes": 1024,
                                "requests_per_minute": 5
                            }
                        }
                    ]
                ),
                Tool(
                    name="reset_traffic_stats",
                    description="重置网络流量统计",
                    inputSchema={
                        "type": "object",
                        "properties": {},
                        "required": []
                    },
                    examples=[
                        {
                            "success": True,
                            "message": "Traffic stats reset successfully"
                        }
                    ]
                )
            ]
        
        @self.server.call_tool()
        async def handle_call_tool(name: str, arguments: Dict[str, Any]) -> List[TextContent]:
            """处理工具调用"""
            _log.debug("tools/call name=%s args=%s", name, arguments)

            try:
                if name in BASELINE_TOOL_NAMES:
                    _log.debug("baseline delegate: %s", name)
                    result = await asyncio.to_thread(
                        call_baseline_tool, name, arguments or {}
                    )
                elif name == "directus_get_draft_articles":
                    result = await directus_get_draft_articles()
                elif name == "directus_update_articles_author":
                    article_ids = arguments.get("article_ids")
                    author_id = arguments.get("author_id")
                    result = await directus_update_articles_author(article_ids, author_id)
                elif name == "memos_get_memos":
                    result = await memos_get_memos()
                elif name == "memos_update_visibility":
                    memo_name = arguments.get("memo_name")
                    visibility = arguments.get("visibility", "PUBLIC")
                    result = await memos_update_visibility(memo_name, visibility)
                elif name == "get_traffic_stats":
                    stats = get_traffic_stats()
                    result = {
                        "success": True,
                        "traffic_stats": stats
                    }
                    _log.debug("traffic_stats keys=%s", list(stats.keys())[:6])
                elif name == "reset_traffic_stats":
                    reset_traffic_stats()
                    result = {
                        "success": True,
                        "message": "Traffic stats reset successfully"
                    }
                else:
                    _log.warning("unknown tool: %s", name)
                    result = {
                        "success": False,
                        "error": f"Unknown tool: {name}"
                    }

                response_text = json.dumps(result, ensure_ascii=False, indent=2)
                _log.debug("tools/call response chars=%s", len(response_text))
                
                return [TextContent(
                    type="text",
                    text=response_text
                )]
                
            except Exception as e:
                _log.exception("tools/call failed name=%s: %s", name, e)
                error_result = {
                    "success": False,
                    "error": f"Tool execution failed: {str(e)}"
                }
                return [TextContent(
                    type="text",
                    text=json.dumps(error_result, ensure_ascii=False, indent=2)
                )]
    
    async def run(self):
        """运行MCP服务器"""
        # 启动服务器
        async with stdio_server() as (read_stream, write_stream):
            # 使用服务器实例创建初始化选项
            init_options = self.server.create_initialization_options()
            await self.server.run(read_stream, write_stream, init_options)


def create_server() -> LocalAPIsMCPServer:
    """创建MCP服务器实例"""
    return LocalAPIsMCPServer()
