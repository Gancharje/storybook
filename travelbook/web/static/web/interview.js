/* Native forms remain usable without JS. Server receipts are authoritative. */
(() => {
  "use strict";
  const forms = [...document.querySelectorAll("[data-submit-once]")];
  let pending = false;
  forms.forEach(form => form.addEventListener("submit", event => {
    if (pending) {
      event.preventDefault();
      return;
    }
    pending = true;
    form.setAttribute("aria-busy", "true");
  }));
  window.addEventListener("pageshow", () => {
    pending = false;
    forms.forEach(form => form.removeAttribute("aria-busy"));
  });
  const boxes = [...document.querySelectorAll("input[type=checkbox][data-option-status]")];
  boxes.forEach(box => box.addEventListener("change", () => {
    if (!box.checked) return;
    const special = box.dataset.optionStatus !== "answered";
    boxes.forEach(other => {
      if (other !== box && (special || other.dataset.optionStatus !== "answered")) {
        other.checked = false;
      }
    });
  }));
})();
