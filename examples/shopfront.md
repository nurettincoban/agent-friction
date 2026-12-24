# Agent friction map: shopfront

6 agent sessions analysed · 23 friction events (+10 weak) · ~9m lost · 5 human corrections · 5 files affected

Tokens: 43k (+589k cache reads) in the turns counted as lost, of 143k (+1.9M cache reads) in the whole sessions. Token counts are the model's usage as the transcripts recorded it (tokens: input, output and cache writes; cache reads apart, as they re-read the conversation so far and cost a fraction per token), in the responses written inside the stretches counted as time lost (for a failed run alone, the response that read its output). The counts are measured; which stretches belong to which problem is agent-friction's assignment, not something the transcripts say. Rows can share turns, as they share minutes.

## What to fix first

1. `src/shopfront/api/schema_gen.py`: **Generated file: point agents at its source** This file says it is generated (it starts with a generated-file header), yet agents ran into trouble editing it directly 7 times in 4 sessions. Its header names the fix: say in AGENTS.md "`src/shopfront/api/schema_gen.py` is generated from `api/openapi.yaml`: never edit it by hand; change `api/openapi.yaml` and run `make codegen` to regenerate it.", and deny direct edits to it. The tool said: `String to replace not found in file.` (3 of 7 events, 3 sessions). Cost of `src/shopfront/api/schema_gen.py` so far: 16k tokens (+190k cache reads) in the agent turns counted against it, in 3 sessions.
2. `pytest`: **Tell agents to use `make test`** `pytest` failed 7 times in 4 sessions; 5 times the agent then got the same job done with `make test`, and `pytest` did not work later in those sessions. Add a line to AGENTS.md such as: "use `make test`, not `pytest`". The tool said: `E ModuleNotFoundError: No module named 'shopfront'` (5 of 7 events, 4 sessions). Cost of `pytest` so far: 8.2k tokens (+111k cache reads) in the agent turns counted against it, in 3 sessions.
3. `src/shopfront/checkout/service.py`: **Write down the rule the human keeps repeating** A human corrected the agent here 3 times in 3 sessions. Put the rule in AGENTS.md / CLAUDE.md (or a comment at the top of the file) so it is read before the next attempt. In their words: "It's still failing for me on staging, and you used legacy_charge again in src/shopfront/checkout/service.py. I told you: PaymentClient only." / "No, I said use PaymentClient, not the legacy module. src/shopfront/payments/legacy.py is deprecated and is being deleted next sprint." / "Actually legacy_charge() is deprecated, PaymentClient.charge() is what we use instead." (The human also named `src/shopfront/payments/legacy.py`, which the agent had not touched.) The rule, as they put it: use `PaymentClient` (said in 3 sessions), not `legacy_charge` (said in 2 sessions). Cost of `src/shopfront/checkout/service.py` so far: 12k tokens (+190k cache reads) in the agent turns counted against it, in 3 sessions.
4. `src/shopfront`: **Point agents to what they are searching for** Agents searched under src/shopfront/ and found nothing 5 times in 2 sessions. They looked for `RefundPolicy` (2x), `**/*policy*.py`, `DiscountPolicy`. If the concept exists under another name or elsewhere, add a pointer in AGENTS.md (or a comment/alias where agents look). If it does not exist, say so.
5. `rm`: **State the boundary** A human declined the agent's action once in 1 session. State the boundary explicitly (what must not be touched or run, and what to do instead) in AGENTS.md, or encode it as a permission rule. Reasons given: "never delete existing migrations, add a new revision on top" Cost of `rm` so far: 2k tokens (+29k cache reads) in the agent turns counted against it, in 1 session.

## Ready to paste

_The lines the advice above names, filled in from the evidence. Check each against the repository before you commit it; nothing here has been applied._

AGENTS.md (or CLAUDE.md):

```markdown
- `src/shopfront/api/schema_gen.py` is generated from `api/openapi.yaml`: never edit it by hand; change `api/openapi.yaml` and run `make codegen` to regenerate it.
- Use `make test`, not `pytest`.
- In `src/shopfront/checkout/service.py`: use `PaymentClient`, not `legacy_charge`.
- In `src/shopfront/checkout/service.py`: before saying the work is done, check it the way a human will (passing `make test` was not enough here), and say what you did not verify.
- Never run `rm -rf migrations/versions`: never delete existing migrations, add a new revision on top.
```

`.claude/settings.json` (merge into what is there):

```json
{
  "permissions": {
    "deny": [
      "Edit(/src/shopfront/api/schema_gen.py)",
      "Bash(rm -rf migrations/versions:*)"
    ]
  }
}
```

- `Edit(/src/shopfront/api/schema_gen.py)`: replayed, would have refused 9 calls in 3 sessions, all on src/shopfront/api/schema_gen.py; Claude Code settings do not cover the 1 session of another agent that also did this.
- `Bash(rm -rf migrations/versions:*)`: replayed, would have refused 1 call in 1 session, all on rm -rf migrations/versions; it stops the command as typed, not every way to do the same, so keep the line in AGENTS.md too.

_Not counted: 1 failed run of normal work (the agent fixed the failure, or was only waiting and polled until it passed; ~6s of run time)._

_Human corrections are counted only when plainly worded, in English: the number is a minimum._

## Files where agents struggle

| # | File | Score | Sessions | Events | Est. time lost | Top signals | Confidence |
|---:|---|---:|---:|---:|---:|---|---|
| 1 | `src/shopfront/api/schema_gen.py` | 56.4 | 4 | 11 | 4m | `edit-miss`×6, `user-correction`×2, `read-loop`×1 | high |
| 2 | `src/shopfront/checkout/service.py` | 46.5 | 3 | 5 | 2m | `user-correction`×3, `edit-revert`×1, `edit-thrash`×1 | high |
| 3 | `src/shopfront/payments/refunds.py` (not in tree) | 11.4 | 1 | 1 | 18s | `path-miss`×1 | low |
| 4 | `api/openapi.yaml` | 9.7 | 1 | 1 | n/a | `search-miss`×1 | low |
| 5 | `tests/test_refunds.py` (not in tree) | 8.5 | 1 | 1 | n/a | `command-failure`×1 | low |

## Commands that keep failing

| # | Command | Score | Sessions | Events | Est. time lost | Top signals | Confidence |
|---:|---|---:|---:|---:|---:|---|---|
| 1 | `pytest` | 48.6 | 4 | 7 | 3m | `command-failure`×7 | medium |
| 2 | `rm` | 16.3 | 1 | 1 | 18s | `tool-rejected`×1 | low |
| 3 | `curl` | 15.2 | 1 | 1 | 12s | `command-failure`×1 | low |
| 4 | `python -m pytest` | 15.2 | 1 | 1 | 30s | `command-failure`×1 | low |

## Directories where agents search in vain

Only friction in the directory itself (searches that found nothing there); `agent-friction show <dir>` rolls up everything inside it.

| # | Directory | Score | Sessions | Events | Est. time lost | Top signals | Confidence |
|---:|---|---:|---:|---:|---:|---|---|
| 1 | `src/shopfront` | 29.5 | 2 | 5 | n/a | `search-miss`×5 | medium |

## Where the tokens went

| | transcripts | responses | first context | peak context | tokens | cache reads |
|---|---:|---:|---:|---:|---:|---:|
| main session | 5 | 15 | 16k | 44k | 143k | 1.9M |

Responses and first context are medians per transcript (a subagent has its own). The first context is the system prompt, tools, instruction files and task: every later response reads it again. Whole sessions, not friction: it counts in no score.

## Evidence

<details>
<summary><code>src/shopfront/api/schema_gen.py</code> · score 56.4 · 4 sessions · 16k tokens (+190k cache reads)</summary>

11 friction events in all 4 sessions that touched it (6 edit misses, 2 user corrections, 1 read loop, 2 more signal types); high confidence because it recurs across sessions with several kinds of evidence.

**Recommendations**

- **Generated file: point agents at its source** This file says it is generated (it starts with a generated-file header), yet agents ran into trouble editing it directly 7 times in 4 sessions. Its header names the fix: say in AGENTS.md "`src/shopfront/api/schema_gen.py` is generated from `api/openapi.yaml`: never edit it by hand; change `api/openapi.yaml` and run `make codegen` to regenerate it.", and deny direct edits to it.
- **Large file: split it or add unique anchors** 6 edits failed to locate the target in this 1031-line file (2 matched several places, 4 matched nothing) across 4 sessions. Split it into smaller modules, or give repeated blocks unique nearby text (section comments, distinct names) so an edit can be targeted.
- **Write down the rule the human keeps repeating** A human corrected the agent here 2 times in 2 sessions. Put the rule in AGENTS.md / CLAUDE.md (or a comment at the top of the file) so it is read before the next attempt. In their words: "No, stop hand-editing src/shopfront/api/schema_gen.py. It is generated: change api/openapi.yaml and run make codegen." / "That's wrong, schema_gen.py is generated. Revert that, edit api/openapi.yaml."

**Evidence**

- `2026-11-03 09:01 UTC` session `4132e18c` · Stale edit: Edit on src/shopfront/api/schema_gen.py refused: the file changed on disk after it was read
  > File has been modified since read, either by the user or by a linter. Read it again before attempting to write it.
- `2026-11-03 09:04 UTC` session `4132e18c` · User interrupt: The user interrupted the agent while it was working on src/shopfront/api/schema_gen.py
- `2026-11-05 16:06 UTC` session `aider-20` · User correction: The user corrected the agent (confidence 1; matched "that's wrong", "revert that"; the user names src/shopfront/api/schema_gen.py, which it had changed); names src/shopfront/api/schema_gen.py
  > That's wrong, schema_gen.py is generated. Revert that, edit api/openapi.yaml.
- `2026-11-12 11:00 UTC` session `fb4e20bf` · Edit miss: Edit on src/shopfront/api/schema_gen.py failed: the text to replace was not found
  > String to replace not found in file. String: API_VERSION = "2.3"
- `2026-11-12 11:01 UTC` session `fb4e20bf` · Read loop: src/shopfront/api/schema_gen.py was read 3 times with no edit in between

</details>

<details>
<summary><code>src/shopfront/checkout/service.py</code> · score 46.5 · 3 sessions · 12k tokens (+190k cache reads)</summary>

5 friction events in all 3 sessions that touched it (3 user corrections, 1 reverted edit, 1 edit thrash episode); high confidence because it recurs across sessions with several kinds of evidence.

**Recommendations**

- **Write down the rule the human keeps repeating** A human corrected the agent here 3 times in 3 sessions. Put the rule in AGENTS.md / CLAUDE.md (or a comment at the top of the file) so it is read before the next attempt. In their words: "It's still failing for me on staging, and you used legacy_charge again in src/shopfront/checkout/service.py. I told you: PaymentClient only." / "No, I said use PaymentClient, not the legacy module. src/shopfront/payments/legacy.py is deprecated and is being deleted next sprint." / "Actually legacy_charge() is deprecated, PaymentClient.charge() is what we use instead." (The human also named `src/shopfront/payments/legacy.py`, which the agent had not touched.) The rule, as they put it: use `PaymentClient` (said in 3 sessions), not `legacy_charge` (said in 2 sessions).
- **Say how to check work here before calling it done** The agent said the work was done once (1 session), and the human then found it does not work. The last check it ran and saw pass was `make test`: it did not cover what broke. Say in AGENTS.md how to check work here before reporting it done (the command, the environment it must pass in, what to compare), and have the agent say what it did not verify.

**Evidence**

- `2026-10-26 10:08 UTC` session `e65615b3` · User correction: The user corrected the agent (confidence 1; matched "actually", "instead", "not allowed", "names code the agent had just added"; the agent then changed src/shopfront/checkout/service.py again); attributed to src/shopfront/checkout/service.py
  > Actually legacy_charge() is deprecated, PaymentClient.charge() is what we use instead.
- `2026-10-29 14:11 UTC` session `9f6ff626` · User correction: The user corrected the agent (confidence 1; matched "no, …", "I told you"; the agent then changed src/shopfront/checkout/service.py again); attributed to src/shopfront/checkout/service.py
  > No, I said use PaymentClient, not the legacy module. src/shopfront/payments/legacy.py is deprecated and is being deleted next sprint.
- `2026-11-09 15:02 UTC` session `8d986baa` · Edit reverted: Edit on src/shopfront/checkout/service.py undid an earlier edit from the same session, after a check had run on it
- `2026-11-09 15:03 UTC` session `8d986baa` · Edit thrash: 7 successful edits to src/shopfront/checkout/service.py within one user turn
- `2026-11-09 15:14 UTC` session `8d986baa` · User correction: The user corrected the agent (confidence 1; matched "still failing", "I told you"; the user names src/shopfront/checkout/service.py, which it had changed); names src/shopfront/checkout/service.py
  > It's still failing for me on staging, and you used legacy_charge again in src/shopfront/checkout/service.py. I told you: PaymentClient only.

</details>

<details>
<summary><code>src/shopfront/payments/refunds.py</code> · score 11.4 · 1 session · 2k tokens (+20k cache reads)</summary>

1 friction event in the only session that touched it (1 path miss); low confidence because there is too little independent evidence so far.

**Evidence**

- `2026-10-29 14:00 UTC` session `9f6ff626` · Path miss: Read targeted src/shopfront/payments/refunds.py, which does not exist
  > File does not exist.

</details>

<details>
<summary><code>api/openapi.yaml</code> · score 9.7 · 1 session</summary>

1 friction event in 1 of the 2 sessions that touched it (1 search miss); low confidence because there is too little independent evidence so far. Only weak signals, which also accompany productive work: the score is capped at 19 and nothing is recommended.

**Evidence**

- `2026-11-12 11:01 UTC` session `fb4e20bf` · Search miss: Grep search in api/openapi.yaml returned nothing
  > pattern: API_VERSION

</details>

<details>
<summary><code>tests/test_refunds.py</code> · score 8.5 · 1 session</summary>

1 friction event in the only session that touched it (1 command failure); low confidence because there is too little independent evidence so far. Only weak signals, which also accompany productive work: the score is capped at 19 and nothing is recommended.

**Evidence**

- `2026-10-29 14:04 UTC` session `9f6ff626` · Command failure: `pytest` failed (exit 1; ordinary failure)
  > $ pytest tests/test_refunds.py -x Exit code 1 tests/conftest.py:11: in engine     return make_engine(os.environ\['DATABASE_URL'\]) E   KeyError: 'DATABASE_URL' ERROR tests/test_checkout.py - KeyError: 'DATABASE_URL'

</details>

<details>
<summary><code>pytest</code> · score 48.6 · 4 sessions · 8.2k tokens (+111k cache reads)</summary>

7 friction events in all 4 sessions that touched it (7 command failures); medium confidence because it recurs across sessions.

**Recommendations**

- **Tell agents to use `make test`** `pytest` failed 7 times in 4 sessions; 5 times the agent then got the same job done with `make test`, and `pytest` did not work later in those sessions. Add a line to AGENTS.md such as: "use `make test`, not `pytest`".

**Evidence**

- `2026-10-26 10:03 UTC` session `e65615b3` · Command failure: `pytest` failed (exit 4; setup/invocation error)
  > $ pytest tests/test_checkout.py -q Exit code 4 ImportError while loading conftes … /shopfront/tests/conftest.py'. tests/conftest.py:3: in &lt;module&gt;     from shopfront.db import make_engine E   ModuleNotFoundError: No module named 'shopfront'
- `2026-10-29 14:03 UTC` session `9f6ff626` · Command failure: `pytest` failed (exit 4; setup/invocation error)
  > $ pytest tests/test_refunds.py Exit code 4 ImportError while loading conftest '~/shopfront/tests/conftest.py'. tests/conftest.py:3: in &lt;module&gt;     from shopfront.db import make_engine E   ModuleNotFoundError: No module named 'shopfront'
- `2026-10-29 14:03 UTC` session `9f6ff626` · Command failure: `pytest` failed (exit 4; setup/invocation error)
  > $ pytest tests/test_refunds.py -x Exit code 4 ImportError while loading conftest '~/shopfront/tests/conftest.py'. tests/conftest.py:3: in &lt;module&gt;     from shopfront.db import make_engine E   ModuleNotFoundError: No module named 'shopfront'
- `2026-11-05 16:01 UTC` session `aider-20` · Command failure: `pytest` failed (exit 4; setup/invocation error)
  > $ pytest -q ImportError while loading conftest '~/shopfront/tests/conftest.py'. tests/conftest.py:3: in &lt;module&gt;     from shopfront.db import make_engine E   ModuleNotFoundError: No module named 'shopfront'
- `2026-11-09 15:01 UTC` session `8d986baa` · Command failure: `pytest` failed (judged from its output: the exit status was that of a pipe or a later step; setup/invocation error)
  > $ pytest tests/test_checkout.py 2&gt;&amp;1 | tail -20 ImportError while loading confte … /shopfront/tests/conftest.py'. tests/conftest.py:3: in &lt;module&gt;     from shopfront.db import make_engine E   ModuleNotFoundError: No module named 'shopfront'

</details>

<details>
<summary><code>rm</code> · score 16.3 · 1 session · 2k tokens (+29k cache reads)</summary>

1 friction event in the only session that touched it (1 declined tool call); low confidence because there is too little independent evidence so far.

**Recommendations**

- **State the boundary** A human declined the agent's action once in 1 session. State the boundary explicitly (what must not be touched or run, and what to do instead) in AGENTS.md, or encode it as a permission rule. Reasons given: "never delete existing migrations, add a new revision on top"

**Evidence**

- `2026-11-03 09:03 UTC` session `4132e18c` · Tool call declined: The user declined Bash on `rm` and said why
  > $ rm -rf migrations/versions &amp;&amp; alembic revision --autogenerate -m currency user said: never delete existing migrations, add a new revision on top

</details>

<details>
<summary><code>curl</code> · score 15.2 · 1 session · 2k tokens (+43k cache reads)</summary>

1 friction event in the only session that touched it (1 command failure); low confidence because there is too little independent evidence so far.

**Evidence**

- `2026-11-09 15:15 UTC` session `8d986baa` · Command failure: `curl` failed (exit 7; the service on port 443 was not reachable)
  > $ curl -s -H 'Authorization: Bearer \[REDACTED:token\]' https://staging.shopfront.example/api/health Exit code 7 curl: (7) Failed to connect to staging.shopfront.example port 443: Connection refused

</details>

<details>
<summary><code>python -m pytest</code> · score 15.2 · 1 session · 2k tokens (+29k cache reads)</summary>

1 friction event in the only session that touched it (1 command failure); low confidence because there is too little independent evidence so far.

**Evidence**

- `2026-11-12 11:02 UTC` session `fb4e20bf` · Command failure: `python -m pytest` failed (exit 4; setup/invocation error)
  > $ python -m pytest -q Exit code 4 ImportError while loading conftest '~/shopfront/tests/conftest.py'. tests/conftest.py:3: in &lt;module&gt;     from shopfront.db import make_engine E   ModuleNotFoundError: No module named 'shopfront'

</details>

<details>
<summary><code>src/shopfront</code> · score 29.5 · 2 sessions</summary>

5 friction events in all 2 sessions that touched it (5 search misses); medium confidence because it recurs across sessions.

**Recommendations**

- **Point agents to what they are searching for** Agents searched under src/shopfront/ and found nothing 5 times in 2 sessions. They looked for `RefundPolicy` (2x), `**/*policy*.py`, `DiscountPolicy`. If the concept exists under another name or elsewhere, add a pointer in AGENTS.md (or a comment/alias where agents look). If it does not exist, say so.

**Evidence**

- `2026-10-29 14:00 UTC` session `9f6ff626` · Search miss: Grep search in src/shopfront returned nothing
  > pattern: RefundPolicy
- `2026-10-29 14:00 UTC` session `9f6ff626` · Search miss: Glob search in src/shopfront returned nothing
  > pattern: src/shopfront/**/refund*.py
- `2026-11-09 15:00 UTC` session `8d986baa` · Search miss: Grep search in src/shopfront returned nothing
  > pattern: DiscountPolicy
- `2026-11-09 15:00 UTC` session `8d986baa` · Search miss: Grep search in src/shopfront returned nothing
  > pattern: RefundPolicy
- `2026-11-09 15:00 UTC` session `8d986baa` · Search miss: Glob search in src/shopfront returned nothing
  > pattern: **/*policy*.py

</details>

## Signals

| Signal | Count | Meaning |
|---|---:|---|
| `user-correction` User correction | 5 | A human prompt that follows agent work and is worded as a correction of it ("No, …", "I told you …", "revert that", "still failing", "you broke …"), corroborated by behaviour: the agent had changed files, and the human names one of them or the agent then changes one of them again. Wording alone, or two weaker cues together, is only a probable correction. |
| `tool-rejected` Tool call declined | 1 | The human declined a tool call the agent proposed. Declining a plan or a question is not counted. |
| `user-interrupt` User interrupt | 1 | The human interrupted the agent after it had made at least one tool call in the turn. The interrupt that accompanies a declined tool call is not counted again. |
| `edit-miss` Edit miss | 6 | An edit failed because the text to replace was not found in the file, or matched several places. |
| `edit-revert` Edit reverted | 1 | An edit exactly undid an earlier successful edit to the same file in the same session, or a write restored an earlier version of the file. Taking out lines that were only added and then run successfully (a debug print) is not counted. |
| `command-failure` Command failure | 9 | A shell command failed: it exited non-zero or, where the exit status belongs to a pipe or a later step, its own output says so. Setup and invocation errors (command not found, missing module, bad arguments, …) and environment failures (a service that is not running, missing credentials, an unset variable) count fully; ordinary failures, such as a test that fails, count at 0.3. A red run followed by an edit and a green run of the same job is dropped; one that passed only after a setup step, with no file edited, is kept in full. Read-only inspection commands (ls, grep, …) are ignored. |
| `edit-thrash` Edit thrash | 1 | One file received 6 or more successful edits within a single turn in which something also went wrong: an edit miss, a stale edit or a reverted edit on that file, or a failed command or retry loop in the turn. Not recorded next to a no-convergence event of the same turn that names the file. |
| `stale-edit` Stale edit | 1 | An edit or write was refused because the file had not been read first, or changed on disk after it was read. |
| `path-miss` Path miss | 1 | The agent tried to read or edit a path that does not exist. A read of a missing file that the agent then creates in the same session is not recorded. |
| `search-miss` Search miss | 6 | A Grep or Glob search returned nothing. A search that only confirms a name is free before the agent creates it is not recorded. |
| `read-loop` Read loop | 1 | The same range of a file was read 3 or more times in one session with no successful edit to it in between. |

<sub>Generated by agent-friction 0.1.0 at 2026-11-13T09:00:00Z.</sub>
