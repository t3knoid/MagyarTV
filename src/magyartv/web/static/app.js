// MagyarTV web client. No build step: plain ES module + vendored hls.js.
// Works with mouse/touch, keyboard, and TV remotes (arrow keys, Enter, Back).

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

// ---------------------------------------------------------------------------- i18n
const STRINGS = {
  hu: {
    channels: "Csatornák", recordings: "Felvételek", newRecording: "Új felvétel",
    channel: "Csatorna", title: "Cím", once: "Egyszeri", repeat: "Ismétlődő", start: "Kezdés",
    days: "Napok", durationMin: "Hossz (perc)", schedule: "Ütemezés", schedules: "Ütemezések",
    back: "← Vissza", login: "Belépés", loginHelp: "Ez a szerver tokent kér.",
    loading: "Betöltés…", noGuide: "Nincs műsorinformáció", next: "Utána",
    noSchedules: "Nincs ütemezés.", noRecordings: "Nincs felvétel.", del: "Törlés",
    cancel: "Leállítás", download: "Letöltés", nextRun: "Következő",
    recStarted: "Felvétel elindult", streamError: "Az adás nem érhető el. Újrapróbálom…",
    noFfmpeg: "A felvételhez ffmpeg kell. Telepítsd, és tedd a PATH-ra, vagy állítsd be a MAGYARTV_FFMPEG_PATH változót, majd indítsd újra a szervert.",
    days7: ["H", "K", "Sze", "Cs", "P", "Szo", "V"],
  },
  en: {
    channels: "Channels", recordings: "Recordings", newRecording: "New recording",
    channel: "Channel", title: "Title", once: "Once", repeat: "Repeating", start: "Start",
    days: "Days", durationMin: "Length (min)", schedule: "Schedule", schedules: "Schedules",
    back: "← Back", login: "Sign in", loginHelp: "This server needs an access token.",
    loading: "Loading…", noGuide: "No guide data", next: "Next",
    noSchedules: "No schedules.", noRecordings: "No recordings.", del: "Delete",
    cancel: "Stop", download: "Download", nextRun: "Next",
    recStarted: "Recording started", streamError: "Stream unavailable. Retrying…",
    noFfmpeg: "Recording needs ffmpeg. Install it and put it on PATH, or set MAGYARTV_FFMPEG_PATH, then restart the server.",
    days7: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
  },
};
const params = new URLSearchParams(location.search);
const LANG = params.get("lang") || ((navigator.language || "en").startsWith("hu") ? "hu" : "en");
const t = (k) => STRINGS[LANG][k] ?? STRINGS.en[k] ?? k;
document.documentElement.lang = LANG;
$$("[data-i18n]").forEach((el) => (el.textContent = t(el.dataset.i18n)));
const fmtTime = (iso) =>
  new Date(iso).toLocaleTimeString(LANG === "hu" ? "hu-HU" : undefined, { hour: "2-digit", minute: "2-digit" });
const fmtDateTime = (iso) =>
  new Date(iso).toLocaleString(LANG === "hu" ? "hu-HU" : undefined, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });

// ---------------------------------------------------------------------------- API
async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: "same-origin",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) {
    showLogin();
    throw new Error("unauthorized");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail ?? detail; } catch {}
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.status === 204 ? null : res.json();
}

function showLogin() {
  const dlg = $("#login");
  if (dlg.open) return;
  dlg.showModal();
  $("input", dlg).focus();
  $("#login-form").onsubmit = () => {
    const token = new FormData($("#login-form")).get("token");
    location.href = `/login?token=${encodeURIComponent(token)}&next=${encodeURIComponent(location.pathname)}`;
  };
}

// ---------------------------------------------------------------------------- state
let channels = [];
let current = -1; // index into channels while playing
let hls = null;
let retryTimer = null;

// ---------------------------------------------------------------------------- views
function showView(name) {
  $$(".view").forEach((v) => (v.hidden = v.id !== `view-${name}`));
  $$(".nav").forEach((b) => b.toggleAttribute("aria-current", b.dataset.view === name));
  if (name === "recordings") { checkRecorder(); loadRecordings(); }
  history.replaceState(null, "", name === "channels" ? location.pathname : `#${name}`);
}
$$(".nav").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));

// ---------------------------------------------------------------------------- channel grid
function progress(p) {
  if (!p) return 0;
  const s = Date.parse(p.start), e = Date.parse(p.stop), n = Date.now();
  return Math.min(100, Math.max(0, ((n - s) / (e - s)) * 100));
}

function tile(ch, i) {
  const li = document.createElement("li");
  const b = document.createElement("button");
  b.className = "tile focusable";
  b.dataset.index = i;
  b.innerHTML = `
    <div class="logo">${ch.logo ? `<img alt="" loading="lazy" referrerpolicy="no-referrer">` : `<span class="fallback"></span>`}</div>
    <div class="name"><span class="num"></span><span class="label"></span></div>
    <div class="now"></div><div class="bar"><i></i></div><div class="next"></div>
    <div class="err"></div>`;
  const nameInstead = (img) => {
    const span = document.createElement("span");
    span.className = "fallback";
    span.textContent = ch.name;
    img.replaceWith(span);
  };
  if (ch.logo) {
    const img = $("img", b);
    img.addEventListener("error", () => nameInstead(img), { once: true });
    img.src = ch.logo;
  } else $(".fallback", b).textContent = ch.name;
  $(".num", b).textContent = ch.number;
  $(".label", b).textContent = ch.name;
  $(".now", b).textContent = ch.now ? `${fmtTime(ch.now.start)} ${ch.now.title}` : t("noGuide");
  $(".bar i", b).style.width = `${progress(ch.now)}%`;
  $(".next", b).textContent = ch.next ? `${t("next")}: ${fmtTime(ch.next.start)} ${ch.next.title}` : "";
  $(".err", b).textContent = ch.error ? `⚠ ${ch.error}` : "";
  $(".err", b).title = ch.error || "";
  b.addEventListener("click", () => play(i));
  li.append(b);
  return li;
}

async function loadChannels() {
  const status = $("#grid-status");
  if (!channels.length) status.textContent = t("loading");
  try {
    channels = await api("/api/channels");
    status.textContent = "";
  } catch (e) {
    status.textContent = e.message;
    return;
  }
  const focused = document.activeElement?.dataset?.index;
  $("#grid").replaceChildren(...channels.map(tile));
  if (focused !== undefined) $(`.tile[data-index="${focused}"]`)?.focus();
  fillChannelSelect();
  if (current >= 0) updateOsd();
}

// ---------------------------------------------------------------------------- player
const video = $("#video");
const player = $("#player");

function stopPlayback() {
  clearTimeout(retryTimer);
  if (hls) { hls.destroy(); hls = null; }
  video.removeAttribute("src");
  video.load();
}

function updateOsd() {
  const ch = channels[current];
  if (!ch) return;
  const logo = $("#osd-logo");
  logo.onerror = () => (logo.hidden = true); // a remote logo URL that's gone
  logo.hidden = !ch.logo;
  if (ch.logo) logo.src = ch.logo;
  else logo.removeAttribute("src");
  $("#osd-name").textContent = `${ch.number}  ${ch.name}`;
  $("#osd-now").textContent = ch.now ? `${fmtTime(ch.now.start)}–${fmtTime(ch.now.stop)}  ${ch.now.title}` : "";
  $("#osd-next").textContent = ch.next ? `${t("next")}: ${fmtTime(ch.next.start)} ${ch.next.title}` : "";
  if ("mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: ch.now?.title || ch.name, artist: ch.name, album: "MagyarTV",
      artwork: ch.logo ? [{ src: ch.logo }] : [],
    });
  }
}

function play(i) {
  current = (i + channels.length) % channels.length;
  const ch = channels[current];
  stopPlayback();
  $("#player-error").textContent = "";
  player.hidden = false;
  updateOsd();
  wake();
  attach(ch.stream);
  $("#btn-back").focus();
  history.pushState({ playing: ch.id }, "", `#play/${ch.id}`);
}

function attach(src) {
  // Apple devices: native HLS (best battery life, AirPlay). Others: hls.js if available,
  // else whatever native support the browser has (many TV browsers).
  const apple = /Apple/.test(navigator.vendor || "");
  const native = video.canPlayType("application/vnd.apple.mpegurl");
  if (native && (apple || !window.Hls?.isSupported?.())) {
    video.src = src;
  } else if (window.Hls?.isSupported()) {
    hls = new Hls({ lowLatencyMode: false, backBufferLength: 30 });
    hls.on(Hls.Events.ERROR, (_e, data) => {
      if (!data.fatal) return;
      if (data.type === Hls.ErrorTypes.MEDIA_ERROR) { hls.recoverMediaError(); return; }
      scheduleRetry();
    });
    hls.loadSource(src);
    hls.attachMedia(video);
  } else {
    video.src = src;
  }
  video.play().catch(() => {}); // autoplay may need a tap on mobile; controls are shown
}

function scheduleRetry() {
  const ch = channels[current];
  if (!ch) return;
  $("#player-error").textContent = t("streamError");
  clearTimeout(retryTimer);
  retryTimer = setTimeout(async () => {
    try { await api(`/api/channels/${ch.id}/refresh`, { method: "POST" }); } catch {}
    if (channels[current] === ch) { stopPlayback(); attach(ch.stream); }
  }, 4000);
}
video.addEventListener("error", scheduleRetry);
video.addEventListener("playing", () => ($("#player-error").textContent = ""));

function closePlayer() {
  stopPlayback();
  player.hidden = true;
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  const idx = current;
  current = -1;
  $(`.tile[data-index="${idx}"]`)?.focus();
}

let idleTimer;
function wake() {
  player.classList.remove("idle");
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => player.classList.add("idle"), 4000);
}
["mousemove", "touchstart", "keydown"].forEach((ev) => player.addEventListener(ev, wake, { passive: true }));

function toggleFullscreen() {
  if (document.fullscreenElement) document.exitFullscreen();
  else (player.requestFullscreen?.() ?? video.webkitEnterFullscreen?.());
}

$("#btn-back").addEventListener("click", () => history.back());
$("#btn-prev").addEventListener("click", () => play(current - 1));
$("#btn-next").addEventListener("click", () => play(current + 1));
$("#btn-full").addEventListener("click", toggleFullscreen);
$("#btn-rec").addEventListener("click", async () => {
  const ch = channels[current];
  try {
    await api("/api/recordings", { method: "POST", body: { channel_id: ch.id, duration_minutes: 60, title: ch.now?.title || "" } });
    $("#player-error").textContent = `● ${t("recStarted")}`;
  } catch (e) { $("#player-error").textContent = e.message; }
});

window.addEventListener("popstate", () => { if (!player.hidden) closePlayer(); });

// ---------------------------------------------------------------------------- spatial navigation
const KEY = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right" };

function visibleFocusables() {
  const root = player.hidden ? document : player;
  return $$(".focusable", root).filter((el) => el.offsetParent !== null && !el.disabled);
}

function moveFocus(dir) {
  const from = document.activeElement;
  const items = visibleFocusables();
  if (!items.includes(from)) { items[0]?.focus(); return; }
  const a = from.getBoundingClientRect();
  const ax = a.left + a.width / 2, ay = a.top + a.height / 2;
  let best = null, bestScore = Infinity;
  for (const el of items) {
    if (el === from) continue;
    const b = el.getBoundingClientRect();
    const bx = b.left + b.width / 2, by = b.top + b.height / 2;
    const dx = bx - ax, dy = by - ay;
    const along = { up: -dy, down: dy, left: -dx, right: dx }[dir];
    if (along <= 1) continue;
    const across = dir === "up" || dir === "down" ? Math.abs(dx) : Math.abs(dy);
    const score = along + across * 2;
    if (score < bestScore) { bestScore = score; best = el; }
  }
  if (best) { best.focus(); best.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
}

document.addEventListener("keydown", (e) => {
  if ($("#login").open) return;
  const tag = document.activeElement?.tagName;
  const typing = tag === "INPUT" || tag === "SELECT";

  if (!player.hidden) {
    // Channel up/down while watching: arrows when focus is on the video area, or remote CH keys.
    if (e.key === "ChannelUp" || e.key === "PageUp") { play(current - 1); e.preventDefault(); return; }
    if (e.key === "ChannelDown" || e.key === "PageDown") { play(current + 1); e.preventDefault(); return; }
    if (e.key === "f" || e.key === "F") { toggleFullscreen(); return; }
    if (e.key === "Escape" || e.key === "Backspace" || e.key === "GoBack" || e.key === "BrowserBack") {
      e.preventDefault(); history.back(); return;
    }
    if (player.classList.contains("idle") && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
      play(current + (e.key === "ArrowUp" ? -1 : 1)); e.preventDefault(); return;
    }
  }
  if (KEY[e.key] && !(typing && (e.key === "ArrowLeft" || e.key === "ArrowRight"))) {
    if (tag === "SELECT" && (e.key === "ArrowUp" || e.key === "ArrowDown")) return;
    e.preventDefault();
    moveFocus(KEY[e.key]);
  }
});

// ---------------------------------------------------------------------------- recordings
// Without ffmpeg on the server, disable REC and the schedule form and show a short hint.
async function checkRecorder() {
  let ok;
  try { ok = (await api("/api/recorder")).available; } catch { return; }
  $("#rec-note").hidden = ok;
  $("#btn-rec").disabled = !ok;
  $("#btn-rec").title = ok ? "" : t("noFfmpeg");
  $$("#schedule-form input, #schedule-form select, #schedule-form button").forEach((el) => (el.disabled = !ok));
}

function fillChannelSelect() {
  const sel = $("#schedule-form select[name=channel_id]");
  const keep = sel.value;
  sel.replaceChildren(...channels.map((c) => new Option(`${c.number} ${c.name}`, c.id)));
  if (keep) sel.value = keep;
}

(function buildDays() {
  const fs = $("#schedule-form .days");
  ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].forEach((d, i) => {
    const l = document.createElement("label");
    l.innerHTML = `<input type="checkbox" name="day" class="focusable"> <span></span>`;
    $("input", l).value = d;
    $("span", l).textContent = t("days7")[i];
    fs.append(l);
  });
})();

$$("#schedule-form input[name=mode]").forEach((r) =>
  r.addEventListener("change", () => {
    const mode = $("#schedule-form input[name=mode]:checked").value;
    $$("#schedule-form [data-mode]").forEach((el) => (el.hidden = el.dataset.mode !== mode));
  }),
);

$("#schedule-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const repeat = f.get("mode") === "repeat";
  const body = {
    channel_id: f.get("channel_id"),
    title: f.get("title") || "",
    duration_minutes: Number(f.get("duration")),
    start_time: repeat ? f.get("start_time") : f.get("start_dt"),
    weekdays: repeat ? f.getAll("day") : [],
  };
  const err = $("#schedule-form .form-error");
  err.textContent = "";
  try {
    await api("/api/schedules", { method: "POST", body });
    e.target.reset();
    $$("#schedule-form [data-mode]").forEach((el) => (el.hidden = el.dataset.mode !== "once"));
    loadRecordings();
  } catch (ex) { err.textContent = ex.message; }
});

function row(html, actions) {
  const li = document.createElement("li");
  li.innerHTML = html;
  for (const [label, fn] of actions) {
    const b = document.createElement("button");
    b.className = "btn small focusable";
    b.textContent = label;
    b.addEventListener("click", fn);
    li.append(b);
  }
  return li;
}
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const chName = (id) => channels.find((c) => c.id === id)?.name ?? id;
const size = (b) => (b > 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.round(b / 1e6)} MB`);

async function loadRecordings() {
  let schedules, recs;
  try {
    [schedules, recs] = await Promise.all([api("/api/schedules"), api("/api/recordings")]);
  } catch { return; }

  $("#schedules").replaceChildren(
    ...(schedules.length ? schedules.map((s) => row(
      `<div class="grow"><strong>${esc(chName(s.channel_id))}</strong> ${esc(s.title)}
        <div class="meta">${s.weekdays.length
          ? `${esc(s.weekdays.map((d) => t("days7")[["mon","tue","wed","thu","fri","sat","sun"].indexOf(d)]).join(", "))} ${esc(s.start_time)}`
          : esc(fmtDateTime(s.start_time))} · ${s.duration_minutes}′
          ${s.next_start ? ` · ${t("nextRun")}: ${esc(fmtDateTime(s.next_start))}` : ""}</div></div>`,
      [[t("del"), async () => { await api(`/api/schedules/${s.id}`, { method: "DELETE" }); loadRecordings(); }]],
    )) : [row(`<span class="meta">${t("noSchedules")}</span>`, [])]),
  );

  $("#recordings").replaceChildren(
    ...(recs.length ? recs.map((r) => {
      const actions = [];
      if (r.status === "recording") actions.push([t("cancel"), async () => { await api(`/api/recordings/${r.id}/cancel`, { method: "POST" }); loadRecordings(); }]);
      if (r.download) actions.push([t("download"), () => (location.href = r.download)]);
      actions.push([t("del"), async () => { await api(`/api/recordings/${r.id}`, { method: "DELETE" }); loadRecordings(); }]);
      return row(
        `<div class="grow"><strong>${esc(chName(r.channel_id))}</strong> ${esc(r.title)}
          <div class="meta">${esc(fmtDateTime(r.started_at))} · ${size(r.size_bytes)}${r.error ? ` · ${esc(r.error)}` : ""}</div></div>
         <span class="badge ${esc(r.status)}">${esc(r.status)}</span>`,
        actions,
      );
    }) : [row(`<span class="meta">${t("noRecordings")}</span>`, [])]),
  );
}

// ---------------------------------------------------------------------------- boot
function tick() {
  $("#clock").textContent = new Date().toLocaleTimeString(LANG === "hu" ? "hu-HU" : undefined, { hour: "2-digit", minute: "2-digit" });
}
tick();
setInterval(tick, 15_000);
setInterval(() => { if (!document.hidden) loadChannels(); }, 60_000);
setInterval(() => { if (!document.hidden && !$("#view-recordings").hidden) loadRecordings(); }, 15_000);

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

await loadChannels();
checkRecorder();
if (location.hash === "#recordings") showView("recordings");
else if (location.hash.startsWith("#play/")) {
  const i = channels.findIndex((c) => c.id === location.hash.slice(6));
  history.replaceState(null, "", location.pathname);
  if (i >= 0) play(i);
} else if (!matchMedia("(pointer: coarse)").matches) $(".tile")?.focus(); // remotes/keyboards
