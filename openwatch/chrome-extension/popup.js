const stateEl = document.getElementById("state");
const messageEl = document.getElementById("message");
const runNowButton = document.getElementById("run-now");
const openTabButton = document.getElementById("open-tab");
const wechatPairingCodeInput = document.getElementById("wechat-pairing-code");
const saveWechatPairingButton = document.getElementById("save-wechat-pairing");
const syncWechatSessionButton = document.getElementById("sync-wechat-session");

renderStatus();

runNowButton.addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "RUN_NOW" });
  await renderStatus();
});

openTabButton.addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "OPEN_THS_TAB" });
  await renderStatus();
});

saveWechatPairingButton.addEventListener("click", async () => {
  const result = await chrome.runtime.sendMessage({
    type: "SAVE_WECHAT_PAIRING_CODE",
    pairingCode: wechatPairingCodeInput.value,
  });
  messageEl.textContent = result && result.ok ? "公众号配对码已保存" : "配对码无效";
  if (result && result.ok) {
    wechatPairingCodeInput.value = "";
  }
});

syncWechatSessionButton.addEventListener("click", async () => {
  const result = await chrome.runtime.sendMessage({ type: "SYNC_WECHAT_SESSION" });
  messageEl.textContent = result && result.ok ? "公众号会话已同步" : `同步失败：${(result && result.reason) || "未知原因"}`;
});

async function renderStatus() {
  const status = await chrome.runtime.sendMessage({ type: "GET_STATUS" });
  stateEl.textContent = mapState(status.state);
  messageEl.textContent = [
    status.message || "",
    status.checkedAt ? formatTime(status.checkedAt) : "",
  ].filter(Boolean).join(" · ");
}

function mapState(state) {
  const names = {
    checking: "采集中",
    idle: "等待中",
    ok: "正常",
    offline: "本地未连接",
    waiting_for_tab: "等待同花顺页面",
    submit_failed: "提交失败",
    starting: "启动中",
  };
  return names[state] || state || "未知";
}

function formatTime(value) {
  return new Date(value).toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}
