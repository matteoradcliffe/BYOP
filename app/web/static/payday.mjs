// Use integer cents throughout, just like the server-side estimate.
function money(cents) {
  return "$" + (cents / 100n).toLocaleString("en-US") + "." + String(cents % 100n).padStart(2, "0");
}

export function previewPurchase(raw, availableCents, days) {
  const amount = raw.trim();
  if (!amount) return { text: "Preview only. Nothing is recorded." };
  if (!/^(?:[0-9]{1,9}(?:\.[0-9]{1,2})?|\.[0-9]{1,2})$/.test(amount)) {
    return { text: "Enter a dollar amount with up to two decimal places.", invalid: true };
  }
  const [dollars, fraction = ""] = amount.split(".");
  const price = BigInt(dollars || "0") * 100n + BigInt(fraction.padEnd(2, "0"));
  const remaining = BigInt(availableCents) - price;
  if (remaining < 0n) {
    return { text: money(-remaining) + " shortfall after this purchase.", shortfall: true };
  }
  return { text: money(remaining) + " left · " + money(remaining / BigInt(days)) + "/day including today." };
}

if (typeof document !== "undefined") {
  const panel = document.querySelector("[data-payday-check]");
  if (panel) {
    const input = panel.querySelector("#payday-purchase");
    const output = panel.querySelector("#payday-preview");
    const update = () => {
      const result = previewPurchase(input.value, panel.dataset.availableCents, panel.dataset.days);
      input.setAttribute("aria-invalid", result.invalid ? "true" : "false");
      output.classList.toggle("budget-danger", Boolean(result.invalid || result.shortfall));
      output.textContent = result.text;
    };
    input.addEventListener("input", update);
    update();
    panel.hidden = false;
  }
}
