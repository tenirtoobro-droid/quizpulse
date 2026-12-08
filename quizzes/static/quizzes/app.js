/* QuizPulse shared UI helpers: avatars, theme switcher, mobile navigation. */
(function () {
  "use strict";

  var THEMES = ["classic", "cyberpunk", "medieval", "nomad"];
  var MODES = ["light", "dark"];
  var root = document.documentElement;

  function store(key, value) {
    try { window.localStorage.setItem(key, value); } catch (e) { /* private mode */ }
  }

  function applyTheme(theme, mode) {
    if (THEMES.indexOf(theme) === -1) theme = "classic";
    if (MODES.indexOf(mode) === -1) mode = "light";
    root.setAttribute("data-theme", theme);
    root.setAttribute("data-mode", mode);
    store("qp-theme", theme);
    store("qp-mode", mode);
    syncControls();
  }

  function syncControls() {
    var theme = root.getAttribute("data-theme") || "classic";
    var mode = root.getAttribute("data-mode") || "light";
    var select = document.getElementById("qp-theme-select");
    if (select) select.value = theme;
    var toggle = document.getElementById("qp-mode-toggle");
    if (toggle) {
      var dark = mode === "dark";
      toggle.setAttribute("aria-pressed", String(dark));
      toggle.setAttribute("aria-label", dark ? "Включить светлую тему" : "Включить тёмную тему");
      toggle.title = dark ? "Светлая тема" : "Тёмная тема";
      toggle.textContent = dark ? "☀️" : "🌙";
    }
  }

  /** Circular avatar badge: {avatar, avatar_glyph, avatar_label}. */
  function avatar(player, size) {
    var el = document.createElement("span");
    var key = String((player && player.avatar) || "rider").replace(/[^a-z0-9_-]/gi, "");
    el.className = "qp-avatar qp-avatar--" + key + (size ? " qp-avatar--" + size : "");
    el.setAttribute("role", "img");
    var label = (player && player.avatar_label) || "";
    el.setAttribute("aria-label", label);
    el.title = label;
    el.textContent = (player && player.avatar_glyph) || "";
    return el;
  }

  /** Text that only shows for one theme family (qp-only-nomad / qp-not-nomad). */
  function roleSpan(text, className) {
    var el = document.createElement("span");
    el.className = className;
    el.textContent = text;
    return el;
  }

  window.QP = { avatar: avatar, roleSpan: roleSpan, applyTheme: applyTheme };

  document.addEventListener("DOMContentLoaded", function () {
    syncControls();

    var select = document.getElementById("qp-theme-select");
    if (select) {
      select.addEventListener("change", function () {
        applyTheme(select.value, root.getAttribute("data-mode"));
      });
    }
    var toggle = document.getElementById("qp-mode-toggle");
    if (toggle) {
      toggle.addEventListener("click", function () {
        applyTheme(root.getAttribute("data-theme"), root.getAttribute("data-mode") === "dark" ? "light" : "dark");
      });
    }

    var navToggle = document.getElementById("qp-nav-toggle");
    var navLinks = document.getElementById("qp-nav-links");
    if (navToggle && navLinks) {
      navToggle.addEventListener("click", function () {
        var open = navLinks.classList.toggle("is-open");
        navToggle.setAttribute("aria-expanded", String(open));
      });
      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && navLinks.classList.contains("is-open")) {
          navLinks.classList.remove("is-open");
          navToggle.setAttribute("aria-expanded", "false");
          navToggle.focus();
        }
      });
    }
  });
})();
