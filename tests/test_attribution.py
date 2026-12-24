from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agent_friction import attribution
from agent_friction.attribution import (
    PathResolver,
    command_role,
    is_aggregate_check,
    is_replacement,
    is_setup_command,
    normalize_command,
    objectionable_step,
    parse_command,
    path_candidates,
    public_key,
)

needs_symlinks = pytest.mark.skipif(sys.platform == "win32", reason="needs symlink privileges")

# The POSIX-style literals below are deliberate: transcripts are data, and the resolver
# is purely lexical, so they must behave the same on Windows and macOS runners.


@pytest.fixture
def resolver() -> PathResolver:
    return PathResolver(Path("/work/repo"), home="/home/dev")


def test_absolute_paths_inside_and_outside(resolver: PathResolver) -> None:
    assert resolver.resolve("/work/repo/src/a.py") == "src/a.py"
    assert resolver.resolve("/work/repo") == ""
    assert resolver.resolve("/work/repo-other/src/a.py") is None
    assert resolver.resolve("/etc/passwd") is None
    assert resolver.resolve("/work/repo/../secrets.txt") is None


def test_relative_paths_use_cwd_then_repo_root(resolver: PathResolver) -> None:
    assert resolver.resolve("src/a.py") == "src/a.py"
    assert resolver.resolve("./src/../src/a.py") == "src/a.py"
    assert resolver.resolve("a.py", cwd="/work/repo/pkg") == "pkg/a.py"
    assert resolver.resolve("../a.py", cwd="/work/repo/pkg") == "a.py"
    assert resolver.resolve("../../a.py", cwd="/work/repo/pkg") is None
    assert resolver.resolve("a.py", cwd="/somewhere/else") is None


def test_home_git_dir_and_junk(resolver: PathResolver) -> None:
    home = PathResolver(Path("/home/dev/proj"), home="/home/dev")
    assert home.resolve("~/proj/x.py") == "x.py"
    assert resolver.resolve("/work/repo/.git/config") is None
    assert resolver.resolve("/work/repo/.github/ci.yml") == ".github/ci.yml"
    for junk in (None, "", "   ", "a\nb", "x" * 5000, "nul\0byte"):
        assert resolver.resolve(junk) is None


def test_windows_paths_do_not_crash_and_can_match() -> None:
    win = PathResolver(Path("/work/repo"), extra_roots=[r"C:\Users\dev\repo"])
    assert win.resolve(r"C:\Users\dev\repo\src\a.py") == "src/a.py"
    assert win.resolve(r"C:\Users\dev\other\a.py") is None
    assert win.resolve(r"src\a.py", cwd=r"C:\Users\dev\repo") == "src/a.py"
    assert win.resolve(r"D:\x\y.py") is None
    assert win.contains(r"C:\Users\dev\repo\sub")


def test_drive_letter_case_and_mixed_separators() -> None:
    win = PathResolver(Path("/unused"), extra_roots=["c:\\Users\\dev\\repo"])
    assert win.resolve("C:/Users/dev/repo/src/a.py") == "src/a.py"
    assert win.resolve("c:\\Users\\dev\\repo\\src/b.py") == "src/b.py"
    assert win.resolve("..\\repo\\x.py", cwd="C:\\Users\\dev\\repo") == "x.py"
    assert win.resolve("C:\\Users\\dev\\repo2\\a.py") is None


def test_real_directories_resolve_on_this_platform(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    res = PathResolver(repo)
    assert res.resolve(str(repo / "pkg" / "a.py")) == "pkg/a.py"
    assert res.resolve("a.py", cwd=str(repo / "pkg")) == "pkg/a.py"
    assert res.resolve(str(tmp_path / "other" / "a.py")) is None
    assert res.contains(str(repo / "pkg")) and not res.contains(str(tmp_path))


def test_parse_command_flags_inspection() -> None:
    for command in ("sed -n 1,5p a.py", "git log -3", "cat a | wc -l", "git diff | grep x"):
        assert parse_command(command).inspection, command
    for command in ("sed -i s/a/b/ a.py", "git commit -m x", "pytest", "git stash pop"):
        assert not parse_command(command).inspection, command
    # exit-status probes ask a question; "no" is an answer, not a failure
    for command in (
        "command -v docker",
        "type docker",
        "hash docker 2>/dev/null",
        "pgrep -f vite",
        "lsof -i :3000",
        "gh pr view",
        "gh pr checks 12",
        "pip show requests",
        "npm ls left-pad",
        "git diff --quiet",
        "git diff --exit-code",
        "git merge-base --is-ancestor a b",
        "git check-ignore -q build",
        "git rev-parse --verify feature",
        "test -f x",
        "[ -d node_modules ]",
    ):
        assert parse_command(command).inspection, command
    assert parse_command("command -v docker").key == "command"
    assert parse_command("command docker ps -q").key == "docker ps"


def test_extra_roots_and_nested_worktree_win() -> None:
    res = PathResolver(Path("/work/repo"), ["/work/repo/.claude/worktrees/feat", "/old/place"])
    assert res.resolve("/work/repo/.claude/worktrees/feat/src/a.py") == "src/a.py"
    assert res.resolve("/old/place/src/a.py") == "src/a.py"
    assert res.contains("/old/place/sub") and not res.contains("/tmp") and res.contains(None)


@needs_symlinks
def test_no_symlink_resolution_of_targets(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "outside.txt").write_text("x")
    (repo / "link.txt").symlink_to(tmp_path / "outside.txt")
    assert PathResolver(repo).resolve(str(repo / "link.txt")) == "link.txt"


@needs_symlinks
def test_symlinked_repo_root_matches_both_spellings(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    res = PathResolver(link)
    assert res.resolve(str(real / "a.py")) == "a.py"
    assert res.resolve(str(link / "a.py")) == "a.py"


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("npm test", "npm test"),
        ("npm test -- foo", "npm test"),
        ("CI=1 NODE_ENV=test npm test", "npm test"),
        ("npm run test:unit -- --watch", "npm run test:unit"),
        ("cd /repo && pytest tests/a.py -x 2>&1 | tail -20", "pytest"),
        ("/home/u/.venv/bin/pytest -q", "pytest"),
        (".venv/bin/python scripts/gen.py --all", "python scripts/gen.py"),
        ("python3 -m pytest -k x", "python -m pytest"),
        ("python3.12 manage.py migrate", "python manage.py migrate"),
        ("python -c 'print(1)'", "python <inline>"),
        ("uv run pytest tests/", "uv run pytest"),
        ("./scripts/build.sh --fast", "scripts/build.sh"),
        ('git commit -m "fix; a && b | c"', "git commit"),
        ("docker compose up -d", "docker compose up"),
        ("source .venv/bin/activate && make lint", "make lint"),
        ("timeout 30 cargo test some_filter", "cargo test"),
        ("sudo env FOO=1 make install", "make install"),
        ("go test ./...", "go test"),
        ("cat <<'EOF' > x.txt\nrm -rf / && boom\nEOF", "cat"),
        ("make build > out.log 2> err.log", "make build"),
        ("npm run build; npm test -- x", "npm test"),  # the last statement sets the exit code
        ("mkdir -p out && pytest tests/x.py", "pytest"),
        ("touch x && uv pip install -e . && python -m pytest | tail -5", "python -m pytest"),
        ("uv pip install -e .", "uv pip install"),
        ("npm ci && npm run build && npm test", "npm test"),
        ("make build && echo ok", "make build"),
        ("cd api && git status", "git status"),
        ("rm -rf dist && mkdir dist", "mkdir"),  # nothing significant: last real command
        ("make a\nmake b && echo ok", "make b"),
        ("rm -rf build", "rm"),
        ("export A=1", "export"),
        ("# just a comment", ""),
        ("", ""),
        ("FOO=1", ""),
        ("echo 'unbalanced", "echo"),
        # options before the subcommand, with and without a value
        ("make -j4 test", "make test"),
        ("FOO=1 make -j 4 -f build/Makefile test", "make test"),
        ("git -C /repo -c user.name=x commit -m 'x'", "git commit"),
        ("pnpm --filter web test", "pnpm test"),
        ("kubectl -n prod get pods", "kubectl get"),
        ("terraform -chdir=infra plan", "terraform plan"),
        ("cargo +nightly test", "cargo test"),
        ("mvn -q test", "mvn test"),
        # heredoc bodies are data, not commands
        ("cat <<EOF > x.py\nimport y\nEOF\npython x.py", "python x.py"),
        ("cat > t.sh <<-'END'\n\tnpm run nope\n\tEND\nnpm run build", "npm run build"),
        ("python - <<'PY'\nimport os\nos.system('rm -rf x')\nPY", "python <stdin>"),
        ("python3 <<EOF\nprint(1)\nEOF", "python"),
        ("ruff check --fix .", "ruff check"),
        ("ruff format --check .", "ruff format"),
        # control flow, subshells and nested shells are looked through
        ("if ! make lint; then exit 1; fi", "make lint"),
        ("if pytest; then echo ok; fi", "pytest"),
        ("for f in a b; do pytest $f; done", "pytest"),
        ("while ! nc -z localhost 5432; do sleep 1; done; make migrate", "make migrate"),
        ("(cd api && pytest)", "pytest"),
        ("bash -c 'pytest'", "pytest"),
        ('sh -c "cd api && cargo test --all"', "cargo test"),
        ("xargs pytest", "pytest"),
        ("time make test", "make test"),
        ("nohup npm start &", "npm start"),
        # pipelines and lists are named after the significant program, not the last word
        ("echo hi | python -m json.tool", "python -m json.tool"),
        ("pytest || true", "pytest"),
        ("pytest; echo done", "pytest"),
        ("timeout 60 pytest -k foo 2>&1 | tail -5", "pytest"),
        ("grep -rn foo src | head", "grep"),
        ("ls | wc -l", "ls"),
        # only allowlisted tools keep a subcommand; one more word only after a runner/group
        ("poetry run python -m pytest", "poetry run python -m pytest"),
        ("bundle exec rspec spec/a_spec.rb", "bundle exec rspec"),
        ("gh pr create --title x", "gh pr create"),
        ("git stash pop", "git stash pop"),
        ("docker compose run web pytest", "pytest"),
        ("docker compose exec -T web npm test", "npm test"),
        ("docker exec -it shop_web_1 python manage.py migrate", "python manage.py migrate"),
        ("docker compose exec web", "docker compose exec"),
        ("docker run --rm img pytest", "docker run"),
        ("kubectl exec -n prod deploy/web -c app -- pytest -q", "pytest"),
        ("docker run --rm -it registry.corp/img pytest", "docker run"),
        ("kubectl exec pod-1 -- ls", "ls"),
        ("kubectl exec pod-1", "kubectl exec"),
        ("yarn workspace web test", "yarn test"),
        ("yarn workspace packages/web run build", "yarn run build"),
        ("yarn workspace @acme/web test", "yarn workspace @acme/web test"),
        ("pnpm --filter=web test", "pnpm test"),
        ("pnpm -F web test", "pnpm test"),
        ("pip3 install requests", "pip install"),
        ("pip3.12 install requests", "pip install"),
        ("pip install requests", "pip install"),
        ("pipx install ruff", "pipx install"),
        ("aws s3 cp secret-bucket/x .", "aws s3"),
        ("tox -e py312", "tox"),
        # anything else is the executable alone: arguments are never part of a key
        ("./run hunter2pass", "run"),
        ("mytool acmecorp-merger-codename --flag", "mytool"),
        ("deploy prod-eu-1", "deploy"),
        ("ssh prod-host-17 uptime", "ssh"),
        ("psql -h db.internal -U admin shop", "psql"),
        ("mysql -uroot -phunter2 shop", "mysql"),
        ("curl -H 'Cookie: sid=abc' https://x.test", "curl"),
        ("scripts/release.sh v1.2.3-internal", "scripts/release.sh"),
        # a wrapper's own options and their values are not the command
        ("sudo -u alice pytest", "pytest"),
        ("xargs -n 1 pytest", "pytest"),
        ("find . -name '*.py' | xargs -n 1 -P 4 pytest", "pytest"),
        ("timeout -s KILL 30 make test", "make test"),
        ("env -u FOO BAR=1 npm test", "npm test"),
        ("nice -n 10 cargo build", "cargo build"),
        ("watch -n 5 make test", "make test"),
        ("uv run --group dev pytest", "uv run pytest"),
        ("uv run --with rich --python 3.12 python -m pytest", "uv run python -m pytest"),
        ("npx -p typescript tsc", "npx tsc"),
        ("docker compose -f ci.yml up", "docker compose up"),
        # a key never holds a number or anything the redactor would mask
        ("make 2", "make"),
        ("python 0123456789abcdef0123456789abcdef0123.py", "python"),
        ("npm run sk-ant-" + "api03-" + "a" * 36, "npm run"),
        ("bob@corp.test --help", ""),
    ],
)
def test_normalize_command(command: str, key: str) -> None:
    assert normalize_command(command) == key


def test_parse_command_reports_programs_and_tokens() -> None:
    parsed = parse_command("cat notes/x.md; cd sub && git diff --stat src/a.py | grep foo")
    assert (parsed.key, parsed.program, parsed.last_program) == ("git diff", "git", "grep")
    # only the arguments of the command the line is named after: no notes/x.md, "sub" or "foo"
    assert parsed.tokens == ("diff", "--stat", "src/a.py")
    assert [(s.key, s.significant) for s in parsed.steps] == [
        ("cat", False),
        ("cd", False),
        ("git diff", False),
        ("grep", False),
    ]
    assert parsed.inspection


def test_path_candidates() -> None:
    words = ["pytest", "tests/test_a.py::test_x", "-k", "foo", "--cov=src/pkg", "app.py:12"]
    words += ["'my", "dir/b.py'", "-v"]
    assert path_candidates(words) == ["tests/test_a.py", "src/pkg", "app.py", "dir/b.py"]
    assert path_candidates(["(see", "src/a.py).", "`b.py`,", "plain", "-x.y"]) == [
        "src/a.py",
        "b.py",
    ]


def test_keys_of_unknown_tools_never_contain_arguments() -> None:
    for tool in ("mytool", "./run", "tools/deploy", "frobnicate", "acme-cli"):
        for args in ("hunter2pass", "sub command", "--token abc login", "prod eu-1 --force"):
            key = normalize_command(f"{tool} {args}")
            assert key == tool.removeprefix("./"), (tool, args, key)


def test_objectionable_step() -> None:
    def pick(command: str, reason: str = "") -> str:
        step = objectionable_step(parse_command(command), reason)
        return step.key if step else ""

    chain = "rm -rf migrations/versions && alembic revision --autogenerate"
    assert parse_command(chain).key == "alembic revision"
    assert pick(chain) == "rm"  # the destructive step
    assert pick(chain, "don't run alembic by hand") == "alembic revision"  # named in the reason
    assert pick("cd api && git add -A && git push --force") == "git push"
    assert pick("cat Makefile && npm run build && npm test") == "npm run build"  # first to act
    assert pick("ls && cat x") == "cat"  # nothing but inspection: the line's own key
    assert pick("cd api && make test", "wrong directory, cd elsewhere") == "make test"
    assert pick("") == ""


@pytest.mark.parametrize(
    ("key", "public"),
    [
        ("pytest", "pytest"),
        ("python -m pytest", "python -m pytest"),
        ("npm run test:unit", "npm run test:unit"),
        ("make test", "make test"),
        ("uv run pytest", "uv run pytest"),
        ("git commit", "git commit"),
        ("docker compose up", "docker compose up"),
        ("python deploy_acme_customer.py", "python <script:93d162>"),
        ("make deploy-customer-acme", "make <target:37bd73>"),
        ("npm run deploy:acme-prod", "npm run <target:f16a85>"),
        ("uvx internal-tool-acme", "uvx <target:b0d558>"),
        ("python -m acme.jobs", "python -m <module:3a8a44>"),
        ("mytool", "<tool:373279>"),
        ("run", "<tool:acba25>"),  # a subcommand word is not a public program name
        ("", ""),
    ],
)
def test_public_key_hashes_project_specific_names(key: str, public: str) -> None:
    assert public_key(key) == public
    assert public_key(public_key(key)) == public or "<" in public


@pytest.mark.parametrize(
    ("failed", "other", "expected"),
    [
        ("pytest", "make test", True),
        ("pytest", "uv run pytest", True),
        ("pytest", "python -m pytest", True),
        ("npm run build", "pnpm build", True),
        ("mypy", "pyright", True),
        ("pytest", "pip install", False),
        ("pytest", "uv sync", False),
        ("npm test", "git commit", False),
        ("pytest", "rm", False),
        ("pytest", "make codegen", False),
        ("ruff check", "ruff format", False),
        ("pytest", "pytest", False),
    ],
)
def test_is_replacement(failed: str, other: str, expected: bool) -> None:
    assert is_replacement(failed, other) is expected


def test_roles_and_setup_commands() -> None:
    assert [command_role(k) for k in ("pytest", "npm run test:unit", "cargo clippy", "tsc")] == [
        "test",
        "test",
        "lint",
        "typecheck",
    ]
    assert command_role("git commit") is None and command_role("mytool") is None
    for key in ("pip install", "uv sync", "npm ci", "docker compose up", "python -m venv"):
        assert is_setup_command(key), key
    for key in ("pytest", "git add", "make test", "mytool", ""):
        assert not is_setup_command(key), key


# ---- robustness ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("sed -i '' 's/a/b/' f", "sed"),
        ("git commit -m ''", "git commit"),
        ('echo ""', "echo"),
        ("grep '' file", "grep"),
        ("pytest -k '' tests", "pytest"),
        ("printf '' > file", "printf"),
        ("'' ''", ""),
        ("", ""),
        ("python3 - <<EOF\nprint(1)\nEOF", "python <stdin>"),
        ("python3 - <<'PY'\nimport app\nPY", "python <stdin>"),
    ],
)
def test_empty_words_and_stdin_scripts(command: str, key: str) -> None:
    assert parse_command(command).key == key


_FUZZ_ATOMS = (
    "pytest", "git", "commit", "-m", "''", '""', "'", '"', "`", "$(", ")", "(", "{", "}", ";",
    "&&", "||", "|", "&", ">", ">>", "<", "<<EOF", "<<'EOF'", "<<-", "EOF", "\n", "\t", " ", "\\",
    "$", "${X:-", "2>&1", "-", "--", "=", "FOO=", "sed", "-i", "bash", "-c", "sh", "env", "sudo",
    "cd", "src/a.py", "é", "日本語", "‮", "\x1b[2J", "\x00", "#", "!", "*", "?", "[", "]",
    "for", "do", "done", "if", "then", "fi", "while", "case", "esac", "python3", "npm", "run",
    "docker", "compose", "exec", "uv", "make", "time", "xargs", "<(", "<<<", "~", "..", "/",
)  # fmt: skip


def test_parse_command_never_raises_on_shell_ish_noise() -> None:
    import random

    rng = random.Random(20261115)
    for round_ in range(800):
        size = rng.randint(0, 14)
        glue = rng.choice(("", " ", " ", " "))
        command = glue.join(rng.choice(_FUZZ_ATOMS) for _ in range(size))
        parsed = parse_command(command, (None, True)[round_ % 2])  # must never raise
        assert isinstance(parsed.key, str) and len(parsed.key) < 200, command
        assert "\n" not in parsed.key, command
        assert public_key(parsed.key) is not None
        path_candidates(parsed.tokens)
        objectionable_step(parsed, command)


def test_chdir_follows_cd_lexically(resolver: PathResolver) -> None:
    cwd = "/work/repo"
    assert resolver.chdir(cwd, ("src",)) == "/work/repo/src"
    assert resolver.chdir(cwd, ("src", "..", "..")) == "/work"
    assert resolver.chdir(cwd, ("~/other",)) == "/home/dev/other"
    assert resolver.chdir(cwd, ()) == cwd
    for unknown in ("-", "$WORK", "build-*", ""):
        assert resolver.chdir(cwd, (unknown,)) is None
    assert resolver.outside("/tmp/scratch") and resolver.outside("../sibling", cwd)
    assert not resolver.outside("src/a.py", cwd) and not resolver.outside("/work/repo/x")


@pytest.mark.parametrize(
    ("command", "moves"),
    [
        ("cd /tmp/x && python repro.py", ("/tmp/x",)),
        ("cd web; cd src && npm test", ("web", "src")),
        ("git -C ../other status", ("../other",)),
        ("make -C docs html", ("docs",)),
        ("npm --prefix web test", ("web",)),
        # npm and pnpm take the option after the subcommand as well
        ("npm test --prefix packages/web", ("packages/web",)),
        ("npm run build --prefix=packages/web", ("packages/web",)),
        ("pnpm -C packages/web test", ("packages/web",)),
        ("pnpm test -C packages/web", ("packages/web",)),
        ("pnpm test --dir packages/web", ("packages/web",)),
        # ... but not after `--`: that belongs to the script
        ("npm test -- --prefix x", ()),
        # other tools only in front of the subcommand
        ("git log -C HEAD", ()),
        # a workspace selector is not a directory change: see `workspace`
        ("pnpm --filter web test", ()),
        ("yarn workspace web test", ()),
        ("pnpm test", ()),
        ("uv --directory tools run pytest", ("tools",)),
        ("pytest -q", ()),
    ],
)
def test_steps_remember_where_they_run(command: str, moves: tuple[str, ...]) -> None:
    assert parse_command(command).steps[-1].moves == moves


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("node -e 'process.exit(1)'", "node <inline>"),
        ("ruby -e 'puts 1'", "ruby <inline>"),
        ("perl -e 'print 1'", "perl <inline>"),
        ("bun -e 'console.log(1)'", "bun <inline>"),
        ("python3 - <<'PY'\nprint(1)\nPY", "python <stdin>"),
        ("php artisan migrate --force", "php artisan migrate"),
        ("poetry run pytest -q", "poetry run pytest"),
        ("command -v docker", "command"),
    ],
)
def test_round_seven_keys(command: str, key: str) -> None:
    assert normalize_command(command) == key


def test_a_workspace_name_is_not_public() -> None:
    hidden = public_key("yarn workspace acme-billing test")
    assert (
        "acme" not in hidden and hidden.startswith("yarn workspace <") and hidden.endswith("test")
    )
    assert public_key("python <inline>") == "python <inline>"
    assert public_key("python manage.py migrate") == "python manage.py migrate"


def test_drive_letter_roots_ignore_case() -> None:
    resolver = PathResolver(Path("/work/repo"), ["C:\\Users\\Dev\\Shop"])
    for raw in (
        "c:\\users\\dev\\shop\\src\\a.py",
        "C:/Users/Dev/Shop/src/a.py",
        "C:\\USERS\\DEV\\SHOP\\src\\a.py",
    ):
        assert resolver.resolve(raw) == "src/a.py"
    assert resolver.resolve("C:\\Users\\Dev\\Shopping\\a.py") is None


@pytest.mark.parametrize(
    ("command", "masked"),
    [
        ("pytest -q 2>&1 | tail -5", True),
        ("make test 2>&1 | grep -E 'passed|failed'", True),
        ("pytest; echo $?", True),
        ("pytest || true", True),
        ("cd web && npm test 2>&1 | tee out.log", True),
        ("bash -c 'pytest | tail'", True),
        ("timeout 60 pytest | head", True),
        ("pytest", False),
        ("pytest;", False),
        ("pytest && echo ok", False),
        ("mkdir -p out && pytest", False),
        ("set -o pipefail; pytest | tee log", False),
        ("if [ -f x ]; then pytest; fi", False),
    ],
)
def test_whose_exit_status_a_command_line_reports(command: str, masked: bool) -> None:
    assert parse_command(command).masked is masked


@pytest.mark.parametrize(
    ("command", "key", "public"),
    [
        ("make deploy-ZebraCustomer", "make deploy-ZebraCustomer", "make <target:"),
        ("npm run ZebraCustomer:build", "npm run ZebraCustomer:build", "npm run <"),
        ("make -j4 Test", "make Test", "make <target:"),
        ("npm run build", "npm run build", "npm run build"),
        ("git commit Message", "git commit", "git commit"),
    ],
)
def test_targets_keep_their_name_in_any_case(command: str, key: str, public: str) -> None:
    assert normalize_command(command) == key
    hidden = public_key(key)
    assert hidden.startswith(public) and "Zebra" not in hidden


@pytest.mark.parametrize(
    "command",
    [
        "ag TODO src",
        "fd -e py",
        "rg -q pattern",
        "pg_isready -h localhost",
        "nc -z localhost 5432",
        "npm outdated",
        "terraform plan -detailed-exitcode",
        "test -f x",
        "[ -d node_modules ]",
    ],
)
def test_tools_whose_exit_status_is_an_answer(command: str) -> None:
    assert parse_command(command).inspection
    assert not parse_command("terraform plan").inspection


@pytest.mark.parametrize(
    ("key", "aggregate"),
    [
        ("make check", True),
        ("npm run ci", True),
        ("pre-commit run", True),
        ("just verify", True),
        ("make all", True),
        ("ruff check", False),
        ("cargo check", False),
        ("terraform validate", False),
        ("make test", False),
        ("git checkout", False),
    ],
)
def test_aggregate_checks(key: str, aggregate: bool) -> None:
    assert is_aggregate_check(key) is aggregate


@pytest.mark.parametrize(
    ("line", "setup", "copy"),
    [
        ("docker compose up -d db", True, None),
        ("npx playwright install", True, None),
        ("pip install -r requirements.txt", True, None),
        ("npm ci", True, None),
        ("make bootstrap", True, None),
        ("cp .env.example .env", False, "cp .env.example .env"),
        ("cp config/settings.sample.yml config/settings.yml", False,
         "cp config/settings.sample.yml config/settings.yml"),
        ("ln -s ../shared/.env .env.local", False, "ln ../shared/.env .env.local"),
        ("cp src/a.py src/b.py", False, None),
        ("cp '.env example' .env", False, None),  # not a name we would print
        ("npx playwright test", False, None),
        ("npm run build", False, None),
        ("git pull --install-hooks", False, None),
        ("python scripts/install_hooks.py", False, None),
        ("./scripts/setup.sh", False, None),
    ],
)  # fmt: skip
def test_setup_steps(line: str, setup: bool, copy: str | None) -> None:
    (step,) = parse_command(line).steps
    assert attribution.is_setup_step(step) is setup
    assert attribution.env_copy(step) == copy


def test_windows_separators_are_not_posix_escapes() -> None:
    from agent_friction.attribution import is_windows_path, posix_separators

    assert parse_command("python scripts\\gen.py", True).key == "python scripts/gen.py"
    assert parse_command("python scripts\\gen.py").key == "python scriptsgen.py"  # POSIX: escape
    # with nothing known about the session, a drive-letter path in the line decides
    assert posix_separators("python C:\\proj\\scripts\\gen.py") == "python C:/proj/scripts/gen.py"
    assert parse_command("cd C:\\proj\\web; npm test").key == "npm test"
    assert posix_separators("grep 'foo\\.bar' src") == "grep 'foo\\.bar' src"
    assert posix_separators("python scripts\\gen.py", False) == "python scripts\\gen.py"
    # escaped quotes and spaces stay escapes even on Windows
    assert posix_separators('echo \\"hi\\" a\\ b', True) == 'echo \\"hi\\" a\\ b'
    assert is_windows_path("C:\\Users\\dev") and is_windows_path("c:/Users/dev")
    assert not is_windows_path("/home/dev") and not is_windows_path(None)
    assert not is_windows_path("src/c:/x")


def test_same_line_assignments_are_followed_and_nothing_else() -> None:
    from agent_friction.attribution import VARIABLE, expand_assignments

    assert expand_assignments("A=scripts/x.sh; $A") == "A=scripts/x.sh; scripts/x.sh"
    assert expand_assignments('export D="web app" && cd $D') == 'export D="web app" && cd web app'
    assert expand_assignments("N=3; pytest -n ${N} $NN") == "N=3; pytest -n 3 $NN"
    # a prefix assignment, a computed value and a later definition are left alone
    for line in ("A=x make $A", "A=$(pwd); $A/run.sh", "$A; A=x", "echo $HOME"):
        assert expand_assignments(line) == line
    assert parse_command("$TOOL lint").key == VARIABLE == public_key(VARIABLE)
    assert parse_command("cd web && $A/run.sh --all").key == "<variable>/run.sh"
    assert parse_command("echo $HOME; make test").key == "make test"


@pytest.mark.parametrize(
    ("command", "label"),
    [
        ("npx playwright install chromium", "npx playwright install"),
        ("npx prisma generate --schema db/schema.prisma", "npx prisma generate"),
        ("go mod download", "go mod download"),
        ("docker compose up -d db", "docker compose up -d"),
        ("docker compose up", "docker compose up"),
        ("pip install -r requirements.txt", "pip install"),
        ("uv sync --all-extras", "uv sync"),
        ("./scripts/reset-db.sh staging", "scripts/reset-db.sh"),
        ("npx tsc src/a.ts", "npx tsc"),
    ],
)
def test_setup_labels_can_be_run_as_written(command: str, label: str) -> None:
    from agent_friction.attribution import parse_command, setup_label

    assert setup_label(parse_command(command).steps[0]) == label


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("/usr/bin/time -v pytest -q", "pytest"),
        ("time pytest -q", "pytest"),
        ("time -p make test", "make test"),
        ("/usr/bin/env FOO=1 npm test", "npm test"),
        ("( pytest -q )", "pytest"),
        ("(cd web && npm test)", "npm test"),
        ("( make lint; make test ) 2>&1 | tail -5", "make test"),
    ],
)
def test_time_and_subshells_are_wrappers(command: str, key: str) -> None:
    assert parse_command(command).key == key


def test_steps_know_when_their_output_went_nowhere() -> None:
    def silenced(command: str) -> list[bool]:
        return [s.silenced for s in parse_command(command).steps]

    assert silenced("npm run build >/dev/null 2>&1; npm test | tail -3") == [True, False, False]
    assert silenced("make a &>/dev/null; make b &> /dev/null; make c") == [True, True, False]
    assert silenced("a > /dev/null 2> /dev/null; b 2>/dev/null >/dev/null") == [True, True]
    # one stream still reaches the transcript
    assert silenced("a >/dev/null; b 2>/dev/null; c 2>&1; d >out.txt 2>&1") == [False] * 4
    # `2>&1 >/dev/null`: stderr goes where stdout *was*
    assert silenced("a 2>&1 >/dev/null") == [False]
    # redirections never become arguments
    assert parse_command("make a &>/dev/null").steps[0].args == ("a",)


# ---- round 26 ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "key", "role"),
    [
        ("uv run python scripts/seed.py --fast", "uv run python scripts/seed.py", None),
        ("uv run python scripts/other.py", "uv run python scripts/other.py", None),
        ("uv run flask db upgrade", "uv run flask db", None),
        ("uv run alembic upgrade head", "uv run alembic upgrade", None),
        ("bundle exec rails test test/models", "bundle exec rails test", "test"),
        ("bundle exec rails db:migrate", "bundle exec rails db:migrate", None),
        ("npx tsx scripts/a.ts", "npx tsx scripts/a.ts", None),
        ("npx -p typescript tsc --noEmit", "npx tsc", "typecheck"),
        ("pnpm exec vitest run", "pnpm exec vitest", "test"),
        ("bunx prisma generate", "bunx prisma", None),
        ("bun run scripts/a.ts", "bun run scripts/a.ts", None),
        ("bun run build", "bun run build", "build"),  # a package script, not a launch
        ("conda run -n dev pytest -q", "conda run pytest", "test"),
        ("poetry run python manage.py test", "poetry run python manage.py test", "test"),
        ("pipenv run python -m pytest", "pipenv run python -m pytest", "test"),
        ("uv run --with rich --python 3.12 pytest", "uv run pytest", "test"),
        ("uv run python -c 'print(1)'", "uv run python <inline>", None),
        ("uvx ruff check .", "uvx ruff check", "lint"),
        ("npm exec -- tsc -p .", "npm exec tsc", "typecheck"),
        # not launches: the tool's own subcommands, and a launcher with nothing to run
        ("uv pip install -e .", "uv pip install", None),
        ("uv sync", "uv sync", None),
        ("uv run", "uv run", None),
        ("npm run build", "npm run build", "build"),
        ("pnpm install", "pnpm install", None),
    ],
)
def test_a_launcher_is_followed_by_the_key_of_what_it_runs(
    command: str, key: str, role: str | None
) -> None:
    parsed = attribution.parse_command(command)
    assert parsed.key == key and attribution.command_role(key) == role


def test_launcher_split_and_replacement() -> None:
    split, inner = attribution.launcher_split, attribution.inner_key
    assert split("uv run python scripts/gen.py") == ("uv run", "python scripts/gen.py")
    assert split("npx tsc") == ("npx", "tsc") and split("bun run scripts/a.ts")[0] == "bun run"
    for plain in ("pytest", "uv sync", "uv run", "npx", "bun run build", "npm run build", ""):
        assert split(plain) == ("", plain) and inner(plain) == plain
    same = attribution.is_replacement
    assert same("python scripts/gen.py", "uv run python scripts/gen.py")
    assert same("python manage.py test", "poetry run python manage.py test")
    assert same("alembic upgrade", "uv run alembic upgrade")  # setup, but the same command
    assert same("uv run pytest", "poetry run pytest") and same(
        "rails test", "bundle exec rails test"
    )
    # another script, another tool, or ad-hoc code through the same launcher is not it
    assert not same("python scripts/gen.py", "uv run python scripts/seed.py")
    assert not same("uv run flask db", "uv run alembic upgrade")
    assert not same("python <inline>", "uv run python <inline>")
    assert not same("alembic upgrade", "uv sync")


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("npm.cmd test", "npm test"),
        ("npx.cmd jest", "npx jest"),
        ("python.exe -m pytest", "python -m pytest"),
        (r"C:\Python312\python.exe -m pytest", "python -m pytest"),
        ("gradlew.bat build", "gradlew build"),
        ("NPM.CMD test", "NPM"),
        ("npm test", "npm test"),
        # only a program's own suffix: a script argument keeps its name
        ("python run.exe.py", "python run.exe.py"),
    ],
)
def test_windows_program_suffixes_are_not_part_of_the_key(command: str, key: str) -> None:
    assert attribution.normalize_command(command) == key


@pytest.mark.parametrize(
    ("command", "workspace"),
    [
        ("pnpm --filter web test", "web"),
        ("pnpm --filter=./web test", "web"),
        ("pnpm -F packages/web test", "packages/web"),
        ("yarn workspace web test", "web"),
        ("cd apps && pnpm --filter web test", "web"),
        # a scoped name, a pattern or a range does not say where the command runs
        ("pnpm --filter @acme/web test", ""),
        ("pnpm --filter web... test", ""),
        ("pnpm --filter '!web' test", ""),
        ("pnpm --filter '[main]' test", ""),
        ("yarn workspace @acme/web test", ""),
        ("pnpm test", ""),
        ("npm --prefix web test", ""),
    ],
)
def test_steps_remember_the_workspace_they_were_pointed_at(command: str, workspace: str) -> None:
    assert parse_command(command).steps[-1].workspace == workspace


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("dotenv run -- pytest -q", "pytest"),
        ("dotenv -e .env.test -- npm test", "npm test"),
        ("doppler run -- npm test", "npm test"),
        ("doppler run -p shop -c dev -- make test", "make test"),
        ("op run --env-file=.env -- make test", "make test"),
        ("direnv exec . pytest", "pytest"),
        ("xvfb-run -a npm test", "npm test"),
        ("xvfb-run --server-args '-screen 0 1x1x24' pytest", "pytest"),
        ("script -q /dev/null pytest -x", "pytest"),
        ("script -qc 'pytest -q' /dev/null", "pytest"),
        # the same programs doing their own business keep their names
        ("op item get deploy-key", "op"),
        ("doppler secrets", "doppler"),
        ("direnv allow", "direnv"),
        ("script -q /dev/null", "script"),
        ("dotenv", "dotenv"),
    ],
)
def test_environment_launchers_are_keyed_on_what_they_start(command: str, key: str) -> None:
    assert attribution.normalize_command(command) == key


PEM = "-----BEGIN CERTIFICATE-----\nMIIBkTCB+wIJAL\nq83vEjRWeJA=\n-----END CERTIFICATE-----"


@pytest.mark.parametrize(
    ("command", "key"),
    [
        (f'echo "{PEM}" > cert.pem', "echo"),
        (f'deploy --cert "{PEM}" --name it\'s', "deploy"),  # a quote that never closes
        (f"deploy --cert {PEM}", "deploy"),  # not quoted at all
        (f"deploy --cert {PEM}\nmake test", "make test"),
        (f"kubectl create secret generic tls --from-literal=crt='{PEM}'", "kubectl create"),
        ("echo 'one\ntwo' && make test", "make test"),
        ("make build\nmake test", "make test"),  # lines that are commands still are
    ],
)
def test_a_key_never_comes_from_a_line_of_data(command: str, key: str) -> None:
    assert attribution.normalize_command(command) == key
    assert not any(step.key.startswith("-") for step in parse_command(command).steps)


def test_under_a_windows_root_one_file_has_one_spelling(tmp_path: Path) -> None:
    resolver = PathResolver(Path("/nowhere"), [r"C:\Users\Dev\Shop"])
    first = resolver.resolve(r"C:\Users\Dev\Shop\SRC\App\util.py")
    assert first == "SRC/App/util.py"  # not on disk here: the first spelling met
    assert resolver.resolve(r"c:\users\dev\shop\src\app\util.py") == first
    assert resolver.resolve(r"src\APP\other.py", r"C:\Users\Dev\Shop") == "SRC/App/other.py"
    # where the repository is here, the working tree decides
    (tmp_path / "src" / "app").mkdir(parents=True)
    (tmp_path / "src" / "app" / "util.py").write_text("x\n")
    here = PathResolver(tmp_path, [r"C:\Users\Dev\Shop"])
    assert here.resolve(r"C:\Users\Dev\Shop\SRC\App\UTIL.py") == "src/app/util.py"
    assert here.resolve(r"C:\Users\Dev\Shop\src\app\util.py") == "src/app/util.py"
    # a POSIX root is case-sensitive, as its file system is
    posix = PathResolver(Path("/repo"))
    assert posix.resolve("/repo/SRC/a.py") == "SRC/a.py"
    assert posix.resolve("/repo/src/a.py") == "src/a.py"


@pytest.mark.parametrize(
    "command",
    [
        "scripts/run.sh",
        "./scripts/run.sh",
        "bash scripts/run.sh",
        "sh -x ./scripts/run.sh",
        "bash -eux scripts/run.sh --fast",
        "zsh scripts/run.sh",
    ],
)
def test_a_script_is_one_command_whichever_shell_runs_it(command: str) -> None:
    assert parse_command(command).key == "scripts/run.sh"


def test_a_shell_running_code_or_nothing_is_not_a_script() -> None:
    assert parse_command("bash -c 'make test'").key == "make test"
    assert parse_command("bash").key == "bash"
    assert parse_command("python scripts/run.py").key == "python scripts/run.py"


@pytest.mark.parametrize("command", ["[[ -f x ]]", "[ -f x ]", "test -f x", "[[ -d a && -f b ]]"])
def test_a_shell_test_is_inspection(command: str) -> None:
    assert parse_command(command).inspection


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ('pytest -q 2>&1 | grep -E "^FAILED|^E  "', True),
        ("pytest | grep FAILED", True),
        ("npx tsc --noEmit | grep -i error", True),
        ("cargo test 2>&1 | rg 'panicked|FAILED'", True),
        ("pytest | grep passed", False),  # nothing matched: nothing passed
        ('pytest | grep -E "passed|failed"', False),  # the summary either way
        ("pytest | grep -v FAILED", False),  # everything but the failures
        ("pytest | grep -c FAILED", False),  # prints a count, never nothing
        ("pytest | tail -3", False),
        ("pytest", False),
        ("grep -rn FAILED logs/", False),  # reading a log, no run behind the pipe
    ],
)
def test_selects_failures(command: str, expected: bool) -> None:
    assert attribution.selects_failures(command) is expected


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("echo " + "a" * 400_000 + " && pytest -q", "pytest"),
        ("python -c '" + "x = 1\n" * 70_000 + "' && pytest -q", "pytest"),
        ('echo "' + "a b " * 100_000 + '" | wc -c', "wc"),
        ("echo '" + "a b " * 500_000, "echo"),  # a quote that never closes, 2 MB
        ('pytest -k "' + "a b " * 500_000, "pytest"),
        ('pytest -k "' + '\\"' * 200_000, "pytest"),  # nothing but escaped quotes
    ],
)
def test_a_huge_word_does_not_stall_the_parser(command: str, key: str) -> None:
    import time

    started = time.perf_counter()
    assert attribution.parse_command(command).key == key
    assert time.perf_counter() - started < 5.0  # was ten seconds and more


def test_words_below_the_limit_are_parsed_as_before() -> None:
    long = "x" * (attribution.MAX_WORD_CHARS - 10)
    parsed = attribution.parse_command(f"pytest tests/{long}.py")
    assert parsed.tokens == (f"tests/{long}.py",)
    cut = attribution.parse_command(f"pytest tests/{'x' * attribution.MAX_WORD_CHARS}")
    assert cut.key == "pytest" and cut.tokens == ("LONG-DATA",)


@pytest.mark.parametrize(
    ("command", "container"),
    [
        ("docker compose exec web pytest -q", "docker compose exec web"),
        ("docker compose run --rm api npm test", "docker compose run api"),
        ("docker-compose exec -T web pytest", "docker-compose exec web"),
        ("docker exec -it 3f2a9c pytest", "docker exec"),
        ("kubectl exec api-7d9 -- pytest", "kubectl exec"),
        ("pytest -q", ""),
        ("sudo pytest", ""),
    ],
)
def test_the_container_a_command_ran_in_is_kept(command: str, container: str) -> None:
    parsed = attribution.parse_command(command)
    step = next(s for s in parsed.steps if s.key == parsed.key)
    assert step.container == container
    assert parsed.key in ("pytest", "npm test")  # what it is does not change


@pytest.mark.parametrize(
    ("failed", "other", "expected"),
    [
        ("ruff check", "npx eslint", False),
        ("mypy", "npx tsc", False),
        ("black", "prettier", False),
        ("cargo build", "npm run build", False),
        ("pytest", "npm test", False),
        ("go test", "cargo test", False),
        ("python -m pytest", "uv run pytest", True),
        ("pytest", "tox", True),
        ("npm test", "npx jest", True),
        ("yarn test", "pnpm test", True),
        ("eslint", "npm run lint", True),
        # make-style wrappers and the repository's own scripts fit any family
        ("pytest", "make test", True),
        ("npx eslint", "make lint", True),
        ("make test", "npm test", True),
        ("cargo build", "just build", True),
        ("pytest", "scripts/test.sh", True),
    ],
)
def test_a_replacement_is_of_the_same_tool_family(failed: str, other: str, expected: bool) -> None:
    assert attribution.is_replacement(failed, other) is expected


def test_tool_family() -> None:
    family = attribution.tool_family
    assert family("uv run pytest") == family("python -m pytest") == family("ruff check") == "python"
    assert family("npx tsc") == family("pnpm test") == family("jest") == "js"
    assert family("cargo nextest") == "rust" and family("go vet") == "go"
    assert family("make test") is family("just lint") is family("task build") is None
    assert family("pre-commit run") is None and family("scripts/test.py") is None
    assert family("pytest (backend/)") == "python"


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("npm test | Select-Object -Last 20", "npm test"),
        ("npm test 2>&1 | select-object -last 20", "npm test"),
        ("npm run build | Out-String", "npm run build"),
        ("Set-Location web; npm test", "npm test"),
        ("$env:CI='1'; npm test", "npm test"),
        ("npm test; if ($LASTEXITCODE -ne 0) { exit 1 }", "npm test"),
        ("$out = npm test", "npm test"),
        ("$ErrorActionPreference = 'Stop'; dotnet test", "dotnet test"),
        ('powershell -NoProfile -Command "npm test | Select-Object -Last 4"', "npm test"),
        ("npm test | grep -i fail", "npm test"),
        ("get-stuff-done run", "get-stuff-done"),  # a tool of that name, not a cmdlet
    ],
)
def test_powershell_lines_are_named_after_the_command_they_run(command: str, key: str) -> None:
    assert parse_command(command).key == key


def test_data_is_not_a_command() -> None:
    assert parse_command('$body = @{\n  "limiterDb" = 1\n}').key == ""
    assert parse_command('"limiterDb": 1, "it').key == ""  # quotes that do not pair up
    assert parse_command('"./my tool" --version').key == "my tool"
