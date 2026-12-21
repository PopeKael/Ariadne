# Ariadne project checkpoint

The active development repositories are independent:

- Ariadne: `D:/Downloads/Ariadne`, `main`, `PopeKael/Ariadne`
- KnowledgeVault framework: `D:/Downloads/KnowledgeVault-Framework`, `main`, `PopeKael/KnowledgeVault`

The private `F:/KnowledgeVault` tree holds data and historical Git history.
Its archive remote is read-only and is never a development destination.
Do not stage or publish private documents, runtime state or private history.

Inspect each affected worktree, review intended changes, run relevant tests
and the framework privacy check, then commit and push to the correct remote.
Fetch and compare exact local and remote commits. Require a clean index and
working tree for each affected development repository. Check the private
archive status without publishing it. Refresh Git status and investigate any
remaining displayed changes. Preserve unrelated work and report a verified
blocker if it prevents completion.

Use the framework checkout's `00_System/Commit.ps1` for framework-only
checkpointing after reviewing its behavior. Do not run the historical private
vault checkpoint script or publish through an Ariadne workaround branch.

The private Vault checkout tracks its frozen archive revision for status comparison only. Its superseded local commits are preserved on the named `private-vault-history` branch. Never publish that branch or private history. Framework development belongs in the separate framework checkout.
