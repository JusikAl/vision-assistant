/* NaviSense home page: a small 3D street that the phone camera scans.
 *
 * Plain WebGL 1, no libraries and nothing inline, so the page keeps its
 * Content-Security-Policy ('self' only). Progressive enhancement: the figure
 * stays hidden and the static phone illustration stays visible unless WebGL
 * starts. Motion follows the site setting and the system one
 * (html[data-motion=reduce]): then the scene is drawn still and moves only
 * when the user drags it or presses the rotate buttons. Auto-motion has a
 * stop button (WCAG 2.2.2) and pauses off-screen.
 */
"use strict";
(() => {
  const figure = document.querySelector("[data-scene3d]");
  if (!figure) return;
  const canvas = figure.querySelector("canvas");
  const fallback = document.querySelector("[data-scene-fallback]");
  let gl = null;
  try {
    gl = canvas.getContext("webgl", {antialias: true, alpha: true, premultipliedAlpha: true});
  } catch (_) {}
  if (!gl) return; // The phone illustration stays.

  // ---------- Math (column-major 4x4) ----------
  const mul = (a, b) => {
    const o = new Float32Array(16);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
      let s = 0;
      for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k];
      o[c * 4 + r] = s;
    }
    return o;
  };
  const perspective = (fovy, aspect, near, far) => {
    const t = 1 / Math.tan(fovy / 2);
    return Float32Array.of(t / aspect, 0, 0, 0, 0, t, 0, 0, 0, 0, (far + near) / (near - far), -1,
      0, 0, (2 * far * near) / (near - far), 0);
  };
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const unit = a => { const l = Math.hypot(...a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
  const lookAt = (eye, target, up) => {
    const z = unit(sub(eye, target)), x = unit(cross(up, z)), y = cross(z, x);
    return Float32Array.of(x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0,
      -dot(x, eye), -dot(y, eye), -dot(z, eye), 1);
  };
  /** Translate * rotateY(ry) * rotateZ(rz) * scale. */
  const trs = (tx, ty, tz, ry = 0, sx = 1, sy = 1, sz = 1, rz = 0) => {
    const cy = Math.cos(ry), syn = Math.sin(ry), cz = Math.cos(rz), szn = Math.sin(rz);
    return Float32Array.of(cy * cz * sx, szn * sx, -syn * cz * sx, 0,
      -cy * szn * sy, cz * sy, syn * szn * sy, 0,
      syn * sz, 0, cy * sz, 0,
      tx, ty, tz, 1);
  };

  // ---------- Geometry: interleaved position + normal ----------
  function boxMesh() {
    const v = [];
    for (const n of [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]]) {
      const u = n[1] ? [1, 0, 0] : [0, 1, 0], w = cross(n, u);
      const corner = (a, b) => [0, 1, 2].map(i => n[i] * .5 + u[i] * a * .5 + w[i] * b * .5);
      for (const [a, b] of [[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]]) v.push(...corner(a, b), ...n);
    }
    return v;
  }
  function roundMesh(segments, top, bottom) { // cylinder (top = .5) or cone (top = 0)
    const v = [], slope = (bottom - top);
    for (let i = 0; i < segments; i++) {
      const a0 = (i / segments) * Math.PI * 2, a1 = ((i + 1) / segments) * Math.PI * 2;
      const p = (a, r, y) => [Math.cos(a) * r, y, Math.sin(a) * r];
      const n = a => unit([Math.cos(a), slope, Math.sin(a)]);
      const quad = [[a0, top, .5], [a1, top, .5], [a1, bottom, -.5], [a0, top, .5], [a1, bottom, -.5], [a0, bottom, -.5]];
      for (const [a, r, y] of quad) v.push(...p(a, r, y), ...n(a));
      if (top > 0) v.push(0, .5, 0, 0, 1, 0, ...p(a1, top, .5), 0, 1, 0, ...p(a0, top, .5), 0, 1, 0);
      v.push(0, -.5, 0, 0, -1, 0, ...p(a0, bottom, -.5), 0, -1, 0, ...p(a1, bottom, -.5), 0, -1, 0);
    }
    return v;
  }
  function sphereMesh(rings = 12, segments = 20) {
    const v = [];
    const point = (i, j) => {
      const t = (i / rings) * Math.PI, f = (j / segments) * Math.PI * 2;
      const n = [Math.sin(t) * Math.cos(f), Math.cos(t), Math.sin(t) * Math.sin(f)];
      return [...n.map(x => x * .5), ...n];
    };
    for (let i = 0; i < rings; i++) for (let j = 0; j < segments; j++) {
      v.push(...point(i, j), ...point(i + 1, j), ...point(i + 1, j + 1), ...point(i, j), ...point(i + 1, j + 1), ...point(i, j + 1));
    }
    return v;
  }
  function cubeEdges() {
    const v = [], c = [[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1], [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]];
    for (const [a, b] of [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4], [0, 4], [1, 5], [2, 6], [3, 7]]) {
      v.push(...c[a].map(x => x * .5), 0, 0, 0, ...c[b].map(x => x * .5), 0, 0, 0);
    }
    return v;
  }
  // The camera's view: apex at the lens, far rectangle at z = -1.
  const HALF_FOV = .42, ASPECT_V = .36;
  const corners = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([x, y]) => [x * Math.tan(HALF_FOV), y * Math.tan(HALF_FOV) * ASPECT_V, -1]);
  function frustumFaces() {
    const v = [];
    for (let i = 0; i < 4; i++) v.push(0, 0, 0, 0, 0, 0, ...corners[i], 0, 0, 0, ...corners[(i + 1) % 4], 0, 0, 0);
    return v;
  }
  function frustumEdges() {
    const v = [];
    for (let i = 0; i < 4; i++) v.push(0, 0, 0, 0, 0, 0, ...corners[i], 0, 0, 0, ...corners[i], 0, 0, 0, ...corners[(i + 1) % 4], 0, 0, 0);
    return v;
  }

  // ---------- GL program ----------
  const VERTEX = `attribute vec3 aPos;attribute vec3 aNormal;uniform mat4 uModel;uniform mat4 uViewProj;varying vec3 vNormal;
void main(){vNormal=(uModel*vec4(aNormal,0.0)).xyz;gl_Position=uViewProj*uModel*vec4(aPos,1.0);}`;
  const FRAGMENT = `precision mediump float;uniform vec3 uColor;uniform float uAlpha;uniform float uLit;uniform vec3 uLight;varying vec3 vNormal;
void main(){vec3 n=normalize(vNormal+vec3(0.0,1e-5,0.0));float diffuse=max(dot(n,uLight),0.0);float sky=0.5+0.5*n.y;
vec3 lit=uColor*(0.42+0.30*sky+0.42*diffuse);vec3 c=mix(uColor,lit,uLit);gl_FragColor=vec4(c*uAlpha,uAlpha);}`;
  let program, loc, meshes;
  function compile(type, source) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader) || "shader");
    return shader;
  }
  function mesh(data, mode) {
    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
    return {buffer, count: data.length / 6, mode};
  }
  function setup() {
    program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error("link");
    gl.useProgram(program);
    loc = {};
    for (const name of ["aPos", "aNormal"]) loc[name] = gl.getAttribLocation(program, name);
    for (const name of ["uModel", "uViewProj", "uColor", "uAlpha", "uLit", "uLight"]) loc[name] = gl.getUniformLocation(program, name);
    meshes = {
      box: mesh(boxMesh(), gl.TRIANGLES), cylinder: mesh(roundMesh(20, .5, .5), gl.TRIANGLES),
      cone: mesh(roundMesh(20, 0, .5), gl.TRIANGLES), sphere: mesh(sphereMesh(), gl.TRIANGLES),
      edges: mesh(cubeEdges(), gl.LINES), frustum: mesh(frustumFaces(), gl.TRIANGLES), frustumEdges: mesh(frustumEdges(), gl.LINES),
    };
    gl.enableVertexAttribArray(loc.aPos);
    gl.enableVertexAttribArray(loc.aNormal);
    gl.uniform3fv(loc.uLight, unit([.45, .85, .35]));
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  }
  function draw(item, model, color, alpha = 1, lit = 1) {
    gl.bindBuffer(gl.ARRAY_BUFFER, item.buffer);
    gl.vertexAttribPointer(loc.aPos, 3, gl.FLOAT, false, 24, 0);
    gl.vertexAttribPointer(loc.aNormal, 3, gl.FLOAT, false, 24, 12);
    gl.uniformMatrix4fv(loc.uModel, false, model);
    gl.uniform3fv(loc.uColor, color);
    gl.uniform1f(loc.uAlpha, alpha);
    gl.uniform1f(loc.uLit, lit);
    gl.drawArrays(item.mode, 0, item.count);
  }

  // ---------- Theme colours from the site's CSS variables ----------
  const probe = document.createElement("span");
  probe.hidden = true;
  figure.append(probe);
  let palette = {};
  const mix = (a, b, t) => a.map((x, i) => x + (b[i] - x) * t);
  function cssColor(name) {
    probe.style.color = `var(${name})`;
    const parts = getComputedStyle(probe).color.match(/[\d.]+/g) || ["0", "0", "0"];
    return parts.slice(0, 3).map(x => Number(x) / 255);
  }
  function readPalette() {
    const [primary, surface, alt, text, muted, border, success, warning] =
      ["--primary", "--surface", "--surface-alt", "--text", "--muted", "--border", "--success", "--warning"].map(cssColor);
    palette = {
      primary, ground: surface, stripe: border, grid: mix(surface, border, .9), text,
      person: mix(text, surface, .35), car: mix(primary, surface, .45), steps: mix(muted, surface, .35),
      cone: warning, trunk: mix(warning, text, .45), crown: success, pole: mix(muted, surface, .2), screen: primary,
      phone: mix(text, alt, .1),
    };
  }

  // ---------- Scene (units are metres; the phone looks along -z) ----------
  const PHONE = [0, 1.3, 4.6];
  const RANGE = 9.5;
  const objects = [
    {name: "Человек", at: [-1.6, 0, .9], size: [.62, 1.72, .62], parts: [
      ["cylinder", [0, .62, 0], [.46, 1.24, .46], "person"], ["sphere", [0, 1.47, 0], [.4, .4, .4], "person"]]},
    {name: "Автомобиль", at: [2.1, 0, -1.3], size: [1.9, 1.45, 3.8], parts: [
      ["box", [0, .58, 0], [1.8, .62, 3.6], "car"], ["box", [0, 1.12, -.2], [1.5, .5, 1.9], "car"],
      ...[[-.9, 1.15], [.9, 1.15], [-.9, -1.15], [.9, -1.15]].map(([x, z]) => ["cylinder", [x, .32, z], [.62, .22, .62], "text", Math.PI / 2])]},
    {name: "Лестница", at: [-2.4, 0, -2.6], size: [1.7, 1.05, 1.7], parts: [0, 1, 2, 3].map(i =>
      ["box", [0, (i + 1) * .13, .6 - i * .4], [1.6, (i + 1) * .26, .4], "steps"])},
    {name: "Дорожный конус", at: [.45, 0, 1.4], size: [.5, .72, .5], parts: [
      ["box", [0, .03, 0], [.46, .06, .46], "cone"], ["cone", [0, .38, 0], [.36, .66, .36], "cone"]]},
    {name: "Дерево", at: [-3.5, 0, -.2], size: [1.5, 3.1, 1.5], parts: [
      ["cylinder", [0, .75, 0], [.24, 1.5, .24], "trunk"], ["sphere", [0, 2.2, 0], [1.5, 1.6, 1.5], "crown"]]},
    {name: "Столб", at: [3.6, 0, 1.9], size: [.35, 3.4, .35], parts: [
      ["cylinder", [0, 1.7, 0], [.18, 3.4, .18], "pole"], ["box", [-.35, 3.3, 0], [.8, .1, .14], "pole"]]},
  ];
  for (const item of objects) {
    item.seen = 0;
    const dx = item.at[0] - PHONE[0], dz = item.at[2] - PHONE[2];
    item.bearing = Math.atan2(-dx, -dz); // > 0: to the left of the phone
    item.distance = Math.max(.5, Math.hypot(dx, dz) - Math.max(item.size[0], item.size[2]) / 2);
    item.label = document.createElement("span");
    item.label.className = "scene3d-label";
    item.label.textContent = `${item.name} · ${item.distance.toFixed(1).replace(".", ",")} м`;
  }
  const labels = figure.querySelector(".scene3d-labels");
  labels.append(...objects.map(item => item.label));
  const speech = figure.querySelector(".scene3d-speech");
  const side = bearing => (bearing > .2 ? "слева" : bearing < -.2 ? "справа" : "впереди");

  // ---------- State ----------
  const root = document.documentElement;
  const reduced = () => root.dataset.motion === "reduce";
  const toggle = figure.querySelector("[data-scene-toggle]");
  let playing = !reduced(), onScreen = true, frame = 0, last = 0, time = 0;
  let yaw = .55, pitch = .5, sweep = 0, speechTimer = 0;

  function render(now) {
    frame = 0;
    const dt = Math.min(.05, last ? (now - last) / 1000 : 0);
    last = now;
    const animate = playing && !reduced();
    if (animate) time += dt;
    sweep = animate ? Math.sin(time * .55) * .78 : 0;

    const width = canvas.clientWidth, height = canvas.clientHeight;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

    const view = yaw + (animate ? Math.sin(time * .13) * .3 : 0);
    const target = [0, .7, .3], distance = width < 420 ? 13 : 11;
    const eye = [target[0] + Math.sin(view) * Math.cos(pitch) * distance, target[1] + Math.sin(pitch) * distance,
      target[2] + Math.cos(view) * Math.cos(pitch) * distance];
    const viewProj = mul(perspective(.7, width / Math.max(height, 1), .1, 80), lookAt(eye, target, [0, 1, 0]));
    gl.uniformMatrix4fv(loc.uViewProj, false, viewProj);

    // Ground, crossing and street.
    gl.depthMask(true);
    draw(meshes.box, trs(0, -.06, 0, 0, 11, .12, 10.5), palette.ground);
    for (let i = 0; i < 6; i++) draw(meshes.box, trs(-.2 + i * .62 - 1.4, .005, -4.2, 0, .34, .01, 1.6), palette.stripe, 1, .2);
    for (let i = -5; i <= 5; i++) {
      draw(meshes.box, trs(i, .003, 0, 0, .015, .005, 10.5), palette.grid, 1, 0);
      draw(meshes.box, trs(0, .003, i, 0, 11, .005, .015), palette.grid, 1, 0);
    }
    for (const item of objects) {
      for (const [shape, at, size, color, rz = 0] of item.parts) {
        draw(meshes[shape], trs(item.at[0] + at[0], at[1], item.at[2] + at[2], 0, size[0], size[1], size[2], rz), palette[color]);
      }
    }
    // The phone, its screen and the camera's field of view.
    draw(meshes.box, trs(PHONE[0], PHONE[1], PHONE[2] + .03, 0, .4, .8, .05), palette.phone);
    draw(meshes.box, trs(PHONE[0], PHONE[1], PHONE[2] + .06, 0, .34, .7, .01), palette.screen, 1, .3);

    // Detection: an object inside the sweeping field of view is marked.
    let newest = null;
    for (const item of objects) {
      const inView = Math.abs(item.bearing - sweep) < HALF_FOV * .92 && item.distance < RANGE;
      if (inView && item.seen < .5 && item.seen + dt * 4 >= .5) newest = item;
      item.seen = animate ? Math.min(1, Math.max(0, item.seen + (inView ? dt * 4 : -dt * 2.2))) : (inView ? 1 : 0);
    }
    gl.depthMask(false);
    for (const item of objects) {
      if (item.seen <= 0) continue;
      const [w, h, d] = item.size;
      const box = trs(item.at[0], h / 2, item.at[2], 0, w * 1.12, h * 1.08, d * 1.12);
      draw(meshes.box, box, palette.primary, .1 * item.seen, 0);
      draw(meshes.edges, box, palette.primary, item.seen, 0);
    }
    const cone = trs(PHONE[0], PHONE[1], PHONE[2] - .05, sweep, RANGE, RANGE, RANGE);
    draw(meshes.frustum, cone, palette.primary, .1, 0);
    draw(meshes.frustumEdges, cone, palette.primary, .55, 0);
    gl.depthMask(true);

    // Labels follow the boxes on screen.
    for (const item of objects) {
      const p = [item.at[0], item.size[1] * 1.08 + .15, item.at[2]];
      const clip = [0, 1, 2, 3].map(r => viewProj[r] * p[0] + viewProj[4 + r] * p[1] + viewProj[8 + r] * p[2] + viewProj[12 + r]);
      const visible = item.seen > .5 && clip[3] > 0;
      item.label.classList.toggle("is-visible", visible);
      if (visible) {
        const x = (clip[0] / clip[3] * .5 + .5) * width, y = (1 - (clip[1] / clip[3] * .5 + .5)) * height;
        item.label.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -100%)`;
      }
    }
    if (newest && animate) say(newest);
    if (animate && onScreen) request();
  }
  /** What the app would say about the newest object. */
  function say(item) {
    speech.textContent = `«${item.name}, ${item.distance.toFixed(1).replace(".", ",")} метра, ${side(item.bearing - sweep)}»`;
    speech.classList.add("is-visible");
    clearTimeout(speechTimer);
    speechTimer = setTimeout(() => speech.classList.remove("is-visible"), 2600);
  }
  function request() {
    if (!frame) frame = requestAnimationFrame(render);
  }
  function redraw() {
    last = 0;
    request();
  }
  function syncControls() {
    toggle.hidden = reduced();
    toggle.textContent = playing ? "Остановить" : "Продолжить";
    toggle.setAttribute("aria-label", playing ? "Остановить анимацию сцены" : "Продолжить анимацию сцены");
  }

  try {
    setup();
    readPalette();
  } catch (_) {
    return; // Shader or driver trouble: keep the illustration.
  }
  figure.hidden = false;
  if (fallback) fallback.hidden = true;
  figure.closest(".hero-visual")?.classList.add("has-scene");
  syncControls();
  redraw();

  toggle.addEventListener("click", () => {
    playing = !playing;
    syncControls();
    if (!playing) speech.classList.remove("is-visible");
    redraw();
  });
  for (const [selector, step] of [["[data-scene-left]", -.35], ["[data-scene-right]", .35]]) {
    figure.querySelector(selector).addEventListener("click", () => { yaw += step; redraw(); });
  }
  // Drag to look around (horizontal on touch, so the page still scrolls).
  const stage = figure.querySelector(".scene3d-stage");
  let drag = null;
  stage.addEventListener("pointerdown", event => {
    drag = {x: event.clientX, y: event.clientY, yaw, pitch};
    stage.setPointerCapture(event.pointerId);
  });
  stage.addEventListener("pointermove", event => {
    if (!drag) return;
    yaw = drag.yaw - (event.clientX - drag.x) * .008;
    pitch = Math.min(1.15, Math.max(.18, drag.pitch + (event.clientY - drag.y) * .005));
    redraw();
  });
  for (const type of ["pointerup", "pointercancel"]) stage.addEventListener(type, () => { drag = null; });

  document.addEventListener("navisense:preferences", () => {
    readPalette();
    if (reduced()) speech.classList.remove("is-visible");
    syncControls();
    redraw();
  });
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(entries => {
      onScreen = entries.some(entry => entry.isIntersecting);
      if (onScreen) redraw();
    }).observe(figure);
  }
  if ("ResizeObserver" in window) new ResizeObserver(redraw).observe(stage);
  canvas.addEventListener("webglcontextlost", event => {
    event.preventDefault();
    if (frame) cancelAnimationFrame(frame);
    figure.hidden = true;
    if (fallback) fallback.hidden = false;
    figure.closest(".hero-visual")?.classList.remove("has-scene");
  });
})();
