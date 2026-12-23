"""Where the tokens of whole sessions went: which transcripts, and how they grew.

Friction is a small part of what a session costs. This module describes the rest from
the same ``message.usage`` records, and judges nothing: how many responses each
transcript took, how much context it started with, and how much of all cache reads the
long ones account for. Every response reads the conversation so far back from the cache,
so cache reads grow with the square of a transcript's length, and what the first
response is given (the system prompt, the tools, the instruction files) is read again by
every later one.

It is reported apart from friction: neither is the repository's fault, and it counts in
no score. Documented in docs/methodology.md, "Cost shape".
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median_low
from typing import Any

from agent_friction.model import Stream

#: A transcript with more responses than this is "long".
LONG_RESPONSES = 50
#: The long transcripts are worth a sentence when they hold this share of all cache reads ...
LONG_SHARE = 0.5
#: ... and there is something to compare them with.
MIN_TRANSCRIPTS = 3
#: Groups listed, at most (most cache reads first); the rest are added up in one row.
MAX_GROUPS = 8
MAX_META_BYTES = 65536
MAIN, SUBAGENT, OTHER = "main session", "subagent", "other"
_ROLE_RE = re.compile(r"[^\W\d_][\w-]{1,23}")


@dataclass(frozen=True)
class Meta:
    """What Claude Code writes beside a subagent's transcript (``agent-<id>.meta.json``)."""

    agent_type: str = ""
    description: str = ""


def read_meta(transcript: Path) -> Meta:
    """The sidecar of a subagent transcript; empty when missing, odd or not JSON."""
    path = transcript.with_suffix(".meta.json")
    try:
        if not path.is_file() or path.stat().st_size > MAX_META_BYTES:
            return Meta()
        data = json.loads(path.read_bytes().decode("utf-8", "replace"))
    except (OSError, ValueError, RecursionError):
        return Meta()
    if not isinstance(data, dict):
        return Meta()
    kind, said = data.get("agentType"), data.get("description")
    return Meta(kind if isinstance(kind, str) else "", said if isinstance(said, str) else "")


def _role(meta: Meta) -> str:
    """The first word of the task's description: ``critic`` of "Critic 2: the parser"."""
    match = _ROLE_RE.match(meta.description.strip())
    return match.group(0).casefold() if match else ""


def _labels(streams: Sequence[Stream], names: bool) -> dict[str, str]:
    """What each transcript is grouped under, by stream key.

    A subagent goes by its agent type and, where two or more descriptions of that type
    start with the same word, by that word: agents of one type often do several jobs.
    Without ``names`` (``--no-excerpts``) neither is shown: both are project text.
    """
    if not names:
        return {s.key: SUBAGENT if s.sidechain else MAIN for s in streams}
    metas = {s.key: read_meta(s.source) for s in streams if s.sidechain}
    count: dict[tuple[str, str], int] = {}
    for meta in metas.values():
        pair = (meta.agent_type, _role(meta))
        count[pair] = count.get(pair, 0) + 1
    labels: dict[str, str] = {}
    for stream in streams:
        if stream.key not in metas:
            labels[stream.key] = MAIN
            continue
        meta = metas[stream.key]
        kind, role = meta.agent_type or SUBAGENT, _role(meta)
        shared = role and count[(meta.agent_type, role)] >= 2
        labels[stream.key] = f"{role} ({kind})" if shared else kind
    return labels


def _row(label: str, streams: Sequence[Stream]) -> dict[str, Any]:
    first = [s.usage[0].context for s in streams if not s.cut_at_start]
    return {
        "label": label,
        "transcripts": len(streams),
        "responses": sum(len(s.usage) for s in streams),
        "median_responses": median_low([len(s.usage) for s in streams]),
        # `None`: a time window cut off every transcript's beginning
        "median_first_context": median_low(first) if first else None,
        "peak_context": max(u.context for s in streams for u in s.usage),
        "fresh": sum(u.input + u.output + u.cache_write for s in streams for u in s.usage),
        "cache_read": sum(u.cache_read for s in streams for u in s.usage),
    }


def cost_shape(streams: Sequence[Stream], clean: Any = str, names: bool = True) -> Any:
    """The ``cost_shape`` object of the result; ``None`` when no transcript records usage."""
    used = [s for s in streams if s.usage]
    if not used:
        return None
    labels = _labels(used, names)
    groups: dict[str, list[Stream]] = {}
    for stream in used:
        groups.setdefault(str(clean(labels[stream.key])), []).append(stream)

    def order(row: dict[str, Any]) -> tuple[int, int, str]:
        return (-row["cache_read"], -row["fresh"], row["label"])

    rows = sorted((_row(label, found) for label, found in groups.items()), key=order)
    if len(rows) > MAX_GROUPS:
        rest = [s for row in rows[MAX_GROUPS - 1 :] for s in groups[row["label"]]]
        rows = [*rows[: MAX_GROUPS - 1], _row(OTHER, rest)]
    long = [s for s in used if len(s.usage) > LONG_RESPONSES]
    total = _row("", used)
    del total["label"]
    return {
        **total,
        "long": {
            "over_responses": LONG_RESPONSES,
            "transcripts": len(long),
            "cache_read": sum(u.cache_read for s in long for u in s.usage),
        },
        "groups": rows,
    }
