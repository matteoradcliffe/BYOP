"use strict";

const layoutStatus = document.querySelector("[data-customize-status]");

function enableOrdering(list) {
  let dragged = null;
  let indicator = null;

  function updateButtons() {
    for (const item of list.children) {
      item.querySelector('[data-move="up"]').setAttribute("aria-disabled", String(!item.previousElementSibling));
      item.querySelector('[data-move="down"]').setAttribute("aria-disabled", String(!item.nextElementSibling));
    }
  }

  function moveItem(item, next, button) {
    if (item === next || item.nextElementSibling === next) return;
    list.insertBefore(item, next);
    updateButtons();
    button?.focus();
    const position = Array.from(list.children).indexOf(item) + 1;
    layoutStatus.textContent = `${item.dataset.itemLabel} moved to position ${position} of ${list.children.length}.`;
  }

  function dropPosition(event) {
    const item = event.target.closest("[data-customize-item]");
    if (!dragged || !item || item === dragged || item.parentElement !== list) return null;
    const bounds = item.getBoundingClientRect();
    return { item, after: event.clientY > bounds.top + bounds.height / 2 };
  }

  function clearIndicator() {
    indicator?.removeAttribute("data-drop-position");
    indicator = null;
  }

  function finishDragging() {
    dragged?.removeAttribute("data-dragging");
    dragged = null;
    clearIndicator();
  }

  for (const item of list.children) {
    const handle = item.querySelector("[data-customize-handle]");
    handle.hidden = false;
    item.querySelector("[data-customize-moves]").hidden = false;
  }
  updateButtons();

  list.addEventListener("click", (event) => {
    const button = event.target.closest("[data-move]");
    if (!button || button.getAttribute("aria-disabled") === "true") return;
    const item = button.closest("[data-customize-item]");
    const next = button.dataset.move === "up" ? item.previousElementSibling : item.nextElementSibling.nextElementSibling;
    moveItem(item, next, button);
  });

  list.addEventListener("dragstart", (event) => {
    if (!event.target.closest("[data-customize-handle]")) return;
    dragged = event.target.closest("[data-customize-item]");
    dragged.setAttribute("data-dragging", "");
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", dragged.dataset.itemLabel);
  });

  list.addEventListener("dragover", (event) => {
    clearIndicator();
    const placement = dropPosition(event);
    if (!placement) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    indicator = placement.item;
    indicator.setAttribute("data-drop-position", placement.after ? "after" : "before");
  });

  list.addEventListener("dragleave", (event) => {
    if (!event.relatedTarget || !list.contains(event.relatedTarget)) clearIndicator();
  });

  list.addEventListener("drop", (event) => {
    const placement = dropPosition(event);
    if (placement) {
      event.preventDefault();
      moveItem(dragged, placement.after ? placement.item.nextElementSibling : placement.item);
    }
    finishDragging();
  });
  list.addEventListener("dragend", finishDragging);
}

document.querySelectorAll("[data-customize-list]").forEach(enableOrdering);
