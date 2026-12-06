const sidebar = document.getElementById("workspace-sidebar");
const toggle = document.querySelector("[data-sidebar-toggle]");
const scrim = document.querySelector("[data-sidebar-scrim]");
const closeButton = sidebar.querySelector("[data-sidebar-close]");
const mobile = matchMedia("(max-width: 760px)");
const workspace = sidebar.dataset.sidebarScope;
const prefix = "lifeops-sidebar:" + sidebar.dataset.sidebarAccount + ":" + (workspace ? workspace + ":" : "");
let desktopHidden = readPreference("hidden");
let mobileOpen = false;

function readPreference(key) {
  try {
    return localStorage.getItem(prefix + key) === "1";
  } catch {
    return false;
  }
}

function savePreference(key, value) {
  try {
    localStorage.setItem(prefix + key, value ? "1" : "0");
  } catch {
    // The current page can still be adjusted without storage.
  }
}

function renderSidebar() {
  const shown = mobile.matches ? mobileOpen : !desktopHidden;
  const label = shown ? "Hide sidebar" : "Show sidebar";
  document.body.classList.toggle("sidebar-hidden", !mobile.matches && desktopHidden);
  document.body.classList.toggle("nav-open", mobile.matches && mobileOpen);
  sidebar.inert = !shown;
  scrim.hidden = !mobile.matches || !mobileOpen;
  closeButton.hidden = scrim.hidden;
  toggle.setAttribute("aria-expanded", String(shown));
  toggle.setAttribute("aria-label", label);
  toggle.title = label;
}

function closeMobileSidebar() {
  mobileOpen = false;
  renderSidebar();
  toggle.focus();
}

toggle.hidden = false;
toggle.addEventListener("click", () => {
  if (mobile.matches) {
    mobileOpen = !mobileOpen;
  } else {
    desktopHidden = !desktopHidden;
    savePreference("hidden", desktopHidden);
  }
  renderSidebar();
  if (mobile.matches && mobileOpen) closeButton.focus();
});
scrim.addEventListener("click", closeMobileSidebar);
closeButton.addEventListener("click", closeMobileSidebar);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && mobile.matches && mobileOpen) closeMobileSidebar();
});
mobile.addEventListener("change", () => {
  mobileOpen = false;
  renderSidebar();
});
renderSidebar();

for (const group of sidebar.querySelectorAll("[data-sidebar-group]")) {
  const key = "group:" + group.dataset.sidebarGroup;
  group.open = !readPreference(key);
  group.addEventListener("toggle", () => savePreference(key, !group.open));
}
