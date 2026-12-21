from pathlib import Path
import os, tempfile, unittest
from revision import MAX_BYTES, digest, snapshot

class TestRevision(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        (self.root / "a.txt").write_text("你好\n", encoding="utf-8")
        (self.root / "sub").mkdir()
        (self.root / "sub/b.txt").write_text("world", encoding="utf-8")
    def tearDown(self): self._td.cleanup()

    def assertBad(self, names):
        with self.assertRaises(ValueError) as ctx: snapshot(self.root, names)
        self.assertRegex(str(ctx.exception), r"[\u4e00-\u9fff]")

    def test_snapshot_ok_and_limit(self):
        self.assertEqual(snapshot(self.root, ["a.txt", "sub/b.txt"]), {"a.txt": "你好\n", "sub/b.txt": "world"})
        (self.root / "exact.txt").write_bytes(b"x" * MAX_BYTES)
        self.assertEqual(len(snapshot(self.root, ["exact.txt"])["exact.txt"]), MAX_BYTES)
        for f, n in [("over.txt", MAX_BYTES + 1), ("h1.txt", MAX_BYTES // 2 + 1), ("h2.txt", MAX_BYTES // 2 + 1)]:
            (self.root / f).write_bytes(b"x" * n)
        self.assertBad(["over.txt"]); self.assertBad(["h1.txt", "h2.txt"])

    def test_reject_invalid(self):
        (self.root / "sym.txt").symlink_to(self.root / "a.txt")
        (self.root / "symdir").symlink_to(self.root / "sub")
        (self.root / "orig.txt").write_text("h", encoding="utf-8")
        os.link(self.root / "orig.txt", self.root / "hard.txt")
        for f, b in [(".env", b"A=1"), ("bin.dat", b"\x00\x01"), ("bad.txt", b"\xff\xfe"), ("s.key", b"k"), ("id_rsa", b"k"), ("secrets.json", b"{}"), ("pem.txt", b"-----BEGIN PRIVATE " b"KEY-----\nx")]:
            (self.root / f).write_bytes(b)
        for bad in [[], ["no.txt"], ["sub"], [str(self.root / "a.txt")], ["/etc/hosts"], ["../a.txt"], ["sub/../a.txt"], [".env"], ["sub/.h"], ["./a.txt"], ["sub//b.txt"], ["sub/b.txt/"], ["sub\\b.txt"], [""], ["a.txt", "a.txt"], ["sym.txt"], ["symdir/b.txt"], ["hard.txt"], ["bin.dat"], ["bad.txt"], ["s.key"], ["id_rsa"], ["secrets.json"], ["pem.txt"]]:
            self.assertBad(bad)

    def test_digest(self):
        d1, d2 = digest({"b": "2", "a": "1"}), digest({"a": "1", "b": "2"})
        self.assertEqual(d1, d2); self.assertRegex(d1, r"^[0-9a-f]{64}$")
        for x, y in [({"a": "bc"}, {"ab": "c"}), ({"a": "1"}, {"b": "1"}), ({"a": "1"}, {"a": "2"}), ({"a": "1\n1:b:1:2"}, {"a": "1", "b": "2"})]:
            self.assertNotEqual(digest(x), digest(y))

if __name__ == "__main__": unittest.main()
