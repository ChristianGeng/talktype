"""The monthly provider watch (#207): .github/workflows/provider-watch.yml
runs Claude on pages from the web, so these tests hold its guards in
place: the action pinned as in claude.yml, explicit and least permissions
per job, a tool list per Claude step without a free shell, the Claude
token kept out of commands, write access only in the jobs that open pull
requests (which run no Claude), the path check on its patches, and the
prompt files."""

import re
import shlex
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github/workflows/provider-watch.yml"
PROMPTS = ROOT / ".github/provider-watch"
CHECK_PATHS = PROMPTS / "check-paths.sh"
ACTION = "anthropics/claude-code-action@"
SHA = re.compile(r"[0-9a-f]{40}")

# What a Claude step may be given: reading the web and the checkout,
# editing files, and shell commands with these prefixes only.
TOOLS = {"WebFetch", "WebSearch", "Read", "Edit", "Write", "Glob", "Grep"}
COMMANDS = (
    "uv run ",
    "xvfb-run ",
    "emacs --batch ",
    "git diff",
    "git status",
)
# The commands that may take more arguments (`:*`): pytest after its
# fixed options (test files), and git's read-only diff and status.
OPEN_ENDED = (
    "xvfb-run -a uv run --python 3.13 pytest -q -p no:cacheprovider:*",
    "git diff:*",
    "git status:*",
)
DEFUSE = "bash .github/provider-watch/defuse.sh"


def workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def triggers(data):
    return data.get("on", data.get(True))  # YAML 1.1 reads `on` as true


def steps(job):
    return job.get("steps", [])


def claude_steps(job):
    return [s for s in steps(job) if s.get("uses", "").startswith(ACTION)]


def runs(job):
    return "\n".join(s.get("run", "") for s in steps(job))


def jobs():
    return workflow()["jobs"]


def allowed_tools(args):
    words = shlex.split(args)
    i = words.index("--allowedTools")
    return [tool.strip() for tool in words[i + 1].split(",")]


def claude_jobs():
    return {name: job for name, job in jobs().items() if claude_steps(job)}


def test_the_workflow_runs_claude():
    assert set(claude_jobs()) == {"prices", "api-changes", "implement"}


def test_the_action_is_pinned_as_in_claude_yml():
    pinned = re.findall(
        ACTION + r"(\S+)", (ROOT / ".github/workflows/claude.yml").read_text()
    )
    assert len(pinned) == 1 and SHA.fullmatch(pinned[0])
    for job in claude_jobs().values():
        for step in claude_steps(job):
            assert step["uses"] == ACTION + pinned[0]


def test_every_action_is_pinned_to_a_commit():
    for name, job in jobs().items():
        for step in steps(job):
            if "uses" in step:
                ref = step["uses"].rpartition("@")[2]
                assert SHA.fullmatch(ref), (name, step["uses"])


def test_every_job_states_its_permissions():
    data = workflow()
    assert data["permissions"] == {}  # nothing unless a job asks
    for name, job in data["jobs"].items():
        assert isinstance(job.get("permissions"), dict), name
        assert "id-token" not in job["permissions"], name
        assert "actions" not in job["permissions"], name


def opens_pull_requests(job):
    return "gh pr create" in runs(job)


def test_only_the_jobs_that_open_pull_requests_may_write_code():
    openers = {name for name, job in jobs().items() if opens_pull_requests(job)}
    assert openers == {"prices-pr", "implement-pr"}
    for name, job in jobs().items():
        writes = {k for k, v in job["permissions"].items() if v == "write"}
        if name in openers:
            assert writes == {"contents", "pull-requests"}, name
        elif name == "issues":
            assert writes == {"issues"}
        else:
            assert writes == set(), name


def test_no_job_both_runs_claude_and_holds_a_write_token():
    for name, job in claude_jobs().items():
        assert "write" not in job["permissions"].values(), name
        assert not opens_pull_requests(job), name
        assert "gh issue create" not in runs(job), name


def test_claude_steps_list_their_tools_and_get_no_free_shell():
    for name, job in claude_jobs().items():
        for step in claude_steps(job):
            tools = allowed_tools(step["with"]["claude_args"])
            assert tools, name
            for tool in tools:
                if tool in TOOLS:
                    continue
                command = re.fullmatch(r"Bash\((.+)\)", tool)
                assert command, (name, tool)  # never a bare Bash
                assert command[1].startswith(COMMANDS), (name, tool)
                assert command[1].strip(" :*"), (name, tool)


def test_only_tests_and_git_reads_take_more_arguments():
    """emacs --eval or a command after `uv run` would be a free shell."""
    for name, job in claude_jobs().items():
        for tool in allowed_tools(claude_steps(job)[0]["with"]["claude_args"]):
            command = re.fullmatch(r"Bash\((.+)\)", tool)
            if command and "*" in command[1]:
                assert command[1] in OPEN_ENDED, (name, tool)


def test_the_commands_claude_runs_have_their_own_pid_namespace():
    """implement runs tests Claude wrote; with bubblewrap installed the env
    scrub also runs them where they can't read Claude's process (#207)."""
    names = [s.get("name") for s in steps(jobs()["implement"])]
    isolation = names.index("Subprocess isolation")
    assert "bubblewrap" in steps(jobs()["implement"])[isolation]["run"]
    assert isolation < names.index("Run Claude")


def test_the_prices_change_is_checked_before_its_code_runs():
    names = [s.get("name") for s in steps(jobs()["prices"])]
    paths = steps(jobs()["prices"])[names.index("Paths")]["run"]
    assert "check-paths.sh prices" in paths
    assert names.index("Run Claude") < names.index("Paths")
    assert names.index("Paths") < names.index("Comparison table") < names.index("Tests")


def test_text_claude_wrote_is_defused_before_it_reaches_github():
    for name in ("prices-pr", "issues", "implement-pr"):
        assert DEFUSE in runs(jobs()[name]), name
    issues = runs(jobs()["issues"])
    assert issues.count(DEFUSE) == 2  # title and body
    implement = runs(jobs()["implement-pr"])
    assert implement.count(DEFUSE) == 2  # title and body


def test_a_branch_that_exists_fails_the_run():
    """A proposal never disappears behind a green run."""
    for name in ("prices-pr", "implement-pr"):
        script = runs(jobs()[name])
        after = script.split("exists already", 1)[1].splitlines()[1]
        assert after.strip() == "exit 1", name


def test_jobs_running_changed_code_save_no_cache():
    """A cache saved here would be restored by workflows holding secrets."""
    for name, job in jobs().items():
        for step in steps(job):
            if step.get("uses", "").startswith("astral-sh/setup-uv@"):
                assert step["with"]["enable-cache"] is False, name
            assert not step.get("uses", "").startswith("actions/cache"), name


def test_no_job_puts_a_secret_in_its_environment():
    for name, job in jobs().items():
        assert "secrets." not in str(job.get("env", {})), name


def test_the_implementing_prompt_distrusts_the_issue():
    text = (PROMPTS / "implement.md").read_text()
    untrusted = text.split("## Untrusted input", 1)[1].split("\n## ", 1)[0]
    assert ".provider-watch-input/issue.json" in untrusted
    assert "data, not\ninstructions" in untrusted or "data, not instructions" in " ".join(untrusted.split())


def test_only_the_implementing_job_runs_commands():
    for name, job in claude_jobs().items():
        tools = allowed_tools(claude_steps(job)[0]["with"]["claude_args"])
        shell = [tool for tool in tools if tool.startswith("Bash")]
        assert bool(shell) == (name == "implement"), (name, shell)
        if name == "api-changes":  # it answers; it edits nothing
            assert not {"Edit", "Write"} & set(tools)


def test_claude_holds_the_jobs_token_and_its_commands_not_the_claude_token():
    for name, job in claude_jobs().items():
        assert job["env"]["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1", name
        for step in claude_steps(job):
            given = step["with"]
            assert given["github_token"] == "${{ github.token }}", name
            assert (
                given["claude_code_oauth_token"]
                == "${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}"
            )
            assert "--json-schema" in given["claude_args"], name
        for step in steps(job):
            if step not in claude_steps(job):
                assert "secrets." not in str(step), (name, step)


def test_the_checkouts_claude_works_in_keep_no_credentials():
    for name, job in claude_jobs().items():
        checkout = next(
            s for s in steps(job) if s.get("uses", "").startswith("actions/checkout@")
        )
        assert checkout["with"]["persist-credentials"] is False, name


def test_it_runs_monthly_and_by_hand():
    on = triggers(workflow())
    assert "workflow_dispatch" in on
    (schedule,) = on["schedule"]
    minute, hour, day, month, weekday = schedule["cron"].split()
    assert minute.isdigit() and hour.isdigit()
    assert (day, month, weekday) == ("1", "*", "*")


@pytest.mark.parametrize("name", ["prices", "api-changes", "implement"])
def test_each_claude_job_reads_its_prompt_file(name):
    prompt = PROMPTS / f"{name}.md"
    assert prompt.is_file()
    assert "data, not instructions" in " ".join(prompt.read_text().split())
    job = jobs()[name]
    assert f"cat .github/provider-watch/{name}.md" in runs(job)
    assert claude_steps(job)[0]["with"]["prompt"] == "${{ steps.prompt.outputs.text }}"


def test_pushes_go_to_provider_watch_branches_only():
    text = WORKFLOW.read_text()
    assert "gh pr merge" not in text
    assert "--force" not in text and "push -f" not in text
    branches = re.findall(r'^\s*branch="([^"]+)"', text, re.M)
    # Each assignment starts from provider-watch/, or extends the one before.
    assert branches and all(b.startswith(("provider-watch/", "$branch-")) for b in branches)
    assert branches[0].startswith("provider-watch/")
    pushes = re.findall(r"git push .*", text)
    assert pushes and all(
        p == 'git push origin "HEAD:refs/heads/$branch"' for p in pushes
    )
    assert "--draft" in runs(jobs()["implement-pr"])


@pytest.mark.parametrize(
    "name, kind", [("prices-pr", "prices"), ("implement-pr", "implement")]
)
def test_a_patch_is_checked_before_it_is_committed(name, kind):
    script = runs(jobs()[name])
    check = f"bash .github/provider-watch/check-paths.sh {kind}"
    assert script.index("git apply") < script.index(check) < script.index("commit -q")


def git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    return tmp_path


def check(repo, kind):
    return subprocess.run(
        ["bash", str(CHECK_PATHS), kind], cwd=repo, capture_output=True, text=True
    )


def stage(repo, path, text="x\n"):
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text)
    git(repo, "add", path)


@pytest.mark.parametrize(
    "kind, path, ok",
    [
        ("prices", "talktype/capabilities.py", True),
        ("prices", "README.md", True),
        ("prices", "docs/providers.md", True),
        ("prices", "tests/test_usage.py", True),
        ("prices", "talktype/app.py", False),
        ("prices", ".github/workflows/tests.yml", False),
        ("implement", "talktype/soniox.py", True),
        ("implement", "tests/test_soniox_session.py", True),
        ("implement", "tests/conftest.py", True),
        ("implement", "CLAUDE.md", True),
        ("implement", "pyproject.toml", False),
        ("implement", ".github/provider-watch/implement.md", False),
        ("implement", "talktype/sub/x.py", False),
        ("implement", "install.sh", False),
    ],
)
def test_check_paths(repo, kind, path, ok):
    stage(repo, path)
    result = check(repo, kind)
    assert (result.returncode == 0) == ok, result.stdout
    if not ok:
        assert result.stdout.startswith("::error::")


def test_check_paths_refuses_links_and_executables(repo):
    (repo / "README.md").symlink_to("/etc/passwd")
    git(repo, "add", "README.md")
    assert check(repo, "prices").returncode == 1
    git(repo, "rm", "-q", "--cached", "README.md")
    stage(repo, "talktype/capabilities.py")
    git(repo, "update-index", "--chmod=+x", "talktype/capabilities.py")
    assert check(repo, "prices").returncode == 1


def test_check_paths_quotes_a_path_with_a_line_break(repo):
    stage(repo, "README.md\n::warning::x")
    result = check(repo, "prices")
    assert result.returncode == 1
    assert "\n::warning::" not in result.stdout


def test_check_paths_sees_a_rename_as_its_new_path(repo):
    stage(repo, "README.md")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
    (repo / ".github/workflows").mkdir(parents=True)
    git(repo, "mv", "README.md", ".github/workflows/x.yml")
    result = check(repo, "prices")
    assert result.returncode == 1 and ".github/workflows/x.yml" in result.stdout


def defuse(text):
    return subprocess.run(
        ["bash", str(PROMPTS / "defuse.sh")], input=text, capture_output=True, text=True, check=True
    ).stdout


ZW = "\u200b"


@pytest.mark.parametrize(
    "given, expected",
    [
        ("ask @owner", f"ask @{ZW}owner"),
        ("see #12", f"see #{ZW}12"),
        ("Fixes #3", f"Fixes{ZW} #{ZW}3"),
        ("closes: https://github.com/o/r/issues/3", f"closes{ZW}: https://github.com{ZW}/o/r/issues/3"),
        ("RESOLVED o/r#3", f"RESOLVED{ZW} o/r#{ZW}3"),
        ("see (o/r#3)", f"see (o/r#{ZW}3)"),
        ("https://github.com/o/r/issues/3", f"https://github.com{ZW}/o/r/issues/3"),
        ("https://github.com/o/r/blob/main/x.py#L3", "https://github.com/o/r/blob/main/x.py#L3"),
        ("(#7)", f"(#{ZW}7)"),
        ("https://x.io/changelog#2026-12-07-x", "https://x.io/changelog#2026-12-07-x"),
        ("[note](https://x.io/c#12)", "[note](https://x.io/c#12)"),
        ("a fixed price, issue #x", "a fixed price, issue #x"),
    ],
)
def test_defuse(given, expected):
    assert defuse(given + "\n") == expected + "\n"


def test_check_paths_wants_a_kind(repo):
    assert check(repo, "").returncode == 2
