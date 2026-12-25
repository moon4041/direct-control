// Мой ИИ-чат — клиент. Чат + SSE-стрим, история чатов (сайдбар), выбор модели.
"use strict";

const $ = (id) => document.getElementById(id);

const messagesEl = $("messages");
const chatForm = $("chat-form");
const messageInput = $("message-input");
const sendBtn = $("send-btn");
const gearEl = $("gear");
const chatListEl = $("chat-list");
const modelSelect = $("model-select");
const sidebarBackdrop = $("sidebar-backdrop");
const welcomeEl = $("welcome");

// Аккаунт (серверный вход по имени и паролю). Если пользователь вошёл,
// его deviceId становится идентификатором всех данных — чаты и память
// «следуют» за аккаунтом на любом устройстве.
function getAccount() {
  try {
    const acc = JSON.parse(localStorage.getItem("account") || "null");
    if (acc && typeof acc.name === "string" && /^[a-f0-9]{16}$/.test(acc.deviceId || "")) {
      return acc;
    }
  } catch (e) {}
  return null;
}

// Постоянный ID устройства: сохраняется в браузере, переживает смену IP,
// закрытие вкладки и «новый диалог». По нему сервер узнаёт пользователя.
function getDeviceId() {
  let id = "";
  try {
    // разовая «затравка» ID через URL (?device=...) — удобно для тестов
    const seed = new URLSearchParams(location.search).get("device");
    if (seed && /^[a-f0-9]{16}$/.test(seed)) return seed;
    const acc = getAccount();
    if (acc) return acc.deviceId;
    id = localStorage.getItem("deviceId") || "";
  } catch (e) {}
  if (!/^[a-f0-9]{16}$/.test(id)) {
    const bytes = new Uint8Array(8);
    crypto.getRandomValues(bytes);
    id = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    try { localStorage.setItem("deviceId", id); } catch (e) {}
  }
  return id;
}
let DEVICE_ID = getDeviceId();

function newChatId() {
  const bytes = new Uint8Array(8);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

let busy = false; // идёт ли сейчас стрим

// ---------- история чатов и текущий чат ----------
let currentChatId = "";        // id открытого чата (локально или с сервера)
let chatsCache = [];           // последний список чатов с сервера
let streamChatId = "";         // чат, к которому привязан текущий стрим

function rememberLastChat(chatId) {
  try { localStorage.setItem("lastChatId", chatId); } catch (e) {}
}

async function api(path, options) {
  const res = await fetch(path, options || {});
  let data = null;
  try { data = await res.json(); } catch (e) { /* пустое тело */ }
  return { ok: res.ok, status: res.status, data };
}

function scrollDown() {
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function setWelcome(visible) {
  welcomeEl.classList.toggle("hidden", !visible);
}

// ---------- мобильный сайдбар ----------
function closeSidebar() {
  document.body.classList.remove("sidebar-open");
  sidebarBackdrop.classList.add("hidden");
}
function toggleSidebar() {
  if (document.body.classList.contains("sidebar-open")) closeSidebar();
  else {
    document.body.classList.add("sidebar-open");
    sidebarBackdrop.classList.remove("hidden");
  }
}
$("menu-btn").addEventListener("click", toggleSidebar);
sidebarBackdrop.addEventListener("click", closeSidebar);

// ---------- список чатов (сайдбар) ----------

async function loadChats() {
  const r = await api("/api/chats?device_id=" + encodeURIComponent(DEVICE_ID));
  if (!r.ok || !r.data) return;
  chatsCache = r.data.chats || [];
  renderChatList();
}

function renderChatList() {
  chatListEl.innerHTML = "";
  if (!chatsCache.length) {
    const empty = document.createElement("div");
    empty.className = "chat-list-empty";
    empty.textContent = t("no_chats");
    chatListEl.appendChild(empty);
    return;
  }
  for (const c of chatsCache) {
    const item = document.createElement("div");
    item.className = "chat-item" + (c.id === currentChatId ? " active" : "");
    item.dataset.chatId = c.id;

    const title = document.createElement("span");
    title.className = "chat-title";
    title.textContent = (c.title || "").trim() || t("new_chat_title");
    item.appendChild(title);

    const del = document.createElement("button");
    del.type = "button";
    del.className = "chat-del";
    del.title = t("delete_chat");
    del.textContent = "🗑";
    del.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      await deleteChat(c.id);
    });
    item.appendChild(del);

    item.addEventListener("click", () => openChat(c.id));
    chatListEl.appendChild(item);
  }
}

async function deleteChat(chatId) {
  await api("/api/chats/" + encodeURIComponent(chatId) + "?device_id=" + encodeURIComponent(DEVICE_ID), {
    method: "DELETE",
  });
  chatsCache = chatsCache.filter((c) => c.id !== chatId);
  if (currentChatId === chatId) {
    if (chatsCache.length) {
      await openChat(chatsCache[0].id);
      return;
    }
    startNewChat();
  } else {
    renderChatList();
  }
}

// Открыть чат с сервера: загрузить сообщения и показать
async function openChat(chatId) {
  const r = await api("/api/chats/" + encodeURIComponent(chatId) + "/messages?device_id=" + encodeURIComponent(DEVICE_ID));
  if (!r.ok) {
    // чата уже нет на сервере — обновляем список
    await loadChats();
    if (chatsCache.length) await openChat(chatsCache[0].id);
    else startNewChat();
    return;
  }
  currentChatId = chatId;
  rememberLastChat(chatId);
  messagesEl.innerHTML = "";
  const msgs = (r.data && r.data.messages) || [];
  for (const m of msgs) {
    const role = m.role === "assistant" ? "ai" : m.role === "user" ? "user" : "system";
    const div = makeMsg(role);
    div.querySelector(".bubble").textContent = m.text || "";
  }
  setWelcome(false);
  renderChatList();
  closeSidebar();
  scrollDown();
  messageInput.focus();
}

// Новый чат: id генерируем локально, строка в БД появится после первого сообщения
function startNewChat() {
  currentChatId = newChatId();
  messagesEl.innerHTML = "";
  setWelcome(true);
  renderChatList();
  closeSidebar();
  messageInput.focus();
}

$("new-chat-btn").addEventListener("click", () => startNewChat());

// ---------- выбор модели ----------

async function loadModels() {
  let models = [];
  const r = await api("/api/models");
  if (r.ok && r.data && Array.isArray(r.data.models)) models = r.data.models;
  modelSelect.innerHTML = "";
  if (!models.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = t("no_models");
    modelSelect.appendChild(opt);
    modelSelect.disabled = true;
    return;
  }
  modelSelect.disabled = false;
  let saved = "";
  try { saved = localStorage.getItem("model") || ""; } catch (e) {}
  for (const m of models) {
    const opt = document.createElement("option");
    opt.value = m;
    opt.textContent = m;
    modelSelect.appendChild(opt);
  }
  if (saved && models.includes(saved)) modelSelect.value = saved;
}

modelSelect.addEventListener("change", () => {
  try { localStorage.setItem("model", modelSelect.value); } catch (e) {}
});

// ---------- сообщения ----------

function makeMsg(role) {
  const row = document.createElement("div");
  row.className = "msg " + role;
  row.dataset.role = role.split(/\s+/)[0];
  if (role === "user" || role === "ai") {
    const av = document.createElement("div");
    av.className = "avatar";
    av.textContent = role === "user" ? "👤" : "🤖";
    row.appendChild(av);
  }
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  row.appendChild(bubble);
  messagesEl.appendChild(row);
  scrollDown();
  return row;
}

function addMsg(cls, text) {
  const div = makeMsg(cls);
  div.querySelector(".bubble").textContent = text;
  return div;
}

// ---------- копирование и экспорт ----------

function copyTextToClipboard(text) {
  // clipboard API доступен только в «безопасном» контексте (https);
  // по http (Tailscale/LAN) — запасной путь через временный textarea
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(text);
  }
  return new Promise((resolve, reject) => {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      if (document.execCommand("copy")) resolve();
      else reject(new Error("copy failed"));
    } catch (e) { reject(e); }
    ta.remove();
  });
}

// Кнопка «Копировать» под готовым ответом ИИ: копирует только текст ответа
// (служебные строки инструментов и метки — не копируются)
function addCopyBtn(div) {
  if (!div || div.querySelector(".copy-btn")) return;
  const bubble = div.querySelector(".bubble");
  const textEl = bubble && bubble.querySelector(".ai-text");
  if (!textEl || !textEl.textContent.trim()) return;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "copy-btn";
  btn.textContent = t("copy");
  btn.addEventListener("click", async () => {
    try {
      await copyTextToClipboard(textEl.textContent);
      btn.textContent = t("copied");
    } catch (e) {
      btn.textContent = t("copy_fail");
    }
    setTimeout(() => { btn.textContent = t("copy"); }, 1500);
  });
  bubble.appendChild(btn);
}

// Экспорт текущего чата в файл .md: собирает всё, что показано на экране
$("export-btn").addEventListener("click", () => {
  const parts = [
    t("export_header"),
    `${t("export_date")} ${new Date().toLocaleString(UI_LANG === "ru" ? "ru-RU" : "en-US")}`,
    "",
  ];
  for (const m of messagesEl.children) {
    const role = m.dataset.role || "";
    const bubble = m.querySelector(".bubble");
    if (!bubble) continue;
    let txt;
    if (role === "ai") {
      const aiEl = bubble.querySelector(".ai-text");
      txt = aiEl ? aiEl.textContent.trim() : "";
    } else {
      txt = bubble.textContent.trim();
    }
    if (!txt) continue;
    let label;
    if (role === "user") label = t("role_you");
    else if (role === "ai") label = t("role_ai");
    else if (role === "error") label = t("role_error");
    else label = t("role_system");
    parts.push(`## ${label}`);
    parts.push(txt);
    parts.push("");
  }
  if (parts.length <= 3) {
    addMsg("system", t("nothing_export"));
    return;
  }
  const blob = new Blob([parts.join("\n")], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "chat-" + new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-") + ".md";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

// ---------- кнопки шапки ----------

$("stop-btn").addEventListener("click", async () => {
  const r = await api("/api/stop", { method: "POST" });
  if (!r.ok) {
    addMsg("error", trServer((r.data && r.data.detail) || "") || t("stop_failed"));
    return;
  }
  const d = r.data || {};
  if (d.stopped_generation) {
    addMsg("system", t("stopped_gen"));
  } else if (d.killed_commands) {
    addMsg("system", t("stopped_ps").replace("{n}", d.killed_commands));
  } else {
    addMsg("system", d.message ? trServer(d.message) : t("nothing_running"));
  }
});

// ---------- статистика (модальное окно) ----------

function statRow(key, val) {
  const row = document.createElement("div");
  row.className = "stat-row";
  const k = document.createElement("span");
  k.className = "stat-key";
  k.textContent = key;
  const v = document.createElement("span");
  v.className = "stat-val";
  v.textContent = val;
  row.appendChild(k);
  row.appendChild(v);
  return row;
}

function statSectionTitle(text) {
  const el = document.createElement("div");
  el.className = "stat-section-title";
  el.textContent = text;
  return el;
}

function statListItem(text) {
  const d = document.createElement("div");
  d.className = "stat-list-item";
  d.textContent = text;
  return d;
}

$("stats-btn").addEventListener("click", async () => {
  const r = await api("/api/stats");
  const body = $("stats-body");
  body.innerHTML = "";
  if (!r.ok || !r.data) {
    body.appendChild(statListItem(trServer((r.data && r.data.detail) || "") || t("stats_unavailable")));
  } else {
    const d = r.data;
    body.appendChild(statRow(t("total_messages"), String(d.messages_total != null ? d.messages_total : 0)));
    body.appendChild(statRow(t("ai_answers"), String(d.answers_total != null ? d.answers_total : 0)));
    body.appendChild(statRow(t("avg_speed"), d.avg_tps != null ? d.avg_tps + " " + t("tok_s") : "—"));
    body.appendChild(statRow(t("avg_time"), d.avg_latency_ms != null ? (d.avg_latency_ms / 1000).toFixed(1) + " " + t("s_unit") : "—"));
    body.appendChild(statRow(t("tokens_spent"), String(d.tokens_out_total != null ? d.tokens_out_total : 0)));
    if (d.top_queries && d.top_queries.length) {
      body.appendChild(statSectionTitle(t("top_queries")));
      for (const q of d.top_queries) body.appendChild(statListItem(`• ${q.text} (${q.count})`));
    }
    if (d.users && d.users.length) {
      body.appendChild(statSectionTitle(t("visitors")));
      for (const u of d.users) {
        body.appendChild(statListItem(`• ${u.name || t("guest")}`));
      }
    }
  }
  $("stats-modal").classList.remove("hidden");
});

$("stats-close").addEventListener("click", () => $("stats-modal").classList.add("hidden"));
$("stats-modal").addEventListener("click", (e) => {
  if (e.target === $("stats-modal")) $("stats-modal").classList.add("hidden");
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    $("stats-modal").classList.add("hidden");
    $("account-modal").classList.add("hidden");
    const sm = $("settings-modal");
    if (sm) sm.classList.add("hidden");
  }
});

// ---------- аккаунт ----------

function renderAccount() {
  const acc = getAccount();
  $("account-btn").textContent = acc ? t("user_badge").replace("{name}", acc.name) : t("sign_in");
}

function accShowError(msg) {
  const el = $("acc-error");
  el.textContent = msg || "";
  el.classList.toggle("hidden", !msg);
}

function openAccountModal() {
  const logged = !!getAccount();
  $("acc-form").classList.toggle("hidden", logged);
  $("acc-logout").classList.toggle("hidden", !logged);
  accShowError("");
  $("account-modal").classList.remove("hidden");
}

async function accSubmit(isLogin) {
  const name = $("acc-name").value.trim();
  const password = $("acc-pass").value;
  accShowError("");
  if (name.length < 2 || name.length > 32) return accShowError(t("name_len_err"));
  if (password.length < 4 || password.length > 128) return accShowError(t("pass_len_err"));
  const btn = isLogin ? $("acc-login") : $("acc-register");
  btn.disabled = true;
  try {
    const r = await api(isLogin ? "/api/account/login" : "/api/account/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, password, migrate_from: DEVICE_ID }),
    });
    if (r.ok && r.data && r.data.device_id) {
      try {
        localStorage.setItem("account", JSON.stringify({ name, deviceId: r.data.device_id }));
      } catch (e) {}
      location.reload();
      return;
    }
    accShowError(trServer((r.data && r.data.detail) || "") || t("login_failed"));
  } catch (e) {
    accShowError(t("server_unreachable"));
  }
  btn.disabled = false;
}

$("account-btn").addEventListener("click", openAccountModal);
$("acc-login").addEventListener("click", () => accSubmit(true));
$("acc-register").addEventListener("click", () => accSubmit(false));
$("acc-form").addEventListener("submit", (e) => {
  e.preventDefault();
  accSubmit(true);
});
$("acc-close").addEventListener("click", () => $("account-modal").classList.add("hidden"));
$("account-modal").addEventListener("click", (e) => {
  if (e.target === $("account-modal")) $("account-modal").classList.add("hidden");
});
$("acc-logout").addEventListener("click", () => {
  try { localStorage.removeItem("account"); } catch (e) {}
  location.reload();
});

// ---------- состояние стрима (для восстановления после «сна» вкладки) ---
let streamGen = 0;        // номер поколения стрима: старые циклы сами завершаются
let lastIdx = -1;         // id последнего полученного события (сервер нумерует их)
let gotDone = false;      // получили ли событие завершения
let lastEventAt = 0;      // когда последнее событие пришло (для проверки «живости»)
let activeController = null; // AbortController текущего соединения
let aiDiv = null;         // текущий ответ ИИ (элемент .msg)
let aiText = null;        // span с текстом ответа внутри пузырька

// Живая скорость токенов
let streamStart = 0;      // когда начались токены текущего ответа
let liveTpsEl = null;     // элемент с живой скоростью ток/с

// ---------- обработка событий сервера ----------

function stopTyping() {
  if (aiDiv) aiDiv.querySelector(".bubble").classList.remove("typing");
}

function handleEvent(event, payload) {
  if (event === "delta") {
    stopTyping();
    aiText.textContent += payload.text || "";
    updateLiveTps(aiText.textContent.length);
    scrollDown();
  } else if (event === "info") {
    // системное уведомление от сервера
    stopTyping();
    if (!aiText.textContent) { aiDiv.remove(); aiDiv = null; }
    addMsg("system", payload.detail || "");
  } else if (event === "usage") {
    finishAiMeta(payload);
  } else if (event === "tool") {
    stopTyping();
    const line = document.createElement("div");
    line.className = "tool-line pending";
    line.textContent = "⚙️ " + (payload.tool || "?") + (payload.args ? " · " + payload.args : "");
    aiDiv.querySelector(".bubble").appendChild(line);
    scrollDown();
  } else if (event === "tool_result") {
    const failed = typeof payload.result === "string" && (payload.result.startsWith("ОШИБКА") || payload.result.startsWith("ERROR"));
    const prev = aiDiv.querySelector(".tool-line:last-of-type");
    if (prev && prev.classList.contains("pending")) {
      prev.classList.remove("pending");
      prev.textContent = (failed ? "✗ " : "✓ ") + prev.textContent;
    } else {
      const line = document.createElement("div");
      line.className = "tool-line" + (failed ? " failed" : "");
      line.textContent = (failed ? "✗ " : "✓ ") + (payload.tool || "");
      aiDiv.querySelector(".bubble").appendChild(line);
    }
    if (payload.image) {
      const img = document.createElement("img");
      img.className = "screenshot";
      img.src = payload.image;
      img.alt = t("screenshot_alt");
      aiDiv.querySelector(".bubble").appendChild(img);
    }
    scrollDown();
  } else if (event === "error") {
    stopTyping();
    if (!aiText.textContent) {
      aiDiv.remove();
      addMsg("error", trServer(payload.detail || "") || t("error"));
    } else {
      addMsg("error", trServer(payload.detail || "") || payload.detail || "");
    }
  } else if (event === "done") {
    // показываем, какой моделью ответили
    if (payload && payload.model && aiDiv) {
      const bubble = aiDiv.querySelector(".bubble");
      let meta = bubble.querySelector(".msg-meta:not(.live-tps)");
      if (!meta) {
        meta = document.createElement("div");
        meta.className = "msg-meta";
        bubble.appendChild(meta);
      }
      meta.textContent += (meta.textContent ? " · " : "") + "🧠 " + payload.model;
    }
  }
}

// ---------- живая скорость и счётчик токенов ----------

function updateLiveTps(chars) {
  if (!aiDiv) return;
  if (!liveTpsEl) {
    streamStart = Date.now();
    liveTpsEl = document.createElement("div");
    liveTpsEl.className = "msg-meta live-tps";
    aiDiv.querySelector(".bubble").appendChild(liveTpsEl);
  }
  const sec = (Date.now() - streamStart) / 1000;
  const tps = sec > 0.5 ? Math.round((chars / 4) / sec) : 0;
  liveTpsEl.textContent = tps > 0 ? `⚡ ~${tps} ${t("tok_s")}…` : "";
  scrollDown();
}

function finishAiMeta(payload) {
  if (!aiDiv) return;
  if (liveTpsEl) { liveTpsEl.remove(); liveTpsEl = null; }
  const parts = [];
  if (payload.tokens_out) parts.push(`🔢 ${payload.tokens_out} ${t("tokens")}`);
  if (payload.tps) parts.push(`${payload.tps} ${t("tok_s")}`);
  if (payload.elapsed_ms) parts.push(`${(payload.elapsed_ms / 1000).toFixed(1)} ${t("s_unit")}`);
  if (!parts.length) return;
  const meta = document.createElement("div");
  meta.className = "msg-meta";
  meta.textContent = parts.join(" · ");
  aiDiv.querySelector(".bubble").appendChild(meta);
  scrollDown();
}

// Читаем SSE-поток (EventSource не умеет POST). Возвращает:
// "stale" — стрим отменён новым поколением; "ended" — поток закрылся.
async function readStream(body, gen) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const chunk = await reader.read();
    if (chunk.done) break;
    if (gen !== streamGen) return "stale";
    buffer += decoder.decode(chunk.value, { stream: true });

    // События разделяются пустой строкой
    let sep;
    while ((sep = buffer.indexOf("\n\n")) !== -1) {
      const raw = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);

      let event = "message";
      let dataStr = "";
      let id = null;
      for (const line of raw.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7).trim();
        else if (line.startsWith("data: ")) dataStr += line.slice(6);
        else if (line.startsWith("id: ")) id = parseInt(line.slice(4), 10);
      }
      if (!dataStr) continue; // keepalive-комментарии и прочий мусор

      let payload;
      try { payload = JSON.parse(dataStr); } catch (err) { continue; }

      if (id !== null && !Number.isNaN(id)) {
        lastIdx = id;
        lastEventAt = Date.now();
      }
      if (event === "done") gotDone = true;
      handleEvent(event, payload);
    }
  }
  return "ended";
}

// Восстановление после обрыва соединения (вкладка «проснулась», телефон
// заморозил страницу и т.п.): сервер хранит задачу и дочитает нас с lastIdx+1.
async function recover(gen) {
  if (activeController) { try { activeController.abort(); } catch (e) {} }
  for (let attempt = 0; attempt < 4; attempt++) {
    if (gen !== streamGen || gotDone) return;
    await new Promise((r) => setTimeout(r, 800 * (attempt + 1)));
    if (gen !== streamGen || gotDone) return;

    activeController = new AbortController();
    let res;
    try {
      res = await fetch(`/api/chat/stream?from=${lastIdx + 1}`, { signal: activeController.signal });
    } catch (err) {
      continue; // сеть ещё не ожила — попробуем ещё раз
    }
    if (res.status === 404) {
      // задачи нет (например, сервер перезапускали) — ответ потерян
      if (aiDiv) { stopTyping(); aiDiv.remove(); aiDiv = null; }
      addMsg("error", t("lost_connection"));
      return;
    }
    if (!res.ok || !res.body) continue;

    const r = await readStream(res.body, gen);
    if (r === "stale") return;
    if (gotDone) return;
    // поток закрылся, но завершения не было — повторим попытку
  }
}

// ---------- отправка сообщения и стрим ----------

function autoGrow() {
  messageInput.style.height = "auto";
  messageInput.style.height = Math.min(messageInput.scrollHeight, 140) + "px";
}
messageInput.addEventListener("input", autoGrow);

messageInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    chatForm.requestSubmit();
  }
});

chatForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = messageInput.value.trim();
  if (!text || busy) return;

  busy = true;
  sendBtn.disabled = true;
  messageInput.value = "";
  autoGrow();
  setWelcome(false);
  addMsg("user", text);
  show(gearEl);

  aiDiv = makeMsg("ai");
  aiDiv.querySelector(".bubble").classList.add("typing");
  aiText = document.createElement("span");
  aiText.className = "ai-text";
  aiDiv.querySelector(".bubble").appendChild(aiText);

  streamGen++;
  const gen = streamGen;
  lastIdx = -1;
  gotDone = false;
  lastEventAt = Date.now();
  liveTpsEl = null;
  streamChatId = currentChatId;

  try {
    activeController = new AbortController();
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign(
        {
          message: text,
          device_id: DEVICE_ID,
          chat_id: currentChatId,
          model: modelSelect.value || "",
        },
        settingsPayload()
      )),
      signal: activeController.signal,
    });

    if (!res.ok || !res.body) {
      let detail = "";
      try { detail = (await res.json()).detail || ""; } catch (err) {}
      aiDiv.remove(); aiDiv = null;
      addMsg("error", trServer(detail) || detail || t("server_error"));
      return;
    }

    const r = await readStream(res.body, gen);
    if (r === "stale") return;
    if (!gotDone) await recover(gen); // соединение оборвалось — догоняем
  } catch (err) {
    if (gen !== streamGen) return; // стрим отменён намеренно (восстановление)
    if (gotDone) return;
    await recover(gen);
  } finally {
    settle(gen);
  }
});

// Возвращает интерфейс в состояние «покой»: снимает индикаторы, разблокирует
// кнопку отправки. Вызывается и после обычного стрима, и после восстановления
// соединения (recover) — иначе кнопка остаётся серой навсегда.
function settle(gen) {
  if (gen !== streamGen) return; // UI уже обслуживает более новый стрим
  try {
    stopTyping();
    if (liveTpsEl) { liveTpsEl.remove(); liveTpsEl = null; }
    addCopyBtn(aiDiv); // под готовым ответом — кнопка «Копировать»
    // обновляем сайдбар: чат появился в истории, заголовок мог измениться
    rememberLastChat(streamChatId);
    loadChats();
  } catch (e) {
    // сайдбар/копирование не должны влиять на разблокировку ввода
    console.warn("settle:", e);
  }
  busy = false;
  hide(gearEl);
  sendBtn.disabled = false;
  messageInput.focus();
}

// ---------- утилиты ----------

function show(el) { el.classList.remove("hidden"); }
function hide(el) { el.classList.add("hidden"); }

// Вкладка могла «уснуть» в фоне и потерять соединение. Когда пользователь
// возвращается — если события давно не приходили, переподключаемся и догоняем.
// После recover обязательно вызываем settle(), иначе кнопка отправки
// останется серой (оригинальный submit-обработчик уже отменён по gen).
document.addEventListener("visibilitychange", () => {
  if (!busy || document.visibilityState !== "visible") return;
  if (Date.now() - lastEventAt < 8000) return; // стрим явно живой
  streamGen++;
  const gen = streamGen;
  recover(gen).finally(() => settle(gen));
});

// ---------- настройки ----------

const SETTINGS_DEFAULTS = { lang: "en", temperature: 0.7, max_tokens: 0, system_prompt: "" };
let SETTINGS = Object.assign({}, SETTINGS_DEFAULTS);

function clampNum(v, min, max, def, asInt) {
  let n = Number(v);
  if (!isFinite(n)) n = def;
  n = Math.min(max, Math.max(min, n));
  if (asInt) n = Math.round(n);
  return n;
}

function loadSettings() {
  try {
    const raw = localStorage.getItem("settings");
    if (!raw) return;
    const s = JSON.parse(raw);
    SETTINGS = {
      lang: s.lang === "ru" ? "ru" : "en",
      temperature: clampNum(s.temperature, 0, 2, SETTINGS_DEFAULTS.temperature),
      max_tokens: clampNum(s.max_tokens, 0, 32768, SETTINGS_DEFAULTS.max_tokens, true),
      system_prompt: typeof s.system_prompt === "string" ? s.system_prompt.slice(0, 4000) : "",
    };
  } catch (e) {
    SETTINGS = Object.assign({}, SETTINGS_DEFAULTS);
  }
}

function settingsPayload() {
  return {
    lang: SETTINGS.lang,
    temperature: SETTINGS.temperature,
    max_tokens: SETTINGS.max_tokens,
    system_prompt: SETTINGS.system_prompt,
  };
}

function applyUiLangChange() {
  renderChatList();
  renderAccount();
}

$("settings-btn").addEventListener("click", () => {
  $("set-uilang").value = UI_LANG;
  $("set-lang").value = SETTINGS.lang;
  $("set-temp").value = SETTINGS.temperature;
  $("set-maxtok").value = SETTINGS.max_tokens;
  $("set-sysprompt").value = SETTINGS.system_prompt;
  $("set-status").classList.add("hidden");
  $("settings-modal").classList.remove("hidden");
});

$("settings-close").addEventListener("click", () => $("settings-modal").classList.add("hidden"));
$("settings-modal").addEventListener("click", (e) => {
  if (e.target === $("settings-modal")) $("settings-modal").classList.add("hidden");
});

// язык интерфейса меняется мгновенно, ещё до нажатия «Сохранить»
$("set-uilang").addEventListener("change", () => {
  setUiLang($("set-uilang").value);
  applyUiLangChange();
});

$("set-form").addEventListener("submit", (e) => {
  e.preventDefault();
  SETTINGS.lang = $("set-lang").value === "ru" ? "ru" : "en";
  SETTINGS.temperature = clampNum($("set-temp").value, 0, 2, SETTINGS_DEFAULTS.temperature);
  SETTINGS.max_tokens = clampNum($("set-maxtok").value, 0, 32768, SETTINGS_DEFAULTS.max_tokens, true);
  SETTINGS.system_prompt = $("set-sysprompt").value.slice(0, 4000);
  try { localStorage.setItem("settings", JSON.stringify(SETTINGS)); } catch (err) { /* noop */ }
  // если язык интерфейса меняли без события change (например после Reset)
  const ul = $("set-uilang").value === "ru" ? "ru" : "en";
  if (ul !== UI_LANG) { setUiLang(ul); applyUiLangChange(); }
  const st = $("set-status");
  st.textContent = "✅ " + t("settings_saved");
  st.classList.remove("hidden");
  setTimeout(() => st.classList.add("hidden"), 2000);
});

$("set-reset").addEventListener("click", () => {
  $("set-uilang").value = "en";
  $("set-lang").value = "en";
  $("set-temp").value = String(SETTINGS_DEFAULTS.temperature);
  $("set-maxtok").value = String(SETTINGS_DEFAULTS.max_tokens);
  $("set-sysprompt").value = "";
});

// ---------- старт ----------

(async function init() {
  loadSettings();
  applyI18n();
  renderAccount();
  loadModels();
  await loadChats();
  let target = "";
  try { target = localStorage.getItem("lastChatId") || ""; } catch (e) {}
  if (target && chatsCache.some((c) => c.id === target)) {
    await openChat(target);
  } else if (chatsCache.length) {
    await openChat(chatsCache[0].id);
  } else {
    currentChatId = newChatId();
    setWelcome(true);
    renderChatList();
  }
  messageInput.focus();
})();