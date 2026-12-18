// Bookmark drafts belong to one completed session. Keep them out of the
// timer state, which is shared through localStorage across dashboard tabs.
export function createFocusBookmarks(widget, request = fetch) {
  const panel = widget.querySelector("[data-focus-resume]");
  const heading = panel.querySelector("[data-focus-resume-label]");
  const content = panel.querySelector("[data-focus-resume-text]");
  const field = widget.querySelector("[data-focus-bookmark-field]");
  const input = field.querySelector("[data-focus-bookmark]");
  const hint = field.querySelector("[data-focus-bookmark-hint]");
  let draftId = null;
  let activeTask = null;
  let sequence = 0;

  async function refresh(timer, force = false) {
    const active = widget.open && timer.phase === "focus" && ["running", "paused"].includes(timer.status);
    const taskId = active ? timer.task?.id || null : null;
    if (!force && taskId === activeTask) return;
    const ticket = ++sequence;
    activeTask = taskId;
    panel.hidden = true;
    content.textContent = "";
    if (!taskId) return;
    try {
      const response = await request("/focus-resume/" + encodeURIComponent(taskId), {
        mode: "same-origin", cache: "no-store", redirect: "error",
      });
      if (!response.ok) return;
      const { bookmark, next_step: step } = await response.json();
      if (ticket !== sequence || !widget.open || !(bookmark || step)) return;
      heading.textContent = bookmark ? "Pick up here" : "Next checklist step";
      content.textContent = bookmark || step;
      panel.hidden = false;
    } catch {
      // An unavailable prompt must never interrupt the timer.
    }
  }

  function render(timer) {
    const pending = timer.pendingFocus;
    const nextId = pending?.id || null;
    if (draftId !== nextId) {
      draftId = nextId;
      input.value = "";
      field.hidden = !pending;
      hint.textContent = pending?.todoId
        ? "Save with this session to see it next time you start the task."
        : "Saved in Focus history with this session.";
    }
    void refresh(timer);
  }

  return {
    render,
    refresh,
    draft: (id) => id === draftId ? input.value.trim() : "",
    setSaving: (saving) => { input.disabled = saving; },
  };
}
