# exp2 Case4 使用说明

## 目标

Case4 验证以下流程：

- 上传 `bench_seed/` 里的 5 个文本到 `incoming/`
- 下载并按内容分类
  - 同时包含 `invoice` 和 `paid` -> 复制到 `processed/finance/`
  - 包含 `refund` 或 `claim` -> 移动到 `processed/followup/` 并创建 `[FOLLOWUP] 文件名` 的 memo
  - 包含 `draft` 或 `review` -> 移动到 `processed/review/`
  - 其他 -> 保持在 `incoming/`
- 验证分类结果
- 验证后由代码自动清理本次实验创建的数据（MinIO 和 Memos）

## 目录结构

- `config.py`: 读取 `experiment/mcp-server/settings.toml`
- `seed_data.py`: 生成测试种子文件
- `storage_client.py`: MinIO 操作封装
- `memos_client.py`: Memos 操作封装
- `validator.py`: Case4 结果校验 + 验证后清理
- `cleanup.py`: 清理辅助能力
- `metrics.py`: 指标存储与对比 CSV 生成

## 运行方式

### 通过 Baseline/ToolPro 框架运行

```powershell
python -m exp2.baseline run --batches 1 --cases 4 --quiet-agent
python -m exp2.ToolPro --batches 1 --cases 4 --language rust
```

## 指标定义（Case4）

- `Average Latency (s)`: 单次 Case4 运行总耗时
- `Client-side Traffic (bytes)`: 与 LLM 交互请求/响应字节总和
- `Success Rate (accuracy)`: 验证通过率（通过=1.0，失败=0.0）
- `Fallback Rate`: 默认 0.0（0%）

指标输出位置：

- `exp2/exp_case4/results/case4_metrics_store.json`
- `exp2/exp_case4/results/case4_metrics_comparison.csv`

## 依赖与环境

- MinIO 和 Memos 连接参数来自：
  - `experiment/mcp-server/settings.toml`
- 必须保证：
  - MinIO endpoint 可连接，bucket 存在且有权限
  - Memos API 可连接且 token 有写入/删除权限

## 失败排查建议

- 连接超时：先检查 endpoint、防火墙、端口可达性
- 认证失败：检查 access token / access_key / secret_key
- Case4 通过后会在验证器阶段自动清理相关对象与 memo
