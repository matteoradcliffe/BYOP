const MS_PER_MINUTE = 60_000;
const FOCUS_LIMIT = 120;
const BREAK_LIMIT = 60;
const DEFAULT_SETTINGS = { focusMinutes: 25, breakMinutes: 5, chime: false };
const SESSION_ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export function createTimer() {
  return {
    phase: "focus",
    status: "idle",
    endsAt: null,
    remainingMs: null,
    task: null,
    settings: { ...DEFAULT_SETTINGS },
    focusRun: null,
    pendingFocus: null,
    queuedFocus: [],
  };
}

function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function readTask(value) {
  if (!isObject(value) || typeof value.id !== "string" || typeof value.title !== "string") return null;
  if (!value.id.trim() || !value.title.trim()) return null;
  return { id: value.id, title: value.title };
}

function validSessionId(value) {
  return typeof value === "string" && SESSION_ID.test(value);
}

function validFocusMinutes(minutes) {
  return Number.isInteger(minutes) && minutes >= 1 && minutes <= FOCUS_LIMIT;
}

function readFocusRun(value) {
  if (!isObject(value)) return null;
  const { id, minutes } = value;
  if (!validSessionId(id) || !validFocusMinutes(minutes)) return null;
  return { id, minutes };
}

function readPendingFocus(value) {
  const run = readFocusRun(value);
  if (!run) return null;
  const { finishedAt, todoId } = value;
  if (!Number.isSafeInteger(finishedAt) || finishedAt < 0) return null;
  if (todoId !== null && (typeof todoId !== "string" || !todoId.trim())) return null;
  return { ...run, finishedAt, todoId };
}

function readSettings(value) {
  if (!isObject(value)) return null;
  const { focusMinutes, breakMinutes, chime } = value;
  if (!validFocusMinutes(focusMinutes)) return null;
  if (!Number.isInteger(breakMinutes) || breakMinutes < 1 || breakMinutes > BREAK_LIMIT) return null;
  if (typeof chime !== "boolean") return null;
  return { focusMinutes, breakMinutes, chime };
}

function validClock({ phase, status, endsAt, remainingMs, task }) {
  switch (status) {
    case "idle":
      return phase === "focus" && task === null && endsAt === null && remainingMs === null;
    case "running":
    case "complete":
      return Number.isSafeInteger(endsAt) && endsAt >= 0 && remainingMs === null;
    case "paused": {
      const limit = (phase === "focus" ? FOCUS_LIMIT : BREAK_LIMIT) * MS_PER_MINUTE;
      return endsAt === null && Number.isSafeInteger(remainingMs) && remainingMs > 0 && remainingMs <= limit;
    }
    default:
      return false;
  }
}

export function restoreTimer(value) {
  if (!isObject(value)) return createTimer();
  // Recover completed sessions independently of the active clock, including v1 saves.
  const seen = new Set();
  const pending = [];
  for (const item of [value.pendingFocus, ...(Array.isArray(value.queuedFocus) ? value.queuedFocus : [])]) {
    const session = readPendingFocus(item);
    if (!session || seen.has(session.id)) continue;
    seen.add(session.id);
    pending.push(session);
  }
  const [pendingFocus = null, ...queuedFocus] = pending;
  const settings = readSettings(value.settings);
  const task = readTask(value.task);
  if ((value.phase !== "focus" && value.phase !== "break") ||
      !settings || (value.task !== null && !task) || !validClock(value)) {
    return { ...createTimer(), pendingFocus, queuedFocus };
  }
  const { phase, status, endsAt, remainingMs } = value;
  const activeFocus = phase === "focus" && (status === "running" || status === "paused");
  return {
    phase, status, endsAt, remainingMs, task, settings,
    focusRun: activeFocus && !seen.has(value.focusRun?.id) ? readFocusRun(value.focusRun) : null,
    pendingFocus, queuedFocus,
  };
}

function phaseMinutes(settings, phase) {
  return phase === "focus" ? settings.focusMinutes : settings.breakMinutes;
}

export function remainingTime(state, now) {
  switch (state.status) {
    case "running":
      return Math.max(0, state.endsAt - now);
    case "paused":
      return state.remainingMs;
    case "complete":
      return 0;
    default:
      return phaseMinutes(state.settings, state.phase) * MS_PER_MINUTE;
  }
}

function startPhase(state, phase, now, sessionId, task = state.task, minutes = phaseMinutes(state.settings, phase)) {
  return {
    ...state,
    phase,
    status: "running",
    endsAt: now + minutes * MS_PER_MINUTE,
    remainingMs: null,
    task,
    focusRun: phase === "focus" && validSessionId(sessionId) ? { id: sessionId, minutes } : null,
  };
}

function completePhase(state) {
  const completed = { ...state, status: "complete", focusRun: null };
  if (state.phase !== "focus" || !state.focusRun) return completed;
  const session = { ...state.focusRun, finishedAt: state.endsAt, todoId: state.task?.id ?? null };
  if (!state.pendingFocus) return { ...completed, pendingFocus: session };
  return { ...completed, queuedFocus: [...state.queuedFocus, session] };
}

function applySettings(state, changes) {
  if (!isObject(changes)) return state;
  const settings = readSettings({ ...state.settings, ...changes });
  if (!settings) return state;
  if (
    settings.focusMinutes === state.settings.focusMinutes &&
    settings.breakMinutes === state.settings.breakMinutes &&
    settings.chime === state.settings.chime
  ) return state;
  return { ...state, settings };
}

export function updateTimer(state, action, now) {
  if (!Number.isSafeInteger(now) || now < 0) return state;
  const current = state.status === "running" && now >= state.endsAt
    ? completePhase(state)
    : state;

  switch (action?.type) {
    case "start":
      if (current.status === "idle") return startPhase(current, "focus", now, action.sessionId);
      if (current.status !== "complete") return current;
      return startPhase(current, current.phase === "focus" ? "break" : "focus", now, action.sessionId);
    case "start-task": {
      if (current.status !== "idle" && current.status !== "complete") return current;
      // A suggested duration applies only to this run. Keep the pending save slot intact.
      if (action.minutes !== undefined && (current.pendingFocus || !validFocusMinutes(action.minutes))) return current;
      const task = readTask(action.task);
      return task ? startPhase(current, "focus", now, action.sessionId, task, action.minutes) : current;
    }
    case "pause":
      if (current.status !== "running") return current;
      return { ...current, status: "paused", endsAt: null, remainingMs: remainingTime(current, now) };
    case "resume":
      if (current.status !== "paused") return current;
      return { ...current, status: "running", endsAt: now + current.remainingMs, remainingMs: null };
    case "reset":
      if (current.status === "idle") return current;
      return { ...createTimer(), settings: current.settings, pendingFocus: current.pendingFocus,
        queuedFocus: current.queuedFocus };
    case "settings":
      return applySettings(current, action.settings);
    case "discard-pending":
    case "mark-saved": {
      if (!current.pendingFocus || current.pendingFocus.id !== action.sessionId) return current;
      const [pendingFocus = null, ...queuedFocus] = current.queuedFocus;
      return { ...current, pendingFocus, queuedFocus };
    }
    default:
      return current;
  }
}
