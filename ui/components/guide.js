/**
 * First-run strip (#48): the first 30 seconds narrate the product instead of assuming it.
 * One dismissible line — "how it works: the story -> ranked -> falsified" — mirrors
 * `docs/demo.md`'s script; hovering a step spotlights the matching panel (spec: Screen 1).
 * The longer narration lives in the step tooltips and in the panels themselves, so the
 * strip costs one row, not a section. Dismissal persists in localStorage; the header's
 * "How it works" control reopens it. Adapter-independent: identical in mock and `?api=1`.
 */

import { el, clear } from "../lib/dom.js";

const STORAGE_KEY = "order.guide.dismissed";

const STEPS = [
  {
    panel: "panel-obvious",
    label: "the story a human stops at",
    hint: "Panel 01 — the plausible explanation the incident invites; watch for its rejection verdict.",
  },
  {
    panel: "panel-signals",
    label: "ranked without bias",
    hint: "Panel 02 — System 1 (Jev) scores every candidate on the whole window; a rare signal can beat a generic story.",
  },
  {
    panel: "panel-verified",
    label: "falsified, then cited",
    hint: "Panel 03 — System 2 tries to break the leader; whatever survives opens into the raw records it was judged on.",
  },
];

const spotlight = (panels, id) => {
  Object.entries(panels).forEach(([key, node]) => node.classList.toggle("panel--spot", key === id));
};

export const initGuide = (container, reopenButton, panels) => {
  const dismissed = localStorage.getItem(STORAGE_KEY) === "1";
  container.hidden = dismissed;
  reopenButton.hidden = !dismissed;

  let active = null;
  const buttons = [];

  const select = (index) => {
    active = active === index ? null : index;
    buttons.forEach((button, i) => button.classList.toggle("is-active", i === active));
    spotlight(panels, active === null ? null : STEPS[active].panel);
  };

  STEPS.forEach((step, index) => {
    const button = el(
      "button",
      {
        type: "button",
        class: "guide__step",
        title: step.hint,
        onclick: () => select(index),
        onmouseenter: () => spotlight(panels, step.panel),
        onmouseleave: () => spotlight(panels, active === null ? null : STEPS[active].panel),
      },
      el("span", { class: "guide__num mono" }, String(index + 1)),
      step.label,
    );
    buttons.push(button);
  });

  const dismiss = () => {
    localStorage.setItem(STORAGE_KEY, "1");
    container.hidden = true;
    reopenButton.hidden = false;
    spotlight(panels, null);
  };

  clear(container).append(
    el("span", { class: "guide__title" }, "How it works"),
    ...buttons,
    el("button", { type: "button", class: "guide__dismiss", onclick: dismiss }, "dismiss"),
  );

  reopenButton.onclick = () => {
    localStorage.removeItem(STORAGE_KEY);
    container.hidden = false;
    reopenButton.hidden = true;
  };
};
