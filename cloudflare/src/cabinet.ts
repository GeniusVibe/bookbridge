/**
 * The user cabinet page served by this Worker at /cabinet (and /).
 *
 * It is deliberately same-origin with Better Auth: session cookies, the
 * Google OAuth round-trip and links from transactional mail all land on
 * one origin, so no cross-site cookie or CORS accommodation is needed.
 * One static page, vanilla JS, no external resources — the page talks to
 * the Better Auth REST endpoints under /api/auth/* and reads the public
 * feature flags from /api/cabinet/config. Signed-out visitors get sign-in
 * (password, Google, or a one-time code from the inbox); signed-in users
 * get profile, linked accounts, sessions/devices and security controls.
 * The local Python app links here from its own settings cabinet instead
 * of duplicating any of this (ui.cabinet.auth_url in its config.json).
 */

const PAGE = `<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Кабинет — BookBridge</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Crect width='24' height='24' rx='5' fill='%232600e6'/%3E%3Cpath d='M5 6h4a3 3 0 0 1 3 3v9a2 2 0 0 0-2-2H5zM19 6h-4a3 3 0 0 0-3 3v9a2 2 0 0 1 2-2h5z' fill='white'/%3E%3C/svg%3E">
<meta name="description" content="Аккаунт BookBridge: вход по почте или через Google, профиль, сессии и безопасность.">
<style>
:root{
  --primary:#2600e6; --bg:#f5f5f7; --surface:#ffffff; --ink:#1d1d1f; --muted:#6e6e73;
  --border:#dedee3; --success:#137c65; --danger:#973e1a; --radius:14px;
  color-scheme:light;
}
@media (prefers-color-scheme:dark){
  :root{ --primary:#8f8cff; --bg:#141416; --surface:#1e1e22; --ink:#f2f2f5; --muted:#a1a1a8; --border:#33333a; color-scheme:dark; }
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;padding:0 16px calc(24px + env(safe-area-inset-bottom))}
header{max-width:680px;margin:0 auto;padding:20px 0 4px;display:flex;align-items:center;gap:10px}
.logo{width:34px;height:34px;border-radius:9px;background:var(--primary);display:grid;place-items:center;color:#fff;flex:none}
.logo svg{width:20px;height:20px}
.brand{font-weight:700;font-size:18px;letter-spacing:-.02em}
main{max-width:680px;margin:0 auto;padding:16px 0 32px}
h1{font-size:28px;letter-spacing:-.03em;margin:8px 0 4px}
h2{font-size:17px;margin:0 0 2px}
.sub{color:var(--muted);margin:0 0 20px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:20px;margin:0 0 16px}
.card .hint{margin:10px 0 0}
.tabs{display:flex;gap:6px;margin:0 0 18px;background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:4px}
.tab{flex:1;min-height:44px;border:0;border-radius:9px;background:transparent;color:var(--muted);font:inherit;font-weight:600;cursor:pointer}
.tab[aria-selected="true"]{background:var(--bg);color:var(--ink)}
.tab:focus-visible,button:focus-visible,a:focus-visible,input:focus-visible{outline:2px solid var(--primary);outline-offset:2px}
form{display:grid;gap:12px}
label{display:grid;gap:6px;font-size:14px;font-weight:600}
input{min-height:48px;border:1px solid var(--border);border-radius:10px;background:var(--surface);color:var(--ink);font:inherit;padding:0 12px;width:100%}
button.primary,button.secondary{min-height:48px;border-radius:10px;font:inherit;font-weight:700;cursor:pointer;border:1px solid transparent}
button.primary{background:var(--primary);color:#fff}
button.secondary{background:transparent;border-color:var(--border);color:var(--ink)}
button.quiet{min-height:44px;border:0;background:transparent;color:var(--primary);font:inherit;font-weight:600;cursor:pointer;padding:0 8px}
button.danger{background:transparent;border-color:var(--danger);color:var(--danger)}
button:disabled{opacity:.55;cursor:wait}
.divider{display:flex;align-items:center;gap:12px;color:var(--muted);font-size:13px;margin:16px 0}
.divider::before,.divider::after{content:"";height:1px;background:var(--border);flex:1}
.google{width:100%;display:flex;align-items:center;justify-content:center;gap:10px}
.google svg{width:18px;height:18px;flex:none}
.hint{color:var(--muted);font-size:14px;line-height:1.55}
.notice{border-radius:12px;padding:12px 16px;margin:16px 0;font-size:15px}
.notice.error{background:transparent;border:1px solid var(--danger);color:var(--danger)}
.notice.ok{background:transparent;border:1px solid var(--success);color:var(--success)}
.row{display:flex;align-items:center;gap:12px;padding:12px 0;border-top:1px solid var(--border)}
.row:first-of-type{border-top:0}
.row .grow{flex:1;min-width:0}
.row .value{color:var(--muted);font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.badge{display:inline-block;font-size:12px;font-weight:700;border-radius:999px;padding:2px 10px;border:1px solid var(--success);color:var(--success)}
.badge.warn{border-color:var(--danger);color:var(--danger)}
.avatar{width:52px;height:52px;border-radius:50%;object-fit:cover;background:var(--bg);flex:none}
.initials{width:52px;height:52px;border-radius:50%;background:var(--primary);color:#fff;display:grid;place-items:center;font-weight:700;font-size:20px;flex:none}
.inline-form{display:flex;gap:8px;flex-wrap:wrap}
.inline-form input{flex:1 1 200px}
.hidden{display:none!important}
footer{max-width:680px;margin:0 auto;color:var(--muted);font-size:13px;padding-bottom:8px}
</style>
</head>
<body>
<header>
  <span class="logo" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 4h6a4 4 0 0 1 4 4v12a3 3 0 0 0-3-3H2z"/><path d="M22 4h-6a4 4 0 0 0-4 4v12a3 3 0 0 1 3-3h7z"/></svg></span>
  <span class="brand">BookBridge</span>
</header>
<main>
  <p id="notice" class="notice hidden" role="alert"></p>

  <div id="tokenReset" class="card hidden">
    <h2>Новый пароль</h2>
    <p class="hint">Вы перешли по ссылке из письма. Введите новый пароль.</p>
    <form id="tokenResetForm" style="margin-top:12px">
      <label>Новый пароль<input type="password" id="tokenNewPassword" required minlength="8" autocomplete="new-password"></label>
      <button class="primary" type="submit">Сохранить пароль</button>
    </form>
  </div>

  <section id="signedOut">
    <h1>Кабинет</h1>
    <p class="sub">Войдите, чтобы синхронизировать книги, позиции чтения, пометки и карточки между устройствами.</p>
    <div class="tabs" role="tablist" aria-label="Способ входа">
      <button class="tab" type="button" role="tab" id="tabLogin" aria-selected="true">Вход</button>
      <button class="tab" type="button" role="tab" id="tabSignup" aria-selected="false">Регистрация</button>
      <button class="tab" type="button" role="tab" id="tabOtp" aria-selected="false">Код из письма</button>
    </div>

    <div class="card">
      <button type="button" id="googleSignIn" class="secondary google hidden">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#4285F4" d="M23.5 12.3c0-.9-.1-1.5-.3-2.2H12v4.3h6.5c-.1 1.1-.8 2.7-2.4 3.8l3.7 2.9c2.3-2.1 3.7-5.1 3.7-8.8z"/><path fill="#34A853" d="M12 24c3.2 0 5.9-1.1 7.9-2.9l-3.7-2.9c-1 .7-2.4 1.2-4.2 1.2-3.2 0-5.9-2.1-6.8-5l-3.9 3C3.3 21.3 7.3 24 12 24z"/><path fill="#FBBC05" d="M5.2 14.4c-.2-.7-.4-1.5-.4-2.4s.1-1.7.4-2.4l-3.9-3C.5 8.2 0 10 0 12s.5 3.8 1.3 5.4z"/><path fill="#EA4335" d="M12 4.7c1.8 0 3 .8 3.7 1.4l3.3-3.2C17.9 1.1 15.2 0 12 0 7.3 0 3.3 2.7 1.3 6.6l3.9 3c.9-2.8 3.6-4.9 6.8-4.9z"/></svg>
        Войти через Google
      </button>
      <div class="divider hidden" id="googleDivider">или по почте</div>

      <form id="loginForm">
        <label>Почта<input type="email" id="loginEmail" required autocomplete="email"></label>
        <label>Пароль<input type="password" id="loginPassword" required autocomplete="current-password"></label>
        <button class="primary" type="submit">Войти</button>
        <button class="quiet" type="button" id="forgotToggle">Забыли пароль?</button>
      </form>

      <form id="signupForm" class="hidden">
        <label>Имя<input type="text" id="signupName" required autocomplete="name"></label>
        <label>Почта<input type="email" id="signupEmail" required autocomplete="email"></label>
        <label>Пароль<input type="password" id="signupPassword" required minlength="8" autocomplete="new-password"></label>
        <button class="primary" type="submit">Создать аккаунт</button>
        <p class="hint">После регистрации на почту придёт код подтверждения.</p>
      </form>

      <form id="otpForm" class="hidden">
        <label>Почта<input type="email" id="otpEmail" required autocomplete="email"></label>
        <button class="secondary" type="button" id="otpSend">Отправить код</button>
        <label id="otpCodeWrap" class="hidden">Код из письма<input id="otpCode" inputmode="numeric" autocomplete="one-time-code" maxlength="12"></label>
        <label id="otpNameWrap" class="hidden">Имя (для нового аккаунта)<input type="text" id="otpName" autocomplete="name"></label>
        <button class="primary hidden" type="submit" id="otpSubmit">Войти по коду</button>
        <p class="hint">Код действует 10 минут. Если аккаунта ещё нет, он создастся автоматически.</p>
      </form>

      <form id="resetForm" class="hidden" style="margin-top:16px">
        <label>Почта<input type="email" id="resetEmail" autocomplete="email"></label>
        <button class="secondary" type="button" id="resetSend">Отправить код сброса</button>
        <label id="resetCodeWrap" class="hidden">Код из письма<input id="resetCode" inputmode="numeric" autocomplete="one-time-code" maxlength="12"></label>
        <label id="resetPassWrap" class="hidden">Новый пароль<input type="password" id="resetPassword" minlength="8" autocomplete="new-password"></label>
        <button class="primary hidden" type="submit" id="resetSubmit">Сохранить новый пароль</button>
      </form>
    </div>
  </section>

  <section id="signedIn" class="hidden">
    <h1>Кабинет</h1>
    <p class="sub" id="greeting"></p>

    <div class="card">
      <h2>Профиль</h2>
      <div class="row">
        <span id="avatarBox"></span>
        <span class="grow">
          <span id="profileName"></span><br>
          <span class="value" id="profileEmail"></span>
          <span class="badge hidden" id="verifiedBadge">Почта подтверждена</span>
          <span class="badge warn hidden" id="unverifiedBadge">Почта не подтверждена</span>
        </span>
      </div>
      <p class="hint" id="memberSince"></p>
      <form id="verifyForm" class="hidden" style="margin-top:12px">
        <p class="hint">Подтвердите почту кодом из письма — это защитит аккаунт и позволит сбрасывать пароль.</p>
        <div class="inline-form">
          <input id="verifyCode" inputmode="numeric" autocomplete="one-time-code" maxlength="12" required aria-label="Код подтверждения">
          <button class="secondary" type="submit">Подтвердить</button>
          <button class="quiet" type="button" id="verifyResend">Отправить код снова</button>
        </div>
      </form>
      <form id="nameForm" style="margin-top:16px">
        <label>Имя<input type="text" id="editName" autocomplete="name"></label>
        <button class="secondary" type="submit">Сохранить имя</button>
      </form>
    </div>

    <div class="card">
      <h2>Смена почты</h2>
      <p class="hint">Код придёт на новый адрес; почта сменится после его ввода.</p>
      <form id="changeEmailForm" style="margin-top:12px">
        <label>Новая почта<input type="email" id="newEmail" required autocomplete="email"></label>
        <button class="secondary" type="button" id="changeEmailSend">Отправить код на новую почту</button>
        <label id="changeEmailCodeWrap" class="hidden">Код из письма<input id="changeEmailCode" inputmode="numeric" autocomplete="one-time-code" maxlength="12"></label>
        <button class="primary hidden" type="submit" id="changeEmailSubmit">Сменить почту</button>
      </form>
    </div>

    <div class="card">
      <h2>Подключённые аккаунты</h2>
      <div id="accountsList"></div>
      <button class="secondary google hidden" type="button" id="linkGoogle" style="margin-top:12px">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#4285F4" d="M23.5 12.3c0-.9-.1-1.5-.3-2.2H12v4.3h6.5c-.1 1.1-.8 2.7-2.4 3.8l3.7 2.9c2.3-2.1 3.7-5.1 3.7-8.8z"/><path fill="#34A853" d="M12 24c3.2 0 5.9-1.1 7.9-2.9l-3.7-2.9c-1 .7-2.4 1.2-4.2 1.2-3.2 0-5.9-2.1-6.8-5l-3.9 3C3.3 21.3 7.3 24 12 24z"/><path fill="#FBBC05" d="M5.2 14.4c-.2-.7-.4-1.5-.4-2.4s.1-1.7.4-2.4l-3.9-3C.5 8.2 0 10 0 12s.5 3.8 1.3 5.4z"/><path fill="#EA4335" d="M12 4.7c1.8 0 3 .8 3.7 1.4l3.3-3.2C17.9 1.1 15.2 0 12 0 7.3 0 3.3 2.7 1.3 6.6l3.9-3c.9-2.8 3.6-4.9 6.8-4.9z"/></svg>
        Подключить Google
      </button>
      <p class="hint hidden" id="noPasswordHint">Пароль не задан: вы входите через Google или по коду из письма.</p>
    </div>

    <div class="card" id="passwordCard">
      <h2>Пароль</h2>
      <form id="passwordForm" style="margin-top:12px">
        <label>Текущий пароль<input type="password" id="currentPassword" autocomplete="current-password"></label>
        <label>Новый пароль<input type="password" id="newPassword" required minlength="8" autocomplete="new-password"></label>
        <label>Новый пароль ещё раз<input type="password" id="repeatPassword" required minlength="8" autocomplete="new-password"></label>
        <button class="primary" type="submit">Сменить пароль</button>
        <p class="hint">Другие сессии будут завершены.</p>
      </form>
    </div>

    <div class="card">
      <h2>Сессии и устройства</h2>
      <div id="sessionsList"><p class="hint">Загрузка…</p></div>
      <button class="secondary" type="button" id="revokeOthers" style="margin-top:12px">Завершить все другие сессии</button>
    </div>

    <div class="card">
      <h2>Выход и удаление</h2>
      <div class="inline-form" style="margin-top:12px">
        <button class="secondary" type="button" id="signOut">Выйти из аккаунта</button>
      </div>
      <form id="deleteForm" style="margin-top:16px">
        <p class="hint">Удаление необратимо: аккаунт, книги и данные синхронизации будут удалены. На почту придёт письмо подтверждения — удаление завершится после перехода по ссылке из него.</p>
        <label id="deletePassWrap">Пароль<input type="password" id="deletePassword" autocomplete="current-password"></label>
        <button class="danger secondary" type="submit">Запросить удаление аккаунта</button>
      </form>
    </div>
  </section>
</main>
<footer>BookBridge · аккаунт и синхронизация работают на Cloudflare</footer>
<script>
"use strict";
var $ = function (id) { return document.getElementById(id); };
var user = null;
var googleEnabled = false;

function notice(message, ok) {
  var box = $("notice");
  box.textContent = message || "";
  box.className = message ? ("notice " + (ok ? "ok" : "error")) : "notice hidden";
}
function busy(form, state) {
  var buttons = form.querySelectorAll("button");
  for (var i = 0; i < buttons.length; i++) buttons[i].disabled = state;
}
async function api(path, body, method) {
  var options = { method: method || (body ? "POST" : "GET"), credentials: "same-origin", headers: {} };
  if (body) { options.headers["content-type"] = "application/json"; options.body = JSON.stringify(body); }
  var response = await fetch(path, options);
  var data = null;
  try { data = await response.json(); } catch (e) { data = null; }
  if (!response.ok) {
    var message = (data && (data.message || data.error)) || "";
    if (data && data.code === "INVALID_PASSWORD") message = "Неверный пароль.";
    else if (data && data.code === "SESSION_EXPIRED") message = "Сессия устарела: войдите снова.";
    else if (data && data.code === "TOO_MANY_ATTEMPTS") message = "Слишком много попыток. Запросите новый код.";
    else if (data && data.code === "OTP_EXPIRED") message = "Код истёк. Запросите новый.";
    else if (data && data.code === "INVALID_OTP") message = "Неверный код.";
    else if (data && data.code === "FAILED_TO_UNLINK_LAST_ACCOUNT") message = "Нельзя отключить единственный способ входа.";
    else if (!message) message = "Не удалось выполнить запрос (" + response.status + ").";
    var error = new Error(message);
    error.code = data && data.code;
    throw error;
  }
  return data;
}
function el(tag, text, className) {
  var node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function dateText(value) {
  if (!value) return "";
  var date = new Date(value);
  return isNaN(date.getTime()) ? "" : date.toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" });
}
function showTab(name) {
  $("tabLogin").setAttribute("aria-selected", name === "login" ? "true" : "false");
  $("tabSignup").setAttribute("aria-selected", name === "signup" ? "true" : "false");
  $("tabOtp").setAttribute("aria-selected", name === "otp" ? "true" : "false");
  $("loginForm").classList.toggle("hidden", name !== "login");
  $("signupForm").classList.toggle("hidden", name !== "signup");
  $("otpForm").classList.toggle("hidden", name !== "otp");
  notice("");
}
async function googleRedirect(path) {
  var data = await api(path, { provider: "google", callbackURL: "/cabinet" });
  if (data && data.url) { window.location.href = data.url; return; }
  throw new Error("Не удалось перейти к Google.");
}
async function loadConfig() {
  try {
    var config = await api("/api/cabinet/config");
    googleEnabled = !!(config && config.google);
    $("googleSignIn").classList.toggle("hidden", !googleEnabled);
    $("googleDivider").classList.toggle("hidden", !googleEnabled);
    if (config && config.signupOpen === false) {
      $("tabSignup").disabled = true;
      $("tabSignup").textContent = "Регистрация закрыта";
    }
  } catch (e) { /* config is advisory; auth calls will surface real errors */ }
}
async function loadSession() {
  var data = null;
  try { data = await api("/api/auth/get-session"); } catch (e) { data = null; }
  user = (data && data.user) || null;
  render();
  if (user) { loadAccounts(); loadSessions(); }
}
function render() {
  $("signedOut").classList.toggle("hidden", !!user);
  $("signedIn").classList.toggle("hidden", !user);
  if (!user) return;
  $("greeting").textContent = "Вы вошли как " + (user.name || user.email) + ".";
  $("profileName").textContent = user.name || "";
  $("profileEmail").textContent = user.email || "";
  $("verifiedBadge").classList.toggle("hidden", !user.emailVerified);
  $("unverifiedBadge").classList.toggle("hidden", !!user.emailVerified);
  $("verifyForm").classList.toggle("hidden", !!user.emailVerified);
  $("editName").value = user.name || "";
  $("memberSince").textContent = user.createdAt ? ("Аккаунт создан: " + dateText(user.createdAt)) : "";
  var box = $("avatarBox");
  box.replaceChildren();
  if (user.image) {
    var img = document.createElement("img");
    img.className = "avatar"; img.alt = ""; img.src = user.image;
    img.onerror = function () { box.replaceChildren(initials()); };
    box.append(img);
  } else box.append(initials());
}
function initials() {
  var source = (user && (user.name || user.email)) || "?";
  var node = el("span", source.trim().charAt(0).toUpperCase(), "initials");
  node.setAttribute("aria-hidden", "true");
  return node;
}
var accountsCache = [];
async function loadAccounts() {
  try {
    accountsCache = await api("/api/auth/list-accounts") || [];
  } catch (e) { accountsCache = []; }
  var list = $("accountsList");
  list.replaceChildren();
  var hasCredential = false;
  var hasGoogle = false;
  accountsCache.forEach(function (account) {
    if (account.providerId === "credential") hasCredential = true;
    if (account.providerId === "google") hasGoogle = true;
    var row = el("div", null, "row");
    var grow = el("span", null, "grow");
    var title = account.providerId === "credential" ? "Почта и пароль" : (account.providerId === "google" ? "Google" : account.providerId);
    grow.append(el("span", title), document.createElement("br"));
    var sub = el("span", "Подключён " + dateText(account.createdAt), "value");
    grow.append(sub);
    row.append(grow);
    if (account.providerId !== "credential") {
      var unlink = el("button", "Отключить", "quiet");
      unlink.type = "button";
      unlink.onclick = async function () {
        if (!window.confirm("Отключить этот способ входа?")) return;
        try { await api("/api/auth/unlink-account", { accountId: account.id }); notice("Аккаунт отключён.", true); loadAccounts(); loadSession(); }
        catch (e) { notice(e.message); }
      };
      row.append(unlink);
    }
    list.append(row);
  });
  if (!accountsCache.length) list.append(el("p", "Нет подключённых аккаунтов.", "hint"));
  $("linkGoogle").classList.toggle("hidden", !googleEnabled || hasGoogle);
  $("passwordCard").classList.toggle("hidden", !hasCredential);
  $("deletePassWrap").classList.toggle("hidden", !hasCredential);
  $("noPasswordHint").classList.toggle("hidden", hasCredential);
}
async function loadSessions() {
  var list = $("sessionsList");
  try {
    var sessions = await api("/api/auth/list-sessions") || [];
    list.replaceChildren();
    if (!sessions.length) { list.append(el("p", "Нет активных сессий.", "hint")); return; }
    sessions.forEach(function (session) {
      var row = el("div", null, "row");
      var grow = el("span", null, "grow");
      var agent = session.userAgent || "Неизвестное устройство";
      grow.append(el("span", agent), document.createElement("br"));
      var meta = "Начало: " + dateText(session.createdAt) + (session.ipAddress ? " · IP: " + session.ipAddress : "");
      grow.append(el("span", meta, "value"));
      row.append(grow);
      if (session.token) {
        var revoke = el("button", "Завершить", "quiet");
        revoke.type = "button";
        revoke.onclick = async function () {
          try { await api("/api/auth/revoke-session", { token: session.token }); notice("Сессия завершена.", true); loadSessions(); }
          catch (e) { notice(e.message); }
        };
        row.append(revoke);
      }
      list.append(row);
    });
  } catch (e) {
    list.replaceChildren(el("p", e.message || "Не удалось загрузить сессии.", "hint"));
  }
}
function bind(id, handler) {
  $(id).addEventListener("submit", async function (event) {
    event.preventDefault();
    var form = event.target;
    busy(form, true);
    try { await handler(form); }
    catch (e) { notice(e.message || "Что-то пошло не так."); }
    finally { busy(form, false); }
  });
}
$("tabLogin").onclick = function () { showTab("login"); };
$("tabSignup").onclick = function () { showTab("signup"); };
$("tabOtp").onclick = function () { showTab("otp"); };
$("forgotToggle").onclick = function () { $("resetForm").classList.toggle("hidden"); };
$("googleSignIn").onclick = async function () {
  try { await googleRedirect("/api/auth/sign-in/social"); }
  catch (e) { notice(e.message); }
};
bind("loginForm", async function () {
  await api("/api/auth/sign-in/email", { email: $("loginEmail").value.trim(), password: $("loginPassword").value });
  notice("Вы вошли.", true);
  await loadSession();
});
bind("signupForm", async function () {
  await api("/api/auth/sign-up/email", { name: $("signupName").value.trim(), email: $("signupEmail").value.trim(), password: $("signupPassword").value });
  notice("Аккаунт создан. На почту отправлен код подтверждения — введите его в профиле ниже или войдите по коду из письма.", true);
  await loadSession();
});
$("otpSend").onclick = async function () {
  var email = $("otpEmail").value.trim();
  if (!email) { notice("Укажите почту."); return; }
  try {
    await api("/api/auth/email-otp/send-verification-otp", { email: email, type: "sign-in" });
    $("otpCodeWrap").classList.remove("hidden");
    $("otpNameWrap").classList.remove("hidden");
    $("otpSubmit").classList.remove("hidden");
    $("otpCode").focus();
    notice("Код отправлен на " + email + ".", true);
  } catch (e) { notice(e.message); }
};
bind("otpForm", async function () {
  var body = { email: $("otpEmail").value.trim(), otp: $("otpCode").value.trim() };
  var name = $("otpName").value.trim();
  if (name) body.name = name;
  await api("/api/auth/sign-in/email-otp", body);
  notice("Вы вошли.", true);
  await loadSession();
});
$("resetSend").onclick = async function () {
  var email = $("resetEmail").value.trim();
  if (!email) { notice("Укажите почту."); return; }
  try {
    await api("/api/auth/email-otp/request-password-reset", { email: email });
    $("resetCodeWrap").classList.remove("hidden");
    $("resetPassWrap").classList.remove("hidden");
    $("resetSubmit").classList.remove("hidden");
    notice("Код сброса отправлен на " + email + ".", true);
  } catch (e) { notice(e.message); }
};
bind("resetForm", async function () {
  await api("/api/auth/email-otp/reset-password", { email: $("resetEmail").value.trim(), otp: $("resetCode").value.trim(), password: $("resetPassword").value });
  notice("Пароль изменён. Войдите с новым паролем.", true);
  showTab("login");
  $("loginEmail").value = $("resetEmail").value;
});
bind("tokenResetForm", async function () {
  var params = new URLSearchParams(window.location.search);
  await api("/api/auth/reset-password", { token: params.get("token"), newPassword: $("tokenNewPassword").value });
  window.history.replaceState({}, "", "/cabinet");
  $("tokenReset").classList.add("hidden");
  notice("Пароль изменён. Войдите с новым паролем.", true);
});
$("verifyResend").onclick = async function () {
  if (!user) return;
  try {
    await api("/api/auth/email-otp/send-verification-otp", { email: user.email, type: "email-verification" });
    notice("Код подтверждения отправлен на " + user.email + ".", true);
  } catch (e) { notice(e.message); }
};
bind("verifyForm", async function () {
  await api("/api/auth/email-otp/verify-email", { email: user.email, otp: $("verifyCode").value.trim() });
  notice("Почта подтверждена.", true);
  await loadSession();
});
bind("nameForm", async function () {
  await api("/api/auth/update-user", { name: $("editName").value.trim() });
  notice("Имя сохранено.", true);
  await loadSession();
});
$("changeEmailSend").onclick = async function () {
  var email = $("newEmail").value.trim();
  if (!email) { notice("Укажите новую почту."); return; }
  try {
    await api("/api/auth/email-otp/request-email-change", { newEmail: email });
    $("changeEmailCodeWrap").classList.remove("hidden");
    $("changeEmailSubmit").classList.remove("hidden");
    notice("Код отправлен на " + email + ".", true);
  } catch (e) { notice(e.message); }
};
bind("changeEmailForm", async function () {
  await api("/api/auth/email-otp/change-email", { newEmail: $("newEmail").value.trim(), otp: $("changeEmailCode").value.trim() });
  notice("Почта изменена.", true);
  await loadSession();
});
$("linkGoogle").onclick = async function () {
  try { await googleRedirect("/api/auth/link-social"); }
  catch (e) { notice(e.message); }
};
bind("passwordForm", async function () {
  if ($("newPassword").value !== $("repeatPassword").value) throw new Error("Новые пароли не совпадают.");
  var body = { newPassword: $("newPassword").value, revokeOtherSessions: true };
  var current = $("currentPassword").value;
  accountsCache.forEach(function (a) { if (a.providerId === "credential") body.currentPassword = current; });
  await api("/api/auth/change-password", body);
  notice("Пароль изменён, другие сессии завершены.", true);
  $("passwordForm").reset();
  loadSessions();
});
$("revokeOthers").onclick = async function () {
  try { await api("/api/auth/revoke-other-sessions", {}); notice("Другие сессии завершены.", true); loadSessions(); }
  catch (e) { notice(e.message); }
};
$("signOut").onclick = async function () {
  try { await api("/api/auth/sign-out", {}); } catch (e) { /* cookie may already be gone */ }
  user = null;
  render();
  notice("Вы вышли из аккаунта.", true);
};
bind("deleteForm", async function () {
  if (!window.confirm("Запросить удаление аккаунта? На почту придёт письмо подтверждения.")) return;
  var body = { callbackURL: "/cabinet" };
  if (!$("deletePassWrap").classList.contains("hidden")) body.password = $("deletePassword").value;
  var data = await api("/api/auth/delete-user", body);
  notice(data && data.message === "User deleted" ? "Аккаунт удалён." : "Письмо подтверждения отправлено. Удаление завершится после перехода по ссылке из письма.", true);
  if (data && data.message === "User deleted") { user = null; render(); }
});
async function init() {
  var params = new URLSearchParams(window.location.search);
  if (params.get("error")) notice("Не удалось завершить вход (" + params.get("error") + "). Попробуйте ещё раз.");
  if (params.get("token")) {
    $("tokenReset").classList.remove("hidden");
    $("signedOut").classList.add("hidden");
  }
  await loadConfig();
  await loadSession();
}
init();
</script>
</body>
</html>
`;

export function cabinetPage(): string {
  return PAGE;
}

export interface CabinetConfig {
  google: boolean;
  signupOpen: boolean;
  emailPassword: boolean;
  emailOtp: boolean;
}

export function cabinetConfig(env: {
  GOOGLE_CLIENT_ID?: string;
  GOOGLE_CLIENT_SECRET?: string;
  ALLOW_SIGNUP?: string;
}): CabinetConfig {
  return {
    google: Boolean(env.GOOGLE_CLIENT_ID && env.GOOGLE_CLIENT_SECRET),
    signupOpen: env.ALLOW_SIGNUP === "true",
    emailPassword: true,
    emailOtp: true,
  };
}
