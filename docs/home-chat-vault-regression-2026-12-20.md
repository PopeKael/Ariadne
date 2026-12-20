# Home Chat Vault regression

Home was loading its Python chat adapter from the configured Vault framework
root. The Vault copy exposes `ollama_chat(messages, model, progress)`, while
Home passes the application's context, output, metrics and streaming arguments.
This fails before the Ollama request is sent.

Home now loads the adapter from the Ariadne checkout, including after runtime
configuration refresh. The Vault data root and managed MCP framework settings
remain independent and unchanged.

Verification covers the Home adapter contract with a mocked Ollama response,
runtime profiles, source routing, identity health and evidence retrieval.
Production acceptance requires starting the updated application and querying
the Vault from Chat. No Vault migration or ingestion changes are needed.

To roll back, revert the Home adapter path change in `control-plane/server.py`.
