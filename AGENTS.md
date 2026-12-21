# Ariadne maintenance conventions

Preserve the existing architecture. Inspect runtime evidence before changing it.

## Ariadne North Star

The canonical product picture is:

- **Avatar = presence.** The desktop avatar is Ariadne’s always-available presence; clicking it opens the conversation.
- **Chat = primary interface.** From chat, Warren should eventually be able to ask questions, work with his knowledge, manage projects, use tools and connected services, check mail, calendar and news, and delegate work without navigating separate specialist interfaces.
- **Ariadne backend = persistent intelligence.** It should operate in the background, understand available system resources, avoid disrupting foreground work, and choose or defer models and tools appropriately.
- **Models/providers/tools = interchangeable machinery.** Ariadne remains local-first and provider-independent; local models, external APIs, tools, memory, background jobs and future agent capabilities serve the chat experience.
- **Configuration/Lab pages = workshop behind the curtain.** Configuration, diagnostics, Labs and specialist pages remain important supporting interfaces, not the primary user experience.

Evaluate every substantial architectural change against this North Star while implementing changes incrementally and testably.

## Knowledge Vault Quick Capture

When recommending that Warren save information to the Knowledge Vault, provide a ready-to-paste Quick Capture block with these fields:

```text
Title: <short title>
Purpose: <one or more of knowledge, task, scheduler, calendar, monitoring>
Note:
<the complete Markdown note>
Subject Tags: <comma-separated phrases; keep multiword phrases together>
Source URL: <URL, when available>
```

Title and Source URL may be omitted when unavailable. Do not invent a URL or route the item based on its purpose. Subject tags are plain comma-separated keywords; no `#` prefix is needed. See [Homepage Quick Capture](docs/quick-capture.md) for the saved note format.

## Networking changes

Map the complete request/service topology (browser, TLS edge, control plane,
models, MCP/tools and supporting services) before altering networking. Do not
create machine-global forwarding, firewall or certificate changes simply to make
a test pass. Preserve localhost-safe defaults and use installation-owned endpoints;
see [Networking and HTTPS](docs/NETWORKING-AND-HTTPS.md).

## KStore / Hera access

Read [the SSH runbook](docs/hera-ssh-access.md) before NAS work. On 2026-10-07,
Warren installed and Codex independently verified persistent passwordless Docker
administration. From the **normal Codex sandbox**, use:

```powershell
ssh -F C:/Users/Warren/.ssh/config hera-kstore "sudo -n /usr/local/bin/docker ps"
```

Do not escalate the Windows shell for SSH: that account cannot read the
sandbox-owned private key. Do not change key ACLs or ask Warren to repeat a sudo
grant that already works. Recheck the command in a fresh session. Only an actual
authentication/privilege failure warrants another access diagnosis.

For Warren's own interactive PowerShell login, the separate correct command is:

```powershell
ssh -t -o BatchMode=no -o PubkeyAuthentication=no -o PreferredAuthentications=password Wazza@192.168.1.200
```

Passwords stay in the terminal, never in chat or scripts.

## Project ownership and cleanup

KStore's intended projects: garage, salon, linktree, n8n, searxng,
ariadne-signal-service, ariadne-discovery-service, ariadne-article-cache,
ariadne-news-backend. Their Compose files are the deployment authority; verify
DSM project names, Docker project labels, actual image IDs, ports and data mounts.

Use Compose updates. Do not clone old Compose labels with raw Docker create, or
leave indefinitely renamed rollback containers attached to projects. Keep private
rollback definitions, image/data archives and a written maintenance record instead.
Temporary tools must be removed after use or have a documented continuing purpose.
Never globally prune persistent volumes. Preserve n8n's encryption configuration
and database together, and never run two instances against its same SQLite data.

See [the maintenance record](docs/nas-maintenance-2026-10-07.md) for actual results
and archive locations. Do not put full Docker environment values into Git or chat.

## Git completion verification

For every development task, check every affected repository before reporting
completion. Commit all intended changes and synchronize them with the correct
GitHub destination. Verify the working tree and index are clean, compare the
local commit with the actual remote branch, and refresh Git status.

Investigate discrepancies between the displayed change count and Git itself.
Preserve unrelated and private changes. Never discard work, fabricate tracking
refs, or publish private Vault data to make a status indicator green. If a
destination is read-only or synchronization is otherwise blocked, report the
verified blocker and the exact local and published commits. Do not claim
completion while intended changes remain uncommitted or unsynchronized.

## KnowledgeVault repository authority

Develop and publish KnowledgeVault framework changes only from
`D:/Downloads/KnowledgeVault-Framework` to the writable
`PopeKael/KnowledgeVault` repository. The private vault at
`F:/KnowledgeVault` is the data and historical archive. Never publish its
history or use the archived remote for development. Ariadne's
`knowledge_vault_mcp.framework_root` and `storage.knowledge_vault` must
remain separate. Verify both paths and the actual remote before checkpointing.
