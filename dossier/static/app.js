(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const CV_KEY = "dossier.cv";

  const el = {
    form: $("#run-form"),
    job: $("#job-post"),
    jobCount: $("#job-count"),
    cvFile: $("#cv-file"),
    cvText: $("#cv-text"),
    drop: $("#drop"),
    dropMain: $("#drop-main"),
    dropSub: $("#drop-sub"),
    remember: $("#remember"),
    error: $("#form-error"),
    runBtn: $("#run-btn"),
    log: $("#log"),
    logMeta: $("#log-meta"),
    steps: $("#steps"),
    empty: $("#empty"),
    working: $("#working"),
    workingText: $("#working-text"),
    report: $("#report"),
    toast: $("#toast"),
  };

  // CV text lives here regardless of whether it came from an upload or the paste box.
  let cv = { text: "", source: "" };

  // ---------------------------------------------------------- storage (best effort)
  const store = {
    get() { try { return JSON.parse(localStorage.getItem(CV_KEY) || "null"); } catch { return null; } },
    set(v) { try { localStorage.setItem(CV_KEY, JSON.stringify(v)); } catch { /* private mode */ } },
    clear() { try { localStorage.removeItem(CV_KEY); } catch { /* ignore */ } },
  };

  const words = (s) => (s.trim() ? s.trim().split(/\s+/).length : 0);

  function toast(msg) {
    el.toast.textContent = msg;
    el.toast.classList.add("is-on");
    clearTimeout(toast.t);
    toast.t = setTimeout(() => el.toast.classList.remove("is-on"), 2200);
  }

  function showError(msg) {
    el.error.textContent = msg;
    el.error.hidden = !msg;
  }

  // ---------------------------------------------------------- job post
  el.job.addEventListener("input", () => {
    el.jobCount.textContent = `${words(el.job.value)} words`;
  });

  // ---------------------------------------------------------- CV input
  function setCvTab(which) {
    const upload = which === "upload";
    $("#cv-tab-upload").setAttribute("aria-selected", String(upload));
    $("#cv-tab-paste").setAttribute("aria-selected", String(!upload));
    $("#cv-upload").hidden = !upload;
    $("#cv-paste").hidden = upload;
  }
  $("#cv-tab-upload").addEventListener("click", () => setCvTab("upload"));
  $("#cv-tab-paste").addEventListener("click", () => { setCvTab("paste"); el.cvText.focus(); });

  function markLoaded(name, wordCount) {
    el.drop.classList.add("is-loaded");
    el.dropMain.textContent = name;
    el.dropSub.textContent = `${wordCount} words read. Choose another file to replace it.`;
  }

  async function uploadCv(file) {
    if (!file) return;
    showError("");
    el.dropMain.textContent = `Reading ${file.name}`;
    el.dropSub.textContent = "Extracting text";
    const body = new FormData();
    body.append("file", file);
    try {
      const res = await fetch("/api/cv", { method: "POST", body });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "The file could not be read.");
      cv = { text: data.text, source: data.filename };
      el.cvText.value = data.text;
      markLoaded(data.filename, data.words);
      if (el.remember.checked) store.set(cv);
    } catch (err) {
      el.drop.classList.remove("is-loaded");
      el.dropMain.textContent = "Choose a file or drop it here";
      el.dropSub.textContent = "PDF, DOCX or TXT, up to 5 MB";
      showError(err.message);
    }
  }

  el.cvFile.addEventListener("change", () => uploadCv(el.cvFile.files[0]));
  ["dragenter", "dragover"].forEach((t) => el.drop.addEventListener(t, (e) => { e.preventDefault(); el.drop.classList.add("is-over"); }));
  ["dragleave", "drop"].forEach((t) => el.drop.addEventListener(t, () => el.drop.classList.remove("is-over")));
  el.drop.addEventListener("drop", (e) => { e.preventDefault(); uploadCv(e.dataTransfer.files[0]); });

  el.cvText.addEventListener("input", () => {
    cv = { text: el.cvText.value, source: "Pasted CV" };
    if (el.remember.checked) store.set(cv);
  });

  el.remember.addEventListener("change", () => {
    if (el.remember.checked && cv.text) store.set(cv); else store.clear();
  });

  const saved = store.get();
  if (saved && saved.text) {
    cv = saved;
    el.cvText.value = saved.text;
    markLoaded(saved.source || "Saved CV", words(saved.text));
  }

  // ---------------------------------------------------------- run log
  const stepNodes = new Map();

  function addStep(id, label) {
    const li = document.createElement("li");
    li.className = "is-running";
    li.innerHTML = '<span class="step-label"></span><span class="step-detail">Working</span>';
    li.querySelector(".step-label").textContent = label;
    el.steps.appendChild(li);
    stepNodes.set(id, li);
  }

  function finishStep(id, detail, ok) {
    const li = stepNodes.get(id);
    if (!li) return;
    li.className = ok ? "is-done" : "is-failed";
    li.querySelector(".step-detail").textContent = detail;
  }

  // ---------------------------------------------------------- report rendering
  function text(node, value) { node.textContent = value || ""; }

  function pill(importance) {
    const span = document.createElement("span");
    span.className = `pill ${importance === "required" ? "required" : ""}`;
    span.textContent = importance === "required" ? "Required" : "Preferred";
    return span;
  }

  function fillTable(table, rows, lastKey) {
    const body = table.querySelector("tbody");
    body.replaceChildren();
    rows.forEach((r) => {
      const tr = document.createElement("tr");
      const a = document.createElement("td"); a.textContent = r.skill;
      const b = document.createElement("td"); b.appendChild(pill(r.importance));
      const c = document.createElement("td"); c.textContent = r[lastKey] || "";
      tr.append(a, b, c);
      body.appendChild(tr);
    });
    table.hidden = rows.length === 0;
  }

  function fillList(ul, items) {
    ul.replaceChildren(...items.map((t) => { const li = document.createElement("li"); li.textContent = t; return li; }));
  }

  function renderMeter(report) {
    const meter = $("#r-meter");
    const all = [
      ...report.matched_skills.map((s) => ({ ...s, have: true })),
      ...report.missing_skills.map((s) => ({ ...s, have: false })),
    ].sort((a, b) => (b.have - a.have) || ((b.importance === "required") - (a.importance === "required")));

    meter.replaceChildren(...all.map((s) => {
      const d = document.createElement("span");
      d.className = `seg-skill ${s.have ? "have" : ""}`;
      d.style.flexGrow = s.importance === "required" ? 2 : 1;
      d.tabIndex = 0;
      d.dataset.tip = `${s.skill}, ${s.importance}${s.have ? "" : ", missing"}`;
      return d;
    }));
    meter.setAttribute("aria-label", `${report.matched_skills.length} of ${all.length} skills found in your CV`);
    text($("#r-count"), `${report.matched_skills.length} of ${all.length} skills in your CV`);
  }

  function renderReport(r) {
    text($("#r-company"), r.company.name);
    text($("#r-role"), r.role.title || "Role");
    text($("#r-meta"), [r.role.seniority, r.role.location].filter(Boolean).join(", "));
    text($("#r-score"), r.score == null ? "Unscored" : `${r.score}%`);
    text($("#r-summary"), r.summary);
    renderMeter(r);

    fillTable($("#r-gaps"), r.missing_skills, "how_to_close");
    $("#r-gaps-none").hidden = r.missing_skills.length > 0;
    fillTable($("#r-matched"), r.matched_skills, "evidence");
    fillList($("#r-points"), r.talking_points);

    text($("#r-csummary"), r.company.summary);
    fillList($("#r-facts"), r.company.facts);
    const sources = $("#r-sources");
    sources.replaceChildren(...r.company.sources.map((url) => {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.href = url; a.target = "_blank"; a.rel = "noopener"; a.textContent = url.replace(/^https?:\/\/(www\.)?/, "");
      li.appendChild(a);
      return li;
    }));
    if (!r.company.sources.length) sources.innerHTML = '<li class="none">No sources were returned.</li>';

    $("#r-letter").textContent = r.cover_letter;

    selectTab("tab-fit");
    el.working.hidden = true;
    el.report.hidden = false;
    $("#results").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ---------------------------------------------------------- tabs
  const tabs = ["tab-fit", "tab-company", "tab-letter"].map((id) => document.getElementById(id));

  function selectTab(id) {
    tabs.forEach((t) => {
      const on = t.id === id;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    });
  }
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => selectTab(t.id));
    t.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      const next = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
      selectTab(next.id); next.focus();
    });
  });

  // ---------------------------------------------------------- letter actions
  $("#copy-letter").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText($("#r-letter").innerText); toast("Cover letter copied"); }
    catch { toast("Copy failed. Select the text and copy it manually."); }
  });

  $("#download-letter").addEventListener("click", () => {
    const company = ($("#r-company").textContent || "company").replace(/[^\w]+/g, "-").toLowerCase();
    const blob = new Blob([$("#r-letter").innerText], { type: "text/plain" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `cover-letter-${company}.txt`;
    a.click();
    URL.revokeObjectURL(a.href);
  });

  // ---------------------------------------------------------- run
  function setRunning(on) {
    el.runBtn.disabled = on;
    el.runBtn.textContent = on ? "Analyzing" : "Analyze this job";
  }

  el.form.addEventListener("submit", async (e) => {
    e.preventDefault();
    showError("");
    const jobPost = el.job.value.trim();
    const cvText = (cv.text || el.cvText.value).trim();

    if (jobPost.length < 200) return showError("The job post looks too short. Paste the full post, including requirements.");
    if (cvText.length < 200) return showError("Add your CV first, either as a file or pasted text.");

    setRunning(true);
    stepNodes.clear();
    el.steps.replaceChildren();
    el.log.hidden = false;
    el.logMeta.textContent = "";
    el.working.appendChild(el.log);  // show live steps where the results will appear
    if (window.matchMedia("(max-width: 960px)").matches) el.working.scrollIntoView({ behavior: "smooth" });
    else window.scrollTo({ top: 0, behavior: "smooth" });
    el.empty.hidden = true;
    el.report.hidden = true;
    el.working.hidden = false;
    el.workingText.textContent = "Researching the company and reading your CV. This usually takes under a minute.";
    const started = performance.now();

    try {
      const res = await fetch("/api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ job_post: jobPost, cv_text: cvText }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        const detail = Array.isArray(data.detail) ? "Check that the job post and CV are complete." : data.detail;
        throw new Error(detail || `Request failed (HTTP ${res.status}).`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finished = false;

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let nl;
        while ((nl = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, nl).trim();
          buffer = buffer.slice(nl + 1);
          if (!line) continue;
          const ev = JSON.parse(line);
          if (ev.type === "provider") el.logMeta.textContent = ev.model;
          else if (ev.type === "step") addStep(ev.id, ev.label);
          else if (ev.type === "step_done") finishStep(ev.id, ev.detail, ev.ok);
          else if (ev.type === "result") { finished = true; renderReport(ev.report); }
          else if (ev.type === "error") throw new Error(ev.message);
        }
      }
      if (!finished) throw new Error("The run ended without a report. Try again.");
      const secs = Math.round((performance.now() - started) / 1000);
      el.logMeta.textContent = `${el.logMeta.textContent ? el.logMeta.textContent + ", " : ""}${secs}s`;
    } catch (err) {
      el.working.hidden = true;
      if (el.report.hidden) el.empty.hidden = false;
      showError(err.message);
    } finally {
      el.form.after(el.log);  // keep the finished log under the form
      setRunning(false);
    }
  });

  // ---------------------------------------------------------- footer credit
  fetch("/api/meta").then((r) => r.json()).then((m) => {
    const a = $("#author");
    if (m.author_name) a.textContent = m.author_name;
    if (m.author_url) a.href = m.author_url;
  }).catch(() => {});
})();
