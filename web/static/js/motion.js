/* Page motion: sections appear as they scroll into view ([data-reveal]) and
 * cards tilt in 3D under the mouse ([data-tilt]).
 *
 * Both are decoration only. Nothing is hidden unless this script runs and
 * motion is allowed (html[data-motion] follows the site setting and the
 * system one); app.css shows everything again if motion is reduced later,
 * when printing or without IntersectionObserver.
 */
"use strict";
(() => {
  const root = document.documentElement;
  const reduced = () => root.dataset.motion === "reduce";

  function reveal() {
    const items = [...document.querySelectorAll("[data-reveal]")];
    if (!items.length || reduced() || !("IntersectionObserver" in window)) return;
    const show = item => item.classList.add("is-revealed");
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        show(entry.target);
        observer.unobserve(entry.target);
      }
    }, {rootMargin: "0px 0px -6% 0px", threshold: .08});
    for (const item of items) {
      // Cards of one group come in one after another.
      const group = item.closest("[data-reveal-group]");
      if (group) {
        const index = [...group.querySelectorAll("[data-reveal]")].indexOf(item);
        item.style.setProperty("--reveal-delay", `${Math.min(index, 6) * 80}ms`);
      }
      observer.observe(item);
    }
    root.classList.add("reveal-ready");
    // Keyboard users and print never meet a half-shown block.
    document.addEventListener("focusin", event => event.target.closest?.("[data-reveal]")?.classList.add("is-revealed"));
    addEventListener("beforeprint", () => items.forEach(show));
  }

  function tilt() {
    if (!matchMedia("(hover: hover) and (pointer: fine)").matches) return;
    for (const card of document.querySelectorAll("[data-tilt]")) {
      card.addEventListener("pointermove", event => {
        if (reduced()) return;
        const box = card.getBoundingClientRect();
        const x = (event.clientX - box.left) / box.width - .5;
        const y = (event.clientY - box.top) / box.height - .5;
        card.style.setProperty("--tilt-x", `${(-y * 9).toFixed(2)}deg`);
        card.style.setProperty("--tilt-y", `${(x * 11).toFixed(2)}deg`);
        card.style.setProperty("--glare-x", `${((x + .5) * 100).toFixed(1)}%`);
        card.style.setProperty("--glare-y", `${((y + .5) * 100).toFixed(1)}%`);
        card.classList.add("is-tilting");
      });
      card.addEventListener("pointerleave", () => {
        card.classList.remove("is-tilting");
        for (const name of ["--tilt-x", "--tilt-y"]) card.style.removeProperty(name);
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    reveal();
    tilt();
  });
})();
