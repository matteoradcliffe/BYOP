const banner = document.querySelector("[data-calendar-reconnect]");

if (banner) {
  const heading = banner.querySelector("[data-calendar-reconnect-heading]");
  const system = document.getElementById("calendar-connection");
  let timer;
  let refreshing = false;

  function show(reconnect) {
    const read = reconnect.includes("read");
    const edit = reconnect.includes("edit");
    const needsReconnect = read || edit;
    const title = edit && !read ? "Reconnect Google Calendar editing." : "Reconnect Google Calendar.";
    if (heading.textContent !== title) heading.textContent = title;
    banner.hidden = !needsReconnect;

    if (system) {
      system.querySelector("[data-calendar-read-steps]").hidden = !read;
      system.querySelector("[data-calendar-edit-steps]").hidden = !edit;
      system.querySelector("[data-calendar-repair]").hidden = !needsReconnect;
      system.querySelector("[data-calendar-no-alert]").hidden = needsReconnect;
    }
  }

  async function refresh() {
    if (document.hidden || refreshing) return;
    refreshing = true;
    try {
      const response = await fetch("/system/calendar-connection", { redirect: "error", cache: "no-store" });
      if (response.ok) {
        const { reconnect } = await response.json();
        if (Array.isArray(reconnect)) show(reconnect);
      }
    } catch {
      // Keep the last result if the dashboard is temporarily unreachable.
    } finally {
      refreshing = false;
    }
  }

  function pollWhileVisible() {
    clearInterval(timer);
    if (!document.hidden) {
      refresh();
      timer = setInterval(refresh, 60_000);
    }
  }

  document.addEventListener("visibilitychange", pollWhileVisible);
  pollWhileVisible();
}
