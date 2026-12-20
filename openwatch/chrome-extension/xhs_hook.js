(() => {
  if (window.__openwatchXhsHookInstalled) {
    return;
  }
  window.__openwatchXhsHookInstalled = true;
  const captured = { notes: [], comments: [], details: [] };

  function kindFor(url) {
    const value = String(url || "");
    if (value.includes("/api/sns/web/v1/user_posted")) {
      return "notes";
    }
    if (value.includes("/api/sns/web/v2/comment/page")) {
      return "comments";
    }
    if (value.includes("/api/sns/web/v1/feed")) {
      return "detail";
    }
    return "";
  }

  function emit(url, text) {
    const kind = kindFor(url);
    if (!kind || !text) {
      return;
    }
    try {
      const payload = JSON.parse(text);
      if (kind === "comments") {
        const noteId = new URL(url, window.location.origin).searchParams.get("note_id");
        if (noteId) {
          payload.__openwatch_note_id = noteId;
        }
      }
      captured[kind].push(payload);
      window.postMessage({
        source: "openwatch-xhs-response",
        kind,
        payload,
      }, window.location.origin);
    } catch (_error) {
      // Only valid JSON responses are useful to the collector.
    }
  }

  const originalFetch = window.fetch;
  window.fetch = async function openwatchFetch(...args) {
    const response = await originalFetch.apply(this, args);
    const url = typeof args[0] === "string" ? args[0] : args[0] && args[0].url;
    const kind = kindFor(url);
    if (kind) {
      response.clone().text().then((text) => emit(url, text)).catch(() => {});
    }
    return response;
  };

  window.addEventListener("openwatch-xhs-replay", () => {
    for (const [kind, values] of Object.entries(captured)) {
      for (const payload of values) {
        window.postMessage({
          source: "openwatch-xhs-response",
          kind,
          payload,
        }, window.location.origin);
      }
    }
  });

  window.addEventListener("openwatch-xhs-clear", () => {
    for (const values of Object.values(captured)) {
      values.length = 0;
    }
  });

  const originalOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function openwatchOpen(method, url, ...rest) {
    this.__openwatchUrl = url;
    return originalOpen.call(this, method, url, ...rest);
  };
  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function openwatchSend(...args) {
    this.addEventListener("load", () => emit(this.__openwatchUrl, this.responseText));
    return originalSend.apply(this, args);
  };
})();
