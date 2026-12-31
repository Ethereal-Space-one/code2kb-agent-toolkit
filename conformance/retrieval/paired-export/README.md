# 同名导出按钮 / Two controls named Export

这是从零编写的合成样例。在[合成源码](fictional.py)中，两个页面调用同一个导出函数，但传入的记录集合不同。先分别核对页面线索、组件实参与实际提交范围，再写正文，不从按钮名称推断行为。

This example is fully synthetic. In the [synthetic source](fictional.py), two pages pass different record sets into a shared export function. Check the visible page cue, the argument passed by that page, and the actual submitted scope separately before writing. The label alone is not evidence.

| 中文问题 | English question | 人工复核答案 / Manual answer check |
| --- | --- | --- |
| 有「筛选条件」的目录页，点「导出」会导出哪些记录？ | On the Catalog page with the Filter criteria panel, which records does Export include? | 符合当前筛选条件的记录 / Records matching the current filters. |
| 有「已选数量」的复核页，点「导出」会导出哪些记录？ | On the Review page with a Selected count, which records does Export include? | 仅已选记录 / Only the selected records. |
| 点「导出」会导出什么？ | What does Export include? | 先问用户看到的是「筛选条件」还是「已选数量」，不猜范围 / First ask whether the user sees Filter criteria or Selected count; do not guess the scope. |

## 离线复跑 / Offline replay

From the repository root / 在仓库根目录执行：

```bash
python3 -B -m unittest discover -s validation/tests -p test_paired_export.py -v
```

回放固定候选顺序，经实际 CLI 执行发布、建立索引、评测和上下文诊断。在反例中把目录页的范围挪到同一文档的另一个小节，不改候选顺序。基础门禁仍通过，但目录页的 `same_unit_checks` 报 `missing_at_retrieval`；修正版的同节片段应报 `recorded`，复核页不受影响。

The test replays a fixed candidate order through the real CLI: publish, build, evaluate, and diagnose context. In the negative variant, the Catalog scope is moved into a different section of the same document without changing candidate order. The base gate still passes, but the Catalog binding is `missing_at_retrieval`. The repaired same-section excerpts are `recorded`, and Review is unaffected.

自动回放只证明现有诊断能区分这两种证据；不验证真实检索排序、真实产品的组件运行或模型有没有追问。第三题仅自动检查明确的未知边界证据，仍需人工核对模型是否真的澄清。

The replay distinguishes the two evidence layouts. It does not test live ranking, a production component, or a model's decision to clarify. For the third question, the automated test checks the written uncertainty boundary; verify actual clarification separately.
