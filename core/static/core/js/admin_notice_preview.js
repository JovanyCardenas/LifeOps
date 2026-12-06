const preview = document.querySelector("[data-admin-banner-preview]");
const severity = document.querySelector("#id_banner_level");
const banner = document.querySelector("#id_banner");

function updateBanner() {
  preview.className = "site-banner notice-" + severity.value;
  preview.textContent = banner.value.trim() || "Banner preview";
}

severity.addEventListener("change", updateBanner);
banner.addEventListener("input", updateBanner);
updateBanner();
