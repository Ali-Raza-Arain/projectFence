"""Host-code files (SESSION_SPEC § 5, FR-REV-004, TH-13): files that can run code on the host
later, or that steer future agent sessions, each with the reason shown in review."""

from projectfence.policy import PatternSet

_STEERS = "changes how Claude Code behaves in this project"
_HOOKS = "runs on your next git command (git hooks)"
_CI = "runs in CI"

_WHY: tuple[tuple[str, str], ...] = (
    (".claude/", _STEERS),
    ("CLAUDE.md", _STEERS),
    ("CLAUDE.local.md", _STEERS),
    ("AGENTS.md", "steers coding agents in this project"),
    (".mcp.json", "starts programs for Claude Code (MCP servers)"),
    (".envrc", "runs when you cd into the folder (direnv)"),
    (".npmrc", "changes where npm gets packages from, and how it runs"),
    (".github/workflows/", _CI),
    (".github/actions/", _CI),
    (".gitlab-ci.yml", _CI),
    (".vscode/", "can run tasks when you open the folder in the editor"),
    (".devcontainer/", "runs when the dev container is built or opened"),
    (".husky/", _HOOKS),
    (".githooks/", _HOOKS),
    (".pre-commit-config.yaml", _HOOKS),
    (".gitattributes", "changes how git shows and converts files"),
    (".gitmodules", "changes where git gets submodules from"),
)
_PATTERNS = PatternSet.compile(text for text, _ in _WHY)
_REASONS = dict(_WHY)


def why(path: str) -> str | None:
    """Why a change to ``path`` deserves a closer look, or ``None``."""
    found = _PATTERNS.match(path)
    return None if found is None else _REASONS[found.text]
