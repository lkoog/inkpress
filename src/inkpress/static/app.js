// inkpress web app: scale the fixed page to the screen, turn pages, collect feedback.
// No animations on purpose: the e-ink panel can't show them either.
(function () {
  "use strict";
  const stage = document.getElementById("stage");
  const W = stage.offsetWidth, H = stage.offsetHeight;
  const pages = Array.from(document.querySelectorAll(".page"));
  const seq = pages.filter(p => p.dataset.seq !== undefined)
                   .sort((a, b) => a.dataset.seq - b.dataset.seq);
  const STATIC = window.INKPRESS.static;
  const EDITION = window.INKPRESS.edition;

  // ---- 1. scale the 1404 x 1872 canvas to fit the screen ----
  function fit() {
    const s = Math.min(window.innerWidth / W, window.innerHeight / H);
    stage.style.transform = "scale(" + s + ")";
  }
  window.addEventListener("resize", fit);
  fit();

  // ---- 2. pages: the URL hash says which page is shown ----
  let current = null;
  function show(id) {
    const page = document.getElementById(id) || seq[0];
    if (current) current.classList.remove("current");
    page.classList.add("current");
    current = page;
    const inSeq = seq.indexOf(page);
    page.querySelectorAll(".pageno").forEach(el => {
      el.textContent = inSeq >= 0 ? "Seite " + (inSeq + 1) + " von " + seq.length
                     : page.id === "p-redaktion" ? "" : "Artikel";
    });
    page.querySelectorAll(".tab").forEach(t => t.classList.toggle("active",
      (t.dataset.tab === "redaktion") === (page.id === "p-redaktion") && !t.classList.contains("disabled")));
    if (page.id === "p-redaktion") renderFeedbackList();
  }
  function go(id) { if (location.hash !== "#" + id) location.hash = id; else show(id); }
  function turn(dir) {
    let i = seq.indexOf(current);
    if (i < 0) { // on an article: "back" returns to its section page
      if (current.dataset.back) go(current.dataset.back);
      return;
    }
    i = Math.max(0, Math.min(seq.length - 1, i + dir));
    go(seq[i].id);
  }
  window.addEventListener("hashchange", () => show(location.hash.slice(1)));
  show(location.hash.slice(1) || "p-front");

  // ---- 3. input: tap the outer edges or swipe to turn; arrow keys on a keyboard ----
  // Edge zones (14 % left/right) mirror the panel's page buttons later.
  stage.addEventListener("click", e => {
    if (e.target.closest("a, button, textarea")) return;
    const r = stage.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width;
    if (x < 0.14) turn(-1); else if (x > 0.86) turn(1);
  });
  let sx = null, sy = null;
  stage.addEventListener("touchstart", e => { sx = e.touches[0].clientX; sy = e.touches[0].clientY; }, {passive: true});
  stage.addEventListener("touchend", e => {
    if (sx === null) return;
    const dx = e.changedTouches[0].clientX - sx, dy = e.changedTouches[0].clientY - sy;
    if (Math.abs(dx) > 60 && Math.abs(dx) > 2 * Math.abs(dy)) turn(dx < 0 ? 1 : -1);
    sx = null;
  });
  document.addEventListener("keydown", e => {
    if (e.target.tagName === "TEXTAREA") return;
    if (e.key === "ArrowRight") turn(1);
    if (e.key === "ArrowLeft") turn(-1);
  });

  // ---- 4. feedback: one tap = one line in feedback.jsonl (server) ----
  // In the static preview there is no server, so it goes to localStorage instead.
  const LS_KEY = "inkpress-feedback";
  function localList() { try { return JSON.parse(localStorage.getItem(LS_KEY)) || []; } catch (_) { return []; } }
  async function sendFeedback(item) {
    item.edition = EDITION;
    item.ts = new Date().toISOString();
    if (STATIC) {
      const l = localList(); l.push(item); localStorage.setItem(LS_KEY, JSON.stringify(l));
      return true;
    }
    const res = await fetch("api/feedback", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(item)});
    return res.ok;
  }
  async function loadFeedback() {
    if (STATIC) return localList();
    const res = await fetch("api/feedback");
    return res.ok ? res.json() : [];
  }
  const LABEL = {up: "▲ Mehr davon", down: "▼ Weniger davon", more: "▲ Mehr davon", less: "▼ Weniger davon", note: "✎ Notiz", opened: "gelesen"};
  async function renderFeedbackList() {
    const ul = document.getElementById("feedback-list");
    const items = await loadFeedback();
    ul.innerHTML = "";
    if (!items.length) { ul.innerHTML = '<li class="muted">Noch kein Feedback.</li>'; return; }
    items.filter(i => i.kind !== "opened").slice(-14).reverse().forEach(i => {
      const li = document.createElement("li");
      const h = document.querySelector("#a-" + CSS.escape(i.story) + " h1");
      li.textContent = LABEL[i.kind] + " · " + (h ? h.textContent : i.story) + (i.note ? " · „" + i.note + "“" : "");
      ul.appendChild(li);
    });
  }

  const dlg = document.getElementById("note-dialog"), txt = document.getElementById("note-text");
  let noteFor = null;
  document.getElementById("note-cancel").onclick = () => { dlg.hidden = true; };
  document.getElementById("note-save").onclick = async () => {
    if (txt.value.trim()) await sendFeedback({story: noteFor.story, kind: "note", note: txt.value.trim()});
    noteFor.btn.classList.add("on");
    dlg.hidden = true;
  };

  stage.addEventListener("click", async e => {
    const btn = e.target.closest(".fb");
    if (!btn) return;
    const story = btn.closest(".feedback").dataset.story, kind = btn.dataset.kind;
    if (kind === "note") { noteFor = {story, btn}; txt.value = ""; dlg.hidden = false; txt.focus(); return; }
    if (await sendFeedback({story, kind})) {
      // only the latest vote counts: ▲ and ▼ exclude each other; mark it on every copy of the story
      document.querySelectorAll('.feedback[data-story="' + story + '"] .fb[data-kind="up"], .feedback[data-story="' + story + '"] .fb[data-kind="down"]')
        .forEach(b => b.classList.toggle("on", b.dataset.kind === kind));
    }
  });

  // ---- 5. "Jetzt Ausgabe erstellen" (only on the Pi) ----
  const runBtn = document.getElementById("run-now"), runState = document.getElementById("run-state");
  if (runBtn) {
    async function poll() {
      const st = await (await fetch("api/status")).json();
      if (st.running) { runState.textContent = "läuft … die Seite lädt neu, wenn die Ausgabe fertig ist"; setTimeout(poll, 10000); return; }
      runBtn.disabled = false;
      if (st.error) { runState.textContent = "Fehler: " + st.error; return; }
      location.reload();
    }
    runBtn.addEventListener("click", async () => {
      runBtn.disabled = true;
      const r = await (await fetch("api/run", {method: "POST"})).json();
      runState.textContent = r.started ? "gestartet …" : "läuft bereits …";
      setTimeout(poll, 5000);
    });
  }

  // opening an article counts as a weak "interested" signal
  window.addEventListener("hashchange", () => {
    if (location.hash.startsWith("#a-")) sendFeedback({story: location.hash.slice(3), kind: "opened"});
  });
})();
