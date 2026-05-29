# exp2 Baseline 评测目录说明

本目录实现 **Baseline Agent 实验**：在 Directus 上通过 **OpenRouter LLM** 以「仅输出 JSON 工具调用」的方式完成 `exp2/实验设计.md` 中的 Case 1–3，并由**验证器**对照 `expectations/caseN.json` 判定正误、统计**正确率**与**时间**。

---

## 目录结构

```
exp2/baseline/
├── README.md                      # 本说明
├── Baseline实验实现方案.md         # 架构与验证规则设计
├── LLM工具调用输出规范.md          # Agent 输出 JSON 约定
├── __init__.py                    # 包导出
├── __main__.py                    # CLI：init / validate / run
├── _directus.py                   # 验证器等：按 .env 连接 DirectusClient
├── initializer.py                 # 子进程或同进程调用 init_directus_forms
├── validator.py                   # GET 库表 vs expectations
├── directus_tools.py              # MCP 语义三工具 + 写死 Directus 连接 + TOOL_LIST_DOC
├── case_prompts.py                # 通用 MCP/输出规范片段 + 各 Case 纯业务描述
├── agent.py                       # OpenRouter 循环 + 工具执行（≤25 步）
├── run_baseline_test.py           # 主流程：批次 × Case → 初始化 → Agent → 验证 → 指标
├── expectations/
│   ├── case1.json
│   ├── case2.json
│   └── case3.json
└── results/baseline/              # 运行生成：{时间戳}_baseline.json（单文件含全会话）
```

---

## 各文件职责速查

| 文件 | 作用 |
|------|------|
| `directus_tools.py` | 将 **GET /items/{collection}**、**PATCH /items/{collection}/{id}**、**POST /items/{collection}** 封装为工具名 **`get_items`**、**`patch_item`**、**`post_items`**；调用时发起真实 HTTP；`TOOL_LIST_DOC` 为入参/返回的**文字说明书**并写入 System Prompt。**Directus 基址与认证与 `init_directus_forms.py` 默认值一致，以模块内常量写死（不读环境变量）。** |
| `case_prompts.py` | **`BASELINE_USER_PREAMBLE`**：说明 MCP 工具清单的理解方式、工具返回的阅读方式、回合 JSON 输出规范（**不出现**任何 URL/接口路径/参数拼装说明）。**`CASE_LOGIC_ONLY`**：各 Case **仅业务目标与分支逻辑**（与 `实验设计.md` 对齐，但不写「调哪个接口」）。`get_case_user_prompt` = 前两者拼接。 |
| `agent.py` | 从项目根 `.env` 读取 **OpenRouter**；每轮解析 `tool_call` / `stop`；工具侧使用 **`DirectusToolRunner()`**（内部连接见 `directus_tools` 常量）。**不再**向 Agent 传入外部 Directus client。 |
| `initializer.py` / `validator.py` / `_directus.py` | 初始化与验证仍通过 **`init_directus_forms` 默认逻辑 + 环境变量**（若你在 `.env` 中覆盖了 Directus，请确保与 `directus_tools.py` 写死值指向**同一实例**，否则会出现「Agent 改 A、验证器读 B」）。 |
| `run_baseline_test.py` | 串起 init → `run_baseline_agent` → `validate_case`；**无 CLI 参数时**在终端交互选择批次数与 Case；结果写入 `results/baseline/`。 |

---

## MCP 工具与 HTTP 对应（摘要）

完整参数规范见 `directus_tools.py` 内 **`TOOL_LIST_DOC`**（亦注入模型 system）。

| 工具名 | HTTP |
|--------|------|
| `get_items` | GET /items/{collection}（query 支持 filter、fields、sort、limit 等，见说明书） |
| `patch_item` | PATCH /items/{collection}/{item_id}，body 为 `{ "data": data }` |
| `post_items` | POST /items/{collection}，body 为**记录对象数组**（单条也用长度为 1 的数组，与 `init_directus_forms` 写入方式一致） |

接口总览可参考 **`exp2/api_calls_list.txt`**（Directus Items 段）。

---

## 实验设计概要（业务口径）

与 **`exp2/实验设计.md`** 一致；此处用业务语言概括（不写具体 API）：

- **Case 1**：先解析客户身份再解析待处理订单，再对目标订单改货品与总价。  
- **Case 2**：批量更新待处理订单地址、同步客户主地址，再按订单号做「未发货则换货」分支。  
- **Case 3**：对已交付目标订单做换货状态与货品更新，并写交换日志（旧货品集合须与数据侧一致；标准初始数据下验证期望含 `old_delivered_item_456`）。

**成功定义**：以 **`validator.py` + `expectations/caseN.json`** 为准，与 Agent 是否 `stop` 无关。

---

## 环境准备

1. **Python 依赖**：仓库根 `requirements.txt`（含 `httpx`、`python-dotenv`）。  
2. **Directus**：集合与字段已就绪；**Agent 工具**连接目标为 `directus_tools.py` 中写死的 `DIRECTUS_BASE_URL` / 令牌（与 `init_directus_forms.py` 默认相同）。**初始化脚本与验证器**仍读取 `.env` 中的 `DIRECTUS_*`（未设置时用脚本内默认），请与上述写死值保持一致实例。  
3. **LLM**（项目根 `.env`）：`OPENROUTER_API_KEY`、`OPENROUTER_MODEL`、`OPENROUTER_BASE_URL`。  
4. **预期 JSON**（PowerShell，仓库根目录）：  
   ```powershell
   python exp2/build_baseline_expectations.py
   ```

---

## 全流程示例（仓库根目录，PowerShell）

```powershell
Set-Location D:\code\ToolPro   # 按你的仓库路径修改

python -m exp2.baseline init
python -m exp2.baseline validate 2

# 交互式：依次选择批次数、Case（全部 / 自定义编号 / 逐项勾选）；无需额外参数
python -m exp2.baseline run

# 非交互（脚本/CI）：显式传入参数
python -m exp2.baseline run --batches 1 --cases all
```

也可直接调用模块（效果与 `run` 子命令一致）：

```powershell
python -m exp2.baseline.run_baseline_test
python -m exp2.baseline.run_baseline_test --batches 2 --cases 1,3
```

常用参数：`--max-steps`、`--no-init`、`--in-process-init`、`--quiet-init`、`--log-dir`（覆盖默认输出目录）。

### 结果目录与结果 JSON

默认输出目录为 **`exp2/baseline/results/baseline/`**（不存在会自动创建）。

每次会话仅写入 **`{时间戳}_baseline.json`**（`YYYYMMDD-HHMMSS`）：

| 字段 | 含义 |
|------|------|
| `config` | 批次数、Case 顺序、`max_steps` 等 |
| `per_batch` | 每一批一条：`wall_seconds`、`success`（该批内是否全部验证通过）、`passed_count` / `run_count` |
| `runs` | 每个 batch×case 一条：耗时、是否通过、`transcript`（每步含模型返回；`tool_result` 含完整 **`api_response`**） |
| `aggregate`（文件末尾） | 全会话总时间、`average_seconds_per_batch`、`average_seconds_per_run`、正确率、`by_case` 等 |

---

## Python API 片段

```python
from exp2.baseline import initialize_directus, run_baseline_agent, validate_case
from exp2.baseline._directus import connect_directus_from_env

initialize_directus(capture_output=True)
ar = run_baseline_agent(1, max_steps=25)
client = connect_directus_from_env()
try:
    vr = validate_case(1, client=client)
    print(ar.stop_reason, vr.passed, vr.errors)
finally:
    client.close()
```

---

## 与独立 MCP 进程的关系

当前工具在 **进程内** 实现，名称与说明书按 **MCP 暴露能力** 的方式组织；若后续接入真实 MCP Server，可保持 **`get_items` / `patch_item` / `post_items`** 三名与同一套参数语义，替换 `DirectusToolRunner` 的实现即可。
