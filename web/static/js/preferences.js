/* Runs before styles: apply local visual preferences without a theme flash. */
(() => {
  "use strict";
  const key = "navisense.visual.v1";
  const defaults = {theme:"system", text:"100", contrast:false, motion:false, sidebar:false};
  let values = {...defaults};
  try {values = {...values, ...JSON.parse(localStorage.getItem(key) || "{}")};} catch (_) {}
  const color = matchMedia("(prefers-color-scheme: dark)");
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  function apply() {
    if (!["light","dark","system"].includes(values.theme)) values.theme="system";
    if (!["100","125","150","200"].includes(String(values.text))) values.text="100";
    for (const name of ["contrast","motion","sidebar"]) values[name] = values[name] === true;
    const root = document.documentElement;
    root.dataset.bsTheme = values.theme === "system" ? (color.matches ? "dark" : "light") : values.theme;
    root.dataset.textSize = String(values.text);
    root.dataset.contrast = values.contrast ? "high" : "normal";
    root.dataset.motion = values.motion || motion.matches ? "reduce" : "normal";
    // The site switch alone; the home page 3D scene follows only this one (see scene3d.js).
    root.dataset.motionChoice = values.motion ? "reduce" : "normal";
    document.dispatchEvent(new CustomEvent("navisense:preferences", {detail:{...values}}));
  }
  function set(next) {
    values = {...values, ...next};
    apply();
    try {localStorage.setItem(key, JSON.stringify(values)); return true;} catch (_) {return false;}
  }
  window.NaviPreferences = {get:()=>({...values}), set, reset:()=>set({...defaults})};
  color.addEventListener("change",apply);
  motion.addEventListener("change",apply);
  apply();
})();
