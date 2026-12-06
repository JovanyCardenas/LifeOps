const video = document.querySelector("[data-pantry-video]");
const startScan = document.querySelector("[data-start-scan]");
const stopScan = document.querySelector("[data-stop-scan]");
const scanStatus = document.querySelector("[data-scan-status]");
const queue = document.getElementById("id_codes");
let camera;
let active = false;
let last = "";
let seenAt = 0;

function stopCamera() {
  active = false;
  camera?.stop();
  camera = null;
  video.hidden = true;
  startScan.hidden = false;
  stopScan.hidden = true;
  last = "";
}

if (video && window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.ZXingBrowser) {
  startScan.hidden = false;
  startScan.addEventListener("click", async () => {
    startScan.hidden = true;
    active = true;
    try {
      const reader = new window.ZXingBrowser.BrowserMultiFormatReader();
      video.hidden = false;
      camera = await reader.decodeFromConstraints(
        {audio: false, video: {facingMode: {ideal: "environment"}}}, video, (result) => {
          if (!active || !result) return;
          const now = performance.now();
          const code = result.getText().trim();
          const duplicate = code === last && now - seenAt < 1000;
          last = code;
          seenAt = now;
          if (duplicate || !/^(?:[0-9]{8}|[0-9]{12,14})$/.test(code)) return;
          const lines = queue.value.trim().split(/\s+/).filter(Boolean);
          if (lines.length >= 100) {
            stopCamera();
            scanStatus.textContent = "Batch limit reached. Review your scanned items.";
            return;
          }
          queue.value = [...lines, code].join("\n");
          scanStatus.textContent = "Scanned " + code + " · " + (lines.length + 1) + " packages";
        },
      );
      if (!active) camera.stop();
      else stopScan.hidden = false;
    } catch {
      stopCamera();
      scanStatus.textContent = "Could not start the camera. Check your permissions or enter codes manually.";
    }
  });
  stopScan.addEventListener("click", () => {
    stopCamera();
    scanStatus.textContent = "Camera stopped. Your scan queue is ready to review.";
  });
  window.addEventListener("pagehide", stopCamera);
}
