# 离线检索评测

0.4.0 自带 `lexical-v1`：对中文字符和相邻双字、英文数字 token 做确定性匹配，按模块、主题、问法、正文固定权重排序，分数相同按 `unit_id` 排序。它是无外部服务的回归基线，不代表生产 RAG 的实际效果。

## 问题集

问题集 JSON 字段严格为 `schema_version: 0.1`、`suite_id`、`audience`、`cases`。每个 case 必须有唯一 `case_id`、`query`、`expected_module_ids`、`expected_unit_ids`、`required_phrases`、`required_unknown_phrases`、`forbidden_phrases`、`top_k`。至少填写预期模块或单元；建议把失败、未知和越权问法纳入问题集。[公开示例](../conformance/retrieval/suites/minimal-business.json)只含许可明确的通用订单案例。[独立公开候选样本](../conformance/retrieval/starlette/README.md)包含答案未知但相关单元明确写有知识边界的题。

复杂算式可选加 `"same_unit_phrases": [["正减重", "读取原大端", "结果6.4"]]`（示意）。每组至少两个不同的 `required_phrases` 原文，不可重复分组。指定目标单元时只看这些单元，否则只看预期模块；不把出处页脚当作规则。分散在不同单元的条件和结果不能拼成命中。**这是独立诊断，不改变原门禁及退出码。** `passed` 只表示基础门禁；即使它为真，也要单独看 `same_unit_checks`。无上下文时只报告召回缺口或 `context_not_assessed`，不能判为绑定成功。旧题集不用改，含可选字段的题集须用支持它的新工具读取。

```bash
code2kb retrieval-build --project-root /项目 --release-id example-v1 --profile full
code2kb retrieval-evaluate --project-root /项目 --release-id example-v1 --suite /路径/questions.json
code2kb retrieval-audit --project-root /项目 --release-id example-v1
```

`retrieval-build` 后的状态是 `unevaluated`，没有当前检索指针。评测结果包含模块与单元 recall@k、各自的排名和平均倒数排名（MRR）、必要事实与未知短语覆盖、禁止断言命中、受众泄漏、重复命中、出处与版本一致性。任一用例不达预期，门禁失败且无就绪指针。JSON 与人读 Markdown 报告、原始问题集和外部结果副本写入发布目录，审计核摘要。 已绑定关系清单的发布不能原地重新评测，因为关系清单固定了完整检索清单摘要；请使用新发布 ID 重新生成，或者使用只读上下文诊断。若评测输出路径存在符号链接、文件类型冲突、硬链接或不可写冲突，请先处理再重试；工具在写报告前拒绝。评测先暂存完整结果，再替换输出；普通 I/O 错误时恢复已替换的原始文件。如果恢复失败或发现外部文件变化，保留原始备份供人工检查。此机制不保证断电、强制终止或恶意并发时的自动恢复。

`module_rank` 是前 K 条结果中首个属于预期模块的单元位置，`unit_rank` 是首个匹配目标单元 ID 的位置，均从 1 开始。预期模块在第 1 条出现、目标单元在第 2 条出现时，两项分别记为 1 和 2。未标注对应目标或前 K 条未命中时，JSON 排名记为 `null`，Markdown 报告区分这两种情况。

`module_mrr` 和 `unit_mrr` 各自只统计标注了对应目标的题。已标注但未命中计 0，整套题均未标注时记为 `null`。为兼容现有读者，原有 `reciprocal_rank` 和 `mrr` 仍以模块或单元的首个命中计算。门禁继续要求所有已标注的模块和单元都进入前 K 条，并核对证据文本、受众和版本。

新生成的评测 JSON 报告使用 `schema_version: 0.2`。`module_recall_at_k` 和 `unit_recall_at_k` 对有对应标注的题取平均，分母分别为 `module_case_count` 和 `unit_case_count`。短语覆盖率按每题的标注短语逐条统计，分母分别为 `required_phrase_count` 和 `unknown_phrase_count`，跨题重复的短语各计一次。没有对应标注时，报告中的召回率或覆盖率为 `null`，Markdown 显示「未测」。逐题报告的 `missing_module_ids`、`missing_unit_ids` 与原有缺失短语列表列出未满足的目标。已有 `0.1` 报告仍可按摘要审计，题集和外部结果格式仍使用 `0.1`。

本评测只检查 **FTS 找到了哪些证据**。如果问题要求的具体数字在固定语料中未知，可以要求召回写明未知边界的相关单元；这只证明模型有机会看到该边界，不证明模型会正确拒绝编造数字。最终答复的证据支持度和表达质量须在下游模型问答中另测。`lexical-v1` 不判断可答性，`retrieval-query` 明确返回 `answerability: not_assessed`。

外部检索器只提交结果 JSON，不交给工具凭据或执行权限。字段严格为 `schema_version`、`suite_id`、`retriever_id`、`corpus_sha256`、`cases`。`cases` 是 `case_id` 到有序 `{unit_id, score}` 数组的映射。语料摘要取检索清单 `views` 的规范 JSON SHA-256；评测器拒绝未知、重复 ID 和错误语料摘要。执行：

`required_phrases`、`required_unknown_phrases`、`forbidden_phrases` 只扫描检索文本，不评判生成回答。外部结果同样只提交有序命中单元，不提交回答或拒答决策。

```bash
code2kb retrieval-evaluate --project-root /项目 --release-id example-v1 \
  --suite /路径/questions.json --results /路径/external-results.json
```

### 诊断送入模型的证据

将同一次检索的候选记录和实际交给模型的原文片段保存为本地 JSON。`--results` 复用外部结果格式，按每题实际返回的所有候选诊断。`--contexts` 是 `case_id` 到 `{unit_id, text}` 片段数组的映射，未送入证据的题填空数组。片段须逐字来自同一发布中该题实际召回的单元。把同一单元分成几个片段时逐条填写。只记录证据原文，省略提示词、用户输入和模型输出。

```json
{
  "order-query-result": [
    {"unit_id": "ru.business.example.order.query.faq.result", "text": "查询失败时显示错误提示"}
  ]
}
```

示例仅展示一个用例，实际记录须覆盖所用题集的全部用例。运行只读诊断后，`missing_at_retrieval` 列出候选中已缺失的模块、单元或短语，`lost_during_assembly` 列出候选包含而模型上下文缺失的证据。短语在各片段内逐字匹配。命令在终端输出诊断结果，成功退出表示诊断完成。评测门禁由 `retrieval-evaluate` 管理。

```bash
code2kb retrieval-diagnose-context --project-root /项目 --release-id example-v1 \
  --suite /路径/questions.json --results /路径/external-results.json \
  --contexts /路径/contexts.json
```

查询和上下文诊断的 `evaluation_scope` 区分已保存的门禁状态和本次范围。`matching_scope` 仅指语料摘要、受众、检索器标识与来源（本地或外部）一致，不代表问题、题集、候选顺序、截断范围或答案已验证。同名外部结果不能替代本地 `lexical-v1`。范围不同不放宽也不收紧原有查询权限。

诊断逐题列出召回与上下文各自命中的禁止断言、召回的重复单元组。`same_unit_checks` 中，`missing_at_retrieval` 表示召回时未绑定，`lost_during_assembly` 表示召回时同单元命中但记录中未保留，`recorded` 表示同一单元的一个或多个原文片段保留了整组短语。后者只证明共现，不能排除同一单元有多条规则、公式不正确或语义矛盾。只计算片段落在正文内的部分；同一片段也可能来自出处页脚且没有足够的正文证据时，记为 `ambiguous_location`，需复核。缺少整题上下文记录拒绝诊断；明确记录 `[]` 表示没有片段。

### 单题证据复盘卡

用同一组已记录的题集、候选和上下文，加 `--card CASE_ID` 输出某一题的 Markdown 卡。没有此参数时，保留原 JSON 诊断字段和校验规则。卡片命令仍校验整个题集、候选和上下文；缺失任何题的记录就报错，不能当作明确记录了空数组。

```bash
code2kb retrieval-diagnose-context --project-root /项目 --release-id example-v1 \
  --suite /路径/questions.json --results /路径/external-results.json \
  --contexts /路径/contexts.json --card order-query-result
```

卡片显示候选的顺序、出处链接、哪些单元出现在上下文记录里、片段指纹和两个阶段的已标注缺口。看到“有片段；没有单个完整单元”不能断言发生了截断：可能是多片段拼装，也可能丢掉了关键内容。基础清单、检索清单、语料与三份规范化输入的摘要用来标识本次记录。已保存的检索门禁及其题集单独显示，不是对这次回答重新打分。

默认不展示题目、提示词、回答、上下文片段正文或题集标注原文，缺失的必要短语、未知边界和命中的禁止断言用题内序号和摘要表示。这是本地诊断记录，不是自动脱敏报告；仍可能包含主题、路径及标识。加 `--include-excerpts` 可显示上下文片段和缺口标注原文，仅供本地核对。出处链接相对于知识项目根目录；若把 Markdown 保存到别处，请在项目下打开相应出处。加 `--card-language en` 显示英文标签；加 `--output json` 得到结构化卡片。

这不是线上追踪或最终答案评分：工具只确认记录的片段来自该版该题的实际候选，不能证明模型收到了它、事实已验证或答案正确。需另行复核模型的答复。命令不写入发布、索引、门禁或审核记录，也不发送任何内容。

### 发布时评测

可在基础发布时显式加入门禁：

```bash
code2kb publish --project-root /项目 --release-id example-v2 \
  --with-retrieval --retrieval-suite /路径/questions.json
```

该命令先在临时快照生成双版、检索单元并完成评测。检索失败时旧 `发布/` 保持不变。默认 `publish` 沿用基础双版发布行为。

比较 full 与 compact 两个独立项目的检索主题：

```bash
code2kb retrieval-compare --project-root /完整项目 --compact-project-root /精简项目
```

比较器报告缺失主题和原本含未知表述、精简版却不再含未知表述的主题。主题相同仍可能存在事实语义差异，需人工复核。
