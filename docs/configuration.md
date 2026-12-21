# Configuration Files (`--replacements` and `--context`)

`vd-rip-utils` uses two optional, human-readable JSON configuration formats:
1. **Phrase-replacement rules (`--replacements`)** — supported by both `makesub` and `srt-proofread` for fast, deterministic regex fixes (theme songs, guaranteed proper-noun patterns).
2. **Show & episode context (`--context`)** — used by `srt-proofread` to tell an LLM the show's cast, catchphrases, and per-episode synopses so it can accurately fix unseen phonetic ASR errors (like `"Belma"` → `"Velma"` or `"Cal! Hey, taxi!"` → `"Cab! Hey, taxi!"`).

A clean convention for storing personal per-show configs is `~/.config/vd-rip-utils/<show>_rules.json` and `~/.config/vd-rip-utils/<show>_context.json`.

---

## 1. Phrase-Replacement Rules (`--replacements`)

Used by: `makesub --replacements <file.json>` and `srt-proofread --replacements <file.json>`.

### JSON Schema

The file may be a top-level JSON object with a `"rules"` array (recommended) or a bare JSON array of rule objects:

```json
{
  "name": "My Show Name",
  "description": "Optional notes about this ruleset.",
  "rules": [
    {
      "description": "Optional explanation of what this rule fixes",
      "pattern": "\\bOldText\\b",
      "replacement": "NewText",
      "flags": "i",
      "min_start_sec": 0,
      "max_start_sec": 62
    }
  ]
}
```

### Rule Fields

| Field | Type | Required | Description |
|---|---|---|---|
| `pattern` | string | **Yes** | Python regular expression (`re`) pattern. Remember to double-escape backslashes in JSON (`"\\b"`, `"\\s+"`). |
| `replacement` | string | **Yes** | Replacement string passed to `re.sub()`. Supports capture backreferences (`"\\1"`, `"\\2"`). |
| `flags` | string | No | Regex flags: `"i"` (`re.IGNORECASE`), `"m"` (`re.MULTILINE`), or `"im"`. Defaults to case-sensitive (`""`). |
| `min_start_sec` | number \| null | No | Only apply to cues whose start time is `>= min_start_sec` (seconds). Useful for recurring outros/end credits. |
| `max_start_sec` | number \| null | No | Only apply to cues whose start time is `<= max_start_sec` (seconds). Ideal for opening theme-song rules so they never touch episode dialogue. |
| `description` | string | No | Optional human-readable documentation (ignored at runtime). |

### Safe Rule-Writing Tips
- **Scope theme songs with `max_start_sec`:** In `makesub`, rules run *after* DTW start-time alignment, so `max_start_sec: 62` cleanly targets the opening minute without risking mid-episode dialogue.
- **Anchor ambiguous words to context:** Instead of globally replacing `Frank` → `Fred` (which would break a guest character like `"Frank Fox"`), anchor it: `"\\bFrank([,!]\\s+Velma)\\b"` → `"Fred\\1"`.
- **Protect puns and common English words:** Avoid blindly capitalizing lowercase `"shaggy"` (`"A little shaggy."`) or replacing `"scoop"` outside character address.

Full working example: [`examples/scooby_doo_rules.json`](../examples/scooby_doo_rules.json).

---

## 2. Show & Episode Context (`--context`) for `srt-proofread`

Used by: `srt-proofread --context <file.json|.txt>`.

Passing even a small context file dramatically improves LLM accuracy on character names, guest villains, place names, and show-specific jargon.

### JSON Schema

```json
{
  "show": "Scooby-Doo! Where Are You? (Season 3 / The Scooby-Doo Show, 1978)",
  "characters": ["Scooby-Doo", "Scoob", "Shaggy", "Velma", "Daphne", "Fred"],
  "terms": ["Zoinks", "Jinkies", "Jeepers", "Ruh-roh", "Mystery Machine", "Scooby Snacks"],
  "notes": "Preserve Shaggy's colloquial speech ('Like, ...') verbatim; only fix phonetic ASR errors.",
  "episodes": {
    "E09": {
      "title": "Make a Beeline Away from that Feline",
      "characters": ["Aunt Olivia", "Miss Derby", "Dr. Bell", "Mr. Bixby", "Haskell"],
      "synopsis": "In New York City, Daphne's Aunt Olivia receives a mysterious cat medallion while a cat creature robs Bixby Jewelers for the Richmond Ruby."
    }
  }
}
```

### Context Fields

| Field | Type | Description |
|---|---|---|
| `show` | string | Series or movie title (can also be set/overridden with `--show`). |
| `characters` | list[string] \| string | Main cast names and nicknames. |
| `terms` | list[string] \| string | Catchphrases, locations, vehicles, or domain vocabulary. |
| `notes` | string | Tone/style guidance (e.g., preserve slang/dialect, cartoon speech quirks). |
| `episodes` | object | Map keyed by SRT filename stem (e.g., `"E09"` for `E09.srt`) or full filename (`"E09.srt"`). Each value may be a plain string or an object with `title`, `synopsis`, and `characters`. |

*(Plain `.txt` files are also accepted via `--context` and injected as `notes`.)*

### Automatic `.nfo` Metadata Loading (`--nfo`, enabled by default)

If you use **Kodi / CoreELEC** or **tinyMediaManager**, `srt-proofread` automatically looks for:
- `<stem>.nfo` (next to the `.srt` or in its parent folder) → extracts `<title>`, `<plot>`, and `<actor><name>`
- `tvshow.nfo` (in the SRT folder or parent folder) → extracts the series `<title>`

Pass `--no-nfo` to disable `.nfo` auto-loading.

Full working example: [`examples/scooby_doo_context.json`](../examples/scooby_doo_context.json).

---

## 3. Environment File (`.env`) for API Keys & Defaults

`srt-proofread` supports zero-dependency `.env` loading so you don't need to export API keys in your shell history. See [`.env.example`](../.env.example) for a template:

```dotenv
OPENAI_API_KEY=sk-your-api-key-here
# SRT_PROOFREAD_API_BASE=https://api.openai.com/v1
# SRT_PROOFREAD_MODEL=gpt-4o-mini
```

**Auto-load search order** (later entries override earlier ones, and real shell environment variables always take precedence over all `.env` files):
1. `~/.config/vd-rip-utils/.env`
2. `<repo_root>/.env`
3. `./.env` (current working directory)

You can override this with `--env-file /path/to/custom.env` or disable it entirely with `--no-env-file`. Both `.env` and `.env.*` (except `.env.example`) are listed in `.gitignore` so secrets are never accidentally committed.
