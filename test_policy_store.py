"""policy_store 单元测试。"""

from __future__ import annotations

import copy
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

from policy_store import DEFAULT_PROFILES, load_policy, update_policy


def _has_chinese(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


class PolicyStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.db_path = self.root / "nested" / "dir" / "policy.sqlite3"

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _custom_profiles(self, offset: int = 1) -> dict[str, dict[str, int]]:
        profiles = copy.deepcopy(DEFAULT_PROFILES)
        profiles["review"]["idle"] += offset
        profiles["review"]["limit"] += offset + 2
        return profiles

    def test_load_missing_file_returns_defaults_without_creating_file(self) -> None:
        result = load_policy(self.db_path)

        self.assertEqual(result["version"], 0)
        self.assertEqual(result["profiles"], DEFAULT_PROFILES)
        self.assertEqual(result["defaults"], DEFAULT_PROFILES)
        self.assertEqual(result["history"], [])
        self.assertFalse(self.db_path.exists())
        self.assertFalse(self.db_path.parent.exists())

    def test_load_returns_isolated_copies(self) -> None:
        first = load_policy(self.db_path)
        first["profiles"]["review"]["idle"] = 999
        first["defaults"]["review"]["idle"] = 888

        second = load_policy(self.db_path)
        self.assertEqual(second["profiles"]["review"]["idle"], 5)
        self.assertEqual(second["defaults"]["review"]["idle"], 5)

    def test_update_creates_parent_dirs_and_schema(self) -> None:
        updated_profiles = self._custom_profiles(offset=1)
        result = update_policy(self.db_path, 0, profiles=updated_profiles)

        self.assertTrue(self.db_path.exists())
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["profiles"], updated_profiles)
        self.assertEqual(result["defaults"], DEFAULT_PROFILES)
        self.assertEqual(len(result["history"]), 1)

        entry = result["history"][0]
        self.assertEqual(entry["version"], 1)
        self.assertEqual(entry["profiles"], updated_profiles)
        self.assertEqual(entry["source"], "update")
        self.assertIsInstance(entry["at"], str)
        parsed_at = datetime.fromisoformat(entry["at"])
        self.assertIsNotNone(parsed_at.tzinfo)

        self.assertEqual(load_policy(self.db_path), result)

        conn = sqlite3.connect(str(self.db_path))
        try:
            cols = [
                row[1]
                for row in conn.execute("PRAGMA table_info(timeout_versions)").fetchall()
            ]
        finally:
            conn.close()
        self.assertEqual(cols, ["version", "profiles", "at", "source"])

    def test_multiple_updates_history_newest_first(self) -> None:
        p1 = self._custom_profiles(offset=1)
        p2 = self._custom_profiles(offset=3)

        r1 = update_policy(self.db_path, 0, profiles=p1)
        r2 = update_policy(self.db_path, 1, profiles=p2)

        self.assertEqual(r1["version"], 1)
        self.assertEqual(r2["version"], 2)
        self.assertEqual([item["version"] for item in r2["history"]], [2, 1])
        self.assertEqual(r2["history"][0]["profiles"], p2)
        self.assertEqual(r2["history"][1]["profiles"], p1)

    def test_rollback_to_previous_version_and_version_zero(self) -> None:
        p1 = self._custom_profiles(offset=1)
        p2 = self._custom_profiles(offset=3)

        update_policy(self.db_path, 0, profiles=p1)
        update_policy(self.db_path, 1, profiles=p2)

        r3 = update_policy(self.db_path, 2, rollback=1)
        self.assertEqual(r3["version"], 3)
        self.assertEqual(r3["profiles"], p1)
        self.assertEqual(r3["history"][0]["source"], "rollback:1")
        self.assertEqual([item["version"] for item in r3["history"]], [3, 2, 1])

        r4 = update_policy(self.db_path, 3, rollback=0)
        self.assertEqual(r4["version"], 4)
        self.assertEqual(r4["profiles"], DEFAULT_PROFILES)
        self.assertEqual(r4["history"][0]["source"], "rollback:0")
        self.assertEqual([item["version"] for item in r4["history"]], [4, 3, 2, 1])

    def test_rollback_zero_from_initial_state_creates_version_one(self) -> None:
        r1 = update_policy(self.db_path, 0, rollback=0)
        self.assertEqual(r1["version"], 1)
        self.assertEqual(r1["profiles"], DEFAULT_PROFILES)
        self.assertEqual(r1["history"][0]["source"], "rollback:0")

    def test_mutually_exclusive_profiles_and_rollback(self) -> None:
        with self.assertRaises(ValueError) as ctx1:
            update_policy(self.db_path, 0)
        self.assertTrue(_has_chinese(str(ctx1.exception)))

        with self.assertRaises(ValueError) as ctx2:
            update_policy(self.db_path, 0, profiles=DEFAULT_PROFILES, rollback=0)
        self.assertTrue(_has_chinese(str(ctx2.exception)))

        self.assertFalse(self.db_path.exists())

    def test_boundary_values_valid(self) -> None:
        boundary_profiles = {
            "review": {"idle": 1, "limit": 1, "grace": 0},
            "implement": {"idle": 1440, "limit": 1440, "grace": 0},
            "complex": {"idle": 1, "limit": 1440, "grace": 1439},
            "assets": {"idle": 10, "limit": 20, "grace": 10},
        }
        result = update_policy(self.db_path, 0, profiles=boundary_profiles)
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["profiles"], boundary_profiles)

    def test_invalid_profiles_raise_value_error_in_chinese(self) -> None:
        cases: list[object] = [
            "not-a-dict",
            {k: v for k, v in DEFAULT_PROFILES.items() if k != "assets"},
            {**DEFAULT_PROFILES, "extra": {"idle": 5, "limit": 10, "grace": 2}},
            {**DEFAULT_PROFILES, 123: {"idle": 5, "limit": 10, "grace": 2}},
            {**DEFAULT_PROFILES, "review": "not-a-dict"},
            {**DEFAULT_PROFILES, "review": {"idle": 5, "limit": 10}},
            {
                **DEFAULT_PROFILES,
                "review": {"idle": 5, "limit": 10, "grace": 2, "extra": 1},
            },
            {**DEFAULT_PROFILES, "review": {"idle": True, "limit": 10, "grace": 2}},
            {**DEFAULT_PROFILES, "review": {"idle": 5.0, "limit": 10, "grace": 2}},
            {**DEFAULT_PROFILES, "review": {"idle": "5", "limit": 10, "grace": 2}},
            {**DEFAULT_PROFILES, "review": {"idle": 0, "limit": 10, "grace": 2}},
            {**DEFAULT_PROFILES, "review": {"idle": 11, "limit": 10, "grace": 0}},
            {**DEFAULT_PROFILES, "review": {"idle": 5, "limit": 1441, "grace": 2}},
            {**DEFAULT_PROFILES, "review": {"idle": 5, "limit": 10, "grace": -1}},
            {**DEFAULT_PROFILES, "review": {"idle": 5, "limit": 10, "grace": 6}},
        ]

        for bad_profiles in cases:
            with self.subTest(bad_profiles=bad_profiles):
                with self.assertRaises(ValueError) as ctx:
                    update_policy(self.db_path, 0, profiles=bad_profiles)  # type: ignore[arg-type]
                self.assertTrue(_has_chinese(str(ctx.exception)))

        self.assertFalse(self.db_path.exists())

    def test_invalid_version_and_rollback_args(self) -> None:
        for bad_ver in (-1, True, 1.0, "0"):
            with self.subTest(bad_ver=bad_ver):
                with self.assertRaises(ValueError) as ctx:
                    update_policy(self.db_path, bad_ver, profiles=DEFAULT_PROFILES)  # type: ignore[arg-type]
                self.assertTrue(_has_chinese(str(ctx.exception)))

        for bad_rb in (-1, False, 1.0, "0", 1):
            with self.subTest(bad_rb=bad_rb):
                with self.assertRaises(ValueError) as ctx:
                    update_policy(self.db_path, 0, rollback=bad_rb)  # type: ignore[arg-type]
                self.assertTrue(_has_chinese(str(ctx.exception)))

        self.assertFalse(self.db_path.exists())

    def test_stale_expected_version_raises_runtime_error(self) -> None:
        with self.assertRaises(RuntimeError) as ctx0:
            update_policy(self.db_path, 1, profiles=DEFAULT_PROFILES)
        self.assertTrue(_has_chinese(str(ctx0.exception)))
        self.assertFalse(self.db_path.exists())

        update_policy(self.db_path, 0, profiles=self._custom_profiles(offset=1))

        with self.assertRaises(RuntimeError) as ctx1:
            update_policy(self.db_path, 0, profiles=self._custom_profiles(offset=2))
        self.assertTrue(_has_chinese(str(ctx1.exception)))

        with self.assertRaises(RuntimeError) as ctx2:
            update_policy(self.db_path, 2, rollback=0)
        self.assertTrue(_has_chinese(str(ctx2.exception)))

        with self.assertRaises(ValueError) as ctx3:
            update_policy(self.db_path, 1, rollback=99)
        self.assertTrue(_has_chinese(str(ctx3.exception)))

        self.assertEqual(load_policy(self.db_path)["version"], 1)

    def test_empty_existing_db_file_loads_version_zero(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path.touch()

        result = load_policy(self.db_path)
        self.assertEqual(result["version"], 0)
        self.assertEqual(result["profiles"], DEFAULT_PROFILES)
        self.assertEqual(result["history"], [])

    def test_concurrent_updates_optimistic_locking(self) -> None:
        worker_count = 6
        barrier = threading.Barrier(worker_count)
        successes: list[int] = []
        conflicts: list[RuntimeError] = []
        errors: list[BaseException] = []
        lock = threading.Lock()

        def worker(idx: int) -> None:
            profiles = self._custom_profiles(offset=idx + 1)
            barrier.wait()
            try:
                res = update_policy(self.db_path, 0, profiles=profiles)
                with lock:
                    successes.append(res["version"])
            except RuntimeError as exc:
                with lock:
                    conflicts.append(exc)
            except BaseException as exc:  # pragma: no cover
                with lock:
                    errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(i,)) for i in range(worker_count)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(successes, [1])
        self.assertEqual(len(conflicts), worker_count - 1)
        for exc in conflicts:
            self.assertTrue(_has_chinese(str(exc)))
        self.assertEqual(load_policy(self.db_path)["version"], 1)


if __name__ == "__main__":
    unittest.main()
