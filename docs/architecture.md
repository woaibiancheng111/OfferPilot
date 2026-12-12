# 架构与限制

API 层校验 HTTP 输入，用例层编排 Agent 并建立 Trace。Agent 通过统一模型协议调用 provider，工具注册器验证参数。Trace 导出器在落库前脱敏，SQLAlchemy 保存面试与 Trace 数据。

## Agent 与面试流程

`backend/app/agents/loop.py` 实现工具循环。同一轮的多个工具通过 `asyncio.gather` 并发执行。工具错误、超时和参数错误作为错误结果回传模型。达到最大步数后，循环以 `tool_choice=none` 要求模型收尾。截断输出中的工具调用不会执行。

JD 解析将 Pydantic 模型注册为提交工具。字段校验失败后复用工具循环重试。模型只返回文字而未提交时，外层再追问一次。JD 文本放在数据标签内，系统提示要求将标签内容当作数据；这项约束不构成对任意 prompt 注入的保证。

规划、提问和评估由用例层串联。回答评估的结果影响下一题，连续两次建议停留在同一知识点后强制换题。历史由已保存轮次重建。测试校验评估变化会改变面试官收到的上下文。

离线模式替换模型客户端，仍走相同的业务 API、Agent loop、SSE 和数据库。合成问题与评分明确标识为演示结果。

## 模型与 prompt 版本

业务层使用 `app/llm/base.py` 的消息格式和客户端协议。OpenAI 与 Anthropic 适配器负责协议转换和厂商异常映射。provider、model 和端点由配置决定。

系统提示的版本为 `sha256(prompt)[:8]`，Agent span 与模型 span 记录该版本。项目统计 token，不使用固定单价估算费用。

## Trace、脱敏与存储

`contextvars` 隔离并发请求的 span。业务协程将记录放入队列，后台任务批量落库。队列满或写入失败会丢弃观测记录并增加计数，不保证每条 Trace 都保存成功。

脱敏在 `BatchExporter.enqueue()` 执行，覆盖手机号、邮箱、身份证、学号和银行卡。敏感输入可通过 `capture_input=False` 关闭记录。脱敏后保留输入指纹，用于识别重复内容。正则不能覆盖地址、内部代号等任意自由文本。

SSE 支持事件 ID 和断线续传，但缓冲在进程内存。重启后或切换到其他进程时，缓冲不保留。多副本运行仍需共享事件存储和相应路由策略。

## 分层位置

| 目录 | 职责 |
| --- | --- |
| `backend/app/api/` | HTTP 输入与响应。 |
| `backend/app/services/` | 用例编排、Trace 边界和业务异常。 |
| `backend/app/agents/` | 提示、工具循环和单个 Agent。 |
| `backend/app/evaluation/` | JD 技能集合评测与基线比较。 |
| `backend/app/llm/` | provider 协议适配。 |
| `backend/app/tracing/` | span、异步导出和序列化。 |
| `backend/app/security/` | 落库前脱敏。 |
| `frontend/src/` | 面试工作台和 Trace 看板。 |

当前评测仅覆盖 JD 技能集合提取。真实模型效果、面试评分有效性、共享 SSE 缓冲和人工标注流程需要独立验证。
