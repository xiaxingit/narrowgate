import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from database import DatabaseManager
from douyin_analyzer import (
    DouyinAnalysisWorker,
    DouyinAnalyzer,
    DouyinSummarizer,
    DouyinTranscriber,
    normalize_summary,
    parse_summary,
)
from douyin_monitor import DouyinMonitor


SEC_UID = "MS4wLjABAAAA-test-sec-uid"


def video(aweme_id="v2", desc="视频文案"):
    return {
        "aweme_id": aweme_id,
        "desc": desc,
        "create_time": 1_000,
        "media_type": "video",
        "duration_ms": 10_000,
        "cover_url": "https://image.example/cover.jpg",
        "video_url": "https://video.example/play.mp4?sign=temporary",
    }


SUMMARY = {
    "one_line": "看好板块",
    "stance": "看多",
    "key_points": ["观点一"],
    "sectors": [],
    "tickers": [],
    "quotes": [],
    "risks": [],
}


class RecordingNotifier:
    def __init__(self):
        self.videos = []
        self.summaries = []
        self.transcripts = []
        self.succeeds = True

    def send_douyin_video(self, payload, account_name):
        self.videos.append((payload, account_name))
        return self.succeeds

    def send_douyin_summary(self, payload, account_name, summary):
        self.summaries.append((payload, account_name, summary))
        return self.succeeds

    def send_douyin_transcript(self, payload, account_name, transcript):
        self.transcripts.append((payload, account_name, transcript))
        return self.succeeds


class SummaryParsingTest(unittest.TestCase):
    def test_parse_accepts_fenced_json_and_rejects_garbage(self):
        self.assertEqual(parse_summary('```json\n{"one_line": "x"}\n```'), {"one_line": "x"})
        with self.assertRaises(RuntimeError):
            parse_summary("这不是 JSON")

    def test_normalize_falls_back_on_invalid_stance_and_rejects_empty(self):
        normalized = normalize_summary({
            "one_line": "  结论  ",
            "stance": "强烈看多",
            "key_points": ["a", "", "  "],
            "sectors": "银行",
        })
        self.assertEqual(normalized["one_line"], "结论")
        self.assertEqual(normalized["stance"], "不明确")
        self.assertEqual(normalized["key_points"], ["a"])
        self.assertEqual(normalized["sectors"], ["银行"])
        with self.assertRaises(RuntimeError):
            normalize_summary({"stance": "看多"})


class DouyinSummarizerTest(unittest.TestCase):
    def make_post(self, content):
        return lambda *args, **kwargs: SimpleNamespace(
            status_code=200,
            json=lambda: {"choices": [{"message": {"content": content}}]},
        )

    def test_sends_openai_compatible_request_with_bearer_key(self):
        calls = []

        def post(url, **kwargs):
            calls.append((url, kwargs))
            return self.make_post(json.dumps(SUMMARY))()

        config = {
            "douyin_llm_api_key": "sk-test-key",
            "douyin_llm_base_url": "https://llm.example/v1/",
            "douyin_llm_model": "test-model",
        }
        summarizer = DouyinSummarizer(config, post=post)

        result = summarizer.summarize(video(), "口播内容")

        self.assertEqual(result["one_line"], "看好板块")
        url, kwargs = calls[0]
        self.assertEqual(url, "https://llm.example/v1/chat/completions")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer sk-test-key")
        self.assertEqual(kwargs["json"]["model"], "test-model")
        prompt = kwargs["json"]["messages"][1]["content"]
        self.assertIn("视频文案", prompt)
        self.assertIn("口播内容", prompt)

    def test_missing_key_and_http_errors_do_not_leak_key(self):
        with self.assertRaises(RuntimeError) as missing:
            DouyinSummarizer({}, post=Mock()).summarize(video(), "")
        self.assertIn("llm_not_configured", str(missing.exception))

        summarizer = DouyinSummarizer(
            {"douyin_llm_api_key": "sk-test-key"},
            post=lambda *args, **kwargs: SimpleNamespace(status_code=401, json=lambda: {}),
        )
        with self.assertRaises(RuntimeError) as unauthorized:
            summarizer.summarize(video(), "")
        self.assertIn("llm_http_401", str(unauthorized.exception))
        self.assertNotIn("sk-test-key", str(unauthorized.exception))

        def timeout(*args, **kwargs):
            raise TimeoutError("timed out")

        with self.assertRaises(RuntimeError) as failed:
            DouyinSummarizer({"douyin_llm_api_key": "sk-test-key"}, post=timeout).summarize(video(), "")
        self.assertIn("llm_request_failed: TimeoutError", str(failed.exception))

        broken = DouyinSummarizer(
            {"douyin_llm_api_key": "sk-test-key"},
            post=lambda *args, **kwargs: SimpleNamespace(status_code=200, json=lambda: {"choices": []}),
        )
        with self.assertRaises(RuntimeError) as invalid:
            broken.summarize(video(), "")
        self.assertIn("llm_invalid_response", str(invalid.exception))


class DouyinTranscriberTest(unittest.TestCase):
    def make_transcriber(self, asr_text="<|zh|><|NEUTRAL|>测试口播", **overrides):
        transcribed = {}

        def download(_url, destination):
            Path(destination).write_bytes(b"video-bytes")

        def extract(_ffmpeg, _video_path, audio_path):
            Path(audio_path).write_bytes(b"audio-bytes")
            transcribed["audio"] = True

        class Model:
            def generate(self, **kwargs):
                transcribed["generate"] = kwargs
                return [{"text": asr_text}]

        options = {
            "ffmpeg_bin": "/usr/bin/ffmpeg",
            "download": download,
            "audio_extractor": extract,
            "asr_factory": lambda model: Model(),
        }
        options.update(overrides)
        return DouyinTranscriber(**options), transcribed

    def test_transcribe_cleans_tags_and_uses_sensevoice_kwargs(self):
        transcriber, transcribed = self.make_transcriber()

        result = transcriber.transcribe(video())

        self.assertEqual(result, {"transcript": "测试口播", "source": "asr", "error": ""})
        self.assertTrue(transcribed["audio"])
        self.assertEqual(transcribed["generate"]["language"], "auto")
        self.assertEqual(transcriber.clean_transcript("<|zh|><|HAPPY|>你好  世界"), "你好 世界")

    def test_non_video_and_missing_audio_content_degrade(self):
        transcriber, _ = self.make_transcriber()
        self.assertEqual(
            transcriber.transcribe({"aweme_id": "v1", "media_type": "image", "video_url": ""}),
            {"transcript": "", "source": "", "error": ""},
        )
        self.assertEqual(
            transcriber.transcribe({"aweme_id": "v1", "media_type": "video", "video_url": ""}),
            {"transcript": "", "source": "", "error": ""},
        )

    def test_missing_ffmpeg_and_funasr_errors_are_reported(self):
        with patch("douyin_analyzer.shutil.which", return_value=None):
            result = DouyinTranscriber(ffmpeg_bin=None).transcribe(video())
        self.assertEqual(result["error"], "ffmpeg_unavailable")

        def missing_asr(_model):
            raise ImportError("no funasr")

        transcriber, _ = self.make_transcriber(asr_factory=missing_asr)
        self.assertEqual(transcriber.transcribe(video())["error"], "funasr_unavailable")

        empty, _ = self.make_transcriber(asr_text="")
        self.assertEqual(empty.transcribe(video())["error"], "asr_empty")

    def test_download_error_drops_signed_urls(self):
        def download(_url, _destination):
            raise RuntimeError("boom https://video.example/play.mp4?sign=secret")

        transcriber, _ = self.make_transcriber(download=download)
        result = transcriber.transcribe(video())

        self.assertEqual(result["transcript"], "")
        self.assertEqual(result["source"], "")
        self.assertIn("boom", result["error"])
        self.assertNotIn("sign=secret", result["error"])
        self.assertNotIn("https://", result["error"])


class DouyinAnalyzerTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.monitor = DouyinMonitor(self.db, self.notifier)
        self.assertTrue(self.monitor.add_account(SEC_UID, "测试博主", interval_seconds=60))
        self.monitor.process_snapshot(SEC_UID, [video("v1")], now=2_100)
        self.monitor.process_snapshot(SEC_UID, [video("v1"), video("v2", "新视频")], now=2_200)
        self.row = self.db.get_douyin_video("v2", SEC_UID)
        self.assertEqual(self.row["delivery_state"], "pending")
        self.assertEqual(self.row["analysis_state"], "pending")

    def tearDown(self):
        self.db_file.close()

    def make_analyzer(self, transcriber, summarizer):
        return DouyinAnalyzer(
            self.db, self.notifier, config={}, transcriber=transcriber, summarizer=summarizer,
        )

    def test_done_analysis_backfills_and_notifies_summary(self):
        transcriber = Mock()
        transcriber.transcribe.return_value = {"transcript": "口播内容", "source": "asr", "error": ""}
        summarizer = Mock()
        summarizer.summarize.return_value = dict(SUMMARY)

        result = self.make_analyzer(transcriber, summarizer).process_row(self.row)

        self.assertEqual(result["state"], "done")
        self.assertEqual(len(self.notifier.summaries), 1)
        self.assertEqual(self.notifier.summaries[0][1], "测试博主")
        self.assertEqual(self.notifier.transcripts, [])
        self.assertEqual(self.notifier.videos, [])
        stored = self.db.get_douyin_video("v2", SEC_UID)
        self.assertEqual(stored["delivery_state"], "sent")
        self.assertEqual(stored["analysis_state"], "done")
        self.assertEqual(stored["transcript"], "口播内容")
        self.assertEqual(stored["transcript_source"], "asr")
        self.assertEqual(json.loads(stored["summary_data"])["one_line"], "看好板块")

    def test_unconfigured_llm_pushes_transcript_and_reuses_it_on_rerun(self):
        transcriber = Mock()
        transcriber.transcribe.return_value = {"transcript": "口播内容", "source": "asr", "error": ""}
        failing = Mock()
        failing.summarize.side_effect = RuntimeError("llm_not_configured")
        analyzer = self.make_analyzer(transcriber, failing)

        first = analyzer.process_row(self.row)

        self.assertEqual(first["state"], "transcript_only")
        self.assertEqual(first["error"], "llm_not_configured")
        self.assertEqual(len(self.notifier.transcripts), 1)
        self.assertEqual(self.notifier.summaries, [])
        self.assertEqual(self.notifier.videos, [])

        stored = self.db.get_douyin_video("v2", SEC_UID)
        self.assertEqual(stored["delivery_state"], "sent")
        working = Mock()
        working.summarize.return_value = dict(SUMMARY)
        second = self.make_analyzer(transcriber, working).process_row(stored)

        self.assertEqual(second["state"], "done")
        transcriber.transcribe.assert_called_once()
        self.assertEqual(len(self.notifier.transcripts), 1)
        self.assertEqual(len(self.notifier.summaries), 1)
        self.assertEqual(working.summarize.call_args[0][1], "口播内容")

    def test_reused_transcript_rerun_without_llm_does_not_repush(self):
        transcriber = Mock()
        transcriber.transcribe.return_value = {"transcript": "口播内容", "source": "asr", "error": ""}
        failing = Mock()
        failing.summarize.side_effect = RuntimeError("llm_not_configured")
        self.make_analyzer(transcriber, failing).process_row(self.row)
        stored = self.db.get_douyin_video("v2", SEC_UID)

        second = self.make_analyzer(transcriber, failing).process_row(stored)

        self.assertEqual(second["state"], "failed")
        self.assertFalse(second["notified"])
        transcriber.transcribe.assert_called_once()
        self.assertEqual(len(self.notifier.transcripts), 1)
        self.assertEqual(self.notifier.videos, [])

    def test_failed_row_retry_with_new_transcript_pushes_transcript(self):
        transcriber = Mock()
        transcriber.transcribe.return_value = {"transcript": "口播内容", "source": "asr", "error": ""}
        failing = Mock()
        failing.summarize.side_effect = RuntimeError("llm_not_configured")
        self.db.mark_douyin_video_sent("v2", SEC_UID)
        self.db.finish_douyin_analysis("v2", SEC_UID, state="failed", error="llm_not_configured")

        result = self.make_analyzer(transcriber, failing).process_row(self.db.get_douyin_video("v2", SEC_UID))

        self.assertEqual(result["state"], "transcript_only")
        self.assertTrue(result["notified"])
        self.assertEqual(len(self.notifier.transcripts), 1)
        self.assertEqual(self.notifier.videos, [])

    def test_no_transcript_and_no_llm_marks_failed(self):
        transcriber = Mock()
        transcriber.transcribe.return_value = {"transcript": "", "source": "", "error": "funasr_unavailable"}
        summarizer = Mock()
        summarizer.summarize.side_effect = RuntimeError("llm_not_configured")

        result = self.make_analyzer(transcriber, summarizer).process_row(self.row)

        self.assertEqual(result["state"], "failed")
        self.assertTrue(result["notified"])
        self.assertEqual(self.notifier.transcripts, [])
        self.assertEqual(len(self.notifier.videos), 1)
        self.assertEqual(self.notifier.videos[0][0]["aweme_id"], "v2")
        stored = self.db.get_douyin_video("v2", SEC_UID)
        self.assertEqual(stored["delivery_state"], "sent")
        self.assertEqual(stored["analysis_state"], "failed")
        self.assertEqual(stored["analysis_error"], "llm_not_configured")

    def test_summary_notify_failure_is_recorded(self):
        transcriber = Mock()
        transcriber.transcribe.return_value = {"transcript": "", "source": "", "error": ""}
        summarizer = Mock()
        summarizer.summarize.return_value = dict(SUMMARY)
        self.notifier.succeeds = False

        result = self.make_analyzer(transcriber, summarizer).process_row(self.row)

        self.assertEqual(result["state"], "done")
        self.assertEqual(result["error"], "notify_failed")
        self.assertFalse(result["notified"])
        stored = self.db.get_douyin_video("v2", SEC_UID)
        self.assertEqual(stored["analysis_error"], "notify_failed")
        self.assertEqual(stored["delivery_state"], "pending")

        self.notifier.succeeds = True
        retried = self.make_analyzer(transcriber, summarizer).process_row(stored)
        self.assertEqual(retried["state"], "done")
        self.assertTrue(retried["notified"])
        self.assertEqual(len(self.notifier.summaries), 2)
        self.assertEqual(self.db.get_douyin_video("v2", SEC_UID)["delivery_state"], "sent")


class DouyinAnalysisWorkerTest(unittest.TestCase):
    def test_worker_claims_only_pending_rows_once(self):
        db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.addCleanup(db_file.close)
        db = DatabaseManager(db_file.name)
        notifier = RecordingNotifier()
        monitor = DouyinMonitor(db, notifier)
        monitor.add_account(SEC_UID, "测试博主", interval_seconds=60)
        monitor.process_snapshot(SEC_UID, [video("v1")], now=2_100)
        monitor.process_snapshot(SEC_UID, [video("v1"), video("v2")], now=2_200)

        analyzer = Mock()
        analyzer.process_row.return_value = {"state": "done", "transcript": "", "summary": None, "error": ""}
        worker = DouyinAnalysisWorker(db, analyzer)

        first = worker.run_due_once()
        second = worker.run_due_once()

        self.assertEqual(first["state"], "done")
        self.assertIsNone(second)
        analyzer.process_row.assert_called_once()
        self.assertEqual(analyzer.process_row.call_args[0][0]["aweme_id"], "v2")
        self.assertEqual(db.get_douyin_video("v2", SEC_UID)["analysis_state"], "processing")


class DouyinAnalyzeCliTest(unittest.TestCase):
    def test_analyze_cli_outputs_safe_summary_without_transcript_text(self):
        import douyin_monitor

        with tempfile.NamedTemporaryFile(delete=False) as file:
            database_path = file.name
        try:
            db = DatabaseManager(database_path)
            db.add_douyin_account(SEC_UID, "测试博主", f"https://www.douyin.com/user/{SEC_UID}", 60)
            db.record_douyin_video_baseline("v1", SEC_UID, json.dumps(video("v1")))
            analyzer = Mock()
            analyzer.process_row.return_value = {
                "state": "done", "transcript": "口播全文不应打印", "summary": dict(SUMMARY), "error": "",
            }
            fake_monitor = SimpleNamespace(notifier=Mock())
            fake_config = {"douyin_llm_api_key": "sk-secret"}

            output = io.StringIO()
            with patch("douyin_monitor.DatabaseManager", return_value=db), patch(
                "douyin_monitor.ConfigManager", return_value=fake_config,
            ), patch("douyin_monitor.DouyinMonitor", return_value=fake_monitor), patch(
                "douyin_monitor.build_analyzer", return_value=analyzer,
            ), redirect_stdout(output):
                code = douyin_monitor.main(["analyze", "--aweme-id", "v1"])

            self.assertEqual(code, 0)
            printed = output.getvalue()
            self.assertNotIn("sk-secret", printed)
            self.assertNotIn("口播全文不应打印", printed)
            payload = json.loads(printed)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["state"], "done")
            self.assertTrue(payload["has_summary"])
            self.assertEqual(payload["transcript_chars"], len("口播全文不应打印"))
        finally:
            os.unlink(database_path)


if __name__ == "__main__":
    unittest.main()
