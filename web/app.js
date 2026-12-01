// SPDX-License-Identifier: GPL-3.0-or-later
/* DistroDrop front end – vanilla JS, no build step. */
"use strict";

const TOKEN = document.querySelector('meta[name="df-token"]').content;
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const S = {
  sys: null, items: [], online: true, base: "", search: "", sort: "rank",
  distro: null, res: null, cand: null, arch: null,
  drives: [], drive: null, local: null, job: null, step: 1, drivePoll: null, jobPoll: null,
};

/* ---------------------------------------------------------------- utils */
async function api(path, body) {
  const opt = { headers: { "X-Token": TOKEN } };
  if (body !== undefined) { opt.method = "POST"; opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, opt);
  const j = await r.json().catch(() => ({ error: "Bad response" }));
  if (!r.ok || j.error) throw new Error(j.error || r.statusText);
  return j;
}
function human(n) {
  if (n == null || isNaN(n)) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0;
  while (n >= 1000 && i < u.length - 1) { n /= 1000; i++; }
  return (i < 2 ? n.toFixed(0) : n.toFixed(n < 10 ? 2 : 1)) + " " + u[i];
}
function dur(s) {
  if (s == null || !isFinite(s)) return "—";
  s = Math.round(s); const m = Math.floor(s / 60), h = Math.floor(m / 60);
  return h ? `${h}h ${m % 60}m` : m ? `${m}m ${s % 60}s` : `${s}s`;
}
function hash(str) { let h = 0; for (const c of str) h = (h * 31 + c.charCodeAt(0)) | 0; return Math.abs(h); }
function tile(name, cls = "mono-tile", slug = null) {
  const h = hash(name) % 360, h2 = (h + 40) % 360;
  const letters = name.replace(/[^A-Za-z0-9 ]/g, "").split(/\s+/).filter(Boolean);
  const ini = (letters.length > 1 ? letters[0][0] + letters[1][0] : (letters[0] || "?").slice(0, 2)).toUpperCase();
  const img = slug && slug !== "custom"
    ? `<img src="/logo/${encodeURIComponent(slug)}.png" alt="" loading="lazy" decoding="async" onload="this.parentNode.classList.add('has-logo')" onerror="this.remove()">`
    : "";
  return `<div class="${cls}" style="background:linear-gradient(135deg,hsl(${h} 75% 68%),hsl(${h2} 70% 58%))"><span>${esc(ini)}</span>${img}</div>`;
}
function toast(msg, bad = false, ms = null) {
  const t = document.createElement("div");
  t.className = "toast" + (bad ? " bad" : ""); t.textContent = msg; t.style.whiteSpace = "pre-line";
  t.title = "Click to dismiss"; t.onclick = () => t.remove();
  $("#toasts").appendChild(t); setTimeout(() => t.remove(), ms || (bad ? 7000 : 3500));
}
function modal(html) { $("#modal").innerHTML = html; $("#modalBack").classList.remove("hidden"); }
function closeModal() {
  $("#modalBack").classList.add("hidden");
  const cb = S.onModalClose; S.onModalClose = null; if (cb) cb();
}
const imgSize = () => (S.local ? S.local.size : S.cand && S.cand.size) || null;
const imgCompressed = () => (S.local ? S.local.compression : S.cand && S.cand.compression) || null;
const imgName = () => (S.local ? S.local.name : S.cand && S.cand.filename) || "";

/* ---------------------------------------------------------------- steps */
function stepAllowed(n) {
  if (n <= 1) return true;
  if (n === 2) return !!S.res;
  if (n === 3) return !!(S.cand || S.local);
  if (n === 4) return !!((S.cand || S.local) && S.drive) || !!S.job;
  return false;
}
function go(n) {
  if (!stepAllowed(n)) return;
  if (S.job && !["done", "error", "cancelled"].includes(S.job.phase) && n !== 4) { toast("A job is running – please wait for it to finish."); return; }
  S.step = n;
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "v" + n));
  closeDrawer();
  clearInterval(S.drivePoll);
  if (n === 3) { loadDrives(); S.drivePoll = setInterval(loadDrives, 3000); }
  if (n === 4 && !S.job) renderFlash();
  updateRail();
  $("#main").scrollTop = 0;
}
function updateRail() {
  $$(".steps li").forEach((li) => {
    const n = +li.dataset.step;
    li.classList.toggle("active", n === S.step);
    li.classList.toggle("done", n < S.step && stepAllowed(n + 1));
    li.classList.toggle("locked", !stepAllowed(n));
  });
  $("#s1").textContent = S.distro ? S.distro.name : S.local ? "Custom image" : "Pick a distro";
  $("#s2").textContent = S.local ? S.local.name : S.cand ? `${S.cand.version || ""} ${S.cand.edition}`.trim() : "Version & edition";
  $("#s3").textContent = S.drive ? `${S.drive.name} · ${human(S.drive.size)}` : "Target device";
  $("#s4").textContent = S.job ? (S.job.phase === "done" ? "Complete" : S.job.phase === "error" ? "Failed" : S.job.phase === "cancelled" ? "Cancelled" : "In progress…") : "Download & write";
}

/* ---------------------------------------------------------------- system */
async function loadSystem() {
  try {
    S.sys = await api("/api/system");
    $("#btnDonate").hidden = !S.sys.donate_url;
    const h = S.sys.hardware;
    S.arch = h.arch;
    const gpu = (h.gpu_vendors || [])[0];
    $("#hwSummary").textContent = [h.arch, h.ram ? Math.round(h.ram / 1e9) + " GB" : null, h.firmware.split(" ")[0], gpu].filter(Boolean).join(" · ");
    $("#flasherInfo").innerHTML = `${esc(h.os_label)}<br>Flasher: ${esc(S.sys.flasher)}`;
  } catch (e) { $("#hwSummary").textContent = "Hardware probe failed"; }
}
function hwPopover() {
  const old = $(".hw-pop"); if (old) { old.remove(); return; }
  const h = S.sys && S.sys.hardware; if (!h) return;
  const p = document.createElement("div"); p.className = "hw-pop";
  p.innerHTML = `<b>This computer</b><div class="muted" style="font-size:12px">Used to recommend the right image. If you're making a USB for a different machine, switch the architecture on the Image step.</div>
  <dl>
    <dt>OS</dt><dd>${esc(h.os_label)}</dd>
    <dt>Architecture</dt><dd>${esc(h.arch)}</dd>
    <dt>CPU</dt><dd>${esc(h.cpu)} (${esc(h.cores)} threads)</dd>
    <dt>Memory</dt><dd>${human(h.ram)}</dd>
    <dt>Firmware</dt><dd>${esc(h.firmware)}${h.secure_boot ? " · Secure Boot " + esc(h.secure_boot) : ""}</dd>
    <dt>Graphics</dt><dd>${(h.gpus || []).map(esc).join("<br>") || "—"}</dd>
    <dt>Privileges</dt><dd>${h.admin ? "Administrator" : "Standard user (will prompt when flashing)"}</dd>
  </dl>`;
  document.body.appendChild(p);
  setTimeout(() => document.addEventListener("click", function off(ev) { if (!p.contains(ev.target) && ev.target.closest("#hwChip") == null) { p.remove(); document.removeEventListener("click", off); } }), 0);
}

/* ---------------------------------------------------------------- catalog */
async function loadDistros(refresh = false) {
  $("#btnRefresh").classList.add("spin");
  try {
    const r = refresh ? await api("/api/refresh", {}) : await api("/api/distros");
    S.items = r.items; S.online = r.online; S.catalogDate = r.catalog_date || "";
    buildFilters(); renderGrid();
  } catch (e) { toast("Could not load catalog: " + e.message, true); }
  $("#btnRefresh").classList.remove("spin");
}
const BASES = ["Debian", "Ubuntu", "Arch", "Fedora", "Red Hat", "openSUSE", "Slackware", "Gentoo", "Independent"];
function buildFilters() {
  const count = (k) => { const m = new Map(); S.items.forEach((i) => (i[k] || []).forEach((v) => m.set(v, (m.get(v) || 0) + 1))); return m; };
  const bases = count("based_on");
  const chips = ["", ...BASES.filter((b) => bases.has(b)), ...[...bases.entries()].filter(([b, n]) => !BASES.includes(b) && n >= 4).map(([b]) => b)];
  $("#baseChips").innerHTML = chips.map((b) => `<button class="chip ${b === S.base ? "on" : ""}" data-base="${esc(b)}">${b ? esc(b) : "All"}${b ? `<i>${bases.get(b)}</i>` : ""}</button>`).join("");
  const fill = (sel, m, label) => {
    const cur = sel.value;
    sel.innerHTML = `<option value="">${label}</option>` + [...m.entries()].sort((a, b) => b[1] - a[1]).slice(0, 40).map(([v, n]) => `<option value="${esc(v)}">${esc(v)} (${n})</option>`).join("");
    sel.value = cur;
  };
  fill($("#fDesktop"), count("desktop"), "Any desktop");
  fill($("#fCategory"), count("category"), "Any category");
}
function filtered() {
  const q = S.search.trim().toLowerCase();
  const de = $("#fDesktop").value, cat = $("#fCategory").value;
  const active = $("#fActive").checked, ranked = $("#fRanked").checked;
  let list = S.items.filter((i) => {
    if (q) { const hay = (i.name + " " + i.slug + " " + (i.based_on || []).join(" ") + " " + (i.desktop || []).join(" ")).toLowerCase(); if (!q.split(/\s+/).every((w) => hay.includes(w))) return false; }
    else if (ranked && i.rank == null) return false;
    if (S.base && !(i.based_on || []).includes(S.base)) return false;
    if (de && !(i.desktop || []).includes(de)) return false;
    if (cat && !(i.category || []).includes(cat)) return false;
    if (active && i.status && !/active/i.test(i.status)) return false;
    return true;
  });
  if (S.sort === "name") list = list.slice().sort((a, b) => a.name.localeCompare(b.name));
  return list;
}
function hasSummary(i) { return Boolean((i.based_on && i.based_on.length) || (i.desktop && i.desktop.length) || i.latest); }
function summaryLine(i) {
  const base = summarize("based", i.based_on || []).shown;
  const b = !base.length ? "" : base[0] === "Independent" ? "Independent" : base.join(" / ") + "-based";
  const de = summarize("de", i.desktop || []).shown.slice(0, 2).join(", ");
  return [b, de].filter(Boolean).join(" · ");
}
function cardHTML(i, maxHits) {
  const line = summaryLine(i);
  const cat = summarize("cat", i.category || []).shown[0];
  const inactive = i.status && !/active/i.test(i.status);
  const loading = !hasSummary(i) && !i._tried;
  return `
    <div class="card ${S.distro && S.distro.slug === i.slug ? "sel" : ""}" data-slug="${esc(i.slug)}" tabindex="0">
      ${tile(i.name, "mono-tile", i.slug)}
      <div class="body">
        <div class="name">${esc(i.name)}</div>
        ${line ? `<div class="sum" title="${esc(line)}">${esc(line)}</div>` : loading ? `<div class="sum skel-line"></div>` : `<div class="sum muted">No details listed</div>`}
        <div class="meta">${i.latest ? `<span class="mono ver">${esc(i.latest)}</span>` : ""}${cat ? `<span>${esc(cat)}</span>` : ""}${inactive ? `<span class="tag w">${esc(i.status)}</span>` : ""}</div>
        ${i.hits ? `<div class="heat" title="${i.hits.toLocaleString()} page hits/day on DistroWatch"><i style="width:${Math.max(3, Math.sqrt(i.hits / maxHits) * 100)}%"></i></div>` : ""}
      </div>
      ${i.rank ? `<span class="rank" title="DistroWatch popularity rank">#${i.rank}</span>` : ""}
    </div>`;
}
function renderGrid() {
  const list = filtered();
  const maxHits = Math.max(1, ...S.items.map((i) => i.hits || 0));
  $("#countLine").textContent = `${list.length} of ${S.items.length} distributions${S.catalogDate ? ` · catalog updated ${S.catalogDate}` : ""}`;
  $("#emptyGrid").classList.toggle("hidden", list.length > 0);
  $("#grid").innerHTML = list.slice(0, 400).map((i) => cardHTML(i, maxHits)).join("");
  observeCards();
}

/* Fill in card details lazily as cards scroll into view (cached on disk by the app). */
const sumQueue = new Set();
let sumTimer = null, sumBusy = false;
const cardObserver = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
  for (const e of entries) {
    if (!e.isIntersecting) continue;
    cardObserver.unobserve(e.target);
    sumQueue.add(e.target.dataset.slug);
  }
  clearTimeout(sumTimer); sumTimer = setTimeout(flushSummaries, 250);
}, { rootMargin: "300px 0px" }) : null;
function observeCards() {
  if (!cardObserver) return;
  cardObserver.disconnect();
  document.querySelectorAll("#grid .card").forEach((el) => {
    const it = S.items.find((i) => i.slug === el.dataset.slug);
    if (it && !hasSummary(it) && !it._tried) cardObserver.observe(el);
  });
}
async function flushSummaries() {
  if (sumBusy || !sumQueue.size) return;
  sumBusy = true;
  const slugs = [...sumQueue].slice(0, 12); slugs.forEach((s) => sumQueue.delete(s));
  try {
    const r = await api("/api/summaries", { slugs });
    const maxHits = Math.max(1, ...S.items.map((i) => i.hits || 0));
    for (const slug of slugs) {
      const it = S.items.find((i) => i.slug === slug); if (!it) continue;
      Object.assign(it, r[slug] || {}); it._tried = true;
      const el = document.querySelector(`#grid .card[data-slug="${CSS.escape(slug)}"]`);
      if (el) el.outerHTML = cardHTML(it, maxHits);
    }
  } catch (e) { slugs.forEach((s) => { const it = S.items.find((i) => i.slug === s); if (it) it._tried = true; }); }
  sumBusy = false;
  if (sumQueue.size) setTimeout(flushSummaries, 150);
}
let idxTimer = null;
/* ---------------------------------------------------------------- drawer */
async function openDrawer(slug) {
  const base = S.items.find((i) => i.slug === slug) || { slug, name: slug };
  const dr = $("#drawer"); dr.classList.add("open"); dr.setAttribute("aria-hidden", "false");
  $("#drawerBody").innerHTML = drawerHTML(base, true);
  try {
    const d = await api("/api/distro?slug=" + encodeURIComponent(slug));
    Object.assign(base, { based_on: d.based_on, desktop: d.desktop, category: d.category, status: d.status, latest: d.latest });
    if ($("#drawer").classList.contains("open")) $("#drawerBody").innerHTML = drawerHTML({ ...base, ...d }, false);
  } catch (e) { /* keep basic info */ }
  const b = $("#btnFind"); if (b) b.onclick = () => chooseDistro({ ...base });
}
/* Short, readable summaries for the detail card (DistroWatch lists can be very long). */
const DE_ORDER = ["GNOME", "KDE Plasma", "Cinnamon", "Xfce", "MATE", "Budgie", "LXQt", "COSMIC", "Pantheon", "LXDE", "Deepin", "Enlightenment", "i3", "Sway", "Hyprland", "Openbox", "Fluxbox"];
const ARCH_MAP = [
  [/^(x86[_-]?64|amd64|x64)$/i, "x86-64"], [/^(i[3-6]86|x86|ia32)$/i, "x86 32-bit"],
  [/^(aarch64|arm64|armv8)$/i, "ARM64"], [/^(armhf|armel|arm|armv[5-7]\w*)$/i, "ARM 32-bit"],
  [/^riscv/i, "RISC-V"], [/^(ppc|powerpc)/i, "PowerPC"], [/^s390/i, "IBM Z"],
  [/^mips/i, "MIPS"], [/^loong/i, "LoongArch"], [/^sparc/i, "SPARC"],
];
function summarize(kind, v) {
  let list = (Array.isArray(v) ? v : String(v || "").split(/\s*,\s*/)).map((x) => String(x).trim()).filter(Boolean);
  if (kind === "based") list = list.map((x) => x.replace(/\s*\(.*?\)\s*/g, "").trim());
  if (kind === "arch") list = list.map((x) => { const m = ARCH_MAP.find(([re]) => re.test(x)); return m ? m[1] : x; });
  if (kind === "de") {
    const rank = (x) => { const i = DE_ORDER.findIndex((d) => x.toLowerCase().startsWith(d.toLowerCase())); return i < 0 ? 99 : i; };
    list = list.filter((x) => !/^(no desktop|none)$/i.test(x)).sort((a, b) => rank(a) - rank(b));
  }
  if (kind === "arch") { const order = ["x86-64", "ARM64", "x86 32-bit", "ARM 32-bit", "RISC-V"]; const r = (x) => { const i = order.indexOf(x); return i < 0 ? 9 : i; }; list.sort((a, b) => r(a) - r(b)); }
  list = [...new Set(list)];
  const max = kind === "cat" ? 3 : kind === "based" ? 2 : 3;
  return { shown: list.slice(0, max), rest: list.slice(max) };
}
function factRow(label, v, kind) {
  if (!v || (Array.isArray(v) && !v.length)) return "";
  if (!kind) return `<dt>${label}</dt><dd>${esc(Array.isArray(v) ? v.join(", ") : v)}</dd>`;
  const { shown, rest } = summarize(kind, v);
  if (!shown.length) return "";
  const more = rest.length ? `<button class="more-link" data-more="${esc(rest.join(", "))}" title="${esc(rest.join(", "))}">+${rest.length} more</button>` : "";
  return `<dt>${label}</dt><dd>${esc(shown.join(", "))}${more}</dd>`;
}
function drawerHTML(d, loading) {
  const row = (k, v) => factRow(k, v);
  return `
    <div class="d-head">${tile(d.name, "mono-tile", d.slug)}<div><h2>${esc(d.name)}</h2><div class="muted">${d.rank ? `#${d.rank} on DistroWatch` : "DistroWatch listing"}${d.hits ? ` · ${d.hits.toLocaleString()} hits/day` : ""}</div></div></div>
    ${loading ? `<div class="skel" style="height:90px"></div><div class="skel" style="height:140px;margin-top:12px"></div>` : `
    <div class="desc">${esc(d.description || "No description available.")}</div>
    <dl class="facts">${factRow("Based on", d.based_on, "based")}${factRow("Desktop", d.desktop, "de")}${factRow("Architecture", d.architecture, "arch")}${factRow("Category", d.category, "cat")}${row("Origin", d.origin)}${row("Status", d.status)}</dl>
    ${d.releases && d.releases.length ? `<h4>Recent releases</h4><div class="rels">${d.releases.map((r) => `<span title="${esc(r.date || "")}">${esc(r.version)}</span>`).join("")}</div>` : ""}
    ${d.homepage ? `<h4>Links</h4><div style="display:flex;flex-direction:column;gap:4px;font-size:13px"><a href="${esc(d.homepage)}" target="_blank" rel="noopener">${esc(d.homepage)}</a><a href="https://distrowatch.com/table.php?distribution=${encodeURIComponent(d.slug)}" target="_blank" rel="noopener">View on DistroWatch</a></div>` : ""}`}
    <div class="d-actions"><button class="btn" id="btnFind" ${loading ? "disabled" : ""}>Find ISO images →</button></div>`;
}
$("#drawerBody").addEventListener("click", (e) => {
  const b = e.target.closest(".more-link"); if (!b) return;
  b.replaceWith(document.createTextNode(", " + b.dataset.more));
});
function closeDrawer() { const d = $("#drawer"); d.classList.remove("open"); d.setAttribute("aria-hidden", "true"); }

/* ---------------------------------------------------------------- images */
async function chooseDistro(d) {
  S.distro = d; S.local = null; S.cand = null; S.res = { candidates: [] }; S.job = null;
  renderGrid(); go(2);
  $("#imgTitle").textContent = d.name;
  $("#imgSub").textContent = "Scanning official mirrors for ISO images…";
  $("#archSeg").innerHTML = "";
  $("#imgBody").innerHTML = `<div class="scan"><div class="pulse"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg></div>
    <div><b style="color:var(--text)">Looking for downloads</b><br>Checking mirrors and reading file sizes. This can take up to ~30 seconds for less common distros.</div></div>`;
  try {
    const r = await api("/api/resolve?slug=" + encodeURIComponent(d.slug));
    if (S.distro !== d) return;
    S.res = r; renderImages();
  } catch (e) {
    // "nothing found" arrives as an error; keep the distro's name and download pages for the guided box
    let info = {};
    try { info = await api("/api/distro?slug=" + encodeURIComponent(d.slug)); } catch (_) { /* offline */ }
    if (S.distro !== d) return;
    S.res = { slug: d.slug, name: info.name || d.name, candidates: [], error: e.message,
              homepage: info.homepage || null, mirrors: info.mirrors || [] };
    renderImages();
  }
}
function renderImages() {
  const r = S.res, h = S.sys ? S.sys.hardware : { arch: "x86_64" };
  const archs = [...new Set(r.candidates.map((c) => c.arch))];
  if (!archs.includes(S.arch) && archs.length) S.arch = archs.includes(h.arch) ? h.arch : archs[0];
  $("#archSeg").innerHTML = archs.length > 1 ? archs.map((a) => `<button class="${a === S.arch ? "on" : ""}" data-arch="${esc(a)}">${esc(a)}${a === h.arch ? " · this PC" : ""}</button>`).join("") : "";
  const list = r.candidates.filter((c) => archs.length <= 1 || c.arch === S.arch);
  if (!S.cand) S.cand = list.find((c) => c.recommended) || (list[0] && list[0].compatible !== false ? list[0] : null);
  $("#imgSub").innerHTML = r.candidates.length
    ? `${r.candidates.length} image${r.candidates.length > 1 ? "s" : ""} found via ${esc(r.method)} · this PC is <b>${esc(h.arch)}</b>, ${human(h.ram)} RAM, ${esc(h.firmware)}`
    : "";
  if (!r.candidates.length) {
    $("#imgBody").innerHTML = guidedHTML(r, true);
    wireGuided(r);
    return;
  }
  $("#imgBody").innerHTML = `<div class="img-list">${list.map((c, i) => `
    <div class="img ${S.cand === c ? "sel" : ""} ${c.compatible === false ? "incompatible" : ""}" data-i="${r.candidates.indexOf(c)}">
      <span class="radio"></span>
      <div style="min-width:0">
        <div class="t">${esc(c.edition)} ${c.version ? `<span class="mono muted" style="font-weight:500">${esc(c.version)}</span>` : ""}${c.recommended ? `<span class="badge rec">★ Recommended</span>` : ""}</div>
        <div class="f">${esc(c.filename)}</div>
        ${c.why && c.why.length ? `<div class="why">${c.why.map(esc).join(" · ")}</div>` : ""}
      </div>
      ${c.compression ? `<span class="tag" title="Compressed download (${esc(c.compression)}); DistroDrop unpacks it before writing">${esc(c.compression)}</span>` : ""}
      <span class="tag ${c.arch === h.arch ? "a" : "w"}">${esc(c.arch)}</span>
      <div class="size">${human(c.size)}<small>${esc(c.source)}${c.signed_by ? ` · <span class="sig-ok" title="Checked against ${esc(c.signed_by)}'s OpenPGP signature">signed</span>` : c.sha256 || c.checksum_url || c.seen_sha256 ? " · SHA-256" : ""}</small></div>
    </div>`).join("")}</div>
    ${r.share_url ? `<div class="callout ok saved-note"><div><b>Saved.</b> Next time DistroDrop looks here first for ${esc(r.name)}.
        Help other users by sharing it; shared fixes are checked and reviewed before anyone else gets them.
        <div style="margin-top:8px"><button class="ghost sm" id="btnShare">Share this fix ↗</button></div></div></div>` : ""}
    ${r.saved ? `<div class="muted small-note">Found using the download page you saved earlier. <a href="#" id="lnkForget">Forget it</a></div>` : ""}
    ${S.distro && S.distro.slug !== "custom" ? `<div class="muted small-note">Not the release you expected? <a href="#" id="lnkGuided">Find it on ${esc(r.name || "the project")}'s download page</a></div><div id="guidedSlot"></div>` : ""}
    <div class="foot-bar"><div class="muted" id="imgPick"></div><button class="btn" id="btnToDrive">Choose USB drive →</button></div>`;
  if ($("#btnShare")) $("#btnShare").onclick = () => openExternal(r.share_url);
  if ($("#lnkForget")) $("#lnkForget").onclick = async (e) => { e.preventDefault(); await api("/api/forget_source", { slug: r.slug }); toast("Forgotten. DistroDrop will search automatically next time."); };
  if ($("#lnkGuided")) $("#lnkGuided").onclick = (e) => { e.preventDefault(); $("#guidedSlot").innerHTML = guidedHTML(r, false); wireGuided(r); $("#guidedSlot").scrollIntoView({ behavior: "smooth", block: "center" }); };
  updateImgFoot();
}
/* Guided "find the download page" flow: shown when nothing was found (or the user wants another release). */
function guidedHTML(r, empty) {
  const pages = [...new Set((r.mirrors || []).filter(Boolean))].slice(0, 3);
  const btns = pages.map((m, i) => `<button class="ghost sm" data-open="${esc(m)}">${i ? "Mirror " + (i + 1) : "Download page"} ↗</button>`).join("")
    + (r.homepage && !pages.includes(r.homepage) ? `<button class="ghost sm" data-open="${esc(r.homepage)}">Homepage ↗</button>` : "");
  return `<div class="guided callout ${empty ? "info" : "plain"}"><div style="width:100%">
    ${empty ? `<b>Couldn't find a current download for ${esc(r.name || "this distro")} automatically.</b> ${esc(r.error && !/^No (ISO )?images found/.test(r.error) ? r.error : "")}` : `<b>Find another release</b>`}
    <ol class="guided-steps">
      <li><b>Open the project's download page.</b> ${btns ? `<div class="btnrow">${btns}</div>` : `<span class="muted">No download page is listed. Search the web for "${esc(r.name || "")} download".</span>`}</li>
      <li><b>Copy the page's address, or the download link itself</b>, and paste it here. A page is better: DistroDrop re-checks it for new releases.
        <div class="btnrow"><input class="text" id="inGuided" placeholder="https://… (download page, mirror folder, GitHub/SourceForge project, or .iso link)"><button class="btn sm" id="btnGuided">Find images</button></div></li>
      <li class="muted">DistroDrop checks that the images belong to ${esc(r.name || "this distro")}, remembers the address for next time, and lets you share it.</li>
    </ol></div></div>`;
}
function wireGuided(r) {
  $$("[data-open]").forEach((b) => b.onclick = () => openExternal(b.dataset.open));
  const go2 = async () => {
    const url = $("#inGuided").value.trim();
    if (!/^https?:\/\//i.test(url)) return toast("Paste a web address starting with http:// or https://", true);
    const btn = $("#btnGuided"); btn.disabled = true; btn.textContent = "Looking…";
    try {
      const res = await api("/api/resolve_url", { url, slug: S.distro && S.distro.slug !== "custom" ? S.distro.slug : null, arch: S.arch });
      if (!res.candidates.length) throw new Error(res.error || "No disk images found at that address.");
      res.homepage = res.homepage || r.homepage; res.mirrors = res.mirrors || r.mirrors;
      S.res = res; S.cand = null; renderImages();
    } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Find images"; }
  };
  $("#btnGuided").onclick = go2;
  $("#inGuided").onkeydown = (e) => { if (e.key === "Enter") go2(); };
}
async function openExternal(url) {
  try { await api("/api/open", { url }); } catch (e) { window.open(url, "_blank", "noopener"); }
}
function updateImgFoot() {
  const c = S.cand;
  $("#imgPick").innerHTML = !c ? "Select an image"
    : c.compression ? `Selected <b style="color:var(--text)">${esc(c.filename)}</b> · compressed download${c.size ? ` (${human(c.size)})` : ""}; it's unpacked first and the drive size is checked before writing`
    : `Selected <b style="color:var(--text)">${esc(c.filename)}</b> · needs a <b style="color:var(--text)">${c.size ? nextUsb(c.size) + " GB" : "suitably sized"}</b> drive or larger`;
  $("#btnToDrive").disabled = !c;
  updateRail();
}
const nextUsb = (b) => [1, 2, 4, 8, 16, 32, 64, 128].find((g) => g * 1e9 * 0.93 >= b) || 128;

/* ---------------------------------------------------------------- local / url */
/* ---------------------------------------------------------------- downloads folder */
function storageModal() {
  const sy = S.sys || {}, sum = sy.iso_summary || { count: 0, bytes: 0 };
  const isDefault = !sy.iso_dir_custom;
  modal(`<h3>Downloads folder</h3>
    <p>Where DistroDrop keeps the images it downloads. Leave it on the default, or choose a folder with more space, such as a data drive.</p>
    ${sy.iso_dir_unavailable ? `<div class="callout bad" style="margin-bottom:12px"><div>Your chosen folder <code>${esc(sy.iso_dir_custom)}</code> isn't available right now (an unplugged drive?), so downloads go to the default folder until it's back.</div></div>` : ""}
    <h4>Folder ${isDefault ? `<span class="muted">(default)</span>` : ""}</h4>
    <div style="display:flex;gap:8px">
      <input class="text" id="stPath" value="${esc(sy.iso_dir_custom || sy.iso_dir_default || sy.iso_dir || "")}" spellcheck="false" style="flex:1">
      <button class="ghost" id="stBrowse">Browse…</button>
    </div>
    <p class="muted" style="font-size:12.5px;margin:8px 0 12px">Default: <code>${esc(sy.iso_dir_default || "")}</code> · ${human(sy.iso_dir_free || 0)} free in the current folder</p>
    ${sum.count ? `<label style="display:flex;gap:8px;align-items:center;margin-bottom:6px;cursor:pointer"><input type="checkbox" id="stMove" checked> Move my ${sum.count} downloaded image${sum.count > 1 ? "s" : ""} (${human(sum.bytes)}) to the new folder</label>` : ""}
    <div class="acts">
      <button class="ghost" id="stOpen">Open folder</button>
      ${isDefault ? "" : `<button class="ghost" id="stDefault">Use default</button>`}
      <button class="ghost" data-close>Cancel</button>
      <button class="btn" id="stSave">Save</button>
    </div>`);
  const save = async (path) => {
    const btn = $("#stSave"); btn.disabled = true; btn.textContent = $("#stMove")?.checked ? "Moving…" : "Saving…";
    try {
      const r = await api("/api/storage", { iso_dir: path, move: !!$("#stMove")?.checked });
      Object.assign(S.sys, r); S.sys = await api("/api/system");
      closeModal();
      toast(`Downloads will go to ${r.iso_dir}` + (r.moved ? ` · moved ${r.moved} file${r.moved > 1 ? "s" : ""}` : "") + (r.failed?.length ? ` · ${r.failed.length} couldn't be moved` : ""), !!r.failed?.length);
    } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Save"; }
  };
  $("#stSave").onclick = () => { const v = $("#stPath").value.trim(); save(v === sy.iso_dir_default ? "" : v); };
  if ($("#stDefault")) $("#stDefault").onclick = () => save("");
  $("#stOpen").onclick = () => api("/api/open-folder", {}).catch((e) => toast(e.message, true));
  $("#stBrowse").onclick = async () => {
    try { const r = await api("/api/pick-folder", { start: $("#stPath").value }); if (r.path) $("#stPath").value = r.path; }
    catch (e) { toast(e.message, true); $("#stPath").focus(); }
  };
}

function localModal(tab = "url") {
  const cached = (S.sys && S.sys.cached_isos) || [];
  modal(`<h3>Use your own image</h3><p>Paste a direct image link (.iso, .img, or compressed .img.xz / .gz / .bz2 / .zst / .zip) or a download page to scan, or flash an image that's already on this computer.</p>
    <div class="tabs"><button data-tab="url" class="${tab === "url" ? "on" : ""}">From a URL</button><button data-tab="file" class="${tab === "file" ? "on" : ""}">Local file</button></div>
    <div id="tabUrl" class="${tab === "url" ? "" : "hidden"}"><input class="text" id="inUrl" placeholder="https://example.org/distro-1.0-amd64.iso"></div>
    <div id="tabFile" class="${tab === "file" ? "" : "hidden"}"><input class="text" id="inPath" placeholder="${S.sys && S.sys.hardware.os === "windows" ? "C:\\Users\\you\\Downloads\\distro.iso" : "~/Downloads/distro.iso"}">
      ${cached.length ? `<h4>Previously downloaded</h4><div class="cached">${cached.map((c) => `<button data-path="${esc(c.path)}"><span>${esc(c.name)}</span><span class="muted">${human(c.size)}</span></button>`).join("")}</div>` : ""}</div>
    <div class="acts"><button class="ghost" data-close>Cancel</button><button class="btn" id="btnUseLocal">Continue</button></div>`);
  $$("#modal .tabs button").forEach((b) => b.onclick = () => { $$("#modal .tabs button").forEach((x) => x.classList.toggle("on", x === b)); $("#tabUrl").classList.toggle("hidden", b.dataset.tab !== "url"); $("#tabFile").classList.toggle("hidden", b.dataset.tab !== "file"); });
  $$("#modal .cached button").forEach((b) => b.onclick = () => { $("#inPath").value = b.dataset.path; });
  $("#btnUseLocal").onclick = async () => {
    const isUrl = !$("#tabUrl").classList.contains("hidden");
    const btn = $("#btnUseLocal"); btn.disabled = true; btn.textContent = "Checking…";
    try {
      if (isUrl) {
        const url = $("#inUrl").value.trim(); if (!/^https?:\/\//i.test(url)) throw new Error("Enter an http(s) URL");
        const r = await api("/api/resolve_url", { url });
        closeModal();
        S.distro = { slug: "custom", name: "Custom image" }; S.local = null; S.cand = null; S.res = r; S.job = null;
        $("#imgTitle").textContent = "Custom image"; go(2); renderImages();
      } else {
        const r = await api("/api/local_iso", { path: $("#inPath").value });
        if (!r.ok) throw new Error(r.error);
        closeModal(); S.local = r; S.cand = null; S.distro = null; S.res = S.res || { candidates: [] }; S.job = null; go(3);
      }
    } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Continue"; }
  };
}

/* ---------------------------------------------------------------- drives */
async function loadDrives() {
  const need = imgSize();
  $("#needLine").innerHTML = `Image <b style="color:var(--text)">${esc(imgName())}</b> needs <b style="color:var(--text)">${human(need)}</b>${need ? ` — use a ${nextUsb(need)} GB drive or larger` : ""}.`;
  try {
    const r = await api("/api/drives");
    S.drives = r.drives;
    if (S.drive && !r.drives.find((d) => d.id === S.drive.id)) S.drive = null;
    renderDrives(r.error);
  } catch (e) { renderDrives(e.message); }
}
function renderDrives(err) {
  const need = imgSize();
  const usb = `<svg viewBox="0 0 24 24"><rect x="7" y="2" width="10" height="7" rx="1"/><path d="M5 9h14v9a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4z"/><path d="M10 5h.01M14 5h.01"/></svg>`;
  if (!S.drives.length) {
    $("#drives").innerHTML = `<div class="scan" style="grid-column:1/-1"><div class="pulse">${usb}</div><div><b style="color:var(--text)">Insert a USB drive</b><br>${err ? esc(err) : "Waiting for a removable drive… the list refreshes automatically."}</div></div>`;
  } else {
    $("#drives").innerHTML = S.drives.map((d) => {
      const small = need && d.size && d.size < need;
      const pct = need && d.size ? Math.min(100, (need / d.size) * 100) : 0;
      return `<div class="drive ${small ? "small" : ""} ${S.drive && S.drive.id === d.id ? "sel" : ""}" data-id="${esc(d.id)}">
        <div class="row"><div class="usb-ico">${usb}</div><div style="min-width:0"><div class="n">${esc(d.name)}</div><div class="d">${esc(d.id)} · ${esc(d.bus)}</div></div><div class="cap">${human(d.size)}</div></div>
        <div class="capbar"><i style="width:${pct}%"></i></div>
        <div class="note">${small ? `Too small — needs ${human(need)}, drive is ${human(d.size)}` : need && imgCompressed() ? `Compressed download is ${pct.toFixed(0)}% of the drive · unpacked size is checked before writing` : need ? `Image uses ${pct.toFixed(0)}% of the drive` : "Image size unknown"}${d.mounts && d.mounts.length ? ` · mounted at ${esc(d.mounts.join(", "))}` : ""}${d.labels && d.labels.length ? ` · “${esc(d.labels.join(", "))}”` : ""}</div>
      </div>`;
    }).join("") + `<div class="foot-bar" style="grid-column:1/-1;position:static"><div></div><button class="btn" id="btnToFlash" ${S.drive ? "" : "disabled"}>Review &amp; flash →</button></div>`;
  }
  updateRail();
}

/* ---------------------------------------------------------------- flash */
function renderFlash() {
  const h = S.sys.hardware, need = imgSize();
  $("#flashTitle").textContent = "Ready to flash"; $("#back4").classList.remove("hidden");
  $("#flashSub").textContent = "Review the image and target drive, then start.";
  const src = S.local ? `<div class="v">${esc(S.local.name)}</div><div class="s">${esc(S.local.path)}</div>`
    : `<div class="v">${esc((S.distro && S.distro.name) || "Image")} ${esc(S.cand.version || "")}</div><div class="s">${esc(S.cand.edition)} · ${esc(S.cand.arch)} · ${human(need)}</div>`;
  $("#flashBody").innerHTML = `
    <div class="summary">
      <div class="sumcard"><div class="k">Image</div>${src}</div>
      <div class="arrow"><svg viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6"/></svg></div>
      <div class="sumcard"><div class="k">Target drive</div><div class="v">${esc(S.drive.name)}</div><div class="s">${esc(S.drive.id)} · ${human(S.drive.size)}</div></div>
    </div>
    <div class="callout info" style="margin-bottom:20px"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.01"/></svg>
      <div>${S.local ? "" : "The image will be downloaded and checked: against the publisher's OpenPGP signature for distros that sign their releases, otherwise against the published SHA-256. If it can't be verified, you'll be asked before anything is written. Then it's "}written with <b>${esc(S.sys.flasher)}</b>. ${h.admin ? "" : "You'll be asked for your administrator password before writing."}</div></div>
    <div class="beta-note">DistroDrop is <b>beta software</b> and you may run into bugs. If something doesn't work, please <a data-report>report it</a>. Every report helps improve the app.</div>
    <div style="display:flex;gap:12px;align-items:center">
      <button class="btn big danger" id="btnFlash"><svg viewBox="0 0 24 24"><path d="M13 2L4 14h7l-1 8 9-12h-7z"/></svg>Erase drive &amp; flash</button>
      ${S.local ? "" : `<button class="ghost" id="btnDlOnly">Download only</button>`}
    </div>`;
}
function confirmFlash() {
  modal(`<h3>Erase ${esc(S.drive.name)}?</h3>
    <p>All data on <b style="color:var(--text)">${esc(S.drive.id)}</b> (${human(S.drive.size)}) will be permanently destroyed and replaced with <b style="color:var(--text)">${esc(imgName())}</b>.</p>
    <p>Type <code>ERASE</code> to confirm.</p>
    <input class="text" id="inConfirm" autocomplete="off" placeholder="ERASE">
    <div class="acts"><button class="ghost" data-close>Cancel</button><button class="btn danger" id="btnGo" disabled>Flash now</button></div>`);
  const i = $("#inConfirm"); i.focus();
  i.oninput = () => { $("#btnGo").disabled = i.value.trim().toUpperCase() !== "ERASE"; };
  i.onkeydown = (e) => { if (e.key === "Enter" && !$("#btnGo").disabled) $("#btnGo").click(); };
  $("#btnGo").onclick = () => { closeModal(); startJob(true, i.value); };
}
/* First download: ask where images should go (default or a folder of the user's choice), once. */
function firstFolderPrompt() {
  return new Promise((resolve) => {
    const sy = S.sys || {}, sum = sy.iso_summary || { count: 0, bytes: 0 };
    modal(`<h3>Where should downloads go?</h3>
      <p>Choose where DistroDrop keeps the images it downloads, or use the default. Every download after this goes to the same place. You can change it later with <b>Downloads folder</b> at the bottom of the sidebar.</p>
      <h4>Folder</h4>
      <div style="display:flex;gap:8px">
        <input class="text" id="ffPath" value="${esc(sy.iso_dir_default || sy.iso_dir || "")}" spellcheck="false" style="flex:1">
        <button class="ghost" id="ffBrowse">Browse…</button>
      </div>
      <p class="muted" style="font-size:12.5px;margin:8px 0 12px">Default: <code>${esc(sy.iso_dir_default || "")}</code></p>
      ${sum.count ? `<label style="display:flex;gap:8px;align-items:center;margin-bottom:6px;cursor:pointer"><input type="checkbox" id="ffMove" checked> Also move my ${sum.count} downloaded image${sum.count > 1 ? "s" : ""} (${human(sum.bytes)}) there</label>` : ""}
      <div class="acts">
        <button class="ghost" id="ffDefault">Use default folder</button>
        <button class="btn" id="ffUse">Use this folder</button>
      </div>`);
    let done = false;
    S.onModalClose = () => { if (!done) resolve(false); };     // closed with Esc / outside click: don't start
    const choose = async (path) => {
      const btns = $$("#modal .acts button"); btns.forEach((b) => (b.disabled = true));
      try {
        const r = await api("/api/storage", { iso_dir: path, move: !!$("#ffMove")?.checked });
        Object.assign(S.sys, r); S.sys.iso_dir_chosen = true;
        try { S.sys = await api("/api/system"); } catch (_) {}
        done = true; closeModal();
        toast(`Downloads will go to ${r.iso_dir}`);
        resolve(true);
      } catch (e) { toast(e.message, true); btns.forEach((b) => (b.disabled = false)); }
    };
    $("#ffDefault").onclick = () => choose("");
    $("#ffUse").onclick = () => { const v = $("#ffPath").value.trim(); choose(!v || v === sy.iso_dir_default ? "" : v); };
    $("#ffBrowse").onclick = async () => {
      try { const r = await api("/api/pick-folder", { start: $("#ffPath").value }); if (r.path) $("#ffPath").value = r.path; }
      catch (e) { toast(e.message, true); $("#ffPath").focus(); }
    };
  });
}

async function startJob(withDrive, confirmText) {
  if (!S.local && S.sys && !S.sys.iso_dir_chosen) {
    if (!(await firstFolderPrompt())) return;
  }
  try {
    const body = { candidate: S.local ? null : S.cand, local_path: S.local ? S.local.path : null };
    if (withDrive) { body.drive_id = S.drive.id; body.confirm = confirmText; }
    const r = await api("/api/start", body);
    S.job = { id: r.id, phase: "queued" }; S.jobKind = withDrive ? "flash" : "download";
    $("#back4").classList.add("hidden");
    pollJob();
  } catch (e) { toast(e.message, true); }
}
async function pollJob() {
  clearTimeout(S.jobPoll);
  try {
    const j = await api("/api/job?id=" + S.job.id);
    S.job = j; renderJob(j); updateRail();
    if (!["done", "error", "cancelled"].includes(j.phase)) S.jobPoll = setTimeout(pollJob, 600);
    else $("#back4").classList.remove("hidden");
  } catch (e) { S.jobPoll = setTimeout(pollJob, 1500); }
}
function renderPassword(j) {
  if (S.pwShown) return;          // don't redraw over what the user is typing
  S.pwShown = true;
  $("#flashTitle").textContent = "Administrator password needed";
  $("#flashSub").textContent = "Writing to a USB drive needs administrator rights.";
  $("#flashBody").innerHTML = `
    <div class="callout" style="margin-bottom:16px"><svg viewBox="0 0 24 24"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>
      <div>Your system has no password dialog for apps, so DistroDrop asks here. Enter <b>your login password</b> (used with <code>sudo</code>). It's passed straight to sudo and never stored.</div></div>
    <form id="pwForm" style="display:flex;gap:10px;max-width:440px">
      <input id="pwInput" type="password" autocomplete="current-password" placeholder="Password" style="flex:1" autofocus>
      <button class="btn primary" type="submit">Continue</button>
    </form>
    <div class="actions" style="margin-top:14px"><button class="btn" id="btnPwCancel">Cancel</button></div>`;
  setTimeout(() => $("#pwInput")?.focus(), 50);
  $("#pwForm").onsubmit = async (e) => {
    e.preventDefault();
    const pw = $("#pwInput").value; $("#pwInput").value = "";
    try { await api("/api/password", { id: j.id, password: pw }); } catch (err) { toast(err.message); }
  };
  $("#btnPwCancel").onclick = () => api("/api/cancel", { id: j.id });
}

const PH = { download: "Download", verify: "Verify", confirm: "Confirm", extract: "Unpack", write: "Write" };

/* ---------------------------------------------------------------- verification display */
const VSTAT = {
  signed: ["ok", "Signed", (r) => `Signed by ${esc(r.signer)}${r.signer_fingerprint ? ` <span class="mono muted">key …${esc(r.signer_fingerprint.slice(-16))}</span>` : ""}: the publisher's OpenPGP signature checks out.`],
  verified: ["ok", "Verified", () => "Matches the SHA-256 checksum the publisher lists for this file."],
  recorded: ["ok", "Verified", (r) => `Matches the checksum DistroDrop's weekly check recorded${r.seen_date ? ` on ${esc(r.seen_date)}` : ""}. The publisher doesn't list one today.`],
  cached: ["ok", "Verified earlier", () => "This image was checked when it was downloaded."],
  changed: ["warn", "Checksum changed", (r) => `The publisher's checksum differs from the one recorded${r.seen_date ? ` on ${esc(r.seen_date)}` : ""}. Projects rarely change a released file.`],
  unverified: ["warn", "Not verified", () => "The project doesn't publish a checksum or signature, so this file can't be confirmed genuine."],
  local: ["muted", "Your own file", () => "Not downloaded by DistroDrop, so there's nothing to verify it against."],
};
function verifyCard(r, compact) {
  const [cls, label, text] = VSTAT[r.status] || VSTAT.unverified;
  const page = r.download_page;
  const hostOf = (u) => { try { return new URL(u).host.replace(/^www\./, ""); } catch (e) { return "the project's site"; } };
  return `<div class="vcard ${cls}">
    <div class="vhead"><span class="vbadge ${cls}">${cls === "ok" ? "✓" : cls === "warn" ? "!" : "•"} ${label}</span><span class="vtext">${text(r)}</span></div>
    ${r.sha256 ? `<div class="vhash"><span class="k">SHA-256</span><code class="mono" id="${compact ? "" : "shaFull"}">${esc(r.sha256)}</code>
      <button class="ghost sm" data-copy="${esc(r.sha256)}">Copy</button>
      ${page ? `<button class="ghost sm" data-open="${esc(page)}">Compare on ${esc(hostOf(page))} ↗</button>` : ""}</div>` : ""}
    ${r.publisher_sha256 && r.publisher_sha256 !== r.sha256 ? `<div class="vhash"><span class="k">Publisher</span><code class="mono">${esc(r.publisher_sha256)}</code></div>` : ""}
    ${r.seen_sha256 && r.seen_sha256 !== r.sha256 ? `<div class="vhash"><span class="k">Recorded ${esc(r.seen_date || "")}</span><code class="mono">${esc(r.seen_sha256)}</code></div>` : ""}
  </div>`;
}
function wireVerify(root) {
  root.querySelectorAll("[data-copy]").forEach((b) => b.onclick = async () => {
    try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = "Copied"; }
    catch (e) { const sel = window.getSelection(), rg = document.createRange(); const code = b.previousElementSibling; rg.selectNodeContents(code); sel.removeAllRanges(); sel.addRange(rg); document.execCommand("copy"); b.textContent = "Copied"; }
    setTimeout(() => (b.textContent = "Copy"), 1500);
  });
  root.querySelectorAll("[data-open]").forEach((b) => b.onclick = () => openExternal(b.dataset.open));
}
function renderCancelled(j) {
  const key = "cancelled:" + j.id;
  if (S.renderedKey === key) return;          // static screen: don't rebuild under the user's cursor
  S.renderedKey = key;
  updateRail();
  const dl = S.jobKind === "download" || (j.phases || []).includes("download");
  $("#flashTitle").textContent = dl ? "Download cancelled" : "Cancelled";
  $("#flashSub").textContent = dl ? "Nothing was written to any drive." : "";
  $("#flashBody").innerHTML = `
    <div class="callout info" style="margin-bottom:18px"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16v.01"/></svg>
      <div>${dl ? `What's been downloaded so far is kept, so <b>Resume</b> carries on from there. <b>Start over</b> deletes it and tries a different server first, which helps if the download was stuck.` : "The job was stopped."}</div></div>
    <div style="display:flex;gap:10px;flex-wrap:wrap">
      ${dl ? `<button class="btn" data-restart="0">Resume download</button><button class="ghost" data-restart="1">Start over</button>` : `<button class="btn" data-restart="0">Try again</button>`}
      <button class="ghost" id="btnCancelBack">Back</button>
    </div>
    <details class="log" id="jobLog" ${S.logOpen ? "open" : ""}><summary>Details</summary><pre>${esc((j.log || []).join("\n"))}</pre></details>`;
}

async function restartJob(fresh) {
  if (!S.job) return;
  try {
    const r = await api("/api/restart", { id: S.job.id, fresh });
    S.job = { id: r.id, phase: "queued" }; S.renderedKey = null; S.cancelling = false;
    pollJob();
  } catch (e) { toast(e.message, true); }
}

async function cancelJob() {
  if (!S.job || S.cancelling) return;
  S.cancelling = true;
  const b = $("#btnCancel"); if (b) { b.disabled = true; b.textContent = "Cancelling…"; }
  try {
    const r = await api("/api/cancel", { id: S.job.id });
    if (!r.ok && S.job && !["done", "error", "cancelled"].includes(S.job.phase)) toast("This step can't be cancelled.", true);
  } catch (e) { toast(e.message, true); }
  S.cancelling = false;
}

function renderJob(j) {
  if (j.phase !== "cancelled") S.renderedKey = null;
  if (j.phase === "cancelled") return renderCancelled(j);
  if (j.phase === "done") return renderDone(j);
  if (!j.need_password) S.pwShown = false;
  if (j.phase === "confirm" && j.ask) return renderConfirm(j);
  if (j.need_password) return renderPassword(j);
  const order = j.phases, curIdx = order.indexOf(["unmount", "sync", "readback", "eject"].includes(j.phase) ? "write" : j.phase);
  const pct = j.total ? Math.min(100, (j.done / j.total) * 100) : 0;
  const indet = !j.total || ["unmount", "queued"].includes(j.phase) || (j.phase === "sync");
  const C = 2 * Math.PI * 98;
  $("#flashTitle").textContent = j.phase === "error" ? "Something went wrong" : S.jobKind === "flash" ? "Flashing…" : "Downloading…";
  $("#flashSub").textContent = j.phase === "error" ? "" : "Keep the drive plugged in and this window open.";
  $("#flashBody").innerHTML = `
    ${j.phase === "error" ? `<div class="callout bad" style="margin-bottom:18px"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M15 9l-6 6M9 9l6 6"/></svg><div><b>${esc(j.error)}</b><br><span style="font-size:12.5px">If this looks like a bug, please <a data-report>report it</a> and paste the Details log below.</span></div></div>` : ""}
    <div class="progress-wrap">
      <div class="ring ${indet && j.phase !== "error" ? "indet" : ""}">
        <svg viewBox="0 0 220 220"><defs><linearGradient id="rg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#53e3c4"/><stop offset="1" stop-color="#8b8cff"/></linearGradient></defs>
          <circle class="trk" cx="110" cy="110" r="98"/><circle class="val" cx="110" cy="110" r="98" stroke-dasharray="${C}" stroke-dashoffset="${indet && j.phase !== "error" ? C * 0.75 : C * (1 - pct / 100)}"/></svg>
        <div class="lbl"><div class="pct">${indet ? "…" : pct.toFixed(0) + "%"}</div><div class="ph">${esc(j.phase)}</div></div>
      </div>
      <div>
        <div class="phases">${order.map((p, i) => `<span class="phase ${i < curIdx || (j.phase === "error" && false) ? "ok" : i === curIdx && j.phase !== "error" ? "now" : ""}"><span class="b"></span>${PH[p]}</span>`).join("")}</div>
        <div class="msg">${esc(j.message || "Starting…")}</div>
        <div class="stats">
          <div class="stat"><div class="k">Progress</div><div class="v">${human(j.done)} <span class="muted" style="font-weight:400">/ ${human(j.total)}</span></div></div>
          <div class="stat"><div class="k">Speed</div><div class="v">${j.speed ? human(j.speed) + "/s" : "—"}</div></div>
          <div class="stat"><div class="k">Time left</div><div class="v">${dur(j.eta)}</div></div>
        </div>
        <div style="display:flex;gap:10px">${j.cancellable && j.phase !== "error" ? `<button class="ghost" id="btnCancel" ${S.cancelling ? "disabled" : ""}>${S.cancelling ? "Cancelling…" : "Cancel"}</button>` : ""}
          ${j.phase === "error" ? `<button class="btn" id="btnRetry">Try again</button>${(j.phases || []).includes("download") ? `<button class="ghost" data-restart="1">Start over</button>` : ""}` : ""}
          ${!j.cancellable && j.phase !== "error" ? `<span class="muted" style="font-size:12.5px">Writing can't be interrupted safely – do not unplug the drive.</span>` : ""}</div>
        <details class="log" id="jobLog" ${S.logOpen ? "open" : ""}><summary>Details</summary><pre>${esc((j.log || []).join("\n"))}</pre></details>
      </div>
    </div>`;
  // The screen is redrawn on every progress update: keep the Details panel open and where the user left it.
  const det = $("#jobLog"), pre = det.querySelector("pre");
  if (S.logOpen) pre.scrollTop = S.logFollow === false ? (S.logScroll || 0) : pre.scrollHeight;
  det.addEventListener("toggle", () => { S.logOpen = det.open; if (det.open) { S.logFollow = true; pre.scrollTop = pre.scrollHeight; } });
  pre.addEventListener("scroll", () => {
    S.logScroll = pre.scrollTop;
    S.logFollow = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 8;   // at the bottom: keep following
  });
}
function renderConfirm(j) {
  const a = j.ask;
  $("#flashTitle").textContent = a.title;
  $("#flashSub").textContent = "Nothing has been written to the drive yet.";
  const r = { ...j.result, status: a.kind, download_page: a.download_page || j.result.download_page };
  $("#flashBody").innerHTML = `<div class="confirm-wrap">
    <div class="callout warn"><svg viewBox="0 0 24 24"><path d="M12 3l9 16H3z"/><path d="M12 10v4M12 17v.01"/></svg><div>${esc(a.why)}</div></div>
    ${verifyCard(r)}
    <div style="display:flex;gap:10px;margin-top:18px;align-items:center">
      <button class="btn" id="btnNoWrite">Don't write it</button>
      <button class="ghost" id="btnWriteAnyway">Write anyway</button>
      <span class="muted" style="font-size:12.5px">The download stays in DistroDrop's cache either way.</span>
    </div></div>`;
  wireVerify($("#flashBody"));
  const reply = async (ok) => { $("#btnNoWrite").disabled = $("#btnWriteAnyway").disabled = true; try { await api("/api/confirm", { id: j.id, ok }); } catch (e) { toast(e.message, true); } };
  $("#btnNoWrite").onclick = () => reply(false);
  $("#btnWriteAnyway").onclick = () => reply(true);
}
function renderDone(j) {
  const h = S.sys.hardware, flashed = S.jobKind === "flash";
  $("#flashTitle").textContent = flashed ? "Your USB is ready" : "Download complete";
  $("#flashSub").textContent = "";
  const tips = [];
  if (flashed) {
    tips.push(["Boot from USB", h.os === "macos" && !h.apple_silicon ? "Restart and hold the Option (⌥) key, then pick the orange “EFI Boot” drive." : "Restart and tap the boot-menu key (usually F12, F11, F8 or Esc) and choose the USB drive."]);
    if (h.secure_boot === "On") tips.push(["Secure Boot is on", "Ubuntu, Fedora, Debian, Mint and openSUSE boot fine. Others (Arch, Manjaro, many niche distros) may need Secure Boot disabled in firmware settings."]);
    if (h.apple_silicon) tips.push(["Apple Silicon Mac", "Standard ISOs can't boot on M-series Macs. Use this USB on a PC, or look at Asahi Linux for this Mac."]);
    if (h.firmware.startsWith("BIOS")) tips.push(["Legacy BIOS", "This PC boots in legacy mode; most modern ISOs are hybrid and still work."]);
    tips.push(["Windows says “format disk?”", "Click Cancel. Windows can't read Linux partitions — the drive is fine."]);
  }
  $("#flashBody").innerHTML = `<div class="done-hero">
    <div class="ck"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7"/></svg></div>
    <h2 style="margin:10px 0 0;font-size:24px">${flashed ? `${esc(imgName())} was written to ${esc(j.result.drive || S.drive.name)}` : esc(imgName())}</h2>
    <div class="muted">${human(j.result.size)}${flashed ? "" : ` · saved to <span class="mono">${esc(j.result.path)}</span>`}</div>
    ${j.result.sha256 ? `<div style="margin-top:14px;text-align:left">${verifyCard({ ...j.result, download_page: j.result.download_page || (S.cand && S.cand.download_page) })}</div>` : ""}
    ${flashed ? `<div class="muted" style="margin-top:4px">It's safe to remove the drive.</div>` : ""}
    ${flashed && S.sys.donate_url ? `<div class="donate-note"><svg viewBox="0 0 24 24"><path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/></svg><span>If you find this tool useful and would like to donate, <a data-donate>click here</a>.</span></div>` : ""}
    <div class="tips">${tips.map(([t, d]) => `<div class="tip"><b>${esc(t)}</b>${esc(d)}</div>`).join("")}</div>
    <div style="display:flex;gap:10px;margin-top:24px">${flashed ? "" : `<button class="btn" id="btnFlashNow">Flash to USB →</button>`}<button class="ghost" id="btnAgain">Flash another</button></div>
  </div>`;
  wireVerify($("#flashBody"));
}

/* ---------------------------------------------------------------- events */
// Buttons on the live progress screen are rebuilt on every update; react on press, not on click
document.addEventListener("pointerdown", (e) => {
  if (e.button !== 0) return;
  const t = e.target;
  if (t.closest("#btnCancel")) { e.preventDefault(); cancelJob(); }
});

document.addEventListener("click", (e) => {
  const t = e.target;
  const card = t.closest(".card"); if (card) return openDrawer(card.dataset.slug);
  const chip = t.closest(".chip[data-base]"); if (chip) { S.base = chip.dataset.base; buildFilters(); renderGrid(); return; }
  const step = t.closest(".steps li"); if (step) return go(+step.dataset.step);
  const back = t.closest("[data-go]"); if (back) return go(+back.dataset.go);
  const arch = t.closest("[data-arch]"); if (arch) { S.arch = arch.dataset.arch; S.cand = null; return renderImages(); }
  const img = t.closest(".img"); if (img) { S.cand = S.res.candidates[+img.dataset.i]; S.local = null; $$(".img").forEach((x) => x.classList.toggle("sel", x === img)); return updateImgFoot(); }
  const drv = t.closest(".drive"); if (drv && !drv.classList.contains("small")) { S.drive = S.drives.find((d) => d.id === drv.dataset.id); return renderDrives(); }
  if (t.closest("[data-close]") || t === $("#modalBack")) return closeModal();
  if (t.closest("#drawerClose")) return closeDrawer();
  if (t.closest("#hwChip")) return hwPopover();
  if (t.closest("#btnLocal")) return localModal("url");
  if (t.closest("#btnStorage")) return storageModal();
  if (t.closest("[data-report]")) return openExternal((S.sys && S.sys.report_url) || "https://github.com/xjps99/distrodrop-flash-tool/issues/new");
  if (t.closest("#btnDonate, [data-donate]")) return S.sys.donate_url && openExternal(S.sys.donate_url);
  if (t.closest("#btnToDrive")) return go(3);
  if (t.closest("#btnToFlash")) return go(4);
  if (t.closest("#btnFlash")) return confirmFlash();
  if (t.closest("#btnDlOnly")) return startJob(false);
  if (t.closest("#btnCancel")) return;          // handled on pointerdown
  const rs = t.closest("[data-restart]"); if (rs) return restartJob(rs.dataset.restart === "1");
  if (t.closest("#btnCancelBack")) { S.job = null; S.renderedKey = null; return go(S.local ? 3 : 2); }
  if (t.closest("#btnRetry")) { S.job = null; return go(4); }
  if (t.closest("#btnFlashNow")) { S.local = { path: S.job.result.path, name: imgName(), size: S.job.result.size }; S.job = null; return go(S.drive ? 4 : 3); }
  if (t.closest("#btnAgain")) { S.job = null; S.cand = null; S.local = null; S.drive = null; S.res = null; S.distro = null; loadSystem(); renderGrid(); return go(1); }
  if (t.closest("#btnRefresh")) return loadDistros(true);
  if (t.closest("#btnQuit")) {
    if (S.job && !["done", "error", "cancelled"].includes(S.job.phase)) return toast("Wait for the current job to finish first.", true);
    return api("/api/quit", {}).finally(() => { document.body.innerHTML = '<div class="done-hero" style="height:100vh;justify-content:center"><h2>DistroDrop has stopped</h2><div class="muted">You can close this tab.</div></div>'; });
  }
  if (t.closest("#btnDrives")) return loadDrives();
});
$("#search").addEventListener("input", (e) => { S.search = e.target.value; if (S.step !== 1) go(1); renderGrid(); });
$("#sort").addEventListener("change", (e) => { S.sort = e.target.value; renderGrid(); });
["#fDesktop", "#fCategory", "#fActive", "#fRanked"].forEach((s) => $(s).addEventListener("change", renderGrid));
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) { e.preventDefault(); $("#search").focus(); }
  if (e.key === "Escape") { closeModal(); closeDrawer(); }
  if (e.key === "Enter" && document.activeElement.classList.contains("card")) openDrawer(document.activeElement.dataset.slug);
});

(async function init() {
  await loadSystem();
  await loadDistros();
  updateRail();
})();
