# 本地事实核验

[English](../claim-check.md) · [安装与接入](../../README.zh-CN.md)

需要确认金额、期限或某个版本的规则时，可以启用本地事实核验。按关键词找资料和查看历史记录时，普通检索能保留更多线索。两条路径都遵循原有的项目范围和审批规则。

## 配置

核验功能使用 Apple 芯片、Metal 和独立的 Python 环境。普通安装不下载模型。请按[安装示例](../claim-check.md)准备独立环境，将[清单](../../src/chmemx/claim/weights.json)中的四个文件放入模型目录。模型本身约占 3 GB。启动时核验文件集合及 SHA-256。运行环境和模型均放在源码仓库外。

默认目录为 `~/Library/Application Support/CHmemX/ClaimCheck`。如需改动，可在启动服务前将 `CHMEMX_CLAIM_HOME` 设为可信绝对路径。目录内应有 `env/bin/python` 和 `weights/`。运行中的客户端需重新连接，才能看到新参数。

## 使用

MCP 的 recall 可传入 `verify_claim=true`。命令行增加 `--verify-claim`。两者仍需查询计划。缺少计划时会返回 `NEEDS_UNDERSTANDING`。澄清或拒答请求不会加载模型。

首次核验会单独生成派生索引 `index-claim-r4.json`。启用向量模型时，短记录的条件和结论一同编码，长记录按模型窗口拆分。普通检索保留原有的分句索引。两种索引分开校验和更新。使用向量模型时，沿用服务原有的 `--model-dir` 参数。

系统最多检查四条来源仍然有效的候选正文，最多选出三条。子进程只接收原问题和候选正文，空闲 60 秒后退出。首次加载较慢。查看 `retrieval.answer_support` 判断返回状态。

- `passages_selected` 表示选出了可参考的原文。引用前核对对象、条件和时间。关联结果只用来查找上下文。
- `insufficient` 表示找不到足够依据。不能把空结果当作否定结论。
- `scope_conflict`、`limit_insufficient` 和 `window_exceeded` 分别表示项目冲突、返回条数不足或输入过长。
- 模型未安装或无法运行会报错，不会自动换成普通检索。来源已失效的历史经验不能直接用于回答当前事实。

## 结构化保存

MCP 的 upload 接受 `value` 或 `fact`，二选一，仍须提供真实来源和键。以下仅演示 fact 字段。

```json
{
  "subject": "样品",
  "attribute": "寄出时限",
  "value": "完成检查后三个工作日内",
  "conditions": "仅限普通件"
}
```

四项合成一段可读正文，继续执行原有去重、来源校验和审批流程。签名时使用转换后的 value 字符串。Python 调用方可通过 `chmemx.scripts.fact_fields.render(fact)` 获取该字符串。
