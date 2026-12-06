const workerURL = document.currentScript?.dataset.workerUrl;
const workerRegistration = workerURL && window.isSecureContext && "serviceWorker" in navigator
  ? navigator.serviceWorker.register(workerURL).catch(() => null)
  : Promise.resolve(null);

const pushSettings = document.querySelector("[data-push-settings]");
if (pushSettings && "PushManager" in window && window.isSecureContext && "serviceWorker" in navigator) {
  const button = pushSettings.querySelector("button");
  const status = pushSettings.querySelector("[role=status]");
  const csrf = pushSettings.querySelector("[name=csrfmiddlewaretoken]").value;
  async function send(data) {
    const response = await fetch(pushSettings.dataset.pushSettings, {
      method: "POST", headers: {"Content-Type": "application/json", "X-CSRFToken": csrf},
      body: JSON.stringify(data),
    });
    if (!response.ok) throw new Error("Device registration failed.");
  }

  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const worker = await navigator.serviceWorker.ready;
      let subscription = await worker.pushManager.getSubscription();
      if (button.dataset.active === "true" && subscription) {
        await send({endpoint: subscription.endpoint, remove: true});
        await subscription.unsubscribe();
        button.dataset.active = "false";
        button.textContent = "Enable push on this device";
        status.textContent = "Browser push disabled on this device.";
      } else {
        if (!subscription) {
          const key = pushSettings.dataset.pushKey;
          const base64 = key.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(key.length / 4) * 4, "=");
          subscription = await worker.pushManager.subscribe({
            userVisibleOnly: true, applicationServerKey: Uint8Array.from(atob(base64), char => char.charCodeAt(0)),
          });
        }
        await send(subscription.toJSON());
        button.dataset.active = "true";
        button.textContent = "Disable push on this device";
        status.textContent = "Browser push enabled on this device.";
      }
    } catch {
      status.textContent = "Could not change browser push. Check this browser’s notification permission.";
    } finally {
      button.disabled = false;
    }
  });
  workerRegistration.then(async (registration) => {
    if (!registration) {
      status.textContent = "Browser push could not start on this device.";
      return;
    }
    const worker = await navigator.serviceWorker.ready;
    if (await worker.pushManager.getSubscription()) {
      button.dataset.active = "true";
      button.textContent = "Disable push on this device";
    }
    button.hidden = false;
  }).catch(() => { status.textContent = "Browser push is unavailable on this device."; });
}


const install = document.querySelector("[data-install-app]");
const installStatus = document.querySelector("[data-install-status]");
const installed = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
if (install && installStatus && installed) {
  installStatus.textContent = "LifeOps is open as an installed app.";
}
if (install && installStatus && !installed) {
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    install.hidden = false;
    install.onclick = async () => {
      install.hidden = true;
      await event.prompt();
    };
  });
  window.addEventListener("appinstalled", () => {
    install.hidden = true;
    installStatus.textContent = "LifeOps was installed.";
  });
}
