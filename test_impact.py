import unittest

from impact import compare


def row(task, profile="p", version=1, timeout=False):
    return {"task": task, "profile": profile, "version": version, "timeout": timeout}


class CompareTest(unittest.TestCase):
    def test_dedup_any_round_timeout(self):
        rows = [
            row("a", timeout=False),
            row("a", timeout=True),
            row("a", timeout=False),
            row("b"),
        ]
        self.assertEqual(compare(rows, "p", 1)["after"], {"total": 2, "timeouts": 1})

    def test_only_adjacent_versions(self):
        rows = [
            row("a", version=0, timeout=True),
            row("b", version=1, timeout=True),
            row("c", version=2, timeout=True),
            row("d", version=3, timeout=True),
        ]
        result = compare(rows, "p", 1)
        self.assertEqual(result["before"], {"total": 1, "timeouts": 1})
        self.assertEqual(result["after"], {"total": 1, "timeouts": 1})

    def test_only_requested_profile(self):
        rows = [row("a", profile="q", timeout=True), row("b")]
        self.assertEqual(compare(rows, "p", 1)["after"], {"total": 1, "timeouts": 0})

    def test_no_samples(self):
        self.assertEqual(
            compare([], "p", 1),
            {
                "before": {"total": 0, "timeouts": 0},
                "after": {"total": 0, "timeouts": 0},
                "delta": None,
            },
        )

    def test_version_zero_has_no_before(self):
        rows = [row(t, version=0, timeout=True) for t in "abc"]
        result = compare(rows, "p", 0)
        self.assertEqual(result["before"], {"total": 0, "timeouts": 0})
        self.assertEqual(result["after"], {"total": 3, "timeouts": 3})
        self.assertIsNone(result["delta"])

    def test_delta_positive(self):
        rows = [row(t, version=0) for t in "abc"]
        rows += [row(t, version=1, timeout=True) for t in "abc"]
        self.assertEqual(compare(rows, "p", 1)["delta"], 100.0)

    def test_delta_negative(self):
        rows = [row(t, version=0, timeout=True) for t in "abc"]
        rows += [row(t, version=1) for t in "abc"]
        self.assertEqual(compare(rows, "p", 1)["delta"], -100.0)

    def test_delta_rounded_one_decimal(self):
        rows = [row("a", version=0, timeout=True), row("b", version=0), row("c", version=0)]
        rows += [row("a", timeout=True), row("b", timeout=True), row("c")]
        self.assertEqual(compare(rows, "p", 1)["delta"], 33.3)

    def test_delta_none_when_side_too_small(self):
        rows = [row("a", version=0, timeout=True), row("b", version=0)]
        rows += [row(t, timeout=True) for t in "abc"]
        self.assertIsNone(compare(rows, "p", 1)["delta"])
        rows = [row(t, version=0, timeout=True) for t in "abc"]
        rows += [row("a", timeout=True), row("b")]
        self.assertIsNone(compare(rows, "p", 1)["delta"])

    def test_input_not_modified(self):
        rows = [row("a", version=0), row("a", timeout=True), row("b", profile="q")]
        snapshot = [dict(r) for r in rows]
        compare(rows, "p", 1)
        self.assertEqual(rows, snapshot)


if __name__ == "__main__":
    unittest.main()
