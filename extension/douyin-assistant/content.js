(() => {
  "use strict";

  const HOST_ID = "wingman-douyin-extension-host";
  const CHAT_PAGE = /^\/chat(?:\/|$)/;
  const SLEEP_MS = 1500;
  const MAX_HISTORY_MESSAGES = 120;
  const MAX_HISTORY_STEPS = 30;
  const HISTORY_WAIT_MS = 450;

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
        const name = cleanText(el.innerText || el.textContent);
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
    return contact;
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

  async function generate(mode = "reply") {
    if (busy) return;
    const isOpener = mode === "opener";
    refreshMessages();
    if (!isOpener && !messages.length) {
      setStatus("没有读到当前会话消息，请先打开一个私信会话。", "warn");
      return;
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
      renderCandidates(response.candidates || []);
      if (isOpener) {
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

  function fillReply() {
    const textarea = role("reply");
    if (!textarea) return;
    const text = textarea.value.trim();
    if (!text) {
      setStatus("回复内容为空，请先生成或输入内容。", "warn");
      return;
    }
    refreshMessages();
    const editor = findEditor();
    if (!editor) {
      setStatus("找不到抖音私信输入框，请先打开一个私信会话；也可以先复制后手动粘贴。", "err");
      return;
    }
    try {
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
      const shown = (editor.innerText || editor.textContent || "").replace(/\u200b/g, "").trim();
      if (shown.includes(text.slice(0, 12))) {
        setStatus("已填入输入框。请检查内容后自行按回车发送；插件不会自动发送。", "ok");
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
          <div class="hint">读取当前私信会话；生成时会自动向上翻历史消息（最多保留 120 条），并按相同备注共享微信/抖音的记忆。填入后由你自行按回车发送；不会自动发送或切换会话。</div>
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
          <div class="foot">候选由本机微信小助手生成。插件只读取当前页面上的对话；翻历史只会滚动当前会话的消息区，不会切换会话。</div>
        </div>
      </div>
      <div class="bubble" hidden><button data-act="expand" title="展开抖音私信助手">助手</button></div>
    `;
    document.documentElement.appendChild(host);
    root = shadow;
    bind();
    renderMessages(true);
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

  function boot() {
    syncRoute();
    setInterval(() => {
      syncRoute();
      if (isChatPage()) refreshMessages();
    }, SLEEP_MS);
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
