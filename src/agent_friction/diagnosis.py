"""Check a written diagnosis against the scan it was made from.

A diagnosis is written by a model that read ``scan -f investigate``. Its causes need
judgement, but much of what it states can be looked up: session labels, "3 of 13
sessions", quotes, token counts, ``file:line`` references. ``agent-friction check`` looks
those up, so that a slip (a quote from memory, a line number off by one, a count that does
not match the sessions listed) is corrected before anyone reads it.

It says nothing about whether a cause is right, nor about counts written as words.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from agent_friction.report._common import all_items, fmt_minutes
from agent_friction.report.investigate import render_investigate, session_labels

#: Shorter quotes are words ("again", "main"), not something to look up.
MIN_QUOTE_CHARS = 12
#: Characters of a cited source line shown.
SOURCE_CHARS = 120

_LABEL_RE = re.compile(r"\bS\d{2,}\b")
#: Where only session labels can stand ("S3" elsewhere is a storage service).
_SHORT_LABEL_RE = re.compile(r"\bS\d\b")
_LABEL_FIELDS = frozenset({"seen in", "evidence"})
_EVENTS_RE = re.compile(r"\b(\d+) events?\b(?: (?:in|/) (\d+) sessions?\b)?")
_TIMES_RE = re.compile(r"\b(\d+) times\b")
_SESSIONS_RE = re.compile(r"\bin (\d+) sessions?\b")
_LOST_RE = re.compile(
    r"~?\s?(\d+(?:\.\d+)?)\s?(s|m|h|seconds?|minutes?|hours?)\b(?=\s+(?:lost|of agent time))"
    r"|~(\d+(?:\.\d+)?)(s|m|h)\b"
)
_HOST_RE = re.compile(
    r"(?:localhost|[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|dev|app|local|internal|test|example))\Z"
    r"|[\d.]+\Z",
    re.I,
)
_COUNT_RE = re.compile(r"\b(\d+) of (?:the )?(\d+) sessions\b")
_FIELD_RE = re.compile(r"^\*\*([^*:]+):?\*\*:?")
_QUOTE_RE = re.compile(r'"([^"\n]+)"|\u201c([^\u201d\n]+)\u201d')
_CODE_RE = re.compile(r"(`+)(.+?)\1")
_TOKENS_RE = re.compile(r"\d[\d.,]*[kM]? tokens(?: \(\+[\d.]+[kM]? cache reads?\))?")
_CITED_RE = re.compile(r"(?<![\w/.-])((?:[\w.@-]+/)*[\w.@-]*[A-Za-z][\w.@-]*):(\d+)(?:-(\d+))?\b")
_Items = list[dict[str, Any]]
_SCAN_RE = re.compile(r"^Scan:\s*`?([^`\n]+?)`?\s*$", re.M)


def _plain(text: str) -> str:
    """Text compared without Markdown escapes, backticks, case or line breaks."""
    text = re.sub(r"\\([\\<!|`*_])", r"\1", text).replace("`", "")
    return re.sub(r"\s+", " ", text).strip().casefold()


def _pieces(quote: str) -> list[str]:
    """A quote shortened with "…" or "[...]" is looked up in parts."""
    parts = (_plain(part) for part in re.split(r"…|\[?\.\.\.\]?", quote))
    return [part.strip(" .,;:") for part in parts if len(part.strip(" .,;:")) >= 4]


def _sections(text: str) -> list[tuple[str, list[tuple[int, str, str]]]]:
    """``(heading, [(line number, field, line)])`` for each ``##`` section."""
    sections: list[tuple[str, list[tuple[int, str, str]]]] = [("", [])]
    field, fenced = "", False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced and line.startswith("## "):
            sections.append((line[3:].strip(), []))
            field = ""
            continue
        found = None if fenced else _FIELD_RE.match(line)
        if found:
            field = found.group(1).strip().casefold()
        sections[-1][1].append((number, field, line))
    return sections


def _cited_lines(repo: Path, line: str) -> tuple[list[str], list[str]]:
    """(problems, the source lines cited) for each ``file:line`` in one line of text."""
    wrong: list[str] = []
    shown: list[str] = []
    root = repo.resolve()
    for name, first, last in _CITED_RE.findall(line):
        if _HOST_RE.match(name):
            continue  # a host and a port
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            if "/" in name or "." in name:
                wrong.append(f"{name}:{first} is cited, but there is no {name}")
            continue
        source = path.read_text(encoding="utf-8", errors="replace").splitlines()
        end = int(last or first)
        if not 1 <= int(first) <= end <= len(source):
            wrong.append(f"{name}:{last or first} is cited, but the file has {len(source)} lines")
            continue
        text = source[int(first) - 1].strip()[:SOURCE_CHARS]
        shown.append(f"{name}:{first} is: {text or '(an empty line)'}")
    return wrong, shown


def _named_targets(lines: list[tuple[int, str, str]], heading: str, items: _Items) -> _Items:
    """The files, commands and directories of the scan that a section names in backticks."""
    text = "\n".join([heading, *(line for _, field, line in lines if field != "fix")])
    codes = {_CITED_RE.sub(r"\1", code).strip() for _, code in _CODE_RE.findall(text)}
    return [item for item in items if str(item.get("path")) in codes]


def _counts(items: _Items) -> set[int]:
    """Every number of events the evidence gives for these targets."""
    found: set[int] = set()
    for item in items:
        found.add(int(item.get("events", 0) or 0))
        found |= {int(n) for n in (item.get("signals") or {}).values()}
        found |= {int(sig.get("events") or 0) for sig in item.get("signatures") or []}
    return found


def _wrong_counts(line: str, field: str, named: _Items, evidence: str, total: int) -> list[str]:
    """Counts in digits that the evidence does not give."""
    wrong: list[str] = []
    counts = _counts(named)
    for match in _EVENTS_RE.finditer(line):
        events = int(match.group(1))
        if (counts and events not in counts) or _plain(match.group(0)) not in evidence:
            wrong.append(f'"{match.group(0)}" is no count in the evidence')
    for times in _TIMES_RE.findall(line):
        if counts and int(times) > max(counts):
            wrong.append(f'"{times} times", but the evidence has at most {max(counts)} events')
    for sessions in _SESSIONS_RE.findall(line):
        if int(sessions) > total:
            wrong.append(f'"in {sessions} sessions", but the scan has {total}')
    for match in _LOST_RE.finditer(line):
        amount, unit = match.group(1) or match.group(3), match.group(2) or match.group(4)
        minutes = float(amount) * {"s": 1 / 60, "m": 1, "h": 60}[unit[0]]
        if (match.group(1) or field == "cost so far") and (
            f"~{fmt_minutes(minutes)}" not in evidence
        ):
            wrong.append(f'"{match.group(0).strip()}" is no time in the evidence')
    return wrong


def _unseen(label: str, named: _Items, by_id: dict[str, str], spoke: set[str]) -> bool:
    """Is ``label`` a session where nothing happened to the targets a section names?

    Sessions where a human spoke are left alone: what was said there may be the reason.
    """
    seen = {
        by_id.get(str(s.get("session_id")), "")
        for item in named
        for s in (item.get("score_detail") or {}).get("sessions") or []
    }
    return bool(seen) and label not in seen and label not in spoke


def check_diagnosis(
    text: str, result: dict[str, Any], repo: Path, scan: Path | None = None
) -> tuple[list[str], list[str]]:
    """``(what does not match, the source lines it cites)``, each with its line number."""
    problems: list[str] = []
    cited: list[str] = []
    evidence = _plain(render_investigate(result))
    labels = set(session_labels(result).values())
    total = int((result.get("totals") or {}).get("sessions", 0) or 0)
    by_id = session_labels(result)
    said = [
        (by_id.get(str(s.get("session_id")), ""), _plain(str(turn.get("text") or "")))
        for s in result.get("conversation") or []
        for turn in s.get("turns") or []
    ]

    named = _SCAN_RE.search(text)
    if scan is not None and named and Path(named.group(1)).name != scan.name:
        problems.append(f"it says it was made from {named.group(1)}, not from {scan}")

    items = all_items(result)
    spoke = {label for label, _ in said}
    for heading, lines in _sections(text):
        named_here = _named_targets(lines, heading, items)
        here = {label for _, field, line in lines for label in _LABEL_RE.findall(line)}
        for number, field, line in lines:
            at = f"line {number}: "
            for label in sorted(set(_LABEL_RE.findall(line)) - labels):
                problems.append(f"{at}there is no session {label} in the scan")
            if field in _LABEL_FIELDS and _LABEL_RE.search(line):
                for label in _SHORT_LABEL_RE.findall(_CODE_RE.sub("", _QUOTE_RE.sub("", line))):
                    problems.append(f"{at}{label} is no session label (they look like S01)")
            if field == "seen in":
                for label in sorted(set(_LABEL_RE.findall(line)) & labels):
                    if _unseen(label, named_here, by_id, spoke):
                        names = ", ".join(str(item.get("path")) for item in named_here)
                        problems.append(f"{at}the evidence has nothing in {label} for {names}")
            for count, of in _COUNT_RE.findall(line):
                listed = len(set(_LABEL_RE.findall(line)))
                if int(of) != total:
                    problems.append(f'{at}"{count} of {of} sessions", but the scan has {total}')
                elif listed and field == "seen in" and listed != int(count):
                    problems.append(f'{at}"{count} of {of} sessions", but it lists {listed}')
            wrong, shown = _cited_lines(repo, line)
            problems += [at + problem for problem in wrong]
            cited += [at + source for source in shown]
            if field == "fix":
                continue  # what it proposes is new text, in no transcript
            unquoted = _QUOTE_RE.sub("", _CODE_RE.sub("", line))
            problems += [
                at + wrong for wrong in _wrong_counts(unquoted, field, named_here, evidence, total)
            ]
            for found in _TOKENS_RE.findall(line):
                if _plain(found) not in evidence:
                    problems.append(f'{at}"{found}" is no count in the evidence')
            quotes = [a or b for a, b in _QUOTE_RE.findall(line)]
            if field == "evidence":
                quotes += [code for _, code in _CODE_RE.findall(_QUOTE_RE.sub("", line))]
            for quote in quotes:
                pieces = _pieces(quote)
                if len(quote) < MIN_QUOTE_CHARS or not pieces or _CITED_RE.fullmatch(quote):
                    continue
                if not all(piece in evidence for piece in pieces):
                    problems.append(f'{at}not in the evidence word for word: "{quote}"')
                    continue
                speakers = {who for who, words in said if all(p in words for p in pieces)}
                if speakers and here and not speakers & here:
                    problems.append(
                        f'{at}"{quote}" was said in {", ".join(sorted(speakers))}, which this '
                        "section does not name"
                    )
    return problems, cited
