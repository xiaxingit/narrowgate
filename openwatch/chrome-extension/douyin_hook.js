(() => {
  if (window.__openwatchDouyinHookInstalled) {
    return;
  }
  window.__openwatchDouyinHookInstalled = true;
  const captured = [];
  const POST_PATH = "/aweme/v1/web/aweme/post";

  function isPostListUrl(url) {
    return String(url || "").includes(POST_PATH);
  }

  function emit(url, text) {
    if (!isPostListUrl(url) || !text) {
      return;
    }
    try {
      const payload = JSON.parse(text);
      if (!payload || typeof payload !== "object") {
        return;
      }
      captured.push(payload);
      if (captured.length > 10) {
        captured.shift();
      }
      window.postMessage({
        source: "openwatch-douyin-response",
        kind: "posts",
        payload,
      }, window.location.origin);
    } catch (_error) {
      // Only valid JSON responses are useful to the collector.
    }
  }

  const originalFetch = window.fetch;
  window.fetch = async function openwatchDouyinFetch(...args) {
    const response = await originalFetch.apply(this, args);
    const url = typeof args[0] === "string" ? args[0] : args[0] && args[0].url;
    if (isPostListUrl(url)) {
      response.clone().text().then((text) => emit(url, text)).catch(() => {});
    }
    return response;
  };

  window.addEventListener("openwatch-douyin-replay", () => {
    for (const payload of captured) {
      window.postMessage({
        source: "openwatch-douyin-response",
        kind: "posts",
        payload,
      }, window.location.origin);
    }
  });

  window.addEventListener("openwatch-douyin-clear", () => {
    captured.length = 0;
  });

  const originalOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function openwatchDouyinOpen(method, url, ...rest) {
    this.__openwatchDouyinUrl = url;
    return originalOpen.call(this, method, url, ...rest);
  };
  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function openwatchDouyinSend(...args) {
    this.addEventListener("load", () => {
      try {
        if (isPostListUrl(this.__openwatchDouyinUrl) && (this.responseType === "" || this.responseType === "text")) {
          emit(this.__openwatchDouyinUrl, this.responseText);
        }
      } catch (_error) {
        // Ignore non-text XHR responses.
      }
    });
    return originalSend.apply(this, args);
  };
})();
