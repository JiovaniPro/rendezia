/*!
 * RendezIA — widget de chat de prise de rendez-vous.
 *
 * Intégration :
 *   <script src="rendezia-widget.js" data-api="https://api.exemple.fr"></script>
 *
 * Attributs facultatifs : data-api (adresse de l'API), data-business (nom affiché),
 * data-greeting (premier message), data-timeout (secondes avant abandon).
 *
 * Couleurs : surcharger les variables CSS depuis la page hôte, par exemple
 *   #rendezia-widget { --rz-primary: #7c2d12; }
 */
(function () {
  "use strict";
  if (document.getElementById("rendezia-widget")) return;

  var data = (document.currentScript || {}).dataset || {};
  var API = (data.api || "http://localhost:8000").replace(/\/+$/, "");
  var BUSINESS = data.business || "Salon Lumière";
  var GREETING = data.greeting ||
    "Bonjour ! Je suis RendezIA, l'assistant du " + BUSINESS + ". Quand souhaitez-vous venir ?";
  var TIMEOUT_MS = (Number(data.timeout) || 60) * 1000;
  var ERROR_TEXT = "Désolé, un souci technique est survenu, réessayez dans un instant.";
  var STORE = "rendezia:" + API;
  var MAX_AGE_MS = 24 * 3600 * 1000; // ensuite, la conversation locale est effacée

  var CSS = [
    ":host{--rz-primary:#1f4e5f;--rz-on-primary:#fff;--rz-bg:#fff;--rz-surface:#f1f3f4;",
    "--rz-text:#1c2427;--rz-muted:#5b686e;--rz-border:#d8dee1;--rz-error:#8a1c1c;",
    "position:fixed;right:20px;bottom:20px;z-index:2147483000}",
    "*{box-sizing:border-box;margin:0;padding:0;font:15px/1.45 system-ui,-apple-system,'Segoe UI',sans-serif}",
    "button{cursor:pointer;border:0;background:none;color:inherit}",
    "button:focus-visible,input:focus-visible{outline:2px solid var(--rz-primary);outline-offset:2px}",
    "header button:focus-visible{outline-color:var(--rz-on-primary)}",
    "button:disabled{opacity:.5;cursor:default}",
    "[hidden]{display:none!important}",
    ".bubble{width:60px;height:60px;border-radius:50%;background:var(--rz-primary);",
    "color:var(--rz-on-primary);display:flex;align-items:center;justify-content:center;",
    "box-shadow:0 6px 20px rgba(0,0,0,.25)}",
    ".panel{display:flex;flex-direction:column;width:370px;height:min(560px,calc(100vh - 40px));",
    "background:var(--rz-bg);color:var(--rz-text);border:1px solid var(--rz-border);",
    "border-radius:14px;overflow:hidden;box-shadow:0 12px 40px rgba(0,0,0,.22)}",
    "header{display:flex;align-items:center;gap:8px;padding:12px 14px;",
    "background:var(--rz-primary);color:var(--rz-on-primary)}",
    "header div{flex:1}",
    "h2{font-weight:700;font-size:16px}",
    "header p{font-size:12px;opacity:.85}",
    "header button{padding:6px 8px;border-radius:6px;font-size:13px}",
    ".log{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:8px}",
    ".msg{max-width:85%;padding:9px 12px;border-radius:12px;white-space:pre-wrap;overflow-wrap:anywhere}",
    ".bot{align-self:flex-start;background:var(--rz-surface);border-bottom-left-radius:4px}",
    ".user{align-self:flex-end;background:var(--rz-primary);color:var(--rz-on-primary);",
    "border-bottom-right-radius:4px}",
    ".error{align-self:flex-start;color:var(--rz-error);border:1px solid var(--rz-error)}",
    ".typing{align-self:flex-start;color:var(--rz-muted);font-size:13px;font-style:italic;",
    "animation:pulse 1.2s ease-in-out infinite}",
    "@keyframes pulse{50%{opacity:.4}}",
    "@media (prefers-reduced-motion:reduce){.typing{animation:none}}",
    "form{display:flex;gap:8px;padding:10px;border-top:1px solid var(--rz-border)}",
    "input{flex:1;min-width:0;padding:10px 12px;border:1px solid var(--rz-border);",
    "border-radius:9px;background:var(--rz-bg);color:var(--rz-text);font-size:16px}",
    ".send{padding:0 16px;border-radius:9px;background:var(--rz-primary);",
    "color:var(--rz-on-primary);font-weight:600}",
    "@media (max-width:480px){:host{right:10px;bottom:10px}",
    ".panel{width:calc(100vw - 20px);height:calc(100dvh - 20px)}}"
  ].join("");

  // Aucun texte variable dans ce gabarit : les messages passent par textContent.
  var HTML =
    '<button class="bubble" type="button" aria-label="Ouvrir le chat RendezIA" aria-expanded="false">' +
    '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linejoin="round" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg>' +
    "</button>" +
    '<section class="panel" role="dialog" aria-label="RendezIA" hidden>' +
    '<header><div><h2>RendezIA</h2><p class="business"></p></div>' +
    '<button class="reset" type="button">Recommencer</button>' +
    '<button class="close" type="button" aria-label="Fermer le chat">✕</button></header>' +
    '<div class="log" role="log" aria-live="polite"></div>' +
    '<form><input type="text" maxlength="2000" autocomplete="off" aria-label="Votre message" ' +
    'placeholder="Écrivez votre message…"><button class="send" type="submit">Envoyer</button></form>' +
    "</section>";

  function newId() {
    // randomUUID n'existe qu'en HTTPS ou sur localhost.
    if (window.crypto.randomUUID) return window.crypto.randomUUID();
    return Array.from(window.crypto.getRandomValues(new Uint8Array(16)), function (b) {
      return b.toString(16).padStart(2, "0");
    }).join("");
  }

  function load() {
    try {
      var saved = JSON.parse(localStorage.getItem(STORE));
      if (saved && saved.id && Date.now() - saved.at < MAX_AGE_MS) return saved;
    } catch (e) { /* stockage indisponible ou illisible : nouvelle conversation */ }
    return { id: newId(), messages: [], at: Date.now() };
  }

  function mount() {
    var host = document.createElement("div");
    host.id = "rendezia-widget";
    var root = host.attachShadow({ mode: "open" });
    root.innerHTML = "<style>" + CSS + "</style>" + HTML;
    document.body.appendChild(host);

    function $(selector) { return root.querySelector(selector); }
    var bubble = $(".bubble"), panel = $(".panel"), log = $(".log");
    var form = $("form"), input = $("input"), send = $(".send");
    var state = load();
    var busy = false;
    $(".business").textContent = BUSINESS;

    function save() {
      state.at = Date.now();
      state.messages = state.messages.slice(-50);
      try { localStorage.setItem(STORE, JSON.stringify(state)); } catch (e) { /* mode privé */ }
    }

    function show(kind, text) {
      var line = document.createElement("div");
      line.className = kind === "typing" ? "typing" : "msg " + kind;
      line.textContent = text;
      log.appendChild(line);
      log.scrollTop = log.scrollHeight;
      return line;
    }

    function add(kind, text) {
      show(kind, text);
      state.messages.push([kind, text]);
      save();
    }

    function render() {
      log.textContent = "";
      show("bot", GREETING);
      state.messages.forEach(function (m) { show(m[0], m[1]); });
    }

    function toggle(open) {
      panel.hidden = !open;
      bubble.hidden = open;
      bubble.setAttribute("aria-expanded", String(open));
      if (open) {
        log.scrollTop = log.scrollHeight;
        input.focus();
      } else {
        bubble.focus();
      }
    }

    function setBusy(value) {
      busy = value;
      send.disabled = value;
      $(".reset").disabled = value;
    }

    function ask(text) {
      setBusy(true);
      add("user", text);
      var typing = show("typing", "RendezIA est en train d'écrire…");
      var abort = new AbortController();
      var timer = setTimeout(function () { abort.abort(); }, TIMEOUT_MS);

      fetch(API + "/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: state.id, message: text }),
        signal: abort.signal
      })
        .then(function (response) {
          if (!response.ok) throw new Error("HTTP " + response.status);
          return response.json();
        })
        .then(function (body) {
          if (!body || typeof body.reply !== "string") throw new Error("réponse illisible");
          typing.remove();
          add("bot", body.reply);
        })
        .catch(function (error) {
          console.warn("RendezIA :", error);
          typing.remove();
          add("error", ERROR_TEXT);
        })
        .finally(function () {
          clearTimeout(timer);
          setBusy(false);
        });
    }

    bubble.addEventListener("click", function () { toggle(true); });
    $(".close").addEventListener("click", function () { toggle(false); });
    $(".reset").addEventListener("click", function () {
      state = { id: newId(), messages: [], at: Date.now() };
      save();
      render();
      input.focus();
    });
    panel.addEventListener("keydown", function (e) {
      if (e.key === "Escape") toggle(false);
    });
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var text = input.value.trim();
      if (!text || busy) return;
      input.value = "";
      ask(text);
    });

    save();
    render();

    // Pour les boutons « Réserver » de la page hôte. Le message est prérempli, pas envoyé.
    window.RendezIA = {
      open: function (text) {
        toggle(true);
        if (text) input.value = text;
      }
    };
  }

  if (document.body) mount();
  else document.addEventListener("DOMContentLoaded", mount);
})();
