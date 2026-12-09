![源码窗口、证据便笺与一本摊开的知识手册](assets/readme/header.svg)

# Code2KB Agent Toolkit

**简体中文** · [English](README.en.md)

**让你的编码 Agent 从源码提取业务逻辑。** 它把一个模块的条件、例外和计算过程写成业务人员能读、研发能回查的知识。每条重要结论都应能回到固定提交；源码说明不了的事，保留为未知。

**[开始第一次提取 →](#快速开始)**

![从固定源码取证，形成两种知识视图，审核后再进入外部检索系统](assets/readme/overview.svg)

## 快速开始

先选一个入口和一个问题，例如「这笔服务费是逐项舍入，还是合计后舍入？」。第一次的目标是拿到一条能查证的回答，不是发布整个知识库。

**1. 取得工具。** 准备 Git、Python 3.9+，以及能读本地仓库的编码 Agent。在 macOS 或 Linux 运行下列命令即可，无需先安装插件或全局 Python 包。写入类命令需要系统提供 `fcntl`；不支持的平台只做只读检查。

```bash
git clone --branch v2.6.0 --depth 1 https://github.com/Ethereal-Space-one/code2kb-agent-toolkit.git
cd code2kb-agent-toolkit
python3 -B validation/knowledge.py --version
```

**2. 把这个任务交给 Agent。** 从上面的工具目录开启会话，把三处尖括号替换成你的信息。知识库用新的独立目录，不要写进业务源码。

```text
读取 skills/extract-app-knowledge/SKILL.md，使用中文工作流。
源码：<源码仓库绝对路径>。知识库：<新的知识库绝对路径>。这次只查：<一个入口及要回答的问题>。
在知识库目录初始化 Git，用 templates/知识库配置.example.json 建立配置，只保留本次源码仓库并固定其完整提交号。
盘点这个入口会改变结果的分支，再写一条待审结论。给出条件、例外、源码文件和行号；
如果涉及计算，给出能区分两种算法的算例；证据不足就写未知。
运行结构检查，告诉我草稿在哪里、应当复核哪段源码。停在待审，不发布、不推送。
```

**3. 看第一条结果。** 打开草稿和它引用的代码，试着只按正文算一遍。例如[仓库里的合成计费例子](conformance/source-rule-audit/formulas.md)：两笔金额各为 0.05，费率 10%，每笔算到分并四舍五入，得到 **0.01 + 0.01 = 0.02**；先合计再舍入则是 **0.01**。这就是「按费率计算」一句话会丢掉的区别。示例不是生产规则。

<details>
<summary>没有自己的源码？先跑一个不调用模型的示例</summary>

在工具目录执行 `python3 -B examples/create_demo.py`。它创建临时的订单源码和知识项目；输出中的 `"outline_modules": 1` 和最后打印的项目路径表示示例通过结构检查，不代表 Agent 已完成真实提取或审核。

</details>

## 插件安装

若希望 Agent 在新会话中直接发现 Skill，选自己的宿主即可，不需要装三份。

| 宿主 | 安装固定版本 2.6.0 |
| --- | --- |
| Codex | 在上述标签的仓库根目录依次执行 `codex plugin marketplace add .`、`codex plugin add code2kb@code2kb --json`。本地安装不需要 Codex ZIP。 |
| Claude Code | 在同一目录执行 `claude --plugin-dir .`，在该会话查找 `/code2kb:extract-app-knowledge`；也可使用 [Release](https://github.com/Ethereal-Space-one/code2kb-agent-toolkit/releases/tag/v2.6.0) 中解压到空目录的 Claude ZIP。 |
| DeepSeek Harness | Desktop 首次打开初始化并完全退出后，执行 `dsh plugin --profile desktop add code2kb-dsh@2.6.0`；Web 把 `desktop` 换成 `web`。此 npm 包声明 Node.js 20+、DSH 0.2.2-rc.1+。 |

[安装与逐文件核对](docs/plugin-installation.md)说明如何找到宿主实际读取的版本。文件一致不等于宿主已加载；请在相应会话中确认 Skill 可见。

## 知识产物

| 产物 | 给谁看、怎么用 |
| --- | --- |
| **业务版** | 功能、流程、限制与问答，给业务人员阅读，也可作为业务机器人的语料。 |
| **研发版** | 与业务版共用业务正文，补充调用链、字段、算式和源码锚点，方便复查。 |
| **内部知识源** | 保留大纲、事实、证据和待确认项；不应导入业务机器人。 |
| **可选检索版** | 将已发布正文整理成保留上下文的检索单元。评测、审计后再导入外部索引；索引服务和问答模型由使用方提供。 |

**检查不等于批准。** `check` 检查文件与记录，不能证明分支已经列全、结论正确或线上配置与源码相同。实际复核、人工批准或有效的预授权策略、提交发布输入和本次发布授权是后续步骤；发布后再用 `audit-release` 核对。见[审核与发布手顺](docs/usage.md)。

<details>
<summary>查看取证、两种知识视图与发布复核图</summary>

![源码盘点与适配器候选](assets/readme/source-adapters.svg)
![固定版本的源码依据与事实](assets/readme/evidence.svg)
![业务版和研发版](assets/readme/two-views.svg)
![检索单元与评测](assets/readme/retrieval.svg)
![源码更新后的复核范围](assets/readme/upgrade-review.svg)
![独立验证者复核与策略检查](assets/readme/independent-review.svg)

</details>

## 文档

- [使用指南](docs/usage.md) · [Skill 入口](skills/extract-app-knowledge/SKILL.md) · [知识文件规范](SPEC.md)
- [控件与列表范围](conformance/collection-scope/README.md) · [带源码的 PetClinic 案例](conformance/public-source/petclinic/README.md) · [检索与错答排查](docs/retrieval-evaluation.md)
- [保证范围](docs/assurance-matrix.md) · [旧版知识库迁移边界](docs/agent-toolkit-rebrand-plan.md) · [开发分支的证据复核与回执](docs/evidence-review-receipt.md)（以对应提交为准）

当前工程版本：`2.6.0`。[固定版本下载](https://github.com/Ethereal-Space-one/code2kb-agent-toolkit/releases/tag/v2.6.0) · [npm 固定版本](https://www.npmjs.com/package/code2kb-dsh/v/2.6.0) · [更新说明](docs/2.6.0-release-notes.md)。核对 npm 默认安装版本用 `npm view code2kb-dsh dist-tags.latest`；测试未发行改动请用完整 Git 提交号，不看版本字符串。

[反馈](https://github.com/Ethereal-Space-one/code2kb-agent-toolkit/issues) · [贡献](CONTRIBUTING.md) · [Apache-2.0](LICENSE)

This project authorizes [DSH Plugin](https://dsh-plugin.org/) to list this repository and display its plugin information.
