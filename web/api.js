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
