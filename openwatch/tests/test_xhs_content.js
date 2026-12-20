const assert = require("assert");
const content = require("../chrome-extension/xhs_content.js");

const note = content._test.normalizeNote({
  note_id: "note-1",
  display_title: "一篇新笔记",
  desc: "正文",
  cover: { url_default: "https://image.example/cover.jpg" },
  time: 1_000,
}, "https://www.xiaohongshu.com/explore/note-1?xsec_token=temporary");

assert.deepStrictEqual(note, {
  note_id: "note-1",
  title: "一篇新笔记",
  desc: "正文",
  cover_url: "https://image.example/cover.jpg",
  published_at: 1_000,
  navigate_url: "https://www.xiaohongshu.com/explore/note-1?xsec_token=temporary",
});

const apiNote = content._test.normalizeNote({
  note_id: "note-from-api",
  xsec_token: "note-specific-token",
  xsec_source: "pc_user",
}, "https://www.xiaohongshu.com/explore/note-from-api");

assert.strictEqual(
  apiNote.navigate_url,
  "https://www.xiaohongshu.com/explore/note-from-api?xsec_token=note-specific-token&xsec_source=pc_user",
);

const comments = content._test.normalizeAuthorTopLevelComments({
  data: {
    comments: [
      {
        id: "comment-1",
        content: "作者一级评论",
        create_time: 2_000,
        user_info: { user_id: "target-user" },
      },
      {
        id: "comment-2",
        content: "其他人评论",
        user_info: { user_id: "other-user" },
      },
      {
        id: "comment-3",
        content: "作者回复",
        user_info: { user_id: "target-user" },
        target_comment: { id: "parent" },
      },
    ],
  },
}, "target-user", { note_id: "note-1", title: "一篇新笔记" });

assert.deepStrictEqual(comments, [{
  comment_id: "comment-1",
  note_id: "note-1",
  user_id: "target-user",
  content: "作者一级评论",
  created_at: 2_000,
  note_title: "一篇新笔记",
  is_top_level: true,
}]);

assert.deepStrictEqual(content._test.normalizeAuthorTopLevelComments({
  __openwatch_note_id: "another-note",
  data: {
    comments: [{
      id: "comment-wrong-note",
      content: "不应归属当前笔记",
      user_info: { user_id: "target-user" },
    }],
  },
}, "target-user", { note_id: "note-1", title: "一篇新笔记" }), []);

assert.strictEqual(content._test.isNoteUnavailable("当前笔记暂时无法浏览，请打开小红书App扫码查看"), true);
assert.strictEqual(content._test.isNoteUnavailable("正常笔记正文"), false);

assert.deepStrictEqual(content._test.normalizeNoteDetail({
  data: {
    items: [{
      note_card: {
        note_id: "note-1",
        display_title: "详情标题",
        desc: "详情正文",
        image_list: [{ url_default: "https://image.example/detail.jpg" }],
      },
    }],
  },
}, "note-1"), {
  title: "详情标题",
  desc: "详情正文",
  cover_url: "https://image.example/detail.jpg",
});

assert.deepStrictEqual(content._test.summarizeDetailPayloads([{
  data: {
    items: [{
      note_card: {
        note_id: "note-1",
        desc: "详情正文",
      },
    }],
  },
}], "note-1"), {
  response_count: 1,
  matched_count: 1,
  body_count: 1,
});

assert.deepStrictEqual(content._test.extractNoteDetailFromInitialState(
  '<script>window.__INITIAL_STATE__={"note":{"noteDetailMap":{"note-1":{"note":{"note_id":"note-1","display_title":"HTML标题","desc":"HTML正文","image_list":[{"url_default":"https://image.example/html.jpg"}]}}}}};</script>',
  "note-1",
), {
  title: "HTML标题",
  desc: "HTML正文",
  cover_url: "https://image.example/html.jpg",
});
