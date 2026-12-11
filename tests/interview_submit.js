/* Execute the real submission listeners, using the controls of a Django
   response. The DOM adapter models native submission, not the guard logic.
   No browser install, server, network or external JS package is required. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const page = JSON.parse(fs.readFileSync(0, "utf8"));
const sent = [];
const storage = new Map();
const attrsOf = (selector) => page.tags.find(([, attrs]) => selector(attrs))?.[1];
const node = () => ({ hidden: true, focus() {}, textContent: "" });
const guard = node();
const save = node();
const nodes = {
  "#iv-keep": guard,
  "#iv-keep-text": node(),
  ".iv-keep-actions": node(),
  "#iv-keep-save": save,
  "#iv-keep-leave": node(),
};
for (const id of ["iv-keep", "iv-keep-text", "iv-keep-save", "iv-keep-leave"]) {
  assert.ok(attrsOf((attrs) => attrs.id === id), id);
}
assert.ok(attrsOf((attrs) => (attrs.class || "").split(" ").includes("iv-keep-actions")));

const forms = page.forms.filter(({ attrs }) => "data-iv-once" in attrs).map(
  ({ attrs, members }) => {
    const listeners = {};
    const form = {
      action: attrs.action,
      dataset: {},
      elements: {},
      hasAttribute(name) { return name in attrs; },
      addEventListener(name, listener) { listeners[name] = listener; },
      querySelector(selector) {
        if (selector === "textarea") return controls.find((c) => c.tag === "textarea");
        if (selector === "input[data-iv-action]") {
          return controls.find((c) => "data-iv-action" in c.attrs);
        }
        throw new Error("Unsupported selector: " + selector);
      },
      querySelectorAll(selector) {
        assert.equal(selector, 'button[type="submit"], button:not([type])');
        return controls.filter((c) => c.tag === "button" && c.type === "submit");
      },
      requestSubmit(submitter) {
        let prevented = false;
        assert.ok(listeners.submit, "production script must install the submit listener");
        listeners.submit({ submitter, preventDefault() { prevented = true; } });
        if (prevented) return;
        const body = {};
        for (const control of controls) {
          if (!control.name || control.disabled) continue;
          if (control.tag === "button" && control !== submitter) continue;
          body[control.name] = control.value;
        }
        sent.push({ action: form.action, body });
      },
    };
    const controls = members.map(([tag, control]) => ({
      tag, attrs: control, form, name: control.name || "",
      type: control.type || (tag === "button" ? "submit" : ""),
      value: control.value || "", textContent: control.value || "", labels: [],
      disabled: "disabled" in control,
    }));
    for (const control of controls) {
      if (control.name) form.elements[control.name] = control;
    }
    return form;
  }
);
const rootAttrs = attrsOf((attrs) => "data-iv" in attrs);
assert.ok(rootAttrs);
const root = {
  dataset: {
    ivInteraction: rootAttrs["data-iv-interaction"],
    ivUnsaved: rootAttrs["data-iv-unsaved"],
    ivDropped: rootAttrs["data-iv-dropped"],
  },
  querySelector(selector) { return nodes[selector] || null; },
  querySelectorAll(selector) {
    if (selector === "form[data-iv-once]") return forms;
    assert.equal(selector, "form[data-iv-once] textarea");
    return forms.map((form) => form.querySelector("textarea")).filter(Boolean);
  },
  addEventListener() {},
};
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
  document: { querySelector(selector) {
    assert.equal(selector, "[data-iv]");
    return root;
  } },
  window: {
    sessionStorage: {
      getItem: (key) => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
    addEventListener() {},
  },
  performance: { now: () => 1000 },
  setTimeout: () => 1,
  clearTimeout() {},
});

const answer = forms.find((form) => form.hasAttribute("data-iv-invitation"));
const story = forms.find((form) => form.hasAttribute("data-iv-story"));
assert.ok(answer && story);
assert.equal(answer.elements.interaction_id.value, root.dataset.ivInteraction);
answer.querySelector("textarea").value = page.words;
// The other form's button must not send while the invitation has unsaved
// words. "Save text" uses the real script's send(owner) path.
story.requestSubmit(story.querySelectorAll('button[type="submit"], button:not([type])')[0]);
assert.deepEqual(sent, []);
assert.equal(guard.hidden, false);
assert.equal(typeof save.onclick, "function");
save.onclick();
assert.equal(guard.hidden, true);
assert.equal(sent.length, 1);
assert.equal(sent[0].action, answer.action);
// A second submission while the first is in flight must send nothing.
answer.requestSubmit();
assert.equal(sent.length, 1);
process.stdout.write(JSON.stringify(sent[0]));
