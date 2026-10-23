"""Policy patterns (T2.2): every example of POLICY_SPEC § 3, plus edge cases."""

import itertools
import os
import re
import time
from pathlib import Path

import pytest

from projectfence.policy import (
    DEFAULT_EXCLUDE,
    Pattern,
    PatternSet,
    PolicyError,
    host_top,
    load,
    parse,
)
from projectfence.policy.patterns import problem

NL = chr(10)

# (pattern, path, expected)
MATCHES = [
    # § 3: no "/" -> that name at any depth
    (".env", ".env", True),
    (".env", "api/.env", True),
    (".env", "a/b/c/.env", True),
    (".env", ".env.example", False),
    (".env", "x.env", False),
    (".env", ".envrc", False),
    # § 3: contains "/" -> anchored
    ("config/production.json", "config/production.json", True),
    ("config/production.json", "x/config/production.json", False),
    ("config/production.json", "config/production.json.bak", False),
    # § 3: leading "/" -> anchored
    ("/Makefile", "Makefile", True),
    ("/Makefile", "sub/Makefile", False),
    # § 3: trailing "/" -> the folder and everything inside it
    ("secrets/", "secrets/a", True),
    ("secrets/", "x/secrets/b/c", True),
    ("secrets/", "secrets", True),  # a file or link with that name too (owner, 2026-11-19)
    ("secrets/", "secretsx/a", False),
    ("secrets/", "my-secrets/a", False),
    ("config/db/", "config/db/x", True),
    ("config/db/", "config/db", True),
    ("config/db/", "a/config/db/x", False),
    # § 3: "*" is any run of characters except "/"
    ("*.pem", "a.pem", True),
    ("*.pem", "deep/x/y/a.pem", True),
    ("*.pem", ".pem", True),
    ("*.pem", ".server.pem", True),  # dotfiles
    ("*.pem", "a.pem.txt", False),
    ("*.pem", "a.PEM", False),  # case-sensitive
    ("docs/*.md", "docs/a.md", True),
    ("docs/*.md", "docs/x/a.md", False),
    ("a*b", "a/b", False),
    # § 3: "?" is one character except "/"
    ("key?.txt", "key1.txt", True),
    ("key?.txt", "a/keyA.txt", True),
    ("key?.txt", "key.txt", False),
    ("key?.txt", "key12.txt", False),
    ("a?b", "a/b", False),
    # § 3: "**" is any number (zero or more) of whole segments
    ("docs/**/private.md", "docs/private.md", True),
    ("docs/**/private.md", "docs/a/private.md", True),
    ("docs/**/private.md", "docs/a/b/c/private.md", True),
    ("docs/**/private.md", "x/docs/private.md", False),
    ("docs/**/private.md", "docs/a/private.mdx", False),
    ("**", "a", True),
    ("**", "a/b/c", True),
    ("**/foo", "foo", True),
    ("**/foo", "a/b/foo", True),
    ("**/foo", "foox", False),
    ("a/**", "a/x/y", True),
    ("a/**", "a", True),
    ("a/**", "b/a/x", False),
    ("a/**/b/**/c", "a/b/c", True),
    ("a/**/b/**/c", "a/x/b/y/z/c", True),
    ("a/**/b/**/c", "a/c", False),
    ("home/**", "home/x", True),
    # § 3: a folder matches when any of its parent folders matches
    ("build", "build/out/a.o", True),
    ("build", "src/build/x", True),
    ("*.d", "conf/x.d/file", True),
    (".env", "a/.env/b", True),
    ("**/foo", "a/foo/b", True),
    # default patterns (§ 4)
    (".env.*", ".env.example", True),
    (".env.*", "config/.env.production", True),
    (".env.*", ".env", False),
    # names with spaces, literal characters, Unicode
    ("my secrets/", "my secrets/a b.txt", True),
    ("my secrets/", "docs/my secrets/x", True),
    ("my secrets/", "my  secrets/x", False),
    ("* copy.txt", "notes copy.txt", True),
    ("a b/c d.txt", "a b/c d.txt", True),
    ("a+b(c).txt", "a+b(c).txt", True),
    ("a+b(c).txt", "aab(c).txt", False),
    ("a.c", "abc", False),
    ("~$*", "~$report.docx", True),
    ("a!b", "a!b", True),
    ("a]b", "x/a]b", True),
    ("über*.txt", "über-plan.txt", True),
    ("README", "readme", False),
    # hostile names: "*" and "?" match a newline, so such a name cannot slip past a pattern
    ("*.pem", f"evil{NL}.pem", True),
    ("key?.txt", f"key{NL}.txt", True),
    ("secrets/", f"secrets/a{NL}b", True),
]


# Covers: FR-POL-009, FR-POL-008 (part), TH-02 (part)
@pytest.mark.parametrize(("pattern", "path", "expected"), MATCHES)
def test_matching(pattern: str, path: str, expected: bool) -> None:
    assert Pattern.compile(pattern).matches(path) is expected


# Covers: FR-POL-009
def test_deep_paths() -> None:
    deep = "/".join(["d"] * 300)
    assert Pattern.compile(".env").matches(f"{deep}/.env")
    assert Pattern.compile("secrets/").matches(f"secrets/{deep}/x")
    assert Pattern.compile("**/x").matches(f"{deep}/x")
    assert not Pattern.compile("d/x").matches(f"{deep}/x")
    # many "**" against a long path that never matches: linear, not exponential
    start = time.monotonic()
    assert not Pattern.compile("/".join(["**"] * 20) + "/x").matches(deep)
    assert time.monotonic() - start < 2


# Covers: FR-POL-003 (part), TH-02 (part)
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (".env", ".env"),
        ("api/.env.local", ".env.*"),
        ("certs/server.pem", "*.pem"),
        ("id.key", "*.key"),
        ("secrets/x/y", "secrets/"),
        ("x/secrets/y", "secrets/"),
        ("README.md", None),
        ("env.txt", None),
        ("src/key.py", None),
        ("keys/a", None),
    ],
)
def test_default_exclusions(path: str, expected: str | None) -> None:
    found = PatternSet.compile(DEFAULT_EXCLUDE).match(path)
    assert (found.text if found else None) == expected


# (pattern, words in the message)
REJECTED = [
    ("", "is empty"),
    ("/", "is empty"),
    ("//", "is empty"),
    ("..", "'..'"),
    ("../x", "'..'"),
    ("a/../b", "'..'"),
    ("a/..", "'..'"),
    ("/../x", "'..'"),
    ("!foo", "negation"),
    ("!/a/", "negation"),
    ("[abc].txt", "character classes"),
    ("a/[x", "character classes"),
    ("a\\b", "backslash"),
    ("\\!x", "backslash"),
    ("~", "host path"),
    ("~/proj/.env", "host path"),
    ("a//b", "empty segment"),
    ("a///", "empty segment"),
    ("///x", "empty segment"),
    (".", "'.' segment"),
    ("./x", "'.' segment"),
    ("a/./b", "'.' segment"),
    ("a**", "'**' must be a whole segment"),
    ("**b", "'**' must be a whole segment"),
    ("a/x**/b", "'**' must be a whole segment"),
    ("***", "'**' must be a whole segment"),
    ("/home/me/app/.env", "absolute host path"),
    ("/home", "absolute host path"),
    ("/home/", "absolute host path"),
]


# Covers: FR-POL-009
@pytest.mark.parametrize(("pattern", "words"), REJECTED)
def test_rejected_forms(pattern: str, words: str) -> None:
    found = problem(pattern, host_top="home")
    assert found is not None
    message, fix = found
    assert words in message
    assert fix
    with pytest.raises(ValueError) as raised:
        Pattern.compile(pattern, host_top="home")
    assert str(raised.value) == message


# Covers: FR-POL-009
@pytest.mark.parametrize(
    "pattern",
    ["home/**", "x/home/y", "/srv/x", "/*/config.json", "/**/x", "/Makefile", "~$*", "a~/b"],
)
def test_accepted_near_misses(pattern: str) -> None:
    assert problem(pattern, host_top="home") is None
    assert problem("/home/me/.env", host_top=None) is None  # project at "/": nothing to compare


# Covers: FR-POL-009
@pytest.mark.parametrize(
    "path", ["", "/a", "a/", "a//b", "./a", "a/./b", "../a", "a/..", "..", f"a{chr(0)}b"]
)
def test_paths_must_be_normal_and_relative(path: str) -> None:
    with pytest.raises(ValueError, match="normal path"):
        Pattern.compile("**").matches(path)
    with pytest.raises(ValueError, match="normal path"):
        PatternSet(()).matches(path)  # an empty list still refuses the path


def test_pattern_set_first_match() -> None:
    patterns = PatternSet.compile([".env", "*.pem", "certs/"])
    found = patterns.match("certs/a.pem")
    assert found is not None
    assert found.text == "*.pem"
    assert not patterns.matches("certs.txt")


# Covers: FR-POL-005, FR-POL-009
def test_loader_reports_bad_patterns_with_lines() -> None:
    text = (
        "version: 1\nexclude:\n  - .env\n  - '[ab]'\n"
        "read_only:\n  - docs/\n  - ../x\ninclude: ['a//b']\n"
    )
    with pytest.raises(PolicyError) as caught:
        parse(text, host_cpus=4, host_top=None)
    assert caught.value.reports() == [
        (
            ".projectfence.yaml:4: exclude[1]: character classes ('[...]') are not supported",
            "use '?' for one character",
        ),
        (
            ".projectfence.yaml:7: read_only[1]: pattern may not contain '..'",
            "use a path inside the project, relative to its root",
        ),
        (
            ".projectfence.yaml:8: include[0]: pattern has an empty segment ('//')",
            "remove the extra '/'",
        ),
    ]


# Covers: FR-POL-009
def test_loader_checks_domains_with_the_domain_rules_not_the_pattern_rules() -> None:
    # Covers: FR-POL-004 (part)
    with pytest.raises(PolicyError) as caught:
        parse("version: 1\nnetwork:\n  allow: ['a//b']\n", host_cpus=4, host_top=None)
    assert caught.value.reports()[0][0].endswith("domain may not contain a path ('/')")
    policy = parse("version: 1\nnetwork:\n  allow: ['*.Example.com']\n", host_cpus=4, host_top=None)
    assert policy.allow == ("*.example.com",)


# Covers: FR-POL-009
def test_load_rejects_the_projects_own_host_path(tmp_path: Path) -> None:
    top = host_top(tmp_path)
    assert top is not None
    assert top == Path(os.path.realpath(tmp_path)).parts[1]
    (tmp_path / ".projectfence.yaml").write_text(f"version: 1\nexclude: ['/{top}/x/.env']\n")
    with pytest.raises(PolicyError, match="absolute host path"):
        load(tmp_path)


def test_host_top_of_the_root() -> None:
    assert host_top(Path("/")) is None


# Covers: FR-POL-005 (part)
def test_hostile_pattern_takes_linear_time() -> None:
    # A backtracking regular expression needs hours here; the policy file is untrusted input.
    pattern = Pattern.compile("*a" * 40 + "b")
    start = time.monotonic()
    assert not pattern.matches("a" * 255)
    assert not pattern.matches("/".join(["a" * 255] * 20))
    assert time.monotonic() - start < 2


def test_glob_agrees_with_a_reference() -> None:
    # (helper) Every short pattern against every short name, checked with a reference regex
    # (backtracking is harmless at this size).
    def words(alphabet: str, longest: int) -> list[str]:
        return [
            "".join(chars)
            for size in range(1, longest + 1)
            for chars in itertools.product(alphabet, repeat=size)
        ]

    names = [name for name in words("ab.", 4) if name not in (".", "..")]
    for part in words("ab*?", 4):
        if "**" in part:
            continue
        pattern = Pattern.compile(part)
        regex = re.compile("".join({"*": ".*", "?": "."}.get(c, re.escape(c)) for c in part))
        for name in names:
            expected = regex.fullmatch(name) is not None
            assert pattern.matches(name) is expected, (part, name)
