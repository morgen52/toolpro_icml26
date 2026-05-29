# 本地APIs MCP服务器

这是一个MCP（Model Context Protocol）服务器，为三个本地应用提供API工具接口：

- **Directus**: 内容管理系统
- **Memos**: 备忘录应用
- **MinIO**: 对象存储服务

## 功能特性

### Directus工具
- `directus_get_draft_articles`: 获取草稿文章列表
- `directus_update_articles_author`: 更新文章作者

### Memos工具
- `memos_get_memos`: 获取备忘录列表
- `memos_update_visibility`: 更新备忘录可见性

### MinIO工具
- `minio_upload_object`: 上传对象
- `minio_get_object`: 下载对象

## 安装和运行

1. 安装依赖：
```bash
pip install -r requirements.txt
```

2. 确保三个本地应用正在运行：
   - Directus: http://localhost:8055
   - Memos: http://localhost:5230
   - MinIO: http://127.0.0.1:9000

3. 运行MCP服务器：
```bash
python run_server.py
```

## 配置

所有配置都在 `settings.toml` 文件中管理，包括：
- 各服务的URL和端口
- 认证信息
- API版本等

## 使用示例

服务器启动后，LLM可以通过MCP协议调用这些工具：

```python
# 获取Directus草稿文章列表
articles_result = await call_tool("directus_get_draft_articles")

# 更新文章作者
result = await call_tool("directus_update_articles_author", {
    "article_ids": [1, 2, 3],
    "author_id": 1
})

# 获取Memos备忘录
result = await call_tool("memos_get_memos")

# 更新备忘录可见性
result = await call_tool("memos_update_visibility", {
    "memo_name": "memo-123",
    "visibility": "PUBLIC"
})

# 上传文件到MinIO
result = await call_tool("minio_upload_object", {
    "object_name": "hello.txt",
    "content": "Hello MinIO"
})

# 从MinIO下载文件
result = await call_tool("minio_get_object", {
    "object_name": "hello.txt"
})
```
