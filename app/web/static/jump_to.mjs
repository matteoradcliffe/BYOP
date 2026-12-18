const dialog = document.getElementById("jump-to");
const trigger = document.getElementById("jump-to-button");

if (dialog && trigger && typeof dialog.showModal === "function") {
  const search = document.getElementById("jump-to-search");
  const pages = dialog.querySelector("[data-jump-pages]");
  const pageList = pages.querySelector("ul");
  const tasks = dialog.querySelector("[data-jump-tasks]");
  const taskList = tasks.querySelector("ul");
  const status = dialog.querySelector("[data-jump-status]");
  const pageRows = [...pageList.querySelectorAll("li")].map((row) => {
    const link = row.querySelector("a");
    return { row, label: link.firstChild.textContent.trim().toLowerCase(), keywords: link.dataset.keywords || "" };
  });
  let request;
  let debounce;
  let returnFocus;

  if (/Mac|iPhone|iPad/.test(navigator.platform)) {
    trigger.querySelector("[data-jump-shortcut]").textContent = "⌘ K";
  }

  function filterPages(query) {
    const words = query.split(/\s+/);
    const matches = pageRows.filter(({ row, label, keywords }) => {
      const match = words.every((word) => `${label} ${keywords}`.includes(word));
      row.hidden = !match;
      return match;
    });
    if (query) {
      const rank = ({ label }) => label === query ? 0 : label.startsWith(query) ? 1 : 2;
      matches.sort((first, second) => rank(first) - rank(second));
    }
    for (const { row } of matches) pageList.append(row);
    pages.hidden = matches.length === 0;
  }

  function cancelSearch() {
    clearTimeout(debounce);
    request?.abort();
    request = undefined;
  }

  async function findTasks(query) {
    const controller = new AbortController();
    request = controller;
    try {
      const response = await fetch("/jump-to/tasks", {
        method: "POST",
        body: new URLSearchParams({ q: query, csrf_token: dialog.dataset.csrf }),
        signal: controller.signal,
      });
      if (!response.ok) throw new Error("Task search unavailable");
      const results = (await response.json()).tasks;
      if (request !== controller) return;
      for (const { label, href } of results) {
        if (!href.startsWith("/priorities#todo-")) continue;
        const row = document.createElement("li");
        const link = document.createElement("a");
        link.href = href;
        link.textContent = label;
        row.append(link);
        taskList.append(row);
      }
      tasks.hidden = !taskList.childElementCount;
      status.textContent = pages.hidden && tasks.hidden ? "No matching pages, actions, or open to-dos." : "";
    } catch {
      if (request === controller) status.textContent = "Open to-dos are unavailable. Search pages and actions here.";
    }
  }

  function updateResults() {
    cancelSearch();
    const query = search.value.trim();
    filterPages(query.toLowerCase());
    tasks.hidden = true;
    taskList.replaceChildren();
    status.textContent = "";
    if (query.length >= 2) {
      if (pages.hidden) status.textContent = "Searching open to-dos…";
      debounce = setTimeout(() => findTasks(query), 180);
    } else if (pages.hidden) {
      status.textContent = "Type at least two characters to search open to-dos.";
    }
  }

  function openPalette() {
    if (dialog.open || document.querySelector("dialog[open]")) return;
    returnFocus = document.activeElement;
    search.value = "";
    updateResults();
    dialog.showModal();
    search.focus();
  }

  trigger.hidden = false;
  trigger.addEventListener("click", openPalette);
  search.addEventListener("input", (event) => { if (!event.isComposing) updateResults(); });
  search.addEventListener("compositionend", updateResults);
  dialog.addEventListener("close", () => {
    cancelSearch();
    returnFocus?.focus({ preventScroll: true });
  });
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });

  document.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k") {
      if (!dialog.open && document.querySelector("dialog[open]")) return;
      event.preventDefault();
      if (dialog.open) search.focus();
      else openPalette();
    }
  });

  dialog.addEventListener("keydown", (event) => {
    if (event.key === "Escape") event.stopPropagation();
    if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const active = document.activeElement;
    const links = [...dialog.querySelectorAll("section:not([hidden]) li:not([hidden]) a")];
    if (event.key === "Enter" && active === search && links.length) {
      event.preventDefault();
      links[0].click();
      return;
    }
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const index = links.indexOf(active);
    if (!links.length || (index < 0 && active !== search)) return;
    event.preventDefault();
    if (event.key === "ArrowDown") (links[index + 1] || search).focus();
    else (index < 0 ? links.at(-1) : links[index - 1] || search).focus();
  });

  dialog.addEventListener("click", (event) => {
    if (event.target.closest("a[href]") && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) dialog.close();
  });
}
