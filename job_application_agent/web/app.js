"use strict";

function browserLabel(browser) {
  return browser === "chrome" ? "Google Chrome" : "Chrome for Testing";
}

const el = id => document.getElementById(id);
const token = document.querySelector('meta[name="job-agent-token"]').content;
const statuses = {
  running: ["Running", "warn"], prepared: ["Prepared offline", "good"],
  handoff_complete: ["Handoff complete", "good"], submitted_reported: ["Submitted (self-reported)", "good"],
  cancelled: ["Cancelled", "bad"], failed: ["Stopped", "bad"], interrupted: ["Interrupted", "warn"]
};
const decisionLabels = {
  START: "Prepare & open browser", CONTINUE: "Continue", RESOLVE: "Answer questions",
  APPROVE: "Approve offline actions", REVISE: "Revise draft", APPLY: "Confirm correction", BACK: "Keep current draft", REVIEWED: "Reviewed in browser",
  "AGENT NEXT": "Agent: Save and Continue", "CLICK ONLINE NEXT": "Approve agent click & online save",
  "MANUAL ONLINE": "Manual online navigation", CONNECT: "Authorize normal browser networking",
  NEXT: "Next page", RETRY: "Retry offline navigation", ONLINE: "Configure restricted online navigation", FINISH: "Finish preparation", CANCEL: "Cancel",
  "CLICK NEXT": "Approve Next click", TRANSMIT: "Authorize manual online",
  CHECK: "Navigation failed / check page", "USE PATHS": "Review these paths", "EDIT PATHS": "Edit paths",
  UPLOAD: "Approve online resume upload", SKIP: "Skip upload",
  SEARCH: "Authorize semantic search", ANSWER: "Answer directly", SAVE: "Save this answer", y: "Reuse cache", n: "Refresh extraction",
  "": "Skip"
};
let state = null, dirty = false, bankSignature = null, historySignature = null;
let promptId = null, eventSignature = "", refreshing = false, actionPending = false, mutationEpoch = 0;

function node(tag, text = "", className = "") {
  const value = document.createElement(tag);
  value.textContent = text;
  if (className) value.className = className;
  return value;
}
function pill(target, label, style = "") {
  target.textContent = label;
  target.className = "status" + (style ? " " + style : "");
}
function date(value) {
  if (!value) return "—";
  const result = new Date(value);
  return Number.isNaN(result.getTime()) ? "—" : result.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}
function error(message) {
  el("error").textContent = message || "";
  el("error").hidden = !message;
}
async function api(path, body, contentType = "application/json") {
  const headers = { "X-Job-Agent-Token": token };
  const options = { headers, cache: "no-store" };
  if (body !== undefined) {
    headers["Content-Type"] = contentType;
    options.method = "POST";
    options.body = contentType === "application/json" && typeof body !== "string" ? JSON.stringify(body) : body;
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Local operation failed.");
  return data;
}
async function action(callback) {
  if (actionPending) return;
  actionPending = true; mutationEpoch++;
  error("");
  updateDisabled();
  try { await callback(); }
  catch (e) { error(e.message || "Local operation failed."); }
  finally { actionPending = false; updateDisabled(); await refresh(); }
}

function updateDisabled() {
  const busy = Boolean(!state || state.busy || actionPending);
  ["resume-file","answer-file","add-answer","empty-answers","job-url","company","job-title","model","browser","pages","auto-next","semantic","post-paths"].forEach(id => { el(id).disabled = busy; });
  el("answer-file").disabled = busy || dirty;
  el("empty-answers").hidden = Boolean(state?.profile.answers_present || el("answers").children.length);
  el("answers").querySelectorAll("input,textarea,button").forEach(input => { input.disabled = busy; });
  el("answers").querySelectorAll("tr").forEach(row => row.updateConfirm());
  el("start-job").disabled = busy || dirty || !state?.profile.ready;
  el("refresh-models").disabled = busy || modelsLoading;
  document.querySelectorAll(".mark-submitted").forEach(button => { button.disabled = busy; });
  document.querySelectorAll(".resume-application").forEach(button => { button.disabled = busy || dirty || !state?.profile.ready; });
  el("cancel-job").disabled = actionPending || Boolean(state?.run?.cancel_requested);
}
function syncDirty() {
  dirty = [...el("answers").children].some(row => row.dataset.pending === "true");
}
function profileResult(profile) {
  state.profile = profile;
  syncDirty();
  bankSignature = null;
  renderProfile(profile);
  updateDisabled();
}
function addAnswerRow(question = "", answer = null, review = null) {
  const row = node("tr");
  let saved = review;
  const questionCell = node("td"), answerCell = node("td"), reviewCell = node("td"), removeCell = node("td");
  const q = node("input"); q.type = "text"; q.value = question; q.maxLength = 500; q.placeholder = "Question"; q.setAttribute("aria-label", "Application question");
  const a = node("textarea"); a.value = answer ?? ""; a.maxLength = 4000; a.rows = 1; a.placeholder = "Leave blank if unknown"; a.setAttribute("aria-label", "Answer");
  const label = node("span", "", "review"), reviewedAt = node("div", "", "muted");
  const confirm = node("button", "Confirm", "button primary confirm-answer"); confirm.type = "button";
  const remove = node("button", "×", "remove"); remove.type = "button"; remove.setAttribute("aria-label", "Remove question");
  const value = () => a.value.trim() ? a.value : null;
  const previous = () => ({previous_question: saved?.question ?? null, previous_answer: saved?.answer ?? null});
  function updateReview() {
    const pending = row.dataset.pending === "true";
    const unknown = saved && !saved.answer?.trim();
    const confirmed = saved && !saved.needs_review && saved.confirmed_at;
    label.textContent = pending ? "Unsaved edits" : unknown ? "Unknown" : confirmed ? "Confirmed" : "Review required";
    label.className = "review" + (pending || saved?.needs_review ? " stale" : "");
    reviewedAt.textContent = !pending && confirmed ? date(saved.confirmed_at) : "";
    confirm.hidden = !pending && ((confirmed && !unknown) || unknown);
    confirm.textContent = value() === null ? "Save unknown" : "Confirm answer";
    row.updateConfirm();
  }
  row.updateConfirm = () => {
    confirm.disabled = Boolean(state?.busy || actionPending || !q.value.trim() ||
      (value() !== null && state?.profile.resume.status !== "unchanged"));
  };
  row.dataset.pending = saved ? "false" : "true";
  const changed = () => {
    row.dataset.pending = (!saved || q.value !== saved.question || value() !== saved.answer) ? "true" : "false";
    syncDirty(); updateReview(); renderProfile(state.profile); updateDisabled();
  };
  q.addEventListener("input", changed); a.addEventListener("input", changed);
  confirm.addEventListener("click", () => action(async () => {
    const profile = await api("/api/answers/confirm", {question: q.value, answer: value(), ...previous(),
      resume_sha256: state.profile.resume.sha256});
    saved = profile.answers.find(item => item.question === q.value);
    row.dataset.pending = "false";
    updateReview();
    profileResult(profile);
  }));
  remove.addEventListener("click", () => action(async () => {
    const profile = saved ? await api("/api/answers/remove", previous()) : state.profile;
    row.remove();
    profileResult(profile);
  }));
  // Resume review metadata can change while another row has unsaved edits.
  row.refreshReview = profile => {
    if (row.dataset.pending !== "true" && saved) {
      const current = profile.answers.find(item => item.question === saved.question);
      if (current) {
        saved = current; q.value = current.question; a.value = current.answer ?? ""; updateReview();
      }
    }
  };
  reviewCell.append(label, reviewedAt, confirm);
  questionCell.append(q); answerCell.append(a); removeCell.append(remove);
  row.append(questionCell, answerCell, reviewCell, removeCell);
  el("answers").append(row); el("answer-empty").hidden = true;
  updateReview();
}
function renderProfileCount(profile) {
  const count = profile.answers.length + " saved question" + (profile.answers.length === 1 ? "" : "s");
  el("answer-count").textContent = count + (profile.needs_review ? " · " + profile.needs_review + " need confirmation" : "")
    + (dirty ? " · Unsaved edits" : state.busy ? " · Live snapshot" : "")
    + (profile.answers_updated_at ? " · Updated " + date(profile.answers_updated_at) : "");
}
function renderProfile(profile) {
  const resume = profile.resume;
  el("resume-name").textContent = resume.present ? "Resume.pdf" : "No resume uploaded";
  el("resume-date").textContent = resume.present ? "Updated " + date(resume.updated_at) : "Text-based PDF, up to 10 MB";
  el("resume-cache").textContent = resume.present ? (resume.status === "unchanged" ? "Cache ready · " + resume.sha256.slice(0, 12) + "…" : "Cache refresh needed · upload the PDF again") : "";
  pill(el("profile-status"), dirty ? "Unsaved edits" : profile.ready ? "Ready" : profile.needs_review ? "Review required" : "Setup needed", profile.ready && !dirty ? "good" : "warn");
  el("stale-warning").hidden = !profile.needs_review;
  const signature = JSON.stringify(profile.answers);
  if (!dirty && signature !== bankSignature) {
    el("answers").replaceChildren();
    const latestFirst = [...profile.answers].sort((a, b) =>
      (b.updated_at || "").localeCompare(a.updated_at || "") || a.question.localeCompare(b.question));
    latestFirst.forEach(row => addAnswerRow(row.question, row.answer, row));
    bankSignature = signature;
  } else if (dirty) {
    [...el("answers").children].forEach(row => row.refreshReview(profile));
  }
  el("answer-empty").hidden = el("answers").children.length > 0;
  renderProfileCount(profile);
}
el("resume-file").addEventListener("change", () => {
  const file = el("resume-file").files[0];
  if (!file) return;
  action(async () => {
    if (file.size > 10000000) throw new Error("PDF must be no larger than 10 MB.");
    await api("/api/resume", file, "application/pdf");
    el("resume-upload-status").textContent = "Resume ingested locally.";
  }).finally(() => { el("resume-file").value = ""; });
});
el("answer-file").addEventListener("change", () => {
  const file = el("answer-file").files[0];
  if (!file) return;
  action(async () => {
    if (file.size > 1000000) throw new Error("JSON must be no larger than 1 MB.");
    const loaded = await api("/api/answers/preview", await file.text());
    const existing = new Map(state.profile.answers.map(row => [row.question, row.answer]));
    if (Object.entries(loaded).some(([question, answer]) => existing.has(question) && existing.get(question) !== answer)
      && !window.confirm("Import updates matching questions as unconfirmed drafts and preserves other saved questions. Continue?")) return;
    profileResult(await api("/api/answers", loaded));
  }).finally(() => { el("answer-file").value = ""; });
});
el("add-answer").addEventListener("click", () => {
  addAnswerRow(); syncDirty(); renderProfile(state.profile); updateDisabled();
  el("answers").lastElementChild.querySelector("input").focus();
});
el("empty-answers").addEventListener("click", () => action(async () => {
  profileResult(await api("/api/answers", {}));
}));
el("job-form").addEventListener("submit", event => {
  event.preventDefault();
  action(async () => {
    const paths = el("post-paths").value.split("\n").map(value => value.trim()).filter(Boolean);
    await api("/api/applications", {url: el("job-url").value.trim(), company: el("company").value,
      job_title: el("job-title").value, model: el("model").value.trim(), browser: el("browser").value, max_pages: Number(el("pages").value),
      auto_next: el("auto-next").checked, semantic_search: el("semantic").checked, post_paths: paths});
    el("job-url").value = ""; el("company").value = ""; el("job-title").value = "";
  });
});
function responseButton(label, css, onClick) {
  const button = node("button", label, "button " + css); button.type = "button";
  button.addEventListener("click", onClick);
  return button;
}
function renderPrompt(run) {
  const prompt = run.prompt;
  el("prompt-box").hidden = !prompt;
  if (!prompt) { promptId = null; return; }
  if (prompt.id === promptId) return;
  promptId = prompt.id;
  el("prompt-text").textContent = prompt.text;
  const context = el("prompt-context");
  context.replaceChildren(...prompt.context.map(text => node("pre", text)));
  const controls = el("prompt-controls"); controls.replaceChildren();
  const submit = value => action(async () => {
    const inputs = [...controls.querySelectorAll("button,textarea,input")];
    const wasDisabled = inputs.map(input => input.disabled);
    inputs.forEach(input => input.disabled = true);
    try {
      await api("/api/respond", {run_id: run.id, prompt_id: prompt.id, value});
    } catch (e) {
      inputs.forEach((input, index) => input.disabled = wasDisabled[index]);
      throw e;
    }
  });
  if (prompt.kind === "navigation_candidates") {
    const fieldset = node("fieldset", "", "endpoint-picker");
    fieldset.append(node("legend", "POST endpoint candidates"));
    const choices = [];
    for (const candidate of prompt.endpoint_candidates) {
      const label = node("label", "", "endpoint-choice");
      const checkbox = node("input"); checkbox.type = "checkbox";
      checkbox.value = candidate.id;
      checkbox.setAttribute("aria-label", "Select " + candidate.path);
      const info = node("div");
      info.append(node("code", candidate.path), node("div",
        candidate.source === "observed" ? "Observed · unverified" : "Previous proposal · review again", "muted"));
      label.append(checkbox, info);
      choices.push(checkbox);
      fieldset.append(label);
    }
    const selected = () => choices.filter(input => input.checked).map(input => input.value);
    const count = node("p", "0 selected", "muted endpoint-count");
    const review = responseButton("Review selected endpoints", "primary", () => {
      const ids = selected();
      if (ids.length > 0 && ids.length <= 20) submit("SELECT " + ids.join(" "));
    });
    const sync = () => {
      const size = selected().length;
      review.disabled = size === 0 || size > 20;
      count.textContent = size + " selected" + (size > 20 ? " · maximum 20" : "");
    };
    choices.forEach(input => input.addEventListener("change", sync));
    sync();
    controls.append(fieldset, count, review,
      responseButton("Enter paths manually", "secondary", () => submit("EDIT PATHS")),
      responseButton("Discover more (offline)", "secondary", () => submit("DISCOVER")),
      responseButton("Back", "secondary", () => submit("BACK")));
  } else if (prompt.kind === "section_entries") {
    const input = node("textarea");
    input.rows = 6; input.maxLength = 4000;
    input.placeholder = "One distinct resume entry per line, in the order of the rows";
    input.setAttribute("aria-label", "Review section entries");
    input.value = prompt.suggested_entries || "";
    const confirm = responseButton("Confirm entries & add missing rows", "primary", () => submit(input.value));
    const sync = () => { confirm.disabled = !input.value.trim(); };
    input.addEventListener("input", sync); sync();
    controls.append(input, confirm, responseButton("Skip section", "secondary", () => submit("")),
      responseButton("Cancel", "danger", () => submit("CANCEL")));
  } else if (prompt.choices) {
    prompt.choices.filter(value => value !== "REVISE").forEach((value, index) => controls.append(responseButton(
      value === "CONTINUE" && prompt.text.startsWith("CONTINUE when the next application page")
        ? "Next page is visible" : value === "NEXT" && prompt.choices.includes("ONLINE")
          ? "Navigate offline" : value === "BACK" && prompt.choices.includes("USE PATHS")
          ? "Back" : decisionLabels[value] ?? value,
      value === "CANCEL" ? "danger" : index === 0 ? "primary" : "secondary",
      () => submit(value))));
    if (prompt.choices.includes("REVISE")) {
      const feedback = node("textarea");
      feedback.placeholder = "e.g. GitHub link is wrong, should be https://github.com/my-profile instead";
      feedback.maxLength = 3993; feedback.rows = 3;
      feedback.setAttribute("aria-label", "Feedback on draft");
      feedback.className = "draft-feedback";
      const revise = responseButton("Revise draft", "secondary", () => {
        if (feedback.value.trim()) submit("REVISE " + feedback.value.trim());
      });
      revise.disabled = true;
      feedback.addEventListener("input", () => { revise.disabled = !feedback.value.trim(); });
      controls.append(feedback, revise);
    }
  } else {
    const paths = prompt.kind === "navigation_paths";
    if (paths) {
      controls.append(responseButton("Discover endpoints (offline)", "primary", () => submit("DISCOVER")));
      const manual = node("details", "", "endpoint-manual");
      manual.append(node("summary", "Enter verified paths manually"));
      const input = node("textarea"); input.placeholder = "/api/application/next";
      input.maxLength = 4000; input.setAttribute("aria-label", "Navigation POST paths");
      const review = responseButton("Review online permission", "secondary", () => submit(input.value));
      review.disabled = true;
      input.addEventListener("input", () => { review.disabled = !input.value.trim(); });
      manual.append(input, review);
      controls.append(manual, responseButton("Back", "secondary", () => submit("")));
    } else {
      const input = node("textarea"); input.placeholder = "Enter an answer or source reference…";
      input.maxLength = 4000; input.setAttribute("aria-label", "Your answer");
      if (prompt.kind === "answer_review") {
        controls.append(responseButton("Use suggested answer", "primary", () => submit("USE draft")));
        input.placeholder = "Enter a different answer or source reference…";
      }
      const confirm = responseButton("Confirm question answer", prompt.kind === "answer_review" ? "secondary" : "primary",
        () => submit(input.value));
      confirm.disabled = true;
      input.addEventListener("input", () => { confirm.disabled = !input.value.trim(); });
      controls.append(input, confirm, responseButton("Skip", "secondary", () => submit("")));
    }
  }
}
function renderRun(run, busy) {
  el("run-empty").hidden = Boolean(run);
  el("run-panel").hidden = !run;
  if (!run) { pill(el("run-status"), "Idle"); return; }
  const [label, css] = statuses[run.status] || [run.status, ""];
  pill(el("run-status"), run.cancel_requested && busy ? "Cancelling" : label, css);
  el("run-subtitle").textContent = run.cancel_requested && busy
    ? "Stopping at the next safe checkpoint. Close the browser tab if manual control is active."
    : "Inspect the separate browser window for form contents and final manual actions.";
  renderPrompt(run);
  el("waiting").hidden = !busy || Boolean(run.prompt);
  el("cancel-job").hidden = !busy;
  const signature = run.id + ":" + (run.events.at(-1)?.seq || 0);
  if (signature !== eventSignature) {
    const log = el("events");
    log.replaceChildren(...run.events.map(event => node("pre", event.text)));
    log.scrollTop = log.scrollHeight;
    eventSignature = signature;
  }
}
el("cancel-job").addEventListener("click", () => action(() => api("/api/cancel", {run_id: state.run.id})));
function renderHistory(applications, busy) {
  const signature = JSON.stringify([applications, busy]);
  if (signature === historySignature) return;
  historySignature = signature;
  el("history").replaceChildren(); el("history-empty").hidden = Boolean(applications.length);
  el("history-count").textContent = applications.length ? applications.length + " recent attempts" : "";
  for (const app of applications) {
    const row = node("tr"), meta = node("td"), linkCell = node("td"), statusCell = node("td"), actionCell = node("td");
    meta.append(node("strong", app.company || "Company not specified"), node("div", app.job_title || "Job title not specified", "sub"));
    try {
      const url = new URL(app.url);
      const link = node("a", url.hostname + url.pathname);
      if (url.protocol === "https:") { link.href = app.url; link.target = "_blank"; link.rel = "noopener noreferrer"; }
      linkCell.append(link);
    } catch { linkCell.textContent = "Application link"; }
    const [label, css] = statuses[app.status] || [app.status, ""];
    const badge = node("span"); pill(badge, label, css); statusCell.append(badge);
    const latest = app.runs?.[0];
    if (latest) {
      statusCell.append(node("div", latest.stage, "sub"));
      if (latest.settings?.model) statusCell.append(node("div", "Model: " + latest.settings.model, "sub"));
      if (latest.settings?.browser) statusCell.append(node("div", "Browser: " + browserLabel(latest.settings.browser), "sub"));
      if (latest.trace_id) statusCell.append(node("div", "Trace: " + latest.trace_id, "sub"));
      if (app.runs.length > 1) {
        const history = node("details");
        history.append(node("summary", app.runs.length + " runs"));
        for (const attempt of app.runs) {
          history.append(node("div", date(attempt.created_at) + " · " + (statuses[attempt.status]?.[0] || attempt.status) + " · " + attempt.stage, "sub"));
          if (attempt.settings?.model) history.append(node("div", "Model: " + attempt.settings.model, "sub"));
          if (attempt.settings?.browser) history.append(node("div", "Browser: " + browserLabel(attempt.settings.browser), "sub"));
          if (attempt.trace_id) history.append(node("div", attempt.trace_id, "sub"));
        }
        statusCell.append(history);
      }
    }
    if (["failed", "interrupted", "cancelled"].includes(app.status)) {
      const button = responseButton("Resume", "secondary resume-application", () => {
        if (!window.confirm("Resume this application in a new browser? Check whether previous online actions or submission persisted, then navigate to the current saved page. Saved workflow settings, including the model and browser, are reused. Prior approvals are not.")) return;
        action(() => api("/api/resume-application", {application_id: app.id, confirmation: "RECONCILE"}));
      });
      button.disabled = busy || dirty || !state?.profile.ready; actionCell.append(button);
    }
    if (["prepared","handoff_complete"].includes(app.status)) {
      const button = responseButton("Mark submitted", "secondary mark-submitted", () => {
        if (!window.confirm(state.submission_confirmation)) return;
        action(() => api("/api/submitted", {run_id: app.id, confirmation: "I_SUBMITTED"}));
      });
      button.disabled = busy; actionCell.append(button);
    }
    row.append(meta, linkCell, statusCell, node("td", date(app.created_at)), node("td", date(app.applied_time)), actionCell);
    el("history").append(row);
  }
}
function renderModelLabel() {
  el("model-label").textContent = state?.busy && state.run?.model
    ? "Active model: " + state.run.model
    : "New application model: " + (el("model").value.trim() || "Not selected");
}
el("model").addEventListener("change", renderModelLabel);
let modelsLoading = false;
async function refreshModelCatalog() {
  if (modelsLoading) return;
  modelsLoading = true;
  el("model-catalog-status").textContent = "Loading available account models…";
  updateDisabled();
  try {
    const data = await api("/api/models");
    const selector = el("model");
    const current = selector.value || data.default_model;
    const models = [...new Set([data.default_model, ...data.models, current])];
    selector.replaceChildren(...models.map(model => {
      const option = node("option", model);
      option.value = model;
      if (data.source === "account" && !data.models.includes(model)) {
        option.textContent += " (not returned by account)";
      }
      return option;
    }));
    selector.value = current;
    el("model-catalog-status").textContent = data.source === "account"
      ? data.models.length + " account models loaded. Some may not support the Agents API."
      : "Account catalog unavailable; showing documented Agents API models and configured default.";
    renderModelLabel();
  } catch (_) {
    el("model-catalog-status").textContent = "Unable to refresh model catalog; using the displayed choices.";
  } finally {
    modelsLoading = false;
    updateDisabled();
  }
}
el("refresh-models").addEventListener("click", refreshModelCatalog);
async function refresh() {
  if (refreshing || actionPending) return;
  refreshing = true;
  const epoch = mutationEpoch;
  try {
    const next = await api("/api/state");
    if (actionPending || epoch !== mutationEpoch) return;
    state = next;
    el("database").textContent = state.database === "postgresql" ? "Local PostgreSQL" : "Local SQLite";
    renderModelLabel();
    renderProfile(state.profile); renderRun(state.run, state.busy); renderHistory(state.applications, state.busy);
    updateDisabled();
  } catch (e) { error(e.message || "Unable to connect to the local server."); }
  finally { refreshing = false; }
}
refresh();
refreshModelCatalog();
setInterval(refresh, 1200);
