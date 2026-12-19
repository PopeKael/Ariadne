# Model lifecycle

Rust Host owns Ollama, model admission, GPU checks, leases and eviction.
Ariadne can be operational with an empty Ollama resident pool. Health checks
verify the owned service, installed catalogue and chat route. GPU pressure is
reported separately.

## Demand and release

- Startup and passive navigation do not request inference residency.
- Model selection validates and saves configuration. Chat, Lab and other
  explicit model dependent work request a Host lease when work begins.
- Python monitoring checks service health and requests Host idle cleanup.
  Recovery starts or reconciles the service without preloading Home.
- Workspace exit requests release of unused models. Host lease and GPU
  safeguards protect active work. Vault and Dungeon exit do not reload Home.
- A failed admission leaves evicted idle models unloaded. A later workload
  can request admission again. Existing active workload handoffs retain their
  safeguards.

## Validation on 19 December 2026

The canonical Host was rebuilt and installed with a backup of the previous
executable. After a full restart the service was online with zero resident
models. Windows and Host telemetry reported about 2.77 GiB of dedicated GPU
use. Home and System navigation left the pool empty.

A local Chat request returned READY. Ollama reported one model using
6.26 GiB of VRAM and Windows reported about 10.6 GiB total dedicated use.
Returning Home released the model. Windows then reported about 2.86 GiB
and the Host reported online with an empty pool.

The owned idle Ollama process was stopped for a controlled recovery check.
Host launched a replacement with zero resident models. No media render was
started. The embedding pipeline was unchanged.

To roll back source changes, revert this commit and rebuild the Host.
The previous executable is retained in the ignored
`.host-build-msvc/demand-driven/release` directory.
