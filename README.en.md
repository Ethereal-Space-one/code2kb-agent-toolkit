![A source window, evidence notes and an open knowledge book](assets/readme/header.svg)

# Code2KB Agent Toolkit

[简体中文](README.md) · **English**

**Extract business logic from source code with your coding agent.** Turn a module's conditions, exceptions and calculations into knowledge that a business reader can use and a developer can check. Important claims should point back to a pinned commit. Where the code doesn't settle a question, leave it open.

**[Try your first extraction →](#quick-start)**

![Follow a source revision through evidence and review to two knowledge views and optional external retrieval](assets/readme/overview.en.svg)

## Quick start

Pick one entry point and one question, such as “Is this fee rounded per item or after summing?” Your first result is a checkable answer, not a published knowledge base.

**1. Get the toolkit.** You need Git, Python 3.9+ and a coding agent that can read local repositories. On macOS or Linux, run the following; no plugin or global Python package is needed. Mutating commands require `fcntl`; platforms without it support read-only checks.

```bash
git clone --branch v2.6.0 --depth 1 https://github.com/Ethereal-Space-one/code2kb-agent-toolkit.git
cd code2kb-agent-toolkit
python3 -B validation/knowledge.py --version
```

**2. Give the agent a task.** Open an agent session in the toolkit directory and replace the three placeholders. Use a new knowledge directory, separate from your application's source.

```text
Read skills/extract-app-knowledge/SKILL.md and use the English workflow.
Source: <absolute source repo path>. Knowledge: <new absolute knowledge project path>. Scope: <one entry point and the question to answer>.
Initialize Git in the knowledge directory. Use templates/知识库配置.example.json for the config, keep only this source at its full commit SHA, and set content_language to en.
Inventory the branches that change the result. Write one reviewable claim with its conditions, exceptions, source file and line.
For a calculation, give an example that distinguishes two plausible readings. Mark missing evidence as unknown.
Run the structural check. Tell me where to read the draft and which lines to review. Stop at the draft; do not publish or push.
```

**3. Read the result.** Open the draft alongside the cited code. Can you compute the answer using the text alone? In the [synthetic fee example](conformance/source-rule-audit/formulas.md), two amounts of 0.05 at 10%, each rounded half-up to two decimal places, give **0.01 + 0.01 = 0.02**. Rounding once after summing gives **0.01**. “Apply the rate” misses that distinction. This fixture is not a production rule.

<details>
<summary>No source repository handy? Try the example without a model</summary>

From the toolkit directory, run `python3 -B examples/create_demo.py`. It creates temporary order source and knowledge projects; look for `"outline_modules": 1` and the project path printed at the end. This verifies the example structure, not an agent extraction or a review of your own project.

</details>

## Install as a plugin

If you want a host to discover the Skill in a session, choose one host. You do not need all three.

| Host | Install the pinned 2.6.0 release |
| --- | --- |
| Codex | In the tagged checkout above, run `codex plugin marketplace add .` followed by `codex plugin add code2kb@code2kb --json`. Local installation does not need the Codex ZIP. |
| Claude Code | In the same checkout, run `claude --plugin-dir .` and look for `/code2kb:extract-app-knowledge` in that session. Alternatively, extract the Claude ZIP from the [release](https://github.com/Ethereal-Space-one/code2kb-agent-toolkit/releases/tag/v2.6.0) into an empty directory and pass that directory to `--plugin-dir`. |
| DeepSeek Harness | Initialize Desktop by opening it once, quit it fully, then run `dsh plugin --profile desktop add code2kb-dsh@2.6.0`. For Web, replace `desktop` with `web`. The npm package declares Node.js 20+ and DSH 0.2.2-rc.1+. |

[Host installation and file verification](docs/plugin-installation.md#english) explains how to check the copy your host actually uses. Matching files do not prove the host loaded the Skill; look for it in the relevant session.

## Outputs

| Output | Audience and use |
| --- | --- |
| **Business view** | Features, workflows, limits and Q&A for business readers or a business bot's corpus. |
| **Engineering view** | The same business text, plus call paths, fields, formulas and source references for a developer to verify. |
| **Internal knowledge source** | Module outlines, facts, evidence and open questions. Keep this out of the business bot's corpus. |
| **Optional retrieval view** | Context-preserving units derived from released text. Evaluate and audit them before loading an external index; you provide the indexing service and answer model. |

**A check is not an approval.** `check` validates files and records. It cannot prove branch completeness, semantics or live configuration. Before publishing, review the claims, obtain human approval or a valid preauthorized policy decision, commit the release inputs, and obtain authorization for this release. Use `audit-release` after publication. See the [review and release guide](docs/usage.en.md).

<details>
<summary>See the evidence, output and review diagrams</summary>

![Source inventory and adapter candidates](assets/readme/source-adapters.svg)
![Source evidence pinned to a revision](assets/readme/evidence.svg)
![Business and engineering views](assets/readme/two-views.svg)
![Retrieval units and evaluation](assets/readme/retrieval.svg)
![Review scope after a source change](assets/readme/upgrade-review.svg)
![Independent verification and policy checks](assets/readme/independent-review.en.svg)

</details>

## Documentation

- [Usage guide](docs/usage.en.md) · [Skill entry](skills/extract-app-knowledge/SKILL.md) · [Knowledge file specification](SPEC.md)
- [Controls and collection scope](conformance/collection-scope/README.md) · [PetClinic source-backed case](conformance/public-source/petclinic/README.md) · [Retrieval and answer diagnostics](docs/retrieval-evaluation.md)
- [Assurance boundaries](docs/assurance-matrix.md) · [Legacy project migration boundaries](docs/agent-toolkit-rebrand-plan.md) · [Development checkout: evidence review and receipts](docs/evidence-review-receipt.md) (use the matching commit)

Current project version: `2.6.0`. [Download this release](https://github.com/Ethereal-Space-one/code2kb-agent-toolkit/releases/tag/v2.6.0) · [Pinned npm package](https://www.npmjs.com/package/code2kb-dsh/v/2.6.0) · [Release notes](docs/2.6.0-release-notes.md#english). Check the default npm install with `npm view code2kb-dsh dist-tags.latest`. Use a full commit SHA, not the version string, to test unreleased changes.

[Report an issue](https://github.com/Ethereal-Space-one/code2kb-agent-toolkit/issues) · [Contribute](CONTRIBUTING.md) · [Apache-2.0](LICENSE)

This project authorizes [DSH Plugin](https://dsh-plugin.org/) to list this repository and display its plugin information.
