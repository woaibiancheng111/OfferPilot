# JD 技能提取评测参考

评测任务是从 JD 提取必需技能集合。它不评价面试质量，也不校准面试评分器。默认数据集 `backend/eval/jd-smoke.jsonl` 包含六条手写 smoke 输入。默认客户端为合成模板，结果用于检查评测工具和执行链路。

## 命令

所有命令在 `backend/` 执行：

```sh
uv run python -m app.evaluation --out var/baseline.json
uv run python -m app.evaluation --baseline var/baseline.json --out var/current.json
```

真实模型评测需要先配置 `.env` 中的 provider 和凭证。显式传入 `--live` 才会调用该服务并消耗额度：

```sh
uv run python -m app.evaluation --live --dataset eval/jd-smoke.jsonl --out var/live-baseline.json --min-f1 0.8
uv run python -m app.evaluation --live --dataset eval/jd-smoke.jsonl --baseline var/live-baseline.json --out var/live-current.json --min-f1 0.8 --max-f1-drop 0.02
```

| 参数 | 默认值 | 含义 |
| --- | --- | --- |
| `--dataset` | `eval/jd-smoke.jsonl` | UTF-8 JSONL 数据集。默认位置相对后端目录定位。 |
| `--out` | `var/evaluation.json` | 输出报告，路径相对当前工作目录。 |
| `--live` | 关闭 | 使用配置的真实 provider，要求 `DEMO_MODE=false`。 |
| `--min-f1` | 1.0 | 当前报告的最低 micro F1，范围为 0 到 1。 |
| `--baseline` | 无 | 要比较的既有报告。 |
| `--max-f1-drop` | 有基线时为 0 | 相对基线允许的最大 F1 降幅，范围为 0 到 1。必须同时指定基线。 |

绝对阈值和基线阈值同时生效。例如，允许 F1 下降 0.02 并不会放宽默认的 `--min-f1 1.0`。

## 数据契约

每行是一条用例：

```json
{"id":"backend-java","text":"后端岗位要求掌握 Java 和 Redis，能够开发 HTTP API。","skills":["Java","Redis"]}
```

只允许 `id`、`text` 和 `skills`。`id` 为非空字符串且不能重复，`text` 长度为 10 到 20000。`skills` 为字符串列表，每个标签去掉首尾空白后必须非空。空列表表示没有必需技能。

文件最多 2 MB，空白行被忽略。比较时对标签去空白、忽略大小写并按集合计数。数据摘要是原始文件字节的 SHA256，因此只改空白或行序也会改变摘要。

校验错误只显示行号、字段和错误类型，不回显 JD 或未知字段的值。逐条 provider 失败只记录异常类型。

## 报告与基线

报告包含逐条 TP、FP、FN、缺失技能、多提技能、是否完全匹配、重试次数、token 数和耗时。汇总包含错误数、完全匹配数、micro precision、recall 和 F1，并记录运行模式、provider、model、数据摘要和 prompt 版本。

比较前要求基线满足以下条件：

- `dataset_sha256` 与本次数据集一致。
- `mode` 一致，不能将合成回归与真实模型结果比较。
- `results` 中的用例 ID 唯一，且 ID 集合与当前数据集一致。
- `exact` 为布尔值，F1 在 0 到 1 内，错误数与失败行一致。

校验在构造 provider 前完成。prompt 版本可以不同，provider 和 model 也可以不同，以支持同一数据集上的修改比较。

`regression` 包含 `micro_f1_delta`、`errors_delta`、`passed_to_failed_ids`、`baseline_prompt_version`、`max_f1_drop` 和 `passed`。差值均为当前值减去基线值。`passed_to_failed_ids` 列出基线完全匹配、当前不完全匹配的 ID。

F1 降幅不超过允许值，且错误数没有增加时，基线比较通过。降幅边界允许浮点表示误差。逐条退化 ID 用于定位差异，不单独触发失败。

## 输出保护与退出码

`--out` 不得指向数据集或基线。检查使用绝对规范化路径，并检查符号链接、目录别名和既有硬链接指向的同一文件。

报告先完整序列化，再写入输出目录的临时文件，刷新后通过原子替换更新目标文件。输入校验、基线校验、序列化、写入或替换失败时，旧报告保持不变，临时文件会清理。评测已完成但未达到质量门槛时，新报告仍会保存，便于检查失败原因。

| 退出码 | 条件 |
| --- | --- |
| 0 | 没有逐条错误，达到绝对 F1 阈值，且基线比较通过。 |
| 1 | 数据、配置、报告写入或基线错误，逐条执行错误，或未达到质量门槛。 |
| 2 | 参数用法或参数范围错误，由 argparse 返回。 |

未建立人工双标、时间切分 holdout 或面试质量 judge 校准。合成数据通过率不能作为真实模型效果证据。
