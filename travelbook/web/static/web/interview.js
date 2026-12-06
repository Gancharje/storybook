/* The interview screens (PR-12). Three small things, none of them needed to
   read or to answer: every form works without this file.

   1. One submission per form. A second press, or a second Enter, while the
      first is on its way sends nothing.
   2. Typed words are not left behind by accident. When a form is sent while
      another form of the screen holds text that was not saved, the person is
      asked what to do with it: save it, or go on without it. "Save text" sends
      the form of that text first; what the other forms still hold is put back
      on the screen that follows, so that nothing is lost and nothing is sent
      twice.
   3. Focus lands where the screen begins — a notice, or its heading — and
      not on the header of the site.

   No request is made here and nothing is kept beyond the session storage of
   the tab, which holds unsaved words only across the one navigation of "Save
   text" and forgets them as the next screen opens. */
(() => {
  "use strict";

  const root = document.querySelector("[data-iv]");
  if (!root) {
    return;
  }

  const guard = root.querySelector("#iv-keep");
  const guardText = root.querySelector("#iv-keep-text");
  const save = root.querySelector("#iv-keep-save");
  const leave = root.querySelector("#iv-keep-leave");
  const forms = Array.from(root.querySelectorAll("form[data-iv-once]"));
  const unsavedText = root.dataset.ivUnsaved || "{label}";
  // How long a form stays locked while the server has not answered yet.
  const WAIT = 20000;
  // Where words are kept across one navigation, and for how long they may wait.
  const KEPT = "travelbook.iv.kept";
  const KEPT_FOR = 10 * 60 * 1000;
  const timers = new WeakMap();

  function buttons(form) {
    return Array.from(form.querySelectorAll('button[type="submit"], button:not([type])'));
  }

  function release(form) {
    const pending = timers.get(form);
    if (pending) {
      clearTimeout(pending.lock);
      clearTimeout(pending.free);
      timers.delete(form);
    }
    delete form.dataset.ivSent;
    delete form.dataset.ivLeave;
    buttons(form).forEach((button) => {
      button.disabled = false;
    });
  }

  // The text somebody typed into the other forms of this screen and did not save.
  function unsaved(form) {
    return Array.from(root.querySelectorAll("form[data-iv-once] textarea")).filter(
      (area) => area.form !== form && area.value.trim() !== ""
    );
  }

  function send(form, submitter) {
    if (typeof form.requestSubmit === "function") {
      form.requestSubmit(submitter || undefined);
    } else {
      form.submit();
    }
  }

  // Keep what the other forms hold for the screen that comes next; false when
  // the browser keeps no storage for this site, and then nothing is kept.
  function keep(others) {
    try {
      const now = Date.now();
      const held = {};
      others.forEach((area) => {
        held[area.form.action] = { text: area.value, at: now };
      });
      window.sessionStorage.setItem(KEPT, JSON.stringify(held));
      return true;
    } catch (error) {
      return false;
    }
  }

  // Put back what was kept — once, and only into an empty field.
  function takeBack() {
    let held;
    try {
      held = JSON.parse(window.sessionStorage.getItem(KEPT) || "{}");
      window.sessionStorage.removeItem(KEPT);
    } catch (error) {
      return;
    }
    const now = Date.now();
    forms.forEach((form) => {
      const area = form.querySelector("textarea");
      const words = held[form.action];
      if (area && area.value === "" && words && now - words.at < KEPT_FOR) {
        area.value = words.text;
      }
    });
  }

  function ask(form, area, submitter) {
    const owner = area.form;
    const label = area.labels && area.labels[0] ? area.labels[0].textContent : "";
    guardText.textContent = unsavedText.replace("{label}", label.replace(/\s+/g, " ").trim());
    save.onclick = () => {
      guard.hidden = true;
      // The form of the text goes first. What the others still hold comes back
      // on the next screen; where the browser keeps no storage, the next form
      // asks about it in its own turn.
      const others = unsaved(owner);
      owner.dataset.ivLeave = others.length && keep(others) ? "1" : "";
      send(owner);
    };
    leave.onclick = () => {
      guard.hidden = true;
      form.dataset.ivLeave = "1";
      send(form, submitter);
    };
    guard.hidden = false;
    leave.focus();
  }

  forms.forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.ivSent === "1") {
        // A second press, a second Enter: the first is on its way.
        event.preventDefault();
        return;
      }
      const area = form.dataset.ivLeave === "1" ? null : unsaved(form)[0];
      if (area) {
        event.preventDefault();
        ask(form, area, event.submitter);
        return;
      }
      form.dataset.ivSent = "1";
      timers.set(form, {
        // Locked a moment later: by then the browser has read the form, the
        // name and the value of the pressed button included.
        lock: setTimeout(() => {
          buttons(form).forEach((button) => {
            button.disabled = true;
          });
        }, 0),
        // Unlocked again when the server has not answered: never a form that
        // cannot be sent at all.
        free: setTimeout(() => release(form), WAIT),
      });
    });
  });

  takeBack();

  // Back to a screen the browser kept: its forms are as they were drawn.
  window.addEventListener("pageshow", () => {
    guard.hidden = true;
    forms.forEach(release);
  });

  const target = root.querySelector("[data-iv-focus]");
  if (target) {
    target.focus({ preventScroll: true });
    const box = target.getBoundingClientRect();
    if (box.top < 0 || box.bottom > window.innerHeight) {
      target.scrollIntoView({ block: "center" });
    }
  }
})();
