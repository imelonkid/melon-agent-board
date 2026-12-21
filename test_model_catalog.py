import json, os, subprocess, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import model_catalog


class ModelCatalogTests(unittest.TestCase):
    def test_discover_success_and_filtering(self):
        agy_out = "MODEL DESC\ngemini-2.5-pro Pro\ngemini-2.5-pro Dup\ngemini-orchestrator Orch\ngemini-bad/slug Bad\nclaude-sonnet X\ngemini-2.5-flash Flash\n"
        codex_data = {
            "fetched_at": "2026-12-20T05:00:00Z", "secret": "do-not-expose",
            "models": [{"slug": "gpt-5.4", "visibility": "list", "api_key": "sk-hide"}, {"slug": "gpt-5.4", "visibility": "list"}, {"slug": "gpt-4o", "visibility": "hide"}, {"slug": "o3-mini", "visibility": "list"}, {"slug": "gpt-bad;rm", "visibility": "list"}],
        }
        claude_zsh = "\n".join([
            'export ANTHROPIC_DEFAULT_OPUS_MODEL="qwen-image-3.0-pro"',
            "export ANTHROPIC_DEFAULT_SONNET_MODEL='claude-sonnet-4-6'",
            "export ANTHROPIC_DEFAULT_HAIKU_MODEL=claude-haiku-4-5",
            'export ANTHROPIC_API_KEY="sk-secret-key"',
            'export ANTHROPIC_DEFAULT_OPUS_MODEL="/etc/passwd"',
            "alias cc-qwen='ANTHROPIC_AUTH_TOKEN=sk-secret claude --model qwen3-coder-plus'",
            'alias cc-ds="claude --model deepseek-reasoner"',
            "alias cc-glm='claude --model=glm-4.7 --verbose'",
            "alias cc-auto='claude --model auto'",
            "alias cc-dup='claude --model qwen3-coder-plus'",
            "alias cc-other='claude --model other-model'",
            "alias cc-bad='claude --model qwen;rm'",
            "# alias cc-off='claude --model glm-5'",
        ])
        with tempfile.TemporaryDirectory() as td:
            home, codex_dir = Path(td) / "home", Path(td) / "codex"
            (home / ".zsh" / "conf.d").mkdir(parents=True)
            (home / ".zsh" / "conf.d" / "claude.zsh").write_text(claude_zsh, encoding="utf-8")
            codex_dir.mkdir()
            (codex_dir / "models_cache.json").write_text(json.dumps(codex_data), encoding="utf-8")
            proc = subprocess.CompletedProcess(["agy", "models"], 0, stdout=agy_out, stderr="")
            with patch.object(Path, "home", return_value=home), patch.dict(os.environ, {"CODEX_HOME": str(codex_dir)}, clear=True), patch("subprocess.run", return_value=proc) as run_mock:
                res = model_catalog.discover()
        run_mock.assert_called_once_with(["agy", "models"], capture_output=True, text=True, timeout=25, check=False)
        self.assertEqual(res["agy"], ["gemini-2.5-pro", "gemini-2.5-flash"])
        self.assertEqual(res["codex"], ["gpt-5.4"])
        self.assertEqual(res["claude"], ["qwen3-coder-plus", "deepseek-reasoner", "glm-4.7", "auto"])
        self.assertEqual(res["codexAt"], "2026-12-20T05:00:00Z")
        self.assertEqual(res["errors"], {})
        for forbidden in ("sk-secret", "sk-hide", "do-not-expose", "/etc/passwd"):
            self.assertNotIn(forbidden, repr(res))

    def test_default_codex_home_and_errors(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / ".codex").mkdir()
            (home / ".codex" / "models_cache.json").write_text("{bad json", encoding="utf-8")
            with patch.object(Path, "home", return_value=home), patch.dict(os.environ, {}, clear=True), patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["agy", "models"], 25)):
                res = model_catalog.discover()
            self.assertEqual((res["agy"], res["codex"], res["claude"], res["codexAt"]), ([], [], [], ""))
            self.assertEqual(set(res["errors"]), {"agy", "codex", "claude"})
            self.assertEqual(res["errors"]["codex"], "Codex 缓存格式无效")
            for msg in res["errors"].values():
                self.assertNotIn(td, msg)


if __name__ == "__main__":
    unittest.main()
