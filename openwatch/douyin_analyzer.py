#!/usr/bin/env python3
"""抖音视频的文字提炼与 AI 观点总结。

新视频发现并推送原文之后，由后台线程异步执行：
1. 下载视频直链，用 ffmpeg 抽取音频，交给本地 FunASR 转写口播；
2. 把视频文案与口播逐字稿交给 OpenAI 兼容接口，输出结构化观点；
3. 将逐字稿与观点回填 SQLite，并通过现有通知渠道补发一条摘要。

缺少 ffmpeg / funasr / AI 接口密钥时逐级降级：只用视频文案做总结，
或只推送本地转写的文字稿，不会阻塞新视频发现通知。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import requests


DEFAULT_LLM_BASE_URL = "https://api.openai.com/v1"
DEFAULT_LLM_MODEL = "gpt-4o-mini"
DEFAULT_ASR_MODEL = "iic/SenseVoiceSmall"
MAX_VIDEO_BYTES = 300 * 1024 * 1024
STANCE_VALUES = ("看多", "看空", "中性", "不明确")
_ASR_TAG_PATTERN = re.compile(r"<\|[^|]*\|>")
_URL_PATTERN = re.compile(r"https?://\S+")

SYSTEM_PROMPT = (
    "你是严谨的投资研究助理。请只依据用户提供的抖音视频文案与口播逐字稿提炼博主观点，"
    "不要补充原文没有的信息，不要给出投资建议。只输出一个 JSON 对象，不要输出 Markdown 或解释。"
    "JSON 字段："
    '{"one_line": "一句话结论（<=60字）", '
    '"stance": "看多|看空|中性|不明确", '
    '"key_points": ["核心观点，3-5条，每条<=50字"], '
    '"sectors": ["涉及板块/行业"], '
    '"tickers": ["涉及标的/公司/代码"], '
    '"quotes": ["值得保留的原话，最多3条"], '
    '"risks": ["风险或保留意见"]}'
)


def _safe_reason(error: Any) -> str:
    """错误原因可能带签名后的媒体地址，入库和日志前去掉 URL。"""
    reason = str(error).strip() or type(error).__name__
    return _URL_PATTERN.sub("[url]", reason)[:160]


def _string_list(value: Any, limit: int, width: int = 120) -> List[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    items: List[str] = []
    for entry in value:
        text = str(entry if entry is not None else "").strip()
        if text:
            items.append(text[:width])
        if len(items) >= limit:
            break
    return items


def parse_summary(content: Any) -> Dict[str, Any]:
    """从模型回复中取出 JSON 对象，兼容 ```json 代码块包裹。"""
    text = str(content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError("llm_invalid_json")
    try:
        data = json.loads(text[start:end + 1])
    except (TypeError, ValueError) as error:
        raise RuntimeError("llm_invalid_json") from error
    if not isinstance(data, dict):
        raise RuntimeError("llm_invalid_json")
    return data


def normalize_summary(data: Any) -> Dict[str, Any]:
    source = data if isinstance(data, dict) else {}
    stance = str(source.get("stance") or "").strip()
    if stance not in STANCE_VALUES:
        stance = "不明确"
    summary = {
        "one_line": str(source.get("one_line") or "").strip()[:200],
        "stance": stance,
        "key_points": _string_list(source.get("key_points"), limit=6, width=160),
        "sectors": _string_list(source.get("sectors"), limit=6, width=40),
        "tickers": _string_list(source.get("tickers"), limit=8, width=40),
        "quotes": _string_list(source.get("quotes"), limit=3, width=200),
        "risks": _string_list(source.get("risks"), limit=4, width=160),
    }
    if not summary["one_line"] and not summary["key_points"]:
        raise RuntimeError("llm_empty_summary")
    return summary


class DouyinTranscriber:
    """下载视频直链并用本地 FunASR 转写口播；任一步失败都返回空逐字稿。"""

    def __init__(
        self,
        asr_model: str = DEFAULT_ASR_MODEL,
        ffmpeg_bin: Optional[str] = None,
        asr_factory: Optional[Callable[[str], Any]] = None,
        download: Optional[Callable[[str, Path], None]] = None,
        audio_extractor: Optional[Callable[[str, Path, Path], None]] = None,
    ):
        self.asr_model = asr_model or DEFAULT_ASR_MODEL
        self.ffmpeg_bin = ffmpeg_bin
        self._asr_factory = asr_factory
        self._download = download
        self._audio_extractor = audio_extractor
        self._model = None
        self._model_lock = threading.Lock()

    def _ffmpeg(self) -> Optional[str]:
        return self.ffmpeg_bin or shutil.which("ffmpeg")

    def _download_video(self, url: str, destination: Path) -> None:
        if self._download is not None:
            self._download(url, destination)
            return
        with requests.get(
            url, stream=True, timeout=(10, 60), headers={"User-Agent": "Mozilla/5.0"},
        ) as response:
            response.raise_for_status()
            written = 0
            with open(destination, "wb") as handle:
                for chunk in response.iter_content(chunk_size=256 * 1024):
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > MAX_VIDEO_BYTES:
                        raise RuntimeError("douyin_video_too_large")
                    handle.write(chunk)
        if destination.stat().st_size == 0:
            raise RuntimeError("douyin_video_download_empty")

    @staticmethod
    def _extract_audio(ffmpeg: str, video_path: Path, audio_path: Path) -> None:
        result = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", str(audio_path),
            ],
            capture_output=True, text=True, timeout=300,
        )
        if result.returncode != 0 or not audio_path.exists() or audio_path.stat().st_size == 0:
            raise RuntimeError("douyin_audio_extract_failed")

    def _load_model(self):
        with self._model_lock:
            if self._model is None:
                if self._asr_factory is not None:
                    self._model = self._asr_factory(self.asr_model)
                else:
                    from funasr import AutoModel  # lazy: OpenWatch runs without ASR deps
                    self._model = AutoModel(
                        model=self.asr_model,
                        vad_model="fsmn-vad",
                        vad_kwargs={"max_single_segment_time": 30000},
                        device="cpu",
                        disable_update=True,
                    )
            return self._model

    @staticmethod
    def clean_transcript(text: Any) -> str:
        cleaned = _ASR_TAG_PATTERN.sub("", str(text or ""))
        return re.sub(r"\s+", " ", cleaned).strip()

    def _generate_kwargs(self) -> Dict[str, Any]:
        if "sensevoice" in self.asr_model.lower():
            return {"language": "auto", "use_itn": True, "batch_size_s": 60, "merge_vad": True, "merge_length_s": 15}
        return {"batch_size_s": 300}

    def _run_asr(self, audio_path: Path) -> str:
        model = self._load_model()
        results = model.generate(input=str(audio_path), **self._generate_kwargs())
        postprocess = None
        try:
            from funasr.utils.postprocess_utils import rich_transcription_postprocess
            postprocess = rich_transcription_postprocess
        except ImportError:
            postprocess = None
        parts: List[str] = []
        for item in results or []:
            raw = item.get("text") if isinstance(item, dict) else item
            if not raw:
                continue
            text = raw
            if postprocess is not None:
                try:
                    text = postprocess(raw)
                except Exception:
                    text = raw
            cleaned = self.clean_transcript(text)
            if cleaned:
                parts.append(cleaned)
        return "\n".join(parts).strip()

    def transcribe(self, video: Dict[str, Any]) -> Dict[str, str]:
        """返回 {"transcript": str, "source": "asr"|"", "error": str}。"""
        video_url = str(video.get("video_url") or "").strip()
        media_type = str(video.get("media_type") or "video")
        if media_type != "video" or not video_url:
            return {"transcript": "", "source": "", "error": ""}
        ffmpeg = self._ffmpeg()
        if not ffmpeg:
            return {"transcript": "", "source": "", "error": "ffmpeg_unavailable"}
        try:
            with tempfile.TemporaryDirectory(prefix="openwatch-douyin-") as workdir:
                video_path = Path(workdir) / "video.mp4"
                audio_path = Path(workdir) / "audio.wav"
                self._download_video(video_url, video_path)
                extractor = self._audio_extractor or self._extract_audio
                extractor(ffmpeg, video_path, audio_path)
                transcript = self._run_asr(audio_path)
            if not transcript:
                return {"transcript": "", "source": "", "error": "asr_empty"}
            return {"transcript": transcript, "source": "asr", "error": ""}
        except ImportError:
            return {"transcript": "", "source": "", "error": "funasr_unavailable"}
        except Exception as error:
            return {"transcript": "", "source": "", "error": _safe_reason(error)}


class DouyinSummarizer:
    """OpenAI 兼容的 chat/completions 观点提炼客户端。"""

    def __init__(self, config: Any, post: Callable = requests.post):
        self.config = config
        self._post = post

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

    def is_configured(self) -> bool:
        self._refresh()
        return bool(self._setting("douyin_llm_api_key"))

    def base_url(self) -> str:
        return (self._setting("douyin_llm_base_url", DEFAULT_LLM_BASE_URL) or DEFAULT_LLM_BASE_URL).rstrip("/")

    def model(self) -> str:
        return self._setting("douyin_llm_model", DEFAULT_LLM_MODEL) or DEFAULT_LLM_MODEL

    @staticmethod
    def _prompt(video: Dict[str, Any], transcript: str) -> str:
        caption = str(video.get("desc") or "").strip()
        parts = [f"视频文案：\n{caption or '（无文案）'}"]
        if transcript:
            parts.append(f"口播逐字稿：\n{transcript}")
        else:
            parts.append("口播逐字稿：（无，仅有视频文案）")
        return "\n\n".join(parts)

    def summarize(self, video: Dict[str, Any], transcript: str) -> Dict[str, Any]:
        self._refresh()
        api_key = self._setting("douyin_llm_api_key")
        if not api_key:
            raise RuntimeError("llm_not_configured")
        payload = {
            "model": self.model(),
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": self._prompt(video, transcript)},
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
        return normalize_summary(parse_summary(content))


class DouyinAnalyzer:
    """对一条已推送的抖音视频执行 转写 -> 总结 -> 补发通知 -> 回填数据库。"""

    def __init__(
        self,
        db: Any,
        notifier: Any,
        config: Any = None,
        transcriber: Optional[DouyinTranscriber] = None,
        summarizer: Optional[DouyinSummarizer] = None,
        log: Optional[Callable[[str], None]] = None,
    ):
        self.db = db
        self.notifier = notifier
        self.config = config if config is not None else {}
        self.transcriber = transcriber or DouyinTranscriber(
            asr_model=str(self._config_value("douyin_asr_model", DEFAULT_ASR_MODEL) or DEFAULT_ASR_MODEL),
        )
        self.summarizer = summarizer or DouyinSummarizer(self.config)
        self.log = log or (lambda message: None)

    def _config_value(self, key: str, default: str = "") -> str:
        try:
            value = self.config.get(key, default)
        except Exception:
            value = default
        return str(value or "").strip()

    def analyze_video(
        self,
        video: Dict[str, Any],
        account_name: str,
        existing_transcript: str = "",
        existing_source: str = "",
    ) -> Dict[str, Any]:
        video = video if isinstance(video, dict) else {}
        reused_transcript = bool(existing_transcript and existing_source == "asr")
        if reused_transcript:
            extraction = {"transcript": existing_transcript, "source": "asr", "error": ""}
        else:
            extraction = self.transcriber.transcribe(video)
        transcript = str(extraction.get("transcript") or "").strip()
        source = "asr" if transcript and extraction.get("source") == "asr" else ""
        extract_error = str(extraction.get("error") or "").strip()
        result: Dict[str, Any] = {
            "state": "failed",
            "transcript": transcript,
            "transcript_source": source,
            "summary": None,
            "error": "",
        }
        if extract_error:
            self.log(f"ℹ️  抖音口播转写降级: {extract_error}")
        try:
            summary = self.summarizer.summarize(video, transcript)
        except Exception as error:
            reason = _safe_reason(error)
            if transcript and not reused_transcript and self.notifier.send_douyin_transcript(video, account_name, transcript):
                result.update(state="transcript_only", error=reason)
            else:
                result.update(state="failed", error=reason)
            return result
        result.update(state="done", summary=summary, error="")
        if not self.notifier.send_douyin_summary(video, account_name, summary):
            result["error"] = "notify_failed"
        return result

    def process_row(self, row: Dict[str, Any]) -> Dict[str, Any]:
        aweme_id = str(row.get("aweme_id") or "").strip()
        sec_uid = str(row.get("sec_uid") or "").strip()
        try:
            video = json.loads(row.get("video_data") or "{}")
        except (TypeError, ValueError):
            video = {}
        account = self.db.get_douyin_account(sec_uid) if sec_uid else None
        account_name = str((account or {}).get("account_name") or sec_uid)
        result = self.analyze_video(
            video,
            account_name,
            existing_transcript=str(row.get("transcript") or ""),
            existing_source=str(row.get("transcript_source") or ""),
        )
        summary = result.get("summary")
        self.db.finish_douyin_analysis(
            aweme_id,
            sec_uid,
            state=result["state"],
            transcript=result["transcript"],
            transcript_source=result["transcript_source"],
            summary_data=json.dumps(summary, ensure_ascii=False) if summary else "",
            error=result["error"],
        )
        return result


class DouyinAnalysisWorker:
    """桥接服务进程内的后台分析线程：只自动领取 pending 行。"""

    def __init__(self, db: Any, analyzer: DouyinAnalyzer, poll_seconds: float = 2.0, log: Optional[Callable[[str], None]] = None):
        self.db = db
        self.analyzer = analyzer
        self.poll_seconds = poll_seconds
        self.log = log or (lambda message: None)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def run_due_once(self) -> Optional[Dict[str, Any]]:
        row = self.db.claim_pending_douyin_analysis()
        if not row:
            return None
        result = self.analyzer.process_row(row)
        self.log(f"🎙️  抖音文字提炼: {row.get('aweme_id')} state={result['state']}")
        return result

    def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                result = self.run_due_once()
            except Exception as error:
                self.log(f"⚠️  抖音分析异常: {type(error).__name__}")
                result = None
            if result is None:
                self._stop.wait(self.poll_seconds)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self.run_forever, name="douyin-analysis", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None
