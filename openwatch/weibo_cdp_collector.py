"""Read a Weibo profile timeline through the local OpenWatch Chrome session."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse

import requests

from weibo_monitor import normalize_weibo_post


DEFAULT_CDP_ENDPOINT = "http://127.0.0.1:9223"
WEIBO_MOBILE_HOST = "https://m.weibo.cn"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/157.0.0.0 Safari/537.36"


class WeiboCdpCollector:
    def __init__(self, cdp_endpoint: str = DEFAULT_CDP_ENDPOINT, session: Optional[requests.Session] = None):
        self.cdp_endpoint = cdp_endpoint
        self.session = session or requests.Session()

    @staticmethod
    def _cookie_header(cookies: Iterable[Dict[str, Any]]) -> str:
        return "; ".join(
            f"{item.get('name')}={item.get('value')}" for item in cookies
            if item.get("name") and item.get("value")
        )

    @staticmethod
    def _is_weibo_page(page: Any) -> bool:
        return urlparse(str(getattr(page, "url", ""))).netloc.endswith("weibo.com")

    @classmethod
    async def _ensure_profile_page(cls, context: Any, uid: str, profile_url: str) -> Any:
        marker = f"/u/{uid}"
        matches = [page for page in context.pages if marker in str(getattr(page, "url", ""))]
        if matches:
            for duplicate in matches[1:]:
                await duplicate.close()
            return matches[0]
        existing = next((page for page in context.pages if cls._is_weibo_page(page)), None)
        if existing is not None:
            return existing
        page = await context.new_page()
        await page.goto(profile_url, wait_until="domcontentloaded", timeout=20_000)
        return page

    def _headers(self, cookie_header: str) -> Dict[str, str]:
        return {
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://m.weibo.cn/",
            "User-Agent": USER_AGENT,
            "X-Requested-With": "XMLHttpRequest",
            "MWeibo-Pwa": "1",
            "Cookie": cookie_header,
        }

    def _get_json(self, path: str, cookie_header: str, params: Dict[str, str]) -> Dict[str, Any]:
        response = self.session.get(f"{WEIBO_MOBILE_HOST}{path}", params=params, headers=self._headers(cookie_header), timeout=15)
        if response.status_code in (401, 403):
            raise RuntimeError("weibo_login_session_expired")
        if response.status_code != 200:
            raise RuntimeError(f"weibo_http_{response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("ok") != 1:
            if isinstance(payload, dict) and payload.get("ok") == -100:
                raise RuntimeError("weibo_login_session_expired")
            raise RuntimeError("weibo_api_failed")
        return payload.get("data") or {}

    def _timeline(self, uid: str, cookie_header: str) -> List[Dict[str, Any]]:
        data = self._get_json("/api/container/getIndex", cookie_header, {
            "type": "uid", "value": uid, "containerid": f"107603{uid}", "page_type": "03",
        })
        posts = []
        for card in data.get("cards") or []:
            if isinstance(card, dict) and isinstance(card.get("mblog"), dict):
                posts.append(card["mblog"])
            for child in card.get("card_group") or [] if isinstance(card, dict) else []:
                if isinstance(child, dict) and isinstance(child.get("mblog"), dict):
                    posts.append(child["mblog"])
        return posts

    def _long_text(self, post_id: str, cookie_header: str) -> str:
        data = self._get_json("/statuses/extend", cookie_header, {"id": post_id})
        return str(data.get("longTextContent") or "")

    async def collect_latest(self, account: Dict[str, Any]) -> Dict[str, Any]:
        from playwright.async_api import async_playwright

        uid = str(account.get("uid") or "").strip()
        profile_url = str(account.get("profile_url") or "").strip()
        if not uid or not profile_url:
            raise ValueError("missing_weibo_account")
        async with async_playwright() as playwright:
            browser = await playwright.chromium.connect_over_cdp(self.cdp_endpoint)
            if not browser.contexts:
                raise RuntimeError("weibo_chrome_context_unavailable")
            context = browser.contexts[0]
            page = await self._ensure_profile_page(context, uid, profile_url)
            if f"/u/{uid}" not in str(getattr(page, "url", "")):
                raise RuntimeError("weibo_login_session_expired")
            cookies = await context.cookies(["https://weibo.com", "https://m.weibo.cn"])
            # m.weibo.cn must not receive same-name cookies from weibo.com;
            # a duplicated SUB header is treated as anonymous by the mobile API.
            mobile_cookies = [
                item for item in cookies
                if str(item.get("domain") or "").lstrip(".").endswith("weibo.cn")
            ]
            if not any(item.get("name") == "SUB" and item.get("value") for item in mobile_cookies):
                raise RuntimeError("weibo_login_session_expired")
            cookie_header = self._cookie_header(mobile_cookies)
            values = self._timeline(uid, cookie_header)
            posts = []
            account_name = ""
            for value in values:
                if not account_name:
                    account_name = str((value.get("user") or {}).get("screen_name") or "").strip()
                long_text = self._long_text(str(value.get("id") or ""), cookie_header) if value.get("isLongText") else ""
                post = normalize_weibo_post(value, uid, long_text=long_text)
                if post["post_id"] and post["text"]:
                    posts.append(post)
            if not posts:
                raise RuntimeError("weibo_timeline_empty")
            return {"account_name": account_name, "posts": posts}
