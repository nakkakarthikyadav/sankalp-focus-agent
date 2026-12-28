// Standalone sample only. No credentials, remote requests or real student files.
const storeName = "sankalp-physics-demo-v1";
const now = () => Math.floor(Date.now() / 1000);
function fresh() {
  const created = now();
  const questions = sampleData.questions.map((prompt) => ({
    prompt,
    answer: "",
  }));
  return {
    demo: true,
    timer: { end: created + 1500, nudges: 0, returns: 0 },
    sheet: {
      created,
      questions,
      done: 0,
      total: questions.length,
      next: questions[0].prompt,
      title: "Newton’s laws of motion",
      key: crypto.getRandomValues(new Uint32Array(1))[0] + "-0",
      coach: "Anna",
      greeting: sampleData.coaches.Anna,
      first: null,
    },
  };
}
function latest() {
  try {
    const stored = JSON.parse(localStorage.getItem(storeName));
    if (stored?.sheet && stored.demo) return stored;
  } catch {}
  return null;
}
let local = latest() || fresh();
function persist() {
  try {
    localStorage.setItem(storeName, JSON.stringify(local));
  } catch {
    local.temporary = true;
  }
}
persist();
async function request(path, body) {
  local = latest() || local;
  const s = local.sheet;
  if (path === "sample") local = fresh();
  if (path === "coach") {
    s.coach = body.coach;
    s.greeting = sampleData.coaches[s.coach];
  }
  if (path === "tip") return { tip: sampleData.tips[body.tip] };
  if (path === "save") {
    if (body.key !== s.key || !s.next)
      throw Error("Question changed. Please review the latest sheet.");
    s.questions[s.done++].answer = body.answer.trim();
    s.first ??= Math.max(0, now() - s.created);
    s.next = s.questions[s.done]?.prompt || "";
    s.key = s.key.split("-")[0] + "-" + s.done;
  }
  if (body) persist();
  return structuredClone(local);
}
function download(e) {
  e.preventDefault();
  const s = local.sheet;
  const lines = [
    "# " + s.title,
    "SankalpFocus · Sample worksheet · Ungraded",
    s.done + "/" + s.total + " saved",
  ];
  s.questions.forEach((q, i) => {
    lines.push(
      "## " + (i + 1) + ". " + q.prompt,
      q.answer ? "    " + q.answer.replace(/\n/g, "\n    ") : "Open",
    );
  });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([lines.join("\n\n")], { type: "text/markdown;charset=utf-8" }),
  );
  link.download = "SankalpFocus-sample.md";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
}
document
  .querySelectorAll('a[href="notes"]')
  .forEach((link) => (link.onclick = download));
