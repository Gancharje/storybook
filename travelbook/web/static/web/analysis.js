/* Poll only the authenticated current trip; no remote scripts or HTML injection. */
(() => {
  "use strict";
  const panel = document.getElementById("analysis-progress");
  if (!panel || panel.dataset.phase !== "analyzing") return;
  const count = document.getElementById("analysis-count");
  const meter = document.getElementById("analysis-meter");
  const note = document.getElementById("analysis-note");
  const connection = document.getElementById("analysis-connection");
  const nodes = [...document.querySelectorAll("[data-asset-ref]")];
  const minimum = 2000;
  let delay = minimum;
  let previous = "";
  let stopped = false;

  function retryState(node, photo) {
    const status = node.querySelector("[data-analysis-state]");
    const form = node.querySelector("[data-retry-form]");
    if (status) {
      status.textContent = photo.analysis_status + (photo.error ? " — " + photo.error : "");
    }
    if (!form) return;
    form.hidden = !photo.retryable;
    form.elements.job_id.value = photo.job_id || "";
    const due = photo.retry_after ? Date.parse(photo.retry_after) : 0;
    form.querySelector("button").disabled = !!due && due > Date.now();
    form.querySelector("[data-retry-after]").textContent =
      due > Date.now() ? "Available after " + new Date(due).toLocaleString() : "";
  }

  async function poll() {
    if (stopped) return;
    if (document.hidden) {
      setTimeout(poll, 10000);
      return;
    }
    try {
      const response = await fetch(panel.dataset.url, {
        credentials: "same-origin", cache: "no-store", headers: {"Accept": "application/json"}
      });
      if ([401, 403, 404].includes(response.status)) {
        connection.textContent = "Analysis status is no longer available. Refresh or sign in.";
        stopped = true;
        return;
      }
      if (!response.ok) throw new Error("Status unavailable");
      const data = await response.json();
      if (String(data.revision) !== panel.dataset.revision) {
        connection.textContent = "The trip changed. Refresh this page.";
        stopped = true;
        return;
      }
      const analysis = data.analysis;
      const snapshot = JSON.stringify([data.phase, analysis]);
      delay = snapshot === previous ? Math.min(delay * 2, 15000) : minimum;
      previous = snapshot;
      connection.textContent = "";
      const message = analysis.accepted + " / " + analysis.total + " photographs analyzed";
      if (count.textContent !== message) count.textContent = message;
      meter.max = Math.max(1, analysis.total);
      meter.value = analysis.accepted;
      const photos = new Map(analysis.photos.map(photo => [photo.asset_ref, photo]));
      nodes.forEach(node => {
        const photo = photos.get(node.dataset.assetRef);
        if (photo) retryState(node, photo);
      });
      if (data.phase !== "analyzing") {
        document.getElementById("trip-phase").textContent = data.phase;
        note.textContent = "Coverage verified; grouping is next.";
        stopped = true;
        return;
      }
      const failed = analysis.photos.filter(photo => photo.analysis_status === "failed").length;
      const paused = analysis.photos.filter(photo => photo.analysis_status === "paused").length;
      note.textContent = analysis.barrier && analysis.barrier.status === "failed"
        ? "Coverage verification failed. Analysis cannot proceed."
        : failed || paused
          ? failed + " failed, " + paused + " paused. Retry only eligible photographs."
          : "All photographs must be analyzed before grouping.";
      const busy = analysis.photos.some(photo =>
        ["queued", "running", "paused"].includes(photo.analysis_status)
      );
      if (!busy && !analysis.ready) delay = 15000;
    } catch {
      connection.textContent = "Could not refresh status. Trying again.";
      delay = Math.min(delay * 2, 30000);
    }
    if (!stopped) setTimeout(poll, delay);
  }
  setTimeout(poll, minimum);
})();
