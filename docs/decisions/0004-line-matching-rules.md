# 0004: Line-fingerprint matching rules and defaults

**Context.** Agents see code verbatim, re-indented, line-numbered (`cat -n`), or partially.
Phase 1 uses exact line fingerprints; winnowing is the planned upgrade (§13).

**Decision.**
- Normalize lines by stripping and collapsing whitespace; strip line-number prefixes
  (`12\t`, `12→`, `12 | `) on the prompt side only.
- Skip trivial lines: normalized length < **12** (`else:`, `pass`, `return x`).
- An entity is *seen* if `hits >= min(2, total)` and `hits / total >= 0.5`, where `total` is
  the number of distinct fingerprinted lines attributed to the entity.
- The full request counts: system prompt, messages, thinking, tool-use inputs, and tool results.

**Alternatives.** Any single line hit (too many false positives from shared idioms); requiring
the whole entity (misses truncated views); winnowing now (more complex before we have data).

**Consequences.** Entities with no line of 12+ characters are never matched. `grep`-style
`file:line:` prefixes and diff `+`/`-` prefixes are not stripped yet. All three thresholds are
CLI options on `gitforge inspect`, so they can be tuned against hand-labelled sessions.
