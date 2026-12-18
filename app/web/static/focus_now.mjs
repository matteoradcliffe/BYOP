const options = document.querySelector(".focus-options");
const notice = document.querySelector("[data-focus-refresh]");
const selector = "[data-focus-now-start]";
let checking = false;

function unchanged(url) {
  const fields = options.elements;
  const params = new URL(url, location.origin).searchParams;
  return fields.minutes.valueAsNumber === Number(params.get("minutes"))
    && fields.mode.value === params.get("mode")
    && fields.finish.checked === (params.get("finish") === "1");
}

document.addEventListener("click", async (event) => {
  const button = event.target.closest(selector);
  if (!button || checking) return;
  const panel = button.closest("[data-check-url]");
  const url = panel.dataset.checkUrl;
  if (!unchanged(url)) {
    notice.textContent = "Select Update to use your new time or filters.";
    options.querySelector("button").focus();
    return;
  }
  if (panel.getAttribute("aria-busy") === "true") return;
  checking = true;
  const buttons = panel.querySelectorAll(selector);
  for (const item of buttons) item.disabled = true;
  notice.textContent = "Checking your time and task…";
  try {
    const response = await fetch(url, { mode: "same-origin", cache: "no-store", redirect: "error" });
    if (!response.ok) throw new Error();
    const html = new DOMParser().parseFromString(await response.text(), "text/html");
    const updated = html.querySelector("[data-check-url]");
    if (!updated || updated.dataset.checkUrl !== url) throw new Error();
    if (!panel.isConnected || panel.getAttribute("aria-busy") === "true") return;
    if (!unchanged(url)) {
      notice.textContent = "Your options changed. Select Update to check again.";
      return;
    }
    const match = Array.from(updated.querySelectorAll(selector)).find(
      item => item.dataset.focusNowStart === button.dataset.focusNowStart,
    );
    if (!match) {
      panel.replaceWith(updated);
      notice.textContent = "Your time or task changed. Review the updated choices before starting.";
      notice.focus();
      return;
    }
    notice.textContent = "";
    const { taskId, taskTitle, minutes } = match.dataset;
    document.dispatchEvent(new CustomEvent("focus-now-start", {
      detail: { id: taskId, title: taskTitle, minutes: Number(minutes) },
    }));
  } catch {
    notice.textContent = "Couldn’t recheck the suggestion. Update the page and try again.";
    notice.focus();
  } finally {
    checking = false;
    for (const item of buttons) item.disabled = false;
  }
});

if (document.querySelector("[data-lock-in]:not([hidden])")) {
  document.documentElement.classList.add("focus-now-ready");
}
