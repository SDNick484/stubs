import assert from "node:assert/strict";
import { test } from "node:test";

import { renderPosters } from "../static/js/posters.js";

const item = (over = {}) => ({
  show: {
    id: 7, date: "2021-08-01", precision: "day", billing: "Marigold Static",
    venue: { id: 2, label: "Granite Hall", city: "Oakland", region: "CA", country: "US" },
  },
  poster: { id: 9, url: "/images/7-poster-abc123.jpg", caption: null },
  ...over,
});

test("renderPosters with nothing says so", () => {
  const html = renderPosters([]);
  assert.match(html, /No posters to show yet\./);
  assert.doesNotMatch(html, /poster-grid/);
});

test("each card links to its show and shows the poster", () => {
  const html = renderPosters([item()]);
  assert.match(html, /href="#\/show\/7"/);
  assert.match(html, /src="\/images\/7-poster-abc123\.jpg"/);
  assert.match(html, /poster-billing">Marigold Static</);
  assert.match(html, /Granite Hall · Oakland, CA/);
});

test("billing and venue are escaped", () => {
  const html = renderPosters([item({ show: { ...item().show, billing: "<img src=x onerror=1>" } })]);
  assert.doesNotMatch(html, /<img src=x/);
  assert.match(html, /&lt;img src=x onerror=1&gt;/);
});

test("cards keep the server's order", () => {
  const html = renderPosters([item(), item({ show: { ...item().show, id: 3, billing: "Ninefold" } })]);
  assert.ok(html.indexOf("Marigold Static") < html.indexOf("Ninefold"));
});
