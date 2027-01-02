"""Read and check ``.projectfence.yaml`` (POLICY_SPEC § 1, § 2, § 4, § 7, § 8; FR-POL-003 to 005).

- The file is read without following links (``system.files.open_regular``). A symlink, FIFO or
  folder in its place is refused, so a cloned project cannot point the policy at another file.
- At most 64 KiB, UTF-8.
- YAML is composed with PyYAML's safe loader into nodes, and checked node by node, so every
  problem has a key path and a line. Only mappings, lists, strings, integers and numbers are
  accepted. Tags, booleans, nulls, dates, anchors and aliases, merge keys, non-text keys and
  duplicate keys are errors.
- Unknown keys are errors, at every level. All problems are reported together
  (``PolicyError.reports``).
- Defaults (§ 4): no file means the default policy. When the file exists but has no ``exclude``
  key, the default exclusions still apply. When the key is present, exactly that list applies
  (D37).

Patterns in ``exclude``, ``read_only`` and ``include`` are checked with ``patterns.problem``
(T2.2), each with its own line. The host-path rule needs the first segment of the project's real
location (``host_top``). Domain names in ``network.allow`` are checked and normalized with
``domains`` (T2.3).

Paths in ``replace`` are checked with ``replacements`` (T7.1), then against the ``exclude`` list in
force: only an excluded path can be replaced.
"""

import hashlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

from projectfence.errors import Category, ProjectFenceError
from projectfence.policy import domains, patterns, replacements
from projectfence.system.files import open_regular

FILE_NAME = ".projectfence.yaml"
MAX_BYTES = 64 * 1024
ON_BLOCK = ("end", "log")  # network.on_block; "log" is the default
DEFAULT_EXCLUDE = (".env", ".env.*", "*.pem", "*.key", "secrets/")

_STR = "tag:yaml.org,2002:str"
_INT = "tag:yaml.org,2002:int"
_FLOAT = "tag:yaml.org,2002:float"

# An OCI image reference: [registry[:port]/]name[/name...][:tag][@sha256:digest]. Never starts
# with "-", so it can never be read as an option by the runtime.
_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
IMAGE_REFERENCE = re.compile(
    rf"(?:[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]+)?/)?"
    rf"{_COMPONENT}(?:/{_COMPONENT})*"
    rf"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{{0,127}})?"
    rf"(?:@sha256:[0-9a-f]{{64}})?"
)


@dataclass(frozen=True)
class Limits:
    """Sandbox limits (FR-SBX-006, D58)."""

    memory_mib: int = 4096
    cpus: float = 2
    pids: int = 1024


@dataclass(frozen=True)
class Policy:
    """A checked policy. ``image`` is ``None`` for ProjectFence's own default image (D56)."""

    exclude: tuple[str, ...] = DEFAULT_EXCLUDE
    read_only: tuple[str, ...] = ()
    include: tuple[str, ...] = ()
    allow: tuple[str, ...] = ()  # network.allow
    limits: Limits = field(default_factory=Limits)
    image: str | None = None
    end_on_block: bool = False  # network.on_block: "end" (D70)
    # ``replace``: (excluded path, the file that stands in for it), in the order of the file (D68).
    replacements: tuple[tuple[str, str], ...] = ()
    source: str = "defaults"  # "file" or "defaults" (the audit event policy.loaded)
    version: int = 1
    # The SHA-256 (hex) of the exact bytes that were parsed; None for the defaults. Approval
    # (FR-POL-011) is checked and stored against it, so what is approved is what is used.
    digest: str | None = None


@dataclass(frozen=True)
class Problem:
    """One problem in the policy file: where it is, what is wrong, what to do."""

    path: str  # the key path, such as "read_only[1]"; empty for the whole file
    message: str
    fix: str
    line: int | None = None  # 1-based

    def render(self) -> tuple[str, str]:
        where = FILE_NAME + (f":{self.line}" if self.line else "")
        return f"{where}: {self.path + ': ' if self.path else ''}{self.message}", self.fix


class PolicyError(ProjectFenceError):
    """Every problem found in the policy file (exit 3)."""

    def __init__(self, problems: list[Problem]) -> None:
        if not problems:
            raise ValueError("a PolicyError needs at least one problem")
        first, fix = problems[0].render()
        super().__init__(first, fix, Category.POLICY)
        self.problems = tuple(problems)

    def reports(self) -> list[tuple[str, str]]:
        return [problem.render() for problem in self.problems]


class _Checker:
    """Walks the composed YAML nodes and collects problems."""

    def __init__(self, loader: yaml.SafeLoader, host_cpus: int) -> None:
        self.loader = loader
        self.host_cpus = host_cpus
        self.problems: list[Problem] = []
        self.seen: set[int] = set()

    def problem(self, path: str, message: str, fix: str, node: yaml.Node | None = None) -> None:
        line = node.start_mark.line + 1 if node is not None else None
        self.problems.append(Problem(path, message, fix, line))

    def plain(self, node: yaml.Node, path: str) -> bool:
        """Refuse a node met twice: an anchor and its alias (this also stops alias bombs)."""
        if id(node) in self.seen:
            self.problem(path, "anchors and aliases are not allowed", "write the value out", node)
            return False
        self.seen.add(id(node))
        return True

    def mapping(
        self, node: yaml.Node, path: str, keys: dict[str, Callable[[yaml.Node, str], None]]
    ) -> set[str]:
        """Check a mapping with the given keys; return the keys that are present."""
        if not self.plain(node, path):
            return set()
        if not isinstance(node, yaml.MappingNode) or node.tag != "tag:yaml.org,2002:map":
            self.problem(path, "expected a mapping of keys", "see the policy spec, § 2", node)
            return set()
        present: set[str] = set()
        for key_node, value_node in node.value:
            if not isinstance(key_node, yaml.ScalarNode) or key_node.tag != _STR:
                self.problem(path, "every key must be text", "use the keys of § 2", key_node)
                continue
            name = key_node.value
            full = f"{path}.{name}" if path else name
            if name in present:
                self.problem(full, "this key appears twice", "keep only one of them", key_node)
                continue
            present.add(name)
            check = keys.get(name)
            if check is not None and id(value_node) in self.seen:  # an alias: name its key's line
                self.problem(full, "anchors and aliases are not allowed", "write it out", key_node)
                continue
            if check is None:
                fix = (
                    "remove it; every path that is not excluded or read-only is writable"
                    if name == "writable"
                    else "remove it; the allowed keys are in the policy spec, § 2"
                )
                self.problem(path, f"unknown key '{name}'", fix, key_node)
                continue
            check(value_node, full)
        return present

    def text_list(
        self,
        node: yaml.Node,
        path: str,
        out: list[str],
        check: Callable[[str], tuple[str, str] | None] | None = None,
    ) -> None:
        if not self.plain(node, path):
            return
        if not isinstance(node, yaml.SequenceNode) or node.tag != "tag:yaml.org,2002:seq":
            self.problem(path, "expected a list", 'use a list, for example ["a/", "b.txt"]', node)
            return
        for index, item in enumerate(node.value):
            where = f"{path}[{index}]"
            if not self.plain(item, where):
                continue
            if not isinstance(item, yaml.ScalarNode) or item.tag != _STR or not item.value:
                self.problem(where, "expected non-empty text", "quote the value", item)
                continue
            found = check(item.value) if check is not None else None
            if found is not None:
                self.problem(where, found[0], found[1], item)
                continue
            out.append(item.value)

    def path_map(self, node: yaml.Node, path: str, out: list[tuple[str, str, yaml.Node]]) -> None:
        """The ``replace`` mapping: (excluded path, stand-in, key node) per good entry."""
        if not self.plain(node, path):
            return
        if not isinstance(node, yaml.MappingNode) or node.tag != "tag:yaml.org,2002:map":
            fix = 'write one line for each file, for example ".env": ".env.example"'
            self.problem(path, "expected a mapping of paths", fix, node)
            return
        present: set[str] = set()
        for key_node, value_node in node.value:
            if not isinstance(key_node, yaml.ScalarNode) or key_node.tag != _STR:
                self.problem(path, "every key must be text", "quote the path", key_node)
                continue
            name = key_node.value
            where = f"{path}[{name}]"
            if name in present:
                self.problem(where, "this path appears twice", "keep only one of them", key_node)
                continue
            present.add(name)
            if id(key_node) in self.seen or id(value_node) in self.seen:
                self.problem(where, "anchors and aliases are not allowed", "write it out", key_node)
                continue
            self.seen.update((id(key_node), id(value_node)))
            found = replacements.problem(name)
            if found is not None:
                self.problem(where, found[0], found[1], key_node)
            if not isinstance(value_node, yaml.ScalarNode) or value_node.tag != _STR:
                fix = "write the path of the file that stands in for it, in quotes"
                self.problem(where, "expected a path", fix, value_node)
                continue
            source = replacements.problem(value_node.value)
            if source is not None:
                self.problem(where, f"the stand-in: {source[0]}", source[1], value_node)
            if found is None and source is None:
                out.append((name, value_node.value, key_node))

    def number(self, node: yaml.Node, path: str, *, whole: bool) -> int | float | None:
        if not self.plain(node, path):
            return None
        tags = (_INT,) if whole else (_INT, _FLOAT)
        if not isinstance(node, yaml.ScalarNode) or node.tag not in tags:
            kind = "a whole number" if whole else "a number"
            self.problem(path, f"expected {kind}", f"write {kind}, without quotes", node)
            return None
        value = self.loader.construct_object(node)
        if not isinstance(value, int | float):  # cannot happen for these tags; fail closed
            self.problem(path, "expected a number", "write a number, without quotes", node)
            return None
        return value


def _check_replacements(
    checker: _Checker, entries: list[tuple[str, str, yaml.Node]], exclude: tuple[str, ...]
) -> None:
    """The rules that need the whole file: ``exclude`` may come after ``replace`` in it."""
    excluded = patterns.PatternSet.compile(exclude)
    names = {name for name, _, _ in entries}
    for name, source, node in entries:
        where = f"replace[{name}]"
        parents = name.split("/")[:-1]
        if FILE_NAME in (name, source):
            checker.problem(where, "the policy file cannot be used here", "remove it", node)
        elif not excluded.matches(name):
            fix = "add it to 'exclude', or remove it here: a file that is not excluded is copied"
            checker.problem(where, "this path is not excluded", fix, node)
        elif name == source:
            fix = "name another file, without secrets, such as '.env.example'"
            checker.problem(where, "a file cannot stand in for itself", fix, node)
        elif any("/".join(parents[:end]) in names for end in range(1, len(parents) + 1)):
            fix = "keep only one of the two: a path cannot be both a file and a folder"
            checker.problem(where, "it is inside another replaced path", fix, node)


def _check(
    loader: yaml.SafeLoader, root: yaml.Node | None, host_cpus: int, host_top: str | None
) -> Policy:
    checker = _Checker(loader, host_cpus)
    lists: dict[str, list[str]] = {"exclude": [], "read_only": [], "include": [], "allow": []}
    whole_limits: dict[str, int] = {}
    cpus: list[float] = []
    image: list[str] = []
    on_block: list[str] = []
    version: list[int] = []
    replaced: list[tuple[str, str, yaml.Node]] = []

    def check_version(node: yaml.Node, path: str) -> None:
        value = checker.number(node, path, whole=True)
        if value is None:
            return
        if value != 1:
            checker.problem(
                path, f"unknown version {value}", "set 'version: 1'; this is version 1", node
            )
            return
        version.append(1)

    def limit(name: str, minimum: int, whole: bool) -> Callable[[yaml.Node, str], None]:
        def check_limit(node: yaml.Node, path: str) -> None:
            value = checker.number(node, path, whole=whole)
            if value is None:
                return
            if whole and value < minimum:
                checker.problem(path, f"must be at least {minimum}", f"use {minimum} or more", node)
            elif not whole and not 0 < value <= checker.host_cpus:
                checker.problem(
                    path,
                    f"must be more than 0 and at most {checker.host_cpus}",
                    f"use at most {checker.host_cpus}, the CPUs this machine has",
                    node,
                )
            elif whole:
                whole_limits[name] = int(value)
            else:
                cpus.append(float(value))

        return check_limit

    def check_image(node: yaml.Node, path: str) -> None:
        if not checker.plain(node, path):
            return
        if not isinstance(node, yaml.ScalarNode) or node.tag != _STR:
            checker.problem(path, "expected text", "quote the image reference", node)
            return
        if not IMAGE_REFERENCE.fullmatch(node.value):
            checker.problem(
                path,
                "not an image reference",
                "use a reference such as docker.io/library/python:3.12",
                node,
            )
            return
        image.append(node.value)

    def check_on_block(node: yaml.Node, path: str) -> None:
        if not checker.plain(node, path):
            return
        if not isinstance(node, yaml.ScalarNode) or node.tag != _STR or node.value not in ON_BLOCK:
            fix = "'end' ends the session at a blocked attempt, 'log' only logs it"
            checker.problem(path, "expected 'end' or 'log'", fix, node)
            return
        on_block.append(node.value)

    def section(
        keys: dict[str, Callable[[yaml.Node, str], None]],
    ) -> Callable[[yaml.Node, str], None]:
        def check_section(node: yaml.Node, path: str) -> None:
            checker.mapping(node, path, keys)

        return check_section

    def domain_list(node: yaml.Node, path: str) -> None:
        checker.text_list(node, path, lists["allow"], domains.problem)

    def pattern_list(name: str) -> Callable[[yaml.Node, str], None]:
        def check(text: str) -> tuple[str, str] | None:
            return patterns.problem(text, host_top=host_top)

        return lambda node, path: checker.text_list(node, path, lists[name], check)

    top = {
        "version": check_version,
        "exclude": pattern_list("exclude"),
        "read_only": pattern_list("read_only"),
        "include": pattern_list("include"),
        "replace": lambda node, path: checker.path_map(node, path, replaced),
        "network": section({"allow": domain_list, "on_block": check_on_block}),
        "limits": section(
            {
                "memory_mib": limit("memory_mib", 512, True),
                "cpus": limit("cpus", 0, False),
                "pids": limit("pids", 64, True),
            }
        ),
        "sandbox": section({"image": check_image}),
    }
    if root is None:
        present: set[str] = set()
        checker.problem("", "the file is empty", "start it with 'version: 1'")
    else:
        present = checker.mapping(root, "", top)
    if isinstance(root, yaml.MappingNode) and "version" not in present:
        checker.problem("", "the key 'version' is missing", "add 'version: 1' at the top", root)
    exclude = tuple(lists["exclude"]) if "exclude" in present else DEFAULT_EXCLUDE
    if not any(found.path.startswith("exclude") for found in checker.problems):
        _check_replacements(checker, replaced, exclude)  # else: wrong only because exclude is
    if checker.problems:
        raise PolicyError(checker.problems)
    return Policy(
        exclude=exclude,
        read_only=tuple(lists["read_only"]),
        include=tuple(lists["include"]),
        allow=tuple(domains.normalize(name) for name in lists["allow"]),
        limits=Limits(
            memory_mib=whole_limits.get("memory_mib", Limits.memory_mib),
            cpus=cpus[0] if cpus else Limits.cpus,
            pids=whole_limits.get("pids", Limits.pids),
        ),
        image=image[0] if image else None,
        end_on_block=on_block == ["end"],
        replacements=tuple((name, source) for name, source, _ in replaced),
        source="file",
        version=version[0],
    )


def parse(text: str, *, host_cpus: int, host_top: str | None) -> Policy:
    """Check the text of a policy file. Raises ``PolicyError`` with every problem found.

    ``host_top`` is the first segment of the project's real location (``host_top()``).
    """
    loader = yaml.SafeLoader(text)
    try:
        root = loader.get_single_node()
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        line = mark.line + 1 if mark is not None else None
        reason = exc.problem or "it is not valid YAML"
        raise PolicyError([Problem("", reason, "fix the YAML syntax", line)]) from None
    except yaml.YAMLError:
        raise PolicyError([Problem("", "it is not valid YAML", "fix the YAML syntax")]) from None
    finally:
        loader.dispose()
    return _check(loader, root, host_cpus, host_top)


def host_top(project_root: Path) -> str | None:
    """The first segment of the project's real location, such as ``home``; ``None`` for ``/``."""
    parts = Path(os.path.realpath(project_root)).parts
    return parts[1] if len(parts) > 1 else None


def _read(project_root: Path) -> bytes | None:
    """The file's bytes, or ``None`` if there is no policy file."""
    try:
        fd = open_regular(project_root, FILE_NAME)
    except FileNotFoundError:
        return None
    except OSError:
        raise PolicyError(
            [
                Problem(
                    "",
                    "the policy file is not a regular file (a symlink, a folder or a special file)",
                    "replace it with a regular file",
                )
            ]
        ) from None
    with os.fdopen(fd, "rb") as handle:
        return handle.read(MAX_BYTES + 1)


def load(project_root: Path, *, host_cpus: int | None = None) -> Policy:
    """Load the policy of the project at ``project_root`` (a resolved, real folder).

    Returns the default policy if the file does not exist. Raises ``PolicyError`` (exit 3).
    """
    cpus = host_cpus if host_cpus is not None else (os.cpu_count() or 1)
    data = _read(project_root)
    if data is None:
        return Policy()
    if len(data) > MAX_BYTES:
        raise PolicyError([Problem("", "the file is larger than 64 KiB", "make it smaller")])
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        line = data[: exc.start].count(b"\n") + 1
        raise PolicyError(
            [Problem("", "the file is not UTF-8", "save it as UTF-8", line)]
        ) from None
    policy = parse(text, host_cpus=cpus, host_top=host_top(project_root))
    return replace(policy, digest=hashlib.sha256(data).hexdigest())
