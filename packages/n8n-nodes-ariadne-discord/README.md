# Ariadne Discord Webhook

This n8n custom node reads Ariadne's synchronized Following configuration and
sends the Components V2 payload already prepared by the News Service workflow.
The configured destination is resolved dynamically from the private registry
file, so adding a destination in Ariadne does not require editing n8n routing
code.

The node reads `ARIADNE_FOLLOWING_CONFIG_PATH`, defaulting to
`/home/node/.n8n-files/following/following-config.json`. The file contains
webhook URLs and must remain on the ACL-restricted Synology share, mounted
read-only into the n8n container. It is not stored in this package, workflow
exports, Git, or execution output.

Each delivery item is isolated: a failed destination does not stop later
deliveries. Successful responses contain only the metadata required by the
existing receipt ledger. Transport errors remain uncertain and should be
reconciled before retrying.

Build and verify locally:

```sh
npm install
npm run build
npm test
npm pack
```

See [`docs/automation/n8n/ariadne-discord-webhook-node.md`](../../docs/automation/n8n/ariadne-discord-webhook-node.md)
for the Compose installation and live verification procedure.
