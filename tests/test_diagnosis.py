"""The material for a diagnosis: error signatures, what the humans said, ``-f investigate``."""

from __future__ import annotations

import copy
import dataclasses
import io
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from agent_friction import cli, conversation, model, recommend, redact, signals
from agent_friction.diagnosis import check_diagnosis
from agent_friction.engine import AnalyzeOptions, analyze
from agent_friction.model import Finding, Target
from agent_friction.report import render_html, render_investigate, render_prompt, render_terminal
from agent_friction.report._common import tool_said
from agent_friction.signatures import SIGNATURE_CHARS, error_lines, signatures
from tests.builders import T0, Session, detect

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)

PG_DOWN = (
    "--- FAIL: TestCreateBooking (0.00s)\n"
    "    store_test.go:22: dial tcp 127.0.0.1:5432: connect: connection refused\n"
    "FAIL\nFAIL\texample.com/app/internal/store\t0.0{n}s\nFAIL"
)


def _failure(fid: int, session: str, output: str) -> Finding:
    return Finding(
        signal=signals.COMMAND_FAILURE,
        session_id=session,
        source="x.jsonl",
        line=fid,
        ts=None,
        summary="",
        excerpt=f"$ go test ./...\nExit code 1\n{output}",
        targets=[Target(model.COMMAND, "go test")],
        fid=fid,
    )


def _scan(tmp_path: Path, sessions: list[Session], **options: Any) -> dict[str, Any]:
    for index, session in enumerate(sessions):
        session.save(tmp_path / "t", f"s{index}")
    return analyze(
        AnalyzeOptions(
            repo=tmp_path / "repo",
            transcripts=[tmp_path / "t"],
            include_git=False,
            now=NOW,
            **options,
        )
    )


# ---- error signatures ------------------------------------------------------------------


def test_the_error_line_that_recurs_is_the_signature_and_the_cause_beats_the_test_name() -> None:
    found = [_failure(i, f"s{i}", PG_DOWN.format(n=i)) for i in range(3)]
    top, *rest = signatures(found)
    assert "connection refused" in top.text
    assert (top.events, top.sessions) == (3, 3)
    # the test name recurs as often, but says what failed, not why
    assert any("TestCreateBooking" in s.text for s in rest)


def test_durations_and_numbers_are_folded_but_ports_are_kept() -> None:
    found = [
        _failure(1, "a", "Command timed out after 2m 0.0s"),
        _failure(2, "b", "Command timed out after 20.0s"),
    ]
    (said,) = signatures(found)
    assert said.events == 2 and said.text == "Command timed out after 2m 0.0s"
    # ... and the other spelling is kept, so nobody reads "2m both times"
    assert said.variants == ("Command timed out after 20.0s",)
    hotspot = {
        "events": 2,
        "signatures": [
            {"text": said.text, "events": 2, "sessions": 2, "variants": list(said.variants)}
        ],
    }
    assert "numbers in it differ" in tool_said(hotspot, {"signals": ["command-failure"]})
    other_port = [
        _failure(1, "a", "dial tcp 127.0.0.1:5432: connect: connection refused"),
        _failure(2, "b", "dial tcp 127.0.0.1:6379: connect: connection refused"),
    ]
    assert signatures(other_port) == []  # two different services: no common line


def test_a_line_seen_once_is_not_a_signature_unless_it_is_all_there_is() -> None:
    found = [_failure(1, "a", "error: one thing"), _failure(2, "b", "error: another thing")]
    assert signatures(found) == []
    (only,) = signatures([_failure(1, "a", "make: bin/lint: No such file or directory")])
    assert only.events == 1


def test_the_echo_of_the_command_and_of_an_edit_string_are_not_error_lines() -> None:
    assert error_lines("$ make test-errors\nExit code 2\nString: if err != nil {\nok  done") == []


# ---- what the humans said --------------------------------------------------------------


def _with_turns(repo: Path) -> Session:
    s = Session("conv", cwd=str(repo)).user("add a refund reason column")
    s.read(f"{repo}/migrations/0004.sql").edit(f"{repo}/migrations/0004.sql")
    s.user("thanks. one thing though, 0004 is applied everywhere, add a new file instead")
    s.reject("Bash", {"command": "make db-reset"}, reason="that wipes my local data")
    s.write(f"{repo}/migrations/0005.sql").say("Done, all tests pass.")
    s.user("great")
    return s


def test_every_later_human_turn_is_listed_with_what_the_agent_had_just_done(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    out = _scan(tmp_path, [_with_turns(repo)])
    (session,) = out["conversation"]
    assert session["opening"] == "add a refund reason column"
    first, declined, last = session["turns"]
    assert first["kind"] == "message" and "one thing though" in first["text"]
    assert first["after"] == ["Read migrations/0004.sql → ok", "Edit migrations/0004.sql → ok"]
    assert declined["kind"] == "declined" and declined["text"] == "that wipes my local data"
    assert declined["after"] == ["Bash make db-reset → declined by the human"]
    assert last["text"] == "great" and last.get("after_done_claim") is True


def test_without_excerpts_nobody_s_words_are_kept(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    out = _scan(tmp_path, [_with_turns(repo)], include_excerpts=False)
    assert "conversation" not in out
    assert "one thing though" not in render_investigate(out)
    assert "--no-excerpts" in render_investigate(out)


def test_a_single_prompt_session_has_its_opening_and_no_turns(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    s = Session("one", cwd=str(repo)).user("fix the flaky test").edit(f"{repo}/src/a.py")
    out = _scan(tmp_path, [s])
    (session,) = out["conversation"]
    assert session["opening"] == "fix the flaky test" and session["turns"] == []


# ---- -f investigate --------------------------------------------------------------------


def test_investigate_lays_out_sessions_turns_and_error_lines(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    sessions = [_with_turns(repo)]
    for i in range(3):
        s = Session(f"pg{i}", cwd=str(repo)).user("add an endpoint")
        s.edit(f"{repo}/src/api.go").bash("go test ./...", PG_DOWN.format(n=i), exit_code=1)
        s.bash("go test ./internal/api/", "ok")
        sessions.append(s)
    out = _scan(tmp_path, sessions)
    text = render_investigate(out)
    assert "| S01 |" in text and "| S04 |" in text
    assert "> thanks. one thing though" in text
    assert "after: Bash make db-reset → declined by the human" in text
    assert "connection refused" in text
    row = next(c for c in out["commands"] if c["path"] == "go test")
    assert row["signatures"][0]["sessions"] == 3
    # three sessions of the same failure: a pattern, listed under "What to fix first"
    assert not any(r.get("evidence") == "thin" for r in row["recommendations"])
    terminal = render_terminal(out, color=False, width=200)
    assert "The tool said: `" in terminal and "connection refused" in terminal


def test_tool_said_quotes_with_double_backticks_when_the_line_has_one() -> None:
    hotspot = {"events": 2, "signatures": [{"text": "bad `x`", "events": 2, "sessions": 2}]}
    said = tool_said(hotspot, {"signals": ["command-failure"], "detail": ""})
    assert said == "The tool said: `` bad `x` `` (2 of 2 events, 2 sessions)."
    assert tool_said(hotspot, {"signals": ["user-correction"], "detail": ""}) == ""


# ---- a server is known by what it says -------------------------------------------------


def test_a_command_that_says_it_is_listening_and_times_out_is_a_server(tmp_path: Path) -> None:
    out = "Command timed out after 2m 0.0s\ntime=... level=INFO msg=listening addr=:8080"
    s = Session().user("check it")
    s.tool("Bash", {"command": "go run ./cmd/api"}, out, is_error=True)
    (failure,) = detect(s, tmp_path)
    assert failure.detail.get("server") == "1" and "never exits" in failure.summary
    t = Session().user("check it")
    t.tool("Bash", {"command": "go test ./internal/server/"}, out, is_error=True)
    (failure,) = detect(t, tmp_path)
    assert "server" not in failure.detail  # a test that hangs is not a server to background


def test_three_sessions_of_one_failure_are_not_thin_but_three_interruptions_are() -> None:
    failures = [_failure(i, f"s{i}", PG_DOWN.format(n=i)) for i in range(3)]
    for f in failures:
        f.detail.update(variant="environment", environment="service", service="PostgreSQL")
    recs = recommend.recommend(model.COMMAND, "go test", failures)
    assert recs and not any(recommend.is_thin(r) for r in recs)


# ---- what the critic found ---------------------------------------------------------------


def test_a_subagent_s_prompts_are_not_human_turns(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    main = Session("sc", cwd=str(repo)).user("look into it").edit(f"{repo}/src/a.py")
    side = Session("sc", cwd=str(repo), sidechain=True).user("search the code for X")
    side.grep("X", found=True).user("now also look at Y")
    out = _scan(tmp_path, [main, side])
    assert [s["opening"] for s in out["conversation"]] == ["look into it"]
    assert "now also look at Y" not in json.dumps(out["conversation"])


def test_when_turns_are_cut_the_latest_stay_and_the_count_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversation, "MAX_TURNS", 2)
    repo = tmp_path / "repo"
    repo.mkdir()
    s = Session("cut", cwd=str(repo)).user("start")
    for i in range(4):
        s.edit(f"{repo}/src/a.py").user(f"turn {i}")
    out = _scan(tmp_path, [s])
    (session,) = out["conversation"]
    assert [t["text"] for t in session["turns"]] == ["turn 2", "turn 3"]
    assert session["cut"] == 2
    text = render_investigate(out)
    assert "2 turns of this session left out" in text
    assert "**2 of 4 human turns are left out" in text
    assert "| 4 | start |" in text  # the table counts every turn, kept or not


def test_an_older_scan_is_not_mistaken_for_one_without_excerpts(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    out = _scan(tmp_path, [_with_turns(repo)])
    older = {k: v for k, v in out.items() if k != "conversation"}
    text = render_investigate(older)
    assert "older agent-friction" in text and "--no-excerpts" not in text
    assert "typed only the opening request" not in text
    assert "nothing is known about it" in text


def test_the_html_map_does_not_carry_what_the_humans_said(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    out = _scan(tmp_path, [_with_turns(repo)])
    assert "one thing though" not in render_html(out)


@pytest.mark.parametrize(
    "command", ["pytest tests/e2e.py", "npx jest api", "npx vitest run", "go test ./server/"]
)
def test_a_test_run_that_logs_listening_is_not_a_server(tmp_path: Path, command: str) -> None:
    out = "Command timed out after 2m 0.0s\nlistening on :8000"
    s = Session().user("run it")
    s.tool("Bash", {"command": command}, out, is_error=True)
    (failure,) = detect(s, tmp_path)
    assert "server" not in failure.detail


def test_a_secret_across_the_display_cut_is_still_redacted() -> None:
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    line = "error: auth failed " + "x" * 170 + " token " + token
    found = [_failure(i, f"s{i}", line) for i in range(2)]
    (said,) = signatures(found)
    shown = redact.one_line(said.text, SIGNATURE_CHARS)
    assert "ghp_A1b2" not in shown and len(shown) <= SIGNATURE_CHARS


def test_log_lines_fold_over_their_timestamps() -> None:
    found = [
        _failure(1, "a", "2026-11-02T09:00:12Z ERROR db: connection refused"),
        _failure(2, "b", "2026-11-05T14:31:45Z ERROR db: connection refused"),
    ]
    (said,) = signatures(found)
    assert said.events == 2


def test_one_tool_result_behind_two_findings_is_one_event() -> None:
    a = _failure(1, "a", "error: boom happened")
    b = dataclasses.replace(a, signal=signals.RETRY_LOOP, fid=2)
    assert signatures([a, b])[0].events == 1


def test_the_html_map_knows_the_same_output_signals() -> None:
    template = (
        Path(__file__).parent.parent / "src" / "agent_friction" / "report" / "template.html"
    ).read_text(encoding="utf-8")
    start = template.index("var OUTPUT_SIGNALS = [")
    listed = template[start : template.index("];", start)]
    assert sorted(re.findall(r'"([a-z-]+)"', listed)) == sorted(signals.OUTPUT_SIGNALS)


def test_tool_said_counts_against_the_events_with_output() -> None:
    hotspot = {
        "events": 12,
        "output_events": 9,
        "signals": {"command-failure": 9, "retry-loop": 3},
        "signatures": [{"text": "boom", "events": 9, "sessions": 3}],
    }
    said = tool_said(hotspot, {"signals": ["command-failure"], "detail": ""})
    assert "(9 of 9 events, 3 sessions)" in said


# ---- agent-friction's own runs -----------------------------------------------------------


def _slash(name: str) -> str:
    return f"<command-message>{name}</command-message>\n<command-name>/{name}</command-name>"


def test_a_run_of_this_tool_is_no_session_and_no_human_turn(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    alone = Session("alone", cwd=str(repo)).user(_slash("agent-friction:scan"))
    alone.bash("cat CONTRIBUTING.md", "No such file", exit_code=1).user("yes, add it")
    alone.edit(f"{repo}/.gitignore")
    mixed = Session("mixed", cwd=str(repo)).user("fix the login")
    mixed.bash("make lint", "make: ruff: No such file or directory", exit_code=2)
    mixed.user(_slash("agent-friction:fix")).read(f"{repo}/nope.md", missing=True)
    mixed.say("Which of these should I apply?").user("apply 1 and 3").edit(f"{repo}/AGENTS.md")
    mixed.user("now rename the login button").edit(f"{repo}/login.py")
    out = _scan(tmp_path, [alone, mixed])
    assert out["totals"]["sessions"] == 1
    assert out["totals"]["own_runs_excluded"] == 2
    assert out["totals"]["tool_calls"] == 2
    (session,) = out["conversation"]
    assert [t["text"] for t in session["turns"]] == ["now rename the login button"]
    assert "2 runs of agent-friction itself" in render_investigate(out)


def test_a_skill_the_agent_starts_hides_neither_the_message_nor_later_work(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    s = Session("s", cwd=str(repo)).user("fix the login").edit(f"{repo}/login.py")
    s.user("where do agents struggle here?")
    s.tool("Skill", {"skill": "agent-friction:scan"}, "ok").read(f"{repo}/x.md", missing=True)
    s.edit(f"{repo}/AGENTS.md")
    s.user("run agent-friction:fix, then implement refunds")
    s.tool("Skill", {"skill": "agent-friction:fix"}, "ok").edit(f"{repo}/CLAUDE.md")
    s.edit(f"{repo}/refund.py").bash("make test", "ok")
    out = _scan(tmp_path, [s])
    assert out["totals"]["tool_calls"] == 3
    assert [t["text"] for t in out["conversation"][0]["turns"]] == [
        "where do agents struggle here?",
        "run agent-friction:fix, then implement refunds",
    ]


def test_a_run_survives_a_model_switch_and_ends_after_a_long_silence(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    s = Session("s", cwd=str(repo)).user("work").edit(f"{repo}/a.py")
    s.user(_slash("agent-friction:scan")).user(_slash("agent-friction:fix"))
    s.user(_slash("model")).edit(f"{repo}/b.py").tick(3 * 3600)
    s.user("ok go ahead").edit(f"{repo}/c.py")
    out = _scan(tmp_path, [s])
    assert out["totals"]["own_runs_excluded"] == 2
    assert out["totals"]["tool_calls"] == 2


def test_only_runs_of_this_tool_are_named_as_the_reason(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    s = Session("s", cwd=str(tmp_path / "repo")).user(_slash("agent-friction:scan")).bash("ls", "a")
    s.save(tmp_path / "t")
    err = io.StringIO()
    argv = ["scan", str(tmp_path / "repo"), "--no-git", "-t", str(tmp_path / "t")]
    assert cli.main(argv, stdout=io.StringIO(), stderr=err) == 1
    assert "1 run of agent-friction itself" in err.getvalue()


@pytest.mark.parametrize(
    "asked",
    [
        "ok now fix the login bug in a.py",
        "Thanks! Now add a login page in a.py",
        "Both login tests fail in a.py, fix them",
        "All tests are red",
        "2 failing tests in a.py",
        "No, leave that. Instead implement the new checkout flow",
    ],
)
def test_work_asked_for_after_such_a_run_is_counted(tmp_path: Path, asked: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    s = Session("s", cwd=str(repo)).user(_slash("agent-friction:scan")).bash("ls", "a.py")
    s.say("Shall I go on with the fixes?").user(asked).edit(f"{repo}/a.py")
    s.user("No, that is wrong. Never edit a.py by hand").edit(f"{repo}/a.py", "new", "old")
    out = _scan(tmp_path, [s])
    assert out["totals"]["sessions"] == 1
    assert out["totals"]["tool_calls"] == 2
    assert out["totals"]["corrections"] == 1


def test_a_subagent_of_such_a_run_belongs_to_it(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    main = Session("s", cwd=str(repo)).user("work").edit(f"{repo}/a.py").tick(600)
    main.user(_slash("agent-friction:scan")).bash("ls", "a.py")
    before = Session("s", cwd=str(repo), sidechain=True).user("look").grep("X").tick(700)
    during = Session("s", cwd=str(repo), sidechain=True).tick(700).user("look").grep("Y")
    assert _scan(tmp_path, [main, before, during])["totals"]["tool_calls"] == 2


def test_other_commands_and_skills_are_work(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    s = Session("s", cwd=str(repo)).user(_slash("deploy")).edit(f"{repo}/a.py")
    s.tool("Skill", {"skill": "pdf"}, "ok")
    out = _scan(tmp_path, [s])
    assert out["totals"]["own_runs_excluded"] == 0
    assert out["totals"]["tool_calls"] == 2


# ---- what the evidence says --------------------------------------------------------------


def test_every_session_is_heard_when_turns_are_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversation, "MAX_TURNS", 5)
    repo = tmp_path / "repo"
    repo.mkdir()
    sessions = []
    for n in range(2):
        s = Session(f"s{n}", cwd=str(repo)).user("start")
        s.reject("Bash", {"command": "git push"}, f"do not push {n}")
        for i in range(3):
            s.edit(f"{repo}/src/a.py").user(f"turn {i}")
        sessions.append(s)
    out = _scan(tmp_path, sessions)
    assert [[t["text"] for t in s["turns"]] for s in out["conversation"]] == [
        ["do not push 0", "turn 2"],
        ["do not push 1", "turn 1", "turn 2"],
    ]


def test_more_sessions_than_turns_to_list_do_not_silence_all_of_them() -> None:
    counts = [1] * (conversation.MAX_TURNS + 1)
    rooms = conversation._rooms(counts, [int(i == 0) for i in range(len(counts))])
    assert sum(rooms) == conversation.MAX_TURNS
    assert rooms[0] == 1  # the human stopped the agent there
    assert rooms[1] == 0  # the oldest of the others


def test_no_refusal_is_dropped_while_thanks_are_listed() -> None:
    rooms = conversation._rooms([50, *[10] * 99], [50, *[0] * 99])
    assert rooms[0] == 50
    assert sum(rooms) == conversation.MAX_TURNS


def test_a_command_without_output_ran_and_a_search_without_output_found_nothing(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    s = Session("s", cwd=str(repo)).user("go").bash("git push origin fix", "").grep("foo")
    s.user("I told you not to push")
    (turn,) = _scan(tmp_path, [s])["conversation"][0]["turns"]
    assert turn["after"][0] == "Bash git push origin fix → ok (no output)"
    assert turn["after"][1].endswith("→ nothing found")


def test_different_exceptions_are_not_one_error_line(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    sessions = []
    for i, error in enumerate(("KeyError: 'DB'", "ValueError: bad row", "TypeError: seed()")):
        trace = f'Traceback (most recent call last):\n  File "seed.py", line 9, in main\n{error}'
        sessions.append(
            Session(f"s{i}", cwd=str(repo)).user("seed").bash("python seed.py", trace, exit_code=1)
        )
    text = render_investigate(_scan(tmp_path, sessions))
    assert "`Traceback (most recent call last):`" not in text
    for error in ("KeyError: 'DB'", "ValueError: bad row", "TypeError: seed()"):
        assert error in text


def test_the_plugin_names_its_own_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    out = _scan(tmp_path, [_with_turns(repo)])
    assert "agent-friction scan -f json" in render_prompt(out)
    monkeypatch.setenv("AGENT_FRICTION_PLUGIN", "1")
    assert "agent-friction scan -f json" not in render_prompt(out)
    assert "/agent-friction:compare" in render_prompt(out)
    assert "agent-friction show" not in render_terminal(out)


# ---- agent-friction check ----------------------------------------------------------------


@pytest.fixture
def checked(tmp_path: Path) -> tuple[dict[str, Any], Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Makefile").write_text("lint:\n\tbin/ruff check\n")
    sessions = []
    for i in range(3):
        s = Session(f"s{i}", cwd=str(repo), start=T0 + timedelta(days=i)).user("go")
        s.bash("make lint", "make: bin/ruff: No such file or directory", exit_code=2)
        if i == 1:
            s.edit(f"{repo}/a.py").user("we never use floats for money here")
        sessions.append(s)
    return _scan(tmp_path, sessions), repo


GOOD = """\
Scan: .agent-friction/scan-1.json

## 1. `make lint` calls a linter nothing installs

**Seen in:** at least S01, S02, S03 (3 of 3 sessions)
**What happens:** `Makefile:2` runs `bin/ruff`.
**Evidence:** `make: bin/ruff: No such file or directory`; "we never use floats … money here" (S02)
**Fix:**
- "always run make setup before make lint" in AGENTS.md
"""


def test_a_correct_diagnosis_passes(checked: tuple[dict[str, Any], Path]) -> None:
    problems, cited = check_diagnosis(GOOD, *checked, Path("x/scan-1.json"))
    assert problems == []
    assert cited == ["line 6: Makefile:2 is: bin/ruff check"]


@pytest.mark.parametrize(
    ("old", "new", "says"),
    [
        ("scan-1.json", "scan-0.json", "not from"),
        ("3 of 3 sessions", "3 of 4 sessions", "the scan has 3"),
        ("S01, S02, S03 (3", "S01, S02 (3", "it lists 2"),
        ("S01, S02, S03 (3", "S01, S02, S09 (3", "no session S09"),
        ("Makefile:2", "Makefile:20", "the file has 2 lines"),
        ("`Makefile:2`", "`tools/lint.mk:2`", "there is no tools/lint.mk"),
        ("never use floats", "do not use floats", "word for word"),
        ("**Fix:**", '"never remove any\nof the migrations"\n**Fix:**', "word for word"),
        ("**Fix:**", "„niemals Migrationen löschen“\n**Fix:**", "word for word"),
        ("**Fix:**", "> never remove the migrations\n\n**Fix:**", "word for word"),
        ("**Fix:**", "Failed 99 times.\n**Fix:**", "at most 3 events"),
        ("**Fix:**", "12 events in 3 sessions.\n**Fix:**", "no count in the evidence"),
        ("**Fix:**", "It cost 40 minutes lost.\n**Fix:**", "no time in the evidence"),
        ("S01, S02, S03 (3 of 3 sessions)", "S01, S9 (1 of 3 sessions)", "no session label"),
        ("**Fix:**", "**Cost so far:** 9.9k tokens\n**Fix:**", "no count in the evidence"),
    ],
)
def test_a_slip_in_a_diagnosis_is_named(
    checked: tuple[dict[str, Any], Path], old: str, new: str, says: str
) -> None:
    assert old in GOOD
    problems, _ = check_diagnosis(GOOD.replace(old, new), *checked, Path("x/scan-1.json"))
    assert len(problems) == 1
    assert says in problems[0]


@pytest.mark.parametrize(
    "true",
    [
        "Failed 3 times.",
        "3 events in 3 sessions.",
        "Printed in 3 events / 3 sessions.",
        "It calls api.example.com:443.",
        "Uses S3.",
        '"we never use\nfloats for money here" (S02)',
        'The Makefile runs "bin/ruff check".',
        "`git log --oneline -3 Makefile` shows it.",
    ],
)
def test_true_statements_raise_no_alarm(checked: tuple[dict[str, Any], Path], true: str) -> None:
    text = GOOD.replace("**Fix:**", f"{true}\n**Fix:**")
    assert check_diagnosis(text, *checked, Path("x/scan-1.json"))[0] == []


def test_a_session_without_the_problem_is_not_one_it_was_seen_in(
    checked: tuple[dict[str, Any], Path],
) -> None:
    result, repo = copy.deepcopy(checked[0]), checked[1]
    for item in result["commands"]:
        item["score_detail"]["sessions"] = item["score_detail"]["sessions"][:2]
    (problem,) = check_diagnosis(GOOD, result, repo)[0]
    assert "nothing in S03 for make lint" in problem


def test_words_said_in_another_session_are_named(checked: tuple[dict[str, Any], Path]) -> None:
    text = '## 1. Money\n\n**Seen in:** S01\n**Evidence:** "we never use floats for money here"\n'
    (problem,) = check_diagnosis(text, *checked)[0]
    assert "was said in S02" in problem


def test_a_reference_never_leaves_the_repository(checked: tuple[dict[str, Any], Path]) -> None:
    result, repo = checked
    (repo.parent / "secret.txt").write_text("hunter2\n")
    problems, cited = check_diagnosis("see `../secret.txt:1`\n", result, repo)
    assert "hunter2" not in "".join(problems + cited)


def test_a_cited_secret_is_not_printed(checked: tuple[dict[str, Any], Path]) -> None:
    result, repo = checked
    (repo / "settings.py").write_text('DB_PASSWORD = "Tr0ub4dor-hunter2"\n')
    _, (cited,) = check_diagnosis("see `settings.py:1`\n", result, repo)
    assert "hunter2" not in cited


def test_check_on_the_command_line(
    checked: tuple[dict[str, Any], Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    result, repo = checked
    scan, note = tmp_path / "scan-1.json", tmp_path / "d.md"
    scan.write_text(json.dumps(result))
    note.write_text(GOOD, encoding="utf-8")
    argv = ["check", str(note), "--from", str(scan), "--repo", str(repo)]
    assert cli.main(argv) == 0
    assert "nothing wrong found" in capsys.readouterr().out
    note.write_text(GOOD.replace("3 of 3", "2 of 3"), encoding="utf-8")
    assert cli.main(argv) == 3
    assert "1 statement to correct" in capsys.readouterr().out
    scan.write_text(json.dumps({k: v for k, v in result.items() if k != "conversation"}))
    assert cli.main(argv) == 1
    assert "no transcript text" in capsys.readouterr().err
