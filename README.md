# OfferPilot

OfferPilot 将 JD 解析、面试规划、逐轮提问和回答评估串成求职练习流程。Trace 看板展示每次业务操作中的 Agent、模型和工具调用。命令行评测检查 JD 必需技能集合提取，并可与基线报告比较。

离线入口使用合成模型和独立 SQLite 数据库，可以直接演示 API、面试工作台、SSE 和 Trace 持久化。固定问题、固定评分和 0 token 用于验证执行链路，不能代表模型质量或候选人能力。

## 启动离线演示

后端需要 Python 3.12 和 [uv](https://docs.astral.sh/uv/)。不需要 Docker、PostgreSQL 或 API key：

```sh
cd backend
uv sync --frozen
uv run python -m app.demo
```

打开 <http://localhost:18088/docs>。入口将数据写入 `backend/var/demo.sqlite`，`GET /api/runtime` 返回演示模式标识。

前端需要 Node.js 22 和 pnpm 10.28.2。另开终端，在仓库根目录运行：

```sh
corepack enable
corepack prepare pnpm@10.28.2 --activate
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

打开 <http://localhost:3000>。保持 API 和页面都使用 `localhost` 地址。

## 演示面试与 Trace

1. 粘贴 JD，例如“测试开发岗位要求掌握 Python 和 SQL，能够编写自动化测试”。点击解析，检查必需技能。
2. 开始面试并提交一轮回答。页面明确标识离线演示，显示固定问题和评估结果。
3. 打开该轮 Trace，查看业务操作、模型和工具调用。刷新 Trace 列表，确认记录已保存。

真实模型配置、开发数据库和验证命令见[开发指南](docs/development.md)。

## 运行 JD 提取评测

在 `backend/` 运行：

```sh
uv run python -m app.evaluation --out var/baseline.json
uv run python -m app.evaluation --baseline var/baseline.json --out var/current.json
```

默认使用六条手写 smoke 输入和合成客户端，不调用远程模型。报告包含缺失与多提技能、错误数、micro precision、recall、F1、数据摘要和 prompt 版本。

基线比较要求数据摘要、运行模式和用例 ID 集合一致，允许 prompt 版本变化。报告列出 F1 差值、错误数差值和从通过变失败的 ID。错误、未达到绝对阈值或超出允许退化范围时退出 1。命令拒绝用输出覆盖数据集或基线，报告写入失败会保留旧文件。

参数、数据格式、真实模型评测和报告范围见[评测参考](docs/evaluation.md)。

## 文档

- [开发指南](docs/development.md)：真实模型配置、数据库、测试和前端构建。
- [架构与限制](docs/architecture.md)：Agent loop、面试编排、Trace、脱敏和 SSE。
- [评测参考](docs/evaluation.md)：数据格式、回归阈值、输出保护与退出码。
- [容器部署步骤](docs/deployment.md)：环境变量、证书和 Nginx 配置。
- [项目方案](docs/OfferPilot项目方案.md)：设计背景与后续研究计划，其中时间表不代表当前实现状态。

后端代码在 `backend/app/`，前端代码在 `frontend/src/`，自动检查配置在 `.github/workflows/ci.yml`。
