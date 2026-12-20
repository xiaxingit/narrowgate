"""淘股吧公开博客新主帖与博主引用回复监控。"""

import argparse
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

from database import DatabaseManager
from notification import NotificationSender


MOBILE_BLOG_URL = "https://m.tgb.cn/blog/{blog_id}"
DESKTOP_POST_URL = "https://www.tgb.cn/a/{post_id}"


def _text(node: Any) -> str:
    if not node:
        return ""
    return re.sub(r"\n{3,}", "\n\n", node.get_text("\n", strip=True)).strip()


def _comment_count(node: Any) -> int:
    match = re.search(r"评论\s*\(?\s*(\d+)", _text(node))
    return int(match.group(1)) if match else 0


def _date_time(value: str) -> str:
    match = re.search(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?", value)
    return match.group(0) if match else ""


def parse_blog_posts(page_html: str) -> Tuple[str, List[Dict[str, Any]]]:
    """Parse the public mobile blog page without relying on a login session."""
    soup = BeautifulSoup(page_html, "html.parser")
    account_name = _text(soup.select_one(".Mboke_username"))
    posts: List[Dict[str, Any]] = []
    for item in soup.select(".indexContentItem"):
        title_link = item.select_one("a.contentTitle[href*='/a/']")
        if not title_link:
            continue
        match = re.search(r"/a/([^/?#]+)", str(title_link.get("href") or ""))
        if not match:
            continue
        topic = item.select_one("[contentid]")
        posts.append({
            "post_id": match.group(1),
            "topic_id": str(topic.get("contentid") or "").strip() if topic else "",
            "title": _text(title_link),
            "published_at": _text(item.select_one(".content_time span")),
            "url": DESKTOP_POST_URL.format(post_id=match.group(1)),
            "comment_count": _comment_count(item.select_one(".plBtn") or item),
        })
    return account_name, posts


def parse_post_detail(page_html: str, summary: Dict[str, Any], blog_id: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Return full post content and the blogger's direct, non-quoted comments."""
    soup = BeautifulSoup(page_html, "html.parser")
    post = dict(summary)
    title = _text(soup.select_one(".article-tittle"))
    published_at = _date_time(_text(soup.select_one(".article-data")))
    body = _text(soup.select_one(".article-text"))
    if title:
        post["title"] = title
    if published_at:
        post["published_at"] = published_at
    post["body"] = body

    comments: List[Dict[str, Any]] = []
    for comment in soup.select(".comment-data"):
        author = comment.select_one(".comment-data-user [data-user-id]") or comment.select_one("[data-user-id]")
        quote = comment.select_one(".comment-data-quote")
        if not author or str(author.get("data-user-id") or "") != str(blog_id):
            continue
        reply_text = _text(comment.select_one(".comment-data-text"))
        raw_reply_id = str(comment.get("id") or "").strip()
        if not raw_reply_id or not reply_text:
            continue
        comment_at = str((comment.select_one("[data-post-date]") or {}).get("data-post-date") or "").strip()
        if quote:
            continue
        comments.append({
            "comment_id": f"{post['post_id']}:{raw_reply_id}",
            "post_id": str(post["post_id"]),
            "post_title": str(post.get("title") or ""),
            "post_url": str(post.get("url") or ""),
            "comment_at": comment_at,
            "content": reply_text,
        })
    return post, comments


class TaogubaCollector:
    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or requests.Session()
        self.headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131 Safari/537.36"}

    def collect_profile(self, blog_id: str) -> Tuple[str, List[Dict[str, Any]]]:
        response = self.session.get(MOBILE_BLOG_URL.format(blog_id=blog_id), headers=self.headers, timeout=20)
        response.raise_for_status()
        return parse_blog_posts(response.text)

    def collect_details(self, summaries: List[Dict[str, Any]], blog_id: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        posts: List[Dict[str, Any]] = []
        comments: List[Dict[str, Any]] = []
        for summary in summaries:
            post_id = str(summary.get("post_id") or "").strip()
            if not post_id:
                continue
            response = self.session.get(DESKTOP_POST_URL.format(post_id=post_id), headers=self.headers, timeout=20)
            response.raise_for_status()
            post, post_comments = parse_post_detail(response.text, summary, blog_id)
            posts.append(post)
            comments.extend(post_comments)
        return posts, comments


class TaogubaMonitor:
    def __init__(self, db_manager: Optional[DatabaseManager] = None, notifier: Optional[NotificationSender] = None):
        self.db = db_manager or DatabaseManager()
        self.notifier = notifier or NotificationSender(db_manager=self.db)

    def add_account(self, blog_id: str, account_name: str, profile_url: str, interval_seconds: int = 30) -> bool:
        return self.db.add_taoguba_account(blog_id, account_name, profile_url, interval_seconds)

    @staticmethod
    def _valid_post(value: Any) -> bool:
        return isinstance(value, dict) and bool(str(value.get("post_id") or "").strip())

    @staticmethod
    def _valid_comment(value: Any) -> bool:
        required = ("comment_id", "post_id", "content")
        return isinstance(value, dict) and all(str(value.get(key) or "").strip() for key in required)

    def process_snapshot(self, blog_id: str, posts: Any, comments: Any) -> Dict[str, Any]:
        account = self.db.get_taoguba_account(blog_id)
        if not account or not account.get("enabled"):
            return {"ok": False, "reason": "unknown_or_disabled_account", "posts_sent": 0, "comments_sent": 0}
        if not isinstance(posts, list) or not isinstance(comments, list):
            return {"ok": False, "reason": "invalid_snapshot", "posts_sent": 0, "comments_sent": 0}
        clean_posts = [item for item in posts if self._valid_post(item)]
        clean_comments = [item for item in comments if self._valid_comment(item)]
        if not account.get("baseline_ready"):
            if not clean_posts:
                return {"ok": False, "reason": "empty_posts", "posts_sent": 0, "comments_sent": 0}
            for item in clean_posts:
                self.db.record_taoguba_post_baseline(str(item["post_id"]), blog_id, json.dumps(item, ensure_ascii=False))
            for item in clean_comments:
                self.db.record_taoguba_comment_baseline(str(item["comment_id"]), blog_id, str(item["post_id"]), json.dumps(item, ensure_ascii=False))
            self.db.mark_taoguba_baseline_ready(blog_id)
            self.db.mark_taoguba_comments_baseline_ready(blog_id)
            return {"ok": True, "posts_sent": 0, "comments_sent": 0, "baselined": True}

        if not account.get("comments_baseline_ready"):
            for item in clean_comments:
                self.db.record_taoguba_comment_baseline(str(item["comment_id"]), blog_id, str(item["post_id"]), json.dumps(item, ensure_ascii=False))
            self.db.mark_taoguba_comments_baseline_ready(blog_id)
            clean_comments = []

        posts_sent = comments_sent = 0
        success = True
        for item in sorted(clean_posts, key=lambda value: str(value.get("published_at") or "")):
            post_id = str(item["post_id"])
            payload = json.dumps(item, ensure_ascii=False)
            if not self.db.claim_taoguba_post(post_id, blog_id, payload):
                continue
            if not self.notifier.send_taoguba_post(item, account["account_name"]):
                self.db.release_taoguba_post_claim(post_id, blog_id)
                success = False
                continue
            if self.db.mark_taoguba_post_sent(post_id, blog_id):
                posts_sent += 1
            else:
                success = False

        for item in sorted(clean_comments, key=lambda value: str(value.get("comment_at") or "")):
            comment_id = str(item["comment_id"])
            payload = json.dumps(item, ensure_ascii=False)
            if not self.db.claim_taoguba_comment(comment_id, blog_id, str(item["post_id"]), payload):
                continue
            if not self.notifier.send_taoguba_author_comment(item, account["account_name"]):
                self.db.release_taoguba_comment_claim(comment_id, blog_id)
                success = False
                continue
            if self.db.mark_taoguba_comment_sent(comment_id, blog_id):
                comments_sent += 1
            else:
                success = False
        return {"ok": success, "posts_sent": posts_sent, "comments_sent": comments_sent}


class TaogubaPollingService:
    def __init__(self, db: DatabaseManager, monitor: TaogubaMonitor, collector: Optional[TaogubaCollector] = None):
        self.db = db
        self.monitor = monitor
        self.collector = collector or TaogubaCollector()
        self.next_due: Dict[str, float] = {}

    def _details_due(self, blog_id: str, summaries: List[Dict[str, Any]], baseline_ready: bool) -> List[Dict[str, Any]]:
        if not baseline_ready or not self.db.get_taoguba_account(blog_id).get("comments_baseline_ready"):
            return summaries
        due = []
        for summary in summaries:
            previous = self.db.get_taoguba_post_data(str(summary["post_id"]), blog_id)
            if not previous or int(previous.get("comment_count") or 0) != int(summary.get("comment_count") or 0):
                due.append(summary)
        return due

    def run_due_once(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = time.time() if now is None else now
        results = []
        for account in self.db.get_taoguba_accounts():
            blog_id = str(account["blog_id"])
            if now < self.next_due.get(blog_id, 0):
                continue
            self.next_due[blog_id] = now + max(30, int(account.get("interval_seconds") or 30))
            try:
                _name, summaries = self.collector.collect_profile(blog_id)
                due = self._details_due(blog_id, summaries, bool(account.get("baseline_ready")))
                if not due:
                    results.append({"blog_id": blog_id, "ok": True, "posts": 0, "author_comments": 0, "posts_sent": 0, "comments_sent": 0})
                    continue
                posts, comments = self.collector.collect_details(due, blog_id)
                result = self.monitor.process_snapshot(blog_id, posts, comments)
                for post in posts:
                    self.db.update_taoguba_post_data(str(post["post_id"]), blog_id, json.dumps(post, ensure_ascii=False))
                results.append({
                    "blog_id": blog_id,
                    "ok": bool(result.get("ok")),
                    "posts": len(posts),
                    "author_comments": len(comments),
                    "posts_sent": int(result.get("posts_sent") or 0),
                    "comments_sent": int(result.get("comments_sent") or 0),
                })
            except Exception as error:
                results.append({"blog_id": blog_id, "ok": False, "reason": type(error).__name__})
        return results

    def run_forever(self) -> None:
        while True:
            for result in self.run_due_once():
                print(json.dumps({"taoguba": result}, ensure_ascii=False), flush=True)
            time.sleep(1)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenWatch 淘股吧公开博客监控")
    parser.add_argument("command", nargs="?", default="list", choices=["subscribe", "list", "monitor"])
    parser.add_argument("--blog-id")
    parser.add_argument("--profile-url")
    parser.add_argument("--interval", type=int, default=30)
    args = parser.parse_args(argv)
    db = DatabaseManager()
    if args.command == "list":
        for account in db.get_taoguba_accounts(enabled_only=False):
            print(f"{'启用' if account['enabled'] else '停用'} | {account['interval_seconds']} 秒 | {account['account_name']} | {account['blog_id']}")
        return 0
    collector = TaogubaCollector()
    monitor = TaogubaMonitor(db)
    if args.command == "subscribe":
        if not args.blog_id or not args.profile_url:
            parser.error("subscribe 需要 --blog-id 与 --profile-url")
        name, summaries = collector.collect_profile(args.blog_id)
        if not name:
            raise RuntimeError("taoguba_account_name_unavailable")
        posts, comments = collector.collect_details(summaries, args.blog_id)
        if not monitor.add_account(args.blog_id, name, args.profile_url, args.interval):
            raise RuntimeError("taoguba_account_create_failed")
        result = monitor.process_snapshot(args.blog_id, posts, comments)
        print(json.dumps({"ok": bool(result.get("ok")), "account_name": name, "posts_baselined": len(posts), "comments_baselined": len(comments)}, ensure_ascii=False))
        return 0 if result.get("ok") else 1
    TaogubaPollingService(db, monitor, collector).run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
