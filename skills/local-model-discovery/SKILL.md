---
name: local-model-discovery
description: Discover, validate, and compare specialist models for local inference (especially image, video, audio, document, and Apple Silicon models). Use when searching Hugging Face/papers/repos, auditing installed local models, or evaluating hardware/license fit; exclude cloud-only API model selection.
---

# Local Model Discovery

Resolve this installed skill directory before running helpers. Every helper is strictly read-only.

## Workflow

1. **Establish hardware, budget, and incumbent baseline:**
   - Run `python3 -B scripts/local_probe.py hardware` for chip, OS, memory, and detected local runtimes (or use explicit hypothetical hardware assumptions when planning).
   - For an installed-model audit, run `python3 -B scripts/local_probe.py inventory --limit 30` to inspect existing caches read-only; distinguish cached weights, configured references, and verified working inference.
   - Run `python3 -B scripts/local_probe.py fit --params-b <B> --quant <q4|q8|fp16|...> [--context <N>]` for deterministic weight + KV + headroom estimates.
2. **Build a multi-channel query matrix:**
   - Search task synonyms without platform qualifiers first, then separate `MLX`, `Metal`, `MPS`, `Core ML`, `ONNX`, and `GGUF` passes.
   - Run `python3 -B scripts/hub_leads.py --query ... --tag ... --task ... --order recent --order downloads --limit 15`, then follow papers, upstream repos, release notes, and Hub full-text search. Read [discovery.md](references/discovery.md) when planning broad/long-tail searches.
3. **Verify checkpoints, licenses, and local fit:**
   - Run `python3 -B scripts/hub_leads.py --inspect <owner/repo>` to inspect actual shard files (`.safetensors`, `.gguf`, `mlx`, `onnx`), total disk bytes, `sha` revision, `gated` status, and license tags before recommending a candidate.
   - Separate code license from weight license, distinguish measured-on-target from documentation/other-hardware claims, and check decoder/VAE/preprocessing bottlenecks. Read [evidence.md](references/evidence.md) for verification, Apple Silicon memory details, and benchmark protocol.
4. **Rank per workflow and state clear decisions:**
   - Gate by task compatibility, access, licensing, and local memory feasibility; show model quality and ease of local setup separately.
   - State evidence-backed keep/replace/add/defer recommendations against the incumbent, preserving search date, exact URLs, revisions, and measured vs estimated labels.

## Guardrails

- Never silently install software, download weights, accept Hub license gates, or mutate local runtime defaults without explicit user authorization.
- Mark baselines unverified when local inventory access or execution proof is missing.
