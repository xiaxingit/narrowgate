#!/usr/bin/env python3
"""
Monitor核心模块 - 负责监控用户帖子并发送通知
"""

import re
import html
import sys
import time
import requests
import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional, List
from database import DatabaseManager
from config_manager import ConfigManager
from cookie_manager import CookieManager
from notification import NotificationSender


BASE_DIR = Path(__file__).resolve().parent


class Monitor:
    """监控器类 - 负责监控用户帖子并发送通知"""

    # 最大补发页数限制
    MAX_CATCHUP_PAGES = 10

    def __init__(self, db_manager: DatabaseManager = None, config_manager: ConfigManager = None):
        """
        初始化监控器

        Args:
            db_manager: 数据库管理器实例
            config_manager: 配置管理器实例
        """
        self.db = db_manager or DatabaseManager()
        self.config = config_manager or ConfigManager(self.db)

        # 初始化Cookie管理器
        self.cookie_manager = CookieManager(self.config)
        self.cookies = self.cookie_manager.get_cookies()

        # 初始化通知发送器
        self.notifier = NotificationSender(self.config, self.db)

        # Cookie过期标志
        self.cookie_expired = False
        self.rate_limited = False

        # API配置
        self.api_base = "https://t.10jqka.com.cn/user_center/open/api"
        self.headers = self._build_headers()
        self._last_checked_by_user = {}

    def _is_nginx_forbidden(self, response) -> bool:
        """判断是否为同花顺边缘层风控/限流 403。"""
        if response.status_code != 403:
            return False
        text = getattr(response, "text", "") or ""
        return "nginx forbidden" in text.lower()

    def _is_catchup_enabled(self) -> bool:
        """判断是否允许发送历史遗漏内容；默认关闭，避免意外补发。"""
        value = self.config.get("catchup_enabled", "false")
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def _handle_auth_or_limit_response(self, response, context: str) -> bool:
        """处理 401/403 响应，返回 True 表示调用方应停止处理。"""
        if response.status_code == 401:
            self.cookie_expired = True
            self.log_print(f"⚠️  Cookie过期（{context} HTTP 401）")
            return True

        if self._is_nginx_forbidden(response):
            self.rate_limited = True
            self.log_print(f"⚠️  同花顺接口限流/风控（{context} HTTP 403 Nginx forbidden）")
            return True

        if response.status_code == 403:
            self.cookie_expired = True
            self.log_print(f"⚠️  Cookie过期（{context} HTTP 403）")
            return True

        return False

    def _get_contents_via_chrome(self, user_code: str, page: int = None, page_size: int = None) -> Optional[List[Dict[str, Any]]]:
        """在 Chrome 同源页面上下文中请求帖子列表，用于 requests 被 403 风控时兜底。"""
        payload = {"user_code": user_code}
        if page is not None:
            payload["page"] = page
        if page_size is not None:
            payload["page_size"] = page_size

        user_page_url = f"https://t.10jqka.com.cn/lgt/user_page/?user_code={user_code}"
        js = f"""(()=>{{
try {{
  var xhr = new XMLHttpRequest();
  xhr.open('POST', 'https://t.10jqka.com.cn/user_center/open/api/content/v2/get_by_uid', false);
  xhr.setRequestHeader('Content-Type', 'application/json');
  xhr.send(JSON.stringify({json.dumps(payload, ensure_ascii=False)}));
  return JSON.stringify({{status: xhr.status, text: xhr.responseText}});
}} catch (e) {{
  return JSON.stringify({{error: String(e)}});
}}
}})()"""

        script = f"""
tell application "Google Chrome"
    if (count of windows) = 0 then make new window
    set fetchTab to make new tab at end of tabs of front window with properties {{URL:{json.dumps(user_page_url)}}}
    delay 4
    tell fetchTab
        set jsResult to execute javascript {json.dumps(js)}
    end tell
    try
        close fetchTab
    end try
    return jsResult
end tell
"""

        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=20
            )
            if result.returncode != 0:
                self.log_print(f"❌ Chrome 兜底请求失败: {result.stderr.strip()}")
                return None

            envelope = json.loads(result.stdout.strip() or "{}")
            if envelope.get("error"):
                self.log_print(f"❌ Chrome 兜底请求异常: {envelope.get('error')}")
                return None
            if envelope.get("status") != 200:
                self.log_print(f"❌ Chrome 兜底请求状态码: {envelope.get('status')}")
                return None

            data = json.loads(envelope.get("text") or "{}")
            if data.get('status_code') != 0:
                self.log_print(f"❌ Chrome 兜底 API 返回错误: {data.get('status_msg', 'Unknown error')}")
                return None

            return data.get('data', {}).get('contents', [])
        except Exception as e:
            self.log_print(f"❌ Chrome 兜底请求异常: {e}")
            return None

    def _chrome_fallback_enabled(self) -> bool:
        value = self.config.get("chrome_fallback_enabled", "false")
        return str(value).strip().lower() in ("1", "true", "yes", "on")

    def _build_headers(self) -> Dict[str, str]:
        """构建请求头"""
        headers = {
            'User-Agent': self.config.get('ths_user_agent', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36'),
            'Content-Type': 'application/json',
            'Origin': 'https://t.10jqka.com.cn',
            'Referer': 'https://t.10jqka.com.cn/lgt/user_page/',
            'hexin-v': self.cookies.get('v', '')
        }
        for key, value in self.config.get_ths_headers().items():
            if value:
                headers[key] = value
        if not headers.get('hexin-v'):
            headers['hexin-v'] = self.cookies.get('v', '')
        return headers

    def log_print(self, message: str) -> None:
        """打印日志并写入文件

        Args:
            message: 日志消息
        """
        timestamp = datetime.now().strftime('[%Y-%m-%d %H:%M:%S]')
        log_message = f"{timestamp} {message}"
        if sys.stdout.isatty():
            print(log_message, flush=True)

        try:
            log_file = Path(self.config.get_log_path())
            if not log_file.is_absolute():
                log_file = BASE_DIR / log_file
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write(log_message + '\n')
        except Exception:
            pass

    def _frequency_interval_seconds(self, monitor_frequency: str) -> int:
        return 30 if monitor_frequency == "high" else 60

    def _filter_due_users(self, users: List[Dict[str, Any]], now: float = None) -> List[Dict[str, Any]]:
        now = time.time() if now is None else now
        due_users = []
        for user in users:
            user_code = user.get('user_code')
            if not user_code:
                continue
            interval = self._frequency_interval_seconds(user.get('monitor_frequency', 'low'))
            last_checked_at = self._last_checked_by_user.get(user_code)
            if last_checked_at is None or now - last_checked_at >= interval:
                due_users.append(user)
        return due_users

    def get_user_real_name(self, user_code: str) -> Optional[str]:
        """获取用户昵称并更新数据库

        Args:
            user_code: 用户代码

        Returns:
            用户昵称，获取失败返回None
        """
        # 先从数据库获取
        user = self.db.get_user(user_code)
        if user and user.get('user_name'):
            return user['user_name']

        # 调用API获取
        api_url = f"{self.api_base}/user/v1/get_info?is_audit=true&user_code={user_code}"
        headers = self.headers.copy()
        headers['Referer'] = f"https://t.10jqka.com.cn/lgt/user_page/?user_code={user_code}"

        try:
            response = requests.get(api_url, cookies=self.cookies, headers=headers, timeout=10)

            if self._handle_auth_or_limit_response(response, "获取用户名时"):
                return None

            if response.status_code != 200:
                self.log_print(f"❌ 获取用户名失败，状态码: {response.status_code}")
                return None

            data = response.json()

            if data.get('status_code') == 0 and 'data' in data and 'nickname' in data['data']:
                nickname = data['data']['nickname']

                # 更新数据库
                if user:
                    self.db.update_user_name(user_code, nickname)
                else:
                    self.db.add_user(user_code, nickname, enabled=1)

                self.log_print(f"✅ 获取用户名: {nickname}")
                return nickname

        except Exception as e:
            self.log_print(f"❌ 获取用户名异常: {e}")

        return None

    def get_post_detail(self, content_id: str) -> Optional[Dict[str, Any]]:
        """调用帖子详情接口，获取含图片等完整数据

        Args:
            content_id: 帖子 content_id（字母数字混合串）

        Returns:
            详情接口返回的 post 对象，失败返回 None
        """
        api_url = f"https://t.10jqka.com.cn/lgt/post/open/api/post/info/get?content_id={content_id}"
        headers = self.headers.copy()
        headers['Referer'] = 'https://t.10jqka.com.cn/lgt/community/'

        try:
            response = requests.get(api_url, cookies=self.cookies, headers=headers, timeout=10)
            if response.status_code == 401:
                self.cookie_expired = True
                self.log_print("⚠️  Cookie过期（获取帖子详情时 HTTP 401）")
                return None
            if response.status_code == 403:
                if self._is_nginx_forbidden(response):
                    self.log_print("⚠️  帖子详情接口被限流/风控，跳过详情补全")
                else:
                    self.log_print("⚠️  帖子详情接口返回 HTTP 403，跳过详情补全")
                return None
            if response.status_code != 200:
                return None
            data = response.json()
            if data.get('status_code') != 0:
                return None
            return data.get('data', {}).get('post')
        except Exception as e:
            self.log_print(f"❌ 获取帖子详情异常: {e}")
            return None

    def _normalize_url(self, url: str) -> str:
        if url.startswith("//"):
            return f"https:{url}"
        return url

    def get_article_detail(self, article_url: str) -> Optional[Dict[str, Any]]:
        """从 PC 文章页提取完整正文和图片。

        同花顺 article 类型不走 post/info/get 接口，列表接口只给摘要。
        """
        if not article_url:
            return None

        headers = self.headers.copy()
        headers['Referer'] = article_url

        try:
            response = requests.get(article_url, cookies=self.cookies, headers=headers, timeout=10)
            if self._handle_auth_or_limit_response(response, "获取文章详情时"):
                return None
            if response.status_code != 200:
                return None

            match = re.search(
                r'<div\b[^>]*class="[^"]*\bpost-text-main\b[^"]*"[^>]*>(.*?)</div>',
                response.text,
                flags=re.S
            )
            if not match:
                return None

            content_html = match.group(1).strip()
            content_html = html.unescape(content_html)
            image_urls = []
            for image_match in re.finditer(r'<img\b[^>]*\bsrc=["\']([^"\']+)["\']', content_html, flags=re.I):
                image_urls.append({"url": self._normalize_url(image_match.group(1))})

            return {
                "content": content_html,
                "ext": {
                    "att_share": {
                        "display_info": {
                            "images": image_urls
                        }
                    }
                }
            }
        except Exception as e:
            self.log_print(f"❌ 获取文章详情异常: {e}")
            return None

    def _enrich_post_detail(self, post: Dict[str, Any]) -> Dict[str, Any]:
        """按需补全帖子详情，主要用于通知里的图片数据。"""
        info = post.get('info', {})
        if info.get('type') == 'article':
            detail = self.get_article_detail(info.get('pc_jump_url') or info.get('jump_url', ''))
            if detail:
                post['_detail'] = detail
            return post

        jump_url = post.get('info', {}).get('jump_url', '')
        match = re.search(r'contentId=([a-z0-9]+)', jump_url)
        if match:
            detail = self.get_post_detail(match.group(1))
            if detail:
                post['_detail'] = detail
        return post

    def get_latest_post(self, user_code: str, include_detail: bool = True) -> Optional[Dict[str, Any]]:
        """获取用户最新帖子，检测Cookie过期

        Args:
            user_code: 用户代码
            include_detail: 是否补全帖子详情（图片等），普通巡检可关闭以减少请求

        Returns:
            最新帖子数据，获取失败返回None
        """
        api_url = f"{self.api_base}/content/v2/get_by_uid"
        payload = {"user_code": user_code}

        headers = self.headers.copy()
        headers['Referer'] = f"https://t.10jqka.com.cn/lgt/user_page/?user_code={user_code}"

        try:
            response = requests.post(api_url, json=payload, cookies=self.cookies, headers=headers, timeout=10)

            if self._is_nginx_forbidden(response):
                if self._chrome_fallback_enabled():
                    self.log_print("⚠️  requests 获取帖子被风控，尝试 Chrome 兜底")
                    contents = self._get_contents_via_chrome(user_code)
                    if contents:
                        self.cookie_expired = False
                        self.rate_limited = False
                        post = contents[0]
                        if include_detail:
                            self._enrich_post_detail(post)
                        return post

            if self._handle_auth_or_limit_response(response, "获取帖子时"):
                return None

            if response.status_code != 200:
                self.log_print(f"❌ 获取帖子失败，状态码: {response.status_code}")
                return None

            data = response.json()

            if data.get('status_code') != 0:
                self.log_print(f"❌ API返回错误: {data.get('status_msg', 'Unknown error')}")
                return None

            if 'data' not in data or 'contents' not in data['data']:
                self.log_print("❌ 响应中没有帖子数据")
                return None

            contents = data['data']['contents']
            if not contents:
                self.log_print("⚠️  该用户暂无帖子")
                return None

            # 成功获取，重置Cookie过期标志
            self.cookie_expired = False
            self.rate_limited = False
            post = contents[0]

            if include_detail:
                self._enrich_post_detail(post)

            return post

        except Exception as e:
            self.log_print(f"❌ 获取帖子异常: {e}")
            return None

    def get_user_posts(self, user_code: str, page: int = 1, page_size: int = 20) -> Optional[List[Dict[str, Any]]]:
        """分页获取用户帖子列表

        Args:
            user_code: 用户代码
            page: 页码，从1开始
            page_size: 每页数量

        Returns:
            帖子列表，获取失败返回None
        """
        api_url = f"{self.api_base}/content/v2/get_by_uid"
        payload = {
            "user_code": user_code,
            "page": page,
            "page_size": page_size
        }

        headers = self.headers.copy()
        headers['Referer'] = f"https://t.10jqka.com.cn/lgt/user_page/?user_code={user_code}"

        try:
            response = requests.post(api_url, json=payload, cookies=self.cookies, headers=headers, timeout=10)

            if self._is_nginx_forbidden(response):
                if self._chrome_fallback_enabled():
                    self.log_print("⚠️  requests 获取帖子列表被风控，尝试 Chrome 兜底")
                    contents = self._get_contents_via_chrome(user_code, page, page_size)
                    if contents is not None:
                        self.cookie_expired = False
                        self.rate_limited = False
                        return contents

            if self._handle_auth_or_limit_response(response, "获取帖子列表时"):
                return None

            if response.status_code != 200:
                self.log_print(f"❌ 获取帖子列表失败，状态码: {response.status_code}")
                return None

            data = response.json()

            if data.get('status_code') != 0:
                self.log_print(f"❌ API返回错误: {data.get('status_msg', 'Unknown error')}")
                return None

            if 'data' not in data or 'contents' not in data['data']:
                return None

            return data['data']['contents']

        except Exception as e:
            self.log_print(f"❌ 获取帖子列表异常: {e}")
            return None

    def catch_up_and_send(self, user_code: str, user_name: str, last_sent_id: str) -> int:
        """补发遗漏的帖子（按时间倒序发送）

        Args:
            user_code: 用户代码
            user_name: 用户名
            last_sent_id: 最后发送的帖子ID

        Returns:
            成功发送的帖子数量
        """
        if not last_sent_id:
            return 0

        if not self._is_catchup_enabled():
            self.log_print(f"⏸️ 补发功能已暂停，跳过 {user_name} 的历史帖子")
            return 0

        self.log_print(f"🔄 开始补发用户 {user_name} 的遗漏帖子...")

        sent_count = 0
        page = 1
        page_size = 20
        found_last_sent = False
        missed_posts = []

        # 分页获取帖子，直到找到last_sent_id
        while True:
            posts = self.get_user_posts(user_code, page, page_size)
            if not posts:
                break

            # 检查每个帖子
            for post in posts:
                post_id = post['info']['id']

                # 如果找到最后发送的帖子，停止获取
                if post_id == last_sent_id:
                    found_last_sent = True
                    break

                # 收集遗漏的帖子
                missed_posts.append(post)

            if found_last_sent:
                break

            # 如果这一页没有帖子了，也停止
            if len(posts) < page_size:
                break

            page += 1
            # 防止无限循环
            if page > self.MAX_CATCHUP_PAGES:
                self.log_print(f"⚠️  达到最大页数限制({self.MAX_CATCHUP_PAGES}页)，停止补发")
                break

        if not missed_posts:
            self.log_print("✅ 没有遗漏的帖子")
            return 0

        # 按发布时间从旧到新排序，保证补发顺序正确
        missed_posts.sort(key=lambda p: p.get('info', {}).get('ctime', 0))

        self.log_print(f"📋 找到 {len(missed_posts)} 条遗漏帖子，开始发送...")

        # 发送每个帖子
        for post in missed_posts:
            post_id = post['info']['id']

            # 检查是否已发送过
            if self.db.was_post_sent(post_id, user_code):
                self.log_print(f"⏭️  帖子 {post_id} 已发送过，跳过")
                continue

            # 只有真正要通知时才调详情接口补全图片等信息，降低风控概率。
            self._enrich_post_detail(post)

            # 发送通知
            if self.notifier.send(post, user_name, is_catchup=True):
                # 记录已发送
                post_data = json.dumps(post, ensure_ascii=False)
                self.db.record_sent_post(post_id, user_code, user_name, post_data)

                # 更新最后发送ID
                self.db.update_user_state(user_code, last_sent_id=post_id)

                sent_count += 1
                self.log_print(f"✅ 补发成功: {post_id}")
            else:
                self.log_print(f"❌ 补发失败: {post_id}")
                break

        self.log_print(f"✅ 补发完成，共发送 {sent_count} 条帖子")
        return sent_count

    def process_collected_posts(
        self,
        user_code: str,
        posts: List[Dict[str, Any]],
        source: str = "extension",
    ) -> Dict[str, Any]:
        """处理外部采集端传回的帖子列表。

        Chrome 插件会在真实浏览器环境里采集列表和详情；本地端只负责去重、
        状态更新和通知，避免后台脚本直接请求同花顺接口。
        """
        user = self.db.get_user(user_code)
        if not user:
            self.log_print(f"❌ 外部采集结果用户不存在: {user_code}")
            return {"ok": False, "sent": 0, "failed": 0, "reason": "unknown_user"}

        user_name = user.get('user_name') or user_code
        valid_posts = [
            post for post in (posts or [])
            if post.get('info', {}).get('id')
        ]

        if not valid_posts:
            self.log_print(f"⚠️  外部采集无帖子: {user_name} ({source})")
            return {"ok": True, "sent": 0, "failed": 0, "reason": "empty"}

        latest_post = valid_posts[0]
        latest_id = latest_post['info']['id']
        last_seen_id = user.get('last_seen_post_id')
        last_sent_id = user.get('last_sent_post_id')

        if last_seen_id and latest_id == last_seen_id:
            self.log_print(f"✅ 外部采集无新帖子: {user_name} ({source})")
            return {"ok": True, "sent": 0, "failed": 0, "latest_post_id": latest_id}

        posts_to_send = []
        if not self._is_catchup_enabled():
            if not self.db.was_post_sent(latest_id, user_code):
                posts_to_send.append(latest_post)
        elif last_sent_id:
            for post in valid_posts:
                post_id = post['info']['id']
                if post_id == last_sent_id:
                    break
                if not self.db.was_post_sent(post_id, user_code):
                    posts_to_send.append(post)
        elif not self.db.was_post_sent(latest_id, user_code):
            posts_to_send.append(latest_post)

        posts_to_send.sort(key=lambda post: post.get('info', {}).get('ctime', 0))
        self.db.update_user_state(user_code, last_seen_id=latest_id)

        sent_count = 0
        failed_count = 0
        for post in posts_to_send:
            post_id = post['info']['id']
            kwargs = {}
            if post_id != latest_id:
                kwargs["is_catchup"] = True

            if self.notifier.send(post, user_name, **kwargs):
                post_data = json.dumps(post, ensure_ascii=False)
                self.db.record_sent_post(post_id, user_code, user_name, post_data)
                self.db.update_user_state(user_code, last_sent_id=post_id)
                sent_count += 1
                self.log_print(f"✅ 外部采集通知成功: {user_name} {post_id}")
            else:
                failed_count += 1
                self.log_print(f"❌ 外部采集通知失败: {user_name} {post_id}")
                break

        return {
            "ok": failed_count == 0,
            "sent": sent_count,
            "failed": failed_count,
            "latest_post_id": latest_id,
        }

    def check_user(self, user_code: str, user_name: str = None) -> bool:
        """检查单个用户是否有新帖子

        Args:
            user_code: 用户代码
            user_name: 用户名（可选）

        Returns:
            检查成功返回True，失败返回False
        """
        # 获取用户信息
        user = self.db.get_user(user_code)
        if not user:
            self.log_print(f"❌ 用户 {user_code} 不存在")
            return False

        # 使用数据库中的用户名
        if not user_name:
            user_name = user.get('user_name') or user_code

        self.log_print(f"🔍 检查用户: {user_name} ({user_code})")

        # 获取最新帖子
        latest_post = self.get_latest_post(user_code, include_detail=False)
        if not latest_post:
            # Cookie 过期或接口风控时返回失败，让上层提前停止/退避。
            if self.cookie_expired or self.rate_limited:
                return False
            # 没有帖子也算成功（没有新帖子）
            return True

        post_id = latest_post['info']['id']
        last_seen_id = user.get('last_seen_post_id')
        last_sent_id = user.get('last_sent_post_id')

        # 检查是否有新帖子
        if last_seen_id and post_id == last_seen_id:
            self.log_print(f"✅ 没有新帖子")
            return True

        # 有新帖子：先做补发检测，再更新 last_seen_id
        # 只要最新帖 ID 与上次发送 ID 不同，说明中间可能有遗漏
        if last_sent_id and post_id != last_sent_id:
            self.log_print(f"⚠️  检测到可能有遗漏帖子，最后发送ID: {last_sent_id}")
            self.catch_up_and_send(user_code, user_name, last_sent_id)

        # 补发完成后再更新 last_seen_id
        self.db.update_user_state(user_code, last_seen_id=post_id)

        # 检查最新帖子是否已发送
        if self.db.was_post_sent(post_id, user_code):
            self.log_print(f"✅ 最新帖子已发送过")
            return True

        # 发送新帖子通知
        self.log_print(f"📢 发现新帖子: {post_id}")
        self._enrich_post_detail(latest_post)

        if self.notifier.send(latest_post, user_name):
            # 记录已发送
            post_data = json.dumps(latest_post, ensure_ascii=False)
            self.db.record_sent_post(post_id, user_code, user_name, post_data)

            # 更新最后发送ID
            self.db.update_user_state(user_code, last_sent_id=post_id)

            self.log_print(f"✅ 发送成功")
            return True
        else:
            self.log_print(f"❌ 发送失败")
            return False

    def check_all_users(self) -> Dict[str, Any]:
        """检查所有启用的用户

        Returns:
            检查结果统计
        """
        self.log_print("=" * 60)
        self.log_print(f"🚀 开始检查所有用户...")

        # 获取所有启用的用户
        users = self.db.get_all_users(enabled_only=True)
        due_users = self._filter_due_users(users)

        if not users:
            self.log_print("⚠️  没有启用的用户")
            return {
                'total': 0,
                'success': 0,
                'failed': 0,
                'cookie_expired': False,
                'rate_limited': False
            }

        if not due_users:
            self.log_print("⏭️  本轮没有到期需要检查的用户")
            return {
                'total': 0,
                'success': 0,
                'failed': 0,
                'cookie_expired': False,
                'rate_limited': False
            }

        stats = {
            'total': len(due_users),
            'success': 0,
            'failed': 0,
            'cookie_expired': False,
            'rate_limited': False
        }

        # 检查每个用户
        request_pause = self.config.get_request_pause_seconds()

        for index, user in enumerate(due_users):
            user_code = user['user_code']
            user_name = user.get('user_name') or user_code

            try:
                if self.check_user(user_code, user_name):
                    stats['success'] += 1
                else:
                    stats['failed'] += 1
            except Exception as e:
                self.log_print(f"❌ 检查用户 {user_name} 时异常: {e}")
                stats['failed'] += 1
            finally:
                self._last_checked_by_user[user_code] = time.time()

            # Cookie 过期或接口限流时提前退出，不继续请求
            if self.cookie_expired:
                self.log_print("⚠️  Cookie 已过期，停止检查剩余用户")
                break
            if self.rate_limited:
                self.log_print("⚠️  接口被限流/风控，停止检查剩余用户")
                break

            if request_pause and index < len(due_users) - 1:
                time.sleep(request_pause)

        # 检查Cookie状态
        stats['cookie_expired'] = self.cookie_expired
        stats['rate_limited'] = self.rate_limited

        # 输出统计
        self.log_print("=" * 60)
        self.log_print(f"📊 检查完成: 成功 {stats['success']}/{stats['total']}, 失败 {stats['failed']}")

        if stats['cookie_expired']:
            self.log_print("⚠️  Cookie已过期，需要更新")
        elif stats['rate_limited']:
            self.log_print("⚠️  接口被限流/风控，本轮跳过自动更新 Cookie")

        return stats


# 测试代码
if __name__ == "__main__":
    # 创建监控器实例
    monitor = Monitor()

    # 测试log_print
    monitor.log_print("测试日志输出")

    # 测试获取用户名
    # user_name = monitor.get_user_real_name("10wvplot8nro4ffe6c86bc")
    # print(f"用户名: {user_name}")

    # 测试获取最新帖子
    # latest_post = monitor.get_latest_post("10wvplot8nro4ffe6c86bc")
    # if latest_post:
    #     print(f"最新帖子ID: {latest_post['info']['id']}")

    # 测试检查单个用户
    # monitor.check_user("10wvplot8nro4ffe6c86bc")

    # 测试检查所有用户
    stats = monitor.check_all_users()
    print(f"统计: {stats}")
