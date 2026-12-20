import unittest

from xhs_cdp_collector import XhsCdpCollector


class XhsCdpCollectorTest(unittest.TestCase):
    def test_keeps_one_target_profile_tab_and_closes_duplicates(self):
        class Page:
            def __init__(self, url):
                self.url = url
                self.closed = False

            async def close(self):
                self.closed = True

        first = Page("https://www.xiaohongshu.com/user/profile/target-user?xsec_token=one")
        duplicate = Page("https://www.xiaohongshu.com/user/profile/target-user?xsec_token=two")
        other = Page("https://www.xiaohongshu.com/explore/n1")
        kept = __import__("asyncio").run(
            XhsCdpCollector._keep_one_target_profile_page([first, duplicate, other], "target-user")
        )
        self.assertIs(kept, first)
        self.assertFalse(first.closed)
        self.assertTrue(duplicate.closed)

    def test_opens_target_profile_once_when_no_target_tab_exists(self):
        class Page:
            url = "about:blank"

            async def goto(self, url, **_kwargs):
                self.url = "https://www.xiaohongshu.com/user/profile/target-user?xsec_token=fresh"

        class Context:
            pages = []

            async def new_page(self):
                self.opened = Page()
                return self.opened

        context = Context()
        page = __import__("asyncio").run(XhsCdpCollector._ensure_target_profile_page(
            context, "target-user", "https://xhslink.cn/o/profile-share",
        ))
        self.assertIs(page, context.opened)

    def test_navigates_existing_xhs_tab_to_target_profile_without_opening_another_tab(self):
        class Page:
            def __init__(self):
                self.url = "https://www.xiaohongshu.com/explore?channel_id=homefeed_recommend"
                self.goto_calls = []

            async def goto(self, url, **kwargs):
                self.goto_calls.append((url, kwargs))
                self.url = url

        class Context:
            def __init__(self):
                self.page = Page()
                self.pages = [self.page]

            async def new_page(self):
                raise AssertionError("must reuse the existing Xiaohongshu tab")

        context = Context()
        page = __import__("asyncio").run(XhsCdpCollector._ensure_target_profile_page(
            context, "target-user", "https://www.xiaohongshu.com/user/profile/target-user?xsec_token=fresh",
        ))
        self.assertEqual(page.url, "https://www.xiaohongshu.com/user/profile/target-user?xsec_token=fresh")
        self.assertEqual(context.page.goto_calls, [(
            "https://www.xiaohongshu.com/user/profile/target-user?xsec_token=fresh",
            {"wait_until": "domcontentloaded", "timeout": 20_000},
        )])

    def test_normalizes_note_body_and_cover(self):
        note = XhsCdpCollector._normalize_note(
            {"note_id": "n1", "display_title": "列表标题", "time": 10},
            {
                "note_id": "n1", "title": "详情标题", "desc": "完整正文", "time": 20,
                "image_list": [{"info_list": [{"url": "https://image.example/cover.jpg"}]}],
            },
        )
        self.assertEqual(note["title"], "详情标题")
        self.assertEqual(note["desc"], "完整正文")
        self.assertEqual(note["published_at"], 20)
        self.assertEqual(note["cover_url"], "https://image.example/cover.jpg")

    def test_keeps_only_direct_comment_from_actual_note_author(self):
        comment = XhsCdpCollector._normalize_author_comment(
            {"id": "c1", "content": "作者一级评论", "create_time": 30, "user_info": {"user_id": "author"}},
            "n1", "标题", "author", "tracked-user",
        )
        self.assertEqual(comment["user_id"], "tracked-user")
        self.assertTrue(comment["is_top_level"])
        self.assertIsNone(XhsCdpCollector._normalize_author_comment(
            {"id": "c2", "content": "其他人的一级评论", "user_info": {"user_id": "other"}},
            "n1", "标题", "author", "tracked-user",
        ))

    def test_profile_parameters_and_cookie_header_stay_in_memory(self):
        token, source = XhsCdpCollector._profile_parameters(
            "https://www.xiaohongshu.com/user/profile/u?xsec_token=temp&xsec_source=pc_user"
        )
        self.assertEqual((token, source), ("temp", "pc_user"))
        self.assertEqual(XhsCdpCollector._cookie_header([{"name": "a1", "value": "private"}]), "a1=private")


if __name__ == "__main__":
    unittest.main()
