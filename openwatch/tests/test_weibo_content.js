const assert = require("assert");
const content = require("../chrome-extension/weibo_content.js");

const post = content._test.normalizeWeiboPost({
  id: "w1",
  bid: "ABC",
  text: "<p>摘要<br>第二行</p>",
  created_at: "刚刚",
  pics: [{ large: { url: "https://image.example/w1.jpg" } }],
}, "5484614914", "<p>完整正文<br>第二段</p>");

assert.deepStrictEqual(post, {
  post_id: "w1",
  text: "完整正文\n第二段",
  created_at: "刚刚",
  url: "https://weibo.com/5484614914/ABC",
  images: ["https://image.example/w1.jpg"],
});

assert.deepStrictEqual(content._test.timelinePosts({
  data: {
    cards: [{
      mblog: { id: "w1" },
      card_group: [{ mblog: { id: "w2" } }],
    }],
  },
}).map((item) => item.id), ["w1", "w2"]);
