import unittest
from pathlib import Path


MAX_FILE_LINES = 250
_IGNORED_DIRECTORIES = {
    ".git",
    ".cache",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".pyright",
    ".tox",
    ".nox",
    "logs",
    "data",
    "trash",
    "temp",
}


def _repository_text_files(project_root: Path):
    """Yield project files for which a source-line limit is meaningful."""
    for path in project_root.rglob("*"):
        relative_path = path.relative_to(project_root)
        if (
            not path.is_file()
            or path.is_symlink()
            or any(part in _IGNORED_DIRECTORIES for part in relative_path.parts)
        ):
            continue

        try:
            contents = path.read_text()
        except (OSError, UnicodeDecodeError):
            # Binary assets and files with a non-text encoding do not have
            # source lines that can be split into smaller modules.
            continue
        yield relative_path, len(contents.splitlines())


class RepositoryFileSizeTests(unittest.TestCase):
    def test_repository_text_files_fit_within_the_agents_limit(self) -> None:
        project_root = Path(__file__).parents[1]
        oversized = dict(
            sorted(
                (
                    (relative_path, line_count)
                    for relative_path, line_count in _repository_text_files(project_root)
                    if line_count > MAX_FILE_LINES
                ),
                key=lambda item: str(item[0]),
            )
        )

        if oversized:
            details = "\n".join(
                f"{line_count:>4} lines: {relative_path}"
                for relative_path, line_count in oversized.items()
            )
            self.fail(
                f"Repository text files must be <= {MAX_FILE_LINES} lines:\n{details}"
            )


if __name__ == "__main__":
    unittest.main()
