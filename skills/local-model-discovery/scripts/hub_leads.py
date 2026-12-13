#!/usr/bin/env python3
"""Collect bounded public Hugging Face model leads and inspect checkpoint artifacts."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

sys.dont_write_bytecode = True

HUB = "https://huggingface.co"
SORT_FIELDS = {
    "recent": "createdAt",
    "updated": "lastModified",
    "downloads": "downloads",
    "trending": "trendingScore",
}
MODEL_FIELDS = (
    "author",
    "sha",
    "createdAt",
    "lastModified",
    "downloads",
    "gated",
    "library_name",
    "pipeline_tag",
    "tags",
)
MAX_PASSES = 24
MAX_INSPECT = 10
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_TREE_FILES = 500
WEIGHT_EXTS = (".safetensors", ".gguf", ".bin", ".onnx", ".mlpackage", ".mlmodel", ".npz")


def _http_json(url: str, timeout: int) -> tuple[object, dict[str, str]]:
    if not url.startswith(f"{HUB}/"):
        raise ValueError("only https://huggingface.co endpoints are allowed")
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "local-model-discovery/2.0 (public metadata)",
        },
    )
    with urlopen(request, timeout=timeout) as response:
        data = response.read(MAX_RESPONSE_BYTES + 1)
        headers = {k.lower(): v for k, v in response.headers.items()}
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError("response exceeded metadata size limit")
    return json.loads(data), headers


def search_passes(args: argparse.Namespace):
    criteria = [
        *(("search", value) for value in args.query),
        *(("filter", value) for value in args.tag),
        *(("pipeline_tag", value) for value in args.task),
    ] or [(None, None)]

    for criterion, value in dict.fromkeys(criteria):
        for order in dict.fromkeys(args.order or ["recent", "downloads"]):
            params = [("sort", SORT_FIELDS[order]), ("limit", args.limit)]
            if criterion is not None:
                params.append((criterion, value))
            if args.author:
                params.append(("author", args.author))
            params.extend(("expand", field) for field in MODEL_FIELDS)
            yield order, f"{HUB}/api/models?{urlencode(params)}"


def fetch_models(url: str, timeout: int) -> tuple[list[dict], bool]:
    rows, headers = _http_json(url, timeout)
    has_next_page = 'rel="next"' in headers.get("link", "")
    if not isinstance(rows, list):
        raise ValueError("expected a model list")
    if any(not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"] for row in rows):
        raise ValueError("invalid model id in response")
    return rows, has_next_page


def _detect_formats(filenames: list[str], tags: list[str], library_name: str | None) -> list[str]:
    found: list[str] = []
    lower_files = [f.lower() for f in filenames]
    lower_tags = {t.lower() for t in tags}
    checks = [
        ("safetensors", any(f.endswith(".safetensors") for f in lower_files)),
        ("gguf", any(f.endswith(".gguf") for f in lower_files) or "gguf" in lower_tags),
        ("mlx", "mlx" in lower_tags or (library_name or "").lower() == "mlx" or any("mlx" in f for f in lower_files)),
        ("onnx", any(f.endswith(".onnx") for f in lower_files) or "onnx" in lower_tags),
        ("coreml", any(f.endswith((".mlpackage", ".mlmodel")) for f in lower_files) or "coreml" in lower_tags),
        ("pytorch_bin", any(f.endswith(".bin") and "pytorch" in f for f in lower_files)),
    ]
    for label, matched in checks:
        if matched:
            found.append(label)
    return found


def inspect_repo(repo_id: str, timeout: int) -> dict:
    encoded = quote(repo_id, safe="/")
    meta_url = f"{HUB}/api/models/{encoded}"
    tree_url = f"{HUB}/api/models/{encoded}/tree/main?recursive=1"
    meta_obj, _ = _http_json(meta_url, timeout)
    if not isinstance(meta_obj, dict):
        raise ValueError("expected model metadata object")

    tree_files: list[dict] = []
    tree_error: str | None = None
    tree_truncated = False
    try:
        raw_tree, _ = _http_json(tree_url, timeout)
        if isinstance(raw_tree, list):
            tree_truncated = len(raw_tree) > MAX_TREE_FILES
            tree_files = [item for item in raw_tree[:MAX_TREE_FILES] if isinstance(item, dict)]
    except (HTTPError, URLError, OSError, ValueError) as exc:
        tree_error = str(exc)

    tags = [str(t) for t in (meta_obj.get("tags") or []) if isinstance(t, str)]
    licenses = [t.split(":", 1)[1] for t in tags if t.startswith("license:")]
    card_data = meta_obj.get("cardData") if isinstance(meta_obj.get("cardData"), dict) else {}
    if not licenses and card_data.get("license"):
        licenses = [str(card_data["license"])]

    filenames: list[str] = []
    weight_files: list[dict] = []
    total_weight_bytes = 0
    for item in tree_files:
        if item.get("type") != "file":
            continue
        path = str(item.get("path") or "")
        size = int(item.get("size") or (item.get("lfs") or {}).get("size") or 0)
        filenames.append(path)
        if path.lower().endswith(WEIGHT_EXTS):
            total_weight_bytes += size
            weight_files.append({"path": path, "size_mb": round(size / (1024 * 1024), 2)})

    weight_files.sort(key=lambda x: x["size_mb"], reverse=True)
    return {
        "id": meta_obj.get("id") or repo_id,
        "url": f"{HUB}/{encoded}",
        "sha": meta_obj.get("sha"),
        "gated": meta_obj.get("gated", False),
        "private": meta_obj.get("private", False),
        "licenses": sorted(set(licenses)),
        "library_name": meta_obj.get("library_name"),
        "pipeline_tag": meta_obj.get("pipeline_tag"),
        "downloads": meta_obj.get("downloads"),
        "lastModified": meta_obj.get("lastModified"),
        "detected_formats": _detect_formats(filenames, tags, meta_obj.get("library_name")),
        "has_config_json": any(f.endswith("config.json") for f in filenames),
        "has_tokenizer": any("tokenizer" in f.lower() for f in filenames),
        "weight_file_count": len(weight_files),
        "total_weight_gib": round(total_weight_bytes / (1024**3), 3),
        "largest_weight_files": weight_files[:15],
        "tree_truncated": tree_truncated,
        "tree_error": tree_error,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", action="append", default=[], help="model ID substring; repeat for separate passes")
    parser.add_argument("--tag", action="append", default=[], help="Hub tag or library; repeat for separate passes")
    parser.add_argument("--task", action="append", default=[], help="pipeline_tag; repeat for separate passes")
    parser.add_argument("--author", help="owner or organization across all passes")
    parser.add_argument("--order", action="append", choices=SORT_FIELDS, help="repeatable; defaults to recent and downloads")
    parser.add_argument("--inspect", action="append", default=[], help="inspect exact files/shards/license for owner/repo (repeatable, max 10)")
    parser.add_argument("--limit", type=int, default=15, help="1-50 results per pass")
    parser.add_argument("--timeout", type=int, default=10, help="2-30 socket seconds")
    parser.add_argument("--pretty", action="store_true", help="pretty-print JSON output")
    args = parser.parse_args(argv)

    if not 1 <= args.limit <= 50 or not 2 <= args.timeout <= 30:
        parser.error("--limit must be 1-50 and --timeout must be 2-30")

    # Mode 1: Repo inspection
    if args.inspect:
        if len(args.inspect) > MAX_INSPECT:
            parser.error(f"inspect at most {MAX_INSPECT} repositories per run")
        inspected: list[dict] = []
        errors: list[dict] = []
        for repo_id in dict.fromkeys(r.strip() for r in args.inspect if r.strip()):
            if "/" not in repo_id or len(repo_id) > 150 or ".." in repo_id:
                errors.append({"id": repo_id, "error": "invalid repository identifier (expected owner/repo)"})
                continue
            try:
                inspected.append(inspect_repo(repo_id, args.timeout))
            except HTTPError as exc:
                errors.append({"id": repo_id, "error": f"HTTP {exc.code}"})
                exc.close()
            except (URLError, OSError, ValueError) as exc:
                errors.append({"id": repo_id, "error": str(exc)})
        payload = {
            "started_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "inspected": inspected,
            "errors": errors,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2 if args.pretty else None, separators=None if args.pretty else (",", ":")))
        if not inspected:
            return 1
        return 0 if not errors else 2

    # Mode 2: Multi-pass search
    terms = [*args.query, *args.tag, *args.task]
    if args.author is not None:
        terms.append(args.author)
    if not terms or any(not term.strip() or len(term) > 150 for term in terms):
        parser.error("supply nonempty --query, --tag, --task, --author, or --inspect terms (max 150 chars)")

    passes = list(search_passes(args))
    if len(passes) > MAX_PASSES:
        parser.error(f"use at most {MAX_PASSES} distinct search passes per run")

    report: dict = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "limit_per_pass": args.limit,
        "passes": [],
        "models": [],
    }
    seen: dict[tuple[str, str | None], dict] = {}
    rate_limited = False
    for index, (order, url) in enumerate(passes, start=1):
        result: dict = {"pass": index, "order": order, "url": url}
        report["passes"].append(result)
        if rate_limited:
            result.update(status="skipped", error="Hub rate limit on an earlier pass")
            continue
        try:
            rows, has_next_page = fetch_models(url, args.timeout)
        except HTTPError as exc:
            result.update(status="error", error=f"HTTP {exc.code}")
            if exc.code == 429:
                rate_limited = True
                if exc.headers.get("Retry-After"):
                    result["retry_after"] = exc.headers["Retry-After"]
            exc.close()
            continue
        except (URLError, OSError, ValueError) as exc:
            result.update(status="error", error=str(exc))
            continue

        result.update(
            status="ok",
            result_count=len(rows[: args.limit]),
            possibly_truncated=has_next_page or len(rows) >= args.limit,
        )
        for rank, row in enumerate(rows[: args.limit], start=1):
            repo_id = row["id"]
            key = (repo_id, row.get("sha"))
            if key not in seen:
                seen[key] = {
                    "id": repo_id,
                    "url": f"{HUB}/{quote(repo_id, safe='/')}",
                    **{field: row[field] for field in MODEL_FIELDS if field in row},
                    "matches": [],
                }
            seen[key]["matches"].append({"pass": index, "rank": rank})

    report["models"] = list(seen.values())
    print(json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None, separators=None if args.pretty else (",", ":")))
    successes = sum(result["status"] == "ok" for result in report["passes"])
    if not successes:
        return 1
    return 0 if successes == len(passes) else 2


if __name__ == "__main__":
    raise SystemExit(main())
