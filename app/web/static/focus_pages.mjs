// Keep the active timer, pending class link and keyboard focus in the shared toolbar.
const notice = document.querySelector("[data-focus-refresh]");
let latest = 0;

document.addEventListener("change", (event) => {
  if (event.target.id !== "planner-calendar") return;
  for (const link of document.querySelectorAll(".planner-durations a, [data-recalculate]")) {
    const url = new URL(link.href);
    url.searchParams.set("calendar", event.target.value);
    link.href = url.href;
  }
});

document.addEventListener("focus-session-saved", async () => {
  const ticket = ++latest;
  const page = document.querySelector("[data-focus-page]");
  const url = new URL(page.querySelector("[data-recalculate]")?.href || window.location.href);
  notice.textContent = "Updating focus totals…";
  page.setAttribute("aria-busy", "true");
  try {
    const response = await fetch(url, { mode: "same-origin", cache: "no-store", redirect: "error" });
    if (!response.ok) throw new Error();
    const html = new DOMParser().parseFromString(await response.text(), "text/html");
    const updated = html.querySelector("[data-focus-page]");
    if (!updated) throw new Error();
    if (ticket !== latest) return;
    for (const row of page.querySelectorAll("details[open][id]")) {
      const match = html.getElementById(row.id);
      if (match) match.open = true;
    }
    page.replaceWith(updated);
    notice.textContent = "";
  } catch {
    if (ticket !== latest) return;
    page.removeAttribute("aria-busy");
    notice.textContent = "Session saved. Reload this page to see updated focus totals.";
  }
});
