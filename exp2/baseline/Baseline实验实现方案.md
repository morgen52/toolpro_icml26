# Baseline 实验实现方案（exp2）

本文档规划在 `exp2/baseline/` 下实现「仅通过 MCP 工具调用 Directus」的 baseline Agent 评测流程，与 `exp2/实验设计.md` 中的 Case 1–3 对齐。实现阶段可在本目录继续补充 `mcp_server/`、`runner/` 等子目录与代码。

---

## 1. 目标与范围

| 项目 | 说明 |
|------|------|
| **Baseline 含义** | Agent 每步仅输出**可解析的工具调用 JSON**；执行器调用 MCP 工具（实质为 Directus REST），将返回写入对话历史，再请求 LLM 决策；循环直至 Agent 声明结束或达到步数上限。 |
| **任务来源** | `exp2/实验设计.md` 中 Case 1、2、3 的自然语言 workflow + 文末各 Case **预期最终状态表格**。 |
| **成功判定** | 运行结束后由**验证器**拉取当前 `customers` / `orders` / `exchange_logs`（GET），与对应 Case 的预期结构对比；一致则计为**正确**。Agent 自行 `stop` 不代表通过验证。 |
| **指标** | （1）**最终正确率**：`正确 Case 数 / 总 Case 数`（或多次重复实验时的平均正确率，实现时二选一并在报告中写清）；（2）**全流程时间开销**：自「初始化完成」到「验证结束」的墙钟时间（可按 Case 单独计时或整批计时，实现时写清）。 |

**不在本 baseline 首版范围**：`experiment/mcp-server` 中的 Memos、MinIO 工具；ToolPro 的 `CLIENT_PORT` / `SERVER_PORT`（`.env` 中 8000/8001）与 exp2 Directus 任务无直接关系，baseline **不依赖** 这两个端口。

---

## 2. 端口与配置：与 `experiment/mcp-*` 对齐

`exp2/实验设计.md` 中的 API 形态为 Directus REST（`/items/...`）。与现有实验工程保持一致：

| 配置项 | 参照来源 | Baseline 约定 |
|--------|-----------|----------------|
| Directus 基址 | `experiment/mcp-server/settings.toml` → `[directus] base_url` | 默认 `http://localhost:8055` |
| Directus 管理员 | 同上 `admin_email` / `admin_password` | 与 `init_directus_forms.py` 一致：`DIRECTUS_ADMIN_EMAIL`、`DIRECTUS_ADMIN_PASSWORD`；可选 `DIRECTUS_ACCESS_TOKEN` |
| 覆盖方式 | `exp2/init_directus_forms.py` 已使用环境变量 | **初始化器、MCP 服务端、验证器** 均读取同一套 `DIRECTUS_*`，避免与 `8055` 默认值不一致 |

**说明**：`experiment/mcp-client/client_config.toml` 中的 LLM 字段仅作旧客户端示例；本 baseline 的 LLM **必须** 从项目根目录 `.env` 读取 OpenRouter 变量（见第 4 节），不强制与 `client_config.toml` 一致。

---

## 3. 目录规划（建议）

在 `exp2/baseline/` 下逐步落地（名称可按实现微调）：

```
exp2/baseline/
├── Baseline实验实现方案.md          # 本文档
├── LLM工具调用输出规范.md           # LLM 输出 JSON 的通用 Prompt 与约束
├── mcp_server/                      # 独立 MCP 服务（stdio 或 SSE 二选一，与 runner 约定一致）
│   ├── settings.toml                # 可选：默认 Directus URL，可被环境变量覆盖
│   ├── tools 实现（GET/PATCH/POST 等到 Directus）
│   └── requirements.txt
├── initializer.py                   # 封装 init_directus_forms（子进程 / 可选同进程）
├── validator.py                     # GET + 与 expectations 对比 → ValidationResult
├── _directus.py                     # 加载 init 模块中的 DirectusClient
├── __main__.py                      # CLI：init | validate N | run（主流程）
├── directus_tools.py                # 与 MCP 等价的 GET/PATCH/POST（进程内）
├── case_prompts.py                  # Case 1–3 用户任务正文
├── agent.py                         # OpenRouter 循环 + JSON tool_call/stop
├── run_baseline_test.py             # 主流程：批次 × Case、指标与 logs/
├── README.md                        # 使用说明与目录导读
├── runner/                          # （可选）后续可拆分的评测子模块占位
├── expectations/                    # 由脚本从 实验设计.md 生成（勿手改；改表后请重跑脚本）
│   ├── case1.json
│   ├── case2.json
│   └── case3.json
└── logs/                            # 可选：每次运行的轨迹与原始 LLM 输出
```

**原则**：MCP 仅作为「工具边界」；**业务逻辑与分支判断全部由 LLM** 根据历史中的工具返回完成。

**预期 JSON 生成**：运行 `python exp2/build_baseline_expectations.py`（仓库根目录）。源文件默认为 `exp2/实验设计.md`，输出目录为 `exp2/baseline/expectations/`。可通过环境变量 `EXP2_DESIGN_MD`、`EXP2_EXPECTATIONS_DIR` 覆盖路径。`caseN.json` 中 `collections` 与文档表格一致；`exchange_logs` 在 Case 3 中仅序列化**用于判定的字段**（见第 7 节）。

---

## 4. MCP 服务器设计要点

### 4.1 职责

- 向 baseline Agent **仅暴露**与 Directus REST 能力等价的工具（避免 Agent 直接拼 HTTP URL 绕过 MCP 时可由 runner 强制，但推荐工具层即为唯一写出口）。
- 认证：使用与初始化相同的 Token 或登录态（静态 Token 或启动时 login），**不要**把密钥传给 LLM；工具内部附带 `Authorization`。

### 4.2 工具形态（推荐）

为贴近 `实验设计.md` 中的查询串与 Body，同时控制工具数量，推荐 **泛型 REST 工具**（命名示例）：

| 工具名 | 作用 |
|--------|------|
| `directus_get` | `GET /items/{collection}`，支持 query 参数（filter、fields、sort、limit 等），返回 JSON 文本 |
| `directus_patch` | `PATCH /items/{collection}/{id}`，body 为 `{ "data": { ... } }` |
| `directus_post` | `POST /items/{collection}`，body 符合 Directus 批量/单条约定（与 `init_directus_forms.py` 注释一致：注意 POST 是否用数组由 Directus 版本与集合配置决定；Case 3 的 `exchange_logs` 为单条创建时可封装为对象） |

可选：`directus_get_by_path`（若需完全复刻带复杂 filter 的 query string）。

**与 `experiment/mcp-server` 的关系**：现有仓库中的 Directus 工具面向「文章」场景；baseline **新建** `exp2/baseline/mcp_server/`，不修改 `experiment/mcp-server`，但 **Directus 的 host:port 与认证默认值** 与 `settings.toml` / `init_directus_forms.py` 对齐。

### 4.3 Agent 侧接入

- Runner 使用 MCP 客户端库连接本目录下的 MCP 进程（方式与 `experiment/mcp-client` 类似：stdio 启动子进程或连接已启动服务）。
- 每步：解析 LLM 输出 JSON → 若为 `tool_call` 则 `call_tool` → 将 `role=assistant` 的原始输出与 `role=tool` 的字符串结果追加到历史 → 再次请求 LLM。

---

## 5. Agent 循环规范

| 规则 | 说明 |
|------|------|
| **LLM 配置** | 从项目根 `.env` 读取：`OPENROUTER_API_KEY`、`OPENROUTER_MODEL`、`OPENROUTER_BASE_URL`（与现有 `env.example` / 模板一致）。 |
| **每步输出** | **仅允许** 单条合法 JSON（见 `LLM工具调用输出规范.md`）：要么 `tool_call`，要么 `stop`（或等价终止标识）。 |
| **历史** | 包含：系统 Prompt、任务描述、各轮 assistant JSON、各轮 tool 返回（建议原文 JSON 字符串化），便于模型做条件分支与循环判断。 |
| **最大步数** | **25** 步（一步 = 一次 LLM 请求；若仅允许每步一次工具，则最多 25 次工具调用，实现时写死并日志记录）。 |
| **终止** | Agent 返回 `stop`：结束循环，**仍执行验证器**（不因模型认为完成而跳过验证）。 |
| **步数用尽** | 第 25 步后强制结束循环，**仍执行验证器**（可能判失败）。 |

---

## 6. 初始化器

| 项目 | 说明 |
|------|------|
| **功能** | 每个 Case **开始前**（以及可选：整套实验开始前一次）将 Directus 中 `customers`、`orders`、`exchange_logs` 恢复为 `exp2/实验设计.md` 所述**共享初始数据**。 |
| **实现方式** | **优先**：子进程调用 `python exp2/init_directus_forms.py`（与工作目录、Python 路径约定好）；或 **import** 其 `run()`（需处理路径与副作用，避免重复执行冲突）。 |
| **环境** | 与脚本一致：`DIRECTUS_BASE_URL`、`DIRECTUS_ADMIN_*`、`DIRECTUS_ACCESS_TOKEN` 等。 |
| **失败处理** | 初始化抛错则该 Case 记为错误/跳过，并记录日志，不进入 Agent 循环。 |

---

## 7. 验证器

| 项目 | 说明 |
|------|------|
| **触发时机** | Agent 循环结束（`stop` 或 25 步用尽）后**立即**执行。 |
| **对比基准** | **`exp2/baseline/expectations/caseN.json`**（由 `exp2/build_baseline_expectations.py` 从 `exp2/实验设计.md` 生成）。人工修改表格后须重跑脚本，避免 JSON 与文档漂移。 |
| **数据来源** | 对 `customers`、`orders`、`exchange_logs` 执行 **GET**（`limit=-1`、建议 `sort=id`），拉取与期望字段并集相关的 `fields`（或全字段再于验证器内子集对比）。 |

### 7.1 `customers` / `orders`

- 按主键 **`id`** 对齐期望与实况中的记录。
- 对 JSON 中**出现的每个字段**做相等性比较（类型与值一致）；`items` 等数组字段按**元素序列**比较（与表格 / API 约定一致）。
- 实况中**不得缺失**期望 `id`；**额外记录**是否判失败由实现约定（建议：与初始数据 schema 一致时，仅允许期望中出现的 `id`，多出的行判失败）。

### 7.2 `exchange_logs`（宽松但答案唯一）

目标：**评估答案唯一、确定**，不依赖执行时刻或自增主键的偶然取值。

| 规则 | 说明 |
|------|------|
| **不参与比较的字段** | **`created_at`、`updated_at`** 及一切时间戳、服务端生成且每次运行可能变化的字段；**`id` 亦不纳入相等性比较**（避免与自增策略耦合）。 |
| **参与比较的字段（固定三元组）** | 仅 **`order_number`、`old_items`、`new_items`**。三者与 `expectations/caseN.json` 中 `collections.exchange_logs` 每条记录一致；数组字段规范化后与期望逐项相等。 |
| **条数（单次成功场景）** | Case 1、2：期望条数为 **0**，实况应为空列表。Case 3：期望条数为 **1**；实况在**忽略** `id`/时间戳后，能且仅能匹配到**一条**与期望三元组一致的记录；**0 条或多于 1 条**均判失败。 |
| **规范化建议** | 从 Directus GET 结果中抽取上述三字段；`old_items`/`new_items` 若为 JSON 字符串需解析后再比；比较前可对字符串做 `strip`，避免首尾空白导致假阴性。 |

`caseN.json` 内的 `validation.exchange_logs`（`compare_only_fields`、`ignore_fields`、`notes`）与上表一致，供验证器直接读取配置，避免硬编码分叉。

### 7.3 非幂等 / 重复执行扩展（可选）

若后续评测「同一 Case 连续执行两次且无 guard」，可另设期望：例如 Case 3 期望 `exchange_logs` 条数为 2 且两条三元组相同；**默认 baseline 单次运行仍以当前 `case3.json`（恰好 1 条）为准**。

### 7.4 文档与 CSV 初始数据

以 **`实验设计.md` 预期表格 → 生成 JSON** 为唯一验收数据链；若 `init_directus_forms.py` 所用 CSV 与表格不一致，应修正 CSV 或表格后重跑生成脚本。

验证器**不使用 LLM**，保证判定客观、可重复。

---

## 8. 评测流程（单次批跑伪流程）

1. 加载 `.env`，启动/连接 MCP（或直接由 runner 内嵌工具调用，仍建议通过 MCP 边界与论文描述一致）。
2. 对每个 `case_id` in `[1,2,3]`（或配置列表）：
   - 记录 `t0`；
   - 运行初始化器；
   - 注入该 Case 的任务说明（来自 `实验设计.md` 的 workflow 描述，可模板化）；
   - Agent 循环（≤25 步）；
   - 运行验证器 → 得到 `pass/fail`；
   - 记录 `t1`，本 Case 耗时 `t1 - t0`。
3. 汇总：`accuracy = mean(pass)` 或 `count(pass)/3`；`total_time = sum(case_times)` 或端到端单计时，与论文/报告一致即可。

---

## 9. 依赖与后续工作清单

- [x] 工具层：`directus_tools.py` 提供 `directus_get` / `directus_patch` / `directus_post`（进程内，语义同 MCP；独立 `mcp_server/` 可后续补充）。
- [x] Agent + 主流程：`agent.py`、`run_baseline_test.py`；OpenRouter + JSON 解析 + 25 步；`python -m exp2.baseline run ...`。
- [x] `expectations/case{1,2,3}.json`：运行 `python exp2/build_baseline_expectations.py` 自 `实验设计.md` 生成。
- [x] 初始化：`exp2/baseline/initializer.py`（子进程默认）/ `initialize_directus_in_process()`；CLI：`python -m exp2.baseline init`。
- [x] 验证器：`exp2/baseline/validator.py`（`validate_case` + `ValidationResult`）；CLI：`python -m exp2.baseline validate <1|2|3>`。
- [ ] （可选）批量重复运行与随机顺序，用于方差估计。

---

## 10. 相关文件索引

| 文件 | 用途 |
|------|------|
| `exp2/实验设计.md` | Case 描述与预期表 |
| `exp2/build_baseline_expectations.py` | 解析预期表 → `baseline/expectations/caseN.json` |
| `exp2/baseline/expectations/caseN.json` | 验证器对比基准（机器可读） |
| `exp2/init_directus_forms.py` | 数据重置与初始 GET 自检 |
| `exp2/baseline/initializer.py` | Baseline 初始化器（封装上述脚本） |
| `exp2/baseline/validator.py` | Baseline 验证器（对照 `expectations/caseN.json`） |
| `exp2/baseline/_directus.py` | 从 `init_directus_forms` 加载 `DirectusClient` |
| `exp2/baseline/agent.py` | Baseline Agent（OpenRouter） |
| `exp2/baseline/run_baseline_test.py` | 主流程入口与指标汇总 |
| `exp2/baseline/README.md` | 目录说明与实验步骤示例 |
| `experiment/mcp-server/settings.toml` | Directus 默认 URL/账号参照 |
| `experiment/mcp-client/client_config.toml` | MCP 启动方式参照（LLM 以 `.env` 为准） |
| 项目根 `.env` | `OPENROUTER_*`、`DIRECTUS_*`（若已配置） |
