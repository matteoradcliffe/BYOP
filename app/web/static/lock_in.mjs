import { createTimer, remainingTime, restoreTimer, updateTimer } from "./lock_in_state.mjs";
import { createFocusBookmarks } from "./focus_bookmarks.mjs";

const widget = document.querySelector("[data-lock-in]");
const bookmarks = createFocusBookmarks(widget);
const summary = widget.querySelector("[data-lock-in-summary]");
const summaryTime = widget.querySelector("[data-lock-in-summary-time]");
const summaryPhase = widget.querySelector("[data-lock-in-summary-phase]");
const display = widget.querySelector("[data-lock-in-time]");
const status = widget.querySelector("[data-lock-in-status]");
const taskLabel = widget.querySelector("[data-lock-in-task]");
const notice = widget.querySelector("[data-lock-in-notice]");
const saveFocusButton = widget.querySelector("[data-focus-save]");
const discardFocusButton = widget.querySelector("[data-focus-discard]");
const pendingFocusLabel = widget.querySelector("[data-focus-pending]");
const focusClassLink = widget.querySelector("[data-focus-class-link]");
const goalLink = widget.querySelector("[data-lock-in-goal]");
const settingsForm = widget.querySelector("[data-lock-in-settings]");
const buttons = Object.fromEntries(
  [...widget.querySelectorAll("[data-timer-action]")].map((button) => [button.dataset.timerAction, button]),
);

const mode = widget.hasAttribute("data-sample-mode") ? "sample" : "owner";
const storageKey = `personal-ops:lock-in:v1:${mode}`;
const chimeKey = `${storageKey}:chime`;
const chimeWindowMs = 5_000;
let storage;
try {
  storage = window.localStorage;
} catch {
  // A browser can block storage while still allowing a timer on this page.
}

let timer = readTimer() || createTimer();
let renderedSettings;
let tickJob;
let audioContext;
let lastChime;
let savingFocus = false;

function readTimer() {
  try {
    const raw = storage?.getItem(storageKey);
    return raw ? restoreTimer(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}

function saveTimer() {
  try {
    storage?.setItem(storageKey, JSON.stringify(timer));
  } catch {
    storage = null;
  }
}

function displayTime(ms) {
  const seconds = Math.ceil(ms / 1000);
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function updateText(element, text) {
  if (element.textContent !== text) element.textContent = text;
}

function refreshTaskEstimate(todoId, minutes) {
  if (!todoId || minutes === null) return;
  const meter = document.getElementById("todo-" + todoId)?.querySelector(".task-effort");
  if (!meter) return;
  const logged = Number(minutes);
  const estimate = Number(meter.dataset.estimate);
  meter.querySelector("progress").value = Math.min(logged, estimate);
  updateText(meter.querySelector("span"), logged + " of " + estimate + " min logged");
}

function updateFocusReview(review, classes) {
  const rows = review.focus.map(([label, minutes]) => {
    const row = document.createElement("div");
    const name = document.createElement("dt");
    const duration = document.createElement("dd");
    name.textContent = label;
    duration.textContent = minutes + " min";
    row.append(name, duration);
    return row;
  });
  classes.replaceChildren(...rows);
  classes.hidden = rows.length === 0;
  document.querySelector("[data-weekly-focus-empty]").hidden = rows.length > 0;
  updateText(document.querySelector("[data-weekly-focus-minutes]"), review.focus_minutes + " min");
}

let goalRequest = 0;
async function refreshWeeklyGoal() {
  const request = ++goalRequest;
  try {
    const classes = document.querySelector("[data-weekly-focus-classes]");
    const url = classes ? "/weekly-review/focus" : "/focus-goal";
    const response = await fetch(url, { mode: "same-origin", cache: "no-store", redirect: "error" });
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (request !== goalRequest) return;
    if (classes) updateFocusReview(data, classes);
    const goal = classes ? data.focus_goal : data;
    const progress = document.querySelector("[data-weekly-focus-progress]");
    if (progress) progress.hidden = !goal;
    if (!goal) {
      updateText(goalLink, "Set a weekly focus goal");
      return;
    }
    const label = goal.minutes >= goal.target ? "Goal reached" : "Weekly goal";
    updateText(goalLink, label + " · " + goal.summary);
    if (progress) {
      const bar = progress.querySelector("progress");
      bar.max = goal.target;
      bar.value = Math.min(goal.minutes, goal.target);
      updateText(progress.querySelector("[data-weekly-focus-total]"), goal.summary);
      updateText(progress.querySelector("[data-weekly-focus-note]"), goal.note);
    }
  } catch {
    // A failed progress refresh must never prompt a second session save.
    if (request === goalRequest) updateText(goalLink, "Weekly focus goal");
  }
}

widget.addEventListener("toggle", () => {
  void bookmarks.refresh(timer);
  if (widget.open) void refreshWeeklyGoal();
});

function render(now) {
  const focusedControl = document.activeElement;
  const remaining = remainingTime(timer, now);
  const time = displayTime(remaining);
  const phase = timer.phase === "focus" ? "Focus" : "Break";
  const phaseStatus = {
    idle: "Ready to focus",
    running: `${phase} in progress`,
    paused: `${phase} paused`,
    complete: `${phase} complete`,
  }[timer.status];

  updateText(summaryTime, time);
  updateText(display, time);
  updateText(summaryPhase, timer.status === "idle" ? "" : phaseStatus);
  summaryPhase.hidden = timer.status === "idle";
  updateText(status, phaseStatus);
  updateText(taskLabel, timer.task?.title || "");
  taskLabel.hidden = !timer.task;
  const pending = timer.pendingFocus;
  bookmarks.render(timer);
  saveFocusButton.hidden = discardFocusButton.hidden = !pending;
  saveFocusButton.disabled = discardFocusButton.disabled = savingFocus;
  pendingFocusLabel.hidden = !pending;
  const waiting = timer.queuedFocus.length;
  const pendingLabel = waiting ? `${waiting + 1} unsaved · Oldest first`
    : pending?.todoId && pending.todoId !== timer.task?.id ? "Previous task" : "Last completed focus";
  const finished = pending ? new Date(pending.finishedAt).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  }) : "";
  updateText(pendingFocusLabel, pending ? `${pendingLabel} · ${pending.minutes} min · ${finished}` : "");

  buttons.start.hidden = timer.status === "running" || timer.status === "paused";
  updateText(buttons.start, timer.status === "complete" && timer.phase === "focus" ? "Start break" : "Start focus");
  buttons.pause.hidden = timer.status !== "running";
  buttons.resume.hidden = timer.status !== "paused";
  buttons.reset.hidden = timer.status === "idle";
  if (focusedControl?.hidden && Object.values(buttons).includes(focusedControl)) {
    [buttons.start, buttons.pause, buttons.resume].find((button) => !button.hidden).focus();
  }

  const { focusMinutes, breakMinutes, chime } = timer.settings;
  const settingsValue = `${focusMinutes}/${breakMinutes}/${chime}`;
  if (settingsValue !== renderedSettings) {
    settingsForm.elements.focusMinutes.value = focusMinutes;
    settingsForm.elements.breakMinutes.value = breakMinutes;
    settingsForm.elements.chime.checked = chime;
    renderedSettings = settingsValue;
  }

  clearTimeout(tickJob);
  if (timer.status === "running") {
    tickJob = setTimeout(() => apply({ type: "tick" }), remaining % 1000 || 1000);
  }
}

async function readyAudio() {
  const AudioContext = window.AudioContext || window.webkitAudioContext;
  if (!AudioContext) return null;
  try {
    audioContext ??= new AudioContext();
    if (audioContext.state === "suspended") await audioContext.resume();
    return audioContext.state === "running" ? audioContext : null;
  } catch {
    return null;
  }
}

function focusedPage() {
  return document.visibilityState === "visible" && document.hasFocus();
}

async function chimeOnCompletion(now) {
  const { status, endsAt, phase, settings } = timer;
  if (status !== "complete" || !settings.chime || now - endsAt > chimeWindowMs || !focusedPage()) return;
  const completion = `${phase}:${endsAt}`;
  if (lastChime === completion) return;
  lastChime = completion;
  try {
    if (storage?.getItem(chimeKey) === completion) return;
    storage?.setItem(chimeKey, completion);
  } catch {
    // The focused page can still chime when the browser blocks storage.
  }

  const audio = await readyAudio();
  if (!audio || !focusedPage() || Date.now() - endsAt > chimeWindowMs) return;
  if (timer.status !== "complete" || timer.endsAt !== endsAt) return;
  const start = audio.currentTime;
  for (const [index, frequency] of [520, 690].entries()) {
    const tone = audio.createOscillator();
    const volume = audio.createGain();
    const time = start + index * .16;
    tone.type = "sine";
    tone.frequency.value = frequency;
    volume.gain.setValueAtTime(.0001, time);
    volume.gain.exponentialRampToValueAtTime(.12, time + .025);
    volume.gain.exponentialRampToValueAtTime(.0001, time + .28);
    tone.connect(volume).connect(audio.destination);
    tone.start(time);
    tone.stop(time + .3);
  }
}

function apply(action) {
  const now = Date.now();
  const current = readTimer() || timer;
  timer = updateTimer(current, action, now);
  if (timer !== current) saveTimer();
  render(now);
  void chimeOnCompletion(now);
  return timer !== current;
}

function showNotice(message = "") {
  updateText(notice, message || (storage ? "" : "This browser can only keep the timer on this page."));
}

for (const [type, button] of Object.entries(buttons)) {
  button.addEventListener("click", () => {
    if (timer.settings.chime && (type === "start" || type === "resume")) void readyAudio();
    apply({ type, sessionId: type === "start" ? window.crypto?.randomUUID?.() : undefined });
    showNotice();
  });
}

settingsForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const fields = settingsForm.elements;
  if (fields.chime.checked) void readyAudio();
  apply({
    type: "settings",
    settings: {
      focusMinutes: fields.focusMinutes.valueAsNumber,
      breakMinutes: fields.breakMinutes.valueAsNumber,
      chime: fields.chime.checked,
    },
  });
  showNotice(storage ? "Timer settings saved." : "Timer settings applied for this page.");
});

function openTimer() {
  widget.open = true;
  summary.scrollIntoView({ block: "nearest" });
  summary.focus({ preventScroll: true });
}

for (const button of document.querySelectorAll("[data-lock-in-start-task]")) {
  button.hidden = false;
  button.addEventListener("click", () => {
    if (timer.settings.chime) void readyAudio();
    const task = { id: button.dataset.taskId, title: button.dataset.taskTitle };
    apply({ type: "start-task", task, sessionId: window.crypto?.randomUUID?.() });
    openTimer();
    showNotice(timer.task?.id === task.id ? "" : "Reset your current timer before starting a different to-do.");
  });
}

document.addEventListener("focus-now-start", ({ detail }) => {
  const { id, title, minutes } = detail ?? {};
  const sessionId = window.crypto?.randomUUID?.();
  if (sessionId) {
    if (timer.settings.chime) void readyAudio();
    apply({ type: "start-task", task: { id, title }, minutes: minutes ?? null, sessionId });
  }
  openTimer();
  if (!sessionId) {
    showNotice("Open the dashboard over HTTPS or on localhost to save a suggested session.");
  } else if (timer.pendingFocus) {
    showNotice("Save your completed focus session before starting a suggestion.");
  } else if (timer.focusRun?.id === sessionId) {
    showNotice();
  } else if (timer.status === "running" || timer.status === "paused") {
    showNotice("Finish or reset your current timer before starting a suggestion.");
  } else {
    showNotice("Refresh the suggestions and try again.");
  }
});

discardFocusButton.addEventListener("click", () => {
  const pending = timer.pendingFocus;
  if (savingFocus || !pending || !window.confirm("Discard this unsaved session and its draft bookmark?")) return;
  apply({ type: "discard-pending", sessionId: pending.id });
  showNotice(timer.pendingFocus ? "Review the next unsaved session." : "No more sessions waiting.");
  (timer.pendingFocus ? saveFocusButton : summary).focus();
});

saveFocusButton.addEventListener("click", async () => {
  if (savingFocus) return;
  const displayedId = timer.pendingFocus?.id;
  apply({ type: "tick" });
  const focus = timer.pendingFocus;
  if (!focus || displayedId !== focus.id) {
    showNotice("The pending session changed. Check Focus history before saving.");
    return;
  }
  const bookmark = bookmarks.draft(focus.id);
  savingFocus = true;
  bookmarks.setSaving(true);
  saveFocusButton.disabled = discardFocusButton.disabled = true;
  if (focusClassLink) focusClassLink.hidden = true;
  showNotice("Saving focus session…");
  try {
    const response = await fetch("/focus-sessions", {
      method: "POST",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": widget.dataset.focusCsrf },
      body: JSON.stringify({
        session_id: focus.id,
        finished_at: focus.finishedAt,
        minutes: focus.minutes,
        todo_id: focus.todoId || "",
        bookmark,
      }),
    });
    if (response.ok) {
      apply({ type: "mark-saved", sessionId: focus.id });
      if (response.headers.get("X-Focus-Bookmark") === "kept-existing") {
        showNotice("Already saved. Check the existing bookmark in Focus history.");
      } else {
        showNotice(bookmark ? "Session and bookmark saved in Priorities." : "Saved in Priorities.");
      }
      void bookmarks.refresh(timer, true);
      void refreshWeeklyGoal();
      refreshTaskEstimate(focus.todoId, response.headers.get("X-Focus-Task-Minutes"));
      document.dispatchEvent(new Event("focus-session-saved"));
      if (focusClassLink) {
        const id = encodeURIComponent(focus.id);
        focusClassLink.href = `/priorities?focus_session=${id}#focus-session-${id}`;
        focusClassLink.hidden = false;
      }
      if (widget.open) (focusClassLink || summary).focus();
    } else if (response.status === 401 || response.status === 403) {
      showNotice("Sign in again to save this focus session.");
    } else if (response.status === 400 || response.status === 413) {
      showNotice("Check the session and keep your bookmark to 180 characters or fewer.");
    } else {
      showNotice("Couldn’t save this focus session. Try again.");
    }
  } catch {
    showNotice("Couldn’t save this focus session. Try again.");
  } finally {
    savingFocus = false;
    bookmarks.setSaving(false);
    saveFocusButton.disabled = discardFocusButton.disabled = false;
  }
});

widget.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && widget.open) {
    event.preventDefault();
    widget.open = false;
    summary.focus();
  }
});
document.addEventListener("pointerdown", (event) => {
  if (widget.open && !widget.contains(event.target)) widget.open = false;
});

const sync = () => apply({ type: "tick" });
window.addEventListener("pageshow", sync);
window.addEventListener("focus", sync);
document.addEventListener("visibilitychange", sync);
window.addEventListener("storage", (event) => {
  if (event.key === storageKey || event.key === null) {
    if (event.newValue === null) timer = createTimer();
    sync();
  }
});
widget.hidden = false;
sync();
