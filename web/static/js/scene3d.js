/* NaviSense home page: a small 3D street seen two ways.
 *
 * Overview: the street from above. A pedestrian holds a phone whose camera
 * sweeps the street; hazards get a label and a spoken line, the rest only a
 * quiet label.
 * Walk ("Пройтись с NaviSense"): the camera flies to the pedestrian's
 * shoulder, dives into the phone and walks the street through its camera.
 * Every frame the scene ranks what the camera sees the way the app does: only
 * the hazard on the walking path is announced, people, trees and parked cars
 * stay quiet. At the end the camera pulls back and shows the route.
 *
 * Plain WebGL 1, no libraries and nothing inline, so the page keeps its
 * Content-Security-Policy ('self' only). Progressive enhancement: the figure
 * stays hidden and the static phone illustration stays visible unless WebGL
 * starts. The scene is the page's demonstration, so it moves even when the
 * system asks for less motion (html[data-motion=reduce] still calms the rest
 * of the page). Only the site's own "Уменьшить анимации" switch
 * (html[data-motion-choice=reduce]) draws the overview still and turns the
 * walk into steps with a "Далее" button. Auto-motion has a pause button
 * (WCAG 2.2.2) and pauses off-screen. Sound (footsteps, street, the app's
 * voice and vibration) starts only from the click on "Пройтись" and can be
 * muted.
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
  const ortho = (l, r, b, t, n, f) => Float32Array.of(2 / (r - l), 0, 0, 0, 0, 2 / (t - b), 0, 0, 0, 0, -2 / (f - n), 0,
    -(r + l) / (r - l), -(t + b) / (t - b), -(f + n) / (f - n), 1);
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
  const clamp = (x, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, x));
  const lerp = (a, b, t) => a + (b - a) * t;
  const lerpV = (a, b, t) => a.map((x, i) => lerp(x, b[i], t));
  const bezier = (a, b, c, t) => lerpV(lerpV(a, b, t), lerpV(b, c, t), t);
  const ease = t => { t = clamp(t); return t < .5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2; };
  const span = (t, a, b) => clamp((t - a) / (b - a));
  const wrap = (x, a, b) => a + ((((x - a) % (b - a)) + (b - a)) % (b - a));
  const pingpong = (x, a, b) => {
    const l = b - a, m = ((x % (2 * l)) + 2 * l) % (2 * l);
    return a + (m < l ? m : 2 * l - m);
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
  function ringMesh(inner, segments = 48) { // flat annulus on y = 0, outer radius .5
    const v = [];
    const p = (a, r) => [Math.cos(a) * r, 0, Math.sin(a) * r, 0, 1, 0];
    for (let i = 0; i < segments; i++) {
      const a0 = (i / segments) * Math.PI * 2, a1 = ((i + 1) / segments) * Math.PI * 2;
      v.push(...p(a0, .5), ...p(a1, .5), ...p(a1, inner / 2), ...p(a0, .5), ...p(a1, inner / 2), ...p(a0, inner / 2));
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

  // ---------- GL program: soft light and distance fog ----------
  const VERTEX = `attribute vec3 aPos;attribute vec3 aNormal;uniform mat4 uModel;uniform mat4 uViewProj;varying vec3 vNormal;varying vec3 vWorld;
void main(){vec4 w=uModel*vec4(aPos,1.0);vWorld=w.xyz;vNormal=(uModel*vec4(aNormal,0.0)).xyz;gl_Position=uViewProj*w;}`;
  const HIGHP = "#ifdef GL_FRAGMENT_PRECISION_HIGH\nprecision highp float;\n#else\nprecision mediump float;\n#endif\n";
  const FRAGMENT = HIGHP + `uniform vec3 uColor;uniform float uAlpha;uniform float uLit;uniform vec3 uLight;uniform vec3 uEye;uniform vec3 uFog;uniform vec2 uFogRange;
uniform sampler2D uShadow;uniform mat4 uShadowMat;uniform float uShadowK;uniform float uShadowTexel;varying vec3 vNormal;varying vec3 vWorld;
float unpack(vec4 c){return dot(c,vec4(1.0,1.0/255.0,1.0/65025.0,1.0/16581375.0));}
float shade(float ndl){if(uShadowK<=0.0||ndl<=0.0)return 1.0;vec4 p=uShadowMat*vec4(vWorld,1.0);vec3 q=p.xyz/p.w*0.5+0.5;
if(q.x<0.0||q.x>1.0||q.y<0.0||q.y>1.0||q.z>1.0)return 1.0;float bias=0.0006+0.0022*(1.0-ndl);float s=0.0;
for(int x=-1;x<=1;x++)for(int y=-1;y<=1;y++){s+=step(q.z-bias,unpack(texture2D(uShadow,q.xy+vec2(float(x),float(y))*uShadowTexel)));}
return mix(1.0,s/9.0,uShadowK);}
void main(){vec3 n=normalize(vNormal+vec3(0.0,1e-5,0.0));float ndl=dot(n,uLight);float diffuse=max(ndl,0.0);float sh=shade(ndl);float sky=0.5+0.5*n.y;
vec3 lit=uColor*(0.40+0.30*sky+0.48*diffuse*sh)*(0.66+0.34*sh);vec3 c=mix(uColor,lit,uLit);
float f=smoothstep(uFogRange.x,uFogRange.y,distance(vWorld,uEye));c=mix(c,uFog,f*0.85);gl_FragColor=vec4(c*uAlpha,uAlpha);}`;
  // Depth from the sun, packed into RGBA so plain WebGL 1 can store it.
  const DEPTH_VERTEX = `attribute vec3 aPos;attribute vec3 aNormal;uniform mat4 uModel;uniform mat4 uViewProj;
void main(){gl_Position=uViewProj*uModel*vec4(aPos,1.0);}`;
  const DEPTH_FRAGMENT = HIGHP + `vec4 pack(float d){vec4 e=fract(d*vec4(1.0,255.0,65025.0,16581375.0));e-=e.yzww*vec4(1.0/255.0,1.0/255.0,1.0/255.0,0.0);return e;}
void main(){gl_FragColor=pack(gl_FragCoord.z);}`;
  // ---------- Post-processing: the frame is drawn into a texture first, then finished here.
  const POST_VERTEX = `attribute vec3 aPos;attribute vec3 aNormal;varying vec2 vUv;void main(){vUv=aPos.xy*0.5+0.5;gl_Position=vec4(aPos.xy,0.0,1.0);}`;
  const BRIGHT_FRAGMENT = `precision mediump float;uniform sampler2D uTex;uniform float uThreshold;varying vec2 vUv;
void main(){vec4 c=texture2D(uTex,vUv);float l=dot(c.rgb,vec3(0.2126,0.7152,0.0722));float k=smoothstep(uThreshold,uThreshold+0.25,l);gl_FragColor=vec4(c.rgb*k,k*c.a);}`;
  // 9-tap Gaussian in 5 fetches (linear sampling).
  const BLUR_FRAGMENT = `precision mediump float;uniform sampler2D uTex;uniform vec2 uStep;varying vec2 vUv;
void main(){vec4 c=texture2D(uTex,vUv)*0.227027;c+=(texture2D(uTex,vUv+uStep*1.3846)+texture2D(uTex,vUv-uStep*1.3846))*0.316216;
c+=(texture2D(uTex,vUv+uStep*3.2308)+texture2D(uTex,vUv-uStep*3.2308))*0.070270;gl_FragColor=c;}`;
  // FXAA, depth of field / tilt-shift, bloom, a gentle filmic grade and a vignette, on premultiplied colour.
  const COMPOSITE_FRAGMENT = HIGHP + `uniform sampler2D uScene;uniform sampler2D uBloom;uniform sampler2D uBlur;uniform sampler2D uDepth;
uniform vec2 uPx;uniform float uBloomK;uniform float uDof;uniform float uFocus;uniform float uNear;uniform float uFar;uniform float uTilt;
uniform float uVignette;uniform float uGrade;varying vec2 vUv;
vec4 fxaa(vec2 uv){vec4 nw=texture2D(uScene,uv+vec2(-1.0,-1.0)*uPx);vec4 ne=texture2D(uScene,uv+vec2(1.0,-1.0)*uPx);
vec4 sw=texture2D(uScene,uv+vec2(-1.0,1.0)*uPx);vec4 se=texture2D(uScene,uv+vec2(1.0,1.0)*uPx);vec4 m=texture2D(uScene,uv);
vec3 L=vec3(0.299,0.587,0.114);float lnw=dot(nw.rgb,L)+nw.a*0.1;float lne=dot(ne.rgb,L)+ne.a*0.1;float lsw=dot(sw.rgb,L)+sw.a*0.1;
float lse=dot(se.rgb,L)+se.a*0.1;float lm=dot(m.rgb,L)+m.a*0.1;
float lmin=min(lm,min(min(lnw,lne),min(lsw,lse)));float lmax=max(lm,max(max(lnw,lne),max(lsw,lse)));
vec2 dir=vec2(-((lnw+lne)-(lsw+lse)),(lnw+lsw)-(lne+lse));float red=max((lnw+lne+lsw+lse)*0.03125,0.0078125);
float rcp=1.0/(min(abs(dir.x),abs(dir.y))+red);dir=clamp(dir*rcp,-8.0,8.0)*uPx;
vec4 a=0.5*(texture2D(uScene,uv+dir*(1.0/3.0-0.5))+texture2D(uScene,uv+dir*(2.0/3.0-0.5)));
vec4 b=a*0.5+0.25*(texture2D(uScene,uv-dir*0.5)+texture2D(uScene,uv+dir*0.5));float lb=dot(b.rgb,L)+b.a*0.1;
return (lb<lmin||lb>lmax)?a:b;}
float depthAt(vec2 uv){float z=texture2D(uDepth,uv).r*2.0-1.0;return 2.0*uNear*uFar/(uFar+uNear-z*(uFar-uNear));}
void main(){vec4 c=fxaa(vUv);float coc=uTilt*smoothstep(0.16,0.5,abs(vUv.y-0.47));
if(uDof>0.0){float d=depthAt(vUv);coc=max(coc,uDof*clamp(abs(d-uFocus)/(uFocus*0.8+0.05),0.0,1.0));}
c=mix(c,texture2D(uBlur,vUv),clamp(coc,0.0,1.0));vec3 g=texture2D(uBloom,vUv).rgb*uBloomK;vec3 rgb=c.rgb+g;
float a=max(c.a,min(1.0,max(g.r,max(g.g,g.b))));vec3 t=rgb*(2.51*rgb+0.03)/(rgb*(2.43*rgb+0.59)+0.14);rgb=mix(rgb,t*a,uGrade);
float v=smoothstep(0.95,0.32,length((vUv-0.5)*vec2(1.0,0.8)));rgb*=mix(1.0,v,uVignette);gl_FragColor=vec4(min(rgb,vec3(a)),a);}`;
  // The phone screen shows what its camera sees: the scene is drawn from the lens into a texture.
  const SCREEN_VERTEX = `attribute vec3 aPos;attribute vec3 aNormal;uniform mat4 uModel;uniform mat4 uViewProj;varying vec2 vUv;
void main(){vUv=aNormal.xy;gl_Position=uViewProj*uModel*vec4(aPos,1.0);}`;
  const SCREEN_FRAGMENT = `precision mediump float;uniform sampler2D uTex;uniform float uGlow;varying vec2 vUv;
void main(){vec3 c=texture2D(uTex,vUv).rgb;float edge=smoothstep(0.0,0.04,min(min(vUv.x,1.0-vUv.x),min(vUv.y,1.0-vUv.y)));
gl_FragColor=vec4(c*(0.85+uGlow)*mix(0.55,1.0,edge),1.0);}`;
  const SCREEN_W = 256, SCREEN_H = 512;
  let loc, meshes, mainProgram, screenProgram, screenLoc, screenTarget = null;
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
  function link(vertex, fragment) {
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, vertex));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, fragment));
    gl.bindAttribLocation(program, 0, "aPos"); // both programs share the vertex layout
    gl.bindAttribLocation(program, 1, "aNormal");
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error("link");
    return program;
  }
  /** Off-screen colour + depth target for the phone screen; null if the driver refuses (the screen stays plain). */
  function makeScreenTarget() {
    const texture = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, SCREEN_W, SCREEN_H, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    const depth = gl.createRenderbuffer();
    gl.bindRenderbuffer(gl.RENDERBUFFER, depth);
    gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, SCREEN_W, SCREEN_H);
    const buffer = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, buffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth);
    const ok = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return ok ? {texture, buffer} : null;
  }
  /** Off-screen colour target; depth is a renderbuffer, a texture (for depth of field) or none. */
  function target(w, h, depth = null, filter = gl.LINEAR) {
    const texture = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, filter], [gl.TEXTURE_MAG_FILTER, filter], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE],
      [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    const buffer = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, buffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    let depthTexture = null, depthBuffer = null;
    if (depth === "texture") {
      depthTexture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, depthTexture);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.DEPTH_COMPONENT, w, h, 0, gl.DEPTH_COMPONENT, gl.UNSIGNED_INT, null);
      for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE],
        [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, depthTexture, 0);
    } else if (depth) {
      depthBuffer = gl.createRenderbuffer();
      gl.bindRenderbuffer(gl.RENDERBUFFER, depthBuffer);
      gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, w, h);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depthBuffer);
    }
    const ok = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    if (!ok) throw new Error("framebuffer");
    return {buffer, texture, depthTexture, depthBuffer, w, h};
  }
  function freeTarget(t) {
    if (!t) return;
    gl.deleteFramebuffer(t.buffer);
    gl.deleteTexture(t.texture);
    if (t.depthTexture) gl.deleteTexture(t.depthTexture);
    if (t.depthBuffer) gl.deleteRenderbuffer(t.depthBuffer);
  }
  const SHADOW_SIZE = 2048;
  let shadow = null, pass = "color";
  function setupShadows() {
    const program = link(DEPTH_VERTEX, DEPTH_FRAGMENT);
    shadow = {program, map: target(SHADOW_SIZE, SHADOW_SIZE, "buffer", gl.NEAREST), loc: {
      uModel: gl.getUniformLocation(program, "uModel"), uViewProj: gl.getUniformLocation(program, "uViewProj")}};
  }
  const post = {ok: false, depthTextures: false, w: 0, h: 0};
  function setupPost() {
    post.depthTextures = !!gl.getExtension("WEBGL_depth_texture");
    const uniforms = (program, names) => Object.fromEntries(names.map(n => [n, gl.getUniformLocation(program, n)]));
    const bright = link(POST_VERTEX, BRIGHT_FRAGMENT), blur = link(POST_VERTEX, BLUR_FRAGMENT), composite = link(POST_VERTEX, COMPOSITE_FRAGMENT);
    Object.assign(post, {
      bright: {program: bright, loc: uniforms(bright, ["uTex", "uThreshold"])},
      blur: {program: blur, loc: uniforms(blur, ["uTex", "uStep"])},
      composite: {program: composite, loc: uniforms(composite, ["uScene", "uBloom", "uBlur", "uDepth", "uPx", "uBloomK", "uDof", "uFocus",
        "uNear", "uFar", "uTilt", "uVignette", "uGrade"])},
      ok: true,
    });
  }
  /** (Re)creates the frame-sized targets: the scene at full size, bloom and blur at half size. */
  function postTargets(w, h) {
    if (post.w === w && post.h === h && post.scene) return;
    for (const name of ["scene", "a", "b", "c", "d"]) freeTarget(post[name]);
    const hw = Math.max(1, w >> 1), hh = Math.max(1, h >> 1);
    Object.assign(post, {w, h, scene: target(w, h, post.depthTextures ? "texture" : "buffer"),
      a: target(hw, hh), b: target(hw, hh), c: target(hw, hh), d: target(hw, hh)});
  }
  function setup() {
    const program = mainProgram = link(VERTEX, FRAGMENT);
    gl.useProgram(program);
    loc = {aPos: 0, aNormal: 1};
    for (const name of ["uModel", "uViewProj", "uColor", "uAlpha", "uLit", "uLight", "uEye", "uFog", "uFogRange",
      "uShadow", "uShadowMat", "uShadowK", "uShadowTexel"]) {
      loc[name] = gl.getUniformLocation(program, name);
    }
    gl.uniform1i(loc.uShadow, 1);
    gl.uniform1f(loc.uShadowK, 0);
    try { setupShadows(); } catch (_) { shadow = null; }
    try { setupPost(); } catch (_) { post.ok = false; }
    gl.useProgram(program);
    try {
      screenProgram = link(SCREEN_VERTEX, SCREEN_FRAGMENT);
      screenLoc = {};
      for (const name of ["uModel", "uViewProj", "uTex", "uGlow"]) screenLoc[name] = gl.getUniformLocation(screenProgram, name);
      screenTarget = makeScreenTarget();
    } catch (_) {
      screenTarget = null;
    }
    meshes = {
      box: mesh(boxMesh(), gl.TRIANGLES), cylinder: mesh(roundMesh(24, .5, .5), gl.TRIANGLES),
      cone: mesh(roundMesh(24, 0, .5), gl.TRIANGLES), sphere: mesh(sphereMesh(), gl.TRIANGLES),
      ring: mesh(ringMesh(.82), gl.TRIANGLES), disc: mesh(ringMesh(0, 28), gl.TRIANGLES),
      // Unit quad in the xy plane; the "normal" slot carries uv, mirrored in x so the image reads correctly from behind the phone.
      full: mesh([-1, -1, 0, 0, 0, 0, 3, -1, 0, 0, 0, 0, -1, 3, 0, 0, 0, 0], gl.TRIANGLES), // one triangle over the whole frame
      quad: mesh([[-.5, -.5], [.5, -.5], [.5, .5], [-.5, -.5], [.5, .5], [-.5, .5]].flatMap(([x, y]) => [x, y, 0, .5 - x, y + .5, 0]), gl.TRIANGLES),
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
    if (pass === "shadow" && (alpha < 1 || item.mode !== gl.TRIANGLES)) return; // only solid shapes cast shadows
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
  const isNight = () => document.documentElement.dataset.bsTheme === "dark";
  function readPalette() {
    const [primary, surface, alt, text, muted, border, success, warning, error, secondary, background] =
      ["--primary", "--surface", "--surface-alt", "--text", "--muted", "--border", "--success", "--warning", "--error",
        "--secondary", "--background"].map(cssColor);
    palette = {
      primary, error, fog: secondary, ground: surface, tile: mix(surface, border, .8), stripe: mix(border, text, .12),
      road: mix(alt, text, .1), curb: mix(surface, muted, .28), grass: mix(success, surface, .74),
      building: mix(alt, muted, .16), window: mix(primary, alt, .55), door: mix(text, alt, .55),
      person: mix(text, surface, .35), user: mix(primary, text, .12), car: mix(primary, surface, .45),
      steps: mix(muted, surface, .35), porch: mix(muted, surface, .5), cone: warning, trunk: mix(warning, text, .45),
      crown: success, pole: mix(muted, surface, .2), screen: primary, phone: [.07, .08, .1],
      metal: mix(muted, surface, .12), hole: mix(background, [0, 0, 0], .8), bin: mix(success, text, .35),
      bench: mix(warning, muted, .55), shadow: [0, 0, 0],
      skin: mix([.86, .69, .56], surface, .12), hair: mix([.22, .16, .12], text, .1), pants: mix(text, alt, .62),
      shirtA: mix(error, surface, .3), shirtB: mix(success, surface, .25), shirtC: mix(warning, surface, .3), shoe: mix(text, background, .55),
      car2: mix(error, surface, .5), dog: mix([.62, .43, .25], surface, .1), frame: mix(error, text, .2), tyre: [.08, .08, .1],
      // Evening in the dark theme: warm windows and lamps, lit pools on the pavement, headlights.
      glow: [1, .78, .46], windowLit: [1, .83, .55], lamp: isNight() ? [1, .9, .7] : mix(muted, surface, .4),
      headlight: isNight() ? [1, .96, .85] : mix(text, surface, .75), taillight: mix(error, [1, 0, 0], .5),
    };
  }

  // ---------- Scene (units are metres; the street runs along z, walking goes to -z) ----------
  const START = [0, 6.4];
  const LAMPS = [3.4, -16, 13]; // decorative lamps; the pole item at z -6.2 has its own
  const RANGE = 11;
  const CORRIDOR = .55; // half the width of the walking path the app cares about
  const CURB = 2.2;
  const PERSON = []; // people are articulated figures, see drawHuman
  /** Parts: [shape, offset, size, colour, rz = 0, ry = 0, lit = 1]. */
  const items = [
    {key: "manhole", name: "Люк", at: [-.2, 0, 1.6], size: [.86, .12, .86], weight: 1, flat: true, parts: [
      ["cylinder", [0, .007, 0], [.74, .012, .74], "hole", 0, 0, 0],
      ["cylinder", [.4, .075, .2], [.78, .05, .78], "metal", .13],
      ...[-.2, 0, .2].map(dz => ["box", [.4, .104, .2 + dz], [.6, .012, .05], "hole", .13])]},
    {key: "cone", name: "Дорожный конус", at: [1.05, 0, -2.4], size: [.5, .72, .5], weight: .85, parts: [
      ["box", [0, .03, 0], [.46, .06, .46], "cone"], ["cone", [0, .38, 0], [.36, .66, .36], "cone"]]},
    {key: "stairs", name: "Лестница", at: [0, 0, -9.9], size: [3.2, 1, 1.6], weight: .95, flat: true, parts: [0, 1, 2, 3].map(i =>
      ["box", [0, (i + 1) * .125, .6 - i * .4], [3.2, (i + 1) * .25, .4], "steps"])},
    {key: "pole", name: "Столб", at: [2.05, 0, -6.2], size: [.3, 3.4, .3], weight: .8, parts: [
      ["cylinder", [0, 1.7, 0], [.18, 3.4, .18], "pole"], ["box", [-.4, 3.3, 0], [.9, .08, .12], "pole"],
      ["box", [-.8, 3.22, 0], [.3, .08, .2], "pole"], ["box", [-.8, 3.16, 0], [.24, .04, .14], "lamp", 0, 0, 0]]},
    {key: "bench", name: "Скамейка", at: [-1.8, 0, -.9], size: [.6, .85, 1.6], weight: .5, parts: [
      ["box", [0, .45, 0], [.5, .07, 1.6], "bench"], ["box", [-.22, .72, 0], [.06, .42, 1.6], "bench"],
      ["box", [0, .21, -.65], [.44, .42, .08], "pole"], ["box", [0, .21, .65], [.44, .42, .08], "pole"]]},
    {key: "tree", name: "Дерево", at: [-3, 0, 3.4], size: [1.5, 3.1, 1.5], weight: .4, parts: [
      ["cylinder", [0, .75, 0], [.24, 1.5, .24], "trunk"], ["sphere", [0, 2.2, 0], [1.5, 1.6, 1.5], "crown"]]},
    {key: "tree", name: "Дерево", at: [-3, 0, -6.4], size: [1.5, 3.1, 1.5], weight: .4, parts: [
      ["cylinder", [0, .75, 0], [.24, 1.5, .24], "trunk"], ["sphere", [0, 2.3, 0], [1.6, 1.7, 1.6], "crown"]]},
    {key: "car", name: "Автомобиль", at: [3.4, 0, -.4], size: [1.9, 1.45, 3.8], weight: .9, parts: [
      ["box", [0, .58, 0], [1.8, .62, 3.6], "car"], ["box", [0, 1.12, -.2], [1.5, .5, 1.9], "car"],
      ["box", [0, 1.12, -.2], [1.52, .3, 1.7], "window"],
      ["box", [-.62, .66, -1.81], [.32, .12, .03], "headlight", 0, 0, 0], ["box", [.62, .66, -1.81], [.32, .12, .03], "headlight", 0, 0, 0],
      ["box", [-.65, .7, 1.81], [.26, .1, .03], "taillight", 0, 0, 0], ["box", [.65, .7, 1.81], [.26, .1, .03], "taillight", 0, 0, 0],
      ...[[-.9, 1.15], [.9, 1.15], [-.9, -1.15], [.9, -1.15]].map(([x, z]) => ["cylinder", [x, .32, z], [.62, .22, .62], "hole", Math.PI / 2])]},
    {key: "bin", name: "Мусорный бак", at: [1.95, 0, 5.3], size: [.5, .9, .5], weight: .5, parts: [
      ["cylinder", [0, .42, 0], [.46, .84, .46], "bin"], ["cylinder", [0, .87, 0], [.52, .06, .52], "bin"]]},
    {key: "person", name: "Человек", size: [.6, 1.72, .6], weight: .25, parts: PERSON, shirt: "shirtA", move: {
      overview: c => [-1.1, pingpong(c * 1.1 + 4, -7, 5)], walk: t => [-1.1, -5 + 1.25 * t]}},
    {key: "person", name: "Человек", size: [.6, 1.72, .6], weight: .25, parts: PERSON, shirt: "shirtB", move: {
      overview: c => [1.6, pingpong(9 - c * .9, -8, 3.5)], walk: t => [1.6, Math.max(-8.2, 3.4 - .95 * t)]}},
    // Street life the app sees and keeps quiet about: traffic on the road, a dog on a lead by the tree.
    {key: "car", name: "Автомобиль", size: [1.9, 1.45, 3.8], weight: .9, traffic: true, parts: [
      ["box", [0, .58, 0], [1.8, .62, 3.6], "car2"], ["box", [0, 1.12, .2], [1.5, .5, 1.9], "car2"],
      ["box", [0, 1.12, .2], [1.52, .3, 1.7], "window"],
      ["box", [-.62, .66, 1.81], [.32, .12, .03], "headlight", 0, 0, 0], ["box", [.62, .66, 1.81], [.32, .12, .03], "headlight", 0, 0, 0],
      ["box", [-.65, .7, -1.81], [.26, .1, .03], "taillight", 0, 0, 0], ["box", [.65, .7, -1.81], [.26, .1, .03], "taillight", 0, 0, 0],
      ...[[-.9, 1.15], [.9, 1.15], [-.9, -1.15], [.9, -1.15]].map(([x, z]) => ["cylinder", [x, .32, z], [.62, .22, .62], "hole", Math.PI / 2])],
      move: {overview: c => [5.9, wrap(-45 + 9 * c, -45, 35)], walk: t => [5.9, wrap(-45 + 9 * (walk.clock0 + t), -45, 35)]}},
    {key: "bike", name: "Велосипед", size: [.6, 1.7, 1.75], weight: .9, traffic: true, parts: [],
      move: {overview: c => [7.4, wrap(30 - 5.5 * c, -45, 35)], walk: t => [7.4, wrap(30 - 5.5 * (walk.clock0 + t), -45, 35)]}},
    {key: "person", name: "Человек", at: [-1.85, 0, -7.4], size: [.6, 1.72, .6], weight: .25, parts: PERSON, shirt: "shirtC", ry: Math.PI / 2},
    {key: "dog", name: "Собака", size: [.3, .5, .75], weight: .25, parts: [], move: {
      overview: c => [-1.3, pingpong(c * 1.1, -8.3, -6.6)], walk: t => [-1.3, pingpong((walk.clock0 + t) * 1.1, -8.3, -6.6)]}},
  ];
  /** Why the app keeps quiet about an object that is not on the path. */
  const QUIET = {person: "не мешает", dog: "не мешает", car: "на дороге", bike: "на дороге", tree: "в стороне", bench: "в стороне",
    bin: "в стороне", pole: "в стороне"};
  /** The app's spoken word and rule priority per class (lib/services/safety_service.dart, _rules). */
  const RULES = {manhole: ["люк", 3], stairs: ["лестница", 3], cone: ["дорожный конус", 2], pole: ["столб", 2], car: ["автомобиль", 2],
    person: ["человек", 1], dog: ["собака", 1], bike: ["велосипед", 2], tree: ["дерево", 1], bench: ["скамейка", 1], bin: ["мусорный бак", 1]};
  /** The app's vibration patterns, [off, on, off, on, ...] ms (lib/services/haptic_alert_service.dart). */
  const HAPTIC = {danger: [0, 90, 60, 90, 60, 90, 60, 90, 60, 90], center: [0, 450], left: [0, 120, 120, 120],
    right: [0, 120, 120, 120, 120, 120]};
  /** Typical detector confidence per class for the illustration; it wobbles a little frame to frame. */
  const CONFIDENCE = {manhole: .87, cone: .91, stairs: .84, pole: .76, bench: .68, tree: .72, car: .93, bin: .64, person: .81, dog: .79, bike: .83};
  items.forEach((item, i) => { item.id = i; });
  for (const item of items) {
    Object.assign(item, {travel: 0, amp: 0, ry: item.ry ?? Math.PI, age: 0, gone: 0, lockAt: -1, shown: null});
    item.seen = 0;
    item.pos = item.at || [0, 0, 0];
    item.from = item.pos;
    item.label = document.createElement("span");
    item.label.className = "scene3d-label";
    item.box = document.createElement("div");
    item.box.className = "scene3d-box";
    item.tag = document.createElement("span");
    item.tag.className = "scene3d-box-tag";
    item.conf = document.createElement("span");
    item.conf.className = "scene3d-box-conf";
    item.box.append(item.tag, item.conf);
  }
  items.find(item => item.key === "person" && item.shirt === "shirtC").lead = items.find(item => item.key === "dog").lead = {hand: null};
  const $ = selector => figure.querySelector(selector);
  const stage = $(".scene3d-stage");
  $(".scene3d-labels").append(...items.map(item => item.label));
  $("[data-hud-boxes]").append(...items.map(item => item.box));
  const speech = $(".scene3d-speech");
  const setText = (element, text) => { if (element.textContent !== text) element.textContent = text; };
  const comma = x => x.toFixed(1).replace(".", ",");

  /** Ported from lib/services/distance_estimator.dart: "полметра", "1,5 метра", "3 метра". */
  const plural = (n, one, few, many) => {
    const m10 = n % 10, m100 = n % 100;
    return m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many;
  };
  function spokenMeters(meters, genitive = false) {
    const rounded = meters < 2 ? Math.max(.5, Math.round(meters * 2) / 2) : Math.round(meters);
    if (rounded === .5) return genitive ? "полуметра" : "полметра";
    if (rounded !== Math.round(rounded)) return `${comma(rounded)} метра`;
    if (genitive) return `${rounded} ${rounded === 1 ? "метра" : "метров"}`;
    return `${rounded} ${plural(rounded, "метр", "метра", "метров")}`;
  }

  // ---------- The walk: route, timing and camera ----------
  const WAYPOINTS = [START, [0, 4.2], [.8, 2.6], [.78, .9], [.8, -.6], [.1, -1.9], [-.15, -3.2], [0, -4.8], [0, -8.25]];
  const route = (() => {
    const points = [];
    for (let i = 0; i < WAYPOINTS.length - 1; i++) { // Catmull-Rom through the waypoints
      const p0 = WAYPOINTS[Math.max(0, i - 1)], p1 = WAYPOINTS[i], p2 = WAYPOINTS[i + 1], p3 = WAYPOINTS[Math.min(WAYPOINTS.length - 1, i + 2)];
      for (let k = 0; k < 16; k++) {
        const u = k / 16, u2 = u * u, u3 = u2 * u;
        points.push([0, 1].map(j => .5 * (2 * p1[j] + (p2[j] - p0[j]) * u + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * u2
          + (3 * p1[j] - p0[j] - 3 * p2[j] + p3[j]) * u3)));
      }
    }
    points.push(WAYPOINTS.at(-1));
    let s = 0;
    return points.map((p, i) => {
      if (i) s += Math.hypot(p[0] - points[i - 1][0], p[1] - points[i - 1][1]);
      return {x: p[0], z: p[1], s};
    });
  })();
  const LENGTH = route.at(-1).s;
  function pointAt(s) {
    s = clamp(s, 0, LENGTH);
    let i = 1;
    while (i < route.length - 1 && route[i].s < s) i++;
    const a = route[i - 1], b = route[i], k = (s - a.s) / ((b.s - a.s) || 1);
    return [lerp(a.x, b.x, k), lerp(a.z, b.z, k)];
  }
  /** Where the walker (and the phone) faces: the route direction, averaged over the next 1.5 m. */
  function heading(s) {
    let x = 0, z = 0;
    for (let k = 0; k < 6; k++) {
      const a = pointAt(s + k * .3 - .1), b = pointAt(s + k * .3 + .2);
      x += b[0] - a[0];
      z += b[1] - a[1];
    }
    const l = Math.hypot(x, z);
    return l < 1e-4 ? [0, -1] : [x / l, z / l];
  }
  const sOfZ = z => (route.find(p => p.z <= z) || route.at(-1)).s;
  const SPEED = 1.05, EYE = 1.3;
  /**
   * How the pedestrian moves: walks, and at each warning stops (the brake lasts as long as the app's
   * 450 ms vibration), stands while the phone speaks, then walks on around the obstacle. The stops are
   * where a hazard comes within 3.4 m on the path, the same test that makes the app speak (rankForWalk).
   */
  const BRAKE = .45, LISTEN = 1.5, PICKUP = .6, WARN_AT = 3.4;
  function stopPoints() {
    const stops = [];
    for (const item of items) {
      if (item.move || item.weight < .6 || item.pos[0] >= CURB) continue;
      for (let s = 0; s < LENGTH; s += .02) {
        const p = pointAt(s), h = heading(s), right = [-h[1], h[0]], rel = [item.pos[0] - p[0], item.pos[2] - p[1]];
        const half = (Math.abs(right[0]) * item.size[0] + Math.abs(right[1]) * item.size[2]) / 2;
        const ahead = rel[0] * h[0] + rel[1] * h[1] - (Math.abs(h[0]) * item.size[0] + Math.abs(h[1]) * item.size[2]) / 2;
        if (Math.abs(rel[0] * right[0] + rel[1] * right[1]) < CORRIDOR + half && ahead > -.3 && ahead < WARN_AT) {
          if (LENGTH - s > 1.5) stops.push(s); // the last one is the end of the walk anyway
          break;
        }
      }
    }
    return stops.sort((a, b) => a - b);
  }
  const motion = (() => { // distance and speed over time, sampled at 120 Hz
    const dt = 1 / 120, stops = stopPoints(), s = [0], v = [0], held = [];
    let pos = 0, speed = 0, next = 0, phase = "walk", wait = 0, t = 0;
    const brake = SPEED / BRAKE;
    while (pos < LENGTH - 1e-4 && t < 90) {
      if (phase === "walk") {
        speed = Math.min(SPEED, speed + SPEED / PICKUP * dt);
        if (next < stops.length && pos >= stops[next]) { phase = "brake"; next++; }
        if (LENGTH - pos <= speed * speed / (2 * brake) + .005) phase = "arrive";
      } else if (phase === "brake") {
        speed = Math.max(0, speed - brake * dt);
        if (!speed) { phase = "listen"; wait = LISTEN; held.push(t); }
      } else if (phase === "listen") {
        if ((wait -= dt) <= 0) phase = "walk";
      } else {
        speed = Math.max(.06, speed - brake * dt);
      }
      pos = Math.min(LENGTH, pos + speed * dt);
      t += dt;
      s.push(pos);
      v.push(phase === "arrive" && pos >= LENGTH ? 0 : speed);
    }
    return {dt, s, v, duration: t, held};
  })();
  const T_FLY = 1.6, T_DIVE = 2.8, T_WALK = 2.8, T_END = T_WALK + motion.duration, T_HOLD = T_END + 3.2, T_OUT = T_HOLD + 2.4;
  const sample = (list, t) => {
    const u = (t - T_WALK) / motion.dt;
    if (u <= 0) return list[0];
    if (u >= list.length - 1) return list.at(-1);
    const i = Math.floor(u);
    return lerp(list[i], list[i + 1], u - i);
  };
  const sAt = t => (t >= T_END ? LENGTH : sample(motion.s, t));
  const speedAt = t => (t >= T_END ? 0 : sample(motion.v, t));
  const tAt = s => { // first moment the walker is s metres along
    const i = motion.s.findIndex(x => x >= s);
    return T_WALK + (i < 0 ? motion.duration : i * motion.dt);
  };
  /** Stops of the step-by-step walk (reduced motion): start, manhole, cone, stairs, stairs up close. */
  const STEPS = [T_WALK + .3, ...motion.held.map(t => T_WALK + t + .2), T_END + .3];
  /**
   * The phone camera: in the hand, 30 cm ahead of the body. With t it also moves like a hand-held phone:
   * a slow sway, a roll with every step and a small turn towards what the app is warning about (aim).
   */
  function lens(s, t = -1, aim = null) {
    const p = pointAt(s), h = heading(s), pace = t < 0 ? (s > 0 && s < LENGTH ? 1 : 0) : clamp(speedAt(t) / SPEED);
    const bob = Math.sin((s / .72) * Math.PI) ** 2 * .03 * pace; // the camera settles when he stands
    const hand = t < 0 ? 0 : span(t, T_DIVE + .2, T_DIVE + 1.4); // none while the picture must match the screen
    const right = [-h[1], 0, h[0]];
    const sway = hand * (Math.sin(t * 1.3) * .012 + Math.sin(t * 2.9) * .005), lift = hand * Math.sin(t * 1.7) * .008;
    const eye = [p[0] + h[0] * .3 + right[0] * sway, EYE + bob + lift, p[1] + h[1] * .3 + right[2] * sway];
    let target = [eye[0] + h[0] * 5 + right[0] * hand * Math.sin(t * 2.1) * .04, EYE - 1.05, eye[2] + h[1] * 5 + right[2] * hand * Math.sin(t * 2.1) * .04];
    if (aim && aim.k > 0) target = lerpV(target, aim.at, aim.k * .28 * hand);
    const roll = hand * (Math.sin(s / 1.44 * Math.PI * 2) * .014 + Math.sin(t * .9) * .008);
    return {eye, target, up: [right[0] * Math.sin(roll), Math.cos(roll), right[2] * Math.sin(roll)]};
  }

  // ---------- State ----------
  const root = document.documentElement;
  const reduced = () => root.dataset.motionChoice === "reduce";
  const hud = $("[data-scene-hud]"), flashLayer = $(".scene3d-flash"), summary = $("[data-scene-summary]");
  const hudSay = $("[data-hud-say]"), hudSayText = $("[data-hud-say-text]"), hudNote = $("[data-hud-note]");
  const hudCount = $("[data-hud-count]"), hudProgress = $("[data-hud-progress]"), live = $("[data-scene-live]");
  const caption = $("[data-scene-caption]");
  const iris = document.createElement("div");
  iris.className = "scene3d-iris";
  iris.setAttribute("aria-hidden", "true");
  iris.hidden = true;
  stage.append(iris);
  const controls = {
    toggle: $("[data-scene-toggle]"), walk: $("[data-scene-walk]"), next: $("[data-scene-next]"), exit: $("[data-scene-exit]"),
    sound: $("[data-scene-sound]"), left: $("[data-scene-left]"), right: $("[data-scene-right]"),
    replay: $("[data-scene-replay]"), close: $("[data-scene-close]"),
  };
  const canSpeak = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;
  let playing = !reduced(), onScreen = true, frame = 0, last = 0, time = 0, blend = 1;
  let yaw = .55, pitch = .52, sweep = 0, speechTimer = 0, soundOn = true, lift = 0;
  let mode = "overview"; // overview | walk | summary
  const marksLayer = document.createElement("div");
  marksLayer.className = "scene3d-marks";
  marksLayer.setAttribute("aria-hidden", "true");
  stage.append(marksLayer);
  const walk = {t: 0, clock0: 0, step: 0, start: null, marks: [], aim: {k: 0, at: [0, 0, 0]}, said: new Set(), seen: new Set(), sayUntil: 0, noteUntil: 0, top: null};

  /** lift = 1 raises the street in the frame so the summary card does not hide the route. */
  function orbitCamera(width, raise = lift) {
    const view = yaw + Math.sin(time * .13) * .3;
    const target = [.5, .3 - 3.2 * raise, -1.6 - 1.5 * raise], distance = width < 420 ? 20 : 17;
    const eye = [target[0] + Math.sin(view) * Math.cos(pitch) * distance, target[1] + Math.sin(pitch) * distance,
      target[2] + Math.cos(view) * Math.cos(pitch) * distance];
    return {eye, target, fov: .7};
  }
  /** Camera of the walk at time t: fly to the shoulder, dive into the phone, walk, pull back. */
  function walkCamera(t, width) {
    const a = START, phone = [a[0], EYE, a[1] - .3];
    const shoulder = [a[0] - .5, 2, a[1] + .55]; // over the left shoulder: the right hand holds the phone
    if (t < T_FLY) {
      const k = ease(t / T_FLY);
      return {eye: bezier(walk.start.eye, [a[0] - 2.5, 4, a[1] + 4.5], shoulder, k), target: lerpV(walk.start.target, phone, k),
        fov: lerp(walk.start.fov, .62, k), fp: 0, flash: 0};
    }
    if (t < T_DIVE) { // up to the screen until it fills the view; the screen already shows the camera's picture
      const k = ease(span(t, T_FLY, T_DIVE));
      // Into the pedestrian's own eyes looking down at the phone, then up to the screen.
      const facing = [phone[0], 1.62, phone[2] + .3], close = [phone[0], phone[1], phone[2] + .245];
      // At the end the screen fills the height of the view: its picture is exactly the middle strip of the
      // camera view that follows, and the sides open up from there (the "iris").
      return {eye: bezier(shoulder, facing, close, k), target: phone, fov: .62, fp: span(k, .85, 1) * .4, flash: 0, dive: k};
    }
    const now = lens(sAt(t), t, walk.aim);
    if (t < T_HOLD) return {...now, fov: 1.05, fp: 1, flash: 0};
    const k = ease(span(t, T_HOLD, T_OUT)), end = orbitCamera(width, 1), p = pointAt(LENGTH);
    return {eye: bezier(now.eye, [p[0] + 3, 4.5, p[1] + 5], end.eye, k), target: bezier(now.target, [p[0], 1, p[1]], end.target, k),
      fov: lerp(1.05, end.fov, k), fp: 1 - k, flash: 0, up: lerpV(now.up, [0, 1, 0], k)};
  }
  function itemTarget(item) {
    if (!item.move) return item.at;
    const [x, z] = mode === "walk" ? item.move.walk(walk.t) : mode === "summary" ? item.move.walk(T_OUT) : item.move.overview(time);
    return [x, 0, z];
  }
  function walker() { // position and facing of the pedestrian with the phone
    if (mode === "overview") return {p: START, h: [0, -1], s: 0};
    const s = mode === "walk" ? sAt(walk.t) : LENGTH;
    return {p: pointAt(s), h: heading(s), s, pace: mode === "walk" ? clamp(speedAt(walk.t) / SPEED) : 0};
  }

  /** Screen rectangle of an object's box, or null when it is not in the picture. */
  function screenBox(item, viewProj, width, height, partly = false) {
    const [w, h, d] = item.size, [x, , z] = item.pos;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const dx of [-w / 2, w / 2]) for (const dy of [0, h]) for (const dz of [-d / 2, d / 2]) {
      const p = [x + dx, dy, z + dz];
      const c = [0, 1, 3].map(r => viewProj[r] * p[0] + viewProj[4 + r] * p[1] + viewProj[8 + r] * p[2] + viewProj[12 + r]);
      if (c[2] < .05) return null; // partly behind the camera
      const sx = (c[0] / c[2] * .5 + .5) * width, sy = (1 - (c[1] / c[2] * .5 + .5)) * height;
      x0 = Math.min(x0, sx); x1 = Math.max(x1, sx); y0 = Math.min(y0, sy); y1 = Math.max(y1, sy);
    }
    const cx0 = clamp(x0, 4, width - 4), cx1 = clamp(x1, 4, width - 4), cy0 = clamp(y0, 4, height - 4), cy1 = clamp(y1, 4, height - 4);
    if (cx1 - cx0 < 10 || (!partly && (cx1 - cx0) * (cy1 - cy0) < (x1 - x0) * (y1 - y0) * .35)) return null;
    const minH = 18, mid = (cy0 + cy1) / 2;
    return cy1 - cy0 < minH ? [cx0, mid - minH / 2, cx1, mid + minH / 2] : [cx0, cy0, cx1, cy1];
  }

  /** The app's choice for this frame: what is on the path, what is the one thing to say. */
  function rankForWalk(viewProj, width, height, me) {
    const right = [-me.h[1], me.h[0]];
    let top = null, inFrame = 0, danger = 0;
    for (const item of items) {
      const rel = [item.pos[0] - me.p[0], item.pos[2] - me.p[1]];
      const forward = rel[0] * me.h[0] + rel[1] * me.h[1], lateral = rel[0] * right[0] + rel[1] * right[1];
      const half = (Math.abs(right[0]) * item.size[0] + Math.abs(right[1]) * item.size[2]) / 2;
      const depth = (Math.abs(me.h[0]) * item.size[0] + Math.abs(me.h[1]) * item.size[2]) / 2;
      item.ahead = forward - depth;
      item.lateral = lateral;
      // Past the curb is the road: a car there is no obstacle for someone on the pavement.
      item.onPath = item.pos[0] < CURB && Math.abs(lateral) < CORRIDOR + half && item.ahead > -.3 && item.ahead < 6.5;
      item.score = item.onPath && item.weight >= .6 ? item.weight * (1 - item.ahead / 8) : 0;
      item.rect = forward > .2 && forward < (item.weight >= .6 ? 12 : 9) ? screenBox(item, viewProj, width, height, item.onPath) : null;
      // Something filling a third of the picture right beside the walker is out of the way: no box.
      if (item.rect && !item.onPath && (item.rect[2] - item.rect[0]) * (item.rect[3] - item.rect[1]) > width * height * .3) item.rect = null;
      item.cx = item.rect ? (item.rect[0] + item.rect[2]) / 2 / width : .5;
      if (item.rect) {
        inFrame++;
        walk.seen.add(item);
      }
      if (item.score > 0) danger++;
      if (item.score > (top?.score || 0)) top = item;
    }
    return {top, inFrame, danger};
  }
  /** What the app says: "Впереди люк", "Впереди дорожный конус, примерно 3,0 метра" (safety_service.dart). */
  const sideOf = item => (item.cx < 1 / 3 ? "Слева" : item.cx > 2 / 3 ? "Справа" : "Впереди");
  function phraseFor(item) {
    const [word, rank] = RULES[item.key] || [item.name.toLowerCase(), 1];
    // Stairs and manholes are named without metres, like the app's priority-3 rules.
    return `${sideOf(item)} ${word}${rank < 3 ? `, примерно ${comma(Math.max(.5, item.ahead))} метра` : ""}`;
  }
  function hapticFor(item, critical) {
    if (critical) return HAPTIC.danger;
    const side = sideOf(item);
    return side === "Слева" ? HAPTIC.left : side === "Справа" ? HAPTIC.right : HAPTIC.center;
  }
  /** A box needs a few frames before it counts, like the app's 2-of-3 track confirmation. */
  const CONFIRM = .35;
  function track(item, dt) {
    if (item.rect) {
      item.age = reduced() ? 1 : item.age + dt;
      item.gone = 0;
    } else if ((item.gone += dt) > .3 || reduced()) {
      item.age = 0;
      item.shown = null;
    }
    return item.age >= CONFIRM;
  }
  function walkLogic(viewProj, width, height, me, dt) {
    const ranked = rankForWalk(viewProj, width, height, me);
    for (const item of items) item.confirmed = track(item, dt);
    // Only a confirmed track can be warned about.
    const top = ranked.top && ranked.top.confirmed ? ranked.top : null, {inFrame, danger} = ranked;
    walk.top = top;
    const t = walk.t;
    if (t >= T_DIVE - .5 && !walk.said.has("intro")) { // said as the phone view opens, before the first step
      walk.said.add("intro");
      announce("Обнаружение запущено");
      note(soundOn && canSpeak && !russianVoice ? "В браузере нет русского голоса: фразы приложения показаны текстом."
        : "Это вид с камеры телефона. Рамки — то, что распознала модель.");
    }
    if (top && top.ahead < 3.4 && !walk.said.has(top)) {
      walk.said.add(top);
      announce(phraseFor(top), {haptic: hapticFor(top, false)});
      mark(top, phraseFor(top));
      const people = items.some(item => item.key === "person" && item.rect);
      note(top.key === "manhole" ? (people ? "Человек рядом идёт мимо: NaviSense молчит о нём и предупреждает о люке."
        : "Предупреждение звучит заранее — есть время обойти.")
        : top.key === "cone" ? "Скамейка, мусорный бак и машина — в стороне. Лишних слов нет."
          : "О лестнице — заранее, чтобы успеть остановиться.");
    }
    // Closer than a metre the warning becomes critical (P0): it interrupts speech and vibrates fast.
    // Like the app's P0: only for an object in the middle of the picture.
    if (top && top.ahead <= 1 && sideOf(top) === "Впереди" && !walk.said.has(`critical:${top.key}`)) {
      walk.said.add(`critical:${top.key}`);
      announce(phraseFor(top), {haptic: hapticFor(top, true), critical: true});
      note("Ближе метра — срочное предупреждение и частая вибрация.");
    }
    // Boxes: dashed while a candidate, then the corners lock on: red for the hazard being announced,
    // amber for others on the path, quiet grey for the rest. They follow with a little tracking lag and jitter.
    for (const item of items) {
      const box = item.box;
      if (!item.rect) { box.classList.remove("is-visible"); continue; }
      const k = item.shown && !reduced() ? Math.min(1, dt * 14) : 1;
      item.shown = item.shown ? item.shown.map((v, i) => lerp(v, item.rect[i], k)) : [...item.rect];
      const wobble = reduced() ? 0 : 1.2;
      const jx = Math.sin(t * 9.1 + item.id * 1.7) * wobble, jy = Math.cos(t * 7.3 + item.id * 2.3) * wobble;
      const [x0, y0, x1, y1] = item.shown.map((v, i) => v + (i % 2 ? jy : jx) * (i < 2 ? 1 : -.6));
      if (item.confirmed && item.lockAt < 0) item.lockAt = t;
      if (!item.confirmed) item.lockAt = -1;
      const state = !item.confirmed ? "is-candidate" : item === top ? "is-hazard" : item.score > 0 ? "is-watch"
        : walk.said.has(item) ? "is-passed" : "is-quiet";
      const locking = item.confirmed && t - item.lockAt < .45 ? " is-locking" : "";
      box.className = `scene3d-box is-visible ${state}${locking}`;
      const base = CONFIDENCE[item.key] || .7;
      const confidence = item.confirmed ? base + Math.sin(t * 5 + item.id) * .02 : lerp(.22, base * .6, clamp(item.age / CONFIRM));
      setText(item.conf, `${Math.round(confidence * 100)}%`);
      box.style.transform = `translate(${x0.toFixed(1)}px, ${y0.toFixed(1)}px)`;
      box.style.width = `${(x1 - x0).toFixed(1)}px`;
      box.style.height = `${(y1 - y0).toFixed(1)}px`;
      setText(item.tag, state === "is-candidate" ? `${item.name}?`
        : state === "is-hazard" || state === "is-watch" ? `${item.name} · ${comma(Math.max(.3, item.ahead))} м`
        : state === "is-passed" ? `${item.name} · обойдён`
          : item.weight >= .6 && item.pos[0] < CURB && item.ahead > 0 ? `${item.name} · ${Math.round(item.ahead)} м`
            : `${item.name} · ${QUIET[item.key] || "в стороне"}`);
      item.tag.classList.toggle("is-below", y0 < 30);
      item.tag.hidden = state === "is-quiet" && item.ahead > 6;
    }
    setText(hudCount, `В кадре: ${inFrame} · Опасно: ${danger ? 1 : 0}`);
    hudProgress.style.transform = `scaleX(${clamp((t - T_WALK) / (T_END - T_WALK)).toFixed(3)})`;
    hudSay.classList.toggle("is-speaking", t < walk.sayUntil || (reduced() && walk.sayUntil > 0));
    hudNote.classList.toggle("is-visible", t < walk.noteUntil || (reduced() && walk.noteUntil > 0));
  }
  function announce(text, {haptic = null, critical = false} = {}) {
    setText(hudSayText, `«${text}»`);
    hudSay.classList.toggle("is-critical", critical);
    walk.sayUntil = walk.t + 3.4;
    if (haptic) vibrate(haptic);
    if (!soundOn || !speak(text, critical)) setText(live, text);
  }
  /** A pin on the route where a warning was heard; shown when the route is drawn at the end. */
  function mark(item, text) {
    const el = document.createElement("span");
    el.className = "scene3d-mark";
    const number = document.createElement("b");
    number.textContent = String(walk.marks.length + 1);
    el.append(number, text);
    marksLayer.append(el);
    walk.marks.push({s: sAt(walk.t), item, el});
  }
  function note(text) {
    setText(hudNote, text);
    walk.noteUntil = walk.t + 5;
  }

  // ---------- Sound: footsteps, street, vibration and the app's voice ----------
  // Everything is synthesised with Web Audio, so there are no files to load and the CSP stays 'self'.
  // Audio starts only from the click on "Пройтись" (browsers require a user gesture).
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  const sound = {ctx: null};
  function audioStart() {
    if (!AudioCtx) return null;
    if (!sound.ctx) {
      const ctx = new AudioCtx(), rate = ctx.sampleRate;
      const master = ctx.createGain(), steps = ctx.createGain(), bed = ctx.createGain();
      master.connect(ctx.destination);
      steps.gain.value = .7;
      bed.gain.value = 0;
      steps.connect(master);
      bed.connect(master);
      const white = ctx.createBuffer(1, rate, rate), brown = ctx.createBuffer(2, rate * 4, rate);
      const noise = white.getChannelData(0);
      for (let i = 0; i < noise.length; i++) noise[i] = Math.random() * 2 - 1;
      for (let c = 0; c < 2; c++) { // brown noise: a far-away city
        const data = brown.getChannelData(c);
        let last = 0;
        for (let i = 0; i < data.length; i++) {
          last = (last + .02 * (Math.random() * 2 - 1)) / 1.02;
          data[i] = last * 3.5;
        }
      }
      const city = ctx.createBufferSource(), low = ctx.createBiquadFilter();
      city.buffer = brown;
      city.loop = true;
      low.type = "lowpass";
      low.frequency.value = 520;
      city.connect(low).connect(bed);
      city.start();
      // Traffic: an engine (two low saw waves) and tyre noise; loudness, pan and pitch follow the car every frame.
      const engine = ctx.createGain(), pan = ctx.createStereoPanner ? ctx.createStereoPanner() : ctx.createGain();
      engine.gain.value = 0;
      engine.connect(pan).connect(master);
      const motor = [55, 83].map(freq => {
        const osc = ctx.createOscillator(), low = ctx.createBiquadFilter();
        osc.type = "sawtooth";
        osc.frequency.value = freq;
        low.type = "lowpass";
        low.frequency.value = 380;
        osc.connect(low).connect(engine);
        osc.start();
        return osc;
      });
      const tyres = ctx.createBufferSource(), hiss = ctx.createBiquadFilter(), hissGain = ctx.createGain();
      tyres.buffer = white;
      tyres.loop = true;
      hiss.type = "bandpass";
      hiss.frequency.value = 1100;
      hiss.Q.value = .6;
      hissGain.gain.value = .5;
      tyres.connect(hiss).connect(hissGain).connect(engine);
      tyres.start();
      Object.assign(sound, {ctx, master, steps, bed, white, engine, pan, motor, lastCar: null});
    }
    sound.ctx.resume();
    return sound.ctx;
  }
  const ramp = (param, value, seconds) => {
    if (!sound.ctx) return;
    const now = sound.ctx.currentTime;
    param.cancelScheduledValues(now);
    param.setValueAtTime(param.value, now);
    param.linearRampToValueAtTime(value, now + seconds);
  };
  function setAmbience(on) {
    if (!sound.ctx) return;
    ramp(sound.bed.gain, on && soundOn ? .07 : 0, on ? 1.2 : .4);
    ramp(sound.master.gain, soundOn ? 1 : 0, .15);
  }
  /** One footstep on paving: a heel thump and a gritty scuff, alternating left and right. */
  function footstep(foot) {
    if (!soundOn || !sound.ctx || sound.ctx.state !== "running") return;
    const {ctx, white, steps} = sound, t = ctx.currentTime + .01;
    const out = ctx.createStereoPanner ? ctx.createStereoPanner() : ctx.createGain();
    if (out.pan) out.pan.value = foot ? .18 : -.18;
    out.connect(steps);
    const thump = ctx.createOscillator(), thumpGain = ctx.createGain();
    thump.frequency.setValueAtTime(105 + Math.random() * 15, t);
    thump.frequency.exponentialRampToValueAtTime(45, t + .09);
    thumpGain.gain.setValueAtTime(.55, t);
    thumpGain.gain.exponentialRampToValueAtTime(.001, t + .12);
    thump.connect(thumpGain).connect(out);
    thump.start(t);
    thump.stop(t + .14);
    for (const [delay, level, freq, length] of [[0, .5, 900, .11], [.05, .22, 2400, .09]]) { // heel, then toe
      const grit = ctx.createBufferSource(), band = ctx.createBiquadFilter(), gain = ctx.createGain();
      grit.buffer = white;
      band.type = "bandpass";
      band.frequency.value = freq * (.85 + Math.random() * .3);
      band.Q.value = .8;
      gain.gain.setValueAtTime(0, t + delay);
      gain.gain.linearRampToValueAtTime(level, t + delay + .006);
      gain.gain.exponentialRampToValueAtTime(.001, t + delay + length);
      grit.connect(band).connect(gain).connect(out);
      grit.start(t + delay, Math.random() * .8, length + .02);
    }
  }
  /** Every frame of the walk: the passing car is heard where it is. */
  function trafficSound(eye, forward, dt) {
    if (!sound.ctx || !sound.engine) return;
    const now = sound.ctx.currentTime;
    let loud = 0, panTo = 0, pitch = 1;
    if (soundOn && mode === "walk" && walk.t < T_HOLD && playing) {
      for (const item of items) {
        if (item.key !== "car" || !item.move) continue;
        const rel = [item.pos[0] - eye[0], item.pos[2] - eye[2]], d = Math.hypot(...rel);
        const right = [-forward[1], forward[0]], lateral = (rel[0] * right[0] + rel[1] * right[1]) / (d || 1);
        const closing = sound.lastCar == null || !dt ? 0 : (sound.lastCar - d) / dt;
        sound.lastCar = d;
        loud = .32 / (1 + d * d * .025);
        panTo = clamp(lateral, -1, 1) * .8;
        pitch = clamp(1 + closing / 60, .85, 1.18);
      }
    }
    sound.engine.gain.setTargetAtTime(loud, now, .08);
    if (sound.pan.pan) sound.pan.pan.setTargetAtTime(panTo, now, .08);
    sound.motor.forEach((osc, i) => osc.frequency.setTargetAtTime((i ? 83 : 55) * pitch, now, .1));
  }
  /** The camera "dives" into the phone: a soft rising whoosh. */
  function whoosh() {
    if (!soundOn || !sound.ctx) return;
    const {ctx, white, master} = sound, t = ctx.currentTime;
    const src = ctx.createBufferSource(), band = ctx.createBiquadFilter(), gain = ctx.createGain();
    src.buffer = white;
    src.loop = true;
    band.type = "bandpass";
    band.Q.value = 1.4;
    band.frequency.setValueAtTime(300, t);
    band.frequency.exponentialRampToValueAtTime(2600, t + 1.1);
    gain.gain.setValueAtTime(0, t);
    gain.gain.linearRampToValueAtTime(.16, t + .8);
    gain.gain.exponentialRampToValueAtTime(.001, t + 1.3);
    src.connect(band).connect(gain).connect(master);
    src.start(t);
    src.stop(t + 1.35);
  }
  /** The app's vibration: felt on a phone, heard as a low buzz and seen as a shake of the frame. */
  let buzzTimer = 0;
  function vibrate(pattern) {
    if (soundOn && "vibrate" in navigator && matchMedia("(pointer: coarse)").matches) navigator.vibrate(pattern.slice(1));
    const total = pattern.reduce((a, b) => a + b, 0);
    hud.classList.add("is-buzzing");
    clearTimeout(buzzTimer);
    buzzTimer = setTimeout(() => hud.classList.remove("is-buzzing"), total + 80);
    if (!soundOn || !sound.ctx) return;
    const {ctx, master} = sound, t = ctx.currentTime + .02;
    let at = 0;
    pattern.forEach((ms, i) => {
      if (i % 2 && ms) {
        const motor = ctx.createOscillator(), low = ctx.createBiquadFilter(), gain = ctx.createGain();
        motor.type = "sawtooth";
        motor.frequency.value = 165;
        low.type = "lowpass";
        low.frequency.value = 420;
        const start = t + at / 1000, end = start + ms / 1000;
        gain.gain.setValueAtTime(0, start);
        gain.gain.linearRampToValueAtTime(.12, start + .01);
        gain.gain.setValueAtTime(.12, end - .01);
        gain.gain.linearRampToValueAtTime(0, end);
        motor.connect(low).connect(gain).connect(master);
        motor.start(start);
        motor.stop(end + .02);
      }
      at += ms;
    });
  }
  // The app speaks with the phone's Russian system voice at normal speed (flutter_tts, ru-RU).
  let russianVoice = null;
  function pickVoice() {
    if (!canSpeak) return;
    const voices = speechSynthesis.getVoices().filter(v => v.lang && v.lang.toLowerCase().startsWith("ru"));
    russianVoice = voices.find(v => /google|natural|online/i.test(v.name)) || voices[0] || null;
  }
  if (canSpeak) {
    pickVoice();
    speechSynthesis.addEventListener?.("voiceschanged", pickVoice);
  }
  /** Says the line with the Russian voice; false when the browser has none (the text stays on screen). */
  function speak(text, critical) {
    if (!canSpeak || !russianVoice) return false;
    if (critical || speechSynthesis.speaking) speechSynthesis.cancel(); // a newer warning replaces an older one
    const line = new SpeechSynthesisUtterance(text);
    line.voice = russianVoice;
    line.lang = russianVoice.lang;
    line.rate = 1;
    line.pitch = 1;
    line.volume = 1;
    // The steps step back while the phone speaks.
    line.onstart = () => sound.ctx && ramp(sound.steps.gain, .3, .15);
    line.onend = () => sound.ctx && ramp(sound.steps.gain, .7, .4);
    line.onerror = event => {
      if (sound.ctx) ramp(sound.steps.gain, .7, .4);
      if (event.error === "interrupted" || event.error === "canceled") return;
      russianVoice = null; // the engine cannot speak here: keep showing the lines as text
      setText(live, text);
    };
    speechSynthesis.speak(line);
    return true;
  }

  // ---------- Drawing ----------
  function drawStreet() {
    draw(meshes.box, trs(.75, -.06, -5, 0, 14.5, .12, 80), palette.ground);
    draw(meshes.box, trs(-3.1, .008, -5, 0, 1.8, .016, 80), palette.grass, 1, .5);
    for (let x = -2; x <= 2; x++) draw(meshes.box, trs(x, .004, -2.25, 0, .02, .006, 21.5), palette.tile, 1, 0);
    for (let z = -12; z <= 8; z++) draw(meshes.box, trs(0, .004, z, 0, 4.4, .006, .02), palette.tile, 1, 0);
    draw(meshes.box, trs(2.3, .07, -5, 0, .2, .14, 80), palette.curb);
    draw(meshes.box, trs(5.2, .005, -5, 0, 5.6, .01, 80), palette.road, 1, .3);
    for (let z = -43; z <= 33; z += 2) draw(meshes.box, trs(5.2, .012, z, 0, .1, .006, 1), palette.stripe, 1, 0);
    for (let i = 0; i < 6; i++) draw(meshes.box, trs(2.9 + i * .85, .012, -7, 0, .42, .006, 2.2), palette.stripe, 1, 0);
    // Building on the left, the entrance with its porch at the end of the walk.
    draw(meshes.box, trs(-5.25, 2.1, -5, 0, 2.5, 4.2, 80), palette.building);
    const night = isNight();
    for (let z = -42; z <= 33; z += 2.4) for (const y of [1.5, 3]) {
      const lit = night && (Math.round(z * 10 + y * 7) % 3 !== 0);
      draw(meshes.box, trs(-3.99, y, z, 0, .02, .8, 1.1), lit ? palette.windowLit : palette.window, 1, lit ? 0 : .2);
    }
    for (const z of LAMPS) { // street lamps along the kerb (the one at -6.2 is the pole the app sees)
      draw(meshes.cylinder, trs(2.05, 1.7, z, 0, .18, 3.4, .18), palette.pole);
      draw(meshes.box, trs(1.65, 3.3, z, 0, .9, .08, .12), palette.pole);
      draw(meshes.box, trs(1.25, 3.22, z, 0, .3, .08, .2), palette.pole);
      draw(meshes.box, trs(1.25, 3.16, z, 0, .24, .04, .14), palette.lamp, 1, 0);
    }
    draw(meshes.box, trs(0, .5, -11.7, 0, 4.2, 1, 2), palette.porch);
    draw(meshes.box, trs(-.85, 2.2, -12.9, 0, 6.3, 4.4, .4), palette.building);
    draw(meshes.box, trs(0, 2.05, -12.69, 0, 1.2, 2.1, .04), palette.door, 1, .4);
  }
  function drawItems() {
    for (const item of items) {
      if (item.key === "person") {
        drawHuman(item.pos[0], item.pos[2], item.ry, item.travel / 1.44 * Math.PI * 2, item.amp, item.shirt, false, item.lead);
        continue;
      }
      if (item.key === "dog") { drawDog(item); continue; }
      if (item.key === "bike") { drawBike(item); continue; }
      const [x, y, z] = item.pos;
      for (const [shape, at, size, color, rz = 0, ry = 0, lit = 1] of item.parts) {
        draw(meshes[shape], trs(x + at[0], y + at[1], z + at[2], ry, size[0], size[1], size[2], rz), palette[color], 1, lit);
      }
    }
  }
  /** Model matrix of a limb from joint a to joint b (cylinder or box of width w and depth d); f is the body's forward. */
  function segment(a, b, w, d, f) {
    const dir = sub(b, a), len = Math.hypot(...dir) || 1e-6, y = dir.map(v => v / len);
    let x = cross(y, f);
    if (Math.hypot(...x) < .1) x = cross(y, [0, 1, 0]);
    x = unit(x);
    const z = cross(x, y), m = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2];
    return Float32Array.of(x[0] * w, x[1] * w, x[2] * w, 0, y[0] * len, y[1] * len, y[2] * len, 0,
      z[0] * d, z[1] * d, z[2] * d, 0, m[0], m[1], m[2], 1);
  }
  /**
   * A walking person built from joints: legs swing from the hips with a knee bend while the foot travels
   * forward, arms swing against the legs, the body rises at mid-stance. phase = 2π per two steps (1.44 m);
   * amp is the swing in radians (0 = standing). holdPhone raises the right hand in front of the chest.
   */
  function drawHuman(x, z, ry, phase, amp, shirt, holdPhone = false, lead = null) {
    const cy = Math.cos(ry), sy = Math.sin(ry), f = [sy, 0, cy];
    const at = (lx, ly, lz) => [x + lx * cy + lz * sy, ly, z - lx * sy + lz * cy];
    const bob = amp * .07 * (1 - Math.cos(2 * phase)) / 2, lean = amp * .08;
    // Parts right in front of the camera are skipped, so it can pass the head on its way to the phone.
    const clear = p => !nearEye || Math.hypot(...sub(p, nearEye)) > .36;
    const limb = (a, b, w, color, mesh = meshes.cylinder) => {
      if (clear(a) && clear(b)) draw(mesh, segment(a, b, w, w, f), palette[color]);
    };
    for (const side of [1, -1]) { // legs; side 1 = left (+x local)
      const swing = amp * Math.cos(phase) * side;
      const bend = amp * 1.5 * Math.max(0, -Math.sin(phase) * side);
      const hip = [side * .1, .93 + bob, 0];
      const knee = [hip[0], hip[1] - .46 * Math.cos(swing), hip[2] + .46 * Math.sin(swing)];
      const ankle = [hip[0], knee[1] - .44 * Math.cos(swing - bend), knee[2] + .44 * Math.sin(swing - bend)];
      limb(at(...hip), at(...knee), .15, "pants");
      limb(at(...knee), at(...ankle), .12, "pants");
      draw(meshes.box, segment(at(ankle[0], ankle[1] - .03, ankle[2] - .03), at(ankle[0], ankle[1] - .05, ankle[2] + .17), .1, .07, [0, 1, 0]),
        palette.shoe);
    }
    limb(at(0, .86 + bob, 0), at(0, 1.02 + bob, .01), .34, "pants");
    const neck = [0, 1.47 + bob, lean];
    if (clear(at(...neck))) draw(meshes.cylinder, segment(at(0, .95 + bob, 0), at(...neck), .38, .24, f), palette[shirt]);
    for (const side of [1, -1]) { // arms
      const shoulder = [side * .22, 1.42 + bob, lean * .9];
      if (lead && side === -1) { // right hand holds the dog's lead
        const elbow = [-.25, 1.15 + bob, .1], hand = [-.27, .95 + bob, .3];
        limb(at(...shoulder), at(...elbow), .1, shirt);
        limb(at(...elbow), at(...hand), .085, "skin");
        lead.hand = at(...hand);
        continue;
      }
      if (holdPhone && side === -1) { // right hand holds the phone at chest height, screen to the face
        const elbow = [-.2, 1.15 + bob, .12], hand = [-.04, EYE - .07 + bob, .27];
        limb(at(...shoulder), at(...elbow), .1, shirt);
        limb(at(...elbow), at(...hand), .085, "skin");
        continue;
      }
      const swing = -amp * .9 * Math.cos(phase) * side;
      const elbow = [shoulder[0] + side * .03, shoulder[1] - .29 * Math.cos(swing), shoulder[2] + .29 * Math.sin(swing)];
      const fore = swing + .25 + amp * .3;
      const hand = [elbow[0], elbow[1] - .27 * Math.cos(fore), elbow[2] + .27 * Math.sin(fore)];
      limb(at(...shoulder), at(...elbow), .1, shirt);
      limb(at(...elbow), at(...hand), .085, "skin");
    }
    limb(at(...neck), at(0, 1.56 + bob, lean), .1, "skin");
    const head = at(0, 1.66 + bob, lean + .01), hair = at(0, 1.71 + bob, lean - .025);
    if (!clear(head)) return;
    draw(meshes.sphere, trs(head[0], head[1], head[2], ry, .21, .25, .23), palette.skin);
    draw(meshes.sphere, trs(hair[0], hair[1], hair[2], ry, .225, .19, .24), palette.hair);
  }
  /** A dog trotting on its lead: body, head, ears, tail and four legs in a diagonal gait. */
  function drawDog(item) {
    const [x, , z] = item.pos, ry = item.ry, cy = Math.cos(ry), sy = Math.sin(ry), f = [sy, 0, cy];
    const at = (lx, ly, lz) => [x + lx * cy + lz * sy, ly, z - lx * sy + lz * cy];
    const phase = item.travel / .55 * Math.PI * 2, amp = item.amp * 1.1, bob = Math.abs(Math.sin(phase)) * .02 * item.amp;
    const piece = (a, b, w, d, color, mesh = meshes.box) => draw(mesh, segment(at(...a), at(...b), w, d, f), palette[color]);
    piece([0, .36 + bob, -.24], [0, .38 + bob, .2], .2, .2, "dog", meshes.cylinder);
    piece([0, .4 + bob, .22], [0, .52 + bob, .34], .15, .14, "dog");
    piece([0, .5 + bob, .34], [0, .47 + bob, .45], .1, .09, "dog");
    for (const side of [1, -1]) piece([side * .05, .58 + bob, .3], [side * .07, .64 + bob, .28], .04, .03, "hair");
    const wag = Math.sin(performance.now() / 90) * .12;
    piece([0, .4 + bob, -.25], [wag, .5 + bob, -.38], .035, .035, "dog", meshes.cylinder);
    for (const [lx, lz, offset] of [[.07, .15, 0], [-.07, .15, Math.PI], [.07, -.18, Math.PI], [-.07, -.18, 0]]) {
      const swing = Math.sin(phase + offset) * amp * .5;
      piece([lx, .3 + bob, lz], [lx, .02, lz + Math.sin(swing) * .14], .05, .05, "dog", meshes.cylinder);
    }
    if (item.lead?.hand) draw(meshes.cylinder, segment(item.lead.hand, at(0, .5 + bob, .26), .012, .012, f), palette.frame, 1, 0);
  }
  /** A cyclist on the road: wheels, frame, and a rider whose legs follow the pedals. */
  function drawBike(item) {
    const [x, , z] = item.pos, ry = item.ry, cy = Math.cos(ry), sy = Math.sin(ry), f = [sy, 0, cy];
    const at = (lx, ly, lz) => [x + lx * cy + lz * sy, ly, z - lx * sy + lz * cy];
    const part = (a, b, w, color, mesh = meshes.cylinder) => draw(mesh, segment(at(...a), at(...b), w, w, f), palette[color]);
    for (const wz of [.55, -.55]) {
      const c = at(0, .34, wz);
      draw(meshes.cylinder, trs(c[0], c[1], c[2], ry, .68, .05, .68, Math.PI / 2), palette.tyre);
    }
    part([0, .34, -.55], [0, .62, -.05], .04, "frame");
    part([0, .62, -.05], [0, .62, .45], .04, "frame");
    part([0, .34, .55], [0, .95, .45], .04, "frame");
    part([0, .34, -.05], [0, .62, -.05], .04, "frame");
    part([-.22, .98, .45], [.22, .98, .45], .03, "frame");
    const crank = item.travel / 2.1 * Math.PI * 2;
    const hip = [0, .98, -.12], shoulder = [0, 1.42, .2];
    for (const side of [1, -1]) {
      const a = crank + (side > 0 ? 0 : Math.PI), pedal = [side * .1, .34 + Math.sin(a) * .17, -.05 + Math.cos(a) * .17];
      const knee = [side * .12, (hip[1] + pedal[1]) / 2 + .12, (hip[2] + pedal[2]) / 2 + .2];
      part([side * .1, hip[1], hip[2]], knee, .13, "pants");
      part(knee, pedal, .1, "pants");
    }
    draw(meshes.cylinder, segment(at(...hip), at(...shoulder), .36, .22, f), palette.shirtB);
    for (const side of [1, -1]) part([side * .2, 1.38, .18], [side * .21, .98, .45], .08, "shirtB");
    const head = at(0, 1.58, .3);
    draw(meshes.sphere, trs(head[0], head[1], head[2], ry, .21, .24, .23), palette.skin);
    draw(meshes.sphere, trs(head[0], head[1] + .07, head[2] - .01, ry, .25, .14, .27), palette.frame); // helmet
  }
  /** The pedestrian with the phone: the same figure, walking in step with the footsteps and the camera bob. */
  function drawWalker(me, showBody, showPhone, liveScreen = -1) {
    const [x, z] = me.p, ry = Math.atan2(me.h[0], me.h[1]);
    const amp = .45 * (me.pace || 0); // the legs stop with him and pick up again
    if (showBody) drawHuman(x, z, ry, me.s / 1.44 * Math.PI * 2, amp, "user", true);
    if (!showPhone) return;
    if (!showBody) { // close to the phone: only the hand that holds it stays in the picture
      const cy = Math.cos(ry), sy = Math.sin(ry), at = (lx, ly, lz) => [x + lx * cy + lz * sy, ly, z - lx * sy + lz * cy];
      const elbow = at(-.17, 1.17, .15), hand = at(-.04, EYE - .07, .27);
      if (!nearEye || Math.hypot(...sub(hand, nearEye)) > .2) draw(meshes.cylinder, segment(elbow, hand, .085, .085, [sy, 0, cy]), palette.skin);
    }
    const bob = amp * .07 * (1 - Math.cos(2 * me.s / 1.44 * Math.PI * 2)) / 2;
    const px = x + me.h[0] * .3, pz = z + me.h[1] * .3;
    draw(meshes.box, trs(px, EYE + bob, pz, ry, .085, .17, .012), palette.phone);
    if (liveScreen >= 0) drawScreenQuad(trs(px - me.h[0] * .0075, EYE + bob, pz - me.h[1] * .0075, ry, .074, .15, 1), liveScreen * .25);
    else draw(meshes.box, trs(px - me.h[0] * .007, EYE + bob, pz - me.h[1] * .007, ry, .074, .15, .004), palette.screen, 1, 0);
  }
  function drawShadows(me, showWalker) {
    const contact = shadow && quality >= 1 ? .55 : 1; // with real shadows only a soft contact darkening stays
    const blob = (x, z, w, d, a = .2) => draw(meshes.disc, trs(x, .014, z, 0, w * (contact < 1 ? .8 : 1), 1, d * (contact < 1 ? .8 : 1)),
      palette.shadow, a * contact, 0);
    for (const item of items) if (!item.flat) blob(item.pos[0], item.pos[2], item.size[0] * 1.25, item.size[2] * 1.25, item.key === "tree" ? .16 : .2);
    if (showWalker) blob(me.p[0], me.p[1], .75, .75);
  }
  /** Evening light, drawn additively over the street (dark theme only). */
  function drawLights(eye) {
    if (!isNight()) return;
    gl.blendFunc(gl.ONE, gl.ONE);
    for (const z of [...LAMPS, -6.2]) {
      draw(meshes.disc, trs(1.25, .03, z, 0, 5.2, 1, 5.2), palette.glow, .13, 0);
      draw(meshes.disc, trs(1.25, .032, z, 0, 2.4, 1, 2.4), palette.glow, .12, 0);
      const d = Math.hypot(eye[0] - 1.25, eye[1] - 3.1, eye[2] - z);
      draw(meshes.sphere, trs(1.25, 3.1, z, 0, .7, .45, .7), palette.glow, clamp(.25 - d * .004, .08, .25), 0);
    }
    for (const item of items) {
      if (item.key !== "car" || !item.move) continue; // the parked car has its lights off
      const dir = 1; // the moving car drives to +z
      const [x, , z] = item.pos;
      draw(meshes.disc, trs(x, .03, z + dir * 4.2, 0, 2.2, 1, 5.5), palette.headlight, .1, 0);
      for (const side of [-.62, .62]) draw(meshes.sphere, trs(x + side, .66, z + dir * 1.85, 0, .35, .25, .2), palette.headlight, .25, 0);
    }
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  }
  /** The walked route grows to upTo metres; each warning gets a pin and a chip with what the app said. */
  function drawRoute(upTo, alpha, viewProj, width, height) {
    drawTrail(upTo, .85 * alpha);
    for (const m of walk.marks) {
      const p = pointAt(m.s), reached = upTo >= m.s;
      const grow = clamp((upTo - m.s) / .8);
      if (reached) {
        draw(meshes.cylinder, trs(p[0], .45 * grow, p[1], 0, .05, .9 * grow, .05), palette.error, alpha, 1);
        draw(meshes.sphere, trs(p[0], .9 * grow + .05, p[1], 0, .18, .18, .18), palette.error, alpha, 1);
        draw(meshes.ring, trs(p[0], .03, p[1], 0, .9, 1, .9), palette.error, .6 * alpha, 0);
        // a thin line from the pin to the hazard it warned about
        const h = m.item.pos, len = Math.hypot(h[0] - p[0], h[2] - p[1]);
        if (len > .3) draw(meshes.box, trs((p[0] + h[0]) / 2, .04, (p[1] + h[2]) / 2, Math.atan2(h[0] - p[0], h[2] - p[1]), .03, .01, len),
          palette.error, .5 * alpha * grow, 0);
      }
      const q = [p[0], 1.15, p[1]];
      const clip = [0, 1, 3].map(r => viewProj[r] * q[0] + viewProj[4 + r] * q[1] + viewProj[8 + r] * q[2] + viewProj[12 + r]);
      const visible = reached && grow > .5 && clip[2] > 0;
      m.el.classList.toggle("is-visible", visible);
      if (visible) {
        const x = (clip[0] / clip[2] * .5 + .5) * width, y = (1 - (clip[1] / clip[2] * .5 + .5)) * height;
        m.el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -100%)`;
      }
    }
  }
  /** In the summary the route is complete; replaying the drawing is not needed. */
  function summaryRoute() { return LENGTH; }
  function drawTrail(upTo, alpha) {
    for (let s = 0; s < upTo - .2; s += .5) {
      const a = pointAt(s), b = pointAt(Math.min(upTo, s + .3)), len = Math.hypot(b[0] - a[0], b[1] - a[1]);
      if (len < .05) continue;
      draw(meshes.box, trs((a[0] + b[0]) / 2, .02, (a[1] + b[1]) / 2, Math.atan2(b[0] - a[0], b[1] - a[1]), .12, .008, len), palette.primary, alpha, 0);
    }
  }
  function drawRing(item, alpha) {
    const r = Math.max(item.size[0], item.size[2]) * 1.5 + .25;
    const pulse = reduced() ? 1 : 1 + Math.sin(performance.now() / 180) * .08;
    draw(meshes.ring, trs(item.pos[0], .022, item.pos[2], 0, r * pulse, 1, r * pulse), palette.error, alpha, 0);
  }

  function setView(viewProj, eye, fogNear, fogFar) {
    gl.uniformMatrix4fv(loc.uViewProj, false, viewProj);
    gl.uniform3fv(loc.uEye, eye);
    gl.uniform3fv(loc.uFog, palette.fog);
    gl.uniform2f(loc.uFogRange, fogNear, fogFar);
  }
  /** Draws the street as the phone camera sees it, with the app's boxes, into the screen texture. */
  function renderScreen() {
    const view = lens(0);
    const viewProj = mul(perspective(1.05, SCREEN_W / SCREEN_H, .03, 60), lookAt(view.eye, view.target, [0, 1, 0]));
    gl.bindFramebuffer(gl.FRAMEBUFFER, screenTarget.buffer);
    gl.viewport(0, 0, SCREEN_W, SCREEN_H);
    gl.clearColor(...palette.fog, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    setView(viewProj, view.eye, 7, 21);
    gl.depthMask(true);
    drawStreet();
    drawItems();
    gl.depthMask(false);
    drawLights(view.eye);
    for (const item of items) { // the app's boxes, red for what is on the path
      const ahead = START[1] - .3 - item.pos[2];
      if (ahead < .5 || ahead > 9) continue;
      const hazard = item.weight >= .8 && item.pos[0] < CURB && Math.abs(item.pos[0] - START[0]) < CORRIDOR + item.size[0] / 2;
      const [w, h, d] = item.size;
      draw(meshes.edges, trs(item.pos[0], h / 2, item.pos[2], 0, w * 1.1, Math.max(h, .3) * 1.08, d * 1.1), hazard ? palette.error : palette.primary,
        hazard ? 1 : .6, 0);
    }
    gl.depthMask(true);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.clearColor(0, 0, 0, 0);
  }
  function drawScreenQuad(model, glow) {
    gl.useProgram(screenProgram);
    gl.uniformMatrix4fv(screenLoc.uViewProj, false, currentViewProj);
    gl.uniformMatrix4fv(screenLoc.uModel, false, model);
    gl.uniform1f(screenLoc.uGlow, glow);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, screenTarget.texture);
    gl.uniform1i(screenLoc.uTex, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, meshes.quad.buffer);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 24, 0);
    gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 24, 12);
    gl.drawArrays(gl.TRIANGLES, 0, meshes.quad.count);
    gl.useProgram(mainProgram);
  }
  let currentViewProj = null, nearEye = null;
  let quality = 2, slowFrames = 0, frameCost = 1 / 60;
  /** Steps down when frames are slow for a while: first the post effects, then the shadows. */
  function watchSpeed(dt, animate) {
    if (!animate || !dt) return;
    frameCost += (dt - frameCost) * .05;
    slowFrames = frameCost > 1 / 36 ? slowFrames + 1 : Math.max(0, slowFrames - 2);
    if (slowFrames > 90 && quality > 0) {
      quality--;
      slowFrames = 0;
      frameCost = 1 / 60;
    }
  }
  const sunDir = () => unit(isNight() ? [-.45, .78, .42] : [-.6, .68, .42]); // from behind the houses: shadows fall across the pavement
  /** The sun's (or at night the moon's) shadow map around what the camera is looking at. */
  function shadowPass(center, radius, me) {
    gl.useProgram(mainProgram);
    gl.uniform3fv(loc.uLight, sunDir());
    if (!shadow || quality < 1) { gl.uniform1f(loc.uShadowK, 0); return; }
    const L = sunDir(), eye = [center[0] + L[0] * 40, center[1] + L[1] * 40, center[2] + L[2] * 40];
    const lightViewProj = mul(ortho(-radius, radius, -radius, radius, 1, 95), lookAt(eye, center, [0, 1, 0]));
    gl.bindFramebuffer(gl.FRAMEBUFFER, shadow.map.buffer);
    gl.viewport(0, 0, SHADOW_SIZE, SHADOW_SIZE);
    gl.clearColor(1, 1, 1, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.disable(gl.BLEND);
    gl.useProgram(shadow.program);
    const keep = loc, eyeKeep = nearEye;
    loc = {...shadow.loc, aPos: 0, aNormal: 1};
    nearEye = null; // the walker's own shadow stays whole even when the camera is in his hand
    pass = "shadow";
    gl.uniformMatrix4fv(loc.uViewProj, false, lightViewProj);
    gl.depthMask(true);
    drawStreet();
    drawItems();
    drawWalker(me, true, true, -1);
    pass = "color";
    loc = keep;
    nearEye = eyeKeep;
    gl.enable(gl.BLEND);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.useProgram(mainProgram);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, shadow.map.texture);
    gl.activeTexture(gl.TEXTURE0);
    gl.uniformMatrix4fv(loc.uShadowMat, false, lightViewProj);
    gl.uniform1f(loc.uShadowK, isNight() ? .45 : .78);
    gl.uniform1f(loc.uShadowTexel, 1 / SHADOW_SIZE);
  }
  /** Where the frame goes: the post-processing texture when it is on, else straight to the canvas. */
  function beginFrame() {
    const usePost = post.ok && quality >= 2;
    if (usePost) {
      try {
        postTargets(canvas.width, canvas.height);
      } catch (_) {
        post.ok = false;
      }
    }
    post.active = usePost && post.ok;
    gl.bindFramebuffer(gl.FRAMEBUFFER, post.active ? post.scene.buffer : null);
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  }
  function fullPass(program, out, setUniforms) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, out ? out.buffer : null);
    gl.viewport(0, 0, out ? out.w : canvas.width, out ? out.h : canvas.height);
    gl.useProgram(program.program);
    setUniforms(program.loc);
    gl.bindBuffer(gl.ARRAY_BUFFER, meshes.full.buffer);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 24, 0);
    gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 24, 12);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
  function blurInto(source, out, dx, dy, w, h) {
    fullPass(post.blur, out, u => {
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, source);
      gl.uniform1i(u.uTex, 0);
      gl.uniform2f(u.uStep, dx / w, dy / h);
    });
  }
  /** Bloom from the bright parts, a blurred copy for focus effects, then everything onto the canvas. */
  function finishFrame({bloom, threshold, dof, focus, near, far, tilt, vignette}) {
    if (!post.active) return;
    const {scene, a, b, c, d} = post, hw = a.w, hh = a.h;
    gl.disable(gl.DEPTH_TEST);
    gl.disable(gl.BLEND);
    gl.depthMask(false);
    if (bloom > 0) {
      fullPass(post.bright, a, u => {
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, scene.texture);
        gl.uniform1i(u.uTex, 0);
        gl.uniform1f(u.uThreshold, threshold);
      });
      for (const spread of [1, 2.5]) {
        blurInto(a.texture, b, spread, 0, hw, hh);
        blurInto(b.texture, a, 0, spread, hw, hh);
      }
    }
    const soft = dof > .01 || tilt > .01;
    if (soft) {
      blurInto(scene.texture, c, 1.5, 0, scene.w, scene.h);
      blurInto(c.texture, d, 0, 1.5, hw, hh);
      blurInto(d.texture, c, 2.5, 0, hw, hh);
      blurInto(c.texture, d, 0, 2.5, hw, hh);
    }
    fullPass(post.composite, null, u => {
      const bind = (unitIndex, texture, name) => {
        gl.activeTexture(gl.TEXTURE0 + unitIndex);
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.uniform1i(u[name], unitIndex);
      };
      bind(0, scene.texture, "uScene");
      bind(1, bloom > 0 ? a.texture : scene.texture, "uBloom");
      bind(2, soft ? d.texture : scene.texture, "uBlur");
      bind(3, scene.depthTexture || scene.texture, "uDepth");
      gl.uniform2f(u.uPx, 1 / scene.w, 1 / scene.h);
      gl.uniform1f(u.uBloomK, bloom);
      gl.uniform1f(u.uDof, scene.depthTexture ? dof : 0);
      gl.uniform1f(u.uFocus, focus);
      gl.uniform1f(u.uNear, near);
      gl.uniform1f(u.uFar, far);
      gl.uniform1f(u.uTilt, tilt);
      gl.uniform1f(u.uVignette, vignette);
      gl.uniform1f(u.uGrade, .22);
    });
    gl.activeTexture(gl.TEXTURE0);
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.depthMask(true);
    gl.useProgram(mainProgram);
  }
  function render(now) {
    frame = 0;
    const dt = Math.min(.05, last ? (now - last) / 1000 : 0);
    last = now;
    const animate = playing && !reduced();
    if (animate && mode !== "walk") time += dt;
    if (animate && mode === "walk") {
      const before = walk.t;
      walk.t = Math.min(T_OUT, walk.t + dt);
      if (before < T_FLY + .2 && walk.t >= T_FLY + .2) whoosh();
      // A foot lands every 0.72 m, when the camera bob is at its lowest.
      const step = Math.floor(sAt(walk.t) / .72);
      if (step > Math.floor(sAt(before) / .72)) footstep(step % 2);
      if (before < T_HOLD && walk.t >= T_HOLD) setAmbience(false);
    }
    blend = animate ? Math.min(1, blend + dt / 1.6) : 1;
    const liftGoal = mode === "summary" ? 1 : 0;
    lift = animate ? lift + (liftGoal - lift) * Math.min(1, dt * 3) : liftGoal;
    if (Math.abs(liftGoal - lift) < .001) lift = liftGoal;

    const width = canvas.clientWidth, height = canvas.clientHeight;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    watchSpeed(dt, animate);

    if (mode === "walk") { // the hand turns the phone a little towards the hazard being announced
      const goal = walk.top && walk.top.ahead < 4.5 && walk.t < T_END ? walk.top : null, rate = animate ? Math.min(1, dt * 2.5) : 1;
      walk.aim.k += ((goal ? 1 : 0) - walk.aim.k) * rate;
      if (goal) walk.aim.at = lerpV(walk.aim.at, [goal.pos[0], .25, goal.pos[2]], walk.aim.k > .05 ? rate : 1);
    }
    const cam = mode === "walk" ? walkCamera(walk.t, width) : {...orbitCamera(width), fp: 0, flash: 0};
    const near = cam.fp > .5 || cam.dive > .5 ? .02 : .1, far = 90;
    const viewProj = mul(perspective(cam.fov, width / Math.max(height, 1), near, far), lookAt(cam.eye, cam.target, unit(cam.up || [0, 1, 0])));

    for (const item of items) {
      const target = itemTarget(item), k = ease(blend);
      const next = blend < 1 ? lerpV(item.from, target, k) : target;
      const dx = next[0] - item.pos[0], dz = next[2] - item.pos[2], moved = Math.hypot(dx, dz);
      if (item.move) {
        const walking = moved > 1e-4 && moved < .5;
        if (walking) {
          item.travel += moved;
          const turn = Math.atan2(dx, dz) - item.ry;
          item.ry += Math.atan2(Math.sin(turn), Math.cos(turn)) * Math.min(1, dt * 8);
        }
        item.amp += ((walking ? .42 : 0) - item.amp) * Math.min(1, dt * 5 || 1);
        if (item.traffic) item.ry = item.key === "car" ? 0 : Math.PI;
      }
      item.pos = [next[0], 0, next[2]];
    }
    const me = walker();
    const phone = [me.p[0] + me.h[0] * .3, EYE, me.p[1] + me.h[1] * .3];
    const toPhone = Math.hypot(...sub(cam.eye, phone));
    const inPhone = mode === "walk" && walk.t >= T_DIVE && walk.t < T_HOLD + .3; // the camera is the phone
    const showBody = !inPhone && toPhone > .16, showPhone = !inPhone && toPhone > .015;
    nearEye = mode === "walk" ? cam.eye : null;
    // How close the view is to the walker: the shadow map follows the camera from the whole street to his path.
    const near3 = mode !== "walk" ? 0 : walk.t < T_HOLD ? ease(clamp(walk.t / T_FLY)) : 1 - ease(span(walk.t, T_HOLD, T_OUT));
    const ahead = [me.p[0] + me.h[0] * 4, 0, me.p[1] + me.h[1] * 4];
    shadowPass(lerpV([.5, 0, -2], ahead, near3), lerp(17, 9.5, near3), me);
    // While the camera flies to the phone, its screen shows the street from the lens.
    const live = mode === "walk" && walk.t < T_DIVE && screenTarget;
    if (live) renderScreen();

    beginFrame();
    currentViewProj = viewProj;
    setView(viewProj, cam.eye, lerp(20, 7, cam.fp), lerp(42, 21, cam.fp));
    gl.depthMask(true);
    drawStreet();
    drawItems();
    if (showBody || showPhone) drawWalker(me, showBody, showPhone, live ? (cam.dive || 0) : -1);
    gl.depthMask(false);
    drawShadows(me, showBody);
    drawLights(cam.eye);

    if (mode === "overview") overview(viewProj, width, height, me, dt, animate);
    else for (const item of items) item.label.classList.remove("is-visible");

    const look = sub(cam.target, cam.eye), flat = Math.hypot(look[0], look[2]) || 1;
    trafficSound(cam.eye, [look[0] / flat, look[2] / flat], dt);
    if (mode === "walk") {
      walkLogic(viewProj, width, height, me, dt);
      if (walk.top && walk.t < T_HOLD && Math.max(walk.top.size[0], walk.top.size[2]) < 1.5) drawRing(walk.top, .75 * cam.fp);
      if (walk.t > T_HOLD) drawRoute(LENGTH * ease(span(walk.t, T_HOLD + .2, T_OUT - .1)), span(walk.t, T_HOLD, T_HOLD + .6), viewProj, width, height);
      const shown = walk.t < T_DIVE ? 0 : walk.t < T_HOLD ? span(walk.t, T_DIVE + .15, T_DIVE + .6) : 1 - span(walk.t, T_HOLD, T_HOLD + .5);
      const opening = walk.t >= T_DIVE ? 1 - ease(span(walk.t, T_DIVE + .05, T_DIVE + .75)) : 0;
      iris.hidden = opening <= 0;
      if (opening > 0) {
        const strip = clamp((SCREEN_W / SCREEN_H) / (width / Math.max(height, 1))) * 50;
        const edge = lerp(50, 50 - strip, 1) - (50 - strip) * (1 - opening);
        iris.style.setProperty("--a", `${edge.toFixed(2)}%`);
        iris.style.setProperty("--b", `${(100 - edge).toFixed(2)}%`);
        iris.style.setProperty("--iris", `rgb(${palette.phone.map(c => Math.round(c * 255)).join(",")})`);
      }
      hud.style.opacity = shown.toFixed(3);
      hud.hidden = shown <= 0;
      flashLayer.style.opacity = cam.flash.toFixed(3);
      stage.classList.toggle("is-inside", cam.fp > .5);
    }
    if (mode === "summary") drawRoute(summaryRoute(dt, animate), 1, viewProj, width, height);
    // Finish: glow at night, focus on the phone while flying to it, a miniature look over the street.
    const flying = mode === "walk" && walk.t < T_DIVE;
    const overviewLook = mode !== "walk" ? 1 : walk.t < T_HOLD ? 1 - ease(clamp(walk.t / .9)) : span(walk.t, T_HOLD, T_OUT);
    finishFrame({
      bloom: isNight() ? .95 : 0, threshold: .6,
      dof: flying ? span(walk.t, .3, T_FLY * .8) * (1 - span(walk.t, T_FLY + .35, T_DIVE - .3)) * .8 : 0,
      focus: Math.max(.15, toPhone), near, far, tilt: .55 * overviewLook, vignette: lerp(.25, .4, cam.fp),
    });
    if (mode === "overview" || (mode === "walk" && walk.t <= T_HOLD)) for (const m of walk.marks) m.el.classList.remove("is-visible");
    gl.depthMask(true);
    if (!post.active) gl.bindFramebuffer(gl.FRAMEBUFFER, null);

    if (mode === "walk" && walk.t >= T_OUT) finishWalk();
    if (animate && onScreen) request();
  }

  /** Overview: the phone's camera sweeps the street; only hazards on the path get a spoken line. */
  function overview(viewProj, width, height, me, dt, animate) {
    sweep = animate ? Math.sin(time * .55) * .78 : 0;
    const phone = [me.p[0], EYE, me.p[1] - .3];
    let newest = null;
    for (const item of items) {
      const dx = item.pos[0] - phone[0], dz = item.pos[2] - phone[2];
      const bearing = Math.atan2(-dx, -dz);
      item.distance = Math.max(.5, Math.hypot(dx, dz) - Math.max(item.size[0], item.size[2]) / 2);
      item.hazard = item.weight >= .8 && dz < 0 && Math.abs(dx) < CORRIDOR + item.size[0] / 2;
      const inView = Math.abs(bearing - sweep) < HALF_FOV * .92 && item.distance < RANGE;
      if (inView && item.hazard && item.seen < .5 && item.seen + dt * 4 >= .5) newest = item;
      item.seen = animate ? clamp(item.seen + (inView ? dt * 4 : -dt * 2.2)) : (inView ? 1 : 0);
    }
    for (const item of items) {
      if (item.seen <= 0) continue;
      const [w, h, d] = item.size;
      const box = trs(item.pos[0], h / 2, item.pos[2], 0, w * 1.12, h * 1.08, d * 1.12);
      const color = item.hazard ? palette.error : palette.primary;
      draw(meshes.box, box, color, (item.hazard ? .14 : .06) * item.seen, 0);
      draw(meshes.edges, box, color, item.seen * (item.hazard ? 1 : .5), 0);
      if (item.hazard && Math.max(w, d) < 1.5) drawRing(item, .6 * item.seen);
    }
    const cone = trs(phone[0], phone[1], phone[2] - .05, sweep, RANGE, RANGE, RANGE);
    draw(meshes.frustum, cone, palette.primary, .1, 0);
    draw(meshes.frustumEdges, cone, palette.primary, .55, 0);
    // Labels follow the boxes on screen.
    for (const item of items) {
      const p = [item.pos[0], item.size[1] * 1.08 + .15, item.pos[2]];
      const clip = [0, 1, 2, 3].map(r => viewProj[r] * p[0] + viewProj[4 + r] * p[1] + viewProj[8 + r] * p[2] + viewProj[12 + r]);
      const visible = item.seen > .5 && clip[3] > 0;
      item.label.classList.toggle("is-visible", visible);
      if (!visible) continue;
      item.label.classList.toggle("is-hazard", item.hazard);
      setText(item.label, item.hazard ? `${item.name} · ${comma(item.distance)} м` : item.name);
      const x = (clip[0] / clip[3] * .5 + .5) * width, y = (1 - (clip[1] / clip[3] * .5 + .5)) * height;
      item.label.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -100%)`;
    }
    if (newest && animate) say(newest);
  }
  /** What the app would say about the newest hazard in the overview. */
  function say(item) {
    const [word, rank] = RULES[item.key] || [item.name.toLowerCase(), 1];
    speech.textContent = `«Впереди ${word}${rank < 3 ? `, примерно ${comma(item.distance)} метра` : ""}»`;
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

  // ---------- Modes ----------
  function setMode(next) {
    mode = next;
    figure.dataset.mode = next;
    for (const item of items) item.from = item.pos;
    blend = 0;
    stage.classList.toggle("is-walk", next === "walk");
    if (next !== "walk") {
      hud.hidden = true;
      iris.hidden = true;
      flashLayer.style.opacity = "0";
      stage.classList.remove("is-inside");
      for (const item of items) item.box.classList.remove("is-visible");
      if (canSpeak) speechSynthesis.cancel();
      setAmbience(false);
    }
    summary.hidden = next !== "summary";
    speech.classList.remove("is-visible");
    syncControls();
    redraw();
  }
  function startWalk() {
    if (mode === "walk") return;
    walk.start = orbitCamera(canvas.clientWidth);
    walk.clock0 = time; // traffic and the dog carry on where they were
    walk.said = new Set();
    walk.seen = new Set();
    walk.sayUntil = walk.noteUntil = 0;
    walk.aim = {k: 0, at: [0, 0, 0]};
    walk.marks = [];
    marksLayer.replaceChildren();
    walk.step = 0;
    walk.t = reduced() ? STEPS[0] : 0;
    setText(hudSayText, "");
    setText(hudNote, "");
    playing = true;
    audioStart();
    setMode("walk");
    setAmbience(true);
    setText(live, "Демонстрация: вид с камеры телефона на прогулке.");
    (reduced() ? controls.next : controls.toggle).focus({preventScroll: true});
  }
  function nextStep() {
    walk.step++;
    if (walk.step >= STEPS.length) { finishWalk(); return; }
    walk.t = STEPS[walk.step];
    syncControls();
    redraw();
  }
  function finishWalk() {
    const seen = walk.seen.size, said = [...walk.said].filter(x => typeof x !== "string").length;
    setText($("[data-sum-seen]"), String(seen));
    setText($("[data-sum-said]"), String(said));
    setText($("[data-sum-seen-label]"), `${plural(seen, "объект распознан", "объекта распознано", "объектов распознано")}`);
    setText($("[data-sum-said-label]"), plural(said, "опасность озвучена", "опасности озвучены", "опасностей озвучено"));
    const focusInside = figure.contains(document.activeElement);
    lift = 1;
    setMode("summary");
    setText(live, `Демонстрация завершена. Распознано объектов: ${seen}, озвучено опасностей: ${said}.`);
    if (focusInside) controls.replay.focus({preventScroll: true});
  }
  function closeWalk() {
    const focusInside = figure.contains(document.activeElement);
    for (const item of items) item.seen = 0;
    setMode("overview");
    for (const item of items) item.from = itemTarget(item); // the pedestrian starts over
    if (focusInside) controls.walk.focus({preventScroll: true});
  }
  function syncControls() {
    const walking = mode === "walk";
    controls.toggle.hidden = reduced();
    controls.toggle.textContent = playing ? (walking ? "Пауза" : "Остановить") : "Продолжить";
    controls.toggle.setAttribute("aria-label", playing ? (walking ? "Поставить демонстрацию на паузу" : "Остановить анимацию сцены")
      : "Продолжить анимацию сцены");
    controls.walk.hidden = mode !== "overview";
    controls.left.hidden = controls.right.hidden = walking;
    controls.exit.hidden = !walking;
    controls.next.hidden = !(walking && reduced());
    controls.next.textContent = walk.step >= STEPS.length - 1 ? "Итог" : "Далее";
    controls.sound.hidden = !(walking && (canSpeak || AudioCtx));
    controls.sound.setAttribute("aria-pressed", String(soundOn));
    controls.sound.textContent = soundOn ? "Звук: вкл" : "Звук: выкл";
    setText(caption, walking ? (reduced() ? `Демонстрация по шагам: ${walk.step + 1} из ${STEPS.length}. Иллюстрация, не экран приложения.`
      : "Так NaviSense «видит» улицу через камеру телефона. Иллюстрация, не экран приложения.")
      : mode === "summary" ? "Пройденный маршрут. Сцену можно повернуть мышью или пальцем."
        : "Схема работы, не экран приложения. Нажмите на сцену, чтобы пройтись с камерой телефона.");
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
  setMode("overview");
  blend = 1;

  controls.toggle.addEventListener("click", () => {
    playing = !playing;
    if (!playing) {
      speech.classList.remove("is-visible");
      if (canSpeak) speechSynthesis.pause();
      sound.ctx?.suspend();
    } else {
      if (canSpeak) speechSynthesis.resume();
      if (mode === "walk") sound.ctx?.resume();
    }
    syncControls();
    redraw();
  });
  controls.walk.addEventListener("click", startWalk);
  controls.replay.addEventListener("click", () => { closeWalk(); startWalk(); });
  controls.close.addEventListener("click", closeWalk);
  controls.exit.addEventListener("click", closeWalk);
  controls.next.addEventListener("click", nextStep);
  controls.sound.addEventListener("click", () => {
    soundOn = !soundOn;
    if (!soundOn && canSpeak) speechSynthesis.cancel();
    if (soundOn) audioStart();
    setAmbience(mode === "walk" && walk.t < T_HOLD);
    syncControls();
  });
  figure.addEventListener("keydown", event => {
    if (event.key === "Escape" && mode !== "overview") { event.preventDefault(); closeWalk(); }
  });
  for (const [button, step] of [[controls.left, -.35], [controls.right, .35]]) {
    button.addEventListener("click", () => { yaw += step; redraw(); });
  }
  // Drag to look around (horizontal on touch, so the page still scrolls); a plain click starts the walk.
  let drag = null;
  stage.addEventListener("pointerdown", event => {
    if (event.target.closest("button") || mode === "walk") return;
    drag = {x: event.clientX, y: event.clientY, yaw, pitch, moved: false};
    stage.setPointerCapture(event.pointerId);
  });
  stage.addEventListener("pointermove", event => {
    if (!drag) return;
    if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) > 6) drag.moved = true;
    yaw = drag.yaw - (event.clientX - drag.x) * .008;
    pitch = Math.min(1.15, Math.max(.18, drag.pitch + (event.clientY - drag.y) * .005));
    redraw();
  });
  stage.addEventListener("pointerup", () => {
    if (drag && !drag.moved && mode === "overview") startWalk();
    drag = null;
  });
  stage.addEventListener("pointercancel", () => { drag = null; });

  document.addEventListener("navisense:preferences", () => {
    readPalette();
    if (reduced()) {
      speech.classList.remove("is-visible");
      if (mode === "walk") { // continue from the nearest step
        walk.step = Math.max(0, STEPS.findLastIndex(t => t <= walk.t + .01));
        walk.t = STEPS[walk.step];
      }
    }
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
    if (canSpeak) speechSynthesis.cancel();
    sound.ctx?.suspend();
    figure.hidden = true;
    if (fallback) fallback.hidden = false;
    figure.closest(".hero-visual")?.classList.remove("has-scene");
  });
})();
