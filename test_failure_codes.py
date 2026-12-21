import unittest

from delegation.diagnostics import failure_code


class FailureCodeTests(unittest.TestCase):
    def test_timeout_reason_beats_protocol(self):
        cases = (
            ("idle", "timeout_idle"),
            ("limit", "timeout_limit"),
            ("stopped", "stopped"),
        )
        for reason, expected in cases:
            with self.subTest(reason=reason):
                self.assertEqual(
                    failure_code({"reason": reason}, "protocol", None), expected
                )

    def test_auth_beats_legacy_reason(self):
        self.assertEqual(failure_code(None, "auth", "操作被拒绝"), "auth")

    def test_invalid_code_is_unknown(self):
        for code in ([], ["auth"], "bogus", "未知码"):
            with self.subTest(code=code):
                self.assertEqual(failure_code(None, code, "执行未成功"), "unknown")

    def test_missing_file_read_is_evidence(self):
        self.assertEqual(failure_code(None, None, "未完成指定文件读取"), "evidence")


if __name__ == "__main__":
    unittest.main()
