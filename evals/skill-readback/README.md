# Readback trial: can a different reader use the extracted knowledge?

Development only; no account, network, model SDK or installed Skill is required for the harness. It does not run a model or certify semantic accuracy. Requires Git and Python 3.9+. Its four fictional rules cover old versus adjusted inputs, open/closed status on exact and excess return, per-line rounding, a runtime-only configuration and a deliberately trivial pass-through. No private data or live services.

## Operator runbook

1. Make a fresh directory for the trial and generate **one shared source commit, one question set and one key for all arms**. Reuse the exact author packet across comparison arms. Seeds vary numeric inputs/question order; they do not provide independent new domains. For an unpublished holdout use new source and questions; a public test is never proof nobody has seen it.
   ```sh
   python3 evals/skill-readback/readback.py prepare /tmp/readback-new --seed 183
   ```
2. Give each fresh **author** an isolated workspace containing **only** the contents of `author/` and the designated pinned Skill (if any). Do not expose the toolkit checkout, this eval, its git history, judge keys, conversation history or network. Send just TASK.txt. Control: no Skill; baseline: released v2.6.0; candidate: separately pinned proposed reduction. Same model, effort, permission/tool set and token/time limits. Save each answer as a separate file. Check the source stayed unchanged. Never use an author as a reader/judge.
3. Use opaque random labels and keep the arm mapping with the operator. Do not reveal filenames or related arm-specific receipts. If author output self-identifies, mask only that identifier and retain a separately held copy; do not repair content. For each one, for example:
   ```sh
   python3 evals/skill-readback/readback.py reader /tmp/readback-new /tmp/subject-07.md /tmp/readback-reader-07 --author-source /tmp/arm-07/source
   ```
   Pass the actual source checkout supplied to that author, not a newly prepared substitute. The operator checks its commit and `ledger.py` bytes against the trial manifest before distributing the packet. The receipt binds that manifest without revealing it to the reader. A legacy receipt without this binding is not accepted: re-register under a fresh label with the original trial and author checkout, or mark the result historical/unverified. This does not audit what the author actually read or validate citations.
   Give a fresh **reader** only that reader directory and its TASK.txt. No original source, installation, tools for searching other directories, output of other readers, oracle or prior context. The reader sees the exact same hidden questions in all arms. Capture the anonymous JSON reply unchanged and keep invalid/missing replies, not just successful ones. Packet layout is **not a sandbox**: mount/copy only the intended directory into the independent environment.
4. The **judge** runs:
   ```sh
   python3 evals/skill-readback/readback.py score /tmp/readback-new /tmp/readback-reader-07 /tmp/answers-07.json
   python3 -m unittest discover -s evals/skill-readback -p 'test_*.py' -v
   ```
   Record the model/effort, budget, actual tokens/time, source revision, pinned Skill revision and anonymous per-question results before unblinding. Repeat independent arms if possible; report individual failures, not implied general accuracy. No candidate implemented yet? Run just no-Skill vs released, and explicitly mark the candidate arm missing.

## What counts

Exact output, wrong confident claims and omissions are separate. A reviewer must verify that each quoted sentence supports the answer, maps to the appropriate fixed source function/path, and includes the operation that distinguishes the answer from the plausible alternative. A real but irrelevant quote does not pass. For the district rate require the symbolic computation and identification of the missing runtime rate, not just an unwillingness to answer. For the label case expect a short exact pass-through, not a fictitious workflow/table. Mark unsupported, omitted and not-tested separately; don't infer that unrelated future billing formulas were validated.

Before accepting any prompt reduction, compare all four rule families: no new unsupported claims or lost material branches, correct and properly supported answers on the discriminating cases, and no extra bureaucracy on the trivial case. No release/publish or runtime dependency. The fixture checks are deterministic engineering controls, not an evaluation of Codex, Claude Code or DSH.
