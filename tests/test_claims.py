"""Statements the reports make about sessions must be true of those sessions.

Each test pairs a claim with the nearest situation in which it would be false: "flaky"
where something else ran the second time, "nothing changed" after a subagent's edit, "the
same job" for a weaker check.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agent_friction import attribution, conversation, recommend, signals
from agent_friction.compare import compare, render_compare
from agent_friction.engine import AnalyzeOptions, analyze
from tests.builders import Session

RED = "FAILED tests/test_a.py::test_x - assert 1 == 2\n1 failed, 3 passed in 0.5s"
GREEN = "4 passed in 0.4s"
A, B = "/repo/src/a.py", "/repo/load/warehouse.py"


def rows(tmp_path: Path, act: Callable[[Session], Any], count: int = 4) -> dict[str, Any]:
    files = []
    for i in range(count):
        s = Session(f"s{i}", cwd="/repo").user("go")
        act(s)
        files.append(s.save(tmp_path / f"s{i}"))
    return analyze(AnalyzeOptions(repo=Path("/repo"), transcripts=files, include_git=False))


def advice(result: dict[str, Any]) -> list[str]:
    items = result["commands"] + result["hotspots"]
    return [r["title"] for item in items for r in item["recommendations"]]


# ---- "looks flaky" -----------------------------------------------------------------------

CARGO = "test a::tests::eta ... FAILED\n\ntest result: FAILED. 9 passed; 1 failed; 0 ignored"
CARGO_OK = "test result: ok. 9 passed; 0 failed; 0 ignored"


@pytest.mark.parametrize(
    ("red", "said", "green", "passed"),
    [
        ("cargo test --workspace", CARGO, "cargo test -p other", CARGO_OK),
        ("cargo test", CARGO, "cargo test --exclude core", CARGO_OK),
        ("pytest", RED, "pytest --deselect tests/test_a.py::test_x", "3 passed, 1 deselected"),
        ("pytest", RED, "pytest --ignore=tests/test_a.py", "3 passed"),
        ("mvn test", "Tests run: 9, Failures: 1\n1 failed", "mvn test -pl core", "BUILD SUCCESS"),
        ("pytest -n 4", RED, "pytest -p no:xdist", GREEN),
    ],
)
def test_a_run_of_something_else_is_not_a_rerun(
    tmp_path: Path, red: str, said: str, green: str, passed: str
) -> None:
    result = rows(tmp_path, lambda s: s.bash(red, said, exit_code=1).bash(green, passed))
    assert not [t for t in advice(result) if "flaky" in t]


def test_the_same_run_again_still_is(tmp_path: Path) -> None:
    for n, green in enumerate(("pytest", "pytest -v --tb=short", "pytest -q --no-header")):
        result = rows(
            tmp_path / str(n), lambda s, g=green: s.bash("pytest", RED, exit_code=1).bash(g, GREEN)
        )
        assert advice(result) == ["`pytest` looks flaky"], green


@pytest.mark.parametrize(
    "between",
    [
        lambda s: s.tool("Task", {"prompt": "fix it", "subagent_type": "general-purpose"}, "Fixed"),
        lambda s: s.tool("mcp__serena__replace_symbol_body", {"relative_path": "a.py"}, "OK"),
        lambda s: s.user("i fixed the import in a.py, run it again"),
        lambda s: s.user("ok, try once more"),  # what they did meanwhile is not recorded
    ],
)
def test_nothing_changed_needs_nothing_to_have_changed(
    tmp_path: Path, between: Callable[[Session], Any]
) -> None:
    def act(s: Session) -> None:
        s.bash("pytest", RED, exit_code=1)
        between(s)
        s.bash("pytest", GREEN)

    assert not [t for t in advice(rows(tmp_path, act)) if "flaky" in t]


def test_an_agent_that_only_looks_changes_nothing(tmp_path: Path) -> None:
    def act(s: Session) -> None:
        s.bash("pytest", RED, exit_code=1)
        s.tool("Task", {"prompt": "where is it", "subagent_type": "Explore"}, "in a.py")
        s.tool("mcp__github__get_file_contents", {"path": "a.py"}, "x")
        s.bash("pytest", GREEN)

    assert advice(rows(tmp_path, act)) == ["`pytest` looks flaky"]


@pytest.mark.parametrize(
    ("line", "edits"),
    [
        ("(Get-Content a.cs) -replace 'a','b' | Set-Content src\\a.cs", True),
        ("Move-Item src\\a.cs src\\b.cs", True),
        ("Get-Content src\\a.cs", False),
        ("dotnet build | Out-File build.log", False),
        ("Remove-Item $tmp", False),
    ],
)
def test_cmdlets_that_write_are_edits(line: str, edits: bool) -> None:
    assert attribution.is_shell_edit(attribution.parse_command(line), line) is edits


# ---- "the same job" ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failed", "other", "same"),
    [
        ("make lint", "go vet", False),
        ("npx eslint", "npx biome", False),
        ("golangci-lint run", "make lint", True),
        ("npm run test:e2e", "npm test", False),
        ("npm test", "npm run test:unit", False),
        ("npm run test:e2e", "npm run e2e", True),
        ("pytest", "make test", True),
        ("pytest", "uv run pytest", True),
    ],
)
def test_a_weaker_check_is_not_the_same_job(failed: str, other: str, same: bool) -> None:
    assert attribution.does_same_job(failed, other) is same


def test_the_projects_own_launcher_is_no_typo(tmp_path: Path) -> None:
    pairs = (
        ("gradle build", "./gradlew build", "./gradlew"),
        ("mvn test", "./mvnw test", "./mvnw"),
        ("docker-compose up -d", "docker compose up -d", "docker compose"),
    )
    for n, (old, new, name) in enumerate(pairs):
        program = old.split()[0]
        result = rows(
            tmp_path / str(n),
            lambda s, o=old, w=new, p=program: s.bash(
                o, f"/bin/bash: line 1: {p}: command not found", exit_code=127
            ).bash(w, "ok"),
        )
        assert advice(result) == [f"Tell agents to use `{name}`"]


def test_build_tasks_are_commands_of_their_own() -> None:
    key = attribution.normalize_command
    assert key("./gradlew spotlessCheck --info") == "gradlew spotlessCheck"
    assert key("./gradlew :app:integrationTest") == "gradlew :app:integrationTest"
    assert key("./gradlew -p sub test") == key("./gradlew test") == "gradlew test"
    assert key("./mvnw -q -pl core verify") == "mvnw verify"


def test_a_setup_step_keeps_the_packages_it_installed() -> None:
    def label(line: str) -> str:
        return attribution.setup_label(attribution.parse_command(line).steps[0])

    assert label("npm install lodash") == "npm install lodash"
    assert label("pip install -U 'uvicorn[standard]>=0.3' rich") == (
        "pip install uvicorn[standard]>=0.3 rich"
    )
    assert label("npm install") == "npm install" and label("npm ci") == "npm ci"
    assert label("pip install -r requirements.txt") == "pip install"
    assert label("pip install -e .") == "pip install"
    assert label("npm install --prefix web") == "npm install"


def test_unrelated_installs_do_not_add_up_to_a_setup_step(tmp_path: Path) -> None:
    names = iter(("left-pad", "lodash", "zod", "ky"))
    missing = "Error: Cannot find module 'x'"

    def act(s: Session) -> None:
        s.bash("npm test", missing, exit_code=1).bash(f"npm install {next(names)}", "added 1")
        s.bash("npm test", "Tests: 4 passed, 4 total")

    assert not [t for t in advice(rows(tmp_path, act)) if "setup" in t]


# ---- what a human said -------------------------------------------------------------------


def test_never_mind_forbids_nothing(tmp_path: Path) -> None:
    push = {"command": "git push origin main"}
    for n, (reason, forbids) in enumerate(
        (("never mind the push, write tests", False), ("never push from here", True))
    ):
        result = rows(tmp_path / str(n), lambda s, r=reason: s.reject("Bash", push, r))
        pasted = [r for c in result["commands"] for r in c["recommendations"] if "deny" in r]
        assert bool(pasted) is forbids


def test_comments_are_only_advised_where_a_file_can_hold_one() -> None:
    def said(path: str, facts: recommend.FileFacts | None = None) -> str:
        from tests.test_recommend import finding

        found = [finding(signals.USER_CORRECTION, f"s{i}", quote="no, leave it") for i in range(2)]
        recs = recommend.recommend("file", path, found, facts)
        return " ".join(str(r["detail"]) for r in recs if r["id"] == "write-down-the-rule")

    assert "a comment at the top of the file" in said("src/a.py")
    assert "a comment" not in said("config/app.json") and "AGENTS.md" in said("config/app.json")


def test_a_correction_goes_to_the_file_its_words_name(tmp_path: Path) -> None:
    def scanned(text: str, where: str) -> list[str]:
        result = rows(
            tmp_path / where,
            lambda s: s.edit(B).edit(A).say("Done.").user(text).edit(B, "x", "y").edit(A, "x", "y"),
            1,
        )
        return sorted(h["path"] for h in result["hotspots"])

    assert scanned("No, the warehouse change drops rows", "one") == ["load/warehouse.py"]
    assert scanned("No, that drops rows", "both") == ["load/warehouse.py", "src/a.py"]


def test_reports_say_that_the_correction_count_is_a_minimum(tmp_path: Path) -> None:
    from agent_friction.report.html import render_html
    from agent_friction.report.markdown import render_markdown
    from agent_friction.report.terminal import render_terminal

    result = rows(tmp_path, lambda s: s.edit(A))
    for render in (render_terminal, render_markdown, render_html):
        assert "counted only when plainly worded, in English" in render(result)
    result["totals"]["human_messages"] = 0
    assert "plainly worded" not in render_markdown(result)


# ---- how a call ended --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "output", "ending"),
    [
        ("pytest | tail -3", RED, "failed (exit status hidden by the rest of the line)"),
        ("pytest | tail -3", GREEN, "ok"),
        ("./run.sh | tail -3", "bye", "ended (exit status hidden)"),
        ("pytest", GREEN, "ok"),
        ("grep x a.py | head", "x", "ok"),
    ],
)
def test_the_conversation_does_not_call_a_masked_failure_ok(
    tmp_path: Path, command: str, output: str, ending: str
) -> None:
    result = rows(tmp_path, lambda s: s.bash(command, output).user("and now?"), 1)
    (turn,) = result["conversation"][0]["turns"]
    assert turn["after"] == [f"Bash {command} → {ending}"]
    assert conversation.MAX_TURNS > 0


def test_a_hidden_environment_failure_is_seen(tmp_path: Path) -> None:
    said = "│ Error: No valid credential sources found"
    result = rows(tmp_path, lambda s: s.bash("terraform plan | tail -5", said))
    assert advice(result) == ["Say how `terraform plan` gets its credentials"]
    # words in a listing are no failure
    quiet = rows(tmp_path / "q", lambda s: s.bash("./docs.sh | tail -5", "run `gh auth login`"))
    assert advice(quiet) == []


def test_windows_builds_say_what_stopped_them(tmp_path: Path) -> None:
    lock = 'error MSB3027: Could not copy "a.exe". The file is locked by: "Api (18244)"'
    result = rows(tmp_path / "l", lambda s: s.bash("dotnet build", lock, exit_code=1))
    assert advice(result) == ["Say what to stop before `dotnet build`"]
    chain = "The token '&&' is not a valid statement separator in this version."
    result = rows(tmp_path / "c", lambda s: s.bash("cd x && dotnet build", chain, exit_code=1))
    assert advice(result) == ["Windows PowerShell has no `&&`"]


def test_a_longer_run_that_finished_is_not_time_lost(tmp_path: Path) -> None:
    def act(s: Session) -> None:
        s.bash("pytest", "Command timed out after 2m 0.0s", exit_code=143)
        s.bash("pytest", GREEN, took=600)

    (row,) = rows(tmp_path, act, 2)["commands"]
    assert row["est_minutes_lost"] < 2


# ---- compare -----------------------------------------------------------------------------


def _pair(tmp_path: Path, failing: int, line: str = "pytest") -> tuple[Any, Any]:
    unset = "django.core.exceptions.ImproperlyConfigured: settings are not configured."

    def scan(name: str, fails: int, command: str) -> dict[str, Any]:
        count = iter(range(8))

        def act(s: Session) -> None:
            if next(count) < fails:
                s.bash(command, unset, exit_code=4)
            s.bash("make test", GREEN)

        return rows(tmp_path / name, act, 8)

    return scan("before", 6, "pytest"), scan("after", failing, line)


def test_fewer_sessions_hitting_the_old_command_is_an_improvement(tmp_path: Path) -> None:
    before, after = _pair(tmp_path, 1)
    (change,) = [c for c in compare(before, after) if c.path == "pytest"]
    assert change.status == "improved" and change.replaced_by == "make test"
    text = render_compare(before, after, [change])
    assert "1 friction event in 8 sessions, down from 6 in 8" in text
    # as many as before: no change, whatever else ran
    assert {c.status for c in compare(before, copy.deepcopy(before))} == {"unchanged"}


def test_the_old_problem_under_another_launcher_is_not_replaced(tmp_path: Path) -> None:
    before, after = _pair(tmp_path, 6, "python -m pytest")
    (change,) = [c for c in compare(before, after) if c.path == "pytest"]
    assert (change.status, change.renamed_to) == ("inactive", "python -m pytest")
    assert "but `python -m pytest` was, and it failed" in render_compare(before, after, [change])
