"""Signed, read-only Xiaohongshu Web API client.

The caller supplies a Chrome session in memory. This module never writes or
logs cookies, signing values, or temporary access tokens.
"""

from typing import Any, Dict, List, Optional
from urllib.parse import quote

import requests


XHS_API_HOST = "https://edith.xiaohongshu.com"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"
)


def _cookie_dict(cookie_header: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for part in str(cookie_header or "").split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name and value:
            values[name] = value
    return values


class XhsSignedClient:
    def __init__(self, cookie_header: str, session: Optional[requests.Session] = None, signer: Any = None):
        self.cookie_header = str(cookie_header or "")
        self.cookies = _cookie_dict(cookie_header)
        if not self.cookies:
            raise ValueError("missing_xhs_session")
        self.session = session or requests.Session()
        if signer is None:
            from xhshow import Xhshow
            signer = Xhshow()
        self.signer = signer

    def _headers(self, signed: Dict[str, str]) -> Dict[str, str]:
        return {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": "https://www.xiaohongshu.com",
            "Referer": "https://www.xiaohongshu.com/",
            "User-Agent": USER_AGENT,
            "Cookie": self.cookie_header,
            **signed,
        }

    @staticmethod
    def _query(params: Dict[str, Any]) -> str:
        """Match the browser query serialization used when calculating XHS headers."""
        return "&".join(
            f"{key}={quote(str(value) if value is not None else '', safe=',')}"
            for key, value in params.items()
        )

    @staticmethod
    def _data(response: requests.Response) -> Dict[str, Any]:
        if response.status_code != 200:
            raise RuntimeError(f"xhs_http_{response.status_code}")
        try:
            payload = response.json()
        except ValueError as error:
            raise RuntimeError("xhs_invalid_json") from error
        if not isinstance(payload, dict) or not payload.get("success"):
            raise RuntimeError(f"xhs_api_{payload.get('code') if isinstance(payload, dict) else 'invalid'}")
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def list_creator_notes(self, user_id: str, xsec_token: str, xsec_source: str) -> List[Dict[str, Any]]:
        uri = "/api/sns/web/v1/user_posted"
        params = {
            "num": 30,
            "cursor": "",
            "user_id": user_id,
            "image_formats": "jpg,webp,avif",
            "xsec_token": xsec_token,
            "xsec_source": xsec_source,
        }
        signed = self.signer.sign_headers_get(uri=uri, cookies=self.cookie_header, params=params)
        response = self.session.get(
            f"{XHS_API_HOST}{uri}?{self._query(params)}",
            headers=self._headers(signed), cookies=self.cookies, timeout=15,
        )
        return self._data(response).get("notes") or []

    def get_note(self, note_id: str, xsec_token: str, xsec_source: str, user_id: str) -> Dict[str, Any]:
        uri = "/api/sns/web/v1/feed"
        payload = {
            "source_note_id": note_id,
            "image_formats": ["jpg", "webp", "avif"],
            "extra": {"need_body_topic": 1},
            "xsec_source": xsec_source or "pc_user",
            "xsec_token": xsec_token,
        }
        signed = self.signer.sign_headers_post(uri=uri, cookies=self.cookie_header, payload=payload)
        response = self.session.post(f"{XHS_API_HOST}{uri}", json=payload, headers=self._headers(signed), cookies=self.cookies, timeout=15)
        items = self._data(response).get("items") or []
        if not items or not isinstance(items[0], dict):
            return {}
        card = items[0].get("note_card")
        return card if isinstance(card, dict) else {}

    def get_top_level_comment_page(self, note_id: str, xsec_token: str, cursor: str = "") -> Dict[str, Any]:
        uri = "/api/sns/web/v2/comment/page"
        params = {
            "note_id": note_id,
            "cursor": cursor,
            "top_comment_id": "",
            "image_formats": "jpg,webp,avif",
            "xsec_token": xsec_token,
        }
        signed = self.signer.sign_headers_get(uri=uri, cookies=self.cookie_header, params=params)
        response = self.session.get(
            f"{XHS_API_HOST}{uri}?{self._query(params)}",
            headers=self._headers(signed), cookies=self.cookies, timeout=15,
        )
        return self._data(response)

    def get_top_level_comments(self, note_id: str, xsec_token: str, user_id: str) -> List[Dict[str, Any]]:
        """Compatibility helper for callers that only need the first comment page."""
        return self.get_top_level_comment_page(note_id, xsec_token).get("comments") or []
