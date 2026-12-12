# The Oracle of Eris · Ariadne Workshop integration

The Oracle remains a separate local-first application and Git repository. Ariadne Workshop manages its lifecycle and provides an optional local inference route; it does not copy the Oracle source tree or take ownership of its cards, prompts, Chaos Engine, presentation or Groq configuration.

## Lifecycle and routing

Ariadne discovers the default project beside the Ariadne checkout (`D:\Downloads\Oracle of Eris`) or uses `ARIADNE_ORACLE_ROOT`. The port and loopback URL can be changed with `ARIADNE_ORACLE_PORT` and `ARIADNE_ORACLE_URL`. On launch, Ariadne verifies the Oracle version header, page title and status response before reusing an existing endpoint. It starts the configured `server.py` only when the installation exists and the endpoint is not already serving the Oracle. A process launched outside Ariadne is never stopped; Gaming handoff asks for that instance to be closed instead.

For a process Ariadne owns, shutdown uses the Oracle's per-run `.oracle-server.token` and authenticated loopback shutdown endpoint. Ariadne never finds or kills a process by port. Its normal shutdown asks the managed Oracle to exit. Gaming handoff releases the managed Oracle before Rust Host transfers Ollama/GPU ownership, then restores it if the handoff fails or Dungeon returns.

The browser uses `/workspaces/oracle-of-eris/`, proxied to the configured loopback endpoint. Keep calls to Oracle-owned APIs workspace-relative so Ariadne's static-asset path rewriting preserves the proxy. Ariadne-owned model and reading APIs are resolved back to the same secure Ariadne origin. The Oracle proxy timeout defaults to 75 seconds, leaving room for the Oracle gateway's 60-second provider timeout; adjust it with `ARIADNE_ORACLE_PROXY_TIMEOUT` if the provider policy changes.

## Local inference and privacy

Integrated mode exposes Ariadne-installed chat models only. It marks the resident model and prefers that model without changing Ariadne's default chat route. No model is downloaded by this integration. Each reading checks the selected model against the current catalogue, asks the model capability endpoint whether thinking is supported, disables thinking when available, and obtains a Rust Host `generate` inference lease before calling Ollama. Admission failures are returned as actionable status errors. Lease release is in a `finally` path.

The relay is limited to Oracle reading interpretation. It accepts the three locally selected cards, derived influences and a bounded in-memory conversation; it does not accept arbitrary prompts or model endpoints. Raw shuffle/selection timing is not sent, and no reading is added to Ariadne chat, the Knowledge Vault or persistent history. A local reading can be cancelled; Ariadne closes the Ollama request and releases its lease. Requests also have a bounded timeout. Ollama's `done` and `done_reason` determine whether the answer is complete; a length-limited response is shown with an incomplete warning rather than passed off as finished.

Offline remains the default. In integrated mode, the Oracle's standalone direct local endpoint is disabled. Its External AI option still uses the Oracle server's own Groq gateway through the workspace proxy, only after the user explicitly chooses Groq. The Oracle key remains in its existing private configuration outside the project; Ariadne neither reads nor copies it.

## Updating the Oracle independently

Update the separate repository in `D:\Downloads\Oracle of Eris` using its normal Git workflow. After updating files, stop an Ariadne-managed Oracle from its own project launcher or by shutting down Ariadne, then launch it again from Workshop. Ariadne reads the independent project in place: it does not need a second source copy, Docker deployment or rebuild. Keep the identity header as a semantic version and retain the page title and `/api/status` fields Ariadne verifies. If an update changes those integration contracts, update this adapter and its tests in Ariadne before deploying that Oracle release.

This integration changes local source only. It does not alter DNS, TLS, reverse proxies, firewall rules, Synology or Docker services.
