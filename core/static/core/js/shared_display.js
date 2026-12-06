let display;
let formatter;
let clock;

function tick() {
  if (!clock || !formatter) return;
  const now = new Date();
  clock.textContent = formatter.format(now);
  clock.dateTime = now.toISOString();
}

function prepareDisplay() {
  display = document.querySelector(".shared-display");
  clock = display.querySelector(".display-clock");
  if (clock) {
    try {
      formatter = new Intl.DateTimeFormat(undefined, {
        hour: "numeric", minute: "2-digit", timeZone: display.dataset.zone,
      });
    } catch {
      formatter = null;
    }
    tick();
  }
  updateFullscreen();
  for (const alert of display.querySelectorAll("[data-alert]")) {
    const button = alert.querySelector("[data-dismiss]");
    if (!button) continue;
    try {
      alert.hidden = sessionStorage.getItem(alertKey(alert)) === "1";
      button.hidden = false;
    } catch {
      button.hidden = false;
    }
  }
}

function alertKey(alert) {
  return ["lifeops-alert", display.dataset.displayId, alert.dataset.alert].join("-");
}

function updateFullscreen() {
  const button = display.querySelector("[data-fullscreen]");
  if (button && document.fullscreenEnabled) {
    button.hidden = false;
    button.textContent = document.fullscreenElement ? "Exit full screen" : "Full screen";
  }
}

document.addEventListener("click", async (event) => {
  if (event.target.closest("[data-fullscreen]")) {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch {
      // Full-screen availability is controlled by the browser.
    }
  }
  if (event.target.closest("[data-dismiss]")) {
    const alert = event.target.closest("[data-alert]");
    alert.hidden = true;
    try {
      sessionStorage.setItem(alertKey(alert), "1");
    } catch {
      // The current notice stays hidden until refresh if storage is unavailable.
    }
  }
});

document.addEventListener("fullscreenchange", updateFullscreen);
prepareDisplay();
setInterval(tick, 1000);

async function refreshDisplay() {
  try {
    const response = await fetch(location.href, { cache: "no-store", referrerPolicy: "no-referrer" });
    if (response.status === 404) {
      location.reload();
      return;
    }
    if (response.ok) {
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const updated = page.querySelector(".shared-display");
      if (updated) {
        display.replaceWith(updated);
        document.title = page.title;
        prepareDisplay();
      }
    }
  } catch {
    // Leave the most recent display visible during a temporary network loss.
  }
  setTimeout(refreshDisplay, 60000);
}

setTimeout(refreshDisplay, 60000);
