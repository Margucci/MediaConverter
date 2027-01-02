"use strict";
/* Video Converter web UI. No build step, no dependencies.
   All text from the server (file names, messages) is set through textContent. */

// Up to 0.14.0 a second layout ("Classic") was installed and a browser remembered which one it showed. It is gone:
// the remembered choice is dropped, so nothing of it stays behind.
try { localStorage.removeItem("vc-layout"); } catch (e) { /* storage switched off: nothing was remembered */ }

const $ = (sel) => document.querySelector(sel);
const main = $("#main");
const state = { me: null, view: "queue", status: null, jobs: [], jobsTotal: 0, jobsAll: 0, pageAt: { queue: 0, history: 0 },
  hist: { name: "", status: "", sort: "", sub: "" },   // History: text the file's path must contain, one status or all, the order, and the second filter (a warning or a reason)
  histSubs: { warnings: [], reasons: [] },
  pageSize: [10, 25, 50, 100, 150, 200].includes(Number(localStorage.getItem("vc-page-size"))) ? Number(localStorage.getItem("vc-page-size")) : 50,
  browsePath: "", selected: new Set(), timer: null,
  filter: "", sysRange: ["2m", "15m", "1h"].includes(localStorage.getItem("vc-range")) ? localStorage.getItem("vc-range") : localStorage.getItem("vc-range") ? "1h" : "2m",
  recent: [],
  sysHistory: null, sysHover: null, chartW: 0, stats: null, statsDays: 30, statsAt: 0, statsFolder: "", statsBy: "files", statsOpen: {}, tb: { paths: [], count: 50, share: 0, codec: "hevc", plan: null, planFor: "", seed: null } };

// The two panels under the cards of the Queue page, "Recently finished" and the Rundown, open and close. On a wide
// screen the choice is kept in this browser. On a phone both start closed every time the page is loaded, whatever was
// open before, and a tap holds until the next load: nothing is written, so a look from the phone, or from a narrow
// window, never changes what the desktop remembers. The width is judged once, when the page is loaded.
const NARROW_AT_LOAD = window.matchMedia("(max-width:640px)").matches;
state.queueOpen = { recent: !NARROW_AT_LOAD && localStorage.getItem("vc-queue-recent") !== "closed",
  rundown: !NARROW_AT_LOAD && localStorage.getItem("vc-queue-rundown") !== "closed" };
function setQueuePanel(key, open) {
  state.queueOpen[key] = open;
  if (!NARROW_AT_LOAD) localStorage.setItem("vc-queue-" + key, open ? "open" : "closed");
}

// ---------- helpers ----------
const RANK = { viewer: 0, operator: 1, admin: 2 };
const ROLE_NAME = { viewer: "Viewer", operator: "Operator", admin: "Admin" };
// Whether the signed-in user's role reaches `role`. The server enforces the same rules; this only keeps
// controls a user cannot use off the page.
const can = (role) => !!state.me && RANK[state.me.role] >= RANK[role];

function h(tag, attrs, ...children) {
  if (attrs && attrs.need && !can(attrs.need)) return document.createComment("");  // a control this role cannot use
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false || k === "need") continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "style") el.style.cssText = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return el;
}

async function api(path, method = "GET", body) {
  const res = await fetch("/api" + path, {
    method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText, code = "";
    try { const body = await res.json(); detail = body.detail || detail; code = body.code || ""; } catch (e) { /* not JSON */ }
    if (code === "signed_out" && state.me) { state.me = null; render(); }          // the session ended: back to the sign-in form
    if (code === "password_change_required" && state.me && !gated()) { state.me.must_change = true; render(); }
    const error = new Error(detail);
    error.code = code;
    throw error;
  }
  return res.json();
}

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), 3500);
}
// Puts a text on the clipboard and says so. The browser's clipboard is open to a page only on https and on
// localhost; an app opened by its plain address in the home network gets the older way, a field that is selected
// and copied. The field stands outside the page's content, so no redraw is held up by it. When neither way works
// the text can still be selected by hand: a selection outlasts the page's redraws (keepSelection).
async function copyText(text, done) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); toast(done); return true; }
  } catch (e) { /* refused: the older way follows */ }
  const back = document.activeElement, field = h("textarea", { readonly: "", "aria-hidden": "true", style: "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0" });
  field.value = text;
  document.body.append(field);
  let ok = false;
  try { field.select(); ok = document.execCommand("copy"); } catch (e) { ok = false; }
  field.remove();
  if (back && back.focus) back.focus();
  toast(ok ? done : "This browser did not allow the copy. Select the text and copy it by hand.");
  return ok;
}
// A handler that asks the server. The control that was pressed shows at once that the press was taken ("busy"),
// until the answer is in: on a slow line nothing else on the page moves before that.
const guard = (fn) => async (...a) => {
  const el = a[0] && a[0].currentTarget && a[0].currentTarget.setAttribute ? a[0].currentTarget : null;
  if (el) el.setAttribute("aria-busy", "true");
  try { await fn(...a); } catch (e) { toast(e.message); } finally { if (el) el.removeAttribute("aria-busy"); }
};

// A button that opens a short list of actions under it. One list is open at a time; a click elsewhere, Escape
// or a choice closes it. While a list inside the page is open the page is not drawn again under it (see render()).
let openMenu = null;
function closeMenu() {
  if (!openMenu) return;
  openMenu.box.hidden = true;
  openMenu.btn.setAttribute("aria-expanded", "false");
  openMenu = null;
}
document.addEventListener("click", (e) => { if (openMenu && !openMenu.root.contains(e.target)) closeMenu(); });
// The list stands still on the screen, so it is closed once its button has moved away from under it.
window.addEventListener("scroll", () => { if (openMenu && Math.abs(openMenu.btn.getBoundingClientRect().top - openMenu.top) > 2) closeMenu(); }, true);
window.addEventListener("resize", () => closeMenu());
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && openMenu) { const btn = openMenu.btn; closeMenu(); btn.focus(); e.stopPropagation(); } });
// items: buttons or links made with h(); one this role cannot use is a comment node and is left out. No item, no button.
function menuButton(label, items, attrs = {}) {
  const real = items.flat().filter((n) => n && n.nodeType === 1);
  if (!real.length) return null;
  for (const item of real) { item.setAttribute("role", "menuitem"); item.classList.add("menuitem"); }
  const box = h("div", { class: "menu" + (attrs.left ? " left" : ""), role: "menu", hidden: "" }, real);
  const btn = h("button", { type: "button", id: attrs.id || null, class: attrs.class || "quiet small", "aria-haspopup": "menu", "aria-expanded": "false",
    "aria-label": attrs.label || null, title: attrs.title || attrs.label || null }, label);
  const root = h("span", { class: "menuwrap" + (attrs.wrap ? " " + attrs.wrap : "") }, btn, box);
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const was = openMenu && openMenu.root === root;
    closeMenu();
    if (was) return;
    box.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    openMenu = { root, box, btn, top: btn.getBoundingClientRect().top };
    // Placed against the window, under the button and inside the screen, so a scrolling table or the dialog cannot cut it off.
    const at = btn.getBoundingClientRect(), w = box.offsetWidth, hgt = box.offsetHeight;
    const left = attrs.left ? at.left : at.right - w;
    box.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, left))}px`;
    box.style.top = `${at.bottom + hgt + 8 > window.innerHeight && at.top - hgt - 4 > 0 ? at.top - hgt - 4 : at.bottom + 4}px`;
  });
  box.addEventListener("click", (e) => { e.stopPropagation(); closeMenu(); });   // an item's own handler has run by now
  return root;
}

const tile = (label, value, note) => h("div", { class: "stat" }, h("span", { class: "label" }, label), h("b", {}, value), note ? h("span", { class: "msg" }, note) : null);

function bytes(n) {
  if (!n) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log(Math.abs(n)) / Math.log(1024)));
  return (n / 1024 ** i).toFixed(i < 2 ? 0 : 2) + " " + units[i];
}
const mbps = (bps) => (bps ? (bps / 1e6).toFixed(1) + " Mb/s" : "n/a");
const base = (p) => p.split("/").pop();
const pad = (n) => String(n).padStart(2, "0");
/* Where a running step is in the file. Encoding and verifying go through the file from start to
   end, so their progress is a position in it. Analysis and the search jump between samples, so
   only the file's length is shown for them. */
function positionText(job, duration) {
  if (!duration) return "";
  const timed = job.status === "encoding" || job.status === "verifying";
  return timed ? `${clock(duration * job.progress)} of ${clock(duration)}` : `Length ${clock(duration)}`;
}
function clock(sec) {
  sec = Math.max(0, Math.round(sec));
  return `${pad(Math.floor(sec / 3600))}:${pad(Math.floor((sec % 3600) / 60))}:${pad(sec % 60)}`;
}

const STAGES = ["analyzing", "sampling", "encoding", "verifying", "finalizing"];
const STAGE_LABEL = ["Analyze", "Sample", "Encode", "Verify", "Finalize"];
const CODEC = { hevc: "HEVC", av1: "AV1", h264: "H.264", mpeg2video: "MPEG-2", vc1: "VC-1", mpeg4: "MPEG-4" };
// A picture stored on its side or upside down (phone clips): the size beside it is the size as shown.
function turnedNote(src) {
  if (src.rotation === undefined) return "";
  return src.rotation ? `, stored ${src.stored_width}×${src.stored_height} and turned ${src.rotation}° for display`
    : ", with a display mark that is no turn (a flip, or nothing)";
}
const COLOUR_LABEL = { color_space: "matrix", color_range: "range" };
const codecName = (c) => CODEC[c] || (c || "").toUpperCase();

function statusCell(job) {
  const s = job.status;
  if (STAGES.includes(s) && job.detail.waiting) return h("span", { class: "st wait" }, job.detail.waiting === "verify" ? "◌ Waiting to be verified" : job.detail.waiting_attempt > 1 ? "◌ Waiting to encode again" : "◌ Waiting to encode");
  if (STAGES.includes(s)) return h("span", { class: "st run" }, `● ${STAGE_LABEL[STAGES.indexOf(s)]} ${Math.round(job.progress * 100)}%`);
  if (s === "queued") return h("span", { class: "st wait" }, "○ Standby");
  if (s === "done" && job.kind === "test") return h("span", { class: "st ok" }, "✓ Test complete");
  if (s === "done" && job.kind === "check") {
    const verdict = (job.detail.health || {}).verdict;
    const look = { healthy: ["ok", "✓ Healthy"], repaired: ["ok", "✓ Repaired"], repairable: ["skip", "■ Repairable"], damaged: ["bad", "✗ Damaged"], unreadable: ["bad", "✗ Unreadable"] }[verdict] || ["wait", "Checked"];
    return h("span", { class: "st " + look[0] }, look[1]);
  }
  if (s === "done" && job.detail.restored) return h("span", { class: "st wait" }, "↩ Original restored");
  if (s === "done") return h("span", { class: "st ok" }, `✓ Verified −${Math.round(100 * (1 - job.output_size / job.source_size))}%`);
  // Kept for a good reason (the settings ask for it, or nothing is to be gained) is a good result and green; the check
  // mark stays with conversions. Kept because of something about the file the app cannot handle is a warning.
  if (s === "skipped") return h("span", { class: "st " + (job.kept_ok ? "kept" : "skip") }, "■ Kept original");
  if (s === "cancelled") return h("span", { class: "st wait" }, "■ Cancelled");
  return h("span", { class: "st bad" }, job.detail.needs_program_change ? "✗ Failed: needs a program change" : "✗ Failed");
}
// Warnings a job carries (a header that disagrees with the file, a fallback, a ceiling): shown wherever the job is.
const warningLine = (job) => ((job.detail.warnings || []).length
  ? h("div", { class: "warnline" }, "⚠ " + job.detail.warnings.map((w) => w.label).join(", ")) : null);
const warningBox = (d) => {
  const rows = (d.warnings || []).map((w) => h("div", {}, h("b", {}, w.label + ": "), w.text));
  if (d.needs_program_change) rows.unshift(h("div", {}, h("b", {}, "This result needs a change to the program. "), "It is on the Issues page, where the list can be exported and taken back to Claude."));
  return rows.length ? h("div", { class: "warnbox", role: "alert" }, rows) : null;
};

function conversion(job, settings) {
  const src = job.detail.source;
  if (job.kind === "check") return `Health check, ${job.options.check_depth === "thorough" ? "thorough" : "quick"}${job.options.check_repair ? ", repair" : ""}`;
  const target = codecName(job.options.codec || (settings && settings.codec) || "hevc");
  return src ? `${codecName(src.codec)} → ${target} 10-bit` : `→ ${target} 10-bit`;
}
// The saving under a file in work: the real one once its encode has ended (detail.encoded), the samples' prediction before that.
function savingText(d) {
  if (d.encoded && typeof d.encoded.saving_pct === "number") return `real saving ${d.encoded.saving_pct}%`;
  return d.prediction ? `predicted saving ${d.prediction.predicted_saving_pct}%` : null;
}
function qualityText(job) {
  const d = job.detail;
  if (job.kind === "check") return "";
  if (d.result && d.result.video === "copied") return "video copied";
  if (d.result) return typeof d.result.vmaf_mean === "number" ? `VMAF ${d.result.vmaf_mean.toFixed(1)}` : "";
  if (d.prediction) return `est. ${d.prediction.sample_vmaf.toFixed(1)}`;
  // A finished file that was kept before a setting was chosen: the best its samples reached, or nothing to show.
  if (["done", "skipped", "failed", "cancelled"].includes(job.status)) return typeof d.sample_best === "number" ? `best sample ${d.sample_best.toFixed(1)}` : "–";
  return "pending";
}

// Nothing but the sign-in or setup form is shown until someone is signed in with a name and password of their own.
const gated = () => !state.me || state.me.must_change || state.me.needs_username;

// ---------- header ----------
const devMode = () => !!(state.status && state.status.settings.dev_mode);

// What the update notice and "Prepare for update" say, from the status answer.
const updateState = () => (state.status && state.status.update) || { notice: null, preparing: null, image: "" };

function renderHeader() {
  const st = state.status;
  // Files being worked on. Files that only stand in line for the encoder or for verification are not counted.
  const running = st ? st.active.filter(Boolean) : [];
  const active = running.filter((j) => !j.detail.waiting).length || running.length;
  const paused = st && st.settings.paused;
  const preparing = st ? updateState().preparing : null;
  const on = $("#onair");
  // Files whose work was frozen with their own Pause button. When that is every file at work, nothing is live.
  const held = st ? running.filter((j) => !j.detail.waiting && (st.paused || []).includes(j.id)).length : 0;
  const allHeld = active > 0 && held === active;
  $("#tally").classList.toggle("live", active > 0 && !allHeld);
  on.classList.toggle("live", active > 0 && !allHeld);
  const work = allHeld ? `${held} file${held > 1 ? "s" : ""} paused` : active ? `${active} in work${held ? `, ${held} paused` : ""}` : "";
  on.textContent = preparing ? (preparing.ready ? "Safe to update" : `Preparing for update · ${work || "finishing"}`) : work || (paused ? "Paused" : "Standby");
  document.querySelectorAll(".nav a").forEach((a) => {
    const current = a.dataset.view === state.view || (state.view === "files" && a.dataset.view === "library");   // the list of all files is a view of the Library
    a.classList.toggle("on", current);
    if (current) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  // Development mode (Settings > System) shows the Test bench tab. Off, the tab is hidden; tests and their results are kept.
  document.querySelector('.nav a[data-view="tests"]').hidden = !devMode();
  // Two counts beside the tab: errors in red, warnings in yellow. Each is left out when it is zero.
  const counts = st && state.me && !gated() ? st.issue_counts || { error: st.issues || 0, warning: 0 } : { error: 0, warning: 0 };
  for (const [id, n, what] of [["#issue-count", counts.error, "error"], ["#issue-warn-count", counts.warning, "warning"]]) {
    const badge = $(id);
    badge.hidden = !n;
    badge.textContent = n ? ` (${n})` : "";
    badge.title = n ? `${n} ${what}${n === 1 ? "" : "s"}` : "";
  }
  document.body.classList.toggle("signed-out", gated());
  const account = $("#account");
  account.hidden = !state.me;
  if (state.me && account.dataset.who !== `${state.me.username}/${state.me.role}/${gated()}`) {
    account.dataset.who = `${state.me.username}/${state.me.role}/${gated()}`;
    // Password and Sign out share one menu, so the header stays one line.
    account.replaceChildren(...[
      h("span", { class: "who" }, h("b", {}, state.me.username), h("span", { class: "msg" }, ROLE_NAME[state.me.role] || state.me.role)),
      menuButton("Account ▾", [
        gated() ? null : h("button", { type: "button", id: "account-password", onclick: () => passwordDialog() }, "Password"),
        h("button", { type: "button", id: "account-signout", onclick: guard(signOut) }, "Sign out")], { id: "account-menu", class: "quiet small" })].filter(Boolean));
  }
  const theme = st ? st.settings.theme : "system";
  if (theme === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", theme);
}

// ---------- queue view ----------
// A file in work: two lines. The first names the channel, the file, the five steps and the codec; the second has the
// percent, the bar, one line of what is happening (with speed, time left and the predicted saving) and the buttons.
// On a phone only the current step is shown and the buttons sit behind one menu button.
function programPanel(job, n, settings, paused) {
  const idx = STAGES.indexOf(job.status);
  const d = job.detail;
  const pct = Math.round(job.progress * 100);
  const src = d.source || {};
  const live = d.live || {};
  let eta = "";
  if ((job.status === "encoding" || job.status === "verifying") && live.speed > 0 && src.duration) {
    eta = "ETA " + clock((src.duration * (1 - job.progress)) / live.speed);
  }
  // Shown at once, then asked of the server: see drawnAhead().
  const hold = (what) => guard(() => drawnAhead((st) => { st.paused = what === "pause" ? [...(st.paused || []), job.id] : (st.paused || []).filter((id) => id !== job.id); },
    api(`/jobs/${job.id}/${what}`, "POST")));
  const encoder = d.prediction ? d.prediction.encoder.replace("_", " ").toUpperCase() : "";
  const codec = job.kind === "check" ? "Health check" : [codecName(job.options.codec || settings.codec) + " 10-bit", encoder].filter(Boolean).join(" · ");
  // Under the bar: where the step is in the file and the time left, then what is happening with speed and predicted saving.
  const position = positionText(job, src.duration);
  const figures = [paused ? null : live.fps ? `${Math.round(live.fps)} fps` : null,
    savingText(d)].filter(Boolean);
  const note = [job.message, ...figures].filter(Boolean).join(" · ");
  const buttons = (small) => [
    paused
      ? h("button", { need: "operator", type: "button", class: small, onclick: hold("resume") }, "Resume")
      : h("button", { need: "operator", type: "button", class: "quiet " + small, onclick: hold("pause"), title: "Freeze this file's work where it is. Other files carry on." }, "Pause"),
    h("button", { need: "operator", type: "button", class: "quiet " + small, onclick: guard(() => api(`/jobs/${job.id}/cancel`, "POST").then(refresh)) }, "Cancel"),
    h("button", { type: "button", class: "quiet " + small, onclick: () => showJob(job.id) }, "Details")];
  return h("section", { class: "panel program strip" + (paused ? " held" : "") },
    h("div", { class: "line" },
      h("span", { class: "label ch" }, `${job.kind === "test" ? "Test · " : ""}Channel ${n}`, paused ? h("span", { class: "heldtag" }, "Paused") : null),
      h("span", { class: "file mono", title: job.path }, againTag(job), base(job.path)),
      h("div", { class: "stages" }, STAGE_LABEL.map((name, i) => h("div", { class: "stage" + (i < idx ? " done" : i === idx ? " now" : "") }, name))),
      h("span", { class: "label accent codec" }, codec)),
    h("div", { class: "line2" },
      h("div", { class: "pct mono" }, pct, h("small", {}, "%")),
      h("div", { class: "seg", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": `${STAGE_LABEL[idx] || "Progress"} of ${base(job.path)}` }, h("i", { style: `width:${pct}%` })),
      h("div", { class: "actions wide" }, buttons("small")),
      menuButton("⋯", buttons(""), { wrap: "narrow", label: `Actions for ${base(job.path)}` }),
      h("div", { class: "under" },
        position || eta ? h("div", { class: "caps" }, h("span", { class: "pos" }, position), h("span", { class: "eta" }, paused ? "" : eta)) : null,
        h("div", { class: "sub", title: note }, h("em", {}, job.message), figures.length ? ` · ${figures.join(" · ")}` : ""))),
    paused ? h("div", { class: "msg heldnote" }, "This file is paused: its work is frozen where it stopped and carries on from there when resumed. It keeps its place, so files behind it at the same step wait. Restarting the app ends the pause and the file starts again.") : null,
    warningLine(job));
}

// Files that have been analyzed and wait for the encoder, and encoded files that wait to be verified: one list each,
// side by side with Recently finished below the files in work. A list always has the height of its five lines (the most
// that wait at a step, worker.ENCODE_QUEUE and VERIFY_QUEUE), so nothing below it moves when a file joins or leaves.
// A click on a name opens the file's details.
const LINE_MAX = 5;
// A job that was queued again says so before its name, while it waits and while it runs (the owner's wish): "Retry" after
// someone pressed Retry, "App retry" when a pass of the app's own queued the file again (vc/recheck.py).
const AGAIN = { retry: ["Retry", "Queued again with Retry"], app: ["App retry", "Queued again by the app itself, after a fix that changes this file's result"],
  agent: ["Agent retry", "Queued again from outside with the monitoring key"] };
function againTag(job) {
  const said = AGAIN[job.again];
  return said && job.status !== "done" && job.status !== "skipped" && job.status !== "failed" && job.status !== "cancelled"
    ? h("span", { class: "tag again", title: said[1] }, said[0]) : null;
}

function lineList(what, title, jobs) {
  const rows = jobs.filter((job) => job.detail.waiting === what).sort((a, b) => a.id - b.id);
  return h("section", { class: "panel block linelist", id: `line-${what}` },
    h("div", { class: "between" }, h("span", { class: "label" }, `${title} · ${rows.length} of ${LINE_MAX}`)),
    h("div", { class: "linerows" }, rows.length ? rows.map((job) => h("div", { class: "linerow" },
      h("button", { type: "button", class: "file mono", title: base(job.path), "aria-label": `Details of ${base(job.path)}`, onclick: () => showJob(job.id) },
        job.kind === "test" ? h("span", { class: "tag" }, "Test") : null, againTag(job), base(job.path)),
      h("button", { need: "operator", type: "button", class: "linkbtn", "aria-label": `Cancel ${base(job.path)}`, onclick: guard(() => api(`/jobs/${job.id}/cancel`, "POST").then(refresh)) }, "Cancel")))
      : h("div", { class: "empty" }, "No file is waiting")));
}

function gauge(label, value, pct) {
  return h("div", { class: "gauge" },
    h("div", { class: "between" }, h("span", { class: "label", style: "color:var(--text)" }, label), h("span", { class: "mono", style: "font-size:13px" }, value)),
    h("div", { class: "track" }, h("i", { style: `width:${Math.max(0, Math.min(100, pct || 0))}%` })));
}

const CPU_SAVE_AFTER = 900;  // ms the Max CPU usage field waits after its last change before it saves

// ---------- system panel ----------
// Colours are assigned in this order, which is the order the palette was validated in. The decoder line is
// also dashed, so it does not depend on telling its yellow from the encoder's orange.
const SERIES = [["gpu", "GPU", "var(--s1)"], ["enc", "Encoder", "var(--s2)"], ["cpu", "CPU", "var(--s3)"], ["dec", "Decoder", "var(--s4)", "5 3"]];
// The order of the hover box and of the bars above the graph: the processor first, then the card as the bars list it.
const READ_ORDER = ["cpu", "gpu", "dec", "enc"];
const inReadOrder = (series) => READ_ORDER.map((key) => series.find((s) => s[0] === key)).filter(Boolean);
const RANGES = [["2m", "2 min"], ["15m", "15 min"], ["1h", "1 h"]];
const AXIS = {  // where the time ruler's ticks sit, in seconds before now
  "2m": [[120, "-2:00"], [90, "-1:30"], [60, "-1:00"], [30, "-0:30"], [0, "now"]],
  "15m": [[900, "-15 min"], [600, "-10 min"], [300, "-5 min"], [0, "now"]],
  "1h": [[3600, "-60 min"], [2700, "-45"], [1800, "-30"], [900, "-15"], [0, "now"]],
};
const percent = (v) => (v === null || v === undefined ? "n/a" : `${Math.round(v)}%`);
const timeOfDay = (t, seconds) => new Date(t * 1000).toLocaleTimeString([], seconds ? {} : { hour: "numeric", minute: "2-digit" });

function setRange(name) {
  state.sysRange = name;
  localStorage.setItem("vc-range", name);
  state.sysHistory = null;
  refresh();
}

// Which stage changes get their name written above the chart, and where. Every change has its line; a name is
// written only where it has room. A name stands right of its line, or left of it when it would run past the chart's
// right edge. Each name's whole width is held against the end of the name before it: holding only the lines apart
// let a name written to the left run into the one before it, written to the right.
const LABEL_CHAR = 6.6, LABEL_GAP = 6;   // px: one character of the 11 px fixed-width label, and the room between two names
function stageLabels(events, rightEdge) {
  const out = [];
  let end = -Infinity;
  for (const e of events) {
    const width = e.label.length * LABEL_CHAR, flip = e.at + 3 + width > rightEdge;
    const from = flip ? e.at - 3 - width : e.at + 3;
    if (from < end + LABEL_GAP) continue;
    out.push({ ...e, flip, from, to: from + width });
    end = from + width;
  }
  return out;
}

function timeline(history, shown) {
  // CPU, GPU, decoder and encoder on one 0 to 100% chart, with a mark wherever a job changed stage.
  const W = state.chartW || 320, H = 196, left = 34, right = 6, top = 22, bottom = 22;
  const pw = W - left - right, ph = H - top - bottom, span = history.seconds, now = Date.now() / 1000;
  const x = (t) => left + pw * Math.max(0, Math.min(1, 1 - (now - t) / span)), y = (v) => top + ph - ph * Math.max(0, Math.min(100, v)) / 100;
  const chart = svg("svg", { class: "chart timeline", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `${inReadOrder(shown).map((s) => s[1]).join(", ")} load over the last ${RANGES.find((r) => r[0] === history.range)[1]}` });
  for (const p of [0, 25, 50, 75, 100]) {
    chart.append(svg("line", { x1: left, x2: left + pw, y1: y(p), y2: y(p), class: p ? "grid" : "grid base" }),
      svg("text", { x: left - 6, y: y(p) + 3.5, "text-anchor": "end", class: "tick" }, `${p}%`));
  }
  for (const [ago, label] of AXIS[history.range]) {
    const tx = left + pw * (1 - ago / span);
    chart.append(svg("line", { x1: tx, x2: tx, y1: top + ph, y2: top + ph + 4, class: "grid base" }),
      svg("text", { x: tx, y: H - 5, "text-anchor": ago ? "middle" : "end", class: "tick" }, label));
  }
  for (const e of history.events) chart.append(svg("line", { x1: x(e.t), x2: x(e.t), y1: top - 6, y2: top + ph, class: "event" }));
  for (const l of stageLabels(history.events.map((e) => ({ at: x(e.t), label: e.label })), left + pw)) {
    chart.append(svg("text", { x: l.flip ? l.at - 3 : l.at + 3, y: top - 9, "text-anchor": l.flip ? "end" : "start", class: "tick event-label", "data-from": l.from.toFixed(1), "data-to": l.to.toFixed(1) }, l.label));
  }
  for (const [key, , color, dash] of [...shown].reverse()) {  // drawn so the first series ends up on top
    let run = [];
    const flush = () => { if (run.length > 1) chart.append(svg("polyline", { points: run.join(" "), fill: "none", stroke: color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-dasharray": dash || null })); run = []; };
    for (const p of history.points) {
      if (p[key] === null || p[key] === undefined) flush(); else run.push(`${x(p.t).toFixed(1)},${y(p[key]).toFixed(1)}`);
    }
    flush();
  }
  const cross = svg("line", { y1: top, y2: top + ph, class: "cross", visibility: "hidden" });
  const tip = h("div", { class: "tip", hidden: true });
  const point = (fraction) => {
    const t = now - span * (1 - fraction);
    let best = null;
    for (const p of history.points) if (!best || Math.abs(p.t - t) < Math.abs(best.t - t)) best = p;
    if (!best) return;
    const near = history.events.filter((e) => Math.abs(e.t - best.t) <= span / 30);
    cross.setAttribute("x1", x(best.t)); cross.setAttribute("x2", x(best.t)); cross.setAttribute("visibility", "visible");
    tip.replaceChildren(h("b", {}, timeOfDay(best.t, span <= 3600)),
      ...inReadOrder(shown).map(([key, name, color]) => h("div", { class: "tiprow" }, h("i", { style: `background:${color}` }), h("span", {}, name), h("span", { class: "mono" }, percent(best[key])))),
      ...near.map((e) => h("div", { class: "msg" }, `${e.job ? `Job ${e.job}: ` : ""}${e.label}`)));
    tip.hidden = false;
    tip.style.left = `${Math.min(W - 176, Math.max(0, x(best.t) + 10))}px`;
    tip.style.top = `${top + 4}px`;
  };
  chart.append(cross, svg("rect", { x: left, y: top, width: pw, height: ph, fill: "transparent",
    onmousemove: (e) => { const box = chart.getBoundingClientRect(); state.sysHover = (e.clientX - box.left - left) / pw; point(state.sysHover); },
    onmouseleave: () => { state.sysHover = null; tip.hidden = true; cross.setAttribute("visibility", "hidden"); } }));
  if (state.sysHover !== null && state.sysHover !== undefined) point(state.sysHover);  // a redraw keeps the reading under the pointer
  return [h("div", { class: "chartbox timelinebox" }, chart, tip)];
}

const foldArrow = (open) => svg("svg", { class: "foldarrow", "aria-hidden": "true", width: 12, height: 12, viewBox: "0 0 12 12" },
  svg("path", { d: open ? "M2 4l4 4 4-4" : "M4 2l4 4-4 4", fill: "none", stroke: "currentColor", "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round" }));

// Memory: one bar, and the four lines of its breakdown in a box while the pointer or the keyboard is on the bar. A tap
// opens and closes the box on a touch screen, which has no pointer to rest on it. (Until 0.20.0 the heading also folded
// the same lines out below the bar.)
let memTouched = 0;
function memoryPanel(sys) {
  const m = sys.memory, gb = (b) => `${(b / 1073741824).toFixed(1)} GB`;
  if (!m || !m.total) return null;
  const parts = [["This app", m.app, "var(--s1)"], ["ZFS cache", m.zfs_cache, "var(--s3)"], [m.app === null && m.zfs_cache === null ? "In use" : "Everything else", m.other, "var(--s-other)"]]
    .filter((p) => p[1] !== null && p[1] !== undefined);
  const lines = () => [...parts.map(([name, v, color]) => h("div", {}, h("i", { style: `background:${color}` }), h("span", {}, name), h("span", { class: "mono" }, gb(v)))),
    h("div", {}, h("i", { class: "free" }), h("span", {}, "Free"), h("span", { class: "mono" }, gb(m.free)))];
  const tip = h("div", { class: "tip memtip", id: "memory-breakdown", hidden: !state.memHover }, h("b", {}, `${gb(m.total)} installed`), h("div", { class: "legend" }, lines()));
  const show = (on) => () => { state.memHover = on; tip.hidden = !on; };
  // A tap also sends the mouse's events after its own (enter, then leave): those must not close what the tap opened.
  const byMouse = (on) => () => { if (Date.now() - memTouched > 800) show(on)(); };
  return h("div", { class: "gauge membox" },
    h("div", { class: "between" }, h("span", { class: "label", style: "color:var(--text)" }, "Memory"), h("span", { class: "mono", style: "font-size:13px" }, gb(m.total))),
    h("div", { class: "stack", id: "memory-bar", tabindex: 0, role: "img", "aria-label": `Memory: ${parts.map((p) => `${p[0]} ${gb(p[1])}`).join(", ")}, free ${gb(m.free)}, ${gb(m.total)} installed`,
      onmouseenter: byMouse(true), onmouseleave: byMouse(false), onfocus: show(true), onblur: show(false),
      onpointerup: (e) => { if (e.pointerType !== "mouse") { memTouched = Date.now(); show(tip.hidden)(); } } },
      parts.map(([, v, color]) => h("i", { style: `width:${Math.max(0.6, 100 * v / m.total).toFixed(2)}%;background:${color}` }))),
    tip);
}

function sidePanel(st) {
  const sys = st.system || { gpus: st.gpus, history: [], events: [] };
  const gpu = sys.gpus[0];
  const range = state.sysRange || "2m";
  const history = range !== "2m" && state.sysHistory && state.sysHistory.range === range ? state.sysHistory
    : { range: "2m", seconds: 120, points: sys.history || [], events: sys.events || [] };
  const current = { gpu: gpu ? gpu.load : null, enc: gpu ? gpu.encoder_load : null, cpu: sys.cpu, dec: gpu ? gpu.decoder_load : null };
  const shown = SERIES.filter(([key]) => current[key] !== null && current[key] !== undefined);
  // A bar in its line's colour of the chart; the name beside it says which line it is.
  const bar = (key) => {
    const found = shown.find((x) => x[0] === key);
    if (!found) return null;
    const [, name, color] = found;
    return h("div", { class: "seriesrow" }, h("span", { class: "label", style: "color:var(--text)" }, name),
      h("div", { class: "track" }, h("i", { style: `width:${Math.max(0, Math.min(100, current[key]))}%;background:${color}` })), h("span", { class: "mono" }, percent(current[key])));
  };
  const known = (v) => v !== null && v !== undefined;
  const pair = (...kids) => { const there = kids.filter(Boolean); return there.length ? h("div", { class: there.length > 1 ? "pair" : "pair one" }, there) : null; };
  const memory = memoryPanel(sys);
  // Top to bottom: the processor, memory beside the processor's temperature, then the graphics card, then the history
  // of the bars above. The history is always shown: the files in work beside this panel share its height, so a chart
  // that could be hidden would move everything below.
  const kids = [h("div", { class: "label" }, gpu ? `System · ${gpu.name}` : "System"),
    bar("cpu"),
    pair(memory, known(sys.cpu_temp_c) ? gauge("CPU temp", `${Math.round(sys.cpu_temp_c)} °C`, sys.cpu_temp_c) : null),
    bar("gpu"),
    pair(bar("dec"), bar("enc")),
    pair(gpu && gpu.mem_total_mb ? gauge("VRAM", `${(gpu.mem_used_mb / 1024).toFixed(1)} / ${(gpu.mem_total_mb / 1024).toFixed(0)} GB`, 100 * gpu.mem_used_mb / gpu.mem_total_mb) : null,
      gpu && known(gpu.temp_c) ? gauge("GPU temp", `${gpu.temp_c} °C`, gpu.temp_c) : null),
    gpu ? null : h("div", { class: "msg" }, "No GPU telemetry. Load and VRAM are reported for NVIDIA cards (nvidia-smi) and AMD cards (sysfs). Intel does not expose them here."),
    shown.length ? h("div", { class: "ranges", id: "chart-ranges" }, h("span", { class: "msg" }, "History"),
      RANGES.map(([name, label]) => h("button", { class: name === range ? "solid small" : "quiet small", "aria-pressed": name === range ? "true" : "false", onclick: () => setRange(name) }, label))) : null,
    ...(shown.length ? timeline(history, shown) : [])];
  const panel = h("aside", { class: "panel side" }, kids);
  requestAnimationFrame(() => {  // the chart is drawn in real pixels, so it follows the panel's width
    // A panel that a later redraw has already replaced measures 0 wide: acting on it would redraw again, and two
    // redraws within one frame would then chase each other without end.
    if (!panel.isConnected) return;
    const box = panel.querySelector(".timelinebox");
    if (box && Math.abs(box.clientWidth - (state.chartW || 320)) > 3) { state.chartW = box.clientWidth; render(); }
  });
  return panel;
}

// The last files that finished, on the Queue page: a file that ends within a second (a quick check of a file that
// cannot be opened) would otherwise never be seen there.
// The heading of one of the Queue page's two panels: an arrow and the name, which open and close the panel.
function queueFoldHead(key, name) {
  const open = state.queueOpen[key];
  return h("button", { type: "button", class: "foldhead", id: key + "-fold", "aria-expanded": open ? "true" : "false", "aria-controls": key + "-body",
    title: open ? `Hide ${name}` : `Show ${name}`, onclick: () => { setQueuePanel(key, !open); render(); } }, foldArrow(open), h("span", { class: "label" }, name));
}
function recentPanel() {
  const rows = state.recent || [], open = state.queueOpen.recent;
  // The third of the three lists below the files in work, always there and five lines high like the two beside it. On a
  // window narrower than a very wide screen the reason stands in its short form (History's second filter), the whole
  // sentence in the tooltip; app.css shows the one or the other.
  return h("section", { class: "panel block recent" + (open ? "" : " closed"), id: "recent" },
    h("div", { class: "between" }, queueFoldHead("recent", "Recently finished"), h("a", { href: "#history", class: "msg" }, "All of History")),
    !state.queueOpen.recent ? null : h("div", { class: "recentlist", id: "recent-body" }, rows.length ? rows.map((job) => h("button", { type: "button", class: "recentrow", onclick: () => showJob(job.id), "aria-label": `Details of ${base(job.path)}` },
      h("span", { class: "file mono", title: base(job.path) }, job.kind === "check" ? h("span", { class: "tag" }, "Check") : null, base(job.path)),
      h("span", { class: "result" }, statusCell(job), job.status !== "done" || job.kind === "check"
        ? h("span", { class: "msg", title: job.message }, h("span", { class: "short" }, job.reason || job.message), h("span", { class: "full" }, job.message)) : null),
      h("span", { class: "msg when" }, job.finished ? timeOfDay(job.finished) : "")))
      : h("div", { class: "empty" }, "Nothing has finished yet.")));
}

// One click used to delete an entry, and one click a whole list: each asks first now, and says what goes with it.
const confirmRemove = (job) => confirm(`Remove job ${job.id} from History?\n\nThe entry goes with its scores and details. No video file is touched.`);
const confirmClearHistory = () => confirm(`Clear the whole History${state.jobsAll ? ` (${state.jobsAll.toLocaleString()} ${state.jobsAll === 1 ? "entry" : "entries"})` : ""}?\n\nEvery finished entry goes with its scores and details, and with them the buttons to view side by side and to put an original back. No video file is touched. This cannot be undone.`);
const confirmClearWaiting = (waiting) => confirm(`Take ${waiting ? `all ${waiting.toLocaleString()} waiting ${waiting === 1 ? "file" : "files"}` : "every waiting file"} out of the queue?\n\nFiles in work go on. No video file is touched; a watched folder queues its files again at its next scan.`);

// History on a phone: one entry below the other, each with its file name in full, its result, the time it finished and
// its sizes (or, where nothing was converted, the short reason). A tap opens the details, which hold everything else and
// Retry; Remove is offered on a wider screen only. The job number stays, as in every list.
const phone = window.matchMedia("(max-width:640px)");
phone.addEventListener("change", () => { if (state.view === "history" && !histRedraw()) render(); });
const shortDay = (ts) => new Date(ts * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
function jobCards(jobs) {
  return h("div", { class: "hcards", id: "hist-cards" }, jobs.map((job) => {
    const converted = job.status === "done" && job.output_size;
    const open = () => showJob(job.id);
    return h("div", { class: "hcard click", role: "button", tabindex: 0, onclick: open, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } } },
      h("div", { class: "hname" }, job.kind === "test" ? h("span", { class: "tag" }, "Test") : job.kind === "check" ? h("span", { class: "tag" }, "Check") : null, base(job.path)),
      h("div", { class: "hline" }, h("span", {}, statusCell(job)), h("span", { class: "msg finished", title: job.finished ? `Finished ${new Date(job.finished * 1000).toLocaleString()}` : null }, job.finished ? shortDay(job.finished) : "")),
      warningLine(job),
      h("div", { class: "hline" },
        h("span", { class: "hfacts", title: converted || job.kind === "check" ? null : job.message }, converted ? `${bytes(job.source_size)} → ${bytes(job.output_size)}` : job.status === "done" ? bytes(job.source_size) : job.reason || job.message || bytes(job.source_size)),
        h("span", { class: "hfacts jobno" }, `Job ${job.id}`)));
  }));
}

// History's table. (The Queue page lists waiting files in its own table, rundownTable below.)
function jobTable(jobs, settings) {
  if (!jobs.length) return h("div", { class: "empty" }, "Nothing has finished yet.");
  if (phone.matches) return jobCards(jobs);
  // The first column is the job number, the one the details, the Issues page, the log and the exports name an entry by.
  // It stands where the place in the list stood until 0.18.0: one number for an entry, the same on every page.
  const rows = jobs.map((job) => h("tr", { class: "click", onclick: () => showJob(job.id) },
    h("td", { class: "mono jobno", style: "font-size:13px" }, job.id),
    h("td", { class: "name" }, job.kind === "test" ? h("span", { class: "tag" }, "Test") : job.kind === "check" ? h("span", { class: "tag" }, "Check") : null, base(job.path)),
    h("td", {}, conversion(job, settings)),
    h("td", { class: "mono", style: "font-size:13px" }, qualityText(job)),
    h("td", { class: "mono", style: "font-size:13px;white-space:nowrap" }, job.status === "done" && job.output_size ? `${bytes(job.source_size)} → ${bytes(job.output_size)}` : bytes(job.source_size)),
    h("td", {}, statusCell(job), warningLine(job), job.status !== "done" || job.kind === "check" ? h("div", { class: "msg", style: "max-width:340px" }, job.message) : null),
    h("td", { class: "mono finished", style: "font-size:13px;white-space:nowrap", title: job.finished ? `Finished ${new Date(job.finished * 1000).toLocaleString()}` : null }, finishedAt(job)),
    h("td", {}, h("div", { class: "actions rowbtns" },
      // No Retry on a converted file: the file at that place is the app's own output, and a Retry would clear the entry's
      // scores and the original's date on record. The details offer it once the original is back.
      job.kind === "convert" && job.status === "done" ? null :
      h("button", { need: "operator", class: "quiet small", onclick: guard((e) => { e.stopPropagation(); return api(`/jobs/${job.id}/retry`, "POST").then(() => { state.issues = null; toast("Next in line."); return refresh(); }); }) }, "Retry"),
      h("button", { need: "operator", class: "quiet small", "aria-label": "Remove from history", onclick: guard((e) => { e.stopPropagation(); if (!confirmRemove(job)) return null; return api(`/jobs/${job.id}`, "DELETE").then(refresh); }) }, "Remove")))));
  return h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, ["Job", "File", "Conversion", "Quality", "Size", "Status", "Finished", ""].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, rows)));
}
// When a History entry ended, on the row itself: the date and the time of day, so no entry has to be opened for it.
// An entry that never ran (cancelled while it waited) has no such time.
function finishedAt(job) {
  return job.finished ? new Date(job.finished * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
}

const icon = (d) => svg("svg", { "aria-hidden": "true", width: 16, height: 16, viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": 2 }, svg("path", { d }));
const ICON_TOP = "M3 2.5h10M8 14V6M4.5 9.5 8 6l3.5 3.5", ICON_BOTTOM = "M3 13.5h10M8 2v8M4.5 6.5 8 10l3.5-3.5";
// The folder a file lies in, without the location it belongs to: "TV / Night Train / Season 01".
function folderOf(path) {
  const dir = path.slice(0, path.lastIndexOf("/"));
  const root = places().map((p) => p.path.replace(/\/$/, "")).filter((r) => dir === r || dir.startsWith(r + "/")).sort((a, b) => b.length - a.length)[0];
  return (root === undefined ? dir : dir.slice(root.length)).split("/").filter(Boolean).join(" / ") || "/";
}

// The Rundown: the files that have not started, in the order they will be taken. Conversions and health checks stand
// in the same line. Each row can be started on its own while the queue is paused, moved to the top or the bottom
// of the line, and cancelled. On a phone the row's buttons sit behind one menu button.
function rundownTable(jobs, st) {
  if (!jobs.length) return h("div", { class: "empty" }, "No file is waiting. Add files or folders to begin.");
  const settings = st.settings, preparing = updateState().preparing;
  const first = (state.pageAt.queue || 0) * state.pageSize;
  const act = (job, what, body, said) => guard(async (e) => {
    e.stopPropagation();
    await api(`/jobs/${job.id}/${what}`, "POST", body);
    await refresh();
    if (said) toast(said);
  });
  const rows = jobs.map((job, i) => {
    const name = base(job.path);
    const started = !!job.start_now;
    // Start is offered only while the queue is paused: with the queue running every waiting file starts by itself.
    const start = settings.paused && !preparing && !started
      ? (cls) => h("button", { need: "operator", type: "button", class: cls, title: "Start this file although the queue is paused. The rest of the queue stays paused.",
        onclick: act(job, "start", undefined, `${name} starts as soon as there is room. The rest of the queue stays paused.`) }, "Start") : () => null;
    const move = (to, label, d, cls, text) => h("button", { need: "operator", type: "button", class: cls, "aria-label": `${label}: ${name}`, title: label,
      disabled: job.id === (to === "top" ? state.jobsFirst : state.jobsLast), onclick: act(job, "move", { to }) }, text ? label : icon(d));
    const cancel = (cls) => h("button", { need: "operator", type: "button", class: cls, onclick: act(job, "cancel") }, "Cancel");
    return h("tr", { class: "click", "data-job": job.id, onclick: () => showJob(job.id) },
      h("td", { class: "mono", style: "font-size:13px" }, pad(first + i + 1)),
      h("td", { class: "name" }, job.kind === "test" ? h("span", { class: "tag" }, "Test") : job.kind === "check" ? h("span", { class: "tag", title: conversion(job, settings) }, "Check") : null, againTag(job), name),
      h("td", { class: "msg folder" }, folderOf(job.path)),
      h("td", { class: "mono", style: "font-size:13px;white-space:nowrap" }, bytes(job.source_size),
        // What similar earlier files saved, applied to this file's size: a rough figure, shown in either queue order.
        // A file whose header could not be read has no figure: its own job says what is wrong when its turn comes.
        job.estimate !== null && job.estimate !== undefined && !(job.facts && job.facts.error)
          ? h("div", { class: "msg estimate" }, job.facts && job.facts.skip ? "likely left untouched" : `possible savings ${bytes(job.estimate)}`) : null),
      h("td", {}, started ? h("span", { class: "st run" }, "▶ Starts next") : h("span", { class: "st wait" }, settings.paused ? "‖ Paused" : "○ Waiting")),
      h("td", {},
        h("div", { class: "actions wide rowacts" }, start("small"),
          move("top", "Move to the top of the queue", ICON_TOP, "quiet small iconbtn"), move("bottom", "Move to the bottom of the queue", ICON_BOTTOM, "quiet small iconbtn"),
          cancel("quiet small")),
        menuButton("⋯", [start(""), move("top", "Move to the top of the queue", ICON_TOP, "", true), move("bottom", "Move to the bottom of the queue", ICON_BOTTOM, "", true), cancel(""),
          h("button", { type: "button", onclick: (e) => { e.stopPropagation(); showJob(job.id); } }, "Details")], { wrap: "narrow", label: `Actions for ${name}` })));
  });
  return h("div", { class: "scroll" }, h("table", { class: "rundown" },
    h("thead", {}, h("tr", {}, ["#", "File", "Folder", "Size", "Status", ""].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, rows)));
}

// Standing warnings at the top of the Queue page. They stay for as long as their cause does.
function queueNotices(st) {
  const s = st.settings, out = [];
  // Shown until an Admin dismisses it. The dismissal is kept on the server and ends by itself when originals are kept again,
  // so the warning stands anew the next time deletion is turned on.
  if (s.output_mode === "replace" && !String(s.backup_dir || "").trim() && !st.no_backup_ack) {
    out.push(h("div", { class: "st bad notice", role: "alert" },
      h("b", {}, "Originals are deleted, not kept. "),
      "Output handling is \"Replace original\" and no backup folder is set, so each original is deleted once its new file has passed all checks. ",
      h("a", { href: "#settings/common" }, "Set a backup folder in Settings"), " to keep them. ",
      h("button", { need: "admin", id: "ack-no-backup", class: "quiet small", type: "button", title: "Hides this warning for everyone until a backup folder has been set and removed again, or Replace original has been switched off and on",
        onclick: guard(async () => { await api("/settings/acknowledge-no-backup", "POST"); await refresh(); toast("Warning dismissed. Originals are still deleted once their new file has passed all checks."); }) },
        "I understand, dismiss")));
  }
  if (st.pause) out.push(pauseNotice(st));
  if (st.low_space) {
    out.push(h("div", { class: "st bad notice", role: "alert" },
      h("b", {}, "The queue is on hold: low space. "),
      `${st.low_space.path} has ${bytes(st.low_space.free)} free, below your limit of ${bytes(st.low_space.limit)}. Files in work go on; no new file starts. The queue goes on by itself when there is room again. `,
      h("a", { href: "#settings/hardware" }, "Change the limit in Settings"), "."));
  }
  if (st.missing) {
    out.push(h("div", { class: "st bad notice", role: "alert" },
      h("b", {}, "The queue is on hold: a library folder is missing. "),
      `${st.missing.path} is missing or empty, as when its storage is not mounted. Files in work go on; no new file starts, and no file is marked as deleted. The queue goes on by itself when the folder is back.`));
  }
  out.push(...locationNotices());
  return [...updateNotices(st), ...out];
}

// Why the queue stands, when the app paused it at a serious error (red) or the monitoring agent asked for the pause
// (yellow). A pause somebody pressed has no notice: the Rundown's button says it. The text of an agent's reason is the
// sender's and is drawn as text.
function pauseNotice(st) {
  const p = st.pause, remote = p.by === "monitor";
  const when = new Date(p.at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const resume = guard(() => drawnAhead((now) => { now.settings.paused = false; now.pause = null; }, api("/settings", "PUT", { paused: false })));
  return h("div", { class: `st ${remote ? "skip" : "bad"} notice`, role: "alert", id: "pause-reason" },
    h("b", {}, remote ? "The queue was paused by the monitoring agent. " : "The queue was paused by the app: a serious error. "),
    h("span", { id: "pause-text" }, remote ? `Reason given: ${p.text}` : p.text), " ",
    h("span", { class: "msg" }, `Paused ${when}. Files in work go on; no new file starts until the queue is resumed. `,
      remote ? null : "Put right what the message names first, or the next file fails the same way. ",
      remote ? h("a", { href: "#settings/users" }, "The permission is under Settings > Users") : h("a", { href: "#settings/common" }, "This safeguard is under Settings > General"), "."),
    h("button", { need: "operator", type: "button", id: "pause-resume", class: "quiet small", onclick: resume }, "Resume queue"));
}

// "Prepare for update" as its button explains it, in one place for the Queue page and for Settings.
const PREPARE_TEXT = "Finishes the files being worked on now and starts no new ones. When it's safe to update, you'll see a message here with the install steps. Nothing is installed automatically, and you can cancel at any time.";
const prepareForUpdate = guard(async () => { await api("/update/prepare", "POST"); await refresh(); render(); toast("Preparing for update: no new file starts."); });
const cancelPrepare = guard(async () => { await api("/update/cancel", "POST"); await refresh(); render(); toast("Cancelled. The queue goes on as it was."); });
function installSteps(image) {
  const address = image || "ghcr.io/margucci/mediaconverter:latest";
  return h("ol", { class: "plain steps" },
    h("li", {}, "Fetch the new image: ", h("span", { class: "mono", id: "image-address" }, address), ". ",
      h("button", { type: "button", class: "quiet small copy", id: "copy-image-address", title: "Copy the image's address", onclick: () => copyText(address, "The address was copied.") }, "Copy URL")),
    h("li", {}, "Start the app again from it. On TrueNAS: open the app under Apps and choose Update, or Edit and Save to redeploy it. With Docker Compose: ", h("span", { class: "mono" }, "docker compose pull"), ", then ", h("span", { class: "mono" }, "docker compose up -d"), "."),
    h("li", {}, "Reload this page. The start ends the preparation, and the queue goes on by itself unless you had paused it before."));
}
// What changed in the versions that are newer than the one running, from their Highlights.
const whatChanged = (notice) => (notice.entries || []).map((e) => h("div", { class: "changes" },
  h("b", { class: "mono" }, `${e.version}${e.date ? ` · ${e.date}` : ""}`), h("ul", { class: "plain" }, (e.highlights || []).map((line) => h("li", {}, line)))));
// A fold on a page that is drawn again every two seconds: it is built anew each time, so whether it is open is
// kept here. Without that an opened fold closed by itself at the next refresh.
function keptFold(key, title, ...inside) {
  const open = state.foldOpen || (state.foldOpen = {});
  return h("details", { class: "more", id: "fold-" + key, open: !!open[key], ontoggle: (e) => { open[key] = e.target.open; } }, h("summary", {}, title), ...inside);
}
// On the Queue page. The state of a preparation is shown to everyone, since the queue stands still for everyone; the
// notice of a newer version and the buttons are for Admins.
function updateNotices(st) {
  const u = st.update || {}, out = [];
  const p = u.preparing, n = u.notice;
  if (p) {
    out.push(h("div", { class: "st notice update " + (p.ready ? "ok" : "skip"), role: "status", id: "prepare-state" },
      p.ready ? h("b", {}, "It is safe to update now. ") : h("b", {}, `Preparing for update: ${p.in_work} file${p.in_work === 1 ? "" : "s"} still in work. `),
      p.ready ? "No file is in work and none starts. " : "No new file starts. This message changes when the last file has finished. ",
      h("span", { class: "msg" }, `Turned on by ${p.by} at ${timeOfDay(p.at)}. `),
      h("button", { need: "admin", type: "button", id: "prepare-cancel", class: "quiet small", onclick: cancelPrepare }, "Cancel"),
      p.ready && can("admin") ? installSteps(u.image) : null));
  }
  if (n && can("admin")) {
    out.push(h("div", { class: "st notice update", role: "status", id: "update-notice" },
      h("b", {}, `Version ${n.latest} is available. `), h("span", { class: "plaintext" }, `This is version ${n.running}. Nothing is installed automatically. `),
      p ? null : h("button", { type: "button", id: "prepare-go", class: "small", onclick: prepareForUpdate }, "Prepare for update"),
      p ? null : h("div", { class: "msg", id: "prepare-explain" }, PREPARE_TEXT),
      (n.entries || []).length ? keptFold("notice-changes", "What changed", whatChanged(n)) : null,
      p && p.ready ? null : keptFold("notice-steps", "Install steps", installSteps(u.image))));
  }
  return out;
}

// When the queue will be done, behind the count in the Rundown's heading: "· Estimated 3D, 4H, 12M remaining · Done around Mar 9".
// The app works the figure out from the files that have finished and what it has stored about each waiting file
// (vc/eta.py). None while too few files have finished; while the queue is paused, the time left without the date.
// Only the count before it is coloured.
function finishParts(seconds) {
  const minutes = Math.max(1, Math.round(seconds / 60));
  const d = Math.floor(minutes / 1440), hrs = Math.floor((minutes % 1440) / 60), m = minutes % 60;
  return [d ? `${d.toLocaleString()}D` : "", d || hrs ? `${hrs}H` : "", `${m}M`].filter(Boolean).join(", ");
}
function queueFinish(st) {
  const f = st.finish;
  if (!f) return null;
  const hint = "A rough figure, from how long finished files of the same kind took. It follows the queue as files finish.";
  // A paused queue has time left and no day it ends on: the time is shown as worked out, and nothing counts down.
  if (st.settings.paused) {
    return f.seconds < 30 ? null : h("span", { class: "msg queuefinish", id: "rundown-finish", title: hint + " The queue is paused: this is the time it needs once it goes on." },
      ` · Estimated ${finishParts(f.seconds)} remaining`);
  }
  const done = f.at + f.seconds, left = done - (st.time || Date.now() / 1000);
  if (left < 30) return null;   // the last file is about to end: no figure is better than "0M"
  const around = doneAround(done, st.time || Date.now() / 1000);
  return h("span", { class: "msg queuefinish", id: "rundown-finish", title: hint },
    ` · Estimated ${finishParts(left)} remaining · Done around ${around}`);
}
// When the queue will be done, to the nearest hour, as the owner asked: the hour alone when that is today
// ("8 PM"), "tomorrow at 8 PM" the day after, and the date with the hour from then on ("Mar 5 at 8 PM").
// The day is read after the rounding, so 11:40 PM today is midnight tomorrow. Both times are seconds; the
// day and the hour are the browser's own. Where the clock has 24 hours the hour is written "20:00".
function doneAround(done, now, locale = []) {
  const at = new Date(done * 1000);
  at.setMinutes(at.getMinutes() >= 30 ? 60 : 0, 0, 0);   // 60 is the next full hour, also across midnight
  const midnight = (time) => { const d = new Date(time); d.setHours(0, 0, 0, 0); return d; };
  const days = Math.round((midnight(at) - midnight(now * 1000)) / 86400000);   // rounded: a day with a clock change is not 24 hours
  const twelve = new Intl.DateTimeFormat(locale, { hour: "numeric" }).resolvedOptions().hour12;
  const hour = at.toLocaleTimeString(locale, twelve ? { hour: "numeric" } : { hour: "2-digit", minute: "2-digit" });
  if (days <= 0) return hour;
  if (days === 1) return `tomorrow at ${hour}`;
  return `${at.toLocaleDateString(locale, { month: "short", day: "numeric" })} at ${hour}`;
}

const PLACES = [["verify", "Verify", "No file is being verified", ["verifying", "finalizing"]], ["encode", "Encode", "No file is being encoded", ["encoding"]],
  ["analyze", "Analyze", "No file is being analyzed", ["analyzing", "sampling"]]];
// The files in work by place, top to bottom: [{ key, title, none, jobs }]. Every file in work has one place.
function placesOf(working) {
  return PLACES.map(([key, title, none, statuses]) => ({ key, title, none, jobs: working.filter((job) => statuses.includes(job.status)) }));
}
function viewQueue() {
  const st = state.status;
  if (!st) return [h("div", { class: "panel empty" }, "Connecting…")];
  const active = st.active.filter(Boolean);
  // Three places that always stand, top to bottom: Verify, Encode, Analyze. A file in work has its card at the place of
  // its step; a place without a file is a dashed box that says so. Only one file encodes and one is verified at a time,
  // so the page keeps its height whatever is in work, and the three places share the height of the System panel beside
  // them. More files at one place (several analyzed at once, by setting) each get a card there, and the page grows.
  // "Channel N" is the card's place on the page, counted over the files in work.
  const working = active.filter((job) => !job.detail.waiting);
  const preparing = updateState().preparing;
  const why = preparing ? ": none starts while the app is prepared for an update" : st.settings.paused ? ": the queue is paused" : "";
  let channel = 0;
  const programs = placesOf(working).flatMap(({ key, title, none, jobs }) => (jobs.length
    ? jobs.map((job) => programPanel(job, ++channel, st.settings, (st.paused || []).includes(job.id)))
    : [h("section", { class: "panel program strip idle", id: `place-${key}` }, h("div", { class: "line" }, h("span", { class: "label ch" }, title), h("span", { class: "msg" }, none + (key === "analyze" ? why : ""))))]));
  const inLine = active.filter((job) => job.detail.waiting);
  const waiting = state.jobsTotal;
  return [
    ...queueNotices(st),
    h("div", { class: "row" }, h("div", { class: "worklist" }, programs), sidePanel(st)),
    // One row of three lists above the Rundown: the files that wait for a step, and the last ones that finished.
    h("div", { class: "trio", id: "lines" }, lineList("verify", "Waiting to be verified", inLine), lineList("encode", "Waiting to encode", inLine), recentPanel()),
    h("section", { class: "panel block", id: "rundown" },
      h("div", { class: "between" },
        // The count stands beside the name, in the style of the header's "3 in work", so it shows while the panel is closed.
        h("span", { class: "foldtitle" }, queueFoldHead("rundown", "Rundown"),
          h("span", { class: "onair" + (waiting ? " live" : ""), id: "rundown-title" }, `${waiting.toLocaleString()} in queue`),
          waiting ? queueFinish(st) : null),
        h("div", { class: "actions" },
          h("button", { need: "operator", class: st.settings.paused ? "solid" : "quiet", onclick: guard(() => { const to = !st.settings.paused; return drawnAhead((now) => { now.settings.paused = to; }, api("/settings", "PUT", { paused: to })); }) }, st.settings.paused ? "Resume queue" : "Pause queue"),
          h("button", { need: "operator", class: "quiet", onclick: guard(() => (confirmClearWaiting(waiting) ? api("/jobs/clear?which=queued", "POST").then(refresh) : null)) }, "Clear waiting"),
          h("button", { need: "operator", onclick: () => { location.hash = "library"; } }, "+ Add files or folders"))),
      state.queueOpen.rundown ? h("div", { id: "rundown-body" }, rundownTable(state.jobs, st), pager("queue")) : null),
  ];
}

// Pages of a job list. The list can hold thousands of files (a watch folder on a whole library), so the server
// sends one page and the total; the 2-second refresh fetches only the page on screen. The page size is remembered
// in this browser.
const PAGE_SIZES = [10, 25, 50, 100, 150, 200];
// History is narrowed and ordered by the server, over the whole list and not only the page on screen.
const histFilter = () => `name=${encodeURIComponent(state.hist.name.trim())}&status=${state.hist.status}&sub=${encodeURIComponent(state.hist.sub)}`;
const histQuery = () => `&${histFilter()}&sort=${state.hist.sort}`;
// The Queue page lists the files that have not started: the files in work have their cards above the list.
const jobsUrl = (view) => `/jobs?view=${view === "queue" ? "waiting" : view}&paged=1&limit=${state.pageSize}&offset=${(state.pageAt[view] || 0) * state.pageSize}${view === "history" ? histQuery() : ""}`;
async function loadJobs(view) {
  let found = await api(jobsUrl(view));
  const last = Math.max(0, Math.ceil(found.total / state.pageSize) - 1);
  if ((state.pageAt[view] || 0) > last) { state.pageAt[view] = last; found = await api(jobsUrl(view)); }   // the list got shorter
  if (state.view !== view) return;   // another page was opened meanwhile: its list is not this one
  state.jobs = found.items; state.jobsTotal = found.total; state.jobsAll = found.all === undefined ? found.total : found.all;
  state.jobsFirst = found.first; state.jobsLast = found.last;   // the ends of the whole line: the first row cannot move up, the last not down
  if (view === "history" && found.subs) {
    state.histSubs = found.subs;
    // A second filter that no entry of the chosen status carries any more is dropped, and the list fetched without it.
    if (state.hist.sub && ![...found.subs.warnings, ...found.subs.reasons].some((x) => x.key === state.hist.sub)) { state.hist.sub = ""; await loadJobs(view); }
  }
}
// `top` is History's second set above its list: the same controls, so a long page need not be scrolled to its end to turn it.
function pager(view, top = false) {
  const total = state.jobsTotal, size = state.pageSize, at = state.pageAt[view] || 0, pages = Math.max(1, Math.ceil(total / size));
  if (total <= PAGE_SIZES[0]) return null;   // fits on the smallest page: no controls
  if (top && pages < 2) return null;         // one page: nothing to turn above the list
  const go = guard(async (to) => { state.pageAt[view] = Math.max(0, Math.min(pages - 1, to)); await loadJobs(view); render(); });
  const btn = (label, name, to, off) => h("button", { type: "button", class: "quiet small" + (/^(First|Last)/.test(name) ? " ends" : ""), "aria-label": name, disabled: off, onclick: () => go(to) }, label);
  const first = at * size + 1, lastShown = Math.min(total, (at + 1) * size);
  return h("nav", { class: "pager" + (top ? " top" : ""), "aria-label": top ? "Pages of this list, above it" : "Pages of this list" },
    h("span", { class: "msg" }, `${first.toLocaleString()} to ${lastShown.toLocaleString()} of ${total.toLocaleString()}`),
    // The page buttons only where there is more than one page; the page size can always be chosen.
    pages < 2 ? null : h("div", { class: "actions" },
      btn("« First", "First page", 0, at === 0), btn("‹ Previous", "Previous page", at - 1, at === 0),
      h("span", { class: "mono", "aria-current": "page" }, `Page ${(at + 1).toLocaleString()} of ${pages.toLocaleString()}`),
      btn("Next ›", "Next page", at + 1, at >= pages - 1), btn("Last »", "Last page", pages - 1, at >= pages - 1)),
    h("label", { class: "msg persize" }, "Per page ",
      h("select", { onchange: guard(async (e) => {
        const firstRow = at * state.pageSize;   // keep the first row on screen in view at the new size
        state.pageSize = Number(e.target.value); localStorage.setItem("vc-page-size", state.pageSize);
        state.pageAt[view] = Math.floor(firstRow / state.pageSize);
        e.target.blur(); await loadJobs(view); render();
      }) }, PAGE_SIZES.map((n) => h("option", { value: n, selected: n === size }, n)))));
}

// ---------- history ----------
const HIST_STATUS = [["", "All statuses"], ["done", "Converted or checked"], ["skipped", "Kept original"], ["failed", "Failed"], ["cancelled", "Cancelled"]];
const HIST_SORT = [["", "Newest first"], ["status", "By status"]];
const histFiltered = () => Boolean(state.hist.name.trim() || state.hist.status || state.hist.sub);
// The second filter: the warnings that occur for the chosen name and status, then the reasons, each with its count.
function histSubOptions() {
  const { warnings, reasons } = state.histSubs;
  const group = (label, rows) => (rows.length ? h("optgroup", { label }, rows.map((x) => h("option", { value: x.key, selected: state.hist.sub === x.key }, `${x.label} (${x.count.toLocaleString()})`))) : null);
  return [h("option", { value: "", selected: !state.hist.sub }, "All sub-statuses"), group("Warnings", warnings), group("Reasons", reasons)].filter(Boolean);
}
// "Clear these 17": only the entries the filters show, on every page.
async function histClearThese() {
  const n = state.jobsTotal;
  if (!confirm(`Clear ${n.toLocaleString()} ${n === 1 ? "entry" : "entries"} from History?\n\nOnly the entries that match the filters are cleared, on every page of the list. Each entry's details go with it, and with the details the buttons to view side by side and to download, delete or restore its original. An original in the backup folder stays there as a file.\n\nStatistics, the list of files already processed, learned settings and the Issues page are not changed.`)) return;
  const done = await api(`/jobs/clear?which=history&${histFilter()}`, "POST");
  toast(`${done.deleted.toLocaleString()} ${done.deleted === 1 ? "entry" : "entries"} cleared from History.`);
  state.hist.sub = "";
  await histApply();
}
const histCount = () => (histFiltered() ? `History · ${state.jobsTotal.toLocaleString()} of ${state.jobsAll.toLocaleString()} entries` : `History · ${state.jobsTotal.toLocaleString()} entr${state.jobsTotal === 1 ? "y" : "ies"}`);
// The list and its pager alone. The name box keeps the cursor while the list under it changes: the page's
// general redraw leaves a page alone while a box on it holds the cursor (see render()).
function historyList() {
  const st = state.status;
  return [pager("history", true), !state.jobs.length && histFiltered() ? h("div", { class: "empty" }, "No entry matches. Change the name, the status or the sub-status above.") : jobTable(state.jobs, st ? st.settings : null), pager("history")];
}
// Draws the list, the count and the "Show all" button in place. False when History is not on screen as a page.
function histRedraw() {
  const list = $("#hist-list"), count = $("#hist-count");
  if (state.view !== "history" || !list || !count || gated() || "gate" in main.dataset) return false;
  keepSelection(() => list.replaceChildren(...historyList().filter(Boolean))); count.textContent = histCount();
  const clear = $("#hist-clear-filter"), these = $("#hist-clear-these"), sub = $("#histSub");
  if (clear) clear.hidden = !histFiltered();
  if (these) { these.hidden = !histFiltered() || !state.jobsTotal; these.textContent = `Clear these ${state.jobsTotal.toLocaleString()}`; }
  if (sub && document.activeElement !== sub) sub.replaceChildren(...histSubOptions());   // not under an open list of choices
  return true;
}
let histTimer = null, histAsked = 0;
async function histApply() {
  const asked = ++histAsked;
  state.pageAt.history = 0;
  await loadJobs("history");
  if (asked !== histAsked || state.view !== "history") return;   // a newer request is on its way, or the page was left
  if (!histRedraw()) render();
}
function viewHistory() {
  const pick = (key, id, label, options) => h("label", { class: "msg" }, label + " ",
    h("select", { id, onchange: guard(async (e) => { state.hist[key] = e.target.value; await histApply(); }) },   // the cursor stays, so the arrow keys step on
      options.map(([value, text]) => h("option", { value, selected: state.hist[key] === value }, text))));
  return [h("section", { class: "panel block" },
    h("div", { class: "between" }, h("span", { class: "label", id: "hist-count" }, histCount()),
      h("button", { need: "operator", class: "quiet", onclick: guard(() => (confirmClearHistory() ? api("/jobs/clear?which=history", "POST").then(refresh) : null)) }, "Clear history")),
    h("div", { class: "filterbar histbar" },
      h("input", { id: "histName", type: "text", placeholder: "Filter by file or folder name, or job number", "aria-label": "Filter History by file or folder name, or by job number", value: state.hist.name,
        oninput: (e) => { state.hist.name = e.target.value; clearTimeout(histTimer); histTimer = setTimeout(guard(histApply), 250); } }),
      pick("status", "histStatus", "Status", HIST_STATUS),
      h("label", { class: "msg" }, "Sub-status ",
        h("select", { id: "histSub", title: "A warning an entry carries, or the reason for its result", onchange: guard(async (e) => { state.hist.sub = e.target.value; await histApply(); }) }, histSubOptions())),
      pick("sort", "histSort", "Sort", HIST_SORT),
      h("button", { type: "button", id: "hist-clear-filter", class: "quiet small", hidden: !histFiltered(),
        onclick: guard(async () => { state.hist.name = ""; state.hist.status = ""; state.hist.sub = ""; $("#histName").value = ""; $("#histStatus").value = ""; await histApply(); }) }, "Show all"),
      h("button", { need: "operator", type: "button", id: "hist-clear-these", class: "quiet small", hidden: !histFiltered() || !state.jobsTotal,
        title: "Clears only the entries that match the filters, on every page", onclick: guard(histClearThese) }, `Clear these ${state.jobsTotal.toLocaleString()}`)),
    h("div", { id: "hist-list" }, historyList()))];
}

// ---------- test bench ----------
const median = (xs) => { const s = [...xs].sort((a, b) => a - b); return s.length ? s[Math.floor(s.length / 2)] : null; };

function viewTests() {
  const t = state.tests;
  if (!t) return [h("div", { class: "panel empty" }, "Loading…")];
  const sel = t.selection;
  const tb = state.tb;
  const keep = (key) => (e) => { tb[key] = e.target.value; };
  const request = () => ({ paths: tb.paths, count: Math.max(1, Math.min(Number(tb.count) || 50, 500)),
    full_share: Math.max(0, Math.min(Number(tb.share) || 0, 100)), options: { codec: tb.codec } });
  // The preview belongs to one set of inputs and one scan. Anything else means it is fetched again.
  const wanted = JSON.stringify([request(), sel.scanned_at, sel.running]);
  if (can("operator") && !sel.running && tb.planFor !== wanted) {
    tb.planFor = wanted;
    api("/tests/plan", "POST", request()).then((found) => { if (tb.planFor === wanted) { tb.plan = found; tb.seed = found.seed; } })
      .catch((e) => { tb.plan = null; toast(`The preview failed: ${e.message}`); }).then(render);
  }
  const plan = sel.running ? null : tb.plan;
  const scanNow = guard(async () => { await api("/tests/scan", "POST", { paths: tb.paths }); toast("Scanning the folders."); refresh(); });
  const queueNow = guard(async () => {
    const done = await api("/tests/select", "POST", { ...request(), seed: tb.seed });
    tb.planFor = ""; toast(done.message); refresh();
  });
  const saving = (j) => (j.detail.result ? j.detail.result.saving_pct : j.detail.prediction ? j.detail.prediction.predicted_saving_pct : null);
  const vmaf = (j) => (j.detail.result ? j.detail.result.vmaf_mean : j.detail.prediction ? j.detail.prediction.sample_vmaf : null);
  const groups = {};
  // Summarized by what decides the conversion most: the first three traits of the combination.
  const kind = (j) => (j.options.test_group || "other").split(" · ").slice(0, 3).join(" · ");
  for (const j of t.jobs) if (j.status === "done") (groups[kind(j)] = groups[kind(j)] || []).push(j);
  const rows = t.jobs.map((j) => {
    const d = j.detail, p = d.prediction || {}, tm = d.timing || {};
    return h("tr", { class: "click", onclick: () => showJob(j.id) },
      h("td", { class: "name" }, base(j.path)),
      h("td", {}, j.options.test_group || "", j.options.test_extreme ? h("div", { class: "msg" }, j.options.test_extreme) : null,
        j.options.test_profile ? h("div", { class: "msg" }, `Profile: ${j.options.test_profile}${j.options.test_run ? ` · ${j.options.test_run}` : ""}`) : null),
      h("td", {}, p.encoder ? `${p.encoder} · ${p.config}` : ""),
      h("td", { class: "mono" }, p.q !== undefined ? p.q : ""),
      h("td", { class: "mono" }, vmaf(j) !== null ? vmaf(j).toFixed(1) : ""),
      h("td", { class: "mono" }, saving(j) !== null ? `${saving(j)}%${d.result ? "" : " est."}` : ""),
      h("td", { class: "mono" }, tm.encode_fps ? `${tm.encode_fps} fps` : tm.search_seconds ? `${tm.search_seconds}s search` : ""),
      h("td", {}, statusCell(j), warningLine(j), j.status !== "done" && j.message ? h("div", { class: "msg", style: "max-width:300px" }, j.message) : null));
  });
  return [
    h("section", { class: "panel block" },
      h("div", { class: "between" }, h("span", { class: "label" }, "Test bench"),
        h("div", { class: "actions" },
          h("button", { need: "admin", class: "quiet", onclick: () => profileDialog(false), title: "Paste a described test run: its goal, files and settings" }, "Import profile"),
          h("button", { need: "operator", onclick: scanNow, disabled: sel.running }, sel.running ? "Scanning…" : "Scan folders"))),
      h("div", { class: "msg", style: "padding:0 12px 12px" }, "A scan reads the header of every video file in the chosen folders and remembers it, so a later scan only reads files that are new or changed. The test set is then built from combinations of traits: every combination gets one test before any gets a second, and the rest follow how common each combination is. The largest file and the highest-bitrate file of each resolution are always included, so the bitrate the encoder needs can be measured where it is highest; tests encode with no bitrate limit in the way and record the average and peak they reach. Files the current settings would skip, HDR included, are left out. Originals are never modified and test outputs are deleted."),
      h("div", { class: "form" },
        h("div", { class: "field" }, h("span", { class: "label" }, "Folders to draw from"),
          tb.paths.length ? h("div", { class: "chips" }, tb.paths.map((p) => h("span", { class: "chip" }, p,
            h("button", { class: "quiet small", style: "min-height:0;padding:0 6px;border:0", "aria-label": `Remove ${p}`, onclick: () => { tb.paths = tb.paths.filter((x) => x !== p); render(); } }, "×"))))
            : h("span", { class: "mono", style: "font-size:13px" }, "Whole library"),
          h("div", { class: "actions" }, h("button", { class: "quiet small", onclick: () => { location.hash = "library"; } }, "Choose folders in Library"),
            tb.paths.length ? h("button", { class: "quiet small", onclick: () => { tb.paths = []; render(); } }, "Use whole library") : null),
          h("span", { class: "help" }, "In Library, tick the folders to sample and press Test selected folders.")),
        h("div", { class: "field" }, h("label", { class: "label", for: "tb-count" }, "Files to test"), h("input", { id: "tb-count", type: "number", min: 1, max: 500, value: tb.count, onchange: (e) => { tb.count = e.target.value; render(); } })),
        h("div", { class: "field" }, h("label", { class: "label", for: "tb-share" }, "Share run at full depth (%)"), h("input", { id: "tb-share", type: "number", min: 0, max: 100, step: 5, value: tb.share, onchange: (e) => { tb.share = e.target.value; render(); } }),
          h("span", { class: "help" }, "Full depth encodes and verifies the whole file, which is slow and needs temp space. The rest run on samples only. Full-depth tests are spread over different combinations.")),
        h("div", { class: "field" }, h("label", { class: "label", for: "tb-codec" }, "Codec"), h("select", { id: "tb-codec", onchange: (e) => { tb.codec = e.target.value; render(); } }, h("option", { value: "hevc", selected: tb.codec === "hevc" }, "HEVC"), h("option", { value: "av1", selected: tb.codec === "av1" }, "AV1")))),
      sel.message ? h("div", { class: "msg", style: "padding:0 12px 12px" }, sel.running && sel.pool ? `${sel.message} (${sel.probed.toLocaleString()} read)` : sel.message) : null),
    plan && !plan.files ? h("section", { class: "panel empty" }, "These folders have not been scanned yet. Press Scan folders to see what they hold.") : null,
    plan && plan.files ? h("section", { class: "panel block" },
      h("div", { class: "between" }, h("span", { class: "label" }, "Coverage of this test set"),
        h("button", { need: "operator", onclick: queueNow, disabled: !plan.picked }, `Queue ${plan.picked} test${plan.picked === 1 ? "" : "s"}`)),
      h("div", { class: "tiles" }, [
        ["Files scanned", plan.files.toLocaleString(), `${plan.usable.toLocaleString()} can be tested`],
        ["Combinations", plan.combinations.length.toLocaleString(), `${plan.covered.toLocaleString()} get a test`],
        ["Files in tested combinations", plan.usable ? `${Math.round(100 * plan.covered_files / plan.usable)}%` : "0%", `${plan.covered_files.toLocaleString()} of ${plan.usable.toLocaleString()}`],
        ["Full depth", plan.full.toLocaleString(), `${(plan.picked - plan.full).toLocaleString()} on samples only`],
        ["Largest and highest bitrate", (plan.extremes || 0).toLocaleString(), "per resolution, always included"],
      ].map(([k, v, note]) => tile(k, v, note))),
      Object.keys(plan.left_out).length ? h("div", { class: "msg", style: "padding:0 12px 12px" }, `Left out: ${Object.entries(plan.left_out).map(([why, n]) => `${n.toLocaleString()} ${why}`).join(", ")}.`) : null,
      h("details", { class: "fold", open: !!tb.showTraits, ontoggle: (e) => { tb.showTraits = e.target.open; } }, h("summary", {}, "By trait"),
        h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Trait", "Value", "Files", "Tests"].map((x) => h("th", { scope: "col" }, x)))),
          h("tbody", {}, plan.traits.flatMap((t) => t.values.map((v, i) => h("tr", {},
            h("td", {}, i ? "" : `${t.name}${t.in_combination ? "" : " (balanced only)"}`), h("td", {}, v.value), h("td", { class: "mono" }, v.files.toLocaleString()),
            h("td", { class: "mono" }, v.picked || h("span", { class: "msg" }, "none"))))))))),
      h("details", { class: "fold", open: !!tb.showCombos, ontoggle: (e) => { tb.showCombos = e.target.open; } }, h("summary", {}, `By combination · ${plan.combinations.length}`),
        h("div", { class: "scroll", style: "max-height:420px;overflow:auto" }, h("table", {}, h("thead", {}, h("tr", {}, ["Combination", "Files", "Size", "Tests", "Full depth"].map((x) => h("th", { scope: "col" }, x)))),
          h("tbody", {}, plan.combinations.map((c) => h("tr", {}, h("td", {}, c.combination), h("td", { class: "mono" }, c.files.toLocaleString()), h("td", { class: "mono" }, bytes(c.bytes)),
            h("td", { class: "mono" }, c.picked || h("span", { class: "msg" }, "none")), h("td", { class: "mono" }, c.full || "")))))))) : null,
    Object.keys(groups).length ? h("section", { class: "panel block" },
      h("div", { class: "between" }, h("span", { class: "label" }, "Results by kind of source")),
      h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Source", "Tests", "Median saving", "Median VMAF", "Median q"].map((x) => h("th", { scope: "col" }, x)))),
        h("tbody", {}, Object.entries(groups).sort(([a], [b]) => a.localeCompare(b)).map(([g, js]) => h("tr", {}, h("td", {}, g), h("td", { class: "mono" }, js.length),
          h("td", { class: "mono" }, `${median(js.map(saving).filter((v) => v !== null))}%`), h("td", { class: "mono" }, median(js.map(vmaf).filter((v) => v !== null))),
          h("td", { class: "mono" }, median(js.map((j) => (j.detail.prediction || {}).q).filter((v) => v !== undefined))))))))) : null,
    h("section", { class: "panel block" },
      h("div", { class: "between" }, h("span", { class: "label" }, `Tests · ${t.jobs.length}`),
        h("div", { class: "actions" },
          h("a", { class: "btn-link", href: "/api/tests/export", download: "mediaconverter-tests.json" }, "Export results (JSON)"),
          h("a", { class: "btn-link", href: "/api/tests/export?redact=true", download: "mediaconverter-tests-redacted.json", title: "File and folder names are replaced with codes and track titles are removed" }, "Export redacted"),
          h("button", { need: "operator", class: "quiet", onclick: guard(() => api("/tests/clear", "POST").then(refresh)) }, "Clear tests"))),
      t.jobs.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["File", "Source", "Chosen configuration", "q", "VMAF", "Saving", "Speed", "Status"].map((x) => h("th", { scope: "col" }, x)))), h("tbody", {}, rows)))
        : h("div", { class: "empty" }, "No tests yet.")),
  ];
}

// ---------- test profile import ----------
// A profile is text written outside the app (docs/test-profiles.md): a goal, the media to test and the settings to test it with.
// Pasting it shows what it would do; nothing is queued until Queue is pressed.
// One dialog for both: a test profile (Test bench) and an import list (Library). An import list is a profile whose
// verified outputs are kept in the output folder; from the Library they are kept whether or not the text says so.
function profileDialog(keep) {
  const what = keep ? "list" : "test profile";
  const box = h("textarea", { id: "profile-text", class: "mono profilebox", rows: 10, spellcheck: "false", "aria-label": keep ? "Import list" : "Test profile", placeholder: `Paste the ${what} here` });
  const out = h("div", { id: "profile-preview", "aria-live": "polite" });
  const preview = async () => {
    let p;
    try { p = await api("/tests/profile/preview", "POST", { text: box.value, keep }); }
    catch (e) { out.replaceChildren(h("div", { class: "st bad", style: "padding:10px 12px;margin-top:12px" }, e.message)); return; }
    const text = box.value;
    const queueNow = guard(async () => {
      const done = await api("/tests/profile/queue", "POST", { text, keep });
      $("#dialog").close(); toast(done.message); refresh();
    });
    out.replaceChildren(...[
      h("h3", { style: "margin:16px 0 4px" }, p.name),
      h("p", { class: "msg", style: "margin:0 0 10px" }, p.goal),
      kv([["Depth", p.depth !== "full" ? "Samples only" : p.keep ? "Full: every file is encoded and verified, and the verified output is kept"
        : "Full: every file is encoded and verified, then the output is discarded"],
        ...(p.keep ? [["Outputs kept in", p.keep.folder]] : []),
        ["Tests", `${p.tests} (${p.files.length} file${p.files.length === 1 ? "" : "s"} × ${p.runs.length} run${p.runs.length === 1 ? "" : "s"})`]]),
      h("div", { class: "label", style: "margin-top:12px" }, "Settings for these tests only"),
      h("div", { class: "checks one", style: "margin-top:6px" }, p.runs.map((r) => h("div", {},
        h("b", {}, r.label || "This run"), ": ", r.differs.length ? r.differs.map((d) => `${settingName(d.key)}: ${settingValue(d.key, d.to)} (yours: ${settingValue(d.key, d.from)})`).join("; ") : "the same as your settings"))),
      h("div", { class: "msg", style: "margin-top:6px" }, "Your saved settings are not changed. Tests never replace or change a file of the library."),
      p.keep ? h("div", { class: "msg", style: "margin-top:6px" }, "Each output goes into that folder under the same folders as its file has in the library" + (p.runs.length > 1 ? ", one folder for each run" : "")
        + ". An output of the same name from an earlier import of this list is replaced. The files are tests: they are not counted in Statistics and the originals stay where they are.") : null,
      p.keep && p.keep.problem ? h("div", { class: "st bad", style: "padding:10px 12px;margin-top:10px" }, p.keep.problem) : null,
      p.keep && p.keep.warning ? h("div", { class: "msg handnote" }, p.keep.warning) : null,
      p.by_hand.length ? h("div", { class: "msg handnote" }, h("b", {}, "Set by hand before you queue. "), "These belong to the whole app, so a profile cannot change them: ",
        p.by_hand.map((b) => `${b.name}: ${settingValue(b.key, b.to)}${b.differs ? ` (now ${settingValue(b.key, b.from)})` : " (already so)"}`).join("; "), ".") : null,
      h("div", { class: "label", style: "margin-top:12px" }, `Files found · ${p.files.length}`),
      p.files.length ? h("div", { class: "scroll", style: "max-height:240px;overflow:auto" }, h("table", {}, h("thead", {}, h("tr", {}, ["File", "Named", "Source", "Minutes"].map((x) => h("th", { scope: "col" }, x)))),
        h("tbody", {}, p.files.map((f) => h("tr", {}, h("td", { class: "name", title: f.path }, base(f.path)), h("td", {}, f.named), h("td", {}, f.about), h("td", { class: "mono" }, f.minutes))))))
        : h("div", { class: "empty" }, "None of the profile's media was found."),
      p.missing.length ? h("div", { style: "margin-top:10px" }, h("div", { class: "label" }, `Not found · ${p.missing.length}`),
        h("div", { class: "checks one", style: "margin-top:6px" }, p.missing.map((m) => h("div", { class: "no" }, `Entry ${m.entry} (${m.what}): ${m.reason}`)))) : null,
      p.skipped.length ? h("div", { style: "margin-top:10px" }, h("div", { class: "label" }, `Left out · ${p.skipped.length}`),
        h("div", { class: "checks one", style: "margin-top:6px" }, p.skipped.map((m) => h("div", { class: "no" }, `${base(m.path)}: ${m.reason}`)))) : null,
      p.too_many ? h("div", { class: "st bad", style: "padding:10px 12px;margin-top:10px" }, "That is more tests than one profile may queue (500).") : null,
      h("div", { class: "actions", style: "margin-top:14px" },
        h("button", { onclick: queueNow, disabled: !p.tests || p.too_many || !!(p.keep && p.keep.problem) }, `Queue ${p.tests} ${keep ? "file" : "test"}${p.tests === 1 ? "" : "s"}`))].filter(Boolean));
  };
  openDialog(h("h2", {}, keep ? "Import a list of files" : "Import a test profile"),
    h("p", { class: "msg" }, keep ? "Paste a list: a test profile that names files and the settings to encode them with. Every file is encoded and verified as a full test, and the verified outputs are kept in the output folder for you to look at. The originals are not changed. Preview shows what it would do. Nothing is queued until you press Queue."
      : "Paste a test profile: a description of a test run with its goal, the files to test and the settings to test them with. Preview shows what it would do. Nothing is queued until you press Queue."),
    box,
    h("div", { class: "actions", style: "margin-top:10px" }, h("button", { onclick: preview }, "Preview")),
    out);
  box.focus();
}

// ---------- job detail dialog ----------
// A first argument of the form { title, mono, actions, note } gives the window a header that stays in place while
// the rest scrolls: the title, the given buttons and Close. Without it, Close is at the end as before.
function openDialog(...children) {
  const body = $("#dialog-body");
  const first = children[0];
  const head = first && !first.nodeType && typeof first === "object" && !Array.isArray(first) && "title" in first ? children.shift() : null;
  const close = h("button", { type: "button", class: "quiet", onclick: () => $("#dialog").close() }, "Close");
  const rest = children.flat().filter((c) => c !== null && c !== undefined && c !== false);
  if (head) body.replaceChildren(
    h("div", { class: "dhead" },
      h("h2", { class: head.mono ? "mono" : null, title: head.title }, head.title),
      h("div", { class: "dacts" }, head.actions || [], close),
      head.note ? h("div", { class: "msg dnote" }, head.note) : null),
    ...rest);
  else body.replaceChildren(...rest, h("div", { class: "actions", style: "margin-top:18px;justify-content:flex-end" }, close));
  delete body.dataset.job;
  if (!$("#dialog").open) {
    $("#dialog").showModal();
    $("#dialog").scrollTop = 0;   // opening puts the focus on the first control, which can be the Close button at the very end
  }
}
const kv = (pairs) => h("div", { class: "kv" }, pairs.filter((p) => p[1] !== undefined && p[1] !== null && p[1] !== "").map(([k, v]) => h("div", {}, h("span", {}, k), String(v))));

// The setting of the attempt that made a finished job's output, when that was not the search's first choice; otherwise null.
// A job from 0.13.1 on records it (detail.used). For an older record it is read from the last attempt, its samples and the retry's own prediction.
function settingsUsed(job) {
  const d = job.detail || {}, first = d.prediction, tries = d.attempts || [], last = tries[tries.length - 1];
  if (!first || job.status !== "done" || tries.length < 2 || !last) return null;
  if (last.config === first.config && String(last.q) === String(first.q)) return null;
  if (d.used) return d.used;
  const used = { encoder: last.encoder, config: last.config, q: last.q, attempt: tries.length };
  const found = (d.search || []).filter((s) => s.config === last.config).flatMap((s) => s.trials || []).find((t) => String(t.q) === String(last.q));
  if (found) { used.sample_vmaf = found.vmaf; used.sample_p1 = found.p1; }
  return used;
}

const showJob = guard(async (id) => {
  const job = await api(`/jobs/${id}`);
  const d = job.detail;
  const src = d.source || {};
  // Top right: the side-by-side player. Greyed out with the reason where the two files cannot both be played; left out where nothing was converted.
  const pairing = job.compare || { state: "none" };
  // When the original cannot be played any more and the converted file can, the button plays that file by itself.
  // A kept original has the same button: it plays the original, the one file there is.
  const sideBySide = pairing.state === "none" ? null :
    h("button", { need: "operator", class: "small", id: "view-video", disabled: pairing.state !== "ready", title: pairing.single ? `Plays the converted file. ${pairing.why}` : null,
      ...(pairing.kept ? { title: `Plays the original, which was kept. ${pairing.why}` } : {}),
      onclick: () => { $("#dialog").close(); location.hash = `#compare/${job.id}`; } }, pairing.single ? "View video" : "View side by side");
  // Beside it: the original in the backup folder can be downloaded, put back or deleted. Offered only while it is there.
  const orig = job.original || { state: "none" };
  const again = () => showJob(job.id);
  const deleteOriginal = guard(async () => {
    if (!confirm(`Delete the original (${bytes(orig.size)}) from the backup folder for good?\n\nThe converted file stays where it is. After this the original cannot be restored, downloaded or played side by side, and the app cannot bring it back.`)) return;
    await api(`/jobs/${job.id}/original`, "DELETE");
    toast("Original deleted."); again();
  });
  const restoreOriginal = guard(async () => {
    if (!confirm(`Put the original back?\n\nThe original (${bytes(orig.size)}) is copied from the backup folder to where it was. Then the converted file${job.output_size ? ` (${bytes(job.output_size)})` : ""} is removed, and last the copy in the backup folder. The space this conversion saved is given up.\n\nThe file is not converted again by a watch folder or a plain add; only when you add it with "Include files that were already processed".`)) return;
    const r = await api(`/jobs/${job.id}/restore`, "POST");
    toast(r.state === "restored" ? "The original is back in the library." : "The original is being copied back. This window follows it.");
    again();
  });
  const origActions = orig.state !== "backup" ? [] : [
    h("a", { need: "operator", class: "btn small quiet", href: `/api/jobs/${job.id}/original`, download: base(job.path) }, "Download original"),
    h("button", { need: "admin", class: "small quiet", onclick: restoreOriginal }, "Restore original"),
    h("button", { need: "admin", class: "small quiet danger", onclick: deleteOriginal }, "Delete original")];
  const origNote = orig.restore_error ? orig.restore_error
    : orig.state === "restoring" ? `The original is being copied back: ${bytes(orig.done)} of ${bytes(orig.size)}. The backup and the converted file stay until the copy is complete.`
    : orig.state === "deleted" ? `The original was deleted from the backup folder on ${day(orig.when)}. Side by side is off; the converted file can still be played by itself.`
    : orig.state === "restored" ? `The original was put back in the library on ${day(orig.when)} and the converted file removed.` : null;
  if (orig.state === "restoring") setTimeout(() => { if ($("#dialog").open && $("#dialog-body").dataset.job === String(job.id)) again(); }, 2000);
  const pairNote = pairing.state === "unavailable" && can("operator") && !["deleted", "restored"].includes(orig.state) ? pairing.reason : null;
  // Retry, as on the History row: the file goes back in line although it was already processed. Offered for a file that
  // failed, was kept or was cancelled, and for a converted one only when its original is back in the library:
  // otherwise the file at that place is the app's own output.
  const retryable = ["failed", "skipped", "cancelled"].includes(job.status) || (job.status === "done" && orig.state === "restored");
  const retry = !retryable ? null : h("button", { need: "operator", id: "retry-job", class: "small quiet", onclick: guard(async () => {
    const again = await api(`/jobs/${job.id}/retry`, "POST");
    state.issues = null;   // its Issues entries were cleared with it: the list is read anew
    $("#dialog").close(); toast(again.issues_cleared ? `Next in line. ${again.issues_cleared === 1 ? "Its Issues entry was" : `Its ${again.issues_cleared} Issues entries were`} cleared.` : "Next in line."); refresh();
  }) }, "Retry");
  const head = { title: base(job.path), mono: true, actions: [sideBySide, ...origActions, retry], note: [pairNote, origNote].filter(Boolean).join(" ") || null };
  // The window opens with the result: four figures for a converted file, the reason for a file that was kept or failed.
  // Then the source and the settings used. Everything else is technical detail, folded, each with a one-line summary.
  const secs = (n) => (n >= 90 ? `${(n / 60).toFixed(1)} min` : `${Math.round(n)} s`);
  const mins = (n) => (n / 60 >= 10 ? Math.round(n / 60) : (n / 60).toFixed(1));
  const finishedBadly = ["failed", "skipped", "cancelled"].includes(job.status);
  // When the entry was added, started and finished, with the date: on top, so the record's time is seen without opening a fold.
  const times = [["Added", job.created], ["Started", job.started], ["Finished", job.finished]].filter(([, at]) => at);
  const parts = [head, h("div", { class: "msg" }, job.path),
    // The job number first: the log and the exports name an entry by it, so it can be told apart without its file name.
    h("div", { class: "msg mono", id: "job-times", style: "margin-top:4px;font-size:13px" }, h("b", { id: "job-number" }, `Job ${job.id}`),
      times.map(([name, at]) => ` · ${name} ${day(at)}`).join("")),
    h("div", { style: "margin-top:8px" }, statusCell(job), " ", finishedBadly ? null : h("span", { class: "msg" }, job.message)), warningBox(d)].filter(Boolean);
  const tm = d.timing || {}, res = d.result;
  if (res) {
    const copied = res.video === "copied";
    const target = res.target !== undefined && res.target !== null ? res.target : null, floor = res.floor !== undefined && res.floor !== null ? res.floor : null;
    const total = (tm.search_seconds || 0) + (tm.encode_seconds || 0) + (tm.verify_seconds || 0);
    const split = [tm.search_seconds ? `search ${mins(tm.search_seconds)}` : null, tm.encode_seconds ? `encode ${mins(tm.encode_seconds)}` : null, tm.verify_seconds ? `verify ${mins(tm.verify_seconds)}` : null].filter(Boolean).join(" · ");
    const fig = (label, value, note, cls) => h("div", { class: "fig" }, h("span", { class: "label" }, label), h("b", { class: "mono" + (cls ? " " + cls : "") }, value), note ? h("span", { class: "msg" }, note) : null);
    const kept = job.kind === "test" && !job.output_path;
    parts.push(h("div", { class: "figs", id: "result-figures" },
      fig("Size", job.output_size ? `${bytes(job.source_size)} → ${bytes(job.output_size)}` : bytes(job.source_size), `${res.saving_pct}% smaller${kept ? ", output discarded (a test)" : ""}`, "ok"),
      copied ? fig("Video", "copied", "not encoded again: only the audio saved space, so the picture is the source's, packet for packet")
        : fig("VMAF mean", res.vmaf_mean, target !== null ? `target ${target}` : null),
      copied ? fig("Audio", "converted", "checked track by track")
        : fig("VMAF 1% low", res.vmaf_p1, floor !== null ? `floor ${floor}` : null),
      fig("Time", total ? secs(total) : "n/a", split ? `${split} min` : null)));
    // The colours against the source's, which the quality score does not read. Shown as recorded: nothing is decided by it yet.
    if (d.colour && d.colour.blue_db !== undefined) parts.push(h("div", { class: "msg", id: "colour-figures",
      title: "How close the two colour planes of the new file are to the original's, in decibels: higher is closer. The quality score reads brightness only, so this is measured beside it. Recorded only: no file is kept or failed for it yet." },
      `Colour, recorded only: blue ${d.colour.blue_db} dB, red ${d.colour.red_db} dB, lowest 1% of pictures ${d.colour.low_db} dB`));
    if (res.a_conversion_would_have) parts.push(h("div", { class: "msg" }, `A conversion would have: ${res.a_conversion_would_have}`));
    if (job.output_path) parts.push(h("div", { class: "msg outpath" }, "Output: ", h("span", { class: "mono" }, job.output_path)));
  } else if (finishedBadly) {
    const why = { failed: "Why it failed", skipped: "Why the original was kept", cancelled: "Cancelled" }[job.status];
    parts.push(h("div", { class: "reason " + (job.status === "failed" ? "bad" : job.kept_ok ? "good" : "kept"), id: "result-reason" }, h("span", { class: "label" }, why), h("div", {}, job.message || "No reason was recorded.")));
  }
  // Health checks: the report is the result, so it is shown open.
  const healthNodes = (report) => {
    const list = (name, items) => (items && items.length ? [h("div", { class: "label", style: "margin-top:8px" }, name),
      h("div", { class: "checks one" }, items.map((e) => h("div", { class: name === "Minor notes" ? "ok" : "no" }, `${e.count > 1 ? `${e.count} × ` : ""}${e.message}${e.near !== null && e.near !== undefined ? ` (first near ${clock(e.near)})` : ""}`)))] : []);
    return [h("div", { class: "msg" }, report.summary), ...list("Damaged data", report.damage), ...list("Timestamp faults", report.timestamps), ...list("Minor notes", report.notes)];
  };
  if (job.kind === "check" && d.health) parts.push(h("h3", {}, `File health · ${d.health.depth} check`), ...healthNodes(d.health));
  if (d.source) {
    parts.push(h("h3", {}, "Source"), kv([["Video", `${codecName(src.codec)} ${src.width}×${src.height} ${src.bit_depth}-bit` + turnedNote(src)], ["Frame rate", src.fps], ["Video bitrate", (src.video_bitrate_stated ? `${mbps(src.video_bitrate)}, worked out from the file size (the file states ${mbps(src.video_bitrate_stated)}, more than it can hold)` : mbps(src.video_bitrate))
        + (src.video_bitrate_measured ? `; measured while the whole file was read: ${mbps(src.video_bitrate_measured)}` : "")],
      ["Dynamic range", (src.hdr || "").toUpperCase()], ["Content", d.content ? d.content.replace("_", " ") + (d.classification ? ` (${d.classification.rule ? d.classification.rule + "; " : ""}flat ratio ${d.classification.flat_ratio}${d.classification.held_ratio !== undefined ? `, held frames ${d.classification.held_ratio}` : ""})` : "") : ""], ["Size", bytes(job.source_size)],
      ["Tracks", `${src.audio_tracks} audio, ${src.subtitle_tracks} subtitle, ${src.attachments} attachments, ${src.chapters} chapters`]]));
  }
  const stepNote = d.quality_step ? `steps of ${d.quality_step.step}: ${d.quality_step.test}` : "";
  const limitNote = d.rate_limit ? (d.rate_limit.measuring ? `${d.rate_limit.max_mbps} Mb/s, level chosen by the encoder (Test bench: high enough not to interfere)` : `${d.rate_limit.max_mbps} Mb/s, HEVC level ${d.rate_limit.level}`) : "";
  if (d.video_copy && d.video_copy.used) parts.push(h("h3", {}, "Settings used"), h("div", { class: "msg" }, d.video_copy.after_encode
    ? "The video was copied as it is and only the audio converted: the encoded video came out too large for the file to save enough, while the audio saved enough on its own."
    : "The video was copied as it is and only the audio converted: encoding the video again was predicted to make it no smaller, while the audio saved enough on its own."));
  else if (d.prediction) {
    // The settings that made the output. When a later attempt made it, these are that attempt's, and the search's first choice is named below them.
    const first = d.prediction, used = settingsUsed(job) || first;
    const size = (x) => (x.predicted_size ? bytes(x.predicted_size) : ""), saving = (x) => (x.predicted_saving_pct !== undefined && x.predicted_saving_pct !== null ? x.predicted_saving_pct + "%" : "");
    parts.push(h("h3", {}, "Settings used"), kv([["Encoder", used.encoder || first.encoder], ["Configuration", used.config],
      ["Quality parameter", used === first ? first.q : `${used.q} (attempt ${used.attempt})`], ["Stated bitrate maximum", limitNote],
      ["Sample VMAF", used.sample_vmaf], ["Sample 1% low", used.sample_p1], ["Predicted size", size(used)], ["Predicted saving", saving(used)],
      ["Encoded size", d.encoded && !(d.video_copy && d.video_copy.used) ? `${bytes(d.encoded.size)} (${d.encoded.saving_pct}% smaller than the source${d.encoded.attempt > 1 ? `, attempt ${d.encoded.attempt}` : ""})` : ""],
      ["Bitrate needed", d.bitrate_need ? `average ${d.bitrate_need.avg_mbps} Mb/s, highest second ${d.bitrate_need.peak_mbps} Mb/s (${d.bitrate_need.from})` : ""]]));
    if (used !== first) parts.push(h("div", { class: "msg", id: "first-choice" },
      `The search's first choice was ${first.config} at q ${first.q} (sample VMAF ${first.sample_vmaf}, 1% low ${first.sample_p1}, predicted ${size(first)}, ${saving(first)} saving). `
      + `The whole file missed the quality target at that setting, so the output was made on attempt ${used.attempt} with the settings above. Every attempt is listed under Encode attempts.`));
  }
  else if (limitNote) parts.push(h("h3", {}, "Encoder"), kv([["Stated bitrate maximum", limitNote]]));

  // Technical details: folded sections. "Open all" is remembered in this browser.
  const folds = [];
  const fold = (title, summary, nodes, open) => folds.push(h("details", { class: "fold dfold", open: open || localStorage.getItem("vc-details-open") === "1" ? "" : null },
    h("summary", {}, h("span", { class: "ftitle" }, title), h("span", { class: "fsum" }, summary || "")), h("div", { class: "fbody" }, nodes)));
  if (d.checks && d.checks.length) {
    const failed = d.checks.filter((c) => !c.ok);
    fold("Verification", failed.length ? `failed: ${failed.map((c) => c.name).join(", ")}` : `${d.checks.length} of ${d.checks.length} checks passed`,
      [h("div", { class: "checks" }, d.checks.map((c) => h("div", { class: c.ok ? "ok" : "no" }, `${c.name}: ${c.detail}`)))], failed.length > 0);
  }
  // A copy that was never made (the source hides pictures a copy would show) has no checks to list.
  if (d.video_copy && !d.video_copy.used && d.video_copy.tried === false) fold("Video copy", "not made; the file was encoded instead",
    [h("div", { class: "msg" }, `Only the audio was predicted to save space, but the video was not copied: ${d.video_copy.why}. The file was encoded in the normal way.`)]);
  else if (d.video_copy && !d.video_copy.used) fold("Video copy", "tried and set aside; the file was encoded instead",
    [h("div", { class: "msg" }, `Only the audio was predicted to save space, so the video was copied first. The copy did not pass its checks (${d.video_copy.why || "see below"}), so it was removed and the file encoded in the normal way.`),
      h("div", { class: "checks" }, (d.video_copy.checks || []).map((c) => h("div", { class: c.ok ? "ok" : "no" }, `${c.name}: ${c.detail}`)))]);
  if (d.lowest_moments && d.lowest_moments.moments && d.lowest_moments.moments.length) {
    const low = d.lowest_moments;
    fold("Lowest-scoring moments", `${low.moments.length} frame${low.moments.length === 1 ? "" : "s"}: ${low.moments.slice(0, 2).map((m) => `${clock(m.seconds)} at ${m.vmaf.toFixed(1)}`).join(", ")}`, [
      h("div", { class: "msg" }, `The ${low.moments.length === 1 ? "lowest-scoring frame" : `${low.moments.length} lowest-scoring frames`} of ${low.of === "every frame" ? "the file (every frame was scored)" : low.of}, lowest first and at least ${low.apart_seconds || 10} seconds apart: where to look first when you check the output by eye. Times are from the start of the file.`),
      h("div", { class: "checks one moments" }, low.moments.map((m) => h("div", {}, h("b", { class: "mono" }, clock(m.seconds)), ` VMAF ${m.vmaf.toFixed(1)} (frame ${m.frame.toLocaleString()})`)))]);
  }
  if ((d.search && d.search.length) || stepNote) {
    const search = d.search || [], trials = search.reduce((a, x) => a + (x.trials || []).length, 0);
    const method = tm.sample_method;
    fold("Quality search", `${trials} trial${trials === 1 ? "" : "s"}${d.prediction ? `, chose q ${d.prediction.q}` : ""}`, [
      stepNote ? h("div", { class: "msg" }, `Quality steps: ${stepNote}`) : null,
      search.length ? h("div", { class: "scroll" }, h("table", { style: "min-width:520px" },
        h("thead", {}, h("tr", {}, ["Configuration", "Trials (q: VMAF mean / 1% low)", "Result"].map((t) => h("th", { scope: "col" }, t)))),
        h("tbody", {}, search.map((x) => h("tr", {},
          h("td", {}, `${x.encoder} · ${x.config}`),
          h("td", { class: "mono", style: "font-size:12px" }, x.error ? (Array.isArray(x.error) ? x.error.join("\n") : String(x.error)) : (x.trials || []).map((t) => `${t.q}: ${t.vmaf}/${t.p1}${t.peak_mbps ? ` (peak ${t.peak_mbps} Mb/s)` : ""}`).join("   ")),
          h("td", {}, x.error ? "encoder error" : x.no_saving ? "stopped: too large to save space" : x.ceiling && !x.reached_target ? "stopped: encoder at its bitrate ceiling" : x.reached_target ? `q ${x.q}, ${bytes(x.sample_bytes)}${x.ceiling ? " (search ended at a bitrate ceiling)" : ""}` : "target not reached")))))) : null,
      method ? h("div", { class: "msg" }, method === "combined" ? "Samples were encoded as one stream and scored while it was produced (one process per trial)." : `Each sample was encoded and scored on its own (one process per sample)${d.sampling_fallback ? `: ${d.sampling_fallback}` : ""}.`) : null,
      d.colour_labels ? h("div", { class: "msg", id: "colour-labels" }, `The file's header and its pictures state different colour labels (${Object.entries(d.colour_labels).map(([name, x]) => `${COLOUR_LABEL[name] || name}: header ${x.header}, pictures ${x.pictures}`).join("; ")}). The encode kept the pictures' labels, so no picture data was converted.`) : null,
      d.rgb_label ? h("div", { class: "msg", id: "rgb-label" }, `The file's header calls its colours RGB, but its pictures are stored as ordinary video (${d.rgb_label.pix_fmt}). They were read and stored with the standard colour label for this picture size (${d.rgb_label.used}). No colour value was changed.`) : null,
      d.even_picture ? h("div", { class: "msg", id: "even-picture" }, `The picture is ${d.even_picture.source}. An encoder takes even sizes only, so a conversion is ${d.even_picture.output}: the last column or row of pixels is left out where the size is odd, and the quality is scored without it too.`) : null,
      d.samples_moved && d.samples_moved.length ? h("div", { class: "msg", id: "samples-moved" }, `The source stores no picture at ${d.samples_moved.length} sample place${d.samples_moved.length === 1 ? "" : "s"} (it holds one picture there), so each was cut at the nearest place with pictures: ${d.samples_moved.map((x) => `${clock(x.at)} ${x.to === null ? "left out, no place nearby" : `moved to ${clock(x.to)}`}`).join(", ")}.`) : null,
      d.samples_short && d.samples_short.length ? h("div", { class: "msg", id: "samples-short" }, `Samples that gave fewer pictures than they have packets, by their place in the file: ${d.samples_short.map((x) => `${clock(x.at)} (${x.scored} of ${x.packets})`).join(", ")}.`) : null,
      d.margin_missed ? h("div", { class: "msg" }, `No setting reached the target plus the sample margin of ${d.margin_missed.margin}. ${d.margin_missed.config} at q ${d.margin_missed.q} reached the target itself on the samples (VMAF ${d.margin_missed.sample_vmaf}, 1% low ${d.margin_missed.sample_p1}), so the file was encoded and the whole-file check decided.`) : null,
      d.extra_samples ? h("div", { class: "msg" }, `More samples before the encode: a long file and a close call (${d.extra_samples.reason}), so ${d.extra_samples.samples} more samples were scored first.`) : null,
      d.extra_samples ? h("div", { class: "checks one" }, (d.extra_samples.rounds || []).map((r) => h("div", { class: r.passed ? "ok" : "no" }, `q ${r.q}: VMAF ${r.vmaf}, 1% low ${r.p1}, ${r.passed ? "passed" : "missed"}`))) : null]);
  }
  const health = [job.kind !== "check" && d.health ? [`File health · ${d.health.depth} check`, d.health] : null, d.source_health ? ["Source health during conversion", d.source_health] : null].filter(Boolean);
  if (health.length || d.decode) {
    // "unknown" is no verdict (the source was decoded on the GPU, which reports no decoding errors): it is not put beside a real one.
    const verdicts = health.map(([, r]) => r.verdict && r.verdict !== "unknown" ? healthName(r.verdict) : null).filter(Boolean);
    fold("Source and file health", verdicts.length ? [...new Set(verdicts)].join(", ") : d.decode ? "how the file was decoded" : "", [
      ...health.flatMap(([title, report]) => [h("div", { class: "label", style: "margin-top:6px" }, title), ...healthNodes(report)]),
      d.decode ? h("div", { class: "label", style: "margin-top:10px" }, "Decoding") : null,
      d.decode ? kv([["Encode", d.decode.encode], ["Quality measurement", d.decode.measure], ["Self-test", d.decode.self_test]]) : null]);
  }
  const audio = [];
  if (d.audio_offer) audio.push(h("div", { class: "msg" }, `Re-encoding the lossless audio would save about ${bytes(d.audio_estimate.transparent.saved_bytes)} (${d.audio_estimate.transparent.saved_pct}% of the file). Set Audio to Automatic in Settings and retry to apply it.`));
  if (d.audio_note) audio.push(h("div", { class: "msg" }, d.audio_note));
  if (d.blocked_tracks && d.blocked_tracks.length) audio.push(h("div", { class: "label", style: "margin-top:6px" }, "Tracks an MKV file cannot hold"), h("div", { class: "checks one" },
    d.blocked_tracks.map((b) => h("div", { class: "no" }, `${b.name}: ${b.reason}`))),
    h("div", { class: "msg" }, d.dropped_tracks ? "Left out of the output, as chosen in Settings." : d.converted_tracks ? "Decoded and packed as FLAC, as chosen in Settings." : "The file was left as it is. Settings has a choice to convert such audio tracks or to leave such tracks out."));
  if (audio.length) fold("Audio and tracks", d.audio_offer ? "a saving is possible" : d.blocked_tracks && d.blocked_tracks.length ? `${d.blocked_tracks.length} track${d.blocked_tracks.length === 1 ? "" : "s"} an MKV file cannot hold` : "a note", audio);
  if (d.timing) {
    const rows = [];
    if (tm.search_seconds) {
      const enc = tm.search_encode_seconds, mea = tm.search_measure_seconds, known = enc + mea > 0;
      // With one process per trial the samples are encoded and measured at the same time, so there is no split to show.
      const split = tm.sample_method === "combined" ? `: ${secs(Math.max(enc, mea))} encoding samples and measuring them at the same time`
        : `: ${secs(enc)} encoding samples (${Math.round(100 * enc / (enc + mea))}%), ${secs(mea)} measuring them (${Math.round(100 * mea / (enc + mea))}%)`;
      rows.push(["Quality search", secs(tm.search_seconds) + (known ? split : "")]);
    }
    if (tm.wait_seconds) rows.push(["Waiting to encode", secs(tm.wait_seconds)]);
    if (tm.encode_seconds) rows.push(["Encode", secs(tm.encode_seconds) + (tm.encode_fps ? ` at ${tm.encode_fps} fps` : "")]);
    if (tm.verify_wait_seconds) rows.push(["Waiting to be verified", secs(tm.verify_wait_seconds)]);
    if (tm.verify_seconds) rows.push(["Verification", secs(tm.verify_seconds) + (tm.score_seconds ? `, of which ${secs(tm.score_seconds)} scoring the picture` : "")]);
    // Every step with when it ran and how busy the whole machine was meanwhile (steps of other files overlap).
    const steps = tm.steps || [], stepName = { search: "Quality search", audio_check: "Audio check", extra_samples: "More samples", encode: "Encode", score: "Quality scoring" };
    const pct = (v) => (v === null || v === undefined ? "" : `${Math.round(v)}%`);
    // A step's start is a time of day; when the steps do not all lie on one day, each carries its date as well.
    const dayOf = (t) => new Date(t * 1000).toDateString();
    const days = steps.some((x) => dayOf(x.start) !== dayOf(steps[0].start));
    const stepStart = (t) => (days ? new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit" }) : timeOfDay(t, true));
    if (rows.length || steps.length) fold("Time, steps and machine load", `${steps.length} step${steps.length === 1 ? "" : "s"}`, [
      rows.length ? kv(rows) : null,
      steps.length ? h("div", { class: "scroll", style: "margin-top:8px" }, h("table", { style: "min-width:560px" },
        h("thead", {}, h("tr", {}, ["Step", "Started", "Took", "CPU", "GPU encoder", "GPU decoder"].map((x) => h("th", { scope: "col" }, x)))),
        h("tbody", {}, steps.map((x) => h("tr", {},
          h("td", {}, (stepName[x.step] || x.step) + (x.attempt > 1 ? `, attempt ${x.attempt}` : "") + (x.frames ? `, ${x.frames}` : "") + (x.when ? `, ${x.when}` : "")),
          h("td", { class: "mono", style: "white-space:nowrap" }, stepStart(x.start)), h("td", { class: "mono" }, secs(x.seconds)),
          h("td", { class: "mono" }, pct(x.cpu_pct)), h("td", { class: "mono" }, pct(x.gpu_encoder_pct)), h("td", { class: "mono" }, pct(x.gpu_decoder_pct))))))) : null,
      steps.length ? h("div", { class: "msg" }, "Load is the whole machine's average while the step ran, including other files being worked on at the same time.") : null]);
  }
  if (d.attempts && d.attempts.length) {
    const last = d.attempts[d.attempts.length - 1];
    if (last.bitrate && last.bitrate.avg_mbps) fold("Output bitrate", `average ${last.bitrate.avg_mbps} Mb/s`, [kv([["Video, average", `${last.bitrate.avg_mbps} Mb/s`], ["Video, highest second", `${last.bitrate.peak_mbps} Mb/s`], ["Stated maximum", limitNote]])]);
  }
  if (d.attempts && d.attempts.length > 1) fold("Encode attempts", `${d.attempts.length} attempts`, [h("div", { class: "checks one" }, d.attempts.map((a, i) => h("div", { class: i === d.attempts.length - 1 && job.status === "done" ? "ok" : "no" },
    `${a.config}, q ${a.q}: ${bytes(a.size)}${a.vmaf ? `, VMAF ${a.vmaf.mean} / 1% low ${a.vmaf.p1}` : ""}${a.encode_seconds ? `, encode ${secs(a.encode_seconds)}${a.verify_seconds ? `, verification ${secs(a.verify_seconds)}` : ""}` : ""}${a.then ? `. ${a.then}` : ""}`)))]);
  if (d.error_output) fold("Encoder output", "what the encoder printed", [h("pre", {}, d.error_output)], job.status === "failed");
  if (folds.length) {
    const allOpen = () => localStorage.getItem("vc-details-open") === "1";
    const toggle = h("button", { type: "button", class: "quiet small", id: "open-all", "aria-pressed": allOpen() ? "true" : "false", onclick: () => {
      const open = !allOpen();
      localStorage.setItem("vc-details-open", open ? "1" : "0");
      folds.forEach((f) => { f.open = open; });
      toggle.textContent = open ? "Close all" : "Open all"; toggle.setAttribute("aria-pressed", open ? "true" : "false");
    } }, allOpen() ? "Close all" : "Open all");
    parts.push(h("div", { class: "between dtech" }, h("h3", { style: "margin:0" }, "Technical details"), toggle), ...folds);
  }
  openDialog(...parts);
  $("#dialog-body").dataset.job = String(job.id);   // which job the window shows, for the follow-up while an original is copied back
});

// ---------- issues ----------
function viewIssues() {
  if (!state.issues) {
    if (!state.issuesLoading) {
      state.issuesLoading = true;
      api("/issues").then((x) => { state.issues = x; }).catch((e) => toast(e.message)).finally(() => { state.issuesLoading = false; render(); });
    }
    return [h("div", { class: "panel empty" }, "Loading…")];
  }
  const list = state.issues.issues;
  const reload = async () => { state.issues = await api("/issues"); await refresh(); render(); };
  // Dismissing names each entry with the time it was found as this page shows it. One entry stands for a file and a kind,
  // and a later run writes it anew: such an entry is one nobody has seen, so it stays listed and the page says so.
  const dismiss = async (entries) => {
    const done = await api("/issues/dismiss", "POST", { ids: entries.map((x) => x.id), shown: Object.fromEntries(entries.map((x) => [x.id, x.created])) });
    if (done.newer) toast(`${done.newer === 1 ? "1 entry was" : `${done.newer} entries were`} found again after this page was drawn and ${done.newer === 1 ? "stays" : "stay"} listed.`);
    await reload();
  };
  const when = (ts) => new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const row = (x) => h("tr", {},
    h("td", { class: "mono jobno", style: "font-size:13px" }, x.job || "–"),   // the number the log and the exports name this entry by
    // Under the name only the folder: the whole path would say the name a second time.
    h("td", { class: "name" }, base(x.path), h("div", { class: "msg mono issuefolder", style: "font-size:12px" }, x.path.slice(0, x.path.lastIndexOf("/")) || "/")),
    h("td", {}, h("span", { class: "tag" }, x.label)),
    h("td", { style: "max-width:520px" }, x.message),
    h("td", { class: "mono", style: "font-size:13px;white-space:nowrap" }, when(x.created), h("div", { class: "msg" }, `version ${x.version}`)),
    h("td", {}, h("div", { class: "actions rowbtns" },
      x.job ? h("button", { class: "quiet small", onclick: () => showJob(x.job) }, "Details") : null,
      h("button", { need: "operator", class: "quiet small", onclick: guard(() => dismiss([x])) }, "Dismiss"))));
  // Two lists, as History shows a result in red or in yellow: errors (the job failed with it) first, then warnings (the job went on).
  const part = (severity, title, cls, note, none) => {
    const mine = list.filter((x) => x.severity === severity);
    return h("div", { class: `issuepart ${severity}`, id: `issues-${severity}` },
      h("div", { class: "between", style: "padding:10px 12px 4px" },
        h("span", {}, h("span", { class: `st ${cls}` }, `${severity === "error" ? "✗" : "▲"} ${title} · ${mine.length}`), " ", h("span", { class: "msg" }, note)),
        mine.length ? h("button", { need: "operator", class: "quiet small", onclick: guard(async () => {
          if (!confirm(`Dismiss all ${mine.length} ${title.toLowerCase()}? They leave this list; the jobs and the log keep their records.`)) return;
          await dismiss(mine);
        }) }, `Dismiss these ${mine.length}`) : null),
      mine.length ? h("div", { class: "scroll" }, h("table", { style: "min-width:880px" },
        h("thead", {}, h("tr", {}, ["Job", "File", "Kind", "What happened", "Found", ""].map((t) => h("th", { scope: "col" }, t)))),
        h("tbody", {}, mine.map(row)))) : h("div", { class: "empty" }, none));
  };
  return [h("section", { class: "panel block" },
    h("div", { class: "between" }, h("span", { class: "label" }, `Issues · ${list.length}`),
      h("div", { class: "actions" },
        list.length ? h("a", { class: "btn-link", href: "/api/issues/export", download: "", title: "File and folder names are replaced with codes" }, "Export redacted list") : null,
        list.length ? h("button", { need: "operator", class: "quiet", onclick: guard(async () => {
          if (!confirm(`Dismiss all ${list.length} entries? They leave this list; the jobs and the log keep their records.`)) return;
          await dismiss(list);
        }) }, "Dismiss all") : null)),
    h("div", { class: "msg issuesintro", style: "padding:0 12px 12px" }, "Files whose result points at something the program should handle better. To have them addressed, export the redacted list and take it back to Claude. ",
      h("details", { class: "more" }, h("summary", {}, "More"), h("p", {}, "Listed are: an encoder that stopped answering to the quality level, a header that disagrees with what the file decodes to, an encoder or tool error, a stalled step, a whole-file quality miss. A file whose output name already belongs to another file is listed too: that one is yours to settle by renaming one of the two. A damaged file, or a file that simply could not be made smaller, is not listed. An entry is an error when its job failed and a warning when its job went on and finished. An entry leaves the list when it is dismissed or when a later run of the same file finishes."))),
    part("error", "Errors", "bad", "the job failed", "No errors. No file has failed on something that needs a program change."),
    part("warning", "Warnings", "skip", "the job went on and finished", "No warnings."))];
}

// ---------- library ----------
const analyze = guard(async (path) => {
  const r = await api("/analyze", "POST", { path });
  const i = r.info;
  openDialog({ title: base(path), mono: true },
    h("h3", {}, "Video"), kv([["Codec", `${codecName(i.codec)} ${i.profile}`], ["Resolution", `${i.width}×${i.height}`], ["Bit depth", i.bit_depth], ["Frame rate", i.fps.toFixed(3)], ["Bitrate", mbps(i.video_bitrate)], ["Dynamic range", i.hdr.toUpperCase()], ["Duration", clock(i.duration)], ["Size", bytes(i.size)],
      ["Content", `${r.classification.content.replace("_", " ")} (flat ratio ${r.classification.flat_ratio}, held frames ${r.classification.held_ratio}: ${r.classification.rule})`]]),
    h("h3", {}, "Audio"), h("div", { class: "scroll" }, h("table", { style: "min-width:520px" },
      h("thead", {}, h("tr", {}, ["Track", "Format", "Plan"].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, r.audio_plan.map((a) => h("tr", {}, h("td", {}, `${a.position + 1} ${a.title || a.language || ""}`), h("td", {}, `${a.codec} ${a.channels}ch`), h("td", {}, `${a.action}: ${a.reason}`)))))),
    r.audio_note ? h("div", { class: "msg", style: "margin-top:8px" }, r.audio_note) : null,
    h("div", { class: "msg", style: "margin-top:8px" }, `Possible audio saving: lossless repack ${bytes(r.audio_estimate.lossless.saved_bytes)} (${r.audio_estimate.lossless.saved_pct}%), transparent Opus ${bytes(r.audio_estimate.transparent.saved_bytes)} (${r.audio_estimate.transparent.saved_pct}%).`),
    h("h3", {}, "Other"), kv([["Subtitles", i.subtitles.length], ["Attachments", i.attachments], ["Chapters", i.chapters], ["Already converted", i.converted_by || "no"]]));
});

// The Library page shows one storage location at a time (GET /api/locations, in every status answer). What a
// location is for decides what the page offers: converting in a media library, deleting and downloading in storage,
// and only browsing where no role has been chosen yet.
const ROLE_LABEL = { library: "Media library", storage: "Storage", "": "No role chosen yet" };
const places = () => (state.status && state.status.locations) || [];
const leftOut = (r) => (r.missing ? ` ${r.missing} left out: no longer there (renamed, moved or deleted since the list was shown).` : "");
const browseUrl = (path) => "/browse?path=" + encodeURIComponent(path);

async function loadBrowse(path) {
  state.browsePath = path;
  state.filter = "";
  state.selected.clear();
  state.browse = await api(browseUrl(path));   // read from the storage every time a folder is opened, never from a kept copy
  state.browseAt = Date.now();
  // A folder was opened on purpose, so the page is drawn again even while the location selector or the name filter holds the
  // cursor: render() leaves a page alone under the cursor, and the selector has just been used when a location is chosen.
  if (state.view === "library" && !gated() && !("gate" in main.dataset)) { renderHeader(); redrawLibrary(); } else render();
}
// Draw the Library page again and put the cursor back where it was (the selector, the name filter, a tick box).
function redrawLibrary() {
  redrawKeeping(() => {
    const id = document.activeElement && document.activeElement.id;
    main.replaceChildren(...viewLibrary().filter(Boolean));
    const again = id && document.getElementById(id);
    if (again) again.focus();
  });
}
// The open folder is read again every few seconds while the Library page is on screen, so a file that was converted,
// renamed or deleted elsewhere shows as it is. Ticks, the name filter and the scroll position stay; a ticked file that is gone is unticked.
const BROWSE_EVERY = 5000;
async function refreshBrowse() {
  const path = state.browsePath, was = state.browse;
  state.browseAt = Date.now();
  let fresh;
  try { fresh = await api(browseUrl(path)); }
  catch (e) {
    if (state.view === "library" && state.browsePath === path && was && was.root && path !== was.root) { toast("This folder is no longer there."); await loadBrowse(was.root); }
    return;
  }
  if (state.view !== "library" || state.browsePath !== path || state.browse !== was) return;   // another folder was opened meanwhile
  if (JSON.stringify(fresh) === JSON.stringify(was)) return;
  state.browse = fresh;
  const there = new Set(fresh.entries.map((e) => e.path));
  for (const p of [...state.selected]) if (!there.has(p)) state.selected.delete(p);
  const body = $("#libRows");
  if (!body || !fresh.entries.length || !was.entries.length) {   // the list appears or goes: draw the page again and keep the cursor
    redrawLibrary();
    return;
  }
  keepSelection(() => body.replaceChildren(...libRows(fresh)));
  libSync();
}

// What the Library's buttons act on: the ticked rows, or the open folder when nothing is ticked.
const libTarget = () => (state.selected.size ? [...state.selected] : state.browse ? [state.browse.path] : []);
const libDone = async () => { state.selected.clear(); await refreshBrowse(); render(); };
// Convert: the files go into the queue. Files that were processed before are left out at first; only when there are
// such files among the chosen ones is it asked whether they should be converted again.
const convertPaths = guard(async (paths) => {
  if (!paths.length) return toast("Select at least one file or folder.");
  const r = await api("/jobs", "POST", { paths, force: false });
  let added = r.added, again = false;
  if (r.processed && confirm(`${r.processed.toLocaleString()} of the ${r.found.toLocaleString()} chosen files ${r.processed === 1 ? "was" : "were"} already processed, so ${r.processed === 1 ? "it was" : "they were"} left out: each file is looked at once, then remembered.\n\nInclude files already processed? OK queues ${r.processed === 1 ? "it" : "them"} again as well. Cancel leaves ${r.processed === 1 ? "it" : "them"} out.`)) {
    const more = await api("/jobs", "POST", { paths, force: true });
    added += more.added; again = true;
  }
  const rest = r.found - added;
  toast(`${added.toLocaleString()} of ${r.found.toLocaleString()} video files added to the queue.${rest > 0 ? ` ${rest.toLocaleString()} left out: already in the queue${again ? "" : " or processed before"}.` : ""}${leftOut(r)}`);
  await libDone();
});
const checkPaths = guard(async (paths, depth, repair) => {
  if (!paths.length) return toast("Select at least one file or folder.");
  const r = await api("/checks", "POST", { paths, depth, repair: !!repair });
  toast(`${r.added} of ${r.found} files queued for a ${depth} health check${repair ? " with repair" : ""}. Results appear under History.${leftOut(r)}`);
  await libDone();
});
// Watch folders as the open folder's answer lists them. A folder is watched itself, or lies inside a watched folder.
const libWatches = () => (state.browse && state.browse.watches) || [];
const watchOf = (path) => libWatches().find((w) => w.path === path) || null;
const watchAbove = (path) => libWatches().filter((w) => path.startsWith(w.path.replace(/\/$/, "") + "/")).sort((a, b) => b.path.length - a.path.length)[0] || null;
const watchPaths = guard(async (paths) => {
  for (const path of paths) await api("/watch", "POST", { path, interval_minutes: 60 });
  toast(paths.length === 1 ? "Folder is now watched: scanned every 60 minutes. Change that under Watched folders." : `${paths.length} folders are now watched.`);
  state.watches = null;
  await libDone();
});
const stopWatching = guard(async (watch) => {
  if (!confirm(`Stop watching ${watch.path}?\n\nNew files in it are no longer queued by themselves. Files already in the queue stay there.`)) return;
  await api(`/watch/${watch.id}`, "DELETE");
  toast("No longer watched.");
  state.watches = null;
  await libDone();
});
// Deleting in storage: the server first says how much it would be and what it refuses; nothing goes before the second button.
const deletePaths = guard(async (paths) => {
  if (!paths.length) return toast("Tick at least one file or folder.");
  const plan = await api("/storage/delete", "POST", { paths });
  const refused = (list) => (list.length ? h("div", { class: "checks one", style: "margin-top:10px" }, list.slice(0, 20).map((r) => h("div", { class: "no" }, `${base(r.path)}: ${r.reason}`)),
    list.length > 20 ? h("div", {}, `and ${list.length - 20} more`) : null) : null);
  if (!plan.files) return openDialog({ title: "Nothing can be deleted" }, h("p", { class: "msg" }, "None of the ticked items can be deleted:"), refused(plan.refused));
  const go = guard(async () => {
    $("#dialog").close();
    const done = await api("/storage/delete", "POST", { paths, confirm: true });
    toast(`${done.files.toLocaleString()} file${done.files === 1 ? "" : "s"} deleted (${bytes(done.bytes)}).${done.refused.length ? ` ${done.refused.length} left: see the log.` : ""}`);
    state.selected.clear();
    await loadBrowse(state.browsePath).catch(() => loadBrowse(state.browse.root));
  });
  openDialog({ title: `Delete ${plan.files.toLocaleString()} file${plan.files === 1 ? "" : "s"} (${bytes(plan.bytes)}) for good?`,
    actions: [h("button", { type: "button", class: "solid small danger", id: "del-go", onclick: go }, "Delete for good")] },
    h("p", { class: "msg" }, "The files are removed from your storage, not moved anywhere. The app cannot bring them back. Folders left empty are removed too."),
    h("p", { class: "msg" }, "An original deleted here can no longer be restored, downloaded or played side by side."),
    plan.refused.length ? h("p", { class: "msg", style: "margin-bottom:0" }, `${plan.refused.length} ticked item${plan.refused.length === 1 ? "" : "s"} will be left as ${plan.refused.length === 1 ? "it is" : "they are"}:`) : null,
    refused(plan.refused));
});
const chooseRole = guard(async (path, role) => {
  const what = role === "library"
    ? `Use ${path} as a media library?\n\nIts video files can then be converted, watched, health checked and counted in Statistics. Nothing in it can be deleted from the app.`
    : `Use ${path} as storage?\n\nIts files can then be browsed, downloaded and deleted by an Admin. Nothing in it is scanned or converted.`;
  if (!confirm(what)) return;
  await api("/locations", "PUT", { path, role });
  await refresh();
  toast(`${path} is now ${role === "library" ? "a media library" : "storage"}.`);
  if (state.view === "library") await loadBrowse(state.browsePath || path);
  else render();
});
// Shown to Admins on the Queue and Library pages until each new location has a role. The app does not guess one.
function locationNotices() {
  return places().filter((p) => !p.role).map((p) => h("div", { need: "admin", class: "st skip notice", role: "status" },
    h("b", {}, `New location found: ${p.path}. `), "Choose what it is for. Until then it can only be browsed. ",
    h("span", { class: "actions", style: "display:inline-flex;margin-left:8px" },
      h("button", { class: "small", onclick: () => chooseRole(p.path, "library") }, "Media library"),
      h("button", { class: "small", onclick: () => chooseRole(p.path, "storage") }, "Storage"))));
}

const libHit = (name) => !state.filter || name.toLowerCase().includes(state.filter.toLowerCase());
const libShown = (b) => { const n = b.entries.filter((e) => libHit(e.name)).length; return state.filter ? `${n} of ${b.entries.length} shown` : `${b.entries.length} items`; };
// After a tick changed: what the buttons say they act on, and the box in the header that stands for every row shown.
function libSync() {
  const b = state.browse;
  if (!b) return;
  const n = state.selected.size, of = n ? `${n} selected` : "this folder";
  const set = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
  set("lib-convert", `Convert ${of}`);
  set("lib-check", `Health check ${of} ▾`);
  set("delsel", `Delete selected (${n})`);
  const folders = [...state.selected].filter((p) => b.entries.some((e) => e.dir && e.path === p && !watchOf(p)));
  const watchBtn = document.getElementById("lib-watch");
  if (watchBtn && watchBtn.dataset.kind === "watch") { watchBtn.textContent = folders.length ? `Watch ${folders.length} folder${folders.length === 1 ? "" : "s"}` : "Watch this folder"; }
  set("lib-acts", n ? `${n} of ${b.entries.length} selected` : b.role === "library" ? "Nothing is ticked: the buttons act on this whole folder" : "");
  const all = $("#libAll"), shown = b.entries.filter((e) => libHit(e.name)), ticked = shown.filter((e) => state.selected.has(e.path)).length;
  if (all) { all.checked = shown.length > 0 && ticked === shown.length; all.indeterminate = ticked > 0 && ticked < shown.length; }
  const count = $("#libCount");
  if (count) count.textContent = libShown(b);
  const total = $("#libTotal");
  if (total && b.total) total.textContent = `In this folder: ${b.total.files.toLocaleString()} file${b.total.files === 1 ? "" : "s"}, ${bytes(b.total.bytes)}${b.total.complete ? "" : " and more (some folders are still being added up)"}`;
}
// What the app knows of a library file, as the Statistics rings name it.
const FILE_STATE = { new: ["wait", "○ Unanalyzed"], waiting: ["run", "◌ Waiting"], kept: ["skip", "■ Kept"], converted: ["ok", "✓ Converted"], failed: ["bad", "✗ Failed"] };
function libRows(b) {
  const library = b.role === "library";
  return b.entries.map((e) => h("tr", { "data-name": e.name, hidden: libHit(e.name) ? null : "" },
    h("td", { style: "width:44px" }, h("input", { type: "checkbox", "aria-label": `Select ${e.name}`, checked: state.selected.has(e.path),
      onchange: (ev) => { if (ev.target.checked) state.selected.add(e.path); else state.selected.delete(e.path); libSync(); } })),
    h("td", { class: "name" }, e.dir ? h("button", { class: "small quiet", style: "text-transform:none;letter-spacing:0;font:13px 'IBM Plex Mono',monospace;border:0;padding:0;color:var(--accent)", onclick: guard(() => loadBrowse(e.path)) }, e.name + "/") : e.name,
      e.dir && library && watchOf(e.path) ? h("span", { class: "tag watched", title: `Scanned every ${watchOf(e.path).interval_minutes} minutes${watchOf(e.path).enabled ? "" : " (switched off)"}` }, "Watched") : null),
    // What the app knows of the file. Folders have none of the three; a file the library scan has not read yet shows a dash.
    library ? h("td", {}, e.dir || !FILE_STATE[e.status] ? null : h("span", { class: "st " + (e.kept_ok ? "kept" : FILE_STATE[e.status][0]) }, FILE_STATE[e.status][1])) : null,
    library ? h("td", { class: "mono", style: "font-size:13px" }, e.dir ? "" : e.codec ? (CODEC_NAMES[e.codec] || codecName(e.codec)) : "–") : null,
    library ? h("td", { class: "mono", style: "font-size:13px" }, e.dir ? "" : e.resolution || "–") : null,
    h("td", { class: "mono", style: "font-size:13px;white-space:nowrap" }, library ? (e.dir ? "folder" : bytes(e.size))
      : e.size === null ? "folder" : e.dir ? `${bytes(e.size)} · ${e.files.toLocaleString()} file${e.files === 1 ? "" : "s"}` : bytes(e.size)),
    h("td", {}, e.dir ? null : library ? h("button", { need: "operator", class: "quiet small", title: "Read the file now and show its video, audio and what a conversion would do", onclick: () => analyze(e.path) }, "Details")
      : b.role === "storage" ? h("a", { need: "operator", class: "btn quiet small", href: "/api/storage/download?path=" + encodeURIComponent(e.path), download: e.name }, "Download") : null)));
}

// The Library has three views: the folders of a location, every file of the libraries as one list that can be
// filtered (it is also what a Statistics ring opens), and the watched folders.
function libraryViews(current) {
  const tab = (id, href, text) => h("a", { href, class: current === id ? "on" : null, "aria-current": current === id ? "page" : null }, text);
  return h("nav", { class: "libviews", "aria-label": "Library views" },
    tab("folders", "#library", "Folders"), tab("files", "#files", "All files"), tab("watched", "#library/watched", "Watched folders"));
}

function viewLibrary() {
  if (state.libraryView === "watched") return viewWatch();
  if (!state.status) return [h("div", { class: "panel empty" }, "Loading…")];
  const all = places();
  if (!all.length) return [h("div", { class: "panel empty" }, "No media folders are mounted. Mount your library under /media in the container.")];
  const b = state.browse;
  if (!b || !b.root) {   // first visit: the first media library, or the first location of any kind
    loadBrowse((all.find((p) => p.role === "library") || all[0]).path).catch((e) => toast(e.message));
    return [h("div", { class: "panel empty" }, "Loading…")];
  }
  const place = all.find((p) => p.path === b.root) || { path: b.root, role: b.role, fixed: true, why: "" };
  const library = b.role === "library", storage = b.role === "storage";
  const crumbs = [h("button", { onclick: guard(() => loadBrowse(b.root)) }, b.root)];
  let acc = b.root.replace(/\/$/, "");
  for (const part of b.path.slice(b.root.length).split("/").filter(Boolean)) {
    acc += "/" + part;
    const target = acc;
    crumbs.push("/", h("button", { onclick: guard(() => loadBrowse(target)) }, part));
  }
  // The open folder's watch: its own, or the one of a folder above it.
  const own = library ? watchOf(b.path) : null, above = library && !own ? watchAbove(b.path) : null, watch = own || above;
  if (watch) crumbs.push(h("span", { class: "watchmark", id: "lib-watched" }, `● Watched${above ? ` with ${above.path}` : ""}, every ${watch.interval_minutes} min${watch.enabled ? "" : " (switched off)"}`));
  // The list is filtered in place: a redraw is skipped while an input has focus, so typing must not depend on one.
  const applyFilter = (ev) => {
    state.filter = ev.target.value;
    document.querySelectorAll("#libRows tr").forEach((tr) => { tr.hidden = !libHit(tr.dataset.name); });
    libSync();
  };
  const tickAll = (ev) => {   // every row shown: with a name filter on, only the rows that match it
    for (const e of b.entries) if (libHit(e.name)) { if (ev.target.checked) state.selected.add(e.path); else state.selected.delete(e.path); }
    document.querySelectorAll("#libRows tr").forEach((tr) => { if (!tr.hidden) tr.querySelector("input").checked = ev.target.checked; });
    libSync();
  };
  const dirs = () => [...state.selected].filter((p) => b.entries.some((e) => e.dir && e.path === p));
  const deep = b.path !== b.root;
  const picker = h("div", { class: "locbar" },
    h("label", { for: "libLocation", class: "label" }, "Location"),
    h("select", { id: "libLocation", onchange: guard((ev) => loadBrowse(ev.target.value)) },
      all.map((p) => h("option", { value: p.path, selected: p.path === b.root }, `${p.path} · ${ROLE_LABEL[p.role]}`))),
    h("span", { class: "msg" }, [ROLE_LABEL[place.role], place.free !== null && place.free !== undefined ? `${bytes(place.free)} free of ${bytes(place.total)}` : null].filter(Boolean).join(" · ")));
  const columns = library ? ["Name", "Status", "Codec", "Resolution", "Size", ""] : ["Name", "Size", ""];
  const table = b.entries.length ? h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {},
      h("th", { scope: "col", style: "width:44px" }, h("input", { id: "libAll", type: "checkbox", "aria-label": "Select everything shown", title: "Select everything shown", onchange: tickAll })),
      columns.map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", { id: "libRows" }, libRows(b))))
    : h("div", { class: "empty" }, library ? "No folders or video files here." : "Nothing here.");
  // One bar of actions. Each acts on the ticked rows, or on the open folder when nothing is ticked, and says which.
  const check = (depth, repair, text) => h("button", { type: "button", onclick: () => checkPaths(libTarget(), depth, repair) }, text);
  const watchable = () => dirs().filter((p) => !watchOf(p));
  const actionBar = library ? h("div", { class: "libactions" },
    h("span", { class: "msg", id: "lib-acts" }),
    h("div", { class: "actions" },
      devMode() ? h("button", { need: "admin", class: "quiet", onclick: () => profileDialog(true), title: "Paste a list of files to encode into the output folder, to check by hand" }, "Import list") : null,
      !devMode() ? null : h("button", { need: "operator", class: "quiet", onclick: () => { const d = dirs(); if (!d.length) return toast("Tick at least one folder first.");
        state.tb.paths = [...new Set([...state.tb.paths, ...d])]; state.selected.clear(); location.hash = "tests"; } }, "Test selected folders"),
      h("button", { need: "operator", id: "lib-convert", onclick: () => convertPaths(libTarget()) }, "Convert this folder"),
      can("operator") ? menuButton("Health check this folder ▾", [
        check("quick", false, "Quick: read every packet"),
        check("thorough", false, "Thorough: decode everything"),
        check("quick", true, "Quick, and repair timestamp faults"),
        check("thorough", true, "Thorough, and repair timestamp faults")],
        { id: "lib-check", class: "quiet", title: "A health check reports on a file. A repair rewrites the file without re-encoding it." }) : null,
      own ? h("button", { need: "admin", id: "lib-watch", "data-kind": "stop", class: "quiet", onclick: () => stopWatching(own) }, "Stop watching this folder")
        : above ? null
        : h("button", { need: "admin", id: "lib-watch", "data-kind": "watch", class: "quiet", title: "New files in a watched folder are queued by themselves",
          onclick: () => watchPaths(watchable().length ? watchable() : [b.path]) }, "Watch this folder"))) : null;
  const out = [...locationNotices(), h("section", { class: "panel block" },
    h("div", { class: "between" }, picker, libraryViews("folders")),
    h("div", { class: "crumbs" }, crumbs),
    !place.role ? h("div", { class: "msg", style: "padding:0 12px 10px" }, "No role has been chosen for this location yet, so it can only be browsed: nothing here is converted, scanned or deleted.",
      can("admin") ? " Choose its role in the notice above, or under Settings > Hardware and storage." : " An Admin chooses its role.") : null,
    storage ? h("div", { class: "libactions" },
      h("span", { class: "msg" }, "Storage: files here are never scanned or converted. ", can("admin") ? "Deleting is for good." : "Only an Admin can delete here.", deep || b.entries.length ? "" : " It is empty."),
      h("div", { class: "actions" }, h("button", { need: "admin", id: "delsel", class: "danger", onclick: () => deletePaths([...state.selected]) }, `Delete selected (${state.selected.size})`))) : null,
    actionBar,
    b.entries.length ? h("div", { class: "filterbar" }, h("input", { id: "libFilter", type: "text", placeholder: "Filter this folder by name", "aria-label": "Filter this folder by name", value: state.filter, oninput: applyFilter }),
      h("span", { id: "libCount", class: "msg" }, libShown(b)), b.total ? h("span", { id: "libTotal", class: "msg" }) : null) : null,
    table)];
  // The header box, the button labels and the totals are set from the rows once they are on the page.
  setTimeout(libSync, 0);
  return out;
}

// ---------- watched folders (a view of the Library) ----------
function viewWatch() {
  const top = h("div", { class: "between" }, h("span", { class: "label" }, "Watched folders"), libraryViews("watched"));
  if (!state.watches) {
    if (!state.watchesLoading) {
      state.watchesLoading = true;
      api("/watch").then((w) => { state.watches = w; }).catch((e) => toast(e.message)).finally(() => { state.watchesLoading = false; render(); });
    }
    return [h("section", { class: "panel block" }, top, h("div", { class: "empty" }, "Loading…"))];
  }
  const reload = async () => { state.watches = await api("/watch"); render(); };
  const rows = state.watches.map((w) => h("tr", {},
    h("td", { class: "name" }, w.path),
    // Saved when the field is left or Enter is pressed; a save that is refused says why and the field shows what is stored.
    h("td", {}, h("input", { id: `watch-min-${w.id}`, type: "number", min: 1, value: w.interval_minutes, style: "width:90px", "aria-label": "Scan interval in minutes", disabled: !can("admin"),
      onchange: guard(async (e) => {
        const field = e.target, wanted = Number(field.value) || 60;
        try { await api(`/watch/${w.id}`, "PUT", { interval_minutes: wanted }); } catch (err) { field.value = w.interval_minutes; throw err; }
        w.interval_minutes = wanted; field.value = wanted; toast("Saved.");
      }) }), " min"),
    h("td", {}, h("input", { id: `watch-on-${w.id}`, type: "checkbox", checked: w.enabled, "aria-label": "Enabled", disabled: !can("admin"), onchange: guard(async (e) => {
      const field = e.target, wanted = field.checked;
      try { await api(`/watch/${w.id}`, "PUT", { enabled: wanted }); } catch (err) { field.checked = !wanted; throw err; }
      w.enabled = wanted;
    }) })),
    h("td", { class: "mono", style: "font-size:13px" }, w.last_scan ? day(w.last_scan) : "never"),
    h("td", {}, h("div", { class: "actions" },
      h("button", { need: "operator", class: "quiet small", onclick: guard(async () => { const r = await api(`/watch/${w.id}/scan`, "POST"); toast(`${r.added} of ${r.found} video files added.`); reload(); }) }, "Scan now"),
      h("button", { need: "admin", class: "quiet small", onclick: guard(() => api(`/watch/${w.id}`, "DELETE").then(reload)) }, "Stop watching")))));
  return [h("section", { class: "panel block" }, top,
    state.watches.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Folder", "Scan every", "Enabled", "Last scan", ""].map((t) => h("th", { scope: "col" }, t)))), h("tbody", {}, rows)))
      : h("div", { class: "empty" }, "No folder is watched. Open a folder under Folders and choose Watch this folder."),
    h("div", { class: "msg", style: "padding:10px 12px" }, "Watched folders are rescanned on their interval, and new files in them are queued by themselves. Files modified in the last 5 minutes are left for the next scan so that downloads in progress are not picked up."))];
}

// ---------- sign-in and accounts ----------
async function signOut() {
  try { await api("/auth/logout", "POST"); } catch (e) { /* already signed out */ }
  state.me = null; state.status = null; state.users = null; state.usersAsked = false; state.monitor = null; state.monitorKey = null;
  if ($("#dialog").open) $("#dialog").close();
  render();
}

function viewSignIn() {
  const note = h("div", { class: "st bad", id: "signin-note", role: "alert", hidden: "" });
  const submit = async (e) => {
    e.preventDefault();
    note.hidden = true;
    try {
      state.me = await api("/auth/login", "POST", { username: $("#si-user").value, password: $("#si-pass").value });
      state.status = null;
      route();
    } catch (err) { note.textContent = err.message; note.hidden = false; $("#si-pass").value = ""; $("#si-pass").focus(); }
  };
  return [h("section", { class: "panel block signin" },
    h("div", { class: "between" }, h("span", { class: "label" }, "Sign in")),
    h("form", { class: "form", onsubmit: submit },
      h("div", { class: "field" }, h("label", { for: "si-user", class: "label" }, "User name"),
        h("input", { id: "si-user", type: "text", autocomplete: "username", autocapitalize: "none", spellcheck: "false", required: "", maxlength: 64 })),
      h("div", { class: "field" }, h("label", { for: "si-pass", class: "label" }, "Password"),
        h("input", { id: "si-pass", type: "password", autocomplete: "current-password", required: "", maxlength: 256 })),
      note,
      h("div", { class: "actions" }, h("button", { type: "submit" }, "Sign in"))))];
}

// The password form, used on the forced first step (as a page) and from the header (in the dialog). On the
// forced step the default account also chooses its user name; an account that already has its own password
// and only still needs a name (an installation from before 0.6.0) is asked for the name alone.
function passwordForm(onDone, forced) {
  const note = h("div", { class: "st bad", role: "alert", hidden: "" });
  const naming = forced && state.me.needs_username;
  const newPassword = !forced || state.me.must_change;
  const input = (id, label, complete) => h("div", { class: "field" }, h("label", { for: id, class: "label" }, label),
    h("input", { id, type: "password", autocomplete: complete, required: "", maxlength: 256 }));
  const submit = async (e) => {
    e.preventDefault();
    note.hidden = true;
    try {
      const body = { current: $("#pw-current").value };
      if (newPassword) {
        body.new = $("#pw-new").value;
        if (body.new !== $("#pw-again").value) throw new Error("The two new passwords are not the same.");
      }
      if (naming) body.username = $("#pw-name").value.trim();
      const done = await api("/auth/password", "POST", body);
      onDone(done.user);
    } catch (err) { note.textContent = err.message; note.hidden = false; }
  };
  const intro = naming
    ? (newPassword ? "This is the built-in account, with a name and password that anyone can look up. Choose your own user name and password before continuing. The password needs at least 8 characters. If you were locked out and reset the account, enter your existing admin user name to get that account back with the new password."
      : "This account is still called \"username\", the built-in name. Choose your own user name to continue; your password stays as it is.")
    : "This account still has a password that someone else knows. Set your own before continuing. It needs at least 8 characters.";
  return h("form", { class: "form", onsubmit: submit },
    forced ? h("p", { class: "msg", style: "margin:0" }, intro) : null,
    naming ? h("div", { class: "field" }, h("label", { for: "pw-name", class: "label" }, "Your user name"),
      h("input", { id: "pw-name", type: "text", autocomplete: "username", autocapitalize: "none", spellcheck: "false", required: "", maxlength: 64 })) : null,
    input("pw-current", "Current password", "current-password"),
    newPassword ? input("pw-new", "New password", "new-password") : null, newPassword ? input("pw-again", "New password again", "new-password") : null,
    note,
    h("div", { class: "actions" }, h("button", { type: "submit" }, naming ? (newPassword ? "Set user name and password" : "Set user name") : "Set password"),
      forced ? null : h("button", { type: "button", class: "quiet", onclick: () => $("#dialog").close() }, "Cancel")));
}

function viewFirstPassword() {
  const naming = state.me.needs_username;
  return [h("section", { class: "panel block signin" },
    h("div", { class: "between" }, h("span", { class: "label" }, naming ? "Set up your account" : "Set a new password")),
    passwordForm((user) => { state.me = user || { ...state.me, must_change: false }; toast(naming ? `Signed in as ${state.me.username}.` : "Password set."); route(); }, true))];
}

function passwordDialog() {
  $("#dialog-body").replaceChildren(h("div", { class: "between" }, h("span", { class: "label" }, "Change password")),
    passwordForm(() => { $("#dialog").close(); toast("Password changed. Other sessions of this account were signed out."); }, false));
  if (!$("#dialog").open) $("#dialog").showModal();
}

// The text an Admin hands to an AI agent (any) that is to watch this installation: the addresses, the header names and
// the limits, from what the server states. Never the key: that goes into the agent's secret store.
function agentText(m) {
  const at = location.origin, l = m.limits || {};
  const ends = m.on && m.expires ? new Date(m.expires * 1000).toLocaleDateString([], { dateStyle: "long" }) : "";
  return [
    "You are to keep an eye on a Media Converter installation. It converts a video library file by file and verifies every result.",
    "",
    `Base address: ${at}`,
    "Send the header X-Monitor-Key on every request. Its value is the key I gave you as a secret.",
    "If the address is behind Cloudflare Access, also send the headers CF-Access-Client-Id and CF-Access-Client-Secret, which I gave you as secrets too.",
    "Never print, log or repeat these values, and never put them into an address.",
    "",
    `State: GET ${at}/api/monitor?since=<time>`,
    "  JSON: what runs, what waits, what finished, failed or was kept since that time, open Issues, how many warnings and errors the log holds, the machine's load.",
    `  Without since it covers the last 24 hours; since may lie at most ${l.max_back_days} days back. At most one request every ${l.state_every} seconds.`,
    `Log: GET ${at}/api/monitor/logs?since=<time>&until=<time>`,
    `  One zip with the redacted log data of a period of at most ${l.max_period_hours} hours. At most one request every ${l.logs_every} seconds. Read it only when the state shows a problem.`,
    "",
    "A time is seconds since 1970 in plain digits. Any other parameter is refused with 400.",
    "429 carries Retry-After: wait that long. 401 means the key is missing, wrong or expired, or monitoring is off: stop and tell me, and do not try again in a loop.",
    "Files are named by job number only. You see no file name, no folder and no account name; do not ask for them.",
    "",
    ...(m.may_pause ? [
      `You may pause the queue when, in your judgement, going on would do harm: POST ${at}/api/monitor/pause with the JSON body {"reason": "a few words"} (at most ${l.max_reason} characters, at most one request every ${l.pause_every} seconds).`,
      "Files in work go on, no new file starts, and only I resume the queue. Tell me at once when you have paused it, and why.",
    ] : []),
    ...(m.may_requeue ? [
      `You may run finished files again by job number: POST ${at}/api/monitor/requeue with the JSON body {"jobs": [1, 2], "reason": "a few words"} (at most ${l.max_requeue_jobs} numbers a request, at most one request every ${l.requeue_every} seconds, at most ${l.requeue_per_day} files in 24 hours).`,
      "  It does what the Retry button does: the file runs next. Use it for files that failed or were kept for a fault that a newer version has fixed, after that version is installed (the state names the version), and only for job numbers I gave you or that the state shows as failed.",
      "  The answer lists each number as requeued or refused with a word: not_found, not_finished, converted (a finished conversion is never run again), source_gone, daily_limit. Do not ask again for a refused number. Tell me which files you queued again.",
    ] : []),
    ...(m.may_pause || m.may_requeue ? ["That is all you can change. You cannot add, cancel or delete a file, resume the queue or change a setting."]
      : ["You can read only. You cannot change, start, pause or delete anything."]),
    ...(ends ? ["", `The key ends on ${ends}. Remind me two weeks before.`] : []),
  ].join("\n");
}

// Step by step, for somebody who has never set it up: in the app, the way in from outside (with and without a
// Cloudflare tunnel), and what to hand to an AI agent. Names no installation: the address is the one this page has.
function monitorSetup(m) {
  const code = (text) => h("span", { class: "mono" }, text);
  const text = agentText(m);
  return keptFold("monitor-setup", "How to set it up, step by step",
    h("div", { class: "setup", id: "monitor-setup" },
      h("h3", {}, "1. In this app"),
      h("ol", { class: "plain steps" },
        h("li", {}, "Press ", h("b", {}, "Create key"), ". The key is shown once. Copy it straight into the secret store of the program that will read (step 3). Never paste it into a chat, a prompt, an address or a file that is shared."),
        h("li", {}, "Optional: switch on ", h("b", {}, "Let the outside program pause the queue"), " or ", h("b", {}, "Let the outside program run finished files again"), ". Each is off until you switch it on, and neither needs the other. Without them the key reads only."),
        h("li", {}, "A key ends after ", String(m.lifetime_days), " days. ", h("b", {}, "Replace key"), " makes a new one and ends the old one at once; ", h("b", {}, "Turn off"), " removes it.")),
      h("h3", {}, "2. The way in from outside"),
      h("p", { class: "msg" }, "The key is a secret that travels in a header. Across the internet it must travel over HTTPS only. Never open this app's port to the internet, and never send the key over plain http outside your own network."),
      h("h4", {}, "Without a tunnel: same network or VPN"),
      h("ol", { class: "plain steps" },
        h("li", {}, "Run the program on a machine in the same network as this server, or give it a VPN into that network (WireGuard, Tailscale or the like)."),
        h("li", {}, "It then uses this app's own address, the server's name or number with the port, such as ", code("http://192.0.2.10:7645"), ". Plain http is acceptable there, because the request never leaves your network or the VPN.")),
      h("h4", {}, "With a Cloudflare tunnel"),
      h("p", { class: "msg" }, "For an app that is already published through a Cloudflare tunnel with Cloudflare Access in front of it. A program cannot pass the sign-in page, so it gets a service token, and only for the monitoring addresses. The names are those of the Cloudflare dashboard in January 2027 and may have moved since."),
      h("ol", { class: "plain steps" },
        h("li", {}, "Zero Trust > Access controls > Service credentials > Service Tokens > ", h("b", {}, "Create Service Token"), ". Give it a name and a duration of one year, not \"Non-expiring\"."),
        h("li", {}, "Press ", h("b", {}, "Generate token"), ". ", h("b", {}, "Stay on the page that follows:"), " it shows the Client ID and the Client Secret, and the secret is never shown again. Copy both into the program's secret store first."),
        h("li", {}, "Zero Trust > Access controls > Applications > ", h("b", {}, "Create new application"), " > Self-hosted. Add a public hostname: the hostname of this app, and the path ", code("api/monitor"), ". The path must not stay empty; it covers the addresses below it as well."),
        h("li", {}, "Give the application one policy. Set its action to ", h("b", {}, "Service Auth"), ": the form opens with \"Allow\", which would send the program to a sign-in page. Include: Service Token, the token of step 1."),
        h("li", {}, "On the application's tab ", h("b", {}, "Additional settings"), ", switch on ", h("b", {}, "401 Response for Service Auth policies"), ", so a request without the token gets a plain refusal."),
        h("li", {}, "Check: the app's main address still asks for your sign-in, and ", code("/api/monitor"), " without the token is refused."),
        h("li", {}, "The program then sends three headers on every request: ", code("CF-Access-Client-Id"), ", ", code("CF-Access-Client-Secret"), " and ", code("X-Monitor-Key"), ".")),
      h("h4", {}, "With another reverse proxy"),
      h("ol", { class: "plain steps" },
        h("li", {}, "Publish only the path ", code("/api/monitor"), " and what lies below it, over HTTPS with a valid certificate (Caddy, nginx, Traefik or the like). Leave the rest of the app unpublished, or behind the proxy's own sign-in."),
        h("li", {}, "Where the proxy can, allow only the address the program calls from. The key stays the gate either way.")),
      h("h3", {}, "3. Connect an AI agent"),
      h("ol", { class: "plain steps" },
        h("li", {}, "Store the key (and, behind Cloudflare, the Client ID and Client Secret) in the agent's secret store, as headers that are added to its requests to this address. If the form puts a word such as \"Bearer\" in front of a value, empty that: the headers carry the bare values."),
        h("li", {}, "Allow the agent's network to reach this address, if it works from a list of allowed hosts."),
        h("li", {}, "Give the agent the text below. It holds the addresses, the header names and the limits as this app states them, and no secret. ",
          h("button", { type: "button", class: "quiet small copy", id: "copy-agent-text", onclick: () => copyText(text, "The text was copied.") }, "Copy text")),
        h("li", {}, "Ask the agent to read the state once. An answer with \"schema\" and \"queue\" means it works; the card above then shows the time under Last used.")),
      h("pre", { class: "agenttext mono", id: "agent-text" }, text)));
}

// Monitoring for an outside program, under Settings > Users. Admin only. Off until a key is made here;
// the key is shown once, right after it is made, and is never sent to the page again.
function monitorPanel() {
  if (!can("admin")) return null;
  const redraw = () => (state.view === "settings" ? redrawSettings() : render());
  if (!state.monitor) { api("/settings/monitor-key").then((m) => { state.monitor = m; redraw(); }).catch((e) => toast(e.message)); return null; }
  const m = state.monitor, key = state.monitorKey;
  const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "never");
  const create = guard(async () => {
    if (m.on && !confirm("Replace the key?\n\nThe key in use stops working at once. The outside program needs the new one.")) return;
    const made = await api("/settings/monitor-key", "POST");
    state.monitorKey = made.key; delete made.key; state.monitor = made; redraw();
  });
  const off = guard(async () => {
    if (!confirm("Turn remote monitoring off?\n\nThe key is removed, the monitoring addresses stop answering, and the permissions to pause the queue and to run files again end with it.")) return;
    state.monitor = await api("/settings/monitor-key", "DELETE"); state.monitorKey = null; toast("Remote monitoring is off."); redraw();
  });
  // The one thing the key may change, and only while this is switched on: pause the queue. Saved when it is changed.
  const mayPause = guard(async (e) => {
    const on = e.target.checked;
    try { state.monitor = await api("/settings/monitor-key/pause", "PUT", { on }); toast(on ? "The outside program may now pause the queue." : "The outside program no longer pauses the queue."); }
    finally { redraw(); }
  });
  const mayRequeue = guard(async (e) => {
    const on = e.target.checked;
    try { state.monitor = await api("/settings/monitor-key/requeue", "PUT", { on }); toast(on ? "The outside program may now run finished files again." : "The outside program no longer queues files again."); }
    finally { redraw(); }
  });
  const shown = key ? h("div", { class: "keyonce", id: "monitor-key-box" },
    h("p", { class: "once", style: "margin:0 0 6px" }, "This is the key. It is shown this once: store it now where the outside program reads it."),
    h("span", { class: "mono", id: "monitor-key" }, key), " ",
    h("button", { type: "button", class: "quiet small", id: "copy-monitor-key", title: "Copy the key", onclick: () => copyText(key, "The key was copied.") }, "Copy key"), " ",
    h("button", { type: "button", class: "quiet small", id: "hide-monitor-key", onclick: () => { state.monitorKey = null; redraw(); } }, "Done, hide it")) : null;
  return h("section", { class: "panel block", id: "monitor-panel" },
    h("div", { class: "between" }, h("h2", { class: "label", style: "margin:0" }, "Remote monitoring"),
      m.on ? h("span", { class: m.expired ? "st skip" : "st ok", id: "monitor-state" }, m.expired ? "Key expired" : "On") : h("span", { class: "msg", id: "monitor-state" }, "Off")),
    h("div", { class: "monitorbody" },
      h("p", { class: "msg", style: "margin:0" }, "Lets an outside program read the queue's state and the redacted log. It sees no file names and cannot add or delete anything; it can change two things, each only if you allow it below: pause the queue, and run finished files again. "
        + "It answers only to its key, sent in the header X-Monitor-Key to /api/monitor and /api/monitor/logs. "
        + `A key ends after ${m.lifetime_days} days.`),
      shown,
      m.on ? h("label", { class: "field check", id: "monitor-pause-row" },
        h("input", { type: "checkbox", id: "monitor-may-pause", checked: m.may_pause ? "" : null, onchange: mayPause }),
        h("span", {}, h("b", {}, "Let the outside program pause the queue. "),
          "Off unless you switch it on. With it, a request with the key to /api/monitor/pause pauses the queue and gives a reason, which the Queue page shows. Files in work go on. "
          + "It cannot resume the queue or change anything else; resuming is yours. This is apart from the app's own pause at a serious error (Settings > General): either works without the other.")) : null,
      m.on ? h("label", { class: "field check", id: "monitor-requeue-row" },
        h("input", { type: "checkbox", id: "monitor-may-requeue", checked: m.may_requeue ? "" : null, onchange: mayRequeue }),
        h("span", {}, h("b", {}, "Let the outside program run finished files again. "),
          `Off unless you switch it on. With it, a request with the key to /api/monitor/requeue names job numbers and a reason, and each of those files is put back in line as by Retry: it runs next, and the queue's line marks it "Agent retry". `
          + `It is refused what Retry is refused: a finished conversion is never run again. It cannot add, cancel or delete a file. At most ${(m.limits || {}).max_requeue_jobs} files a request and ${(m.limits || {}).requeue_per_day} in 24 hours. `
          + "Meant for running files again after an update that fixes their fault. It does not depend on the permission to pause.")) : null,
      m.on ? kv([["Key created", `${when(m.created)}${m.created_by ? ` by ${m.created_by}` : ""}`], [m.expired ? "Ended" : "Ends", when(m.expires)], ["Last used", when(m.last_used)],
        ["Requests in the last 24 hours", (m.used_24h || 0).toLocaleString()], ["Refused requests", (m.refused || 0).toLocaleString()],
        ...(m.may_requeue || m.requeued_24h ? [["Files queued again in the last 24 hours", (m.requeued_24h || 0).toLocaleString()]] : [])]) : null,
      h("div", { class: "actions" },
        h("button", { type: "button", class: m.on ? "quiet" : "", id: "monitor-create", onclick: create }, m.on ? "Replace key" : "Create key"),
        m.on ? h("button", { type: "button", class: "quiet", id: "monitor-off", onclick: off }, "Turn off") : null),
      monitorSetup(m)));
}

function usersPanel() {
  if (!can("admin")) return null;
  if (!state.users) { api("/users").then((u) => { state.users = u; render(); }).catch((e) => toast(e.message)); return null; }
  const reload = async () => { state.users = await api("/users"); render(); };
  const ROLE_HELP = { admin: "everything, including settings and users", operator: "queue, run and cancel work", viewer: "read only" };
  const roleSelect = (id, value, onchange) => h("select", { id, "aria-label": "Role", onchange },
    state.users.roles.slice().reverse().map((r) => h("option", { value: r, selected: r === value }, `${ROLE_NAME[r]}: ${ROLE_HELP[r]}`)));
  const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "never");
  const rows = state.users.users.map((u) => h("tr", {},
    h("td", { class: "name" }, u.username, u.id === state.me.id ? h("span", { class: "msg" }, " (you)") : null),
    h("td", {}, roleSelect(null, u.role, guard(async (e) => {
      try { await api(`/users/${u.id}`, "PUT", { role: e.target.value }); toast(`${u.username} is now ${ROLE_NAME[e.target.value]}. Their open sessions were ended.`); } finally { e.target.blur(); await reload(); }
    }))),
    h("td", { class: "mono", style: "font-size:13px" }, when(u.last_login)),
    h("td", {}, u.must_change ? h("span", { class: "st skip" }, "Must set a new password") : null),
    h("td", {}, h("div", { class: "actions" },
      u.id === state.me.id ? null : h("button", { class: "quiet small", onclick: guard(async () => {
        const temporary = prompt(`New temporary password for ${u.username} (at least ${state.users.min_password} characters). They are signed out and must replace it at their next sign-in.`);
        if (temporary === null) return;
        await api(`/users/${u.id}`, "PUT", { password: temporary }); toast(`Password set for ${u.username}.`); await reload();
      }) }, "Set password"),
      u.id === state.me.id ? null : h("button", { class: "quiet small", onclick: guard(async () => {
        if (!confirm(`Delete the user ${u.username}? They are signed out at once.`)) return;
        await api(`/users/${u.id}`, "DELETE"); toast(`${u.username} deleted.`); await reload();
      }) }, "Delete")))));
  const add = guard(async (e) => {
    e.preventDefault();
    const name = $("#nu-name").value;
    await api("/users", "POST", { username: name, password: $("#nu-pass").value, role: $("#nu-role").value });
    $("#nu-name").value = ""; $("#nu-pass").value = "";
    document.activeElement.blur();
    toast(`${name} created. They set their own password at first sign-in.`); await reload();
  });
  return h("section", { class: "panel block" },
    h("div", { class: "between" }, h("span", { class: "label" }, `Users · ${state.users.users.length}`)),
    h("div", { class: "scroll" }, h("table", { style: "min-width:640px" },
      h("thead", {}, h("tr", {}, ["User name", "Role", "Last sign-in", "", ""].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, rows))),
    h("form", { class: "adduser", onsubmit: add },
      h("div", { class: "field" }, h("label", { for: "nu-name", class: "label" }, "New user"), h("input", { id: "nu-name", type: "text", required: "", maxlength: 64, autocomplete: "off", autocapitalize: "none", spellcheck: "false" })),
      h("div", { class: "field" }, h("label", { for: "nu-pass", class: "label" }, "Temporary password"), h("input", { id: "nu-pass", type: "password", required: "", minlength: state.users.min_password, maxlength: 256, autocomplete: "new-password" })),
      h("div", { class: "field" }, h("label", { for: "nu-role", class: "label" }, "Role"), roleSelect("nu-role", "viewer", null)),
      h("button", { type: "submit" }, "Add user")),
    h("p", { class: "msg", style: "padding:0 12px 4px;margin:0" }, "A forgotten admin password is reset from outside this page: run \"python -m vc.auth reset-admin\" inside the container, or set VC_RESET_ADMIN to a new value (such as today's date) and restart it. Either puts the \"username\" account back to its default password."));
}

// ---------- settings ----------
// Every setting once: [key, label, input, choices, full help]. Which page shows it is in SETTINGS_PAGES below.
const SETTING_FIELDS = [
  ["Output", [
    ["codec", "Codec", "select", [["hevc", "HEVC (H.265)"], ["av1", "AV1"]], "AV1 needs an RTX 40-series, Intel Arc or Radeon RX 7000 or newer; otherwise the CPU encoder is used."],
    ["output_mode", "Output handling", "select", [["directory", "Write to output folder"], ["replace", "Replace original"]], "Replace swaps the original only after every verification check passes. The new file takes the original's name with .mkv; when another file already has that name the job fails, nothing is overwritten and the file is listed under Issues. After a switch from the output folder to Replace, files that were already converted into the output folder count as done and are skipped: Settings > System has a button that clears those marks."],
    ["output_dir", "Output folder", "text", null, "Used when output handling is Write to output folder. Files keep their folders as they lie below the media folder. The folder must exist on mounted storage and must not be a media folder; it may lie inside one, and scans pass over it. New folders take the owner and permissions of the matching media folder."],
    ["backup_dir", "Backup folder for originals", "text", null, "Replace mode only. Leave empty to delete originals after verification. Originals keep their folders as they lie below the media folder, and a backup that is already there is never overwritten: the next one gets a number. The folder must exist on mounted storage; when it is missing, the file fails and its original stays where it is. It may be the same folder as the output folder."],
  ]],
  ["Storage", [
    ["backup_days", "Delete backed-up originals after (days)", "number", null, "0 = never, which is the default. With a number of days, an original is deleted from the backup folder that many days after the app moved it there. Only originals this app backed up itself are deleted, only while the converted file is still in its place, and never a file that was changed or put there by something else. Each deletion is written to the log. The clean-up runs once an hour. A deleted original cannot be restored, downloaded or played side by side."],
    ["min_free_gb", "Hold the queue below this much free space (GB)", "number", null, "0 = no limit. With a limit, no new file starts while a place the app writes to has less free space than this: the work folder, and in Replace original mode the media folders and the backup folder, otherwise the output folder. Files already in work go on. The Queue page shows a warning, and the queue goes on by itself when there is room again."],
  ]],
  ["Development", [
    ["update_check", "Tell me when a newer version is available", "checkbox", null, "A few times a day the app reads two public files of its own source repository on GitHub (the version number and the changelog) and, when a newer version exists, says so to Admins on the Queue page with what changed. Nothing about this installation is sent: no identifier, no settings and no file names. Nothing is ever installed by the app. Off: the app makes no such request."],
    ["dev_mode", "Development mode", "checkbox", null, "Shows the Test bench tab and the Import list button on the Library page. Off by default. Turning it off only hides them: tests that are running go on, and tests and their results are kept."],
  ]],
  ["Quality", [
    ["vmaf_target", "VMAF target (mean)", "number", null, "Average quality the output must reach. 96 is visually transparent for most viewers."],
    ["vmaf_floor", "VMAF floor (worst 1% of frames)", "number", null, "Protects difficult scenes that an average would hide."],
    ["search_depth", "Search depth", "select", [["fast", "Fast"], ["balanced", "Balanced"], ["extended", "Extended"], ["thorough", "Thorough"]], "More configurations (B-frames, AQ) and samples take longer and usually find a smaller file. Counts are for the encoder in use."],
    ["learned_start", "Start the quality search where similar earlier files ended", "checkbox", null, ""],
    ["nvenc_preset", "NVIDIA encoder preset", "select", [["p5", "p5: fastest (default)"], ["p7", "p7: smallest files"]], "Speed against size on NVIDIA cards; quality is held to the same target and the same checks either way. Measured on an RTX 3050: p5 encoded a 1080p episode 1.7 times as fast as p7 at practically the same size and quality; across samples of 11 files p5 came out about 2% larger and p6 about 0.5%. Not used by other encoders."],
    ["min_savings_pct", "Minimum saving (%)", "number", null, "Files that would save less than this are left untouched. Held against the prediction from the samples, and again against the encoded file before it is verified."],
    ["verify_subsample", "Verification coverage", "select", [[0, "Automatic: by the file's length"], [1, "Full: every frame"]], "Automatic scores every frame of a file under 10 minutes. A longer file is first scored at the widest spacing (every 12th, 6th or 3rd frame) that still scores 5,000 frames. A result at every 12th or 6th frame within 0.2 of a limit is scored again at every 3rd frame. A result at every 3rd frame is final once it scored 10,000 frames; with fewer, one within 0.2 of a limit is scored again at every frame. Full scores every frame of every file, which takes several times as long on a film. Frame count and structural checks always cover the whole file."],
    ["max_attempts", "Encode attempts per file", "number", null, "After a whole file misses the target, the next attempt is sized to the miss: a setting already measured on the samples that covers it, or a step worked out from the file's own samples. A retry is skipped when it is predicted to save less than the minimum."],
    ["damaged_sources", "Sources with damaged data", "select", [["keep", "Keep the original and report it"], ["convert", "Convert anyway"]], "While a file is encoded the decoder reports damaged picture or sound data. Converting such a file encodes the damage into the new file for good, so by default the original is kept and listed for replacement. GPU decoding does not report damage; use a thorough health check from the Library for that."],
    ["unsupported_tracks", "Tracks an MKV file cannot hold", "select", [["skip", "Skip the file and name the track"], ["convert", "Convert the audio track to FLAC"], ["drop", "Leave the track out"]], "Some audio, subtitle or attachment tracks cannot be copied into a Matroska (MKV) file as they are. The file is skipped by default and the track is named in the reason. Convert decodes such an audio track and packs it as FLAC, which loses nothing but is larger, and measures it like any converted track; a subtitle or attachment cannot be converted. Leave out removes the track from the output: that is a loss, so it only happens when chosen here, and the job says which track was left out."],
    ["skip_same_codec", "Skip every file already in the target codec", "checkbox", null, ""],
  ]],
  ["Hardware and audio", [
    ["hardware", "Encoder hardware", "select", [["auto", "Automatic"], ["nvidia", "NVIDIA"], ["intel", "Intel"], ["vaapi", "AMD / VAAPI"], ["cpu", "CPU only"]], ""],
    ["cpu_fallback", "Fall back to the CPU encoder when the GPU cannot reach the target", "checkbox", null, ""],
    ["source_check", "Health check before converting", "select", [["off", "Off"], ["quick", "Quick: read every packet"], ["thorough", "Thorough: decode everything on the CPU"]], "Runs before the quality search. A damaged file is handled as set under Sources with damaged data."],
    ["cpu_limit_pct", "Max CPU usage (%)", "cpu", null, "The share of the server's CPU threads that video work may use: decoding, encoding on the CPU, quality scoring and audio checks. The web pages are not limited. Whole cores are used with both their threads, split evenly over the processors, and a few of them are kept free of scoring so the encoder is not held up. If the container itself has a CPU limit (Docker's --cpus), remove it or set it no lower than this: work that uses up the container's limit stalls everything in it."],
    ["concurrency", "Files analyzed at once", "number", null, "How many files have their settings searched at the same time. Analysis runs ahead of the encoder: one file encodes and one is verified at a time, up to 5 analyzed files wait to encode and up to 5 encoded files wait to be verified. Encoding also waits when the output folder is short of space for the next file while others are still to be verified."],
    ["queue_order", "Queue order", "select", [["added", "In the order added"], ["savings", "Biggest possible savings first"]], "Possible savings are the file's size times the share that similar earlier files saved (same codec, resolution, dynamic range and bitrate range). Before any file has finished, the largest files go first. Files the settings would leave untouched go last. It only ranks the queue; every file is still measured. The figure is shown in the Rundown in either order: it is a rough guide, not a promise. A file you press Retry on runs next, whatever the order is. Several retried files run in the order you pressed them."],
    ["audio_mode", "Audio", "select", [["copy", "Copy untouched"], ["auto", "Automatic: decide per file by saving"], ["lossless", "Repack PCM as FLAC (bit-exact)"], ["transparent", "Lossless tracks to high-bitrate Opus"]], "Automatic re-encodes a file's lossless tracks to high-bitrate Opus only when that saves at least the threshold, and copies them otherwise. Every re-encoded track is measured against the source (FLAC bit for bit; Opus by perceptual score, level and sync) and the original track is kept if it fails. Atmos, DTS:X and already-lossy tracks are always copied, and channel count, language, title and flags are kept."],
    ["audio_offer_pct", "Audio saving threshold (% of file)", "number", null, "Automatic applies the audio change at or above this saving. Copy mode only reports it in the job details."],
  ]],
  ["Schedule and appearance", [
    ["pause_on_serious_error", "Pause the queue at a serious error", "checkbox", null, "A single failed file never pauses the queue: its original stays and the next file starts. The queue is paused when a file has failed and the app then finds something the next file would meet too: the output folder, the backup folder or the folder for temporary files is missing or cannot be written to; the graphics card's encoder, which worked when the app started, fails three test encodes in a row; or the last three files all failed for the same reason (files that were deleted while they waited do not count). Files in work go on, no new file starts, the Queue page says why, and the queue stands until someone presses Resume queue. Low space and a library folder that is not mounted are handled apart: the queue waits for those and goes on by itself."],
    ["schedule_enabled", "Only run between these times", "checkbox", null, "New files start only in these hours. A file in progress finishes."],
    ["schedule_start", "Start", "time", null, ""],
    ["schedule_end", "End", "time", null, ""],
    ["theme", "Theme", "select", [["system", "Follow system"], ["dark", "Dark"], ["light", "Light"]], ""],
  ]],
];
SETTING_FIELDS.push(["Daily backup", [
  ["app_backup_enabled", "Back up every day", "checkbox", null, "Off: only Back up now, a restore and a new version make a backup. Existing backups stay."],
  ["app_backup_time", "Time", "time", null, "The daily backup runs while files are converted. A day that was missed because the container was off is made up for at the next start."],
  ["app_backup_days", "Keep backups for (days)", "number", null, "Backups of every kind are deleted this many days after they were made, each time a new one has been written. The newest backup is always kept. 0 keeps every backup."],
  ["app_backup_dir", "App backup folder", "text", null, "Empty means the folder \"backups\" in the app's own folder, on the same disk as its data: that covers a bad update or a damaged database, not the loss of the disk. Any other folder that is mounted into the container can be chosen. It must exist."],
]]);
const FIELD = Object.fromEntries(SETTING_FIELDS.flatMap(([, fields]) => fields).map((f) => [f[0], f]));
// Settings without a field on the page (a test profile can still set them).
const UNLISTED = { cpu_scoring_reserve: "CPU threads kept free of scoring", sample_margin: "Sample margin (VMAF)", sample_seconds: "Sample length (seconds)" };
const settingName = (key) => (FIELD[key] ? (SHORT[key] && SHORT[key][1]) || FIELD[key][1] : UNLISTED[key] || key).replace(/ \(%\)$/, "");
// A setting's value as the page words it: the choice's label, on or off, "no limit".
function settingValue(key, v) {
  if (v === true) return "on";
  if (v === false) return "off";
  if (v === "") return "empty";
  if (key === "cpu_limit_pct") return v > 0 && v < 100 ? `${v}%` : "no limit";
  const options = FIELD[key] && FIELD[key][2] === "select" ? FIELD[key][3] : null;
  const found = options && options.find(([value]) => String(value) === String(v));
  return found ? found[1].split(":")[0] : String(v);
}

// One short line of help per setting; the full text above is then behind "More". [short help, shorter label].
const SHORT = {
  codec: ["AV1 needs an RTX 40-series, Intel Arc, or Radeon RX 7000 or newer."],
  output_mode: ["Replace swaps the original only after every check passes. Another file's name is never taken."],
  backup_days: ["0 = never. Only originals this app backed up; each deletion is logged.", "Delete backed-up originals after (days)"],
  min_free_gb: ["0 = no limit. No new file starts below it; the queue goes on by itself.", "Hold the queue below free space (GB)"],
  output_dir: ["Folders are kept as below the media folder. Must be on mounted storage."],
  backup_dir: ["Leave empty to delete originals after verification. Must be on mounted storage."],
  vmaf_target: ["Average quality to reach. 96 looks the same as the source to most viewers."],
  search_depth: ["Deeper takes longer and usually finds a smaller file."],
  verify_subsample: ["How many frames of the finished file are scored."],
  min_savings_pct: ["Files that save less are left untouched: by prediction, and again by the encoded file's real size."],
  audio_mode: ["Automatic re-encodes lossless tracks only when it saves enough."],
  cpu_limit_pct: ["Share of the server's threads for video work. 100 means no limit."],
  concurrency: ["Searches run ahead of the one encode and one verification."],
  queue_order: ["Ranks the queue only: every file is still measured. A file you press Retry on runs next."],
  pause_on_serious_error: ["Storage that is missing or not writable, an encoder that stopped working, or three files in a row failing alike. A single failed file never pauses."],
  vmaf_floor: ["Protects difficult scenes that an average would hide.", "VMAF floor (worst 1%)"],
  max_attempts: ["Retries after a whole file misses the target."],
  learned_start: ["Saves search time on files like ones already done.", "Start from similar earlier files"],
  source_check: ["Runs before the quality search.", "Health check"],
  damaged_sources: ["What to do when the source's own data is damaged.", "Damaged sources"],
  unsupported_tracks: ["For tracks that cannot be copied into MKV.", "Tracks MKV cannot hold"],
  skip_same_codec: ["Leaves every such file unanalyzed.", "Skip files already in the target codec"],
  audio_offer_pct: ["Automatic changes the audio at or above this saving.", "Audio saving threshold (%)"],
  nvenc_preset: ["p5 encodes faster. p7 makes slightly smaller files.", "NVIDIA preset"],
  cpu_fallback: ["Used when the GPU cannot reach the target.", "Fall back to the CPU encoder"],
  dev_mode: ["Shows the Test bench tab and the Library's Import list button."],
  update_check: ["Reads the published version number from GitHub. Nothing about this installation is sent, and nothing is installed."],
  app_backup_enabled: ["Off: only Back up now, a restore and a new version make a backup. Existing backups stay."],
  app_backup_time: ["Runs while files are converted."],
  app_backup_days: ["Every kind alike. 0 keeps all. The newest backup is always kept."],
  app_backup_dir: ["Empty: the app's own folder, on the same disk as its data. Any other mounted folder can be chosen."],
};

// The pages of the side menu. A setting is on one page only. `when` hides a field that does nothing under the current settings.
// The ids are part of the address (#settings/<id>). Pages that were merged in 0.14.0 keep their old ids as other
// names of the page they went into (SETTINGS_ALIAS), so an address saved before still opens the right page.
const SETTINGS_PAGES = [
  { id: "common", title: "General", groups: [
    ["Output", ["codec", "output_mode", "output_dir", "backup_dir"]],
    ["Quality", ["vmaf_target", "search_depth", "verify_subsample"]],
    ["Savings and audio", ["min_savings_pct", "audio_mode"]],
    ["Speed", ["cpu_limit_pct", "concurrency", "queue_order"]],
    ["Safeguard", ["pause_on_serious_error"]],
    ["Schedule and appearance", ["schedule_enabled", "schedule_start", "schedule_end", "theme"]]] },
  { id: "quality", title: "Quality and files", groups: [
    ["Quality details", ["vmaf_floor", "max_attempts", "learned_start"]],
    ["Files and audio", ["source_check", "damaged_sources", "unsupported_tracks", "skip_same_codec", "audio_offer_pct"]]],
    note: ["HDR sources", "HDR files (HDR10, HDR10+, HLG and Dolby Vision) are left untouched, because the quality measure is not proven for HDR. 10-bit 4K video labelled BT.2020 without a transfer label is left untouched as well: it may be HDR that is not labelled. Each such file says so in its result."] },
  { id: "hardware", title: "Hardware and storage", groups: [
    ["Hardware", ["hardware", "nvenc_preset", "cpu_fallback"]],
    ["Backups and free space", ["backup_days", "min_free_gb"]]] },
  { id: "users", title: "Users", rule: true, admin: true },
  { id: "backup", title: "App backup", admin: true, groups: [["Daily backup", ["app_backup_enabled", "app_backup_time", "app_backup_days", "app_backup_dir"]]] },
  { id: "system", title: "System", groups: [["Updates", ["update_check"]], ["Development", ["dev_mode"]]] },
  { id: "about", title: "About" },
];
const SETTINGS_ALIAS = { general: "common", files: "quality", storage: "hardware" };
const SHOWN_WHEN = {
  output_dir: (s) => s.output_mode === "directory", backup_dir: (s) => s.output_mode === "replace",
  schedule_start: (s) => s.schedule_enabled, schedule_end: (s) => s.schedule_enabled,
};
const pageKeys = (page) => (page.groups || []).flatMap(([, keys]) => keys);

// The log's size on disk, its limits and the purge, under Settings > System beside the log exports. Admin only.
function logPanel() {
  if (!can("admin") || !state.status) return null;
  const redraw = () => (state.view === "settings" ? redrawSettings() : render());   // the settings page is drawn again even under the cursor
  if (!state.logUsage) { api("/logs").then((u) => { state.logUsage = u; redraw(); }).catch(() => {}); return null; }
  const u = state.logUsage, s = state.status.settings;
  const reload = async () => { state.logUsage = await api("/logs"); redraw(); };
  // Each limit is saved like every other setting: when the field is left or Enter is pressed, never while a number is
  // still being typed (the limits delete log files). The arrows of a number field report every step, so a value is
  // saved once it has stood still for a moment. A save the server refuses says why and the field shows what is stored.
  const saveLimit = (key) => (e) => {
    const field = e.target, wanted = Number(field.value);
    clearTimeout(state.logSave && state.logSave[key]);
    const valid = field.value.trim() !== "" && Number.isFinite(wanted);
    // Until the answer is in, a redraw shows the committed value, not the stored one.
    state.logPending = { ...(state.logPending || {}), [key]: valid ? wanted : undefined };
    const settle = () => { state.logPending = { ...(state.logPending || {}), [key]: undefined }; };
    state.logSave = { ...(state.logSave || {}), [key]: setTimeout(guard(async () => {
      if (!valid || wanted === state.status.settings[key]) { settle(); redraw(); return; }
      try { await api("/settings", "PUT", { [key]: wanted }); }
      catch (err) { settle(); redraw(); throw err; }   // the field goes back to what is stored
      await refresh(); settle(); await reload(); toast("Saved.");
    }), CPU_SAVE_AFTER) };
  };
  return [
    h("div", { class: "export-row" },
      h("span", { class: "msg" }, `Log on disk: ${bytes(u.bytes)} in ${u.files} file${u.files === 1 ? "" : "s"}`
        + (u.oldest ? `, oldest entry ${new Date(u.oldest * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}.` : ".")),
      h("div", { class: "actions pair" },
        h("button", { class: "quiet", onclick: guard(reload) }, "Refresh"),
        h("button", { class: "quiet", onclick: guard(async () => {
          if (!confirm(`Purge the log? ${u.files === 1 ? "The log file" : `All ${u.files} log files`} (${bytes(u.bytes)}) will be deleted. This cannot be undone. Export the logs first if you may need them.`)) return;
          const r = await api("/logs/purge", "POST"); toast(`Log purged: ${bytes(r.bytes)} removed.`); await reload();
        }) }, "Purge log"))),
    // Labels above, boxes on one line, help below. No button: each box saves when it is left or Enter is pressed.
    h("div", { class: "loglimits" },
      h("label", { for: "log-mb", class: "label", style: "grid-area:l1" }, "Largest log size (MB)"),
      h("input", { id: "log-mb", type: "number", min: 0, max: 100000, step: 1, value: (state.logPending || {}).log_max_mb ?? s.log_max_mb, style: "grid-area:i1", onchange: saveLimit("log_max_mb") }),
      h("span", { class: "help", style: "grid-area:h1" }, "The oldest log files are deleted once the log passes this size. 0 means no size limit. Saved when you leave the field."),
      h("label", { for: "log-days", class: "label", style: "grid-area:l2" }, "Keep log entries for (days)"),
      h("input", { id: "log-days", type: "number", min: 0, max: 3650, step: 1, value: (state.logPending || {}).log_max_days ?? s.log_max_days, style: "grid-area:i2", onchange: saveLimit("log_max_days") }),
      h("span", { class: "help", style: "grid-area:h2" }, "Older log files are deleted. 0 means no age limit. Whichever limit is reached first applies. Saved when you leave the field."))];
}

// Red is for what stops the work (no quality measurement). A limit the app works within is a warning.
const systemNotices = (s, sys) => [
  sys && sys.cpu && sys.cpu.notice ? h("div", { class: "st skip", style: "padding:10px 12px;white-space:normal" }, sys.cpu.notice) : null,
  sys && !sys.libvmaf ? h("div", { class: "st bad", style: "padding:10px 12px" }, "ffmpeg was built without libvmaf. Quality measurement will fail.") : null,
  sys && sys.gpu_decode && sys.gpu_decode.applicable && !(sys.gpu_decode.available && sys.gpu_decode.measure) ? h("div", { class: "st skip", style: "padding:10px 12px;white-space:normal" }, `The GPU decoder did not pass its self-test, so ${sys.gpu_decode.available ? "only encodes use it" : "the CPU decoder is in use"}: ${sys.gpu_decode.detail}.`) : null,
  sys && sys.audio_metric === false ? h("div", { class: "st skip", style: "padding:10px 12px;white-space:normal" }, "The audio quality metric (Zimtohrli) is not installed. Audio is copied instead of re-encoded to Opus.") : null].filter(Boolean);

// Draw the settings page again although a field of it has the cursor, and put the cursor back.
function redrawSettings() {
  redrawKeeping(() => main.replaceChildren(...viewSettings().filter(Boolean)));
}

function cpuThreads(pct, total) { return pct > 0 && pct < 100 ? Math.max(1, Math.round(total * pct / 100)) : total; }

function systemPanel(st, sys) {
  const s = st.settings;
  return h("section", { class: "panel block" },
    h("div", { class: "between" }, h("span", { class: "label" }, sys ? `System · version ${sys.version}` : "System"),
      h("button", { class: "quiet", onclick: guard(async () => { state.system = await api("/system?refresh=true"); render(); followChecks(); toast(state.system.checking ? "Encoders re-tested. The GPU checks are running." : "Encoders re-tested."); }) }, "Re-test encoders")),
    sys ? h("div", { class: "scroll" }, h("table", { style: "min-width:520px" },
      h("thead", {}, h("tr", {}, ["Encoder", "Hardware", "Status"].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, Object.entries(sys.encoders).map(([name, e]) => h("tr", {}, h("td", { class: "name" }, name), h("td", {}, e.label),
        h("td", {}, e.available ? h("span", { class: "st ok" }, "✓ Available") : h("span", { class: "msg" }, "Not available"))))))) : h("div", { class: "empty" }, "Testing encoders…"),
    h("div", { class: "between", style: "padding:14px 12px 10px" },
      h("span", { class: "msg" }, `Files already processed: ${Object.entries(st.ledger || {}).map(([k, v]) => `${v.toLocaleString()} ${k}`).join(", ") || "none"}. The app remembers every file it has looked at, so none is looked at twice unless the file changes.`),
      h("div", { class: "actions" },
        h("button", { need: "admin", class: "quiet small", onclick: guard(async () => { const r = await api("/ledger/clear?outcome=failed", "POST"); toast(`${r.deleted} failed files forgotten.`); refresh(); }) }, "Forget failed"),
        st.ledger_copies ? h("button", { need: "admin", class: "quiet small", title: "Files that were converted into the output folder while their original stayed in place. They count as done and are skipped. Clearing the marks lets them be converted again, for example after a switch to Replace original.",
          onclick: guard(async () => { if (!confirm(`Clear the "already converted" mark of ${st.ledger_copies.toLocaleString()} file(s) whose output went to the output folder? Their originals are still in place and become eligible for conversion again. Nothing is deleted.`)) return; const r = await api("/ledger/clear?outcome=copies", "POST"); toast(`${r.deleted} marks cleared.`); refresh(); }) }, `Clear ${st.ledger_copies.toLocaleString()} output-folder marks`) : null,
        h("button", { need: "admin", class: "quiet small", onclick: guard(async () => { if (!confirm("Forget every file already processed? The app then looks at all files again when they are added or watched. Converted files are still recognized by their tag and are not converted twice.")) return; const r = await api("/ledger/clear", "POST"); toast(`${r.deleted} processed files forgotten.`); refresh(); }) }, "Forget all"))),
    sys && sys.half_steps && Object.keys(sys.half_steps).length ? h("div", { style: "padding:10px 12px" }, h("div", { class: "label" }, "Half steps of the quality level"),
      h("div", { class: "checks one", style: "margin-top:6px" }, Object.entries(sys.half_steps).map(([name, t]) => h("div", { class: t.usable ? "ok" : "no" }, `${name}: ${t.detail}`)))) : null,
    sys && sys.checking ? h("div", { class: "msg", id: "gpu-checks-running", role: "status", style: "padding:10px 12px" }, "GPU checks running. They take about 20 seconds after a start; the results appear here by themselves.") : null,
    sys && sys.gpu_decode && sys.gpu_decode.applicable ? h("div", { style: "padding:10px 12px" }, h("div", { class: "label" }, "GPU decoding self-test"),
      h("div", { class: "checks one", style: "margin-top:6px" }, [
        ["Decoding for encodes", sys.gpu_decode.available], ["Decoding for quality measurement", sys.gpu_decode.measure],
        ["Selecting frames on the GPU for long files", sys.gpu_decode.select],
        ["Encode frames kept on the GPU, 8-bit sources", (sys.gpu_decode.frames || {})[8]], ["Encode frames kept on the GPU, 10-bit sources", (sys.gpu_decode.frames || {})[10]],
      ].map(([name, ok]) => h("div", { class: ok ? "ok" : "no" }, `${name}: ${ok ? "in use" : "not in use"}`))),
      h("div", { class: "msg", style: "margin-top:6px" }, sys.gpu_decode.detail)) : null,
    sys && sys.cpu ? h("div", { style: "padding:10px 12px" }, h("div", { class: "label" }, "CPU threads for video work"),
      h("div", { class: "msg", style: "margin-top:6px" }, `${sys.cpu.threads} of ${sys.cpu.total} threads (${sys.cpu.percent ? `limit ${sys.cpu.percent}%` : "no limit"}); quality scoring uses ${sys.cpu.scoring_threads} of them`
        + (sys.cpu.quota ? `. The container's own limit is ${sys.cpu.quota} CPUs.` : ". The container has no CPU limit of its own."))) : null);
}

/* Asks twice before something that cannot be taken back. Each step is the app's own window, so a browser
   that offers to stop a page's prompts cannot swallow the second question. */
function askTwice(first, second, go) {
  const step = (s, next) => {
    $("#dialog-body").replaceChildren(h("h2", {}, s.title), ...s.text.map((x) => h("p", { class: "msg" }, x)),
      h("div", { class: "actions", style: "margin-top:18px;justify-content:flex-end" },
        h("button", { class: "quiet", onclick: () => $("#dialog").close() }, "Cancel"),
        h("button", { class: s.last ? "solid" : "", id: s.last ? "ask-second" : "ask-first", onclick: next }, s.button)));
    if (!$("#dialog").open) $("#dialog").showModal();
    $("#dialog-body").querySelector("button.quiet").focus();   // Enter on a window that just opened cancels
  };
  step(first, () => step({ ...second, last: true }, () => { $("#dialog").close(); go(); }));
}

// What quality searches have learned from earlier files. On Settings > System and closed until opened: it is
// read rarely, and its reset is not something to pass by on the way to the statistics.
function learnedPanel() {
  const st = state.stats;
  if (!st) return h("section", { class: "panel block" }, h("div", { class: "empty" }, "Loading what has been learned…"));
  const L = st.learned;
  const files = `${L.files.toLocaleString()} file${L.files === 1 ? "" : "s"}`;
  const reset = () => askTwice(
    { title: "Reset learned quality settings?", button: "Continue",
      text: [`The app has learned from ${files} in ${L.groups.length} group${L.groups.length === 1 ? "" : "s"}. A reset forgets all of it.`,
        "Quality searches then start from the fixed default again, so they take more trials until new files build the history back up. The results of searches do not change, and counters, the files already processed and converted files are not touched."] },
    { title: "Are you sure?", button: "Reset learned quality settings",
      text: [`Learning starts from scratch: nothing learned from the ${files} so far is used again.`, "This cannot be undone from the app."] },
    guard(async () => {
      await api("/statistics/reset?what=learning", "POST");
      state.stats = await api(statsUrl());
      redrawSettings(); toast("Learned quality settings reset.");
    }));
  return h("section", { class: "panel block" },
    h("details", { class: "fold learned", id: "learned", open: !!state.learnedOpen, ontoggle: (e) => { state.learnedOpen = e.target.open; } },
      h("summary", {}, `Learned quality settings · ${files}`),
      h("div", { class: "msg", style: "padding:0 0 12px" },
        `A new file's quality search starts at the level that similar earlier files needed. The search still measures the file and settles on the smallest setting that passes, so this changes how many trials it takes, not the result. ${files} in the history${L.from_tests ? `, ${L.from_tests.toLocaleString()} from the Test bench` : ""}, counted ${L.since ? `since ${new Date(L.since * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : "since the first job"}. A group is used once it has ${L.min_files} files.`,
        L.trials_fixed_start !== null || L.trials_learned_start !== null ? ` Trials per file: ${L.trials_fixed_start !== null ? `${L.trials_fixed_start} from the fixed start (${L.trials_fixed_files} files)` : ""}${L.trials_fixed_start !== null && L.trials_learned_start !== null ? ", " : ""}${L.trials_learned_start !== null ? `${L.trials_learned_start} from a learned start (${L.trials_learned_files} files)` : ""}.` : ""),
      L.groups.length ? h("div", { class: "scroll" }, h("table", { style: "min-width:760px" },
        h("thead", {}, h("tr", {}, ["Encoder", "Source", "Content", "Files", "Typical q", "Range of q", "Sample minus full file, worst 1%", "In use"].map((x) => h("th", { scope: "col" }, x)))),
        h("tbody", {}, L.groups.map((g) => h("tr", {}, h("td", { class: "name" }, g.encoder), h("td", {}, `${CODEC_NAMES[g.codec] || g.codec} · ${g.resolution} · ${g.range}`), h("td", {}, CONTENT_NAMES[g.content] || g.content),
          h("td", { class: "mono" }, g.files), h("td", { class: "mono" }, g.median_q), h("td", { class: "mono" }, `${g.lowest_q} to ${g.highest_q}`),
          h("td", { class: "mono" }, g.p1_gap !== null ? `${g.p1_gap > 0 ? "+" : ""}${g.p1_gap} (${g.p1_gap_files} files)` : ""),
          h("td", {}, g.usable ? h("span", { class: "st ok" }, "✓ Yes") : h("span", { class: "msg" }, "Not yet"))))))) : h("div", { class: "empty" }, "No history yet. It builds up as files are converted or tested."),
      h("div", { class: "actions", style: "margin-top:12px;justify-content:flex-end" },
        h("button", { need: "admin", class: "quiet", onclick: reset }, "Reset learned quality settings"))));
}

// Settings > Hardware and storage: every location mounted into the container and what it is for. An Admin chooses the role of a
// location that has none, and can change a chosen one; the two roles that are set by themselves are only shown.
function locationsPanel() {
  const rows = places().map((p) => h("tr", {},
    h("td", { class: "name" }, p.path),
    h("td", {}, p.fixed ? h("span", { title: p.why }, `${ROLE_LABEL[p.role]} · locked`) : !can("admin") ? ROLE_LABEL[p.role]
      : h("select", { "aria-label": `Role of ${p.path}`, onchange: (e) => { const v = e.target.value; e.target.value = p.role; if (v) chooseRole(p.path, v).then(() => state.view === "settings" && redrawSettings()); } },
        p.role ? null : h("option", { value: "", selected: true }, "Choose a role…"),
        h("option", { value: "library", selected: p.role === "library" }, "Media library"), h("option", { value: "storage", selected: p.role === "storage" }, "Storage"))),
    h("td", { class: "mono", style: "white-space:nowrap" }, p.free !== null && p.free !== undefined ? `${bytes(p.free)} free of ${bytes(p.total)}` : ""),
    h("td", { class: "msg" }, p.why || (p.role === "library"
      ? "Chosen here. Converted, watched, health checked and counted in Statistics; nothing is deleted on request." + (p.held ? ` Can't be switched to Storage right now: ${p.held}` : "")
      : "Chosen here. Browsed, downloaded and deleted by an Admin; never scanned or converted."))));
  return h("section", { class: "panel block" },
    h("h2", { class: "label", style: "margin:0" }, "Locations"),
    h("div", { class: "msg", style: "padding:8px 0 10px" }, "Every folder mounted into the container, except the app's own data folder. A media library is converted and never deleted from; storage can be browsed, downloaded and deleted, and is never scanned or converted. The app does not guess the role of a new location: until one is chosen it can only be browsed. A role marked \"locked\" follows from how the container is set up: the last column says why it cannot be changed and what would unlock it. To add a location, add one more line under \"volumes:\" in the container's configuration and redeploy; it then appears here."),
    rows.length ? h("div", { class: "scroll" }, h("table", { style: "min-width:640px" },
      h("thead", {}, h("tr", {}, ["Location", "Role", "Space", "Why this role"].map((t) => h("th", { scope: "col" }, t)))), h("tbody", {}, rows)))
      : h("div", { class: "empty" }, "No storage is mounted into the container."));
}

// Settings > System, last of all: the factory reset. The word has to be typed, and the server refuses it while a file is in work.
function resetPanel() {
  if (!can("admin")) return null;
  const open = () => {
    const word = h("input", { id: "fr-word", type: "text", autocomplete: "off", "aria-label": "Type RESET to confirm", placeholder: "RESET" });
    const accounts = h("input", { id: "fr-accounts", type: "checkbox", checked: true }), learned = h("input", { id: "fr-learned", type: "checkbox", checked: true });
    const go = h("button", { type: "button", class: "solid small danger", id: "fr-go", disabled: true, onclick: guard(async () => {
      const r = await api("/factory-reset", "POST", { confirm: word.value.trim(), keep_accounts: accounts.checked, keep_learned: learned.checked });
      $("#dialog").close();
      if (r.signed_out) { state.me = null; state.status = null; state.users = null; toast("Factory reset done. Sign in with the built-in account."); render(); return; }
      state.browse = null; state.stats = null; state.system = null; state.users = null;
      await refresh(); toast("Factory reset done."); location.hash = "queue";
    }) }, "Reset to factory settings");
    word.addEventListener("input", () => { go.disabled = word.value.trim() !== "RESET"; });
    openDialog({ title: "Reset to factory settings?", actions: [go] },
      h("p", { class: "msg" }, h("b", {}, "Cleared: "), "all settings, watch folders, the queue, the history, Test bench results, issues, statistics, the files already processed, the library scan, the roles of storage locations and the logs."),
      h("p", { class: "msg" }, h("b", {}, "Never touched: "), "your media files, the originals in the backup folder and every output. Files this app converted are still recognized by the tag inside them, so none is converted a second time. Files that were looked at and kept will be looked at again."),
      h("p", { class: "msg" }, "Afterwards output handling is \"Write to output folder\" again and no backup folder is set: set both up before you convert. The library scan reads every file again."),
      h("div", { class: "field check" }, accounts, h("label", { for: "fr-accounts" }, "Keep user accounts (unticked: every account is removed, everyone is signed out and the built-in account comes back with its default password)")),
      h("div", { class: "field check" }, learned, h("label", { for: "fr-learned" }, "Keep learned quality settings (where the quality search starts for similar files; unticked: learning starts from scratch)")),
      h("p", { class: "msg" }, h("a", { href: "#settings/backup", onclick: () => $("#dialog").close() }, "Make an app backup first"), " (App backup, Back up now) if you may want anything of the present state back. App backups are not touched by a reset and can be restored afterwards, in whole or in parts."),
      h("div", { class: "field" }, h("label", { for: "fr-word", class: "label" }, "Type RESET to confirm"), word));
  };
  return h("section", { class: "panel block" },
    h("div", { class: "between" },
      h("div", {}, h("h2", { class: "label", style: "margin:0" }, "Factory reset"),
        h("div", { class: "msg", style: "margin-top:6px" }, "Brings the app back to how it was installed. Media files, backups and outputs are never touched. Refused while a file is in work.")),
      h("button", { class: "quiet danger", id: "fr-open", onclick: open }, "Factory reset…")));
}

// The folder picker beside the two settings that take a folder. It lists folder names on the storage mounted into
// the container (GET /api/folders, Admins only), and "Use this folder" is offered only for a folder the save would accept.
const FOLDER_SETTINGS = { output_dir: ["output", "output folder"], backup_dir: ["backup", "backup folder"], app_backup_dir: ["appbackup", "app backup folder"] };
async function pickFolder(key, current, choose) {
  const [use, what] = FOLDER_SETTINGS[key];
  const show = async (path) => {
    let found;
    try { found = await api(`/folders?use=${use}&path=${encodeURIComponent(path)}`); }
    catch (e) {
      if (!path) { toast(e.message); return; }
      return show("");   // the stored folder is not on mounted storage (or is gone): start from the top
    }
    const row = (label, to, cls) => h("li", {}, h("button", { type: "button", class: "pickrow " + (cls || ""), onclick: () => show(to) }, label));
    const rows = [
      found.parent !== null ? row(found.parent ? "↑ Up one folder" : "↑ All storage", found.parent, "up") : null,
      ...found.entries.map((e) => row(found.path ? e.name : e.path, e.path)),
    ];
    const usable = found.path && !found.problem;
    openDialog({ title: `Choose the ${what}`, actions: [
      h("button", { type: "button", class: "solid small", disabled: !usable, onclick: () => { $("#dialog").close(); choose(found.path); } }, "Use this folder")] },
      h("div", { class: "mono pickpath", "aria-live": "polite" }, found.path || "Storage mounted into the container"),
      found.path && found.problem ? h("p", { class: "msg", role: "status", style: "margin:8px 0 0" }, found.problem) : null,
      h("ul", { class: "picklist" }, rows),
      found.entries.length ? null : h("p", { class: "msg", style: "margin:10px 0 0" }, found.path ? "No folders inside this one." : "No storage is mounted into the container."),
      h("p", { class: "msg", style: "margin:12px 0 0" }, use === "appbackup"
        ? "Only folders that are mounted into the container are listed. For another folder of the server, see \"Use a folder that is not listed\" on the App backup page."
        : use === "backup"
        ? "The backup folder has to exist already. Create it on your storage first if it is not listed."
        : "A folder that does not exist yet can be typed into the field instead; it is created with the first output."));
  };
  await show(current || "");
}

// Settings > System, Updates: the switch of the check, what the last check found, and Prepare for update.
function updatePanel(st, switchGroup) {
  const u = st.update || {}, n = u.notice, p = u.preparing;
  const checkNow = guard(async () => {
    const r = await api("/update/check", "POST");
    await refresh();
    toast(r.error ? `The published version could not be read: ${r.error}`
      : r.building ? `Version ${r.building} is being built. It is announced once its image can be downloaded, usually within the hour. Running: ${r.running}.`
      : r.latest === r.running ? `Version ${r.running} is the newest.` : `Published version: ${r.latest}. Running: ${r.running}.`);
    if (state.view === "settings") redrawSettings();
  });
  const sys = state.system;
  const state_ = p ? (p.ready ? "It is safe to update now: no file is in work and none starts." : `Preparing for update: ${p.in_work} file${p.in_work === 1 ? "" : "s"} still in work, no new file starts.`) : null;
  return [switchGroup,
    h("section", { class: "panel block", id: "update-panel" },
      h("h2", { class: "label", style: "margin:0" }, `Update · running version ${sys ? sys.version : ""}`),
      h("div", { class: "export-row", style: "padding-top:12px" },
        h("span", { class: "msg" }, n ? h("b", {}, `Version ${n.latest} is available. `) : null,
          u.building ? h("span", { id: "update-building" }, `Version ${u.building} is being built and is announced once its image can be downloaded. `) : null,
          n || u.building ? null : st.settings.update_check ? "No newer version was found at the last check. " : "The check for newer versions is switched off. ",
          st.settings.update_check ? "Check now reads the published version once." : "Switch it on above to use Check now."),
        h("button", { need: "admin", type: "button", class: "quiet", id: "update-check-now", disabled: st.settings.update_check ? null : "", onclick: checkNow }, "Check now")),
      n && (n.entries || []).length ? h("div", { class: "export-row" }, h("details", { class: "more" }, h("summary", {}, "What changed"), whatChanged(n))) : null,
      h("div", { class: "export-row" },
        h("span", { class: "msg" }, h("b", {}, "Prepare for update. "), PREPARE_TEXT, state_ ? h("div", { class: "st " + (p.ready ? "ok" : "skip"), style: "margin-top:6px;white-space:normal" }, state_) : null),
        p ? h("button", { need: "admin", type: "button", class: "quiet", onclick: cancelPrepare }, "Cancel preparation")
          : h("button", { need: "admin", type: "button", onclick: prepareForUpdate }, "Prepare for update")),
      h("div", { class: "export-row" }, h("details", { class: "more", open: p && p.ready ? "" : null }, h("summary", {}, "Install steps"), installSteps(u.image))))];
}

// The system details never wait for the GPU self-tests (some twenty seconds after a start). While the
// answer says `checking` the page shows "GPU checks running" and asks again every two seconds, one
// request at a time, until the results are in.
function loadSystem() {
  if (state.systemLoading) return;
  state.systemLoading = true;
  clearTimeout(state.systemTimer);
  api("/system").then((s) => { state.system = s; if (state.view === "settings") redrawSettings(); })
    .catch((e) => toast(e.message))
    .finally(() => { state.systemLoading = false; followChecks(); });
}
function followChecks() {
  clearTimeout(state.systemTimer);
  if (state.system && state.system.checking) state.systemTimer = setTimeout(loadSystem, 2000);
}

function viewSettings() {
  const st = state.status;
  if (!st) return [h("div", { class: "panel empty" }, "Connecting…")];
  if (!state.system) loadSystem();
  const s = st.settings, sys = state.system;
  const defaults = sys ? sys.defaults : null;
  const locked = !can("admin");
  const pages = SETTINGS_PAGES.filter((p) => !p.admin || !locked);
  const page = pages.find((p) => p.id === state.settingsPage) || pages[0];
  const changed = (key) => !!defaults && key in defaults && JSON.stringify(s[key]) !== JSON.stringify(defaults[key]);
  const save = guard(async (key, value) => {
    const body = { [key]: value };
    // Replace mode with no backup folder deletes originals: asked once, when either setting leads there.
    const after = { ...s, ...body };
    const deleting = (x) => x.output_mode === "replace" && !String(x.backup_dir || "").trim();
    if (deleting(after) && !deleting(s)) {
      if (!confirm(`${key === "backup_dir" ? "Clear the backup folder while Replace original is on" : "Replace originals with no backup folder"}?\n\nEvery original is then deleted once its new file has passed all checks. The app cannot bring a deleted original back.\n\nPress Cancel to keep the setting as it is, then set a backup folder to keep the originals.`)) {
        redrawSettings(); return;
      }
      body.confirm_no_backup = true;
    }
    // The backup clean-up deletes originals for good: asked when it is turned on or made to delete earlier, with what would go now.
    if (key === "backup_days" && value > 0 && (!(s.backup_days > 0) || value < s.backup_days)) {
      let now = "";
      try { const plan = await api(`/storage/cleanup?days=${encodeURIComponent(value)}`); now = plan.files ? `\n\n${plan.files.toLocaleString()} original${plan.files === 1 ? " is" : "s are"} older than that now (${bytes(plan.bytes)}) and will be deleted at the next clean-up, within the hour.` : "\n\nNo original is older than that now."; } catch (e) { /* the question is still asked */ }
      if (!confirm(`Delete backed-up originals ${value} day${value === 1 ? "" : "s"} after their backup?${now}\n\nOnly originals this app backed up itself are deleted, and only while the converted file is still in its place. A deleted original cannot be brought back by the app.`)) { redrawSettings(); return; }
      body.confirm_cleanup = true;
    }
    // Keeping app backups for fewer days deletes the older ones once the next backup is written: asked first, with how many.
    if (key === "app_backup_days" && value > 0 && (!(s.app_backup_days > 0) || value < s.app_backup_days)) {
      const old = ((state.backup && state.backup.files) || []).filter((f) => f.made * 1000 < Date.now() - value * 86400000).length;
      if (old && !confirm(`Keep app backups for ${value} day${value === 1 ? "" : "s"}?\n\n${old.toLocaleString()} of the present backups ${old === 1 ? "is" : "are"} older than that and ${old === 1 ? "is" : "are"} deleted when the next backup has been written. The newest backup is always kept.`)) { redrawSettings(); return; }
    }
    try { await api("/settings", "PUT", body); } catch (e) { redrawSettings(); throw e; }   // the field goes back to what is stored
    if (key === "cpu_limit_pct") state.system = await api("/system");   // the thread counts follow the limit
    if (key.startsWith("app_backup_")) state.backup = await api("/backup");   // the folder's list and the next time follow
    await refresh(); toast("Saved.");
    if (state.view === "settings") redrawSettings();   // fields that depend on another, the Changed marks and the menu's counts
  });
  const depthFallback = { fast: [1, 4], balanced: [2, 6], extended: [3, 8], thorough: [null, 10] };
  const depthLabel = (level, name) => {
    const d = sys && sys.search_depths && sys.search_depths.levels ? sys.search_depths.levels[level] : null;
    const [n, samples] = d ? [d.configurations, d.samples] : depthFallback[level];
    return `${name}: ${n === null ? "all configurations" : n === 1 ? "1 configuration" : `${n} configurations`}, ${samples} samples`;
  };
  const helpFor = (key, full) => {
    const short = SHORT[key] && SHORT[key][0];
    if (!short) return full ? [h("span", { class: "help" }, full)] : [];
    // "More" only where the full text says more than the short line does.
    return [h("span", { class: "help" }, short), full && full.length > short.length + 40 ? h("details", { class: "more" }, h("summary", {}, "More"), h("p", {}, full)) : null];
  };
  const field = (key) => {
    if (SHOWN_WHEN[key] && !SHOWN_WHEN[key](s)) return null;
    let [, label, type, options, full] = FIELD[key];
    label = (SHORT[key] && SHORT[key][1]) || label;
    const id = "set-" + key;
    const mark = changed(key) ? h("span", { class: "chg", title: `Differs from the default (${defaults[key] === "" ? "empty" : key === "cpu_limit_pct" ? "no limit" : defaults[key]})` }, "Changed") : null;
    if (key === "search_depth") options = options.map(([v, t]) => [v, depthLabel(v, t)]);
    if (type === "checkbox") return h("div", { class: "field check" }, h("input", { id, type, checked: s[key], disabled: locked, onchange: (e) => save(key, e.target.checked) }),
      h("div", { class: "checktext" }, h("div", { class: "lab" }, h("label", { for: id }, label), mark), helpFor(key, full)));
    let input, beside = null;
    if (type === "cpu") {
      // Stored as 0 for "no limit"; shown as 100, which says the same and reads as a percentage.
      const total = sys && sys.cpu ? sys.cpu.total : 0;
      const said = (pct) => (total ? `${cpuThreads(pct, total)} of ${total} threads` : "");
      beside = h("span", { class: "mono beside", id: id + "-threads" }, said(s[key]));
      input = h("input", { id, type: "number", min: 1, max: 100, step: 1, value: s[key] || 100, disabled: locked,
        oninput: (e) => { beside.textContent = said(Math.max(0, Math.min(100, Number(e.target.value) || 0))); },
        // The arrows of a number field report every step, so the value is saved once it has stood still for a moment.
        onchange: (e) => {
          const v = Math.round(Number(e.target.value)), wanted = v >= 100 || v <= 0 ? 0 : v;
          clearTimeout(state.cpuSave);
          state.cpuSave = setTimeout(() => { state.cpuSave = null; if (wanted !== (s[key] || 0)) save(key, wanted); }, CPU_SAVE_AFTER);
        } });
      input = h("div", { class: "withnote" }, input, beside);
    } else if (type === "select") {
      const numeric = typeof options[0][0] === "number";
      let opts = options;
      // A value saved by an earlier version that is not on the list stays visible instead of being silently changed.
      if (!opts.some(([v]) => String(v) === String(s[key]))) opts = [...opts, [s[key], `Custom: ${s[key]}`]];
      input = h("select", { id, disabled: locked, onchange: (e) => save(key, numeric ? Number(e.target.value) : e.target.value) },
        opts.map(([v, t]) => h("option", { value: v, selected: String(s[key]) === String(v) }, t)));
    }
    else input = h("input", { id, type, value: s[key], disabled: locked, step: type === "number" ? "any" : null,
      placeholder: key === "app_backup_dir" && state.backup ? state.backup.default_folder : null,   // empty means the app's own folder: show which one
      onchange: (e) => save(key, type === "number" ? Number(e.target.value) : e.target.value) });
    if (FOLDER_SETTINGS[key] && !locked) input = h("div", { class: "withbrowse" }, input,
      h("button", { type: "button", class: "quiet", "aria-label": `Browse for the ${FOLDER_SETTINGS[key][1]}`, onclick: () => pickFolder(key, s[key], (path) => save(key, path)) }, "Browse…"));
    return h("div", { class: "field" }, h("div", { class: "lab" }, h("label", { for: id, class: "label" }, label), mark), input, helpFor(key, full));
  };
  const menu = h("nav", { class: "panel setmenu", "aria-label": "Settings sections" }, pages.flatMap((p) => {
    const differ = pageKeys(p).filter(changed).length;   // only what differs from the defaults is worth a number here
    return [p.rule ? h("hr", {}) : null,
      h("a", { href: `#settings/${p.id}`, "aria-current": p.id === page.id ? "page" : null },
        h("span", {}, p.title),
        differ ? h("span", { class: "end" }, h("span", { class: "mk" }, `${differ} changed`)) : null)];
  }));
  const group = ([title, keys]) => h("section", { class: "panel block" }, h("h2", { class: "label", style: "margin:0" }, title), h("div", { class: "form" }, keys.map(field)));
  if (can("admin") && !state.backup) loadBackup();   // a failed backup is shown above every settings page
  let body;
  if (page.id === "users") body = [usersPanel(), monitorPanel()];
  else if (page.id === "backup") body = [backupPage(group(page.groups[0]))];
  else if (page.id === "about") body = aboutPanels();
  else if (page.id === "system") {
    // The figures move slowly: fetched when the page is opened and again after 15 seconds away from it.
    if (!state.stats || Date.now() - state.statsAt > 15000) {
      state.statsAt = Date.now();
      api(statsUrl()).then((x) => { state.stats = x; if (state.view === "settings" && state.settingsPage === "system") redrawSettings(); }).catch((e) => toast(e.message));
    }
    body = [exportPanel(), ...updatePanel(st, group(page.groups[0])), group(page.groups[1]), systemPanel(st, sys), learnedPanel(), resetPanel()];
  }
  else if (page.id === "hardware") body = [group(page.groups[0]), locationsPanel(), group(page.groups[1])];
  else {
    body = page.groups.map(group);
    if (page.note) body.push(h("section", { class: "panel block" }, h("h2", { class: "label", style: "margin:0" }, page.note[0]), h("div", { class: "msg" }, page.note[1])));
  }
  return [
    locked ? h("div", { class: "panel st skip", style: "padding:12px 16px" }, "Settings can be read here. Only an admin can change them.") : null,
    h("div", { class: "split" }, menu, h("div", { class: "setbody" }, h("div", { id: "sysnotices" }, systemNotices(s, sys), page.id === "backup" ? null : backupNotice()), body))];
}

// ---------- statistics ----------
const SVG_NS = "http://www.w3.org/2000/svg";
function svg(tag, attrs, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v); else el.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) el.append(c.nodeType ? c : document.createTextNode(String(c)));
  return el;
}
function span(sec) {
  if (!sec) return "0 min";
  const hours = sec / 3600;
  return hours >= 48 ? `${(hours / 24).toFixed(1)} days` : hours >= 1 ? `${hours.toFixed(1)} h` : `${Math.max(1, Math.round(sec / 60))} min`;
}
const RANGE_NAMES = { sdr: "SDR", hdr10: "HDR10", hdr10plus: "HDR10+", hlg: "HLG", dv: "Dolby Vision" };
const CODEC_NAMES = { h264: "H.264", hevc: "HEVC", av1: "AV1", mpeg4: "MPEG-4", mpeg2video: "MPEG-2", vc1: "VC-1", vp9: "VP9" };
const CONTENT_NAMES = { animation: "Animation", live_action: "Live action" };

// Under the space saved total: what the waiting files may still save, the sum of the figures the Rundown shows
// file by file (the owner's pick of four drawings: a second, smaller figure in the text colour, so that it is
// not read as space already saved). Nothing is drawn for an empty queue or before any waiting file has a figure.
function queueSavings(q) {
  if (!q || !q.files || q.unread >= q.files) return null;
  const files = `${q.files.toLocaleString()} file${q.files === 1 ? "" : "s"}`;
  return h("span", { class: "possible", id: "queue-savings", title: "The possible savings of the waiting files, added up. A rough figure: it is the sum of what the Rundown shows for each file, and a file likely to be left untouched counts as nothing. Reset counters does not change it." },
    h("b", {}, `+ ${bytes(q.bytes)}`),
    h("span", {}, `possible savings from ${files} in the queue${q.unread ? ` (${q.unread.toLocaleString()} not yet read)` : ""}`));
}

/* Space saved per day: one series, so one colour and no legend. Columns grow from a single
   baseline, are capped at 24px wide and have a rounded top. Hover shows the day's figures. */
function dayChart(days) {
  // Drawn 900 wide and scaled to its panel up to the height the chart may have; in a panel wider than that (a large
  // screen) it is drawn again at the panel's own width, so the days spread over all of it and the text keeps its size.
  const tip = h("div", { class: "tip", hidden: true }), box = h("div", { class: "chartbox" });
  let drawn = 0;
  const draw = (width) => {
    const W = Math.max(900, Math.round(width)), H = Math.round(Math.min(260, 220 * W / 900));
    if (W === drawn) return;
    drawn = W;
    box.replaceChildren(dayChartDrawing(days, W, H, tip), tip);
  };
  draw(900);
  if (window.ResizeObserver) new ResizeObserver((seen) => draw(seen[0].contentRect.width)).observe(box);
  return box;
}
function dayChartDrawing(days, W, H, tip) {
  const left = 64, right = 12, top = 12, bottom = 28;
  const max = Math.max(...days.map((d) => d.saved_bytes), 1);
  const unit = 1024 ** Math.min(4, Math.floor(Math.log(max) / Math.log(1024)));
  const step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find((s) => max / unit / s <= 4) * unit;
  const peak = Math.ceil(max / step) * step;
  const y = (v) => top + (H - top - bottom) * (1 - v / peak);
  const band = (W - left - right) / days.length, bar = Math.min(24, Math.max(2, band - 2));
  const show = (d, e) => {
    tip.replaceChildren(h("b", {}, d.day), h("div", {}, `Saved ${bytes(d.saved_bytes)}`),
      h("div", {}, `${d.converted} converted, ${d.kept} kept, ${d.failed} failed`));
    tip.hidden = false;
    const box = tip.parentElement.getBoundingClientRect();
    tip.style.left = `${Math.min(box.width - 190, Math.max(0, e.clientX - box.left + 12))}px`;
    tip.style.top = `${Math.max(0, e.clientY - box.top - 70)}px`;
  };
  const ticks = [];
  for (let v = 0; v <= peak; v += step) ticks.push(v);
  const every = Math.ceil(days.length / 10);
  const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "Space saved per day. The same figures are in the table below." },
    ticks.map((v) => svg("g", {}, svg("line", { x1: left, x2: W - right, y1: y(v), y2: y(v), class: "grid" }),
      svg("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end", class: "tick" }, v ? bytes(v).replace(".00", "") : "0"))),
    days.map((d, i) => {
      const x = left + band * i + (band - bar) / 2, yy = y(d.saved_bytes), hgt = Math.max(0, H - bottom - yy), r = Math.min(4, bar / 2, hgt);
      return svg("g", {},
        hgt > 0 ? svg("path", { class: "col", d: `M${x},${H - bottom}V${yy + r}Q${x},${yy} ${x + r},${yy}H${x + bar - r}Q${x + bar},${yy} ${x + bar},${yy + r}V${H - bottom}Z` }) : null,
        i % every === 0 ? svg("text", { x: x + bar / 2, y: H - 8, "text-anchor": "middle", class: "tick" }, d.day.slice(5)) : null,
        svg("rect", { x: left + band * i, y: top, width: band, height: H - top - bottom, class: "hit", onmousemove: (e) => show(d, e), onmouseleave: () => { tip.hidden = true; } }));
    }));
  return chart;
}

/* A ring: parts of a whole. parts: [{ name, value, color }], middle: [big text, small text],
   say: (part) => the hover and screen-reader text. Parts at zero draw nothing. A very small part is
   drawn a little wider than its share so it can be seen; the legend beside the ring has the exact shares. */
function ring(title, parts, middle, say) {
  const size = 124, r = 50, thick = 11, gap = 2.4 / r, least = gap + 0.035;
  const shown = parts.filter((p) => p.value > 0), total = shown.reduce((a, p) => a + p.value, 0), c = size / 2;
  const raw = shown.map((p) => Math.max((p.value / total) * 2 * Math.PI, least));
  const scale = (2 * Math.PI) / (raw.reduce((a, b) => a + b, 0) || 1);
  const at = (angle) => `${(c + r * Math.cos(angle)).toFixed(2)},${(c + r * Math.sin(angle)).toFixed(2)}`;
  let angle = -Math.PI / 2;
  const arcs = shown.map((p, i) => {
    const sweep = raw[i] * scale, from = angle + gap / 2, to = angle + sweep - gap / 2;
    angle += sweep;
    const click = p.open ? { class: "slice", onclick: () => openFiles(p.open) } : {};   // the legend row beside it does the same, also by keyboard
    if (shown.length === 1) return svg("circle", { cx: c, cy: c, r, fill: "none", stroke: p.color, "stroke-width": thick, ...click }, svg("title", {}, say(p)));
    return svg("path", { d: `M${at(from)}A${r},${r} 0 ${to - from > Math.PI ? 1 : 0} 1 ${at(to)}`, fill: "none", stroke: p.color, "stroke-width": thick, ...click }, svg("title", {}, say(p)));
  });
  if (!shown.length) arcs.push(svg("circle", { cx: c, cy: c, r, fill: "none", stroke: "var(--line)", "stroke-width": thick }));
  return svg("svg", { viewBox: `0 0 ${size} ${size}`, width: size, height: size, class: "ring", role: "img", "aria-label": `${title}: ${shown.map(say).join("; ") || "nothing yet"}` },
    arcs, svg("text", { x: c, y: c + 4, "text-anchor": "middle", class: "rc" }, middle[0]), svg("text", { x: c, y: c + 20, "text-anchor": "middle", class: "rv" }, middle[1]));
}
// A part that is not the whole never reads "100%", and a part that is not nothing never reads "0%".
const share = (value, total) => { const pct = total ? (100 * value) / total : 0; return pct > 0 && pct < 1 ? "<1%" : pct >= 99.5 && value < total ? ">99%" : `${Math.round(pct)}%`; };
const statsUrl = () => `/statistics?days=${state.statsDays}&folder=${encodeURIComponent(state.statsFolder || "")}`;
const ago = (ts) => {
  const sec = Math.max(0, Date.now() / 1000 - ts);
  if (sec < 90) return "a minute ago";
  if (sec < 3600) return `${Math.round(sec / 60)} minutes ago`;
  if (sec < 36 * 3600) return `${Math.round(sec / 3600)} hour${Math.round(sec / 3600) === 1 ? "" : "s"} ago`;
  return `${Math.round(sec / 86400)} days ago`;
};
const SLOT_COLOR = (slot) => (slot === "other" ? "var(--s-other)" : `var(--s${slot + 1})`);
const LIBRARY_STATE = { new: ["Unanalyzed", "var(--border)"], kept: ["Kept", "var(--accent)"], converted: ["Converted", "var(--ok)"],
  waiting: ["Waiting", "var(--s-other)"], failed: ["Failed", "var(--bad)"], damaged: ["Damaged", "var(--s2)"], unreadable: ["Unreadable", "var(--s4)"] };
// How long a library scan took, in whole seconds rounded up: "took 2 s", "took 1 min 5 s".
const took = (sec) => { const s = Math.max(1, Math.ceil(sec)); return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`; };
// The colours of the watch folders in the space-saved ring: the eight of the palette in turn, the same folder always the same.
const WATCH_COLOR = (i) => (i < 4 ? `var(--s${i + 1})` : `var(--r${(i % 4) + 1})`);
const HEALTH_LOOK = { healthy: ["Healthy", "var(--ok)"], repaired: ["Repaired", "var(--accent)"], repairable: ["Repairable", "var(--warn)"],
  damaged: ["Damaged", "var(--bad)"], unreadable: ["Unreadable", "var(--bad)"] };

// One card of the wall: a ring on the left and its legend on the right. parts: [{ name, files, bytes, color }];
// parts without bytes (health checks) are always counted in files. The figure in brackets beside each share follows
// the page's switch: the part's size when the page counts by size, its files otherwise. `inBrackets` ("size" or
// "files") says so for a ring that is always drawn by size (space saved by folder).
// A size to three figures ("33.7 TB", "102 GB"), for a column where every line must fit on one line. The exact size is in the line's tooltip.
function bytes3(n) {
  if (!n) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = Math.min(units.length - 1, Math.floor(Math.log(Math.abs(n)) / Math.log(1024))), v = n / 1024 ** i;
  if (Math.abs(v) >= 999.5 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${i === 0 || Math.abs(v) >= 99.5 ? v.toFixed(0) : Math.abs(v) >= 9.95 ? v.toFixed(1) : v.toFixed(2)} ${units[i]}`;
}
// One ring with its legend. The legend is one grid of four columns (colour, name, share, figure), so the figures of all
// lines stand under each other and no line splits in two (the owner's pick: four wide panels per row). The figure is
// the part's size to three figures when the page counts by size, and its exact number of files otherwise (`figureAs`
// says which for a ring that is always drawn by size). A name that does not fit is cut, with the whole line as tooltip.
function ringCard(title, parts, bySize, extra, figureAs) {
  const sized = bySize && parts.every((p) => p.bytes !== undefined);
  const inSize = (figureAs ? figureAs === "size" : sized) && parts.every((p) => p.bytes !== undefined);
  const figure = (p) => (inSize ? bytes3(p.bytes) : p.files.toLocaleString());
  const value = (p) => (sized ? p.bytes : p.files);
  const total = parts.reduce((a, p) => a + value(p), 0), files = parts.reduce((a, p) => a + p.files, 0);
  const say = (p) => `${p.name}: ${p.files.toLocaleString()} file${p.files === 1 ? "" : "s"}${p.bytes !== undefined ? `, ${bytes(p.bytes)}` : ""}, ${share(value(p), total)}`;
  const big = sized ? bytes(total).split(" ") : [files.toLocaleString(), files === 1 ? "file" : "files"];
  return h("section", { class: "panel card" }, h("span", { class: "label" }, title),
    h("div", { class: "cb lined" },
      ring(title, parts.map((p) => ({ ...p, value: value(p) })), big, say),
      h("div", { class: "legend lg" }, parts.filter((p) => p.files > 0 || parts.length <= 5).map((p) => {
        const inside = [h("i", { style: `background:${p.color}` }), h("span", { class: "nm" }, p.name), h("span", { class: "pc" }, share(value(p), total)), h("span", { class: "sz" }, figure(p))];
        // The legend row is the real control: a slice under 1% is hard to hit, and a slice cannot be reached by keyboard.
        return p.open && p.files > 0 ? h("button", { type: "button", class: "lrow", title: `${say(p)}. Show these files.`, onclick: () => openFiles(p.open) }, inside) : h("div", { class: "lrow still", title: say(p) }, inside);
      }))),
    extra || null);
}
// One card of bars: [{ name, value, text, title, color, open }]. A row with `open` shows its files when clicked. `wide` fills the row of cards.
function barCard(title, rows, empty, wide) {
  const top = Math.max(...rows.map((r) => r.value), 1);
  return h("section", { class: "panel card" + (wide ? " wide" : "") }, h("span", { class: "label" }, title),
    rows.length ? h("div", { class: "hb" }, rows.map((r) => {
      const inside = [h("div", { class: "between" }, h("span", { class: "hbname" }, r.name), h("span", { class: "mono" }, r.text)),
        h("div", { class: "hbar" }, h("i", { style: `width:${Math.max(0, (100 * r.value) / top).toFixed(1)}%${r.color ? `;background:${r.color}` : ""}` }))];
      return r.open ? h("button", { type: "button", class: "hbrow", title: `${r.title || r.name}. Show these files.`, onclick: () => openFiles(r.open) }, inside)
        : h("div", { class: "hbrow", title: r.title || r.name }, inside);
    })) : h("div", { class: "empty" }, empty));
}

// The Statistics figures are asked for beside the refresh, never inside it: the request reads the whole library, and a
// refresh that waited for it would hold up the header and every other page's data for as long as it takes.
let statsAsking = 0;   // when the request under way was sent; 0 when none is
function loadStats() {
  if (statsAsking) return;
  const url = statsUrl();
  statsAsking = Date.now();
  api(url).then((fresh) => {
    if (url !== statsUrl()) { state.statsAt = 0; return; }   // another period or folder was chosen meanwhile
    const changed = !!state.statsFailed || JSON.stringify(fresh) !== JSON.stringify(state.stats);
    state.stats = fresh; state.statsAt = Date.now(); state.statsFailed = "";
    if (changed && state.view === "stats") render();   // only when something moved, so a tooltip or an open table is not redrawn away
    // The server hands out the library's figures as last worked out and works them out anew beside the answer: ask again soon.
    if (fresh.renewing) setTimeout(() => { if (state.view === "stats" && url === statsUrl()) loadStats(); }, 1500);
  }).catch((e) => {
    state.statsFailed = e.message || "the server did not answer"; state.statsAt = Date.now();
    if (state.view === "stats") render();
  }).finally(() => { statsAsking = 0; });
}
// What a page shows in place of data that is not there yet: that it is loading, after a few seconds that it is still
// working, and when the request failed what the server said, with a button that asks again. Never an endless "Loading…".
const SLOW_LOAD = 5000;
function loadingPanel(id, failed, since, again) {
  if (failed) {
    return h("div", { class: "panel empty", id, role: "alert" }, h("p", {}, `This could not be loaded: ${failed}`),
      h("button", { type: "button", id: id + "-again", onclick: again }, "Try again"));
  }
  const long = since && Date.now() - since > SLOW_LOAD;
  return h("div", { class: "panel empty", id, role: "status" }, long
    ? `Still loading after ${Math.round((Date.now() - since) / 1000)} seconds. The server is busy; this page fills in by itself when the answer arrives.`
    : "Loading…");
}

function viewStats() {
  const st = state.stats;
  if (!st || !st.library) {
    return [loadingPanel("stats-loading", state.statsFailed, statsAsking, () => { state.statsFailed = ""; loadStats(); render(); })];
  }
  const t = st.totals, lib = st.library, bySize = state.statsBy === "size";
  const since = (ts) => (ts ? `since ${new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : "since the first job");
  const reload = async () => { state.stats = await api(statsUrl()); state.statsAt = Date.now(); render(); };
  const reset = (what, question, done) => guard(async () => {
    if (!confirm(question)) return;
    await api(`/statistics/reset?what=${what}`, "POST");
    await reload(); toast(done);
  });
  const scan = guard(async () => { await api("/statistics/scan", "POST"); await reload(); toast("The library scan has started."); setTimeout(guard(reload), 3000); });
  const scanButton = () => h("button", { need: "operator", class: "quiet", disabled: lib.scan.running, onclick: scan }, lib.scan.running ? "Scanning…" : "Scan now");
  const top = (rows) => Math.max(...rows.map((r) => r.saved_bytes), 1);
  const breakdown = (title, first, rows, name) => h("div", { class: "behind" },
    h("div", { class: "label" }, title),
    rows.length ? h("div", { class: "scroll" }, h("table", { style: "min-width:640px" },
      h("thead", {}, h("tr", {}, [first, "Files", "Converted", "Kept", "Failed", "Space saved"].map((x) => h("th", { scope: "col" }, x)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, h("td", { class: "name" }, name(r.name)), h("td", { class: "mono" }, r.files.toLocaleString()),
        h("td", { class: "mono" }, r.converted.toLocaleString()), h("td", { class: "mono" }, r.kept.toLocaleString()), h("td", { class: "mono" }, r.failed.toLocaleString()),
        h("td", { class: "mono" }, h("span", { class: "mag" }, h("i", { style: `width:${Math.max(0, 100 * r.saved_bytes / top(rows)).toFixed(1)}%` })),
          r.converted ? `${bytes(r.saved_bytes)} (${(100 * r.saved_bytes / (r.source_bytes || 1)).toFixed(0)}%)` : "")))))) : h("div", { class: "empty" }, "Nothing yet."));
  const plain = (map) => (v) => map[v] || v;
  const days = [];
  if (st.by_day.length) {  // every day in the window gets a column, also the days nothing ran
    const known = Object.fromEntries(st.by_day.map((d) => [d.day, d]));
    const end = new Date(), first = new Date(st.by_day[0].day + "T12:00:00");
    for (const d = new Date(first); d <= end; d.setDate(d.getDate() + 1)) {
      const key = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
      days.push(known[key] || { day: key, converted: 0, kept: 0, failed: 0, saved_bytes: 0 });
    }
  }
  const fold = (key, title, ...inside) => h("details", { class: "fold", open: !!(state.statsOpen || {})[key], ontoggle: (e) => { state.statsOpen = { ...(state.statsOpen || {}), [key]: e.target.open }; } },
    h("summary", {}, title), inside);
  const short = (path) => path.replace(/\/+$/, "").split("/").pop() || path;

  // The bar: which folder, counted how, and the state of the library scan.
  const scanned = lib.scan.running ? (lib.scan.pool ? `Scanning: ${lib.scan.probed.toLocaleString()} of ${lib.scan.pool.toLocaleString()} new or changed files read.` : "Scanning: listing files.")
    : lib.scanned_at ? `Last library scan ${ago(lib.scanned_at)}${lib.scan_seconds ? `, took ${took(lib.scan_seconds)}` : ""}.${lib.left_out ? ` ${lib.left_out} media folder${lib.left_out === 1 ? " was" : "s were"} missing or empty and left out; the files known there stay listed.` : ""}` : lib.files ? "Last library scan: before this update." : "The library has not been scanned yet.";
  const bar = h("section", { class: "panel libbar" },
    h("label", { class: "label", for: "stats-folder" }, "Library"),
    h("select", { id: "stats-folder", onchange: guard(async (e) => { state.statsFolder = e.target.value; e.target.blur(); await reload(); }) },
      h("option", { value: "", selected: !state.statsFolder }, "All folders"),
      lib.folders.map((f) => h("option", { value: f, selected: state.statsFolder === f, title: f }, short(f)))),
    h("span", { class: "label" }, "Count by"),
    h("div", { class: "sw", role: "group", "aria-label": "Count by" }, [["files", "Files"], ["size", "Size"]].map(([key, name]) =>
      h("button", { class: `quiet small${(state.statsBy || "files") === key ? " on" : ""}`, "aria-pressed": String((state.statsBy || "files") === key), onclick: () => { state.statsBy = key; render(); } }, name))),
    h("span", { class: "msg", style: "flex:1 1 260px" }, `${lib.files.toLocaleString()} video file${lib.files === 1 ? "" : "s"}, ${bytes(lib.bytes)}. ${scanned}`,
      lib.unread ? [" ", h("button", { type: "button", class: "inlink", title: "Show these files: the Unreadable part of the Status ring", onclick: () => openFiles({ status: "unreadable" }) }, `${lib.unread.toLocaleString()} could not be read`),
        ` and ${lib.unread === 1 ? "is" : "are"} left out of the rings below the first.`] : null),
    scanButton());

  const unscanned = !lib.files;
  const libraryRing = (title, key) => (unscanned
    ? h("section", { class: "panel card" }, h("span", { class: "label" }, title), h("div", { class: "empty" }, "Scan the library to fill this."))
    : ringCard(title, lib.rings[key].map((p) => ({ ...p, open: { [key]: p.name }, color: key === "resolution" && p.slot !== "other" ? `var(--r${p.slot + 1})` : SLOT_COLOR(p.slot) })), bySize));
  // Every reason has its own bar, and each bar opens its files. The server counts the bars from the same reading of the
  // library, by the same filters, as the list a bar opens (files.reasons), so a bar and its list show one number.
  // By size the bar's length, the order and the figure are the size of the reason's files, with their count in brackets.
  const reasonSize = (r) => r.bytes || 0;
  // The colour rule: a failure is red, a file kept for a good reason green, any other kept file a warning.
  const REASON_COLOR = (r) => (r.status === "failed" ? "var(--bad)" : r.good ? "var(--ok)" : "var(--warn)");
  const reasons = st.reasons.map((r) => ({ name: r.status === "failed" ? `Failed: ${r.category}` : r.category, value: bySize ? reasonSize(r) : r.files,
    text: bySize ? `${bytes(reasonSize(r))} (${r.files.toLocaleString()})` : r.files.toLocaleString(), color: REASON_COLOR(r),
    title: `${r.status === "failed" ? `Failed: ${r.category}` : r.category}: ${r.files.toLocaleString()} file${r.files === 1 ? "" : "s"}, ${bytes(reasonSize(r))}`,
    open: { status: r.status === "failed" ? "failed" : "kept", reason: r.category, since: st.since || "" } }));
  if (bySize) reasons.sort((a, b) => b.value - a.value);   // the server lists most files first; a sort keeps that order among equals
  // Space saved, one part for each watch folder (the outermost, with everything below it) and one for files outside them all.
  const watched = (st.by_watch || []).map((w, i) => ({ name: w.watched ? short(w.name) : "Unwatched", files: w.files, bytes: Math.max(0, w.saved_bytes),
    color: w.watched ? WATCH_COLOR(i) : "var(--s-other)", open: w.watched && w.files ? { folder: w.name, status: "converted" } : null }));

  return [
    bar,
    h("div", { class: "wall" },
      unscanned
        ? h("section", { class: "panel card" }, h("span", { class: "label" }, "Status"), h("div", { class: "empty" }, "Scan the library to fill this.", h("div", { style: "margin-top:10px" }, scanButton())))
        : ringCard("Status", lib.status.map((s) => ({ name: LIBRARY_STATE[s.name][0], files: s.files, bytes: s.bytes, open: { status: s.name }, color: LIBRARY_STATE[s.name][1] })), bySize,
          h("div", { class: "msg" }, "Every library file once, by what was found out about it last: its conversion, a health check that found it damaged or unreadable, or a scan that could not read it. Reset counters does not change this ring.")),
      h("section", { class: "panel card" },
        h("div", { class: "between" }, h("span", { class: "label" }, "Space saved"),
          h("button", { need: "admin", class: "quiet small", onclick: reset("counters", "Reset the statistics counters? Totals, breakdowns and the space-saved figure start again from zero. The files already processed and the learned quality settings are kept, so no file is looked at again.", "Statistics counters reset.") }, "Reset counters")),
        h("div", { class: "saved" }, h("b", {}, bytes(t.saved_bytes)),
          queueSavings(st.queue),
          h("span", {}, t.converted ? `${t.saved_pct}% of ${bytes(t.source_bytes)} converted` : "Nothing converted yet"),
          h("span", {}, `${t.processed.toLocaleString()} processed: ${t.converted.toLocaleString()} converted${t.retried ? ` (${t.retried} needed a second encode)` : ""}, ${t.kept.toLocaleString()} kept, ${t.failed.toLocaleString()} failed`),
          h("span", {}, `${span(t.processing_seconds)} of processing${t.video_seconds ? ` for ${span(t.video_seconds)} of video` : ""}`),
          t.vmaf_mean !== null ? h("span", {}, `Average VMAF ${t.vmaf_mean.toFixed(1)}${t.vmaf_p1 !== null ? `, worst 1% of frames ${t.vmaf_p1.toFixed(1)}` : ""}`) : null,
          h("span", { class: "msg" }, `Counted ${since(st.since)}`))),
      libraryRing("Codecs", "codec"), libraryRing("Containers", "container"), libraryRing("Resolutions", "resolution"),
      libraryRing("Dynamic range", "range"), libraryRing("Audio", "audio"),
      watched.some((w) => w.files) ? ringCard("Space saved by folder", watched, true, h("div", { class: "msg" }, "One part for each watch folder with everything below it. Files converted outside every watch folder are \"Unwatched\"."), bySize ? "size" : "files")
        : h("section", { class: "panel card" }, h("span", { class: "label" }, "Space saved by folder"), h("div", { class: "empty" }, "Nothing converted yet."))),
    h("div", { class: "row" },
      h("section", { class: "panel block", style: "flex:2 1 520px;min-width:0" },
        h("div", { class: "between" }, h("span", { class: "label" }, "Space saved per day"),
          h("select", { "aria-label": "Period", onchange: guard(async (e) => { state.statsDays = Number(e.target.value); e.target.blur(); await reload(); }) },
            [[30, "Last 30 days"], [90, "Last 90 days"], [365, "Last year"]].map(([v, x]) => h("option", { value: v, selected: state.statsDays === v }, x)))),
        days.length ? dayChart(days) : h("div", { class: "empty" }, "No jobs have finished in this period."),
        days.length ? h("details", { class: "tableview" }, h("summary", {}, "Show as a table"),
          h("div", { class: "scroll" }, h("table", { style: "min-width:520px" }, h("thead", {}, h("tr", {}, ["Day", "Converted", "Kept", "Failed", "Space saved"].map((x) => h("th", { scope: "col" }, x)))),
            h("tbody", {}, [...st.by_day].reverse().map((d) => h("tr", {}, h("td", { class: "mono" }, d.day), h("td", { class: "mono" }, d.converted), h("td", { class: "mono" }, d.kept), h("td", { class: "mono" }, d.failed), h("td", { class: "mono" }, bytes(d.saved_bytes)))))))) : null),
      h("div", { style: "flex:1 1 340px;min-width:0;display:flex" }, barCard("Why files were kept or failed", reasons, "Nothing was kept or failed yet."))),
    h("section", { class: "panel folds" },
      fold("tables", "Tables behind the rings: files, converted, kept, failed and space saved",
        breakdown("By source codec", "Codec", st.by_codec, plain(CODEC_NAMES)),
        breakdown("By resolution", "Resolution", st.by_resolution, (v) => v),
        breakdown("By dynamic range", "Range", st.by_range, plain(RANGE_NAMES)),
        breakdown("By content type", "Content", st.by_content.filter((r) => r.name !== "unknown"), plain(CONTENT_NAMES)),
        breakdown("By queued folder", "Folder", st.by_root, (v) => (v === "unknown" ? "(single files)" : v)),
        h("div", { class: "behind" }, h("div", { class: "label" }, "Why files were kept or failed"),
          st.reasons.length ? h("div", { class: "scroll" }, h("table", { style: "min-width:520px" },
            h("thead", {}, h("tr", {}, ["Outcome", "Reason", "Files", "Size"].map((x) => h("th", { scope: "col" }, x)))),
            h("tbody", {}, st.reasons.map((r) => h("tr", {}, h("td", {}, r.status === "failed" ? h("span", { class: "st bad" }, "Failed") : h("span", { class: "st " + (r.good ? "kept" : "skip") }, "Kept")), h("td", {}, r.category), h("td", { class: "mono" }, r.files.toLocaleString()), h("td", { class: "mono" }, bytes(r.bytes || 0))))))) : h("div", { class: "empty" }, "Nothing yet.")),
        h("div", { class: "behind" }, h("div", { class: "label" }, "File health"),
          st.health.checked || st.health.damaged_in_conversion ? h("div", { class: "scroll" }, h("table", { style: "min-width:420px" },
            h("thead", {}, h("tr", {}, ["Finding", "Files"].map((x) => h("th", { scope: "col" }, x)))),
            h("tbody", {}, st.health.verdicts.map((v) => h("tr", {}, h("td", {}, `Health check: ${v.verdict}`), h("td", { class: "mono" }, v.files.toLocaleString()))),
              st.health.damaged_in_conversion ? h("tr", {}, h("td", {}, "Found damaged while converting, original kept"), h("td", { class: "mono" }, st.health.damaged_in_conversion.toLocaleString())) : null)))
            : h("div", { class: "empty" }, "No health checks have run. Start one from the Library."))),
      fold("encoders", "Encoders used",
        st.encoders.length ? h("div", { class: "scroll" }, h("table", { style: "min-width:640px" },
          h("thead", {}, h("tr", {}, ["Encoder and configuration", "Files", "Median q", "Average speed", "Space saved"].map((x) => h("th", { scope: "col" }, x)))),
          h("tbody", {}, st.encoders.map((e) => h("tr", {}, h("td", { class: "name" }, e.name), h("td", { class: "mono" }, e.files.toLocaleString()), h("td", { class: "mono" }, e.median_q ?? ""),
            h("td", { class: "mono" }, e.fps ? `${e.fps} fps` : ""), h("td", { class: "mono" }, bytes(e.saved_bytes))))))) : h("div", { class: "empty" }, "Nothing yet."))),
  ];
}

// ---------- side-by-side player ----------
/* The original beside the optimized file at #compare/<job id>, opened from a job's details.
   Playing: one video from the server holds the original in its upper half and the optimized file in its
   lower half; it is never shown itself, each new picture is drawn on the canvas, the lower half over the
   whole width and the upper half left of the divider. Paused: the exact picture of each file at full
   resolution is drawn the same way. The page is built once and left out of the regular redraw. */
let cmp = null;
const CMP_KEEP = "#05080c";   // the stage stays dark in both themes

// The player's loudness, remembered in this browser between videos. A page cannot set it on an iPhone or
// iPad (there the device's own buttons do), which the browser shows by not taking the value.
const VOLUME_KEY = "vc-volume";
function savedVolume() {
  let said = NaN;
  try { said = parseFloat(localStorage.getItem(VOLUME_KEY)); } catch (e) { /* storage switched off: full volume */ }
  return said >= 0 && said <= 1 ? said : 1;
}
function volumeCanBeSet() {
  const probe = document.createElement("video");
  probe.volume = 0.5;
  return probe.volume === 0.5;
}
function closeCompare() {
  const c = cmp;
  if (!c) return;
  cmp = null;
  c.token++;
  cmpRelease(c);
  c.video.remove();
  if (c.sized) c.sized.disconnect();
  document.removeEventListener("keydown", c.onKey);
  for (const b of c.still || []) if (b && b.close) b.close();
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
}
// Let go of the stream: the server stops its ffmpeg when the connection closes.
function cmpRelease(c) {
  c.playing = false;
  try { c.video.pause(); } catch (e) { /* not started */ }
  if (c.video.getAttribute("src")) { c.video.removeAttribute("src"); c.video.load(); }
}
const cmpQuery = (c, more) => new URLSearchParams({ session: c.facts.session, ...more }).toString();
const cmpTime = (sec) => { const s = clock(sec); return s.startsWith("00:") ? s.slice(1) : s.replace(/^0/, ""); };

function cmpDraw() {
  const c = cmp;
  if (!c || !c.facts) return;
  const cv = c.canvas, ctx = c.ctx, W = cv.width, H = cv.height, f = c.facts;
  const pw = f.original.width, ph = f.original.height;
  let top = null, bottom = null;
  if (c.exact && c.still) {
    top = [c.still[0], 0, 0, c.still[0].width, c.still[0].height];
    bottom = [c.still[1], 0, 0, c.still[1].width, c.still[1].height];
  } else if (c.video.videoWidth && c.video.readyState >= 2) {
    const vw = c.video.videoWidth, vh = c.video.videoHeight / 2;
    top = [c.video, 0, 0, vw, vh];
    bottom = [c.video, 0, vh, vw, vh];
  } else if (c.drawn) return;   // nothing new to show: what is on the canvas stays
  ctx.fillStyle = CMP_KEEP;
  ctx.fillRect(0, 0, W, H);
  if (!top) return;
  const one = c.zoom === "one", scale = one ? 1 : Math.min(W / pw, H / ph), dw = pw * scale, dh = ph * scale;
  // 1:1 can be moved about; the picture never leaves the stage by more than it has to.
  const room = (size, space) => (size > space ? [space - size, 0] : [(space - size) / 2, (space - size) / 2]);
  const [x0, x1] = room(dw, W), [y0, y1] = room(dh, H);
  c.pan.x = one ? Math.min(x1, Math.max(x0, c.pan.x)) : x0;
  c.pan.y = one ? Math.min(y1, Math.max(y0, c.pan.y)) : y0;
  if (!one) { c.pan.x = (W - dw) / 2; c.pan.y = (H - dh) / 2; }
  ctx.imageSmoothingEnabled = !(one && c.exact);
  ctx.imageSmoothingQuality = "high";
  const line = Math.round(c.split * W);
  ctx.drawImage(...bottom, c.pan.x, c.pan.y, dw, dh);
  ctx.save();
  ctx.beginPath(); ctx.rect(0, 0, line, H); ctx.clip();
  ctx.fillRect(0, 0, line, H);
  ctx.drawImage(...top, c.pan.x, c.pan.y, dw, dh);
  ctx.restore();
  c.drawn = true;
}

function cmpStatus() {
  const c = cmp;
  if (!c || !c.facts) return;
  const f = c.facts, at = Math.min(f.duration, Math.max(0, c.pos));
  c.el.clock.textContent = cmpTime(at);
  c.el.frame.textContent = `${f.variable ? "about frame" : "frame"} ${Math.round(at * f.fps).toLocaleString()}`;
  if (!c.scrub) c.el.seek.value = at;
  c.el.seek.style.setProperty("--at", `${f.duration ? (100 * at) / f.duration : 0}%`);
  c.el.seek.setAttribute("aria-valuetext", cmpTime(at));
  c.el.play.textContent = c.playing ? "❚❚ Pause" : "▶ Play";
  c.el.view.classList.toggle("exact", !!c.exact && !c.loading);
  c.el.wait.hidden = !c.loading;
  c.el.back.disabled = c.playing || c.previous === null || c.previous === undefined;
  c.el.fwd.disabled = c.playing || c.next === null || c.next === undefined;
  c.el.apart.hidden = !c.apart;
  for (const [i, b] of c.el.moments.entries()) b.classList.toggle("on", !c.playing && Math.abs(f.moments[i].t - at) < 0.75 / f.fps);
  for (const [k, b] of Object.entries(c.el.sound)) { b.classList.toggle("on", String(c.sound) === k); b.setAttribute("aria-pressed", String(c.sound) === k); }
  c.el.volume.disabled = c.sound === "off";   // nothing to set while the sound is off, or the files have none
  for (const [k, b] of Object.entries(c.el.zoom)) { b.classList.toggle("on", c.zoom === k); b.setAttribute("aria-pressed", c.zoom === k); }
  c.el.divider.style.left = `${c.split * 100}%`;
  c.el.divider.setAttribute("aria-valuenow", Math.round(c.split * 100));
  c.el.view.classList.toggle("pannable", c.zoom === "one");
}

// What went wrong, in place of the picture or under it. A player taken over elsewhere offers to take it back.
function cmpTrouble(error) {
  const c = cmp;
  if (!c) return;
  cmpRelease(c);
  c.loading = false;
  const again = error.code === "taken_over" ? h("button", { class: "small", onclick: () => { const id = c.id, from = c.from; closeCompare(); main.replaceChildren(...viewCompare(id, from)); } }, "Play here again") : null;
  c.el.trouble.replaceChildren(...[h("span", {}, error.message), again].filter(Boolean));
  c.el.trouble.hidden = false;
  cmpStatus();
}

async function cmpPlay() {
  const c = cmp;
  if (!c || !c.facts) return;
  const my = ++c.token;
  c.el.trouble.hidden = true;
  try {
    const from = c.pos >= c.facts.duration - 0.05 ? 0 : c.pos;   // Play at the end starts over
    const at = await api(`/compare/${c.id}/start?${cmpQuery(c, { t: from })}`);
    if (cmp !== c || my !== c.token) return;
    Object.assign(c, { pos: at.t, t0: at.t, apart: at.apart, previous: at.previous, next: at.next, playing: true, loading: false });
    c.video.muted = c.sound === "off";
    c.video.volume = c.volume;
    c.video.src = `/api/compare/${c.id}/stream?${cmpQuery(c, { t: at.t, back: at.back, audio: c.sound === "off" ? -1 : c.sound, n: my })}`;
    const each = (now, meta) => {
      if (cmp !== c || my !== c.token || !c.playing) return;
      c.exact = false;
      if (!c.scrub) c.pos = c.t0 + (meta ? meta.mediaTime : c.video.currentTime);   // a held seeker thumb decides the position
      cmpDraw(); cmpStatus();
      c.video.requestVideoFrameCallback ? c.video.requestVideoFrameCallback(each) : requestAnimationFrame(() => each());
    };
    c.video.requestVideoFrameCallback ? c.video.requestVideoFrameCallback(each) : requestAnimationFrame(() => each());
    cmpStatus();
    await c.video.play();
  } catch (e) {
    if (cmp === c && my === c.token && e.name !== "AbortError") cmpTrouble(e);
  }
}

// Pause on the picture at or before `t` and fetch that exact picture of both files.
async function cmpShow(t) {
  const c = cmp;
  if (!c || !c.facts) return;
  const my = ++c.token;
  c.playing = false;
  c.video.pause();
  c.pos = Math.min(c.facts.duration, Math.max(0, t));
  c.loading = true;
  c.el.trouble.hidden = true;
  cmpStatus();
  try {
    const at = await api(`/compare/${c.id}/start?${cmpQuery(c, { t: c.pos })}`);
    if (cmp !== c || my !== c.token) return;
    Object.assign(c, { pos: at.t, apart: at.apart, previous: at.previous, next: at.next });
    cmpStatus();
    const picture = async (side) => {
      const res = await fetch(`/api/compare/${c.id}/still?${cmpQuery(c, { side, t: at.t, back: at.back })}`);
      if (!res.ok) {
        const said = await res.json().catch(() => ({}));
        throw Object.assign(new Error(said.detail || res.statusText), { code: said.code || "" });
      }
      return createImageBitmap(await res.blob());
    };
    const both = await Promise.all([picture(0), picture(1)]);
    if (cmp !== c || my !== c.token) { both.forEach((b) => b.close && b.close()); return; }   // overtaken by a newer request
    for (const b of c.still || []) if (b && b.close) b.close();
    Object.assign(c, { still: both, exact: true, loading: false });
    cmpRelease(c);
    cmpDraw(); cmpStatus();
  } catch (e) {
    if (cmp === c && my === c.token && e.code !== "overtaken") cmpTrouble(e);
  }
}

const cmpGo = (t) => { const c = cmp; if (c) { c.pos = t; c.playing ? cmpPlay() : cmpShow(t); } };

function viewCompare(id = state.compareId, from = state.compareFrom) {
  if (cmp && cmp.id === id) return [cmp.root];
  closeCompare();
  const c = cmp = { id, from, token: 0, pos: 0, t0: 0, split: 0.5, zoom: "fit", pan: { x: 0, y: 0 }, sound: 0, volume: savedVolume(), playing: false, exact: false, loading: true, el: {} };
  c.video = h("video", { class: "cmpvideo", playsinline: true, preload: "auto", "aria-hidden": "true", tabindex: "-1" });
  c.video.volume = c.volume;
  document.body.append(c.video);   // outside the page's own area, so no redraw of the page can touch it
  c.canvas = h("canvas", { class: "cmpcanvas", role: "img", "aria-label": "Original on the left of the divider, optimized on the right" });
  c.ctx = c.canvas.getContext("2d");
  const E = c.el;
  E.title = h("span", { class: "mono cmpname" }, `Job ${id}`);
  E.figures = h("span", { class: "msg" });
  // "Go back", whichever page the player was opened from: it leads to that page, and a label naming History was wrong when the
  // details had been opened on the Queue, Issues or Statistics page.
  E.backTo = h("button", { class: "quiet", id: "compare-back", onclick: () => { location.hash = c.from || "#history"; } }, "Go back");
  E.divider = h("div", { class: "cmpdivider", role: "slider", tabindex: "0", "aria-label": "Divider: original on its left, optimized on its right", "aria-valuemin": "0", "aria-valuemax": "100", "aria-orientation": "horizontal" }, h("span", { class: "grip", "aria-hidden": "true" }, "◀▶"));
  E.wait = h("div", { class: "cmpwait", hidden: true }, "Loading exact frame…");
  E.view = h("div", { class: "cmpview" }, c.canvas,
    h("span", { class: "cmptag tl" }, "Original"), h("span", { class: "cmptag tr" }, "Optimized"),
    h("span", { class: "cmptag bl ex" }, "Exact frame"), h("span", { class: "cmptag br ex" }, "Exact frame"), E.divider, E.wait);
  E.trouble = h("div", { class: "cmptrouble st skip", hidden: true, role: "alert" });
  E.single = h("div", { class: "msg", id: "cmp-single", hidden: true, style: "margin:8px 2px 0" });
  E.apart = h("div", { class: "cmptrouble st skip", hidden: true }, "Frames may be one apart in this file: it was converted before version 0.10.0 from a source with a variable frame rate, so its picture times are rounded.");
  E.seek = h("input", { type: "range", class: "cmpseek", min: 0, max: 1, step: 0.001, value: 0, "aria-label": "Position" });
  E.marks = h("div", { class: "cmpmarks" });
  E.play = h("button", { class: "solid cmpplay", onclick: () => (c.playing ? cmpShow(c.pos) : cmpPlay()) }, "▶ Play");
  const icon = (d) => svg("svg", { viewBox: "0 0 16 16", width: 16, height: 16, "aria-hidden": "true" }, svg("path", { d, fill: "currentColor" }));
  E.back = h("button", { class: "quiet icon", "aria-label": "One frame back", title: "One frame back ( , )", onclick: () => cmpShow(c.previous) }, icon("M3 3h2v10H3zM13 3v10L6 8z"));
  E.fwd = h("button", { class: "quiet icon", "aria-label": "One frame forward", title: "One frame forward ( . )", onclick: () => cmpShow(c.next) }, icon("M11 3h2v10h-2zM3 3v10l7-5z"));
  E.clock = h("span", { class: "mono cmpclock" }, "0:00:00");
  E.total = h("span", { class: "mono msg" });
  E.frame = h("span", { class: "mono msg" });
  const pick = (group, key, text, act) => (E[group][key] = h("button", { class: "quiet seg2", onclick: act }, text));
  E.sound = {}; E.zoom = {}; E.moments = [];
  // "Off" stays the one way to mute; the slider sets how loud the chosen sound is, for this and every later video.
  const loud = () => `Volume ${Math.round(c.volume * 100)}%`;
  E.volume = h("input", { type: "range", class: "cmpvolume", id: "cmp-volume", min: 0, max: 100, step: 1, value: Math.round(c.volume * 100), "aria-label": "Volume", title: loud(),
    oninput: (e) => {
      c.volume = Math.min(1, Math.max(0, Number(e.target.value) / 100));
      c.video.volume = c.volume;
      e.target.title = loud();
      try { localStorage.setItem(VOLUME_KEY, String(c.volume)); } catch (err) { /* storage switched off: kept for this video only */ }
    } });
  E.volumeNote = h("span", { class: "msg", id: "cmp-volume-note", hidden: true }, "Volume: use the device's buttons");
  if (!volumeCanBeSet()) { E.volume.hidden = true; E.volumeNote.hidden = false; }
  const sound = (k) => () => { c.sound = k; c.video.muted = k === "off"; if (c.playing && k !== "off") cmpPlay(); else cmpStatus(); };
  E.full = h("button", { class: "quiet icon", "aria-label": "Full screen", title: "Full screen", onclick: () => (document.fullscreenElement ? document.exitFullscreen() : c.root.requestFullscreen().catch((e) => toast(e.message))) },
    icon("M2 2h4v2H4v2H2zM10 2h4v4h-2V4h-2zM2 10h2v2h2v2H2zM12 10h2v4h-4v-2h2z"));
  E.momentRow = h("div", { class: "cmpmoments", hidden: true });
  c.root = h("div", { class: "compare" },
    h("div", { class: "cmptop" }, E.backTo, E.title, E.figures),
    h("section", { class: "panel cmpstage" }, E.view),
    E.single, E.trouble, E.apart,
    h("section", { class: "panel cmpcontrols" },
      h("div", { class: "cmptrack" }, E.marks, E.seek),
      h("div", { class: "cmprow" },
        h("div", { class: "actions" }, E.play, h("button", { class: "quiet", onclick: () => cmpGo(Math.max(0, c.pos - 10)) }, "−10 s"), E.back, E.fwd,
          h("button", { class: "quiet", onclick: () => cmpGo(Math.min(c.facts ? c.facts.duration : 0, c.pos + 10)) }, "+10 s")),
        h("div", { class: "cmpwhere" }, E.clock, E.total, E.frame),
        h("div", { class: "actions", role: "group", "aria-label": "Sound" }, h("span", { class: "label" }, "Sound"), pick("sound", "0", "Original", sound(0)), pick("sound", "1", "Optimized", sound(1)), pick("sound", "off", "Off", sound("off")), E.volume, E.volumeNote),
        h("div", { class: "actions", role: "group", "aria-label": "Size" }, pick("zoom", "fit", "Fit", () => { c.zoom = "fit"; cmpDraw(); cmpStatus(); }),
          pick("zoom", "one", "1:1", () => { c.zoom = "one"; const f = c.facts; c.pan = { x: (c.canvas.width - f.original.width) / 2, y: (c.canvas.height - f.original.height) / 2 }; cmpDraw(); cmpStatus(); }), E.full)),
      E.momentRow));

  // The divider: dragged, or moved with the arrow keys when it has the focus.
  const moveTo = (clientX) => { const box = E.view.getBoundingClientRect(); c.split = Math.min(1, Math.max(0, (clientX - box.left) / box.width)); cmpDraw(); cmpStatus(); };
  const drag = (el, start, move) => el.addEventListener("pointerdown", (e) => {
    if (e.button) return;
    const begun = start(e);
    if (begun === false) return;
    el.setPointerCapture(e.pointerId);
    const on = (m) => move(m, begun), off = () => { el.removeEventListener("pointermove", on); el.removeEventListener("pointerup", off); el.removeEventListener("pointercancel", off); };
    el.addEventListener("pointermove", on); el.addEventListener("pointerup", off); el.addEventListener("pointercancel", off);
    e.preventDefault();
  });
  drag(E.divider, (e) => { E.divider.focus(); moveTo(e.clientX); }, (m) => moveTo(m.clientX));
  // On the picture: Fit moves the divider to the pointer; 1:1 moves the picture about.
  drag(c.canvas, (e) => { if (c.zoom !== "one") { moveTo(e.clientX); return null; } return { x: e.clientX, y: e.clientY, px: c.pan.x, py: c.pan.y }; },
    (m, b) => { if (!b) { moveTo(m.clientX); return; } const r = c.canvas.width / c.canvas.clientWidth; c.pan = { x: b.px + (m.clientX - b.x) * r, y: b.py + (m.clientY - b.y) * r }; cmpDraw(); });
  E.divider.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -0.02, ArrowRight: 0.02, PageDown: -0.1, PageUp: 0.1 }[e.key];
    if (step) c.split = Math.min(1, Math.max(0, c.split + (e.shiftKey ? 5 : 1) * step));
    else if (e.key === "Home") c.split = 0;
    else if (e.key === "End") c.split = 1;
    else return;
    e.preventDefault(); e.stopPropagation(); cmpDraw(); cmpStatus();
  });
  c.onKey = (e) => {
    if (cmp !== c || !c.facts || e.ctrlKey || e.metaKey || e.altKey || ["INPUT", "SELECT", "TEXTAREA", "BUTTON"].includes(e.target.tagName) || $("#dialog").open) return;
    if (e.key === " ") { e.preventDefault(); E.play.click(); }
    else if (e.key === "," && !E.back.disabled) cmpShow(c.previous);
    else if (e.key === "." && !E.fwd.disabled) cmpShow(c.next);
  };
  document.addEventListener("keydown", c.onKey);
  // A button clicked with the mouse lets go of the focus, so Space then plays or pauses instead of pressing that
  // button again (after "Full screen" it would leave full screen). A button reached with the keyboard keeps it.
  c.root.addEventListener("click", (e) => { const button = e.target.closest("button"); if (button && e.detail > 0) button.blur(); });
  // The seeker: the clock follows the thumb, the picture follows once the thumb rests. While the thumb is held
  // (`scrub`), playing neither moves it nor sets the position: each picture of the stream used to put the thumb
  // back, so a drag during playback ended where it began.
  const seekTo = (t) => { clearTimeout(c.seeking); c.seeking = null; if (c.went !== t) { c.went = t; cmpGo(t); } };
  E.seek.addEventListener("input", () => {
    const t = Number(E.seek.value);
    c.scrub = true; c.went = null; c.pos = t;
    clearTimeout(c.seeking); c.seeking = setTimeout(() => seekTo(t), 200);
    cmpStatus();
  });
  const settle = () => {
    if (!c.scrub) return;
    const t = Number(E.seek.value);
    c.scrub = false;
    if (c.went !== t || c.seeking) { c.pos = t; seekTo(t); }   // otherwise it already plays or shows from there
    c.went = null;
    cmpStatus();
  };
  for (const end of ["change", "pointercancel", "blur"]) E.seek.addEventListener(end, settle);
  // Arrow keys on the seeker move five seconds; the bar's own step is a millisecond, which no picture answers to.
  E.seek.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5 }[e.key];
    if (!step || e.ctrlKey || e.metaKey || e.altKey) return;
    e.preventDefault();
    cmpGo(Math.min(c.facts.duration, Math.max(0, c.pos + step)));
  });
  c.video.addEventListener("ended", () => { if (cmp === c && c.playing) cmpShow(c.pos); });
  c.video.addEventListener("error", () => {
    if (cmp !== c || !c.playing) return;
    // The stream stopped: ask where things stand, which also says whether another window took the player.
    api(`/compare/${c.id}/start?${cmpQuery(c, { t: c.pos })}`).then(() => cmpTrouble(new Error("The stream stopped. Press Play to go on from here."))).catch((e) => cmpTrouble(e));
  });
  c.sized = new ResizeObserver(() => {
    const box = E.view.getBoundingClientRect(), ratio = window.devicePixelRatio || 1;
    const w = Math.max(2, Math.round(box.width * ratio)), hgt = Math.max(2, Math.round(box.height * ratio));
    if (c.canvas.width !== w || c.canvas.height !== hgt) { c.canvas.width = w; c.canvas.height = hgt; c.drawn = false; cmpDraw(); }
  });
  c.sized.observe(E.view);

  (async () => {
    try {
      const job = await api(`/jobs/${id}`);
      if (cmp !== c) return;
      const r = job.detail.result || {}, test = job.kind === "test";
      E.title.textContent = base(job.path);
      if (!c.from) c.from = test ? "#tests" : "#history";
      E.figures.replaceChildren(...[["VMAF", r.vmaf_mean], ["1% low", r.vmaf_p1], ["Saved", r.saving_pct !== undefined ? `${r.saving_pct}%` : undefined]]
        .filter(([, v]) => v !== undefined).flatMap(([k, v]) => [`${k} `, h("b", { class: "mono" }, v), "   "]));
      if (!can("operator")) throw new Error("Only operators and admins can open the player.");
      const f = c.facts = await api(`/compare/${id}/open`, "POST");
      if (cmp !== c) return;
      if (f.single) {
        // The original cannot be played any more: the converted file by itself. Both halves of the stream are that
        // file, so the divider, the two names and the second sound choice have nothing to tell apart and are hidden.
        c.root.classList.add("single");
        c.canvas.setAttribute("aria-label", "The converted file");
        E.single.textContent = `This is the converted file by itself. ${f.why}`;
        if (f.kept) {   // a kept original: the one file there is
          c.canvas.setAttribute("aria-label", "The original, which was kept");
          E.single.textContent = `This is the original, which was kept as it is. ${f.why}`;
        }
        E.single.hidden = false;
        E.sound["0"].textContent = "On"; E.sound["1"].hidden = true;
      }
      E.view.style.aspectRatio = `${f.original.width} / ${f.original.height}`;
      E.seek.max = f.duration;
      E.total.textContent = `/ ${cmpTime(f.duration)}`;
      for (const [k, has] of [["0", f.audio.original], ["1", f.audio.optimized]]) { E.sound[k].disabled = !has; if (!has) E.sound[k].title = "This file has no sound track."; }
      c.sound = f.audio.original ? 0 : f.audio.optimized ? 1 : "off";
      E.sound.off.disabled = c.sound === "off";
      if (f.moments.length) {   // jobs from before 0.9.0 have none: no markers, no row
        E.marks.replaceChildren(...f.moments.map((m, i) => h("button", { class: "cmpmark", style: `left:${(100 * m.t) / f.duration}%`, "aria-label": `Moment ${i + 1}, ${cmpTime(m.t)}`, onclick: () => cmpShow(m.t) }, i + 1)));
        E.moments = f.moments.map((m, i) => h("button", { class: "quiet cmpmoment", onclick: () => cmpShow(m.t) },
          h("span", { class: "n" }, i + 1), h("span", { class: "mono" }, cmpTime(m.t)), h("span", { class: "msg" }, `VMAF ${m.vmaf}`)));
        E.momentRow.replaceChildren(h("span", { class: "label" }, "Lowest-scoring moments"), ...E.moments);
        E.momentRow.hidden = false;
      }
      cmpStatus();
      await cmpShow(0);
    } catch (e) {
      if (cmp === c) cmpTrouble(e);
    }
  })();
  return [c.root];
}

// ---------- about ----------
/* The changelog is Markdown in the Keep a Changelog layout. Only what that layout uses is drawn:
   version headings, section headings, bullets, `code` and **bold**. Everything goes through textContent. */
function inlineCode(text) {
  // `code` first, then **bold** in what is left. An unpaired marker is shown as typed.
  return text.split("`").flatMap((part, i) => {
    if (i % 2) return [h("code", {}, part)];
    const bits = part.split("**");
    if (bits.length % 2 === 0) return [part];
    return bits.map((bit, j) => (j % 2 ? h("strong", {}, bit) : bit));
  });
}
function changelogBlock(lines) {
  const out = [];
  let list = null, item = null;
  for (const raw of lines) {
    const line = raw.trimEnd();
    if (line.startsWith("### ")) { list = item = null; out.push(h("h4", {}, line.slice(4))); }
    else if (line.startsWith("- ")) {
      if (!list) { list = h("ul", {}); out.push(list); }
      item = h("li", {}, inlineCode(line.slice(2)));
      list.append(item);
    }
    else if (line.startsWith("  ") && item) item.append(" ", ...inlineCode(line.trim()));
    else if (line.startsWith("# ") || !line.trim()) { if (!line.trim()) item = null; }
    else { list = item = null; out.push(h("p", { class: "msg" }, inlineCode(line))); }
  }
  return out;
}
/* The latest version is drawn in full. Each earlier version shows its "Highlights" section and
   opens to the rest of its entry. A version without highlights is shown closed. */
function changelogNodes(text) {
  const versions = [];
  for (const line of text.split("\n")) {
    if (line.startsWith("## ")) versions.push({ title: line.slice(3).replace(/[\[\]]/g, "").trim(), lines: [] });
    else if (versions.length) versions[versions.length - 1].lines.push(line);
  }
  const out = [];
  versions.forEach((v, index) => {
    out.push(h("h3", {}, v.title));
    if (index === 0) { out.push(...changelogBlock(v.lines)); return; }
    const start = v.lines.findIndex((l) => l.trim() === "### Highlights");
    let end = start < 0 ? -1 : v.lines.findIndex((l, i) => i > start && l.startsWith("### "));
    if (start >= 0 && end < 0) end = v.lines.length;
    const highlights = start < 0 ? [] : v.lines.slice(start + 1, end);
    const rest = start < 0 ? v.lines : [...v.lines.slice(0, start), ...v.lines.slice(end)];
    out.push(...changelogBlock(highlights));
    if (rest.some((l) => l.trim())) out.push(h("details", { class: "fullentry" }, h("summary", {}, `Full changelog for ${v.title.split(" ")[0]}`), ...changelogBlock(rest)));
  });
  return out;
}

// Settings > About: what the app is, its licence and source, the included software and the changelog.
function aboutPanels() {
  if (!state.about) {
    if (!state.aboutLoading) {
      state.aboutLoading = true;
      api("/about").then((a) => { state.about = a; }).catch((e) => toast(e.message)).finally(() => { state.aboutLoading = false; if (state.view === "settings") redrawSettings(); });
    }
    return [h("div", { class: "panel empty" }, "Loading…")];
  }
  const a = state.about;
  const link = (href, text) => h("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);
  const row = (label, value) => h("tr", {}, h("th", { scope: "row" }, label), h("td", {}, value));
  return [
    h("section", { class: "panel block" },
      h("div", { class: "between" }, h("span", { class: "label" }, "About")),
      h("div", { class: "scroll" }, h("table", { class: "facts" }, h("tbody", {},
        row("Application", a.name),
        row("Version", h("span", { class: "mono" }, a.version)),
        row("License", h("span", {}, `${a.license.name} (${a.license.spdx}). `, a.license.text_available ? link("/api/about/license", "Read the full license") : null)),
        row("Source code", link(a.repository, a.repository.replace("https://", ""))),
        row("Report a problem", link(a.issues, a.issues.replace("https://", "")))))),
      h("p", { class: "msg", style: "padding:12px 12px 4px;margin:0" }, a.license.notice)),
    h("section", { class: "panel block" },
      h("div", { class: "between" }, h("span", { class: "label" }, "Included software")),
      h("div", { class: "scroll" }, h("table", { style: "min-width:520px" },
        h("thead", {}, h("tr", {}, ["Component", "Version", "License"].map((t) => h("th", { scope: "col" }, t)))),
        h("tbody", {}, a.components.map((c) => h("tr", {}, h("td", { class: "name" }, c.name), h("td", { class: "mono" }, c.version || ""), h("td", {}, c.license || ""))))))),
    h("section", { class: "panel block" },
      h("div", { class: "between" }, h("span", { class: "label" }, "Changelog")),
      h("div", { class: "prose" }, a.changelog ? changelogNodes(a.changelog) : h("p", { class: "msg" }, "The changelog is not part of this installation."))),
  ];
}
// Settings > System: the settings as a file, and the logs with their limits.
function exportPanel() {
  return h("section", { class: "panel block exports" },
    h("div", { class: "between" }, h("span", { class: "label" }, "Logs")),
    can("admin") ? h("div", { class: "export-row", style: "padding-top:12px" },
      h("span", { class: "msg" }, "Settings, statistics, history and the rest of the app's data are exported and imported on the ", h("a", { href: "#settings/backup" }, "App backup"), " page.")) : null,
    h("div", { need: "admin", class: "export-row" },
      h("span", { class: "msg" }, "Logs, full: the whole stored log, every finished file in full, the files in work, system details and the settings. A large export comes in parts of about 20 MB, each a complete zip. It contains file names and folder paths from your library."),
      h("button", { type: "button", class: "quiet", id: "export-logs", disabled: logExport.busy ? "" : null, onclick: () => prepareExport(false) }, logExport.busy === "full" ? "Writing…" : "Export logs")),
    h("div", { need: "admin", class: "export-row" },
      h("span", { class: "msg" }, "Logs, redacted: the same export with file and folder names replaced by codes and track titles removed. The same name always gets the same code, so a file can still be followed through the log. Read it before sharing."),
      h("button", { type: "button", class: "quiet", id: "export-logs-redacted", disabled: logExport.busy ? "" : null, onclick: () => prepareExport(true) }, logExport.busy === "redacted" ? "Writing…" : "Export redacted logs")),
    exportParts(),
    logPanel());
}

// The log export is written on the server first (it can hold a whole library), then downloaded: one zip, or numbered parts.
const logExport = { busy: "", made: null };
async function prepareExport(redact) {
  if (logExport.busy) return;
  logExport.busy = redact ? "redacted" : "full";
  logExport.made = null;
  const redraw = () => { if (state.view === "settings") redrawSettings(); };   // the export may take a while: the page may be another by then
  redraw();
  try {
    const made = await api(`/export/logs/prepare${redact ? "?redact=true" : ""}`, "POST");
    logExport.made = made;
    if (made.parts.length === 1) h("a", { href: `/api/export/logs/${made.id}/1`, download: "" }).click();   // one zip: it downloads at once
    else toast(`The export has ${made.parts.length} parts. Download each of them below.`);
  } catch (e) {
    toast(e.message || "The export could not be written.");
  } finally {
    logExport.busy = "";
    redraw();
  }
}
function exportParts() {
  const made = logExport.made;
  if (!made) return null;
  const j = made.jobs, many = made.parts.length > 1;
  return h("div", { need: "admin", class: "export-row parts", id: "export-parts" },
    h("span", { class: "msg" }, h("b", {}, `${made.redacted ? "Redacted export" : "Export"} written${many ? ` in ${made.parts.length} parts` : ""}. `),
      `${j.finished.toLocaleString()} finished file${j.finished === 1 ? "" : "s"}, ${j.in_work} in work, ${j.waiting.toLocaleString()} waiting, ${made.log_files} log file${made.log_files === 1 ? "" : "s"}. `,
      many ? "Every part is a complete zip and names its place, so a missing part is noticed. " : "", "Kept for download for one hour."),
    h("div", { class: "partlist" }, made.parts.map((p) => h("a", { class: "btn-link", href: `/api/export/logs/${made.id}/${p.part}`, download: "" },
      many ? `Part ${p.part} of ${p.of} · ${bytes(p.bytes)}` : `Download again · ${bytes(p.bytes)}`))));
}

// ---------- app backup ----------
// Settings > App backup (Admins): every backup on the left; Back up now, the daily backup and export/import on the right.
// The data comes from GET /api/backup, read when a settings page opens and once a second while a backup runs.
const BACKUP_KIND = { daily: "Daily", manual: "Manual", restore: "Before restore", update: "Before update" };
const backupDay = (ts) => new Date(ts * 1000).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
const backupTime = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const backupWhen = (ts) => {
  const day = new Date(ts * 1000), now = new Date(), other = new Date(now); other.setDate(now.getDate() + (ts * 1000 > now ? 1 : -1));
  const name = day.toDateString() === now.toDateString() ? "Today" : day.toDateString() === other.toDateString() ? (ts * 1000 > now ? "Tomorrow" : "Yesterday") : backupDay(ts);
  return `${name}, ${backupTime(ts)}`;
};
function loadBackup() {
  if (state.backupLoading || !can("admin")) return;
  state.backupLoading = true;
  clearTimeout(state.backupTimer);
  api("/backup").then((b) => {
    const was = state.backup;
    if (was && was.running && !b.running && b.last && b.last.ok && b.last.kind === "manual") state.backupMade = b.last;   // "Back up now" has just finished
    state.backup = b;
    if (state.view === "settings") redrawSettings();
  }).catch((e) => { state.backupFailed = e.message; })
    .finally(() => { state.backupLoading = false; if (state.backup && state.backup.running && state.view === "settings") state.backupTimer = setTimeout(loadBackup, 1000); });
}
// The last backup failed and none has succeeded since: shown above every settings page, and on the App backup page itself.
const backupFailure = (b) => (b && b.last && !b.last.ok && (!b.good || b.good.at < b.last.at) ? b.last : null);
function backupNotice() {
  const failed = backupFailure(state.backup);
  if (!can("admin") || !failed) return null;
  return h("div", { class: "st bad", id: "backup-failed-notice", style: "padding:10px 12px;white-space:normal" },
    `The app backup of ${backupWhen(failed.at)} failed: ${failed.error} `, h("a", { href: "#settings/backup" }, "Open App backup"));
}
const backUpNow = guard(async () => {
  state.backupMade = null;
  state.backup = await api("/backup/now", "POST");
  redrawSettings();
  state.backupTimer = setTimeout(loadBackup, 600);
});
function backupPage(dailyGroup) {
  const b = state.backup;
  if (!b) return loadingPanel("backup-loading", state.backupFailed, Date.now(), () => { state.backupFailed = ""; loadBackup(); });
  const failed = backupFailure(b), run = b.running, made = state.backupMade, s = state.status.settings;
  const mb = (n) => `${Math.max(0, Math.round(n / 1048576)).toLocaleString()}`;
  const kind = (f) => (f.kind === "daily" ? "Daily" : h("span", { class: "tag", style: "margin:0" }, BACKUP_KIND[f.kind] || f.kind));
  const list = h("section", { class: "panel block", id: "backup-list" },
    h("div", { class: "between" }, h("h2", { class: "label", style: "margin:0" }, "Backups"),
      h("span", { class: "msg" }, b.files.length ? `${b.files.length.toLocaleString()} file${b.files.length === 1 ? "" : "s"}, ${bytes(b.bytes)} in total` : "")),
    b.files.length ? h("div", { class: "scroll" }, h("table", { class: "bklist", style: "min-width:520px" },
      h("thead", {}, h("tr", {}, ["Made", "Kind", "Size", ""].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, b.files.map((f) => h("tr", {},
        h("td", {}, h("b", {}, backupDay(f.made)), `, ${backupTime(f.made)}`), h("td", {}, kind(f)), h("td", { class: "mono" }, bytes(f.bytes)),
        h("td", {}, h("div", { class: "actions", style: "justify-content:flex-end;flex-wrap:nowrap" },
          h("a", { class: "btn-link small", href: `/api/backup/file/${encodeURIComponent(f.name)}`, download: f.name, title: f.name }, "Download"),
          h("button", { type: "button", class: "quiet small", onclick: () => openRestore({ name: f.name }) }, "Restore…"))))))))
      : h("div", { class: "empty" }, `No backups in ${b.folder} yet. Back up now makes the first one.`));
  const waiting = b.pending ? h("div", { class: "st skip", id: "backup-pending", style: "white-space:normal;margin-top:10px" },
    `A restore waits for the next restart of the container: ${b.pending.everything ? "everything" : (b.pending.parts || []).map((p) => BACKUP_PART[p] || p).join(", ")}, from the backup of ${backupWhen(b.pending.made)}. `,
    h("button", { type: "button", class: "inlink", onclick: guard(async () => { state.backup = await api("/backup/pending", "DELETE"); redrawSettings(); toast("The waiting restore was cancelled."); }) }, "Cancel it")) : null;
  const restored = b.restored && b.restored.applied ? h("div", { class: "msg", style: "margin-top:10px" }, b.restored.ok
    ? `Restored at the start of ${backupWhen(b.restored.at)}, from the backup of ${backupWhen(b.restored.made)}: ${b.restored.everything ? "everything" : b.restored.applied.map((p) => BACKUP_PART[p] || p).join("; ")}.`
    : `At the start of ${backupWhen(b.restored.at)} the waiting restore failed and nothing was changed: ${b.restored.error}`) : null;
  const status = run
    ? [h("div", { class: "bar", style: "margin:12px 0 8px" }, h("i", { style: `width:${run.total ? Math.min(100, (100 * run.done) / run.total).toFixed(0) : 3}%` })),
      h("div", { class: "msg", role: "status", id: "backup-running" }, `Backing up${run.total ? `: ${mb(run.done)} of ${mb(run.total)} MB copied` : ""}. Files in work carry on.`)]
    : failed
      ? [h("div", { class: "st bad", id: "backup-failed", style: "white-space:normal;margin-top:10px" }, `✕ The ${(BACKUP_KIND[failed.kind] || "").toLowerCase()} backup of ${backupWhen(failed.at)} failed`),
        h("div", { class: "msg", style: "margin-top:6px" }, `${failed.error} ${b.good ? `Last good backup: ${backupWhen(b.good.at)}.` : "There is no good backup yet."}${b.next ? ` The app tries again ${backupWhen(b.next).replace(/^T/, "t")}.` : ""}`)]
      : [made ? h("div", { class: "st ok", id: "backup-made", style: "white-space:normal;margin-top:10px" }, `✓ Backup made ${backupWhen(made.at).replace(/^T/, "t")}: ${bytes(made.bytes)}`) : null,
        h("div", { class: "label", style: "margin-top:12px" }, "Last good backup"),
        h("div", { class: "bkbig mono" }, b.good ? backupWhen(b.good.at) : "None yet"),
        h("div", { class: "msg" }, s.app_backup_enabled ? (b.next ? `Next: ${backupWhen(b.next).replace(/^T/, "t")}` : "") : h("span", { class: "st skip" }, "The daily backup is off. "), s.app_backup_enabled ? null : "Existing backups stay; Back up now still works.")];
  const now = h("section", { class: "panel block", id: "backup-now" },
    h("h2", { class: "label", style: "margin:0" }, "App backup"),
    status, waiting, restored,
    h("button", { type: "button", class: "solid", id: "backup-now-button", style: "width:100%;margin-top:14px", disabled: run ? "" : null, onclick: backUpNow }, run ? "Backing up…" : failed ? "Try again now" : "Back up now"));
  const other = h("details", { class: "more", style: "padding:0 12px 12px" }, h("summary", {}, "Use a folder that is not listed"),
    h("p", {}, "The container only sees folders that are mounted into it. To keep backups in another folder of the server, such as /mnt/tank/app-backups:"),
    h("ol", { style: "margin:6px 0 0 18px;padding:0" },
      h("li", {}, "Add this line under ", h("span", { class: "mono" }, "volumes:"), " in the container's configuration, with your own path on the left, and redeploy.",
        h("div", { class: "mono pickpath", style: "margin:6px 0" }, "- /mnt/tank/app-backups:/backups")),
      h("li", {}, "Come back here, press Browse and choose ", h("span", { class: "mono" }, "/backups"), ".")));
  dailyGroup.append(other);
  const exchange = h("section", { class: "panel block", id: "backup-exchange" },
    h("h2", { class: "label", style: "margin:0" }, "Export and import"),
    h("div", { class: "msg", style: "padding:10px 0 12px" }, "One file with the parts you choose. An import shows what is replaced before anything changes."),
    h("div", { class: "actions pair" },
      h("button", { type: "button", id: "export-data", onclick: guard(openExport) }, "Export data…"),
      h("button", { type: "button", class: "quiet", id: "import-data", onclick: () => $("#importData").click() }, "Import data…"),
      h("input", { id: "importData", type: "file", accept: ".zip,.json,application/zip,application/json", hidden: "", onchange: guard(importData) })));
  return h("div", { class: "bk" }, list, h("div", { class: "bkside" }, now, dailyGroup, exchange));
}

const BACKUP_PART = { settings: "Settings and watch folders", accounts: "Accounts", statistics: "Statistics and learned data", ledger: "Record of checked files", history: "History, queue and issues", logs: "Logs" };
// Export data: tick boxes for the parts, each with what it holds now and about how large it is. Only the settings are ticked at first.
async function openExport() {
  const found = await api("/backup/parts"), c = found.counts;
  const n = (count, one, many) => `${(count || 0).toLocaleString()} ${count === 1 ? one : many || one + "s"}`;
  const says = {
    settings: `Every setting, ${n(c.watch_folders, "watch folder")} and the roles of the storage locations.`,
    accounts: `${n(c.users, "user")} with their roles and protected passwords. Keep the file private.`,
    statistics: `Results of ${n(c.results, "finished file")}, and what quality searches learned from them. Holds file paths.`,
    ledger: `${n(c.checked, "file")} already looked at, so they are not analyzed again. Holds file paths.`,
    history: `${n(c.finished, "finished file")} with details, ${(c.waiting || 0).toLocaleString()} waiting, ${n(c.issues, "issue")}. Holds file paths.`,
    logs: `${n(c.log_files, "log file")}. Only a full restore puts them back. Holds file paths.`,
  };
  const ticked = new Set(["settings"]);
  const draw = () => {
    const chosen = found.parts.filter((p) => ticked.has(p.id)), size = chosen.reduce((a, p) => a + p.bytes, 0);
    const pick = (ids) => () => { ticked.clear(); ids.forEach((i) => ticked.add(i)); draw(); };
    const go = h("button", { type: "button", class: "solid", id: "export-go", disabled: chosen.length ? null : "", onclick: guard(async () => {
      go.disabled = true; go.textContent = "Writing…";
      const made = await api("/backup/export", "POST", { parts: [...ticked] });
      $("#dialog").close();
      const link = h("a", { href: `/api/backup/export/${made.token}`, download: made.name });
      document.body.append(link); link.click(); link.remove();
      toast(`Export written: ${bytes(made.bytes)}.`);
    }) }, `Export ${chosen.length} part${chosen.length === 1 ? "" : "s"}`);
    openDialog({ title: "Export data", actions: [] },
      h("div", { class: "between", style: "margin-bottom:6px" }, h("span", { class: "msg" }, "Choose what goes into the file."),
        h("div", { class: "actions" }, h("button", { type: "button", class: "quiet small", onclick: pick(found.parts.map((p) => p.id)) }, "Select everything"),
          h("button", { type: "button", class: "quiet small", onclick: pick(["settings"]) }, "Settings only"))),
      found.parts.map((p) => h("label", { class: "bkpart", for: `exp-${p.id}` },
        h("input", { id: `exp-${p.id}`, type: "checkbox", checked: ticked.has(p.id), onchange: (e) => { if (e.target.checked) ticked.add(p.id); else ticked.delete(p.id); draw(); } }),
        h("span", {}, h("b", {}, p.title), h("span", { class: "msg" }, says[p.id])),
        h("span", { class: "mono" }, bytes(p.bytes)))),
      h("div", { class: "between", style: "margin-top:16px" },
        h("span", { class: "msg" }, `${chosen.length} part${chosen.length === 1 ? "" : "s"}, about ${bytes(size)} before compression${ticked.size === found.parts.length ? ". With everything ticked the file is a full backup." : ""}`),
        h("div", { class: "actions" }, h("button", { type: "button", class: "quiet", onclick: () => $("#dialog").close() }, "Cancel"), go)));
  };
  draw();
}

// Import data: a file exported or backed up here (zip), or a settings file of an earlier version (JSON).
async function importData(e) {
  const file = e.target.files[0];
  if (!file) return;
  if (/\.json$/i.test(file.name)) return importSettings(e);
  e.target.value = "";   // the same file can be chosen again
  const limit = (state.backup && state.backup.upload_bytes) || 50 * 1048576;
  if (file.size > limit) throw new Error(`That file is larger than the page may send (${bytes(limit)}). Put it into the app backup folder (${state.backup ? state.backup.folder : "see the App backup page"}) and restore it from the list.`);
  toast("Sending the file…");
  const res = await fetch("/api/backup/upload", { method: "POST", headers: { "Content-Type": "application/zip" }, body: file });
  if (!res.ok) { let detail = res.statusText; try { detail = (await res.json()).detail || detail; } catch (err) { /* not JSON */ } throw new Error(detail); }
  await openRestore({ upload: (await res.json()).upload });
}

// The restore window, for a backup of the list and for an imported file: what the file holds beside what is there now,
// everything or chosen parts, and what is replaced when. Nothing changes before the last button.
async function openRestore(source) {
  toast("Checking the file…");
  const r = await api("/backup/inspect", "POST", source);
  let everything = false;
  const ticked = new Set();
  const draw = () => {
    const parts = r.parts.filter((p) => !p.full_only && !p.problem);
    const chosen = everything ? r.parts : parts.filter((p) => ticked.has(p.id));
    const now = chosen.filter((p) => !p.at_restart && !everything), later = everything ? chosen : chosen.filter((p) => p.at_restart);
    const names = (list) => list.map((p) => p.title).join(", ");
    const go = h("button", { type: "button", class: "solid", id: "restore-go", disabled: chosen.length ? null : "", onclick: guard(async () => {
      go.disabled = true; go.textContent = "Backing up the present state…";
      let done;
      try { done = await api("/backup/restore", "POST", { id: r.id, everything, parts: everything ? [] : [...ticked] }); } catch (err) { draw(); throw err; }
      $("#dialog").close();
      if (done.signed_out) { state.me = null; state.status = null; state.users = null; state.backup = null; toast("Restored. The accounts were replaced: sign in again."); render(); return; }
      state.stats = null; state.backup = null; state.system = null;
      await refresh();
      toast(done.at_restart.length ? `${done.now.length ? "Restored. " : ""}${done.at_restart.length === r.parts.length ? "Everything" : names(r.parts.filter((p) => done.at_restart.includes(p.id)))} will be replaced when the container restarts.` : "Restored.");
      if (state.view === "settings") redrawSettings();
    }) }, everything ? "Restore everything" : `Restore ${chosen.length} part${chosen.length === 1 ? "" : "s"}`);
    const row = (p) => h("tr", {},
      h("td", {}, p.full_only || p.problem ? null : h("input", { type: "checkbox", id: `res-${p.id}`, "aria-label": p.title, checked: everything || ticked.has(p.id), disabled: everything ? "" : null,
        onchange: (e) => { if (e.target.checked) ticked.add(p.id); else ticked.delete(p.id); draw(); } })),
      h("td", {}, h("label", { for: `res-${p.id}` }, h("b", {}, p.title)), p.at_restart ? h("div", { class: "msg" }, "At the next restart") : null),
      h("td", {}, p.backup), h("td", {}, p.problem ? h("span", { class: "st bad", style: "white-space:normal" }, p.problem) : p.full_only && !everything ? "Only with everything" : p.present));
    const notes = [
      chosen.length ? h("b", {}, `${everything ? "Everything is" : chosen.length === 1 ? "One part is" : `${chosen.length} parts are`} replaced, not merged.`) : null,
      now.length ? ` ${names(now)} ${now.length === 1 ? "is" : "are"} replaced at once.` : null,
      later.length ? ` ${everything ? "Everything, the logs included, is" : names(later) + (later.length === 1 ? " is" : " are")} replaced at the next restart of the container; what was finished since this backup then leaves the history, and the files themselves are not touched.` : null,
      (everything || ticked.has("accounts")) && r.parts.some((p) => p.id === "accounts") ? " The accounts of the backup take the place of the present ones and everyone is signed out." : null,
      r.deletes_originals && (everything || ticked.has("settings")) ? h("div", { class: "st bad", style: "white-space:normal;margin-top:6px" }, "The settings in this backup delete every original once its new file has passed all checks (Replace original with no backup folder).") : null,
      r.cleans_backups && (everything || ticked.has("settings")) ? h("div", { class: "st bad", style: "white-space:normal;margin-top:6px" }, "The settings in this backup turn the clean-up of backed-up originals on, or make it delete earlier.") : null,
      h("div", { style: "margin-top:6px" }, "The present state is backed up first (\"Before restore\" in the list), so a restore can be undone.")];
    openDialog({ title: r.name || r.made ? `Restore the backup of ${new Date(r.made * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : "Restore", actions: [] },
      h("div", { style: "margin-bottom:10px" }, h("span", { class: "st ok" }, "✓ File checked "), h("span", { class: "msg" }, ` ${r.full ? "Complete" : "Chosen parts"}, made by version ${r.version}, ${bytes(r.bytes)}.`)),
      h("div", { class: "bkchoice" },
        r.full ? h("label", { for: "res-all" }, h("input", { type: "radio", name: "res-scope", id: "res-all", checked: everything, onchange: () => { everything = true; draw(); } }),
          h("span", {}, h("b", {}, "Everything"), h("span", { class: "msg" }, "For a reinstall. Includes the logs. Applied when the container restarts."))) : null,
        h("label", { for: "res-some" }, h("input", { type: "radio", name: "res-scope", id: "res-some", checked: !everything, onchange: () => { everything = false; draw(); } }),
          h("span", {}, h("b", {}, "Only the parts chosen below"), h("span", { class: "msg" }, "Everything else stays as it is now.")))),
      h("div", { class: "scroll" }, h("table", { style: "min-width:620px" },
        h("thead", {}, h("tr", {}, ["", "Part", "In the backup", "Replaced by it"].map((t) => h("th", { scope: "col" }, t)))),
        h("tbody", {}, r.parts.map(row)))),
      h("div", { class: "bkwarn", id: "restore-notes" }, notes),
      h("div", { class: "actions", style: "margin-top:16px;justify-content:flex-end" }, h("button", { type: "button", class: "quiet", onclick: () => $("#dialog").close() }, "Cancel"), go));
  };
  draw();
}

// ---------- settings import ----------
async function importSettings(e) {
  const file = e.target.files[0];
  e.target.value = "";  // the same file can be chosen again
  if (!file) return;
  if (file.size > 1024 * 1024) throw new Error("That file is too large to be a settings export.");
  let data;
  try { data = JSON.parse(await file.text()); } catch (err) { throw new Error("That file is not JSON, so it is not a settings export."); }
  const plan = await api("/import/settings", "POST", { data });
  const show = (v) => (typeof v === "boolean" ? (v ? "on" : "off") : v === "" ? "(empty)" : String(v));
  const w = plan.watch_folders;
  const todo = plan.changes.length + w.add.length + w.update.length;
  const list = (title, items) => (items.length ? [h("h3", {}, title), h("ul", { class: "plain" }, items.map((t) => h("li", {}, t)))] : []);
  $("#dialog-body").replaceChildren(...[
    h("h2", {}, `Import settings from ${file.name}`),
    h("p", { class: "msg" }, `${plan.source_version ? `Exported by version ${plan.source_version}. ` : ""}${plan.unchanged} setting${plan.unchanged === 1 ? "" : "s"} already match.`
      + (todo ? "" : " Nothing would change.")),
    plan.deletes_originals ? h("p", { class: "dangerline", role: "alert" }, "After this import, Replace original is on with no backup folder: every original is deleted once its new file has passed all checks, and the app cannot bring it back.") : null,
    plan.cleans_backups ? h("p", { class: "dangerline", role: "alert" }, "After this import, the backup clean-up is on or deletes earlier than now: originals in the backup folder are deleted for good once they are older than the days set.") : null,
    plan.changes.length ? h("h3", {}, `Settings that change · ${plan.changes.length}`) : null,
    plan.changes.length ? h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Setting", "Now", "After import"].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, plan.changes.map((c) => h("tr", {}, h("td", { class: "name" }, c.key), h("td", { class: "mono" }, show(c.from)), h("td", { class: "mono" }, show(c.to))))))) : null,
    ...list(`Watch folders added · ${w.add.length}`, w.add.map((f) => `${f.path} (every ${f.interval_minutes} min${f.enabled ? "" : ", disabled"})`)),
    ...list(`Watch folders updated · ${w.update.length}`, w.update.map((f) => `${f.path} (every ${f.interval_minutes} min${f.enabled ? "" : ", disabled"})`)),
    ...list(`Left out: values this version does not accept · ${plan.invalid.length}`, plan.invalid.map((x) => `${x.key} = ${x.value}: ${x.reason}`)),
    ...list(`Left out: settings this version does not have · ${plan.unknown.length}`, plan.unknown),
    ...list(`Left out: settings that were removed from the app · ${(plan.retired || []).length}`, plan.retired || []),
    ...list(`Left out: watch folders that cannot be used here · ${w.invalid.length}`, w.invalid.map((x) => `${x.path}: ${x.reason}`)),
    h("div", { class: "actions", style: "margin-top:18px" },
      todo ? h("button", { onclick: guard(async () => {
        const done = await api("/import/settings", "POST", { data, apply: true });
        $("#dialog").close(); state.watches = null; state.logUsage = null; await refresh(); render();
        toast(`Imported: ${done.changes.length} setting${done.changes.length === 1 ? "" : "s"} changed, ${done.watch_folders.add.length + done.watch_folders.update.length} watch folder change${done.watch_folders.add.length + done.watch_folders.update.length === 1 ? "" : "s"}.`);
      }) }, `Apply ${todo} change${todo === 1 ? "" : "s"}`) : null,
      h("button", { class: "quiet", onclick: () => $("#dialog").close() }, todo ? "Cancel" : "Close"))].filter(Boolean));
  if (!$("#dialog").open) $("#dialog").showModal();
}

// ---------- the file list behind the Statistics rings ----------
// A slice, a legend row, a reason or "could not be read" opens this page with its filter in the address:
// #files?status=kept&folder=…&codec=…&q=…&sort=size&down=1&page=2&file=<key>. Every filter lives in the address, so
// Back, reload and a second tab work. The page keeps its elements (as the player does): the 2-second refresh does
// not redraw it, and only what the address changed is fetched again. A file is named by a key, never by its path.
const FILE_RINGS = [["codec", "Codec"], ["container", "Container"], ["resolution", "Resolution"], ["range", "Dynamic range"], ["audio", "Audio"]];
const FILE_SORTS = { name: "file name", directory: "directory", status: "status", codec: "codec", resolution: "resolution", range: "dynamic range", audio: "audio", size: "size" };
let filesUI = null;
const filesHash = (params) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== "" && v !== null && v !== undefined && v !== false) q.set(k, v);
  const s = q.toString();
  return "#files" + (s ? "?" + s : "");
};
const openFiles = (params) => { location.hash = filesHash({ folder: state.statsFolder || "", ...params }); };
const day = (ts) => new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
const healthName = (v) => (HEALTH_LOOK[v] || [v])[0];

function viewFiles() {
  if (!filesUI) filesUI = buildFiles();
  filesSync();
  return [filesUI.root];
}

function buildFiles() {
  const u = { els: {}, listKey: null, fileKey: "", list: null, info: null, choices: null, typing: null };
  const E = u.els;
  E.crumb = h("div", { class: "fcrumb" });
  E.filters = h("div", { class: "ffilters" });
  E.table = h("div", { class: "scroll ftable" });
  E.foot = h("div", { class: "pager" });
  E.list = h("section", { class: "panel flist", "aria-label": "Files" }, h("div", { class: "between fviews" }, h("span", { class: "label" }, "All files"), libraryViews("files")), E.crumb, E.filters, E.table, E.foot);
  E.panel = h("aside", { class: "panel fpanel", "aria-label": "File information", hidden: true });
  u.root = h("div", { class: "files" }, E.list, E.panel);
  u.root.addEventListener("keydown", (e) => { if (e.key === "Escape" && u.fileKey && !["INPUT", "SELECT"].includes(e.target.tagName)) filesSet({ file: "" }, true); });
  filesUI = u;   // set here already: loadFilesChoices() reads it
  loadFilesChoices();
  return u;
}

// Change the address. `keep` leaves the page and the open file as they are (sorting, opening a file); a filter drops both.
function filesSet(changes, keep, quiet) {
  const p = new URLSearchParams(state.filesQuery || "");
  if (!keep) { p.delete("page"); p.delete("file"); }
  for (const [k, v] of Object.entries(changes)) { if (v === "" || v === null || v === undefined) p.delete(k); else p.set(k, v); }
  const s = p.toString(), hash = "#files" + (s ? "?" + s : "");
  if (quiet) { history.replaceState(null, "", hash); state.filesQuery = s; filesSync(); }   // typing: Back does not step through letters
  else location.hash = hash;
}

function filesSync() {
  const u = filesUI, p = new URLSearchParams(state.filesQuery || "");
  const file = p.get("file") || "";
  p.delete("file");
  u.params = p;
  if (p.get("folder") !== null) state.statsFolder = p.get("folder");   // "Statistics /" leads back with the folder kept
  const listKey = p.toString();
  if (listKey !== u.listKey) { u.listKey = listKey; loadFilesList(); }
  if (file !== u.fileKey) { u.fileKey = file; u.info = null; loadFilesInfo(); }
  drawFilesFilters(); drawFilesHead(); drawFilesList(); drawFilesPanel();
}

// The list is read from the whole library and can take long on a busy server. The heading says so after a few seconds,
// and a request that failed says why in the heading, with a button that asks again: the page never stays on "Loading…".
async function loadFilesList() {
  const u = filesUI, key = u.listKey;
  const mine = (u.asking = Date.now());   // also tells this request from a later one for the same filters
  const current = () => filesUI === u && u.listKey === key && u.asking === mine;
  u.loading = true; u.failed = "";
  setTimeout(() => { if (current() && u.loading) drawFilesHead(); }, SLOW_LOAD + 100);
  try {
    const found = await api("/library/files?" + key);
    if (!current()) return;   // overtaken by a newer filter
    u.list = found;
  } catch (e) {
    if (!current()) return;
    u.failed = e.message || "the server did not answer";
  }
  u.loading = false;
  drawFilesHead(); drawFilesList();
}
function loadFilesChoices() {
  const u = filesUI;
  api("/library/choices").then((c) => { if (filesUI === u) { u.choices = c; drawFilesFilters(); } }).catch(() => { /* the list's own heading says when the server does not answer */ });
}

async function loadFilesInfo() {
  const u = filesUI, key = u.fileKey;
  if (!key) return;
  try {
    const found = await api("/library/file/" + encodeURIComponent(key));
    if (filesUI !== u || u.fileKey !== key) return;
    u.info = found;
  } catch (e) {
    if (filesUI !== u || u.fileKey !== key) return;
    u.info = { gone: e.message };
  }
  drawFilesPanel();
}

// The filter in words, for the page's title.
function filesTitle(p) {
  const said = [];
  if (p.get("unread")) said.push("Could not be read");
  if (p.get("status")) said.push((LIBRARY_STATE[p.get("status")] || [p.get("status")])[0] + (p.get("reason") ? `: ${p.get("reason")}` : ""));
  else if (p.get("reason")) said.push(p.get("reason"));
  if (p.get("health")) said.push(`Health check: ${healthName(p.get("health"))}`);
  for (const [ring] of FILE_RINGS) if (p.get(ring)) said.push(p.get(ring) === "Other" ? `Other ${ring === "range" ? "dynamic ranges" : ring === "audio" ? "audio formats" : ring + "s"}` : p.get(ring));
  if (p.get("q")) said.push(`"${p.get("q")}"`);
  return said.join(", ") || "All files";
}

function drawFilesHead() {
  const u = filesUI, p = u.params, l = u.list;
  const folder = p.get("folder") || "";
  u.els.crumb.replaceChildren(...[
    h("a", { href: "#stats" }, "Statistics"), h("span", { class: "msg", "aria-hidden": "true" }, " / "),
    h("h2", {}, filesTitle(p)),
    u.failed
      ? h("span", { class: "msg loadfailed", role: "alert", id: "files-failed" }, `This list could not be loaded: ${u.failed} `,
          h("button", { type: "button", class: "small", id: "files-again", onclick: () => { if (!u.choices) loadFilesChoices(); loadFilesList(); drawFilesHead(); } }, "Try again"))
      : u.loading && Date.now() - u.asking > SLOW_LOAD
        ? h("span", { class: "msg", role: "status", id: "files-slow" }, "Still loading. The server is busy; the list appears by itself when the answer arrives.")
        : h("span", { class: "msg", role: "status" }, l && !u.loading ? `${l.count.toLocaleString()} file${l.count === 1 ? "" : "s"}, ${bytes(l.bytes)}${folder ? ` in ${folder}` : ""}` : "Loading…"),
    p.get("since") ? h("span", { class: "msg wide" }, `Decided since the counters were reset (${day(Number(p.get("since")))}).`) : null,
    p.get("health") ? h("span", { class: "msg wide" }, "Each file is listed with the verdict of its latest check since the counters were reset. A checked file that is not in the library scan is not listed.") : null,
  ].filter(Boolean));
}

function drawFilesFilters() {
  const u = filesUI, p = u.params, c = u.choices || {};
  if (!u.els.q) {   // the search field is built once and never moved: redrawing it would take the cursor out of it
    u.els.q = h("input", { id: "ff-q", type: "text", inputmode: "search", maxlength: 200, placeholder: "For example: season 01", autocomplete: "off",
      oninput: (e) => { clearTimeout(u.typing); const v = e.target.value; u.typing = setTimeout(() => filesSet({ q: v.trim() }, false, true), 300); } });
    u.els.menus = h("div", { class: "fmenus" });
    u.els.filters.replaceChildren(h("div", { class: "field grow" }, h("label", { for: "ff-q", class: "label" }, "Search in name or directory"), u.els.q), u.els.menus);
  }
  const box = u.els.menus;
  if (document.activeElement !== u.els.q) u.els.q.value = p.get("q") || "";
  const menu = (key, label, options, names) => {
    const now = p.get(key) || "";
    const all = now && !options.includes(now) ? [...options, now] : options;   // a value from the address that the library no longer has stays visible
    return h("div", { class: "field" }, h("label", { for: "ff-" + key, class: "label" }, label),
      h("select", { id: "ff-" + key, class: now ? "set" : null, onchange: (e) => { e.target.blur(); filesSet(key === "status" ? { status: e.target.value, reason: "", since: "" } : { [key]: e.target.value }); } },
        h("option", { value: "", selected: !now }, "All"), all.map((v) => h("option", { value: v, selected: v === now }, names ? names(v) : v))));
  };
  const short = (path) => path.replace(/\/+$/, "").split("/").pop() || path;
  const any = [...p.keys()].some((k) => !["sort", "down", "page"].includes(k));
  const focused = document.activeElement && box.contains(document.activeElement) && document.activeElement.tagName === "SELECT";
  if (focused) return;   // do not redraw a menu that is open
  box.replaceChildren(...[
    menu("folder", "Library folder", c.folder || [], short),
    menu("status", "Status", c.status || [], (v) => (LIBRARY_STATE[v] || [v])[0]),
    menu("reason", "Reason", c.reason || []),
    ...FILE_RINGS.map(([key, label]) => menu(key, label, c[key] || [])),
    (c.health || []).length || p.get("health") ? menu("health", "Health check", c.health || [], healthName) : null,
    h("button", { type: "button", class: "quiet small", disabled: !any, onclick: () => { u.els.q.value = ""; location.hash = filesHash({ sort: p.get("sort"), down: p.get("down") }); } }, "Clear filters"),
  ].filter(Boolean));
}

function drawFilesList() {
  const u = filesUI, p = u.params, l = u.list, open = !!u.fileKey;
  u.root.classList.toggle("open", open);
  const sort = FILE_SORTS[p.get("sort")] ? p.get("sort") : "name", down = p.get("down") === "1";
  if (!l) { u.els.table.replaceChildren(h("div", { class: "empty" }, "Loading…")); u.els.foot.replaceChildren(); return; }
  if (!l.library) {
    u.els.table.replaceChildren(h("div", { class: "empty" }, "The library has not been scanned yet, so there is no list. ",
      h("div", { style: "margin-top:10px" }, h("button", { need: "operator", class: "quiet", onclick: guard(async () => { await api("/statistics/scan", "POST"); toast("The library scan has started."); location.hash = "#stats"; }) }, "Scan now"))));
    u.els.foot.replaceChildren(); return;
  }
  if (!l.count) {
    u.els.table.replaceChildren(h("div", { class: "empty" }, "No file fits these filters. ",
      h("div", { style: "margin-top:10px" }, h("button", { class: "quiet", onclick: () => { u.els.q.value = ""; location.hash = "#files"; } }, "Clear filters"))));
    u.els.foot.replaceChildren(); return;
  }
  const columns = open ? ["name", "directory", "status", "size"] : ["name", "directory", "status", "codec", "resolution", "range", "audio", "size"];
  const heads = { name: "File name", directory: "Directory", status: "Status", codec: "Codec", resolution: "Resolution", range: "Range", audio: "Audio", size: "Size" };
  const head = h("tr", {}, columns.map((k) => h("th", { scope: "col", "aria-sort": sort === k ? (down ? "descending" : "ascending") : null },
    h("button", { type: "button", class: "fsort", title: `Sort by ${FILE_SORTS[k]}`,
      onclick: () => filesSet({ sort: k === "name" && sort === "name" && down ? "" : k, down: sort === k ? (down ? "" : "1") : k === "size" ? "1" : "", page: "" }, true) },
      heads[k], sort === k ? h("span", { "aria-hidden": "true" }, down ? " ▼" : " ▲") : null))));
  const cell = (f, k) => {
    if (k === "name") return h("td", { class: "name" }, h("button", { type: "button", class: "fname mono", "data-key": f.key, "aria-expanded": String(f.key === u.fileKey),
      onclick: (e) => { e.stopPropagation(); filesSet({ file: f.key === u.fileKey ? "" : f.key }, true); } }, f.name));
    if (k === "directory") return h("td", { class: "mono fdir" }, f.directory);
    if (k === "status") return h("td", {}, h("b", { class: "fstate " + f.status + (f.kept_ok ? " good" : "") }, LIBRARY_STATE[f.status][0]),
      f.reason ? h("div", { class: "msg" }, f.reason) : null, !f.read ? h("div", { class: "msg" }, "Header could not be read") : null,
      f.health ? h("div", { class: "msg" }, `Health check: ${healthName(f.health)}`) : null);
    if (k === "size") return h("td", { class: "mono", style: "white-space:nowrap" }, bytes(f.size));
    return h("td", {}, f.read ? f[k] : "–");
  };
  const rows = l.files.map((f) => h("tr", { class: f.key === u.fileKey ? "sel" : null, onclick: () => { if (!String(getSelection())) filesSet({ file: f.key }, true); } }, columns.map((k) => cell(f, k))));
  const at = u.els.table.scrollTop;
  u.els.table.replaceChildren(h("table", { class: "ftab", style: open ? "min-width:480px" : "min-width:980px" }, h("thead", {}, head), h("tbody", {}, rows)));
  u.els.table.scrollTop = at;
  u.els.table.classList.toggle("busy", !!u.loading);
  const first = (l.page - 1) * l.size + 1, last = Math.min(l.count, l.page * l.size);
  const step = (label, to, off) => h("button", { type: "button", class: "quiet small", disabled: off, onclick: () => filesSet({ page: to <= 1 ? "" : to }, true) }, label);
  u.els.foot.replaceChildren(
    h("span", { class: "msg" }, `Files ${first.toLocaleString()} to ${last.toLocaleString()} of ${l.count.toLocaleString()}, sorted by ${FILE_SORTS[sort]}${down ? ", largest or last first" : ""}`),
    h("div", { class: "actions" }, step("‹ Previous", l.page - 1, l.page <= 1), h("span", { class: "mono" }, `${l.page.toLocaleString()} of ${l.pages.toLocaleString()}`), step("Next ›", l.page + 1, l.page >= l.pages)));
}

function drawFilesPanel() {
  const u = filesUI, panel = u.els.panel, info = u.info;
  panel.hidden = !u.fileKey;
  if (!u.fileKey) { panel.replaceChildren(); return; }
  const close = h("button", { type: "button", class: "quiet small", onclick: () => {
    const key = u.fileKey; filesSet({ file: "" }, true);
    setTimeout(() => { const row = u.root.querySelector(`.fname[data-key="${key}"]`); if (row) row.focus(); }, 0);   // back to where the reader was
  } }, "Close");
  if (!info) { panel.replaceChildren(h("div", { class: "dhead" }, h("h2", {}, "Loading…"), h("div", { class: "dacts" }, close))); return; }
  if (info.gone) { panel.replaceChildren(h("div", { class: "dhead" }, h("h2", {}, "File information"), h("div", { class: "dacts" }, close)), h("p", { class: "msg" }, info.gone)); return; }
  const f = info.file, scan = info.scan, rec = info.record;
  const reload = async () => { u.listKey = null; u.fileKey = ""; filesSync(); };
  const inWork = f.status === "waiting" || info.jobs.some((j) => j.status === "queued" || STAGES.includes(j.status));
  const convert = guard(async () => {
    const where = info.output.mode === "replace"
      ? (info.output.backup ? "When every check passes, the new file REPLACES the original. The original is moved to the backup folder." : "When every check passes, the new file REPLACES the original, and the original is DELETED: no backup folder is set.")
      : "The new file is written to the output folder. The original stays where it is.";
    if (!confirm(`Convert "${f.name}"?\n\nIt is added to the queue. ${where}`)) return;
    await api(`/library/file/${f.key}/convert`, "POST");
    toast("Added to the queue."); await reload();
  });
  const check = guard(async () => { await api(`/library/file/${f.key}/check`, "POST", { depth: "quick" }); toast("Health check added to the queue. It reports on the file and changes nothing."); await reload(); });
  const off = !info.present ? "The file was not found where the scan saw it." : inWork ? "This file is already waiting or in work." : null;
  const head = h("div", { class: "dhead" },
    h("h2", { class: "mono", title: f.name }, f.name),
    h("div", { class: "dacts" },
      h("button", { need: "operator", type: "button", class: "small", disabled: !!off, title: off || (info.output.mode === "replace" ? "Queue a conversion. The new file will replace the original." : "Queue a conversion into the output folder."), onclick: convert }, info.output.mode === "replace" ? "Convert (replaces original)" : "Convert"),
      h("button", { need: "operator", type: "button", class: "quiet small", disabled: !!off, title: off || "Queue a quick health check. It reports and changes nothing.", onclick: check }, "Health check"),
      close),
    off && can("operator") ? h("div", { class: "msg dnote" }, off) : null);
  const parts = [head, h("div", { class: "msg mono fpath" }, f.directory)];
  // 1. Now
  const look = LIBRARY_STATE[f.status];
  const live = info.jobs.find((j) => j.kind === "convert" && (j.status === "queued" || STAGES.includes(j.status)));
  parts.push(h("h3", {}, "Now"), h("div", { class: "fnow" }, h("i", { style: `background:${look[1]}` }), h("b", {}, look[0]),
    f.status !== "waiting" && rec ? h("span", { class: "msg" }, ` decided ${day(rec.checked)}${rec.version ? ` by version ${rec.version}` : ""}`) : null));
  if (f.status === "waiting") parts.push(h("p", { class: "msg" }, live ? (live.status === "queued" ? "It stands in the queue." : `In work now: ${live.message || live.status}.`) : "It stands in the queue."));
  else if (f.status === "new") parts.push(h("p", { class: "msg" }, "The app has not analyzed this file yet."));
  else if (rec && rec.reason) parts.push(h("p", { class: "freason" }, rec.reason));
  if (!info.present) parts.push(h("p", { class: "msg" }, "The file was not found where the last library scan saw it. It may have been moved, renamed or deleted since."));
  // 2. From the library scan
  parts.push(h("h3", {}, "From the library scan"));
  if (!scan) parts.push(h("p", { class: "msg" }, "Nothing is stored for this file."));
  else if (!f.read) parts.push(kv([["Size", bytes(scan.size)], ["Last changed", day(scan.mtime)]]), h("p", { class: "msg" }, "The header could not be read, so nothing else is known about this file."));
  else {
    const x = scan.facts, t = scan.traits;
    const range = t.range + (x.hdr === "dv" && x.dv_profile ? ` (profile ${x.dv_profile})` : "");
    const before = x.converted_by ? `by this app (${x.converted_by})` : t.origin === "transcode" ? `an earlier encode (${x.video_encoder || "encoder not named"})` : "no sign of it";
    parts.push(kv([["Size", bytes(scan.size)], ["Duration", x.duration ? span(Math.round(x.duration)) : ""], ["Container", t.container], ["Last changed", day(scan.mtime)],
      ["Video", `${t.codec}, ${x.bit_depth}-bit`], ["Picture", `${x.width}×${x.height}${x.interlaced ? ", interlaced" : ""}`], ["Frame rate", x.fps ? Number(x.fps).toFixed(3).replace(/\.?0+$/, "") : ""], ["Video bitrate", mbps(x.video_bitrate)],
      ["Dynamic range", range], ["Main audio", t.audio_format === "none" ? "none" : `${t.audio_format}, ${t.channels}`], ["Subtitles", t.subtitles], ["Encoded before", before]]));
  }
  // 3. What the app did with it: conversions and health checks, newest first. A result whose job left the History is shown from its figures.
  const entries = [...info.jobs.map((j) => ({ at: j.finished || j.created, job: j })), ...info.results.map((r) => ({ at: r.finished, result: r }))].sort((a, b) => b.at - a.at);
  parts.push(h("div", { class: "between", style: "margin-top:18px" }, h("h3", { style: "margin:0" }, "What the app did with it"),
    entries.length ? h("span", { class: "msg" }, `${entries.length} entr${entries.length === 1 ? "y" : "ies"}, newest first`) : null));
  if (!entries.length) parts.push(h("p", { class: "msg" }, "Nothing yet: no conversion and no health check of this file is on record."));
  for (const e of entries) {
    if (e.job) {
      const j = e.job, d = j.detail || {};
      const rows = [];
      for (const s of d.search || []) {
        if (s.error) rows.push(["Samples", `${s.config}`, "", "encoder error"]);
        else for (const t of s.trials || []) rows.push([s.reached_target && t.q === s.q ? "Samples, chosen" : "Samples", `q ${t.q}`, `${t.vmaf} / ${t.p1}`, `${bytes(t.bytes)} of samples`]);
      }
      (d.attempts || []).forEach((a, i, all) => rows.push(["Whole file", `q ${a.q}`, a.vmaf ? `${a.vmaf.mean} / ${a.vmaf.p1}` : "", `${bytes(a.size)}${i === all.length - 1 && j.status === "done" ? ", kept" : ", discarded"}`]));
      parts.push(h("div", { class: "fentry" },
        h("div", { class: "fwhen" }, h("span", { class: "mono msg" }, day(e.at)), h("b", {}, j.kind === "check" ? "Health check" : "Conversion"), statusCell(j)),
        j.message ? h("p", { class: "msg" }, j.message) : null,
        rows.length ? h("div", { class: "scroll" }, h("table", { class: "fsteps" },
          h("thead", {}, h("tr", {}, ["Step", "Quality", "VMAF / 1% low", "Size"].map((x) => h("th", { scope: "col" }, x)))),
          h("tbody", {}, rows.slice(-12).map((r) => h("tr", {}, r.map((x, i) => h("td", { class: i ? "mono" : null }, x))))))) : null,
        h("button", { type: "button", class: "quiet small", onclick: () => showJob(j.id) }, "Full details")));
    } else {
      const r = e.result;
      const what = r.kind === "check" ? `Health check: ${healthName(r.category)}` : r.status === "done" ? "Converted" : r.status === "failed" ? `Failed: ${r.category}` : `Kept: ${r.category}`;
      const figures = r.kind === "convert" && r.status === "done" ? `${bytes(r.source_size)} to ${bytes(r.output_size)}${r.vmaf_mean !== null && r.vmaf_mean !== undefined ? `, VMAF ${r.vmaf_mean} / 1% low ${r.vmaf_p1}` : ""}${r.encoder ? `, ${r.encoder}` : ""}` : "";
      parts.push(h("div", { class: "fentry" },
        h("div", { class: "fwhen" }, h("span", { class: "mono msg" }, day(e.at)), h("b", {}, r.kind === "check" ? "Health check" : "Conversion"), h("span", {}, what)),
        figures ? h("p", { class: "msg" }, figures) : null,
        h("p", { class: "msg" }, "Its details were removed from History.")));
    }
  }
  // 4. Issues
  parts.push(h("h3", {}, "Issues"));
  if (!info.issues.length) parts.push(h("p", { class: "msg" }, "None listed for this file."));
  else parts.push(h("div", { class: "fissues" }, info.issues.map((i) => h("div", { class: "fentry" },
    h("div", { class: "fwhen" }, h("span", { class: "mono msg" }, day(i.created)), h("span", { class: "tag" }, i.label),
      h("span", { class: "msg" }, i.resolved ? "solved by a later run" : i.dismissed ? "dismissed" : "open")),
    h("p", { class: "msg" }, i.message)))));
  const at = panel.scrollTop;
  panel.replaceChildren(...parts.flat().filter(Boolean));
  panel.scrollTop = at;
  if (window.matchMedia("(max-width:640px)").matches && !panel.contains(document.activeElement)) close.focus();   // on a phone the panel covers the list
}

// ---------- routing and refresh ----------
const VIEWS = { queue: viewQueue, library: viewLibrary, history: viewHistory, stats: viewStats, files: viewFiles, tests: viewTests, issues: viewIssues, settings: viewSettings, compare: viewCompare };
// Addresses of pages that moved in 0.14.0 lead to where their content is now.
const MOVED = { watch: "library/watched", about: "settings/about" };

function render() {
  renderHeader();
  if (gated()) {   // nothing else is shown until someone is signed in with their own name and password
    const want = state.me ? "password" : "signin";
    closeCompare();
    if (main.dataset.gate !== want) { main.dataset.gate = want; main.replaceChildren(...(state.me ? viewFirstPassword() : viewSignIn())); }
    return;
  }
  if (state.view === "tests" && state.status && !devMode()) { location.hash = "queue"; return; }   // the Test bench is hidden while Development mode is off
  if (state.view === "compare" && cmp && main.firstChild === cmp.root) return;   // the player keeps its page: a redraw would stop it
  if (state.view === "files" && filesUI && main.firstChild === filesUI.root) return;   // the file list keeps its page, scroll position and cursor
  const wasGated = "gate" in main.dataset;
  delete main.dataset.gate;
  const active = document.activeElement;
  if (!wasGated && active && main.contains(active) && ["INPUT", "SELECT"].includes(active.tagName)) return; // do not redraw under the user's cursor
  if (!wasGated && openMenu && main.contains(openMenu.root)) return;   // nor under an open menu: the list is drawn again once it is closed
  if (!wasGated && pressed()) { drawOnRelease = true; return; }        // nor under a pressed button: see pressed()
  keepTyped(() => main.replaceChildren(...VIEWS[state.view]().filter(Boolean)));
}
// A click needs the same element under the pointer when it goes down and when it comes up. A page that is drawn
// again in between replaces the element, and the click is lost: about one press in ten on the Queue page, which is
// drawn every two seconds. So the page is left alone while a pointer is down inside it and drawn when it is let go.
// A press that never ends (let go outside the window on some systems) stops counting after five seconds.
let pressedAt = 0, drawOnRelease = false, redrawOnRelease = null;
const pressed = () => pressedAt && Date.now() - pressedAt < 5000;
main.addEventListener("pointerdown", () => { pressedAt = Date.now(); }, true);
for (const name of ["pointerup", "pointercancel"]) {
  window.addEventListener(name, () => {
    pressedAt = 0;
    // A handler's redraw that waited draws the whole page, so the periodic one need not follow it.
    if (redrawOnRelease) { const later = redrawOnRelease; redrawOnRelease = null; drawOnRelease = false; setTimeout(later, 0); }
    if (drawOnRelease) { drawOnRelease = false; setTimeout(render, 0); }   // after the click this release belongs to
  }, true);
}

// What a person has entered belongs to them until it is committed. A field carries the mark `typed` from its first
// keystroke (or choice) until then: a field that saves by itself commits when it is left or Enter is pressed (the
// browser's "change"); a field of a form commits when the form is sent.
main.addEventListener("input", (e) => { const t = e.target; if (t && t.dataset && "value" in t) t.dataset.typed = "1"; }, true);
main.addEventListener("change", (e) => { const t = e.target; if (t && t.dataset && !t.form) delete t.dataset.typed; }, true);
main.addEventListener("submit", (e) => { for (const t of (e.target && e.target.elements) || []) if (t.dataset) delete t.dataset.typed; }, true);

// Every redraw of a page goes through keepTyped (`draw` replaces the content): what was entered and not committed
// moves to the new field of the same id, with the cursor's place and the focus. So a late answer from the server, or
// the two-second refresh, never puts a stored value back over a number half typed or empties a form half filled.
// A committed value is not carried: after a save, also one the server refused, the field shows what is stored.
// Text a person has marked with the pointer or the keyboard is theirs as well: a redraw replaces the elements the
// selection stood in, and the browser drops it, so an address could not be marked and copied on a page that is drawn
// every two seconds. The selection is noted as two places (the nearest element with an id above each end, the way
// down from it, the offset) and set again on the new elements, with its direction. It is set again only when the
// same text is selected afterwards: where the content under it has changed, it is dropped as before. A selection
// inside a text field is the field's own and is carried by keepTyped.
function selectionPlace(node, offset) {
  const path = [];
  let at = node;
  while (at !== main && !(at.nodeType === 1 && at.id)) {
    const up = at.parentNode;
    if (!up) return null;
    path.unshift(Array.prototype.indexOf.call(up.childNodes, at));
    at = up;
  }
  return { id: at === main ? "" : at.id, path, offset };
}
function selectionNode(place) {
  let at = place.id ? document.getElementById(place.id) : main;
  for (const i of place.path) at = at && at.childNodes[i];
  if (!at || !main.contains(at)) return null;
  return place.offset <= (at.nodeType === 3 ? at.length : at.childNodes.length) ? at : null;
}
function selectionNoted() {
  const sel = window.getSelection ? window.getSelection() : null;
  if (!sel || !sel.rangeCount || sel.isCollapsed || !main.contains(sel.anchorNode) || !main.contains(sel.focusNode)) return null;
  const from = selectionPlace(sel.anchorNode, sel.anchorOffset), to = selectionPlace(sel.focusNode, sel.focusOffset);
  return from && to ? { from, to, text: String(sel) } : null;
}
function selectAgain(noted) {
  if (!noted) return;
  const a = selectionNode(noted.from), b = selectionNode(noted.to), sel = window.getSelection();
  if (!a || !b) return;
  try {
    sel.setBaseAndExtent(a, noted.from.offset, b, noted.to.offset);
    if (String(sel) !== noted.text) sel.removeAllRanges();
  } catch (e) { /* a place that no longer takes a selection */ }
}
// For a redraw of one part of a page in place (History's list, the Library's rows).
function keepSelection(draw) {
  const noted = selectionNoted();
  draw();
  selectAgain(noted);
}
function keepTyped(draw) {
  const active = document.activeElement, focus = active && active.id && main.contains(active) ? active.id : "";
  const kept = [...main.querySelectorAll("[data-typed='1'][id]")].map((el) => {
    const k = { id: el.id, tag: el.tagName, type: el.type, value: el.value, checked: el.checked };
    if (el === active) { try { k.start = el.selectionStart; k.end = el.selectionEnd; } catch (e) { /* a field without a text cursor */ } }
    return k;
  });
  const marked = selectionNoted();
  draw();
  selectAgain(marked);
  for (const k of kept) {
    const again = document.getElementById(k.id);
    if (!again || again.tagName !== k.tag || again.type !== k.type) continue;
    if (k.type === "checkbox" || k.type === "radio") again.checked = k.checked; else again.value = k.value;
    again.dataset.typed = "1";
  }
  const again = focus && document.getElementById(focus);
  if (!again) return;
  again.focus();
  const k = kept.find((x) => x.id === focus);
  try { if (k && k.start !== null && k.start !== undefined) again.setSelectionRange(k.start, k.end); } catch (e) { /* number and time fields have none */ }
}
// A redraw asked for by a handler, which may come while a field has the cursor or a button is held down: it keeps
// what is typed (keepTyped) and, while a pointer is down inside the page, waits for the release, because replacing
// the pressed element loses its click. render() is the periodic redraw and has both guards itself.
function redrawKeeping(draw) {
  if (pressed()) { redrawOnRelease = () => redrawKeeping(draw); return false; }
  keepTyped(draw);
  return true;
}

// A switch whose new state is certain (pause, resume) is drawn before the server has answered, so the press shows at
// once on a slow line. `change` sets it in the status the page holds; a status that was asked for before the press
// is dropped (state.ahead), or it would draw the old state back for a moment. The refresh after the answer shows
// what the server holds, also when it refused.
function drawnAhead(change, request) {
  state.ahead = (state.ahead || 0) + 1;
  if (state.status) { change(state.status); render(); }
  return request.then(refresh, (e) => { refresh(); throw e; });
}
// The version this page belongs to: the app writes it into the address of this script ("app.js?v=…").
const PAGE_VERSION = (() => { try { return new URL(document.currentScript.src).searchParams.get("v") || ""; } catch (e) { return ""; } })();
// After the app was updated, a tab that was open before goes on running the page of the version before: new columns
// and fixes are missing until it is loaded again. The tab says so, above every page, and loads again at a click:
// never by itself, since something may be typed or open.
function reloadBar(st) {
  const running = st && st.version, bar = $("#reload-bar");
  if (!running || !PAGE_VERSION || running === PAGE_VERSION) { if (bar) bar.remove(); return; }
  if (bar) return;
  $("#main").before(h("div", { class: "st notice update", role: "status", id: "reload-bar" },
    h("b", {}, `Version ${running} is installed. `), h("span", { class: "plaintext" }, `This page is still the one of version ${PAGE_VERSION}. `),
    h("button", { type: "button", class: "small", id: "reload-now", onclick: () => location.reload() }, "Reload")));
}

// One refresh asks for everything the open page shows at the same time, so it takes one round trip however many
// requests it makes: through a tunnel each request costs its own delay, and one after another they added up.
async function refreshOnce() {
  if (gated()) return;
  const first = !state.status, view = state.view;
  try {
    const ahead = state.ahead || 0;
    const asked = [api("/status").then((st) => { if (ahead === (state.ahead || 0)) state.status = st; })];
    if (view === "queue" || view === "history") asked.push(loadJobs(view));
    if (view === "queue") asked.push(api("/jobs?view=history&limit=5").then((found) => { state.recent = found; }));
    if (view === "queue" && state.sysRange !== "2m") {
      const range = state.sysRange;
      asked.push(api("/system/history?range=" + range).then((found) => { if (state.sysRange === range) state.sysHistory = found; }));
    }
    if (view === "tests") asked.push(api("/tests").then((found) => { state.tests = found; }));
    if (state.view === "library" && state.libraryView !== "watched" && state.browse && state.browse.root && Date.now() - (state.browseAt || 0) >= BROWSE_EVERY) asked.push(refreshBrowse());
    await Promise.all(asked);
    reloadBar(state.status);
    // The Issues page is not drawn every two seconds, so it is drawn here when its list was emptied to be read anew
    // (a Retry pressed in the details window over it clears the file's entries) or when the count has moved.
    if (state.view === "issues" && !state.issues) render();
    else if (state.view === "issues" && state.issues.issues.length !== state.status.issues) { state.issues = await api("/issues"); render(); }
    if (state.view === "stats") {
      if (Date.now() - state.statsAt > 15000) loadStats();   // slow-moving figures: every 15 seconds is enough
      if (!state.stats || !state.stats.library) render();    // still on its first load: the line that says how long it has taken
    }
  } catch (e) { /* server unreachable: keep the last state on screen */ }
  // History keeps its list current also while its name box or a choice holds the cursor, when render() would leave the page alone.
  if (state.view === "history" && !first && $("#hist-list") && document.activeElement && ["histName", "histStatus", "histSort", "histSub"].includes(document.activeElement.id) && histRedraw()) renderHeader();
  else if (["queue", "history", "tests"].includes(state.view) || first) render(); else renderHeader();
}
// One refresh runs at a time. A call made while one is under way is answered by a second run that starts when the
// first has ended: what the first fetched may be older than the request that asked for the refresh.
// A page that was just opened does not wait for the run of the page before it: `atOnce` starts its own.
let refreshRun = null, refreshNext = null;
function refresh(atOnce) {
  if (!refreshRun || atOnce === true) {
    const run = refreshOnce().finally(() => { if (refreshRun === run) refreshRun = null; });
    refreshRun = run;
    return run;
  }
  if (!refreshNext) refreshNext = refreshRun.then(() => { refreshNext = null; return refresh(); });
  return refreshNext;
}

function route() {
  const [address, query = ""] = location.hash.slice(1).split("?");   // "?" first: a folder in the file list's filters holds "/"
  const [view, page] = address.split("/");
  if (MOVED[view]) { location.replace("#" + MOVED[view]); return; }   // replace: Back does not land on the old address again
  closeMenu();
  if (view === "files") {
    state.filesQuery = query;
    if (state.view === "files" && filesUI && main.firstChild === filesUI.root) { filesSync(); renderHeader(); return; }   // only the filters changed
  } else filesUI = null;
  if (view !== "compare") { closeCompare(); state.compareFrom = location.hash; }   // leaving the player lets go of its stream
  state.view = VIEWS[view] ? view : "queue";
  if (state.view === "compare") state.compareId = Number(page) || 0;
  if (state.view === "settings") state.settingsPage = SETTINGS_ALIAS[page] || page || "common";   // each settings page has its own address, so a reload keeps it
  state.monitor = null;       // the monitoring card reads its figures anew when its page is opened
  state.monitorKey = null;    // a key just made is shown once: it is gone from the page when the page is left
  state.jobs = []; state.jobsTotal = 0;
  if (state.view === "library") { state.libraryView = page === "watched" ? "watched" : "folders"; state.watches = null; }
  if (state.view === "stats") state.statsAt = 0;
  if (state.view === "issues") state.issues = null;
  main.replaceChildren();
  render();
  refresh(true);
}
window.addEventListener("hashchange", route);
api("/auth/me").then((me) => { state.me = me; }).catch(() => { state.me = null; }).finally(route);
// The timer starts no refresh while one is still under way: on a slow line they would pile up.
setInterval(() => { if (!document.hidden && !$("#dialog").open && !refreshRun) refresh(); }, 2000);
