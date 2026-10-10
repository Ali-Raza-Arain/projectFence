"""A static check: only ``system/run.py`` may start programs, and nobody may use a shell (T1.5).

ruff's S603/S607 miss some calls, for example a literal list with an absolute path (T1.1 review),
so this AST check is the real guard. ``tests/unit/test_no_shell.py`` runs it over ``src/``.
"""

import ast

PROCESS_MODULES = frozenset({"subprocess", "pty"})
OS_PREFIXES = ("system", "popen", "exec", "spawn", "posix_spawn", "fork")
ASYNCIO_NAMES = frozenset({"create_subprocess_exec", "create_subprocess_shell"})
DYNAMIC_IMPORTERS = frozenset({"__import__", "import_module"})


def _is_os_process_name(name: str) -> bool:
    return name.startswith(OS_PREFIXES)


def find_violations(source: str, filename: str, *, may_start_programs: bool) -> list[str]:
    """Return one message per violation in ``source``. Empty means clean."""
    found: list[str] = []
    tree = ast.parse(source, filename=filename)
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        where = f"{filename}:{line}"
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in PROCESS_MODULES and not may_start_programs:
                    found.append(f"{where}: imports {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".")[0]
            if module in PROCESS_MODULES and not may_start_programs:
                found.append(f"{where}: imports from {node.module}")
            if module == "os":
                for alias in node.names:
                    if _is_os_process_name(alias.name):
                        found.append(f"{where}: imports os.{alias.name}")
            if module == "asyncio":
                for alias in node.names:
                    if alias.name in ASYNCIO_NAMES:
                        found.append(f"{where}: imports asyncio.{alias.name}")
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            owner, attr = node.value.id, node.attr
            if owner == "os" and _is_os_process_name(attr):
                found.append(f"{where}: uses os.{attr}")
            if owner == "asyncio" and attr in ASYNCIO_NAMES:
                found.append(f"{where}: uses asyncio.{attr}")
        elif isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg == "shell" and not (
                    isinstance(keyword.value, ast.Constant) and keyword.value.value is False
                ):
                    found.append(f"{where}: passes shell= other than False")
            callee = node.func
            name = (
                callee.id
                if isinstance(callee, ast.Name)
                else callee.attr
                if isinstance(callee, ast.Attribute)
                else ""
            )
            if name in DYNAMIC_IMPORTERS and any(
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
                and arg.value.split(".")[0] in PROCESS_MODULES
                for arg in node.args
            ):
                found.append(f"{where}: imports a process module dynamically")
    return found
