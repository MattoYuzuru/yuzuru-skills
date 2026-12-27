---
name: dsh-plugin-style
description: Create consistent DeepSeek Harness plugin artwork and localized metadata. Use when adding a DSH bundle, designing an SVG for Plugins, or fixing technical names, missing icons or EN/RU descriptions in Installed.
---

# DeepSeek Harness plugin presentation

**Names.** Keep the package ID, Cordis IDs, commands and configuration stable. Use a short English title in Title Case, preserving product names and acronyms. Write a natural Russian title and one concrete sentence per language describing what the user can do. Keep existing UI translations and `meta.detail` links. A skill bundle or a small visual tweak such as Accent Completion Dot can keep the default artwork.

**Artwork.** Start with [Agent Factory](assets/agent-factory.svg) for modular shapes or [Boost](assets/boost.svg) for motion. Draw one recognizable silhouette on a transparent 36×36 canvas. Center roughly 20–23 units of ink, with soft corners, uncluttered negative space and a few facets. Blend cyan `#54ECE7` through blue `#658EFF` into indigo `#324DE2`. Avoid tiles, text, shadows, external resources and theme-dependent colors. Check light and dark backgrounds at 22 px (Installed), 30 px (components) and 36 px (card).

## Package contract

Merge this structure into both `locale/en.json` and `locale/ru.json`. DSH discovers the directory through the English export.

```json
{"meta":{"title":"Daily Plan","description":"Plan your day and track completed tasks."}}
```

```json
{"meta":{"title":"План дня","description":"Планируйте день и отмечайте выполненные задачи."}}
```

Merge the following into the existing manifest, keeping other exports and packed files. For default artwork omit the three icon entries. The standalone SVG must fit within 256 KiB.

```json
{
  "icon": "./icon.svg",
  "exports": {
    "./package.json": "./package.json",
    "./locale/*.json": "./locale/*.json",
    "./icon": "./icon.svg"
  },
  "files": ["locale/*.json", "icon.svg"]
}
```

## Verification

- In yuzuru-dsh run `python3 tools/check-presentation.py` and `node tools/verify-all.mjs`. In yuzuru-skills run `./yuzuru validate --strict`. Check the packaged resources with `npm pack --dry-run --ignore-scripts --json` in the package directory.
- Check whether a client build embeds the dictionaries. Rebuild when required. Inspect the rendered icons alongside a default entry at actual size.
- Distinguish source, installed package and running UI. Update a profile only within scope, through the native plugin manager. A file install can retain an earlier copy. Never edit the installed dependencies directly.
