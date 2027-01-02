"""The README and the user guide say what is true (T6.3): the limits are all there, and the
commands, options, exit codes, policy example and links match the code."""

import argparse
import re
from pathlib import Path

import pytest

from projectfence.cli import COMMANDS, build_parser
from projectfence.errors import ExitCode
from projectfence.policy import parse
from projectfence.policy.loader import DEFAULT_EXCLUDE, Limits

REPO = Path(__file__).resolve().parents[2]
README = (REPO / "README.md").read_text()
GUIDE = (REPO / "docs/USER_GUIDE.md").read_text()
MODEL = (REPO / "docs/security/SECURITY_MODEL.md").read_text()
# The README is also the PyPI page, where a relative link leads nowhere.
GITHUB = re.compile(
    r"https://(?:github\.com/Ali-Raza-Arain/projectFence/blob"
    r"|raw\.githubusercontent\.com/Ali-Raza-Arain/projectFence)/main/"
)
# Pages outside the repository's files that the README may link to. They are not checked here.
OUTSIDE = re.compile(
    r"https://(?:github\.com/Ali-Raza-Arain/projectFence/(?:actions/|discussions$|issues/new/choose$)"
    r"|pypi\.org/project/projectfence/$|img\.shields\.io/|code\.claude\.com/docs/en/)"
)
DOCS = [REPO / "README.md", REPO / "docs/USER_GUIDE.md"]


def _options(name: str) -> set[str]:
    """The long options and arguments of a command, from the real parser."""
    actions = build_parser()._subparsers
    assert actions is not None
    (commands,) = [a for a in actions._actions if isinstance(a, argparse._SubParsersAction)]
    found = set()
    for action in commands.choices[name]._actions:
        found |= {option for option in action.option_strings if option.startswith("--")}
        if not action.option_strings:
            found.add(action.dest)
    return found - {"--help"}


def test_the_readme_names_everything_that_is_not_protected() -> None:
    # Covers: NFR-SEC-007
    section = MODEL.split("## 4. What is not protected")[1].split("\n## ")[0]
    titles = re.findall(r"^\d+\. \*\*(.+?)\*\*", section, re.MULTILINE)
    assert len(titles) == len(re.findall(r"^\d+\. ", section, re.MULTILINE)) >= 12
    limits = README.split("## What is not protected")[1].split("\n## ")[0]
    assert [title for title in titles if f"- **{title}**" not in limits] == []


def test_the_readme_names_the_known_limits() -> None:
    # Covers: NFR-DOC-002
    limits = README.split("## What is not protected")[1].split("\n## ")[0]
    for limit in (
        "Tests that need the real content of an excluded file cannot run",
        "no git history in the sandbox",
        "Shared kernel",
        "Untested platforms",
    ):
        assert limit in limits, limit


def test_the_guide_describes_exactly_the_real_commands_and_options() -> None:
    # Covers: NFR-DOC-001
    headings = dict(re.findall(r"^### `projectfence (\w+)(.*)`$", GUIDE, re.MULTILINE))
    assert list(headings) != [] and set(headings) == {command.name for command in COMMANDS}
    for name, shown in headings.items():
        assert set(re.findall(r"\[([\w-]+)\]", shown)) == _options(name), name


@pytest.mark.parametrize("path", DOCS, ids=lambda path: path.name)
def test_every_command_line_in_the_docs_is_accepted(path: Path) -> None:
    # Covers: NFR-DOC-001
    names = {command.name for command in COMMANDS}
    seen = 0
    choice = "|".join(names)
    lines = re.findall(rf"projectfence ((?:{choice})\b[^`'\n#]*)", path.read_text())
    for line in lines:
        words = re.sub(r"\[.*?\]", "", line).replace("<id>", "k3f9qa").split()
        options = {word for word in words[1:] if word.startswith("--")}
        assert options <= _options(words[0]), line
        seen += 1
    assert seen > 5


def test_the_exit_codes_and_defaults_in_the_guide_are_the_real_ones() -> None:
    # Covers: NFR-DOC-001
    table = GUIDE.split("## Exit codes")[1]
    assert set(map(int, re.findall(r"^\| (\d) \|", table, re.MULTILINE))) == {
        int(c) for c in ExitCode
    }
    example = re.findall(r"```yaml\n(.*?)```", GUIDE, re.DOTALL)[0]
    policy = parse(example.encode(), host_cpus=8, host_top="home")
    assert set(DEFAULT_EXCLUDE) < set(policy.exclude)  # the example keeps the defaults
    assert policy.limits == Limits() and not policy.end_on_block
    assert policy.replacements == ((".env", ".env.example"),)
    for pattern in DEFAULT_EXCLUDE:
        assert f"`{pattern}`" in README, pattern


def test_every_policy_in_the_guide_is_valid() -> None:
    # Covers: NFR-DOC-001
    examples = re.findall(r"```yaml\n(.*?)```", GUIDE, re.DOTALL)
    policies = [parse(text.encode(), host_cpus=8, host_top="home") for text in examples]
    assert len(policies) == 3 and any(policy.end_on_block for policy in policies)


def _anchor(heading: str) -> str:
    """GitHub's anchor of a heading."""
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


@pytest.mark.parametrize("path", DOCS, ids=lambda path: path.name)
def test_every_link_leads_somewhere(path: Path) -> None:
    # Covers: NFR-DOC-001 (part)
    links = re.findall(r"\]\(([^)]+)\)", path.read_text())
    assert len(links) > 5
    for link in links:
        if path.name == "README.md" and OUTSIDE.match(link):
            continue
        if path.name == "README.md":
            assert GITHUB.match(link) or link.startswith("#"), (
                f"relative, so broken on PyPI: {link}"
            )
        name, _, anchor = GITHUB.sub("", link).partition("#")
        target = (path.parent / name).resolve() if name else path
        assert target.exists(), link
        if anchor:
            headings = re.findall(r"^#+ (.+)$", target.read_text(), re.MULTILINE)
            assert anchor in {_anchor(heading) for heading in headings}, link
