var THS_MONITOR_CONTENT_API = "https://t.10jqka.com.cn/user_center/open/api/content/v2/get_by_uid";
var THS_MONITOR_POST_DETAIL_API = "https://t.10jqka.com.cn/lgt/post/open/api/post/info/get";

if (!globalThis.__thsMonitorCollectorInstalled) {
  globalThis.__thsMonitorCollectorInstalled = true;

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || message.type === "THS_MONITOR_PING") {
      sendResponse({ ok: true });
      return false;
    }

    if (message.type !== "THS_COLLECT_USER") {
      return false;
    }

    collectUser(message.job)
      .then(sendResponse)
      .catch((error) => {
        sendResponse({
          status: "error",
          reason: error && error.message ? error.message : String(error),
        });
      });
    return true;
  });
}

async function collectUser(job) {
  const payload = {
    user_code: job.user_code,
    page: 1,
    page_size: job.page_size || 20,
  };

  const response = await fetch(THS_MONITOR_CONTENT_API, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
  const text = await response.text();

  if (!response.ok) {
    return {
      status: isNginxForbidden(response.status, text) ? "rate_limited" : "http_error",
      status_code: response.status,
      reason: text.slice(0, 180),
    };
  }

  let data;
  try {
    data = JSON.parse(text);
  } catch (_error) {
    return {
      status: "invalid_json",
      reason: text.slice(0, 180),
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
  const doc = new DOMParser().parseFromString(html, "text/html");
  const content = doc.querySelector(".post-text-main");
  if (!content) {
    return null;
  }

  const imageUrls = Array.from(content.querySelectorAll("img"))
    .map((image) => image.getAttribute("src") || "")
    .filter(Boolean)
    .map((url) => ({ url: normalizeUrl(url) }));

  return {
    content: content.innerHTML.trim(),
    ext: {
      att_share: {
        display_info: {
          images: imageUrls,
        },
      },
    },
  };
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
