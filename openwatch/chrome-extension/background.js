const BRIDGE_BASE = "http://127.0.0.1:18765";
const POLL_ALARM = "ths-monitor-poll";
const THS_HOME = "https://t.10jqka.com.cn/";
const COLLECTOR_TAB_KEY = "collectorTabId";
const THS_MONITOR_CONTENT_API = "https://t.10jqka.com.cn/user_center/open/api/content/v2/get_by_uid";
const THS_MONITOR_POST_DETAIL_API = "https://t.10jqka.com.cn/lgt/post/open/api/post/info/get";
const WECHAT_HOME = "https://mp.weixin.qq.com/";
const WECHAT_SESSION_BRIDGE = "http://127.0.0.1:18766/wechat/session";
const WECHAT_PAIRING_CODE_KEY = "wechatPairingCode";
const XHS_BRIDGE_BASE = "http://127.0.0.1:18767";
const XHS_POLL_ALARM = "openwatch-xhs-poll";
const XHS_HOME = "https://www.xiaohongshu.com/";
const XHS_PROFILE_COLLECTOR_TAB_KEY = "xhsProfileCollectorTabId";
const XHS_DETAIL_COLLECTOR_TAB_KEY = "xhsDetailCollectorTabId";
const XHS_LATEST_NOTE_LIMIT = 2;
const WEIBO_BRIDGE_BASE = "http://127.0.0.1:18768";
const WEIBO_POLL_ALARM = "openwatch-weibo-poll";
const WEIBO_COLLECTOR_TAB_KEY = "weiboCollectorTabId";
const DOUYIN_BRIDGE_BASE = "http://127.0.0.1:18769";
const DOUYIN_POLL_ALARM = "openwatch-douyin-poll";
const DOUYIN_HOME = "https://www.douyin.com/";
const DOUYIN_COLLECTOR_TAB_KEY = "douyinCollectorTabId";
let pollInFlight = false;
let xhsPollInFlight = false;
let weiboPollInFlight = false;
let douyinPollInFlight = false;

chrome.runtime.onInstalled.addListener(() => {
  schedulePolling();
  pollJobs();
  scheduleXhsPolling();
  pollXhsJobs();
  scheduleWeiboPolling();
  pollWeiboJobs();
  scheduleDouyinPolling();
  pollDouyinJobs();
});

chrome.runtime.onStartup.addListener(() => {
  schedulePolling();
  pollJobs();
  scheduleXhsPolling();
  pollXhsJobs();
  scheduleWeiboPolling();
  pollWeiboJobs();
  scheduleDouyinPolling();
  pollDouyinJobs();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === POLL_ALARM) {
    pollJobs();
  }
  if (alarm.name === XHS_POLL_ALARM) {
    pollXhsJobs();
  }
  if (alarm.name === WEIBO_POLL_ALARM) {
    pollWeiboJobs();
  }
  if (alarm.name === DOUYIN_POLL_ALARM) {
    pollDouyinJobs();
  }
});

chrome.tabs.onUpdated.addListener((_tabId, changeInfo, tab) => {
  if (changeInfo.status === "complete" && isWechatTab(tab)) {
    syncWechatSessionFromTab(tab).catch(() => {});
  }
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || message.type === "GET_STATUS") {
    getStatus().then(sendResponse);
    return true;
  }

  if (message.type === "RUN_NOW") {
    Promise.all([pollJobs(), pollXhsJobs(), pollDouyinJobs()]).then(() => sendResponse({ ok: true }));
    return true;
  }

  if (message.type === "OPEN_THS_TAB") {
    openThsTab().then(sendResponse);
    return true;
  }

  if (message.type === "SAVE_WECHAT_PAIRING_CODE") {
    saveWechatPairingCode(message.pairingCode).then(sendResponse);
    return true;
  }

  if (message.type === "SYNC_WECHAT_SESSION") {
    syncWechatSessionFromOpenTab().then(sendResponse);
    return true;
  }

  return false;
});

function schedulePolling() {
  chrome.alarms.create(POLL_ALARM, {
    delayInMinutes: 0.1,
    periodInMinutes: 0.5,
  });
}

function scheduleXhsPolling() {
  chrome.alarms.create(XHS_POLL_ALARM, {
    delayInMinutes: 0.2,
    periodInMinutes: 0.5,
  });
}

function scheduleWeiboPolling() {
  chrome.alarms.create(WEIBO_POLL_ALARM, {
    delayInMinutes: 0.3,
    periodInMinutes: 0.5,
  });
}

function scheduleDouyinPolling() {
  chrome.alarms.create(DOUYIN_POLL_ALARM, {
    delayInMinutes: 0.4,
    periodInMinutes: 0.5,
  });
}

function isWechatTab(tab) {
  return String(tab && tab.url || "").startsWith(WECHAT_HOME);
}

function extractWechatToken(url) {
  try {
    return new URL(String(url || "")).searchParams.get("token") || "";
  } catch (_error) {
    return "";
  }
}

async function saveWechatPairingCode(pairingCode) {
  const value = String(pairingCode || "").trim();
  if (!value || value.length > 128) {
    return { ok: false, reason: "invalid_pairing_code" };
  }
  await chrome.storage.local.set({ [WECHAT_PAIRING_CODE_KEY]: value });
  return { ok: true };
}

async function syncWechatSessionFromOpenTab() {
  const tabs = await chrome.tabs.query({ url: "https://mp.weixin.qq.com/*" });
  const tab = tabs.find((item) => extractWechatToken(item.url));
  if (!tab) {
    return { ok: false, reason: "wechat_tab_with_token_not_found" };
  }
  return syncWechatSessionFromTab(tab);
}

async function syncWechatSessionFromTab(tab) {
  const token = extractWechatToken(tab && tab.url);
  if (!token) {
    return { ok: false, reason: "wechat_token_not_found" };
  }
  const pairingCode = (await chrome.storage.local.get(WECHAT_PAIRING_CODE_KEY))[WECHAT_PAIRING_CODE_KEY];
  if (!pairingCode) {
    return { ok: false, reason: "wechat_not_paired" };
  }
  const cookies = await chrome.cookies.getAll({ url: tab.url });
  const cookie = cookies
    .filter((item) => item && item.name && item.value)
    .map((item) => `${item.name}=${item.value}`)
    .join("; ");
  if (!cookie) {
    return { ok: false, reason: "wechat_cookie_not_found" };
  }

  let response;
  try {
    response = await fetch(WECHAT_SESSION_BRIDGE, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-OpenWatch-Pairing-Code": pairingCode,
      },
      body: JSON.stringify({ cookie, token }),
    });
  } catch (_error) {
    return { ok: false, reason: "wechat_bridge_offline" };
  }

  let result = {};
  try {
    result = await response.json();
  } catch (_error) {
    return { ok: false, reason: "wechat_bridge_invalid_response" };
  }
  return response.ok && result.ok ? { ok: true } : { ok: false, reason: result.reason || "wechat_session_rejected" };
}

async function pollJobs() {
  if (pollInFlight) {
    const status = {
      state: "busy",
      message: "previous poll still running",
      checkedAt: Date.now(),
    };
    await updateStatus(status);
    await reportStatus(status);
    return;
  }

  pollInFlight = true;
  try {
    await runPollJobs();
  } finally {
    pollInFlight = false;
  }
}

async function runPollJobs() {
  await updateStatus({ state: "checking", message: "checking local bridge" });
  await reportStatus({ state: "checking", message: "checking local bridge" });

  let payload;
  try {
    payload = await fetchJson(`${BRIDGE_BASE}/extension/jobs`);
  } catch (error) {
    const status = {
      state: "offline",
      message: `local bridge offline: ${error.message}`,
      checkedAt: Date.now(),
    };
    await updateStatus(status);
    await reportStatus(status);
    return;
  }

  const jobs = Array.isArray(payload.jobs) ? payload.jobs : [];
  if (!jobs.length) {
    const status = {
      state: "idle",
      message: "no due users",
      checkedAt: Date.now(),
    };
    await updateStatus(status);
    await reportStatus(status);
    return;
  }

  let sent = 0;
  const sourceCounts = {
    background: 0,
    tab: 0,
  };
  for (const job of jobs) {
    const result = await collectJob(job);
    await submitResult({
      user_code: job.user_code,
      ...result,
    });
    if (result.status === "ok") {
      sent += 1;
      if (result.collector_source === "background") {
        sourceCounts.background += 1;
      } else if (result.collector_source === "tab") {
        sourceCounts.tab += 1;
      }
    }
  }

  const status = {
    state: "ok",
    message: `collected ${sent}/${jobs.length} (background ${sourceCounts.background}, tab ${sourceCounts.tab})`,
    checkedAt: Date.now(),
    dueJobs: jobs.length,
  };
  await updateStatus(status);
  await reportStatus(status);
}

async function collectJob(job) {
  const backgroundResult = await collectUserInBackground(job);
  if (backgroundResult.status === "ok") {
    return {
      ...backgroundResult,
      collector_source: "background",
    };
  }

  await reportStatus({
    state: "background_collect_failed",
    message: `${job.user_name || job.user_code}: ${backgroundResult.reason || backgroundResult.status}`,
    checkedAt: Date.now(),
  });

  const tabResult = await collectInTabWithRetry(job);
  if (tabResult.status === "ok") {
    return {
      ...tabResult,
      collector_source: "tab",
      background_status: backgroundResult.status,
    };
  }

  return {
    ...tabResult,
    collector_source: "tab",
    background_status: backgroundResult.status,
    background_reason: backgroundResult.reason,
  };
}

async function findThsTab() {
  const tabs = await chrome.tabs.query({
    url: "https://t.10jqka.com.cn/*",
  });
  return tabs[0] || null;
}

async function prepareCollectorTab(userCode) {
  const targetUrl = userPageUrl(userCode);
  let tab = await getStoredCollectorTab();

  if (!tab) {
    tab = await findThsTab();
  }

  if (!tab) {
    const windowId = await getCollectorWindowId();
    if (!windowId) {
      throw new Error("no normal Chrome window available for collector tab");
    }
    await reportStatus({
      state: "opening_tab",
      message: "opening silent THS collector tab",
      checkedAt: Date.now(),
    });
    tab = await chrome.tabs.create({
      url: targetUrl,
      windowId,
      active: false,
      pinned: true,
    });
    await chrome.storage.local.set({ [COLLECTOR_TAB_KEY]: tab.id });
    return await waitForTabReady(tab);
  }

  await chrome.storage.local.set({ [COLLECTOR_TAB_KEY]: tab.id });
  if (!sameUrlWithoutHash(tab.url || "", targetUrl)) {
    tab = await chrome.tabs.update(tab.id, {
      url: targetUrl,
      active: false,
      pinned: true,
    });
  }
  return await waitForTabReady(tab);
}

async function getCollectorWindowId() {
  const windows = await chrome.windows.getAll({
    windowTypes: ["normal"],
  });
  return windows.length ? windows[0].id : null;
}

async function getStoredCollectorTab() {
  const data = await chrome.storage.local.get(COLLECTOR_TAB_KEY);
  const tabId = data[COLLECTOR_TAB_KEY];
  if (!tabId || !chrome.tabs.get) {
    return null;
  }

  try {
    const tab = await chrome.tabs.get(tabId);
    if (tab && String(tab.url || "").startsWith(THS_HOME)) {
      return tab;
    }
  } catch (_error) {
    await chrome.storage.local.set({ [COLLECTOR_TAB_KEY]: null });
  }
  return null;
}

async function getOrCreateThsTab() {
  return await prepareCollectorTab("");
}

function userPageUrl(userCode) {
  if (!userCode) {
    return THS_HOME;
  }
  return `${THS_HOME}lgt/user_page/?user_code=${encodeURIComponent(userCode)}`;
}

function sameUrlWithoutHash(left, right) {
  return String(left || "").split("#")[0] === String(right || "").split("#")[0];
}

async function createDetachedThsTab(url = THS_HOME) {
  return await chrome.tabs.create({
    url,
    active: false,
    pinned: true,
  });
}

async function openThsTab() {
  const existing = await findThsTab();
  if (existing) {
    return { ok: true, tabId: existing.id, reused: true };
  }

  const tab = await getOrCreateThsTab();
  return { ok: true, tabId: tab.id, reused: false };
}

async function waitForTabReady(tab) {
  if (!tab || !tab.id) {
    throw new Error("missing THS tab");
  }

  let current = tab;
  for (let i = 0; i < 30; i += 1) {
    if (!current.status || current.status === "complete") {
      return current;
    }
    await delay(500);
    if (chrome.tabs.get) {
      current = await chrome.tabs.get(tab.id);
    }
  }
  return current;
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function collectInTab(tabId, job) {
  try {
    await ensureContentScript(tabId);
    return await sendTabMessage(tabId, {
      type: "THS_COLLECT_USER",
      job,
    });
  } catch (error) {
    return {
      status: "tab_error",
      reason: error.message,
    };
  }
}

async function collectInTabWithRetry(job) {
  let tab;
  try {
    tab = await prepareCollectorTab(job.user_code);
  } catch (error) {
    return {
      status: "tab_unavailable",
      reason: error.message,
    };
  }

  let result = await collectInTab(tab.id, job);
  if (result.status === "ok" || !isRecoverableTabError(result.reason)) {
    return result;
  }

  await resetCollectorTab(tab.id);
  await delay(500);

  try {
    tab = await prepareCollectorTab(job.user_code);
  } catch (error) {
    return {
      status: "tab_unavailable",
      reason: error.message,
      first_reason: result.reason,
    };
  }

  const retryResult = await collectInTab(tab.id, job);
  if (retryResult.status !== "ok" && result.reason) {
    retryResult.first_reason = result.reason;
  }
  return retryResult;
}

function isRecoverableTabError(reason) {
  return /error page|back\/forward cache|receiving end does not exist|could not establish connection/i.test(String(reason || ""));
}

async function resetCollectorTab(tabId) {
  if (!tabId || !chrome.tabs.reload) {
    await chrome.storage.local.set({ [COLLECTOR_TAB_KEY]: null });
    return;
  }

  try {
    await chrome.tabs.reload(tabId, { bypassCache: true });
    await chrome.storage.local.set({ [COLLECTOR_TAB_KEY]: tabId });
  } catch (_error) {
    await chrome.storage.local.set({ [COLLECTOR_TAB_KEY]: null });
  }
}

async function collectUserInBackground(job) {
  const payload = {
    user_code: job.user_code,
    page: 1,
    page_size: job.page_size || 20,
  };

  let response;
  let text;
  try {
    response = await fetch(THS_MONITOR_CONTENT_API, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
    });
    text = await response.text();
  } catch (error) {
    return {
      status: "network_error",
      reason: error.message,
    };
  }

  if (!response.ok) {
    return {
      status: isNginxForbidden(response.status, text) ? "rate_limited" : "http_error",
      status_code: response.status,
      reason: String(text || "").slice(0, 180),
    };
  }

  let data;
  try {
    data = JSON.parse(text);
  } catch (_error) {
    return {
      status: "invalid_json",
      reason: String(text || "").slice(0, 180),
    };
  }

  if (data.status_code !== 0) {
    return {
      status: "api_error",
      reason: data.status_msg || "unknown api error",
    };
  }

  const contents = data.data && Array.isArray(data.data.contents) ? data.data.contents : [];
  await enrichNeededPosts(job, contents);

  return {
    status: "ok",
    contents,
    fetched_at: Date.now(),
  };
}

function isNginxForbidden(status, text) {
  return status === 403 && String(text || "").toLowerCase().includes("nginx forbidden");
}

async function enrichNeededPosts(job, contents) {
  const posts = postsNeedingDetail(job, contents);
  for (const post of posts) {
    try {
      await enrichPost(post);
    } catch (_error) {
      // Detail enrichment is best-effort. The local monitor can still notify
      // with list content when a detail endpoint fails.
    }
  }
}

function postsNeedingDetail(job, contents) {
  if (!contents.length) {
    return [];
  }

  const latestId = contents[0] && contents[0].info && contents[0].info.id;
  if (latestId && job.last_seen_post_id && latestId === job.last_seen_post_id) {
    return [];
  }

  if (!job.last_sent_post_id) {
    return [contents[0]];
  }

  const posts = [];
  for (const post of contents) {
    const postId = post && post.info && post.info.id;
    if (!postId || postId === job.last_sent_post_id) {
      break;
    }
    posts.push(post);
  }
  return posts;
}

async function enrichPost(post) {
  const info = post.info || {};
  if (info.type === "article") {
    const detail = await fetchArticleDetail(info.pc_jump_url || info.jump_url || "");
    if (detail) {
      post._detail = detail;
    }
    return;
  }

  const contentId = extractContentId(info.jump_url || info.pc_jump_url || "");
  if (!contentId) {
    return;
  }

  const url = `${THS_MONITOR_POST_DETAIL_API}?content_id=${encodeURIComponent(contentId)}`;
  const response = await fetch(url, {
    method: "GET",
    credentials: "include",
  });
  if (!response.ok) {
    return;
  }

  const data = await response.json();
  const detail = data && data.data && data.data.post;
  if (data.status_code === 0 && detail) {
    post._detail = detail;
  }
}

async function fetchArticleDetail(articleUrl) {
  if (!articleUrl) {
    return null;
  }

  const response = await fetch(articleUrl, {
    method: "GET",
    credentials: "include",
  });
  if (!response.ok) {
    return null;
  }

  const html = await response.text();
  const content = extractPostTextMainContent(html);
  if (!content) {
    return null;
  }

  const imageUrls = [];
  for (const match of content.matchAll(/<img\b[^>]*\bsrc=["']([^"']+)["']/gi)) {
    imageUrls.push({ url: normalizeUrl(match[1]) });
  }

  return {
    content,
    ext: {
      att_share: {
        display_info: {
          images: imageUrls,
        },
      },
    },
  };
}

function extractPostTextMainContent(html) {
  const match = String(html || "").match(/<div\b[^>]*class=["'][^"']*\bpost-text-main\b[^"']*["'][^>]*>([\s\S]*?)<\/div>/i);
  return match ? match[1].trim() : "";
}

function extractContentId(url) {
  const value = String(url || "");
  const queryMatch = value.match(/[?&]contentId=([a-z0-9]+)/i);
  if (queryMatch) {
    return queryMatch[1];
  }
  const pathMatch = value.match(/contentId[_/=]([a-z0-9]+)/i);
  return pathMatch ? pathMatch[1] : "";
}

function normalizeUrl(url) {
  if (url.startsWith("//")) {
    return `https:${url}`;
  }
  return url;
}

async function ensureContentScript(tabId) {
  try {
    await sendTabMessage(tabId, { type: "THS_MONITOR_PING" });
    return;
  } catch (_error) {
    await chrome.scripting.executeScript({
      target: { tabId },
      files: ["content.js"],
    });
    await sendTabMessage(tabId, { type: "THS_MONITOR_PING" });
  }
}

function sendTabMessage(tabId, message) {
  return new Promise((resolve, reject) => {
    chrome.tabs.sendMessage(tabId, message, (response) => {
      const error = chrome.runtime.lastError;
      if (error) {
        reject(new Error(error.message));
        return;
      }
      resolve(response || { status: "empty_response" });
    });
  });
}

async function submitResult(payload) {
  try {
    await fetchJson(`${BRIDGE_BASE}/extension/posts`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
    });
  } catch (error) {
    const status = {
      state: "submit_failed",
      message: error.message,
      checkedAt: Date.now(),
    };
    await updateStatus(status);
    await reportStatus(status);
  }
}

async function reportStatus(status) {
  try {
    await fetch(`${BRIDGE_BASE}/extension/status`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(status),
    });
  } catch (_error) {
    // Best effort only. When the bridge is down, Chrome storage still keeps
    // the status for the popup.
  }
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  const text = await response.text();
  let data = {};
  if (text) {
    data = JSON.parse(text);
  }
  if (!response.ok) {
    throw new Error(data.reason || data.message || `HTTP ${response.status}`);
  }
  return data;
}

function canonicalXhsNoteUrl(noteId) {
  const value = String(noteId || "").trim();
  return value ? `${XHS_HOME}explore/${encodeURIComponent(value)}` : "";
}

async function pollXhsJobs() {
  if (xhsPollInFlight) {
    return;
  }
  xhsPollInFlight = true;
  try {
    const payload = await fetchJson(`${XHS_BRIDGE_BASE}/xhs/jobs`);
    const jobs = Array.isArray(payload.jobs) ? payload.jobs : [];
    for (const job of jobs) {
      const result = await collectXhsJob(job);
      await submitXhsResult({ user_id: job.user_id, ...result });
    }
  } catch (_error) {
    // The bridge can start after Chrome. The next 30-second alarm retries.
  } finally {
    xhsPollInFlight = false;
  }
}

function isXhsUrl(url) {
  return String(url || "").startsWith(XHS_HOME) || String(url || "").startsWith("https://xhslink.cn/");
}

function isXhsProfileUrlForUser(url, userId) {
  try {
    const value = new URL(String(url || ""));
    return (
      value.origin === "https://www.xiaohongshu.com"
      && value.pathname === `/user/profile/${encodeURIComponent(String(userId || ""))}`
      && Boolean(value.searchParams.get("xsec_token"))
    );
  } catch (_error) {
    return false;
  }
}

async function findXhsProfileTab(userId) {
  const tabs = await chrome.tabs.query({ url: "https://www.xiaohongshu.com/user/profile/*" });
  return tabs.find((tab) => tab.active && isXhsProfileUrlForUser(tab.url, userId))
    || tabs.find((tab) => !tab.pinned && isXhsProfileUrlForUser(tab.url, userId))
    || tabs.find((tab) => isXhsProfileUrlForUser(tab.url, userId))
    || null;
}

async function getStoredXhsProfileCollectorTab() {
  const data = await chrome.storage.local.get(XHS_PROFILE_COLLECTOR_TAB_KEY);
  const tabId = data[XHS_PROFILE_COLLECTOR_TAB_KEY];
  if (!tabId || !chrome.tabs.get) {
    return null;
  }
  try {
    const tab = await chrome.tabs.get(tabId);
    return isXhsUrl(tab && tab.url) ? tab : null;
  } catch (_error) {
    await chrome.storage.local.set({ [XHS_PROFILE_COLLECTOR_TAB_KEY]: null });
    return null;
  }
}

async function prepareXhsCollectorTab(profileUrl, userId) {
  const sourceTab = await findXhsProfileTab(userId);
  const sourceUrl = sourceTab && sourceTab.url || profileUrl;
  let tab = await getStoredXhsProfileCollectorTab();
  if (tab && sameUrlWithoutHash(tab.url || "", sourceUrl)) {
    await chrome.tabs.reload(tab.id);
    return waitForXhsPage(await chrome.tabs.get(tab.id));
  }
  const windowId = await getCollectorWindowId();
  if (!windowId) {
    throw new Error("no normal Chrome window available for XHS collector tab");
  }
  if (tab) {
    tab = await chrome.tabs.update(tab.id, { url: sourceUrl, active: false, pinned: true });
  } else {
    tab = await chrome.tabs.create({ url: sourceUrl, windowId, active: false, pinned: true });
  }
  await chrome.storage.local.set({ [XHS_PROFILE_COLLECTOR_TAB_KEY]: tab.id });
  return waitForXhsPage(tab);
}

async function prepareXhsDetailCollectorTab() {
  const data = await chrome.storage.local.get(XHS_DETAIL_COLLECTOR_TAB_KEY);
  const storedId = data[XHS_DETAIL_COLLECTOR_TAB_KEY];
  if (storedId) {
    try {
      const tab = await chrome.tabs.get(storedId);
      if (isXhsUrl(tab && tab.url)) {
        return tab;
      }
    } catch (_error) {
      // A closed collector tab is recreated below.
    }
  }
  const windowId = await getCollectorWindowId();
  if (!windowId) {
    throw new Error("no normal Chrome window available for XHS detail collector tab");
  }
  const tab = await chrome.tabs.create({ url: XHS_HOME, windowId, active: false, pinned: true });
  await chrome.storage.local.set({ [XHS_DETAIL_COLLECTOR_TAB_KEY]: tab.id });
  return tab;
}

async function closeStoredXhsDetailCollectorTab() {
  const data = await chrome.storage.local.get(XHS_DETAIL_COLLECTOR_TAB_KEY);
  const tabId = data[XHS_DETAIL_COLLECTOR_TAB_KEY];
  if (tabId && chrome.tabs.remove) {
    try {
      await chrome.tabs.remove(tabId);
    } catch (_error) {
      // The tab may already have been closed by the user.
    }
  }
  await chrome.storage.local.set({ [XHS_DETAIL_COLLECTOR_TAB_KEY]: null });
}

async function waitForXhsPage(tab) {
  if (!tab || !tab.id) {
    throw new Error("missing XHS tab");
  }
  let current = tab;
  for (let index = 0; index < 30; index += 1) {
    if (isXhsUrl(current.url) && String(current.url || "").startsWith(XHS_HOME) && (
      !current.status || current.status === "complete" || index >= 2
    )) {
      return current;
    }
    await delay(500);
    current = await chrome.tabs.get(tab.id);
  }
  throw new Error("XHS share link did not redirect to profile page");
}

async function ensureXhsContentScript(tabId) {
  try {
    await sendTabMessage(tabId, { type: "XHS_COLLECT_PROFILE" });
    return;
  } catch (_error) {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["xhs_hook.js"], world: "MAIN" });
    await chrome.scripting.executeScript({ target: { tabId }, files: ["xhs_content.js"] });
  }
}

async function sendXhsTabMessage(tabId, message) {
  await ensureXhsContentScript(tabId);
  return sendTabMessage(tabId, message);
}

function safeXhsNote(note) {
  return {
    note_id: String(note && note.note_id || ""),
    title: String(note && note.title || ""),
    desc: String(note && note.desc || ""),
    cover_url: String(note && note.cover_url || ""),
    published_at: Number(note && note.published_at) || 0,
  };
}

function notesWithXhsDetailLink(notes) {
  return (notes || []).filter((note) => {
    const url = String(note && note.navigate_url || "");
    return url.startsWith(`${XHS_HOME}explore/`) && /[?&]xsec_token=/.test(url);
  });
}

function latestXhsNotes(notes, limit = XHS_LATEST_NOTE_LIMIT) {
  return (notes || [])
    .filter((note) => note && note.note_id)
    .sort((left, right) => Number(right.published_at || 0) - Number(left.published_at || 0))
    .slice(0, Math.max(0, limit));
}

async function collectXhsJob(job) {
  let tab;
  try {
    tab = await prepareXhsCollectorTab(job.profile_url, job.user_id);
    await closeStoredXhsDetailCollectorTab();
    const profile = await sendXhsTabMessage(tab.id, { type: "XHS_COLLECT_PROFILE" });
    if (!profile || profile.status !== "ok") {
      await reportXhsStatus("profile_failed", 0, 0);
      return { status: "profile_error", reason: profile && profile.reason || "profile_collection_failed" };
    }
    const notes = latestXhsNotes(profile.notes);
    await reportXhsStatus("profile_collected", notes.length, 0, profile.response_note_count, profile.dom_note_count);
    const comments = [];
    const detailDiagnostics = { response_count: 0, matched_count: 0, body_count: 0, html_note_count: 0, html_body_count: 0 };
    const detailCandidates = notesWithXhsDetailLink(notes);
    for (const note of detailCandidates) {
      const navigateUrl = note.navigate_url;
      await sendXhsTabMessage(tab.id, { type: "XHS_RESET_CAPTURE" });
      tab = await chrome.tabs.update(tab.id, { url: navigateUrl, active: false, pinned: true });
      tab = await waitForXhsPage(tab);
      const detail = await sendXhsTabMessage(tab.id, {
        type: "XHS_COLLECT_NOTE",
        user_id: job.user_id,
        note: safeXhsNote(note),
      });
      if (detail && detail.detail) {
        Object.assign(note, detail.detail);
      }
      for (const key of Object.keys(detailDiagnostics)) {
        detailDiagnostics[key] += Number(detail && detail.diagnostics && detail.diagnostics[key] || 0);
      }
      if (detail && detail.status === "ok" && Array.isArray(detail.comments)) {
        comments.push(...detail.comments);
      }
    }
    await reportXhsStatus("snapshot_collected", notes.length, comments.length, undefined, undefined, detailDiagnostics);
    return { status: "ok", notes: notes.map(safeXhsNote), comments };
  } catch (error) {
    await reportXhsStatus("collection_failed", 0, 0);
    return { status: "tab_error", reason: error && error.message || "xhs_collection_failed" };
  } finally {
    if (tab && tab.id && job.profile_url) {
      try {
        await chrome.tabs.update(tab.id, { url: job.profile_url, active: false, pinned: true });
      } catch (_error) {
        // The user may have closed the fixed collector tab while a job ran.
      }
    }
  }
}

async function reportXhsStatus(state, noteCount, commentCount, responseNoteCount, domNoteCount, detailDiagnostics) {
  try {
    const payload = { state, note_count: noteCount, comment_count: commentCount };
    if (Number.isFinite(responseNoteCount)) {
      payload.response_note_count = responseNoteCount;
    }
    if (Number.isFinite(domNoteCount)) {
      payload.dom_note_count = domNoteCount;
    }
    if (detailDiagnostics) {
      payload.detail_response_count = detailDiagnostics.response_count;
      payload.detail_matched_count = detailDiagnostics.matched_count;
      payload.detail_body_count = detailDiagnostics.body_count;
      payload.html_note_count = detailDiagnostics.html_note_count;
      payload.html_body_count = detailDiagnostics.html_body_count;
    }
    await fetchJson(`${XHS_BRIDGE_BASE}/xhs/status`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (_error) {
    // Status is diagnostic only. Collection retry remains governed by the bridge.
  }
}

async function submitXhsResult(payload) {
  try {
    await fetchJson(`${XHS_BRIDGE_BASE}/xhs/snapshot`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (_error) {
    // The local bridge owns dedupe; an unsuccessful submission is retried on
    // its next due job without retaining browser session data in the extension.
  }
}

function weiboProfileUrl(uid) {
  return `https://m.weibo.cn/u/${encodeURIComponent(String(uid || ""))}`;
}

function isWeiboProfileUrlForUser(url, uid) {
  try {
    const value = new URL(String(url || ""));
    return value.origin === "https://m.weibo.cn"
      && value.pathname === `/u/${encodeURIComponent(String(uid || ""))}`;
  } catch (_error) {
    return false;
  }
}

function isWeiboLoginRedirectForUser(url, uid) {
  try {
    const value = new URL(String(url || ""));
    if (value.origin !== "https://passport.weibo.com" || value.pathname !== "/sso/signin") {
      return false;
    }
    return isWeiboProfileUrlForUser(value.searchParams.get("url"), uid);
  } catch (_error) {
    return false;
  }
}

async function findWeiboProfileTab(uid) {
  const tabs = await chrome.tabs.query({ url: "https://m.weibo.cn/u/*" });
  return tabs.find((tab) => isWeiboProfileUrlForUser(tab && tab.url, uid)) || null;
}

async function closeStaleWeiboLoginRedirects(uid) {
  const tabs = await chrome.tabs.query({ url: "https://passport.weibo.com/sso/signin*" });
  const staleTabIds = tabs
    .filter((tab) => isWeiboLoginRedirectForUser(tab && tab.url, uid))
    .map((tab) => tab.id)
    .filter(Boolean);
  if (staleTabIds.length && chrome.tabs.remove) {
    await chrome.tabs.remove(staleTabIds);
  }
}

async function getStoredWeiboCollectorTab() {
  const data = await chrome.storage.local.get(WEIBO_COLLECTOR_TAB_KEY);
  const tabId = data[WEIBO_COLLECTOR_TAB_KEY];
  if (!tabId || !chrome.tabs.get) return null;
  try {
    const tab = await chrome.tabs.get(tabId);
    return String(tab && tab.url || "").startsWith("https://m.weibo.cn/") ? tab : null;
  } catch (_error) {
    await chrome.storage.local.set({ [WEIBO_COLLECTOR_TAB_KEY]: null });
    return null;
  }
}

async function prepareWeiboCollectorTab(uid) {
  const url = weiboProfileUrl(uid);
  let tab = await getStoredWeiboCollectorTab();
  if (!tab) {
    tab = await findWeiboProfileTab(uid);
  }
  if (!tab) {
    const windowId = await getCollectorWindowId();
    if (!windowId) throw new Error("no normal Chrome window available for Weibo collector tab");
    tab = await chrome.tabs.create({ url, windowId, active: false, pinned: true });
  } else if (!sameUrlWithoutHash(tab.url || "", url)) {
    tab = await chrome.tabs.update(tab.id, { url, active: false, pinned: true });
  }
  await chrome.storage.local.set({ [WEIBO_COLLECTOR_TAB_KEY]: tab.id });
  await closeStaleWeiboLoginRedirects(uid);
  return waitForTabReady(tab);
}

async function ensureWeiboContentScript(tabId) {
  try {
    await sendTabMessage(tabId, { type: "WEIBO_PING" });
  } catch (_error) {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["weibo_content.js"] });
  }
}

async function collectWeiboJob(job) {
  try {
    const tab = await prepareWeiboCollectorTab(job.uid);
    await ensureWeiboContentScript(tab.id);
    return await sendTabMessage(tab.id, { type: "WEIBO_COLLECT_USER", uid: job.uid });
  } catch (error) {
    return { status: "error", reason: error && error.message || "weibo_collection_failed", posts: [] };
  }
}

async function reportWeiboStatus(state, postCount = 0) {
  try {
    await fetchJson(`${WEIBO_BRIDGE_BASE}/weibo/status`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ state, post_count: Math.max(0, Number(postCount) || 0) }),
    });
  } catch (_error) {
    // A future polling cycle retries after the local bridge is reachable.
  }
}

async function pollWeiboJobs() {
  if (weiboPollInFlight) return;
  weiboPollInFlight = true;
  try {
    const payload = await fetchJson(`${WEIBO_BRIDGE_BASE}/weibo/jobs`);
    const jobs = Array.isArray(payload.jobs) ? payload.jobs : [];
    for (const job of jobs) {
      const result = await collectWeiboJob(job);
      if (result && result.status === "ok") {
        await reportWeiboStatus("collected", Array.isArray(result.posts) ? result.posts.length : 0);
        try {
          await fetchJson(`${WEIBO_BRIDGE_BASE}/weibo/snapshot`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ uid: job.uid, posts: result.posts || [] }),
          });
        } catch (_error) {
          await reportWeiboStatus("snapshot_failed");
        }
      } else {
        await reportWeiboStatus("collection_failed");
      }
    }
  } catch (_error) {
    // The bridge can start after Chrome; the next alarm retries without data loss.
  } finally {
    weiboPollInFlight = false;
  }
}

function douyinProfileUrl(secUid) {
  return `${DOUYIN_HOME}user/${encodeURIComponent(String(secUid || ""))}`;
}

function isDouyinProfileUrlForUser(url, secUid) {
  try {
    const value = new URL(String(url || ""));
    return value.origin === "https://www.douyin.com"
      && value.pathname === `/user/${encodeURIComponent(String(secUid || ""))}`;
  } catch (_error) {
    return false;
  }
}

async function hasDouyinSessionCookie() {
  if (!chrome.cookies || typeof chrome.cookies.get !== "function") {
    return true;
  }
  try {
    const cookie = await chrome.cookies.get({ url: DOUYIN_HOME, name: "sessionid" });
    return Boolean(cookie && cookie.value);
  } catch (_error) {
    return true;
  }
}

async function getStoredDouyinCollectorTab() {
  const data = await chrome.storage.local.get(DOUYIN_COLLECTOR_TAB_KEY);
  const tabId = data[DOUYIN_COLLECTOR_TAB_KEY];
  if (!tabId || !chrome.tabs.get) {
    return null;
  }
  try {
    const tab = await chrome.tabs.get(tabId);
    return String(tab && tab.url || "").startsWith(DOUYIN_HOME) ? tab : null;
  } catch (_error) {
    await chrome.storage.local.set({ [DOUYIN_COLLECTOR_TAB_KEY]: null });
    return null;
  }
}

async function waitForDouyinPage(tab, secUid) {
  if (!tab || !tab.id) {
    throw new Error("missing Douyin tab");
  }
  let current = tab;
  for (let index = 0; index < 30; index += 1) {
    if (isDouyinProfileUrlForUser(current && current.url, secUid) && (
      !current.status || current.status === "complete" || index >= 2
    )) {
      return current;
    }
    await delay(500);
    current = await chrome.tabs.get(tab.id);
  }
  throw new Error("Douyin profile page did not load");
}

async function prepareDouyinCollectorTab(secUid) {
  const url = douyinProfileUrl(secUid);
  let tab = await getStoredDouyinCollectorTab();
  if (!tab) {
    const windowId = await getCollectorWindowId();
    if (!windowId) {
      throw new Error("no normal Chrome window available for Douyin collector tab");
    }
    tab = await chrome.tabs.create({ url, windowId, active: false, pinned: true });
  } else if (sameUrlWithoutHash(tab.url || "", url)) {
    await chrome.tabs.reload(tab.id);
    tab = await chrome.tabs.get(tab.id);
  } else {
    try {
      await sendTabMessage(tab.id, { type: "DOUYIN_RESET_CAPTURE" });
    } catch (_error) {
      // Reset is best-effort; the content script is injected on the next page load.
    }
    tab = await chrome.tabs.update(tab.id, { url, active: false, pinned: true });
  }
  await chrome.storage.local.set({ [DOUYIN_COLLECTOR_TAB_KEY]: tab.id });
  return waitForDouyinPage(tab, secUid);
}

async function ensureDouyinContentScript(tabId) {
  try {
    await sendTabMessage(tabId, { type: "DOUYIN_PING" });
    return;
  } catch (_error) {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["douyin_hook.js"], world: "MAIN" });
    await chrome.scripting.executeScript({ target: { tabId }, files: ["douyin_content.js"] });
  }
}

function safeDouyinVideo(item) {
  return {
    aweme_id: String(item && item.aweme_id || "").trim(),
    desc: String(item && item.desc || "").trim(),
    create_time: Number(item && item.create_time) || 0,
    media_type: String(item && item.media_type || "video") === "image" ? "image" : "video",
    duration_ms: Number(item && item.duration_ms) || 0,
    cover_url: String(item && item.cover_url || ""),
    video_url: String(item && item.video_url || ""),
  };
}

async function collectDouyinJob(job) {
  if (!(await hasDouyinSessionCookie())) {
    return { status: "login_required", reason: "douyin_login_session_missing", items: [] };
  }
  try {
    const tab = await prepareDouyinCollectorTab(job.sec_uid);
    await ensureDouyinContentScript(tab.id);
    const result = await sendTabMessage(tab.id, { type: "DOUYIN_COLLECT_PROFILE", sec_uid: job.sec_uid });
    if (!result || result.status !== "ok") {
      return { status: "error", reason: result && result.reason || "douyin_collection_failed", items: [] };
    }
    const items = (Array.isArray(result.items) ? result.items : [])
      .map(safeDouyinVideo)
      .filter((item) => item.aweme_id);
    const diagnostics = result.diagnostics || {};
    return {
      status: "ok",
      items,
      response_item_count: Math.max(0, Number(diagnostics.response_item_count) || 0),
      dom_item_count: Math.max(0, Number(diagnostics.dom_item_count) || 0),
    };
  } catch (error) {
    return { status: "error", reason: error && error.message || "douyin_collection_failed", items: [] };
  }
}

async function reportDouyinStatus(state, itemCount = 0, responseItemCount, domItemCount) {
  try {
    const payload = { state, item_count: Math.max(0, Number(itemCount) || 0) };
    if (Number.isFinite(responseItemCount)) {
      payload.response_item_count = Math.max(0, Number(responseItemCount) || 0);
    }
    if (Number.isFinite(domItemCount)) {
      payload.dom_item_count = Math.max(0, Number(domItemCount) || 0);
    }
    await fetchJson(`${DOUYIN_BRIDGE_BASE}/douyin/status`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (_error) {
    // Status is diagnostic only. Collection retry remains governed by the bridge.
  }
}

async function submitDouyinSnapshot(payload) {
  try {
    await fetchJson(`${DOUYIN_BRIDGE_BASE}/douyin/snapshot`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (_error) {
    // Non-ok snapshots answer 422 by design; the bridge still records the reason.
  }
}

async function pollDouyinJobs() {
  if (douyinPollInFlight) {
    return;
  }
  douyinPollInFlight = true;
  try {
    const payload = await fetchJson(`${DOUYIN_BRIDGE_BASE}/douyin/jobs`);
    const jobs = Array.isArray(payload.jobs) ? payload.jobs : [];
    for (const job of jobs) {
      const result = await collectDouyinJob(job);
      if (result && result.status === "ok") {
        await reportDouyinStatus("collected", result.items.length, result.response_item_count, result.dom_item_count);
        try {
          await fetchJson(`${DOUYIN_BRIDGE_BASE}/douyin/snapshot`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ sec_uid: job.sec_uid, status: "ok", items: result.items }),
          });
        } catch (_error) {
          await reportDouyinStatus("snapshot_failed", result.items.length);
        }
      } else if (result && result.status === "login_required") {
        await reportDouyinStatus("login_required", 0);
        await submitDouyinSnapshot({
          sec_uid: job.sec_uid,
          status: "login_required",
          reason: result.reason || "douyin_login_session_missing",
          items: [],
        });
      } else {
        await reportDouyinStatus("collection_failed", 0);
        await submitDouyinSnapshot({
          sec_uid: job.sec_uid,
          status: "error",
          reason: result && result.reason || "douyin_collection_failed",
          items: [],
        });
      }
    }
  } catch (_error) {
    // The bridge can start after Chrome; the next alarm retries without data loss.
  } finally {
    douyinPollInFlight = false;
  }
}

async function updateStatus(partial) {
  const current = await getStatus();
  await chrome.storage.local.set({
    status: {
      ...current,
      ...partial,
    },
  });
}

async function getStatus() {
  const data = await chrome.storage.local.get("status");
  return data.status || {
    state: "starting",
    message: "collector starting",
    checkedAt: null,
  };
}

if (typeof module !== "undefined") {
  module.exports = {
    _test: {
      findThsTab,
      collectJob,
      collectUserInBackground,
      pollJobs,
      getOrCreateThsTab,
      prepareCollectorTab,
      userPageUrl,
      openThsTab,
      waitForTabReady,
      syncWechatSessionFromTab,
      syncWechatSessionFromOpenTab,
      saveWechatPairingCode,
      extractWechatToken,
      canonicalXhsNoteUrl,
      waitForXhsPage,
      notesWithXhsDetailLink,
      isXhsProfileUrlForUser,
      latestXhsNotes,
      collectXhsJob,
      pollXhsJobs,
      weiboProfileUrl,
      isWeiboProfileUrlForUser,
      isWeiboLoginRedirectForUser,
      prepareWeiboCollectorTab,
      collectWeiboJob,
      pollWeiboJobs,
      douyinProfileUrl,
      isDouyinProfileUrlForUser,
      hasDouyinSessionCookie,
      prepareDouyinCollectorTab,
      waitForDouyinPage,
      safeDouyinVideo,
      collectDouyinJob,
      pollDouyinJobs,
    },
  };
}
