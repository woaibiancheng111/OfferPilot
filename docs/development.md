# 开发指南

后端使用 Python 3.12 和 uv。前端使用 Node.js 22 和 pnpm 10.28.2，与 CI 一致。离线演示见[README](../README.md)。

## 配置真实模型与数据库

1. 在仓库根目录启动开发依赖：

```sh
docker compose up -d
```

PostgreSQL 映射到 55432，Redis 映射到 56379。当前应用的 SSE 缓冲使用进程内存，未使用 Redis。

2. 进入 `backend/`，安装锁定依赖。将 `.env.example` 复制为 `.env`：

```sh
cd backend
uv sync --frozen
```

PowerShell 使用 `Copy-Item .env.example .env`。Linux 和 macOS 使用 `cp .env.example .env`。

3. 在 `.env` 设置模型配置。OpenAI 兼容服务使用：

```dotenv
DEMO_MODE=false
LLM_VENDOR=openai
LLM_MODEL=<服务支持的模型名>
OPENAI_API_KEY=<服务凭证>
```

第三方端点还需 `OPENAI_BASE_URL`。仅支持旧参数的服务可设置 `OPENAI_LEGACY_MAX_TOKENS=true`。不支持 prompt 缓存的服务设置 `LLM_ENABLE_PROMPT_CACHE=false`。

Anthropic 服务使用 `LLM_VENDOR=anthropic`、`LLM_MODEL` 和 `ANTHROPIC_API_KEY`，可选 `ANTHROPIC_BASE_URL`。项目不限制模型名，实际能力由服务端决定。

4. 建表并启动后端：

```sh
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 18088
```

5. 在另一个终端进入 `frontend/`，启动页面：

```sh
pnpm install --frozen-lockfile
pnpm dev
```

打开 <http://localhost:3000>，API 文档在 <http://localhost:18088/docs>。开发日志写到项目目录外，避免 Next.js 文件监听因日志写入而反复刷新页面。

## 运行检查

在 `backend/` 运行。测试使用假模型和 SQLite，不需要 API key 或外部数据库：

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run python -m app.evaluation
```

在 `frontend/` 运行：

```sh
pnpm lint
pnpm build
```

[CI](../.github/workflows/ci.yml)执行后端静态检查、格式检查、测试和合成评测，以及前端构建。托管执行状态以对应 Actions 记录为准。
