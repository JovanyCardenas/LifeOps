const copy = document.querySelector("[data-copy-display]");
const link = document.getElementById("share-url");
const feedback = document.querySelector("[data-copy-feedback]");

copy.hidden = false;
copy.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(link.value);
    feedback.textContent = "Link copied.";
  } catch {
    link.focus();
    link.select();
    feedback.textContent = "Link selected. Copy it from the field.";
  }
});
