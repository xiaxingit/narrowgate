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

const fallbackComments = content._test.normalizeAuthorTopLevelComments({
  data: {
    comments: [{
      id: "6b006b0b0000000031000cea",
      content: "只有评论文本",
      user_info: { user_id: "target-user" },
    }],
  },
}, "target-user", { note_id: "note-1", title: "一篇新笔记" });
assert.strictEqual(fallbackComments[0].created_at, 1_795_189_515_000);

const profileHtml = '<script>window.__INITIAL_STATE__={"user":{"notes":[['
  + '{"id":"6b27ec2d000000000b006029","xsecToken":"ssr-note-token","noteCard":{"noteId":"6b27ec2d000000000b006029","displayTitle":"12.21 一切汪汪队说了算","time":1797778478000,"cover":{"urlDefault":"https://image.example/new.jpg"},"xsecToken":"ssr-note-token"}},'
  + '{"id":"6b0000000000000000000001","xsecToken":"fallback-token","noteCard":{"noteId":"6b0000000000000000000001","displayTitle":"仅靠 ID 推导时间","cover":{}}}'
  + ']],"emptySet":new Set([]),"pending":undefined}};</script>';

const profileNotes = content._test.extractProfileNotesFromInitialState(profileHtml);
assert.strictEqual(profileNotes.length, 2);
assert.deepStrictEqual(profileNotes[0], {
  note_id: "6b27ec2d000000000b006029",
  title: "12.21 一切汪汪队说了算",
  desc: "",
  cover_url: "https://image.example/new.jpg",
  published_at: 1_797_778_478_000,
  navigate_url: "https://www.xiaohongshu.com/explore/6b27ec2d000000000b006029?xsec_token=ssr-note-token&xsec_source=pc_user",
});
assert.strictEqual(profileNotes[1].published_at, 1_795_162_112_000);
assert.strictEqual(
  profileNotes[1].navigate_url,
  "https://www.xiaohongshu.com/explore/6b0000000000000000000001?xsec_token=fallback-token&xsec_source=pc_user",
);

assert.deepStrictEqual(
  content._test.parseNoteHref("https://www.xiaohongshu.com/explore/6b27ec2d000000000b006029"),
  {
    noteId: "6b27ec2d000000000b006029",
    url: "https://www.xiaohongshu.com/explore/6b27ec2d000000000b006029",
  },
);
assert.deepStrictEqual(
  content._test.parseNoteHref("https://www.xiaohongshu.com/user/profile/target-user/6b27ec2d000000000b006029?xsec_token=link-token&xsec_source=pc_user&extra=drop"),
  {
    noteId: "6b27ec2d000000000b006029",
    url: "https://www.xiaohongshu.com/explore/6b27ec2d000000000b006029?xsec_token=link-token&xsec_source=pc_user",
  },
);
assert.strictEqual(content._test.parseNoteHref("https://www.xiaohongshu.com/user/profile/target-user"), null);

const merged = content._test.mergeNotes([
  {
    note_id: "n1",
    title: "SSR 标题",
    desc: "",
    cover_url: "https://image.example/ssr.jpg",
    published_at: 1_797_778_478_000,
    navigate_url: "https://www.xiaohongshu.com/explore/n1",
  },
  {
    note_id: "n1",
    title: "DOM 标题",
    desc: "详情正文",
    cover_url: "https://image.example/dom.jpg",
    published_at: 0,
    navigate_url: "https://www.xiaohongshu.com/explore/n1?xsec_token=link-token&xsec_source=pc_user",
  },
  {
    note_id: "n2",
    title: "",
    desc: "",
    cover_url: "",
    published_at: 0,
    navigate_url: "https://www.xiaohongshu.com/explore/n2",
  },
]);
assert.deepStrictEqual(merged.map((item) => item.note_id), ["n1", "n2"]);
assert.deepStrictEqual(merged[0], {
  note_id: "n1",
  title: "SSR 标题",
  desc: "详情正文",
  cover_url: "https://image.example/ssr.jpg",
  published_at: 1_797_778_478_000,
  navigate_url: "https://www.xiaohongshu.com/explore/n1?xsec_token=link-token&xsec_source=pc_user",
});
