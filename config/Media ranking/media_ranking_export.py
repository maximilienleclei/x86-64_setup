#!/usr/bin/env python3
"""Publish Brave's ``consume`` bookmark folder to the media_ranking repository.

Only ranking bookmarks are published: those whose name starts with one of
RANKING_PREFIXES (``μ rating``, ``# ratings``, ``f(μ rating,# ratings)``, ...).
Any other bookmark (a page title Brave gave it, a chapter being read) stays
private, and a folder left empty is dropped. The result is a bookmarks HTML
file every browser imports; it is committed and pushed when it changed.

Usage: x86-64-setup-media-ranking BOOKMARKS REPOSITORY
"""

import html
import json
import subprocess
import sys
from pathlib import Path

SOURCE_FOLDER = "consume"
OUTPUT_NAME = "media_ranking"
RANKING_PREFIXES = ("μ", "#", "f(", "misc", "revenue", "popular")


def is_ranking(name: str) -> bool:
    return name.startswith(RANKING_PREFIXES)


def source_folder(bookmarks: dict) -> dict:
    """The ``consume`` folder, directly in the bookmark bar or one level down."""
    bar = bookmarks["roots"]["bookmark_bar"]["children"]
    for node in bar + [c for n in bar if n["type"] == "folder" for c in n["children"]]:
        if node["type"] == "folder" and node["name"] == SOURCE_FOLDER:
            return node
    raise SystemExit(f"No bookmark folder named {SOURCE_FOLDER!r}")


def folder_lines(folder: dict, name: str, depth: int) -> list[str]:
    """The folder's HTML lines, or none when it holds no ranking bookmark."""
    indent = "    " * depth
    body = []
    for node in folder["children"]:
        if node["type"] == "folder":
            body += folder_lines(node, node["name"], depth + 1)
        elif is_ranking(node["name"]):
            body.append(
                f'{indent}    <DT><A HREF="{html.escape(node["url"])}">'
                f'{html.escape(node["name"])}</A>'
            )
    if not body:
        return []
    return [
        f"{indent}<DT><H3>{html.escape(name)}</H3>",
        f"{indent}<DL><p>",
        *body,
        f"{indent}</DL><p>",
    ]


def export(bookmarks: dict) -> str:
    lines = [
        "<!DOCTYPE NETSCAPE-Bookmark-file-1>",
        '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
        "<TITLE>Bookmarks</TITLE>",
        "<H1>Bookmarks</H1>",
        "<DL><p>",
        *folder_lines(source_folder(bookmarks), OUTPUT_NAME, 1),
        "</DL><p>",
    ]
    return "\n".join(lines) + "\n"


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), *args],
        check=True, capture_output=True, text=True,
    ).stdout


def publish(bookmarks_path: Path, repository: Path) -> None:
    output = repository / f"{OUTPUT_NAME}.html"
    text = export(json.loads(bookmarks_path.read_text(encoding="utf-8")))
    if not output.exists() or output.read_text(encoding="utf-8") != text:
        output.write_text(text, encoding="utf-8")
        git(repository, "add", output.name)
        git(repository, "commit", "--quiet", "-m", "Update the bookmarks from Brave")
        print("Committed the new bookmarks")
    # Also pushes a commit an earlier run could not push (no network).
    if git(repository, "rev-list", "@{upstream}..HEAD").strip():
        git(repository, "push", "--quiet")
        print("Pushed")


if __name__ == "__main__":
    publish(Path(sys.argv[1]), Path(sys.argv[2]))
