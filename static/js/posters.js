// #/posters: a grid of the posters on the shows that have one, each linking to its show. The server decides which
// posters a person may see (editors all, the public attended shows only with PUBLIC_POSTERS=1); this file only draws
// what it is given. A card uses the poster's small version when it has one, else the original; editors get "Make small
// versions" for the ones without (post-v1 #56). No DOM at import, so Node can test the renderers
// (tests/posters.test.mjs).
import { get, send } from "./api.js";
import { esc, fmtDate, placeLabel } from "./core.js";
import { makeSmall } from "./smallimage.js";

// A small version's size is known, so the card keeps its place while the picture loads.
const renderSize = small => (small ? `width="${esc(small.width)}" height="${esc(small.height)}" ` : "");

// One card: the poster, the act billing, then the date and the venue. Its link is the show's page.
const renderPosterCard = ({ show, poster }) => `<li class="poster-card">
  <a href="#/show/${esc(show.id)}">
    <img src="${esc(poster.small?.url ?? poster.url)}" alt="${esc(show.billing)} poster" ${renderSize(poster.small)}loading="lazy">
    <span class="poster-billing">${esc(show.billing)}</span>
    <span class="poster-meta">${fmtDate(show.date, show.precision)} · ${esc(show.venue.label)} · ${esc(placeLabel(show.venue))}</span>
  </a>
</li>`;

const renderPosterCards = items => items.map(renderPosterCard).join("");

const withoutSmall = items => items.filter(({ poster }) => !poster.small);

const renderMaker = (count, message) => `<div class="poster-tools">
  <button class="btn" type="button" data-act="make-small">Make small versions (${esc(count)})</button>
  <p class="muted" role="status">${esc(message)}</p>
</div>`;
const renderTools = (count, editor, message) => (editor && count ? renderMaker(count, message) : "");

// [{show, poster}] -> the page. Nothing to show gives a short line rather than an empty grid. `message` is what the
// last "Make small versions" left to say.
export function renderPosters(items, editor = false, message = "") {
  if (!items.length) return `<h1>Posters</h1>\n<p class="muted">No posters to show yet.</p>`;
  return `<h1>Posters</h1>\n${renderTools(withoutSmall(items).length, editor, message)}<ul class="poster-grid">${renderPosterCards(items)}</ul>`;
}

// Read each original, shrink it here and send the small version back, one at a time. Returns how many couldn't be done.
async function makeSmallVersions(items, progress) {
  let failed = 0;
  for (const [n, { poster }] of items.entries()) {
    progress(`Making ${n + 1} of ${items.length}…`);
    try {
      const res = await fetch(poster.url, { credentials: "same-origin" });
      const small = res.ok ? await makeSmall(await res.blob()) : null;
      if (!small) throw new Error("no small version");
      const body = new FormData();
      body.set("small", small, "small.jpg");
      body.set("of", poster.url.slice(poster.url.lastIndexOf("/") + 1));
      await send("PUT", `/admin/api/images/${poster.id}/small`, body);
    } catch {
      failed += 1;
    }
  }
  return failed;
}

// Pages under /admin read the editor's list; the rest read the public one.
export async function showPosters(ctx) {
  const base = location.pathname.startsWith("/admin") ? "/admin/api" : "/api";
  let items = await get(`${base}/posters`);
  if (!ctx.alive()) return;
  const paint = message => {
    ctx.view.innerHTML = renderPosters(items, ctx.session.editor, message);
  };
  paint("");
  ctx.view.addEventListener("click", async e => {
    const button = e.target.closest("[data-act=make-small]");
    if (!button) return;
    button.disabled = true;
    const status = ctx.view.querySelector(".poster-tools [role=status]");
    const failed = await makeSmallVersions(withoutSmall(items), text => {
      status.textContent = text;
    });
    try {
      items = await get(`${base}/posters`);
    } catch (err) {
      status.textContent = err.error;
      button.disabled = false;
      return;
    }
    if (ctx.alive()) paint(failed ? `Couldn't make ${failed}. The original is still shown.` : "");
  });
}
