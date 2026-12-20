const assert = require("assert");
const fs = require("fs");
const path = require("path");

const listeners = [];
const createdTabs = [];
const updatedTabs = [];
const fetchCalls = [];
const submittedPayloads = [];
const statusPayloads = [];
const storage = {};

global.chrome = {
  runtime: {
    onInstalled: { addListener: (fn) => listeners.push(fn) },
    onStartup: { addListener: (fn) => listeners.push(fn) },
    onMessage: { addListener: (fn) => listeners.push(fn) },
  },
  cookies: {
    getAll: async () => [],
  },
  alarms: {
    onAlarm: { addListener: (fn) => listeners.push(fn) },
    create: () => {},
  },
  tabs: {
    onUpdated: { addListener: (fn) => listeners.push(fn) },
    query: async () => [],
    create: async (options) => {
      createdTabs.push(options);
      return { id: 99, status: "complete", url: options.url };
    },
    get: async (tabId) => {
      if (tabId === 7) {
        return { id: 7, status: "complete", url: "https://t.10jqka.com.cn/" };
      }
      throw new Error("missing tab");
    },
    update: async (tabId, options) => {
      updatedTabs.push({ tabId, options });
      return { id: tabId, status: "complete", url: options.url };
    },
    sendMessage: () => {},
  },
  windows: {
    getAll: async () => [{ id: 1 }],
  },
  scripting: {
    executeScript: async () => {},
  },
  storage: {
    local: {
      get: async (key) => {
        if (typeof key === "string") {
          return { [key]: storage[key] };
        }
        return { ...storage };
      },
      set: async (values) => {
        Object.assign(storage, values);
      },
    },
  },
};

function jsonResponse(status, payload) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(payload),
    json: async () => payload,
  };
}

global.fetch = async (url, options = {}) => {
  fetchCalls.push({ url: String(url), options });
  return jsonResponse(200, {});
};

const background = require("../chrome-extension/background.js");

(async () => {
  assert(background._test, "background test hooks should be exported");

  const created = await background._test.prepareCollectorTab("user-1");

  assert.strictEqual(created.id, 99);
  assert.deepStrictEqual(createdTabs[0], {
    url: "https://t.10jqka.com.cn/lgt/user_page/?user_code=user-1",
    windowId: 1,
    active: false,
    pinned: true,
  });
  assert.strictEqual(storage.collectorTabId, 99);

  let createCalled = false;
  storage.collectorTabId = 7;
  global.chrome.tabs.create = async () => {
    createCalled = true;
    return { id: 8 };
  };

  const existing = await background._test.prepareCollectorTab("user-2");

  assert.strictEqual(existing.id, 7);
  assert.strictEqual(createCalled, false);
  assert.deepStrictEqual(updatedTabs[0], {
    tabId: 7,
    options: {
      url: "https://t.10jqka.com.cn/lgt/user_page/?user_code=user-2",
      active: false,
      pinned: true,
    },
  });

  fetchCalls.length = 0;
  global.fetch = async (url, options = {}) => {
    fetchCalls.push({ url: String(url), options });
    if (String(url).includes("/content/v2/get_by_uid")) {
      return jsonResponse(200, {
        status_code: 0,
        data: {
          contents: [{
            info: {
              id: "p1",
              ctime: 1_000,
              jump_url: "https://t.10jqka.com.cn/lgt/short_view/index.html?contentId=abc123",
            },
            abstract: { content: "list body" },
          }],
        },
      });
    }
    if (String(url).includes("/post/info/get")) {
      return jsonResponse(200, {
        status_code: 0,
        data: { post: { content: "detail body" } },
      });
    }
    return jsonResponse(404, { reason: "unexpected url" });
  };

  const directResult = await background._test.collectUserInBackground({
    user_code: "direct-user",
    page_size: 5,
  });

  assert.strictEqual(directResult.status, "ok");
  assert.strictEqual(directResult.contents[0].info.id, "p1");
  assert.strictEqual(directResult.contents[0]._detail.content, "detail body");
  assert.strictEqual(fetchCalls[0].url, "https://t.10jqka.com.cn/user_center/open/api/content/v2/get_by_uid");
  assert.strictEqual(fetchCalls[0].options.credentials, "include");
  assert.deepStrictEqual(JSON.parse(fetchCalls[0].options.body), {
    user_code: "direct-user",
    page: 1,
    page_size: 5,
  });

  createdTabs.length = 0;
  updatedTabs.length = 0;
  fetchCalls.length = 0;
  submittedPayloads.length = 0;
  statusPayloads.length = 0;
  global.fetch = async (url, options = {}) => {
    fetchCalls.push({ url: String(url), options });
    if (String(url).endsWith("/extension/jobs")) {
      return jsonResponse(200, {
        ok: true,
        jobs: [{
          user_code: "poll-user",
          user_name: "轮询用户",
          page_size: 5,
        }],
      });
    }
    if (String(url).endsWith("/extension/posts")) {
      submittedPayloads.push(JSON.parse(options.body));
      return jsonResponse(200, { ok: true, sent: 1 });
    }
    if (String(url).endsWith("/extension/status")) {
      statusPayloads.push(JSON.parse(options.body));
      return jsonResponse(200, { ok: true });
    }
    if (String(url).includes("/content/v2/get_by_uid")) {
      return jsonResponse(200, {
        status_code: 0,
        data: {
          contents: [{
            info: {
              id: "p1",
              ctime: 1_000,
              jump_url: "https://t.10jqka.com.cn/lgt/short_view/index.html?contentId=abc123",
            },
            abstract: { content: "list body" },
          }],
        },
      });
    }
    if (String(url).includes("/post/info/get")) {
      return jsonResponse(200, {
        status_code: 0,
        data: { post: { content: "detail body" } },
      });
    }
    return jsonResponse(404, { reason: "unexpected url" });
  };

  await background._test.pollJobs();

  assert.strictEqual(createdTabs.length, 0);
  assert.strictEqual(updatedTabs.length, 0);
  assert.strictEqual(submittedPayloads.length, 1);
  assert.strictEqual(submittedPayloads[0].user_code, "poll-user");
  assert.strictEqual(submittedPayloads[0].status, "ok");
  assert.match(statusPayloads.at(-1).message, /background 1, tab 0/);

  storage.wechatPairingCode = "pairing-code";
  let cookieQuery;
  global.chrome.cookies.getAll = async (query) => {
    cookieQuery = query;
    return [
      { name: "sid", value: "secret" },
      { name: "data_ticket", value: "value" },
    ];
  };
  let sessionUpdate;
  global.fetch = async (url, options = {}) => {
    if (String(url).endsWith("/wechat/session")) {
      sessionUpdate = { url: String(url), options };
      return jsonResponse(200, { ok: true });
    }
    return jsonResponse(404, { reason: "unexpected url" });
  };

  const syncResult = await background._test.syncWechatSessionFromTab({
    url: "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456",
  });

  assert.deepStrictEqual(syncResult, { ok: true });
  assert.deepStrictEqual(cookieQuery, {
    url: "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456",
  });
  assert.strictEqual(sessionUpdate.options.headers["X-OpenWatch-Pairing-Code"], "pairing-code");
  assert.deepStrictEqual(JSON.parse(sessionUpdate.options.body), {
    cookie: "sid=secret; data_ticket=value",
    token: "123456",
  });

  assert.strictEqual(
    background._test.canonicalXhsNoteUrl("note-1"),
    "https://www.xiaohongshu.com/explore/note-1",
  );
  assert.strictEqual(background._test.canonicalXhsNoteUrl(""), "");

  let xhsGetCount = 0;
  global.chrome.tabs.get = async (tabId) => {
    xhsGetCount += 1;
    return {
      id: tabId,
      status: "complete",
      url: xhsGetCount === 1
        ? "https://xhslink.cn/o/share-page"
        : "https://www.xiaohongshu.com/user/profile/target-user",
    };
  };
  const redirected = await background._test.waitForXhsPage({ id: 44, status: "complete", url: "https://xhslink.cn/o/share-page" });
  assert.strictEqual(redirected.url, "https://www.xiaohongshu.com/user/profile/target-user");

  assert.deepStrictEqual(
    background._test.notesWithXhsDetailLink([
      { note_id: "with-token", navigate_url: "https://www.xiaohongshu.com/explore/with-token?xsec_token=temporary" },
      { note_id: "without-token", navigate_url: "" },
    ]),
    [{ note_id: "with-token", navigate_url: "https://www.xiaohongshu.com/explore/with-token?xsec_token=temporary" }],
  );

  const rotated = background._test.rotateXhsDetailCandidates([
    { note_id: "newest", published_at: 3, navigate_url: "https://www.xiaohongshu.com/explore/newest?xsec_token=temporary" },
    { note_id: "middle", published_at: 2, navigate_url: "https://www.xiaohongshu.com/explore/middle?xsec_token=temporary" },
    { note_id: "oldest", published_at: 1, navigate_url: "https://www.xiaohongshu.com/explore/oldest?xsec_token=temporary" },
  ], 2, 2);
  assert.deepStrictEqual(rotated.notes.map((note) => note.note_id), ["oldest", "newest"]);
  assert.strictEqual(rotated.nextCursor, 1);

  assert.strictEqual(
    background._test.isXhsProfileUrlForUser(
      "https://www.xiaohongshu.com/user/profile/target-user?xsec_token=temporary",
      "target-user",
    ),
    true,
  );
  assert.strictEqual(
    background._test.isXhsProfileUrlForUser(
      "https://www.xiaohongshu.com/user/profile/target-user",
      "target-user",
    ),
    false,
  );

  assert.strictEqual(
    background._test.weiboProfileUrl("5484614914"),
    "https://m.weibo.cn/u/5484614914",
  );
  assert.strictEqual(
    background._test.isWeiboProfileUrlForUser("https://m.weibo.cn/u/5484614914", "5484614914"),
    true,
  );
  assert.strictEqual(
    background._test.isWeiboLoginRedirectForUser(
      "https://passport.weibo.com/sso/signin?url=https%3A%2F%2Fm.weibo.cn%2Fu%2F5484614914",
      "5484614914",
    ),
    true,
  );

  const source = fs.readFileSync(path.join(__dirname, "../chrome-extension/background.js"), "utf8");
  const collectXhsJobBody = source.slice(source.indexOf("async function collectXhsJob"), source.indexOf("async function reportXhsStatus"));
  assert.ok(!collectXhsJobBody.includes("prepareXhsDetailCollectorTab()"), "XHS must reuse its fixed profile tab instead of opening a second detail tab");
})();
