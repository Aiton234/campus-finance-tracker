// Receipt QR scanner: decodes the QR code in the browser with jsQR (camera or photo),
// puts the text into the form and submits it. The server reads the amount and the date.
(function () {
  const box = document.getElementById("scanner");
  if (!box || typeof jsQR === "undefined") return;

  const form = document.getElementById("qr-form");
  const input = document.getElementById("qr-text");
  const status = box.querySelector(".scan-status");
  const videoBox = box.querySelector(".video-box");
  const video = document.getElementById("qr-video");
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  let stream = null;

  function found(text) {
    stop();
    input.value = text;
    form.submit();
  }

  function decode(source, width, height) {
    const scale = Math.min(1, 1600 / Math.max(width, height));
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
    const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
    const code = jsQR(img.data, img.width, img.height, { inversionAttempts: "attemptBoth" });
    return code ? code.data : null;
  }

  function stop() {
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
  }

  function tick() {
    if (!stream) return;
    if (video.readyState === video.HAVE_ENOUGH_DATA) {
      const text = decode(video, video.videoWidth, video.videoHeight);
      if (text) return found(text);
    }
    requestAnimationFrame(tick);
  }

  document.getElementById("start-camera").addEventListener("click", async () => {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      status.textContent = box.dataset.noCamera;
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
    } catch (e) {
      status.textContent = box.dataset.noCamera;
      return;
    }
    video.srcObject = stream;
    videoBox.hidden = false;
    status.textContent = "";
    await video.play();
    requestAnimationFrame(tick);
  });

  document.getElementById("qr-file").addEventListener("change", async (event) => {
    const file = event.target.files[0];
    if (!file) return;
    try {
      const bitmap = await createImageBitmap(file);
      const text = decode(bitmap, bitmap.width, bitmap.height);
      if (text) return found(text);
    } catch (e) { /* unreadable image: same message as "no code" */ }
    status.textContent = box.dataset.notFound;
  });

  window.addEventListener("pagehide", stop);
})();
