#!/usr/bin/env python3
"""通过微信公众号后台的已登录会话监控公开账号文章。"""

import argparse
import getpass
import json
import os
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from config_manager import ConfigManager
from database import DatabaseManager
from notification import NotificationSender
from wechat_session_bridge import WechatSessionBridgeServer, WechatSessionUpdater


MP_BASE_URL = "https://mp.weixin.qq.com/cgi-bin"
DEFAULT_INTERVAL_SECONDS = 300
RATE_LIMIT_BACKOFF_SECONDS = 300
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
)


class WechatAPIError(RuntimeError):
    """公众号后台接口返回了不可恢复的错误。"""


class WechatAuthError(WechatAPIError):
    """本机保存的公众号后台会话已失效。"""


class WechatRateLimitError(WechatAPIError):
    """微信公众号后台暂时限制了当前会话的请求频率。"""


def _article_images(article: Dict[str, Any]) -> List[str]:
    values = [
        article.get("cover"),
        article.get("cover_img"),
        article.get("pic_cdn_url_1_1"),
        article.get("pic_cdn_url_3_4"),
        article.get("pic_cdn_url_16_9"),
        article.get("pic_cdn_url_235_1"),
    ]
    images: List[str] = []
    for value in values:
        if isinstance(value, str) and value.startswith(("https://", "http://")) and value not in images:
            images.append(value)
    return images


def flatten_articles(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """解析 appmsgpublish 的嵌套发布列表，并保留图文消息中的每篇文章。"""
    page = payload.get("publish_page")
    if isinstance(page, str):
        try:
            page = json.loads(page)
        except json.JSONDecodeError as error:
            raise WechatAPIError("公众号文章列表格式无效") from error
    if not isinstance(page, dict):
        raise WechatAPIError("公众号文章列表缺少 publish_page")

    articles: List[Dict[str, Any]] = []
    for item in page.get("publish_list") or []:
        if not isinstance(item, dict) or not item.get("publish_info"):
            continue
        info = item["publish_info"]
        if isinstance(info, str):
            try:
                info = json.loads(info)
            except json.JSONDecodeError:
                continue
        if not isinstance(info, dict):
            continue
        for article in info.get("appmsgex") or []:
            if isinstance(article, dict) and article.get("aid"):
                articles.append(article)
    return articles


def normalize_article(article: Dict[str, Any]) -> Dict[str, Any]:
    """映射为 OpenWatch 既有通知数据结构。"""
    create_time = article.get("create_time")
    try:
        ctime = int(create_time) * 1000
    except (TypeError, ValueError):
        ctime = 0
    link = str(article.get("link") or "")
    if link.startswith("//"):
        link = f"https:{link}"
    title = str(article.get("title") or "未命名文章")
    digest = str(article.get("digest") or title)
    return {
        "info": {"id": str(article["aid"]), "ctime": ctime, "jump_url": link},
        "abstract": {"content": digest},
        "title": {"content": title},
        "image": {"urls": _article_images(article)},
    }


class WechatMPClient:
    """微信公众号后台的最小只读客户端。"""

    def __init__(self, cookie: str, token: str, session: Optional[requests.Session] = None):
        self.cookie = (cookie or "").strip()
        self.token = (token or "").strip()
        if not self.cookie or not self.token:
            raise WechatAuthError("未配置微信公众号后台会话")
        self.session = session or requests.Session()

    @classmethod
    def from_config(cls, config: ConfigManager) -> "WechatMPClient":
        return cls(config.get_wechat_mp_cookie(), config.get_wechat_mp_token())

    def _request(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        request_params = {
            **params,
            "token": self.token,
            "lang": "zh_CN",
            "f": "json",
            "ajax": "1",
        }
        try:
            response = self.session.get(
                f"{MP_BASE_URL}/{endpoint}",
                params=request_params,
                headers={"Cookie": self.cookie, "User-Agent": USER_AGENT, "Accept": "application/json, text/plain, */*"},
                timeout=15,
            )
        except requests.RequestException as error:
            raise WechatAPIError("请求微信公众号后台失败") from error
        if response.status_code != 200:
            raise WechatAPIError(f"公众号后台请求失败: HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as error:
            raise WechatAPIError("公众号后台返回非 JSON 数据") from error
        if not isinstance(payload, dict):
            raise WechatAPIError("公众号后台返回格式无效")
        base_resp = payload.get("base_resp") or {}
        code = base_resp.get("ret")
        message = str(base_resp.get("err_msg") or "")
        if code != 0:
            if code == 200003 or "未登录" in message or "登录已过期" in message:
                raise WechatAuthError("微信公众号后台会话已过期，请重新执行 auth")
            if code == 200013 or "freq control" in message.lower():
                raise WechatRateLimitError("微信公众号后台暂时限制请求频率，请稍后再试")
            raise WechatAPIError(f"公众号后台返回错误 {code}: {message or '未知错误'}")
        return payload

    def search_accounts(self, keyword: str, count: int = 10) -> List[Dict[str, Any]]:
        keyword = (keyword or "").strip()
        if not keyword:
            raise ValueError("搜索关键词不能为空")
        payload = self._request("searchbiz", {"action": "search_biz", "begin": 0, "count": count, "query": keyword})
        return [item for item in payload.get("list") or [] if isinstance(item, dict) and item.get("fakeid")]

    def list_articles(self, fakeid: str, count: int = 10) -> List[Dict[str, Any]]:
        fakeid = (fakeid or "").strip()
        if not fakeid:
            raise ValueError("公众号 fakeid 不能为空")
        payload = self._request("appmsgpublish", {
            "sub": "list",
            "search_field": "null",
            "begin": 0,
            "count": count,
            "query": "",
            "fakeid": fakeid,
            "type": "101_1",
            "free_publish_type": 1,
            "sub_action": "list_ex",
        })
        return flatten_articles(payload)


class WechatMonitor:
    """按账号轮询文章列表，以 `(fakeid, aid)` 做本地去重。"""

    def __init__(
        self,
        db_manager: Optional[DatabaseManager] = None,
        notifier: Optional[NotificationSender] = None,
        client: Optional[WechatMPClient] = None,
        config_manager: Optional[ConfigManager] = None,
    ):
        self.db = db_manager or DatabaseManager()
        self.config = config_manager or ConfigManager(self.db)
        self.notifier = notifier or NotificationSender(config_manager=self.config, db_manager=self.db)
        self.client = client or WechatMPClient.from_config(self.config)
        self._last_checked_at: Dict[str, float] = {}

    def _rate_limited_until(self) -> float:
        try:
            return float(self.config.get("wechat_rate_limited_until", "0"))
        except (TypeError, ValueError):
            return 0.0

    def _activate_rate_limit_backoff(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        self.config.set("wechat_rate_limited_until", str(int(now + RATE_LIMIT_BACKOFF_SECONDS)))

    def _backoff_remaining(self, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        return max(0, int(self._rate_limited_until() - now))

    def reload_session(self) -> None:
        """让运行中的守护进程立即使用扩展刚同步的新会话。"""
        self.config.refresh()
        self.client = WechatMPClient.from_config(self.config)
        self._last_checked_at.clear()

    def add_account(self, fakeid: str, account_name: str, interval_seconds: int = DEFAULT_INTERVAL_SECONDS) -> bool:
        fakeid = (fakeid or "").strip()
        account_name = (account_name or "").strip()
        if not fakeid or not account_name or interval_seconds <= 0:
            return False
        if self.db.get_wechat_account(fakeid):
            return True
        # discover 与 add 常会连续执行；避免在同一会话内紧接着请求文章列表触发微信频控。
        # 首次成功轮询时再写入基线，且不会向通知渠道补发历史文章。
        return self.db.add_wechat_account(fakeid, account_name, interval_seconds)

    def check_account(self, fakeid: str) -> bool:
        account = self.db.get_wechat_account(fakeid)
        if not account or not account.get("enabled"):
            return False
        if self._backoff_remaining():
            return False
        is_initial_sync = account.get("last_seen_aid") is None
        try:
            articles = self.client.list_articles(fakeid)
        except WechatRateLimitError as error:
            self._activate_rate_limit_backoff()
            print(f"⚠️  {account['account_name']}: {error}")
            return False
        except WechatAPIError:
            return False

        latest_aid = ""
        success = True
        for article in articles:
            aid = str(article.get("aid") or "")
            if not aid:
                continue
            latest_aid = latest_aid or aid
            serialized = json.dumps(article, ensure_ascii=False)
            if is_initial_sync:
                if not self.db.record_wechat_article_baseline(fakeid, aid, account["account_name"], serialized):
                    success = False
                continue
            if not self.db.claim_wechat_article(fakeid, aid, account["account_name"], serialized):
                continue
            if not self.notifier.send(normalize_article(article), account["account_name"]):
                self.db.release_wechat_article_claim(fakeid, aid)
                success = False
                continue
            if not self.db.mark_wechat_article_sent(fakeid, aid):
                success = False
        if latest_aid and not self.db.update_wechat_account_state(fakeid, latest_aid):
            success = False
        return success

    def check_all_accounts(self) -> Tuple[int, int]:
        remaining = self._backoff_remaining()
        if remaining:
            print(f"⚠️  微信公众号后台冷却中，{remaining} 秒后恢复请求")
            return 0, 0
        succeeded = failed = 0
        for account in self.db.get_wechat_accounts():
            if self.check_account(account["fakeid"]):
                succeeded += 1
            else:
                failed += 1
        return succeeded, failed

    def check_due_accounts(self, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        remaining = self._backoff_remaining(now)
        if remaining:
            return remaining
        accounts = self.db.get_wechat_accounts()
        if not accounts:
            return DEFAULT_INTERVAL_SECONDS
        shortest = DEFAULT_INTERVAL_SECONDS
        for account in accounts:
            try:
                interval = max(1, int(account.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS))
            except (TypeError, ValueError):
                interval = DEFAULT_INTERVAL_SECONDS
            shortest = min(shortest, interval)
            fakeid = account["fakeid"]
            if now - self._last_checked_at.get(fakeid, float("-inf")) >= interval:
                self.check_account(fakeid)
                self._last_checked_at[fakeid] = now
        return shortest

    def monitor_forever(self) -> None:
        bridge = WechatSessionBridgeServer(WechatSessionUpdater(self.config, self.reload_session))
        bridge.start()
        try:
            while True:
                time.sleep(self.check_due_accounts())
        finally:
            bridge.stop()


def _mask(value: str) -> str:
    if not value:
        return "未设置"
    return f"已设置（{len(value)} 字符）"


def _save_session(config: ConfigManager) -> int:
    print("请从你本人已登录的 mp.weixin.qq.com 会话复制 Cookie 和 token；输入不会回显，也不会写入日志。")
    cookie = getpass.getpass("Cookie: ").strip()
    token = getpass.getpass("token: ").strip()
    if not cookie or not token:
        print("❌ Cookie 和 token 都不能为空")
        return 1
    try:
        client = WechatMPClient(cookie, token)
        client.search_accounts("微信", count=1)
    except WechatAPIError as error:
        print(f"❌ 会话校验失败: {error}")
        return 1
    if not config.set_wechat_mp_session(cookie, token):
        print("❌ 会话保存失败")
        return 1
    try:
        os.chmod(config.db.db_path, 0o600)
    except OSError:
        pass
    print("✅ 微信公众号后台会话已保存")
    return 0


def _get_or_create_pairing_code(config: ConfigManager) -> str:
    code = str(config.get("wechat_extension_pairing_code", "")).strip()
    if code:
        return code
    code = secrets.token_urlsafe(24)
    if not config.set("wechat_extension_pairing_code", code):
        raise RuntimeError("配对码保存失败")
    return code


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenWatch 微信公众号直连监控")
    parser.add_argument("command", nargs="?", default="check", choices=[
        "auth", "pair-code", "status", "discover", "add", "list", "remove", "enable", "set-interval", "check", "monitor",
    ])
    parser.add_argument("--keyword", help="discover 使用的公众号关键词")
    parser.add_argument("--fakeid", help="公众号后台返回的 fakeid")
    parser.add_argument("--name", help="公众号昵称")
    parser.add_argument("--interval", type=int, help="轮询间隔（秒）")
    args = parser.parse_args(argv)

    db = DatabaseManager()
    config = ConfigManager(db)
    if args.command == "auth":
        return _save_session(config)
    if args.command == "pair-code":
        try:
            print(_get_or_create_pairing_code(config))
            return 0
        except RuntimeError as error:
            print(f"❌ {error}")
            return 1
    if args.command == "status":
        print(f"Cookie: {_mask(config.get_wechat_mp_cookie())}")
        print(f"token: {_mask(config.get_wechat_mp_token())}")
        print(f"扩展配对码: {_mask(config.get('wechat_extension_pairing_code', ''))}")
        print(f"已监控公众号: {len(db.get_wechat_accounts(enabled_only=False))} 个")
        return 0
    if args.command == "list":
        for account in db.get_wechat_accounts(enabled_only=False):
            state = "启用" if account["enabled"] else "停用"
            print(f"{state} | {account['interval_seconds']} 秒 | {account['account_name']} | {account['fakeid']}")
        return 0
    if args.command in {"remove", "enable", "set-interval"}:
        if not args.fakeid:
            parser.error(f"{args.command} 需要 --fakeid")
        if args.command == "remove":
            return 0 if db.set_wechat_account_enabled(args.fakeid, 0) else 1
        if args.command == "enable":
            return 0 if db.set_wechat_account_enabled(args.fakeid, 1) else 1
        if not args.interval or args.interval <= 0:
            parser.error("set-interval 需要正整数 --interval")
        return 0 if db.set_wechat_account_interval(args.fakeid, args.interval) else 1

    try:
        monitor = WechatMonitor(db_manager=db, config_manager=config)
        if args.command == "discover":
            if not args.keyword:
                parser.error("discover 需要 --keyword")
            for account in monitor.client.search_accounts(args.keyword):
                print(f"{account.get('nickname') or account.get('alias') or '未命名'} | {account['fakeid']}")
            return 0
        if args.command == "add":
            if not args.fakeid or not args.name:
                parser.error("add 需要 --fakeid 和 --name；先用 discover 查询")
            interval = args.interval or DEFAULT_INTERVAL_SECONDS
            return 0 if monitor.add_account(args.fakeid, args.name, interval) else 1
        if args.command == "monitor":
            monitor.monitor_forever()
            return 0
        succeeded, failed = monitor.check_all_accounts()
        print(f"检查完成: 成功 {succeeded}，失败 {failed}")
        return 0 if failed == 0 else 1
    except WechatAuthError as error:
        print(f"❌ {error}")
        return 1
    except WechatAPIError as error:
        print(f"❌ {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
