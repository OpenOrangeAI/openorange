"""Which files a folder's own ignore files leave out, read as git reads them (gitignore(5)), for a repo oo can't ask git
about and any folder that moves as plain files: each folder's .gitignore, and more rules before them (a repo's
.git/info/exclude). Plain functions, no git.

A line is a pattern, but for a blank one and a # comment; trailing spaces don't count unless one is escaped (\\ ). !
negates; a trailing / matches folders only; a / at its start or middle ties it to its file's folder, else it matches a
name at any depth below. * and ? match within a name, [..] a set, **/ any folders, /** all inside, and \\ escapes. The
last rule that matches decides, and a deeper file's come later; a folder left out is never entered, so nothing in it
comes back."""

from __future__ import annotations

import os
from pathlib import Path
import re

Rule = tuple[re.Pattern, bool, bool, bool, str]  # (pattern, negated, folders only, tied to its folder, that folder)


def rules(text: str, base: str = "") -> list[Rule]:
    """The rules of one ignore file in BASE (its folder, relative to the root; "" for the root), in its order."""
    found = []
    for line in text.splitlines():
        line = re.sub(r"(?<!\\) +$", "", line)
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        line = line[1:] if negated else line
        folders = line.endswith("/")
        line = line.rstrip("/")
        if line:
            tied = "/" in line
            found.append((re.compile(_regex(line.removeprefix("/") if tied else line)), negated, folders, tied, base))
    return found


def _regex(glob: str) -> str:
    """A pattern's glob as a regular expression for a whole path (or a name)."""
    parts, index = [], 0
    while index < len(glob):
        if glob.startswith("**/", index) and (index == 0 or glob[index - 1] == "/"):
            parts.append("(?:.*/)?")
            index += 3
        elif glob.startswith("/**", index) and index + 3 == len(glob):
            parts.append("/.*")
            index += 3
        elif glob[index] == "*":
            parts.append("[^/]*")
            index = len(glob) - len(glob[index:].lstrip("*"))
        elif glob[index] == "?":
            parts.append("[^/]")
            index += 1
        elif glob[index] == "[" and "]" in glob[index + 2:]:
            end = glob.index("]", index + 2)
            inner = glob[index + 1:end].replace("\\", "\\\\")
            parts.append("[" + ("^" + inner[1:] if inner[:1] in "!^" else inner) + "]")
            index = end + 1
        else:
            escaped = glob[index] == "\\" and index + 1 < len(glob)
            parts.append(re.escape(glob[index + escaped]))
            index += 1 + escaped
    return "".join(parts)


def ignored(found: list[Rule], rel: str, folder: bool) -> bool:
    """Whether REL (relative to the root, a FOLDER or a file) is left out: the last of FOUND that matches it decides."""
    verdict = False
    for pattern, negated, folders, tied, base in found:
        if (folders and not folder) or (base and not rel.startswith(base + "/")):
            continue
        inner = rel[len(base) + 1:] if base else rel
        if pattern.fullmatch(inner if tied else inner.rsplit("/", 1)[-1]):
            verdict = not negated
    return verdict


def walk(root: Path, first: str = "") -> tuple[list[str], list[str]]:
    """The files under ROOT its ignore files keep, and those they leave out outside a folder left out whole, each
    relative to ROOT and sorted. FIRST is rules read before every .gitignore (a repo's .git/info/exclude). A folder
    named .git, or with its own .git (another repo), is never entered; a link is a file, never followed."""
    found, kept, left = rules(first), [], []
    for folder, folders, names in os.walk(root):
        here = Path(folder).relative_to(root).as_posix()
        here = "" if here == "." else here
        try:
            found += rules((Path(folder) / ".gitignore").read_text("utf-8", "surrogateescape"), here)
        except OSError:
            pass
        links = [name for name in folders if os.path.islink(os.path.join(folder, name))]
        folders[:] = sorted(name for name in folders if name not in links and name != ".git"
                            and not os.path.lexists(os.path.join(folder, name, ".git"))
                            and not ignored(found, f"{here}/{name}".lstrip("/"), True))
        for name in [*names, *links]:
            rel = f"{here}/{name}".lstrip("/")
            (left if ignored(found, rel, False) else kept).append(rel)
    return sorted(kept), sorted(left)
