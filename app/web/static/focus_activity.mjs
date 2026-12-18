const activity = document.querySelector("[data-focus-activity]");

if (activity) {
  const days = [...activity.querySelectorAll("[data-focus-activity-day]")];
  const summary = activity.querySelector("[data-focus-activity-summary]");
  const keyboardHelp = activity.querySelector("[data-focus-activity-keys]");
  const number = new Intl.NumberFormat(document.documentElement.lang || "en");
  const offsets = new Map([["ArrowLeft", -1], ["ArrowRight", 1], ["ArrowUp", -7], ["ArrowDown", 7]]);
  let selected;

  const selectDay = (day) => {
    if (selected) {
      selected.setAttribute("aria-pressed", "false");
      selected.tabIndex = -1;
    }
    selected = day;
    selected.setAttribute("aria-pressed", "true");
    selected.tabIndex = 0;
    const { dayLabel, minutes, sessions } = selected.dataset;
    const minuteLabel = `${number.format(minutes)} ${minutes === "1" ? "minute" : "minutes"}`;
    const sessionLabel = `${number.format(sessions)} ${sessions === "1" ? "session" : "sessions"}`;
    summary.textContent = `${dayLabel} · ${minuteLabel} across ${sessionLabel}`;
  };

  for (const day of days) {
    day.disabled = false;
    day.tabIndex = -1;
    day.setAttribute("aria-pressed", "false");
    day.setAttribute("aria-describedby", keyboardHelp.id);
  }
  if (days.length) {
    keyboardHelp.hidden = false;
    summary.hidden = false;
    selectDay(days.find((day) => day.getAttribute("aria-current") === "date") ?? days.at(-1));
  }

  activity.addEventListener("click", (event) => {
    const day = event.target.closest("[data-focus-activity-day]");
    if (day) selectDay(day);
  });
  activity.addEventListener("keydown", (event) => {
    const day = event.target.closest("[data-focus-activity-day]");
    const offset = offsets.get(event.key);
    if (!day || offset === undefined) return;
    event.preventDefault();
    const nextDay = days[days.indexOf(day) + offset];
    if (nextDay) {
      selectDay(nextDay);
      nextDay.focus();
    }
  });
}
