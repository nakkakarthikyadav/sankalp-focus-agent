async function request(path, body) {
  const res = await fetch(
    path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  const json = await res.json();
  if (!res.ok)
    throw Error(
      json.error || "Dashboard unavailable. Reopen it from Telegram.",
    );
  return json;
}

// The demo does not include this script or access the microphone.
async function monoSamples(blob) {
  const audio = new OfflineAudioContext(1, 1, 16000);
  const clip = await audio.decodeAudioData(await blob.arrayBuffer());
  const data = clip.getChannelData(0);
  const pcm = new DataView(new ArrayBuffer(Math.min(data.length, 480000) * 2));
  for (let i = 0; i < pcm.byteLength / 2; i++) {
    pcm.setInt16(2 * i, Math.max(-1, Math.min(1, data[i])) * 32767, true);
  }
  return pcm.buffer;
}

function recordAnswer(question) {
  const dialog = el("mic"),
    start = el("record"),
    send = el("transcribe");
  const player = el("listen"),
    info = el("mic-info");
  let recorder,
    stream,
    recording,
    clock,
    stopped = false;
  const cancel = new AbortController();
  el("mic-question").textContent = question.next;
  info.textContent = "Speak for up to 30 seconds in Telugu or English.";
  start.textContent = "Start recording";
  start.disabled = send.disabled = false;
  send.hidden = player.hidden = true;
  dialog.showModal();
  const release = () => {
    clearInterval(clock);
    start.classList.remove("active");
    stream?.getTracks().forEach((track) => track.stop());
  };
  function clearClip() {
    player.pause();
    if (player.src) URL.revokeObjectURL(player.src);
    player.removeAttribute("src");
    player.hidden = send.hidden = true;
    recording = undefined;
  }
  function stop() {
    if (recorder?.state === "recording") recorder.stop();
    release();
  }
  const leave = () => dialog.close();
  el("discard").onclick = leave;
  window.addEventListener("pagehide", leave);
  dialog.onclose = () => {
    stopped = true;
    window.removeEventListener("pagehide", leave);
    cancel.abort();
    stop();
    clearClip();
    start.onclick = send.onclick = null;
  };
  start.onclick = async () => {
    if (recorder?.state === "recording") {
      start.disabled = true;
      stop();
      return;
    }
    clearClip();
    start.disabled = true;
    info.textContent = "Waiting for microphone permission…";
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1 },
      });
      if (stopped || !dialog.open) return release();
      recorder = new MediaRecorder(stream);
      const parts = [];
      recorder.ondataavailable = (event) => parts.push(event.data);
      recorder.onstop = () => {
        if (stopped) return;
        release();
        recording = new Blob(parts, { type: recorder.mimeType });
        player.src = URL.createObjectURL(recording);
        player.hidden = send.hidden = start.disabled = false;
        info.textContent = "Listen back or record again.";
        start.textContent = "Record again";
      };
      recorder.start();
      const since = performance.now();
      start.classList.add("active");
      start.textContent = "Stop recording";
      info.textContent = "Recording · 30s left";
      clock = setInterval(() => {
        const remaining = 30 - Math.floor((performance.now() - since) / 1000);
        info.textContent = "Recording · " + remaining + "s left";
        if (remaining <= 0) stop();
      }, 250);
    } catch {
      release();
      if (!stopped)
        info.textContent =
          "Microphone unavailable. Allow access in Chrome, use /answer in Telegram, or type instead.";
    } finally {
      if (!stopped) start.disabled = false;
    }
  };
  send.onclick = async () => {
    send.disabled = start.disabled = true;
    player.pause();
    info.textContent = "Transcribing with Saaras…";
    try {
      const body = await monoSamples(recording);
      const res = await fetch("transcribe", {
        method: "POST",
        body,
        signal: cancel.signal,
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Question": question.key,
        },
      });
      const result = await res.json();
      if (stopped || question.key !== sheet.key) return;
      if (!res.ok) {
        info.textContent = result.error || "Unable to transcribe.";
        return;
      }
      const next = [input.value.trim(), result.text].filter(Boolean).join(" ");
      if (next.length > 3000) {
        info.textContent = "Answer too long. Shorten your draft or recording.";
        return;
      }
      input.value = next;
      editor(false);
      leave();
      input.focus();
    } catch {
      if (!stopped)
        info.textContent =
          "Unable to read the audio. Please try again or type your answer.";
    } finally {
      if (!stopped) send.disabled = start.disabled = false;
    }
  };
}
