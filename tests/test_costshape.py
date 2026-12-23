"""Where the tokens of whole sessions went: grouping, windows, wording."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from agent_friction.costshape import LONG_RESPONSES, read_meta
from agent_friction.engine import AnalyzeOptions, analyze
from agent_friction.report import (
    render_html,
    render_investigate,
    render_json,
    render_markdown,
    render_terminal,
)
from agent_friction.report._common import cost_shape_note, cost_shape_rows

from .builders import T0, Session

USAGE = {"input_tokens": 10, "output_tokens": 100, "cache_creation_input_tokens": 990}


def transcript(name: str, responses: int, *, first: int = 0, side: bool = False) -> Session:
    s = Session(name, sidechain=side)
    s.usage, s.usage_growth = {**USAGE, "cache_read_input_tokens": first}, 1000
    s.user("go")
    for _ in range(responses):
        s.read("/repo/src/a.py")
    return s


def subagent(root: Path, name: str, responses: int, meta: Any = None) -> None:
    folder = root / "main" / "subagents"
    s = transcript("main", responses, side=True)
    s.salt = name
    s.lines.clear()
    s.user("go")
    for _ in range(responses):
        s.read("/repo/src/a.py")
    s.save(folder, f"agent-{name}")
    if meta is not None:
        text = meta if isinstance(meta, str) else json.dumps(meta)
        (folder / f"agent-{name}.meta.json").write_text(text, encoding="utf-8")


def scan(tmp_path: Path, **kw: Any) -> dict[str, Any]:
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    options = AnalyzeOptions(
        repo=repo,
        transcripts=[tmp_path / "t"],
        repo_aliases=["/repo"],
        include_git=False,
        now=T0,
        **kw,
    )
    return analyze(options)


def test_transcripts_are_grouped_by_agent_type_and_shared_job(tmp_path: Path) -> None:
    root = tmp_path / "t"
    transcript("main", 4, first=5000).save(root)
    general = "general-purpose"
    subagent(root, "a", 3, {"agentType": general, "description": "Critic 1: the parser"})
    subagent(root, "b", 5, {"agentType": general, "description": "critic 2: the docs"})
    subagent(root, "c", 1, {"agentType": general, "description": "Rename Zebra"})
    subagent(root, "d", 1, {"agentType": "recorder"})
    subagent(root, "e", 1, "not json")
    subagent(root, "f", 1)
    shape = scan(tmp_path)["cost_shape"]
    rows = {row["label"]: row for row in shape["groups"]}
    assert set(rows) == {
        "main session",
        f"critic ({general})",
        general,  # a job only one agent had is not named
        "recorder",
        "subagent",
    }
    assert "zebra" not in json.dumps(shape).lower()
    main = rows["main session"]
    assert main["median_responses"] == main["responses"] == 4
    assert main["median_first_context"] == 10 + 990 + 5000
    assert main["peak_context"] == 10 + 990 + 5000 + 3000
    assert main["fresh"] == 4 * 1100 and main["cache_read"] == 4 * 5000 + 6000
    assert rows[f"critic ({general})"]["transcripts"] == 2
    assert shape["transcripts"] == 7
    assert shape["cache_read"] == sum(row["cache_read"] for row in shape["groups"])


def test_without_excerpts_agent_names_are_not_shown(tmp_path: Path) -> None:
    root = tmp_path / "t"
    transcript("main", 2).save(root)
    for name in "ab":
        subagent(root, name, 2, {"agentType": "zebra-auditor", "description": "zebra work"})
    result = scan(tmp_path, include_excerpts=False)
    assert "zebra" not in render_json(result)
    assert [row["label"] for row in result["cost_shape"]["groups"]] == ["subagent", "main session"]


def test_long_transcripts_get_a_sentence_only_when_they_dominate(tmp_path: Path) -> None:
    root = tmp_path / "t"
    transcript("long", LONG_RESPONSES + 1).save(root)
    transcript("short", 3).save(root)
    assert "of 2 transcripts" not in cost_shape_note(scan(tmp_path))  # nothing to compare with
    transcript("brief", 3).save(root)
    result = scan(tmp_path)
    assert result["cost_shape"]["long"]["transcripts"] == 1
    note = cost_shape_note(result)
    assert note.startswith("1 of 3 transcripts took more than 50 responses and account for 99%")
    for render in (render_terminal, render_markdown, render_investigate, render_html):
        assert "Where the tokens went" in render(result)
    assert all(len(line) <= 60 for line in _shape_lines(render_terminal(result, width=60)))


def _shape_lines(text: str) -> list[str]:
    after = text.split("Where the tokens went", 1)[1]
    return after.split("\n\n", 1)[0].splitlines()


def test_a_window_that_cuts_the_beginning_leaves_the_first_context_open(tmp_path: Path) -> None:
    transcript("cut", 6, first=9000).save(tmp_path / "t")
    result = scan(tmp_path, since=T0 + timedelta(seconds=10))
    row = result["cost_shape"]["groups"][0]
    assert 0 < row["responses"] < 6 and row["median_first_context"] is None
    assert cost_shape_rows(result)[0][3] == "?"


def test_no_usage_no_section(tmp_path: Path) -> None:
    Session("plain").user("go").read("/repo/src/a.py").save(tmp_path / "t")
    result = scan(tmp_path)
    assert result["cost_shape"] is None
    assert cost_shape_note(result) == "" and cost_shape_rows(result) == []
    assert "Where the tokens went" not in render_terminal(result) + render_markdown(result)


@pytest.mark.parametrize("text", ["[]", "{", '{"agentType": 3, "description": null}', "[" * 9000])
def test_an_odd_sidecar_is_no_sidecar(tmp_path: Path, text: str) -> None:
    (tmp_path / "agent-x.meta.json").write_text(text, encoding="utf-8")
    meta = read_meta(tmp_path / "agent-x.jsonl")
    assert meta.agent_type == meta.description == ""
