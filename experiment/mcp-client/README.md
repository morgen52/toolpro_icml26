# MCP Client

这是一个 MCP (Model Context Protocol) 客户端，用于连接和管理多个 MCP 服务器，并通过 LLM 进行智能工具调用。

## 功能特性

- **多服务器管理**: 同时连接和管理多个 MCP 服务器
- **智能工具调用**: 通过 LLM 分析用户意图并自动选择合适的工具
- **交互式界面**: 支持命令行交互式对话
- **配置化管理**: 通过 TOML 配置文件管理服务器和 LLM 设置
- **异步处理**: 基于 asyncio 的高性能异步处理

## 文件结构

```
mcp-client/
├── client_config.toml    # 配置文件
├── client_core.py        # MCP 协议核心实现
├── session_manager.py    # 会话管理器
├── main.py              # 主程序
├── requirements.txt     # 依赖包
└── README.md           # 说明文档
```

## 安装和配置

1. **安装依赖**:
```bash
pip install -r requirements.txt
```

2. **配置服务器**:
编辑 `client_config.toml` 文件，配置要连接的 MCP 服务器：

```toml
[servers.local_apis]
name = "local-apis"
description = "本地APIs MCP服务器"
command = ["python", "run_server.py"]
working_directory = "../mcp-server"
enabled = true
```

3. **配置 LLM**:
在 `client_config.toml` 中配置 LLM 设置：

```toml
[llm]
model = "qwen-turbo"
base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
api_key = "your-api-key"
```

## 使用方法

### 交互式模式

```bash
python main.py
```

启动后可以输入消息与助手对话，助手会根据需要自动调用相应的工具。

### 单次消息模式

```bash
python main.py "帮我获取备忘录列表"
```

直接处理单条消息并返回结果。

## 配置说明

### 服务器配置

每个服务器需要配置以下参数：

- `name`: 服务器唯一标识
- `description`: 服务器描述
- `command`: 启动服务器的命令（数组格式）
- `working_directory`: 服务器工作目录
- `enabled`: 是否启用该服务器

### LLM 配置

- `model`: LLM 模型名称
- `base_url`: LLM API 基础URL
- `api_key`: API 密钥

### 客户端配置

- `timeout`: 请求超时时间（秒）
- `max_retries`: 最大重试次数
- `log_level`: 日志级别

## 工具调用格式

当 LLM 需要调用工具时，会返回以下 JSON 格式：

```json
[
    {
        "server": "local-apis",
        "tool": "memos_get_memos",
        "arguments": {}
    }
]
```

## 示例对话

```
用户: 帮我获取备忘录列表
助手: 正在处理...

1. local-apis.memos_get_memos
   参数: {}
   结果: {
     "success": true,
     "data": [
       {
         "id": 1,
         "content": "示例备忘录",
         "visibility": "PUBLIC"
       }
     ]
   }
```

## 日志

客户端会生成详细的日志信息，包括：
- 服务器启动和连接状态
- 工具调用过程
- 错误和异常信息

日志文件：`mcp_client.log`

## 故障排除

1. **服务器启动失败**: 检查 `command` 和 `working_directory` 配置是否正确
2. **LLM 调用失败**: 检查 API 密钥和网络连接
3. **工具调用失败**: 检查服务器是否正常运行，工具名称是否正确

## 扩展

要添加新的 MCP 服务器：

1. 在 `client_config.toml` 中添加新的服务器配置
2. 确保服务器实现了标准的 MCP 协议
3. 重启客户端即可自动连接新服务器
