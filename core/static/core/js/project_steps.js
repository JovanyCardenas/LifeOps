const editor = document.querySelector("[data-step-editor]");
if (editor) {
  const add = editor.querySelector("[data-add-step]");
  const total = editor.elements.namedItem("steps-TOTAL_FORMS");
  const rows = editor.querySelector("[data-step-rows]");
  const template = editor.querySelector("[data-step-template]");
  add.hidden = false;
  add.addEventListener("click", () => {
    const index = Number(total.value);
    if (index >= 40) return;
    const row = template.content.cloneNode(true);
    const fieldset = row.firstElementChild;
    for (const element of row.querySelectorAll("[id], [name], [for], [aria-describedby]")) {
      for (const attribute of ["id", "name", "for", "aria-describedby"]) {
        if (element.hasAttribute(attribute)) {
          element.setAttribute(attribute, element.getAttribute(attribute).replaceAll("__prefix__", String(index)));
        }
      }
    }
    rows.append(row);
    total.value = String(index + 1);
    add.disabled = index + 1 >= 40;
    fieldset.querySelector("input").focus();
  });
  add.disabled = Number(total.value) >= 40;
}
