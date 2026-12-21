#!/usr/bin/env python3
"""窄门平台级 LLM 配置：在 OpenAI 兼容接口与本机 codex / qoder CLI 之间切换。

配置保存在本机 SQLite 的 configs 表（llm_* 键），OpenWatch 与后续窄门模块共用；
API Key 只保存在本机数据库，不写日志、不在命令行输出中回显。
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import requests


PROVIDERS = ("api", "codex", "qoder")
DEFAULT_PROVIDER = "api"
DEFAULT_API_BASE_URL = "https://api.openai.com/v1"
DEFAULT_API_MODEL = "gpt-4o-mini"
DEFAULT_CLI_TIMEOUT_SECONDS = 180
MAX_CLI_TIMEOUT_SECONDS = 600
NON_SECRET_CONFIG_KEYS = (
    "llm_api_base_url",
    "llm_api_model",
    "llm_cli_model",
    "llm_cli_timeout_seconds",
    "llm_codex_bin",
    "llm_qoder_bin",
)
PROVIDER_LABELS = {
    "api": "OpenAI 兼容 API",
    "codex": "本机 Codex CLI",
    "qoder": "本机 Qoder CLI",
}
CLI_BINARY_CANDIDATES = {
    "codex": ("codex", "~/.local/bin/codex", "/usr/local/bin/codex", "/opt/homebrew/bin/codex"),
    "qoder": (
        "qoderclicn",
        "qoder",
        "~/.local/bin/qoderclicn",
        "~/.local/bin/qoder",
        "~/.qoder-cn/entry/qoder-cn",
        "~/.qoder/entry/qoder",
        "/usr/local/bin/qoder",
        "/opt/homebrew/bin/qoder",
    ),
}
# Qoder 桌面端/Agent SDK 注入的入口变量会让独立 CLI 误判为 SDK 调用而拒绝启动
_AGENT_SDK_ENV_KEYS = (
    "QODER_AGENT_SDK_ENTRYPOINT",
    "QODER_AGENT_SDK_DAEMON",
    "QODER_AGENT_SDK_VERSION",
    "QODER_SDK_AUTH_PAYLOAD_FILE",
)
_LEGACY_KEYS = {
    "api_key": "douyin_llm_api_key",
    "base_url": "douyin_llm_base_url",
    "api_model": "douyin_llm_model",
}
_URL_PATTERN = re.compile(r"https?://\S+")


def _safe_reason(error: Any) -> str:
    reason = str(error).strip() or type(error).__name__
    return _URL_PATTERN.sub("[url]", reason)[:160]


class PlatformLLM:
    """读取平台级 LLM 配置并执行一次文本补全。"""

    def __init__(
        self,
        config: Any,
        post: Callable = requests.post,
        runner: Optional[Callable] = None,
        which: Optional[Callable] = None,
    ):
        self.config = config
        self._post = post
        self._runner = runner or subprocess.run
        self._which = which or shutil.which

    def _refresh(self) -> None:
        refresh = getattr(self.config, "refresh", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:
                pass

    def _setting(self, key: str, default: str = "") -> str:
        try:
            value = self.config.get(key, default)
        except Exception:
            value = default
        return str(value or "").strip()

    def _setting_or_legacy(self, key: str, legacy_key: str, default: str = "") -> str:
        return self._setting(key) or self._setting(legacy_key, default)

    def provider(self) -> str:
        value = self._setting("llm_provider", DEFAULT_PROVIDER).lower()
        return value if value in PROVIDERS else DEFAULT_PROVIDER

    def set_provider(self, provider: str) -> bool:
        normalized = str(provider or "").strip().lower()
        if normalized not in PROVIDERS:
            raise ValueError(f"LLM 提供方只能是: {', '.join(PROVIDERS)}")
        return bool(self.config.set("llm_provider", normalized))

    def api_key(self) -> str:
        return self._setting_or_legacy("llm_api_key", _LEGACY_KEYS["api_key"])

    def base_url(self) -> str:
        value = self._setting_or_legacy("llm_api_base_url", _LEGACY_KEYS["base_url"]) or DEFAULT_API_BASE_URL
        return value.rstrip("/")

    def api_model(self) -> str:
        return self._setting_or_legacy("llm_api_model", _LEGACY_KEYS["api_model"]) or DEFAULT_API_MODEL

    def cli_model(self) -> str:
        return self._setting("llm_cli_model")

    def timeout_seconds(self) -> int:
        raw = self._setting("llm_cli_timeout_seconds", str(DEFAULT_CLI_TIMEOUT_SECONDS))
        try:
            value = int(raw or DEFAULT_CLI_TIMEOUT_SECONDS)
        except (TypeError, ValueError):
            value = DEFAULT_CLI_TIMEOUT_SECONDS
        return max(10, min(value, MAX_CLI_TIMEOUT_SECONDS))

    def binary_for(self, provider: str) -> str:
        if provider not in CLI_BINARY_CANDIDATES:
            return ""
        override = self._setting(f"llm_{provider}_bin")
        ordered = ([override] if override else []) + list(CLI_BINARY_CANDIDATES.get(provider, ()))
        for candidate in ordered:
            expanded = os.path.expanduser(candidate)
            if os.sep not in expanded:
                found = self._which(expanded)
                if found:
                    return found
                continue
            if os.path.isfile(expanded) and os.access(expanded, os.X_OK):
                return expanded
        return ""

    def is_configured(self) -> bool:
        self._refresh()
        provider = self.provider()
        if provider == "api":
            return bool(self.api_key())
        return bool(self.binary_for(provider))

    def status(self) -> Dict[str, Any]:
        self._refresh()
        provider = self.provider()
        api_key = self.api_key()
        clis = {}
        for name in ("codex", "qoder"):
            binary = self.binary_for(name)
            clis[name] = {"available": bool(binary), "path": binary}
        configured = bool(api_key) if provider == "api" else bool(clis.get(provider, {}).get("available"))
        return {
            "provider": provider,
            "configured": configured,
            "api": {"configured": bool(api_key), "base_url": self.base_url(), "model": self.api_model()},
            "cli": {"model": self.cli_model(), "timeout_seconds": self.timeout_seconds(), "providers": clis},
        }

    @staticmethod
    def _combine_prompt(system_prompt: str, user_prompt: str) -> str:
        system = str(system_prompt or "").strip()
        user = str(user_prompt or "").strip()
        return f"{system}\n\n{user}" if system else user

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self._refresh()
        provider = self.provider()
        if provider == "api":
            return self._complete_api(system_prompt, user_prompt)
        if provider in ("codex", "qoder"):
            return self._complete_cli(provider, system_prompt, user_prompt)
        raise RuntimeError("llm_provider_unavailable")

    def _complete_api(self, system_prompt: str, user_prompt: str) -> str:
        api_key = self.api_key()
        if not api_key:
            raise RuntimeError("llm_not_configured")
        payload = {
            "model": self.api_model(),
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            response = self._post(
                f"{self.base_url()}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                timeout=90,
            )
        except Exception as error:
            raise RuntimeError(f"llm_request_failed: {type(error).__name__}") from error
        status_code = int(getattr(response, "status_code", 500) or 500)
        if status_code >= 400:
            raise RuntimeError(f"llm_http_{status_code}")
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (TypeError, ValueError, KeyError, IndexError) as error:
            raise RuntimeError("llm_invalid_response") from error
        return content

    def _complete_cli(self, provider: str, system_prompt: str, user_prompt: str) -> str:
        binary = self.binary_for(provider)
        if not binary:
            raise RuntimeError("llm_provider_unavailable")
        prompt = self._combine_prompt(system_prompt, user_prompt)
        timeout = self.timeout_seconds()
        model = self.cli_model()
        with tempfile.TemporaryDirectory(prefix=f"narrowgate-llm-{provider}-") as workdir:
            if provider == "codex":
                return self._run_codex(binary, prompt, model, Path(workdir), timeout)
            return self._run_qoder(binary, prompt, model, Path(workdir), timeout)

    def _run_cli(
        self,
        command,
        workdir: Path,
        timeout: int,
        prompt: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ):
        kwargs: Dict[str, Any] = {
            "cwd": str(workdir),
            "capture_output": True,
            "text": True,
            "timeout": timeout,
            "check": False,
        }
        if prompt is not None:
            kwargs["input"] = prompt
        if env is not None:
            kwargs["env"] = env
        try:
            result = self._runner(command, **kwargs)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("llm_request_failed: TimeoutExpired") from error
        except Exception as error:
            raise RuntimeError(f"llm_request_failed: {type(error).__name__}") from error
        code = int(getattr(result, "returncode", 1))
        if code != 0:
            raise RuntimeError(f"llm_cli_failed: {code}")
        return result

    def _run_codex(self, binary: str, prompt: str, model: str, workdir: Path, timeout: int) -> str:
        output_path = workdir / "answer.txt"
        command = [
            binary, "exec",
            "--skip-git-repo-check", "--trust", "--ephemeral",
            "--sandbox", "read-only", "--color", "never",
            "-o", str(output_path),
        ]
        if model:
            command.extend(["-m", model])
        command.append("-")
        result = self._run_cli(command, workdir, timeout, prompt=prompt)
        content = ""
        try:
            if output_path.exists():
                content = output_path.read_text(encoding="utf-8").strip()
        except OSError:
            content = ""
        if not content:
            content = str(getattr(result, "stdout", "") or "").strip()
        if not content:
            raise RuntimeError("llm_invalid_response")
        return content

    def _run_qoder(self, binary: str, prompt: str, model: str, workdir: Path, timeout: int) -> str:
        command = [binary]
        if model:
            command.extend(["--model", model])
        # --tools "" 禁用全部内置工具；-p 结束 --tools 的可变参数并进入非交互输出
        command.extend(["--tools", "", "-p", prompt])
        env = {key: value for key, value in os.environ.items() if key not in _AGENT_SDK_ENV_KEYS}
        result = self._run_cli(command, workdir, timeout, env=env)
        content = str(getattr(result, "stdout", "") or "").strip()
        if not content:
            raise RuntimeError("llm_invalid_response")
        return content


def _print_json(data: Dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False))


def main(argv=None) -> int:
    from config_manager import ConfigManager
    from database import DatabaseManager

    parser = argparse.ArgumentParser(description="窄门平台级 LLM 提供方配置")
    parser.add_argument(
        "command", nargs="?", default="config",
        choices=["config", "list", "use", "auth", "set-config", "test"],
    )
    parser.add_argument("provider", nargs="?")
    parser.add_argument("--key")
    parser.add_argument("--value")
    args = parser.parse_args(argv)

    db = DatabaseManager()
    config = ConfigManager(db)
    llm = PlatformLLM(config)

    if args.command == "config":
        _print_json(llm.status())
        return 0

    if args.command == "list":
        status = llm.status()
        for provider in PROVIDERS:
            mark = "*" if provider == status["provider"] else " "
            if provider == "api":
                available = status["api"]["configured"]
                detail = (
                    f"{status['api']['base_url']} | model={status['api']['model']} | "
                    f"{'已配置 Key' if available else '未配置 Key'}"
                )
            else:
                info = status["cli"]["providers"][provider]
                available = info["available"]
                detail = f"可用 {info['path']}" if available else "未检测到可执行文件"
            print(f"{mark} {provider} | {PROVIDER_LABELS[provider]} | {detail}")
        return 0

    if args.command == "use":
        provider = str(args.provider or "").strip().lower()
        if not provider:
            parser.error(f"use 需要提供方: {', '.join(PROVIDERS)}")
        try:
            if not llm.set_provider(provider):
                _print_json({"ok": False, "provider": provider, "reason": "save_failed"})
                return 1
        except ValueError as error:
            parser.error(str(error))
        status = llm.status()
        _print_json({"ok": True, "provider": status["provider"], "configured": status["configured"]})
        return 0

    if args.command == "auth":
        api_key = getpass.getpass("窄门平台 LLM API Key（输入不回显）: ").strip()
        if not api_key:
            _print_json({"ok": False, "reason": "empty_key"})
            return 1
        ok = bool(config.set("llm_api_key", api_key))
        _print_json({"ok": ok, "api_key_configured": ok})
        return 0 if ok else 1

    if args.command == "set-config":
        key = str(args.key or "").strip()
        value = str(args.value or "").strip()
        if key not in NON_SECRET_CONFIG_KEYS:
            parser.error(
                f"set-config 只支持: {', '.join(NON_SECRET_CONFIG_KEYS)}；"
                "API Key 请用 auth，提供方切换请用 use"
            )
        if not value:
            parser.error("set-config 需要 --value")
        ok = bool(config.set(key, value))
        _print_json({"ok": ok, "key": key, "value": value})
        return 0 if ok else 1

    if args.command == "test":
        try:
            reply = llm.complete("你是连通性测试助手。", "只回复两个字：正常")
        except Exception as error:
            _print_json({"ok": False, "provider": llm.provider(), "error": _safe_reason(error)})
            return 1
        _print_json({"ok": True, "provider": llm.provider(), "reply_chars": len(str(reply or "").strip())})
        return 0

    parser.error(f"未知命令: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
