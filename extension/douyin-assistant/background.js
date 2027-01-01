const BRIDGE_URL = "http://127.0.0.1:18765";

async function askLocalAssistant(messages, mode, contact) {
  try {
    const response = await fetch(`${BRIDGE_URL}/api/douyin/draft`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Wingman-Client": "douyin-extension"
      },
      body: JSON.stringify({ messages, mode, contact })
    });
    let data = {};
    try {
      data = await response.json();
    } catch (error) {
      data = {};
    }
    if (!response.ok || !data.ok) {
      return {
        ok: false,
        error: data.error === "draft_failed"
          ? "后端生成失败，请检查本机微信小助手的模型配置和日志。"
          : `本机助手返回 HTTP ${response.status}，请确认微信小助手已启动。`
      };
    }
    return { ok: true, ...data };
  } catch (error) {
    return {
      ok: false,
      error: "无法连接本机助手（127.0.0.1:18765），请先启动微信小助手。"
    };
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message && (message.type === "wingman.draft" || message.type === "wingman.opener")) {
    const messages = Array.isArray(message.messages) ? message.messages : [];
    const mode = message.type === "wingman.opener" ? "opener" : "reply";
    const contact = typeof message.contact === "string" ? message.contact : "";
    askLocalAssistant(messages, mode, contact).then(sendResponse);
    return true;
  }
  return false;
});

chrome.action.onClicked.addListener((tab) => {
  if (!tab || !tab.id) return;
  chrome.tabs.sendMessage(tab.id, { type: "wingman.show" }).catch(() => {});
});
