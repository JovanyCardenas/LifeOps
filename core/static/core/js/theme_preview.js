for (const option of document.querySelectorAll('input[name="theme"]')) {
  option.addEventListener("change", () => {
    document.documentElement.dataset.theme = option.value;
  });
}
