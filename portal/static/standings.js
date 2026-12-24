// Update just the results, leaving navigation and the confirmation message in place.
const results = document.querySelector("#rank-results");
async function refresh() {
  if (document.hidden) return;
  try {
    const response = await fetch(location.pathname, {cache: "no-store"});
    if (!response.ok) return;
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const next = page.querySelector("#rank-results");
    if (next && !next.isEqualNode(results)) results.replaceChildren(...next.childNodes);
  } catch {
    // Keep the last standings while offline.
  }
}
setInterval(refresh, 30000);
document.addEventListener("visibilitychange", refresh);
