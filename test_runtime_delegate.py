"""Run against a disposable CLI. No external model, account or project is needed."""
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

from delegation import core
from delegation.policy import control_reader

SCRIPT = Path(__file__).resolve().parent / "delegation" / "delegate.py"

FAKE = """
import json, os, sys
from pathlib import Path

def event(name, **data):
    print(json.dumps(dict(event=name, **data)), flush=True)

def flag(name):
    return sys.argv[sys.argv.index(name)+1]

case = os.environ['FAKE_CASE']
assert not {"MELON_BOARD_POLICY", "MELON_BOARD_DB", "MELON_BOARD_RUN"}.intersection(os.environ)
assert '--dangerously-skip-permissions' not in sys.argv and '--continue' not in sys.argv
assert flag('--output-format') == 'stream-json' and flag('--print-timeout') == ('0s' if case.startswith('timer_') else '30s')
expect_mode = os.environ.get('FAKE_EXPECT_MODE')
if expect_mode:
    assert flag('--mode') == expect_mode
else:
    assert flag('--mode') == ('accept-edits' if case == 'edit' else 'plan')
expect_model = os.environ.get('FAKE_EXPECT_MODEL')
if expect_model:
    assert '--model' in sys.argv and flag('--model') == expect_model
else:
    assert '--model' not in sys.argv
prompt = flag('-p')
assert '$(touch unexpected)' in prompt
for text in json.loads(os.environ.get('FAKE_EXPECT_PROMPT_IN', '[]')):
    assert text in prompt, f'missing prompt text: {text}'
for text in json.loads(os.environ.get('FAKE_EXPECT_PROMPT_NOT_IN', '[]')):
    assert text not in prompt, f'unexpected prompt text: {text}'
if case == 'edit':
    assert 'src/main.py' in prompt
if case == 'follow':
    assert flag('--conversation') == 'turn1'
if case == 'lost':
    event('result',result=dict(status='ERROR',conversation_id='turn1',
          error='conversation "turn1" not found',response='hidden_payload'))
    sys.exit(1)
print('startup noise', file=sys.stderr)
cwd = Path.cwd() if case != 'wrong_dir' else Path.cwd().parent
init_payload = {'cwd': str(cwd)}
if case == 'model_mismatch':
    init_payload['model'] = 'gemini-4-wrong-model'
elif case == 'model_blank':
    init_payload['model'] = '   '
elif case != 'model_missing':
    if 'FAKE_INIT_MODEL' in os.environ:
        init_payload['model'] = os.environ['FAKE_INIT_MODEL']
    elif '--model' in sys.argv:
        init_payload['model'] = flag('--model')
event('init', conversation_id='turn1', init=init_payload)
if case.startswith('timer_') and case != 'timer_default':
    import time
    for i in range(12 if case != 'timer_progress' else 3):
        time.sleep(.43)
        event('step_update', conversation_id='turn1',
              step_update=dict(step_type='tool', tool_name='read_file', state='DONE',
                               step_index=10 if case == 'timer_duplicate' else i+10))
if case in ('selected', 'conflict'):
    line = '] Propagating selected model override to backend: label="Gemini Test (Low)"'
    other = line.replace('Low','High') if case == 'conflict' else line
    Path(flag('--log-file')).write_text('hidden_payload' + chr(10) + line + chr(10) + other)
if case == 'history':
    Path(flag('--log-file')).write_text('Failed to save message for hidden_payload: operation not permitted')
source = Path('install.sh' if case == 'wrong_file' else 'README.md')
content = source.read_text()
params = {'parameters':{'Path':str(cwd / source)}, 'output':'hidden_payload'}
if case == 'no_path':
    params['parameters'].clear()
if case == 'null_params':
    params['parameters'] = None
if case == 'tool_error':
    params['error'] = 'hidden_payload'
if case == 'late':
    event('result',result=dict(conversation_id='turn1',status='SUCCESS',response='premature'))
if case == 'stderr':
    sys.stdout, sys.stderr = sys.stderr, sys.stdout
if case != 'skipped':
    for state in ('ACTIVE', 'ERROR' if case == 'error' else 'DONE'):
        event('step_update',conversation_id='other' if case == 'mixed' else 'turn1',
              step_update=dict(conversation_id='turn1',step_type='tool',
              state=state,tool_name='read_file',tool_info=params,step_index=2))
for entry in json.loads(os.environ.get('FAKE_SWARM_STEPS', '[]')):
    if entry.get('event') == 'error':
        event('error', message=entry.get('message', 'hidden_payload'))
        continue
    if 'tool_info' in entry:
        tool_info = entry['tool_info']
    else:
        tool_info = {'output': 'hidden_payload'}
        if 'parameters' in entry:
            tool_info['parameters'] = entry['parameters']
        else:
            params_obj = {'brief': 'hidden_payload'}
            if 'action' in entry:
                params_obj['action'] = entry['action']
            if 'name' in entry:
                params_obj['name'] = entry['name']
            tool_info['parameters'] = params_obj
        if 'info_error' in entry:
            tool_info['error'] = entry['info_error']
    step_update = dict(
        conversation_id='turn1',
        step_type='tool',
        state=entry['state'],
        tool_name=entry.get('tool_name', 'swarm'),
        tool_info=tool_info,
    )
    if 'step_index' in entry:
        step_update['step_index'] = entry['step_index']
    if 'step_error' in entry:
        step_update['error'] = entry['step_error']
    event('step_update', conversation_id='turn1', step_update=step_update)
if case == 'stderr':
    sys.stdout, sys.stderr = sys.stderr, sys.stdout
if case == 'missing':
    sys.exit(0)
if case == 'malformed':
    print('{"event":')
result = dict(conversation_id='other' if case == 'crossed' else 'turn1',
              response=' ' if case == 'empty' else content,
              status='ERROR' if case == 'failed' else 'SUCCESS')
if case == 'usage':
    result['usage'] = dict(input_tokens=8, output_tokens=0, total_tokens=8, extra='hidden_payload',
                           thinking_tokens=False, cache_read_tokens=-1)
if case == 'denied':
    result['denied_actions'] = [{'action':'command','display_name':'hidden_payload'}]
event('result',result=result)
sys.exit(7 if case == 'exit' else 0)
"""


class DelegateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        (self.cwd / "README.md").write_text("测试手册第七节")
        (self.cwd / "install.sh").write_text("其他文件")
        cli = self.cwd / "agy"
        cli.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(FAKE))
        cli.chmod(0o700)

    def launch(self, case, *options, extra_env=None):
        cmd = [sys.executable, str(SCRIPT), "--cwd", str(self.cwd)]
        if not case.startswith("timer_"):
            cmd.extend(["--timeout", "30"])
        cmd.extend(options)
        env = dict(os.environ, PATH=str(self.cwd) + os.pathsep + os.environ["PATH"], FAKE_CASE=case)
        for key in (
            "FAKE_EXPECT_MODE",
            "FAKE_EXPECT_MODEL",
            "FAKE_INIT_MODEL",
            "FAKE_EXPECT_PROMPT_IN",
            "FAKE_EXPECT_PROMPT_NOT_IN",
            "FAKE_SWARM_STEPS",
        ):
            env.pop(key, None)
        env["MELON_BOARD_POLICY"] = str(self.cwd/"policy.db")
        if extra_env:
            env.update(extra_env)
        p = subprocess.run(cmd, cwd=self.cwd, input="请只读 $(touch unexpected)",
                           env=env, capture_output=True, text=True, timeout=8)
        self.assertFalse((self.cwd / "unexpected").exists())
        self.assertNotIn("hidden_payload", p.stdout + p.stderr)
        return p.returncode, [json.loads(line) for line in p.stdout.splitlines()]

    def test_read_only_stream(self):
        code, events = self.launch("read", "--require-read", "README.md")
        self.assertEqual(code, 0, events)
        self.assertEqual([e["event"] for e in events], ["init", "step_update", "step_update", "result"])
        self.assertEqual([e["phase"] for e in events], ["waiting", "reading", "waiting", "responding"])
        self.assertEqual(events[2]["file"], "README.md")
        self.assertEqual(events[-1]["tools"], ["read_file"])
        self.assertEqual(events[-1]["outcome"], "待复核")

    def test_usage(self):
        self.assertEqual(self.launch("usage")[1][-1]["usage"],
                         dict(input_tokens=8, output_tokens=0, total_tokens=8))
        self.assertNotIn("usage", self.launch("read")[1][-1])

    def test_model_selection(self):
        self.assertEqual(self.launch("selected")[1][-1]["selected_model"], "Gemini Test (Low)")
        for case in ("conflict", "read"):
            self.assertNotIn("selected_model", self.launch(case)[1][-1])

    def test_only_matching_reads_count(self):
        for case in ("no_path", "wrong_file", "mixed", "late", "stderr", "tool_error"):
            with self.subTest(case=case):
                code, events = self.launch(case, "--require-read", "README.md")
                self.assertEqual(code, 1, events)
                self.assertTrue(events[-1]["problems"])
        code, events = self.launch("read", "--require-read", "README.md", "--require-read", "install.sh")
        self.assertEqual(code, 1)
        self.assertIn("install.sh", str(events[-1]["problems"]))

    def test_explicit_edit_and_follow_up(self):
        for case, opt in [("edit", ["--edit", "src/main.py"]), ("follow", ["--conversation", "turn1"])]:
            with self.subTest(case=case):
                code, events = self.launch(case, *opt)
                self.assertEqual(code, 0, events)
                self.assertEqual(events[-1]["conversation_id"], "turn1")

    def test_cli_success_is_insufficient(self):
        for case, failure in (("denied", "permission"), ("empty", "evidence"), ("missing", "protocol"),
                              ("crossed", "protocol"), ("wrong_dir", "protocol"), ("failed", "execution"),
                              ("error", "execution"), ("exit", "execution"), ("malformed", "protocol"),
                              ("skipped", "evidence")):
            with self.subTest(case=case):
                code, events = self.launch(case, "--require-tool", "read_file")
                self.assertNotEqual(code, 0)
                self.assertTrue(events[-1]["problems"])
                self.assertEqual(events[-1]["outcome"], "未完成")
                self.assertEqual(events[-1]["failure_code"], failure)
                self.assertEqual(events[-1]["engine"], "agy")
                self.assertFalse(events[-1]["response"])

    def test_missing_conversation_before_init(self):
        code, events = self.launch("lost", "--conversation", "turn1")
        self.assertEqual(code, 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["status"], "ERROR")
        self.assertIn("找不到指定的历史会话", str(events[0]["problems"]))
        self.assertEqual(events[0]["response"], "")

    def test_history_warning_does_not_lose_reply(self):
        code, events = self.launch("history")
        self.assertEqual(code, 0)
        self.assertTrue(events[-1]["warnings"])
        self.assertEqual(events[-1]["response"], "测试手册第七节")

    def test_scope_and_project_mismatch(self):
        (self.cwd / "outside").symlink_to(self.cwd.parent)
        for path in (".", "../other", "/other", "outside/file"):
            with self.subTest(path=path):
                self.assertEqual(self.launch("edit", "--edit", path), (2, []))
        code, events = self.launch("read", "--conversation", "different")
        self.assertNotEqual(code, 0)
        self.assertTrue(events[-1]["problems"])

    def test_stage_presets_and_permissions(self):
        cases = [
            ("design", "gemini-4-neon-high", "plan", []),
            ("architecture", "gemini-4-carbon-high", "plan", []),
            ("implement", "gemini-4-neon-medium", "accept-edits", ["--edit", "src/main.py"]),
            ("complex", "gemini-4-neon-high", "accept-edits", ["--edit", "src/main.py"]),
            ("rework", "gemini-4-neon-high", "accept-edits", ["--edit", "src/main.py"]),
            ("escalate", "gemini-4-carbon-high", "plan", []),
            ("review", "gemini-4-neon-high", "plan", []),
            ("maintenance", "gemini-4-hydrogen-medium", "plan", []),
            ("maintenance", "gemini-4-hydrogen-medium", "accept-edits", ["--edit", "src/main.py"]),
        ]
        for stage, expected_model, expected_mode, extra_opts in cases:
            with self.subTest(stage=stage, mode=expected_mode):
                expected_in = ["直接执行本次委派，禁止再委派或调用其他代理。"]
                if expected_mode == "plan":
                    expected_in.append("本次只读")
                code, events = self.launch(
                    "stage", "--stage", stage, *extra_opts,
                    extra_env={
                        "FAKE_EXPECT_MODEL": expected_model,
                        "FAKE_EXPECT_MODE": expected_mode,
                        "FAKE_EXPECT_PROMPT_IN": json.dumps(expected_in, ensure_ascii=False),
                        "FAKE_EXPECT_PROMPT_NOT_IN": json.dumps(["原生 swarm", "action=add"], ensure_ascii=False),
                    },
                )
                self.assertEqual(code, 0, events)
                self.assertEqual(events[0]["stage"], stage)
                self.assertEqual(events[0]["requested_model"], expected_model)
                self.assertEqual(events[0]["model"], expected_model)
                self.assertEqual(events[-1]["stage"], stage)
                self.assertEqual(events[-1]["requested_model"], expected_model)
                self.assertEqual(events[-1]["model"], expected_model)
                self.assertEqual(events[-1]["outcome"], "待复核")

        for stage in ("design", "architecture", "escalate", "review"):
            with self.subTest(read_only_stage=stage):
                self.assertEqual(self.launch("stage", "--stage", stage, "--edit", "src/main.py"), (2, []))

        for stage in ("implement", "complex", "rework", "swarm"):
            with self.subTest(edit_required_stage=stage):
                self.assertEqual(self.launch("stage", "--stage", stage), (2, []))

    def test_swarm_stage_success_and_constraints(self):
        swarm_done = json.dumps([
            {"step_index": 3, "state": "DONE", "action": "title"},
            {"step_index": 4, "state": "ACTIVE", "action": "add", "name": "worker-a"},
            {"step_index": 4, "state": "DONE", "action": "add", "name": "worker-a"},
            {"step_index": 4, "state": "DONE", "action": "add", "name": "worker-a"},
            {"step_index": 5, "state": "DONE", "action": "add", "name": "worker-b"},
        ])
        swarm_prompt_in = json.dumps([
            "原生 swarm",
            "action=add",
            "不同非空 name",
            "仅代表已派发待复核",
            "禁止递归委派",
            "传递给每名 worker",
            "src/a.py",
            "src/b.py",
        ], ensure_ascii=False)
        swarm_prompt_not_in = json.dumps(
            ["禁止再委派或调用其他代理", "invoke_subagent", "子任务完成"],
            ensure_ascii=False,
        )

        for extra_opts, expected_model in [
            ([], "gemini-pro-orchestrator-neon"),
            (["--model", "gemini-pro-orchestrator"], "gemini-pro-orchestrator"),
        ]:
            with self.subTest(expected_model=expected_model):
                code, events = self.launch(
                    "stage", "--stage", "swarm", *extra_opts,
                    "--edit", "src/a.py", "--edit", "src/b.py",
                    extra_env={
                        "FAKE_EXPECT_MODEL": expected_model,
                        "FAKE_EXPECT_MODE": "accept-edits",
                        "FAKE_EXPECT_PROMPT_IN": swarm_prompt_in,
                        "FAKE_EXPECT_PROMPT_NOT_IN": swarm_prompt_not_in,
                        "FAKE_SWARM_STEPS": swarm_done,
                    },
                )
                self.assertEqual(code, 0, events)
                self.assertEqual(events[0]["stage"], "swarm")
                self.assertEqual(events[0]["requested_model"], expected_model)
                self.assertEqual(events[0]["model"], expected_model)
                self.assertEqual(events[-1]["stage"], "swarm")
                self.assertEqual(events[-1]["requested_model"], expected_model)
                self.assertEqual(events[-1]["model"], expected_model)
                self.assertIn("swarm", events[-1]["tools"])
                self.assertNotIn("invoke_subagent", events[-1]["tools"])
                self.assertEqual(events[-1]["outcome"], "待复核")

        for disallowed_model in ("gemini-4-neon-high", "gemini-4-carbon-high", "gemini-4-hydrogen-medium"):
            with self.subTest(disallowed_model=disallowed_model):
                self.assertEqual(
                    self.launch(
                        "stage", "--stage", "swarm", "--model", disallowed_model,
                        "--edit", "src/a.py", "--edit", "src/b.py",
                    ),
                    (2, []),
                )

        (self.cwd / "pkg").mkdir()
        invalid_edits = [
            ["--edit", "src/a.py"],
            ["--edit", "src/a.py", "--edit", "src/a.py"],
            ["--edit", "src/a.py", "--edit", "./src/a.py"],
            ["--edit", "src", "--edit", "src/a.py"],
            ["--edit", "src/a.py", "--edit", "src"],
            ["--edit", "pkg", "--edit", "README.md"],
        ]
        for edit_opts in invalid_edits:
            with self.subTest(invalid_edits=edit_opts):
                self.assertEqual(self.launch("stage", "--stage", "swarm", *edit_opts), (2, []))

    def test_swarm_stage_requires_distinct_swarm_add_evidence(self):
        insufficient_cases = [
            ("init_only", []),
            ("one_done", [{"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"}]),
            ("duplicate_step_index_same_name", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
            ]),
            ("duplicate_step_index_different_name", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-b"},
            ]),
            ("duplicate_step_and_duplicate_name", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-b"},
                {"step_index": 4, "state": "DONE", "action": "add", "name": "worker-a"},
            ]),
            ("duplicate_name", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "DONE", "action": "add", "name": "worker-a"},
            ]),
            ("duplicate_name_whitespace", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "DONE", "action": "add", "name": " worker-a "},
            ]),
            ("empty_or_missing_name", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "DONE", "action": "add", "name": "   "},
                {"step_index": 5, "state": "DONE", "action": "add"},
            ]),
            ("other_actions", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "DONE", "action": "status", "name": "worker-b"},
                {"step_index": 5, "state": "DONE", "action": "title", "name": "worker-c"},
                {"step_index": 6, "state": "DONE", "action": "models", "name": "worker-d"},
                {"step_index": 7, "state": "DONE", "action": "kill", "name": "worker-e"},
                {"step_index": 8, "state": "DONE", "name": "worker-f"},
            ]),
            ("null_parameters", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "DONE", "parameters": None},
            ]),
            ("active_not_done", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "ACTIVE", "action": "add", "name": "worker-b"},
            ]),
            ("missing_step_index", [
                {"state": "DONE", "action": "add", "name": "worker-a"},
                {"state": "DONE", "action": "add", "name": "worker-b"},
            ]),
            ("legacy_invoke_subagent_ignored", [
                {"step_index": 3, "state": "DONE", "tool_name": "invoke_subagent", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "DONE", "tool_name": "invoke_subagent", "action": "add", "name": "worker-b"},
            ]),
            ("failed_swarm_step", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "ERROR", "action": "add", "name": "worker-b"},
            ]),
            ("tool_info_error_on_done_step", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "DONE", "action": "add", "name": "worker-b", "info_error": "hidden_payload"},
            ]),
        ]
        for name, steps in insufficient_cases:
            with self.subTest(case=name):
                code, events = self.launch(
                    "stage", "--stage", "swarm",
                    "--edit", "src/a.py", "--edit", "src/b.py",
                    extra_env={
                        "FAKE_EXPECT_MODEL": "gemini-pro-orchestrator-neon",
                        "FAKE_EXPECT_MODE": "accept-edits",
                        "FAKE_SWARM_STEPS": json.dumps(steps),
                    },
                )
                self.assertEqual(code, 1, events)
                self.assertEqual(events[0]["model"], "gemini-pro-orchestrator-neon")
                self.assertEqual(events[-1]["outcome"], "未完成")
                problems_text = str(events[-1]["problems"])
                self.assertIn("swarm", problems_text)
                self.assertIn("action=add", problems_text)
                self.assertIn("已派发待复核", problems_text)
                self.assertNotIn("子任务完成", problems_text)
                self.assertNotIn("invoke_subagent", problems_text)
                self.assertNotIn("事件格式异常", problems_text)

        error_cases = [
            ("error_event_with_two_adds", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "DONE", "action": "add", "name": "worker-b"},
                {"event": "error", "message": "hidden_payload"},
            ], "agy 返回错误事件"),
            ("error_step_with_two_adds", [
                {"step_index": 3, "state": "DONE", "action": "add", "name": "worker-a"},
                {"step_index": 4, "state": "DONE", "action": "add", "name": "worker-b"},
                {"step_index": 5, "state": "ERROR", "action": "status"},
            ], "步骤失败 swarm"),
        ]
        for name, steps, expected_problem in error_cases:
            with self.subTest(case=name):
                code, events = self.launch(
                    "stage", "--stage", "swarm",
                    "--edit", "src/a.py", "--edit", "src/b.py",
                    extra_env={
                        "FAKE_EXPECT_MODEL": "gemini-pro-orchestrator-neon",
                        "FAKE_EXPECT_MODE": "accept-edits",
                        "FAKE_SWARM_STEPS": json.dumps(steps),
                    },
                )
                self.assertEqual(code, 1, events)
                self.assertEqual(events[0]["model"], "gemini-pro-orchestrator-neon")
                self.assertEqual(events[-1]["outcome"], "未完成")
                self.assertIn(expected_problem, str(events[-1]["problems"]))

    def test_explicit_model_and_override(self):
        code, events = self.launch(
            "read", "--model", "gemini-4-neon-high",
            extra_env={"FAKE_EXPECT_MODEL": "gemini-4-neon-high", "FAKE_EXPECT_MODE": "plan"},
        )
        self.assertEqual(code, 0, events)
        self.assertIsNone(events[0]["stage"])
        self.assertEqual(events[0]["requested_model"], "gemini-4-neon-high")
        self.assertEqual(events[0]["model"], "gemini-4-neon-high")
        self.assertIsNone(events[-1]["stage"])
        self.assertEqual(events[-1]["requested_model"], "gemini-4-neon-high")
        self.assertEqual(events[-1]["model"], "gemini-4-neon-high")

        code, events = self.launch(
            "stage", "--stage", "implement", "--edit", "src/main.py", "--model", "gemini-4-carbon-high",
            extra_env={"FAKE_EXPECT_MODEL": "gemini-4-carbon-high", "FAKE_EXPECT_MODE": "accept-edits"},
        )
        self.assertEqual(code, 0, events)
        self.assertEqual(events[0]["stage"], "implement")
        self.assertEqual(events[0]["requested_model"], "gemini-4-carbon-high")
        self.assertEqual(events[0]["model"], "gemini-4-carbon-high")
        self.assertEqual(events[-1]["stage"], "implement")
        self.assertEqual(events[-1]["requested_model"], "gemini-4-carbon-high")
        self.assertEqual(events[-1]["model"], "gemini-4-carbon-high")

        for invalid in ("", "   ", "-bad"):
            with self.subTest(invalid_model=invalid):
                self.assertEqual(self.launch("read", "--model", invalid), (2, []))

    def test_model_verification_failure_rejects_unconfirmed_model(self):
        for case, keyword in [
            ("model_missing", "缺少实际模型"),
            ("model_blank", "缺少实际模型"),
            ("model_mismatch", "不符"),
        ]:
            with self.subTest(case=case):
                code, events = self.launch(
                    case, "--stage", "design",
                    extra_env={"FAKE_EXPECT_MODEL": "gemini-4-neon-high", "FAKE_EXPECT_MODE": "plan"},
                )
                self.assertEqual(code, 1, events)
                self.assertEqual([e["event"] for e in events], ["result"])
                self.assertEqual(events[0]["stage"], "design")
                self.assertEqual(events[0]["requested_model"], "gemini-4-neon-high")
                self.assertIsNone(events[0]["model"])
                self.assertEqual(events[0]["outcome"], "未完成")
                self.assertIn(keyword, str(events[0]["problems"]))

    def test_legacy_mode_without_stage_or_model(self):
        code, events = self.launch("read")
        self.assertEqual(code, 0, events)
        self.assertIsNone(events[0]["stage"])
        self.assertIsNone(events[0]["requested_model"])
        self.assertIsNone(events[0]["model"])
        self.assertIsNone(events[-1]["stage"])
        self.assertIsNone(events[-1]["requested_model"])
        self.assertIsNone(events[-1]["model"])

        code, events = self.launch("read", extra_env={"FAKE_INIT_MODEL": "gemini-4-neon-medium"})
        self.assertEqual(code, 0, events)
        self.assertIsNone(events[0]["requested_model"])
        self.assertEqual(events[0]["model"], "gemini-4-neon-medium")
        self.assertEqual(events[-1]["model"], "gemini-4-neon-medium")

    def test_read_file_null_parameters_compatibility(self):
        code, events = self.launch("null_params")
        self.assertEqual(code, 0, events)
        self.assertEqual(events[-1]["outcome"], "待复核")

        code, events = self.launch("null_params", "--require-read", "README.md")
        self.assertEqual(code, 1, events)
        self.assertIn("缺少读取记录 README.md", str(events[-1]["problems"]))
        self.assertNotIn("事件格式异常", str(events[-1]["problems"]))

    def test_confirmed_model_routing_and_override(self):
        with sqlite3.connect(self.cwd/"policy.routes.db") as db:
            db.execute("CREATE TABLE model_versions(version INTEGER,routes TEXT)")
            db.execute("INSERT INTO model_versions VALUES(1,?)",
                       (json.dumps({"review":"agy/gemini-4-neon-medium"}),))
        db.close()
        for flags, name in [((), "gemini-4-neon-medium"), (("--model","gemini-4-neon-high"),"gemini-4-neon-high")]:
            code, events = self.launch("timer_default","--stage","review",*flags,extra_env={"FAKE_EXPECT_MODEL":name})
            self.assertEqual(code,0,events)
            self.assertEqual(events[0]["requested_model"],name)

    def test_no_abbreviations_before_dispatch(self):
        env = {"PATH": str(self.cwd), "HOME": str(self.cwd)}
        for flag, value in (("--stag", "small"), ("--engi", "agy"), ("--edi", "f")):
            self.assertEqual(self.launch("read", flag, value, extra_env=env), (2, []))

    def test_unknown_stored_route_does_not_fall_back_to_agy(self):
        with sqlite3.connect(self.cwd / "policy.routes.db") as db:
            db.execute("CREATE TABLE model_versions(version INTEGER,routes TEXT)")
            db.execute("INSERT INTO model_versions VALUES(1,?)",
                       (json.dumps({"review": "unsupported/test-model"}),))
        db.close()
        self.assertEqual(self.launch("read", "--stage", "review"), (2, []))

    def test_claude_isolated_review(self):
        config = self.cwd / ".zsh/conf.d/claude.zsh"
        config.parent.mkdir(parents=True)
        config.write_text("export ANTHROPIC_BASE_URL=$FAKE_ENDPOINT\n"
                          "export ANTHROPIC_AUTH_TOKEN=$FAKE_VALUE\n")
        fake = self.cwd / "claude"
        fake.write_text("#!" + sys.executable + "\n" + textwrap.dedent("""
            import json, os, sys
            from pathlib import Path
            assert Path.cwd() != Path.home()
            assert sys.argv[sys.argv.index("--tools")+1] == ""
            assert "--bare" in sys.argv and "--strict-mcp-config" in sys.argv
            assert "--no-session-persistence" in sys.argv
            assert "MELON_BOARD_POLICY" not in os.environ
            assert "FAKE_VALUE" not in os.environ
            assert "$(touch unexpected)" in sys.stdin.read()
            assert "--verbose" in sys.argv and "stream-json" in sys.argv
            response = dict(type="result", result="reviewed", usage=dict(input_tokens=3, output_tokens=7))
            if "qwen-test" in sys.argv:
                for mid in ["m1", "m1", "m2"]:
                    msg = dict(id=mid, content=[dict(type="text", text="hidden_payload")])
                    print(json.dumps(dict(type="assistant", message=msg)), flush=True)
            if "qwen-wrong" in sys.argv:
                response["model"] = "qwen3.8-flash"
            if "qwen-auth" in sys.argv:
                response.update(is_error=True, result="authentication required hidden_payload")
            if "qwen-timeout" in sys.argv:
                import time
                time.sleep(10)
            if "qwen4-max" in sys.argv:
                response["usage"]["total_tokens"] = 12
                response["model"] = "qwen4-max"
            print(json.dumps(response))
        """))
        fake.chmod(0o700)
        env = {"PATH": str(self.cwd), "HOME": str(self.cwd),
               "FAKE_ENDPOINT": "https://token-plan.cn-beijing.maas.aliyuncs.com",
               "FAKE_VALUE": "sample"}
        for model in ("qwen3.8-flash", "qwen4-max"):
            code, events = self.launch("read", "--engine", "claude", "--stage", "review",
                                       "--model", model, extra_env=env)
            self.assertEqual(code, 0, events)
            self.assertEqual([e["event"] for e in events], ["init", "result"])
            self.assertEqual(events[0]["engine"], "claude")
            self.assertEqual(events[0]["stage"], "review")
            self.assertEqual(events[0]["requested_model"], model)
            self.assertNotIn("selected_model", events[0])
            self.assertEqual(events[1]["response"], "reviewed")
            self.assertEqual(events[1]["outcome"], "待复核")
            if model == "qwen4-max":
                self.assertEqual(events[1]["selected_model"], model)
                self.assertEqual(events[1]["usage"]["total_tokens"], 12)
            else:
                self.assertNotIn("selected_model", events[1])
                self.assertNotIn("total_tokens", events[1]["usage"])

        code, events = self.launch("timer_default", "--stage", "review", "--engine", "claude",
                                   "--model", "qwen-test", extra_env=env)
        self.assertEqual(code, 0)
        self.assertEqual([e["phase"] for e in events], ["waiting", "responding", "responding", "responding"])
        self.assertEqual(events[0]["timeout"]["mode"], "dynamic")
        self.assertEqual(events[0]["timeout"]["profile"], "review")
        for model, flags, failure in (("qwen-wrong", [], "model_mismatch"), ("qwen-auth", [], "auth"),
                                      ("qwen-timeout", ["--timeout", "1"], "timeout_limit"),
                                      ("qwen-timeout", ["--idle-timeout", "1"], "timeout_idle")):
            code, events = self.launch("timer_default", "--stage", "review", "--engine", "claude",
                                       "--model", model, *flags, extra_env=env)
            self.assertEqual(code, 1, events)
            self.assertEqual(events[-1]["engine"], "claude")
            self.assertEqual(events[-1]["failure_code"], failure)
            self.assertEqual(events[-1]["response"], "")

    def test_patch_models(self):
        for stage in ("small","unit","fix"):
            for model in ("auto","qwen3.8-flash","glm-5.4","qwen-image-3.0-pro"):
                self.assertEqual(self.launch("read","--stage",stage,"--model",model),(2,[]))

    def test_claude_text_only(self):
        for flags in [("--edit","f"),("--require-read","README.md"),("--conversation","abc")]:
            self.assertEqual(self.launch("read","--engine","claude","--model","auto",*flags),(2,[]))

    def test_shared_policy(self):
        db = sqlite3.connect(self.cwd/"policy.db")
        with db:
            db.execute("CREATE TABLE timeout_versions(version INTEGER, profiles TEXT)")
            db.execute("INSERT INTO timeout_versions VALUES(7,?)",
                       (json.dumps({"review": dict(idle=4, limit=12, grace=1)}),))
        db.close()
        code, events = self.launch("timer_default")
        self.assertEqual(code, 0, events)
        timer = events[0]["timeout"]
        self.assertEqual([timer[k] for k in ("version","idle_seconds","max_seconds","grace_seconds")],
                         [7,240,720,60])
        _, events = self.launch("timer_default", "--idle-timeout", "2")
        self.assertEqual(events[0]["timeout"]["grace_seconds"], 0)

    def test_grace_and_controls(self):
        with mock.patch.object(core.time, "monotonic") as now, mock.patch.dict(os.environ):
            # Adding an integer interval across a binary exponent boundary
            # can leave a tiny positive remainder after subtraction.
            now.return_value = 65400.00002
            probe = core.Deadline(mock.Mock(idle_timeout=600, max_timeout=1200))
            self.assertEqual(probe.snapshot()["deadline_seconds"], 600)
        path = self.cwd / "live.db"
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE run_controls(run TEXT, extra INTEGER, stop INTEGER)")
        args = mock.Mock(idle_timeout=5, max_timeout=12, grace=2, version=1, timeout_profile="review")
        with mock.patch.dict(os.environ, MELON_BOARD_DB=str(path), MELON_BOARD_RUN="test"), \
                mock.patch.object(core, "emit"), mock.patch.object(core.time, "monotonic", return_value=0) as now:
            timer = core.Deadline(args, control_reader())
            now.return_value = 5
            self.assertIsNone(timer.check())
            self.assertEqual(timer.end, 7)
            now.return_value = 7
            self.assertEqual(timer.check(), "idle")
            with db:
                db.execute("INSERT INTO run_controls VALUES('test',300,0)")
            timer.check()
            self.assertEqual((timer.end, timer.limit), (307,312))
            timer.progress(dict(step_index=1, state="DONE"))
            self.assertEqual(timer.end, 307)
            with db:
                db.execute("UPDATE run_controls SET stop=1")
            now.return_value = 9
            self.assertEqual(timer.check(), "stopped")

    def test_cumulative_extensions_cannot_exceed_one_day(self):
        args = mock.Mock(idle_timeout=60, max_timeout=85800, grace=0, version=1, timeout_profile="review")
        with mock.patch.object(core.time, "monotonic", return_value=0) as now, mock.patch.object(core, "emit"):
            timer = core.Deadline(args, mock.Mock(side_effect=[(600, 0), (900, 0), (900, 1)]))
            timer.check()
            self.assertEqual(timer.limit, 86400)
            now.return_value = 2
            with self.assertRaises(core.ControlError):
                timer.check()
            self.assertEqual(timer.limit, 86400)
            now.return_value = 4
            self.assertEqual(timer.check(), "stopped")

    def test_shared_deadline_progress_and_controls(self):
        with mock.patch.object(core.time, "monotonic", return_value=0) as now, mock.patch.object(core, "emit") as emit:
            args = mock.Mock(idle_timeout=5, max_timeout=12, grace=2, version=1, timeout_profile="review")
            timer = core.Deadline(args)
            now.return_value = 3
            timer.response("codex", "id-1")
            self.assertEqual(timer.end, 8)
            now.return_value = 6
            timer.response("codex", "id-1")
            timer.response("codex", None)
            self.assertEqual(timer.end, 8)
            emit.assert_called_once()
            now.return_value = 8
            self.assertIsNone(timer.check())
            self.assertEqual(timer.end, 10)
            now.return_value = 10
            self.assertEqual(timer.check(), "idle")
            self.assertEqual([c.args[0] for c in emit.call_args_list], ["step_update", "timeout_update"])

            now.return_value = 0
            timer = core.Deadline(args)
            for t in (4, 8, 11):
                now.return_value = t
                timer.response("claude", str(t))
            self.assertEqual(timer.end, 12)
            now.return_value = 12
            self.assertEqual(timer.check(), "limit")

            now.return_value = 0
            args.max_timeout = 5
            control = mock.Mock(return_value=(300, 0))
            timer = core.Deadline(args, control)
            now.return_value = 3
            timer.response("codex", "id-2")
            self.assertIsNone(timer.check())
            self.assertEqual((timer.end, timer.limit, timer.extra), (5, 5, 0))
            control.return_value = (300, 1)
            now.return_value = 4
            self.assertEqual(timer.check(), "stopped")

    def test_dynamic_defaults(self):
        for seconds, flags in [(300, ["--stage", "review"]),
                               (600, ["--stage", "implement", "--edit", "f"]),
                               (900, ["--stage", "complex", "--edit", "f"]),
                               (1200, ["--timeout-profile", "assets"])]:
            env = {"FAKE_EXPECT_MODE": "accept-edits" if "--edit" in flags else "plan"}
            if "--stage" in flags:
                env["FAKE_EXPECT_MODEL"] = "gemini-4-neon-" + ("medium" if seconds == 600 else "high")
            code, events = self.launch("timer_default", *flags, extra_env=env)
            self.assertEqual(code, 0, events)
            self.assertEqual(events[0]["timeout"], dict(mode="dynamic", idle_seconds=seconds, max_seconds=seconds*2,
                                                       deadline_seconds=seconds, version=0, extra_seconds=0,
                                                       controllable=False, grace_used=False,
                                                       profile=flags[1], grace_seconds={300:120,600:180,900:300,1200:300}[seconds]))
        self.assertEqual(self.launch("read")[1][-1]["timeout"]["max_seconds"], 30)

    def test_progress_renews_only_until_limit(self):
        code, events = self.launch("timer_progress", "--idle-timeout", "1", "--max-timeout", "4")
        self.assertEqual(code, 0, events)
        self.assertGreater(events[-1]["timeout"]["deadline_seconds"], 1)
        for case, reason in [("timer_duplicate", "idle"), ("timer_busy", "limit")]:
            code, events = self.launch(case, "--idle-timeout", "1", "--max-timeout", "3")
            self.assertEqual(code, 1, events)
            policy = events[-1]["timeout"]
            self.assertEqual(policy["reason"], reason)
            self.assertEqual(events[-1]["failure_code"], "timeout_" + reason)
            self.assertLessEqual(policy["deadline_seconds"], 3)
            if reason == "idle":
                self.assertLess(policy["deadline_seconds"], 3)

    def test_reject_invalid_limits(self):
        for flags in [("--idle-timeout", "0"), ("--idle-timeout", "2", "--max-timeout", "1"),
                      ("--timeout", "3", "--max-timeout", "5")]:
            self.assertEqual(self.launch("timer_default", *flags)[0], 2)

    def test_exited_leader_does_not_leave_child_holding_stdout(self):
        parent = """import subprocess, sys
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
"""
        with subprocess.Popen([sys.executable, "-c", parent], start_new_session=True,
                              stdout=subprocess.PIPE) as proc:
            self.assertEqual(proc.wait(timeout=4), 0)
            core.terminate_process_group(proc)
            self.assertEqual(proc.communicate(timeout=2)[0], b"")

    def test_exited_leader_pid_reused(self):
        proc = mock.Mock(pid=os.getpid())
        proc.poll.return_value = 0
        with mock.patch("os.getpgrp", return_value=0), mock.patch("os.killpg") as killpg:
            core.terminate_process_group(proc)
        killpg.assert_not_called()

    def test_refuses_own_process_group(self):
        with mock.patch("os.killpg") as killpg, self.assertRaises(ValueError):
            core.terminate_process_group(mock.Mock(pid=os.getpgrp()))
        killpg.assert_not_called()

    def test_terminate_process_group_handles_exit_race(self):
        proc_term = mock.Mock(pid=12345)
        proc_term.poll.return_value = None
        with mock.patch("os.killpg", side_effect=ProcessLookupError) as killpg:
            core.terminate_process_group(proc_term)
        killpg.assert_called_once_with(12345, signal.SIGTERM)
        proc_term.wait.assert_called_once_with()

        proc_kill = mock.Mock(pid=12346)
        proc_kill.poll.return_value = None
        proc_kill.wait.side_effect = [subprocess.TimeoutExpired("agy", 3), 0]
        with mock.patch("os.killpg", side_effect=[None, ProcessLookupError]) as killpg:
            core.terminate_process_group(proc_kill)
        self.assertEqual(
            killpg.call_args_list,
            [mock.call(12346, signal.SIGTERM), mock.call(12346, signal.SIGKILL)],
        )
        self.assertEqual(proc_kill.wait.call_count, 2)


if __name__ == "__main__":
    unittest.main()
