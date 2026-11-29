// #/posters: a grid of the posters on the shows that have one, each linking to its show. The server decides which
// posters a person may see (editors all, the public attended shows only with PUBLIC_POSTERS=1); this file only draws
// what it is given. No DOM at import, so Node can test the renderers (tests/posters.test.mjs).
import { get } from "./api.js";
import { esc, fmtDate, placeLabel } from "./core.js";

// One card: the poster, the act billing, then the date and the venue. Its link is the show's page.
const renderPosterCard = ({ show, poster }) => `<li class="poster-card">
  <a href="#/show/${esc(show.id)}">
    <img src="${esc(poster.url)}" alt="${esc(show.billing)} poster" loading="lazy">
    <span class="poster-billing">${esc(show.billing)}</span>
    <span class="poster-meta">${fmtDate(show.date, show.precision)} · ${esc(show.venue.label)} · ${esc(placeLabel(show.venue))}</span>
  </a>
</li>`;

const renderPosterCards = items => items.map(renderPosterCard).join("");

// [{show, poster}] -> the page. Nothing to show gives a short line rather than an empty grid.
export function renderPosters(items) {
  if (!items.length) return `<h1>Posters</h1>\n<p class="muted">No posters to show yet.</p>`;
  return `<h1>Posters</h1>\n<ul class="poster-grid">${renderPosterCards(items)}</ul>`;
}

// Pages under /admin read the editor's list; the rest read the public one.
export async function showPosters(ctx) {
  const base = location.pathname.startsWith("/admin") ? "/admin/api" : "/api";
  const items = await get(`${base}/posters`);
  if (!ctx.alive()) return;
  ctx.view.innerHTML = renderPosters(items);
}
