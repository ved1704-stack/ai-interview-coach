/* MANTHAN · AI Interview Coach — single-page app (no build step).
   Routes: #/welcome  #/dashboard  #/new  #/interview/:id  #/report/:id  #/history */
"use strict";

// ------------------------------------------------------------------ utilities
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const app = () => $("#app");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const fmtDate = (ts) => new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
const fmtShort = (ts) => new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
const SHORT_DIM = { technical_knowledge: "Knowledge", communication: "Clarity", job_relevance: "Relevance", structure: "Structure", depth: "Depth", delivery: "Delivery" };
const fmtDur = (s) => (s ? `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, "0")}s` : "—");
const LEVEL_NAMES = { beginner: "Beginner", medium: "Medium", real: "Real" };
const LEVEL_COLORS = { beginner: "#36d399", medium: "#4d8dff", real: "#f4c76b" };

function scoreColor(v100) {
  if (v100 == null) return "#7f8fb8";
  if (v100 >= 75) return "#36d399";
  if (v100 >= 55) return "#4d8dff";
  if (v100 >= 40) return "#ffb547";
  return "#ff6b81";
}
const dimColor = (v5) => scoreColor(v5 == null ? null : (v5 / 5) * 100);

function toast(msg, isErr = false, ms = 3800) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast show" + (isErr ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.className = "toast"), ms);
}

const QUOTES = [
  ["The expert in anything was once a beginner.", "Helen Hayes"],
  ["Confidence is not 'they will like me'. It is 'I'll be fine if they don't'.", "Christina Grimmie"],
  ["Success is where preparation and opportunity meet.", "Bobby Unser"],
  ["It always seems impossible until it's done.", "Nelson Mandela"],
  ["Every rep you do here is one less surprise in the real room.", "MANTHAN"],
  ["Don't wish it were easier. Wish you were better.", "Jim Rohn"],
  ["Nerves mean you care. Preparation means you're ready.", "MANTHAN"],
  ["Small progress is still progress.", "Unknown"],
  ["You don't have to be great to start, but you have to start to be great.", "Zig Ziglar"],
  ["Speak so they remember the example, not the adjective.", "MANTHAN"],
];
const randomQuote = () => QUOTES[Math.floor(Math.random() * QUOTES.length)];

// ------------------------------------------------------------------ API client
const API = {
  get token() { return localStorage.getItem("rh_token") || ""; },
  set token(v) { v ? localStorage.setItem("rh_token", v) : localStorage.removeItem("rh_token"); },
  async req(method, path, body, isForm = false) {
    const headers = {};
    if (this.token) headers["Authorization"] = "Bearer " + this.token;
    if (body && !isForm) headers["Content-Type"] = "application/json";
    const r = await fetch(path, { method, headers, body: body ? (isForm ? body : JSON.stringify(body)) : undefined });
    if (r.status === 401 && !path.startsWith("/api/auth")) { this.token = ""; location.hash = "#/welcome"; throw new Error("Please sign in."); }
    if (!r.ok) {
      let detail = {};
      try { detail = (await r.json()).detail || {}; } catch (_) {}
      const e = new Error(detail.message || `Request failed (${r.status})`);
      e.detail = detail; e.status = r.status;
      throw e;
    }
    const ct = r.headers.get("content-type") || "";
    return ct.includes("json") ? r.json() : r.text();
  },
  get(p) { return this.req("GET", p); },
  post(p, b) { return this.req("POST", p, b); },
  form(p, fd) { return this.req("POST", p, fd, true); },
  del(p) { return this.req("DELETE", p); },
};

const store = { user: null, levels: null, setup: null, room: null };

function freshSetup() {
  return { level: localStorage.getItem("rh_level") || "medium", resume: null, resumeToken: "", resumeFilename: "",
    jd: null, jdFilename: "", role: "", mode: "voice", quick: false, targeted: false, review: false, manual: false };
}

// ------------------------------------------------------------------ router
const routes = { welcome: renderWelcome, dashboard: renderDashboard, new: renderSetup, interview: renderInterview,
  report: renderReport, history: renderHistory };

async function router() {
  if (store.room && !location.hash.startsWith("#/interview")) store.room.destroy();
  const [, name = "", arg = ""] = location.hash.split("/");
  if (!API.token && name !== "welcome") { location.hash = "#/welcome"; return; }
  if (API.token && !store.user) {
    try { store.user = await API.get("/api/auth/me"); } catch (_) { API.token = ""; location.hash = "#/welcome"; return; }
  }
  if (API.token && (name === "welcome" || !name)) { location.hash = "#/dashboard"; return; }
  renderNav(name);
  window.scrollTo(0, 0);
  const fn = routes[name] || renderDashboard;
  try { await fn(arg); } catch (e) { console.error(e); toast(e.message || "Something went wrong", true); }
}
window.addEventListener("hashchange", router);
window.addEventListener("DOMContentLoaded", () => {
  if (window.Chart) setChartDefaults();
  router();
});

function renderNav(route) {
  const nav = $("#nav");
  nav.classList.toggle("hidden", route === "welcome");
  $$("#navLinks a").forEach((a) => a.classList.toggle("active", a.dataset.route === route));
  const u = store.user;
  $("#navUser").innerHTML = u ? `
    <span>${esc(u.display_name)}${u.is_guest ? ' <span class="tag-demo">GUEST</span>' : ""}</span>
    <span class="avatar">${esc((u.display_name || "?").slice(0, 1).toUpperCase())}</span>
    <button class="btn ghost sm" id="logoutBtn">Sign out</button>` : "";
  const lb = $("#logoutBtn");
  if (lb) lb.onclick = async () => {
    if (u.is_guest && !confirm("Guest data is deleted when you sign out. Continue?")) return;
    try { await API.post("/api/auth/logout"); } catch (_) {}
    API.token = ""; store.user = null; location.hash = "#/welcome";
  };
}

// ================================================================== WELCOME / AUTH
function renderWelcome() {
  const q = randomQuote();
  app().innerHTML = `
  <section class="landing fade-in">
    <div>
      <div class="eyebrow">MANTHAN · AI interview coach · voice first</div>
      <h1 style="margin-top:14px">Rehearse the interview<br/>before it's <em>real</em>.</h1>
      <p class="sub">Upload your resume and the job description. A voice interviewer asks questions grounded in both,
      follows up like a real panel, and hands you an evidence-backed scorecard with exactly what to fix.</p>
      <div class="feature-row">
        <div><i></i>Three distinct difficulty levels</div>
        <div><i></i>Resume + JD retrieval (RAG)</div>
        <div><i></i>Scores with quoted evidence</div>
        <div><i></i>Progress dashboard</div>
      </div>
      <div class="quote-card"><p id="quoteText">“${esc(q[0])}”</p><span id="quoteBy">— ${esc(q[1])}</span></div>
    </div>
    <div class="card" style="padding:28px">
      <div class="tabs" id="authTabs"><button class="on" data-t="login">Sign in</button><button data-t="register">Create account</button></div>
      <form id="authForm" autocomplete="on">
        <div id="dnWrap" class="hidden"><label class="field">Your name</label><input type="text" id="dn" placeholder="How should we greet you?" /></div>
        <label class="field">Username</label><input type="text" id="un" autocomplete="username" required placeholder="e.g. priya_s" />
        <label class="field">Passcode</label><input type="password" id="pw" autocomplete="current-password" required placeholder="At least 4 characters" />
        <button class="btn lg" style="width:100%;margin-top:20px" id="authBtn">Sign in</button>
      </form>
      <div class="divider"></div>
      <button class="btn ghost" style="width:100%" id="guestBtn">Continue as guest</button>
      <p class="note" style="margin-top:12px;text-align:center">Guest sessions are deleted on sign-out. Passcodes are stored only as bcrypt hashes.</p>
    </div>
  </section>`;
  let mode = "login";
  $$("#authTabs button").forEach((b) => (b.onclick = () => {
    mode = b.dataset.t;
    $$("#authTabs button").forEach((x) => x.classList.toggle("on", x === b));
    $("#dnWrap").classList.toggle("hidden", mode !== "register");
    $("#authBtn").textContent = mode === "login" ? "Sign in" : "Create account";
  }));
  $("#authForm").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const body = { username: $("#un").value, passcode: $("#pw").value, display_name: $("#dn").value };
      const r = await API.post(mode === "login" ? "/api/auth/login" : "/api/auth/register", body);
      API.token = r.token; store.user = null; location.hash = "#/dashboard";
    } catch (err) { toast(err.message, true); }
  };
  $("#guestBtn").onclick = async () => {
    const r = await API.post("/api/auth/guest");
    API.token = r.token; store.user = null; location.hash = "#/new";
  };
  let i = 0;
  const rot = setInterval(() => {
    const el = $("#quoteText"); if (!el) return clearInterval(rot);
    const [t, a] = QUOTES[(i = (i + 1) % QUOTES.length)];
    el.style.opacity = 0;
    setTimeout(() => { el.textContent = `“${t}”`; $("#quoteBy").textContent = `— ${a}`; el.style.opacity = 1; }, 600);
  }, 7000);
}

// ================================================================== SETUP
const ROLES = ["Data Scientist", "Data Analyst", "Machine Learning Engineer", "Software Engineer (Backend)",
  "Frontend Developer", "Full-stack Developer"];

async function renderSetup() {
  if (!store.levels) store.levels = await API.get("/api/levels");
  const S = (store.setup = store.setup || freshSetup());
  app().innerHTML = LOADER;
  const recs = await Promise.race([API.get("/api/dashboard/recommendations").catch(() => null), sleep(1500).then(() => null)]);
  const L = store.levels;
  const lvCard = (k) => {
    const c = L[k];
    const feats = [
      [`${c.questions} questions · ${c.rounds.filter((r, i, a) => a.indexOf(r) === i).length} rounds`, true],
      [c.hints ? "Hints when you're stuck" : "No hints", c.hints],
      [`Up to ${c.max_followups} follow-up${c.max_followups > 1 ? "s" : ""} per answer`, true],
      [c.challenge_claims ? "Challenges your resume claims & numbers" : "Doesn't challenge resume claims", c.challenge_claims],
      [c.probe_gaps ? "Probes JD skills missing from your resume" : "Stays on what you know", c.probe_gaps],
      [c.answer_seconds ? `${c.answer_seconds / 60}-min answer timer${c.timer_enforced ? " (enforced)" : " (soft)"}` : "No time pressure", !!c.answer_seconds],
    ];
    return `<div class="level-card ${S.level === k ? "sel" : ""}" data-lv="${k}" style="--lvc:${LEVEL_COLORS[k]}" tabindex="0" role="button" aria-pressed="${S.level === k}">
      <span class="badge lv-${k}">${esc(c.label)}</span>
      <h3>${esc(c.tagline)}</h3>
      <div class="persona">Interviewer: <b style="color:var(--text)">${esc(c.persona.name)}</b>, ${esc(c.persona.title)}</div>
      <ul>${feats.map(([t, on]) => `<li class="${on ? "" : "off"}">${esc(t)}</li>`).join("")}</ul>
      <p class="note" style="margin:14px 0 0">${esc(c.difficulty)}</p>
    </div>`;
  };
  const recLine = recs && recs.level && recs.level.level ? `<span class="chip">Recommended: ${esc(LEVEL_NAMES[recs.level.level])}</span> <span class="note">${esc(recs.level.reason)}</span>` : "";
  app().innerHTML = `
  <div class="page-head fade-in">
    <div><div class="eyebrow">New interview</div><h1>Set up your <em>interview</em></h1>
    <p class="sub">Pick how hard it should feel, then give the interviewer your resume and the job you're targeting.</p></div>
  </div>
  <div class="steps fade-in">
    <section class="card">
      <div class="step-title"><span class="step-num done">1</span><h3>Choose the difficulty</h3><div style="margin-left:auto">${recLine}</div></div>
      <div class="level-cards" id="levelCards">${["beginner", "medium", "real"].map(lvCard).join("")}</div>
    </section>
    <div class="grid g2">
      <section class="card">
        <div class="step-title"><span class="step-num ${S.resume ? "done" : ""}" id="sn2">2</span><h3>Your resume</h3></div>
        <div class="dropzone" id="resumeDrop"><div class="icon">${ICONS.doc}</div><b>Drop your resume PDF</b><span>or click to browse · max 5 MB</span>
          <input type="file" id="resumeFile" accept=".pdf,.docx" hidden /></div>
        <div id="resumeOut"></div>
        <button class="linkish" id="manualBtn" style="margin-top:12px;font-size:13px">No PDF? Enter details manually</button>
      </section>
      <section class="card">
        <div class="step-title"><span class="step-num ${S.jd || S.role ? "done" : ""}" id="sn3">3</span><h3>The job description</h3></div>
        <div class="dropzone" id="jdDrop"><div class="icon">${ICONS.brief}</div><b>Drop the JD (PDF, DOCX or TXT)</b><span>questions will target this exact role</span>
          <input type="file" id="jdFile" accept=".pdf,.docx,.txt" hidden /></div>
        <div id="jdOut"></div>
        <details style="margin-top:12px"><summary class="linkish" style="font-size:13px">Paste JD text or pick a role instead</summary>
          <textarea id="jdText" placeholder="Paste the job description here…" style="margin-top:10px"></textarea>
          <button class="btn ghost sm" id="jdTextBtn" style="margin-top:8px">Use pasted text</button>
          <label class="field">…or practice for a general role</label>
          <select id="roleSel"><option value="">Choose a role</option>${ROLES.map((r) => `<option ${S.role === r ? "selected" : ""}>${r}</option>`).join("")}</select>
        </details>
      </section>
    </div>
    <section class="card">
      <div class="step-title"><span class="step-num">4</span><h3>Interview options</h3></div>
      <div class="grid g4">
        <label class="switch"><input type="checkbox" id="optVoice" ${S.mode === "voice" ? "checked" : ""}/><span class="track"></span><span class="lbl"><b>Voice mode</b><span>Speak your answers, hands-free</span></span></label>
        <label class="switch"><input type="checkbox" id="optReview" ${S.review ? "checked" : ""}/><span class="track"></span><span class="lbl"><b>Review transcript</b><span>Edit what we heard before sending</span></span></label>
        <label class="switch"><input type="checkbox" id="optQuick" ${S.quick ? "checked" : ""}/><span class="track"></span><span class="lbl"><b>Quick round</b><span>3 questions, about 6 minutes</span></span></label>
        <label class="switch ${recs && recs.focus_topics && recs.focus_topics.length ? "" : "hidden"}"><input type="checkbox" id="optTargeted" ${S.targeted ? "checked" : ""}/><span class="track"></span><span class="lbl"><b>Targeted practice</b><span>Over-sample your weak topics</span></span></label>
      </div>
      <div class="divider"></div>
      <div style="display:flex;align-items:center;gap:16px;flex-wrap:wrap">
        <button class="btn lg gold" id="startBtn">Start interview ${ICONS.arrow}</button>
        <span class="note" id="startHint"></span>
      </div>
    </section>
  </div>`;

  $$("#levelCards .level-card").forEach((el) => (el.onclick = el.onkeydown = (e) => {
    if (e.type === "keydown" && e.key !== "Enter" && e.key !== " ") return;
    S.level = el.dataset.lv; localStorage.setItem("rh_level", S.level);
    $$("#levelCards .level-card").forEach((x) => { x.classList.toggle("sel", x === el); x.setAttribute("aria-pressed", x === el); });
    updateStart();
  }));
  wireDrop("#resumeDrop", "#resumeFile", uploadResume);
  wireDrop("#jdDrop", "#jdFile", uploadJD);
  $("#manualBtn").onclick = () => showManualResume();
  $("#jdTextBtn").onclick = async () => {
    const text = $("#jdText").value.trim();
    if (!text) return toast("Paste the job description first.", true);
    await parseJD(() => API.post("/api/jd/parse", { text }), "Pasted JD");
  };
  $("#roleSel").onchange = (e) => { S.role = e.target.value; if (S.role) { S.jd = null; S.jdFilename = ""; } renderJDOut(); updateStart(); };
  $("#optVoice").onchange = (e) => (S.mode = e.target.checked ? "voice" : "text");
  $("#optReview").onchange = (e) => (S.review = e.target.checked);
  $("#optQuick").onchange = (e) => (S.quick = e.target.checked);
  const ot = $("#optTargeted"); if (ot) ot.onchange = (e) => (S.targeted = e.target.checked);
  $("#startBtn").onclick = startInterview;
  renderResumeOut(); renderJDOut(); updateStart();

  function updateStart() {
    const ok = !!S.resume && (!!S.jd || !!S.role);
    $("#startBtn").disabled = !ok;
    $("#startHint").textContent = ok ? `${LEVEL_NAMES[S.level]} · ${S.quick ? "3" : L[S.level].questions} questions · ${S.mode === "voice" ? "voice" : "text"} mode`
      : !S.resume ? "Add your resume to continue." : "Add a job description or pick a role.";
    $("#sn2").classList.toggle("done", !!S.resume);
    $("#sn3").classList.toggle("done", !!(S.jd || S.role));
  }
  async function uploadResume(file) {
    $("#resumeOut").innerHTML = `<div class="parsed"><span class="spinner"></span> Reading <b>${esc(file.name)}</b> and extracting skills, projects and claims…</div>`;
    const fd = new FormData(); fd.append("file", file);
    try {
      const r = await API.form("/api/resume/parse", fd);
      Object.assign(S, { resume: r.data, resumeToken: r.resume_token, resumeFilename: r.filename, manual: false });
      if (r.injection && r.injection.flagged) toast("Heads-up: your resume contained instruction-like text. It was neutralized and treated as plain data.");
    } catch (e) {
      $("#resumeOut").innerHTML = `<div class="parsed err">${esc(e.message)}</div>`;
      if (e.detail && e.detail.fallback === "manual_entry") showManualResume();
      return;
    }
    renderResumeOut(); updateStart();
  }
  async function uploadJD(file) {
    const fd = new FormData(); fd.append("file", file);
    await parseJD(() => API.form("/api/jd/parse-file", fd), file.name);
  }
  async function parseJD(call, name) {
    $("#jdOut").innerHTML = `<div class="parsed"><span class="spinner"></span> Reading the job description…</div>`;
    try {
      const r = await call();
      Object.assign(S, { jd: r.data, jdFilename: r.filename || name, role: "" });
      if (r.injection && r.injection.flagged) toast("The JD contained instruction-like text; it was neutralized.");
    } catch (e) {
      $("#jdOut").innerHTML = `<div class="parsed err">${esc(e.message)}</div>`;
      return;
    }
    renderJDOut(); updateStart();
  }
  function renderResumeOut() {
    const r = S.resume; if (!r) return;
    $("#resumeOut").innerHTML = `<div class="parsed fade-in">
      <div class="row"><b>File</b><span>${esc(S.resumeFilename || "manual entry")}</span></div>
      <div class="row"><b>Profile</b><span>${esc(r.inferred_role || "—")}</span></div>
      <div class="row"><b>Skills</b><span>${(r.skills || []).slice(0, 14).map((s) => `<span class="chip">${esc(s)}</span>`).join("") || "—"}</span></div>
      <div class="row"><b>Projects</b><span>${(r.projects || []).map((p) => `<span class="chip good">${esc(p.title)}</span>`).join("") || "—"}</span></div>
      <div class="row"><b>Experience</b><span>${(r.experience || []).map((x) => esc(`${x.role} · ${x.company}`)).join("<br/>") || "—"}</span></div></div>`;
  }
  function renderJDOut() {
    const j = S.jd;
    if (!j) { $("#jdOut").innerHTML = S.role ? `<div class="parsed"><div class="row"><b>Role</b><span>${esc(S.role)} (general, no JD)</span></div></div>` : ""; return; }
    $("#jdOut").innerHTML = `<div class="parsed fade-in">
      <div class="row"><b>File</b><span>${esc(S.jdFilename)}</span></div>
      <div class="row"><b>Role</b><span>${esc(j.job_title || "—")}${j.company ? " · " + esc(j.company) : ""} <span class="chip">${esc(j.seniority)}</span></span></div>
      <div class="row"><b>Must-have</b><span>${(j.required_skills || []).map((s) => `<span class="chip warn">${esc(s)}</span>`).join("") || "—"}</span></div>
      <div class="row"><b>Nice-to-have</b><span>${(j.preferred_skills || []).map((s) => `<span class="chip">${esc(s)}</span>`).join("") || "—"}</span></div></div>`;
  }
  function showManualResume() {
    $("#resumeOut").innerHTML = `<div class="parsed fade-in"><b>Enter your details</b>
      <label class="field">Target / current role</label><input type="text" id="mRole" placeholder="e.g. Data Analyst" />
      <label class="field">Skills (comma separated)</label><input type="text" id="mSkills" placeholder="Python, SQL, Tableau" />
      <label class="field">Main project title</label><input type="text" id="mPT" placeholder="Sales forecasting dashboard" />
      <label class="field">What it did, tools used, any result</label><textarea id="mPD"></textarea>
      <button class="btn sm" id="mSave" style="margin-top:10px">Use these details</button></div>`;
    $("#mSave").onclick = () => {
      const skills = $("#mSkills").value.split(",").map((s) => s.trim()).filter(Boolean);
      S.resume = { name: "", skills, projects: $("#mPT").value ? [{ title: $("#mPT").value, tech: skills.slice(0, 4), description: $("#mPD").value, claimed_impact: "" }] : [],
        experience: [], education: [], inferred_role: $("#mRole").value };
      S.resumeFilename = "manual entry"; S.resumeToken = ""; S.manual = true;
      renderResumeOut(); updateStart();
    };
  }
}

function wireDrop(zoneSel, inputSel, onFile) {
  const z = $(zoneSel), inp = $(inputSel);
  z.onclick = () => inp.click();
  inp.onchange = () => inp.files[0] && onFile(inp.files[0]);
  z.ondragover = (e) => { e.preventDefault(); z.classList.add("over"); };
  z.ondragleave = () => z.classList.remove("over");
  z.ondrop = (e) => { e.preventDefault(); z.classList.remove("over"); e.dataTransfer.files[0] && onFile(e.dataTransfer.files[0]); };
}

async function startInterview() {
  const S = store.setup;
  let stream = null;
  if (S.mode === "voice") {
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }); }
    catch (_) { toast("Microphone unavailable or blocked, so we'll use text mode.", true, 5000); S.mode = "text"; }
  }
  const steps = ["Reading your resume", "Matching it against the job description", "Retrieving questions from the knowledge base", "Calibrating your interviewer", "Building your question plan"];
  app().innerHTML = `<div class="prep fade-in"><div class="prep-orb"></div><h2>Preparing your <em>${esc(LEVEL_NAMES[S.level])}</em> interview</h2>
    <p class="muted">Every question is grounded in your resume, the job description or a reviewed knowledge base.</p>
    <div class="prep-steps">${steps.map((s, i) => `<div data-i="${i}"><i></i>${s}</div>`).join("")}</div>
    <p class="welcome-quote" style="margin:34px auto 0">“${esc(randomQuote()[0])}”</p></div>`;
  let k = 0;
  const tick = setInterval(() => {
    $$(".prep-steps div").forEach((d, i) => { d.className = i < k ? "ok" : i === k ? "on" : ""; });
    k = Math.min(k + 1, steps.length - 1);
  }, 1500);
  try {
    const r = await API.post("/api/interview/start", {
      resume: S.resume, jd: S.jd, resume_token: S.resumeToken, resume_filename: S.resumeFilename, jd_filename: S.jdFilename,
      role: S.role, level: S.level, quick: S.quick, mode: S.mode, targeted: S.targeted });
    clearInterval(tick);
    $$(".prep-steps div").forEach((d) => (d.className = "ok"));
    sessionStorage.setItem("rh_review", S.review ? "1" : "0");
    store.pendingStart = { resp: r, stream };
    store.setup = null;
    location.hash = `#/interview/${r.session_id}`;
  } catch (e) {
    clearInterval(tick);
    if (stream) stream.getTracks().forEach((t) => t.stop());
    toast(e.message, true, 6000);
    location.hash = "#/new";
  }
}

// ================================================================== INTERVIEW ROOM
async function renderInterview(sid) {
  let init = store.pendingStart && store.pendingStart.resp.session_id === sid ? store.pendingStart : null;
  store.pendingStart = null;
  let st;
  if (!init) {                      // page refresh / crash recovery: resume from server state
    st = await API.get(`/api/interview/${sid}/state`);
    if (st.finished) { location.hash = `#/report/${sid}`; return; }
  }
  store.room = new Room(sid, init, st);
  await store.room.mount();
}

class Room {
  constructor(sid, init, st) {
    this.sid = sid;
    const r = init ? init.resp : null;
    this.stream = init ? init.stream : null;
    this.level = r ? r.level : st.level;
    this.mode = r ? (this.stream ? "voice" : "text") : st.mode;
    this.persona = r ? r.persona : st.persona;
    this.policy = r ? r.policy : st.policy;
    this.total = r ? r.total_questions : st.total_questions;
    this.qn = r ? r.question_number : st.question_number;
    this.round = r ? r.round : st.round;
    this.firstMessage = r ? r.message : "Welcome back. Let's pick up where we left off. " + st.current_question;
    this.prefetch = r ? r.next_prefetch : [];
    this.history = st ? st.transcript : [];
    this.review = sessionStorage.getItem("rh_review") === "1";
    this.turnNo = 0;
    this.alive = true;
    this.audio = new Audio();
    this.recognition = null;
  }

  async mount() {
    const p = this.policy;
    app().innerHTML = `
    <div class="room fade-in">
      <section class="stage" id="stage">
        <div class="stage-top">
          <span class="badge lv-${this.level}">${esc(LEVEL_NAMES[this.level])}</span>
          <div class="progress"><div class="bar"><i id="pbar"></i></div><small><span id="qlabel"></span><span id="roundLabel"></span></small></div>
          <span class="timer ${p.answer_seconds ? "" : "hidden"}" id="timer">--:--</span>
          <button class="btn ghost sm" id="modeBtn"></button>
          <button class="btn danger sm" id="endBtn">End</button>
        </div>
        <div class="interviewer" id="iv">
          <div class="orb-wrap"><span class="ring"></span><span class="ring"></span><span class="ring"></span>
            <div class="orb"><span class="initial">${esc(this.persona.name[0])}</span></div></div>
          <div class="persona-name">${esc(this.persona.name)}</div>
          <div class="persona-title">${esc(this.persona.title)}</div>
          <div class="caption" id="caption" aria-live="polite"></div>
          <div class="state-pill" id="pill"><i></i><span>Getting ready</span></div>
        </div>
        <div class="answer-zone" id="answerZone"></div>
      </section>
      <aside class="side">
        <div class="card"><div class="card-head"><h3>Interview rules</h3><span class="badge lv-${this.level}">${esc(p.tagline)}</span></div>
          <div class="policy-list">
            <div><span>Questions</span><b>${this.total}</b></div>
            <div><span>Follow-ups per answer</span><b>up to ${p.max_followups}</b></div>
            <div><span>Hints</span><b>${p.hints ? "Yes" : "No"}</b></div>
            <div><span>Answer timer</span><b>${p.answer_seconds ? `${p.answer_seconds / 60} min${p.timer_enforced ? ", enforced" : ", soft"}` : "None"}</b></div>
            <div><span>Resume claims challenged</span><b>${p.challenge_claims ? "Yes" : "No"}</b></div>
          </div></div>
        <div class="card" style="flex:1;display:flex;flex-direction:column;min-height:260px">
          <div class="card-head"><h3>Transcript</h3><span class="note">audio is never stored</span></div>
          <div class="transcript" id="transcript"></div></div>
      </aside>
    </div>`;
    for (const t of this.history || []) this.addMsg(t.speaker === "interviewer" ? "ai" : "me", t.text);
    $("#endBtn").onclick = () => this.endEarly();
    $("#modeBtn").onclick = () => this.toggleMode();
    this.updateTop();
    if (this.mode === "voice" && !this.stream) {
      try { this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
      catch (_) { this.mode = "text"; }
    }
    if (this.mode === "voice") this.setupAudioGraph();
    this.renderAnswerZone();
    await this.say(this.firstMessage);
    this.prewarm();
    this.afterSpeak();
  }

  destroy() {
    this.alive = false;
    this.stopTimer();
    try { this.audio.pause(); } catch (_) {}
    try { speechSynthesis.cancel(); } catch (_) {}
    try { this.recorder && this.recorder.state !== "inactive" && this.recorder.stop(); } catch (_) {}
    try { this.recognition && this.recognition.abort(); } catch (_) {}
    if (this.stream) this.stream.getTracks().forEach((t) => t.stop());
    try { this.ctx && this.ctx.close(); } catch (_) {}
    cancelAnimationFrame(this.raf);
    if (store.room === this) store.room = null;
  }

  // ---------------- UI helpers
  updateTop() {
    $("#pbar").style.width = `${((this.qn - 1) / this.total) * 100 + 100 / this.total / 2}%`;
    $("#qlabel").textContent = `Question ${this.qn} of ${this.total}`;
    $("#roundLabel").textContent = (this.round || "").replace(/_/g, " ");
    $("#modeBtn").innerHTML = this.mode === "voice" ? `${ICONS.kb} Switch to text` : `${ICONS.mic} Switch to voice`;
  }
  setState(kind, label) {
    const pill = $("#pill"); if (!pill) return;
    pill.className = "state-pill " + kind;
    pill.querySelector("span").textContent = label;
    const iv = $("#iv");
    iv.classList.toggle("speaking", kind === "speaking");
    iv.classList.toggle("thinking", kind === "thinking");
  }
  addMsg(who, text) {
    const t = $("#transcript"); if (!t) return;
    const d = document.createElement("div");
    d.className = "msg " + who;
    d.innerHTML = `<small>${who === "ai" ? esc(this.persona.name) : "You"}</small>${esc(text)}`;
    t.appendChild(d);
    t.scrollTop = t.scrollHeight;
  }
  renderAnswerZone() {
    const z = $("#answerZone");
    if (this.mode === "voice") {
      z.innerHTML = `<canvas class="wave" id="wave"></canvas><div class="live" id="live"></div>
        <div id="reviewWrap"></div>
        <div class="controls">
          <button class="mic-btn idle" id="micBtn" title="Start / stop answering">${ICONS.mic}</button>
          <button class="btn" id="doneBtn" disabled>I'm done answering</button>
          <span class="note" id="vadNote">Answer out loud. I'll notice when you've finished (about ${(this.policy.silence_ms / 1000).toFixed(1)}s of silence).</span>
        </div>`;
      $("#doneBtn").onclick = () => this.stopListening("button");
      $("#micBtn").onclick = () => (this.listening ? this.stopListening("button") : this.startListening());
    } else {
      z.innerHTML = `<div class="text-answer"><textarea id="textAns" placeholder="Type your answer… (Ctrl+Enter to send)"></textarea>
        <button class="btn" id="sendBtn">Send</button></div>`;
      $("#sendBtn").onclick = () => this.sendText();
      $("#textAns").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) this.sendText(); };
    }
  }
  toggleMode() {
    if (this.listening) this.stopListening("cancel");
    if (this.mode === "voice") { this.mode = "text"; }
    else {
      navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }).then((s) => {
        this.stream = s; this.mode = "voice"; this.setupAudioGraph(); this.renderAnswerZone(); this.updateTop();
        if (!this.busy) this.startListening();
      }).catch(() => toast("Microphone is blocked. Allow it in the browser to use voice.", true));
      return;
    }
    this.renderAnswerZone(); this.updateTop();
    if (!this.busy) this.afterSpeak();
  }

  // ---------------- speaking (sentence-level TTS, browser-voice fallback)
  async say(text) {
    if (!this.alive) return;
    this.addMsg("ai", text);
    const sentences = text.match(/[^.!?]+[.!?]+["')\]]*|[^.!?]+$/g)?.map((s) => s.trim()).filter(Boolean) || [text];
    const cap = $("#caption");
    cap.innerHTML = sentences.map((s, i) => `<span class="dim" data-s="${i}">${esc(s)} </span>`).join("");
    this.setState("speaking", `${this.persona.name} is speaking`);
    // request every sentence at once; play in order as soon as each is ready
    const jobs = sentences.map((s) => this.fetchTTS(s));
    this.firstAudioAt = null;
    for (let i = 0; i < sentences.length; i++) {
      if (!this.alive) return;
      const span = cap.querySelector(`[data-s="${i}"]`);
      if (span) span.classList.remove("dim");
      const url = await jobs[i];
      if (!this.firstAudioAt) this.firstAudioAt = performance.now();
      if (url) await this.playUrl(url); else await this.browserSpeak(sentences[i]);
    }
    this.setState("", "Your turn");
  }
  async fetchTTS(text) {
    if (this.ttsDown) return null;
    try {
      const r = await fetch("/api/tts", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, rate: this.policy.speech_rate || "+0%" }) });
      if (r.status === 204) { this.ttsDown = true; setTimeout(() => (this.ttsDown = false), 120000); return null; }
      if (!r.ok) return null;
      return URL.createObjectURL(await r.blob());
    } catch (_) { return null; }
  }
  playUrl(url) {
    return new Promise((res) => {
      this.audio.src = url;
      this.audio.onended = this.audio.onerror = () => { URL.revokeObjectURL(url); res(); };
      this.audio.play().catch(() => res());
    });
  }
  browserSpeak(text) {
    return new Promise((res) => {
      if (!("speechSynthesis" in window)) return res();
      const u = new SpeechSynthesisUtterance(text);
      const voices = speechSynthesis.getVoices();
      u.voice = voices.find((v) => /en-(US|GB|IN)/.test(v.lang) && /natural|neural|online|google/i.test(v.name)) || voices.find((v) => v.lang.startsWith("en")) || null;
      const rate = parseInt(this.policy.speech_rate || "0", 10) || 0;
      u.rate = 1 + rate / 100;
      u.onend = u.onerror = () => res();
      speechSynthesis.speak(u);
      setTimeout(res, Math.max(4000, text.length * 95));     // safety net if onend never fires
    });
  }
  prewarm() {
    if (this.prefetch && this.prefetch.length) {
      fetch("/api/tts/prewarm", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ texts: this.prefetch, rate: this.policy.speech_rate }) }).catch(() => {});
    }
  }

  afterSpeak() {
    if (!this.alive) return;
    this.startTimer();
    if (this.mode === "voice") this.startListening();
    else { this.setState("", "Your turn: type your answer"); const t = $("#textAns"); if (t) { t.disabled = false; t.focus(); } }
  }

  // ---------------- timer (soft for Medium, enforced for Real)
  startTimer() {
    this.stopTimer();
    const secs = this.policy.answer_seconds;
    if (!secs) return;
    const end = Date.now() + secs * 1000;
    const el = $("#timer");
    const tick = () => {
      const left = Math.max(0, Math.round((end - Date.now()) / 1000));
      el.textContent = `${String(Math.floor(left / 60)).padStart(2, "0")}:${String(left % 60).padStart(2, "0")}`;
      el.classList.toggle("low", left <= 15);
      if (left === 0) {
        this.stopTimer();
        if (this.policy.timer_enforced) {
          toast("Time's up for this answer.");
          if (this.mode === "voice" && this.listening) this.stopListening("timeout");
          else if (this.mode === "text") this.sendText(true);
        }
      }
    };
    tick();
    this.timerId = setInterval(tick, 500);
  }
  stopTimer() { clearInterval(this.timerId); this.timerId = null; }

  // ---------------- listening: MediaRecorder + energy VAD + live captions
  setupAudioGraph() {
    if (this.ctx) return;
    this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.analyser = this.ctx.createAnalyser();
    this.analyser.fftSize = 1024;
    src.connect(this.analyser);
    this.buf = new Float32Array(this.analyser.fftSize);
    this.drawWave();
  }
  rms() {
    this.analyser.getFloatTimeDomainData(this.buf);
    let s = 0; for (const v of this.buf) s += v * v;
    return Math.sqrt(s / this.buf.length);
  }
  drawWave() {
    const c = $("#wave");
    if (c && this.analyser) {
      const g = c.getContext("2d"), w = (c.width = c.clientWidth * devicePixelRatio), h = (c.height = c.clientHeight * devicePixelRatio);
      this.analyser.getFloatTimeDomainData(this.buf);
      g.clearRect(0, 0, w, h);
      const bars = 64, step = Math.floor(this.buf.length / bars);
      for (let i = 0; i < bars; i++) {
        let m = 0; for (let j = 0; j < step; j++) m = Math.max(m, Math.abs(this.buf[i * step + j]));
        const bh = Math.max(3 * devicePixelRatio, Math.min(h, m * h * (this.listening ? 3.2 : 0.6)));
        const x = (i / bars) * w + 2;
        g.fillStyle = this.listening ? `rgba(124,196,255,${0.35 + m * 2})` : "rgba(130,160,230,0.25)";
        g.beginPath(); g.roundRect(x, (h - bh) / 2, w / bars - 4, bh, 3 * devicePixelRatio); g.fill();
      }
    }
    this.raf = requestAnimationFrame(() => this.drawWave());
  }
  startListening() {
    if (!this.alive || this.listening || this.mode !== "voice" || !this.stream) return;
    if (this.ctx && this.ctx.state === "suspended") this.ctx.resume();
    const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : (MediaRecorder.isTypeSupported("audio/mp4") ? "audio/mp4" : "");
    this.chunks = [];
    this.recorder = new MediaRecorder(this.stream, mime ? { mimeType: mime } : undefined);
    this.recorder.ondataavailable = (e) => e.data.size && this.chunks.push(e.data);
    this.recorder.start(250);
    this.listening = true;
    this.recStart = performance.now();
    this.speechStarted = false;
    this.lastVoice = 0;
    this.voicedMs = 0;
    this.noise = [];
    this.setState("listening", "Listening");
    $("#micBtn").classList.remove("idle");
    $("#doneBtn").disabled = false;
    $("#live").textContent = "";
    this.startRecognition();
    const silenceMs = this.policy.silence_ms || 2200;
    let last = performance.now();
    const loop = () => {
      if (!this.listening) return;
      const now = performance.now(), dt = now - last; last = now;
      const level = this.rms();
      const elapsed = now - this.recStart;
      if (elapsed < 350) this.noise.push(level);
      const floor = this.noise.length ? this.noise.reduce((a, b) => a + b, 0) / this.noise.length : 0.005;
      const thr = Math.max(0.012, floor * 2.6);
      if (level > thr) { this.voicedMs += dt; this.lastVoice = now; if (this.voicedMs > 220) this.speechStarted = true; }
      if (this.speechStarted && now - this.lastVoice > silenceMs) return this.stopListening("silence");
      if (!this.speechStarted && elapsed > 30000) return this.stopListening("nospeech");
      this.vadTimer = setTimeout(loop, 50);
    };
    loop();
  }
  startRecognition() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) return;
    try {
      const rec = (this.recognition = new SR());
      rec.lang = "en-US"; rec.interimResults = true; rec.continuous = true;
      let finalText = "";
      rec.onresult = (e) => {
        let interim = "";
        for (let i = e.resultIndex; i < e.results.length; i++) {
          if (e.results[i].isFinal) finalText += e.results[i][0].transcript + " ";
          else interim += e.results[i][0].transcript;
        }
        const el = $("#live"); if (el) el.textContent = (finalText + interim).trim();
      };
      rec.onerror = () => {};
      rec.start();
    } catch (_) {}
  }
  stopListening(reason) {
    if (!this.listening) return;
    this.listening = false;
    clearTimeout(this.vadTimer);
    this.stopTimer();
    try { this.recognition && this.recognition.stop(); } catch (_) {}
    $("#micBtn") && $("#micBtn").classList.add("idle");
    $("#doneBtn") && ($("#doneBtn").disabled = true);
    const duration = (performance.now() - this.recStart) / 1000;
    const timedOut = reason === "timeout";
    if (reason === "cancel") { try { this.recorder.stop(); } catch (_) {} return; }
    this.recorder.onstop = () => {
      const type = this.recorder.mimeType || "audio/webm";
      const blob = new Blob(this.chunks, { type });
      const ext = type.includes("mp4") ? "m4a" : "webm";
      this.submitAudio(blob, ext, duration, timedOut, reason === "nospeech");
    };
    this.recorder.stop();
  }

  // ---------------- sending answers
  async submitAudio(blob, ext, duration, timedOut, noSpeech) {
    this.busy = true;
    this.setState("thinking", "Thinking");
    const t0 = performance.now();
    const fd = new FormData();
    fd.append("session_id", this.sid);
    fd.append("audio", blob, `answer.${ext}`);
    fd.append("duration_sec", String(duration.toFixed(2)));
    fd.append("timed_out", String(timedOut));
    try {
      if (this.review && !noSpeech && !timedOut) {
        const tr = await API.form("/api/interview/transcribe", fd);
        if (!tr.ok) { toast(tr.message, true); return this.forceText(); }
        return this.showReview(tr, duration);
      }
      const r = await API.form("/api/interview/answer-audio", fd);
      await this.handleReply(r, t0);
    } catch (e) {
      toast(e.message, true);
      this.busy = false;
      this.afterSpeak();
    }
  }
  showReview(tr, duration) {
    this.setState("", "Check the transcript");
    const w = $("#reviewWrap");
    w.innerHTML = `<div class="review-box fade-in"><div class="card-head" style="margin-bottom:8px"><b>Here's what I heard. Fix anything that's wrong.</b>
      ${tr.corrections && tr.corrections.length ? `<span class="note">auto-fixed: ${tr.corrections.map((c) => esc(c.to)).join(", ")}</span>` : ""}</div>
      <textarea id="reviewText">${esc(tr.text)}</textarea>
      <div class="controls" style="margin-top:10px"><button class="btn sm" id="reviewSend">Send answer</button><button class="btn ghost sm" id="reviewRetry">Re-record</button></div></div>`;
    $("#reviewSend").onclick = async () => {
      const text = $("#reviewText").value;
      w.innerHTML = "";
      this.setState("thinking", "Thinking");
      const t0 = performance.now();
      try {
        const r = await API.post("/api/interview/answer", { session_id: this.sid, answer: text, duration_sec: duration, from_voice: true });
        await this.handleReply(r, t0, text);
      } catch (e) { toast(e.message, true); this.busy = false; this.afterSpeak(); }
    };
    $("#reviewRetry").onclick = () => { w.innerHTML = ""; this.busy = false; this.startListening(); };
  }
  async sendText(timedOut = false) {
    const ta = $("#textAns"); if (!ta || ta.disabled) return;
    timedOut = timedOut === true;
    const text = ta.value.trim();
    if (!text && !timedOut) return toast("Type an answer first, or say you don't know.", true);
    ta.disabled = true;
    this.stopTimer();
    this.busy = true;
    this.setState("thinking", "Thinking");
    const t0 = performance.now();
    try {
      const r = await API.post("/api/interview/answer", { session_id: this.sid, answer: text, timed_out: timedOut });
      ta.value = "";
      await this.handleReply(r, t0, text);
    } catch (e) {
      toast(e.message, true); ta.disabled = false; this.busy = false;
      this.setState("", "Your turn: type your answer");
    }
  }
  forceText() {
    this.busy = false;
    if (this.listening) this.stopListening("cancel");
    this.mode = "text"; this.renderAnswerZone(); this.updateTop(); this.afterSpeak();
  }
  async handleReply(r, t0, typed) {
    this.turnNo += 1;
    const said = typed != null ? typed : r.transcript;
    if (said) this.addMsg("me", said);
    if (r.stt && r.stt.corrections && r.stt.corrections.length) console.info("STT glossary fixes", r.stt.corrections);
    this.qn = r.question_number; this.round = r.round; this.prefetch = r.next_prefetch || [];
    this.updateTop();
    const tReply = performance.now();
    await this.say(r.message);
    if (this.firstAudioAt) {
      API.post("/api/interview/latency", { session_id: this.sid, turn_no: this.turnNo,
        t_total: (this.firstAudioAt - t0) / 1000, t_tts_first_audio: (this.firstAudioAt - tReply) / 1000 }).catch(() => {});
    }
    this.busy = false;
    if (r.type === "finished") return this.finish();
    this.prewarm();
    if (r.switch_to_text && this.mode === "voice") { toast("Switching to text input so we don't lose your answer."); return this.forceText(); }
    this.afterSpeak();
  }
  async endEarly() {
    if (!confirm("End the interview now? Answered questions will still be scored.")) return;
    try {
      const r = await API.post(`/api/interview/${this.sid}/end`);
      if (r.status === "abandoned") { toast("Interview ended before any answers, so there's nothing to score."); this.destroy(); location.hash = "#/dashboard"; return; }
    } catch (e) { toast(e.message, true); }
    this.finish();
  }
  finish() {
    this.setState("", "Interview complete");
    const sid = this.sid;
    this.destroy();
    setTimeout(() => (location.hash = `#/report/${sid}`), 600);
  }
}

// ================================================================== REPORT
async function renderReport(sid) {
  app().innerHTML = `<div class="prep fade-in"><div class="prep-orb"></div><h2>Scoring your interview</h2>
    <p class="muted" id="scoreProgress">Grading each answer against the rubric and checking every quote…</p>
    <p class="welcome-quote" style="margin:30px auto 0">“${esc(randomQuote()[0])}”</p></div>`;
  let data;
  for (let i = 0; i < 120; i++) {
    data = await API.get(`/api/sessions/${sid}/report`);
    if (data.status === "ready") break;
    if (["abandoned", "report_failed"].includes(data.status)) {
      app().innerHTML = `<div class="card empty"><h2>No report for this session</h2><p class="muted">${data.status === "abandoned" ? "It ended before any answer was given." : "Report generation failed. Please try again later."}</p><a class="btn" href="#/new">Start a new interview</a></div>`;
      return;
    }
    const p = data.progress || {};
    const el = $("#scoreProgress");
    if (!el) return;
    el.textContent = `Grading answers against the rubric… ${p.scored || 0} of ${p.answered || "?"} questions scored`;
    await sleep(2000);
  }
  if (data.status !== "ready") return toast("The report is taking longer than usual. Check History in a minute.", true);
  drawReport(data.report);
}

function ringSVG(v100, size = 190, stroke = 14) {
  const r = (size - stroke) / 2, c = 2 * Math.PI * r, pct = Math.max(0, Math.min(100, v100 || 0)) / 100;
  return `<svg width="${size}" height="${size}"><circle cx="${size / 2}" cy="${size / 2}" r="${r}" stroke="rgba(130,160,230,.14)" stroke-width="${stroke}" fill="none"/>
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" stroke="${scoreColor(v100)}" stroke-width="${stroke}" fill="none" stroke-linecap="round"
      stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - pct)}" style="transition:stroke-dashoffset 1.2s ease;filter:drop-shadow(0 0 10px ${scoreColor(v100)}66)"/></svg>`;
}

function drawReport(R) {
  const S = R.summary || {};
  const dims = Object.keys(R.dimension_averages);
  const sig = S.hiring_signal || "";
  const sigCls = /strong|^hire/i.test(sig) ? "good" : /lean hire/i.test(sig) ? "" : "warn";
  const delivery = R.delivery || {};
  const cmp = R.comparison;
  app().innerHTML = `
  <div class="page-head fade-in no-print">
    <div><div class="eyebrow">Interview report · ${esc(fmtDate(R.started_at))} ${esc(fmtTime(R.started_at))}</div>
      <h1>${esc(R.role || "Interview")} <em>scorecard</em></h1></div>
    <div style="display:flex;gap:10px;flex-wrap:wrap">
      <button class="btn ghost" id="mdBtn">Export markdown</button><button class="btn ghost" onclick="window.print()">Print / PDF</button>
      <a class="btn" href="#/new">Practice again</a></div>
  </div>
  <section class="card fade-in hero-score">
    <div class="ring-score">${ringSVG(R.overall_100)}<div class="val"><div><b>${R.overall_100 ?? "—"}</b><span>out of 100</span></div></div></div>
    <div>
      <div class="signal"><span class="badge lv-${R.level}">${esc(R.level_label)}</span><span class="chip ${R.overall_100 >= 62 ? "good" : "warn"}">${esc(R.readiness)}</span>
        ${sig ? `<span class="chip ${sigCls}">Signal: ${esc(sig)}</span>` : ""}<span class="chip">${R.mode === "voice" ? "Voice" : "Text"} · ${fmtDur(R.duration_sec)}</span></div>
      <h2 style="margin:6px 0 10px">${esc(S.headline || "")}</h2>
      <p class="reason">${esc(S.score_reasoning || "")}</p>
      <p class="note">Resume: <b>${esc(R.resume_filename || "—")}</b> · Job: <b>${esc(R.jd_title || R.jd_filename || R.role || "general role")}</b>${R.jd_filename ? ` (${esc(R.jd_filename)})` : ""}</p>
      ${cmp && cmp.delta != null ? `<p class="note">Compared with your previous session: <b class="${cmp.delta >= 0 ? "up" : "down"}">${cmp.delta >= 0 ? "+" : ""}${cmp.delta} points</b>${cmp.filler_rate_delta != null ? ` · filler rate ${cmp.filler_rate_delta <= 0 ? "down" : "up"} ${Math.abs(cmp.filler_rate_delta)} per 100 words` : ""}</p>` : ""}
    </div>
  </section>

  <div class="grid g2" style="margin-top:18px">
    <section class="card fade-in"><div class="card-head"><h3>Score by dimension</h3><span class="note">weighted average · 1–5</span></div>
      ${dims.map((d) => { const v = R.dimension_averages[d]; return `<div class="dim-row"><span>${esc(R.dimension_labels[d])} <span class="note">${Math.round(R.weights[d] * 100)}%</span></span>
        <div class="track"><i style="width:${v == null ? 0 : (v / 5) * 100}%;background:${dimColor(v)}"></i></div>
        <span class="v">${v == null ? '<span class="notscored">n/a</span>' : v.toFixed(1)}</span></div>`; }).join("")}
      <p class="note" style="margin-top:12px">"n/a" means no verifiable evidence was found, so the dimension was not scored rather than guessed.</p>
    </section>
    <section class="card fade-in"><div class="card-head"><h3>Profile</h3></div><div class="chart-box"><canvas id="radar"></canvas></div></section>
  </div>

  <div class="grid g3" style="margin-top:18px">
    <section class="card fade-in"><h3>Strengths</h3>${(S.strengths || []).map((x) => `<div class="list-tile"><span class="dot good">✓</span><span>${esc(x)}</span></div>`).join("") || '<p class="muted">—</p>'}</section>
    <section class="card fade-in"><h3>Weaknesses</h3>${(S.weaknesses || []).map((x) => `<div class="list-tile"><span class="dot bad">!</span><span>${esc(x)}</span></div>`).join("") || '<p class="muted">—</p>'}</section>
    <section class="card fade-in"><h3>Areas to improve</h3>${(S.areas_to_improve || []).map((x, i) => `<div class="list-tile"><span class="dot warn">${i + 1}</span><span>${esc(x)}</span></div>`).join("") || '<p class="muted">—</p>'}</section>
  </div>

  <div class="grid g2" style="margin-top:18px">
    <section class="card fade-in"><div class="card-head"><h3>Your practice plan</h3></div>
      ${(S.action_plan || []).map((x, i) => `<div class="list-tile"><span class="dot blue">${i + 1}</span><span>${esc(x)}</span></div>`).join("")}
      ${R.revision_notes && R.revision_notes.length ? `<div class="divider"></div><b>Revise these topics</b>${R.revision_notes.map((n) => `<div class="ev"><div class="h"><span>${esc(n.topic)}</span><span class="note">${esc(n.kb_id)}</span></div><p>${esc(n.note)}</p><p>${n.key_points.map((k) => `<span class="chip">${esc(k)}</span>`).join("")}</p></div>`).join("")}` : ""}
    </section>
    <section class="card fade-in"><div class="card-head"><h3>Delivery confidence indicators</h3><span class="note">based on pace, fillers, pauses, hedging</span></div>
      ${R.mode === "voice" && delivery.total_words ? `<div class="kv">
        <div><small>Confidence</small><b style="color:${scoreColor(delivery.confidence)}">${delivery.confidence ?? "—"}</b></div>
        <div><small>Pace (wpm)</small><b>${delivery.avg_wpm ?? "—"}</b></div>
        <div><small>Fillers /100 words</small><b>${delivery.filler_rate}</b></div>
        <div><small>Long pauses</small><b>${delivery.long_pauses}</b></div>
        <div><small>Hedging phrases</small><b>${delivery.hedging_count}</b></div>
        <div><small>Pace in 110–160</small><b>${delivery.pace_stability != null ? delivery.pace_stability + "%" : "—"}</b></div></div>
        <p class="note" style="margin-top:12px">A transparent formula, not an emotion guess: start at 100, deduct for pace outside 110–165 wpm, filler words, pauses over 2s, hedging, and very short answers.</p>`
        : `<p class="muted">Delivery is measured only for spoken answers. This session was answered in text, so delivery wasn't scored.</p>`}
    </section>
  </div>

  <section style="margin-top:26px" class="fade-in"><div class="card-head"><h2>Question by question</h2><span class="note">click to expand</span></div>
    ${R.questions.map((q) => qCard(q)).join("")}</section>

  <section class="card fade-in no-print" style="margin-top:18px"><div class="card-head"><h3>Under the hood</h3><span class="note">for the curious</span></div>
    <div class="kv">
      <div><small>Server turn p50</small><b>${R.latency.server_p50 ?? "—"}s</b></div>
      <div><small>Voice-to-voice p50</small><b>${R.latency.voice_to_voice_p50 ?? "—"}s</b></div>
      <div><small>LLM calls</small><b>${R.cost.llm_calls}</b></div>
      <div><small>Tokens</small><b>${(R.cost.prompt_tokens + R.cost.completion_tokens).toLocaleString()}</b></div>
      <div><small>Est. cost</small><b>$${R.cost.cost_usd.toFixed(4)}</b></div>
      <div><small>Guardrails fired</small><b>${(R.guardrails || []).reduce((a, g) => a + g.n, 0)}</b></div>
    </div>
    ${(R.guardrails || []).length ? `<p class="note" style="margin-top:10px">${R.guardrails.map((g) => `${esc(g.kind.replace(/_/g, " "))} ×${g.n}`).join(" · ")}</p>` : ""}
  </section>
  <p class="note" style="margin-top:18px">${esc(R.disclaimer)}</p>`;

  $("#mdBtn").onclick = async () => {
    const md = await API.get(`/api/sessions/${R.session_id}/report.md`);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([md], { type: "text/markdown" }));
    a.download = `interview-report-${R.session_id}.md`; a.click();
  };
  whenChart(() => {
    const labels = dims.map((d) => SHORT_DIM[d] || R.dimension_labels[d]);
    new Chart($("#radar"), { type: "radar", data: { labels, datasets: [{ label: "This session", data: dims.map((d) => R.dimension_averages[d]),
      backgroundColor: "rgba(77,141,255,.22)", borderColor: "#7cc4ff", pointBackgroundColor: "#f4c76b", borderWidth: 2 }] },
      options: radarOpts() });
  });
}

function qCard(q) {
  const ex = (q.exchange || []).map((t) => `<div class="msg ${t.speaker === "interviewer" ? "ai" : "me"}" style="max-width:100%"><small>${t.speaker === "interviewer" ? "Interviewer" : "You"}</small>${esc(t.text)}</div>`).join("");
  return `<details class="qcard"><summary><span class="qn">Q${q.q_no}</span>
    <div><div class="qtext">${esc(q.question)}</div><div class="qmeta">${esc((q.round || "").replace(/_/g, " "))} · ${esc(q.topic || "")} · grounded in <span class="mono">${esc(q.source)}</span></div></div>
    <span class="qscore" style="color:${scoreColor(q.overall_100)};background:${scoreColor(q.overall_100)}1a">${q.overall_100 ?? "—"}</span></summary>
    <div class="qbody">
      <div class="grid g2" style="margin-top:14px">
        <div>${q.dimensions.map((d) => `<div class="ev"><div class="h"><span>${esc(d.label)}</span>
            <span style="color:${dimColor(d.score)}">${d.score == null ? '<span class="notscored">not scored</span>' : d.score + " / 5"}</span></div>
            ${d.evidence_quote ? `<q>${esc(d.evidence_quote)}</q>` : ""}<p>${esc(d.rationale)}</p></div>`).join("")}</div>
        <div>
          ${q.strengths && q.strengths.length ? `<b>What worked</b>${q.strengths.map((x) => `<div class="list-tile"><span class="dot good">✓</span><span>${esc(x)}</span></div>`).join("")}` : ""}
          ${q.improvements && q.improvements.length ? `<b style="display:block;margin-top:12px">Improve</b>${q.improvements.map((x) => `<div class="list-tile"><span class="dot warn">→</span><span>${esc(x)}</span></div>`).join("")}` : ""}
          ${q.missed_points && q.missed_points.length ? `<b style="display:block;margin-top:12px">Missed key points</b><p>${q.missed_points.map((x) => `<span class="chip bad">${esc(x)}</span>`).join("")}</p>` : ""}
          ${q.better_answer_outline ? `<div class="ev"><div class="h"><span>What a strong answer covers</span></div><p>${esc(q.better_answer_outline)}</p></div>` : ""}
          ${q.delivery && q.delivery.words ? `<p class="note">Delivery: ${q.delivery.wpm ?? "—"} wpm · ${q.delivery.filler_count} fillers · ${q.delivery.long_pauses} long pauses · confidence ${q.delivery.confidence ?? "—"}</p>` : ""}
          <b style="display:block;margin-top:12px">Exchange</b><div style="display:flex;flex-direction:column;gap:8px;margin-top:8px">${ex}</div>
        </div>
      </div>
    </div></details>`;
}

// ================================================================== DASHBOARD
const LOADER = `<div class="prep fade-in" style="margin-top:12vh"><span class="spinner" style="width:34px;height:34px;border-width:3px"></span></div>`;

async function renderDashboard() {
  app().innerHTML = LOADER;
  const recsP = API.get("/api/dashboard/recommendations").catch(() => null);   // may wait on the RAG warm-up
  const [ov, gr, hist] = await Promise.all([API.get("/api/dashboard/overview"), API.get("/api/dashboard/growth"),
    API.get("/api/dashboard/history")]);
  const q = randomQuote();
  const name = store.user ? store.user.display_name : "";
  if (!hist.length) {
    app().innerHTML = `<div class="page-head fade-in"><div><div class="eyebrow">Welcome${name ? ", " + esc(name) : ""}</div><h1>Your first <em>mock interview</em> starts here.</h1>
      <p class="welcome-quote" style="margin-top:14px">“${esc(q[0])}” <span class="note">— ${esc(q[1])}</span></p></div></div>
      <section class="card empty fade-in"><h2>No interviews yet</h2><p class="muted">Take one interview and this page fills with your scores, growth charts and a personal practice plan.</p>
      <a class="btn lg gold" href="#/new">Start your first interview ${ICONS.arrow}</a></section>`;
    return;
  }
  const bands = ["Getting started", "Improving", "Interview-ready"];
  const bi = bands.indexOf(ov.readiness);
  const delta = ov.change_points;
  app().innerHTML = `
  <div class="page-head fade-in">
    <div><div class="eyebrow">Dashboard</div><h1>Welcome back${name ? `, <em>${esc(name)}</em>` : ""}.</h1>
      <p class="welcome-quote" style="margin-top:12px">“${esc(q[0])}” <span class="note">— ${esc(q[1])}</span></p></div>
    <a class="btn lg gold" href="#/new">New interview ${ICONS.arrow}</a>
  </div>
  <div class="grid g4 fade-in">
    <div class="card stat"><small>Sessions completed</small><b>${ov.sessions_completed}</b><span class="note">${ov.practice_minutes} min practiced${ov.abandoned ? ` · ${ov.abandoned} ended early` : ""}</span></div>
    <div class="card stat"><small>Latest score</small><b style="color:${scoreColor(ov.latest_score)}">${ov.latest_score ?? "—"}</b><span class="note">best ${ov.best_score ?? "—"}</span></div>
    <div class="card stat"><small>Change since first</small><b>${delta == null ? "—" : `<span class="${delta >= 0 ? "up" : "down"}">${delta >= 0 ? "+" : ""}${delta}</span>`}</b>
      <span class="note">${ov.change_pct == null ? "baseline set, trends after session 2" : `${ov.change_pct >= 0 ? "+" : ""}${ov.change_pct}% · based on ${ov.based_on} sessions`}</span></div>
    <div class="card stat"><small>Readiness (Real level)</small><b style="font-size:24px">${esc(ov.readiness)}</b>
      <div class="readiness">${bands.map((_, i) => `<span class="${i <= bi ? "on" : ""}"></span>`).join("")}</div>
      <span class="note">🔥 ${ov.streak_days}-day streak</span></div>
  </div>

  <div class="grid g3" style="margin-top:18px">
    <section class="card span2 fade-in"><div class="card-head"><h3>Score trend</h3><span class="note">marker colour = level · dashed = 3-session average · AI estimate</span></div>
      <div class="chart-box"><canvas id="trend"></canvas></div>${gr.note ? `<p class="note">${esc(gr.note)}</p>` : ""}</section>
    <section class="card fade-in"><div class="card-head"><h3>First vs latest</h3></div>
      ${gr.radar.show ? `<div class="chart-box"><canvas id="radar2"></canvas></div>` : `<p class="muted">Complete a second session to compare against your baseline.</p>`}</section>
  </div>

  <div class="grid g3" style="margin-top:18px">
    <section class="card fade-in" id="planCard"><div class="card-head"><h3>My plan</h3></div><p class="muted"><span class="spinner"></span> Building your plan…</p></section>
    <section class="card fade-in"><div class="card-head"><h3>Delivery trend</h3><span class="note">voice sessions</span></div><div class="chart-box sm"><canvas id="deliv"></canvas></div>
      <p class="note">${gr.filler_rate_change != null ? `Filler rate ${gr.filler_rate_change <= 0 ? "down" : "up"} ${Math.abs(gr.filler_rate_change)} per 100 words since your first voice session.` : ""} ${gr.pace_stability != null ? `Pace in the ideal range in ${gr.pace_stability}% of sessions.` : ""}</p></section>
    <section class="card fade-in"><div class="card-head"><h3>Topic mastery</h3><span class="note">weakest first</span></div>
      <div class="heat">${gr.topics.slice(0, 8).map((t) => `<div class="heat-row"><span>${esc(t.topic)}</span><div class="track" style="height:10px;border-radius:999px;background:rgba(130,160,230,.12);overflow:hidden"><i style="display:block;height:100%;width:${t.avg_score_100}%;background:${scoreColor(t.avg_score_100)}"></i></div><span class="mono">${t.avg_score_100}</span></div>`).join("") || '<p class="muted">Topics appear after your first scored session.</p>'}</div></section>
  </div>

  <section class="card fade-in" style="margin-top:18px"><div class="card-head"><h3>Recent sessions</h3><a href="#/history">See all & compare →</a></div>
    ${historyTable(hist.slice(0, 6))}</section>

  <section class="card fade-in" style="margin-top:18px;display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap">
    <div><b>Your data</b><p class="note" style="margin:4px 0 0">Audio is deleted right after transcription. Resumes are stored only as the parsed summary shown in your history.${ov.has_demo ? " Sessions tagged DEMO are seeded sample data." : ""}</p></div>
    <button class="btn danger" id="delBtn">Delete my data</button></section>`;

  wireHistoryRows();
  recsP.then((recs) => {
    const card = $("#planCard"); if (!card || !recs) return;
    card.innerHTML = `<div class="card-head"><h3>My plan</h3><span class="badge lv-${recs.level.level}">Next: ${esc(LEVEL_NAMES[recs.level.level])}</span></div>
      <p class="note">${esc(recs.level.reason)}</p>
      ${recs.focus_dimensions.length ? `<b>Focus next session</b>${recs.focus_dimensions.map((f) => `<div class="list-tile"><span class="dot warn">!</span><span>${esc(f.label)} <span class="note">${f.score != null ? f.score.toFixed(1) + "/5" : ""}</span></span></div>`).join("")}` : ""}
      ${recs.focus_topics.length ? `<b style="display:block;margin-top:10px">Weak topics</b><p>${recs.focus_topics.map((t) => `<span class="chip bad">${esc(t.topic)} · ${(t.avg_score / 5 * 100).toFixed(0)}</span>`).join("")}</p>` : ""}
      ${recs.revision_notes && recs.revision_notes.length ? `<details><summary class="linkish" style="font-size:13px">Revision notes from the knowledge base</summary>${recs.revision_notes.map((n) => `<div class="ev"><div class="h"><span>${esc(n.topic)}</span></div><p>${esc(n.note)}</p></div>`).join("")}</details>` : ""}
      <button class="btn gold" style="width:100%;margin-top:12px" id="targetedBtn">Start targeted practice</button>`;
    $("#targetedBtn").onclick = () => { store.setup = Object.assign(freshSetup(), { targeted: true, level: recs.level.level }); location.hash = "#/new"; };
  });
  $("#delBtn").onclick = async () => {
    if (!confirm("Permanently delete all your sessions, scores and transcripts? This cannot be undone.")) return;
    const r = await API.del("/api/me/data");
    toast(`Deleted ${r.deleted_sessions} sessions.`); renderDashboard();
  };
  whenChart(() => {
    const T = gr.trend;
    new Chart($("#trend"), { type: "line", data: { labels: T.map((t) => fmtShort(t.date)), datasets: [
      { label: "Score", data: T.map((t) => t.score), borderColor: "#7cc4ff", backgroundColor: "rgba(77,141,255,.12)", fill: true, tension: 0.35, borderWidth: 2.5,
        pointRadius: 6, pointHoverRadius: 8, pointBackgroundColor: T.map((t) => LEVEL_COLORS[t.level]), pointBorderColor: "#040a18", pointBorderWidth: 2 },
      { label: "3-session average", data: T.map((t) => t.moving_avg), borderColor: "rgba(244,199,107,.7)", borderDash: [6, 5], pointRadius: 0, borderWidth: 1.5, tension: 0.35 }] },
      options: { maintainAspectRatio: false, scales: { y: { min: 0, max: 100, grid: { color: "rgba(130,160,230,.08)" } }, x: { grid: { display: false } } },
        plugins: { legend: { display: false }, tooltip: { callbacks: { afterLabel: (c) => c.datasetIndex === 0 ? "Level: " + LEVEL_NAMES[T[c.dataIndex].level] : "" } } } } });
    if (gr.radar.show) {
      const ds = Object.keys(gr.dimension_labels);
      new Chart($("#radar2"), { type: "radar", data: { labels: ds.map((d) => SHORT_DIM[d] || gr.dimension_labels[d]), datasets: [
        { label: "First", data: ds.map((d) => gr.radar.first[d]), borderColor: "rgba(127,143,184,.9)", backgroundColor: "rgba(127,143,184,.12)", borderWidth: 1.5, pointRadius: 2 },
        { label: "Latest", data: ds.map((d) => gr.radar.latest[d]), borderColor: "#7cc4ff", backgroundColor: "rgba(77,141,255,.22)", borderWidth: 2, pointRadius: 3 }] },
        options: Object.assign(radarOpts(), { plugins: { legend: { display: true, position: "bottom" } } }) });
    }
    const D = gr.delivery.filter((d) => d.wpm != null || d.filler_rate);
    new Chart($("#deliv"), { type: "line", data: { labels: D.map((d) => fmtShort(d.date)), datasets: [
      { label: "Fillers /100 words", data: D.map((d) => d.filler_rate), borderColor: "#ff6b81", yAxisID: "y", tension: 0.3, pointRadius: 3 },
      { label: "Words per minute", data: D.map((d) => d.wpm), borderColor: "#36d399", yAxisID: "y1", tension: 0.3, pointRadius: 3 }] },
      options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" } },
        scales: { y: { position: "left", grid: { color: "rgba(130,160,230,.08)" } }, y1: { position: "right", grid: { display: false } }, x: { grid: { display: false } } } } });
  });
}

function historyTable(rows, selectable = false) {
  return `<div style="overflow-x:auto"><table class="tbl"><thead><tr>${selectable ? "<th></th>" : ""}<th>Date</th><th>Role / JD</th><th>Level</th><th>Resume</th><th>Score</th><th>Top strength</th><th>Top weakness</th><th>Duration</th></tr></thead><tbody>
    ${rows.map((h) => `<tr class="row ${h.status !== "completed" ? "greyed" : ""}" data-sid="${h.session_id}" data-status="${h.status}">
      ${selectable ? `<td><input type="checkbox" class="cmp" value="${h.session_id}" ${h.status !== "completed" ? "disabled" : ""} onclick="event.stopPropagation()"/></td>` : ""}
      <td><b>${fmtDate(h.date)}</b><div class="note">${fmtTime(h.date)}${h.is_demo ? '<span class="tag-demo">DEMO</span>' : ""}</div></td>
      <td>${esc(h.role || "—")}<div class="note">${esc(h.jd_filename || (h.jd_title ? h.jd_title : "no JD"))}</div></td>
      <td><span class="badge lv-${h.level}">${esc(LEVEL_NAMES[h.level])}</span>${h.targeted ? '<div class="note">targeted</div>' : ""}</td>
      <td class="note">${esc(h.resume_filename || "—")}</td>
      <td>${h.status === "completed" ? `<span class="score-pill" style="color:${scoreColor(h.overall)};background:${scoreColor(h.overall)}1a">${h.overall ?? "—"}</span><div class="note">${esc(h.readiness || "")}</div>` : `<span class="note">${esc(h.status)}</span>`}</td>
      <td class="note" style="max-width:220px">${esc(h.top_strength || h.best_dimension || "—")}</td>
      <td class="note" style="max-width:220px">${esc(h.top_weakness || h.weakest_dimension || "—")}</td>
      <td class="mono note">${fmtDur(h.duration_sec)}</td></tr>`).join("")}</tbody></table></div>`;
}
function wireHistoryRows() {
  $$("tr.row").forEach((tr) => (tr.onclick = () => {
    const st = tr.dataset.status;
    if (st === "active") location.hash = `#/interview/${tr.dataset.sid}`;
    else if (st === "abandoned") toast("This session ended before any answers.");
    else location.hash = `#/report/${tr.dataset.sid}`;
  }));
}

// ================================================================== HISTORY + COMPARE
async function renderHistory() {
  app().innerHTML = LOADER;
  const hist = await API.get("/api/dashboard/history");
  app().innerHTML = `<div class="page-head fade-in"><div><div class="eyebrow">History</div><h1>Every <em>session</em>, every scorecard</h1>
    <p class="sub">Click a row to open its full report, or tick two completed sessions to compare them side by side.</p></div>
    <button class="btn" id="cmpBtn" disabled>Compare selected</button></div>
    <section class="card fade-in">${hist.length ? historyTable(hist, true) : '<p class="muted">No sessions yet.</p>'}</section>
    <div id="cmpOut" style="margin-top:18px"></div>`;
  wireHistoryRows();
  const boxes = $$(".cmp");
  boxes.forEach((b) => (b.onchange = () => {
    const sel = boxes.filter((x) => x.checked);
    if (sel.length > 2) b.checked = false;
    $("#cmpBtn").disabled = boxes.filter((x) => x.checked).length !== 2;
  }));
  $("#cmpBtn").onclick = async () => {
    const [a, b] = boxes.filter((x) => x.checked).map((x) => x.value);
    const c = await API.get(`/api/dashboard/compare?a=${a}&b=${b}`);
    const ds = Object.keys(c.labels);
    const col = (x) => `<div class="card"><div class="card-head"><h3>${fmtDate(x.date)}</h3><span class="badge lv-${x.level}">${LEVEL_NAMES[x.level]}</span></div>
      <div class="ring-score" style="width:120px;height:120px;margin:0 auto 10px">${ringSVG(x.overall, 120, 10)}<div class="val"><div><b style="font-size:32px">${x.overall ?? "—"}</b></div></div></div>
      <p class="note" style="text-align:center">${esc(x.role || "")} · ${esc(x.readiness || "")}</p>
      ${ds.map((d) => `<div class="dim-row" style="grid-template-columns:140px 1fr 40px"><span>${esc(c.labels[d])}</span><div class="track"><i style="width:${((x.dimensions || {})[d] || 0) / 5 * 100}%;background:${dimColor((x.dimensions || {})[d])}"></i></div><span class="v">${(x.dimensions || {})[d] != null ? x.dimensions[d].toFixed(1) : "n/a"}</span></div>`).join("")}</div>`;
    $("#cmpOut").innerHTML = `<div class="grid g2 fade-in">${col(c.a)}${col(c.b)}</div>`;
    $("#cmpOut").scrollIntoView({ behavior: "smooth" });
  };
}

// ================================================================== charts
function setChartDefaults() {
  Chart.defaults.color = "#b8c5e8";
  Chart.defaults.font.family = "'Plus Jakarta Sans', system-ui, sans-serif";
  Chart.defaults.borderColor = "rgba(130,160,230,.12)";
}
function radarOpts() {
  return { maintainAspectRatio: false, plugins: { legend: { display: false } },
    scales: { r: { min: 0, max: 5, ticks: { stepSize: 1, display: false }, grid: { color: "rgba(130,160,230,.14)" },
      angleLines: { color: "rgba(130,160,230,.14)" }, pointLabels: { color: "#b8c5e8", font: { size: 11.5 } } } } };
}
function whenChart(fn) {
  if (window.Chart) { setChartDefaults(); return fn(); }
  let n = 0;
  const t = setInterval(() => { if (window.Chart) { clearInterval(t); setChartDefaults(); fn(); } else if (++n > 50) clearInterval(t); }, 100);
}

// ================================================================== icons
const ICONS = {
  mic: `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5"/></svg>`,
  kb: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10"/></svg>`,
  doc: `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></svg>`,
  brief: `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2M2 13h20"/></svg>`,
  arrow: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`,
};
