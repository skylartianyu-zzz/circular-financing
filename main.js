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

// Edge encoding: category → colour (validated pair, dark surface) + thickness.
// Financing links also thicken with log(disclosed $).
const CATEGORY_STYLE = {
  financing:    { base: 0xe76624, high: 0xffb27a, radius: TUBE_R,        alpha: 0.62, arrow: 1.0 },
  relationship: { base: 0x338ced, high: 0x9fcbff, radius: TUBE_R * 0.42, alpha: 0.34, arrow: 0.55 },
};
const TYPE_LABEL = {
  equity_investment: 'Equity investment', debt_financing: 'Debt financing',
  vendor_financing: 'Vendor financing / backstop', equity_grant: 'Warrants / equity grant',
  compute_commitment: 'Compute commitment', hardware_commitment: 'Hardware purchase commitment',
  infrastructure_lease: 'Data-center / power lease', acquisition: 'Acquisition',
  customer: 'Customer relationship', partnership: 'Partnership',
};
const QUALIFIER_PREFIX = { up_to: 'up to ', approximately: '~', cumulative: 'cumulative ', per_year: '', exact: '' };
const REPO_URL = 'https://github.com/skylartianyu-zzz/circular-financing';

// ─── Private / valuation-only companies (filled from graph.json node status) ─
const PRIVATE_COMPANIES = new Set();
const ACQUIRED = {};            // id -> { by, ticker }: valued at the last standalone price

// Loaded from data/private_valuations.json — { company: { as_of, source } }
let privateVals = {};

const DEFAULT_COLOR = 0x8899ff;

// ─── Roles: node colour + optional grouped layout ────────────────────────────
// Six roles in the AI capex chain. Palette checked against the two link colours
// (orange financing, blue relationship) under protan/deutan/tritan simulation:
// min OKLab ΔE 8.3 across every pair. Position (grouped layout), the legend and
// the node's name all repeat the role, so identity is never colour alone.
const ROLES = [
  { key: 'ai',       label: 'AI labs',                color: 0xcf59bb },
  { key: 'cloud',    label: 'Hyperscalers & cloud',   color: 0x6ef7e0 },
  { key: 'neocloud', label: 'Neoclouds',              color: 0xa8a8fa },
  { key: 'chips',    label: 'Chips & hardware',       color: 0x50da0b },
  { key: 'infra',    label: 'Data centers & power',   color: 0xecec79 },
  { key: 'investor', label: 'Investors',              color: 0xdda488 },
];
const ROLE_BY_KEY = Object.fromEntries(ROLES.map(r => [r.key, r]));
const SECTOR_ROLE = {
  'AI lab': 'ai', 'Hyperscaler': 'cloud', 'Cloud': 'cloud', 'Neocloud': 'neocloud',
  'Semiconductors': 'chips', 'Semi equipment': 'chips', 'Memory': 'chips',
  'Networking': 'chips', 'Servers': 'chips',
  'Data centers': 'infra', 'Power': 'infra', 'Power & cooling': 'infra',
  'Investor': 'investor',
};
const roleOf = n => SECTOR_ROLE[n?.sector] ?? 'investor';
let grouped = false;
const groupLabels = [];   // CSS2DObjects, shown only in the grouped layout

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
const occCache     = { cam: NaN, tick: 0 };
const occRaycaster = new THREE.Raycaster();
const mouse        = new THREE.Vector2();
const clock        = new THREE.Clock();
let hoveredEdge    = null;
let hoveredNode    = null;
let selectedEdge   = null;   // edge whose popup is currently open
const highlightedLinks = new Set();   // links lit by the Loops panel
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
// Phones: cheaper spheres (no transmission pass, fewer segments) and a pixel-ratio cap
const IS_MOBILE = document.documentElement.classList.contains('mobile');
const SPHERE_SEGS = IS_MOBILE ? 32 : 48;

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
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z');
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

  // Fast path: the committed snapshot (static file) so the scene draws at once;
  // refreshLiveCaps() swaps in live values when the server answers.
  try {
    const pv = await fetch('./data/private_valuations.json').then(r => r.json());
    privateVals = pv;
  } catch (_) {}
  try {
    const r = await fetch('./data/market_caps_snapshot.json');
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

// Live caps from the server (cached there; may take a few seconds when the
// host has just woken up). Resizes spheres and relabels in place.
async function refreshLiveCaps() {
  try {
    const r = await fetch('/api/market_caps', { signal: AbortSignal.timeout(60000) });
    if (!r.ok) return;
    const caps = await r.json();
    if (!caps || !caps._refreshed_at) return;
    marketCaps = caps;
    lastCapsRefresh = caps._refreshed_at;
    nodeObjects.forEach(o => {
      const r1 = marketCapRadius(o.nodeData.id);
      const r0 = o.mesh.geometry.parameters.radius;
      if (Math.abs(r1 - r0) > 1e-3) {
        o.mesh.geometry.dispose();
        o.mesh.geometry = new THREE.SphereGeometry(r1, SPHERE_SEGS, SPHERE_SEGS);
        if (o.iconSprite) o.iconSprite.scale.multiplyScalar(r1 / r0);
        o.logoH *= r1 / r0;
      }
      const txt = capLabel(o.nodeData.id);
      if (o.capLine && txt) o.capLine.textContent = txt;
    });
    edgeObjects.forEach(rebuildEdge);
    updateStatusBar();
  } catch (_) { /* static hosting or server asleep: keep the snapshot */ }
}

// Returns the display label string for market cap or valuation
function capLabel(nodeId) {
  const cap = marketCaps[nodeId] ??
              marketCaps[nodeId.replace(/ /g, '_')] ??
              marketCaps[nodeId.split(' ')[0]] ??
              0;
  if (!cap || cap <= 0) return '';

  const acq = ACQUIRED[nodeId];
  if (acq) return `VAL ${fmtUSD(cap)}  ·  ACQUIRED BY ${acq.by.toUpperCase()}${acq.ticker ? ` (${acq.ticker})` : ''}`;
  const isPrivate = PRIVATE_COMPANIES.has(nodeId);
  const prefix = isPrivate ? 'VAL' : 'MCAP';
  const tag    = isPrivate ? 'PRIVATE' : 'PUBLIC';

  return `${prefix} ${fmtUSD(cap)}  ·  ${tag}`;
}

// ─── Force-Directed 3D Layout ─────────────────────────────────────────────────
// Seeded PRNG so the layout is identical on every visit
function mulberry32(a) {
  return () => {
    a |= 0; a = a + 0x6D2B79F5 | 0;
    let t = Math.imul(a ^ a >>> 15, 1 | a);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
    return ((t ^ t >>> 14) >>> 0) / 4294967296;
  };
}

function computeLayout(nodes, edges, anchors = null) {
  const map = {};
  const rand = mulberry32(20240701);
  nodes.forEach(n => {
    n.px = (rand() - 0.5) * 3.5;
    n.py = (rand() - 0.5) * 3.5;
    n.pz = (rand() - 0.5) * 3.5;
    n.vx = n.vy = n.vz = 0;
    map[n.id] = n;
  });

  // one spring per connected pair, however many deals or directions it has
  const seen = new Set(), pairs = [], deg = {};
  edges.forEach(e => {
    const k = [e.source, e.target].sort().join('|');
    if (seen.has(k) || !map[e.source] || !map[e.target]) return;
    seen.add(k);
    pairs.push([map[e.source], map[e.target]]);
    deg[e.source] = (deg[e.source] || 0) + 1;
    deg[e.target] = (deg[e.target] || 0) + 1;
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
        const f     = 130 / dist2;
        na.fx -= f*dx/dist; na.fy -= f*dy/dist; na.fz -= f*dz/dist;
        nb.fx += f*dx/dist; nb.fy += f*dy/dist; nb.fz += f*dz/dist;
      }
    }

    pairs.forEach(([src, tgt]) => {
      const dx = tgt.px - src.px, dy = tgt.py - src.py, dz = tgt.pz - src.pz;
      const dist = Math.sqrt(dx*dx + dy*dy + dz*dz) + 0.001;
      // springs weaken with degree so hubs with 30+ partners don't collapse
      // into one knot at the centre
      // grouped: links across roles barely pull, so clusters stay apart
      const cross = anchors && roleOf(src) !== roleOf(tgt) ? 0.12 : 1;
      const f = cross * (dist - SPRING_LEN) * 0.07 / Math.sqrt(Math.min(deg[src.id], deg[tgt.id]));
      src.fx += f*dx/dist; src.fy += f*dy/dist; src.fz += f*dz/dist;
      tgt.fx -= f*dx/dist; tgt.fy -= f*dy/dist; tgt.fz -= f*dz/dist;
    });

    nodes.forEach(n => {
      // free layout: weak pull to the origin; grouped: strong pull to the role's anchor
      const a = anchors ? anchors[roleOf(n)] : { x: 0, y: 0, z: 0 };
      const k = anchors ? 0.16 : 0.022;
      n.fx -= (n.px - a.x) * k;
      n.fy -= (n.py - a.y) * k;
      n.fz -= (n.pz - a.z) * k;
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
function createTubeMaterial(style) {
  return new THREE.ShaderMaterial({
    uniforms: {
      uSweep:     { value: -1.0 },                          // -1=off, 0→1=sweeping, 2=fully lit
      uBaseCol:   { value: new THREE.Color(style.base) },
      uHighCol:   { value: new THREE.Color(style.high) },
      uAlpha:     { value: style.alpha },
      uDim:       { value: 1.0 },                           // <1 when another company is focused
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
      uniform float uAlpha;
      uniform float uDim;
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

        vec3 col   = mix(uBaseCol, uHighCol, lit) + uHighCol * edge;
        float alpha = mix(uAlpha, 0.97, lit) + edge * 0.25;
        gl_FragColor = vec4(col, clamp(alpha * uDim, 0.0, 1.0));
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
  const satHex = ROLE_BY_KEY[roleOf(nodeData)]?.color ?? DEFAULT_COLOR;
  const satColor  = new THREE.Color(satHex);
  const pastColor = satColor.clone();

  const geo = new THREE.SphereGeometry(r, SPHERE_SEGS, SPHERE_SEGS);
  const mat = new THREE.MeshPhysicalMaterial({
    color:       pastColor,
    emissive:    satColor.clone(),
    emissiveIntensity: 0.32,
    metalness:   0.0,
    roughness:   0.28,
    transmission: IS_MOBILE ? 0 : 0.12,
    thickness:   r * 1.2,
    ior:         1.35,
    iridescence: 0.08,
    iridescenceIOR: 1.25,
    iridescenceThicknessRange: [60, 180],
    envMapIntensity: 0.55,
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
  nameLine.textContent = (nodeData.name || nodeData.id).toUpperCase();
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

  // (no per-node PointLight: 46 lights made every lit fragment loop over all of
  // them; hover glow is the emissive ramp in animate())
  nodeObjects.push({ mesh, nodeData, iconSprite: null, label, logoH, satColor, pastColor, selected: false, baseY: nodeData.py, capLine: wrap.querySelector('.node-cap') });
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

  // One link per (direction, category): financing and relationship links
  // between the same pair bend apart. perp = dir × up already flips with the
  // direction, so A→B and B→A land on opposite sides with the same sign here
  // (an extra direction-based sign used to cancel it and stack them).
  const sameDir    = allEdges.filter(e => e.source === edgeData.source && e.target === edgeData.target);
  const sameDirIdx = sameDir.indexOf(edgeData);
  const bendFactor = 0.22 + 0.16 * sameDirIdx;

  const mid     = new THREE.Vector3().addVectors(start, end).multiplyScalar(0.5);
  const control = mid.clone().add(perp.clone().multiplyScalar(bendFactor * len));
  const curve   = new THREE.QuadraticBezierCurve3(start, control, end);

  const style = CATEGORY_STYLE[edgeData.category] ?? CATEGORY_STYLE.relationship;
  // Financing thickens with disclosed dollars: ×1 at $0, ×2.2 at $100B+
  const tubeR = edgeData.category === 'financing'
    ? finTubeR(edgeData.totalUsd)
    : style.radius;

  // ── Visual tube with sweep shader ─────────────────────────────────────────
  const tubeGeo = new THREE.TubeGeometry(curve, CURVE_SEGS, tubeR, 8, false);
  const tubeMat = createTubeMaterial(style);
  const tube    = new THREE.Mesh(tubeGeo, tubeMat);
  scene.add(tube);

  // ── Wide invisible hit mesh ────────────────────────────────────────────────
  const hitGeo  = new THREE.TubeGeometry(curve, 32, HIT_R, 6, false);
  // never drawn (material.visible=false); the raycaster still hits it
  const hitMat  = new THREE.MeshBasicMaterial({ visible: false });
  const hitMesh = new THREE.Mesh(hitGeo, hitMat);
  scene.add(hitMesh);

  // ── Arrowhead ──────────────────────────────────────────────────────────────
  const arrowH  = ARROW_H * style.arrow;
  const arrowGeo = new THREE.ConeGeometry(ARROW_R * style.arrow, arrowH, 16);
  const arrowMat = new THREE.MeshStandardMaterial({
    color:     new THREE.Color(style.base),
    emissive:  new THREE.Color(style.base).multiplyScalar(0.25),
    metalness: 0.4,
    roughness: 0.35,
    transparent: true,
    opacity:   0.85,
  });
  const arrowMesh = new THREE.Mesh(arrowGeo, arrowMat);

  // Arrow tip = exactly where the tube ends; direction = curve tangent there
  const pA       = curve.getPoint(0.85);
  const tipPos   = curve.getPoint(1.00);
  const arrowDir = tipPos.clone().sub(pA).normalize();
  arrowMesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), arrowDir);
  arrowMesh.position.copy(tipPos).sub(arrowDir.clone().multiplyScalar(arrowH / 2));
  scene.add(arrowMesh);

  // ── Amount label: total disclosed $ on financing links ────────────────────
  let amountAnchor = null;
  if (edgeData.category === 'financing' && edgeData.totalUsd > 0) {
    amountAnchor = new THREE.Object3D();
    amountAnchor.position.copy(curve.getPoint(0.5));
    scene.add(amountAnchor);
    const div = document.createElement('div');
    div.className = 'edge-amount';
    div.textContent = fmtUSD(edgeData.totalUsd);
    amountAnchor.add(new CSS2DObject(div));
  }

  edgeObjects.push({
    tube, hitMesh, arrowMesh, tubeMat, arrowMat, edgeData, style, tubeR, arrowH,
    sweepProg: -1.0,   // -1 = idle
    bendFactor, curve, amountAnchor, visible: true,
    // only the biggest links carry a $ label at rest; the rest show on focus
    major: edgeData.category === 'financing' && edgeData.totalUsd >= LABEL_MIN_USD,
  });
}

function resetArrow(obj) {
  obj.arrowMat.color.set(obj.style.base);
  obj.arrowMat.emissive.set(obj.style.base).multiplyScalar(0.25);
  obj.arrowMat.opacity = 0.85 * (obj.dim ?? 1);   // keep the isolate/loop fade
}

function litArrow(obj, k = 1) {
  obj.arrowMat.color.set(obj.style.high);
  obj.arrowMat.emissive.set(obj.style.high).multiplyScalar(0.45 * k);
  obj.arrowMat.opacity = 0.85 + 0.15 * k;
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

  const isActive = (obj === hoveredEdge || obj === selectedEdge || highlightedLinks.has(obj));
  const tubeR    = isActive ? Math.max(obj.tubeR * 1.8, TUBE_R * 1.4) : obj.tubeR;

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
  obj.arrowMesh.position.copy(tipPos).sub(arrowDir.clone().multiplyScalar(obj.arrowH / 2));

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
    wrap.style.display = scaleVisible ? '' : 'none';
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
    ball.dataset.r = r;   // world radius: resized every frame to match the scene's zoom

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

// Mobile scale balls: same on-screen size a scene sphere of that radius would have
// at the orbit target, so they shrink and grow with pinch-zoom
function sizeMobileScaleBalls() {
  if (!scaleVisible || !document.documentElement.classList.contains('mobile')) return;
  const d = camera.position.distanceTo(controls.target);
  const pxPerUnit = renderer.domElement.clientHeight / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) * d);
  document.querySelectorAll('#m-scale-row .m-scale-ball').forEach(b => {
    const diam = Math.max(3, Math.min(160, 2 * (+b.dataset.r) * pxPerUnit));
    b.style.width = b.style.height = `${diam.toFixed(1)}px`;
  });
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
  // faded links (outside an isolated selection or loop) don't react to hover/click
  const hits = raycaster.intersectObjects(edgeObjects.filter(e => e.visible && (e.dim ?? 1) === 1).map(e => e.hitMesh));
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

// A node is saturated if hovered/selected, or an endpoint of an active link
function refreshNodeColors() {
  const active = new Set();
  [hoveredEdge, selectedEdge, ...highlightedLinks].forEach(l => {
    if (l) { active.add(l.edgeData.source); active.add(l.edgeData.target); }
  });
  const nodeId = hoveredNode?.nodeData.id;
  nodeObjects.forEach(o => {
    const id  = o.nodeData.id;
    const sat = o.selected || id === nodeId || active.has(id);
    o.mesh.material.color.copy(sat ? o.satColor : o.pastColor);
  });
}

// Dim every link not touching a selected company (or not in the highlight set)
function refreshDimming() {
  const selected = new Set(nodeObjects.filter(o => o.selected).map(o => o.nodeData.id));
  // Isolate: selected companies + their direct counterparties stay; the rest fade
  const keep = new Set(selected);
  if (highlightedLinks.size) highlightedLinks.forEach(l => { keep.add(l.edgeData.source); keep.add(l.edgeData.target); });
  else edgeObjects.forEach(obj => {
    if (obj.visible === false) return;
    if (selected.has(obj.edgeData.source) || selected.has(obj.edgeData.target)) {
      keep.add(obj.edgeData.source); keep.add(obj.edgeData.target);
    }
  });
  const isolating = selected.size > 0 || highlightedLinks.size > 0;
  nodeObjects.forEach(o => {
    const op = !isolating || keep.has(o.nodeData.id) ? 1 : 0.12;
    const m = o.mesh.material;
    if (m.transparent !== (op < 1)) { m.transparent = op < 1; m.needsUpdate = true; }
    m.opacity = op;
    m.depthWrite = op === 1;
    if (o.iconSprite) o.iconSprite.material.opacity = op;
    o.label.element.classList.toggle('faded', op < 1);   // class: the occlusion pass owns style.opacity
  });
  updateSelectionBar(selected);
  edgeObjects.forEach(obj => {
    let dim = 1.0;
    if (highlightedLinks.size) dim = highlightedLinks.has(obj) ? 1.0 : 0.06;
    else if (selected.size) {
      const touches = selected.has(obj.edgeData.source) || selected.has(obj.edgeData.target);
      dim = touches ? 1.0 : 0.06;
    }
    obj.dim = dim;
    obj.tubeMat.uniforms.uDim.value = dim;
    obj.arrowMat.opacity = 0.85 * dim;
    if (obj.amountAnchor) {
      const focus = highlightedLinks.size || selected.size;
      obj.amountAnchor.children[0].element.style.visibility = (focus ? dim === 1 : obj.major) ? 'visible' : 'hidden';  // display is CSS2DRenderer's
    }
  });
}

function onMouseMove(e) {
  if (e.target.closest?.('#popup, #tour, #sub-modal, #m-header, .panel, #legend, #topbar, #left-column, #right-column')) return;
  const hitEdge = pickEdge(e.clientX, e.clientY);
  const hitNode = pickNode(e.clientX, e.clientY);
  const edgeChanged = hitEdge !== hoveredEdge;
  const nodeChanged = hitNode !== hoveredNode;

  if (edgeChanged) {
    const prevHovered = hoveredEdge;
    if (hoveredEdge && hoveredEdge !== selectedEdge && !highlightedLinks.has(hoveredEdge)) {
      hoveredEdge.sweepProg = -1.0;
      hoveredEdge.tubeMat.uniforms.uSweep.value = -1.0;
      resetArrow(hoveredEdge);
    }
    hoveredEdge = hitEdge;
    if (hoveredEdge && hoveredEdge !== selectedEdge && hoveredEdge.sweepProg < 0)
      hoveredEdge.sweepProg = 0.0;
    if (prevHovered && prevHovered !== selectedEdge) rebuildEdge(prevHovered);
    if (hoveredEdge) rebuildEdge(hoveredEdge);
  }
  if (nodeChanged) hoveredNode = hitNode;
  if (edgeChanged || nodeChanged) {
    refreshNodeColors();
    document.body.style.cursor = (hoveredEdge || hoveredNode) ? 'pointer' : 'default';
  }
}

function clearHighlight() {
  const prev = [...highlightedLinks];
  highlightedLinks.clear();
  prev.forEach(obj => {
    obj.sweepProg = -1.0;
    obj.tubeMat.uniforms.uSweep.value = -1.0;
    resetArrow(obj);
    rebuildEdge(obj);
  });
  document.querySelectorAll('#loops-list li, #rank-list li').forEach(li => li.classList.remove('active'));
}

// Selection bar: who is isolated, plus clear / reset-positions actions
const draggedNodes = new Set();
function updateSelectionBar(selected) {
  const bar = document.getElementById('selection-bar');
  if (!bar) return;
  const names = nodeObjects.filter(o => selected.has(o.nodeData.id)).map(o => o.nodeData.name || o.nodeData.id);
  const txt = names.length > 3 ? `${names.slice(0, 3).join(', ')} +${names.length - 3}` : names.join(', ');
  document.getElementById('sel-names').textContent = names.length ? `Isolating ${txt}` : '';
  document.getElementById('sel-clear').classList.toggle('hidden', !names.length);
  document.getElementById('sel-reset').classList.toggle('hidden', !draggedNodes.size);
  bar.classList.toggle('hidden', !names.length && !draggedNodes.size);
}

function clearSelection() {
  nodeObjects.forEach(o => { o.selected = false; });
  document.querySelectorAll('.role-chip').forEach(c => c.setAttribute('aria-pressed', 'false'));
  clearHighlight();
  refreshNodeColors();
  refreshDimming();
}

// Drag a sphere (mouse only; touch keeps orbit). Moves on the camera-facing plane.
let drag = null, suppressClick = false;
function initDrag() {
  const dom = renderer.domElement;
  dom.addEventListener('pointerdown', e => {          // capture: runs before OrbitControls
    if (e.pointerType !== 'mouse' || e.button !== 0) return;
    const o = pickNode(e.clientX, e.clientY);
    if (!o) return;
    const normal = camera.getWorldDirection(new THREE.Vector3()).negate();
    drag = { o, sx: e.clientX, sy: e.clientY, moved: false,
             plane: new THREE.Plane().setFromNormalAndCoplanarPoint(normal, o.mesh.position) };
    controls.enabled = false;
  }, { capture: true });
  window.addEventListener('pointermove', e => {
    if (!drag) return;
    if (!drag.moved && Math.hypot(e.clientX - drag.sx, e.clientY - drag.sy) < 4) return;
    drag.moved = true;
    document.body.style.cursor = 'grabbing';
    mouse.x =  (e.clientX / window.innerWidth)  * 2 - 1;
    mouse.y = -(e.clientY / window.innerHeight) * 2 + 1;
    raycaster.setFromCamera(mouse, camera);
    const p = new THREE.Vector3();
    if (!raycaster.ray.intersectPlane(drag.plane, p)) return;
    const o = drag.o;
    o.target = null;
    o.mesh.position.copy(p);
    o.baseY = p.y;
    edgeObjects.forEach(obj => {
      if (obj.edgeData.source === o.nodeData.id || obj.edgeData.target === o.nodeData.id) rebuildEdge(obj);
    });
  });
  window.addEventListener('pointerup', () => {
    if (!drag) return;
    if (drag.moved) {
      suppressClick = true;
      draggedNodes.add(drag.o.nodeData.id);
      refreshDimming();
    }
    document.body.style.cursor = '';
    controls.enabled = true;
    drag = null;
  });
}

function onMouseClick(e) {
  if (suppressClick) { suppressClick = false; return; }
  if (e.target.closest('#popup, #tour, #sub-modal, #m-header, .panel, #left-column, #right-column, #legend, #topbar, #costco-toggle, #flag-btn, #selection-bar')) return;

  const hitNode = pickNode(e.clientX, e.clientY);
  if (hitNode) {
    hitNode.selected = !hitNode.selected;
    document.querySelectorAll('.role-chip').forEach(c => c.setAttribute('aria-pressed', 'false'));
    clearHighlight();
    refreshNodeColors();
    refreshDimming();
    return;
  }

  const hitEdge = pickEdge(e.clientX, e.clientY);
  if (hitEdge) {
    edgeObjects.forEach(obj => {
      if (obj !== hitEdge && !highlightedLinks.has(obj)) {
        obj.sweepProg = -1.0;
        obj.tubeMat.uniforms.uSweep.value = -1.0;
        resetArrow(obj);
        rebuildEdge(obj);
      }
    });
    selectedEdge = hitEdge;
    rebuildEdge(hitEdge);
    refreshNodeColors();
    showPopup(hitEdge.edgeData, e.clientX, e.clientY);
  } else {
    hidePopup();
    if (highlightedLinks.size) { clearHighlight(); refreshNodeColors(); refreshDimming(); }
  }
}

// ─── Popup: every deal on the clicked link ────────────────────────────────────
function fmtAmount(d) {
  const parts = [];
  if (d.amount_usd) parts.push((QUALIFIER_PREFIX[d.amount_qualifier] ?? '') + fmtUSD(d.amount_usd)
                               + (d.amount_qualifier === 'per_year' ? ' / yr' : ''));
  if (d.capacity_gw) parts.push(`${+d.capacity_gw.toFixed(2)} GW`);
  return parts.join(' · ');
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

function flagUrl(subjectBits, body) {
  const title = encodeURIComponent(`Data issue: ${subjectBits}`);
  return `${REPO_URL}/issues/new?labels=data-issue&title=${title}&body=${encodeURIComponent(body)}`;
}

function showPopup(link, x, y) {
  document.dispatchEvent(new CustomEvent('cf-popup', { detail: link }));
  const name = id => graphData.nodeById[id]?.name ?? capitalize(id);
  document.getElementById('popup-title').textContent = `${name(link.source)} → ${name(link.target)}`;
  const n = link.deals.length;
  const sub = link.category === 'financing'
    ? `${n} financing deal${n > 1 ? 's' : ''}` + (link.totalUsd ? ` · ${fmtUSD(link.totalUsd)} disclosed` : '')
    : `${n} relationship${n > 1 ? 's' : ''}, no money disclosed`;
  document.getElementById('popup-sub').textContent = sub;

  const body = document.getElementById('popup-body');
  body.innerHTML = '';
  link.deals.forEach(d => {
    const item = el('article', 'deal');
    const head = el('div', 'deal-head');
    head.appendChild(el('span', `deal-type cat-${d.category}`, TYPE_LABEL[d.type] ?? d.type));
    head.appendChild(el('span', 'deal-date',
      d.date ? (d.date_basis === 'first_source' ? `reported ${d.date}` : d.date) : 'date unknown'));
    item.appendChild(head);
    item.appendChild(el('div', 'deal-name', d.name));
    const amt = fmtAmount(d);
    if (amt) item.appendChild(el('div', 'deal-amount', amt));
    if (d.text) item.appendChild(el('blockquote', 'deal-quote', d.text));
    const meta = el('div', 'deal-meta');
    if (d.source_url) {
      const a = el('a', 'popup-link');
      a.href = d.source_url; a.target = '_blank'; a.rel = 'noopener noreferrer';
      try { a.textContent = new URL(d.source_url).hostname.replace(/^www\./, '') + ' ↗'; }
      catch (_) { a.textContent = 'source ↗'; }
      meta.appendChild(a);
    }
    if (d.n_sources > 1) meta.appendChild(el('span', null, `+${d.n_sources - 1} more source${d.n_sources > 2 ? 's' : ''}`));
    if (d.last_verified) meta.appendChild(el('span', null, `verified ${d.last_verified}`));
    if (d.review && d.review !== 'auto') meta.appendChild(el('span', 'deal-reviewed', d.review));
    const flag = el('a', 'deal-flag', 'flag');
    flag.href = flagUrl(`${link.source} → ${link.target}: ${d.name}`,
      `Deal id: ${d.deal_id}\nDeal: ${d.name}\nDate: ${d.date}\nAmount: ${amt || 'n/a'}\nSource: ${d.source_url}\n\nWhat is wrong:\n`);
    flag.target = '_blank'; flag.rel = 'noopener noreferrer';
    meta.appendChild(flag);
    item.appendChild(meta);
    body.appendChild(item);
  });

  const popup = document.getElementById('popup');
  popup.classList.remove('hidden');
  const W = popup.offsetWidth || 360, H = popup.offsetHeight || 320;
  let px = x + 18, py = y - 12;
  if (px + W > window.innerWidth - 8)  px = Math.max(8, x - W - 18);
  if (py + H > window.innerHeight - 8) py = Math.max(64, window.innerHeight - H - 8);
  if (py < 64) py = 64;
  popup.style.left = `${px}px`;
  popup.style.top  = `${py}px`;
}

function hidePopup() {
  document.getElementById('popup').classList.add('hidden');
  const prev = selectedEdge;
  selectedEdge = null;
  refreshNodeColors();
  if (prev && !highlightedLinks.has(prev)) {
    prev.sweepProg = -1.0;
    prev.tubeMat.uniforms.uSweep.value = -1.0;
    resetArrow(prev);
    rebuildEdge(prev);
  }
}

// ─── Status bar ───────────────────────────────────────────────────────────────
function updateStatusBar() {
  const el = document.getElementById('caps-refresh');
  if (!el) return;
  if (!lastCapsRefresh) { el.textContent = 'Market caps —'; return; }
  // outside US trading hours the figures are the previous close: say so
  const basis = marketCaps._basis === 'live' ? 'live' : 'last close';
  el.textContent = `Market caps · ${basis} · ${fmtTime(lastCapsRefresh)}`;
}

async function fetchAndShowScrapeStatus() {
  const el = document.getElementById('scrape-time');
  let refreshed = graphData?.generated;
  try {
    const r = await fetch('./data/pipeline_status.json', { cache: 'no-cache' });
    if (r.ok) {
      const s = await r.json();
      refreshed = (s.last_data_refresh || '').slice(0, 10) || refreshed;
      const docs = s.corpus_documents;
      const ms = document.getElementById('method-stats');
      if (ms && docs) ms.textContent = `Last refresh ${refreshed}; ${docs.toLocaleString()} source documents.`;
    }
  } catch (_) { /* optional file */ }
  if (el) el.textContent = refreshed ? `Deals verified ${refreshed}` : 'Deals —';
}

// ─── Filters: category toggles + date cutoff ──────────────────────────────────
function applyFilters() {
  const showFin = document.getElementById('f-fin')?.checked ?? true;
  const showRel = document.getElementById('f-rel')?.checked ?? true;
  const cutoff  = dateCutoff();
  const allTypes = finTypes.size === FIN_TYPES.length;
  edgeObjects.forEach(obj => {
    const l = obj.edgeData;
    const catOk  = l.category === 'financing' ? showFin : showRel;
    const dateOk = !cutoff || (l.firstDate && l.firstDate <= cutoff);
    let vis = catOk && dateOk;
    if (l.category === 'financing') {
      // only the chosen deal types (and, with a date cutoff, deals up to it) count
      const deals = l.deals.filter(d => finTypes.has(d.type) && (!cutoff || !d.date || d.date <= cutoff));
      const usd = allTypes && !cutoff ? l.totalUsd : aggUsd(deals);
      obj.curUsd = usd;
      obj.curDeals = deals;
      vis = vis && deals.length > 0 && (minUsd === 0 || usd >= minUsd);
      obj.major = usd >= LABEL_MIN_USD;
      const r = finTubeR(usd);
      if (Math.abs(r - obj.tubeR) > 1e-4) { obj.tubeR = r; if (vis) rebuildEdge(obj); }
      if (obj.amountAnchor) obj.amountAnchor.children[0].element.textContent = usd ? fmtUSD(usd) : '';
    }
    obj.visible = vis;
    obj.tube.visible = obj.arrowMesh.visible = obj.hitMesh.visible = vis;
    // CSS2DRenderer owns style.display, so hide labels through the object
    if (obj.amountAnchor) obj.amountAnchor.children[0].visible = vis && (l.category !== 'financing' || obj.curUsd > 0);
  });
  if (selectedEdge && !selectedEdge.visible) hidePopup();
  refreshDimming();
  renderRanking();
  updateFilterSummary();
}

let dateDomain = null;   // [minISO, maxISO]
const FIN_TYPES = ['equity_investment', 'debt_financing', 'vendor_financing', 'equity_grant',
                   'compute_commitment', 'hardware_commitment', 'infrastructure_lease', 'acquisition'];
const finTypes = new Set(FIN_TYPES);   // which financing types are drawn
let minUsd = 0;                        // hide financing links below this disclosed total

const finTubeR = usd => CATEGORY_STYLE.financing.radius * (1 + Math.min(1.2, Math.log10(1 + (usd || 0) / 1e9) * 0.6));
function dateCutoff() {
  const s = document.getElementById('f-date');
  if (!s || !dateDomain || +s.value >= 100) return null;
  const [a, b] = dateDomain.map(d => new Date(d).getTime());
  return new Date(a + (b - a) * (+s.value / 100)).toISOString().slice(0, 10);
}

function initFilters() {
  const dates = graphData.links.map(l => l.firstDate).filter(Boolean).sort();
  if (dates.length) dateDomain = [dates[0], dates[dates.length - 1]];
  const label = document.getElementById('f-date-label');
  const update = () => {
    const c = dateCutoff();
    if (label) label.textContent = c ? `Up to ${c}` : 'All dates';
    applyFilters();
  };
  document.getElementById('f-fin')?.addEventListener('change', applyFilters);
  const box = document.getElementById('f-types-list');
  if (box) {
    FIN_TYPES.forEach(t => {
      const n = graphData.edges.filter(e => e.category === 'financing' && e.type === t).length;
      if (!n) return;
      const lab = el('label', 'type-opt');
      const cb = document.createElement('input');
      cb.type = 'checkbox'; cb.checked = true; cb.value = t;
      cb.addEventListener('change', () => { cb.checked ? finTypes.add(t) : finTypes.delete(t); applyFilters(); });
      lab.append(cb, document.createTextNode(TYPE_LABEL[t] ?? t), el('span', 'type-n', String(n)));
      box.appendChild(lab);
    });
    const setAll = on => {
      box.querySelectorAll('input').forEach(cb => { cb.checked = on; on ? finTypes.add(cb.value) : finTypes.delete(cb.value); });
      applyFilters();
    };
    document.getElementById('f-types-all')?.addEventListener('click', e => { e.preventDefault(); setAll(true); });
    document.getElementById('f-types-none')?.addEventListener('click', e => { e.preventDefault(); setAll(false); });
  }
  document.getElementById('f-min')?.addEventListener('change', e => { minUsd = +e.target.value; applyFilters(); });
  // close the types popover on an outside click
  document.addEventListener('click', e => {
    const d = document.getElementById('f-types');
    if (d?.open && !d.contains(e.target)) d.open = false;
  });
  document.getElementById('f-rel')?.addEventListener('change', applyFilters);
  document.getElementById('f-date')?.addEventListener('input', update);
  applyFilters();   // fills per-link totals and the ranking
}

function updateFilterSummary() {
  const sum = document.getElementById('f-types-summary');
  if (sum) sum.textContent = finTypes.size === FIN_TYPES.length ? 'All types'
    : finTypes.size === 0 ? 'No types' : `${finTypes.size} of ${FIN_TYPES.length} types`;
}

// ─── Ranking panel: financing links by disclosed size (follows the filters) ───
const RANK_MAX = 30;
function renderRanking() {
  const list = document.getElementById('rank-list');
  if (!list) return;
  const rows = edgeObjects
    .filter(o => o.edgeData.category === 'financing' && o.visible && o.curUsd > 0)
    .sort((a, b) => b.curUsd - a.curUsd);
  const name = id => graphData.nodeById[id]?.name ?? capitalize(id);
  list.replaceChildren();
  const note = document.getElementById('rank-note');
  if (note) note.textContent = rows.length
    ? `${rows.length} links with a disclosed amount under the current filters${rows.length > RANK_MAX ? `; top ${RANK_MAX} shown` : ''}. Click one to trace it.`
    : 'No financing link with a disclosed amount matches the current filters.';
  rows.slice(0, RANK_MAX).forEach((o, i) => {
    const li = el('li', 'loop rank-row');
    if (highlightedLinks.size === 1 && highlightedLinks.has(o)) li.classList.add('active');
    const head = el('div', 'loop-path');
    head.append(el('span', 'rank-i', `${i + 1}`), document.createTextNode(`${name(o.edgeData.source)} → ${name(o.edgeData.target)}`));
    const types = [...new Set(o.curDeals.filter(d => d.amount_usd).map(d => TYPE_LABEL[d.type] ?? d.type))];
    li.append(head, el('div', 'loop-amt', `${fmtUSD(o.curUsd)} · ${types.join(', ')}`));
    li.addEventListener('click', e => {
      e.stopPropagation();
      const wasActive = li.classList.contains('active');
      clearHighlight();
      hidePopup();
      document.querySelectorAll('#rank-list li').forEach(x => x.classList.remove('active'));
      if (!wasActive) {
        highlightedLinks.add(o); o.sweepProg = 0.0; rebuildEdge(o);
        li.classList.add('active');
      }
      refreshNodeColors();
      refreshDimming();
    });
    list.appendChild(li);
  });
}


// ─── Welcome tour: one real loop, then the whole network ──────────────────────
// Shown on first visit (desktop and phone); "I'm not new" skips it for good.
// Replay from About. Captions use the live link totals, so they track the data.
const TOUR_KEY = 'cf-tour-done-v1';
const TOUR_LOOP = [['nvidia', 'openai'], ['openai', 'amazon'], ['amazon', 'nvidia']];

function initTour() {
  document.querySelectorAll('.tour-replay').forEach(a => a.addEventListener('click', e => {
    e.preventDefault(); startTour();
  }));
  let seen = false;
  try { seen = localStorage.getItem(TOUR_KEY) === '1'; } catch (_) {}
  if (!seen && !new URLSearchParams(location.search).has('notour')) startTour();
}

function startTour() {
  const root = document.getElementById('tour');
  if (!root) return;
  const isMob = document.documentElement.classList.contains('mobile');
  if (isMob) window.__cfEnterScene?.();
  document.querySelectorAll('.panel').forEach(p => p.classList.add('hidden'));
  hidePopup();
  const finLink = ([a, b]) => edgeObjects.find(o => o.edgeData.source === a && o.edgeData.target === b && o.edgeData.category === 'financing');
  const hops = TOUR_LOOP.map(finLink);
  if (hops.some(h => !h)) return;                 // data changed: no tour rather than a broken one
  const name = id => graphData.nodeById[id]?.name ?? capitalize(id);
  const amt = o => o.edgeData.totalUsd ? fmtUSD(o.edgeData.totalUsd) : 'an undisclosed amount';
  const tap = isMob ? 'Tap' : 'Click';
  const pulse = document.getElementById('tour-pulse');
  const steps = [
    { title: 'Where does the AI money go, and does it come back?',
      body: `<p>AI companies are signing deals worth hundreds of billions. Often the money moves in a <b>circle</b>: a supplier invests in its customer, and the customer spends it back on the supplier.</p>
             <p>Each company can then report growth, yet part of that demand was paid for by the seller. That is the worry behind talk of an <b>AI bubble</b>, and it echoes the vendor financing of the 2000 telecom bust, when equipment makers like Lucent and Nortel lent billions to customers who bought their gear.</p>
             <p>Here is one real loop from the data.</p>`,
      next: 'Show me a loop →' },
    { focus: ['nvidia', 'openai'], light: [0],
      title: `1. ${name('nvidia')} → ${name('openai')}`,
      body: `<p>The chipmaker commits <b>${amt(hops[0])}</b> to OpenAI: equity investment and financing support.</p>` },
    { focus: ['nvidia', 'openai', 'amazon'], light: [0, 1],
      title: `2. ${name('openai')} → ${name('amazon')}`,
      body: `<p>OpenAI commits <b>${amt(hops[1])}</b> to Amazon's cloud to train and run its models.</p>` },
    { focus: ['nvidia', 'openai', 'amazon'], light: [0, 1, 2],
      title: `3. ${name('amazon')} → ${name('nvidia')}`,
      body: `<p>Amazon buys Nvidia chips to build that cloud (${amt(hops[2])}).</p>
             <p><b>The money is back where it started</b>, now booked as Nvidia revenue, Amazon backlog and OpenAI capacity.</p>` },
    { focus: ['nvidia', 'openai'], light: [0], waitPopup: true,
      title: `${tap} the glowing arrow`,
      body: `<p>Every arrow opens its deals: amount, date, the exact quote from the filing or press release, and a link to the source.</p>`,
      next: null },
    { all: true,
      title: 'Now the whole network',
      body: `<p>Spheres are companies, sized by market value or last funding round and coloured by role. <span class="lg-fin">Orange</span> arrows carry money; thin <span class="lg-rel">blue</span> ones are relationships with no disclosed amount.</p>
             <ul>${isMob ? '' : '<li><b>Loops</b> and <b>Top deals</b> (top right) list every circle and the largest flows.</li><li>Filter by deal type, size and date at the bottom; <b>Group by role</b> clusters the companies.</li>'}
             <li>${tap} a sphere to isolate a company and its counterparties.</li></ul>`,
      next: 'Explore →' },
  ];
  let i = 0, raf = 0;

  const finish = () => {
    try { localStorage.setItem(TOUR_KEY, '1'); } catch (_) {}
    root.classList.add('hidden'); root.classList.remove('tour-read'); pulse.classList.add('hidden');
    cancelAnimationFrame(raf);
    clearHighlight(); refreshNodeColors(); refreshDimming();
    tweenCamera(cameraFrame(graphData.nodes, 0.85));
    document.removeEventListener('cf-popup', onPopup);
  };
  // the arrow was opened: stay on this step so the deal can be read; the card
  // shrinks to a bar under the popup and Next moves on when the reader is ready
  const onPopup = e => {
    if (!steps[i]?.waitPopup || e.detail !== hops[0].edgeData) return;
    root.classList.add('tour-read');
    pulse.classList.add('hidden');
    cancelAnimationFrame(raf);
    root.querySelector('.tour-title').textContent = 'Take your time: read the quote, open the source';
    root.querySelector('.tour-body').innerHTML = '';
    const nextBtn = root.querySelector('.tour-next');
    nextBtn.textContent = 'Next →';
    nextBtn.classList.remove('hidden');
  };
  document.addEventListener('cf-popup', onPopup);

  const trackPulse = () => {
    const c = hops[0].curve?.getPoint(0.5);
    if (c) {
      const v = c.clone().project(camera);
      pulse.style.left = `${(v.x + 1) / 2 * innerWidth}px`;
      pulse.style.top  = `${(1 - v.y) / 2 * innerHeight}px`;
    }
    raf = requestAnimationFrame(trackPulse);
  };

  function go(n) {
    if (n >= steps.length) return finish();
    i = n;
    const st = steps[i];
    hidePopup();
    clearHighlight();
    (st.light || []).forEach(k => { const o = hops[k]; highlightedLinks.add(o); o.sweepProg = 0.0; rebuildEdge(o); });
    refreshNodeColors(); refreshDimming();
    if (st.focus) {
      const pts = st.focus.map(id => { const o = nodeObjects.find(x => x.nodeData.id === id); return { id, px: o.mesh.position.x, py: o.mesh.position.y, pz: o.mesh.position.z }; });
      const f = cameraFrame(pts, 1.0);
      const d = Math.max(28, f.pos.distanceTo(f.target) * (isMob ? 2.4 : 1.9));
      // lift the subject above the tour card: aim the camera below it
      const h = d * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2);
      f.target.y -= h * (isMob ? 0.4 : 0.28);
      f.pos.copy(f.target).add(new THREE.Vector3(0, 0, d));
      tweenCamera(f, 1.2);
    } else if (st.all) tweenCamera(cameraFrame(graphData.nodes, 0.85), 1.4);
    else if (i === 0) tweenCamera(cameraFrame(graphData.nodes, 0.85), 0.01);
    root.querySelector('.tour-title').textContent = st.title;
    root.querySelector('.tour-body').innerHTML = st.body;
    root.querySelector('.tour-step').textContent = i === 0 ? '' : `${i} / ${steps.length - 1}`;
    const nextBtn = root.querySelector('.tour-next');
    nextBtn.classList.toggle('hidden', st.next === null);
    nextBtn.textContent = st.next ?? 'Next →';
    root.querySelector('.tour-back').classList.toggle('hidden', i === 0);
    root.querySelector('.tour-skip').textContent = i === 0 ? "I'm not new, skip" : 'Skip tour';
    root.classList.toggle('tour-intro', i === 0);
    root.classList.toggle('tour-wait', !!st.waitPopup);
    root.classList.remove('tour-read');
    pulse.classList.toggle('hidden', !st.waitPopup);
    cancelAnimationFrame(raf);
    if (st.waitPopup) trackPulse();
  }

  root.querySelector('.tour-next').onclick = e => { e.stopPropagation(); go(i + 1); };
  root.querySelector('.tour-back').onclick = e => { e.stopPropagation(); go(i - 1); };
  root.querySelector('.tour-skip').onclick = e => { e.stopPropagation(); finish(); };
  root.classList.remove('hidden');
  go(0);
}

// ─── Where each hop of a loop lands on the books ─────────────────────────────
// Typical US-GAAP treatment by deal type, for the payer (link source) and the
// recipient (link target). up: can lift a reported figure; down: reduces one;
// flat: recorded, but no lift. Actual entries depend on contract terms.
const STMT = { is: 'Income statement', bs: 'Balance sheet', fn: 'Notes to the accounts', val: 'Valuation' };
const BOOKS = {
  equity_investment: {
    from: { stmt: 'bs', fx: 'up', fig: 'investment gains', text: 'Holds the stake as an investment; a new funding round at a higher price can be booked as a gain in other income.' },
    to:   { stmt: 'val', fx: 'up', fig: 'valuation', text: 'Cash in, equity issued; the round sets a higher post-money valuation.' } },
  debt_financing: {
    from: { stmt: 'bs', fx: 'flat', text: 'Loan or notes receivable; interest income.' },
    to:   { stmt: 'bs', fx: 'flat', text: 'Debt on the balance sheet; cash to spend now.' } },
  vendor_financing: {
    from: { stmt: 'fn', fx: 'flat', text: 'Guarantee or credit support, often only in the commitments note; it lets a customer buy more of its products.' },
    to:   { stmt: 'bs', fx: 'flat', text: 'Leases or purchases it could not fund alone, on easier terms.' } },
  equity_grant: {
    from: { stmt: 'is', fx: 'down', text: 'Warrants or shares given to a customer count as consideration payable to a customer: they reduce revenue, and dilute shareholders.' },
    to:   { stmt: 'bs', fx: 'up', fig: 'warrant gains', text: 'Holds the warrants at fair value; gains when the issuer\'s stock rises.' } },
  compute_commitment: {
    from: { stmt: 'fn', fx: 'flat', text: 'Purchase obligation in the commitments note; expensed only as capacity is used.' },
    to:   { stmt: 'fn', fx: 'up', fig: 'backlog', text: 'Backlog (remaining performance obligations) jumps at signing; revenue as capacity is delivered.' } },
  hardware_commitment: {
    from: { stmt: 'bs', fx: 'up', fig: 'near-term profit (depreciation lag)', text: 'Capex: chips become property and equipment, depreciated over 5-6 years, so profit falls far less than cash this year.' },
    to:   { stmt: 'is', fx: 'up', fig: 'revenue', text: 'Revenue (data-center sales) when the chips ship.' } },
  infrastructure_lease: {
    from: { stmt: 'bs', fx: 'flat', text: 'Right-of-use asset and lease liability.' },
    to:   { stmt: 'is', fx: 'up', fig: 'revenue and backlog', text: 'Contracted lease revenue and backlog, which also backs its project debt.' } },
  acquisition: {
    from: { stmt: 'bs', fx: 'flat', text: 'Acquired assets and goodwill.' },
    to:   { stmt: 'bs', fx: 'flat', text: 'Folded into the buyer.' } },
};
const FX_MARK = { up: '▲', down: '▼', flat: '·' };

function loopBooks(loop, name) {
  const box = el('div', 'loop-books');
  box.appendChild(el('div', 'lb-head', 'Where each hop lands on the books'));
  const lifts = new Set();
  loop.hops.forEach(h => {
    const hop = el('div', 'lb-hop');
    const types = (h.types || []).filter(t => BOOKS[t]);
    hop.appendChild(el('div', 'lb-route',
      `${name(h.from)} → ${name(h.to)} · ${types.map(t => TYPE_LABEL[t] ?? t).join(', ')}${h.usd ? ' · ' + fmtUSD(h.usd) : ''}`));
    types.forEach(t => ['from', 'to'].forEach(side => {
      const b = BOOKS[t][side], who = name(h[side]);
      const row = el('div', `lb-row fx-${b.fx}`);
      row.append(el('span', 'lb-fx', FX_MARK[b.fx]), el('span', 'lb-who', who),
                 el('span', 'lb-stmt', STMT[b.stmt]), el('span', 'lb-text', b.text));
      hop.appendChild(row);
      if (b.fx === 'up') lifts.add(`${who} ${b.fig}`);
    }));
    box.appendChild(hop);
  });
  if (lifts.size) box.appendChild(el('div', 'lb-sum',
    `The same money can show up as ${[...lifts].join(', ')}.`));
  box.appendChild(el('div', 'lb-note', 'Typical US-GAAP treatment for each deal type (ASC 321, 606, 360, 842). The actual entries depend on contract terms: check each filing. ▲ can lift a reported figure, ▼ reduces one.'));
  box.addEventListener('click', e => e.stopPropagation());
  return box;
}

// ─── Loops panel ──────────────────────────────────────────────────────────────
async function initLoops() {
  const list = document.getElementById('loops-list');
  if (!list) return;
  let analytics = null;
  try { analytics = await fetch('./data/analytics.json', { cache: 'no-cache' }).then(r => r.ok ? r.json() : null); }
  catch (_) {}
  const loops = analytics?.loops ?? [];
  if (!loops.length) { list.appendChild(el('li', 'loop-empty', 'No closed loops in the current data.')); return; }
  const name = id => graphData.nodeById[id]?.name ?? capitalize(id);
  loops.slice(0, 8).forEach(loop => {
    const li = el('li', 'loop');
    li.appendChild(el('div', 'loop-path', [...loop.nodes, loop.nodes[0]].map(name).join(' → ')));
    li.appendChild(el('div', 'loop-amt', loop.bottleneck_usd
      ? `Max round-trip ${fmtUSD(loop.bottleneck_usd)}`
      : `${fmtUSD(loop.disclosed_usd) ?? '$0'} disclosed; some hops undisclosed`));
    li.appendChild(loopBooks(loop, name));
    li.addEventListener('click', e => {
      e.stopPropagation();
      const wasActive = li.classList.contains('active');
      clearHighlight();
      hidePopup();
      if (!wasActive) {
        loop.hops.forEach(h => {
          const obj = edgeObjects.find(o => o.edgeData.source === h.from && o.edgeData.target === h.to
                                         && o.edgeData.category === 'financing');
          if (obj) { highlightedLinks.add(obj); obj.sweepProg = 0.0; rebuildEdge(obj); }
        });
        li.classList.add('active');
      }
      refreshNodeColors();
      refreshDimming();
    });
    list.appendChild(li);
  });
}

// Frame the whole layout: distance so the bounding sphere fits the narrower FOV
function fitCamera(nodes) {
  const f = cameraFrame(nodes, 0.85);
  controls.target.copy(f.target);
  camera.position.copy(f.pos);
  camera.updateProjectionMatrix();
}

// Camera target/position that fit the given nodes (pct: share of nodes that must fit)
function cameraFrame(nodes, pct) {
  const c = new THREE.Vector3();
  nodes.forEach(n => c.add(new THREE.Vector3(n.px, n.py, n.pz)));
  c.divideScalar(Math.max(1, nodes.length));
  // 85th-percentile extent: one disconnected outlier shouldn't shrink everything
  const ds = nodes.map(n => c.distanceTo(new THREE.Vector3(n.px, n.py, n.pz)) + marketCapRadius(n.id))
                  .sort((a, b) => a - b);
  const r = ds[Math.floor((ds.length - 1) * pct)] || 10;
  const vFov = THREE.MathUtils.degToRad(camera.fov);
  const hFov = 2 * Math.atan(Math.tan(vFov / 2) * camera.aspect);
  const fov  = Math.min(vFov, hFov);
  const dist = Math.max(40, (r * 1.08) / Math.sin(fov / 2));
  return { target: c, pos: new THREE.Vector3(c.x, c.y, c.z + dist) };
}

// Smooth camera move (used when toggling the grouped layout); keeps the view direction
let camTween = null;
function tweenCamera(frame, secs = 1.1) {
  const dir = camera.position.clone().sub(controls.target).normalize();
  const dist = frame.pos.distanceTo(frame.target);
  camTween = {
    t: 0, secs,
    fromPos: camera.position.clone(), fromTgt: controls.target.clone(),
    toTgt: frame.target.clone(), toPos: frame.target.clone().addScaledVector(dir, dist),
  };
}

// ─── Grouped layout ───────────────────────────────────────────────────────────
// Same force model, but each role is pulled to its own anchor on a ring facing
// the camera, ordered so money visibly travels round it:
// investors → AI labs → clouds → neoclouds → chips → power → …
function computeGroupedLayout(graph) {
  const nodes = graph.nodes;
  const ds = nodes.map(n => Math.hypot(n.free.x, n.free.y, n.free.z)).sort((a, b) => a - b);
  const R  = Math.max(10, ds[Math.floor((ds.length - 1) * 0.8)] * 0.95);
  const order = ['ai', 'cloud', 'neocloud', 'chips', 'infra', 'investor'];
  const anchors = {};
  order.forEach((k, i) => {
    const t = Math.PI / 2 - (i / order.length) * Math.PI * 2;
    anchors[k] = { x: R * Math.cos(t), y: R * Math.sin(t), z: 0 };
  });
  const copy = nodes.map(n => ({ id: n.id, sector: n.sector }));
  computeLayout(copy, graph.links, anchors);
  copy.forEach((c, i) => { nodes[i].grouped = { x: c.px, y: c.py, z: c.pz }; });
  graph.anchors = anchors;
}

function buildGroupLabels(graph) {
  ROLES.forEach(role => {
    const members = graph.nodes.filter(n => roleOf(n) === role.key);
    if (!members.length) return;
    const cx = members.reduce((s, n) => s + n.grouped.x, 0) / members.length;
    const cz = members.reduce((s, n) => s + n.grouped.z, 0) / members.length;
    const top = Math.max(...members.map(n => n.grouped.y + marketCapRadius(n.id)));
    const div = el('div', 'group-label', role.label);
    div.style.setProperty('--role', '#' + role.color.toString(16).padStart(6, '0'));
    const obj = new CSS2DObject(div);
    obj.position.set(cx, top + 1.6, cz);
    obj.visible = false;
    scene.add(obj);
    groupLabels.push(obj);
  });
}

function setGrouped(on, moveCamera = true) {
  grouped = on;
  draggedNodes.clear();
  nodeObjects.forEach(o => {
    const p = on ? o.nodeData.grouped : o.nodeData.free;
    o.nodeData.px = p.x; o.nodeData.py = p.y; o.nodeData.pz = p.z;
    o.target = { x: p.x, z: p.z };
    o.baseY  = p.y;
  });
  groupLabels.forEach(g => { g.visible = on; });
  // grouped layout is wider; frame every node (plus headroom for the cluster labels)
  const pts = nodeObjects.map(o => ({ id: o.nodeData.id, px: o.nodeData.px, py: o.nodeData.py, pz: o.nodeData.pz }));
  if (on) groupLabels.forEach((g, i) => pts.push({ id: `_label${i}`, px: g.position.x, py: g.position.y + 1.5, pz: g.position.z }));
  const f = cameraFrame(pts, on ? 1.0 : 0.85);
  if (on) f.pos.sub(f.target).multiplyScalar(1.12).add(f.target);   // headroom under the header bar
  if (moveCamera) tweenCamera(f);
  refreshDimming();
  document.querySelectorAll('.group-toggle').forEach(b => {
    b.setAttribute('aria-pressed', String(on));
    b.textContent = on ? 'Ungroup' : 'Group by role';
  });
}

// Legend chips: colour key, and a click highlights every company in that role
function initRoles() {
  const counts = {};
  nodeObjects.forEach(o => { const k = roleOf(o.nodeData); counts[k] = (counts[k] || 0) + 1; });
  document.querySelectorAll('.role-list').forEach(list => {
    ROLES.forEach(role => {
      if (!counts[role.key]) return;
      const b = el('button', 'role-chip');
      b.dataset.role = role.key;
      b.setAttribute('aria-pressed', 'false');
      b.title = `Highlight ${role.label.toLowerCase()} and their deals`;
      const dot = el('span', 'role-dot');
      dot.style.background = '#' + role.color.toString(16).padStart(6, '0');
      b.append(dot, document.createTextNode(role.label));
      b.addEventListener('click', e => {
        e.stopPropagation();
        const members = nodeObjects.filter(o => roleOf(o.nodeData) === role.key);
        const on = !members.every(o => o.selected);
        nodeObjects.forEach(o => { o.selected = on && roleOf(o.nodeData) === role.key; });
        document.querySelectorAll('.role-chip').forEach(c =>
          c.setAttribute('aria-pressed', String(on && c.dataset.role === role.key)));
        clearHighlight();
        refreshNodeColors();
        refreshDimming();
      });
      list.appendChild(b);
    });
  });
  document.querySelectorAll('.group-toggle').forEach(b =>
    b.addEventListener('click', e => { e.stopPropagation(); setGrouped(!grouped); }));
}

const LABEL_MIN_USD = 20e9;   // $ labels shown at rest only for links this large

// A cumulative figure already includes earlier tranches: use the larger of
// (sum of tranches) and (largest cumulative figure), never both.
const COUNTABLE = new Set(['exact', 'approximately', 'up_to']);
function aggUsd(deals) {
  const tranches = deals.reduce((s, d) => s + (d.amount_usd && COUNTABLE.has(d.amount_qualifier) ? d.amount_usd : 0), 0);
  const cumulative = Math.max(0, ...deals.filter(d => d.amount_qualifier === 'cumulative').map(d => d.amount_usd || 0));
  return Math.max(tranches, cumulative);
}

// ─── Graph data: deals → links (one per direction × category) ─────────────────
function buildLinks(graph) {
  const byKey = new Map();
  graph.edges.forEach(d => {
    const key = `${d.source}|${d.target}|${d.category}`;
    if (!byKey.has(key)) byKey.set(key, { source: d.source, target: d.target, category: d.category, deals: [] });
    byKey.get(key).deals.push(d);
  });
  const countable = new Set(['exact', 'approximately', 'up_to']);
  return [...byKey.values()].map(l => {
    l.deals.sort((a, b) => (b.date || '').localeCompare(a.date || ''));
    // A cumulative figure already includes earlier tranches: use the larger of
    // (sum of tranches) and (largest cumulative figure), never both.
    const tranches = l.deals.reduce((s, d) => s + (d.amount_usd && countable.has(d.amount_qualifier) ? d.amount_usd : 0), 0);
    const cumulative = Math.max(0, ...l.deals.filter(d => d.amount_qualifier === 'cumulative').map(d => d.amount_usd || 0));
    l.totalUsd = Math.max(tranches, cumulative);
    const exAcq = l.deals.filter(d => d.type !== 'acquisition');
    l.totalUsdExAcq = Math.max(
      exAcq.reduce((s, d) => s + (d.amount_usd && countable.has(d.amount_qualifier) ? d.amount_usd : 0), 0),
      Math.max(0, ...exAcq.filter(d => d.amount_qualifier === 'cumulative').map(d => d.amount_usd || 0)));
    l.firstDate = l.deals.map(d => d.date).filter(Boolean).sort()[0] ?? null;
    return l;
  });
}


// ─── Render loop ──────────────────────────────────────────────────────────────
function animate() {
  requestAnimationFrame(animate);
  const dt = clock.getDelta();
  if (camTween) {
    camTween.t = Math.min(1, camTween.t + dt / camTween.secs);
    const e = 1 - Math.pow(1 - camTween.t, 3);
    controls.target.lerpVectors(camTween.fromTgt, camTween.toTgt, e);
    camera.position.lerpVectors(camTween.fromPos, camTween.toPos, e);
    if (camTween.t >= 1) camTween = null;
  }
  controls.update();

  const loopNodes = new Set();
  highlightedLinks.forEach(l => { loopNodes.add(l.edgeData.source); loopNodes.add(l.edgeData.target); });

  // Advance sweep animation for hovered edge
  edgeObjects.forEach(obj => {
    // Selected edge (popup open) always stays fully lit
    if (obj === selectedEdge) {
      obj.tubeMat.uniforms.uSweep.value = 2.0;
      litArrow(obj, 1);
      return;
    }
    const sweeping = obj === hoveredEdge || highlightedLinks.has(obj);
    if (sweeping && obj.sweepProg >= 0 && obj.sweepProg < 1.0) {
      obj.sweepProg = Math.min(1.0, obj.sweepProg + dt / SWEEP_DUR);
      obj.tubeMat.uniforms.uSweep.value = obj.sweepProg;
      litArrow(obj, obj.sweepProg);
    }
    if (sweeping && obj.sweepProg >= 1.0) {
      obj.tubeMat.uniforms.uSweep.value = 2.0;
      litArrow(obj, 1);
    }
  });

  // Float + glow for selected/hovered nodes and nodes connected to active/hovered edges
  const selSrc = selectedEdge?.edgeData.source;
  const selTgt = selectedEdge?.edgeData.target;
  const hvSrc  = hoveredEdge?.edgeData.source;
  const hvTgt  = hoveredEdge?.edgeData.target;
  nodeObjects.forEach(o => {
    if (o.target) {
      const a = 1 - Math.pow(0.93, dt * 60);   // frame-rate independent ease
      o.mesh.position.x += (o.target.x - o.mesh.position.x) * a;
      o.mesh.position.z += (o.target.z - o.mesh.position.z) * a;
      if (Math.abs(o.target.x - o.mesh.position.x) < 0.003 && Math.abs(o.target.z - o.mesh.position.z) < 0.003) {
        o.mesh.position.x = o.target.x; o.mesh.position.z = o.target.z; o.target = null;
      }
    }
  });
  nodeObjects.forEach(o => {
    const id = o.nodeData.id;
    const active = o.selected || id === selSrc || id === selTgt
                || o === hoveredNode || id === hvSrc || id === hvTgt || loopNodes.has(id);
    // no lift on hover/select: lifting a sphere rebuilt every attached tube's
    // geometry each frame (35+ for Nvidia) and caused visible hitches
    const targetY = o.baseY;
    o.mesh.position.y += (targetY - o.mesh.position.y) * (1 - Math.pow(0.93, dt * 60));
    const targetEmissive = active ? 0.75 : 0.32;
    o.mesh.material.emissiveIntensity += (targetEmissive - o.mesh.material.emissiveIntensity) * 0.09;
  });

  // Rebuild edges connected to any floating node so they track sphere positions
  const movingIds = new Set(
    nodeObjects.filter(o => o.target || Math.abs(o.mesh.position.y - o.baseY) > 0.003).map(o => o.nodeData.id)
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

  // Occlusion: hide labels behind other spheres. Analytic ray–sphere test on
  // centres and radii (was a triangle raycast against every sphere mesh per
  // label per frame); only re-checked when the camera or a node moved.
  {
    const camKey = camera.position.x + camera.position.y * 7 + camera.position.z * 13;
    const moved = camKey !== occCache.cam || nodeObjects.some(o => o.target);
    if (moved || ++occCache.tick % 15 === 0) {
      occCache.cam = camKey;
      const cam = camera.position, d = new THREE.Vector3(), oc = new THREE.Vector3();
      nodeObjects.forEach(o => {
        if (!o.label) return;
        d.copy(o.mesh.position).sub(cam);
        const dist = d.length(); d.divideScalar(dist);
        let occluded = false;
        for (const q of nodeObjects) {
          if (q === o || q.mesh.material.opacity < 1) continue;
          oc.copy(q.mesh.position).sub(cam);
          const t = oc.dot(d);                      // along the ray
          if (t <= 0 || t >= dist - o.mesh.geometry.parameters.radius) continue;
          const rq = q.mesh.geometry.parameters.radius;
          if (oc.lengthSq() - t * t < rq * rq) { occluded = true; break; }
        }
        if (occluded !== o.occluded) { o.occluded = occluded; o.label.element.style.opacity = occluded ? '0' : ''; }
      });
    }
  }

  // Scale reference spheres: keep pinned above HIDE SCALE button
  updateScalePositions();
  sizeMobileScaleBalls();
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

  window.__cfEnterScene = () => enterScene();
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
    if (mScaleBtn) mScaleBtn.textContent = scaleVisible ? 'Hide scale' : 'Show scale';
    const dBtn = document.getElementById('costco-toggle');
    if (dBtn) dBtn.textContent = scaleVisible ? 'Hide scale' : 'Show scale';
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
    if (statusChevron) statusChevron.textContent = collapsed ? '▸ show' : '▾ hide';
  });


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
    mHint.textContent = 'Scroll down to explore ↓';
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
  renderer.setPixelRatio(Math.min(devicePixelRatio, IS_MOBILE ? 1.5 : 2));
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

  // hover hit-testing at most once per frame (trackpads fire 120+ events/s)
  let pendingMove = null;
  window.addEventListener('mousemove', e => {
    if (!pendingMove) requestAnimationFrame(() => { const ev = pendingMove; pendingMove = null; onMouseMove(ev); });
    pendingMove = e;
  });
  window.addEventListener('click', onMouseClick);

  document.getElementById('popup-close').addEventListener('click', e => {
    e.stopPropagation(); hidePopup();
  });

  // Left-column panels: all collapsed on load; one open at a time
  const PANELS = { 'info-btn': 'info-panel', 'method-btn': 'method-panel',
                   'loops-btn': 'loops-panel', 'rank-btn': 'rank-panel', 'nav-btn': 'nav-popup' };
  const setPanel = (panelId) => {
    Object.entries(PANELS).forEach(([btnId, pid]) => {
      const open = pid === panelId && document.getElementById(pid).classList.contains('hidden');
      document.getElementById(pid).classList.toggle('hidden', !open);
      document.getElementById(btnId).setAttribute('aria-expanded', String(open));
      document.getElementById(btnId).classList.toggle('active', open);
    });
  };
  Object.entries(PANELS).forEach(([btnId, pid]) => {
    document.getElementById(btnId)?.addEventListener('click', e => { e.stopPropagation(); setPanel(pid); });
  });
  document.querySelectorAll('.panel-close').forEach(b => b.addEventListener('click', e => {
    e.stopPropagation();
    const pid = b.dataset.close;
    if (!document.getElementById(pid).classList.contains('hidden')) setPanel(pid);
  }));

  // Methodology text is written once; mobile slide copies it
  const methodSrc = document.getElementById('methodology-src');
  document.querySelectorAll('#m-intro .methodology-body').forEach(n => { n.innerHTML = methodSrc.innerHTML; });

  const genericFlag = flagUrl('general', 'What is wrong (company, deal, source):\n');
  document.querySelectorAll('.flag-link').forEach(a => { a.href = genericFlag; });

  document.getElementById('costco-toggle')?.addEventListener('click', () => {
    scaleVisible = !scaleVisible;
    scaleMeshes.forEach(s => {
      s.mesh.visible = scaleVisible;
      if (s.iconSprite) s.iconSprite.visible = scaleVisible;
      if (s.labelEl) s.labelEl.style.display = scaleVisible ? '' : 'none';
    });
    const btn = document.getElementById('costco-toggle');
    if (btn) btn.textContent = scaleVisible ? 'Hide scale' : 'Show scale';
  });

  // Graph first (node status decides private/public labels), then market caps
  const graph = await fetch('./data/graph.json', { cache: 'no-cache' }).then(r => r.json());
  graph.nodeById = Object.fromEntries(graph.nodes.map(n => [n.id, n]));
  graph.nodes.forEach(n => {
    if (n.status === 'private') PRIVATE_COMPANIES.add(n.id);
    if (n.status === 'acquired') ACQUIRED[n.id] = { by: n.acquired_by || 'another company', ticker: n.acquirer_ticker };
  });
  graph.links = buildLinks(graph);
  graphData = graph;

  await fetchMarketCaps();
  computeLayout(graph.nodes, graph.links);
  graph.nodes.forEach(n => { n.free = { x: n.px, y: n.py, z: n.pz }; });
  computeGroupedLayout(graph);
  fitCamera(graph.nodes);
  await document.fonts.ready;

  const posMap = {};
  graph.nodes.forEach(n => { posMap[n.id] = new THREE.Vector3(n.px, n.py, n.pz); });
  graph.nodes.forEach(n => addNode(n));
  graph.links.forEach(l => addEdge(l, posMap, graph.links));

  refreshDimming();
  buildGroupLabels(graph);
  initRoles();
  initDrag();
  document.getElementById('sel-clear')?.addEventListener('click', e => { e.stopPropagation(); clearSelection(); });
  document.getElementById('sel-reset')?.addEventListener('click', e => { e.stopPropagation(); setGrouped(grouped, false); });
  buildScaleSpheres();
  const dCostcoBtn = document.getElementById('costco-toggle');
  if (dCostcoBtn) dCostcoBtn.textContent = scaleVisible ? 'Hide scale' : 'Show scale';

  const nFin = graph.edges.filter(e => e.category === 'financing').length;
  // acquisitions are change-of-control, not financing flows: keep them out of the
  // headline (same rule as analytics.json's disclosed_financing_usd)
  const finUsd = graph.links.filter(l => l.category === 'financing')
    .reduce((s, l) => s + (l.deals.every(d => d.type === 'acquisition') ? 0 : l.totalUsdExAcq), 0);
  document.getElementById('node-count').textContent = `${graph.nodes.length} companies`;
  document.getElementById('edge-count').textContent = `${graph.edges.length} deals (${nFin} financing)`;
  document.getElementById('fin-total').textContent = finUsd ? `${fmtUSD(finUsd)} disclosed financing` : '';

  initFilters();
  initLoops();
  refreshLiveCaps();
  fetchAndShowScrapeStatus();
  initMobile();
  initTour();       // after initMobile: the phone tour needs its enter-scene hook
  animate();
}

main();

// Weekly-digest signup: posts to Buttondown when the server names a list
(() => {
  const modal = document.getElementById('sub-modal');
  const form = document.getElementById('subscribe');
  const msg = document.getElementById('sub-msg');
  if (!modal || !form) return;
  let list = null;
  fetch('/api/status').then(r => r.ok ? r.json() : {}).then(st => {
    list = st.newsletter || null;
    if (!list) return;
    form.action = `https://buttondown.com/api/emails/embed-subscribe/${encodeURIComponent(list)}`;
    document.getElementById('sub-archive').href = `https://buttondown.com/${encodeURIComponent(list)}/archive`;
    form.querySelector('.sub-past').classList.remove('hidden');
  }).catch(() => {});
  const open = () => { modal.classList.remove('hidden'); msg.textContent = ''; form.querySelector('input').focus(); };
  const close = () => modal.classList.add('hidden');
  document.querySelectorAll('.sub-open').forEach(b => b.addEventListener('click', e => { e.stopPropagation(); open(); }));
  document.getElementById('sub-close').addEventListener('click', close);
  modal.addEventListener('click', e => { if (e.target === modal) close(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !modal.classList.contains('hidden')) close(); });
  form.addEventListener('submit', e => {
    if (!list) { e.preventDefault(); msg.textContent = 'Signups open soon: the mailing list is not connected yet.'; return; }
    msg.textContent = 'Check your inbox to confirm.';   // Buttondown opens its confirmation page in a new tab
  });
})();
