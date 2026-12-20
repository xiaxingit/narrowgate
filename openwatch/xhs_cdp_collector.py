"""Read the newest Xiaohongshu notes through an already logged-in local Chrome.

The Chrome session stays in memory.  Cookies and temporary xsec values are
never written to the database, logs, or command output.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from xhs_signed_client import XhsSignedClient


DEFAULT_CDP_ENDPOINT = "http://127.0.0.1:9223"
MAX_COMMENT_PAGES_PER_NOTE = 5


class XhsCdpCollector:
    """Collect note detail and direct (first-level) author comments only."""

    def __init__(self, cdp_endpoint: str = DEFAULT_CDP_ENDPOINT, signed_client_factory=XhsSignedClient):
        self.cdp_endpoint = cdp_endpoint
        self.signed_client_factory = signed_client_factory

    @staticmethod
    def _profile_parameters(profile_url: str) -> Tuple[str, str]:
        query = parse_qs(urlparse(profile_url).query)
        return (
            str((query.get("xsec_token") or [""])[0]),
            str((query.get("xsec_source") or ["pc_user"])[0] or "pc_user"),
        )

    @staticmethod
    def _cookie_header(cookies: Iterable[Dict[str, Any]]) -> str:
        return "; ".join(
            f"{cookie.get('name')}={cookie.get('value')}"
            for cookie in cookies
            if cookie.get("name") and cookie.get("value")
        )

    @staticmethod
    def _note_id(value: Dict[str, Any]) -> str:
        return str(value.get("note_id") or value.get("id") or "").strip()

    @staticmethod
    async def _keep_one_target_profile_page(pages: Iterable[Any], user_id: str) -> Optional[Any]:
        """Return one target profile page and close only duplicate target pages."""
        marker = f"/user/profile/{user_id}"
        matches = [page for page in pages if marker in str(getattr(page, "url", ""))]
        if not matches:
            return None
        for duplicate in matches[1:]:
            await duplicate.close()
        return matches[0]

    @classmethod
    async def _ensure_target_profile_page(cls, context: Any, user_id: str, profile_url: str) -> Any:
        page = await cls._keep_one_target_profile_page(context.pages, user_id)
        if page is not None:
            return page
        # The dedicated OpenWatch profile owns its Xiaohongshu tabs.  When a
        # session expires, keep its login page for the user instead of opening
        # another tab on every polling cycle.
        existing_xhs_page = next(
            (
                candidate for candidate in context.pages
                if urlparse(str(getattr(candidate, "url", ""))).netloc.endswith("xiaohongshu.com")
            ),
            None,
        )
        if existing_xhs_page is not None:
            await existing_xhs_page.goto(profile_url, wait_until="domcontentloaded", timeout=20_000)
            return existing_xhs_page
        page = await context.new_page()
        await page.goto(profile_url, wait_until="domcontentloaded", timeout=20_000)
        return page

    @staticmethod
    def _cover_url(note: Dict[str, Any]) -> str:
        images = note.get("image_list") or note.get("images_list") or []
        if not isinstance(images, list) or not images:
            return str((note.get("cover") or {}).get("url_default") or "")
        first = images[0] if isinstance(images[0], dict) else {}
        info = first.get("info_list") or []
        if isinstance(info, list) and info and isinstance(info[0], dict):
            return str(info[0].get("url") or "")
        return str(first.get("url_default") or first.get("url") or "")

    @classmethod
    def _normalize_note(cls, list_item: Dict[str, Any], detail: Dict[str, Any]) -> Dict[str, Any]:
        note_id = cls._note_id(detail) or cls._note_id(list_item)
        return {
            "note_id": note_id,
            "title": str(detail.get("title") or detail.get("display_title") or list_item.get("display_title") or "").strip(),
            "desc": str(detail.get("desc") or "").strip(),
            "cover_url": cls._cover_url(detail) or cls._cover_url(list_item),
            "published_at": detail.get("time") or list_item.get("time") or 0,
        }

    @staticmethod
    def _normalize_author_comment(value: Dict[str, Any], note_id: str, note_title: str, author_id: str, canonical_user_id: str) -> Optional[Dict[str, Any]]:
        """Keep only direct comments whose commenter is the note author.

        `/comment/page` returns only first-level comments.  Deliberately do not
        inspect `sub_comments`: author replies there are second-level comments.
        """
        user_info = value.get("user_info") or {}
        if str(user_info.get("user_id") or "") != author_id:
            return None
        comment_id = str(value.get("id") or "").strip()
        content = str(value.get("content") or "").strip()
        if not comment_id or not content:
            return None
        return {
            "comment_id": comment_id,
            "note_id": note_id,
            "user_id": canonical_user_id,
            "content": content,
            "created_at": value.get("create_time") or 0,
            "note_title": note_title,
            "is_top_level": True,
        }

    async def collect_latest_two(self, account: Dict[str, Any]) -> Dict[str, Any]:
        """Return exactly the newest two note bodies and qualifying comments.

        The collector retains one target profile tab and closes duplicate target
        tabs. It never navigates note-detail pages.
        """
        from playwright.async_api import async_playwright

        user_id = str(account.get("user_id") or "").strip()
        if not user_id:
            raise ValueError("missing_xhs_user_id")

        async with async_playwright() as playwright:
            browser = await playwright.chromium.connect_over_cdp(self.cdp_endpoint)
            if not browser.contexts:
                raise RuntimeError("xhs_chrome_context_unavailable")
            context = browser.contexts[0]
            profile_page = await self._ensure_target_profile_page(
                context, user_id, str(account.get("profile_url") or ""),
            )
            if f"/user/profile/{user_id}" not in str(getattr(profile_page, "url", "")):
                raise RuntimeError("xhs_login_session_expired")
            cookies = await context.cookies(["https://www.xiaohongshu.com"])
            cookie_header = self._cookie_header(cookies)
            if not any(cookie.get("name") == "web_session" and cookie.get("value") for cookie in cookies):
                raise RuntimeError("xhs_login_session_missing")
            profile_token, profile_source = self._profile_parameters(profile_page.url)
            client = self.signed_client_factory(cookie_header)
            list_items = client.list_creator_notes(user_id, profile_token, profile_source)
            newest = sorted(
                (item for item in list_items if isinstance(item, dict)),
                key=lambda item: int(item.get("time") or 0),
                reverse=True,
            )[:2]
            notes: List[Dict[str, Any]] = []
            comments: List[Dict[str, Any]] = []
            comment_pages_checked = 0
            for list_item in newest:
                note_id = self._note_id(list_item)
                if not note_id:
                    continue
                note_token = str(list_item.get("xsec_token") or profile_token)
                note_source = str(list_item.get("xsec_source") or profile_source)
                detail = client.get_note(note_id, note_token, note_source, user_id)
                note = self._normalize_note(list_item, detail)
                if not note["note_id"] or not note["desc"]:
                    raise RuntimeError("xhs_note_detail_missing_body")
                notes.append(note)
                author_id = str((detail.get("user") or {}).get("user_id") or "")
                if not author_id:
                    raise RuntimeError("xhs_note_author_missing")
                cursor = ""
                for _ in range(MAX_COMMENT_PAGES_PER_NOTE):
                    page = client.get_top_level_comment_page(note_id, note_token, cursor)
                    comment_pages_checked += 1
                    for value in page.get("comments") or []:
                        if not isinstance(value, dict):
                            continue
                        normalized = self._normalize_author_comment(
                            value, note["note_id"], note["title"], author_id, user_id,
                        )
                        if normalized:
                            comments.append(normalized)
                    cursor = str(page.get("cursor") or "")
                    if not page.get("has_more") or not cursor:
                        break
            if len(notes) != 2:
                raise RuntimeError("xhs_latest_two_unavailable")
            return {
                "notes": notes,
                "comments": comments,
                "comment_pages_checked": comment_pages_checked,
            }
