#!/usr/bin/env python3
"""Read-only local hardware probe, cached model inventory, and memory-fit estimator."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

BYTES_PER_PARAM: dict[str, float] = {
    "fp32": 4.0,
    "fp16": 2.0,
    "bf16": 2.0,
    "fp8": 1.0,
    "q8": 1.05,
    "q6": 0.82,
    "q5": 0.70,
    "q4": 0.56,
    "q3": 0.44,
    "q2": 0.32,
}

CLI_RUNTIMES = (
    "ollama",
    "llama-cli",
    "llama-server",
    "mlx_lm.generate",
    "whisper-cli",
    "ffmpeg",
    "huggingface-cli",
    "hf",
)
PY_MODULES = ("mlx", "mlx_lm", "torch", "onnxruntime", "coremltools", "transformers", "diffusers")


def _cmd_out(cmd: list[str]) -> str | None:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except OSError:
        pass
    return None


def _total_ram_bytes() -> int | None:
    system = platform.system()
    if system == "Darwin":
        out = _cmd_out(["sysctl", "-n", "hw.memsize"])
        return int(out) if out and out.isdigit() else None
    if system == "Linux":
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1]) * 1024
    return None


def probe_hardware() -> dict[str, Any]:
    system = platform.system()
    arch = platform.machine()
    ram_bytes = _total_ram_bytes()
    ram_gib = round(ram_bytes / (1024**3), 2) if ram_bytes else None
    is_apple_silicon = system == "Darwin" and arch == "arm64"
    # Conservative 75% heuristic for Apple Silicon unified memory (not a Metal API guarantee)
    usable_ratio = 0.75 if is_apple_silicon else 0.70
    est_usable = round(ram_gib * usable_ratio, 2) if ram_gib else None

    os_version = _cmd_out(["sw_vers", "-productVersion"]) if system == "Darwin" else platform.release()
    chip = _cmd_out(["sysctl", "-n", "machdep.cpu.brand_string"]) if system == "Darwin" else (platform.processor() or arch)

    cli_found = {name: shutil.which(name) is not None for name in CLI_RUNTIMES}
    py_found = {mod: importlib.util.find_spec(mod) is not None for mod in PY_MODULES}

    return {
        "os": system,
        "os_version": os_version,
        "arch": arch,
        "chip": chip,
        "apple_silicon": is_apple_silicon,
        "total_ram_gib": ram_gib,
        "estimated_usable_gib": est_usable,
        "usable_budget_note": "Heuristic estimate (~75% unified RAM on Apple Silicon); reserve headroom for OS, decoders, and peak load spikes.",
        "cli_runtimes": {k: v for k, v in cli_found.items() if v},
        "python_packages": {k: v for k, v in py_found.items() if v},
    }


def _dir_size_bytes(path: Path, max_files: int = 2000) -> tuple[int, bool]:
    total = 0
    seen = 0
    for root, _, files in os.walk(path):
        for fname in files:
            seen += 1
            if seen > max_files:
                return total, True
            fpath = Path(root) / fname
            try:
                if not fpath.is_symlink():
                    total += fpath.stat().st_size
            except OSError:
                continue
    return total, False


def probe_inventory(limit: int, home: Path | None = None) -> dict[str, Any]:
    base = home or Path.home()
    stores: dict[str, Any] = {}

    # 1. Hugging Face hub cache
    hf_cache = Path(os.environ.get("HF_HUB_CACHE") or (base / ".cache" / "huggingface" / "hub"))
    hf_models: list[dict[str, Any]] = []
    if hf_cache.is_dir():
        dirs = sorted(hf_cache.glob("models--*"), key=lambda p: p.stat().st_mtime, reverse=True)
        for d in dirs[:limit]:
            repo_id = d.name[len("models--") :].replace("--", "/", 1)
            snaps = d / "snapshots"
            revs = sorted(p.name for p in snaps.iterdir() if p.is_dir()) if snaps.is_dir() else []
            sz, trunc = _dir_size_bytes(d)
            hf_models.append(
                {
                    "id": repo_id,
                    "revisions": revs[:5],
                    "disk_gib": round(sz / (1024**3), 3),
                    "size_truncated": trunc,
                    "evidence_level": "cached_on_disk_only",
                }
            )
    stores["huggingface_hub"] = {"path": str(hf_cache), "exists": hf_cache.is_dir(), "count": len(hf_models), "models": hf_models}

    # 2. Ollama manifests (read-only filesystem scan, does not start daemon)
    ollama_dir = Path(os.environ.get("OLLAMA_MODELS") or (base / ".ollama" / "models"))
    ollama_manifests = ollama_dir / "manifests"
    ollama_models: list[str] = []
    if ollama_manifests.is_dir():
        for f in sorted(ollama_manifests.rglob("*")):
            if f.is_file():
                rel = f.relative_to(ollama_manifests).as_posix()
                ollama_models.append(rel)
                if len(ollama_models) >= limit:
                    break
    stores["ollama_manifests"] = {"path": str(ollama_manifests), "exists": ollama_manifests.is_dir(), "count": len(ollama_models), "models": ollama_models}

    # 3. LM Studio cache
    lm_dir = base / ".cache" / "lm-studio" / "models"
    lm_models: list[dict[str, Any]] = []
    if lm_dir.is_dir():
        for f in sorted(lm_dir.rglob("*.gguf")):
            try:
                sz = f.stat().st_size
            except OSError:
                sz = 0
            lm_models.append({"file": str(f.relative_to(lm_dir)), "disk_gib": round(sz / (1024**3), 3), "evidence_level": "cached_on_disk_only"})
            if len(lm_models) >= limit:
                break
    stores["lm_studio"] = {"path": str(lm_dir), "exists": lm_dir.is_dir(), "count": len(lm_models), "models": lm_models}

    return {
        "evidence_note": "Filesystem cache inventory only; cached weights do not prove working inference.",
        "stores": stores,
    }


def estimate_fit(
    params_b: float,
    quant: str,
    context_tokens: int,
    kv_mb_per_1k: float,
    ram_gib: float | None,
    overhead_ratio: float,
) -> dict[str, Any]:
    if params_b <= 0:
        raise ValueError("--params-b must be > 0")
    if context_tokens < 0 or kv_mb_per_1k < 0 or overhead_ratio < 0:
        raise ValueError("context, kv, and overhead must be >= 0")

    bpp = BYTES_PER_PARAM[quant]
    weights_gib = (params_b * 1e9 * bpp) / (1024**3)
    kv_gib = (context_tokens / 1000.0) * kv_mb_per_1k / 1024.0
    peak_gib = weights_gib * (1.0 + overhead_ratio) + kv_gib

    if ram_gib is None:
        hw = probe_hardware()
        target_ram = hw["total_ram_gib"]
        usable_gib = hw["estimated_usable_gib"]
        source = "detected_local_machine"
    else:
        target_ram = ram_gib
        usable_gib = round(ram_gib * 0.75, 2)
        source = "explicit_target_ram_gib"

    verdict = "unknown_target_ram"
    if usable_gib is not None:
        if peak_gib <= usable_gib * 0.80:
            verdict = "fits_comfortably"
        elif peak_gib <= usable_gib:
            verdict = "tight_check_kv_and_swap"
        else:
            verdict = "unlikely_exceeds_budget"

    return {
        "evidence_level": "estimate",
        "params_b": params_b,
        "quant": quant,
        "bytes_per_param": bpp,
        "context_tokens": context_tokens,
        "weights_gib": round(weights_gib, 2),
        "kv_cache_gib": round(kv_gib, 2),
        "overhead_ratio": overhead_ratio,
        "estimated_peak_gib": round(peak_gib, 2),
        "target_ram_gib": target_ram,
        "target_usable_gib": usable_gib,
        "ram_source": source,
        "verdict": verdict,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_hw = sub.add_parser("hardware", help="Inspect local chip, OS, RAM, and available local runtimes")
    p_hw.add_argument("--pretty", action="store_true")

    p_inv = sub.add_parser("inventory", help="Read-only scan of cached local model weights")
    p_inv.add_argument("--limit", type=int, default=30, help="Max models per store (default: 30)")
    p_inv.add_argument("--pretty", action="store_true")

    p_fit = sub.add_parser("fit", help="Estimate weight + KV + overhead memory fit against target RAM")
    p_fit.add_argument("--params-b", type=float, required=True, help="Parameter count in billions (e.g., 7, 14, 32)")
    p_fit.add_argument("--quant", choices=sorted(BYTES_PER_PARAM), required=True, help="Quantization / precision")
    p_fit.add_argument("--context", type=int, default=8192, help="Context length in tokens (default: 8192)")
    p_fit.add_argument("--kv-mb-per-1k", type=float, default=16.0, help="Estimated KV cache MiB per 1k tokens (default: 16)")
    p_fit.add_argument("--ram-gb", type=float, default=None, help="Target machine total RAM in GiB (defaults to local machine)")
    p_fit.add_argument("--overhead-ratio", type=float, default=0.20, help="Runtime/activation overhead fraction (default: 0.20)")
    p_fit.add_argument("--pretty", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "hardware":
        payload = probe_hardware()
    elif args.command == "inventory":
        payload = probe_inventory(max(1, min(args.limit, 200)))
    elif args.command == "fit":
        try:
            payload = estimate_fit(args.params_b, args.quant, args.context, args.kv_mb_per_1k, args.ram_gb, args.overhead_ratio)
        except ValueError as exc:
            parser.error(str(exc))
    else:
        parser.error(f"unknown command: {args.command}")

    print(json.dumps(payload, ensure_ascii=False, indent=2 if args.pretty else None, separators=None if args.pretty else (",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
