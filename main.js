import * as THREE from 'three';
import { OrbitControls }              from 'three/addons/controls/OrbitControls.js';
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { RGBELoader }                 from 'three/addons/loaders/RGBELoader.js';

// ─── Constants ────────────────────────────────────────────────────────────────
// Sphere sizing: volume ∝ market cap  (r = SPHERE_FACTOR * cbrt(cap / REF_CAP))
const SPHERE_REF_CAP = 1e11;   // $100B → radius = SPHERE_FACTOR
const SPHERE_FACTOR  = 0.55;
const SPHERE_MIN     = 0.10;
const SPHERE_MAX     = 3.20;
const TUBE_R        = 0.038;
const HIT_R         = 0.26;
const ARROW_H       = 0.62;   // arrowhead height  (was 0.38)
const ARROW_R       = 0.20;   // arrowhead radius  (was 0.11)
const CURVE_SEGS    = 64;
const LAYOUT_ITER   = 350;
const SPRING_LEN    = 2.0;
const SWEEP_DUR     = 0.55;   // seconds for the light-sweep animation

// ─── Private / valuation-only companies ──────────────────────────────────────
const PRIVATE_COMPANIES = new Set([
  'openai', 'anthropic', 'xai', 'mistral',
  'lambda labs', 'crusoe', 'nscale', 'fluidstack',
]);
// Non-US public (still has live data via Yahoo Finance tickers)
const NON_US_PUBLIC = new Set(['softbank', 'sk hynix', 'samsung']);

// Loaded from data/private_valuations.json — { company: { as_of, source } }
let privateVals = {};

// ─── Company colors ───────────────────────────────────────────────────────────
const COMPANY_COLORS = {
  nvidia:               0x76b900,
  openai:               0x19c37d,
  anthropic:            0xe8a045,
  google:               0x4285f4,
  xai:                  0xffffff,
  meta:                 0x0866ff,
  mistral:              0xff5500,
  amd:                  0xed1c24,
  intel:                0x0071c5,
  broadcom:             0xcc0000,
  marvell:              0x006cb7,
  microsoft:            0x00a4ef,
  amazon:               0xff9900,
  oracle:               0xcc2200,
  coreweave:            0x7b2fff,
  'lambda labs':        0x00ccff,
  nebius:               0x3399ff,
  crusoe:               0x22bb77,
  nscale:               0x9933ff,
  fluidstack:           0x00aacc,
  iren:                 0xff6600,
  tsmc:                 0x005baa,
  'sk hynix':           0x003087,
  micron:               0x0f62fe,
  samsung:              0x1428a0,
  asml:                 0x009bde,
  supermicro:           0xc00000,
  arista:               0xff6319,
  arm:                  0x0091bd,
  lumentum:             0x7ab800,
  equinix:              0xff5a00,
  'digital realty':     0x0066cc,
  vertiv:               0xe4002b,
  'constellation energy': 0x005eb8,
  'nrg energy':         0x00843d,
  softbank:             0xcc0000,
  blackstone:           0x333333,
  'blue owl':           0x1565c0,
  carlyle:              0x2e4057,
};
const DEFAULT_COLOR = 0x8899ff;

// ─── Icon map: node ID → icon filename (with extension) ──────────────────────
const ICON_MAP = {
  nvidia:               'nvidia.png',
  openai:               'openai.png',
  anthropic:            'anthropic.png',
  google:               'google.png',
  xai:                  'xai.png',
  meta:                 'meta.png',
  mistral:              'mistral.png',
  amd:                  'amd.png',
  intel:                'intel.png',
  broadcom:             'broadcom.png',
  marvell:              'marvell.png',
  'marvell technology': 'marvell.png',
  microsoft:            'microsoft.png',
  amazon:               'amazon.png',
  oracle:               'oracle.png',
  coreweave:            'coreweave.jpg',
  'lambda labs':        'lambda_labs.png',
  nebius:               'nebius.png',
  crusoe:               'crusoe.png',
  nscale:               'nscale.png',
  fluidstack:           'fluidstack.png',
  iren:                 'iren.png',
  tsmc:                 'tsmc.png',
  'sk hynix':           'sk_hynix.png',
  micron:               'micron.png',
  samsung:              'samsung.png',
  'samsung electronics':'samsung.png',
  asml:                 'asml.png',
  supermicro:           'supermicro.png',
  arista:               'arista.png',
  'arista networks':    'arista.png',
  arm:                  'arm.png',
  'arm holdings':       'arm.png',
  lumentum:             'lumentum.png',
  equinix:              'equinix.png',
  'digital realty':     'digital_realty.png',
  vertiv:               'vertiv.png',
  'constellation energy':'constellation.png',
  'nrg energy':         'nrg.png',
  softbank:             'softbank.png',
  blackstone:           'blackstone.png',
  'blue owl':           'blue_owl.png',
  'blue owl capital':   'blue_owl.png',
  carlyle:              'carlyle.png',
  'carlyle group':      'carlyle.png',
};

// ─── Globals ──────────────────────────────────────────────────────────────────
let scene, camera, renderer, labelRenderer, controls;
const raycaster    = new THREE.Raycaster();
const occRaycaster = new THREE.Raycaster();
const mouse        = new THREE.Vector2();
const clock        = new THREE.Clock();
let hoveredEdge    = null;
let hoveredNode    = null;
let selectedEdge   = null;   // edge whose popup is currently open
let graphData      = null;
let marketCaps     = {};        // { company_key: usd }
let lastCapsRefresh = null;

const edgeObjects  = [];  // { tube, hitMesh, arrowMesh, tubeMat, arrowMat, edgeData, sweepProg }
const nodeObjects  = [];  // { mesh, nodeData, iconSprite }

// Scale reference spheres
const SCALE_REFS = [
  { key: '_costco', name: 'COSTCO', icon: 'costco.png', color: 0xcc3333 },
  { key: '_mattel', name: 'MATTEL', icon: 'mattel.jpg',  color: 0x3355cc },
];
let scaleMeshes  = [];   // [{ mesh, iconSprite, key }]
let scaleVisible = false;

const texLoader = new THREE.TextureLoader();

// ─── Market cap → sphere radius (log scale) ───────────────────────────────────
function marketCapRadius(nodeId) {
  const cap = marketCaps[nodeId] ??
              marketCaps[nodeId.replace(/ /g, '_')] ??
              marketCaps[nodeId.split(' ')[0]];

  if (cap && cap > 0) {
    const r = SPHERE_FACTOR * Math.cbrt(cap / SPHERE_REF_CAP);
    return Math.max(SPHERE_MIN, Math.min(SPHERE_MAX, r));
  }
  // Fallback: size field from graph.json
  const n = graphData?.nodes.find(n => n.id === nodeId);
  return SPHERE_FACTOR * Math.cbrt(((n?.size ?? 1) * 20e9) / SPHERE_REF_CAP);
}

function capitalize(s) {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : '';
}

function fmtUSD(n) {
  if (!n) return null;
  if (n >= 1e12) return `$${(n / 1e12).toFixed(2)}T`;
  if (n >= 1e9)  return `$${(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6)  return `$${(n / 1e6).toFixed(0)}M`;
  return `$${n.toLocaleString()}`;
}

// Desaturate a hex color to a near-white pastel (same hue, low sat, high lightness)
function toPastel(hex) {
  const c = new THREE.Color(hex);
  const hsl = { h: 0, s: 0, l: 0 };
  c.getHSL(hsl);
  return new THREE.Color().setHSL(hsl.h, 0.14, 0.91);
}

function fmtTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso + 'Z');
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) +
         ' ' + d.toLocaleDateString([], { month: 'short', day: 'numeric' });
}

// ─── Fetch market caps ────────────────────────────────────────────────────────
async function fetchMarketCaps() {
  const overlay = document.getElementById('loading-overlay');
  const loadTxt = document.getElementById('loading-text');
  const el      = document.getElementById('caps-refresh');
  const showOverlay = (msg, color = '#7799cc') => {
    if (overlay) overlay.classList.remove('hidden');
    if (loadTxt) loadTxt.textContent = msg;
    if (el) { el.textContent = msg + '…'; el.style.color = color; }
  };
  const hideOverlay = () => {
    if (overlay) overlay.classList.add('hidden');
    if (el) el.style.color = '';
  };

  showOverlay('FETCHING LIVE MARKET CAPS');

  // Always load private valuations for as_of dates
  try {
    const pv = await fetch('./data/private_valuations.json').then(r => r.json());
    privateVals = pv;
  } catch (_) {}

  // Try live server first
  try {
    const r = await fetch('/api/market_caps', { signal: AbortSignal.timeout(10000) });
    if (r.ok) {
      marketCaps = await r.json();
      lastCapsRefresh = marketCaps['_refreshed_at'] || new Date().toISOString();
      hideOverlay();
      updateStatusBar();
      return;
    }
  } catch (_) { /* server not running */ }

  // Fall back to cached file
  showOverlay('LOADING CACHED CAPS', '#886644');
  try {
    const r = await fetch('./data/market_caps.json');
    if (r.ok) {
      marketCaps = await r.json();
      lastCapsRefresh = marketCaps['_refreshed_at'] || null;
      hideOverlay();
      updateStatusBar();
    }
  } catch (_) {
    hideOverlay();
    if (el) { el.textContent = 'CAPS UNAVAILABLE'; el.style.color = '#884444'; }
  }
}

// Returns the display label string for market cap or valuation
function capLabel(nodeId) {
  const cap = marketCaps[nodeId] ??
              marketCaps[nodeId.replace(/ /g, '_')] ??
              marketCaps[nodeId.split(' ')[0]] ??
              0;
  if (!cap || cap <= 0) return '';

  const isPrivate = PRIVATE_COMPANIES.has(nodeId);
  const prefix = isPrivate ? 'VAL' : 'MCAP';
  const tag    = isPrivate ? 'PRIVATE' : 'PUBLIC';

  return `${prefix} ${fmtUSD(cap)}  ·  ${tag}`;
}

// ─── Force-Directed 3D Layout ─────────────────────────────────────────────────
function computeLayout(nodes, edges) {
  const map = {};
  nodes.forEach(n => {
    n.px = (Math.random() - 0.5) * 3.5;
    n.py = (Math.random() - 0.5) * 3.5;
    n.pz = (Math.random() - 0.5) * 3.5;
    n.vx = n.vy = n.vz = 0;
    map[n.id] = n;
  });

  for (let iter = 0; iter < LAYOUT_ITER; iter++) {
    const cool = 1 - iter / LAYOUT_ITER;
    nodes.forEach(n => { n.fx = 0; n.fy = 0; n.fz = 0; });

    for (let a = 0; a < nodes.length; a++) {
      for (let b = a + 1; b < nodes.length; b++) {
        const na = nodes[a], nb = nodes[b];
        const dx = nb.px - na.px, dy = nb.py - na.py, dz = nb.pz - na.pz;
        const dist2 = dx*dx + dy*dy + dz*dz + 0.01;
        const dist  = Math.sqrt(dist2);
        const f     = 90 / dist2;
        na.fx -= f*dx/dist; na.fy -= f*dy/dist; na.fz -= f*dz/dist;
        nb.fx += f*dx/dist; nb.fy += f*dy/dist; nb.fz += f*dz/dist;
      }
    }

    edges.forEach(e => {
      const src = map[e.source], tgt = map[e.target];
      if (!src || !tgt) return;
      const dx = tgt.px - src.px, dy = tgt.py - src.py, dz = tgt.pz - src.pz;
      const dist = Math.sqrt(dx*dx + dy*dy + dz*dz) + 0.001;
      const f = (dist - SPRING_LEN) * 0.07;
      src.fx += f*dx/dist; src.fy += f*dy/dist; src.fz += f*dz/dist;
      tgt.fx -= f*dx/dist; tgt.fy -= f*dy/dist; tgt.fz -= f*dz/dist;
    });

    nodes.forEach(n => {
      n.fx -= n.px * 0.022;
      n.fy -= n.py * 0.022;
      n.fz -= n.pz * 0.022;
    });

    nodes.forEach(n => {
      n.vx = (n.vx + n.fx) * 0.78;
      n.vy = (n.vy + n.fy) * 0.78;
      n.vz = (n.vz + n.fz) * 0.78;
      n.px += n.vx * cool;
      n.py += n.vy * cool;
      n.pz += n.vz * cool;
    });
  }
}

// ─── Tube sweep ShaderMaterial ────────────────────────────────────────────────
function createTubeMaterial() {
  return new THREE.ShaderMaterial({
    uniforms: {
      uSweep:     { value: -1.0 },                          // -1=off, 0→1=sweeping, 2=fully lit
      uBaseCol:   { value: new THREE.Color(0xffffff) },
      uHighCol:   { value: new THREE.Color(0x99bbff) },
    },
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }
    `,
    fragmentShader: `
      uniform float uSweep;
      uniform vec3  uBaseCol;
      uniform vec3  uHighCol;
      varying vec2  vUv;

      void main() {
        float t = vUv.x;   // 0 = source end, 1 = target end

        float lit;
        if (uSweep >= 1.5) {
          lit = 1.0;
        } else if (uSweep < 0.0) {
          lit = 0.0;
        } else {
          lit = step(t, uSweep);
        }

        // Bright leading-edge pulse
        float edge = 0.0;
        if (uSweep >= 0.0 && uSweep < 1.5) {
          float d = uSweep - t;
          edge = smoothstep(0.0, 0.01, d) * (1.0 - smoothstep(0.0, 0.07, d)) * 2.5;
        }

        vec3 col   = mix(uBaseCol * 0.55, uHighCol, lit) + uHighCol * edge;
        float alpha = mix(0.52, 0.97, lit) + edge * 0.25;
        gl_FragColor = vec4(col, clamp(alpha, 0.0, 1.0));
      }
    `,
    transparent: true,
    depthWrite:  false,
    side:        THREE.DoubleSide,
  });
}

// ─── Add Node ─────────────────────────────────────────────────────────────────
function addNode(nodeData) {
  const r      = marketCapRadius(nodeData.id);
  const satHex = COMPANY_COLORS[nodeData.id] ?? DEFAULT_COLOR;
  const satColor  = new THREE.Color(satHex);
  const pastColor = toPastel(satHex);

  const geo = new THREE.SphereGeometry(r, 64, 64);
  const mat = new THREE.MeshPhysicalMaterial({
    color:       pastColor,
    emissive:    satColor.clone(),
    emissiveIntensity: 0,
    metalness:   0.0,
    roughness:   0.28,
    transmission: 0.30,
    thickness:   r * 1.2,
    ior:         1.35,
    iridescence: 0.20,
    iridescenceIOR: 1.25,
    iridescenceThicknessRange: [60, 180],
    envMapIntensity: 0.9,
    clearcoat:   0.3,
    clearcoatRoughness: 0.3,
  });

  const mesh = new THREE.Mesh(geo, mat);
  mesh.position.set(nodeData.px, nodeData.py, nodeData.pz);
  scene.add(mesh);

  // CSS2DObject label — crisp browser-rendered font; position updated per frame
  const wrap = document.createElement('div');
  wrap.className = 'node-label-wrap';
  const nameLine = document.createElement('div');
  nameLine.className   = 'node-name';
  nameLine.textContent = nodeData.id.toUpperCase();
  wrap.appendChild(nameLine);
  const cap = capLabel(nodeData.id);
  if (cap) {
    const capLine = document.createElement('div');
    capLine.className   = 'node-cap';
    capLine.textContent = cap;
    wrap.appendChild(capLine);
  }
  const label = new CSS2DObject(wrap);
  label.position.set(0, r, 0); // animate() moves it to the camera-facing surface each frame
  mesh.add(label);

  // Logo icon sphere size (used to offset label above logo)
  const logoH = Math.min(r * 1.1, r * 1.8);

  // Icon sprite — always faces camera, centered on sphere
  const iconFile = ICON_MAP[nodeData.id];
  let iconSprite = null;
  if (iconFile) {
    texLoader.load(
      `./icons/${iconFile}`,
      tex => {
        tex.colorSpace = THREE.SRGBColorSpace;
        const spriteMat = new THREE.SpriteMaterial({
          map: tex, transparent: true, depthTest: true, sizeAttenuation: true,
        });
        const sprite = new THREE.Sprite(spriteMat);
        const aspect = tex.image ? (tex.image.width / tex.image.height) : 1;
        const base   = Math.min(r * 1.1, r * 1.8);
        sprite.scale.set(Math.min(base * aspect, r * 1.8), base, 1);
        sprite.position.copy(mesh.position);
        sprite.renderOrder = 2;
        scene.add(sprite);
        const entry = nodeObjects.find(o => o.mesh === mesh);
        if (entry) entry.iconSprite = sprite;
      },
      undefined, () => {}
    );
  }

  const glowLight = new THREE.PointLight(satHex, 0, r * 10);
  mesh.add(glowLight);

  nodeObjects.push({ mesh, nodeData, iconSprite: null, label, logoH, satColor, pastColor, selected: false, glowLight, baseY: nodeData.py });
}

// ─── Add Edge ─────────────────────────────────────────────────────────────────
function addEdge(edgeData, posMap, allEdges) {
  const srcPos = posMap[edgeData.source];
  const tgtPos = posMap[edgeData.target];
  if (!srcPos || !tgtPos) return;

  const srcR  = marketCapRadius(edgeData.source);
  const tgtR  = marketCapRadius(edgeData.target);
  const dir   = new THREE.Vector3().subVectors(tgtPos, srcPos);
  const len   = dir.length();
  const dirN  = dir.clone().normalize();

  const start = srcPos.clone().add(dirN.clone().multiplyScalar(srcR + 0.05));
  // Tube runs all the way to sphere surface — arrow overlays it at the tip
  const end   = tgtPos.clone().sub(dirN.clone().multiplyScalar(tgtR + 0.05));

  let perp = new THREE.Vector3().crossVectors(dirN, new THREE.Vector3(0, 1, 0)).normalize();
  if (perp.lengthSq() < 0.01) perp.set(1, 0, 0);

  // Spread parallel edges: each A→B edge gets a unique bend offset
  const sameDirEdges = allEdges.filter(e => e.source === edgeData.source && e.target === edgeData.target);
  const sameDirIdx   = sameDirEdges.indexOf(edgeData);
  // Lexicographic sign keeps A→B and B→A consistently on opposite sides
  const lexSign    = edgeData.source < edgeData.target ? 1 : -1;
  const bendFactor = lexSign * (0.28 + 0.18 * sameDirIdx);

  const mid     = new THREE.Vector3().addVectors(start, end).multiplyScalar(0.5);
  const control = mid.clone().add(perp.clone().multiplyScalar(bendFactor * len));
  const curve   = new THREE.QuadraticBezierCurve3(start, control, end);

  // ── Visual tube with sweep shader ─────────────────────────────────────────
  const tubeGeo = new THREE.TubeGeometry(curve, CURVE_SEGS, TUBE_R, 8, false);
  const tubeMat = createTubeMaterial();
  const tube    = new THREE.Mesh(tubeGeo, tubeMat);
  scene.add(tube);

  // ── Wide invisible hit mesh ────────────────────────────────────────────────
  const hitGeo  = new THREE.TubeGeometry(curve, 32, HIT_R, 6, false);
  const hitMat  = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false });
  const hitMesh = new THREE.Mesh(hitGeo, hitMat);
  scene.add(hitMesh);

  // ── Arrowhead ──────────────────────────────────────────────────────────────
  const arrowGeo = new THREE.ConeGeometry(ARROW_R, ARROW_H, 16);
  const arrowMat = new THREE.MeshStandardMaterial({
    color:     0xffffff,
    emissive:  new THREE.Color(0x223355),
    metalness: 0.55,
    roughness: 0.28,
    transparent: true,
    opacity:   0.80,
  });
  const arrowMesh = new THREE.Mesh(arrowGeo, arrowMat);

  // Arrow tip = exactly where the tube ends (curve endpoint)
  // Arrow direction = curve tangent at that point
  const pA       = curve.getPoint(0.85);
  const tipPos   = curve.getPoint(1.00);   // this IS on the sphere surface
  const arrowDir = tipPos.clone().sub(pA).normalize();
  arrowMesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), arrowDir);
  // Center the cone so its tip aligns with the tube end
  arrowMesh.position.copy(tipPos).sub(arrowDir.clone().multiplyScalar(ARROW_H / 2));
  scene.add(arrowMesh);

  // ── Amount label (always-visible USD tag on edge midpoint) ────────────────
  let amountAnchor = null;
  if (edgeData.amount_usd && edgeData.amount_usd > 0) {
    amountAnchor = new THREE.Object3D();
    amountAnchor.position.copy(curve.getPoint(0.5));
    scene.add(amountAnchor);
    const div = document.createElement('div');
    div.className = 'edge-amount';
    div.textContent = fmtUSD(edgeData.amount_usd);
    amountAnchor.add(new CSS2DObject(div));
  }

  edgeObjects.push({
    tube, hitMesh, arrowMesh, tubeMat, arrowMat, edgeData,
    sweepProg: -1.0,   // -1 = idle
    bendFactor, curve, amountAnchor,
  });
}

// ─── Rebuild edge geometry (node float / hover width change) ─────────────────
function rebuildEdge(obj) {
  const srcNode = nodeObjects.find(n => n.nodeData.id === obj.edgeData.source);
  const tgtNode = nodeObjects.find(n => n.nodeData.id === obj.edgeData.target);
  if (!srcNode || !tgtNode) return;

  const srcPos = srcNode.mesh.position.clone();
  const tgtPos = tgtNode.mesh.position.clone();
  const srcR   = marketCapRadius(obj.edgeData.source);
  const tgtR   = marketCapRadius(obj.edgeData.target);

  const dir  = new THREE.Vector3().subVectors(tgtPos, srcPos);
  const len  = dir.length();
  const dirN = dir.clone().normalize();

  const start = srcPos.clone().add(dirN.clone().multiplyScalar(srcR + 0.05));
  const end   = tgtPos.clone().sub(dirN.clone().multiplyScalar(tgtR + 0.05));

  let perp = new THREE.Vector3().crossVectors(dirN, new THREE.Vector3(0, 1, 0)).normalize();
  if (perp.lengthSq() < 0.01) perp.set(1, 0, 0);

  const mid     = new THREE.Vector3().addVectors(start, end).multiplyScalar(0.5);
  const control = mid.clone().add(perp.clone().multiplyScalar(obj.bendFactor * len));
  const curve   = new THREE.QuadraticBezierCurve3(start, control, end);
  obj.curve     = curve;

  const isActive = (obj === hoveredEdge || obj === selectedEdge);
  const tubeR    = isActive ? TUBE_R * 2.2 : TUBE_R;

  const newTubeGeo = new THREE.TubeGeometry(curve, CURVE_SEGS, tubeR, 8, false);
  obj.tube.geometry.dispose();
  obj.tube.geometry = newTubeGeo;

  const newHitGeo = new THREE.TubeGeometry(curve, 32, HIT_R, 6, false);
  obj.hitMesh.geometry.dispose();
  obj.hitMesh.geometry = newHitGeo;

  const pA       = curve.getPoint(0.85);
  const tipPos   = curve.getPoint(1.00);
  const arrowDir = tipPos.clone().sub(pA).normalize();
  obj.arrowMesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), arrowDir);
  obj.arrowMesh.position.copy(tipPos).sub(arrowDir.clone().multiplyScalar(ARROW_H / 2));

  if (obj.amountAnchor) obj.amountAnchor.position.copy(curve.getPoint(0.5));
}

// ─── Scale reference spheres ──────────────────────────────────────────────────
function buildScaleSpheres() {
  SCALE_REFS.forEach(ref => {
    const cap = marketCaps[ref.key] || 0;
    const r   = cap > 0
      ? Math.max(SPHERE_MIN, Math.min(SPHERE_MAX, SPHERE_FACTOR * Math.cbrt(cap / SPHERE_REF_CAP)))
      : 0.70;

    const geo    = new THREE.SphereGeometry(r, 48, 48);
    const satCol = new THREE.Color(ref.color);
    const mat    = new THREE.MeshPhysicalMaterial({
      color:       toPastel(ref.color),
      emissive:    satCol,
      emissiveIntensity: 0,
      metalness:   0.0,
      roughness:   0.28,
      transmission: 0.30,
      thickness:   r * 1.2,
      ior:         1.35,
      iridescence: 0.20,
      iridescenceIOR: 1.25,
      iridescenceThicknessRange: [60, 180],
      envMapIntensity: 0.9,
      clearcoat:   0.3,
      clearcoatRoughness: 0.3,
    });

    const mesh = new THREE.Mesh(geo, mat);
    mesh.renderOrder = 0;
    mesh.visible = scaleVisible;
    scene.add(mesh);

    const entry = { mesh, iconSprite: null, key: ref.key };
    scaleMeshes.push(entry);

    texLoader.load(`./icons/${ref.icon}`, tex => {
      tex.colorSpace = THREE.SRGBColorSpace;
      const sm  = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: true });
      const sp  = new THREE.Sprite(sm);
      const base   = Math.min(r * 1.1, r * 1.8);
      const aspect = tex.image ? (tex.image.width / tex.image.height) : 1;
      sp.scale.set(Math.min(base * aspect, r * 1.8), base, 1);
      sp.renderOrder = 2;
      sp.visible = scaleVisible;
      scene.add(sp);
      entry.iconSprite = sp;
    }, undefined, () => {});

    const wrap = document.createElement('div');
    wrap.className = 'costco-label';
    const capStr = cap > 0 ? `MCAP ${fmtUSD(cap)}  ·  PUBLIC` : '—';
    wrap.innerHTML = `<div class="costco-name">${ref.name}</div>
                      <div class="costco-cap">${capStr}</div>
                      <div class="costco-sub">↑ FOR SCALE</div>`;
    document.body.appendChild(wrap);
    entry.labelEl = wrap;
  });
  if (document.documentElement.classList.contains('mobile')) buildMobileScaleRow();
}

function buildMobileScaleRow() {
  document.getElementById('m-scale-row')?.remove();
  const row = document.createElement('div');
  row.id = 'm-scale-row';

  SCALE_REFS.forEach(ref => {
    const cap = marketCaps[ref.key] || 0;
    const r   = cap > 0
      ? Math.max(SPHERE_MIN, Math.min(SPHERE_MAX, SPHERE_FACTOR * Math.cbrt(cap / SPHERE_REF_CAP)))
      : SPHERE_MIN;
    const pxR  = Math.max(5, Math.min(40, (r / SPHERE_FACTOR) * 20));
    const diam = Math.round(pxR * 2);
    const hex  = '#' + ref.color.toString(16).padStart(6, '0');

    const item = document.createElement('div');
    item.className = 'm-scale-item';

    const ball = document.createElement('div');
    ball.className = 'm-scale-ball';
    ball.style.cssText = `width:${diam}px;height:${diam}px;background:${hex};opacity:0.80`;

    const name = document.createElement('div');
    name.className = 'm-scale-name';
    name.textContent = ref.name;

    const capLbl = document.createElement('div');
    capLbl.className = 'm-scale-cap';
    capLbl.textContent = cap > 0 ? fmtUSD(cap) : '—';

    item.append(ball, name, capLbl);
    row.append(item);
  });

  document.getElementById('m-scene-controls')?.append(row);
}

function updateScalePositions() {
  if (!scaleMeshes.length || !scaleVisible) return;
  if (document.documentElement.classList.contains('mobile')) return;

  const d    = camera.position.distanceTo(controls.target);
  const vFOV = THREE.MathUtils.degToRad(camera.fov);
  const hFOV = 2 * Math.atan(Math.tan(vFOV / 2) * camera.aspect);
  const forward = controls.target.clone().sub(camera.position).normalize();
  const right   = new THREE.Vector3().crossVectors(forward, camera.up).normalize();
  const up      = new THREE.Vector3().crossVectors(right, forward);

  // Desktop: anchor above the toggle button
  let btn = document.getElementById('costco-toggle');
  let btnCx  = window.innerWidth  * 0.08;
  let btnTop = window.innerHeight * 0.88;
  if (btn) {
    const rect = btn.getBoundingClientRect();
    if (rect.width > 0) { btnCx = rect.left + rect.width / 2; btnTop = rect.top; }
  }

  const n = scaleMeshes.length;
  scaleMeshes.forEach((s, i) => {
    const r        = s.mesh.geometry.parameters.radius;
    const spreadPx = 110;
    const groupLeft = Math.max(btnCx - ((n - 1) / 2) * spreadPx, spreadPx * 0.55);
    const xPx      = groupLeft + i * spreadPx;
    const pxAbove  = 18 + r * (window.innerHeight / (2 * Math.tan(vFOV / 2) * d));
    const yPx      = btnTop - pxAbove;

    const ndcX = (xPx / window.innerWidth)  * 2 - 1;
    const ndcY = 1 - (yPx / window.innerHeight) * 2;
    const xOff = Math.tan(hFOV / 2) * d * ndcX;
    const yOff = Math.tan(vFOV / 2) * d * ndcY;

    s.mesh.position.copy(camera.position)
      .addScaledVector(forward, d)
      .addScaledVector(right, xOff)
      .addScaledVector(up, yOff);
    if (s.iconSprite) s.iconSprite.position.copy(s.mesh.position);

    if (s.labelEl) {
      const spherePxR = r * (window.innerHeight / (2 * Math.tan(vFOV / 2) * d));
      s.labelEl.style.left = `${xPx}px`;
      s.labelEl.style.top  = `${yPx - spherePxR - 6}px`;
    }
  });
}

// ─── Hover / Sweep ────────────────────────────────────────────────────────────
function pickEdge(clientX, clientY) {
  mouse.x =  (clientX / window.innerWidth)  * 2 - 1;
  mouse.y = -(clientY / window.innerHeight) * 2 + 1;
  raycaster.setFromCamera(mouse, camera);
  const hits = raycaster.intersectObjects(edgeObjects.map(e => e.hitMesh));
  if (!hits.length) return null;
  return edgeObjects.find(e => e.hitMesh === hits[0].object) ?? null;
}

function pickNode(clientX, clientY) {
  mouse.x =  (clientX / window.innerWidth)  * 2 - 1;
  mouse.y = -(clientY / window.innerHeight) * 2 + 1;
  raycaster.setFromCamera(mouse, camera);
  const hits = raycaster.intersectObjects(nodeObjects.map(o => o.mesh));
  if (!hits.length) return null;
  return nodeObjects.find(o => o.mesh === hits[0].object) ?? null;
}

// A node should be saturated if it's directly hovered OR connected to the hovered edge
function refreshNodeColors() {
  const edgeSrc  = hoveredEdge?.edgeData.source;
  const edgeTgt  = hoveredEdge?.edgeData.target;
  const selSrc   = selectedEdge?.edgeData.source;
  const selTgt   = selectedEdge?.edgeData.target;
  const nodeId   = hoveredNode?.nodeData.id;
  nodeObjects.forEach(o => {
    const id  = o.nodeData.id;
    const sat = o.selected || id === nodeId
             || id === edgeSrc || id === edgeTgt
             || id === selSrc  || id === selTgt;
    o.mesh.material.color.copy(sat ? o.satColor : o.pastColor);
  });
}

function onMouseMove(e) {
  const hitEdge = pickEdge(e.clientX, e.clientY);
  const hitNode = pickNode(e.clientX, e.clientY);

  const edgeChanged = hitEdge !== hoveredEdge;
  const nodeChanged = hitNode !== hoveredNode;

  if (edgeChanged) {
    const prevHovered = hoveredEdge;
    if (hoveredEdge && hoveredEdge !== selectedEdge) {
      hoveredEdge.sweepProg = -1.0;
      hoveredEdge.tubeMat.uniforms.uSweep.value = -1.0;
      hoveredEdge.arrowMat.color.set(0xffffff);
      hoveredEdge.arrowMat.emissive.set(0x223355);
      hoveredEdge.arrowMat.opacity = 0.80;
    }
    hoveredEdge = hitEdge;
    if (hoveredEdge && hoveredEdge !== selectedEdge && hoveredEdge.sweepProg < 0)
      hoveredEdge.sweepProg = 0.0;
    // Rebuild widths for old and new hovered edge
    if (prevHovered && prevHovered !== selectedEdge) rebuildEdge(prevHovered);
    if (hoveredEdge) rebuildEdge(hoveredEdge);
  }

  if (nodeChanged) hoveredNode = hitNode;

  if (edgeChanged || nodeChanged) {
    refreshNodeColors();
    document.body.style.cursor = (hoveredEdge || hoveredNode) ? 'pointer' : 'default';
  }
}

function onMouseClick(e) {
  if (e.target.closest('#popup') || e.target.closest('#info-panel') ||
      e.target.closest('#notes-panel') || e.target.closest('#left-column')) return;

  const hitNode = pickNode(e.clientX, e.clientY);
  if (hitNode) {
    hitNode.selected = !hitNode.selected;
    refreshNodeColors();
    return;
  }

  const hitEdge = pickEdge(e.clientX, e.clientY);
  if (hitEdge) {
    // Reset ALL other edges so only one is ever lit
    edgeObjects.forEach(obj => {
      if (obj !== hitEdge) {
        obj.sweepProg = -1.0;
        obj.tubeMat.uniforms.uSweep.value = -1.0;
        obj.arrowMat.color.set(0xffffff);
        obj.arrowMat.emissive.set(0x223355);
        obj.arrowMat.opacity = 0.80;
        rebuildEdge(obj);
      }
    });
    selectedEdge = hitEdge;
    rebuildEdge(hitEdge);
    refreshNodeColors();
    showPopup(hitEdge.edgeData, e.clientX, e.clientY);
  } else {
    hidePopup();
  }
}

// ─── Popup ────────────────────────────────────────────────────────────────────
function showPopup(ed, x, y) {
  const amount   = fmtUSD(ed.amount_usd);
  const amountEl = document.getElementById('popup-amount');

  document.getElementById('popup-date').textContent    = ed.date ?? 'Date unknown';
  document.getElementById('popup-title').textContent   = `${capitalize(ed.source)}  →  ${capitalize(ed.target)}`;
  document.getElementById('popup-snippet').textContent = ed.text ?? '';

  const srcEl = document.getElementById('popup-source');
  srcEl.innerHTML = '';
  srcEl.appendChild(document.createTextNode('Source: '));
  const a = document.createElement('a');
  a.target    = '_blank';
  a.rel       = 'noopener noreferrer';
  a.className = 'popup-link';
  if (ed.source_url) {
    a.href = ed.source_url;
    try { a.textContent = new URL(ed.source_url).hostname; }
    catch (_) { a.textContent = ed.source_url; }
  } else {
    // Fallback: Google search using the article title derived from the filename
    const title = (ed.source_file ?? '')
      .replace(/^\d+_/, '').replace(/_/g, ' ').replace(/\.txt$/i, '').trim()
      || `${ed.source} ${ed.target} deal`;
    a.href = `https://www.google.com/search?q=${encodeURIComponent(title)}`;
    a.textContent = 'search article ↗';
    a.style.fontStyle = 'italic';
  }
  srcEl.appendChild(a);

  if (amount) { amountEl.textContent = amount; amountEl.style.display = ''; }
  else          amountEl.style.display = 'none';

  // Report inaccuracy button
  const reportBtn = document.getElementById('popup-report');
  const subject   = encodeURIComponent(`AI Circular Financing - False Data - ${capitalize(ed.source)} to ${capitalize(ed.target)}`);
  const body      = encodeURIComponent(`Hi,\n\nI noticed a potential inaccuracy in the following data point:\n\n${capitalize(ed.source)} → ${capitalize(ed.target)}\nDate: ${ed.date ?? 'unknown'}\nSnippet: ${ed.text ?? ''}\n\nIssue:\n`);
  reportBtn.href  = `mailto:skylar.tianyu@gmail.com?subject=${subject}&body=${body}`;

  const W = 290, H = 220;
  let px = x + 18, py = y - 12;
  if (px + W > window.innerWidth)  px = x - W - 18;
  if (py + H > window.innerHeight) py = y - H;
  if (py < 8) py = 8;

  const popup = document.getElementById('popup');
  popup.style.left = `${px}px`;
  popup.style.top  = `${py}px`;
  popup.classList.remove('hidden');
}

function hidePopup() {
  document.getElementById('popup').classList.add('hidden');
  const prev = selectedEdge;
  selectedEdge = null;
  refreshNodeColors();
  if (prev) {
    prev.arrowMat.color.set(0xffffff);
    prev.arrowMat.emissive.set(0x223355);
    prev.arrowMat.opacity = 0.80;
    rebuildEdge(prev);
  }
}

// ─── Status bar ───────────────────────────────────────────────────────────────
function updateStatusBar() {
  const el = document.getElementById('caps-refresh');
  if (el) el.textContent = lastCapsRefresh ? `CAPS REFRESHED ${fmtTime(lastCapsRefresh)}` : 'CAPS —';
}

async function fetchAndShowScrapeStatus() {
  try {
    const r = await fetch('/api/status', { signal: AbortSignal.timeout(3000) });
    if (!r.ok) return;
    const s = await r.json();

    const el = document.getElementById('scrape-time');
    if (el) el.textContent = s.last_scrape ? `SCRAPED ${fmtTime(s.last_scrape)}` : 'NEVER SCRAPED';

    const btn = document.getElementById('scrape-btn');
    if (!btn) return;

    const isRunning = !!s.scrape_running;

    // Gray out if last scrape was within 7 days
    let recentBlock = false;
    if (!isRunning && s.last_scrape) {
      const lastDate = new Date(s.last_scrape.endsWith('Z') ? s.last_scrape : s.last_scrape + 'Z');
      const ageDays  = (Date.now() - lastDate.getTime()) / 86400000;
      if (ageDays < 7) {
        recentBlock = true;
        const nextDate = new Date(lastDate.getTime() + 7 * 86400000);
        const nextStr  = nextDate.toLocaleDateString([], { month: 'short', day: 'numeric' });
        btn.dataset.tooltip = `Recently scraped. Next eligible: ${nextStr}`;
      }
    }

    btn.disabled = isRunning || recentBlock;
    btn.classList.toggle('btn-recent', recentBlock);
    if (!recentBlock) delete btn.dataset.tooltip;
  } catch (_) { /* server offline */ }
}

async function triggerScrape() {
  const btn = document.getElementById('scrape-btn');
  if (btn) { btn.disabled = true; btn.textContent = 'SCRAPING…'; }
  try {
    await fetch('/api/scrape', { method: 'POST' });
    const poll = setInterval(async () => {
      const r = await fetch('/api/status');
      const s = await r.json();
      if (!s.scrape_running) {
        clearInterval(poll);
        if (btn) { btn.textContent = 'SCRAPE NOW'; btn.disabled = false; }
        fetchAndShowScrapeStatus();
      }
    }, 3000);
  } catch (_) {
    if (btn) { btn.textContent = 'SCRAPE NOW'; btn.disabled = false; }
    alert('Server not running. Start with: python server.py');
  }
}

// ─── Render loop ──────────────────────────────────────────────────────────────
function animate() {
  requestAnimationFrame(animate);
  const dt = clock.getDelta();
  controls.update();

  // Advance sweep animation for hovered edge
  edgeObjects.forEach(obj => {
    // Selected edge (popup open) always stays fully lit
    if (obj === selectedEdge) {
      obj.tubeMat.uniforms.uSweep.value = 2.0;
      obj.arrowMat.color.set(0x88ccff);
      obj.arrowMat.emissive.setRGB(0.4, 0.6, 1.0);
      obj.arrowMat.opacity = 1.0;
      return;
    }
    if (obj === hoveredEdge && obj.sweepProg >= 0 && obj.sweepProg < 1.0) {
      obj.sweepProg = Math.min(1.0, obj.sweepProg + dt / SWEEP_DUR);
      obj.tubeMat.uniforms.uSweep.value = obj.sweepProg;
      const bright = obj.sweepProg;
      obj.arrowMat.color.setRGB(1.0, 1.0, 1.0);
      obj.arrowMat.emissive.setRGB(0.3 * bright, 0.45 * bright, 0.9 * bright);
      obj.arrowMat.opacity = 0.80 + 0.20 * bright;
    }
    if (obj === hoveredEdge && obj.sweepProg >= 1.0) {
      obj.tubeMat.uniforms.uSweep.value = 2.0;
      obj.arrowMat.color.set(0x88ccff);
      obj.arrowMat.emissive.setRGB(0.4, 0.6, 1.0);
      obj.arrowMat.opacity = 1.0;
    }
  });

  // Float + glow for selected/hovered nodes and nodes connected to active/hovered edges
  const selSrc = selectedEdge?.edgeData.source;
  const selTgt = selectedEdge?.edgeData.target;
  const hvSrc  = hoveredEdge?.edgeData.source;
  const hvTgt  = hoveredEdge?.edgeData.target;
  nodeObjects.forEach(o => {
    const id = o.nodeData.id;
    const active = o.selected || id === selSrc || id === selTgt
                || o === hoveredNode || id === hvSrc || id === hvTgt;
    const targetY = o.baseY + (active ? 0.55 : 0);
    o.mesh.position.y += (targetY - o.mesh.position.y) * 0.07;
    const targetGlow = active ? 2.8 : 0;
    o.glowLight.intensity += (targetGlow - o.glowLight.intensity) * 0.09;
    const targetEmissive = active ? 0.32 : 0;
    o.mesh.material.emissiveIntensity += (targetEmissive - o.mesh.material.emissiveIntensity) * 0.09;
  });

  // Rebuild edges connected to any floating node so they track sphere positions
  const movingIds = new Set(
    nodeObjects.filter(o => Math.abs(o.mesh.position.y - o.baseY) > 0.003).map(o => o.nodeData.id)
  );
  if (movingIds.size > 0) {
    edgeObjects.forEach(obj => {
      if (movingIds.has(obj.edgeData.source) || movingIds.has(obj.edgeData.target))
        rebuildEdge(obj);
    });
  }

  // Update icon sprites + CSS2D label positions every frame
  {
    const camDir   = new THREE.Vector3();
    const right    = new THREE.Vector3();
    const screenUp = new THREE.Vector3();
    nodeObjects.forEach(({ mesh, iconSprite, label, logoH }) => {
      const r = mesh.geometry.parameters.radius;
      camDir.copy(camera.position).sub(mesh.position).normalize();

      if (iconSprite) {
        iconSprite.position.copy(mesh.position).addScaledVector(camDir, r * 1.02);
      }

      if (label) {
        // Place CSS2D anchor on sphere's camera-facing surface, above the logo.
        // label.position is in mesh LOCAL space (mesh has no rotation).
        right.crossVectors(camDir, camera.up).normalize();
        screenUp.crossVectors(right, camDir).normalize();
        // Anchor = camDir*r*1.02 + screenUp*(logoH/2 + gap), in local space
        const localCam = camDir.clone().multiplyScalar(r * 1.02);
        const localUp  = screenUp.clone().multiplyScalar(logoH / 2 + 1.1);
        label.position.copy(localCam).add(localUp);
      }
    });
  }

  // Raycasting occlusion: hide labels behind other spheres
  {
    const sphereMeshes = nodeObjects.map(o => o.mesh);
    nodeObjects.forEach(({ mesh, label }) => {
      if (!label) return;
      const worldPos = new THREE.Vector3();
      mesh.getWorldPosition(worldPos);
      const dir  = worldPos.clone().sub(camera.position);
      const dist = dir.length();
      occRaycaster.set(camera.position, dir.normalize());
      occRaycaster.near = 0;
      occRaycaster.far  = dist - mesh.geometry.parameters.radius * 0.05;
      const hits     = occRaycaster.intersectObjects(sphereMeshes, false);
      const occluded = hits.some(h => h.object !== mesh);
      label.element.style.opacity = occluded ? '0' : '';
    });
  }

  // Scale reference spheres: keep pinned above HIDE SCALE button
  updateScalePositions();
  scaleMeshes.forEach(s => {
    if (s.iconSprite) {
      const r      = s.mesh.geometry.parameters.radius;
      const camDir = camera.position.clone().sub(s.mesh.position).normalize();
      s.iconSprite.position.copy(s.mesh.position).addScaledVector(camDir, r * 1.02);
    }
  });

  renderer.render(scene, camera);
  labelRenderer.render(scene, camera);

  // Append perspective scale to each CSS2D label AFTER labelRenderer sets its transform
  {
    nodeObjects.forEach(({ mesh, label }) => {
      if (!label) return;
      const dist = camera.position.distanceTo(mesh.position);
      const s = Math.max(0.3, Math.min(1.8, 110 / dist));
      label.element.style.transform     += ` scale(${s})`;
      label.element.style.transformOrigin = 'center center';
    });
  }
}

// ─── Mobile layout ────────────────────────────────────────────────────────────
function initMobile() {
  const isMobile = document.documentElement.classList.contains('mobile');
  if (!isMobile) return;

  // In Opera DevTools emulation, window.innerHeight/Width reflect the TRUE desktop
  // viewport, not the emulated one. We pin everything to actual innerWidth/Height
  // so the layout works correctly regardless of environment.
  const W = window.innerWidth;
  const H = window.innerHeight;
  const root = document.documentElement;
  root.style.setProperty('--mvw', `${W}px`);
  root.style.setProperty('--mvh', `${H}px`);

  const mScroll   = document.getElementById('m-scroll');
  const mHeader   = document.getElementById('m-header');
  const mControls = document.getElementById('m-scene-controls');
  const carousel  = document.getElementById('m-carousel');
  const dots      = document.querySelectorAll('.m-dot');
  const mHint     = document.getElementById('m-enter-hint');

  // Carousel: update dots on scroll
  carousel?.addEventListener('scroll', () => {
    const idx = Math.round(carousel.scrollLeft / carousel.clientWidth);
    dots.forEach((d, i) => d.classList.toggle('active', i === idx));
  }, { passive: true });

  // Dots: click to jump to slide
  dots.forEach(dot => {
    dot.addEventListener('click', () => {
      const i = parseInt(dot.dataset.slide ?? '0', 10);
      carousel?.scrollTo({ left: i * carousel.clientWidth, behavior: 'smooth' });
    });
  });

  let inScene = false;

  function enterScene() {
    if (inScene) return;
    inScene = true;
    mHeader?.classList.add('scene-active');
    // Snap fully to scene section so intro content is fully out of view
    if (mScroll) {
      mScroll.scrollTop = H;
      mScroll.style.overflowY = 'hidden';
      mScroll.style.pointerEvents = 'none';
    }
    if (mHint) mHint.classList.remove('show');
    if (mControls) mControls.style.display = 'flex';
  }

  function exitScene() {
    if (!inScene) return;
    inScene = false;
    mHeader?.classList.remove('scene-active');
    if (mControls) mControls.style.display = 'none';
    if (mScroll) {
      mScroll.style.overflowY = 'auto';
      mScroll.style.pointerEvents = '';
      // rAF ensures overflow:auto is applied before the scroll assignment
      requestAnimationFrame(() => { mScroll.scrollTop = 0; });
    }
  }

  // Entering scene via downward scroll
  mScroll?.addEventListener('scroll', () => {
    if (!inScene && mScroll.scrollTop >= H * 0.85) enterScene();
  }, { passive: true });

  document.getElementById('m-back-btn')?.addEventListener('click', exitScene);

  // FAB toggle
  const fabBtn     = document.getElementById('m-fab-btn');
  const fabWrap    = document.getElementById('m-fab-wrap');
  const fabActions = document.getElementById('m-fab-actions');
  fabBtn?.addEventListener('click', e => {
    e.stopPropagation();
    const open = fabActions?.classList.toggle('open');
    fabBtn.classList.toggle('open', open);
    fabWrap?.classList.toggle('fab-open', open);
  });
  // Close FAB when tapping elsewhere
  document.addEventListener('click', () => {
    fabActions?.classList.remove('open');
    fabBtn?.classList.remove('open');
    fabWrap?.classList.remove('fab-open');
  });

  // SHOW/HIDE SCALE (now inside FAB)
  const mScaleBtn = document.getElementById('m-scale-btn');
  function applyScaleVisibility() {
    const isMob = document.documentElement.classList.contains('mobile');
    scaleMeshes.forEach(s => {
      const vis = scaleVisible && !isMob;
      s.mesh.visible = vis;
      if (s.iconSprite) s.iconSprite.visible = vis;
      if (s.labelEl) s.labelEl.style.display = vis ? '' : 'none';
    });
    const mScaleRow = document.getElementById('m-scale-row');
    if (mScaleRow) mScaleRow.style.display = (scaleVisible && isMob) ? 'flex' : 'none';
    if (mScaleBtn) mScaleBtn.textContent = scaleVisible ? 'HIDE SCALE' : 'SHOW SCALE';
    const dBtn = document.getElementById('costco-toggle');
    if (dBtn) dBtn.textContent = scaleVisible ? 'HIDE SCALE' : 'SHOW SCALE';
  }
  mScaleBtn?.addEventListener('click', () => {
    scaleVisible = !scaleVisible;
    applyScaleVisibility();
  });
  applyScaleVisibility(); // apply initial hidden state

  // Status bar collapse toggle
  const sceneStatusBar  = document.getElementById('m-scene-status-bar');
  const statusChevron   = document.getElementById('m-scene-status-chevron');
  sceneStatusBar?.addEventListener('click', () => {
    const collapsed = sceneStatusBar.classList.toggle('collapsed');
    if (statusChevron) statusChevron.textContent = collapsed ? '▸ SHOW' : '▾ HIDE';
  });

  // Mobile scrape button
  document.getElementById('m-scrape-btn')?.addEventListener('click', triggerScrape);

  // Mirror desktop status text → mobile status elements
  const desktopScrapeEl = document.getElementById('scrape-time');
  const desktopCapsEl   = document.getElementById('caps-refresh');
  const mScrapeEl       = document.getElementById('m-scrape-status');
  const mCapsEl         = document.getElementById('m-caps-status');
  if (desktopScrapeEl && mScrapeEl) {
    mScrapeEl.textContent = desktopScrapeEl.textContent;
    new MutationObserver(() => { mScrapeEl.textContent = desktopScrapeEl.textContent; })
      .observe(desktopScrapeEl, { childList: true, subtree: true, characterData: true });
  }
  if (desktopCapsEl && mCapsEl) {
    mCapsEl.textContent = desktopCapsEl.textContent;
    new MutationObserver(() => { mCapsEl.textContent = desktopCapsEl.textContent; })
      .observe(desktopCapsEl, { childList: true, subtree: true, characterData: true });
  }

  // Mirror loading overlay → mobile loading status + enter hint
  const overlay      = document.getElementById('loading-overlay');
  const mLoadingEl   = document.getElementById('m-loading-status');
  function showExploreHint() {
    if (!mHint) return;
    mHint.textContent = 'SCROLL DOWN TO EXPLORE ↓';
    mHint.classList.add('show');
  }
  if (overlay && mLoadingEl) {
    new MutationObserver(() => {
      const loading = !overlay.classList.contains('hidden');
      mLoadingEl.classList.toggle('hidden', !loading);
      if (!loading) showExploreHint();
    }).observe(overlay, { attributes: true, attributeFilter: ['class'] });
    // Show hint immediately if already loaded
    if (overlay.classList.contains('hidden')) showExploreHint();
  } else {
    showExploreHint();
  }

  // Mirror scrape/caps status into scene-mode status bar
  const mSceneScrapeEl = document.getElementById('m-scene-scrape');
  const mSceneCapsEl   = document.getElementById('m-scene-caps');
  if (desktopScrapeEl && mSceneScrapeEl) {
    mSceneScrapeEl.textContent = desktopScrapeEl.textContent;
    new MutationObserver(() => { mSceneScrapeEl.textContent = desktopScrapeEl.textContent; })
      .observe(desktopScrapeEl, { childList: true, subtree: true, characterData: true });
  }
  if (desktopCapsEl && mSceneCapsEl) {
    mSceneCapsEl.textContent = desktopCapsEl.textContent;
    new MutationObserver(() => { mSceneCapsEl.textContent = desktopCapsEl.textContent; })
      .observe(desktopCapsEl, { childList: true, subtree: true, characterData: true });
  }
}

// ─── Scene init ───────────────────────────────────────────────────────────────
function initScene() {
  scene = new THREE.Scene();
  // Background comes from CSS — keep Three.js canvas transparent

  camera = new THREE.PerspectiveCamera(20, innerWidth / innerHeight, 0.1, 600);
  camera.position.set(0, 0, 110);

  renderer = new THREE.WebGLRenderer({ canvas: document.getElementById('canvas'), antialias: true, alpha: true });
  renderer.setClearColor(0x000000, 0);
  renderer.setPixelRatio(devicePixelRatio);
  renderer.setSize(innerWidth, innerHeight);
  renderer.toneMapping        = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;

  new RGBELoader().load('./hdri/ferndale_studio_04_2k.hdr', tex => {
    tex.mapping       = THREE.EquirectangularReflectionMapping;
    scene.environment = tex;
  });

  labelRenderer = new CSS2DRenderer();
  labelRenderer.setSize(innerWidth, innerHeight);
  Object.assign(labelRenderer.domElement.style, {
    position: 'absolute', top: '0', left: '0', pointerEvents: 'none', zIndex: '5',
  });
  document.body.appendChild(labelRenderer.domElement);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.06;
  controls.minDistance   = 3;
  controls.maxDistance   = 400;

  scene.add(new THREE.AmbientLight(0xffffff, 0.35));
  const p1 = new THREE.PointLight(0x6688ff, 3.5, 70); p1.position.set(14, 18, 12);  scene.add(p1);
  const p2 = new THREE.PointLight(0xff5533, 2.0, 70); p2.position.set(-16, -10, -14); scene.add(p2);
  const p3 = new THREE.PointLight(0x44ffcc, 1.5, 50); p3.position.set(0, -12, 10);  scene.add(p3);

  window.addEventListener('resize', () => {
    camera.aspect = innerWidth / innerHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(innerWidth, innerHeight);
    labelRenderer.setSize(innerWidth, innerHeight);
  });
}

// ─── Main ─────────────────────────────────────────────────────────────────────
async function main() {
  initScene();

  window.addEventListener('mousemove', onMouseMove);
  window.addEventListener('click', onMouseClick);

  document.getElementById('popup-close').addEventListener('click', e => {
    e.stopPropagation(); hidePopup();
  });
  document.getElementById('info-close')?.addEventListener('click', e => {
    e.stopPropagation();
    document.getElementById('info-panel').style.display = 'none';
  });
  document.getElementById('scrape-btn')?.addEventListener('click', triggerScrape);
  document.getElementById('notes-btn')?.addEventListener('click', e => {
    e.stopPropagation();
    document.getElementById('notes-panel').classList.toggle('hidden');
  });
  document.getElementById('notes-close')?.addEventListener('click', e => {
    e.stopPropagation();
    document.getElementById('notes-panel').classList.add('hidden');
  });
  document.getElementById('nav-btn')?.addEventListener('click', e => {
    e.stopPropagation();
    document.getElementById('nav-popup').classList.toggle('hidden');
  });
  document.getElementById('nav-close')?.addEventListener('click', e => {
    e.stopPropagation();
    document.getElementById('nav-popup').classList.add('hidden');
  });
  document.getElementById('info-btn')?.addEventListener('click', e => {
    e.stopPropagation();
    document.getElementById('info-panel').classList.toggle('hidden');
  });
  document.getElementById('info-close')?.addEventListener('click', e => {
    e.stopPropagation();
    document.getElementById('info-panel').classList.add('hidden');
  });
  document.getElementById('costco-toggle')?.addEventListener('click', () => {
    scaleVisible = !scaleVisible;
    scaleMeshes.forEach(s => {
      s.mesh.visible = scaleVisible;
      if (s.iconSprite) s.iconSprite.visible = scaleVisible;
      if (s.labelEl) s.labelEl.style.display = scaleVisible ? '' : 'none';
    });
    const btn = document.getElementById('costco-toggle');
    if (btn) btn.textContent = scaleVisible ? 'HIDE SCALE' : 'SHOW SCALE';
  });

  // Fetch market caps first so spheres are correctly sized from the start
  await fetchMarketCaps();

  const graph = await fetch('./data/graph.json').then(r => r.json());
  graphData = graph;

  computeLayout(graph.nodes, graph.edges);

  // Wait for web fonts (Silkscreen) so canvas text renders correctly
  await document.fonts.ready;

  const posMap = {};
  graph.nodes.forEach(n => { posMap[n.id] = new THREE.Vector3(n.px, n.py, n.pz); });

  graph.nodes.forEach(n => addNode(n));
  graph.edges.forEach(e => addEdge(e, posMap, graph.edges));

  buildScaleSpheres();
  // Sync desktop button text to initial hidden state
  const dCostcoBtn = document.getElementById('costco-toggle');
  if (dCostcoBtn) dCostcoBtn.textContent = scaleVisible ? 'HIDE SCALE' : 'SHOW SCALE';

  document.getElementById('node-count').textContent = `Nodes: ${graph.nodes.length}`;
  document.getElementById('edge-count').textContent = `Edges: ${graph.edges.length}`;

  fetchAndShowScrapeStatus();
  initMobile();
  animate();
}

main();
