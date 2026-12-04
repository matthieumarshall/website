"use strict";

/**
 * fixture-map.js — Leaflet map island for fixture location.
 *
 * Sentinel element: <div class="fixture-map" data-lat="..." data-lon="...">
 * immediately preceding this <script> tag. The element must have an explicit
 * height set via CSS or inline style.
 *
 * The sentinel has no id: htmx reconciles attributes on elements with matching
 * ids during a swap, which can strip Leaflet's containment class after map
 * initialisation. Even a per-fixture id matches when the same tab is clicked
 * again. document.currentScript locates the sentinel without an id.
 */
(function () {
  var script = document.currentScript;
  var sentinel = script && script.previousElementSibling;
  if (!sentinel || !sentinel.classList.contains("fixture-map")) return;

  // Leaflet must already be loaded (see fixtures.html: leaflet.min.js is
  // loaded in <head> so it always runs before this island).
  if (typeof L === "undefined") return;

  var lat = parseFloat(sentinel.dataset.lat);
  var lon = parseFloat(sentinel.dataset.lon);
  if (isNaN(lat) || isNaN(lon)) return;

  // All fixtures are in South England — constrain the map so Leaflet never
  // fetches tiles outside this region and prevent zooming out to world level.
  var southEngland = L.latLngBounds([50.5, -2.8], [52.2, 0.3]);

  // Bad/placeholder coordinates (e.g. unconfirmed venue data) fall outside
  // this box and, combined with maxBounds below, make Leaflet render a
  // nonsensical zoomed-out view. Treat them as "no location yet" instead.
  if (!southEngland.contains([lat, lon])) {
    var heading = sentinel.previousElementSibling;
    if (heading && heading.tagName === "H3") heading.remove();
    sentinel.remove();
    return;
  }

  // Point Leaflet's default icon loader at our self-hosted images.
  L.Icon.Default.imagePath = "/static/images/";

  // HTMX history snapshots contain Leaflet's rendered DOM, but not its live
  // JavaScript instance. Remove that stale markup before building the map.
  sentinel.replaceChildren();

  var map = L.map(sentinel, {
    scrollWheelZoom: false,
    maxBounds: southEngland.pad(0.25),
    minZoom: 8,
  }).setView([lat, lon], 14);

  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);

  L.marker([lat, lon]).addTo(map);
})();
