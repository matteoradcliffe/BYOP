// All actions also work as ordinary form posts. Only replace the changed checklist
// so the user keeps their place and any other drafts on the page.
document.addEventListener("submit", async (event) => {
  const form = event.target;
  const board = form.closest("[data-checklist]");
  const button = event.submitter;
  if (!board || !button || button.name !== "action" || event.defaultPrevented) return;
  event.preventDefault();
  if (board.hasAttribute("aria-busy")) return;
  const fields = new URLSearchParams(new FormData(form));
  fields.set("action", button.value);
  const feedback = board.querySelector(".steps-feedback");
  feedback.textContent = "";
  board.setAttribute("aria-busy", "true");
  try {
    const response = await fetch(form.getAttribute("action"), {
      method: "POST", body: fields, mode: "same-origin", cache: "no-store", redirect: "error",
      headers: { "X-Checklist-Update": "1" },
    });
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      feedback.textContent = [401, 403].includes(response.status)
        ? "Sign in again to save this change."
        : error?.message || "Couldn’t save the checklist. Refresh the page to check it.";
      if (response.status === 409 || response.status === 404) {
        const link = document.createElement("a");
        link.href = window.location.pathname + window.location.search;
        link.textContent = "Reload page";
        feedback.append(" ", link);
      }
      return;
    }
    const template = document.createElement("template");
    template.innerHTML = await response.text();
    const updated = template.content.firstElementChild;
    if (!updated || updated.dataset.checklist !== board.dataset.checklist) {
      throw new Error("Unexpected checklist response");
    }
    updateChecklist(board, updated, fields);
  } catch {
    feedback.textContent = "Couldn’t confirm this change. Refresh the page before trying again.";
  } finally {
    board.removeAttribute("aria-busy");
  }
});

function updateChecklist(board, updated, fields) {
  const action = fields.get("action");
  const stepId = fields.get("step_id");
  const draft = board.querySelector(".step-add textarea");
  const newDraft = updated.querySelector(".step-add textarea");
  if (draft && newDraft && (action !== "add" || draft.value !== fields.get("text"))) {
    newDraft.value = draft.value;
  }
  const rows = new Map(Array.from(updated.querySelectorAll("[data-step]"), row => [row.dataset.step, row]));
  for (const row of board.querySelectorAll("[data-step]")) {
    const next = rows.get(row.dataset.step);
    if (!next || (action === "rename" && stepId === row.dataset.step)) continue;
    next.querySelector(".step-options").open = row.querySelector(".step-options").open;
    next.querySelector(".step-rename input[name=text]").value = row.querySelector(".step-rename input[name=text]").value;
  }
  const refocus = board.contains(document.activeElement);
  if (board.tagName === "DETAILS") updated.open = board.open;
  board.replaceWith(updated);
  if (!refocus) return;
  const row = rows.get(stepId);
  let target;
  if (action === "add") target = newDraft;
  else if (action === "up" || action === "down") target = row?.querySelector(".step-options summary");
  else if (action === "rename") target = row?.querySelector(".step-options summary");
  else target = row?.querySelector(".step-check") || updated.querySelector(".step-check");
  (target || updated.querySelector("summary, a"))?.focus({ preventScroll: true });
}
