const quickTheme = document.querySelector("[data-quick-theme]");

quickTheme.addEventListener("submit", async (event) => {
  const button = event.submitter;
  if (!button) return;
  event.preventDefault();
  const status = quickTheme.querySelector("[data-theme-status]");
  const values = new FormData(quickTheme);
  values.set("theme", button.value);
  button.disabled = true;
  try {
    const response = await fetch(quickTheme.action, {
      method: "POST",
      headers: { Accept: "application/json" },
      body: values,
    });
    if (!response.ok || response.redirected) throw new Error("Theme was not saved");
    const { theme } = await response.json();
    document.documentElement.dataset.theme = theme;
    const setting = document.querySelector('input[name="theme"][type="radio"][value="' + theme + '"]');
    if (setting) setting.checked = true;
    quickTheme.querySelector(".theme-to-" + (theme === "dark" ? "light" : "dark")).focus();
    status.textContent = theme === "dark" ? "Dark mode saved." : "Light mode saved.";
  } catch {
    status.textContent = "Could not save appearance. Try again.";
  } finally {
    button.disabled = false;
  }
});
