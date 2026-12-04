"use strict";

// Update the tabs after HTMX has saved the previous page in its history cache.
document.addEventListener("htmx:afterSwap", function (event) {
  if (!event.detail || event.detail.target.id !== "fixture-detail") return;
  const url = event.detail.xhr.getResponseHeader("HX-Push-Url");
  if (!url) return;
  const fixtureId = new URL(url, window.location.origin).searchParams.get("fixture_id");
  document.querySelectorAll("#season-panel [data-fixture-tab]").forEach(function (tab) {
    const request = new URL(tab.getAttribute("hx-get"), window.location.origin);
    const active = request.searchParams.get("fixture_id") === fixtureId;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-pressed", String(active));
  });
});

// The select lives outside the swapped panel and must follow restored history.
document.addEventListener("htmx:historyRestore", function () {
  const season = new URLSearchParams(window.location.search).get("season_id");
  const selector = document.getElementById("season-select");
  if (selector && season) selector.value = season;
});
