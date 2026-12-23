"""Compare two analyses to check whether a fix actually reduced friction.

Raw event counts are not comparable between two windows, so the comparison uses
*events per 10 exposed sessions*: for each file, command, or directory, only the
sessions in which the agent actually touched it count (its exposure). That
separates "the friction went away" from "nobody worked there any more".

A hotspot counts as improved or regressed only when that rate moves by at least
``threshold`` (relative) and the after event count differs by at least
``min_events`` from what the before rate predicts for the after exposure.
Hotspots with fewer than ``min_events`` events on both sides are always
"unchanged", and a verdict about a target touched in fewer than ``min_exposure``
sessions on either side becomes "too-little-data", which keeps small-sample
noise out of the verdict.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agent_friction.attribution import inner_key
from agent_friction.report._common import all_items, fmt_count, fmt_minutes, plural

STATUSES = (
    "regressed",
    "new",
    "improved",
    "resolved",
    "replaced",
    "enforced",
    "inactive",
    "too-little-data",
    "unchanged",
)
_USE_TITLE = re.compile(r"use `([^`]+)`")


@dataclass(frozen=True)
class Change:
    kind: str
    path: str
    status: str  # one of STATUSES
    before_events: int
    after_events: int
    before_exposure: int
    after_exposure: int
    before_score: float
    after_score: float
    replaced_by: str | None = None  # the working command agents ran instead (status "replaced")
    replacement_sessions: int = 0
    replacement_events: int = 0
    guardrail_hits: int = 0  # after-scan events that were a hook or deny rule holding
    renamed_to: str | None = None  # the same tool under another launcher, failing afterwards
    before_sessions: int = 0  # all sessions of the before scan
    after_sessions: int = 0  # all sessions of the after scan

    @property
    def before_rate(self) -> float | None:
        return _rate(self.before_events, self.before_exposure)

    @property
    def after_rate(self) -> float | None:
        return _rate(self.after_events, self.after_exposure)

    @property
    def delta_pct(self) -> float | None:
        b, a = self.before_rate, self.after_rate
        if not b or a is None:
            return None
        return (a - b) / b * 100

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "path": self.path,
            "status": self.status,
            "before_events": self.before_events,
            "after_events": self.after_events,
            "before_exposure_sessions": self.before_exposure,
            "after_exposure_sessions": self.after_exposure,
            "before_events_per_10_sessions": self.before_rate,
            "after_events_per_10_sessions": self.after_rate,
            "before_score": self.before_score,
            "after_score": self.after_score,
            "replaced_by": self.replaced_by,
            "replacement_sessions": self.replacement_sessions,
            "replacement_events": self.replacement_events,
            "guardrail_hits": self.guardrail_hits,
            "renamed_to": self.renamed_to,
        }


def _rate(events: int, exposure: int) -> float | None:
    """Events per 10 exposed sessions, or None when the target was not touched."""
    if exposure <= 0:
        return None
    return round(events / exposure * 10, 2)


def _exposure(result: dict[str, Any], kind: str, path: str, item: dict[str, Any] | None) -> int:
    """Sessions in which the agent touched this target in this result's window.

    Prefers the hotspot's own ``exposure_sessions``, then the result's top-level
    ``exposure`` map. Results without exposure data fall back to all sessions.
    """
    if item is not None and isinstance(item.get("exposure_sessions"), int):
        return int(item["exposure_sessions"])
    exposure = result.get("exposure")
    if isinstance(exposure, dict):
        table = exposure.get(kind)
        return int(table.get(path, 0)) if isinstance(table, dict) else 0
    return int(result.get("totals", {}).get("sessions", 0))


def _sessions(result: dict[str, Any]) -> int:
    return max(int(result.get("totals", {}).get("sessions", 0) or 0), 1)


def _bare(key: str) -> str:
    """The tool a key runs, whatever launches it: ``pytest`` for ``uv run pytest`` and
    ``python -m pytest``."""
    return re.sub(r"^python -m ", "", inner_key(key.split(" (", 1)[0]))


def _replacement(item: dict[str, Any] | None) -> str | None:
    """The command the "before" scan told agents to use instead of this one, if any."""
    if item is None or item.get("kind") != "command":
        return None
    for rec in item.get("recommendations") or []:
        if not isinstance(rec, dict) or rec.get("id") != "use-the-working-command":
            continue
        if isinstance(rec.get("replacement"), str) and rec["replacement"]:
            return str(rec["replacement"])
        found = _USE_TITLE.search(str(rec.get("title", "")))  # scans made before the field
        if found:
            return found.group(1)
    return None


def compare(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    threshold: float = 0.25,
    min_events: int = 2,
    min_exposure: int = 1,
) -> list[Change]:
    """Classify every hotspot, command, and directory that appears in either analysis."""

    def index(result: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
        return {(str(h.get("kind", "file")), str(h.get("path", ""))): h for h in all_items(result)}

    bi, ai = index(before), index(after)
    changes: list[Change] = []
    for key in sorted(set(bi) | set(ai)):
        kind, path = key
        b, a = bi.get(key), ai.get(key)
        b_events = int(b["events"]) if b else 0
        a_events = int(a["events"]) if a else 0
        b_exp = _exposure(before, kind, path, b)
        a_exp = _exposure(after, kind, path, a)
        # A hotspot was necessarily touched in every session it has friction in.
        if b is not None:
            b_exp = max(b_exp, int(b.get("sessions", 0)), 1)
        if a is not None:
            a_exp = max(a_exp, int(a.get("sessions", 0)), 1)
        br, ar = _rate(b_events, b_exp), _rate(a_events, a_exp)

        if max(a_events, b_events) < min_events:
            status = "unchanged"
        elif a is None and a_exp == 0:
            status = "inactive"  # nobody touched it afterwards: no evidence either way
        elif b is None:
            status = "new"
        elif a is None:
            status = "resolved"
        elif (
            br is not None
            and ar is not None
            and abs(ar - br) >= threshold * br
            # The after count must differ from what the before rate predicts for the
            # after exposure by at least min_events, so tiny samples can't flip.
            and abs(a_events - br * a_exp / 10) >= min_events
        ):
            status = "improved" if ar < br else "regressed"
        else:
            status = "unchanged"
        if status in ("regressed", "new", "improved", "resolved"):
            needed = (a_exp,) if status == "new" else (b_exp, a_exp)
            if min(needed) < min_exposure:
                status = "too-little-data"
        # A guardrail added on the "before" advice now refuses the call and agents go another
        # way: the friction left is the guardrail holding, not the old problem.
        a_guard = int(a.get("guardrail_hits", 0) or 0) if a else 0
        b_guard = int(b.get("guardrail_hits", 0) or 0) if b else 0
        if (
            a_guard > 0
            and a_events - a_guard < min_events
            and b_events - b_guard >= min_events
            and status in ("unchanged", "improved", "regressed")
        ):
            status = "enforced"
        replaced_by, r_sessions, r_events = None, 0, 0
        substitute = _replacement(b) if status == "inactive" else None
        if substitute is not None:
            r_item = ai.get(("command", substitute))
            r_sessions = _exposure(after, "command", substitute, r_item)
            if r_item is not None:
                r_sessions = max(r_sessions, int(r_item.get("sessions", 0)))
                r_events = int(r_item.get("events", 0))
            # The fix worked if agents now run the replacement, in enough sessions, and it
            # does not fail more often than the old command did.
            r_rate = _rate(r_events, r_sessions)
            if (
                r_sessions >= max(min_exposure, 1)
                and r_rate is not None
                and (br is None or r_rate < br)
            ):
                status, replaced_by = "replaced", substitute
        # Agents now run what was advised and the old command is typed in few sessions, where
        # it fails as before: per session that touched it nothing moved, per session of
        # work most of the friction is gone.
        advised = _replacement(b) if status in ("unchanged", "too-little-data") else None
        if advised is not None and a is not None:
            r_item = ai.get(("command", advised))
            ran = _exposure(after, "command", advised, r_item)
            b_all, a_all = _sessions(before), _sessions(after)
            b_share, a_share = b_events / b_all, a_events / a_all
            if (
                ran > a_exp
                and min(b_all, a_all) >= min_exposure
                and b_share - a_share >= threshold * b_share
                and b_share * a_all - a_events >= min_events
            ):
                status, replaced_by, r_sessions = "improved", advised, ran
                r_events = int(r_item.get("events", 0)) if r_item is not None else 0
        renamed_to = None
        if status == "replaced":
            # `pytest` gone and `python -m pytest` failing in its place is the old problem
            # under another name, however well the advised command does.
            renamed_to = next(
                (
                    p
                    for (k, p), item in sorted(ai.items())
                    if k == "command"
                    and p not in (path, replaced_by)
                    and _bare(p) == _bare(path)
                    and int(item.get("events", 0)) >= min_events
                    and int((bi.get((k, p)) or {}).get("events", 0)) < int(item["events"])
                ),
                None,
            )
            if renamed_to is not None:
                status, replaced_by = "inactive", None
        changes.append(
            Change(
                kind=kind,
                path=path,
                status=status,
                before_events=b_events,
                after_events=a_events,
                before_exposure=b_exp,
                after_exposure=a_exp,
                before_score=float(b.get("score", 0)) if b else 0.0,
                after_score=float(a.get("score", 0)) if a else 0.0,
                replaced_by=replaced_by,
                replacement_sessions=r_sessions if replaced_by else 0,
                replacement_events=r_events if replaced_by else 0,
                guardrail_hits=a_guard,
                renamed_to=renamed_to,
                before_sessions=_sessions(before),
                after_sessions=_sessions(after),
            )
        )
    order = {s: i for i, s in enumerate(STATUSES)}
    changes.sort(key=lambda c: (order[c.status], -max(c.before_score, c.after_score), c.path))
    return changes


def summary_line(before: dict[str, Any], after: dict[str, Any]) -> str:
    bt, at = before.get("totals", {}), after.get("totals", {})
    bs, as_ = int(bt.get("sessions", 0)), int(at.get("sessions", 0))
    b_per = float(bt.get("est_minutes_lost", 0)) / max(bs, 1)
    a_per = float(at.get("est_minutes_lost", 0)) / max(as_, 1)
    b_tok, a_tok = _tokens_per_session(bt), _tokens_per_session(at)
    if not (b_tok and a_tok):
        b_tok = a_tok = ""  # one scan without usage: nothing to set the other against
    return (
        f"before: {plural(bs, 'session')}, ~{fmt_minutes(b_per)} lost per session{b_tok} · "
        f"after: {plural(as_, 'session')}, ~{fmt_minutes(a_per)} lost per session{a_tok}"
    )


def _tokens_per_session(totals: dict[str, Any]) -> str:
    """ ", 6.2k tokens (+79k cache reads) in turns counted as lost per session", averaged
    over the sessions that record usage; "" when the scan has none."""
    lost, total = totals.get("tokens_lost"), totals.get("tokens_total")
    if not isinstance(lost, dict) or not isinstance(total, dict):
        return ""
    sessions = max(int(total.get("sessions", 0) or 0), 1)
    fresh = sum(int(lost.get(k, 0) or 0) for k in ("input", "cache_write", "output"))
    cached = int(lost.get("cache_read", 0) or 0)
    return (
        f", {fmt_count(round(fresh / sessions))} tokens (+{fmt_count(round(cached / sessions))} "
        "cache reads) in turns counted as lost per session"
    )


def _shape_line(before: dict[str, Any], after: dict[str, Any]) -> str:
    """How the sessions themselves changed: "" unless both scans record usage."""
    b, a = before.get("cost_shape"), after.get("cost_shape")
    if not (isinstance(b, dict) and isinstance(a, dict)):
        return ""

    def per(shape: dict[str, Any], key: str) -> str:
        return fmt_count(round(int(shape.get(key, 0) or 0) / max(int(shape["transcripts"]), 1)))

    parts = [f"responses {per(b, 'responses')} → {per(a, 'responses')}"]
    b_first, a_first = b.get("median_first_context"), a.get("median_first_context")
    if isinstance(b_first, int) and isinstance(a_first, int):
        parts.append(f"first context {fmt_count(b_first)} → {fmt_count(a_first)} (median)")
    parts.append(f"cache reads {per(b, 'cache_read')} → {per(a, 'cache_read')}")
    return "per transcript, on average: " + ", ".join(parts)


def _fmt_rate(rate: float | None) -> str:
    return "-" if rate is None else f"{rate:.1f}"


def render_compare(
    before: dict[str, Any],
    after: dict[str, Any],
    changes: list[Change],
    *,
    markdown: bool = False,
    color: bool = False,
    width: int = 100,
) -> str:
    """Human-readable comparison, as plain text or Markdown (optionally with ANSI color)."""
    from agent_friction.report.terminal import Style, fit

    st = Style(color and not markdown)
    tint = {
        "regressed": st.red,
        "new": st.red,
        "improved": st.green,
        "resolved": st.green,
        "replaced": st.green,
        "enforced": st.green,
    }
    groups = [
        ("regressed", "Regressed"),
        ("new", "New friction"),
        ("improved", "Improved"),
        ("resolved", "Resolved (touched afterwards, no friction)"),
        ("replaced", "Replaced (agents ran the recommended command instead)"),
        ("enforced", "Enforced (a guardrail now refuses it and agents go another way)"),
        ("inactive", "Not touched afterwards (no evidence either way)"),
        ("too-little-data", "Too few sessions touched these to tell"),
    ]
    out: list[str] = ["# Friction comparison" if markdown else "agent-friction compare", ""]
    out += [
        summary_line(before, after),
        *([shape] if (shape := _shape_line(before, after)) else []),
        "Rates are friction events per 10 sessions that touched the target; "
        "(8/2 → 4/2) means 8 events in 2 such sessions before, 4 in 2 after.",
        "",
    ]
    any_change = False
    for status, label in groups:
        rows = [c for c in changes if c.status == status]
        if not rows:
            continue
        any_change = True
        count = plural(len(rows), "target")
        heading = f"{label} ({count})"
        out.append(f"## {heading}" if markdown else st.bold(tint.get(status, str)(heading)))
        for c in rows:
            suffix = "/" if c.kind == "dir" else ""
            name = f"$ {c.path}" if c.kind == "command" else c.path + suffix
            pct = c.delta_pct
            delta = f" ({pct:+.0f}%)" if pct is not None else ""
            body = (
                f"{_fmt_rate(c.before_rate)} → {_fmt_rate(c.after_rate)} events per 10 sessions"
                f" that touched it{delta} ({c.before_events}/{c.before_exposure} →"
                f" {c.after_events}/{c.after_exposure}), score {c.before_score:.1f} →"
                f" {c.after_score:.1f}"
            )
            if c.renamed_to:
                body = (
                    f"not run afterwards under this name, but `{c.renamed_to}` was, and it"
                    f" failed (before: {c.before_events}/{c.before_exposure}, score"
                    f" {c.before_score:.1f})"
                )
            if c.replaced_by and c.status == "improved":
                body = (
                    f"{plural(c.after_events, 'friction event')} in"
                    f" {plural(c.after_sessions, 'session')}, down from {c.before_events} in"
                    f" {c.before_sessions}; the advised `{c.replaced_by}` ran in"
                    f" {plural(c.replacement_sessions, 'session')}"
                )
            elif c.replaced_by:
                body = (
                    f"not run afterwards; `{c.replaced_by}` ran in"
                    f" {plural(c.replacement_sessions, 'session')} with"
                    f" {plural(c.replacement_events, 'friction event')}"
                    f" (before: {c.before_events}/{c.before_exposure}, score {c.before_score:.1f})"
                )
            if c.status == "enforced":
                rest = c.after_events - c.guardrail_hits
                body = (
                    f"{plural(c.guardrail_hits, 'refusal')} by a hook or deny rule in"
                    f" {plural(c.after_exposure, 'session')} afterwards, after which the agent"
                    f" went another way; {plural(rest, 'other friction event')}"
                    f" (before: {c.before_events}/{c.before_exposure}, score"
                    f" {c.before_score:.1f})"
                )
            if markdown:
                out.append(f"- `{name}`: {body}")
            else:
                out += [
                    f"  {line}"
                    for line in fit(f"{name}: {body}", width - 2 if width < 100 else width, "  ")
                ]
        out.append("")
    if not any_change:
        out += ["No meaningful change.", ""]
    if any(c.status == "inactive" for c in changes):
        out += [
            "A target nobody touched afterwards proves nothing either way. That is the expected "
            "result of a fix that steers agents away from it (a denied edit, a stated boundary): "
            "confirm it with the sessions that did the same job instead.",
            "",
        ]
    if any(
        (c.status == "regressed" and c.after_score < c.before_score)
        or (c.status == "improved" and c.after_score > c.before_score)
        for c in changes
    ):
        out += [
            "Verdicts follow the event rate in the sessions that touched each target, not the "
            "score, which also weighs severity and recurrence, so the two can move apart.",
            "",
        ]
    if not markdown and width < 100:
        # the rows are wrapped above; the prose around them is one long line each
        out = [part for line in out for part in (fit(line, width) if len(line) > width else [line])]
    return "\n".join(out)
