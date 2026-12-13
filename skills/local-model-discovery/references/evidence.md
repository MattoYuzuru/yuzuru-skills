# Evidence, local fit, and upgrade decisions

## Evidence for each candidate

- Record canonical upstream identity, exact checkpoint/variant/revision, upstream release date, and separate port/conversion author and revision where applicable. Pin code and runner release/support. Separate independent model families from derivative weights and frontends wrapping the same model.
- Open the upstream paper or model card, released files/config, runner code or support docs, and the applicable license text. Confirm required shards, tokenizer, auxiliary encoders, adapters, configs, and preprocessing assets. Note incomplete releases, demo/inference API only, gating, data-sharing prerequisites, or inaccessible artifacts. Exact filenames and format matter. Verify that the runner supports the architecture behind the format label.
- Verify licenses for code, weights, base model, bundled assets and any usage policy. Record commercial use, modification/redistribution, attribution and user-relevant restrictions with direct evidence. Preserve missing, ambiguous, or conflicting terms as unresolved. A permissive repository code license or a Hub badge does not resolve a separate weight license. Open weights and OSI open source are different claims.
- Trace exact inference settings and dependencies. For Apple Silicon, distinguish MLX/Metal, PyTorch MPS, Core ML, arm64 CPU and vendor cloud. Verify required operators, unsupported architectures or quantization, CUDA dependencies, CPU fallback, custom code and extension requirements. A workaround on another platform remains weaker evidence than a runnable path on the target. Verify resource-heavy stages such as decoding, VAE, temporal propagation, and preprocessing separately where relevant.
- Mark material claims as measured on target, reported on matching hardware, reported on other hardware, vendor/documentation claim, estimate, or unresolved. A documented compatible path can support screening. An inference actually run on the requested setup is the evidence for confirmed operation. Cite the original evaluation rather than reproductions of its table.

## Memory and workload

Use actual chip/OS and unified memory on an available local machine, or explicit assumptions for a hypothetical target. For a narrow local audit on macOS, `uname -m`, `sw_vers -productVersion`, `sysctl -n hw.memsize` and `sysctl -n machdep.cpu.brand_string` give relevant platform data without dumping profile identifiers. A device's [Metal recommended working set](https://developer.apple.com/documentation/metal/mtldevice/recommendedmaxworkingsetsize) is a performance-oriented approximation. Leave room for the OS, other workloads, runtime staging, weights, activations, caches, decoders, and buffers. State units and account for memory spikes during model load or quant conversion. Record disk bytes and peak memory as separate observations. Treat offload, tiling and chunking as workload-dependent tradeoffs whose performance and quality effects need evidence.

When measured, report workload dimensions (resolution, frames, duration, sample rate, context length, batch size, steps, seed), exact checkpoint/quantization, runner/version/backend, chip, OS, settings, repetitions, timing boundary, and observable outputs. For accelerator timing include the correct runtime synchronization. Record cold load and warm inference separately. Use resource metrics the runtime actually exposes and pair accelerator peak with process/system memory pressure and swap when available. Describe metric scope and measurements that were unavailable. Example reference for [MLX memory APIs](https://github.com/ml-explore/mlx/blob/main/docs/src/python/memory_management.rst).

## Audits and comparisons

Inventory only relevant model stores and runtimes using approved read-only local commands or metadata. Distinguish a cached snapshot, a runtime registration, an active configured checkpoint, and a successful run. Record exact versions, revisions, paths or catalog evidence where appropriate, and the user's actual reason for using the incumbent. Keep weight downloads, executable upstream/custom code, dependency installation, gate acceptance and configuration changes within user authorization.

Define a representative workload covering routine data and important failure cases. For visual alpha matting include hair, motion blur, fine edges and transparency. For video include temporal flicker and occlusion. For speech consider language, noise, overlap and latency. Compare the same inputs and judge task-specific quality alongside latency, memory, access, and setup. Note calibration corpus, conditions, matching metrics, and known failure slices. Avoid pooling incomparable benchmark results or treating an original paper's outcome as measured for a community quant or faster runner. Preserve raw observations and an output sample when the task warrants and permits it.

Gate ranking by actual task compatibility, access, licensing, and minimum local feasibility. Then judge incumbent and challengers by quality, predictable execution, operating cost, and maintenance effort. For each workflow, state what to keep, replace, add or defer, why the alternative changes the outcome, and the decisive test or gap if evidence is incomplete. Give a fallback when it solves a concrete user constraint. A strong paper lacking runnable artifacts can remain a lead but cannot carry the same recommendation as a tested installation.

## Deterministic local probe helper

Run `scripts/local_probe.py` from this skill directory for read-only platform telemetry, cache inspection, and deterministic memory-fit math:

```bash
python3 -B scripts/local_probe.py hardware --pretty
python3 -B scripts/local_probe.py inventory --limit 30 --pretty
python3 -B scripts/local_probe.py fit --params-b 14 --quant q4 --context 8192 --pretty
```
