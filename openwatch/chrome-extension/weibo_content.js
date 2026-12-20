(() => {
  function plainText(value) {
    return String(value || "")
      .replace(/<br\s*\/?>(\r?\n)?/gi, "\n")
      .replace(/<\/(p|div)>/gi, "\n")
      .replace(/<[^>]+>/g, "")
      .replace(/&nbsp;/gi, " ")
      .replace(/&amp;/gi, "&")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  function normalizeWeiboPost(value, uid, longText = "") {
    const images = (value && value.pics || [])
      .map((picture) => picture && picture.large && picture.large.url)
      .filter(Boolean)
      .map(String);
    const postId = String(value && (value.id || value.mid) || "").trim();
    const bid = String(value && (value.bid || postId) || "").trim();
    return {
      post_id: postId,
      text: plainText(longText || value && value.text),
      created_at: String(value && value.created_at || "").trim(),
      url: postId ? `https://weibo.com/${encodeURIComponent(String(uid))}/${encodeURIComponent(bid)}` : "",
      images,
    };
  }

  function timelinePosts(payload) {
    const cards = payload && payload.data && Array.isArray(payload.data.cards) ? payload.data.cards : [];
    const posts = [];
    for (const card of cards) {
      if (card && card.mblog) posts.push(card.mblog);
      for (const child of card && Array.isArray(card.card_group) ? card.card_group : []) {
        if (child && child.mblog) posts.push(child.mblog);
      }
    }
    return posts;
  }

  async function request(path, params) {
    const url = new URL(path, window.location.origin);
    for (const [key, value] of Object.entries(params || {})) url.searchParams.set(key, String(value));
    const response = await fetch(url.toString(), {
      credentials: "include",
      headers: { Accept: "application/json, text/plain, */*", "X-Requested-With": "XMLHttpRequest", "MWeibo-Pwa": "1" },
    });
    if (!response.ok) throw new Error(`weibo_http_${response.status}`);
    const payload = await response.json();
    if (!payload || payload.ok !== 1) throw new Error("weibo_login_session_expired");
    return payload;
  }

  async function collectUser(uid) {
    const timeline = await request("/api/container/getIndex", {
      type: "uid", value: uid, containerid: `107603${uid}`, page_type: "03",
    });
    const posts = [];
    for (const raw of timelinePosts(timeline)) {
      const postId = String(raw && (raw.id || raw.mid) || "").trim();
      let longText = "";
      if (raw && raw.isLongText && postId) {
        const extended = await request("/statuses/extend", { id: postId });
        longText = String(extended && extended.data && extended.data.longTextContent || "");
      }
      const post = normalizeWeiboPost(raw, uid, longText);
      if (post.post_id && post.text) posts.push(post);
    }
    return { status: "ok", posts };
  }

  if (typeof chrome !== "undefined" && chrome.runtime) {
    chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
      if (!message) return false;
      if (message.type === "WEIBO_PING") {
        sendResponse({ status: "ok" });
        return false;
      }
      if (message.type !== "WEIBO_COLLECT_USER") return false;
      collectUser(String(message.uid || ""))
        .then(sendResponse)
        .catch((error) => sendResponse({ status: "error", reason: error.message || "weibo_collection_failed", posts: [] }));
      return true;
    });
  }

  if (typeof module !== "undefined") module.exports = { _test: { normalizeWeiboPost, timelinePosts } };
})();
