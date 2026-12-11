/* The interview screens (PR-12). Three small things, none of them needed to
   read or to answer: every form works without this file.

   1. One submission per form. A second press, or a second Enter, while the
      first is on its way sends nothing; so does a submission in the first
      moments of a freshly loaded screen — the second click of a real double
      click lands there. Only a screen restored from the back/forward cache
      has its forms released again. Where the browser has no requestSubmit
      (Safari before 16), the pressed button's action goes in the form's
      hidden carrier input, so that a Skip is never sent as a Continue.
   2. Typed words are not left behind by accident. When a form is sent while
      another form of the screen holds text that was not saved, the person is
      asked what to do with it. "Save text" sends the form of that text
      first — so what was pressed on the other form is not sent, and the next
      screen says so, in the words of the page, until the button is pressed
      again. What the other forms still hold is put back on the screen of the
      same question, and stays kept until it has that field to come back to.
      The story's words belong to the trip, not to the question: they come
      back on any screen, with the story opened so the person sees them.
   3. Focus lands where the screen begins — a notice, or its heading — and
      the guard's own text is focused when it appears, not a button of it.

   No request is made here and nothing is kept beyond the session storage of
   the tab, which holds unsaved words and one dropped button across the one
   navigation and forgets them as they are placed or expire. */
(() => {
  "use strict";

  const root = document.querySelector("[data-iv]");
  if (!root) {
    return;
  }

  const guard = root.querySelector("#iv-keep");
  const guardText = root.querySelector("#iv-keep-text");
  // The guard's two buttons. They have an errand only where "ask" gave them
  // one; under the note of a button that was not sent they are hidden.
  const guardActions = root.querySelector(".iv-keep-actions");
  const save = root.querySelector("#iv-keep-save");
  const leave = root.querySelector("#iv-keep-leave");
  const forms = Array.from(root.querySelectorAll("form[data-iv-once]"));
  const unsavedText = root.dataset.ivUnsaved || "{label}";
  const droppedText = root.dataset.ivDropped || "{label}";
  // How long a form stays locked while the server has not answered yet.
  const WAIT = 20000;
  // Where words are kept across one navigation, and for how long they may wait.
  const KEPT = "travelbook.iv.kept";
  const DROPPED = "travelbook.iv.dropped";
  const KEPT_FOR = 10 * 60 * 1000;
  const timers = new WeakMap();

  function buttons(form) {
    return Array.from(form.querySelectorAll('button[type="submit"], button:not([type])'));
  }

  // The words of a button, as one line: what the guard and the next screen name.
  function label(button) {
    return button ? button.textContent.replace(/\s+/g, " ").trim() : "";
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
      return;
    }
    // An old browser submits the form alone and loses the pressed button:
    // its action goes in the form's carrier input instead, so that a Skip is
    // never sent as a Continue. The carrier has no name until now, so a
    // submission without it sends nothing extra.
    if (form.dataset.ivSent === "1") {
      return;
    }
    const carrier = form.querySelector("input[data-iv-action]");
    if (submitter && submitter.name && carrier) {
      carrier.name = submitter.name;
      carrier.value = submitter.value || "";
    }
    form.dataset.ivSent = "1";
    form.submit();
  }

  // Keep what the other forms hold for the screen of the same question; false
  // when the browser keeps no storage for this site, and then nothing is kept.
  function keep(others) {
    try {
      const now = Date.now();
      const held = {};
      others.forEach((area) => {
        held[area.form.action] = {
          text: area.value,
          at: now,
          // The words belong to the question they were typed for — except
          // the story's, which belong to the trip — and are placed on that
          // one alone, never on the next theme's cue.
          interaction:
            area.form.hasAttribute("data-iv-story")
              ? ""
              : root.dataset.ivInteraction || "",
          // Invitation drafts also belong to the exact version submitted.
          invitationVersion: area.form.hasAttribute("data-iv-invitation")
            ? area.form.elements.question_version.value
            : null,
        };
      });
      window.sessionStorage.setItem(KEPT, JSON.stringify(held));
      return true;
    } catch (error) {
      return false;
    }
  }

  // Remember the action that "Save text" leaves unsent, so the next screen
  // can say so; nothing when the browser keeps no storage.
  function drop(form, pressed) {
    try {
      window.sessionStorage.setItem(
        DROPPED,
        JSON.stringify({
          label: label(pressed),
          // The action of the form that was not sent: its note is said only
          // on a screen that has that form, never on another trip's.
          action: form.action,
          at: Date.now(),
        })
      );
    } catch (error) {
      /* nothing kept */
    }
  }

  // Put back what was kept. Words are placed once — into the empty field of
  // the form they were typed in, on the screen of the question they belong
  // to — and stay kept until then: a field that already holds words, a form
  // this screen does not have, or a question that has moved on, leaves them
  // for a screen that may still come, until they expire.
  function takeBack() {
    let held;
    try {
      held = JSON.parse(window.sessionStorage.getItem(KEPT) || "{}");
    } catch (error) {
      window.sessionStorage.removeItem(KEPT);
      return;
    }
    const now = Date.now();
    const interaction = root.dataset.ivInteraction || "";
    forms.forEach((form) => {
      const area = form.querySelector("textarea");
      const words = held[form.action];
      if (!area || !words) {
        return;
      }
      if (
        area.value === "" &&
        (words.interaction === "" ||
          (words.interaction === interaction && interaction !== "")) &&
        (!form.hasAttribute("data-iv-invitation") ||
          words.invitationVersion === form.elements.question_version.value) &&
        now - words.at < KEPT_FOR
      ) {
        delete held[form.action];
        area.value = words.text;
        if (form.hasAttribute("data-iv-story")) {
          // The words put back into the story's field open the story, so
          // the person sees them.
          const story = form.closest("details");
          if (story) {
            story.open = true;
          }
        }
      }
    });
    Object.keys(held).forEach((action) => {
      if (now - held[action].at >= KEPT_FOR) {
        delete held[action];
      }
    });
    try {
      if (Object.keys(held).length) {
        window.sessionStorage.setItem(KEPT, JSON.stringify(held));
      } else {
        window.sessionStorage.removeItem(KEPT);
      }
    } catch (error) {
      /* nothing kept */
    }
  }

  // Say what "Save text" did instead of sending the pressed button — once,
  // on the screen that follows it, in the words of the page.
  function sayDropped() {
    let held;
    try {
      held = JSON.parse(window.sessionStorage.getItem(DROPPED) || "null");
      window.sessionStorage.removeItem(DROPPED);
    } catch (error) {
      return;
    }
    if (
      !held ||
      !held.label ||
      // A note belongs to its screen: it is said only where the form that
      // was not sent stands, never on another trip's interview.
      !forms.some((form) => form.action === held.action) ||
      Date.now() - held.at >= KEPT_FOR
    ) {
      return;
    }
    guardText.textContent = droppedText.replace("{label}", held.label);
    guardActions.hidden = true;
    guard.hidden = false;
    droppedNote = true;
  }

  function ask(form, area, submitter) {
    const owner = area.form;
    // The guard changes its errand: it asks about text now, not about a
    // dropped button, so a restoration from the back/forward cache hides it.
    droppedNote = false;
    const name = label(area.labels && area.labels[0] ? area.labels[0] : null);
    guardText.textContent = unsavedText.replace("{label}", name);
    save.onclick = () => {
      guard.hidden = true;
      // The form of the text goes first, so the words are saved as they
      // were typed. What the pressed form would have done is not done —
      // the next screen says so — and what the other forms still hold
      // comes back on the screen of the same question; where the browser
      // keeps no storage, the next form asks about it in its own turn.
      const others = unsaved(owner);
      owner.dataset.ivLeave = others.length && keep(others) ? "1" : "";
      drop(form, submitter || buttons(form)[0]);
      send(owner);
    };
    leave.onclick = () => {
      guard.hidden = true;
      form.dataset.ivLeave = "1";
      send(form, submitter);
    };
    guardActions.hidden = false;
    guard.hidden = false;
    guardText.focus();
  }

  // Whether this document came back from the back/forward cache: only such a
  // restoration has its forms released and its guard hidden again.
  let restored = false;
  // Whether the guard now shows the note of a button that was not sent: such
  // a note survives a restoration from the back/forward cache — the person
  // must still learn the button was not sent — where a raise about text that
  // was not saved is hidden again. Set by sayDropped, cleared by ask.
  let droppedNote = false;

  forms.forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.ivSent === "1") {
        // A second press, a second Enter: the first is on its way.
        event.preventDefault();
        return;
      }
      if (!restored && performance.now() < 500) {
        // The second click of a real double click can land on the screen
        // that follows, when the server answered inside the double-click
        // interval; in these same first moments a click on a chip or a
        // photo tile takes no choice either — the click guard swallows it.
        // On a document that was just loaded — never on one restored from
        // the back/forward cache — a submission this early is nobody's
        // considered answer: it sends nothing.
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

  // The second click of a real double click must take no choice on a chip or
  // a photo tile either: in the same first moments of a freshly loaded screen
  // a click on an .iv-input is ignored. The listener is on the root, in the
  // capture phase, so it sees the click before the label's activation does.
  root.addEventListener(
    "click",
    (event) => {
      if (
        !restored &&
        performance.now() < 500 &&
        event.target.closest(".iv-input")
      ) {
        event.preventDefault();
        return;
      }
    },
    true
  );

  takeBack();
  sayDropped();

  // Back to a screen the browser kept: its forms are as they were drawn. The
  // first load of a screen is not that: the guard it has just raised — the
  // words that were not saved, the button that was not sent — must stay.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) {
      return;
    }
    restored = true;
    // The guard is hidden again when it asks about text that was not saved,
    // never when it shows the note of a button that was not sent: the person
    // must still learn it.
    if (!droppedNote) {
      guard.hidden = true;
    }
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
