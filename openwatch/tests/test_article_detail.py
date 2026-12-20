import unittest
from unittest.mock import Mock, patch

from monitor import Monitor


class ArticleDetailTest(unittest.TestCase):
    def make_monitor(self):
        monitor = Monitor.__new__(Monitor)
        monitor.cookies = {"v": "cookie-v"}
        monitor.headers = {"hexin-v": "cookie-v"}
        monitor.cookie_expired = False
        monitor.rate_limited = False
        monitor.log_print = Mock()
        return monitor

    @patch("monitor.requests.get")
    def test_article_detail_extracts_full_body_and_images_from_pc_page(self, mock_get):
        monitor = self.make_monitor()
        response = Mock()
        response.status_code = 200
        response.text = """
        <html>
          <div class="detail-title">全天局势大好</div>
          <div class="wdwrap post-text-main c444 ql-editor">
            <p>🔥一、今天市场核心一句话：高位科技没有崩</p>
            <p>昨天很多人担心：高位见顶 科技退潮</p>
            <img src="//u.thsi.cn/imgsrc/sns/example_middle.png" />
          </div>
        </html>
        """
        mock_get.return_value = response

        detail = monitor.get_article_detail("https://t.10jqka.com.cn/pid_629637587.shtml")

        self.assertIn("高位科技没有崩", detail["content"])
        self.assertIn("科技退潮", detail["content"])
        self.assertEqual(
            detail["ext"]["att_share"]["display_info"]["images"],
            [{"url": "https://u.thsi.cn/imgsrc/sns/example_middle.png"}],
        )


if __name__ == "__main__":
    unittest.main()
