# 窄门决策中心实施计划

> **给执行本计划的代理：** 必须使用 superpowers:subagent-driven-development（推荐）或 superpowers:executing-plans，按任务逐项实施。使用复选框（`- [ ]`）跟踪进度。

**目标：** 搭建窄门的本地决策工作台，将 OpenWatch 的来源、账号、原文、通知路由和运行状态作为「昨日复盘 → 今日输入 → 今日计划 → 收盘复盘」的情报与管理基础，不引入 AI 分析。

**架构：** OpenWatch 仍是采集、去重和投递的唯一权威来源。仅在本机监听的 OpenWatch 管理桥提供统一、不暴露敏感信息的管理 API。窄门后端调用该接口，并为 Web 控制台提供服务；窄门自身只保存界面偏好和管理操作审计记录。

**技术栈：** Python 3.14、FastAPI、SQLite、React、TypeScript、Vite，以及 OpenWatch 的 SQLite 数据库和本地控制服务。

**设计文档：** `docs/superpowers/specs/2026-11-08-opinion-center-design.md`

## 全局约束

- OpenWatch 是唯一负责采集和通知投递的系统。
- 各来源的专属内容字段与通知语义相互隔离。
- 所有管理 API 只绑定 `127.0.0.1`；不得返回或记录密钥、Cookie、令牌、浏览器会话或配对码。
- 全局启用的渠道与账号额外配置的渠道取并集；首期仅注册 Bark 投递渠道。
- 本期不包含 AI 观点生成、主题聚合、个股归因、持仓、交易体系或交易纪律。

## 后续待办

- 持仓：成本、仓位、关键位、止盈止损，以及与计划的关联。
- 交易体系：方法论、战法、适用条件与执行规则。
- 交易纪律：跨体系的全局风控与交易约束。

## 评审重点

- 历史内容若只有 `sent` 状态，必须显示「历史渠道明细未知」，不得推断 Bark 已投递。
- 账号停用后再启用，必须保留账号及此前采集的全部内容。
- 某个来源缺少专属字段时，不得破坏统一时间线，也不得借用其他来源的字段填补。
- OpenWatch 管理桥不可用时，必须明确显示健康状态，不得退回到直接对 SQLite 做破坏性写入。
- 账号额外配置的渠道和全局 Bark 重复时，只保留一条有效的 Bark 路由，不重复投递。

---

### 任务 1：搭建窄门本地应用骨架

**文件：**
- 新增：`apps/api/pyproject.toml`
- 新增：`apps/api/narrowgate/app.py`
- 新增：`apps/api/narrowgate/settings.py`
- 新增：`apps/web/package.json`
- 新增：`apps/web/src/main.tsx`
- 新增：`apps/web/src/App.tsx`
- 测试：`apps/api/tests/test_health.py`

**接口：**
- 提供 `GET /health`，返回 `{"status":"ok"}`。
- 提供本地 Web 应用框架，一级导航仅保留「决策」。观点、资讯、计划和复盘作为「决策」的内部工作流；来源和博主的管理作为其内部管理入口。

- [ ] **步骤 1：编写健康检查接口测试（此时应失败）**

```python
def test_health_returns_ok(client):
    assert client.get("/health").json() == {"status": "ok"}
```

- [ ] **步骤 2：运行该测试，确认失败**

运行：`pytest apps/api/tests/test_health.py -q`

预期：失败，因为窄门 API 尚未实现。

- [ ] **步骤 3：实现配置加载和 FastAPI 应用**

在 `create_app() -> FastAPI` 中实现 `apps/api/narrowgate/app.py`。应用从 `settings.py` 读取本地配置，启动时仅绑定本机地址。

- [ ] **步骤 4：实现静态 Web 应用框架**

将首页入口指向决策工作台，不在当前导航中展示持仓、交易体系或交易纪律。

- [ ] **步骤 5：运行 API 测试及前端构建**

运行：`pytest apps/api/tests/test_health.py -q` 和 `npm run build --prefix apps/web`

预期：两项均通过。

### 任务 2：新增不暴露敏感信息的 OpenWatch 管理桥

**文件：**
- 新增：`/Users/shawn/.claude/workspace/openwatch/openwatch_admin_bridge.py`
- 修改：`/Users/shawn/.claude/workspace/openwatch/openwatch.py`
- 新增：`/Users/shawn/.claude/workspace/openwatch/tests/test_openwatch_admin_bridge.py`

**接口：**
- 在本机提供 `GET /v1/sources`、`GET /v1/accounts`、`GET /v1/content` 和 `GET /v1/health`。
- 提供账号更新接口 `PATCH /v1/accounts/{source}/{account_id}`，仅支持修改启用状态和采集间隔。
- 所有响应均不得包含承载敏感信息的字段。

- [ ] **步骤 1：编写管理桥测试（此时应失败）**

```python
def test_accounts_hide_sensitive_configuration(client):
    payload = client.get("/v1/accounts").json()
    assert "cookie" not in json.dumps(payload).lower()
    assert "token" not in json.dumps(payload).lower()
```

- [ ] **步骤 2：运行管理桥测试，确认失败**

运行：`python3 -m unittest tests/test_openwatch_admin_bridge.py -v`

预期：失败，因为管理桥模块及相关路由尚未实现。

- [ ] **步骤 3：为现有各来源实现读取适配器**

将现有账号表和内容表转换为统一的管理桥 DTO，同时保留 `source_type`、`content_type`、原文正文、时间戳、图片、原文链接和投递状态。

- [ ] **步骤 4：实现受控的账号和来源配置变更**

启停和采集间隔修改均通过 OpenWatch 现有控制方法执行。拒绝不支持的字段，不得删除账号或内容。

- [ ] **步骤 5：运行管理桥测试和 OpenWatch 现有测试套件**

运行：`python3 -m unittest tests/test_openwatch_admin_bridge.py -v` 和 `python3 -m unittest discover -s tests -q`

预期：管理桥测试通过，现有 OpenWatch 测试全部继续通过。

### 任务 3：实现决策工作台的情报查询模型和 API

**文件：**
- 新增：`apps/api/narrowgate/openwatch_client.py`
- 新增：`apps/api/narrowgate/opinions.py`
- 新增：`apps/api/tests/test_opinions.py`
- 修改：`apps/api/narrowgate/app.py`

**接口：**
- 使用任务 2 定义的管理桥 DTO。
- 提供 `GET /api/opinions/accounts`、`GET /api/opinions/content` 和 `GET /api/opinions/health`。
- 通过 `PATCH /api/opinions/accounts/{source}/{account_id}` 更新账号状态。

- [ ] **步骤 1：编写 API 测试，覆盖时间线字段隔离与健康检查失败（此时应失败）**

```python
def test_timeline_keeps_source_specific_content_fields(client):
    item = client.get("/api/opinions/content").json()["items"][0]
    assert item["source_type"] == "weibo"
    assert item["original_url"].startswith("https://")
```

- [ ] **步骤 2：运行专项测试，确认失败**

运行：`pytest apps/api/tests/test_opinions.py -q`

预期：失败，因为 OpenWatch 客户端和决策工作台的情报 API 尚未实现。

- [ ] **步骤 3：实现 OpenWatch 客户端及查询模型**

实现带类型的 DTO 校验、分页，以及按来源、账号和时间筛选。对于没有渠道级数据的历史投递记录，显式返回 `historical_channel_detail: "unknown"`。

- [ ] **步骤 4：实现账号控制，确保乐观刷新时能正确处理错误**

只向管理桥转发启用状态和采集间隔字段，并以管理桥返回的账号数据为准。

- [ ] **步骤 5：运行专项测试**

运行：`pytest apps/api/tests/test_opinions.py -q`

预期：通过。

### 任务 4：实现决策工作台

**文件：**
- 新增：`apps/web/src/features/opinions/OpinionCenter.tsx`
- 新增：`apps/web/src/features/opinions/AccountsTable.tsx`
- 新增：`apps/web/src/features/opinions/ContentTimeline.tsx`
- 新增：`apps/web/src/features/opinions/HealthPanel.tsx`
- 新增：`apps/web/src/features/opinions/api.ts`
- 新增：`apps/web/src/features/opinions/OpinionCenter.test.tsx`
- 修改：`apps/web/src/App.tsx`

**接口：**
- 使用任务 3 提供的 API。
- 提供昨日复盘、观点与资讯输入、今日计划、收盘复盘、健康状态、账号管理、原文时间线和投递状态视图。

- [ ] **步骤 1：编写组件测试（此时应失败）**

```tsx
it("shows unknown legacy delivery detail instead of Bark success", async () => {
  render(<OpinionCenter />)
  expect(await screen.findByText("历史渠道明细未知")).toBeVisible()
})
```

- [ ] **步骤 2：运行该组件测试，确认失败**

运行：`npm test --prefix apps/web -- OpinionCenter.test.tsx`

预期：失败，因为控制台尚未实现。

- [ ] **步骤 3：实现账号、时间线和健康状态视图**

保留各来源的专属内容，不自动做语义分类。仅在用户主动点击原文链接时跳转，点击整行不得触发跳转。

- [ ] **步骤 4：实现无障碍操作控件和错误状态**

禁用不受支持的渠道控件，明确显示管理桥不可用的状态，并在修改成功后刷新对应账号。

- [ ] **步骤 5：运行前端测试及生产构建**

运行：`npm test --prefix apps/web -- OpinionCenter.test.tsx` 和 `npm run build --prefix apps/web`

预期：两项均通过。

### 任务 5：新增渠道路由配置，不引入第二套投递服务

**文件：**
- 修改：`/Users/shawn/.claude/workspace/openwatch/database.py`
- 修改：`/Users/shawn/.claude/workspace/openwatch/notification.py`
- 修改：`/Users/shawn/.claude/workspace/openwatch/openwatch_admin_bridge.py`
- 新增：`/Users/shawn/.claude/workspace/openwatch/tests/test_notification_routes.py`
- 修改：`apps/api/narrowgate/opinions.py`
- 修改：`apps/web/src/features/opinions/AccountsTable.tsx`

**接口：**
- 按 `effective_channels = global_channels ∪ account_extra_channels` 计算有效渠道；去重时保持顺序稳定。
- 提供账号额外渠道的读取和更新接口。
- 注册其他投递组件之前，只支持 Bark。

- [ ] **步骤 1：编写路由计算测试（此时应失败）**

```python
def test_account_bark_extra_does_not_duplicate_global_bark():
    assert effective_channels(["bark"], ["bark"]) == ["bark"]
```

- [ ] **步骤 2：运行测试，确认失败**

运行：`python3 -m unittest tests/test_notification_routes.py -v`

预期：失败，因为账号级渠道路由尚未实现。

- [ ] **步骤 3：实现路由存储和有效渠道计算**

只持久化渠道名称及其与账号的映射；密钥继续存放在现有渠道配置中。若额外渠道没有已注册的投递组件，则拒绝该配置。

- [ ] **步骤 4：在通知投递时使用有效渠道计算结果**

保留即时投递原文的行为，并为每个有效渠道记录一条投递结果。

- [ ] **步骤 5：验证两个系统**

运行：`python3 -m unittest discover -s tests -q`, `pytest apps/api/tests -q` 和 `npm run build --prefix apps/web`

预期：全部通过；重复配置的 Bark 路由只投递一次。
