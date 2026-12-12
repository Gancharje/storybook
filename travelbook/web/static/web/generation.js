/* Read-only polling. Never resubmit a generation or acknowledgement. */
(() => {
  "use strict";
  const progress = document.querySelector("[data-publication]");
  if (!progress || progress.dataset.poll !== "yes" || !window.fetch) return;
  let delay = 2000;
  async function poll() {
    try {
      const reply = await fetch(progress.dataset.publication, {
        credentials: "same-origin", cache: "no-store",
        headers: {"Accept": "application/json"},
      });
      if (reply.status === 401 || reply.status === 404) {
        window.location.reload();
        return;
      }
      if (reply.ok) {
        const value = await reply.json();
        const job = value.job || {};
        const preview = value.preview || {};
        const signature = [value.state, job.status, job.id, preview.version, preview.review_id]
          .map(item => item || "").join("|");
        if (signature !== progress.dataset.signature) {
          window.location.reload();
          return;
        }
      }
    } catch (error) {
      // Keep the existing safe status visible when the connection is lost.
    }
    delay = Math.min(30000, delay * 2);
    window.setTimeout(poll, delay);
  }
  window.setTimeout(poll, delay);
})();
