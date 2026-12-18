const board = document.querySelector("[data-habit-board]");

function validateDays(form) {
  const first = form.querySelector("[name=weekdays]");
  first.setCustomValidity(form.querySelector("[name=weekdays]:checked") ? "" : "Choose at least one day.");
}

for (const form of document.querySelectorAll(".habit-settings")) {
  form.addEventListener("change", () => validateDays(form));
}

function setCount(parent, selector, count) {
  const target = parent.querySelector(selector);
  if (target) target.textContent = String(count);
}

function setProgress(selector, count, total) {
  const bar = board.querySelector(selector);
  if (bar) {
    bar.max = total;
    bar.value = count;
  }
}

// Serialize totals across different habits, ignoring only repeat taps on the pending button.
let pending = Promise.resolve();
board?.addEventListener("submit", (event) => {
  const form = event.target;
  if (!form.matches(".habit-check-form")) return;
  event.preventDefault();
  const button = form.querySelector("button");
  if (button.hasAttribute("aria-disabled")) return;
  board.querySelector(".habit-feedback").textContent = "";
  button.setAttribute("aria-disabled", "true");
  pending = pending.then(() => saveCheck(form, button));
});

async function saveCheck(form, button) {
  const feedback = board.querySelector(".habit-feedback");
  try {
    const response = await fetch(form.action, {
      method: "POST", body: new URLSearchParams(new FormData(form)),
      mode: "same-origin", cache: "no-store", redirect: "error", headers: { Accept: "application/json" },
    });
    if (!response.ok) {
      feedback.textContent = [401, 403].includes(response.status)
        ? "Sign in again to save this check-in." : "Couldn’t save this day. Refresh to check the current schedule.";
      return;
    }
    const result = await response.json();
    if (!result.scheduled) {
      // A same-day schedule edit can remove a check-in slot once it is undone.
      window.location.reload();
      return;
    }
    form.elements.done.value = result.done ? "0" : "1";
    button.setAttribute("aria-pressed", String(result.done));
    const row = form.closest("[data-habit-row]");
    setCount(row, "[data-streak]", result.streak);
    setCount(row, "[data-best]", result.best);
    setCount(row, "[data-week-done]", result.week_done);
    setCount(row, "[data-week-total]", result.week_total);
    setCount(board, "[data-today-done]", result.today_done);
    setCount(board, "[data-today-total]", result.today_total);
    setCount(board, "[data-total-done]", result.total_done);
    setCount(board, "[data-total-planned]", result.total_planned);
    setProgress("[data-today-progress]", result.today_done, result.today_total);
    setProgress("[data-week-progress]", result.total_done, result.total_planned);
  } catch {
    feedback.textContent = "Couldn’t confirm the check-in. Try again or refresh to see its status.";
  } finally {
    button.removeAttribute("aria-disabled");
  }
}
