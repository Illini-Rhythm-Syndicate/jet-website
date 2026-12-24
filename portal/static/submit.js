const form = document.querySelector("#scores");
const player = form.querySelector('[name="name"]');
const verified = form.querySelector('[name="verified"]');
const confirmButton = form.querySelector(".primary-action");
const error = document.querySelector("#submit-error");
const dialog = document.querySelector("#photo-dialog");
const cards = [...form.querySelectorAll(".chart")].map(element => ({
  element,
  input: element.querySelector('[type="file"]'),
  photo: element.querySelector(".photo-id"),
  preview: element.querySelector(".thumbnail"),
  discard: element.querySelector(".discard"),
  achievement: element.querySelector(".achievement"),
  dx: element.querySelector(".dx"),
  status: element.querySelector(".chart-status"),
  busy: false,
}));

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST", body,
    headers: {"X-CSRF-Token": form.elements.csrf.value},
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Please reload and try again.");
  return result;
}

function showCard(card, data) {
  card.data = data;
  card.photo.value = data.photo || "";
  card.element.classList.toggle("has-photo", !!data.photo);
  card.element.querySelector(".choose-photo span").textContent = data.photo ? "Replace" : "Add photo";
  card.preview.hidden = !data.photo;
  if (data.photo) card.preview.querySelector("img").src = data.url;
  else card.preview.querySelector("img").removeAttribute("src");
  card.discard.hidden = !data.draft;
  card.discard.textContent = data.best != null ? "Undo" : "Remove";
  card.achievement.value = data.achievement ?? "";
  card.dx.value = data.dx ?? "";
  card.achievement.disabled = card.dx.disabled = !data.draft;
}

function review(card) {
  if (card.busy || !card.photo.value) return null;
  const percent = card.achievement.value.trim().replace(/%$/, "").trim();
  const points = card.dx.value.trim();
  const units = Math.round(Number(percent) * 10000);
  const dx = Number(points.replace(",", ""));
  const max = Number(card.dx.dataset.max);
  const validPercent = /^\d{1,3}(\.\d{1,4})?$/.test(percent) && units <= 1010000;
  const validDX = /^(\d{1,4}|\d,\d{3})$/.test(points) && dx <= max;
  card.achievement.setCustomValidity(validPercent ? "" : "Enter 0–101 with up to four decimals.");
  card.dx.setCustomValidity(validDX ? "" : `Enter a whole number from 0 to ${max}.`);
  const {best, best_dx: bestDX, draft, warning} = card.data;
  let message = draft ? warning : "Current best";
  if (!validPercent && percent) message = card.achievement.validationMessage;
  else if (!validDX && points) message = card.dx.validationMessage;
  else if (validPercent && validDX && (!card.data.achievement || card.data.dx === "")) message = "";
  const keep = best != null && (best > units || (best === units && bestDX >= dx));
  if (draft && keep && validPercent && validDX) {
    message = `Keeping your best: ${(best / 10000).toFixed(4)}% · ${bestDX.toLocaleString("en-US")} DX.`;
  }
  card.status.textContent = message || "";
  card.status.classList.toggle("warning", !!message && !!draft);
  if (!validPercent || !validDX) return null;
  return keep ? [best, bestDX] : [units, dx];
}

function summarize() {
  const scores = cards.map(review).filter(Boolean);
  const complete = scores.length === cards.length;
  const total = index => scores.reduce((sum, row) => sum + row[index], 0);
  document.querySelector("#progress").textContent = `${scores.length} of ${cards.length} charts`;
  document.querySelector("#total-achievement").textContent = complete ? `${(total(0) / 10000).toFixed(4)}%` : "—";
  document.querySelector("#total-dx").textContent = complete ? total(1).toLocaleString("en-US") : "—";
  const changed = player.value.trim() !== player.defaultValue || cards.some(card => card.data.draft);
  confirmButton.disabled = !complete || !changed || !player.value.trim() || !verified.checked;
}

async function changePhoto(card, file) {
  if (card.busy || form.ariaBusy === "true") return;
  error.textContent = "";
  if (file && file.size > 12 * 1024 * 1024) {
    error.textContent = "Choose a photo no larger than 12 MB.";
    error.scrollIntoView({block: "nearest"});
    return;
  }
  const body = new FormData();
  if (file) body.set("image", file);
  else body.set("photo", card.photo.value);
  card.element.ariaBusy = "true";
  card.busy = card.input.disabled = card.discard.disabled = true;
  card.achievement.disabled = card.dx.disabled = true;
  card.status.textContent = file ? "Reading your photo…" : "Removing photo…";
  verified.checked = false;
  summarize();
  try {
    const {upload, discard} = card.element.dataset;
    showCard(card, await post(file ? upload : discard, body));
    card.status.textContent = "";
  } catch (e) {
    error.textContent = e.message || "Unable to save your photo. Try again.";
    card.status.textContent = "";
    error.scrollIntoView({block: "nearest"});
  } finally {
    card.busy = card.input.disabled = card.discard.disabled = false;
    card.achievement.disabled = card.dx.disabled = !card.data.draft;
    card.element.ariaBusy = "false";
    verified.checked = false;
    summarize();
  }
}

for (const card of cards) {
  showCard(card, JSON.parse(card.element.dataset.card));
  card.input.addEventListener("change", () => {
    if (card.input.files[0]) changePhoto(card, card.input.files[0]);
    card.input.value = "";
  });
  card.discard.addEventListener("click", () => changePhoto(card, null));
  card.preview.addEventListener("click", () => {
    dialog.querySelector("img").src = card.data.url;
    dialog.showModal();
  });
  card.element.addEventListener("dragover", event => {
    event.preventDefault();
    card.element.classList.add("dragging");
  });
  card.element.addEventListener("dragleave", () => card.element.classList.remove("dragging"));
  card.element.addEventListener("drop", event => {
    event.preventDefault();
    card.element.classList.remove("dragging");
    if (event.dataTransfer.files.length === 1) changePhoto(card, event.dataTransfer.files[0]);
    else error.textContent = "Drop one photo on each chart.";
  });
}

form.addEventListener("input", event => {
  if (event.target !== verified) verified.checked = false;
  error.textContent = "";
  summarize();
});
form.addEventListener("submit", async event => {
  event.preventDefault();
  if (confirmButton.disabled || form.ariaBusy === "true") return;
  const body = new FormData(form);
  form.ariaBusy = "true";
  form.inert = true;
  try {
    const result = await post(form.action, body);
    location.assign(result.url);
  } catch (e) {
    form.ariaBusy = "false";
    form.inert = false;
    error.textContent = e.message || "Could not confirm scores. Please try again.";
  }
});
summarize();
