const capture = document.querySelector("[data-capture]");
const kind = capture.elements.namedItem("kind");
const scope = capture.elements.namedItem("household");
const amount = capture.elements.namedItem("amount");
const category = capture.elements.namedItem("category");

function updateCapture() {
  const expense = kind.value === "expense";
  for (const group of capture.querySelectorAll("[data-kind]")) {
    group.hidden = group.dataset.kind !== kind.value;
  }
  const personalOnly = ["recipe", "receipt"].includes(kind.value);
  scope.closest("[data-scope]").hidden = personalOnly;
  scope.disabled = personalOnly;
  amount.closest("[data-capture-field]").hidden = !expense;
  category.closest("[data-capture-field]").hidden = !(expense && !scope.value);
}

capture.addEventListener("change", updateCapture);
updateCapture();
