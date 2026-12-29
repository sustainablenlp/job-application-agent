"use strict";

const el = id => document.getElementById(id);
const token = document.querySelector('meta[name="job-agent-token"]').content;
const statuses = {
  running: ["Running", "warn"], prepared: ["Prepared offline", "good"],
  handoff_complete: ["Handoff complete", "good"], submitted_reported: ["Submitted (self-reported)", "good"],
  cancelled: ["Cancelled", "bad"], failed: ["Stopped", "bad"], interrupted: ["Interrupted", "warn"]
};
const decisionLabels = {
  START: "Prepare & open Chromium", CONTINUE: "Continue", RESOLVE: "Answer questions",
  APPROVE: "Approve offline actions", REVIEWED: "Reviewed in Chromium",
  NEXT: "Next page", FINISH: "Finish preparation", CANCEL: "Cancel",
  "CLICK NEXT": "Approve Next click", TRANSMIT: "Authorize manual online",
  SEARCH: "Authorize semantic search", ANSWER: "Answer directly", SAVE: "Save this answer", y: "Reuse cache", n: "Refresh extraction",
  "": "Skip"
};
let state = null, dirty = false, bankSignature = null, historySignature = null;
let promptId = null, eventSignature = "", refreshing = false, actionPending = false;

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
  actionPending = true;
  error("");
  updateDisabled();
  try { await callback(); }
  catch (e) { error(e.message || "Local operation failed."); }
  finally { actionPending = false; updateDisabled(); await refresh(); }
}

function updateDisabled() {
  const busy = Boolean(state?.busy || actionPending);
  ["resume-file","answer-file","add-answer","save-answers","job-url","company","job-title","model","pages","auto-next","semantic","post-paths"].forEach(id => { el(id).disabled = busy; });
  el("answers").querySelectorAll("input,textarea,button").forEach(input => { input.disabled = busy; });
  el("start-job").disabled = busy || dirty || !state?.profile.ready;
  el("refresh-models").disabled = busy || modelsLoading;
  document.querySelectorAll(".mark-submitted").forEach(button => { button.disabled = busy; });
  document.querySelectorAll(".resume-application").forEach(button => { button.disabled = busy || dirty || !state?.profile.ready; });
  el("cancel-job").disabled = actionPending || Boolean(state?.run?.cancel_requested);
}
function addAnswerRow(question = "", answer = null, review = null) {
  const row = node("tr");
  const questionCell = node("td"), answerCell = node("td"), reviewCell = node("td"), removeCell = node("td");
  const q = node("input"); q.type = "text"; q.value = question; q.maxLength = 500; q.placeholder = "Question"; q.setAttribute("aria-label", "Application question");
  const a = node("textarea"); a.value = answer ?? ""; a.maxLength = 4000; a.rows = 1; a.placeholder = "Leave blank if unknown"; a.setAttribute("aria-label", "Answer");
  const reviewLabel = review?.needs_review ? "Review required" : review?.confirmed_at ? "Confirmed" : "Unconfirmed";
  reviewCell.append(node("span", reviewLabel, "review" + (review?.needs_review ? " stale" : "")));
  if (review?.confirmed_at) reviewCell.append(node("div", date(review.confirmed_at), "muted"));
  const remove = node("button", "×", "remove"); remove.type = "button"; remove.setAttribute("aria-label", "Remove question");
  const changed = () => { dirty = true; updateDisabled(); el("answer-count").textContent = "Unsaved changes"; };
  q.addEventListener("input", changed); a.addEventListener("input", changed);
  remove.addEventListener("click", () => { row.remove(); changed(); el("answer-empty").hidden = el("answers").children.length > 0; });
  questionCell.append(q); answerCell.append(a); removeCell.append(remove);
  row.append(questionCell, answerCell, reviewCell, removeCell);
  el("answers").append(row); el("answer-empty").hidden = true;
}
function renderProfile(profile) {
  const resume = profile.resume;
  el("resume-name").textContent = resume.present ? "Resume.pdf" : "No resume uploaded";
  el("resume-date").textContent = resume.present ? "Updated " + date(resume.updated_at) : "Text-based PDF, up to 10 MB";
  el("resume-cache").textContent = resume.present ? (resume.status === "unchanged" ? "Cache ready · " + resume.sha256.slice(0, 12) + "…" : "Cache refresh needed · upload the PDF again") : "";
  pill(el("profile-status"), profile.ready ? "Ready" : profile.needs_review ? "Review required" : "Setup needed", profile.ready ? "good" : "warn");
  el("stale-warning").hidden = !profile.needs_review;
  const signature = JSON.stringify(profile.answers);
  if (!dirty && signature !== bankSignature) {
    el("answers").replaceChildren();
    const latestFirst = [...profile.answers].sort((a, b) =>
      (b.updated_at || "").localeCompare(a.updated_at || "") || a.question.localeCompare(b.question));
    latestFirst.forEach(row => addAnswerRow(row.question, row.answer, row));
    el("answer-empty").hidden = profile.answers.length > 0;
    bankSignature = signature;
  }
  if (!dirty) {
    const count = profile.answers.length + " saved question" + (profile.answers.length === 1 ? "" : "s");
    el("answer-count").textContent = count + (state.busy ? " · Live snapshot" : "")
      + (profile.answers_updated_at ? " · Updated " + date(profile.answers_updated_at) : "");
  }
}
function collectAnswers() {
  const result = Object.create(null);
  for (const row of el("answers").children) {
    const q = row.querySelector("input").value;
    const a = row.querySelector("textarea").value;
    if (!q.trim()) throw new Error("Every question needs nonblank text.");
    if (Object.hasOwn(result, q)) throw new Error("Duplicate question. Remove or edit it before saving.");
    result[q] = a.trim() ? a : null;
  }
  return result;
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
    el("answers").replaceChildren();
    Object.entries(loaded).forEach(([question, answer]) => addAnswerRow(question, answer));
    dirty = true; el("answer-empty").hidden = Object.keys(loaded).length > 0;
    el("answer-count").textContent = "Imported draft — review and save";
  }).finally(() => { el("answer-file").value = ""; });
});
el("add-answer").addEventListener("click", () => { addAnswerRow(); dirty = true; el("answer-count").textContent = "Unsaved changes"; updateDisabled(); });
el("save-answers").addEventListener("click", () => action(async () => {
  await api("/api/answers", collectAnswers());
  dirty = false; bankSignature = null;
}));
el("job-form").addEventListener("submit", event => {
  event.preventDefault();
  action(async () => {
    const paths = el("post-paths").value.split("\n").map(value => value.trim()).filter(Boolean);
    await api("/api/applications", {url: el("job-url").value.trim(), company: el("company").value,
      job_title: el("job-title").value, model: el("model").value.trim(), max_pages: Number(el("pages").value),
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
    controls.querySelectorAll("button,textarea").forEach(input => input.disabled = true);
    try {
      await api("/api/respond", {run_id: run.id, prompt_id: prompt.id, value});
    } catch (e) {
      controls.querySelectorAll("button,textarea").forEach(input => input.disabled = false);
      throw e;
    }
  });
  if (prompt.choices) {
    prompt.choices.forEach((value, index) => controls.append(responseButton(
      decisionLabels[value] ?? value, value === "CANCEL" ? "danger" : index === 0 ? "primary" : "secondary",
      () => submit(value))));
  } else {
    const input = node("textarea"); input.placeholder = "Enter an answer or source reference…";
    input.maxLength = 4000; input.setAttribute("aria-label", "Your answer");
    controls.append(input, responseButton("Send answer", "primary", () => submit(input.value)),
      responseButton("Skip", "secondary", () => submit("")));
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
    : "Inspect the separate Chromium window for form contents and final manual actions.";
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
      if (latest.trace_id) statusCell.append(node("div", "Trace: " + latest.trace_id, "sub"));
      if (app.runs.length > 1) {
        const history = node("details");
        history.append(node("summary", app.runs.length + " runs"));
        for (const attempt of app.runs) {
          history.append(node("div", date(attempt.created_at) + " · " + (statuses[attempt.status]?.[0] || attempt.status) + " · " + attempt.stage, "sub"));
          if (attempt.settings?.model) history.append(node("div", "Model: " + attempt.settings.model, "sub"));
          if (attempt.trace_id) history.append(node("div", attempt.trace_id, "sub"));
        }
        statusCell.append(history);
      }
    }
    if (["failed", "interrupted", "cancelled"].includes(app.status)) {
      const button = responseButton("Resume", "secondary resume-application", () => {
        if (!window.confirm("Resume this application in a new browser? Check whether previous online actions or submission persisted, then navigate to the current saved page. Saved workflow settings, including the model, are reused. Prior approvals are not.")) return;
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
  if (refreshing) return;
  refreshing = true;
  try {
    state = await api("/api/state");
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
