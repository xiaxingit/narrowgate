(() => {
  const captured = { notes: [], comments: [], details: [] };
  const MESSAGE_SOURCE = "openwatch-xhs-response";

  function asText(value) {
    return typeof value === "string" ? value.trim() : "";
  }

  function noteIdOf(value) {
    return asText(value && (value.note_id || value.id));
  }

  function normalizeNote(value, navigateUrl) {
    const cover = value && value.cover || {};
    const noteId = noteIdOf(value);
    const suppliedUrl = asText(navigateUrl);
    const accessToken = asText(value && value.xsec_token);
    const accessSource = asText(value && value.xsec_source);
    const detailUrl = accessToken
      ? `https://www.xiaohongshu.com/explore/${encodeURIComponent(noteId)}?xsec_token=${encodeURIComponent(accessToken)}${accessSource ? `&xsec_source=${encodeURIComponent(accessSource)}` : ""}`
      : suppliedUrl;
    return {
      note_id: noteId,
      title: asText(value && (value.display_title || value.title)),
      desc: asText(value && value.desc),
      cover_url: asText(cover.url_default || cover.url || value && value.cover_url),
      published_at: Number(value && (value.time || value.publish_time || value.create_time)) || 0,
      navigate_url: detailUrl,
    };
  }

  function normalizeAuthorTopLevelComments(payload, userId, note) {
    if (asText(payload && payload.__openwatch_note_id) && asText(payload.__openwatch_note_id) !== asText(note && note.note_id)) {
      return [];
    }
    const data = payload && payload.data || {};
    const values = Array.isArray(data.comments) ? data.comments : [];
    return values
      .filter((item) => item && item.user_info && String(item.user_info.user_id || "") === String(userId || ""))
      .filter((item) => !item.target_comment)
      .map((item) => ({
        comment_id: asText(item.id),
        note_id: asText(note && note.note_id),
        user_id: asText(userId),
        content: asText(item.content),
        created_at: Number(item.create_time) || 0,
        note_title: asText(note && note.title),
        is_top_level: true,
      }))
      .filter((item) => item.comment_id && item.note_id && item.content);
  }

  function candidateNotes(payload) {
    const data = payload && payload.data || {};
    const candidates = [data.notes, data.note_list, data.items, payload && payload.notes];
    return candidates.find((value) => Array.isArray(value)) || [];
  }

  function currentNoteLinks() {
    if (typeof document === "undefined") {
      return new Map();
    }
    const links = new Map();
    for (const anchor of document.querySelectorAll('a[href*="/explore/"]')) {
      const href = anchor.href || "";
      const match = href.match(/\/explore\/([^/?#]+)/);
      if (match && !links.has(match[1])) {
        links.set(match[1], href);
      }
    }
    return links;
  }

  function uniqueById(items, key) {
    const seen = new Set();
    return items.filter((item) => {
      const value = item && item[key];
      if (!value || seen.has(value)) {
        return false;
      }
      seen.add(value);
      return true;
    });
  }

  function delay(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function isNoteUnavailable(text) {
    return String(text || "").includes("当前笔记暂时无法浏览");
  }

  function normalizeNoteDetailCard(card) {
    if (!card) {
      return null;
    }
    const images = Array.isArray(card.image_list) ? card.image_list : (Array.isArray(card.imageList) ? card.imageList : []);
    const firstImage = images[0] || {};
    return {
      title: asText(card.display_title || card.title),
      desc: asText(card.desc),
      cover_url: asText(firstImage.url_default || firstImage.url),
    };
  }

  function normalizeNoteDetail(payload, noteId) {
    const data = payload && payload.data || {};
    const items = Array.isArray(data.items) ? data.items : [];
    const card = items
      .map((item) => item && item.note_card)
      .find((item) => item && String(item.note_id || "") === String(noteId || ""));
    return normalizeNoteDetailCard(card);
  }

  function initialStateObjectText(html) {
    const source = String(html || "");
    const marker = "window.__INITIAL_STATE__";
    const markerIndex = source.indexOf(marker);
    if (markerIndex < 0) {
      return "";
    }
    const start = source.indexOf("{", markerIndex + marker.length);
    if (start < 0) {
      return "";
    }
    let depth = 0;
    let quoted = false;
    let escaped = false;
    for (let index = start; index < source.length; index += 1) {
      const character = source[index];
      if (quoted) {
        if (escaped) {
          escaped = false;
        } else if (character === "\\") {
          escaped = true;
        } else if (character === '"') {
          quoted = false;
        }
        continue;
      }
      if (character === '"') {
        quoted = true;
      } else if (character === "{") {
        depth += 1;
      } else if (character === "}") {
        depth -= 1;
        if (depth === 0) {
          return source.slice(start, index + 1);
        }
      }
    }
    return "";
  }

  function extractNoteDetailFromInitialState(html, noteId) {
    const stateText = initialStateObjectText(html);
    if (!stateText) {
      return null;
    }
    try {
      const state = JSON.parse(stateText.replace(/:undefined\b/g, ":null"));
      const note = state && state.note && state.note.noteDetailMap && state.note.noteDetailMap[noteId] && state.note.noteDetailMap[noteId].note;
      return normalizeNoteDetailCard(note);
    } catch (_error) {
      return null;
    }
  }

  function summarizeDetailPayloads(payloads, noteId) {
    const cards = (payloads || []).flatMap((payload) => {
      const data = payload && payload.data || {};
      return Array.isArray(data.items) ? data.items.map((item) => item && item.note_card).filter(Boolean) : [];
    });
    const matched = cards.filter((card) => String(card.note_id || "") === String(noteId || ""));
    return {
      response_count: (payloads || []).length,
      matched_count: matched.length,
      body_count: matched.filter((card) => Boolean(asText(card.desc))).length,
    };
  }

  async function collectProfile() {
    await delay(1_500);
    const links = currentNoteLinks();
    const fromResponses = captured.notes.flatMap(candidateNotes)
      .map((item) => normalizeNote(item, links.get(noteIdOf(item)) || ""))
      .filter((item) => item.note_id);
    const fromDom = [...links.entries()].map(([noteId, href]) => normalizeNote({ note_id: noteId }, href));
    return {
      status: "ok",
      notes: uniqueById([...fromResponses, ...fromDom], "note_id"),
      response_note_count: fromResponses.length,
      dom_note_count: fromDom.length,
    };
  }

  async function collectNote(message) {
    if (isNoteUnavailable(document.body && document.body.innerText)) {
      return { status: "unavailable", comments: [] };
    }
    window.dispatchEvent(new CustomEvent("openwatch-xhs-replay"));
    await delay(100);
    for (let index = 0; index < 5; index += 1) {
      window.scrollTo(0, document.documentElement.scrollHeight);
      await delay(650);
    }
    const comments = captured.comments
      .flatMap((payload) => normalizeAuthorTopLevelComments(payload, message.user_id, message.note));
    const htmlDetail = extractNoteDetailFromInitialState(document.documentElement && document.documentElement.innerHTML, message.note && message.note.note_id);
    const detail = captured.details
      .map((payload) => normalizeNoteDetail(payload, message.note && message.note.note_id))
      .find(Boolean) || htmlDetail;
    return {
      status: "ok",
      comments: uniqueById(comments, "comment_id"),
      detail,
      diagnostics: {
        ...summarizeDetailPayloads(captured.details, message.note && message.note.note_id),
        html_note_count: htmlDetail ? 1 : 0,
        html_body_count: htmlDetail && htmlDetail.desc ? 1 : 0,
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
      if (event.data.kind === "notes") {
        captured.notes.push(event.data.payload);
      } else if (event.data.kind === "comments") {
        captured.comments.push(event.data.payload);
      } else if (event.data.kind === "detail") {
        captured.details.push(event.data.payload);
      }
    });
    setTimeout(() => window.dispatchEvent(new CustomEvent("openwatch-xhs-replay")), 0);
    chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
      if (!message || message.type === "XHS_COLLECT_PROFILE") {
        collectProfile().then(sendResponse).catch((error) => sendResponse({ status: "error", reason: error.message }));
        return true;
      }
      if (message.type === "XHS_COLLECT_NOTE") {
        collectNote(message).then(sendResponse).catch((error) => sendResponse({ status: "error", reason: error.message }));
        return true;
      }
      if (message.type === "XHS_RESET_CAPTURE") {
        captured.notes.length = 0;
        captured.comments.length = 0;
        captured.details.length = 0;
        window.dispatchEvent(new CustomEvent("openwatch-xhs-clear"));
        sendResponse({ status: "ok" });
        return false;
      }
      return false;
    });
  }

  installRuntime();

  if (typeof module !== "undefined") {
    module.exports = { _test: { normalizeNote, normalizeAuthorTopLevelComments, isNoteUnavailable, normalizeNoteDetail, summarizeDetailPayloads, extractNoteDetailFromInitialState } };
  }
})();
