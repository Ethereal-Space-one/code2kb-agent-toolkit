# 本地演练：新旧检索索引并存、比对和回退

升级工具不会重写已发布的检索单元。例如旧快照误合并了 `A B` 和 `AB`，需要从已审核的知识源重新生成不同发布 ID 的就绪快照，再核对两版检索效果。这里用独立的 SQLite FTS5 索引演练，不修改 `发布/`、`retrieval-query`、机器人或外部索引。

**仅限受信任的本机维护者和合成数据。** `--audience` 是结果过滤，不是登录或授权。索引文件含两版受众的明文及出处原文，报告含题目、标注和路径；候选、失败评测及回退前的文件可能仍在磁盘。使用独立的私有目录，不要提交、同步或分发目录与报告。不要用此流程处理撤权、删除义务或保密级别调整。跨受众迁移在此只验证新索引的可见范围，不撤销旧副本。

## 先跑一次

在工具源码根目录执行，无需联网、外部数据库或真实知识库：

```bash
python3 -B -m unittest discover -s validation/tests -p 'test_retrieval_cutover.py' -v
```

测试使用临时合成知识项目和独立 CLI 进程。V1 中两类用户都能看到「预约窗口 · 2 天」；V2 移除该业务条目，只在研发版保留「预约窗口 · 7 天」。测试检查候选期仍读 V1、切换后的可见范围、停用门店消失、门店编码及同名链接指向不同原文、历史引文和回退，也验证中途写入失败及确认失效。不会切换用户自己的知识库。

## 手动流程

准备两份冻结的合成知识项目（分别指向各自的当前发布）。先确保两份都通过基础与检索审计。每次比对提供两套[标准标注题集](retrieval-evaluation.md#问题集)：业务只查业务版，研发查业务版及研发版。每套题同时跑旧、新索引；两套都要有题。题目按新目标标注，例如研发版「预约窗口」要求 `7 天` 并禁止 `2 天`，业务版用仍然存在的主题检验必要内容并禁止旧条款。预期完全无命中的情况用 `query` 另查，标准题集要求至少一个目标。首次导入旧库时用旧版自己的验收题。

```bash
umask 077
work=$(mktemp -d)
store="$work/index"
index() { python3 -B -m validation.retrieval_cutover "$@"; }
# Bash：首次填写旧库及旧版两套题；旧库启用后换成新库和新标注，再执行同样两步。
inputs=(--store "$store" --project-root /合成项目/v1
        --business-suite /题集/v1-business.json --engineering-suite /题集/v1-engineering.json)

# 1. 构建候选并比对，不切换。每轮使用不同报告名，保留旧回执。
report="$work/review-v1.json"
index stage "${inputs[@]}" > "$report"
cat "$report"
```

- 首次没有在线基线，`old` 为 `null`。以后看 `old.results`、`new.results` 内各受众的逐题排名、`evidence` 出处及摘要、缺失单元和短语。新结果中 `old_only_hits` 可能只是跌出前 K；`deleted_hits` 是其中在新快照已找不到的 ID，不证明对应业务已删除。另列新增命中、同 ID 证据变化和各视图移除的 ID。
- `stage` 退出码 0 表示新索引两套题均通过；1 表示完成比对但候选不通过，2 表示输入、审计或操作失败。旧版不必满足新版目标。先复核出处、遗漏和受众变化，不要把摘要自动传给下一步。通过仅说明标注条件满足，不是答案正确率或字段级引文评分。

```bash
# 2. 人工核对后，把本轮报告里的 review_sha256 填到下方。首次启用后，换 V2 重复步骤 1、2。
index activate "${inputs[@]}" --report "$report" --confirm '<本轮 review_sha256>'
index status --store "$store"
index query --store "$store" --audience business --query '预约窗口'
index query --store "$store" --audience engineering --query '预约窗口'
```

切换前重新审计当前发布，逐项对照已落盘候选，用同一题集重跑并验证整个报告和人工输入的摘要。发布、题集、文件字节、报告或当前世代变化时不切换。两个受众索引共用一条 SQLite 事务记录，不存在逐受众分步上线。并发写入者若看到不同世代会失败；已开始的读取仍可能完成在旧快照上。

```bash
# 用户此前拿到的引用：使用那次 query 的 snapshot 和 hits[].source_locations[].path。
index source --store "$store" --snapshot '<原查询 snapshot>' --audience business \
  --path '发布/业务版/订单/订单查询/模块概览.md'

# 回退：填入最近一次激活回执（或 status）的 rollback_sha256。
index rollback --store "$store" --confirm '<当前 rollback_sha256>'
```

普通 `href` 是相对路径，不能把它当永久链接。用 `source` 按曾启用的快照读取已收录出处的原文，核对 `release_id`、`sha256` 和标题。只归档实际引用的 Markdown，不保证其全部外链可用。回退只指回上一份原索引，不重建；初次启用和刚回退后没有可再次回退的目标。

**边界。** 需要 Python 3.9+、支持 FTS5 trigram 的 SQLite 和支持本地硬链接及 SQLite 锁的私有文件系统。检索按连续字面短语匹配主题和正文，BM25 排序，同分按 ID；不足三个字符时改为区分大小写的子串扫描，按 ID 排序。不会执行 FTS 运算符，也不等同于 `lexical-v1`、语义检索或生产排序。读取会校验完整文件摘要并加载语料，目录保留各代文件，不自动清理。仅供小样本演练，不是在线检索服务、完整备份或多机容灾方案。
