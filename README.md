# Gemini Chat Exporter

Convert your Google Gemini chat history from [Google Takeout](https://takeout.google.com/) into Obsidian-ready markdown notes with YAML frontmatter, attachment handling, configurable conversation splitting, and automatic tagging.

## Features

- Converts Takeout `MyActivity.json` exports into clean markdown
- Preserves metadata including created time, import time, source URL, and tags
- Copies and links attachments into `_attachments/`
- Groups raw records into conversations with multiple split strategies
- Supports manual split and merge overrides through a JSON boundary file
- Detects duplicates with a manifest and can clean orphaned exports after regrouping
- Extracts tags with YAKE and optionally spaCy noun phrases

## Quick Start

1. Install dependencies:

   ```bash
   uv sync
   ```

2. Copy [config.example.json](/d:/Personal/gemini-chat-exporter/config.example.json) to `config.json` and set:
   - `takeout_root_path`
   - `obsidian_output_path`

3. Run a dry run first:

   ```bash
   uv run python gemini-chat-export.py --dry-run
   ```

4. Run the export:

   ```bash
   uv run python gemini-chat-export.py
   ```

To inspect the current CLI surface:

```bash
uv run python gemini-chat-export.py --help
```

## Browser extension ZIPs

Use the extension's **JSON** batch export option. The converter reads the ZIPs
directly and accepts several in one run. In PowerShell, preview the import with:

```powershell
$archives = Get-ChildItem .\raw_export_from_web_extension\*.zip | Select-Object -ExpandProperty FullName
uv run python gemini-chat-export.py web-export @archives --output-path .\output\gemini-markdown --dry-run
```

Remove `--dry-run` to write the bundle. The output contains one Markdown file
per conversation, a bundle-root `index.md` that declares `okf_version: "0.3"`,
and `manifest.ai-xf.yaml`. The same folder supports OKF 0.3 and AI-XF 0.6.2
Core. Subfolders have no `index.md`; both specs make them optional. Reruns
regenerate only the marked section of the root `index.md` and keep its
frontmatter and any text you add outside that section.

The converter keeps message order and Markdown from the extension. New notes
are saved as `conversations/YYYY/MM/DD/HH-MM-SS-<title-slug>.md`, using the
UTC time of the first Gemini server turn. When the ZIP has no validated first
and last turn dates, notes go to `conversations/undated/<title-slug>.md`. The
slug is the title in lowercase ASCII: accents are stripped, apostrophes are
dropped, and any other run of non-alphanumeric characters becomes `-` (for
example `10-39-00-ce-lha-con-vertex-explained.md`). Filenames are capped at
80 characters, time prefix included, and long titles are cut at a word
boundary. A note that would reuse an existing name gets a `-2`, `-3`, …
suffix. Titles that match a reserved name (`index`, `log`, or a Windows device
name such as `con`) get a `conversation-` prefix. The exact title stays in the
note's frontmatter. Capture timestamps are
preserved with their source labels. Re-export older ZIPs with the updated
extension to recover server dates. Existing notes keep their paths when server
dates are added. Media links are preserved as supplied by the ZIP.

When an assistant message provides model metadata, the converter preserves
its model and turn variant ID in the corresponding `x-gemini-messages` entry.

ZIPs with Canvas or Deep Research reports include separate HTML files. The
converter verifies and copies those snapshots into `assets/artifacts/`, links
them from each conversation's **Canvas and reports** section, and records
unavailable reports in the note. Reimporting can add newly captured reports to
an existing transcript.

Reruns skip identical transcripts and update newer append-only transcripts at
their existing paths. A later snapshot that drops or rewrites messages is
reported as a conflict. The command keeps the existing note and returns a
nonzero status for conflicts or invalid input entries, while processing valid
conversations from the same run.

## Google Takeout Sample Output

Each exported conversation becomes a markdown note like this:

```markdown
---
title: "Write a short paragraph about perks and benefits in Microsoft"
created: 2025-02-19 18:04:24
imported_on: 2026-04-17T17:01:48+02:00
imported_from: Google Takeout
source: ''
tags:
  - ai/gemini/export
  - short-paragraph
  - perks
  - benefits
  - microsoft
---
# Write a short paragraph about perks and benefits in Microsoft

## You

Write a short paragraph about perks and benefits in Microsoft

---

## Gemini

Microsoft employees enjoy a wide range of perks and benefits, [...]
```

## Installation

### Prerequisites

- [uv](https://docs.astral.sh/uv/)
- Python 3.12+
- A Google Takeout export containing Gemini Apps activity in JSON format

### Base Dependencies

```bash
uv sync
```

### Optional NLP Dependencies

Install spaCy support and the default English model with:

```bash
uv sync --extra nlp
```

If the spaCy model is unavailable, the exporter still runs and falls back to YAKE-only tagging.

## Configuration

Configuration is loaded from `config.json` in the project root. CLI flags override config file values.

Use [config.example.json](/d:/Personal/gemini-chat-exporter/config.example.json) as the starting template.

```bash
uv run python gemini-chat-export.py --config path/to/config.json
```

### Paths

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `takeout_root_path` | `--takeout-root` | string | required in practice | Root folder of the extracted Google Takeout archive |
| `obsidian_output_path` | `--output-path` | string | required in practice | Destination folder for generated markdown notes |

### Tags

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `default_tags` | `--default-tags TAG [TAG ...]` | list of strings | `["ai/gemini/export"]` | Tags added to every exported note |

### Conversation Splitting

Controls how the raw Gemini activity stream is grouped into note-sized conversations.

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `session_timeout_minutes` | `--session-timeout` | integer | `28` | Minutes of inactivity before starting a new conversation |
| `conversation_split_mode` | `--split-mode` | `time_window` / `target_global_optimized` / `reference_aligned_optimized` | `target_global_optimized` | Strategy used to derive conversation boundaries |
| `reference_titles_file` | `--reference-titles-file` | string | `conversation_titles.txt` | Optional title list used for count comparison or reference alignment |

#### Day Boundary Options

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `split_on_day_change` | `--split-on-day-change` | boolean | `true` | Force a split when adjacent records cross a calendar-day boundary |
| `day_boundary_timezone` | `--day-boundary-timezone` | `local` / `utc` | `local` | Timezone used when evaluating day boundaries |
| `day_boundary_midnight_grace_minutes` | `--midnight-grace-minutes` | integer | `20` | Grace window around midnight where continuous chats can stay merged |
| `day_boundary_continuity_min_similarity` | `--continuity-min-similarity` | float | `0.08` | Minimum Jaccard similarity required to suppress a cross-midnight split |

CLI note: `--split-on-day-change` only forces the value to `true`. Set `false` in `config.json` when you want it disabled.

#### Short Conversation Detection

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `detect_merged_short_conversations` | `--detect-merged-short` | boolean | `true` | Detect likely short conversations that were merged incorrectly |
| `short_conversation_max_prompt_words` | `--short-conv-max-prompt-words` | integer | `14` | Maximum prompt size for a short-conversation candidate |
| `short_conversation_min_response_chars` | `--short-conv-min-response-chars` | integer | `120` | Minimum response length for a standalone short conversation |
| `short_conversation_max_response_chars` | `--short-conv-max-response-chars` | integer | `1400` | Upper bound used to keep the heuristic focused on short exchanges |
| `merge_detection_max_prompt_similarity` | `--merge-max-prompt-similarity` | float | `0.15` | Maximum prompt similarity for adjacent prompts to be treated as unrelated |
| `min_gemini_response_chars_for_boundary` | `--min-gemini-response-chars` | integer | `80` | Minimum Gemini response length to treat a record as a valid boundary end |
| `enforce_gemini_end_boundary` | `--enforce-gemini-end-boundary` | boolean | `true` | Only allow boundaries after records with a sufficiently complete Gemini response |

CLI note: `--detect-merged-short` and `--enforce-gemini-end-boundary` only force `true`.

#### Reference-Aligned Mode

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `reference_alignment_window` | `--alignment-window` | integer | `80` | Record search window around each expected reference-title position |
| `reference_alignment_min_avg_score` | `--alignment-min-avg-score` | float | `0.18` | Minimum average alignment score required before trusting reference alignment |

If reference alignment is unavailable or low-confidence, the exporter falls back to `target_global_optimized`.

### Tag Extraction

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `max_keywords_per_note` | `--max-keywords` | integer | `10` | Maximum number of auto-generated keyword tags |
| `max_tag_ngram_size` | `--max-tag-ngram-size` | integer | `2` | Maximum number of words per YAKE keyphrase candidate |
| `tag_analysis_char_limit` | `--tag-analysis-char-limit` | integer | `20000` | Maximum number of conversation characters analyzed for tags |
| `max_single_word_tags` | `--max-single-word-tags` | integer | `3` | Maximum number of single-word tags retained when phrase tags exist |
| `enable_spacy_noun_phrases` | `--enable-spacy` | boolean | `true` | Enable spaCy noun-phrase extraction when the model is installed |
| `spacy_model` | `--spacy-model` | string | `en_core_web_sm` | spaCy model to use for noun-phrase extraction |
| `max_noun_phrase_words` | `--max-noun-phrase-words` | integer | `4` | Maximum number of words retained from a spaCy noun phrase |

CLI note: `--enable-spacy` only forces `true`.

### Output Behavior

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `organize_by_date` | `--organize-by-date` | boolean | `true` | Write notes into `YYYY/MM/DD/` folders based on conversation date |
| `use_slug_filenames` | `--use-slug-filenames` | boolean | `true` | Use URL-safe slugs instead of raw title text for filenames |
| `dry_run` | `--dry-run` | boolean | `false` | Simulate the export without writing files |
| `debug_mode` | `--debug` | boolean | `false` | Enable verbose DEBUG logging |
| `force_reexport` | `--force-reexport` | boolean | `false` | Re-export every conversation, ignoring manifest duplicate checks |
| `duplicate_handling` | `--duplicate-handling` | `skip` / `overwrite` / `warn` | `skip` | Action to take when a conflicting note already exists |
| `clean_orphans` | `--clean-orphans` | boolean | `true` | Delete notes and manifest entries that no longer map to any conversation |

CLI note: `--organize-by-date`, `--use-slug-filenames`, `--dry-run`, `--debug`, `--force-reexport`, and `--clean-orphans` only force `true`.

### Artifact Files

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `manifest_file` | `--manifest-file` | string | `.gemini_export_manifest.json` | Duplicate-detection manifest storing exported conversation metadata |
| `manual_boundaries_file` | `--manual-boundaries-file` | string | `conversation_boundaries.manual.json` | Hand-authored split and merge overrides |
| `boundary_suggestions_file` | `--boundary-suggestions-file` | string | `conversation_boundaries.suggestions.json` | Auto-generated suggested boundaries |
| `boundary_validation_file` | `--boundary-validation-file` | string | `conversation_boundaries.validation.json` | Validation report for manual boundary entries |

### Boundary Similarity Weights

Used by the scoring function that ranks candidate boundaries.

| Key | CLI flag | Type | Default | Description |
| --- | --- | --- | --- | --- |
| `boundary_pair_similarity_weight` | `--pair-weight` | float | `0.80` | Weight for full user and Gemini pair similarity |
| `boundary_prompt_similarity_weight` | `--prompt-weight` | float | `0.20` | Weight for prompt-only similarity |

The weights do not need to sum to `1.0`. Set `pair_weight=1.0` and `prompt_weight=0.0` to score boundaries using pair text only.

## Exporting Google Takeout Data

Export only your Gemini activity in JSON format.

1. Go to [takeout.google.com](https://takeout.google.com).
2. Click `Deselect all`.
3. Enable `My Activity`.
4. Open `All activity data included`, click `Deselect all`, then select `Gemini Apps`.
5. Open `Multiple formats` and ensure `My Activity` is set to `JSON`.
6. Create the export, download the archive, and extract it.
7. Point `takeout_root_path` or `--takeout-root` at the extracted `Takeout` folder.

The loader checks common Gemini and legacy Bard Takeout paths and also falls back to a recursive JSON scan.

## Common Workflows

### Basic Conversion

```bash
uv run python gemini-chat-export.py
```

### Dry Run

```bash
uv run python gemini-chat-export.py --dry-run
```

### Debug Logging

```bash
uv run python gemini-chat-export.py --debug
```

### Extract Conversation Titles From the Web UI

You can export sidebar titles from [gemini.google.com](https://gemini.google.com) and use them as a reference file for alignment or manual boundary work.

1. Open the Gemini sidebar and scroll until the full conversation list is loaded.
2. Open browser developer tools.
3. Find the `conversations-list` container and copy the element.
4. Save it as `conversation_titles.html`.
5. Extract the titles:

   ```powershell
   uv run .\extract_titles.py conversation_titles.html
   ```

The extracted text file can be supplied with `--reference-titles-file`.

### Manual Boundaries

`conversation_boundaries.manual.json` lets you override auto-detected boundaries.

Split: force a new conversation to start at a specific message by adding an entry to the `starts` array.

```json
{
  "id": "a-0042",
  "hint": {
    "time": "2025-02-09T11:53:53.202000+00:00",
    "title": "Prova a cercare la mappa del viaggio di Furore.",
    "titleUrl": ""
  }
}
```

Merge: suppress an unwanted boundary by setting `"disabled": true` on that entry.

```json
{
  "id": "a-0007",
  "disabled": true,
  "hint": {
    "time": "2025-02-09T11:53:53.202000+00:00",
    "title": "Prova a cercare la mappa del viaggio di Furore.",
    "titleUrl": ""
  }
}
```

Skip: ignore a manual entry completely by setting `"skip": true`.

```json
{
  "id": "m-0042",
  "skip": true,
  "hint": {
    "time": "2025-02-09T11:53:53.202000+00:00",
    "title": "Prova a cercare la mappa del viaggio di Furore.",
    "titleUrl": ""
  }
}
```

Validation results for manual entries are written to `boundary_validation_file`.

### Find `hint.time` Values For Manual Boundary Edits

Search the raw export by prompt snippet and print ready-to-copy `hint` payloads.

```bash
uv run python gemini-chat-export.py --find-hint "Prova a cercare la mappa del viaggio di Furore" --hint-limit 3
```

Example output:

```json
{
  "query": "Prova a cercare la mappa del viaggio di Furore",
  "match_count": 1,
  "showing": 1,
  "matches": [
    {
      "record_index": 15,
      "hint": {
        "time": "2025-02-09T11:53:53.202000+00:00",
        "title": "Prova a cercare la mappa del viaggio di Furore.",
        "titleUrl": ""
      }
    }
  ]
}
```

If no direct substring match is found, the helper falls back to fuzzy matches.

## Output Structure

```text
Obsidian Vault/
└── Gemini Imports/
    ├── 2025/
    │   └── 09/
    │       └── 12/
    │           ├── 001-write-a-short-paragraph-about-perks-and-benefits-in-microsoft.md
    │           └── 002-c-sharp-debugging-tips.md
    ├── _attachments/
    │   ├── image1.png
    │   └── document.pdf
    └── .gemini_export_manifest.json
```

When `organize_by_date` is disabled, notes are written directly into the configured output folder.

## Notes On Exported Content

### Titles

- Removes `Prompted` prefixes
- Applies final title cleanup before writing notes
- Can use manual title overrides derived from manual boundaries

### Tagging

- Extracts phrase-level tags with YAKE
- Optionally adds noun phrases from spaCy
- Normalizes multi-word phrases into Obsidian-friendly tags such as `google-takeout`

### Attachments

- Copies linked files into `_attachments/`
- Emits Obsidian-compatible links or embeds
- Tracks copied, missing, and errored attachment counts in the final summary

### Deduplication And Cleanup

- Stores export state in the manifest file
- Detects duplicate conversations using content hashing
- Can remove orphaned notes after conversation boundaries change

## Troubleshooting

### `Gemini activity file not found`

- Verify `takeout_root_path` or `--takeout-root` points to the extracted `Takeout` folder
- Ensure the archive contains `My Activity/Gemini Apps/MyActivity.json`, or a legacy Bard equivalent

### `No valid Gemini records found`

- Confirm the Takeout export includes Gemini Apps activity
- Run with `--debug` to inspect loader and parsing behavior

### Tag extraction seems limited

- Install the NLP extra with `uv sync --extra nlp` if you want spaCy noun-phrase extraction
- Increase `tag_analysis_char_limit` for very large conversations if needed

### Large exports are slow

- Run with `--dry-run` first to validate settings without writing files
- Disable date-based folders in `config.json` if you prefer a flatter output layout

## Contribution

The project is constantly evolving and contributions are warmly welcomed.

I'm more than happy to receive any kind of contribution to this project: from helpful feedbacks to bug reports, documentation, usage examples, feature requests, or directly contributions for bug fixes and new and/or improved features.

Feel free to file issues and pull requests on the repository and I'll address them as much as I can, *with a best effort approach during my spare time*. DO NOT expect a super fast turnaround, but I'll do my best to keep the project active and responsive.

> Given that development is mainly done on Windows, other platforms are not directly developed, tested, or supported. Help is kindly appreciated in making the tool work on other platforms as well.

## License

This project is licensed under the [Apache License 2.0](./LICENSE).

Copyright © 2026 Gianni Rosa Gallina.
