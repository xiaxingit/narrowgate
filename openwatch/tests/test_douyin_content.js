const assert = require("assert");
const content = require("../chrome-extension/douyin_content.js");

const video = content._test.normalizeDouyinVideo({
  aweme_id: "7300000000000000001",
  desc: "  视频文案  ",
  create_time: 1700000000,
  aweme_type: 0,
  video: {
    play_addr: { url_list: ["https://video.example/play.mp4?sign=temporary"] },
    cover: { url_list: ["https://image.example/cover.jpg"] },
    duration: 12345,
  },
  author: { sec_uid: "must-not-leave-content" },
});

assert.deepStrictEqual(video, {
  aweme_id: "7300000000000000001",
  desc: "视频文案",
  create_time: 1700000000,
  media_type: "video",
  duration_ms: 12345,
  cover_url: "https://image.example/cover.jpg",
  video_url: "https://video.example/play.mp4?sign=temporary",
});

const imagePost = content._test.normalizeDouyinVideo({
  aweme_id: "7300000000000000002",
  desc: "图文内容",
  create_time: 1700000001,
  aweme_type: 68,
  images: [{ url_list: ["https://image.example/note.jpg"] }],
});

assert.deepStrictEqual(imagePost, {
  aweme_id: "7300000000000000002",
  desc: "图文内容",
  create_time: 1700000001,
  media_type: "image",
  duration_ms: 0,
  cover_url: "https://image.example/note.jpg",
  video_url: "",
});

const fallbackCover = content._test.normalizeDouyinVideo({
  aweme_id: "7300000000000000003",
  video: {
    play_addr_h264: { url_list: ["", "https://video.example/h264.mp4"] },
    origin_cover: { url_list: ["https://image.example/origin.jpg"] },
  },
});

assert.strictEqual(fallbackCover.cover_url, "https://image.example/origin.jpg");
assert.strictEqual(fallbackCover.video_url, "https://video.example/h264.mp4");

assert.deepStrictEqual(
  content._test.extractAwemeItems({
    aweme_list: [
      { aweme_id: "1" },
      { aweme_id: "" },
      null,
      { aweme_id: "2" },
    ],
  }).map((item) => item.aweme_id),
  ["1", "2"],
);
assert.deepStrictEqual(content._test.extractAwemeItems({}), []);
assert.deepStrictEqual(content._test.extractAwemeItems(null), []);

global.document = {
  querySelectorAll: () => [
    { href: "https://www.douyin.com/video/111" },
    { href: "https://www.douyin.com/video/111?from=home" },
    { href: "https://www.douyin.com/video/222" },
  ],
};
assert.deepStrictEqual(content._test.domVideoIds(), ["111", "222"]);
delete global.document;
