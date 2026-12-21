from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from projects import detect_project


def _git(cwd: Path, *args: str) -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )


class DetectProjectTests(unittest.TestCase):
    def test_non_git_and_invalid_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plain = Path(tmp) / "plain-dir"
            plain.mkdir()
            self.assertIsNone(detect_project(plain))
            self.assertIsNone(detect_project(str(plain / "missing")))
        self.assertIsNone(detect_project(None))
        self.assertIsNone(detect_project(""))

    def test_local_repo_and_subdir_without_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "melon_board-1"
            repo.mkdir()
            _git(repo, "init")
            sub = repo / "src" / "nested"
            sub.mkdir(parents=True)

            self.assertEqual(detect_project(str(repo)), "melon_board-1")
            self.assertEqual(detect_project(sub), "melon_board-1")

    def test_origin_preferred_and_strips_git_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "local-dir"
            repo.mkdir()
            _git(repo, "init")

            _git(
                repo,
                "remote",
                "add",
                "origin",
                "https://example.com/org/Melon-Board.git",
            )
            self.assertEqual(detect_project(repo), "Melon-Board")

            _git(repo, "remote", "set-url", "origin", "git@example.com:org/ssh_repo.git")
            self.assertEqual(detect_project(repo), "ssh_repo")

            _git(repo, "remote", "set-url", "origin", "https://example.com/org/甜瓜看板/")
            self.assertEqual(detect_project(repo), "甜瓜看板")

    def test_worktree_shares_main_repo_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            main_repo = Path(tmp) / "main-repo"
            main_repo.mkdir()
            _git(main_repo, "init")
            _git(main_repo, "commit", "--allow-empty", "-m", "init")

            wt_dir = Path(tmp) / "wt-feature"
            _git(main_repo, "worktree", "add", "-b", "feature", str(wt_dir))
            wt_sub = wt_dir / "nested"
            wt_sub.mkdir()

            self.assertEqual(detect_project(wt_dir), "main-repo")
            self.assertEqual(detect_project(wt_sub), "main-repo")

            _git(
                main_repo,
                "remote",
                "add",
                "origin",
                "https://example.com/team/shared_origin.git",
            )
            self.assertEqual(detect_project(main_repo), "shared_origin")
            self.assertEqual(detect_project(wt_dir), "shared_origin")

    def test_name_validation_charset_and_length(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "甜瓜_Board-2026"
            repo.mkdir()
            _git(repo, "init")
            self.assertEqual(detect_project(repo), "甜瓜_Board-2026")

            max_name = "a" * 48
            _git(repo, "remote", "add", "origin", f"https://example.com/o/{max_name}.git")
            self.assertEqual(detect_project(repo), max_name)

            too_long = "a" * 49
            _git(repo, "remote", "set-url", "origin", f"https://example.com/o/{too_long}.git")
            self.assertIsNone(detect_project(repo))

            _git(repo, "remote", "set-url", "origin", "https://example.com/o/bad.name.git")
            self.assertIsNone(detect_project(repo))

            bad_dir = Path(tmp) / "bad name!"
            bad_dir.mkdir()
            _git(bad_dir, "init")
            self.assertIsNone(detect_project(bad_dir))


if __name__ == "__main__":
    unittest.main()
