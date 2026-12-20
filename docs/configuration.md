# Configuration & Phrase-Replacement Rules (`--replacements`)

Whisper handles general English speech very well, but stylized voices, older TV mixes, theme songs, and uncommon proper nouns often produce consistent mishearings across an entire season (for example, `"Scoob"` → `"Scoop"`, `"Velma"` → `"Thelma"` / `"Vilma"`, or Shaggy's `"Like,"` → `"Mike,"`).

Rather than hardcoding show-specific text fixes into `whisper-submux`, you can pass an optional JSON rules file via `--replacements`:

```bash
whisper-submux /path/to/Season3 \
  --in-place \
  --srt-dir /path/to/Season3/srts \
  --replacements ~/.config/whisper-submux/scooby_doo_rules.json
```

---

## JSON Schema

The rules file can be either:
- A JSON **object** containing a top-level `"rules"` array (recommended, since you can include `"name"` and `"description"` metadata), **or**
- A bare JSON **array** of rule objects.

### Top-level object

```json
{
  "name": "My Show Name",
  "description": "Optional human-readable notes about this ruleset.",
  "rules": [
    {
      "description": "Optional note explaining what this rule fixes",
      "pattern": "\\bOldText\\b",
      "replacement": "NewText",
      "flags": "i",
      "min_start_sec": 0,
      "max_start_sec": 62
    }
  ]
}
```

### Rule fields

| Field | Type | Required | Description |
|---|---|---|---|
| `pattern` | string | **Yes** | Python regular expression (`re`) pattern to match against each cue's text. Remember to double-escape backslashes in JSON (`"\\b"`, `"\\s+"`). |
| `replacement` | string | **Yes** | Replacement string passed to `re.sub()`. Supports regex backreferences such as `"\\1"`, `"\\2"`. |
| `flags` | string | No | Regex flags string: `"i"` (`re.IGNORECASE`), `"m"` (`re.MULTILINE`), or `"im"`. Defaults to case-sensitive (`""`). |
| `min_start_sec` | number \| null | No | Only apply this rule to cues whose aligned start time is `>= min_start_sec` (seconds). Useful for end-credits/outro lines. |
| `max_start_sec` | number \| null | No | Only apply this rule to cues whose aligned start time is `<= max_start_sec` (seconds). Ideal for opening theme-song rules so they never touch episode dialogue. |
| `description` | string | No | Optional human-readable documentation for the rule (ignored at runtime). |

---

## Execution Semantics

1. Rules run **sequentially in file order** on each cue *after* DTW alignment has computed the cue's tightened `start_sec`.
2. Because rules evaluate after DTW start-time tightening, `min_start_sec` / `max_start_sec` use the **actual spoken timestamp** (not Whisper's raw drifted start time).
3. After all matching rules run, consecutive spaces are collapsed and leading/trailing whitespace is trimmed. If a rule reduces a cue to empty text or pure punctuation, the cue is dropped cleanly.

---

## Writing Safe, Low-False-Positive Rules

A few lessons learned from cleaning a 16-episode season:

1. **Scope theme-song rules with `max_start_sec`:**
   ```json
   {
     "description": "Fix garbled theme song line only in the opening minute",
     "max_start_sec": 62,
     "flags": "i",
     "pattern": "\\bShaggy\\s+(?:Dizzy|isn't)\\s+doing\\s+what he does the most\\.?",
     "replacement": "Shaggy's busy doing what he does the most."
   }
   ```
2. **Use context anchors instead of blind global swaps:**
   - Don't blindly replace `Frank` → `Fred` if an episode has a guest character named `"Frank Fox"`. Anchor it to gang context:
     ```json
     {
       "description": "Fred misheard as Frank when calling out to the gang",
       "pattern": "\\bFrank([,!]\\s+Velma)\\b",
       "replacement": "Fred\\1"
     }
     ```
   - Don't blindly capitalize lowercase `shaggy` if an episode makes a pun (`"A little shaggy."`). Anchor capitalization to direct address or conjunctions (`"and shaggy"` → `"and Shaggy"`, `"shaggy!"` → `"Shaggy!"`).
   - Don't blindly replace `Mike` → `Like` everywhere—anchor to sentence-initial or interjection commas (`^Mike,\\s+` → `Like, `, `(Oh|Zoinks|Hey),\\s+Mike,\\s+` → `\\1, like, `).
3. **Test with `--dry-run` or `--srt-only` first:**
   When crafting a ruleset for a new show, run once with `--srt-only --srt-dir ./srts`, inspect a few `.srt` files for recurring proper-noun mistakes, add them to your JSON ruleset, and re-run or hand-edit before `--remux-only`.

---

## Complete Example

See [`examples/scooby_doo_rules.json`](../examples/scooby_doo_rules.json) for a full production ruleset covering:
- 1978 *Scooby-Doo!* opening theme-song lyrics (`max_start_sec: 62`)
- Gang character names (`Scoob`, `Velma`, `Fred`, `Shaggy`, `Daphne`)
- Catchphrases (`Zoinks`, `Jinkies`, `Jeepers`, `Ruh-roh`, `Scooby-Dooby-Doo!`)
- Context-aware `"Mike,"` → `"Like,"` and proper-noun capitalization (`Mystery Machine`, `Scooby Snacks`)

If you're storing personal per-show rulesets locally, `~/.config/whisper-submux/<show>_rules.json` is a clean convention.
