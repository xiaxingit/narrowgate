#!/usr/bin/env python3
"""
通知模块 - 负责发送PushPlus推送通知
"""

import time
import requests
import re
import json
import subprocess
import shutil
import hashlib
import html
from urllib.parse import quote, urlencode, urlparse
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, Optional, List
from config_manager import ConfigManager
from database import DatabaseManager


# 常量配置
PUSH_DELAY = 5  # 每次推送前延迟（秒）
MAX_RETRIES = 2  # 最大重试次数
RETRY_DELAY = 15  # 限流后重试延迟（秒）


def _is_public_http_url(value: Optional[str]) -> bool:
    """仅接受可由 Bark 服务拉取的 HTTP(S) 资源地址。"""
    if not isinstance(value, str) or not value:
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


_MONTH_NAMES = {
    name: index for index, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1,
    )
}
_RFC_STYLE_TIME_PATTERN = re.compile(
    r"^[A-Za-z]{3}\s+([A-Za-z]{3})\s+(\d{1,2})\s+(\d{2}):(\d{2}):(\d{2})\s+([+-])(\d{2})(\d{2})\s+(\d{4})$"
)


def _parse_source_datetime(raw: str) -> Optional[datetime]:
    match = _RFC_STYLE_TIME_PATTERN.match(raw)
    if match:
        month_name, day, hour, minute, second, sign, tz_hour, tz_minute, year = match.groups()
        month = _MONTH_NAMES.get(month_name.lower())
        if not month:
            return None
        delta = timedelta(hours=int(tz_hour), minutes=int(tz_minute))
        tzinfo = timezone(delta if sign == "+" else -delta)
        try:
            return datetime(int(year), month, int(day), int(hour), int(minute), int(second), tzinfo=tzinfo)
        except ValueError:
            return None
    normalized = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        pass
    for pattern in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(raw, pattern)
        except ValueError:
            continue
    return None


def _format_source_time(value: Any) -> str:
    """将来源给出的时间戳或时间文本统一格式化为 YYYY-MM-DD HH:MM:SS。"""
    if value is None or isinstance(value, bool):
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    try:
        timestamp = float(raw)
    except (TypeError, ValueError):
        timestamp = 0.0
    if timestamp > 0:
        try:
            if timestamp > 10_000_000_000:
                timestamp /= 1000
            return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")
        except (OSError, OverflowError, ValueError):
            return ""
    parsed = _parse_source_datetime(raw)
    if parsed is None:
        return ""
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone()
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


class PushPlusChannel:
    """PushPlus 通知通道"""

    name = "pushplus"

    def __init__(self, config: ConfigManager, log_func):
        self.config = config
        self._log = log_func
        self.pushplus_token = self.config.get_pushplus_token()
        self.pushplus_url = self.config.get_pushplus_url()
        self.pushplus_channel = self.config.get_pushplus_channel()

    def send(self, title: str, content: str) -> bool:
        if not self.pushplus_token:
            self._log("⚠️  PushPlus Token 未设置，跳过 PushPlus 通道")
            return False

        push_payload = {
            "token": self.pushplus_token,
            "title": title,
            "content": content,
            "template": "txt",
            "channel": self.pushplus_channel
        }

        # 推送前延迟（避免触发限流）
        time.sleep(PUSH_DELAY)

        for attempt in range(MAX_RETRIES):
            try:
                response = requests.post(self.pushplus_url, json=push_payload, timeout=10)
                if response.status_code == 200:
                    result = response.json()
                    if result.get('code') == 200:
                        self._log(f"✅ PushPlus 推送成功！流水号: {result.get('data')}")
                        return True
                    if result.get('code') == 999:
                        if attempt < MAX_RETRIES - 1:
                            self._log(f"⏳ PushPlus 触发限流，等待 {RETRY_DELAY} 秒后重试 ({attempt + 1}/{MAX_RETRIES})...")
                            time.sleep(RETRY_DELAY)
                            continue
                        self._log(f"❌ PushPlus 推送失败: {result.get('msg')}（已达最大重试次数）")
                        return False
                    self._log(f"❌ PushPlus 推送失败: {result.get('msg')}")
                    return False

                self._log(f"❌ PushPlus 推送请求失败: {response.status_code}")
                return False
            except Exception as e:
                self._log(f"❌ PushPlus 推送异常: {e}")
                if attempt < MAX_RETRIES - 1:
                    self._log(f"⏳ 等待 {RETRY_DELAY} 秒后重试 PushPlus...")
                    time.sleep(RETRY_DELAY)
                    continue
                return False

        return False


class BarkChannel:
    """Bark iOS 推送通道。"""

    name = "bark"

    def __init__(self, config: ConfigManager, log_func):
        self.config = config
        self._log = log_func

    def _send_via_get_fallback(
        self,
        server_url: str,
        device_key: str,
        title: str,
        content: str,
    ) -> bool:
        """POST 连接被中断时，用 Bark 兼容 GET 协议重试一次。"""
        url = "/".join((
            server_url.rstrip("/"),
            quote(device_key, safe=""),
            quote(title, safe=""),
            quote(content, safe=""),
        ))
        params = {"group": self.config.get_bark_group()}
        ttl = self.config.get_bark_ttl()
        if ttl:
            params["ttl"] = str(ttl)
        url = f"{url}?{urlencode(params)}"
        try:
            result = subprocess.run(
                ["curl", "-sS", "--connect-timeout", "10", "--max-time", "20", "-X", "GET", url],
                capture_output=True,
                text=True,
                timeout=25,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            self._log(f"❌ Bark GET 兜底推送异常: {error}")
            return False
        if result.returncode != 0:
            self._log(f"❌ Bark GET 兜底推送失败: curl exit {result.returncode}")
            return False
        try:
            payload = json.loads(result.stdout)
        except ValueError:
            self._log("❌ Bark GET 兜底推送返回非 JSON 数据")
            return False
        if payload.get("code") == 200:
            self._log("✅ Bark GET 兜底推送成功")
            return True
        self._log(f"❌ Bark GET 兜底推送失败: {payload.get('message') or payload.get('msg') or '未知错误'}")
        return False

    def send(
        self,
        title: str,
        content: str,
        image_url: Optional[str] = None,
        url: Optional[str] = None,
    ) -> bool:
        device_key = self.config.get_bark_device_key().strip()
        if not device_key:
            self._log("⚠️  Bark 设备密钥未设置，跳过 Bark 通道")
            return False

        server_url = self.config.get_bark_server_url()
        if not server_url.startswith(("https://", "http://")):
            self._log("❌ Bark 服务地址无效")
            return False

        payload = {
            "device_key": device_key,
            "title": title,
            "body": content,
            "group": self.config.get_bark_group(),
        }
        ttl = self.config.get_bark_ttl()
        if ttl:
            payload["ttl"] = ttl
        if _is_public_http_url(image_url):
            payload["image"] = image_url

        try:
            response = requests.post(f"{server_url}/push", json=payload, timeout=10)
            if response.status_code != 200:
                self._log(f"❌ Bark 推送请求失败: {response.status_code}")
                return False

            result = response.json()
            if result.get("code") == 200:
                self._log("✅ Bark 推送成功")
                return True

            self._log(f"❌ Bark 推送失败: {result.get('message') or result.get('msg') or '未知错误'}")
            return False
        except requests.RequestException as error:
            self._log(f"❌ Bark 推送异常: {error}")
            return self._send_via_get_fallback(server_url, device_key, title, content)
        except ValueError as error:
            self._log(f"❌ Bark 推送异常: {error}")
            return False


class MacOSChannel:
    """macOS 本地通知通道"""

    name = "macos"

    def __init__(self, config: ConfigManager, log_func):
        self.config = config
        self._log = log_func
        self.alert_mode = self.config.get_macos_alert_mode()
        self.sound = self.config.get_macos_sound()
        self.terminal_notifier = shutil.which("terminal-notifier") or "/usr/local/bin/terminal-notifier"
        self.notification_dir = Path(__file__).resolve().parent / "logs" / "notifications"
        self.notifier_app_path = Path(__file__).resolve().parent / "tools" / "THS Monitor Notifier.app"
        self.app_icon_path = self._resolve_app_icon_path()
        self.sender_bundle_id = "com.user.ths-monitor-notifier.v2"
        self.use_bundled_notifier = self.config.get("macos_use_bundled_notifier", "false").lower() == "true"
        self._last_cleanup_ts = 0

    def _resolve_app_icon_path(self) -> Optional[str]:
        path = Path(__file__).resolve().parent / "assets" / "ths-monitor-icon.png"
        if path.exists():
            return path.as_uri()
        return None

    def _bundled_notifier_available(self) -> bool:
        executable = self.notifier_app_path / "Contents" / "MacOS" / "ths-monitor-notifier"
        return self.notifier_app_path.exists() and executable.exists()

    def _escape_applescript(self, value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    def _build_summary(self, content: str) -> str:
        content = " ".join((content or "").split())
        if len(content) <= 180:
            return content
        return f"{content[:170]}...\n点击通知查看全文"

    def _cleanup_old_full_content(self, now: float = None) -> int:
        now = time.time() if now is None else now
        if now - self._last_cleanup_ts < 24 * 60 * 60:
            return 0

        self._last_cleanup_ts = now
        retention_days = self.config.get_notification_retention_days()
        cutoff = now - retention_days * 24 * 60 * 60
        removed = 0
        for path in self.notification_dir.glob("*"):
            if path.suffix not in (".html", ".txt"):
                continue
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError as e:
                self._log(f"⚠️  清理本地通知详情失败: {path.name}: {e}")
        if removed:
            self._log(f"🧹 已清理 {removed} 个过期本地通知详情文件")
        return removed

    def _write_full_content(self, title: str, content: str, html_content: Optional[str] = None) -> Path:
        self.notification_dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_old_full_content()
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        digest = hashlib.sha1(f"{title}\n{content}".encode("utf-8")).hexdigest()[:8]
        safe_title = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", title).strip("_")[:40] or "notification"
        path = self.notification_dir / f"{timestamp}-{safe_title}-{digest}.html"
        if html_content is not None:
            path.write_text(html_content, encoding="utf-8")
            return path

        escaped_title = html.escape(title)
        paragraphs = [
            f"<p>{html.escape(block).replace(chr(10), '<br>')}</p>"
            for block in content.strip().split("\n\n")
            if block.strip()
        ]
        body = "\n".join(paragraphs) or "<p></p>"
        page = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escaped_title}</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f6f7f9;
      --paper: #ffffff;
      --text: #1f2328;
      --muted: #69707a;
      --border: #d8dee4;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #111418;
        --paper: #1b1f24;
        --text: #f0f3f6;
        --muted: #aab2bd;
        --border: #30363d;
      }}
    }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
      font-size: 20px;
      line-height: 1.75;
    }}
    main {{
      max-width: 860px;
      margin: 0 auto;
      padding: 40px 22px 64px;
    }}
    article {{
      background: var(--paper);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 34px 38px;
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.08);
    }}
    h1 {{
      margin: 0 0 8px;
      font-size: 30px;
      line-height: 1.28;
      letter-spacing: 0;
    }}
    .meta {{
      color: var(--muted);
      font-size: 15px;
      margin-bottom: 28px;
    }}
    p {{
      margin: 0 0 20px;
      white-space: normal;
      word-break: break-word;
    }}
    a {{
      color: #0a66c2;
    }}
  </style>
</head>
<body>
  <main>
    <article>
      <h1>{escaped_title}</h1>
      <div class="meta">OpenWatch · {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</div>
      {body}
    </article>
  </main>
</body>
</html>
"""
        path.write_text(page, encoding="utf-8")
        return path

    def _send_with_bundled_notifier(self, title: str, content: str, full_content_path: Path) -> bool:
        if not self._bundled_notifier_available():
            return False

        command = [
            "/usr/bin/open",
            "-g",
            "-n",
            str(self.notifier_app_path),
            "--args",
            "--notify",
            "--title", title,
            "--subtitle", "OpenWatch",
            "--message", self._build_summary(content),
            "--sound", self.sound,
            "--open", str(full_content_path),
        ]
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=10)
        return True

    def send(self, title: str, content: str, html_content: Optional[str] = None) -> bool:
        try:
            if self.alert_mode == "dialog":
                title = self._escape_applescript(title)
                body = self._escape_applescript(content[:800])
                script = f'tell application "System Events" to display dialog "{body}" with title "{title}" buttons {{"知道了"}} default button "知道了" giving up after 8'
                command = ["osascript", "-e", script]
                timeout = 12
            else:
                if shutil.which(self.terminal_notifier) or self.terminal_notifier == "/usr/local/bin/terminal-notifier":
                    full_content_path = self._write_full_content(title, content, html_content)
                    if self.use_bundled_notifier and self._send_with_bundled_notifier(title, content, full_content_path):
                        self._log("✅ macOS 本地通知成功")
                        return True

                    command = self._build_terminal_notifier_command(title, content, full_content_path)
                else:
                    title = self._escape_applescript(title)
                    body = self._escape_applescript(content[:800])
                    script = f'display notification "{body}" with title "{title}" sound name "{self._escape_applescript(self.sound)}"'
                    command = ["osascript", "-e", script]
                timeout = 10

            subprocess.run(command, check=True, capture_output=True, text=True, timeout=timeout)
            self._log("✅ macOS 本地通知成功")
            return True
        except Exception as e:
            self._log(f"❌ macOS 本地通知失败: {e}")
            return False

    def _build_terminal_notifier_command(self, title: str, content: str, full_content_path: Path) -> List[str]:
        return [
            self.terminal_notifier,
            "-title", title,
            "-subtitle", "OpenWatch",
            "-message", self._build_summary(content),
            "-sound", self.sound,
            "-open", full_content_path.as_uri(),
            "-ignoreDnD",
        ]


class NotificationSender:
    """通知发送器 - 负责格式化内容并分发到启用通道"""

    def __init__(self, config_manager: ConfigManager = None, db_manager: DatabaseManager = None):
        """
        初始化通知发送器

        Args:
            config_manager: 配置管理器实例
            db_manager: 数据库管理器实例
        """
        self.config = config_manager or ConfigManager(db_manager)
        self.db = db_manager or (self.config.db if self.config else DatabaseManager())

        self.channels = self._build_channels()

    def _build_channels(self):
        channel_names = [
            name.strip().lower()
            for name in self.config.get_notification_channels().split(',')
            if name.strip()
        ]
        channels = []

        for name in channel_names:
            if name == "pushplus":
                channels.append(PushPlusChannel(self.config, self._log))
            elif name == "macos":
                channels.append(MacOSChannel(self.config, self._log))
            elif name == "bark":
                channels.append(BarkChannel(self.config, self._log))
            else:
                self._log(f"⚠️  未知通知通道: {name}")

        return channels

    def _log(self, message: str) -> None:
        """记录日志信息

        Args:
            message: 日志消息
        """
        timestamp = datetime.now().strftime('[%Y-%m-%d %H:%M:%S]')
        log_message = f"{timestamp} {message}"
        print(log_message)

        try:
            log_file = self.config.get_log_path()
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write(log_message + '\n')
        except Exception:
            pass

    def _format_content_with_stocks(self, content: str) -> str:
        """格式化内容，处理股票标签并转换为纯文本格式

        Args:
            content: 原始内容

        Returns:
            格式化后的内容
        """
        if not content:
            return ""

        content = html.unescape(content)

        # 替换股票标签为纯文本格式
        def replace_stock_tag(match):
            stock_name = match.group(1)
            stock_code = match.group(2)
            return f" {stock_name}({stock_code}) "

        # 匹配 <hx_stock>stockName:xxx,stockCode:xxx,market:xxx</hx_stock>
        content_processed = re.sub(
            r'<hx_stock>stockName:([^,]+),stockCode:([^,]+),market:[^<]+</hx_stock>',
            replace_stock_tag,
            content
        )

        # 清理所有HTML标签，保留换行
        content_clean = re.sub(r'<br\s*/?>', '\n', content_processed, flags=re.I)
        content_clean = re.sub(r'</p\s*>', '\n', content_clean, flags=re.I)
        content_clean = re.sub(r'<p\b[^>]*>', '', content_clean, flags=re.I)
        content_clean = re.sub(r'<hr\s*/?>', '\n', content_clean, flags=re.I)
        content_clean = re.sub(r'<[^>]+>', '', content_clean)

        # 清理多余的空白行
        lines = [line.strip() for line in content_clean.split('\n')]
        content_final = '\n'.join(line for line in lines if line)

        return content_final

    def _extract_post_content(self, post: Dict[str, Any]) -> Optional[str]:
        """提取通知正文，优先使用详情页完整正文。"""
        detail = post.get('_detail', {})
        if isinstance(detail, dict) and detail.get('content'):
            return detail.get('content')

        abstract = post.get('abstract')
        if isinstance(abstract, dict) and abstract.get('content'):
            return abstract.get('content')

        title = post.get('title')
        if isinstance(title, dict) and title.get('content'):
            return title.get('content')

        return None

    def _extract_image_urls(self, post: Dict[str, Any]) -> List[str]:
        """从列表接口和详情接口中提取图片 URL，保持原顺序去重。"""
        urls = []

        for url in post.get('image', {}).get('urls', []) or []:
            if isinstance(url, str) and url:
                urls.append(url)

        detail = post.get('_detail', {})
        detail_images = detail.get('ext', {}).get('att_share', {}).get('display_info', {}).get('images', []) or []
        for image in detail_images:
            if isinstance(image, dict):
                url = image.get('url')
            else:
                url = image
            if isinstance(url, str) and url:
                urls.append(url)

        deduped = []
        seen = set()
        for url in urls:
            if url not in seen:
                deduped.append(url)
                seen.add(url)
        return deduped

    def _highlight_stock_text(self, escaped_text: str) -> str:
        def replace_stock(match):
            return f'<span class="stock">{match.group(1)}({match.group(2)})</span>'

        return re.sub(
            r'([\u4e00-\u9fffA-Za-z0-9·]{1,30})\((\d{6})\)',
            replace_stock,
            escaped_text
        )

    def _build_macos_html_content(self, post: Dict[str, Any], title: str, push_content: str) -> str:
        """构建 macOS 通知点开后的 HTML 详情页。

        PushPlus 仍使用 _build_push_content 的纯文本结果；这个 HTML 只给 macOS 本地通知使用。
        """
        escaped_title = html.escape(title)
        post_time = ""
        ctime = post.get('info', {}).get('ctime')
        if ctime:
            try:
                post_time = datetime.fromtimestamp(ctime / 1000).strftime('%Y-%m-%d %H:%M:%S')
            except Exception:
                post_time = str(ctime)

        is_video = 'video' in post and post['video']
        content = self._extract_post_content(post)

        content_formatted = self._format_content_with_stocks(content or "")
        if not content_formatted.strip():
            content_formatted = push_content or ""

        paragraphs = []
        for block in content_formatted.strip().split("\n\n"):
            block = block.strip()
            if not block:
                continue
            escaped_block = html.escape(block).replace("\n", "<br>")
            paragraphs.append(f"<p>{self._highlight_stock_text(escaped_block)}</p>")
        body = "\n        ".join(paragraphs) or "<p></p>"

        post_url = post.get('info', {}).get('pc_jump_url') or post.get('info', {}).get('jump_url')
        source_link = ""
        if post_url:
            escaped_url = html.escape(post_url, quote=True)
            source_link = f'<a class="source-link" href="{escaped_url}" target="_blank" rel="noopener noreferrer">查看原文</a>'

        images = self._extract_image_urls(post)
        image_gallery = ""
        if images:
            image_tags = "\n          ".join(
                f'<img src="{html.escape(url, quote=True)}" alt="帖子图片" loading="lazy">'
                for url in images
            )
            image_gallery = f"""
        <section class="gallery">
          {image_tags}
        </section>"""

        meta_parts = ["OpenWatch"]
        if post_time:
            meta_parts.append(post_time)
        meta = " · ".join(meta_parts)

        return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escaped_title}</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f6f7f9;
      --paper: #ffffff;
      --text: #1f2328;
      --muted: #69707a;
      --border: #d8dee4;
      --stock: #e5484d;
      --link: #0a66c2;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #111418;
        --paper: #1b1f24;
        --text: #f0f3f6;
        --muted: #aab2bd;
        --border: #30363d;
        --stock: #ff6b66;
        --link: #72b7ff;
      }}
    }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
      font-size: 21px;
      line-height: 1.75;
    }}
    main {{
      max-width: 920px;
      margin: 0 auto;
      padding: 40px 22px 64px;
    }}
    article {{
      background: var(--paper);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 34px 38px;
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.08);
    }}
    h1 {{
      margin: 0 0 8px;
      font-size: 32px;
      line-height: 1.28;
      letter-spacing: 0;
    }}
    .meta {{
      color: var(--muted);
      font-size: 16px;
      margin-bottom: 30px;
    }}
    p {{
      margin: 0 0 22px;
      white-space: normal;
      word-break: break-word;
    }}
    .stock {{
      color: var(--stock);
      font-weight: 700;
    }}
    .source-link {{
      display: inline-flex;
      align-items: center;
      min-height: 42px;
      padding: 0 18px;
      margin: 8px 0 26px;
      border-radius: 8px;
      background: var(--link);
      color: #fff;
      font-size: 18px;
      font-weight: 700;
      text-decoration: none;
    }}
    .gallery {{
      display: grid;
      gap: 16px;
      margin-top: 8px;
    }}
    .gallery img {{
      display: block;
      max-width: 100%;
      height: auto;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--bg);
    }}
  </style>
</head>
<body>
  <main>
    <article>
      <h1>{escaped_title}</h1>
      <div class="meta">{html.escape(meta)}</div>
      {body}
      {source_link}
      {image_gallery}
    </article>
  </main>
</body>
</html>
"""

    def _build_push_content(self, post: Dict[str, Any], user_name: str) -> Optional[str]:
        """构建通知内容

        Args:
            post: 帖子数据
            user_name: 用户名称

        Returns:
            格式化后的通知内容，如果无法构建则返回None
        """
        # 检查帖子数据结构
        if 'abstract' not in post:
            self._log("⚠️  帖子没有abstract，跳过推送")
            return None

        # 检查是否为视频帖子
        is_video = 'video' in post and post['video']
        is_empty_abstract = isinstance(post.get('abstract'), list) and len(post.get('abstract', [])) == 0

        # 如果不是视频且没有内容，跳过
        if not is_video and not is_empty_abstract:
            if 'content' not in post['abstract']:
                self._log("⚠️  帖子没有内容，跳过推送")
                return None

        push_content = ""

        # 添加发布时间
        post_time = _format_source_time(post.get('info', {}).get('ctime'))
        if post_time:
            push_content += f"发布时间：{post_time}\n"

        # 处理视频帖子
        if is_video:
            push_content += "🎥 [包含视频]\n\n"

            # 尝试从client_url提取视频文件链接
            video_info = post['video']
            if 'client_url' in video_info:
                client_url = video_info['client_url']
                # client_url格式: ...^vUrl=https://...^...
                if 'vUrl=' in client_url:
                    vurl_match = re.search(r'vUrl=([^^]+)', client_url)
                    if vurl_match:
                        video_url = vurl_match.group(1)
                        push_content += f"📹 视频文件: {video_url}\n\n"

            # 添加视频时长
            if 'duration' in video_info:
                duration_ms = video_info['duration']
                duration_sec = duration_ms // 1000
                minutes = duration_sec // 60
                seconds = duration_sec % 60
                push_content += f"⏱️ 时长: {minutes}:{seconds:02d}\n\n"

        # 处理帖子文字内容（视频帖子也可能有文字）
        content = self._extract_post_content(post)

        if content:
            # 格式化内容，处理股票标签
            content_formatted = self._format_content_with_stocks(content)
            if content_formatted.strip():  # 只有在有内容时才添加
                if is_video:
                    push_content += "─────\n\n"  # 视频和文字之间加分隔线
                push_content += content_formatted

        # 检查是否有图片：先从详情接口的 ext.att_share.display_info.images 判断，再 fallback 到列表接口的 image.urls
        detail = post.get('_detail', {})
        detail_images = detail.get('ext', {}).get('att_share', {}).get('display_info', {}).get('images', [])
        list_images = post.get('image', {}).get('urls', [])
        has_image = bool(detail_images) or bool(list_images)

        # 添加原文链接（只有链接非空时才添加）
        post_url = post['info'].get('pc_jump_url') or post['info'].get('jump_url')
        if post_url:
            push_content += f"\n\n原文: {post_url}"

        # 图片提示独立于原文链接
        if has_image:
            push_content += f"\n\n[存在图片]"

        return push_content

    def send(self, post: Dict[str, Any], user_name: str, is_test: bool = False, is_catchup: bool = False) -> bool:
        """发送推送通知

        Args:
            post: 帖子数据
            user_name: 用户名称
            is_test: 是否为测试模式
            is_catchup: 是否为补发模式（超过10分钟的帖子标题加【补发】）

        Returns:
            发送成功返回True，否则返回False
        """
        # 构建推送内容
        push_content = self._build_push_content(post, user_name)
        if push_content is None:
            return False

        # 如果是测试模式，添加时间戳避免"重复内容"限制
        if is_test:
            push_content += f"\n\n🧪 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"

        # 判断是否需要加【补发】标签：补发模式且帖子发布时间超过10分钟
        title = user_name
        if is_catchup:
            ctime = post.get('info', {}).get('ctime', 0)
            if ctime:
                post_time_sec = ctime / 1000 if ctime > 1e10 else ctime
                age_minutes = (datetime.now().timestamp() - post_time_sec) / 60
                if age_minutes > 10:
                    title = f"{user_name}【补发】"

        if not self.channels:
            self._log("❌ 没有启用任何通知通道")
            return False

        macos_html_content = self._build_macos_html_content(post, title, push_content)
        bark_image_url = next(
            (image_url for image_url in self._extract_image_urls(post) if _is_public_http_url(image_url)),
            None,
        )
        results = []
        for channel in self.channels:
            if getattr(channel, "name", "") == "macos":
                results.append(channel.send(title, push_content, html_content=macos_html_content))
            elif getattr(channel, "name", "") == "bark":
                results.append(channel.send(title, push_content, image_url=bark_image_url))
            else:
                results.append(channel.send(title, push_content))

        return any(results)

    def send_bark(self, post: Dict[str, Any], user_name: str, is_test: bool = False) -> bool:
        """向 Bark 投递公众号文章标题及来源发布时间。"""
        bark_channel = next((channel for channel in self.channels if getattr(channel, "name", "") == "bark"), None)
        if bark_channel is None:
            self._log("❌ Bark 通道未启用")
            return False
        article_title = str(post.get("title", {}).get("content") or "").strip()
        if not article_title:
            self._log("⚠️  公众号文章没有标题，跳过 Bark 推送")
            return False
        post_time = _format_source_time(post.get("info", {}).get("ctime"))
        content = article_title if not post_time else f"{article_title}\n发布时间：{post_time}"
        return bark_channel.send(user_name, content)

    def _send_source_specific(self, title: str, content: str, image_url: Optional[str] = None, url: Optional[str] = None) -> bool:
        """投递不应套用同花顺正文格式的来源专属通知。"""
        if not self.channels:
            self._log("❌ 没有启用任何通知通道")
            return False
        results = []
        for channel in self.channels:
            if getattr(channel, "name", "") == "bark":
                kwargs = {"image_url": image_url}
                if url:
                    kwargs["url"] = url
                results.append(channel.send(title, content, **kwargs))
            else:
                results.append(channel.send(title, content))
        return any(results)

    @staticmethod
    def _xhs_note_url(note_id: Any) -> str:
        return f"https://www.xiaohongshu.com/explore/{note_id}"

    def send_xhs_note(self, note: Dict[str, Any], account_name: str) -> bool:
        """发送小红书新笔记，保留其标题、正文、封面与规范链接。"""
        note_id = str(note.get("note_id") or "").strip()
        if not note_id:
            return False
        title = str(note.get("title") or "").strip()
        desc = str(note.get("desc") or "").strip()
        post_time = _format_source_time(note.get("published_at"))
        content = "\n".join(part for part in (title, f"发布时间：{post_time}" if post_time else "", desc) if part).strip()
        if not content:
            return False
        source_url = self._xhs_note_url(note_id)
        return self._send_source_specific(
            account_name,
            f"{content}\n\n原文: {source_url}",
            image_url=str(note.get("cover_url") or "").strip() or None,
        )

    def send_xhs_author_comment(self, comment: Dict[str, Any], account_name: str) -> bool:
        """发送目标博主在自己笔记下发布的一级评论。"""
        note_id = str(comment.get("note_id") or "").strip()
        content = str(comment.get("content") or "").strip()
        if not note_id or not content:
            return False
        note_title = str(comment.get("note_title") or "").strip()
        comment_time = _format_source_time(comment.get("created_at"))
        body_parts = [content]
        if comment_time:
            body_parts.append(f"评论时间：{comment_time}")
        if note_title:
            body_parts.append(f"笔记：{note_title}")
        body = "\n\n".join(body_parts)
        source_url = self._xhs_note_url(note_id)
        return self._send_source_specific(
            f"{account_name}｜笔记评论",
            f"{body}\n\n原文: {source_url}",
        )

    def send_xhs_login_required(self, account_name: str) -> bool:
        """Prompt for the local dedicated Chrome login without attaching a default URL."""
        return self._send_source_specific(
            f"{account_name}｜登录提醒",
            "小红书登录状态不可用。请在 OpenWatch 专用 Chrome 中登录，并保持目标主页标签页打开。",
        )

    def send_weibo_post(self, post: Dict[str, Any], account_name: str) -> bool:
        """发送微博正文，链接仅写入内容而不设置 Bark 默认跳转。"""
        post_id = str(post.get("post_id") or "").strip()
        text = str(post.get("text") or "").strip()
        if not post_id or not text:
            return False
        published_at = _format_source_time(post.get("created_at"))
        source_url = str(post.get("url") or "").strip()
        content = "\n".join(part for part in (
            f"发布时间：{published_at}" if published_at else "",
            text,
        ) if part)
        if source_url:
            content = f"{content}\n\n原文: {source_url}"
        images = post.get("images") or []
        image_url = str(images[0]).strip() if isinstance(images, list) and images else None
        return self._send_source_specific(account_name, content, image_url=image_url)

    def send_douyin_video(self, video: Dict[str, Any], account_name: str) -> bool:
        """发送抖音新视频文案与规范原文链接，链接只写入正文。"""
        aweme_id = str(video.get("aweme_id") or "").strip()
        if not aweme_id:
            return False
        desc = str(video.get("desc") or "").strip()
        post_time = _format_source_time(video.get("create_time"))
        content = "\n".join(part for part in (
            f"发布时间：{post_time}" if post_time else "",
            desc or "新视频已发布",
        ) if part)
        source_url = self._douyin_video_url(aweme_id)
        return self._send_source_specific(
            account_name,
            f"{content}\n\n原文: {source_url}",
            image_url=str(video.get("cover_url") or "").strip() or None,
        )

    def send_douyin_summary(self, video: Dict[str, Any], account_name: str, summary: Dict[str, Any]) -> bool:
        """发送 AI 提炼的视频观点，原文链接只写入正文。"""
        aweme_id = str(video.get("aweme_id") or "").strip()
        if not aweme_id or not isinstance(summary, dict):
            return False
        lines = []
        if summary.get("one_line"):
            lines.append(f"结论：{summary['one_line']}")
        lines.append(f"方向：{summary.get('stance') or '不明确'}")
        points = [str(point).strip() for point in summary.get("key_points") or [] if str(point).strip()]
        if points:
            lines.append("核心观点：\n" + "\n".join(f"{index}. {point}" for index, point in enumerate(points, 1)))
        if summary.get("sectors"):
            lines.append("板块：" + "、".join(str(item) for item in summary["sectors"]))
        if summary.get("tickers"):
            lines.append("标的：" + "、".join(str(item) for item in summary["tickers"]))
        if summary.get("quotes"):
            lines.append("原话：\n" + "\n".join(f"「{item}」" for item in summary["quotes"]))
        if summary.get("risks"):
            lines.append("风险/保留：" + "；".join(str(item) for item in summary["risks"]))
        body = "\n\n".join(lines).strip()
        if not body:
            return False
        if len(body) > DOUYIN_BARK_BODY_LIMIT:
            body = f"{body[:DOUYIN_BARK_BODY_LIMIT].rstrip()}\n\n（内容过长，已截断）"
        post_time = _format_source_time(video.get("create_time"))
        header = f"发布时间：{post_time}" if post_time else ""
        desc = str(video.get("desc") or "").strip()
        caption = f"视频：{desc[:200]}" if desc else ""
        content = "\n\n".join(part for part in (header, body, caption, f"原文: {self._douyin_video_url(aweme_id)}") if part)
        return self._send_source_specific(f"{account_name}｜视频观点", content)

    def send_douyin_transcript(self, video: Dict[str, Any], account_name: str, transcript: str) -> bool:
        """AI 观点暂不可用时，先发送本地转写的口播文字稿。"""
        aweme_id = str(video.get("aweme_id") or "").strip()
        text = str(transcript or "").strip()
        if not aweme_id or not text:
            return False
        if len(text) > DOUYIN_BARK_BODY_LIMIT:
            text = f"{text[:DOUYIN_BARK_BODY_LIMIT].rstrip()}\n\n（逐字稿过长，已截断）"
        post_time = _format_source_time(video.get("create_time"))
        header = f"发布时间：{post_time}" if post_time else ""
        body = "\n".join(part for part in (header, text) if part)
        return self._send_source_specific(
            f"{account_name}｜视频文字稿",
            f"{body}\n\n原文: {self._douyin_video_url(aweme_id)}",
        )

    def send_douyin_login_required(self, account_name: str) -> bool:
        """Prompt for the local Chrome Douyin login without attaching a default URL."""
        return self._send_source_specific(
            f"{account_name}｜登录提醒",
            "抖音登录状态不可用。请在 OpenWatch 专用 Chrome 中登录抖音，并保持目标主页可以正常打开。",
        )

    @staticmethod
    def _douyin_video_url(aweme_id: Any) -> str:
        return f"https://www.douyin.com/video/{aweme_id}"

    def send_taoguba_post(self, post: Dict[str, Any], account_name: str) -> bool:
        """发送淘股吧新主帖，原文链接只作为正文文本。"""
        title = str(post.get("title") or "").strip()
        body = str(post.get("body") or "").strip()
        if not title and not body:
            return False
        if len(body) > TAOGUBA_BARK_BODY_LIMIT:
            body = f"{body[:TAOGUBA_BARK_BODY_LIMIT].rstrip()}\n\n（正文过长，已截断）"
        published_at = _format_source_time(post.get("published_at"))
        content = "\n".join(part for part in (
            f"发布时间：{published_at}" if published_at else "",
            title,
            body,
        ) if part)
        source_url = str(post.get("url") or "").strip()
        if source_url:
            content = f"{content}\n\n原文: {source_url}"
        return self._send_source_specific(account_name, content)

    def send_taoguba_author_comment(self, comment: Dict[str, Any], account_name: str) -> bool:
        """发送淘股吧博主在自己的主帖下直接发布的跟帖。"""
        required = ("post_title", "content")
        if not all(str(comment.get(key) or "").strip() for key in required):
            return False
        published_at = _format_source_time(comment.get("comment_at"))
        content = "\n".join(part for part in (
            f"原帖：{str(comment['post_title']).strip()}",
            f"跟帖内容：{str(comment['content']).strip()}",
            f"发布时间：{published_at}" if published_at else "",
        ) if part)
        source_url = str(comment.get("post_url") or "").strip()
        if source_url:
            content = f"{content}\n\n原文: {source_url}"
        return self._send_source_specific(f"{account_name}｜发布跟帖", content)

    def send_batch(self, posts: List[Dict[str, Any]], user_name: str, is_test: bool = False) -> List[bool]:
        """批量发送推送通知

        Args:
            posts: 帖子数据列表
            user_name: 用户名称
            is_test: 是否为测试模式

        Returns:
            发送结果列表，True表示成功，False表示失败
        """
        results = []
        for post in posts:
            result = self.send(post, user_name, is_test)
            results.append(result)
        return results


# 便捷函数
def send_notification(post: Dict[str, Any], user_name: str, is_test: bool = False) -> bool:
    """发送推送通知的便捷函数

    Args:
        post: 帖子数据
        user_name: 用户名称
        is_test: 是否为测试模式

    Returns:
        发送成功返回True，否则返回False
    """
    sender = NotificationSender()
    return sender.send(post, user_name, is_test)


if __name__ == "__main__":
    # 测试代码
    test_post = {
        "info": {
            "id": "test123",
            "ctime": int(datetime.now().timestamp() * 1000),
            "jump_url": "https://example.com/test"
        },
        "abstract": {
            "content": "测试内容<hx_stock>stockName:平安银行,stockCode:000001,market:1</hx_stock>关注"
        },
        "image": {
            "urls": ["https://example.com/image.jpg"]
        }
    }

    sender = NotificationSender()
    result = sender.send(test_post, "测试用户", is_test=True)
    print(f"测试结果: {'成功' if result else '失败'}")
TAOGUBA_BARK_BODY_LIMIT = 1000
DOUYIN_BARK_BODY_LIMIT = 1200

