# Discovery and reproducibility

## Query matrix

- Start with the task and required inputs/outputs. Distinguish foreground masking, alpha matting, instance segmentation, and segmentation with temporal propagation. For audio or video, distinguish enhancement, generation, and editing. Include application-specific terms and common abbreviations.
- Search important synonyms without platform qualifiers first, then run separate searches for `MLX`, `Metal`, `MPS`, `Core ML`, `ONNX`, `GGUF`, `macOS arm64`, and supported local application names as relevant. Include backend-neutral checkpoints to catch papers and releases that never advertised a Mac path. Look for runtimes compatible with the actual architecture and exact task graph.
- Search model IDs and tags on the Hub, using multiple sorts. Also search datasets, Spaces, collections, organization repos, and model cards when they reveal a candidate lineage. A demo or conversion can reveal an upstream release. Look for the actual weights.
- Search GitHub project names, READMEs, organization repos, release assets and changelogs. Follow official project links in both directions. Check forks, issues, pull requests, and packaged app workflows for fixes or ports. Last modified date can reflect a card edit.
- Search papers by task, method, benchmark, and relevant recent venues. Follow the authors' project pages, supplementary material, code, and checkpoint links. Check for a later paper/version or released implementation.
- Use author blogs, release discussions and community reports to find candidate names, configurations, edge cases, and runnable ports. Independently confirm identity, files, license, runtime claims and any performance evidence used to rank. Treat repeated copies of one report as one source.
- Save at least one representative pass from each relevant channel. Expand a high-yield branch when it reveals a new family or credible runner. Stop when the required task coverage is met and further passes mainly return known families, or when the time budget reaches its limit. Record unresolved and skipped channels.

## Bounded public Hub helper

Run the helper from this skill directory with Python 3. It uses anonymous public metadata requests. This pass searches for foreground extraction models.

```bash
python3 scripts/hub_leads.py \
  --query video-matting --query background-removal \
  --tag background-removal --task image-segmentation \
  --order recent --order downloads --limit 15
```

Choose only applicable tasks for the current search. Public Hub `search` matches model IDs. Use [Hugging Face Full-text search](https://huggingface.co/search/full-text) for phrases inside model cards, dataset cards, and Space app files. For example, a [temporal matting query](https://huggingface.co/search/full-text?q=temporal+matting&type=model) reaches candidates even when the phrase is absent from their model IDs. Search in a browser or web tool and preserve the landed model-card URLs. [Hub search documentation](https://huggingface.co/docs/hub/main/en/search). Each repeated `--query`, `--tag`, or `--task` starts an independent search per order, while `--author` narrows all passes. Use an author-only pass for a small release organization. `--order updated` and `--order trending` are optional grounding for release discovery and popularity, respectively. Pass depth is limited to the first page of up to 50 and there are at most 24 passes per run. Use a narrower follow-up when a broad pass is full.

Redirect the JSON to a user-requested research directory or temporary path when it will be cited in a report. Each pass records URL, status and truncation signal. Records carry match rank/ordinal and are deduplicated at repository and revision. Successful zero-result passes are distinct from failed passes. Exit 0 means all searches responded, 2 means some searches failed, and 1 means all searches failed. A rate limit leaves subsequent passes marked skipped. Hub results may shift, so preserve the retrieval timestamp, exact input URLs and access errors in any repeatable report. For a large sweep, also record exclusions or joins between canonical families and community conversions.

The helper uses the public REST listing used by the [official Hugging Face SDK implementation](https://github.com/huggingface/huggingface_hub/blob/main/src/huggingface_hub/hf_api.py). See the [official list_models reference](https://huggingface.co/docs/huggingface_hub/en/package_reference/hf_api#huggingface_hub.HfApi.list_models) for supported filters and metadata. When the API is unavailable, continue with Hub web search and record the coverage gap. The official SDK can replace the helper when the endpoint is reachable and the helper is unavailable.

## Checkpoint artifact inspection

Use `--inspect <owner/repo>` (repeatable up to 10 repositories) to inspect exact shard files, detected formats (`safetensors`, `gguf`, `mlx`, `onnx`, `coreml`), total weight disk bytes, `sha` revision, `gated` status, and license tags before recommending a candidate:

```bash
python3 -B scripts/hub_leads.py --inspect mlx-community/Qwen3-8B-4bit --pretty
```
