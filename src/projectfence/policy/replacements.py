"""The paths in ``replace`` (POLICY_SPEC § 5.1; F-15, D68; T7.1).

``replace`` maps an excluded path to the project file that stands in for it. Both are plain paths
relative to the project root, never patterns: one entry names exactly one file, so the approval
screen shows everything the entry can do.

``problem`` checks the text alone. That the replaced path is excluded is checked by the loader,
and the stand-in itself (a regular file that git tracks) by ``workspace.replacements``, because
that needs the project.
"""


def problem(text: str) -> tuple[str, str] | None:
    """``(message, fix)`` if ``text`` is not a plain path inside the project, else ``None``."""
    if not text:
        return "path is empty", "write a path such as '.env'"
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        return "path may not contain control characters", "rename the file"
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return "path is not valid text", "write the path as plain text"
    if "\\" in text:
        return "path may not contain a backslash", "use '/' between folders"
    if any(char in text for char in "*?[") or text.startswith("!"):
        return "expected one path, not a pattern", "add one line for each file"
    if text.startswith("/") or text == "~" or text.startswith("~/"):
        return "expected a path relative to the project root", "remove the leading '/' or '~'"
    if text.endswith("/"):
        return "expected a file, not a folder", "add one line for each file"
    segments = text.split("/")
    if ".." in segments:
        return "path may not contain '..'", "use a path inside the project, relative to its root"
    if "" in segments or "." in segments:
        return "path has an empty or '.' segment", "write it in its short form, such as 'a/b.txt'"
    if any(segment.lower() == ".git" for segment in segments):
        return "path may not lead into .git", "use a file of the project itself"
    return None
