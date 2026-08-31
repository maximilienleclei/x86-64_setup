import unittest
from pathlib import Path


class StepFileSizeTests(unittest.TestCase):
    def test_step_python_files_fit_within_the_ne_setup_app_data_limit(self) -> None:
        project_root = Path(__file__).parents[1]
        limit_path = project_root / "step/ne_setup_app_data.py"
        limit = len(limit_path.read_text().splitlines())

        oversized = {
            path.relative_to(project_root): len(path.read_text().splitlines())
            for path in (project_root / "step").glob("*.py")
            if len(path.read_text().splitlines()) > limit
        }

        self.assertEqual(oversized, {})


if __name__ == "__main__":
    unittest.main()
