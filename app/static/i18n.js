"use strict";
/*
 * i18n.js — словари интерфейса и перевод ошибок сервера.
 * Отдельный файл, т.к. CSP запрещает inline-скрипты.
 * Подключается ДО app.js: даёт глобальные t(), UI_LANG, applyI18n(),
 * setUiLang(), trServer().
 */

const I18N_DICT = {
  en: {
    app_title: "My AI Chat",
    new_chat: "New chat",
    sign_in: "🔑 Sign in / account",
    user_badge: "👤 {name}",
    model: "Model",
    chat_history: "Chat history",
    settings: "Settings",
    statistics: "Statistics",
    stop_all: "Stop all processes",
    download_chat: "Download chat (.md)",
    message_placeholder: "Write a message…",
    send: "Send",
    welcome_title: "👋 Hi! I'm your local AI",
    welcome_sub: "I run on your own computer and can also control it. Try: «what's on my screen now?», «open Notepad», «take a screenshot».",
    close: "Close",
    stats_title: "Site statistics",
    account_title: "Account",
    username_label: "Name",
    username_ph: "e.g. moon",
    password_label: "Password",
    password_ph: "at least 4 characters",
    login: "Sign in",
    register: "Create account",
    acc_hint: "An account saves your chats and settings — sign in from any device and everything stays with you. Your data is stored on this computer.",
    logout: "Sign out",
    settings_title: "🎛️ Settings",
    ui_lang_label: "Interface language",
    ai_lang_label: "AI response language",
    temp_label: "Temperature (0–2, higher = more creative)",
    maxtok_label: "Max tokens per answer (0 = unlimited)",
    sysprompt_label: "System prompt (overrides the default)",
    sysprompt_ph: "e.g. You are a helpful assistant. Reply briefly.",
    reset_defaults: "Reset to defaults",
    save: "Save",
    settings_saved: "Settings saved ✓",
    no_chats: "No chats yet — start a new one!",
    new_chat_title: "New chat",
    delete_chat: "Delete chat",
    no_models: "no models found",
    copy: "📋 Copy",
    copied: "✓ Copied",
    copy_fail: "✗ Failed",
    export_header: "# Chat export — My AI Chat",
    export_date: "Date:",
    role_you: "👤 You",
    role_ai: "🤖 AI",
    role_error: "⚠️ Error",
    role_system: "ℹ️ System",
    nothing_export: "Nothing to export — the chat is empty.",
    stop_failed: "Could not stop the processes",
    stopped_gen: "⏹ Stopped: answer generation interrupted.",
    stopped_ps: "⏹ Stopped PowerShell commands: {n}",
    nothing_running: "Nothing is running right now.",
    stats_unavailable: "Statistics are unavailable",
    total_messages: "Total messages",
    ai_answers: "AI answers",
    avg_speed: "Average speed",
    tok_s: "tok/s",
    avg_time: "Average response time",
    s_unit: "s",
    tokens_spent: "Tokens spent (answers)",
    top_queries: "Top queries",
    visitors: "Visitors",
    guest: "Guest",
    name_len_err: "Name must be 2–32 characters",
    pass_len_err: "Password must be 4–128 characters",
    login_failed: "Something went wrong, try again",
    server_unreachable: "Could not reach the server",
    screenshot_alt: "Screenshot",
    error: "Error",
    server_error: "Server error",
    lost_connection: "Connection with the server was lost and the answer could not be restored. Please try again.",
    gear_title: "AI is working",
    tokens: "tokens",
  },
  ru: {
    app_title: "Мой ИИ-чат",
    new_chat: "Новый чат",
    sign_in: "🔑 Войти / аккаунт",
    user_badge: "👤 {name}",
    model: "Модель",
    chat_history: "История чатов",
    settings: "Настройки",
    statistics: "Статистика",
    stop_all: "Остановить все процессы",
    download_chat: "Скачать чат (.md)",
    message_placeholder: "Напиши сообщение…",
    send: "Отправить",
    welcome_title: "👋 Привет! Я твой локальный ИИ",
    welcome_sub: "Я работаю на твоём компьютере и могу им управлять. Попробуй: «что сейчас на экране?», «открой Блокнот», «сделай скриншот».",
    close: "Закрыть",
    stats_title: "Статистика сайта",
    account_title: "Аккаунт",
    username_label: "Имя",
    username_ph: "например moon",
    password_label: "Пароль",
    password_ph: "минимум 4 символа",
    login: "Войти",
    register: "Создать аккаунт",
    acc_hint: "Аккаунт сохраняет твои чаты и настройки — зайди с любого устройства, и всё будет с тобой. Данные хранятся на этом компьютере.",
    logout: "Выйти",
    settings_title: "🎛️ Настройки",
    ui_lang_label: "Язык интерфейса",
    ai_lang_label: "Язык ответов ИИ",
    temp_label: "Температура (0–2, больше = смелее)",
    maxtok_label: "Максимум токенов на ответ (0 = без лимита)",
    sysprompt_label: "Системный промпт (перекрывает основной)",
    sysprompt_ph: "например: Ты полезный ассистент. Отвечай кратко.",
    reset_defaults: "Сбросить настройки",
    save: "Сохранить",
    settings_saved: "Настройки сохранены ✓",
    no_chats: "Пока нет чатов — начни новый!",
    new_chat_title: "Новый чат",
    delete_chat: "Удалить чат",
    no_models: "модель не найдена",
    copy: "📋 Копировать",
    copied: "✓ Скопировано",
    copy_fail: "✗ Не вышло",
    export_header: "# Экспорт чата — Мой ИИ-чат",
    export_date: "Дата:",
    role_you: "👤 Ты",
    role_ai: "🤖 ИИ",
    role_error: "⚠️ Ошибка",
    role_system: "ℹ️ Система",
    nothing_export: "Пока нечего экспортировать — чат пуст.",
    stop_failed: "Не удалось остановить процессы",
    stopped_gen: "⏹ Остановлено: генерация ответа прервана.",
    stopped_ps: "⏹ Остановлено команд PowerShell: {n}",
    nothing_running: "Сейчас ничего не выполняется.",
    stats_unavailable: "Статистика недоступна",
    total_messages: "Всего сообщений",
    ai_answers: "Ответов ИИ",
    avg_speed: "Средняя скорость",
    tok_s: "ток/с",
    avg_time: "Среднее время ответа",
    s_unit: "с",
    tokens_spent: "Потрачено токенов (ответы)",
    top_queries: "Частые запросы",
    visitors: "Посетители",
    guest: "Гость",
    name_len_err: "Имя должно быть от 2 до 32 символов",
    pass_len_err: "Пароль должен быть от 4 до 128 символов",
    login_failed: "Не получилось, попробуй ещё раз",
    server_unreachable: "Не удалось связаться с сервером",
    screenshot_alt: "Скриншот экрана",
    error: "Ошибка",
    server_error: "Ошибка сервера",
    lost_connection: "Связь с сервером потеряна и ответ не восстановился. Попробуй ещё раз.",
    gear_title: "ИИ работает",
    tokens: "токенов",
  },
};

// Английские ошибки/детали сервера -> переводы для интерфейса (современный RU)
const SERVER_ERRORS_RU = [
  ["Internal server error", "Внутренняя ошибка сервера"],
  ["Account with this name already exists", "Аккаунт с таким именем уже существует"],
  ["Invalid name or password", "Неверное имя или пароль"],
  ["Invalid chat id", "Некорректный id чата"],
  ["Chat not found", "Чат не найден"],
  ["Nothing is running right now", "Сейчас ничего не выполняется"],
  ["No active request", "Нет активного запроса"],
  ["LM Studio server is unavailable", "Локальный сервер LM Studio недоступен. Открой LM Studio (Developer → Start Server) или перезапусти сайт."],
  ["could not load the model", "LM Studio не смог загрузить модель — не хватает памяти. Выбери модель поменьше или выгрузи лишние в LM Studio."],
  ["interrupted the response", "Модель прервала ответ. Попробуй ещё раз."],
];

let UI_LANG = "en";
try {
  const v = localStorage.getItem("uiLang");
  if (v === "en" || v === "ru") UI_LANG = v;
} catch (e) { /* localStorage может быть недоступен */ }

function t(key) {
  const d = I18N_DICT[UI_LANG] || I18N_DICT.en;
  return d[key] !== undefined ? d[key] : (I18N_DICT.en[key] !== undefined ? I18N_DICT.en[key] : key);
}

function trServer(msg) {
  if (!msg) return msg;
  if (UI_LANG === "en") return msg;
  for (const [en, ru] of SERVER_ERRORS_RU) {
    if (String(msg).includes(en)) return ru;
  }
  return msg;
}

function applyI18n() {
  document.documentElement.lang = UI_LANG;
  document.title = t("app_title");
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.getAttribute("data-i18n"));
  });
  document.querySelectorAll("[data-i18n-title]").forEach((el) => {
    el.title = t(el.getAttribute("data-i18n-title"));
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
    el.placeholder = t(el.getAttribute("data-i18n-placeholder"));
  });
  document.querySelectorAll("[data-i18n-aria]").forEach((el) => {
    el.setAttribute("aria-label", t(el.getAttribute("data-i18n-aria")));
  });
}

function setUiLang(lang) {
  UI_LANG = lang === "ru" ? "ru" : "en";
  try { localStorage.setItem("uiLang", UI_LANG); } catch (e) { /* noop */ }
  applyI18n();
}