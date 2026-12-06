/* The photos of a trip (PR-04).
 *
 * With this script each file is sent on its own and gets a line of its own:
 * what became of it, and a way to try again where trying again can help.
 * Without it the form sends every file in one request, and the page that
 * answers says the same for all of them. Both end in one service.
 *
 * A request carries a key of its own (Idempotency-Key): sent again with the
 * same key it is answered as before, and nothing is done twice. The key is
 * kept while the fate of a request is unknown — the connection was lost — and
 * a new one is made when a request was answered and the person tries again.
 */
(() => {
  "use strict";

  const form = document.querySelector("[data-upload]");
  if (!form || !window.XMLHttpRequest || !window.FormData || !window.fetch) return;

  const api = form.dataset.api;
  const most = Number(form.dataset.maxBytes);
  const token = form.querySelector('[name="csrfmiddlewaretoken"]').value;
  const pageKey = form.querySelector('[name="idempotency_key"]').value;
  const pick = form.querySelector('input[type="file"]');
  const submit = form.querySelector('button[type="submit"]');
  const results = document.querySelector("[data-results]");
  const photos = document.querySelector("[data-photos]");
  const item = document.querySelector("#photo-item");
  const count = document.querySelector("[data-count]");
  const bar = document.querySelector(".photos-progress");
  const MEBIBYTE = 1048576;

  let revision = form.dataset.revision;
  let sending = false;
  let stopped = false;
  const waiting = [];

  function made(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function key() {
    const random = window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() : "";
    return random || `k-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  }

  function size(bytes) {
    return bytes >= MEBIBYTE ? `${(bytes / MEBIBYTE).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
  }

  function setRevision(next) {
    revision = String(next);
    document.querySelectorAll("[data-revision]").forEach((node) => {
      node.dataset.revision = revision;
    });
    document.querySelectorAll('input[name="expected_revision"]').forEach((node) => {
      node.value = revision;
    });
  }

  function setCount(progress) {
    count.textContent = `${progress.active} of ${progress.max_photos} photos`;
    bar.value = progress.active;
    bar.max = progress.max_photos;
  }

  function message(answer, fallback) {
    return answer.body && answer.body.message ? answer.body.message : fallback;
  }

  /* One file on its way: the request, or the answer, or a failure of the connection. */
  function send(file, idempotencyKey, onProgress) {
    return new Promise((resolve, reject) => {
      const body = new FormData();
      body.append("files", file, file.name);
      body.append("expected_revision", revision);
      const request = new XMLHttpRequest();
      request.open("POST", api);
      request.setRequestHeader("X-CSRFToken", token);
      request.setRequestHeader("Idempotency-Key", idempotencyKey);
      request.upload.addEventListener("progress", (event) => {
        if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
      });
      request.addEventListener("load", () => {
        let answered = null;
        try {
          answered = JSON.parse(request.responseText);
        } catch (error) {
          answered = null;
        }
        resolve({ status: request.status, body: answered });
      });
      request.addEventListener("error", () => reject(new Error("connection")));
      request.addEventListener("abort", () => reject(new Error("connection")));
      request.send(body);
    });
  }

  function show(photo) {
    const empty = photos.querySelector("[data-empty]");
    if (empty) empty.remove();
    const row = item.content.firstElementChild.cloneNode(true);
    row.dataset.assetId = photo.asset_id;
    const image = row.querySelector("img");
    image.src = photo.thumbnail_url;
    image.alt = photo.name;
    row.querySelector(".photo-name").textContent = `${photo.name} · ${photo.width}×${photo.height}`;
    const remove = row.querySelector("[data-remove]");
    remove.dataset.api = `${api}/${photo.asset_id}`;
    remove.dataset.revision = revision;
    remove.action = `${photos.dataset.removePage}assets/${photo.asset_id}/remove/`;
    remove.querySelector('[name="csrfmiddlewaretoken"]').value = token;
    remove.querySelector('[name="idempotency_key"]').value = `${pageKey}:${photo.asset_id}`;
    remove.querySelector('[name="expected_revision"]').value = revision;
    photos.append(row);
  }

  /* Adds one file and says what became of it on its own line. ``idempotencyKey``
   * is the key of an attempt whose fate is unknown; a first attempt has none. */
  async function add(file, idempotencyKey) {
    // The key of this attempt: the one of an attempt whose fate is unknown, or
    // a new one.
    const used = idempotencyKey || key();
    const line = made("li", "upload-line");
    const verdict = made("span", "verdict", "waiting");
    verdict.setAttribute("role", "status");
    line.append(made("span", "upload-name", file.name), verdict);
    results.append(line);
    const tell = (text, failed) => {
      verdict.textContent = text;
      verdict.classList.toggle("errors", Boolean(failed));
    };
    /* ``again`` offers another attempt. The key is kept only where the fate of
     * the request is unknown (the connection was lost): an answered refusal
     * was kept under its key, and asking again under that key replays it. */
    const again = (answered) => {
      const button = made("button", "retry", "Try again");
      button.type = "button";
      button.addEventListener("click", () => {
        line.remove();
        enqueue(file, answered ? "" : used);
      });
      line.append(button);
    };

    if (file.size > most) {
      tell(`Not sent: larger than the ${size(most)} a photo may have.`, true);
      return;
    }
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        tell(attempt ? "asking again…" : "sending…");
        const answer = await send(file, used, (percent) => tell(`${percent}% sent`));
        if (answer.status === 409 || answer.status === 404) {
          // The trip changed or is gone: the page shows it as it is, and
          // nothing more of the queue leaves meanwhile.
          stopped = true;
          window.location.reload();
          return;
        }
        if (answer.status === 401 || answer.status === 403) {
          stopped = true;
          tell("The session has ended. Sign in again; what was added is still there.", true);
          return;
        }
        if (answer.status < 200 || answer.status >= 300 || !answer.body || !answer.body.progress) {
          tell(message(answer, "The photo could not be sent. Try again."), true);
          if (answer.status >= 500) again(true);
          return;
        }
        setRevision(answer.body.revision);
        setCount(answer.body.progress);
        const added = answer.body.accepted[0];
        const refused = answer.body.rejected[0];
        if (added) {
          tell("added");
          show(added);
        } else {
          tell(refused ? refused.message : "The photo was not added.", true);
          // Answered, and it may go differently another time: a new request.
          if (refused && refused.retryable) again(true);
        }
        return;
      } catch (error) {
        // The connection was lost. The request may have been taken: the same
        // key asks for its answer instead of adding the photo a second time.
        tell("The connection was lost; asking whether the photo was added…");
      }
    }
    tell("The photo could not be sent. Try again.", true);
    again(false);
  }

  function enqueue(file, idempotencyKey) {
    waiting.push([file, idempotencyKey]);
    run();
  }

  async function run() {
    if (sending) return;
    sending = true;
    submit.disabled = true;
    while (waiting.length && !stopped) {
      const [file, idempotencyKey] = waiting.shift();
      await add(file, idempotencyKey);
    }
    sending = false;
    submit.disabled = false;
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    Array.from(pick.files).forEach((file) => enqueue(file));
    pick.value = "";
  });
  form.addEventListener("dragover", (event) => {
    event.preventDefault();
    form.classList.add("dropping");
  });
  form.addEventListener("dragleave", () => form.classList.remove("dropping"));
  form.addEventListener("drop", (event) => {
    event.preventDefault();
    form.classList.remove("dropping");
    Array.from(event.dataTransfer.files).forEach((file) => enqueue(file));
  });

  /* Each photo is removed by the form under it, with the key the form carries. */
  photos.addEventListener("submit", async (event) => {
    const remove = event.target.closest("[data-remove]");
    if (!remove) return;
    event.preventDefault();
    const button = remove.querySelector("button");
    button.disabled = true;
    let answer;
    try {
      const response = await fetch(remove.dataset.api, {
        method: "DELETE",
        headers: {
          "X-CSRFToken": token,
          "Idempotency-Key": remove.querySelector('[name="idempotency_key"]').value,
          "Expected-Revision": revision,
        },
      });
      answer = { status: response.status, body: await response.json().catch(() => null) };
    } catch (error) {
      answer = { status: 0, body: null };
    }
    if (answer.status === 200) {
      remove.closest(".photo").remove();
      setRevision(answer.body.revision);
      setCount(answer.body.progress);
      if (!photos.querySelector(".photo")) photos.append(made("li", "meta", "No photos yet."));
      return;
    }
    if (answer.status === 404 || answer.status === 409 || answer.status === 401) {
      // Gone already, changed meanwhile, or the session ended: the page says
      // which; nothing more of the queue leaves while it loads.
      stopped = true;
      window.location.reload();
      return;
    }
    let said = remove.previousElementSibling;
    if (!said || !said.hasAttribute("data-said")) {
      said = made("span", "verdict errors");
      said.setAttribute("data-said", "");
      said.setAttribute("role", "alert");
      remove.before(said);
    }
    said.textContent = message(answer, "The photo could not be removed. Try again.");
    button.disabled = false;
  });
})();
