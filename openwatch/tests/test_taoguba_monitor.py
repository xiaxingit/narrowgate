import tempfile
import unittest

from database import DatabaseManager
from notification import NotificationSender
from taoguba_monitor import TaogubaMonitor, parse_blog_posts, parse_post_detail


BLOG_HTML = """
<div class="Mboke_userInfo"><h1><span class="Mboke_username">酒馆老李</span></h1></div>
<div class="indexContentItem">
  <span contentid="8893254"></span>
  <span class="content_time"><span>2026-11-08 10:57</span>发布主帖</span>
  <a class="contentTitle" href="/a/2wyfkAm1gzx">排板的风险</a>
  <div class="contentBtn plBtn"><span>评论(145)</span></div>
</div>
"""

DETAIL_HTML = """
<div class="article-content">
  <div class="article-tittle">排板的风险</div>
  <div class="article-data"><a data-user-id="15114043">酒馆老李</a><span>淘股吧原创 2026-11-08 10:57</span><span>评论 145</span></div>
  <div class="article-text">第一段<br/>第二段</div>
</div>
<div class="comment-data" id="reply_15114043_33">
  <div class="comment-data-user"><a data-user-id="15114043">酒馆老李</a></div>
  <a data-user-id="15114043" data-post-date="2026-11-08 11:10">回复</a>
  <div class="comment-data-text">龙一，老哥周末好</div>
  <div class="comment-data-quote">
    <a data-user-id="987">奶瓜11</a>
    <p class="quote-content">老李周末好</p>
  </div>
</div>
<div class="comment-data" id="reply_15114043_34">
  <div class="comment-data-user"><a data-user-id="15114043">酒馆老李</a></div>
  <a data-user-id="15114043" data-post-date="2026-11-08 11:11">回复</a>
  <div class="comment-data-text">普通跟帖，不是回复</div>
</div>
"""


def post(post_id="2wyfkAm1gzx", title="排板的风险"):
    return {
        "post_id": post_id,
        "topic_id": "8893254",
        "title": title,
        "published_at": "2026-11-08 10:57",
        "body": "第一段\n第二段",
        "url": f"https://www.tgb.cn/a/{post_id}",
        "comment_count": 145,
    }


def comment(comment_id="2wyfkAm1gzx:reply_15114043_34"):
    return {
        "comment_id": comment_id,
        "post_id": "2wyfkAm1gzx",
        "post_title": "排板的风险",
        "post_url": "https://www.tgb.cn/a/2wyfkAm1gzx",
        "comment_at": "2026-11-08 11:11",
        "content": "普通跟帖，不是回复",
    }


class RecordingNotifier:
    def __init__(self):
        self.posts = []
        self.comments = []

    def send_taoguba_post(self, payload, account_name):
        self.posts.append((payload, account_name))
        return True

    def send_taoguba_author_comment(self, payload, account_name):
        self.comments.append((payload, account_name))
        return True


class TaogubaParsingTest(unittest.TestCase):
    def test_parsers_keep_post_body_and_only_direct_author_comments(self):
        name, posts = parse_blog_posts(BLOG_HTML)
        detailed_post, comments = parse_post_detail(DETAIL_HTML, posts[0], "15114043")

        self.assertEqual(name, "酒馆老李")
        self.assertEqual(posts[0]["post_id"], "2wyfkAm1gzx")
        self.assertEqual(posts[0]["comment_count"], 145)
        self.assertEqual(detailed_post["body"], "第一段\n第二段")
        self.assertEqual(detailed_post["published_at"], "2026-11-08 10:57")
        self.assertEqual(comments, [comment()])


class TaogubaMonitorTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.monitor = TaogubaMonitor(self.db, self.notifier)
        self.assertTrue(self.monitor.add_account("15114043", "酒馆老李", "https://m.tgb.cn/blog/15114043", 30))

    def tearDown(self):
        self.db_file.close()

    def test_first_snapshot_records_posts_and_comments_without_historical_delivery(self):
        result = self.monitor.process_snapshot("15114043", [post()], [comment()])

        self.assertEqual(result, {"ok": True, "posts_sent": 0, "comments_sent": 0, "baselined": True})
        self.assertEqual(self.notifier.posts, [])
        self.assertEqual(self.notifier.comments, [])
        self.assertTrue(self.db.was_taoguba_post_recorded("2wyfkAm1gzx", "15114043"))
        self.assertTrue(self.db.was_taoguba_comment_recorded(comment()["comment_id"], "15114043"))

    def test_new_post_and_ordinary_author_comment_are_delivered_once_after_baseline(self):
        self.monitor.process_snapshot("15114043", [post()], [comment()])
        second_post = post("2wnew", "新主帖")
        second_comment = comment("2wnew:reply_15114043_2")
        second_comment.update({"post_id": "2wnew", "post_title": "新主帖", "post_url": "https://www.tgb.cn/a/2wnew"})

        result = self.monitor.process_snapshot("15114043", [second_post], [second_comment])

        self.assertEqual(result, {"ok": True, "posts_sent": 1, "comments_sent": 1})
        self.assertEqual(self.notifier.posts[0][0]["post_id"], "2wnew")
        self.assertEqual(self.notifier.comments[0][0]["content"], "普通跟帖，不是回复")
        self.monitor.process_snapshot("15114043", [second_post], [second_comment])
        self.assertEqual(len(self.notifier.posts), 1)
        self.assertEqual(len(self.notifier.comments), 1)


class TaogubaNotificationFormatTest(unittest.TestCase):
    def test_bark_ordinary_comment_keeps_time_and_non_default_link(self):
        class Bark:
            name = "bark"

            def __init__(self):
                self.calls = []

            def send(self, *args, **kwargs):
                self.calls.append((args, kwargs))
                return True

        sender = NotificationSender.__new__(NotificationSender)
        bark = Bark()
        sender.channels = [bark]

        self.assertTrue(sender.send_taoguba_author_comment(comment(), "酒馆老李"))
        args, kwargs = bark.calls[0]
        self.assertEqual(args[0], "酒馆老李｜发布跟帖")
        self.assertIn("原帖：排板的风险", args[1])
        self.assertIn("跟帖内容：普通跟帖，不是回复", args[1])
        self.assertIn("发布时间：2026-11-08 11:11:00", args[1])
        self.assertTrue(args[1].endswith("原文: https://www.tgb.cn/a/2wyfkAm1gzx"))
        self.assertNotIn("url", kwargs)

    def test_bark_post_truncates_oversized_body_but_keeps_time_and_source(self):
        class Bark:
            name = "bark"

            def __init__(self):
                self.calls = []

            def send(self, *args, **kwargs):
                self.calls.append((args, kwargs))
                return True

        sender = NotificationSender.__new__(NotificationSender)
        bark = Bark()
        sender.channels = [bark]
        payload = post()
        payload["body"] = "正文" * 800

        self.assertTrue(sender.send_taoguba_post(payload, "酒馆老李"))
        args, kwargs = bark.calls[0]
        self.assertIn("发布时间：2026-11-08 10:57:00", args[1])
        self.assertIn("正文过长，已截断", args[1])
        self.assertTrue(args[1].endswith("原文: https://www.tgb.cn/a/2wyfkAm1gzx"))
        self.assertNotIn("url", kwargs)


if __name__ == "__main__":
    unittest.main()
