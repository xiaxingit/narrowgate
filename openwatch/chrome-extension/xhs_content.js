(() => {
  const captured = { notes: [], comments: [], details: [] };
  const MESSAGE_SOURCE = "openwatch-xhs-response";

  function asText(value) {
    return typeof value === "string" ? value.trim() : "";
  }

  function noteIdOf(value) {
    return asText(value && (value.note_id || value.noteId || value.id));
  }

  function timestampFromId(value) {
    const match = String(value || "").match(/^([0-9a-f]{8})[0-9a-f]{16}$/i);
    if (!match) {
      return 0;
    }
    const seconds = parseInt(match[1], 16);
    return seconds >= 1_400_000_000 && seconds <= 2_500_000_000 ? seconds * 1000 : 0;
  }

  function hasNoteToken(url) {
    return /[?&]xsec_token=/.test(String(url || ""));
  }

  function normalizeNote(value, navigateUrl) {
    const cover = value && value.cover || {};
    const noteId = noteIdOf(value);
    const suppliedUrl = asText(navigateUrl);
    const accessToken = asText(value && (value.xsec_token || value.xsecToken));
    const accessSource = asText(value && (value.xsec_source || value.xsecSource));
    const detailUrl = accessToken
      ? `https://www.xiaohongshu.com/explore/${encodeURIComponent(noteId)}?xsec_token=${encodeURIComponent(accessToken)}${accessSource ? `&xsec_source=${encodeURIComponent(accessSource)}` : ""}`
      : suppliedUrl;
    const publishedAt = Number(value && (value.time || value.publish_time || value.publishTime || value.create_time || value.createTime)) || 0;
    return {
      note_id: noteId,
      title: asText(value && (value.display_title || value.displayTitle || value.title)),
      desc: asText(value && value.desc),
      cover_url: asText(cover.url_default || cover.urlDefault || cover.url || value && value.cover_url),
      published_at: publishedAt || timestampFromId(noteId),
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
        created_at: Number(item.create_time || item.createTime) || timestampFromId(asText(item.id)),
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

  function parseNoteHref(href) {
    const value = asText(href);
    if (!value) {
      return null;
    }
    const exploreMatch = value.match(/\/explore\/([^/?#]+)/);
    if (exploreMatch) {
      return { noteId: exploreMatch[1], url: value };
    }
    const profileMatch = value.match(/\/user\/profile\/[^/?#]+\/([^/?#]+)/);
    if (!profileMatch) {
      return null;
    }
    const noteId = profileMatch[1];
    const canonical = `https://www.xiaohongshu.com/explore/${encodeURIComponent(noteId)}`;
    try {
      const parsed = new URL(value, "https://www.xiaohongshu.com");
      const token = asText(parsed.searchParams.get("xsec_token"));
      const source = asText(parsed.searchParams.get("xsec_source"));
      if (!token) {
        return { noteId, url: canonical };
      }
      return {
        noteId,
        url: `${canonical}?xsec_token=${encodeURIComponent(token)}${source ? `&xsec_source=${encodeURIComponent(source)}` : ""}`,
      };
    } catch (_error) {
      return { noteId, url: canonical };
    }
  }

  function currentNoteLinks() {
    if (typeof document === "undefined") {
      return new Map();
    }
    const links = new Map();
    for (const anchor of document.querySelectorAll('a[href*="/explore/"], a[href*="/user/profile/"]')) {
      const parsed = parseNoteHref(anchor.href || "");
      if (!parsed) {
        continue;
      }
      const existing = links.get(parsed.noteId) || "";
      if (!existing || (!hasNoteToken(existing) && hasNoteToken(parsed.url))) {
        links.set(parsed.noteId, parsed.url);
      }
    }
    return links;
  }

  function mergeNotes(items) {
    const merged = new Map();
    for (const item of items || []) {
      if (!item || !item.note_id) {
        continue;
      }
      const existing = merged.get(item.note_id);
      if (!existing) {
        merged.set(item.note_id, { ...item });
        continue;
      }
      for (const key of ["title", "desc", "cover_url", "published_at"]) {
        if (!existing[key] && item[key]) {
          existing[key] = item[key];
        }
      }
      if (item.navigate_url && (!existing.navigate_url || (!hasNoteToken(existing.navigate_url) && hasNoteToken(item.navigate_url)))) {
        existing.navigate_url = item.navigate_url;
      }
    }
    return [...merged.values()];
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
      title: asText(card.display_title || card.displayTitle || card.title),
      desc: asText(card.desc),
      cover_url: asText(firstImage.url_default || firstImage.urlDefault || firstImage.url),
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

  function parseInitialState(html) {
    const stateText = initialStateObjectText(html);
    if (!stateText) {
      return null;
    }
    try {
      return JSON.parse(
        stateText
          .replace(/new Set\(\[[^\]]*\]\)/g, "[]")
          .replace(/new Map\(\)/g, "{}")
          .replace(/new Date\([^)]*\)/g, "null")
          .replace(/:undefined\b/g, ":null")
          .replace(/([\[,])undefined\b/g, "$1null"),
      );
    } catch (_error) {
      return null;
    }
  }

  function extractProfileNotesFromInitialState(html) {
    const state = parseInitialState(html);
    const groups = state && state.user && state.user.notes;
    if (!Array.isArray(groups)) {
      return [];
    }
    return groups
      .flatMap((group) => (Array.isArray(group) ? group : [group]))
      .map((item) => {
        const card = item && item.noteCard || {};
        const noteId = asText(card.noteId || card.note_id || item && item.id);
        if (!noteId) {
          return null;
        }
        return normalizeNote({
          note_id: noteId,
          title: card.displayTitle || card.display_title || card.title,
          desc: card.desc,
          cover: card.cover || {},
          time: card.time,
          xsec_token: item && item.xsecToken || card.xsecToken || card.xsec_token,
          xsec_source: item && item.xsecSource || card.xsecSource || "pc_user",
        }, "");
      })
      .filter((note) => note && note.note_id);
  }

  function extractNoteDetailFromInitialState(html, noteId) {
    const state = parseInitialState(html);
    const note = state && state.note && state.note.noteDetailMap && state.note.noteDetailMap[noteId] && state.note.noteDetailMap[noteId].note;
    return normalizeNoteDetailCard(note);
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
    const fromInitialState = extractProfileNotesFromInitialState(document.documentElement && document.documentElement.innerHTML);
    const fromResponses = captured.notes.flatMap(candidateNotes)
      .map((item) => normalizeNote(item, links.get(noteIdOf(item)) || ""))
      .filter((item) => item.note_id);
    const fromDom = [...links.entries()].map(([noteId, href]) => normalizeNote({ note_id: noteId }, href));
    return {
      status: "ok",
      notes: mergeNotes([...fromInitialState, ...fromResponses, ...fromDom]),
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
    module.exports = { _test: { normalizeNote, normalizeAuthorTopLevelComments, isNoteUnavailable, normalizeNoteDetail, summarizeDetailPayloads, extractNoteDetailFromInitialState, extractProfileNotesFromInitialState, parseNoteHref, mergeNotes, timestampFromId } };
  }
})();
