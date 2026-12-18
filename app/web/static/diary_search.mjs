function normalizeText(value) {
  return value.toLowerCase().normalize("NFD").replace(/(\p{Script=Latin})\p{M}+/gu, "$1");
}

export function initializeDiarySearch(page) {
  const toolbar = page.querySelector("[data-diary-search]");
  if (!toolbar) return;

  const query = toolbar.querySelector("[data-diary-query]");
  const moodFilter = toolbar.querySelector("[data-diary-mood-filter]");
  const clear = toolbar.querySelector("[data-clear-diary-search]");
  const status = toolbar.querySelector("[data-diary-search-status]");
  const entries = Array.from(page.querySelectorAll("[data-diary-entry]"), (card) => ({
    card,
    transcript: normalizeText(card.querySelector(".diary-transcript")?.textContent ?? ""),
    mood: card.dataset.diaryEntryMood || "none",
    audio: card.querySelector("audio"),
  }));

  function updateResults() {
    const terms = normalizeText(query.value).split(/\s+/).filter(Boolean);
    const mood = moodFilter.value;
    let count = 0;
    for (const entry of entries) {
      const matches = (!mood || mood === entry.mood)
        && terms.every((term) => entry.transcript.includes(term));
      entry.card.hidden = !matches;
      if (matches) count += 1;
      else if (entry.audio && !entry.audio.paused) entry.audio.pause();
    }

    clear.disabled = !query.value && !mood;
    if (status) {
      let message = "";
      if (terms.length || mood) {
        message = count > 0 ? `Showing ${count} of ${entries.length} memos.` : "No memos match these filters.";
      }
      if (status.textContent !== message) status.textContent = message;
    }
  }

  query.addEventListener("input", (event) => { if (!event.isComposing) updateResults(); });
  query.addEventListener("compositionend", updateResults);
  moodFilter.addEventListener("change", updateResults);
  clear.addEventListener("click", () => {
    query.value = "";
    moodFilter.value = "";
    updateResults();
    query.focus();
  });

  updateResults();
  toolbar.hidden = false;
}

if (typeof document !== "undefined") initializeDiarySearch(document);
