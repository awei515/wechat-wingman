(() => {
  "use strict";

  const HOST_ID = "wingman-douyin-extension-host";
  const CHAT_PAGE = /^\/chat(?:\/|$)/;
  const SLEEP_MS = 1500;
  const MAX_HISTORY_MESSAGES = 120;
  const MAX_HISTORY_STEPS = 30;
  const HISTORY_WAIT_MS = 450;
  const CONVERSATION_ITEM_SELECTORS = [
    '[data-e2e="conversation-item"]',
    '[class*="conversationConversationItemwrapper"]',
    '[class*="ConversationItemwrapper"]',
    '[class*="conversationItem"]'
  ];
  const CONVERSATION_TITLE_SELECTORS = [
    '[data-e2e="conversation-title"]',
    '[class*="conversationConversationItemtitle"]',
    '[class*="ConversationItemtitle"]',
    '[class*="conversationTitle"]'
  ];
  const CONVERSATION_DESC_SELECTORS = [
    '[class*="ConversationItemDesc"]',
    '[class*="conversationDesc"]'
  ];
  const UNREAD_SELECTORS = [
    '[class*="Badge"]',
    '[class*="RedPoint"]',
    '[class*="Dot"]'
  ];

  function emptyPrefs() {
    return { autoSend: Object.create(null), autoReply: Object.create(null), autoReplyAll: false };
  }

  let host = null;
  let root = null;
  let messages = [];
  let messagesSignature = "";
  let contact = "";
  let history = [];
  let historyContact = "";
  let historyLoaded = false;
  let busy = false;
  let collapsed = false;
  let wasOnChat = false;
  let prefs = emptyPrefs();
  let autoReplySeen = "";
  let autoReplyBaselinePending = false;
  let globalConversationState = null;
  let globalHandling = false;

  function isChatPage() {
    return CHAT_PAGE.test(location.pathname);
  }

  function readAllMessages() {
    const found = Array.from(document.querySelectorAll('[data-e2e="msg-item-content"]'));
    if (!found.length) return [];
    const list = document.querySelector('[class*="MessageList"]');
    const box = list ? list.getBoundingClientRect() : null;
    const middle = box ? box.left + box.width / 2 : window.innerWidth / 2;
    const rows = [];
    for (const el of found) {
      if (el.querySelector('[data-e2e="msg-item-content"]')) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < 8 || rect.height < 6) continue;
      let text = (el.innerText || "").replace(/\u200b/g, "").trim();
      if (!text) {
        if (el.querySelector("video")) text = "[视频]";
        else if (el.querySelector("img")) text = "[图片/表情]";
      }
      if (!text) continue;
      let isMe = null;
      if (el.closest('[class*="isFromMe"]') || el.querySelector('[class*="isFromMe"]')) isMe = true;
      else if (el.closest('[class*="isFromPeer"]') || el.closest('[class*="isFromOther"]')) isMe = false;
      if (isMe === null) isMe = (rect.left + rect.width / 2) > middle;
      rows.push({ from: isMe ? "me" : "her", text: text, top: rect.top });
    }
    rows.sort((a, b) => a.top - b.top);
    return rows.map((item) => ({ from: item.from, text: item.text }));
  }

  function readMessages() {
    return readAllMessages().slice(-40);
  }

  function cleanText(value) {
    return String(value || "")
      .replace(/[\u200b-\u200d\ufeff]/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function personName(value) {
    return cleanText(value).replace(/\s*🔥\s*\d{0,3}\s*$/u, "").trim();
  }

  function samePersonName(left, right) {
    return Boolean(left && right && personName(left) === personName(right));
  }

  function sanitizePrefs(raw) {
    const result = emptyPrefs();
    if (!raw || typeof raw !== "object") return result;
    for (const key of ["autoSend", "autoReply"]) {
      const source = raw[key];
      if (!source || typeof source !== "object") continue;
      for (const [name, value] of Object.entries(source)) {
        const cleaned = cleanText(name);
        if (cleaned && value === true) result[key][cleaned] = true;
      }
    }
    result.autoReplyAll = raw.autoReplyAll === true;
    return result;
  }

  function loadPrefs() {
    if (!chrome || !chrome.storage || !chrome.storage.local) return;
    try {
      chrome.storage.local.get(["wingmanDouyinPrefs"], (data) => {
        if (chrome.runtime.lastError) return;
        prefs = sanitizePrefs(data && data.wingmanDouyinPrefs);
        autoReplySeen = JSON.stringify(messages);
        globalConversationState = null;
        updateAutoUi();
      });
    } catch (error) {
      // 存储不可用时仍然可以手动填入、复制，只是自动开关不持久化。
    }
  }

  function savePrefs() {
    if (!chrome || !chrome.storage || !chrome.storage.local) return;
    try {
      chrome.storage.local.set({ wingmanDouyinPrefs: prefs });
    } catch (error) {
      // 自动开关在本次页面内仍然有效，但不持久化。
    }
  }

  function plausibleContact(value) {
    const name = cleanText(value);
    if (!name || name.length > 40) return false;
    if (/^(?:抖音|消息|私信|聊天|抖音私信|抖音网页版|抖音聊天)$/.test(name)) return false;
    if (name.startsWith("抖音") && /(?:记录美好生活|聊天|消息|网页版)/.test(name)) return false;
    return true;
  }

  function readContactName() {
    let title = cleanText(document.title)
      .replace(/\s*[-|–—]\s*(?:抖音|Douyin).*$/i, "")
      .trim();
    title = personName(title);
    if (plausibleContact(title)) return title;
    const selectors = [
      '[data-e2e="chat-title"]',
      '[data-e2e="chat-header-title"]',
      '[data-e2e="chat-header-name"]',
      '[data-e2e="chat-header"] [data-e2e="user-name"]',
      '[data-e2e="chat-header"] [class*="name"]',
      '[class*="ChatHeader"] [class*="name"]',
      '[class*="chatHeader"] [class*="name"]',
      '[class*="ChatHeader"] [class*="title"]',
      '[class*="chatHeader"] [class*="title"]',
      '[class*="conversationHeader"] [class*="name"]',
      '[class*="ConversationHeader"] [class*="name"]'
    ];
    for (const selector of selectors) {
      for (const el of Array.from(document.querySelectorAll(selector))) {
        if (!(el instanceof HTMLElement)) continue;
        if (!el.getClientRects().length) continue;
        const name = personName(el.innerText || el.textContent);
        if (plausibleContact(name)) return name;
      }
    }
    return "";
  }

  function syncContact() {
    const detected = readContactName();
    if (!detected || detected === contact) return contact;
    contact = detected;
    history = [];
    historyContact = "";
    historyLoaded = false;
    autoReplyBaselinePending = true;
    autoReplySeen = "";
    clearGenerated();
    return contact;
  }

  function clearGenerated() {
    if (!root) return;
    const candidateBox = role("candidates");
    if (candidateBox) candidateBox.textContent = "";
    const replyBox = role("reply");
    if (replyBox) replyBox.value = "";
  }

  function role(name) {
    return root ? root.querySelector(`[data-role="${name}"]`) : null;
  }

  function setStatus(text, kind) {
    const node = role("status");
    if (!node) return;
    node.textContent = text || "";
    node.dataset.kind = kind || "info";
  }

  function nearBottom(box) {
    if (!box) return true;
    return box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  }

  function renderMessages(stick) {
    const box = role("messages");
    if (!box) return;
    box.textContent = "";
    if (!messages.length) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "还没有读到当前会话消息。可以点“翻历史”加载旧消息，或点“主动开场”生成开场白。";
      box.appendChild(empty);
      return;
    }
    for (const item of messages.slice(-12)) {
      const row = document.createElement("div");
      row.className = `msg ${item.from}`;
      const who = document.createElement("span");
      who.className = "who";
      who.textContent = item.from === "me" ? "我" : "对方";
      const text = document.createElement("span");
      text.className = "txt";
      text.textContent = item.text;
      row.append(who, text);
      box.appendChild(row);
    }
    if (stick) box.scrollTop = box.scrollHeight;
  }

  function updatePeerNote() {
    const node = role("peer");
    if (!node) return;
    const parts = [];
    if (contact) parts.push(`联系人：${contact}（同名共享微信记忆）`);
    else parts.push("未识别到联系人备注：不会共享微信记忆");
    if (historyLoaded && historyContact === contact) parts.push(`已缓存历史 ${history.length} 条`);
    node.textContent = parts.join(" · ");
  }

  function isAutoSendOn() {
    return Boolean(contact && prefs.autoSend[contact]);
  }

  function isAutoReplyOn() {
    return Boolean(prefs.autoReplyAll === true || (contact && prefs.autoReply[contact]));
  }

  function updateAutoUi() {
    if (!root) return;
    const send = root.querySelector('[data-act="autosend"]');
    const reply = root.querySelector('[data-act="autoreply"]');
    const all = root.querySelector('[data-act="autoreplyall"]');
    const disabled = !contact;
    const global = prefs.autoReplyAll === true;
    if (send) {
      send.disabled = disabled;
      send.checked = !disabled && isAutoSendOn();
      send.title = disabled ? "未识别到当前会话备注" : "开启后，生成或填入时会自动发送第 1 条候选";
    }
    if (reply) {
      reply.disabled = disabled || global;
      reply.checked = global || (!disabled && isAutoReplyOn());
      reply.title = global
        ? "全局自动回复已开启；关闭下方“自动回复全部私信”后可单独设置当前备注"
        : disabled
          ? "未识别到当前会话备注"
          : "开启后，对方发来新消息时自动生成并发送；只处理开启后的新消息";
    }
    if (all) {
      all.disabled = false;
      all.checked = global;
      all.title = "开启后，任何私信会话收到新消息都会自动切换并自动回复；只处理开启后的新消息，需要保持私信页为可见标签";
    }
  }

  function refreshMessages() {
    syncContact();
    const found = readMessages();
    const signature = JSON.stringify(found);
    if (signature !== messagesSignature) {
      const box = role("messages");
      const stick = nearBottom(box);
      messagesSignature = signature;
      messages = found;
      renderMessages(stick);
    }
    if (historyLoaded && historyContact === contact) {
      // 旧历史已经翻完，但新消息仍在可见区；合并后再生成，避免把最新几条漏掉。
      history = mergeNewer(history, found).slice(-MAX_HISTORY_MESSAGES);
    }
    if (autoReplyBaselinePending) {
      autoReplyBaselinePending = false;
      autoReplySeen = JSON.stringify(messages);
    }
    updateAutoUi();
    updatePeerNote();
    return messages;
  }

  function sameRow(a, b) {
    return Boolean(a && b && a.from === b.from && a.text === b.text);
  }

  function mergeOlder(fresh, collected) {
    if (!fresh.length) return collected;
    if (!collected.length) return fresh.slice(-MAX_HISTORY_MESSAGES);
    const max = Math.min(fresh.length, collected.length);
    for (let overlap = max; overlap >= 1; overlap--) {
      let match = true;
      for (let i = 0; i < overlap; i++) {
        if (!sameRow(fresh[fresh.length - overlap + i], collected[i])) {
          match = false;
          break;
        }
      }
      if (match) {
        return fresh.slice(0, fresh.length - overlap).concat(collected).slice(-MAX_HISTORY_MESSAGES);
      }
    }
    return collected;
  }

  function mergeNewer(older, current) {
    if (!older.length) return current.slice(-MAX_HISTORY_MESSAGES);
    if (!current.length) return older.slice(-MAX_HISTORY_MESSAGES);
    const max = Math.min(older.length, current.length);
    for (let overlap = max; overlap >= 1; overlap--) {
      let match = true;
      for (let i = 0; i < overlap; i++) {
        if (!sameRow(older[older.length - overlap + i], current[i])) {
          match = false;
          break;
        }
      }
      if (match) {
        return older.slice(0, older.length - overlap).concat(current).slice(-MAX_HISTORY_MESSAGES);
      }
    }
    return current.slice(-MAX_HISTORY_MESSAGES);
  }

  function isConversationMetaLine(line) {
    return /^\d{1,3}\+?$/.test(line)
      || /^\d{1,2}:\d{2}$/.test(line)
      || /^(昨天|刚刚|\d+分钟前|\d+小时前|\d+月\d+日|\d+天前)$/.test(line)
      || /^🔥\s*\d*$/.test(line);
  }

  function conversationItems() {
    let items = [];
    for (const selector of CONVERSATION_ITEM_SELECTORS) {
      items = Array.from(document.querySelectorAll(selector));
      if (items.length) break;
    }
    if (!items.length) {
      const scope = document.querySelector('[data-e2e="im-dialog"]')
        || document.querySelector('[class*="conversationConversationList"]')
        || document.querySelector('[class*="conversationList"]');
      if (scope) {
        const keywords = ["分钟前", "小时前", "昨天", "刚刚", "天前"];
        items = Array.from(scope.querySelectorAll("div")).filter((node) => {
          if (!(node instanceof HTMLElement)) return false;
          const rect = node.getBoundingClientRect();
          if (rect.width < 250 || rect.width > 450 || rect.height < 50 || rect.height > 120) return false;
          const text = node.innerText || "";
          if (!keywords.some((word) => text.includes(word))) return false;
          return !/@[^\s·]{1,20}\s*·/.test(text) && !/#[^\s#]{1,20}/.test(text);
        });
      }
    }
    const seen = new Set();
    const visible = [];
    for (const node of items) {
      if (!(node instanceof HTMLElement) || seen.has(node)) continue;
      const rect = node.getBoundingClientRect();
      if (rect.width <= 100 || rect.height <= 20) continue;
      const style = window.getComputedStyle(node);
      if (style.visibility === "hidden" || style.display === "none") continue;
      seen.add(node);
      visible.push(node);
    }
    return visible;
  }

  function isVisibleNode(node) {
    if (!(node instanceof HTMLElement)) return false;
    const rect = node.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const style = window.getComputedStyle(node);
    return style.visibility !== "hidden" && style.display !== "none";
  }

  function conversationName(item) {
    for (const selector of CONVERSATION_TITLE_SELECTORS) {
      const node = item.querySelector(selector);
      if (!node) continue;
      const name = personName(node.innerText || node.textContent);
      if (name) return name;
    }
    const lines = String(item.innerText || "")
      .split(/\n+/)
      .map(cleanText)
      .filter((line) => line && !isConversationMetaLine(line));
    return lines.length ? personName(lines[0]) : "";
  }

  function conversationPreview(item) {
    for (const selector of CONVERSATION_DESC_SELECTORS) {
      const node = item.querySelector(selector);
      if (node) return cleanText(node.innerText || node.textContent);
    }
    const lines = String(item.innerText || "")
      .split(/\n+/)
      .map(cleanText)
      .filter((line) => line && !isConversationMetaLine(line));
    return lines.length > 1 ? lines[1] : "";
  }

  function isReddishColor(color) {
    const match = String(color || "").match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/);
    if (!match) return false;
    const red = Number(match[1]);
    const green = Number(match[2]);
    const blue = Number(match[3]);
    return red >= 140 && red > green * 1.25 && red > blue * 1.25;
  }

  function conversationUnread(item) {
    for (const selector of UNREAD_SELECTORS) {
      for (const node of Array.from(item.querySelectorAll(selector))) {
        if (!isVisibleNode(node)) continue;
        const text = cleanText(node.innerText || node.textContent || "");
        if (text.includes("🔥")) continue;
        const ownClass = String(node.className || "");
        const contextClass = `${ownClass} ${String(node.parentElement && node.parentElement.className || "")}`;
        if (/fire|flame|hot|level/i.test(contextClass)) continue;
        if (text && !/^\d{1,3}\+?$/.test(text)) continue;
        if (/RedPoint|Unread/i.test(ownClass)) return true;
        if (text) return true;
        if (isReddishColor(window.getComputedStyle(node).backgroundColor)) return true;
      }
    }
    return false;
  }

  function conversationSelected(item) {
    const nodes = [item, item.parentElement, item.firstElementChild].filter(Boolean);
    for (const node of nodes) {
      if (!(node instanceof Element)) continue;
      if (node.getAttribute("aria-selected") === "true" || node.getAttribute("aria-current") === "true") return true;
      const cls = String(node.className || "");
      if (/active|selected|current|checked|isActive/i.test(cls) && !/interactive/i.test(cls)) return true;
    }
    return false;
  }

  function snapshotConversations() {
    const seen = new Set();
    const entries = [];
    for (const item of conversationItems()) {
      const name = conversationName(item);
      if (!name || seen.has(name)) continue;
      seen.add(name);
      entries.push({
        name,
        unread: conversationUnread(item),
        preview: conversationPreview(item),
        selected: conversationSelected(item),
        top: item.getBoundingClientRect().top,
        item
      });
    }
    return entries.sort((left, right) => left.top - right.top);
  }

  function buildGlobalState(snapshot) {
    const state = new Map();
    for (const entry of snapshot) state.set(entry.name, { unread: entry.unread, preview: entry.preview });
    return state;
  }

  function hasActiveDraft() {
    const editor = findEditor();
    if (editor && editorText(editor)) return true;
    const active = document.activeElement;
    if (active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement) {
      return Boolean(String(active.value || "").trim());
    }
    if (active instanceof HTMLElement && active.isContentEditable) {
      return Boolean(cleanText(active.innerText || active.textContent || ""));
    }
    return false;
  }

  function findScrollContainer() {
    const nodes = [];
    const add = (node) => {
      if (node instanceof HTMLElement && !nodes.includes(node)) nodes.push(node);
    };
    let el = document.querySelector('[class*="MessageList"]');
    for (let i = 0; el && el !== document.body && i < 10; i++, el = el.parentElement) add(el);
    el = document.querySelector('[data-e2e="msg-item-content"]');
    for (let i = 0; el && el !== document.body && i < 14; i++, el = el.parentElement) add(el);
    for (const node of nodes) {
      const style = window.getComputedStyle(node);
      if (!/(auto|scroll)/.test(style.overflowY || "")) continue;
      if (node.scrollHeight <= node.clientHeight + 20) continue;
      if (!node.querySelector('[data-e2e="msg-item-content"]')) continue;
      return node;
    }
    return null;
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  async function loadHistory() {
    const startingContact = contact;
    let collected = readAllMessages().slice(-MAX_HISTORY_MESSAGES);
    const container = findScrollContainer();
    if (!container) {
      history = collected;
      historyContact = startingContact;
      historyLoaded = true;
      updatePeerNote();
      return history;
    }
    const originalTop = container.scrollTop;
    const originalHeight = container.scrollHeight;
    let stableAtTop = 0;
    for (let step = 0; step < MAX_HISTORY_STEPS && collected.length < MAX_HISTORY_MESSAGES; step++) {
      const before = collected.length;
      const beforeTop = container.scrollTop;
      container.scrollTop = Math.max(0, beforeTop - Math.max(container.clientHeight * 0.85, 320));
      container.dispatchEvent(new Event("scroll", { bubbles: true }));
      await sleep(HISTORY_WAIT_MS);
      const detected = readContactName();
      if (detected && detected !== startingContact) {
        // 用户在翻历史途中切换了会话，放弃这批旧数据。
        contact = detected;
        history = [];
        historyContact = "";
        historyLoaded = false;
        updatePeerNote();
        return history;
      }
      const fresh = readAllMessages();
      if (fresh.length) collected = mergeOlder(fresh, collected);
      setStatus(`正在向上翻历史：已读 ${collected.length} 条…`, "info");
      if (container.scrollTop <= 1 && collected.length === before) {
        stableAtTop += 1;
        if (stableAtTop >= 2) break;
        await sleep(HISTORY_WAIT_MS);
      } else if (container.scrollTop > 1 || collected.length > before) {
        stableAtTop = 0;
      }
    }
    const delta = container.scrollHeight - originalHeight;
    container.scrollTop = Math.max(0, originalTop + delta);
    container.dispatchEvent(new Event("scroll", { bubbles: true }));
    await sleep(150);
    const visible = readAllMessages();
    if (visible.length) collected = mergeNewer(collected, visible);
    history = collected.slice(-MAX_HISTORY_MESSAGES);
    historyContact = contact;
    historyLoaded = true;
    updatePeerNote();
    return history;
  }

  async function loadHistoryManual() {
    if (busy) return;
    refreshMessages();
    setBusy(true);
    try {
      setStatus("正在向上翻历史消息…", "info");
      const rows = await loadHistory();
      if (historyLoaded && historyContact === contact) {
        setStatus(`已翻历史，当前累计 ${rows.length} 条（最多保留 ${MAX_HISTORY_MESSAGES} 条）。`, "ok");
      }
    } catch (error) {
      setStatus("翻历史失败，请稍后重试。", "err");
    } finally {
      setBusy(false);
    }
  }

  function setBusy(value) {
    busy = value;
    if (!root) return;
    root.querySelectorAll(
      '[data-act="draft"], [data-act="opener"], [data-act="refresh"], [data-act="history"]'
    ).forEach((button) => {
      button.disabled = value;
    });
  }

  function renderCandidates(candidates) {
    const box = role("candidates");
    if (!box) return;
    box.textContent = "";
    if (!Array.isArray(candidates) || !candidates.length) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "没有生成候选，请稍后重试。";
      box.appendChild(empty);
      return;
    }
    candidates.forEach((candidate, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "candidate";
      button.textContent = `${index + 1}. ${candidate}`;
      button.addEventListener("click", () => {
        const reply = role("reply");
        if (reply) reply.value = candidate;
        box.querySelectorAll(".candidate").forEach((item) => item.classList.remove("selected"));
        button.classList.add("selected");
        setStatus("已选择候选，可修改后点击“填入输入框”。", "info");
      });
      box.appendChild(button);
    });
  }

  function sendMessage(message) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage(message, (response) => {
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message));
          return;
        }
        resolve(response);
      });
    });
  }

  async function generate(mode = "reply", options = {}) {
    if (busy) return;
    const isOpener = mode === "opener";
    const automatic = options.automatic === true;
    refreshMessages();
    if (!isOpener && !messages.length) {
      setStatus("没有读到当前会话消息，请先打开一个私信会话。", "warn");
      return;
    }
    if (!automatic && isAutoReplyOn()) {
      // 用户手动点生成时，把当前消息记为“已处理”，避免自动回复再生成一次。
      autoReplySeen = JSON.stringify(messages);
    }
    setBusy(true);
    try {
      const currentContact = syncContact();
      if (!currentContact || !historyLoaded || historyContact !== currentContact) {
        setStatus("正在自动向上翻历史消息…", "info");
        await loadHistory();
      }
      if (contact !== currentContact) {
        setStatus("检测到私信会话已切换，请重新点击生成。", "warn");
        return;
      }
      const cached = historyLoaded && historyContact === contact ? history : messages;
      const outgoing = (cached.length ? cached : messages).slice(-MAX_HISTORY_MESSAGES);
      if (!isOpener && !outgoing.length) {
        setStatus("没有读到当前会话消息，请先打开一个私信会话。", "warn");
        return;
      }
      setStatus(isOpener ? "正在生成主动开场建议…" : "正在调用本机微信小助手生成候选…", "info");
      const response = await sendMessage({
        type: isOpener ? "wingman.opener" : "wingman.draft",
        messages: outgoing,
        contact: currentContact
      });
      if (!response || !response.ok) {
        throw new Error((response && response.error) || "生成失败");
      }
      const stillContact = syncContact();
      if (!stillContact || stillContact !== currentContact) {
        setStatus("生成期间会话已切换，已丢弃本次结果。", "warn");
        return;
      }
      const candidates = Array.isArray(response.candidates) ? response.candidates : [];
      renderCandidates(candidates);
      const shouldAutoSend = response.reply_required !== false &&
        (automatic ? isAutoReplyOn() : isAutoSendOn());
      if (shouldAutoSend && candidates.length) {
        const replyBox = role("reply");
        if (replyBox) replyBox.value = candidates[0];
        const candidateBox = role("candidates");
        const firstButton = candidateBox && candidateBox.querySelector(".candidate");
        if (firstButton) {
          firstButton.classList.add("selected");
          firstButton.click();
        }
        setStatus(automatic ? "检测到新消息，正在自动回复并发送…" : "已生成，正在自动发送第 1 条…", "info");
        await sendChatMessage(candidates[0], automatic ? "自动回复" : "自动发送");
      } else if (automatic) {
        setStatus(
          isAutoReplyOn()
            ? "模型判断这轮可能不需要回复；未自动回复。"
            : "自动回复已关闭，未发送。",
          "warn"
        );
      } else if (isOpener) {
        setStatus("已生成主动开场。点击一条填入下方文本，再点击“填入输入框”。", "ok");
      } else {
        setStatus(
          response.reply_required === false
            ? "模型判断这轮可能不需要回复；候选仅供参考。"
            : "已生成候选。点击一条填入下方文本，再点击“填入输入框”。",
          "ok"
        );
      }
    } catch (error) {
      setStatus((error && error.message) || "生成失败，请稍后重试。", "err");
    } finally {
      setBusy(false);
    }
  }

  function findEditor() {
    const selectors = [
      'div[data-slate-editor="true"][contenteditable="true"]',
      'div[data-slate-editor="true"]',
      '.public-DraftEditor-content[contenteditable="true"]',
      '[data-e2e="message-input"] [contenteditable="true"]',
      '[class*="messageInput"] [contenteditable="true"]',
      '[class*="MessageInput"] [contenteditable="true"]'
    ];
    for (const selector of selectors) {
      const nodes = Array.from(document.querySelectorAll(selector));
      for (const node of nodes) {
        const rect = node.getBoundingClientRect();
        if (rect.width > 20 && rect.height > 10) return node;
      }
    }
    return null;
  }

  function editorText(editor) {
    return cleanText(editor.innerText || editor.textContent || "");
  }

  function writeEditor(editor, text) {
    editor.focus();
    const selection = window.getSelection();
    if (selection) {
      const range = document.createRange();
      range.selectNodeContents(editor);
      selection.removeAllRanges();
      selection.addRange(range);
    }
    const inserted = document.execCommand("insertText", false, text);
    if (!inserted) {
      editor.textContent = text;
      editor.dispatchEvent(new InputEvent("input", {
        bubbles: true,
        inputType: "insertText",
        data: text
      }));
    }
    return editorText(editor).includes(cleanText(text).slice(0, 12));
  }

  function usableButton(node) {
    if (!node || typeof node.getBoundingClientRect !== "function") return false;
    if (node.disabled === true || node.getAttribute("aria-disabled") === "true") return false;
    const rect = node.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const style = window.getComputedStyle(node);
    return style.visibility !== "hidden" && style.display !== "none" && style.pointerEvents !== "none";
  }

  function clickControl(node) {
    if (!node) return false;
    const semantic = node.closest && node.closest('button, [role="button"]');
    const target = semantic && usableButton(semantic) ? semantic : node;
    if (typeof target.click === "function") {
      target.click();
      return true;
    }
    const parent = target.closest && target.closest("div, span, a, button, [role='button']");
    if (parent && typeof parent.click === "function" && usableButton(parent)) {
      parent.click();
      return true;
    }
    if (typeof target.dispatchEvent !== "function") return false;
    const init = { bubbles: true, cancelable: true, view: window, button: 0 };
    try {
      if (typeof PointerEvent === "function") {
        target.dispatchEvent(new PointerEvent("pointerdown", { ...init, pointerId: 1, pointerType: "mouse", isPrimary: true }));
      }
      target.dispatchEvent(new MouseEvent("mousedown", init));
      if (typeof PointerEvent === "function") {
        target.dispatchEvent(new PointerEvent("pointerup", { ...init, pointerId: 1, pointerType: "mouse", isPrimary: true }));
      }
      target.dispatchEvent(new MouseEvent("mouseup", init));
      target.dispatchEvent(new MouseEvent("click", init));
      return true;
    } catch (error) {
      return false;
    }
  }

  function findSendButton(editor) {
    const selectors = [
      ".messageMsgInputpublishRedBtn",
      ".messageMsgInputpublishBtn",
      ".e2e-send-msg-btn",
      '[class*="messageMsgInputpublishRedBtn"]',
      '[class*="messageMsgInputpublishBtn"]',
      '[class*="e2e-send-msg-btn"]',
      '[data-e2e="msg-send"]',
      '[data-e2e="message-send"]',
      '[data-e2e="send-msg-btn"]',
      '[aria-label*="发送"]',
      '[title*="发送"]'
    ];
    let scope = editor;
    for (let depth = 0; depth < 9 && scope; depth++) {
      for (const selector of selectors) {
        const nodes = Array.from(scope.querySelectorAll(selector));
        const usable = nodes
          .filter((node) => node !== editor && usableButton(node))
          .map((node) => node.closest('button, [role="button"]') || node)
          .filter((node, index, list) => usableButton(node) && list.indexOf(node) === index);
        if (usable.length) {
          const active = usable.find((node) => /red|publish/i.test(String(node.className || "")));
          return active || usable[usable.length - 1];
        }
      }
      scope = scope.parentElement;
    }
    return null;
  }

  function countOwnMessages(text) {
    const wanted = cleanText(text);
    return readAllMessages().filter((item) => item.from === "me" && cleanText(item.text) === wanted).length;
  }

  async function sendChatMessage(text, label = "") {
    const prefix = label ? `${label}：` : "";
    const content = String(text || "").trim();
    if (!content) {
      setStatus(`${prefix}内容为空，未发送。`, "warn");
      return false;
    }
    const editor = findEditor();
    if (!editor) {
      setStatus(`${prefix}找不到抖音私信输入框，未发送。`, "err");
      return false;
    }
    if (editorText(editor)) {
      setStatus(`${prefix}输入框已有内容，未自动发送；请先清空输入框。`, "warn");
      return false;
    }
    const before = countOwnMessages(content);
    try {
      if (!writeEditor(editor, content)) {
        setStatus(`${prefix}写入输入框失败，未发送。`, "err");
        return false;
      }
    } catch (error) {
      setStatus(`${prefix}写入输入框失败，未发送。`, "err");
      return false;
    }
    await sleep(350);
    let button = null;
    for (let i = 0; i < 10 && !button; i++) {
      button = findSendButton(editor);
      if (!button) await sleep(100);
    }
    if (!button) {
      setStatus(`${prefix}找不到发送按钮，未自动发送；请手动发送。`, "warn");
      return false;
    }
    if (!clickControl(button)) {
      setStatus(`${prefix}发送按钮无法点击，未自动发送；请手动发送。`, "warn");
      return false;
    }
    let cleared = false;
    for (let i = 0; i < 20; i++) {
      await sleep(150);
      if (!editorText(editor)) {
        cleared = true;
        break;
      }
    }
    await sleep(250);
    const after = countOwnMessages(content);
    if (cleared && after > before) {
      setStatus(`${prefix}已发送。`, "ok");
      return true;
    }
    if (cleared) {
      setStatus(`${prefix}已点击发送且输入框已清空，但暂未回读到新消息；请检查是否已发出。`, "warn");
      return true;
    }
    setStatus(`${prefix}自动发送未生效（输入框仍有内容）。为避免重复发送，未再次点击；请手动处理。`, "warn");
    return false;
  }

  async function fillReply() {
    refreshMessages();
    const textarea = role("reply");
    if (!textarea) return;
    const text = textarea.value.trim();
    if (!text) {
      setStatus("回复内容为空，请先生成或输入内容。", "warn");
      return;
    }
    if (isAutoSendOn()) {
      await sendChatMessage(text, "自动发送");
      return;
    }
    const editor = findEditor();
    if (!editor) {
      setStatus("找不到抖音私信输入框，请先打开一个私信会话；也可以先复制后手动粘贴。", "err");
      return;
    }
    try {
      if (writeEditor(editor, text)) {
        setStatus("已填入输入框。请检查内容后自行按回车发送。", "ok");
      } else {
        setStatus("已尝试填入，但输入框内容看起来不一致；请检查或点击“复制”粘贴。", "warn");
      }
    } catch (error) {
      setStatus("填入失败，请点击“复制”后手动粘贴。", "err");
    }
  }

  async function copyReply() {
    const textarea = role("reply");
    if (!textarea) return;
    const text = textarea.value.trim();
    if (!text) {
      setStatus("回复内容为空，请先生成或输入内容。", "warn");
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      setStatus("已复制到剪贴板。", "ok");
    } catch (error) {
      textarea.focus();
      textarea.select();
      const ok = document.execCommand("copy");
      setStatus(ok ? "已复制到剪贴板。" : "复制失败，请手动选择复制。", ok ? "ok" : "err");
    }
  }

  function setCollapsed(value) {
    collapsed = value;
    if (!root) return;
    const wrap = root.querySelector(".wrap");
    const bubble = root.querySelector(".bubble");
    if (wrap) wrap.hidden = value;
    if (bubble) bubble.hidden = !value;
    if (!value) {
      refreshMessages();
    }
  }

  function setVisible(value) {
    if (host) host.style.display = value ? "block" : "none";
  }

  function bind() {
    root.querySelector('[data-act="collapse"]').addEventListener("click", () => setCollapsed(true));
    root.querySelector('[data-act="expand"]').addEventListener("click", () => setCollapsed(false));
    root.querySelector('[data-act="refresh"]').addEventListener("click", () => {
      refreshMessages();
      const total = historyLoaded && historyContact === contact ? history.length : messages.length;
      setStatus(`已刷新，当前可见 ${messages.length} 条，已缓存 ${total} 条。`, "info");
    });
    root.querySelector('[data-act="history"]').addEventListener("click", loadHistoryManual);
    root.querySelector('[data-act="draft"]').addEventListener("click", () => generate("reply"));
    root.querySelector('[data-act="opener"]').addEventListener("click", () => generate("opener"));
    root.querySelector('[data-act="fill"]').addEventListener("click", fillReply);
    root.querySelector('[data-act="copy"]').addEventListener("click", copyReply);
    root.querySelector('[data-act="autosend"]').addEventListener("change", (event) => {
      if (!contact) {
        event.target.checked = false;
        setStatus("未识别到当前会话备注，无法开启自动发送。", "warn");
        return;
      }
      if (event.target.checked) prefs.autoSend[contact] = true;
      else delete prefs.autoSend[contact];
      savePrefs();
      updateAutoUi();
      setStatus(
        event.target.checked
          ? "已开启自动发送：生成后或点“填入输入框”时会发送第 1 条。"
          : "已关闭自动发送。",
        "info"
      );
    });
    root.querySelector('[data-act="autoreply"]').addEventListener("change", (event) => {
      if (!contact) {
        event.target.checked = false;
        setStatus("未识别到当前会话备注，无法开启自动回复。", "warn");
        return;
      }
      if (event.target.checked) {
        prefs.autoReply[contact] = true;
        autoReplySeen = JSON.stringify(messages);
      } else {
        delete prefs.autoReply[contact];
      }
      savePrefs();
      updateAutoUi();
      setStatus(
        event.target.checked
          ? "已开启自动回复：只处理开启后收到的对方新消息；需要保持当前私信页为可见标签。"
          : "已关闭自动回复。",
        "info"
      );
    });
    root.querySelector('[data-act="autoreplyall"]').addEventListener("change", (event) => {
      prefs.autoReplyAll = event.target.checked === true;
      if (prefs.autoReplyAll) {
        const snapshot = snapshotConversations();
        globalConversationState = buildGlobalState(snapshot);
        autoReplySeen = JSON.stringify(messages);
        autoReplyBaselinePending = false;
        const unread = snapshot.filter((entry) => entry.unread).length;
        savePrefs();
        updateAutoUi();
        setStatus(
          `已开启全局自动回复：已记录 ${snapshot.length} 个会话（其中 ${unread} 个显示未读）为基线；之后有新消息会自动切换并回复，需保持私信页为可见标签。`,
          "info"
        );
      } else {
        globalConversationState = null;
        savePrefs();
        updateAutoUi();
        setStatus("已关闭全局自动回复；当前备注的自动回复开关仍然有效。", "info");
      }
    });
  }

  function ensureHost() {
    if (host) return;
    const existing = document.getElementById(HOST_ID);
    if (existing) {
      host = existing;
      root = existing.shadowRoot;
      return;
    }
    host = document.createElement("div");
    host.id = HOST_ID;
    host.style.position = "fixed";
    host.style.top = "86px";
    host.style.right = "16px";
    host.style.zIndex = "2147483647";
    host.style.display = "none";
    host.style.pointerEvents = "none";
    host.style.maxWidth = "calc(100vw - 24px)";
    const shadow = host.attachShadow({ mode: "open" });
    shadow.innerHTML = `
      <style>
        :host { all: initial; }
        * { box-sizing: border-box; }
        [hidden] { display: none !important; }
        .wrap {
          width: 330px;
          max-width: calc(100vw - 24px);
          max-height: min(640px, calc(100vh - 110px));
          display: flex;
          flex-direction: column;
          overflow: hidden;
          border: 1px solid #333947;
          border-radius: 12px;
          background: #171a21;
          color: #eef1f6;
          box-shadow: 0 12px 36px rgba(0,0,0,.45);
          font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif;
          font-size: 12px;
          line-height: 1.5;
          pointer-events: auto;
        }
        .head {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
          padding: 9px 10px;
          background: #1f232c;
          border-bottom: 1px solid #2e3441;
        }
        .title { display: flex; align-items: center; gap: 7px; font-size: 13px; font-weight: 600; }
        .dot { width: 8px; height: 8px; border-radius: 50%; background: #22c55e; box-shadow: 0 0 8px #22c55e88; }
        .tag {
          padding: 1px 5px;
          border: 1px solid #3d465a;
          border-radius: 4px;
          color: #9fb0c9;
          font-size: 10px;
          font-weight: 400;
        }
        button {
          margin: 0;
          padding: 5px 9px;
          border: 1px solid #3b4352;
          border-radius: 7px;
          background: #252b36;
          color: #e7ecf4;
          font: inherit;
          line-height: 1.3;
          cursor: pointer;
        }
        button:hover { background: #303848; }
        button:disabled { opacity: .5; cursor: default; }
        .head button { padding: 2px 7px; }
        .body {
          display: flex;
          flex-direction: column;
          gap: 8px;
          padding: 10px;
          overflow: auto;
        }
        .hint { color: #a9b6c9; font-size: 11px; }
        .messages {
          display: flex;
          flex-direction: column;
          gap: 5px;
          max-height: 180px;
          min-height: 42px;
          padding: 7px;
          overflow: auto;
          border: 1px solid #2d3442;
          border-radius: 8px;
          background: #11141a;
        }
        .msg { display: flex; gap: 6px; align-items: flex-start; }
        .msg.me { flex-direction: row-reverse; text-align: right; }
        .who { flex: 0 0 auto; color: #7d8ba1; font-size: 10px; padding-top: 1px; }
        .msg.me .who { color: #6bb4ff; }
        .txt { white-space: pre-wrap; word-break: break-word; }
        .empty { color: #768297; font-size: 11px; }
        .row { display: flex; gap: 6px; }
        .row button { flex: 1; }
        .primary { background: #2563eb; border-color: #2563eb; color: #fff; }
        .primary:hover { background: #1d4ed8; }
        .status { min-height: 18px; color: #b8c4d6; font-size: 11px; white-space: pre-wrap; }
        .status[data-kind="ok"] { color: #86efac; }
        .status[data-kind="warn"] { color: #fcd34d; }
        .status[data-kind="err"] { color: #fca5a5; }
        .candidates { display: flex; flex-direction: column; gap: 5px; max-height: 190px; overflow: auto; }
        button.candidate {
          display: block;
          width: 100%;
          text-align: left;
          white-space: pre-wrap;
          word-break: break-word;
          background: #1d2531;
        }
        button.candidate.selected { border-color: #60a5fa; background: #1e3a5f; }
        textarea {
          width: 100%;
          min-height: 66px;
          max-height: 150px;
          resize: vertical;
          padding: 7px;
          border: 1px solid #3b4352;
          border-radius: 8px;
          background: #0f1217;
          color: #eef1f6;
          font: inherit;
          line-height: 1.5;
        }
        textarea:focus { outline: 1px solid #60a5fa; }
        .auto-row { align-items: center; justify-content: space-between; gap: 8px; }
        .auto-row label {
          display: flex;
          align-items: center;
          gap: 4px;
          color: #cbd5e1;
          font-size: 11px;
          cursor: pointer;
        }
        .auto-row input { margin: 0; accent-color: #2563eb; }
        .foot { color: #768297; font-size: 10px; }
        .bubble { pointer-events: auto; }
        .bubble button {
          height: 38px;
          padding: 0 14px;
          border-radius: 19px;
          background: #2563eb;
          border-color: #2563eb;
          color: #fff;
          box-shadow: 0 8px 24px rgba(0,0,0,.35);
          font-weight: 600;
        }
      </style>
      <div class="wrap">
        <div class="head">
          <div class="title"><span class="dot"></span>抖音私信助手<span class="tag">本地</span></div>
          <button data-act="collapse" title="收起">—</button>
        </div>
        <div class="body">
          <div class="hint">读取当前私信会话；生成时会自动向上翻历史消息（最多保留 120 条），并按相同备注共享微信/抖音的记忆。自动开关默认关闭；当前备注的开关只对当前会话生效。全局自动回复会自动切换会话，需要保持私信页为可见标签；输入框有草稿时不会发送。</div>
          <div class="hint" data-role="peer"></div>
          <div class="messages" data-role="messages"></div>
          <div class="row">
            <button data-act="refresh">刷新</button>
            <button data-act="history">翻历史</button>
            <button data-act="opener">主动开场</button>
            <button data-act="draft" class="primary">生成候选</button>
          </div>
          <div class="status" data-role="status" data-kind="info"></div>
          <div class="candidates" data-role="candidates"></div>
          <textarea data-role="reply" placeholder="回复内容或开场白，或点击上方按钮生成"></textarea>
          <div class="row">
            <button data-act="fill" class="primary">填入输入框</button>
            <button data-act="copy">复制</button>
          </div>
          <div class="row auto-row">
            <label title="开启后，生成或点填入时自动发送第 1 条候选"><input type="checkbox" data-act="autosend" data-role="autosend"> 自动发送</label>
            <label title="开启后，对方发来新消息时自动生成并发送；只处理开启后的新消息"><input type="checkbox" data-act="autoreply" data-role="autoreply"> 自动回复</label>
          </div>
          <div class="row auto-row">
            <label title="开启后，任何私信会话收到新消息都会自动切换并自动回复；只处理开启后的新消息，需要保持私信页为可见标签"><input type="checkbox" data-act="autoreplyall" data-role="autoreplyall"> 自动回复全部私信（自动切换）</label>
          </div>
          <div class="foot">候选由本机微信小助手生成。插件只读取当前页面上的对话；自动发送和自动回复只在输入框为空时生效，翻历史只滚动当前会话消息区。当前备注的自动开关不会切换会话；只有“自动回复全部私信”开启时才会自动切换会话。</div>
        </div>
      </div>
      <div class="bubble" hidden><button data-act="expand" title="展开抖音私信助手">助手</button></div>
    `;
    document.documentElement.appendChild(host);
    root = shadow;
    bind();
    renderMessages(true);
    updateAutoUi();
  }

  function syncRoute() {
    const onChat = isChatPage();
    if (onChat) {
      ensureHost();
      if (!wasOnChat) {
        collapsed = false;
        setCollapsed(false);
        refreshMessages();
      }
      setVisible(true);
    } else {
      setVisible(false);
    }
    wasOnChat = onChat;
  }

  function fireConversationClick(element) {
    if (!(element instanceof Element)) return;
    const options = { bubbles: true, cancelable: true, view: window };
    for (const [type, eventType] of [
      ["pointerdown", "PointerEvent"],
      ["mousedown", "MouseEvent"],
      ["pointerup", "PointerEvent"],
      ["mouseup", "MouseEvent"],
      ["click", "MouseEvent"]
    ]) {
      try {
        const Constructor = window[eventType] || MouseEvent;
        element.dispatchEvent(new Constructor(type, options));
      } catch (error) {
        // 某些事件类型在当前浏览器不可用，继续尝试其余事件。
      }
    }
    try {
      element.click();
    } catch (error) {
      // 忽略单个节点的点击异常。
    }
  }

  async function waitForTargetConversation(name, timeoutMs) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      refreshMessages();
      if (samePersonName(contact, name)) {
        for (let i = 0; i < 8; i++) {
          refreshMessages();
          if (messages.length) return true;
          await sleep(200);
        }
        return true;
      }
      await sleep(200);
    }
    return false;
  }

  async function switchToConversation(name) {
    for (let attempt = 0; attempt < 2; attempt++) {
      const target = snapshotConversations().find((entry) => entry.name === name);
      if (!target) return false;
      const item = target.item;
      fireConversationClick(item);
      if (await waitForTargetConversation(name, 1200)) return true;
      const desc = item.querySelector(CONVERSATION_DESC_SELECTORS.join(","));
      if (desc) {
        fireConversationClick(desc);
        if (await waitForTargetConversation(name, 1000)) return true;
      }
      const row = item.querySelector('[class*="rowArea2"]');
      if (row) {
        fireConversationClick(row);
        if (await waitForTargetConversation(name, 1000)) return true;
      }
      if (item.parentElement) {
        fireConversationClick(item.parentElement);
        if (await waitForTargetConversation(name, 800)) return true;
      }
      await sleep(300);
    }
    return false;
  }

  async function maybeGlobalAutoReply() {
    if (!prefs.autoReplyAll || busy || globalHandling || !isChatPage()) return;
    if (document.visibilityState !== "visible") return;
    const snapshot = snapshotConversations();
    if (!snapshot.length) return;
    if (!globalConversationState) {
      globalConversationState = buildGlobalState(snapshot);
      return;
    }
    const candidates = [];
    for (const entry of snapshot) {
      if (entry.selected) continue;
      const previous = globalConversationState.get(entry.name);
      if (!previous) {
        if (entry.unread) candidates.push(entry);
        continue;
      }
      if ((entry.unread && !previous.unread)
        || (previous.preview && entry.preview && entry.preview !== previous.preview)) {
        candidates.push(entry);
      }
    }
    if (!candidates.length) {
      for (const entry of snapshot) globalConversationState.set(entry.name, { unread: entry.unread, preview: entry.preview });
      return;
    }
    if (hasActiveDraft()) return;
    const target = candidates[0];
    globalConversationState.set(target.name, { unread: target.unread, preview: target.preview });
    globalHandling = true;
    setBusy(true);
    try {
      setStatus(`检测到「${target.name}」有新私信，正在自动切换…`, "info");
      const switched = await switchToConversation(target.name);
      if (!switched) {
        setStatus(`自动切换到「${target.name}」失败，未自动回复；消息仍保留在列表中。`, "warn");
        return;
      }
      if (!prefs.autoReplyAll) {
        setStatus("全局自动回复已关闭，已停止本次自动处理。", "info");
        return;
      }
      const last = messages[messages.length - 1];
      if (!last || last.from !== "her") {
        setStatus(`已切换到「${target.name}」，但最后一条不是对方发来的消息，未自动回复。`, "warn");
        return;
      }
      autoReplySeen = JSON.stringify(messages);
      setStatus(`检测到「${target.name}」有新私信，正在自动回复…`, "info");
      setBusy(false);
      await generate("reply", { automatic: true });
    } catch (error) {
      setStatus(`自动处理私信失败：${String(error && error.message || error)}`, "error");
    } finally {
      globalHandling = false;
      setBusy(false);
      if (prefs.autoReplyAll && globalConversationState) {
        const latest = snapshotConversations().find((entry) => entry.name === target.name);
        if (latest) globalConversationState.set(target.name, { unread: latest.unread, preview: latest.preview });
      }
    }
  }

  function maybeAutoReply() {
    if (busy || globalHandling || !contact || !isAutoReplyOn() || !messages.length) return;
    const signature = JSON.stringify(messages);
    const last = messages[messages.length - 1];
    if (!last || last.from !== "her") {
      autoReplySeen = signature;
      return;
    }
    if (document.visibilityState !== "visible") {
      // 不在可见标签页时不回复；同时记下当前消息，避免切回来后补回旧消息。
      autoReplySeen = signature;
      return;
    }
    if (signature === autoReplySeen) return;
    // 先标记为已处理，避免生成失败或页面轮询时重复触发。
    autoReplySeen = signature;
    const editor = findEditor();
    if (editor && editorText(editor)) {
      setStatus("检测到对方新消息，但输入框已有内容，未自动回复。", "warn");
      return;
    }
    setStatus("检测到对方新消息，正在自动回复…", "info");
    generate("reply", { automatic: true });
  }

  function boot() {
    loadPrefs();
    syncRoute();
    setInterval(() => {
      syncRoute();
      if (isChatPage()) {
        refreshMessages();
        maybeAutoReply();
        void maybeGlobalAutoReply();
      }
    }, SLEEP_MS);
    if (chrome && chrome.storage && chrome.storage.onChanged) {
      chrome.storage.onChanged.addListener((changes, area) => {
        if (area !== "local" || !changes.wingmanDouyinPrefs) return;
        const wasGlobal = prefs.autoReplyAll === true;
        prefs = sanitizePrefs(changes.wingmanDouyinPrefs.newValue);
        if (wasGlobal !== (prefs.autoReplyAll === true)) globalConversationState = null;
        autoReplySeen = JSON.stringify(messages);
        updateAutoUi();
      });
    }
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible" && root) {
        refreshMessages();
        autoReplySeen = JSON.stringify(messages);
        if (prefs.autoReplyAll) globalConversationState = buildGlobalState(snapshotConversations());
      }
    });
    chrome.runtime.onMessage.addListener((message) => {
      if (message && message.type === "wingman.show" && isChatPage()) {
        ensureHost();
        setVisible(true);
        setCollapsed(false);
        refreshMessages();
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
})();
