const editor = document.querySelector("[data-sidebar-editor], [data-dashboard-editor]");
const order = editor.querySelector("[data-sidebar-order]");
const help = editor.querySelector("[data-sidebar-help]");
const status = editor.querySelector("[data-sidebar-status]");
const dividerTemplate = editor.querySelector("[data-divider-template]");
const addDivider = editor.querySelector("[data-add-divider]");

let drag = null;

function labelFor(row) {
  const label = row.querySelector("[data-row-label]");
  return (label.value ?? label.textContent).trim() || "Divider";
}

function renumber() {
  [...order.children].forEach((row, index) => {
    row.querySelector(".position-input").value = index + 1;
    for (const button of row.querySelectorAll("[data-move]")) {
      button.setAttribute("aria-label", "Move " + labelFor(row) + " " + button.dataset.move);
    }
  });
}

function move(row, target, placeAfter) {
  if (placeAfter) target.after(row);
  else target.before(row);
  renumber();
  status.textContent = labelFor(row) + " moved to position " + (row.querySelector(".position-input").value) + ".";
}

function enhance(row) {
  for (const item of row.querySelectorAll("[data-grip], .widget-move, [data-remove]")) {
    item.hidden = false;
  }
  for (const fallback of row.querySelectorAll(".sidebar-number, .sidebar-remove-fallback")) {
    fallback.hidden = true;
  }
}

for (const row of order.children) enhance(row);
help.textContent = addDivider
  ? "Drag a handle or use the arrow buttons to reorder. Blank dividers appear as lines."
  : "Drag a handle or use the arrow buttons to reorder widgets.";

addDivider?.addEventListener("click", (event) => {
  event.preventDefault();
  const keys = new Set([...order.children].map((row) => row.dataset.rowKey));
  let number = 1;
  while (keys.has("divider-" + number)) number++;
  const key = "divider-" + number;
  const row = dividerTemplate.content.firstElementChild.cloneNode(true);
  row.dataset.rowKey = key;
  for (const field of row.querySelectorAll("input")) {
    field.name = field.name.replace("divider-template", key);
    if (field.name === "divider_key") field.value = key;
  }
  order.append(row);
  enhance(row);
  renumber();
  row.querySelector("[data-row-label]").focus();
  status.textContent = "Divider added.";
});

order.addEventListener("input", (event) => {
  if (event.target.matches("input[data-row-label]")) renumber();
});

order.addEventListener("click", (event) => {
  const row = event.target.closest("[data-row-key]");
  if (!row) return;
  const direction = event.target.closest("[data-move]");
  if (direction) {
    const down = direction.dataset.move === "down";
    const sibling = down ? row.nextElementSibling : row.previousElementSibling;
    if (sibling) {
      move(row, sibling, down);
      direction.focus();
    }
  }
  if (event.target.closest("[data-remove]")) {
    const next = row.nextElementSibling || row.previousElementSibling;
    row.remove();
    renumber();
    (next?.querySelector("[data-grip]") || addDivider).focus();
    status.textContent = "Divider removed.";
  }
});

order.addEventListener("pointerdown", (event) => {
  const grip = event.target.closest("[data-grip]");
  if (!grip || !event.isPrimary || event.button !== 0) return;
  const row = grip.closest("[data-row-key]");
  drag = { row, grip, pointerId: event.pointerId, target: null, after: false };
  grip.setPointerCapture(event.pointerId);
  row.classList.add("sidebar-dragging");
});

order.addEventListener("pointermove", (event) => {
  if (!drag || event.pointerId !== drag.pointerId) return;
  drag.target?.classList.remove("sidebar-drop-before", "sidebar-drop-after");
  const target = document.elementFromPoint(event.clientX, event.clientY)?.closest("[data-row-key]");
  drag.target = target && target.parentElement === order && target !== drag.row ? target : null;
  if (drag.target) {
    const bounds = drag.target.getBoundingClientRect();
    drag.after = event.clientY > bounds.top + bounds.height / 2;
    drag.target.classList.add(drag.after ? "sidebar-drop-after" : "sidebar-drop-before");
  }
  if (event.clientY < 62) window.scrollBy(0, -18);
  if (event.clientY > window.innerHeight - 55) window.scrollBy(0, 18);
});

function finishDrag(event) {
  if (!drag || event.pointerId !== drag.pointerId) return;
  const { row, target, after, grip } = drag;
  drag = null;
  target?.classList.remove("sidebar-drop-before", "sidebar-drop-after");
  row.classList.remove("sidebar-dragging");
  if (target && event.type === "pointerup") {
    move(row, target, after);
    grip.focus();
  }
}

order.addEventListener("pointerup", finishDrag);
order.addEventListener("pointercancel", finishDrag);
order.addEventListener("lostpointercapture", finishDrag);
