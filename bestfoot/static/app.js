const $ = (s, r = document) => r.querySelector(s);
const h = (tag, props = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k in el && !k.startsWith("aria") && k !== "list") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat().filter(k => k !== null && k !== undefined && k !== false));
  return el;
};

let S = null;            // server state
let lib = null;          // { photos, roles }
let byId = new Map();
let folk = null, me = new Set();
let models = [];
let sweep = null;        // ids crossed out while choosing photos to hide, or null when not choosing
let showHidden = false, finding = null;
let step = "gallery", shown = 0, roots = null, drafts = [], lastPicked = null, more = {}, wasBusy = false;

async function api(path, body) {
  const r = await fetch("/api/" + path, body === undefined ? {} :
    { method: "POST", headers: { "Content-Type": "application/json", "X-Bestfoot": "1" }, body: JSON.stringify(body) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Something went wrong. Check the terminal where Bestfoot runs.");
  return d;
}
const attempt = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message); } };
let toastT;
function toast(t, label, act) { const el = $("#toast"); el.replaceChildren(t, label ? h("button", { type: "button", onclick: () => { el.classList.remove("show"); act(); } }, label) : ""); el.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(() => el.classList.remove("show"), 6000); }
const img = (size, id) => `/img/${size}/${id}?v=${S.epoch}`;
const n = x => x.toLocaleString("en");
const P = () => S.profile;
let saveT;
function save() { clearTimeout(saveT); saveT = setTimeout(attempt(async () => { saveT = null; await api("profile", P()); }), 250); }
/* Send any waiting edit now, before asking the server to act on the profile. */
async function flush() { clearTimeout(saveT); saveT = null; await api("profile", P()); }

/* Steps */
const STEPS = [["gallery", "Gallery"], ["you", "You"], ["photos", "Photos"], ["rating", "Rating"], ["words", "Words"], ["files", "Files"]];
const PROBLEMS = { "sunglasses": ["shows you in sunglasses", "show you in sunglasses"], "mirror selfie": ["is a mirror selfie", "are mirror selfies"],
  "a child may be in the photo": ["may have a child in it", "may have a child in them"], "messy background": ["has a messy background", "have a messy background"] };
const can = { gallery: () => true, you: () => S.with_faces > 0 && !scanning(), photos: () => S.me.length > 0 && !scanning(), words: () => true, files: () => P().photos.length > 0, rating: () => P().photos.length > 0 && !scanning() };
const scanning = () => S.job.busy && S.job.kind === "scan";
function go(s) { step = s; sweep = null; render(); $("#main").focus({ preventScroll: true }); scrollTo(0, 0); }

async function render() {
  $("#steps").replaceChildren(...STEPS.map(([k, t], i) => h("li", {}, h("button", {
    type: "button", disabled: !can[k](), "aria-current": step === k ? "step" : null, onclick: () => go(k) }, `${i + 1}. ${t}`))));
  await ({ gallery, you, photos, rating, words, files })[step]();
  $("#export").disabled = !P().photos.length;
  phone();
}

/* 1. Gallery */
function gallery() {
  roots ??= [...S.roots];
  const j = S.job, busy = scanning();
  const list = h("ul", { class: "folders" }, roots.map((r, i) => h("li", {},
    h("input", { type: "text", value: r, "aria-label": `Folder ${i + 1}`, disabled: busy, oninput: e => roots[i] = e.target.value }),
    h("button", { class: "btn", type: "button", disabled: busy || roots.length < 2, onclick: () => { roots.splice(i, 1); gallery(); } }, "Remove"))));
  $("#main").replaceChildren(h("section", {},
    h("h1", {}, S.photos ? "Your gallery" : "Where are your photos?"),
    h("p", { class: "lede" }, "Bestfoot reads these folders and everything inside them. It never changes, moves or uploads a photo. Copies of the same file are only looked at once."),
    list,
    h("div", { class: "row" },
      !busy && h("button", { class: "btn primary", type: "button", disabled: S.job.busy, onclick: attempt(async () => { await api("scan", { roots }); await refresh(); wasBusy = true; render(); }) },
        S.files ? "Look for new photos" : "Look through my photos"),
      busy && h("button", { class: "btn", type: "button", onclick: attempt(async () => { await api("stop", {}); toast("Stopping. What is done so far is kept."); }) }, "Stop for now"),
      !busy && h("button", { class: "btn", type: "button", onclick: () => { roots.push(""); gallery(); $("#main .folders li:last-child input").focus(); } }, "Add folder")),
    h("div", { id: "progress", class: "progress" }),
    !busy && S.photos ? h("div", { class: "facts" },
      h("p", {}, `${n(S.photos)} different photos, ${n(S.with_faces)} of them with people.`),
      h("p", { class: "note" }, `${n(S.files - S.skipped - S.photos)} extra copies and ${n(S.skipped)} small or unreadable files were left out.`),
      h("p", { style: { marginTop: "16px" } }, h("button", { class: "btn primary", type: "button", onclick: () => go("you") }, S.me.length ? "Change which face is you" : "Find yourself")),
      h("p", { style: { marginTop: "28px" } }, h("button", { class: "link", type: "button", onclick: forget }, "Delete everything Bestfoot has learned"))) : null));
  progress();
}
function progress() {
  const box = $("#progress"), j = S.job; if (!box) return;
  if (j.kind !== "scan" || j.finished) return box.replaceChildren();
  if (j.error) return box.replaceChildren(h("p", { class: "warn" }, j.error));
  if (j.stopped) return box.replaceChildren(h("p", {}, "Stopped. Start again to continue where it left off."));
  const rate = j.done / Math.max(1, Date.now() / 1000 - j.started), left = rate > 0 ? (j.total - j.done) / rate : 0;
  box.replaceChildren(h("p", {}, j.stage || "Starting"), ...(j.total ? [
    h("p", { class: "count" }, `${n(j.done)} of ${n(j.total)}`),
    h("div", { class: "bar", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": j.total, "aria-valuenow": j.done }, h("i", { style: { width: 100 * j.done / j.total + "%" } })),
    h("p", { class: "note" }, j.done > 60 ? `About ${left < 90 ? "a minute" : Math.round(left / 60) + " minutes"} left. You can use the computer for other things.` : "Working out how long this will take.")] : []));
}
async function forget() {
  if (!confirm("Delete all previews, face data, picks, stars and your bio from Bestfoot? Your original photos and saved profiles stay where they are.")) return;
  await attempt(async () => { await api("forget", {}); lib = folk = roots = sweep = finding = null; showHidden = false; me = new Set(); shown = 0; drafts = []; await refresh(); go("gallery"); toast("Everything was deleted."); })();
}

/* 2. You */
async function you() {
  if (!folk) { me = new Set(S.me); folk = (await api("people")).people; }
  const maybe = folk.some(p => p.maybe);
  $("#main").replaceChildren(h("section", {},
    h("h1", {}, "Which of these is you?"),
    h("p", { class: "lede" }, me.size ? (maybe ? "Good. Groups that look most like you are now first. Circle any others that are you, for example with a beard, glasses or from another year." : "Circle any other groups that are also you.")
      : "Circle every group that shows your face. Bestfoot only considers photos you are in."),
    folk.length ? h("div", { class: "sheet" }, folk.map(p => h("button", {
      class: "person", type: "button", "aria-pressed": String(me.has(p.id)), "aria-label": `Person in ${p.photos} photos`, onclick: () => toggleMe(p.id) },
      h("div", { class: "four" }, p.faces.map(f => h("img", { src: `/img/face/${f}/crop?v=${S.epoch}`, alt: "", loading: "lazy" }))),
      h("p", {}, h("span", {}, `${n(p.photos)} photos`), h("span", {}, p.from ? (p.from === p.to ? p.from : `${p.from} to ${p.to}`) : "")),
      me.has(p.id) && pencil(p.id, lastPicked === "p" + p.id))))
      : h("p", { class: "lede" }, "No faces found yet. Add more folders in the Gallery step."),
    h("div", { class: "sticky row" }, h("button", { class: "btn primary", type: "button", disabled: !me.size, onclick: attempt(async () => { await refresh(); lib = null; go("photos"); }) }, "Show my best photos"))));
  lastPicked = null;
}
const toggleMe = attempt(async id => {
  me.has(id) ? me.delete(id) : me.add(id);
  lastPicked = me.has(id) ? "p" + id : null;
  const r = await api("me", { ids: [...me] });
  folk = r.people; S.me = [...me]; lib = null;
  render();
});

const SCRIBBLES = ["M14 52C8 18 40 5 62 7S97 28 93 56 66 96 42 94 6 74 12 40 46 3 70 10", "M20 30C30 6 74 2 88 24S94 84 64 93 10 88 7 58 24 12 52 6",
  "M50 5C80 3 97 24 95 50S74 97 46 95 4 72 6 46 28 6 58 8 90 20 93 34"];
function pencil(seed, draw, shape) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 100 100"); s.setAttribute("preserveAspectRatio", "none"); s.setAttribute("class", "pencil" + (draw ? " draw" : "")); s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", shape || SCRIBBLES[seed % SCRIBBLES.length]); s.append(p); return s;
}

/* Favourites */
const starCount = () => lib ? lib.photos.filter(p => p.star).length : 0;
function starButton(p) {
  const b = h("button", { class: "star", type: "button", "data-star": p.id, "aria-pressed": String(!!p.star), "aria-label": p.star ? "Remove from favourites" : "Add to favourites", title: p.star ? "Remove from favourites" : "Add to favourites",
    onclick: e => { e.stopPropagation(); toggleStar(p.id, e.currentTarget); } });
  b.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.6l2.9 6 6.5.9-4.7 4.6 1.1 6.6-5.8-3.1-5.8 3.1 1.1-6.6L2.6 9.5l6.5-.9z"/></svg>';
  return b;
}
const toggleStar = attempt(async (id, el) => {
  const p = byId.get(id), first = !p.star && !starCount();
  /* The favourites row above grows or shrinks, so keep the clicked photo where it was on screen. */
  const place = el?.closest("[data-role], .set")?.dataset.role, find = () => place ? $(`[data-role="${place}"] [data-star="${id}"]`) : $(`.set [data-star="${id}"]`);
  const top = el?.getBoundingClientRect().top;
  p.star = (await api("star", { id, on: !p.star })).star;
  if (step !== "photos") return;
  await photos();
  const now = el && find();
  if (now) { scrollBy(0, now.getBoundingClientRect().top - top); now.focus({ preventScroll: true }); }
  if (first) toast("Starred. Favourites have their own row above the others.");
});
function favourites() {
  const a = lib.photos.filter(p => p.star).sort((x, y) => y.star - x.star); if (!a.length) return null;
  return h("div", { class: "roll", id: "favourites" }, h("h3", {}, "Favourites", h("span", {}, n(a.length))), h("div", { class: "film", "data-role": "stars", tabIndex: -1 }, a.map(frame)));
}

/* 3. Photos */
async function load() {
  const d = await api("photos");
  lib = d; S.profile = d.profile; byId = new Map(d.photos.map(p => [p.id, p])); shown = Math.min(shown, Math.max(0, P().photos.length - 1));
}
async function photos() {
  if (!lib) { $("#main").replaceChildren(h("p", { class: "lede" }, "Sorting your photos.")); await load(); }
  if (!models.length) models = (await api("models")).models;
  if (step !== "photos") return;
  const scrolls = [...document.querySelectorAll(".film")].map(f => [f.dataset.role, f.scrollLeft]);
  if (!lib.photos.length) return $("#main").replaceChildren(h("section", {}, h("h1", {}, "No usable photos of you yet"),
    h("p", { class: "lede" }, "Circle more groups of your face in the You step, or add more folders in the Gallery step.")), hiddenPhotos());
  $("#main").replaceChildren(
    h("section", {},
      h("h1", {}, "Your set"),
      h("p", { class: "lede" }, `Chosen from ${n(lib.mine)} photos of you for quality and variety. The first one is what people see before anything else. Drag to change the order.`),
      overLimit(),
      h("ol", { class: "set" }, P().photos.map(setItem)),
      h("div", { class: "row tools" },
        h("span", { class: "stepper" },
          h("button", { type: "button", "aria-label": "One photo fewer", disabled: P().photos.length <= 2, onclick: () => resize(-1) }, "−"),
          h("output", {}, `${P().photos.length} photos`),
          h("button", { type: "button", "aria-label": "One photo more", disabled: P().photos.length >= S.limits.photos, onclick: () => resize(1) }, "+")),
        h("button", { class: "btn", type: "button", onclick: repick }, "Choose again for me"),
        starCount() ? h("button", { class: "link", type: "button", onclick: () => $("#favourites").scrollIntoView({ block: "center" }) }, `Go to ${n(starCount())} ${starCount() === 1 ? "favourite" : "favourites"}`) : null),
      second()),
    h("section", {},
      h("div", { class: "row between" }, h("h2", {}, "Everything that made the cut"),
        !sweep && h("button", { class: "btn", type: "button", id: "sweep", onclick: () => { sweep = new Set(); photos(); } }, "Hide photos")),
      h("p", { class: "lede" }, sweep ? "Click every photo you never want to see here again. The files themselves are not touched." : "Best first in every row. Click a photo to add or remove it. Star the ones you want to find again."),
      favourites(),
      Object.entries(lib.roles).map(roll),
      sweep && sweepBar()),
    hiddenPhotos());
  for (const [r, x] of scrolls) { const f = $(`.film[data-role="${r}"]`); if (f) f.scrollLeft = x; }
  lastPicked = null;
}
/* A set from before the limit changed, or simply too many. Nothing is dropped without being asked. */
function overLimit() {
  const extra = P().photos.length - S.limits.photos; if (extra <= 0) return null;
  return h("div", { class: "second over" }, h("h2", {}, `Tinder takes ${S.limits.photos} photos, you have ${P().photos.length}`),
    h("p", { class: "say" }, `Take out ${extra} yourself, or let Bestfoot find the ${S.limits.photos} that work best together. Your order stays the same, and you can undo it.`),
    h("button", { class: "btn primary", type: "button", onclick: trim }, `Keep the best ${S.limits.photos}`));
}
const trim = attempt(async () => {
  const before = structuredClone(P().photos), wasAuto = P().auto;
  await flush(); S.profile = (await api("trim", {})).profile; shown = 0;
  const gone = before.map((x, i) => [x.id, i + 1]).filter(([id]) => !inSet(id)).map(x => x[1]);
  await render(); toast(`Took out ${gone.length === 1 ? "photo" : "photos"} ${listed(gone)}.`, "Undo", attempt(async () => { P().photos = before; P().count = before.length; P().auto = wasAuto; await flush(); render(); }));
});
function setItem(s, i) {
  const p = byId.get(s.id);
  const li = h("li", { draggable: true, class: i >= S.limits.photos ? "extra" : "", "aria-current": i === shown ? "true" : null,
    ondragstart: e => { e.dataTransfer.setData("text/plain", i); e.dataTransfer.effectAllowed = "move"; },
    ondragover: e => { e.preventDefault(); li.classList.add("over"); }, ondragleave: () => li.classList.remove("over"),
    ondrop: e => { e.preventDefault(); const a = P().photos, from = +e.dataTransfer.getData("text/plain"); a.splice(i, 0, ...a.splice(from, 1)); shown = i; P().auto = false; save(); render(); } },
    h("button", { class: "pick", type: "button", "aria-label": `Photo ${i + 1}, ${lib.roles[p.role]}. Show in preview`, style: framed(s, p, "thumb"), onclick: () => { shown = i; render(); } }),
    h("span", { class: "num" }, i + 1), starButton(p), h("p", { class: "role" }, lib.roles[p.role]),
    p.bad.filter(b => PROBLEMS[b]).map(b => h("p", { class: "flag" }, b)));
  return li;
}
/* Same crop maths as export.py, expressed as a CSS background. */
function framed(s, p, size) {
  const wide = p.w / p.h > 4 / 5, z = s.zoom || 1;
  const bw = (wide ? p.h * 4 / 5 : p.w) / z, bh = (wide ? p.h : p.w * 5 / 4) / z;
  const x = Math.min(Math.max(s.fx * p.w - bw / 2, 0), p.w - bw), y = Math.min(Math.max(s.fy * p.h - bh / 2, 0), p.h - bh);
  const pos = (o, full, box) => full - box < 1 ? 50 : 100 * o / (full - box);
  return { backgroundImage: `url("${img(size, s.id)}")`, backgroundSize: `${100 * p.w / bw}% ${100 * p.h / bh}%`, backgroundPosition: `${pos(x, p.w, bw)}% ${pos(y, p.h, bh)}%` };
}
function roll([role, title]) {
  const all = lib.photos.filter(p => p.role === role && (!p.take_of || inSet(p.id))); if (!all.length) return null;
  const lim = more[role] || 18;
  return h("div", { class: "roll" }, h("h3", {}, title, h("span", {}, n(all.length))),
    h("div", { class: "film", "data-role": role, tabIndex: -1 }, all.slice(0, lim).map(frame),
      all.length > lim && h("button", { class: "btn", type: "button", style: { alignSelf: "center", flex: "none" }, onclick: () => { more[role] = lim + 30; photos(); } }, "Show more")));
}
const inSet = id => P().photos.findIndex(x => x.id === id) + 1;
function frame(p) {
  if (sweep) return crossable(p);
  const k = inSet(p.id);
  return h("div", { class: "frame" },
    h("button", { class: "shot", type: "button", "aria-pressed": String(!!k), "aria-label": `${p.caption || lib.roles[p.role]}${p.taken ? ", " + p.taken : ""}`, onclick: () => toggle(p.id) },
      h("img", { src: img("thumb", p.id), alt: "", loading: "lazy", width: Math.round(190 * p.w / p.h), height: 190 })),
    k ? pencil(p.id, lastPicked === p.id) : null, k ? h("span", { class: "num" }, k) : null, starButton(p),
    h("div", { class: "edge" }, h("span", {}, p.taken || "no date"), h("button", { type: "button", onclick: () => loupe(p.id) }, "Details")),
    p.second?.found.length || p.second?.was ? h("p", { class: "why2" }, [...p.second.found, p.second.was ? `was in ${lib.roles[p.second.was]}` : null].filter(Boolean).join(", ")) : null);
}
/* Choosing photos to hide */
function crossable(p) {
  const on = sweep.has(p.id);
  return h("div", { class: "frame" + (on ? " out" : "") },
    h("button", { class: "shot", type: "button", "data-id": p.id, "aria-pressed": String(on), "aria-label": `${p.caption || lib.roles[p.role]}${p.taken ? ", " + p.taken : ""}. Hide`,
      onclick: () => { on ? sweep.delete(p.id) : sweep.add(p.id); lastPicked = on ? null : p.id; photos().then(() => $(`.shot[data-id="${p.id}"]`)?.focus({ preventScroll: true })); } },
      h("img", { src: img("thumb", p.id), alt: "", loading: "lazy", width: Math.round(190 * p.w / p.h), height: 190 })),
    on ? pencil(p.id, lastPicked === p.id, "M12 10C34 36 62 62 89 91M88 9C66 32 38 64 11 90") : null,
    h("div", { class: "edge" }, h("span", {}, p.taken || "no date"), p.star ? h("span", { class: "fav" }, "favourite") : null));
}
function sweepBar() {
  const extra = [...sweep].reduce((t, id) => t + (byId.get(id)?.takes || []).filter(x => !sweep.has(x) && !byId.get(x)?.star).length, 0);
  return h("div", { class: "sticky row" },
    h("button", { class: "btn primary", type: "button", disabled: !sweep.size, onclick: () => hide([...sweep], true) }, sweep.size ? `Never show ${sweep.size === 1 ? "this photo" : `these ${sweep.size} photos`} again` : "Never show these again"),
    h("button", { class: "btn", type: "button", onclick: () => { sweep = null; photos(); } }, "Cancel"),
    extra ? h("p", { class: "note" }, `Also hides ${extra} near-identical ${extra === 1 ? "shot" : "shots"} of the same moment.`) : null);
}
const hide = attempt(async (ids, takes) => {
  await flush();
  const r = await api("hide", { ids, takes });
  sweep = null; await load(); render();
  toast(r.hidden.length === 1 ? "Hidden. It will not come back." : `${r.hidden.length} photos hidden. They will not come back.`, "Undo", () => unhide(r.hidden));
});
const unhide = attempt(async ids => {
  await flush(); await api("unhide", { ids }); await load(); render();
  toast(ids.length === 1 ? "The photo is back." : `${ids.length} photos are back.`);
});
function hiddenPhotos() {
  const all = lib.hidden || []; if (!all.length) return null;
  const strip = (why, title, note) => { const a = all.filter(p => p.why === why); return a.length ? h("div", { class: "roll" }, h("h3", {}, title, h("span", {}, n(a.length))), h("p", { class: "note", style: { marginBottom: "8px" } }, note),
    h("div", { class: "film", "data-role": "hidden-" + why, tabIndex: -1 }, a.slice(0, more[why] || 18).map(p => h("div", { class: "frame" }, h("img", { src: img("thumb", p.id), alt: "", loading: "lazy", width: Math.round(190 * p.w / p.h), height: 190 }),
      h("div", { class: "edge" }, h("span", {}, p.taken || "no date"), h("button", { type: "button", onclick: () => unhide([p.id]) }, "Show again")))),
      a.length > (more[why] || 18) && h("button", { class: "btn", type: "button", style: { alignSelf: "center", flex: "none" }, onclick: () => { more[why] = (more[why] || 18) + 60; photos(); } }, "Show more"))) : null; };
  return h("section", {}, h("button", { class: "link", type: "button", "aria-expanded": String(showHidden), onclick: () => { showHidden = !showHidden; photos(); } }, showHidden ? "Close hidden photos" : `See ${n(all.length)} hidden ${all.length === 1 ? "photo" : "photos"}`),
    showHidden ? [strip("you", "Hidden by you", "These stay away, also after a new scan."), strip("empty", "Left out automatically", "Nobody seems to be in these, or they are screenshots or documents.")] : null);
}

const focusOf = p => { const [x, y, w, fh] = p.face, frac = Math.min(1, p.w * 5 / 4 / p.h); return { id: p.id, fx: x + w / 2, fy: Math.min(Math.max(y + fh * .45 + frac * .14, 0), 1), zoom: 1 }; };
function toggle(id) {
  const k = inSet(id);
  if (k) { P().photos.splice(k - 1, 1); shown = Math.max(0, Math.min(shown, P().photos.length - 1)); }
  else {
    if (P().photos.length >= S.limits.photos) return toast(`Tinder takes ${S.limits.photos} photos at most. Take one out first.`);
    P().photos.push(focusOf(byId.get(id))); shown = P().photos.length - 1; lastPicked = id;
  }
  P().count = Math.max(2, P().photos.length); P().auto = false; save(); render();
}
const resize = attempt(async d => {
  const c = P().photos.length + d, keep = P().photos.slice(0, c).map(x => x.id);
  await flush();
  S.profile = (await api("autopick", { count: c, keep })).profile; shown = Math.min(shown, P().photos.length - 1); render();
});
const repick = attempt(async () => { await flush(); S.profile = (await api("autopick", { count: P().count, keep: [] })).profile; shown = 0; render(); });

function second() {
  const eyes = models.filter(m => m.vision), j = S.job;
  if (S.job.busy && j.kind === "review") return h("div", { class: "second" }, h("h2", {}, j.stage || "Starting"), h("div", { class: "bar" }, h("i", { style: { width: 100 * (j.done || 0) / (j.total || 1) + "%" } })),
    h("div", { class: "row" }, h("p", { class: "note" }, `${j.done || 0} of ${j.total || 0} photos`), h("button", { class: "link", type: "button", onclick: attempt(() => api("stop", {})) }, "Stop")));
  const done = lib.second;
  if (!eyes.length && !done) return h("div", { class: "second" }, h("h2", {}, "A second look is available"), h("p", {}, "Start Ollama with a model that can see pictures, then reload this page. Bestfoot will use it to catch sunglasses, mirrors and messy rooms."));
  const sel = h("select", { "aria-label": "Model" }, eyes.map(m => h("option", { value: m.name }, m.name.split("/").pop())));
  const start = attempt(async () => { await flush(); await api("review", { model: sel.value }); await refresh(); wasBusy = true; render(); });
  const error = j.kind === "review" && j.error ? h("p", { class: "warn" }, j.error) : null;
  if (!done) return h("div", { class: "second" }, h("h2", {}, "Take a second look at your strongest photos"),
    h("p", { class: "say" }, "The first pass measures sharpness, light and faces, but does not understand what is in a picture. Here a model on this computer looks at your strongest photos one by one. Photos with sunglasses, mirrors, children or messy rooms move down, and photos in the wrong row move to the right one. Nothing is deleted or hidden."),
    error, h("div", { class: "row" }, sel, h("button", { class: "btn primary", type: "button", disabled: S.job.busy, onclick: start }, "Take a second look")));
  return report(done, eyes.length ? sel : null, start, error);
}

/* What the second look changed, in words, with the photos behind every number. */
const listed = a => a.length < 2 ? a.join("") : a.slice(0, -1).join(", ") + " and " + a[a.length - 1];
function report(d, sel, start, error) {
  const groups = [...Object.keys(PROBLEMS).filter(k => d.found[k]).map(k => [k, `${n(d.found[k])} ${PROBLEMS[k][d.found[k] === 1 ? 0 : 1]}`, "Moved down their row", p => p.second?.found.includes(k)]),
    ...(d.rows ? [["rows", `${n(d.rows)} ${d.rows === 1 ? "was" : "were"} in the wrong row`, "Moved to one that fits, for example from Doing something to Clear face", p => p.second?.was]] : [])];
  const open = groups.find(g => g[0] === finding), mine = P().photos.map((s, i) => [i + 1, byId.get(s.id)]).filter(x => x[1]);
  const inMine = Object.keys(PROBLEMS).map(k => [k, mine.filter(([, p]) => p.bad.includes(k)).map(x => x[0])]).filter(x => x[1].length);
  return h("div", { class: "second" },
    h("h2", {}, "What the second look found"),
    h("p", { class: "say" }, d.changed ? `The model looked at your ${n(d.looked)} strongest photos and changed where ${n(d.changed)} of them stand. One photo can appear in more than one line. Nothing was deleted.` : `The model looked at your ${n(d.looked)} strongest photos and agreed with the first pass on all of them.`),
    groups.length ? h("ul", { class: "found" }, groups.map(([k, text, what]) => h("li", {}, h("div", {}, h("b", {}, text), h("span", {}, what)),
      h("button", { class: "link", type: "button", "aria-expanded": String(finding === k), onclick: () => { finding = finding === k ? null : k; photos(); } }, finding === k ? "Close" : "See them")))) : null,
    d.dropped ? h("p", { class: "say" }, `${n(d.dropped)} turned out to be a screenshot or document and went to the hidden photos.`) : null,
    open ? h("div", { class: "film", "data-role": "finding", tabIndex: -1 }, lib.photos.filter(open[3]).slice(0, 80).map(frame)) : null,
    h("h3", {}, "Your set"),
    h("p", { class: "say" }, P().auto ? "Chosen again with all of this taken into account." : "Not changed, because you arranged it yourself. \u201cChoose again for me\u201d above replaces it with a new one.",
      inMine.length ? " Worth knowing: " + inMine.map(([k, a]) => `${a.length === 1 ? "photo" : "photos"} ${listed(a)} ${PROBLEMS[k][a.length === 1 ? 0 : 1]}`).join("; ") + "." : " None of the photos in it has any of these problems."),
    error,
    h("div", { class: "row" }, d.waiting && sel ? [h("button", { class: "btn", type: "button", disabled: S.job.busy, onclick: start }, `Check ${n(d.waiting)} more ${d.waiting === 1 ? "photo" : "photos"}`), sel] : h("p", { class: "note" }, d.waiting ? `${n(d.waiting)} more could be checked. Start Ollama with a model that can see pictures, then reload.` : "All your strongest photos have been checked.")),
    h("p", { class: "note", style: { marginTop: "12px" } }, "The model is small and sometimes wrong. Details shows what it wrote about each photo."));
}

function loupe(id) {
  const p = byId.get(id), d = $("#loupe"), k = inSet(id), head = p.take_of ? byId.get(p.take_of) : p;
  const takes = [head, ...(head.takes || []).map(t => byId.get(t))].filter(t => t && t.id !== id);
  d.replaceChildren(h("div", { class: "in" }, h("img", { class: "big", src: img("preview", id), alt: p.caption || "" }),
    h("div", { class: "side" },
      h("h2", {}, p.caption || lib.roles[p.role]), h("p", { class: "note" }, p.taken ? `Taken ${p.taken}` : "No date in the file"),
      h("ul", { class: "why" }, p.good.map(g => h("li", { class: "g" }, g)), p.bad.map(b => h("li", { class: "b" }, b)), !p.good.length && !p.bad.length && h("li", {}, "Nothing stands out either way.")),
      p.second ? h("p", { class: "note" }, "Second look: ", p.second.found.length || p.second.was ? [p.second.found.length ? `found ${listed(p.second.found)}` : null, p.second.was ? `moved it here from ${lib.roles[p.second.was]}` : null].filter(Boolean).join("; ") + "." : "agreed with the first pass.") : null,
      takes.length ? h("div", {}, h("p", { class: "note", style: { marginBottom: "6px" } }, "Other shots of this moment"), h("div", { class: "takes" }, takes.slice(0, 10).map(t => h("button", { type: "button", "aria-label": "Show this shot", onclick: () => loupe(t.id) }, h("img", { src: img("thumb", t.id), alt: "" }))))) : null,
      h("div", { class: "row" }, h("button", { class: "btn primary", type: "button", onclick: () => { toggle(id); d.close(); } }, k ? "Remove from set" : "Add to set"), h("button", { class: "btn", type: "button", "aria-pressed": String(!!p.star), onclick: async () => { await toggleStar(id); loupe(id); } }, p.star ? "Remove star" : "Star"), h("button", { class: "btn", type: "button", onclick: () => d.close() }, "Close")),
      h("div", {}, h("button", { class: "link", type: "button", onclick: () => { d.close(); hide([id], false); } }, "Never show this photo again")))));
  if (!d.open) d.showModal();
}

/* 4. Rating */
function ratingJob() {
  const j = S.job;
  return h("div", { class: "second", id: "rating-job" }, h("h2", {}, j.stage || "Starting"), h("div", { class: "bar" }, h("i", { style: { width: 100 * (j.done || 0) / (j.total || 1) + "%" } })),
    h("div", { class: "row" }, h("p", { class: "note" }, `${n(j.done || 0)} of ${n(j.total || 0)} photos. You can keep using the other steps.`), h("button", { class: "link", type: "button", onclick: attempt(() => api("stop", {})) }, "Stop")));
}
async function rating() {
  if (!lib) await load();
  if (!models.length) models = (await api("models")).models;
  await flush();
  const running = S.job.busy && S.job.kind === "rate", d = running ? null : await api("rating");
  if (step !== "rating") return;
  const eyes = models.filter(m => m.vision), j = S.job;
  const sel = h("select", { "aria-label": "Model" }, eyes.map(m => h("option", { value: m.name }, m.name.split("/").pop())));
  const start = attempt(async () => { await api("rate", { model: sel.value }); await refresh(); wasBusy = true; render(); });
  const ask = (label, primary = true) => eyes.length ? h("div", { class: "row tools" }, sel, h("button", { class: "btn" + (primary ? " primary" : ""), type: "button", disabled: S.job.busy, onclick: start }, label))
    : h("p", { class: "tools" }, "Start Ollama with a model that can see pictures, then reload this page.");
  const failed = j.kind === "rate" && j.error ? h("p", { class: "warn" }, j.error) : null;
  if (running) return $("#main").replaceChildren(h("section", {}, h("h1", {}, "Rating your set"), ratingJob()));
  if (!d.ready) return $("#main").replaceChildren(h("section", {},
    h("h1", {}, d.rated ? "Your set changed since the last rating" : "How good is your set?"),
    h("p", { class: "lede" }, d.rated ? `${d.missing} of ${d.missing + d.rated} photos ${d.missing === 1 ? "is" : "are"} new or framed differently, so ${d.missing === 1 ? "it needs" : "they need"} a rating first.`
      : "Get a score from 1 to 10, what is missing, and which of your own photos would raise it. A model on this computer looks at every photo in your set, then at photos that could replace the weak ones. It takes 2 to 4 minutes."),
    h("p", { class: "lede" }, "It scores the photographs, never how you look."), failed, ask(d.rated ? `Rate ${d.missing === 1 ? "it" : "them"}` : "Rate my set")));
  const unseen = d.needs.some(x => x.unseen);
  $("#main").replaceChildren(overLimit() || "",
    h("section", { class: "score" },
      h("p", { class: "big" }, h("span", {}, d.overall.toFixed(1)), pencil(1, true)),
      h("div", {}, h("h1", {}, "out of 10"), h("p", { class: "lede" }, d.summary))),
    h("section", {}, h("ul", { class: "found parts" }, d.parts.map(p => h("li", {}, h("div", {}, h("b", {}, p.title), h("span", {}, p.why)), h("b", { class: "mark10" }, p.score.toFixed(1)))))),
    h("section", {}, h("h2", {}, d.needs.length ? "What would raise it" : "Nothing important is missing"),
      h("p", { class: "lede" }, d.needs.length ? "Each number is your new score if you make that one change." : "Good variety, clear photos, and people can see what you look like."),
      d.needs.map(need),
      unseen ? [h("p", { class: "note", style: { marginTop: "18px" } }, "Some photos that could help have not been rated yet."), ask("Look for more improvements", false)] : null, failed),
    h("section", {}, h("h2", {}, "Photo by photo"),
      h("ol", { class: "files" }, d.photos.map((r, i) => { const p = byId.get(r.id), s = P().photos[i]; return h("li", {},
        h("button", { class: "pick", type: "button", "aria-label": `Show photo ${i + 1} in the preview`, style: p && s ? framed(s, p, "thumb") : {}, onclick: () => { shown = i; phone(); } }), h("span", { class: "num" }, i + 1),
        h("div", { class: "where" }, h("p", { class: "mark10" }, r.score.toFixed(1)), h("ul", { class: "why" }, r.works ? h("li", { class: "g" }, r.works) : null, r.tips.map(t => h("li", { class: "b" }, t))))); })),
      h("p", { class: "note", style: { marginTop: "20px", maxWidth: "70ch" } }, "The model scored every photo three times for face, light, focus, background, expression and what it shows of your life, and the middle score counts. The rest is counted from your set. It is a small model, so half a point up or down means little, and its remarks can be wrong.")));
}
function need(x) {
  const act = o => o.drop ? `Take out photo ${o.drop}` : o.move ? `Move photo ${o.move} to the front` : o.first ? (o.replaces ? `Put first, drop photo ${o.replaces}` : "Put first") : o.replaces ? `Swap in for photo ${o.replaces}` : "Add to set";
  return h("div", { class: "roll" }, h("h3", {}, x.title),
    x.options.length ? h("ul", { class: "film options", tabIndex: -1 }, x.options.map(o => { const p = byId.get(o.id); if (!p) return null; const s = P().photos.find(y => y.id === o.id) || focusOf(p); return h("li", {},
        h("button", { class: "pick", type: "button", "aria-label": "Photo details", style: framed(s, p, "thumb"), onclick: () => loupe(o.id) }),
        h("p", {}, h("b", {}, o.after.toFixed(1)), p.taken ? h("span", {}, p.taken) : null),
        h("button", { class: "btn small", type: "button", onclick: () => apply(o) }, act(o))); }))
      : h("p", { class: "say" }, x.unseen ? "Not rated yet. " : "Nothing in your gallery raises the score here. ", x.advice));
}
const apply = attempt(async o => {
  const before = structuredClone(P().photos), wasAuto = P().auto;
  await flush();
  if (o.drop) { P().photos = P().photos.filter(x => x.id !== o.id); P().count = Math.max(2, P().photos.length); P().auto = false; await flush(); }
  else S.profile = (await api("swap", { id: o.id, replaces: o.replaces, first: o.first })).profile;
  shown = Math.max(0, P().photos.findIndex(x => x.id === o.id));
  await render(); scrollTo({ top: 0 });
  toast(o.drop ? "Taken out." : o.move ? "Moved to the front." : "Added to your set.", "Undo", attempt(async () => { P().photos = before; P().count = before.length; P().auto = wasAuto; shown = 0; await flush(); render(); }));
});

/* 5. Words */
async function words() {
  if (!models.length) models = (await api("models")).models;
  if (!lib && S.me.length && !scanning()) await load();
  if (step !== "words") return;
  const f = P().facts, field = (k, label, hint, wide) => h("label", { class: wide ? "wide" : "" }, label, h("input", { type: "text", value: f[k] || "", placeholder: hint || "", oninput: e => { f[k] = e.target.value; save(); phone(); } }));
  const tally = {};
  for (const p of lib?.photos || []) if (p.hobby) tally[p.hobby] = (tally[p.hobby] || 0) + 1;
  const hobbies = [...new Set([...P().hobbies, ...Object.entries(tally).sort((a, b) => b[1] - a[1]).map(x => x[0])])].slice(0, 12);
  const pick = (v, key, opts) => h("select", { onchange: e => { P()[key] = e.target.value; save(); } }, opts.map(([a, b]) => h("option", { value: a, selected: v === a }, b)));
  const sel = h("select", { "aria-label": "Model" }, models.map(m => h("option", { value: m.name }, m.name.split("/").pop())));
  const write = h("button", { class: "btn primary", type: "button", onclick: attempt(async () => {
    write.disabled = true; write.textContent = "Writing";
    try { await flush(); drafts = (await api("bio", { model: sel.value })).options; showDrafts(); } finally { write.disabled = false; write.textContent = "Write three drafts"; } }) }, "Write three drafts");
  const box = h("div", { class: "drafts" });
  const showDrafts = () => box.replaceChildren(...drafts.map(t => h("button", { type: "button", onclick: () => { P().bio = t; save(); $("#bio").value = t; count(); phone(); } }, t)));
  const count = () => { const l = P().bio.length; $("#tally").textContent = `${l} of ${S.limits.bio} characters`; $("#tally").className = l > S.limits.bio ? "warn" : ""; };
  $("#main").replaceChildren(
    h("section", {}, h("h1", {}, "Say something only you could say"),
      h("p", { class: "lede" }, "Fill in what is true. The drafts use these facts and nothing else. Everything here is optional except that the model needs at least one."),
      h("div", { class: "form" }, field("name", "First name"), field("age", "Age"), field("job", "Work or studies"), field("city", "Lives in"),
        field("likes", "What you actually do with your time", "Long rides, fixing old ThinkPads, cooking for friends", true),
        field("quirk", "Something particular about you", "An opinion, a habit, a thing you are oddly good at", true),
        field("want", "What you are looking for", "", true),
        hobbies.length ? h("div", { class: "field wide" }, "Seen in your photos", h("small", {}, "Switch on the ones that are right."), h("div", { class: "chips" }, hobbies.map(x => h("button", { class: "chip", type: "button", "aria-pressed": String(P().hobbies.includes(x)), onclick: e => { const a = P().hobbies, i = a.indexOf(x); i < 0 ? a.push(x) : a.splice(i, 1); e.currentTarget.setAttribute("aria-pressed", String(i < 0)); save(); } }, x)))) : null,
        h("label", {}, "Tone", pick(P().tone, "tone", [["warm", "Warm and direct"], ["dry", "Dry humour"], ["playful", "Playful"], ["plain", "Short and plain"]]))),
      h("div", { class: "row tools" }, models.length ? [sel, write] : h("p", {}, "Start Ollama to get drafts, or write your own below.")), box),
    h("section", {}, h("h2", {}, "Your bio"), h("p", { class: "lede" }, "Edit it until it sounds like you. Drafts are in English; write here in any language you like."),
      h("div", { style: { maxWidth: "900px", marginTop: "12px" } }, h("textarea", { id: "bio", "aria-label": "Your bio", value: P().bio, oninput: e => { P().bio = e.target.value; save(); count(); phone(); } })),
      h("p", { class: "tally" }, h("span", { id: "tally" }))));
  sel.style.width = "auto"; sel.style.maxWidth = "340px";
  showDrafts(); count();
}

/* 6. Files */
const copyText = attempt(async (t, what) => { await navigator.clipboard.writeText(t); toast(`${what} copied.`); });
const reveal = attempt(async (what, id) => { await api("show", { what, id }); });
async function files() {
  if (!lib && S.me.length && !scanning()) await load();
  await flush();
  const d = await api("files");
  if (step !== "files") return;
  const link = (path, what, id) => h("div", { class: "path" },
    h("button", { class: "link", type: "button", title: "Show in folder", onclick: () => reveal(what, id) }, path),
    h("button", { class: "btn small", type: "button", onclick: () => copyText(path, "Path") }, "Copy path"));
  $("#main").replaceChildren(
    h("section", {}, h("h1", {}, "Your photos on this computer"),
      h("p", { class: "lede" }, "Click any path to open its folder with the photo selected."),
      overLimit() || h("div", { class: "second" }, h("h2", {}, d.folder ? (d.current ? "Ready to add to Tinder" : "You changed something since the last save") : "Make copies that are ready to add"),
        h("p", { class: "say" }, "Cropped the way the preview shows, saved as JPEG, numbered in your order, without location or camera data."),
        d.folder ? link(d.folder, "all") : null,
        h("div", { class: "row", style: { marginTop: "14px" } },
          d.folder && d.current ? h("button", { class: "btn primary", type: "button", onclick: () => reveal("all") }, "Open folder") : h("button", { class: "btn primary", type: "button", onclick: saveProfile }, d.folder ? "Save again" : "Save profile"),
          P().bio.trim() ? h("button", { class: "btn", type: "button", onclick: () => copyText(P().bio, "Bio") }, "Copy bio") : null),
        d.folder && d.current ? h("p", { class: "note", style: { marginTop: "12px" } }, "Adding them on tinder.com: copy the folder path, paste it into the name box of the window that asks for a file, and press Enter.") : null)),
    h("section", {}, h("h2", {}, "Photo by photo"),
      h("ol", { class: "files" }, d.photos.map((f, i) => { const p = byId.get(f.id); return h("li", {},
        h("div", { class: "pick", role: "img", "aria-label": `Photo ${i + 1}`, style: p ? framed(P().photos[i], p, "thumb") : {} }), h("span", { class: "num" }, i + 1),
        h("div", { class: "where" },
          f.copy && d.current ? h("div", {}, h("p", {}, "Ready copy"), link(f.copy, "copy", f.id)) : null,
          h("div", {}, h("p", {}, "Original"), f.original ? link(f.original, "original", f.id) : h("p", { class: "warn" }, "Not found. Is the photo drive connected?"),
            f.location || ["HEIC", "HEIF", "CR2", "DNG", "NEF", "ARW"].includes(f.kind) ? h("p", { class: "note" }, [f.location ? "Contains the place it was taken." : null, ["JPG", "JPEG", "PNG", "WEBP"].includes(f.kind) ? null : `${f.kind} format, which some sites do not accept.`].filter(Boolean).join(" ")) : null))); }))));
}

/* Preview */
function phone() {
  const box = $("#phone"), a = P().photos, f = P().facts, s = a[shown], p = s && byId.get(s.id);
  if (!p) return box.replaceChildren(h("div", { class: "card" }, h("p", { class: "empty" }, "Your profile appears here once you have picked yourself and some photos.")));
  const card = h("div", { class: "card", style: framed(s, p, "preview"), tabIndex: 0, role: "group", "aria-label": `Photo ${shown + 1} of ${a.length}. Arrow keys change photo.`, onkeydown: e => { if (e.key === "ArrowRight") turn(1); if (e.key === "ArrowLeft") turn(-1); } },
    h("div", { class: "ticks" }, a.map((_, i) => h("i", { class: i === shown ? "on" : "" }))),
    f.name || f.age || f.job || f.city ? h("div", { class: "who" }, h("div", {}, h("b", {}, f.name || ""), h("span", {}, f.age ? ` ${f.age}` : "")), f.job && h("p", {}, f.job), f.city && h("p", {}, `Lives in ${f.city}`)) : null);
  const repaint = () => Object.assign(card.style, framed(s, p, "preview"));
  card.addEventListener("pointerdown", e => {
    const r = card.getBoundingClientRect(), x0 = e.clientX, y0 = e.clientY; let moved = false;
    const wide = p.w / p.h > 4 / 5, clamp = (v, half) => Math.min(Math.max(v, half), 1 - half);
    const fw = () => (wide ? p.h * 4 / 5 : p.w) / s.zoom / p.w, fh = () => (wide ? p.h : p.w * 5 / 4) / s.zoom / p.h;
    const sx = clamp(s.fx, fw() / 2), sy = clamp(s.fy, fh() / 2);
    card.setPointerCapture(e.pointerId); card.classList.add("dragging");
    const move = m => { const dx = m.clientX - x0, dy = m.clientY - y0; if (!moved && Math.hypot(dx, dy) < 5) return; moved = true;
      s.fx = clamp(sx - dx / r.width * fw(), fw() / 2); s.fy = clamp(sy - dy / r.height * fh(), fh() / 2); repaint(); };
    const up = u => { card.removeEventListener("pointermove", move); card.classList.remove("dragging"); if (moved) { save(); if (step === "photos") photos(); } else turn(u.clientX - r.left > r.width / 2 ? 1 : -1); };
    card.addEventListener("pointermove", move); card.addEventListener("pointerup", up, { once: true });
    card.addEventListener("pointercancel", () => { card.removeEventListener("pointermove", move); card.removeEventListener("pointerup", up); card.classList.remove("dragging"); }, { once: true });
  });
  const shift = d => { const j = shown + d; [a[shown], a[j]] = [a[j], a[shown]]; shown = j; P().auto = false; save(); render(); };
  box.replaceChildren(card, h("div", { class: "under" },
    h("label", {}, "Zoom", h("input", { type: "range", min: 1, max: 2.5, step: .02, value: s.zoom || 1, oninput: e => { s.zoom = +e.target.value; repaint(); save(); }, onchange: () => step === "photos" && photos() })),
    h("p", { class: "note" }, "Click the photo's left or right side to flip through. Drag it to reframe."),
    h("div", { class: "row" },
      h("button", { class: "btn", type: "button", disabled: shown === 0, onclick: () => shift(-1) }, "Earlier"),
      h("button", { class: "btn", type: "button", disabled: shown === a.length - 1, onclick: () => shift(1) }, "Later"),
      h("button", { class: "btn", type: "button", onclick: () => toggle(s.id) }, "Remove")),
    P().bio.trim() ? h("p", { class: "phonebio" }, P().bio) : null));
}
function turn(d) { const a = P().photos.length; shown = (shown + d + a) % a; render().then(() => $("#phone .card")?.focus({ preventScroll: true })); }

addEventListener("keydown", e => { if (e.key === "Escape" && sweep && !$("#loupe").open) { sweep = null; photos(); } });

const saveProfile = attempt(async () => {
  const extra = P().photos.length - S.limits.photos;
  if (extra > 0) { go("photos"); return toast(`Tinder takes ${S.limits.photos} photos. Take out ${extra} first.`); }
  const b = $("#export"); b.disabled = true; b.textContent = "Saving";
  try { await flush(); await api("export", {}); go("files"); toast("Profile saved."); } finally { b.disabled = false; b.textContent = "Save profile"; }
});
$("#export").addEventListener("click", saveProfile);

async function refresh() { const keep = S && P(); S = await api("state"); if (keep && saveT) S.profile = keep; }
async function poll() {
  try {
    const s = await api("state");
    S.job = s.job; for (const k of ["files", "photos", "skipped", "with_faces", "reviewed", "epoch", "me"]) S[k] = s[k];
    if (s.job.busy) { if (step === "gallery") progress(); else if (s.job.kind === "review" && step === "photos" && lib) $(".second")?.replaceWith(second()); else if (s.job.kind === "rate" && step === "rating") $("#rating-job")?.replaceWith(ratingJob()); }
    if (wasBusy && !s.job.busy) { if (s.job.kind === "scan") folk = null; S.profile = s.profile; lib = null; byId = new Map(); if (S.me.length) await load(); render(); if (s.job.error) toast(s.job.error); else if (s.job.kind === "review" && s.job.finished) toast("The second look is finished. The Photos step shows what it found."); else if (s.job.kind === "rate" && s.job.finished && step !== "rating") toast("Your photos are rated.", "See the rating", () => go("rating")); }
    wasBusy = s.job.busy;
  } catch { toast("Bestfoot is not running. Start it again in the terminal."); }
  setTimeout(poll, wasBusy ? 1000 : 4000);
}

(async () => {
  await refresh(); wasBusy = S.job.busy;
  if (S.me.length && !scanning()) { await load(); step = "photos"; } else if (S.with_faces && !scanning()) step = "you";
  render(); poll();
})();
