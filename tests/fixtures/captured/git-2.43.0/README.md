# Captured git 2.43.0 output (T2.5)

Raw stdout of the commands the project inspector (`src/projectfence/project/inspect.py`) runs,
on the sample repository of `tests/support/repos.py`. `tests/unit/test_inspect_parse.py` parses
these files without running git.

- Captured on 2026-12-04, Ubuntu 24.04, git 2.43.0, with
  `.venv/bin/python tests/fixtures/captured/capture_git.py` (hardened git, a temporary folder).
- Object hashes of the submodule commit and `.gitmodules` differ on every capture; nothing reads
  them.
- `check-attr-filter.out` is the answer for the input `big.bin`, `a.txt`, `dir/x.txt`.

What the captures show:
- A separate repository (not a submodule) is one entry ending in `/`, in both `--others`
  (`tools/other/`) and `--others --ignored` (`vendor/dep/`). Its files are never listed.
- A FIFO is never listed by `--others`; `pipe` shows only because a tracked file became one.
- Names with a newline or bytes that are not UTF-8 come back exactly, NUL-terminated.
