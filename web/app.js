"use strict";
const el = (id) => document.getElementById(id);
const input = el("answer");
const english = {
  Anna: "Come on, let’s work through one question together.",
  Calm: "Take a slow breath. One small step is enough.",
  Strict: "One question now. Write the first sentence in two minutes.",
};
let sheet,
  timer,
  demo,
  review = false,
  busy = false,
  serial = 0,
  toastId;
const pad = (n) => String(n).padStart(2, "0");
function toast(message) {
  el("notice").textContent = message;
  el("notice").hidden = false;
  clearTimeout(toastId);
  toastId = setTimeout(() => (el("notice").hidden = true), 4000);
}
function tick() {
  const left = timer
    ? Math.max(0, timer.end - Math.floor(Date.now() / 1000))
    : null;
  el("clock").textContent =
    left === null ? "—:—" : pad(Math.floor(left / 60)) + ":" + pad(left % 60);
  el("label").textContent =
    left === null
      ? "No active sprint"
      : left
        ? "Focus sprint"
        : "Sprint finished";
  el("metrics").textContent =
    timer?.pending && left
      ? "Back on task · Save an answer to see your time"
      : timer?.recovery != null
      ? "Return to save · " + timer.recovery + "s · " + timer.recoveries + " completed"
      : timer
        ? timer.nudges + " nudges   ·   " + timer.returns + " return requests"
        : "Start a sprint in Telegram";
}
function make(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}
function plan() {
  el("list").replaceChildren();
  sheet.questions.forEach((q, i) => {
    const row = make("div", "");
    row.className =
      "item" + (q.answer ? " done" : i === sheet.done ? " active" : "");
    row.append(make("b", q.answer ? "✓" : i + 1));
    if (q.answer) {
      const details = make("details", "");
      details.append(make("summary", q.prompt), make("p", q.answer));
      row.append(details);
    } else row.append(make("span", q.prompt));
    el("list").append(row);
  });
}
function editor(preview) {
  review = preview;
  input.readOnly = review;
  el("save").disabled = busy || !input.value.trim();
  el("save").textContent = review ? "Confirm & save ✓" : "Review answer";
  el("voiceLabel").textContent = review
    ? "Edit answer"
    : demo
      ? "Try sample transcript"
      : "Answer by voice";
  el("voice").querySelector("svg").style.display = review ? "none" : "";
  el("help").hidden = !review;
  el("help").textContent = review
    ? "Check the wording. Only confirmed answers go into your sheet."
    : "";
}
function render(response) {
  const changed = sheet?.key !== response.sheet?.key;
  ({ sheet, timer, demo } = response);
  el("empty").hidden = Boolean(sheet);
  el("room").hidden = el("export").hidden = !sheet;
  el("reset").hidden = !demo;
  el("status").textContent = demo
    ? response.temporary
      ? "Temporary sample · Download before leaving"
      : "Local sample · No API calls"
    : "Private · Synced with Telegram";
  if (!sheet) return;
  tick();
  el("coach").value = sheet.coach;
  el("greeting").textContent = sheet.greeting;
  el("english").textContent = english[sheet.coach];
  renderChoice();
  if (!changed) return;
  if (el("interruption").open) el("interruption").close("stale");
  el("nudge").hidden = !Boolean(response.practice && sheet.next);
  currentTip = "";
  hintSerial++;
  el("remember").hidden = true;
  if (el("mic").open) {
    el("mic").close();
    toast("The question changed. Recording cancelled.");
  }
  if (input.value && !busy)
    toast("Your worksheet changed in Telegram. Showing the latest question.");
  input.value = "";
  editor(false);
  el("mode").textContent = demo
    ? "Study room  /  Sample worksheet"
    : "Study room  /  Assignment";
  el("title").textContent = sheet.title;
  el("due").textContent = sheet.due ? "Due · " + sheet.due : "";
  el("number").textContent = sheet.next
    ? "Question " + pad(sheet.done + 1) + " of " + pad(sheet.total)
    : "Worksheet complete";
  el("question").textContent =
    sheet.next || "All answers saved. Ready to review?";
  el("count").textContent = sheet.done + " / " + sheet.total + " saved";
  el("progress").max = sheet.total;
  el("progress").value = sheet.done;
  el("editor").hidden = el("rescue").hidden = !sheet.next;
  el("finish").hidden = Boolean(sheet.next);
  el("tools").hidden = true;
  el("rescue").setAttribute("aria-expanded", "false");
  el("rescue").querySelector("span").textContent = "+";
  el("tip").textContent = "";
  el("first").textContent =
    sheet.first === null
      ? "Save an answer to track your first step."
      : "First answer saved " +
        Math.floor(sheet.first / 60) +
        "m " +
        (sheet.first % 60) +
        "s after import";
  plan();
}
async function sync(path = "state", body, message) {
  if (busy) return;
  const order = ++serial;
  if (body) busy = true;
  try {
    const result = await request(path, body);
    if (serial !== order) return;
    render(result);
    if (message) toast(message);
  } catch (err) {
    el("status").textContent = "Connection interrupted";
    if (body || !sheet) toast(err.message);
  } finally {
    if (body) busy = false;
  }
}
el("reset").onclick = () => {
  if (
    confirm("Start a fresh sample? The current sample will no longer be shown.")
  )
    sync("sample", {});
};
el("coach").onchange = (e) => sync("coach", { coach: e.target.value });
el("rescue").onclick = () => {
  el("tools").hidden = !el("tools").hidden;
  el("rescue").setAttribute("aria-expanded", String(!el("tools").hidden));
  el("rescue").querySelector("span").textContent = el("tools").hidden ? "+" : "−";
};
let currentTip = "", hintSerial = 0;
const tipButtons = Array.from(document.querySelectorAll("[data-tip]"));
function renderChoice() {
  el("remembered").hidden = !sheet.preferred;
  el("remember").hidden = !currentTip || sheet.preferred === currentTip;
  const panel = document.querySelector(".choices");
  const first = tipButtons.find(b => b.dataset.tip === sheet.preferred);
  if (panel.dataset.choice !== (sheet.preferred || "")) {
    panel.dataset.choice = sheet.preferred || "";
    panel.replaceChildren(...tipButtons);
    if (first) panel.prepend(first);
  }
}
tipButtons.forEach((b) => {
  b.onclick = async () => {
    const key = sheet.key, order = ++hintSerial;
    const tip = b.dataset.tip;
    currentTip = "";
    renderChoice();
    el("tip").textContent = "Finding a starting point…";
    try {
      const result = await request("tip", {tip, key});
      if (key !== sheet.key || order !== hintSerial) return;
      currentTip = tip;
      el("tip").lang = tip === "translate" ? "te" : "en";
      el("tip").textContent = result.tip;
      renderChoice();
    } catch (err) {
      if (order === hintSerial) el("tip").textContent = err.message;
    }
  };
});
el("remember").onclick = () => {
  if (currentTip) sync("prefer", {key: sheet.key, tip: currentTip}, "Saved for next time.");
};
el("forget").onclick = () => sync("prefer", {key: sheet.key, tip: ""}, "Preference cleared.");
el("nudge").onclick = () => {
  if (!timer || timer.end <= Date.now()/1000) return toast("Start a new sample to try a nudge.");
  const modal = el("interruption");
  modal.returnValue = "ignore";
  modal.dataset.question = sheet.key;
  el("resume-at").textContent = "Waiting for you · " + sheet.next;
  modal.showModal();
};
el("interruption").onclose = async (e) => {
  const choice = e.target.returnValue;
  const key = e.target.dataset.question;
  if (choice === "stale" || key !== sheet.key) return;
  const msg = choice === "return" ? "You’re back. Confirm an answer to finish the return."
    : choice === "study" ? "Lesson marked as study." : "Nudge dismissed.";
  await sync("practice", {choice, key}, msg);
  if (choice === "return" && key === sheet.key) input.focus();
};
input.oninput = () => editor(false);
el("save").onclick = () => {
  if (!review) return editor(true);
  sync(
    "save",
    { answer: input.value, key: sheet.key },
    "Answer saved to your study sheet.",
  );
};
el("voice").onclick = () => {
  if (review) {
    editor(false);
    input.focus();
    return;
  }
  if (!demo) return recordAnswer(sheet);
  if (input.value && !confirm("Replace your draft with an example transcript?"))
    return;
  input.value = [
    "Net force zero ayithe, an object stays at rest or keeps moving at constant velocity.",
    "Bus sudden ga aagithe, inertia keeps our upper body moving forward.",
    "Acceleration = force / mass = 10 / 2 = 5 m/s².",
    "Walking lo, we push the ground backward and it pushes us forward.",
    "Same force, double mass means half the acceleration.",
  ][sheet.done];
  editor(false);
  el("help").hidden = false;
  el("help").textContent =
    "Example only. The live Telegram bot uses Saaras to transcribe your own voice.";
};
sync();
setInterval(() => {
  if (!document.hidden) sync();
}, 2200);
setInterval(tick, 1000);
