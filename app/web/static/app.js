"use strict";

const mobileMenu = document.querySelector(".mobile-menu");
if (mobileMenu) {
  const sidebar = mobileMenu.closest(".sidebar");
  mobileMenu.hidden = false;
  const setMenuOpen = (open) => {
    sidebar.toggleAttribute("data-menu-collapsed", !open);
    mobileMenu.setAttribute("aria-expanded", String(open));
  };
  setMenuOpen(false);
  mobileMenu.addEventListener("click", () => {
    setMenuOpen(mobileMenu.getAttribute("aria-expanded") !== "true");
  });
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-confirm]");
  if (button && !window.confirm(button.dataset.confirm)) {
    event.preventDefault();
  }
});

// Close revealed plan sections when leaving or restoring the page.
function hidePrivatePlans() {
  if (document.querySelector(".plan-private-reveal")) {
    document.querySelectorAll(".plan-editor > details").forEach((editor) => { editor.open = false; });
  }
  document.querySelectorAll(".plan-private-reveal, .plan-section-reveal").forEach((details) => {
    details.open = false;
    details.querySelectorAll("details").forEach((editor) => { editor.open = false; });
  });
}
window.addEventListener("pagehide", hidePrivatePlans);
window.addEventListener("pageshow", hidePrivatePlans);

const planPositionKey = "personal-ops:plan-save-position";
document.querySelectorAll("[data-plan-editor]").forEach((form) => {
  form.addEventListener("submit", () => {
    const textarea = form.querySelector("textarea");
    const position = {
      id: form.dataset.planEditor,
      top: form.getBoundingClientRect().top,
      scroll: textarea.scrollTop,
      start: textarea.selectionStart,
      end: textarea.selectionEnd,
    };
    try {
      sessionStorage.setItem(planPositionKey, JSON.stringify(position));
    } catch {
      // The redirect still returns to the section when storage is unavailable.
    }
  });
});

window.addEventListener("pageshow", (event) => {
  let position;
  try {
    position = JSON.parse(sessionStorage.getItem(planPositionKey));
    sessionStorage.removeItem(planPositionKey);
  } catch {
    return;
  }
  if (event.persisted || !position || location.hash !== `#${position.id}`) return;
  if (!["Plan saved", "Section saved"].includes(new URLSearchParams(location.search).get("message"))) return;

  const form = document.getElementById(position.id)?.querySelector("[data-plan-editor]");
  if (!form) return;
  const editor = form.closest("details");
  const reveal = editor.parentElement.closest(".plan-private-reveal, .plan-section-reveal");
  if (reveal) reveal.open = true;
  editor.open = true;
  const textarea = form.querySelector("textarea");
  textarea.setSelectionRange(position.start, position.end);
  textarea.scrollTop = position.scroll;
  form.querySelector("[data-plan-saved]").textContent = "Saved";
  requestAnimationFrame(() => {
    window.scrollBy({ top: form.getBoundingClientRect().top - position.top, behavior: "instant" });
  });
});

document.querySelectorAll(".todo-create, .todo-edit").forEach((form) => {
  const typedDate = form.querySelector("[data-typed-date]");
  const picker = form.querySelector("[data-date-picker]");
  picker.addEventListener("change", () => {
    typedDate.value = picker.value;
    typedDate.dispatchEvent(new Event("input", { bubbles: true }));
  });
  typedDate.addEventListener("input", () => {
    const value = typedDate.value.trim();
    const american = value.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
    picker.value = american
      ? `${american[3]}-${american[1].padStart(2, "0")}-${american[2].padStart(2, "0")}`
      : value;
  });
});

document.querySelectorAll("[data-todo-reminder]").forEach((field) => {
  const choice = field.querySelector("[data-reminder-choice]");
  const custom = field.querySelector("[data-custom-reminder]");
  const updateReminder = () => {
    custom.hidden = choice.value !== "custom";
    custom.querySelectorAll("input").forEach((input) => {
      input.disabled = custom.hidden;
      input.required = !custom.hidden;
    });
  };
  choice.addEventListener("change", updateReminder);
  field.addEventListener("invalid", () => {
    field.closest("details")?.setAttribute("open", "");
  }, true);
  updateReminder();
});
