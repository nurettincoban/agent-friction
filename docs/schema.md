# Schemas

1. [Analysis result](#analysis-result) — what `analyze()` returns and
   `--format json` (`-f json`) prints.
2. [Comparison result](#comparison-result) — what `compare -f json` prints.
3. [Generic transcript format](#generic-transcript-format) — the JSONL input
   for transcripts from agents other than Claude Code.

## Analysis result

```python
from agent_friction.engine import analyze, AnalyzeOptions

result = analyze(AnalyzeOptions(repo=Path(".")))
```

The result is a plain `dict`, JSON-serializable and deterministic: the same
inputs and the same `now` give byte-identical JSON. `schema_version` is `1`;
fields may be added within a version, never removed or re-typed.

### `AnalyzeOptions`

`analyze` and `AnalyzeOptions` are the Python entry point the CLI is built on. They are
typed and covered by tests, but until 1.0 only the JSON output carries a stability
promise. Every option has a CLI flag: `transcripts` is `-t`, `since`/`until` are
`--since`/`--until`, `include_git=False` is `--no-git`, `include_excerpts=False` is
`--no-excerpts`, `max_evidence` is `--max-evidence`, `repo_aliases` is `--repo-alias`,
`rework_window_days` is `--rework-days`, `agent_commit_patterns` is `--agent-commit`
(added to the defaults), `bot_commit_patterns` is `--bot-author`, and
`allow_no_transcripts` is `--allow-empty`.

| Field | Default | Meaning |
| --- | --- | --- |
| `repo` | required | Repository root. |
| `transcripts` | `None` | Files or directories (searched recursively for `*.jsonl`). `None` auto-discovers Claude Code transcripts for the repo, its subdirectories, worktrees and parent directories (see methodology, Discovery). The format of each file is detected from its first lines. |
| `since`, `until` | `None` | Only **events** whose own timestamp lies inside this window: `since <= ts < until` (naive datetimes are UTC). `until` is exclusive, so a scan `until` a moment and a scan `since` the same moment never share an event. The filter is per event, not per session or file: a session that straddles a boundary contributes only its events inside it; an event without a timestamp inherits the previous event's. A session in which *no* event has a timestamp is left out as soon as either bound is set, and counted in `totals.untimed_sessions_excluded`. Events of the same session *before* `since` are still read as context (which files the agent had edited when a correction arrives, which run was red before an edit), and so are its events at or *after* `until` (whether a red run was then fixed, recovered, only waited on, or put right by a setup step), but nothing that happened outside the window is counted, exposed or listed. A scan `until` a moment plus a scan `since` it therefore add up to the full scan for what one session decides; verdicts that need several sessions (a flaky test, a wrong runner, a standing red test: 3 sessions) are reached within each window on its own. Git commits are filtered by author date. |
| `include_git` | `True` | Add `human-rework` from `git log`. Silently unavailable outside a git repo. |
| `include_excerpts` | `True` | `False` removes everything verbatim: excerpts become `null` and recommendations stop quoting prompts, search patterns, error lines and reasons. Repo paths remain, but a path the agent only *guessed* is not a repo path: from the first component that neither exists in the repository now nor was ever read, edited or written successfully in the transcripts, each component is shown as `<path:6 hex digits>` (`src/<path:1f0c2a>/<path:9b7e44>`; the same name always gives the same placeholder). The directory in a command key (`npm test (web/)`) is kept: the command ran there, so it existed; command keys keep only publicly known words, and project-specific names in them become hash placeholders such as `make <target:37bd73>` (methodology, Attribution). |
| `max_evidence` | `5` | Evidence items per hotspot. |
| `max_hotspots` | `None` | Maximum entries in each of `hotspots`, `commands`, `directories`; `None` lists every one. Nothing else depends on it: totals, the tree, `exposure` and `unattributed` are never truncated, and scores do not change with it. |
| `now` | `None` | Fixed `generated_at`, for reproducible output. |
| `excerpt_chars` | `240` | Maximum excerpt length. |
| `repo_aliases` | `()` | Other absolute paths that are this repo, e.g. where it lived on the machine that recorded the transcripts. Windows paths (with a drive letter) are compared case-insensitively: `SRC\App\util.py` and `src\app\util.py` are one file, shown under the spelling the working tree has or, where the repository is not on this machine, the first spelling met. And when the repository or the session's working directory is such a path, the spellings Unix-style shells on Windows use for a drive (`/c/Users/...` in Git Bash, `/mnt/c/...` in WSL, `/cygdrive/c/...`) are read as that drive. |
| `rework_window_days` | `14` | Window for `human-rework`. |
| `agent_commit_patterns` | `None` | Regexes (case-insensitive, multiline) matched against `author: Name <email>\n<commit message>`; replaces the defaults. |
| `bot_commit_patterns` | `()` | Extra regexes, matched the same way against `author: Name <email>`, for automation whose commits are never human rework (added to `gitsignals.DEFAULT_BOT_PATTERNS`: `[bot]` authors, dependabot, renovate, pre-commit-ci, github-actions, ...). |
| `git_max_commits` | `5000` | Newest commits read from the current branch. |
| `allow_no_transcripts` | `False` | `True`: finding no transcript is not an error. If git history is readable (and `include_git` is on) it is analysed alone (`human-rework` only); if there is none either (not a repository, no commits yet, `include_git=False`), the result is empty but valid: `totals.sessions` 0, empty `hotspots`/`commands`/`directories`/`unattributed`, `settings` as given, `sources` holding at most the git entry with its `note`. Still raised (`BadTranscriptError`, a `NoTranscriptsError`): a transcript path that does not exist, or a file that is not a transcript. |

`analyze` raises `agent_friction.engine.NoTranscriptsError` (a subclass of
`agent_friction.errors.AgentFrictionError`) when no transcript file is found.
`agent_friction.discovery.discover_transcripts(repo)` returns the files that
auto-discovery would use.

`agent_friction.engine.list_transcripts(options) -> list[Path]` returns
exactly the transcript files `analyze(options)` would read (explicit
`transcripts` expanded, or auto-discovery), and raises `NoTranscriptsError`
in the same cases: nothing found; a given path that does not exist; a given
*file* in which none of the first 200 lines is a JSON object.

`agent_friction.engine.inspect_transcripts(options) -> list[tuple[Path, int,
int]]` parses the same files and returns `(file, events, skipped_lines)` for
each: `events` is what the parser understood of the file before any filtering
by repository or time window, so `0` marks an empty, binary or foreign file.

### Top level

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | int | `1`. |
| `tool` | object | `{"name": "agent-friction", "version": str}`. |
| `generated_at` | str | ISO-8601 UTC (`...Z`). |
| `repo` | object | `root` (absolute; only the current user's own home directory is shown as `~`) and `name` (the directory's name; for a scan from a linked git worktree, the name of the main worktree, so that every scan of one repository names it alike). |
| `settings` | object | What kind of scan this is: `excerpts` (bool, `include_excerpts`), `git` (bool: git history was read and used), `key_mode` (`"plain"`, or `"pseudonymized"` when command keys carry hash placeholders, i.e. without excerpts). Reports whose `settings` differ should not be compared: their command keys or evidence base differ. `inputs` (only when given): the `transcripts` and `repo_alias` paths the scan was run with, home as `~`, so that `scan --since this.json` reads the same; with `--no-excerpts`, `true` in place of the paths. *Addition to the base contract.* |
| `window` | object | See below. |
| `sources` | list | One entry per input, see below. |
| `totals` | object | See below. |
| `signals` | list | The full catalog with counts, including zeros. |
| `hotspots` | list | File hotspots, sorted by score (desc), events (desc), path. |
| `commands` | list | Command hotspots, same shape, `kind: "command"`, `path` is the normalized command ([forms](#forms-of-a-command-key)). |
| `directories` | list | Directories that events were attributed to directly (searches scoped to a directory), same shape, `kind: "dir"`, `path` without trailing slash, `"."` for the repo root. *Addition to the base contract.* |
| `recommendations` | list | Advice about the repository as a whole; may be empty. Each item: `id` (`note-the-background-rate`), `title`, `detail` (Markdown, as on hotspots), `signals` (one signal id: `edit-miss` or `stale-edit`), `documented_in` (always `[]`), and the numbers the text is built from: `rate` (float, `hit_visits / visits`), `visits` (int: sessions x files touched), `hit_visits` (int: visits with the signal), `events` (int), `files` (int: files with the signal), `sessions` (int), `above` (list of repo-relative paths clearly above the rate, most significant first; these have their own hotspot advice). See methodology, "The repository's base rate". A second kind, `id` `say-how-to-verify` (agents said the work was done with nothing run since the last change, in 2 or more sessions), carries `title`, `detail`, `signals` (`["user-correction"]`: corrections that followed a "done"), `events`, `sessions`, `rank: "first"` (reports list it first under "What to fix first") and, unless `--no-excerpts`, `agents_md` (the line to paste; it also leads `paste.agents_md`). Items without `rank` are the background-rate kind. *Addition within schema version 1.* |
| `tree` | object | Directory roll-up of all file and directory events. |
| `tool_failures` | list | One item per tool with `tool-failure` events, most events first: `tool` (the tool's name; with `--no-excerpts` a placeholder such as `<tool:1a2b3c>` unless it is one of the harness's built-in tools), `events` (int), `sessions` (int, distinct session ids). Empty when no tool failed twice. The events themselves are in `unattributed`. *Addition within schema version 1.* |
| `unattributed` | list | Evidence for the events counted in `totals.unattributed_events`: events that are in `friction_events` and the lost time but in no hotspot (an interrupt with no tool call to pin it on, a declined tool without a path, a correction with no file in reach, a recurring `tool-failure`). Items have the [`evidence[]`](#evidence) shape; at most 20 (`engine.MAX_UNATTRIBUTED_EVIDENCE`), chosen like a hotspot's evidence and listed chronologically, so the list can be shorter than the count. Empty when every event has a target. *Addition to the base contract.* |
| `exposure` | object | How many sessions touched each target, friction or not. See below. *Addition to the base contract.* |
| `paste` | object | The fixes the advice names, as text to paste (methodology, "Ready to paste"): `agents_md` (list of `{line, target, rule}`: a line for AGENTS.md or CLAUDE.md, the hotspot's path or command key, and the recommendation id) and `deny` (list of `{rule, target, would_refuse, sessions, refused_targets, other_agent_sessions}`: a Claude Code `permissions.deny` rule, and what replaying it over these sessions shows: calls it would have refused, in how many Claude Code sessions, on which files or commands (`[{target, calls}]`), and sessions of other agents that did the same, which the rule does not govern). Strongest item first; both may be empty. *Addition within schema version 1.* |
| `conversation` | list | Only with excerpts (absent with `--no-excerpts`). What the humans said, one item per main session (subagent streams are left out) in time order: `session_id`, `source` (as in evidence), `started` (ISO-8601 UTC), `opening` (the first message, if it came before any tool call; redacted, at most 280 characters, else `""`), `tool_calls` (int), and `turns`: every later human message, every reason typed into a declined call, and every interruption, in order, each `{kind, line, timestamp, text, after}` where `kind` is `"message"`, `"declined"` or `"interrupt"`, `text` is redacted and at most 400 characters, and `after` lists the agent's last tool calls before it (at most 3, oldest first, as `"<tool> <command or repo-relative path> → <ok / exit N / declined by the human / …>"`). `after_done_claim: true` marks a message that came right after the agent said the work was done or passing, `after_question: true` one that answered the agent's question. Nothing here is classified: it lists what was said, whether or not a detector counted it. At most 400 turns in all, shared out over the sessions; refusals and interruptions, then the latest messages, are kept when cut (`cut`: on a session that lost turns, how many). The HTML report does not embed this list. *Addition within schema version 1.* |
| `agent_tool` | list | Calls the agent tool refused by a rule of its own (Claude Code's built-in `Blocked: sleep ...`, its auto-mode classifier, a built-in safety check), one item per command, most events first: `command` (normalized key, or `null`), `events` (int), `sessions` (int), `est_minutes_lost` (float), `tokens_lost` (as on hotspots), `recommendations` (as on hotspots: the `allow-or-document-the-boundary` advice with `origin: "agent-tool"`, which quotes what the refusal says to do instead; empty under 2 events), `evidence` (the [`evidence[]`](#evidence) shape). Such a rule is the same in every repository, so these events are in no hotspot, score, signal count, total other than `agent_tool_events` / `agent_tool_minutes`, or comparison. *Addition within schema version 1.* |

### `window`

| Field | Meaning |
| --- | --- |
| `start` | `since` if given, else the first event's timestamp; `null` if there are no events. |
| `end` | `until` if given, else the last event's timestamp. |
| `since`, `until` | The options as given (`null` if unset). |
| `first_event`, `last_event` | Earliest and latest timestamp actually analysed. |

### `sources[]`

| Field | Meaning |
| --- | --- |
| `kind` | `"claude-code"`, `"generic"`, `"git"`, or `"unreadable"` for a transcript file that could not be read (see `error`). |
| `path` | `claude-code:<repo name>` for Claude Code transcripts (the project directory encodes an absolute path and is never shown), the file for generic transcripts (home as `~`; only `generic:<file name>` with `--no-excerpts`), or the repo root for git. |
| `sessions` | Distinct sessions with activity in the repo (for git: agent commits in the window). |
| `skipped_lines` | Lines that were not valid JSON objects or lacked required structure. |
| `skipped_events` | Events on which a detector raised an unexpected error. They are skipped; anything above 0 is a bug worth reporting. |
| `ignored_lines` | Valid lines of a type that is not analysed (attachments other than a queued message, summaries, ...). |
| `duplicate_lines` | Lines that an earlier file had already contributed (the same line uuid, or for generic files the same session, timestamp, kind and payload) and that were therefore not read again: a copied or re-exported log. Not for git. *Addition within schema version 1.* |
| `files` | Transcript files read (not for git). |
| `sessions_outside_repo` | Sessions dropped because they never touched this repo (not for git). |
| `available`, `note` | git only: whether history could be read, and why not. |
| `rework_set_aside` | git only, when history was read: `human-rework` events not counted because the file has a name only tools write (a lockfile, `*_pb2.py`, `*.min.js`): a tool being re-run. 0 when none. *Addition within schema version 1.* |
| `error` | `kind: "unreadable"` only: why the file could not be read, in fixed words: `"permission denied"`, `"file not found"`, `"is a directory"` or `"could not be read"`. One entry per file; `path` is the file name alone (its directory may name a user or a project), `files` is 1 and every count is 0. Nothing from such a file is in the result. *Addition to the base contract.* |

### `totals`

| Field | Meaning |
| --- | --- |
| `sessions` | Distinct transcript sessions analysed (subagents belong to their parent; git commits are not counted). |
| `episodes` | Episodes of work in those sessions: a session id counts once for every time it was picked up again after 2 hours or more of silence (methodology, Episodes). Equal to `sessions` when no session was. *Addition to the base contract.* |
| `tool_calls` | Tool calls in those sessions. |
| `tool_calls_in_repo` | Those of `tool_calls` that acted inside this repository: a file tool on a path in it, a shell command whose judged step runs in it, any other tool called from a working directory in it. Equal to `tool_calls` unless a session was started in a parent directory and also worked on neighbouring projects. This is the number to put next to the friction counts. Reported ends of background commands are in neither count. *Addition to the base contract.* |
| `friction_events` | All detected events, equal to the sum of `signals[].count`. |
| `untimed_sessions_excluded` | Sessions of this repository in which no event has a timestamp, left out because `since` or `until` was given: they cannot be placed in a window, and counting them in every window would count them twice in a before/after pair. Always present; 0 when no bound is set (untimed sessions are then analysed like any other) or when there are none. They are not in `sessions`, `sessions_outside_repo` or any other count. *Addition within schema version 1.* |
| `sessions_outside_repo` | Sessions that were read and set aside because nothing in them touched this repository: the sum of `sources[].sessions_outside_repo`. Sessions in directories that discovery never reads (a removed worktree beside the repository) are not in it. *Addition within schema version 1.* |
| `strong_events` | Those of `friction_events` that are friction on their own. Not counted: evidence that is routine by itself and only becomes a lead when it piles up (`scoring.is_weak`): ordinary command failures (a red test, a rejected push), mistyped commands, edit misses and stale edits on a file that shows no more of them than the repository's base rate, search misses, probable corrections, read loops, edit thrash, routine probes for optional files, a `no-convergence` stretch whose end was not seen, a first write refused by the read-first rule. Ordinary failures that the engine lifted out of that class (a standing red test, a command that stays red session after session, a push rejected in 3+ sessions) count. `friction_events - strong_events` is how much of the headline is routine. *Addition within schema version 1.* |
| `est_minutes_lost` | Union of all claimed intervals, in minutes (1 decimal). |
| `tokens_lost` | The model's token usage in the responses inside the stretches behind `est_minutes_lost` (see methodology, "Measured tokens"), as `{input, output, cache_write, cache_read, responses, sessions}`: uncached input, output, input written to the prompt cache, input read from it, how many responses, and the sessions they came from. Counted once even where hotspots overlap. `null` when no transcript in the scan records usage (the generic format, or Claude Code lines without `message.usage`). *Addition within schema version 1.* |
| `tokens_total` | The same tally over every response in the scanned sessions, in the window, including work those sessions did outside this repository: what `tokens_lost` is a part of. `null` like `tokens_lost`. *Addition within schema version 1.* |
| `dropped_red_runs` | Failed commands that were seen and deliberately **not** reported as friction: red runs of the development loop (red, edit, green), commands the agent was only waiting on (failed, then passed untouched), and red runs that went green after a one-off command. They are in no hotspot, signal count or `friction_events`; the number says how much was looked at and set aside. Mistyped commands are not in it: they stay events, as weak evidence. *Addition to the base contract.* |
| `dropped_minutes` | What those runs took, from call to result, in minutes (1 decimal). A sum of run times, not lost time: it is not part of `est_minutes_lost`. *Addition to the base contract.* |
| `corrections` | `user-correction` events: clear wording **and** corroborated by what the human named or the agent did next. A lower bound. |
| `human_messages` | Messages humans typed, opening requests included; subagent transcripts have none. With 0, `corrections: 0` says nothing. *Addition within schema version 1.* |
| `probable_corrections` | `probable-correction` events (wording only, or two weak cues): a separate, weak signal. Listed as evidence, never quoted, never the basis of a recommendation. |
| `files_affected` | File hotspots before `max_hotspots` truncation. |
| `commands_affected`, `directories_affected` | Likewise. |
| `third_party_events` | Events set aside because everything they were about lies in third-party or build directories (`node_modules/`, `.venv/`, `vendor/`, git-ignored directories, ...; methodology, Attribution). They are in no hotspot, signal count or `friction_events`. *Addition to the base contract.* |
| `unattributed_events` | Events that could not be tied to a path or command. Their evidence is the top-level `unattributed` list. |
| `agent_tool_events`, `agent_tool_minutes` | Calls the agent tool refused by its own rules, and the agent time they took: listed under the top-level `agent_tool`, and in no other count. *Additions within schema version 1.* |
| `tool_failures` | `tool-failure` events: errors returned by tools that are neither file tools, search nor the shell (MCP tools, web fetches, sub-agents), for tools that failed 2+ times in the scan. They are part of `friction_events` and `unattributed_events`, never of `strong_events`; the top-level `tool_failures` list breaks the count down by tool. *Addition within schema version 1.* |
| `events_outside_repo` | Calls that were declined, denied or failed while acting outside the repository (`cd ../other && make`, a script under `/tmp`, a file elsewhere). They are in no event, signal count or `friction_events`; the number is there so that the headline can be checked against the transcripts (methodology, "Calls that acted outside the repository"). *Addition within schema version 1.* |
| `events_elsewhere_in_repo` | Those of `events_outside_repo` that acted elsewhere in the same git repository, when the scanned directory is a part of one (a sibling package of a monorepo, its root). 0 when the scanned directory is the repository root or git is unavailable. *Addition within schema version 1.* |
| `own_runs_excluded` | Runs of `/agent-friction:*` (or its skill) in these sessions. What ran under them, up to the next message that asks for something else, is in no count, session or token total; a session that did nothing else is no session. *Addition within schema version 1.* |

### `cost_shape`

How the whole scanned sessions spent their tokens (methodology, "Cost shape"): not friction,
and in no score. `null` when no transcript records usage. *Addition within schema version 1.*

| Field | Meaning |
| --- | --- |
| `transcripts` | Transcripts with usage; a subagent's is counted apart from its parent's. |
| `responses`, `median_responses` | Model responses in all of them, and the median per transcript. |
| `median_first_context` | Median tokens given to a transcript's first response; `null` when a time window cut off every beginning. |
| `peak_context` | The largest context of any response. |
| `fresh`, `cache_read` | Uncached input, output and cache writes added up; cache reads. |
| `long` | `{over_responses, transcripts, cache_read}`: transcripts with more than `over_responses` responses, and their cache reads. |
| `groups[]` | The same fields (without `long`) per `label`: `main session`, a subagent's type, `<first word> (<type>)`, `subagent`, or `other`. Most cache reads first. |

### `exposure`

```json
{
  "file": {"src/app.py": 7, "src/util.py": 2},
  "command": {"make test": 6, "pytest": 4},
  "dir": {"src": 3}
}
```

For every target the agent touched in the window, the number of distinct
sessions that touched it (methodology, [Exposure](methodology.md#exposure)),
whether or not any friction was recorded there. Keys within each object are
sorted. The list is not truncated by `max_hotspots`. Every hotspot's
`exposure_sessions` equals the entry for its `path` here. `file` keys are
repo-relative paths; `command` keys are normalized command keys (the same
strings as `commands[].path`, and the only thing derived from command lines
that is present with `--no-excerpts`); `dir` keys are directories
that were the scope of a search. Agent commits from git do not add exposure
(only a commit with rework outside every analysed session counts, for the
file it reworked).

Use it to compare two reports: a hotspot that is missing from the later one
was fixed only if its target still has exposure there.

### `signals[]`

`id`, `title`, `description`, `count`, plus `severity` (score weight), `why`
(why it indicates friction) and `attribution` (how it is tied to a path).

### Hotspot (`hotspots[]`, `commands[]`, `directories[]`)

| Field | Type | Meaning |
| --- | --- | --- |
| `path` | str | Repo-relative POSIX path, or the normalized command. |
| `kind` | str | `"file"`, `"command"` or `"dir"`. |
| `score` | float | 0-100, one decimal. See methodology. |
| `sessions` | int | Distinct sessions with an event here, including `agent_commits`. |
| `agent_commits` | int | How many of `sessions` are agent commits from git whose rework no analysed transcript session accounts for (0 without git). `sessions - agent_commits` is the number of transcript sessions. |
| `exposure_sessions` | int | Distinct sessions in which the agent touched this target at all, plus `agent_commits`; never less than `sessions`. |
| `friction_rate` | float | `sessions / exposure_sessions`, two decimals, 0-1. |
| `episodes`, `exposure_episodes` | int | The same two counts over episodes of work instead of session ids (plus `agent_commits`). These, not the session counts, are what `score_detail.recurrence`, `score_detail.consistency` and `confidence` are computed from; they equal `sessions` / `exposure_sessions` unless a long-lived session id was picked up again after a break. *Addition to the base contract.* |
| `events` | int | Friction events attributed here. |
| `family` | object or null | Commands only (absent on files and directories). `null` unless the same command is also listed under another directory (`pytest`, `pytest (src/)`, `pytest (tests/)`); then every one of those rows carries the same object: `command` (the key without a directory), `members` (the `path` of each row, sorted, including rows cut off by `max_hotspots`), `events` and `sessions` (distinct events and distinct sessions over all members). No score, confidence or recommendation is computed for a family. *Addition within schema version 1.* |
| `est_minutes_lost` | float | Union of these events' intervals. |
| `tokens_lost` | object or null | The model's usage in the responses inside those intervals, shaped like `totals.tokens_lost`; `null` when the scan has no usage or none of these intervals lies in a session that records it. Which intervals belong to this target is agent-friction's assignment; the counts in them are the transcripts'. Rows can overlap, like their minutes. *Addition within schema version 1.* |
| `signals` | object | `{signal_id: count}`, most frequent first. |
| `guardrail_hits` | int | How many of the `permission-denied` events here are guardrail hits: a hook or a `permissions.deny` rule of the settings refused the call and the agent never got the refused thing to run afterwards in that session. They are weak evidence (see methodology, "Guardrails that hold"); a row whose events are all guardrail hits is a guardrail doing its job. 0 on rows without any. *Addition within schema version 1.* |
| `confidence` | str | `"low"`, `"medium"` or `"high"`. |
| `why` | str | One sentence: counts, friction sessions out of exposure sessions, top signals, reason for the confidence. |
| `signatures` | list | Only with excerpts, and only when there are any: up to 3 error lines that recur in the output of this target's tool-output events, `{text, events, sessions}` (the line as first printed, redacted, at most 200 characters; in how many events and sessions it appears), plus `variants` (up to 2 other spellings of the same line, where numbers or times differ between events) when there are any. Next to it, `output_events` (int): how many distinct events of this target have tool output, what "The tool said … (N of M events)" counts against. See methodology, "Error signatures". *Addition within schema version 1.* |
| `recommendations` | list | Strongest evidence first: advice marked thin comes after the rest. `{id, title, detail, signals, events, documented_in}` plus `evidence: "thin"` when it rests on fewer than 5 events and does not rest on tool failures of this target in 3+ sessions (methodology, "Thin evidence"; reports leave it out of "What to fix first") and `origin: "agent-tool"` when what it is about is a rule of the agent tool itself, not of the repository. *`events`, `evidence` and `origin` are additions within schema version 1.* Then `documented_as` when `documented_in` is not empty: `"instruction"` (an instruction file tells agents what the rule would have proposed: the command in command context, the file next to an instruction word; `title` and `detail` are then in their "already documented" form) `"mention"` (the words are there, nothing more is known; the normal text with a note to check the cited line), or `"conflict"` (`use-the-working-command` only: an instruction file tells agents to run the command that failed, or rules out the one they fell back to; `title` and `detail` say to make the documented command work or to change that line, and there is no `replacement`). *`documented_as` is an addition within schema version 1; so is its value `"conflict"`.* `signals` lists the signal ids the rule is based on. `documented_in` is a list of `{"file": "AGENTS.md", "line": 12}` (repo-relative path, 1-based line; for a scanned directory inside a git repository also files above it, as `../../AGENTS.md`; at most 3; empty when nothing was found): places where the repository's instruction files already name what the recommendation is about (methodology, "What the repository already says"). The lines themselves are never quoted. *Addition to the base contract.* Two rules also name what they propose as data: a `use-the-working-command` recommendation that proposes another command has `replacement` (that command's normalized key, the same string as its key in `exposure.command`; absent when the advice is another program name or a variable in front of the same command), and `document-the-setup-step` has `setup` (the key of the setup command; several steps are joined with ` && `). Both are subject to `--no-excerpts` pseudonymization like any command key. Advice that names its fix as text also has `agents_md` (the line to paste into AGENTS.md or CLAUDE.md) and, for some, `deny` (a Claude Code `permissions.deny` rule); `edit-the-source-not-the-output` adds the `source` and `regenerate` its file's header names. *Additions within schema version 1.* May be empty. `title` and `detail` are Markdown: commands and quoted search patterns are inline code spans, fenced with more backticks than the value contains (a pattern ``a`b`` is written ```` ``a`b`` ````), so they stay valid whatever the transcript held. |
| `evidence` | list | Up to `max_evidence` items, chronological. |
| `score_detail` | object | The score's factors, each 0-1: `severity`, `recurrence`, `consistency` (`score` is 100 x their product, up to rounding); `mean_session_points`; `intensity` (sum of session points); `capped` (true when all evidence is weak and the score was limited to 19); `ordinary_limited` (true when ordinary command failures in episodes without other evidence were kept from lifting the score past 19; `score` is then lower than the product); and `sessions`: one entry per episode of work with `session_id`, `episode` (the session id for a session's first episode, `<session id>#<n>` for its n-th), `weighted_events`, `points`. |
| `file` | object | File hotspots only: `exists`, `lines` (`null` if missing or over 5 MB), `generated`, and for a file that is gone, from git: `removed_at` (ISO 8601 date of the commit that deleted or renamed it, else `null`) and `renamed_to` (the repo-relative path it was renamed to in that commit, else `null`). Both are `null` when the file exists, when git is not used, and when git never tracked the path; `exists: false` with `removed_at: null` therefore means "not there, reason unknown". *`removed_at` and `renamed_to` are additions within schema version 1.* For a file with a generated-file header that names them: `source` (the repo-relative file it is generated from, if that file exists) and `regenerate` (the command that regenerates it); absent otherwise. *Additions within schema version 1.* |

### `evidence[]`

| Field | Meaning |
| --- | --- |
| `signal` | Signal id. |
| `session_id` | Transcript session, or `git:<sha>` of the agent commit when no analysed session made it. |
| `timestamp` | ISO-8601 UTC; `null` only for generic events without `ts`. |
| `trailing` | `true` on a `command-failure` that is the last thing that happened in its session (no later tool call, no later human message): the session was still running or was abandoned, and nothing shows whether the failure was resolved. It counts like any other event. The key is absent otherwise. *Addition within schema version 1.* |
| `summary` | What happened, built from structure only: tool name (without excerpts, a name that is not a built-in tool of a known agent is shown as `<tool:hash>`, an MCP tool as `mcp__<server:hash>__<tool:hash>`), repo-relative path, normalized command name, counts, commit hashes. Never contains prompts, search patterns, command arguments or output. |
| `excerpt` | Redacted, truncated transcript text (error output, the command, the human's words, the search pattern), or `null`. Always `null` with `--no-excerpts`, and always `null` for `probable-correction` (a guess never quotes the human). May contain newlines. |
| `source` | Where to look the event up: `claude-code:<repo name>/<session file>.jsonl` (never the project directory), a generic transcript file as it was passed (home as `~`; a file that could only be named by an absolute path is named relative to the working directory or to the `--transcripts` directory it was found in, `logs/nightly/run.jsonl`, or else by its file name), or `"git"`. `null` for transcript evidence with `--no-excerpts`. |
| `line` | 1-based line number in `source` (int); `null` when `source` is `null` (`--no-excerpts`: no transcript is named, so there is no line of one). For git evidence, the short hash of the human commit (str, 8 hex digits), so that `git:<line>` is something `git show` accepts. |
| `est_seconds_lost` | float. Seconds of agent time this event alone claims (the length of its interval, one decimal); `0.0` if it claims none. A hotspot's `est_minutes_lost` is the union of its events' intervals, so it equals the sum of these only when they do not overlap. *Addition within schema version 1.* |

### `tree`

Recursive nodes: `name`, `path` (`""` for the root), `kind` (`"dir"` or
`"file"`), `score`, `events`, `sessions`, `exposure_sessions`,
`friction_rate`, `est_minutes_lost`, `children` (sorted by score desc, then
path; empty for files). A directory's numbers cover every event beneath it,
each counted once; its `exposure_sessions` counts every session that touched
anything beneath it. Commands are not in the tree.

### Forms of a command key

A key is the program and the words that say what it does, without arguments:
`pytest`, `npm test`, `make check`, `git push`. A command run through a
launcher keeps the launcher in front of its own key: `uv run pytest`, `uv
run python scripts/seed.py`, `bundle exec rails test`, `npx tsx
scripts/a.ts`, `poetry run python manage.py test` (methodology, Attribution).
Three additions:

| Form | Meaning |
| --- | --- |
| `python <inline>` | Code given on the command line: `python -c '...'`, `node -e '...'`, `ruby -e`, `perl -e`, `bun -e`, `php -r`. The interpreter's name is kept (`node <inline>`). |
| `python <stdin>` | An interpreter told to read its script from standard input (`-`): `python3 - <<'EOF' ... EOF`, `echo ... \| python -`, `node - < x.js` (`node <stdin>`). |
| `npm test (web/)` | A tool that works on the directory it is run in, run in a subdirectory of the repo: the repo-relative directory follows in parentheses, with a trailing slash. The suffix combines with the other two forms: `python <stdin> (web/)`, `python <inline> (tools/gen/)`. No suffix means the repo root. |

Without excerpts (`key_mode: "pseudonymized"`), project-specific words of a
key become hash placeholders (`make <target:37bd73>`); `<inline>` and
`<stdin>` are kept as they are. The directory suffix is a repo path and is
treated like one: it is shown if the directory exists now or a file under it
was successfully read or written in the transcripts, and from the first
component of which neither is true it becomes `<path:hash>` (`make build
(<path:bcc85c>/)`). A command that was only *pointed at* a directory (`make
-C`, `npm --prefix`, `cd X;`, `pushd X &&`) proves nothing about it, least of
all when it failed. The same holds wherever such a key appears: `path`,
`exposure.command`, summaries, recommendation titles, `replacement` and
`setup`.
Tool names in summaries are treated the same way: built-in tools (`Read`,
`Edit`, `Bash`, `Grep`, `WebFetch`, `Task`, ... and the generic format's
operation words) keep their names, any other name becomes `<tool:hash>`, and
an MCP tool `mcp__<server>__<tool>` becomes `mcp__<server:hash>__<tool:hash>`.

## Comparison result

`agent-friction compare before.json after.json -f json` prints one object:

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | int | `1`, versioned like the analysis result. |
| `tool` | object | `name` and `version` of the tool that compared. |
| `before`, `after` | object | Each scan's `repo`, `window` and `sessions`. |
| `low_sample` | bool | Either side has fewer sessions than `--min-sessions`; the regression gate is then not applied. |
| `changes` | array | One entry per file, directory or command found in either scan, ordered by status, then by score. |

Each `changes[]` entry:

| Field | Type | Meaning |
| --- | --- | --- |
| `kind`, `path` | string | As in the analysis result. |
| `status` | string | `regressed`, `new`, `improved`, `resolved` (touched afterwards, no friction), `replaced` (not run afterwards, but the command the "before" scan recommended ran instead and failed less), `enforced` (what is left afterwards is a hook or deny rule refusing the call while the agent went another way, and the friction before was something else), `inactive` (not touched afterwards: no evidence either way), `too-little-data`, or `unchanged`. |
| `before_events`, `after_events` | int | Friction events on each side. |
| `before_exposure_sessions`, `after_exposure_sessions` | int | Sessions that touched the target on each side. |
| `before_events_per_10_sessions`, `after_events_per_10_sessions` | number or null | The rates the verdict is based on; `null` when nothing touched it. |
| `before_score`, `after_score` | number | Scores, for reference; verdicts follow the rates. |
| `replaced_by` | string or null | With `replaced`: the command agents ran instead. With `improved`: the old command still fails where it is typed, but agents now run this advised one in more sessions, and the friction per session of the whole scan fell. |
| `renamed_to` | string or null | With `inactive`: the same tool under another launcher (`python -m pytest` for `pytest`), which failed in the "after" scan. *Addition within schema version 1.* |
| `replacement_sessions`, `replacement_events` | int | With `replaced_by`: sessions that ran it afterwards, and its friction events there. |
| `guardrail_hits` | int | Events in the "after" scan that were a guardrail holding (see `guardrail_hits` on hotspots). |

## Generic transcript format

To analyse sessions from another agent (Codex, Cursor, Aider, your own
harness), convert its logs to this format: UTF-8 JSONL, one event per line, in
chronological order. A byte-order mark is accepted, and so are UTF-16 and
UTF-32 (with a mark, or recognisable by their first bytes), because that is
what PowerShell's `>` and `Out-File` write; the same holds for Claude Code
files. Anything else is read as UTF-8 with undecodable bytes replaced. Pass the file with `--transcripts FILE` on the command
line or `transcripts=[...]` in `AnalyzeOptions`; it is recognised by the
presence of `session` and a string `kind`. One file may hold several
sessions. There is no dedicated adapter for other agents yet.

Common fields:

| Field | Required | Meaning |
| --- | --- | --- |
| `session` | yes | Session id (string or number). |
| `kind` | yes | `"tool_call"`, `"tool_result"`, `"user_message"`, `"interrupt"` or (optional) `"assistant_message"`. Other kinds are ignored. |
| `ts` | no | ISO-8601 timestamp, or an epoch number (as a number or a string of digits): seconds, or milliseconds, microseconds or nanoseconds, told apart by size (above 1e11, 1e14, 1e17). Without it no time is estimated. A value that cannot be parsed, that lies before the year 2000 (a zeroed clock, a counter) or more than a year ahead of today (a unit mix-up) is treated as missing. The same holds for Claude Code's `timestamp`. |
| `cwd` | no | Working directory; relative paths resolve against it. Unknown means the repo root. |
| `subagent` | no | `true` for events of a sub-agent: its `user_message`s are not treated as human. |

`tool_call`:

| Field | Meaning |
| --- | --- |
| `id` | Required. Pairs the call with its result. |
| `op` | `"read"`, `"edit"`, `"write"`, `"shell"`, `"search"` or `"other"`. |
| `tool` | Free-form tool name for display (use `"Glob"` for file-name searches so the pattern's directory prefix is used as scope). |
| `path` | File for read/edit/write; search scope for search. |
| `command` | Shell command line (`shell`). |
| `pattern` | Search pattern (`search`). |
| `old`, `new` | Replaced and replacement text (`edit`), used to detect reverts. |
| `content` | Full content (`write`), used to detect reverts. |
| `range` | Any string identifying the part of the file read; equal values mean "same range". |
| `background` | `true` on a `shell` call that only *launches* the command (it keeps running while the agent goes on). Its own `tool_result` (same `id`), if there is one, is then just the acknowledgement of the launch: neither a success nor a failure. Say how the command ended with a later `tool_result` that has `of` instead of `id` (below). |

`tool_result`:

| Field | Meaning |
| --- | --- |
| `id` | Required (unless `of` is given). The call's id. |
| `of` | Instead of `id`: the `id` of a `background` shell call whose command has now **ended**. `exit_code`, `ok` and `output` then describe that end, and it is judged exactly like a foreground run of the command at this point of the transcript. Optional `status`: `"killed"`, `"stopped"`, `"cancelled"` or `"running"` mean there is no outcome to judge (the line is ignored). Only the first outcome of a launch counts; an `of` that names no background call is ignored. |
| `ok` | `false` marks a failure. If omitted, the call failed when `error` is set or `exit_code` is non-zero. |
| `exit_code` | Shell exit status: an integer, or an integer written as a string (`"1"` is read as 1). Anything else is ignored. |
| `error` | Optional class: `edit_not_found`, `edit_ambiguous`, `not_read`, `stale`, `missing`, `rejected` (a human declined), `denied` (permission settings or a hook refused; `reason` may be `"hook"`), `interrupted`, `exit`, `not_run` (the harness never started the call: ignored), `too_large` (a read refused for size), `error`. If omitted on a failure it is inferred from `output` using Claude Code's error wording. |
| `output` | Tool output or error text (used for excerpts and to classify command failures). |
| `matches` | Number of search results; `0` marks a search miss (alternatively `"empty": true`). |
| `reason` | What the human said when declining (`error: "rejected"`). |
| `prompted` | Optional boolean: `true` if a person had to approve the call before it ran (the time from call to result then includes theirs and is not counted as lost), `false` if it ran at once. Omitted: unknown, and call to result counts up to a bound (methodology, "Estimated time lost"). |

`user_message` needs `text`. `interrupt` needs nothing else.

A line that an earlier file of the same scan already contained (the same
JSON object: session, `ts`, kind and payload) is read once, so a copied or
re-exported log does not double its events. Identical lines within one file
are kept.

`assistant_message` (optional) carries the agent's prose in `text`. Nothing
of it is stored or emitted. It is used for two things: its `ts` marks that
the agent was active (a failed call is then timed up to the agent's next
message instead of only its own duration), and if the agent's last message
before a `user_message` ends by offering something or asking for a choice
("Should I ...?", "Do you want ...?", "A or B?"; not a closing "Anything
else?"), a reply that opens with "No, ...", "Not quite" or "Stop." is read as
an answer rather than a correction. A `tool_call` whose `tool` is a question tool (`ask_user`,
`AskUserQuestion`, ...) has the same effect.

```jsonl
{"session":"s1","ts":"2026-11-05T16:00:00Z","kind":"user_message","text":"Add a sku field"}
{"session":"s1","ts":"2026-11-05T16:00:10Z","kind":"tool_call","id":1,"op":"edit","path":"src/models.py","old":"class Item:","new":"class Item:\n    sku: str","cwd":"/work/shop"}
{"session":"s1","ts":"2026-11-05T16:00:12Z","kind":"tool_result","id":1,"ok":false,"error":"edit_not_found","output":"SEARCH block did not match"}
{"session":"s1","ts":"2026-11-05T16:01:00Z","kind":"tool_call","id":2,"op":"shell","command":"pytest -q"}
{"session":"s1","ts":"2026-11-05T16:01:04Z","kind":"tool_result","id":2,"exit_code":4,"output":"ModuleNotFoundError: No module named 'shop'"}
{"session":"s1","ts":"2026-11-05T16:06:40Z","kind":"user_message","text":"That's wrong, revert that"}
```

Paths in the example are relative to the working directory `/work/shop` given
in `cwd`. To try it as written against a checkout that lives elsewhere, say
where the transcript was recorded: `agent-friction scan --transcripts
example.jsonl --repo-alias /work/shop` (or `repo_aliases=["/work/shop"]`).
Without `cwd`, relative paths resolve against the repository root and no
alias is needed.

A working example is `tests/fixtures/transcripts/other-agents/aider-2026-11-05.jsonl`.
