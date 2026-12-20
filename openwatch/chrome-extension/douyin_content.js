(() => {
  const captured = { posts: [] };
  const MESSAGE_SOURCE = "openwatch-douyin-response";

  function asText(value) {
    return typeof value === "string" ? value.trim() : "";
  }

  function firstHttpUrl(values) {
    if (!Array.isArray(values)) {
      return "";
    }
    for (const value of values) {
      const text = asText(value);
      if (text.startsWith("http://") || text.startsWith("https://")) {
        return text;
      }
    }
    return "";
  }

  function normalizeDouyinVideo(value) {
    const video = value && value.video || {};
    const playAddr = video.play_addr || video.play_addr_h264 || {};
    const cover = video.cover || video.origin_cover || {};
    const images = Array.isArray(value && value.images) ? value.images : [];
    const videoUrl = firstHttpUrl(playAddr.url_list);
    const imageCover = images.map((image) => firstHttpUrl(image && image.url_list)).find(Boolean) || "";
    const isImage = !videoUrl && (images.length > 0 || Number(value && value.aweme_type) === 68);
    return {
      aweme_id: asText(value && value.aweme_id),
      desc: asText(value && value.desc),
      create_time: Number(value && value.create_time) || 0,
      media_type: isImage ? "image" : "video",
      duration_ms: Number(video.duration) || 0,
      cover_url: firstHttpUrl(cover.url_list) || imageCover,
      video_url: videoUrl,
    };
  }

  function extractAwemeItems(payload) {
    const values = payload && Array.isArray(payload.aweme_list) ? payload.aweme_list : [];
    return values.filter((item) => item && asText(item.aweme_id));
  }

  function domVideoIds() {
    if (typeof document === "undefined") {
      return [];
    }
    const ids = [];
    const seen = new Set();
    for (const anchor of document.querySelectorAll('a[href*="/video/"]')) {
      const match = String(anchor.href || "").match(/\/video\/(\d+)/);
      if (match && !seen.has(match[1])) {
        seen.add(match[1]);
        ids.push(match[1]);
      }
    }
    return ids;
  }

  function delay(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  async function collectProfile(secUid) {
    window.dispatchEvent(new CustomEvent("openwatch-douyin-replay"));
    await delay(100);
    let payloads = [];
    for (let index = 0; index < 25; index += 1) {
      payloads = captured.posts.slice();
      if (payloads.some((payload) => extractAwemeItems(payload).length > 0)) {
        break;
      }
      await delay(200);
    }
    const rawItems = payloads.flatMap(extractAwemeItems);
    const matched = rawItems.filter((item) => {
      const authorSecUid = asText(item && item.author && item.author.sec_uid);
      return !authorSecUid || !secUid || authorSecUid === secUid;
    });
    const items = [];
    const seen = new Set();
    for (const raw of matched) {
      const item = normalizeDouyinVideo(raw);
      if (!item.aweme_id || seen.has(item.aweme_id)) {
        continue;
      }
      seen.add(item.aweme_id);
      items.push(item);
    }
    return {
      status: "ok",
      items,
      diagnostics: {
        response_item_count: rawItems.length,
        dom_item_count: domVideoIds().length,
      },
    };
  }

  function installRuntime() {
    if (typeof window === "undefined" || typeof chrome === "undefined" || !chrome.runtime) {
      return;
    }
    window.addEventListener("message", (event) => {
      if (event.source !== window || !event.data || event.data.source !== MESSAGE_SOURCE) {
        return;
      }
      if (event.data.kind === "posts" && event.data.payload) {
        captured.posts.push(event.data.payload);
      }
    });
    chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
      if (!message) {
        return false;
      }
      if (message.type === "DOUYIN_PING") {
        sendResponse({ status: "ok" });
        return false;
      }
      if (message.type === "DOUYIN_COLLECT_PROFILE") {
        collectProfile(String(message.sec_uid || ""))
          .then(sendResponse)
          .catch((error) => sendResponse({ status: "error", reason: error && error.message || "douyin_collection_failed", items: [] }));
        return true;
      }
      if (message.type === "DOUYIN_RESET_CAPTURE") {
        captured.posts.length = 0;
        window.dispatchEvent(new CustomEvent("openwatch-douyin-clear"));
        sendResponse({ status: "ok" });
        return false;
      }
      return false;
    });
  }

  installRuntime();

  if (typeof module !== "undefined") {
    module.exports = { _test: { normalizeDouyinVideo, extractAwemeItems, domVideoIds } };
  }
})();
