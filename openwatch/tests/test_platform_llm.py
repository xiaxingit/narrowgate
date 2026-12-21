import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from platform_llm import PROVIDERS, PlatformLLM, main


class FakeConfig:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.refreshes = 0

    def get(self, key, default=""):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value
        return True

    def refresh(self):
        self.refreshes += 1


class PlatformLLMConfigTest(unittest.TestCase):
    def test_defaults_to_api_and_reads_legacy_douyin_keys(self):
        config = FakeConfig({
            "douyin_llm_api_key": "sk-legacy",
            "douyin_llm_base_url": "https://legacy.example/v1/",
            "douyin_llm_model": "legacy-model",
        })
        llm = PlatformLLM(config)

        self.assertEqual(llm.provider(), "api")
        self.assertEqual(llm.api_key(), "sk-legacy")
        self.assertEqual(llm.base_url(), "https://legacy.example/v1")
        self.assertEqual(llm.api_model(), "legacy-model")
        self.assertTrue(llm.is_configured())
        self.assertGreaterEqual(config.refreshes, 1)

    def test_platform_keys_override_legacy_keys(self):
        config = FakeConfig({
            "llm_api_key": "sk-platform",
            "llm_api_base_url": "https://platform.example/v1",
            "llm_api_model": "platform-model",
            "douyin_llm_api_key": "sk-legacy",
            "douyin_llm_model": "legacy-model",
        })
        llm = PlatformLLM(config)

        self.assertEqual(llm.api_key(), "sk-platform")
        self.assertEqual(llm.base_url(), "https://platform.example/v1")
        self.assertEqual(llm.api_model(), "platform-model")

    def test_switching_provider_persists_and_rejects_unknown(self):
        config = FakeConfig()
        llm = PlatformLLM(config)

        self.assertTrue(llm.set_provider(" CODEX "))
        self.assertEqual(config.values["llm_provider"], "codex")
        self.assertEqual(llm.provider(), "codex")
        self.assertEqual(set(PROVIDERS), {"api", "codex", "qoder"})
        with self.assertRaises(ValueError):
            llm.set_provider("gemini")
        self.assertEqual(config.values["llm_provider"], "codex")

    def test_binary_override_and_timeout_bounds(self):
        with tempfile.TemporaryDirectory() as workdir:
            binary = Path(workdir) / "codex-custom"
            binary.write_text("#!/bin/sh\n", encoding="utf-8")
            os.chmod(binary, 0o755)
            config = FakeConfig({
                "llm_provider": "codex",
                "llm_codex_bin": str(binary),
                "llm_cli_timeout_seconds": "9999",
            })
            llm = PlatformLLM(config, which=lambda _name: None)

            self.assertEqual(llm.binary_for("codex"), str(binary))
            self.assertTrue(llm.is_configured())
            self.assertEqual(llm.timeout_seconds(), 600)
            config.values["llm_cli_timeout_seconds"] = "1"
            self.assertEqual(llm.timeout_seconds(), 10)


class PlatformLLMCompletionTest(unittest.TestCase):
    def test_api_completion_uses_platform_provider_settings(self):
        calls = []

        def post(url, **kwargs):
            calls.append((url, kwargs))
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"choices": [{"message": {"content": '{"one_line": "ok"}'}}]},
            )

        config = FakeConfig({
            "llm_provider": "api",
            "llm_api_key": "sk-platform-key",
            "llm_api_base_url": "https://llm.example/v1/",
            "llm_api_model": "platform-model",
        })
        llm = PlatformLLM(config, post=post)

        content = llm.complete("系统提示", "用户内容")

        self.assertEqual(content, '{"one_line": "ok"}')
        url, kwargs = calls[0]
        self.assertEqual(url, "https://llm.example/v1/chat/completions")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer sk-platform-key")
        self.assertEqual(kwargs["json"]["model"], "platform-model")
        self.assertEqual(kwargs["json"]["messages"][0]["content"], "系统提示")
        self.assertEqual(kwargs["json"]["messages"][1]["content"], "用户内容")

    def test_api_errors_stay_safe(self):
        with self.assertRaises(RuntimeError) as missing:
            PlatformLLM(FakeConfig(), post=lambda *a, **k: None).complete("s", "u")
        self.assertIn("llm_not_configured", str(missing.exception))

        unauthorized = PlatformLLM(
            FakeConfig({"llm_api_key": "sk-secret"}),
            post=lambda *a, **k: SimpleNamespace(status_code=401, json=lambda: {}),
        )
        with self.assertRaises(RuntimeError) as error:
            unauthorized.complete("s", "u")
        self.assertIn("llm_http_401", str(error.exception))
        self.assertNotIn("sk-secret", str(error.exception))

    def test_codex_provider_uses_read_only_sandbox_and_output_file(self):
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            output_path = Path(command[command.index("-o") + 1])
            output_path.write_text('{"one_line": "来自 codex"}', encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        config = FakeConfig({"llm_provider": "codex", "llm_cli_model": "codex-model"})
        llm = PlatformLLM(
            config,
            runner=runner,
            which=lambda name: "/usr/local/bin/codex" if name == "codex" else None,
        )

        content = llm.complete("系统提示", "用户内容")

        self.assertEqual(content, '{"one_line": "来自 codex"}')
        command, kwargs = calls[0]
        self.assertEqual(command[0], "/usr/local/bin/codex")
        self.assertEqual(command[1], "exec")
        self.assertIn("--skip-git-repo-check", command)
        self.assertIn("--ephemeral", command)
        self.assertIn("--trust", command)
        self.assertEqual(command[command.index("--sandbox") + 1], "read-only")
        self.assertEqual(command[command.index("-m") + 1], "codex-model")
        self.assertEqual(command[-1], "-")
        self.assertEqual(kwargs["input"], "系统提示\n\n用户内容")
        self.assertTrue(Path(kwargs["cwd"]).name.startswith("narrowgate-llm-codex-"))
        self.assertNotEqual(Path(kwargs["cwd"]).resolve(), Path.cwd().resolve())

    def test_qoder_provider_disables_tools_and_prints_result(self):
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return SimpleNamespace(returncode=0, stdout='{"one_line": "来自 qoder"}\n', stderr="")

        config = FakeConfig({"llm_provider": "qoder"})
        llm = PlatformLLM(
            config,
            runner=runner,
            which=lambda name: "/Users/example/.qoder/entry/qoder" if name in ("qoder", "qoderclicn") else None,
        )

        content = llm.complete("系统提示", "用户内容")

        self.assertEqual(content, '{"one_line": "来自 qoder"}')
        command, kwargs = calls[0]
        self.assertEqual(command[0], "/Users/example/.qoder/entry/qoder")
        self.assertEqual(command[command.index("--tools") + 1], "")
        self.assertIn("-p", command)
        self.assertEqual(command[-1], "系统提示\n\n用户内容")
        self.assertNotIn("input", kwargs)

    def test_qoder_provider_prefers_qoderclicn_and_strips_agent_sdk_env(self):
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return SimpleNamespace(returncode=0, stdout="正常\n", stderr="")

        llm = PlatformLLM(
            FakeConfig({"llm_provider": "qoder"}),
            runner=runner,
            which=lambda name: f"/opt/bin/{name}" if name in ("qoder", "qoderclicn") else None,
        )

        with patch.dict(os.environ, {
            "QODER_AGENT_SDK_ENTRYPOINT": "sdk-ts",
            "QODER_AGENT_SDK_DAEMON": "1",
            "QODER_AGENT_SDK_VERSION": "1.0.0",
            "QODER_SDK_AUTH_PAYLOAD_FILE": "/tmp/payload.json",
            "QODER_CONFIG_DIR": "/Users/example/.qoder-cn",
        }):
            content = llm.complete("系统提示", "用户内容")
            self.assertIn("QODER_AGENT_SDK_ENTRYPOINT", os.environ)

        self.assertEqual(content, "正常")
        command, kwargs = calls[0]
        self.assertEqual(command[0], "/opt/bin/qoderclicn")
        env = kwargs["env"]
        for key in ("QODER_AGENT_SDK_ENTRYPOINT", "QODER_AGENT_SDK_DAEMON",
                    "QODER_AGENT_SDK_VERSION", "QODER_SDK_AUTH_PAYLOAD_FILE"):
            self.assertNotIn(key, env)
        self.assertEqual(env["QODER_CONFIG_DIR"], "/Users/example/.qoder-cn")

    def test_cli_errors_are_sanitized(self):
        with patch.dict("platform_llm.CLI_BINARY_CANDIDATES", {"codex": ()}):
            unavailable = PlatformLLM(
                FakeConfig({"llm_provider": "codex"}),
                runner=lambda *a, **k: None,
                which=lambda _name: None,
            )
            with self.assertRaises(RuntimeError) as missing:
                unavailable.complete("s", "u")
        self.assertIn("llm_provider_unavailable", str(missing.exception))

        def timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd=["codex"], timeout=1)

        timed_out = PlatformLLM(
            FakeConfig({"llm_provider": "codex"}),
            runner=timeout,
            which=lambda name: "/usr/local/bin/codex" if name == "codex" else None,
        )
        with self.assertRaises(RuntimeError) as expired:
            timed_out.complete("s", "u")
        self.assertIn("llm_request_failed: TimeoutExpired", str(expired.exception))

        failed = PlatformLLM(
            FakeConfig({"llm_provider": "codex"}),
            runner=lambda *a, **k: SimpleNamespace(returncode=2, stdout="", stderr="sk-leak"),
            which=lambda name: "/usr/local/bin/codex" if name == "codex" else None,
        )
        with self.assertRaises(RuntimeError) as exit_error:
            failed.complete("s", "u")
        self.assertIn("llm_cli_failed: 2", str(exit_error.exception))
        self.assertNotIn("sk-leak", str(exit_error.exception))

        empty = PlatformLLM(
            FakeConfig({"llm_provider": "qoder"}),
            runner=lambda *a, **k: SimpleNamespace(returncode=0, stdout="  ", stderr=""),
            which=lambda name: "/usr/local/bin/qoder" if name == "qoder" else None,
        )
        with self.assertRaises(RuntimeError) as invalid:
            empty.complete("s", "u")
        self.assertIn("llm_invalid_response", str(invalid.exception))


class PlatformLLMCliTest(unittest.TestCase):
    def run_cli(self, argv, values=None, available=("/usr/local/bin/codex", "/usr/local/bin/qoder")):
        config = FakeConfig(values)

        def which(name):
            if name in ("codex", "qoder"):
                path = f"/usr/local/bin/{name}"
                return path if path in available else None
            return None

        output = io.StringIO()
        with patch("database.DatabaseManager", return_value=object()), patch(
            "config_manager.ConfigManager", return_value=config,
        ), patch("platform_llm.shutil.which", side_effect=which), redirect_stdout(output):
            code = main(argv)
        return code, output.getvalue(), config

    def test_use_switches_provider_and_list_marks_active(self):
        code, output, config = self.run_cli(["use", "qoder"])
        self.assertEqual(code, 0)
        self.assertEqual(config.values["llm_provider"], "qoder")
        self.assertEqual(json.loads(output), {"ok": True, "provider": "qoder", "configured": True})

        code, output, _ = self.run_cli(["list"], values={"llm_provider": "qoder"})
        self.assertEqual(code, 0)
        self.assertIn("* qoder", output)
        self.assertIn("codex | 本机 Codex CLI | 可用 /usr/local/bin/codex", output)
        self.assertIn("api | OpenAI 兼容 API", output)

    def test_use_rejects_unknown_provider(self):
        with self.assertRaises(SystemExit):
            self.run_cli(["use", "gemini"])

    def test_config_never_prints_api_key(self):
        code, output, _ = self.run_cli(["config"], values={
            "llm_provider": "api",
            "llm_api_key": "sk-secret-key",
            "llm_api_model": "my-model",
        })
        self.assertEqual(code, 0)
        self.assertNotIn("sk-secret-key", output)
        data = json.loads(output)
        self.assertEqual(data["provider"], "api")
        self.assertTrue(data["configured"])
        self.assertEqual(data["api"]["model"], "my-model")

    def test_auth_stores_key_without_echoing(self):
        config = FakeConfig()
        output = io.StringIO()
        with patch("database.DatabaseManager", return_value=object()), patch(
            "config_manager.ConfigManager", return_value=config,
        ), patch("platform_llm.getpass.getpass", return_value="sk-new-key"), redirect_stdout(output):
            code = main(["auth"])
        self.assertEqual(code, 0)
        self.assertEqual(config.values["llm_api_key"], "sk-new-key")
        self.assertNotIn("sk-new-key", output.getvalue())
        self.assertTrue(json.loads(output.getvalue())["api_key_configured"])

    def test_set_config_only_allows_non_secret_keys(self):
        code, output, config = self.run_cli([
            "set-config", "--key", "llm_api_model", "--value", "custom-model",
        ])
        self.assertEqual(code, 0)
        self.assertEqual(config.values["llm_api_model"], "custom-model")
        self.assertEqual(json.loads(output)["key"], "llm_api_model")
        with self.assertRaises(SystemExit):
            self.run_cli(["set-config", "--key", "llm_api_key", "--value", "sk-x"])

    def test_test_command_runs_completion_without_printing_reply(self):
        class DoneLLM:
            def complete(self, system_prompt, user_prompt):
                return "正常"
            def provider(self):
                return "codex"

        output = io.StringIO()
        with patch("database.DatabaseManager", return_value=object()), patch(
            "config_manager.ConfigManager", return_value=FakeConfig(),
        ), patch("platform_llm.PlatformLLM", return_value=DoneLLM()), redirect_stdout(output):
            code = main(["test"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue()), {"ok": True, "provider": "codex", "reply_chars": 2})

        class FailedLLM:
            def complete(self, system_prompt, user_prompt):
                raise RuntimeError("llm_provider_unavailable")
            def provider(self):
                return "qoder"

        output = io.StringIO()
        with patch("database.DatabaseManager", return_value=object()), patch(
            "config_manager.ConfigManager", return_value=FakeConfig(),
        ), patch("platform_llm.PlatformLLM", return_value=FailedLLM()), redirect_stdout(output):
            code = main(["test"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue())["error"], "llm_provider_unavailable")


if __name__ == "__main__":
    unittest.main()
