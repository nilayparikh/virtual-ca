/* Virtual CA — read-only knowledge-graph explorer (zero-build ES module, no dependencies).
   Renders the local NetworkX graph on a canvas with a small deterministic force
   layout. All graph/chunk text is inserted through DOM text nodes only; no raw
   HTML, no inline styles and no external network requests. */

const STORAGE_KEYS = {
  theme: 'virtual-ca.theme.v1',
  textSize: 'virtual-ca.textSize.v1',
};

const TEXT_SIZE_LEVELS = ['xs', 'sm', 'md', 'lg', 'xl'];
const DEFAULT_TEXT_SIZE = 'md';
const SEARCH_LIMIT = 25;
const NEIGHBORHOOD_LIMIT = 150;
const MAX_DETAIL_EDGES = 60;

const NODE_COLORS = {
  Statute: '#8c2f2a',
  Chapter: '#9b742c',
  Section: '#1e6c60',
  SubSection: '#2f6fa3',
  Rule: '#7b4fa0',
  Form: '#b35c1e',
  CircularOrNotification: '#6b6375',
  Schedule: '#4c7a34',
  Concept: '#b03a6a',
  MemoryNote: '#8a6d3b',
  InfoPack: '#3b6f8f',
  InfoUnit: '#5c8a99',
};
const DEFAULT_NODE_COLOR = '#7c705f';

const EDGE_COLORS = {
  ENACTS: '#8c2f2a',
  CONTAINS: '#9b742c',
  MAPS_FROM: '#1e6c60',
  IMPLEMENTED_BY: '#2f6fa3',
  PRESCRIBES: '#b35c1e',
  CROSS_REFERENCES: '#7b4fa0',
  AMENDED_BY: '#a1483f',
  APPLIES_TO: '#4c7a34',
  SUMMARIZES: '#b03a6a',
  TAGGED_WITH: '#5c8a99',
  RELATES_TO: '#8a6d3b',
  SUPPLEMENTS: '#3b6f8f',
};
const DEFAULT_EDGE_COLOR = '#7c705f';

const NODE_LABEL_ORDER = [
  'Statute',
  'Chapter',
  'Section',
  'SubSection',
  'Rule',
  'Form',
  'CircularOrNotification',
  'Schedule',
  'Concept',
  'MemoryNote',
  'InfoPack',
  'InfoUnit',
];

const EDGE_TYPE_ORDER = [
  'ENACTS',
  'CONTAINS',
  'MAPS_FROM',
  'IMPLEMENTED_BY',
  'PRESCRIBES',
  'CROSS_REFERENCES',
  'AMENDED_BY',
  'APPLIES_TO',
  'SUMMARIZES',
  'TAGGED_WITH',
  'RELATES_TO',
  'SUPPLEMENTS',
];

const NODE_RADIUS = {
  Statute: 15,
  Chapter: 12,
  Section: 10,
  SubSection: 7,
  Rule: 9,
  Form: 8,
  CircularOrNotification: 8,
  Schedule: 9,
  Concept: 8,
  MemoryNote: 7,
  InfoPack: 10,
  InfoUnit: 7,
};

const FONT_STACK = "'Avenir Next', 'Century Gothic', 'Trebuchet MS', 'Segoe UI', sans-serif";

const state = {
  overview: null,
  labels: new Map(),
  edges: new Map(),
  positions: new Map(),
  selected: null,
  hovered: null,
  focusUid: null,
  enabledEdgeTypes: new Set(),
  edgeTypesInitialized: false,
  truncated: false,
  theme: 'light',
  palette: {
    ink: '#211c16',
    inkSoft: '#4d4438',
    inkFaint: '#7c705f',
    rule: '#d8ccb6',
    ruleStrong: '#b6a482',
    panel: '#fbf8f0',
    panelStrong: '#fffdf7',
    paper: '#f3ede0',
    oxblood: '#8c2f2a',
    brass: '#9b742c',
    teal: '#1e6c60',
  },
  width: 0,
  height: 0,
  dpr: 1,
  camera: { scale: 1, tx: 0, ty: 0 },
  alpha: 0,
  autoFitAfterSim: false,
  animationHandle: null,
  drag: null,
  searchSeq: 0,
  neighborhoodSeq: 0,
  chunkLoadingUid: null,
  chunkCache: new Map(),
  chunkErrors: new Map(),
  toastTimer: null,
  resizeObserver: null,
};

const dom = {};

// ----------------------------------------------------------------- utilities

function readStoredString(key) {
  try {
    return window.localStorage.getItem(key);
  } catch (_err) {
    return null;
  }
}

function writeStoredString(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch (_err) {
    /* storage may be unavailable */
  }
}

function appendChildren(node, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false || child === true) continue;
    if (Array.isArray(child)) {
      appendChildren(node, child);
    } else if (child instanceof Node) {
      node.appendChild(child);
    } else {
      node.appendChild(document.createTextNode(String(child)));
    }
  }
}

function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = String(value);
      else if (key === 'dataset') Object.assign(node.dataset, value);
      else if (key === 'hidden') node.hidden = Boolean(value);
      else if (key === 'disabled') node.disabled = Boolean(value);
      else if (key === 'value') node.value = String(value);
      else if (key === 'checked') node.checked = Boolean(value);
      else if (typeof value === 'function' && key.startsWith('on')) {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (value === true) {
        node.setAttribute(key, '');
      } else {
        node.setAttribute(key, String(value));
      }
    }
  }
  appendChildren(node, children);
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function formatNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return '0';
  return number.toLocaleString('en-US');
}

function truncateText(text, max) {
  const value = String(text || '');
  if (value.length <= max) return value;
  return `${value.slice(0, Math.max(0, max - 1))}…`;
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function nodeColor(label) {
  return NODE_COLORS[label] || DEFAULT_NODE_COLOR;
}

function edgeColor(edgeType) {
  return EDGE_COLORS[edgeType] || DEFAULT_EDGE_COLOR;
}

function nodeRadius(label) {
  return NODE_RADIUS[label] || 8;
}

function edgeId(edge) {
  return JSON.stringify([edge.source_uid, edge.target_uid, edge.edge_type, edge.key ?? '']);
}

function nodeDisplayName(node) {
  if (node.title) return node.title;
  const parts = String(node.uid).split(':');
  return parts[parts.length - 1] || node.uid;
}

function shortNodeLabel(node, max = 24) {
  return truncateText(nodeDisplayName(node), max);
}

function compareByOrder(order) {
  return (a, b) => {
    const indexA = order.indexOf(a);
    const indexB = order.indexOf(b);
    if (indexA !== -1 && indexB !== -1) return indexA - indexB;
    if (indexA !== -1) return -1;
    if (indexB !== -1) return 1;
    return String(a).localeCompare(String(b));
  };
}

function announce(message) {
  if (dom.srAnnouncer) dom.srAnnouncer.textContent = String(message || '');
}

function toast(message, duration = 3600) {
  if (!dom.toast) return;
  dom.toast.textContent = String(message);
  dom.toast.hidden = false;
  if (state.toastTimer !== null) window.clearTimeout(state.toastTimer);
  state.toastTimer = window.setTimeout(() => {
    if (dom.toast) dom.toast.hidden = true;
    state.toastTimer = null;
  }, duration);
}

async function fetchJSON(url) {
  let response;
  try {
    response = await window.fetch(url, {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    });
  } catch (_err) {
    throw new Error('The local server is not reachable.');
  }
  if (!response.ok) {
    let detail = '';
    try {
      const payload = await response.json();
      if (payload && typeof payload.detail === 'string') {
        detail = payload.detail;
      } else if (payload && Array.isArray(payload.detail)) {
        detail = payload.detail
          .map((item) => (item && item.msg ? String(item.msg) : 'invalid value'))
          .join('; ');
      }
    } catch (_err) {
      detail = '';
    }
    throw new Error(detail || `Request failed (${response.status}).`);
  }
  return response.json();
}

function errorMessage(err) {
  if (err && typeof err.message === 'string' && err.message) return err.message;
  return 'Something went wrong.';
}

function paletteRead(styles, name, fallback) {
  const value = styles.getPropertyValue(name);
  return value && value.trim() ? value.trim() : fallback;
}

function refreshPalette() {
  if (typeof window.getComputedStyle !== 'function') return;
  try {
    const styles = window.getComputedStyle(document.documentElement);
    state.palette = {
      ink: paletteRead(styles, '--ink', '#211c16'),
      inkSoft: paletteRead(styles, '--ink-soft', '#4d4438'),
      inkFaint: paletteRead(styles, '--ink-faint', '#7c705f'),
      rule: paletteRead(styles, '--rule', '#d8ccb6'),
      ruleStrong: paletteRead(styles, '--rule-strong', '#b6a482'),
      panel: paletteRead(styles, '--panel', '#fbf8f0'),
      panelStrong: paletteRead(styles, '--panel-strong', '#fffdf7'),
      paper: paletteRead(styles, '--paper', '#f3ede0'),
      oxblood: paletteRead(styles, '--oxblood', '#8c2f2a'),
      brass: paletteRead(styles, '--brass', '#9b742c'),
      teal: paletteRead(styles, '--teal', '#1e6c60'),
    };
  } catch (_err) {
    /* keep fallback palette */
  }
}

// --------------------------------------------------------------------- theme

function applyTheme(theme, persist = true) {
  state.theme = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', state.theme);
  if (dom.themeToggle) {
    const dark = state.theme === 'dark';
    dom.themeToggle.textContent = dark ? '☀' : '☾';
    const label = dark ? 'Switch to light theme' : 'Switch to dark theme';
    dom.themeToggle.setAttribute('aria-label', label);
    dom.themeToggle.setAttribute('title', label);
  }
  if (persist) writeStoredString(STORAGE_KEYS.theme, state.theme);
  refreshPalette();
  draw();
}

function initTheme() {
  const stored = readStoredString(STORAGE_KEYS.theme);
  let initial = stored === 'dark' || stored === 'light' ? stored : null;
  if (!initial) {
    let prefersDark = false;
    try {
      prefersDark =
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-color-scheme: dark)').matches;
    } catch (_err) {
      prefersDark = false;
    }
    initial = prefersDark ? 'dark' : 'light';
  }
  applyTheme(initial, false);
}

function initTextSize() {
  const stored = readStoredString(STORAGE_KEYS.textSize);
  const size = TEXT_SIZE_LEVELS.includes(stored) ? stored : DEFAULT_TEXT_SIZE;
  document.documentElement.setAttribute('data-text-size', size);
}

function toggleTheme() {
  applyTheme(state.theme === 'dark' ? 'light' : 'dark', true);
}

// ------------------------------------------------------------------- layout

function makePos(x, y) {
  return { x, y, vx: 0, vy: 0, pinned: false };
}

function initPositions(nodes, seedUid) {
  state.positions.clear();
  const seed = nodes.find((node) => node.uid === seedUid) || nodes[0];
  if (!seed) return;
  state.positions.set(seed.uid, makePos(0, 0));
  const golden = Math.PI * (3 - Math.sqrt(5));
  const others = nodes
    .filter((node) => node.uid !== seed.uid)
    .sort((a, b) => a.uid.localeCompare(b.uid));
  others.forEach((node, index) => {
    const radius = 72 + 36 * Math.sqrt(index + 1);
    const angle = index * golden;
    state.positions.set(node.uid, makePos(Math.cos(angle) * radius, Math.sin(angle) * radius));
  });
}

function addPositionsNear(nodes, seedPos, startIndex) {
  const base = seedPos || { x: 0, y: 0 };
  nodes.forEach((node, index) => {
    if (state.positions.has(node.uid)) return;
    const slot = startIndex + index;
    const angle = slot * ((Math.PI * 2) / 7) + 0.35;
    const radius = 92 + 24 * (index % 3);
    state.positions.set(
      node.uid,
      makePos(base.x + Math.cos(angle) * radius, base.y + Math.sin(angle) * radius),
    );
  });
}

function reheat(alpha = 0.7) {
  state.alpha = Math.max(state.alpha, alpha);
  scheduleFrame();
}

function scheduleFrame() {
  if (state.animationHandle !== null) return;
  state.animationHandle = window.requestAnimationFrame(frame);
}

function simulateStep() {
  const alpha = state.alpha;
  const uids = [...state.positions.keys()].filter((uid) => state.labels.has(uid));
  const count = uids.length;
  if (!count) return;
  for (const uid of uids) {
    const pos = state.positions.get(uid);
    if (pos.pinned) {
      pos.vx = 0;
      pos.vy = 0;
      continue;
    }
    pos.vx *= 0.86;
    pos.vy *= 0.86;
    pos.vx -= pos.x * 0.012 * alpha;
    pos.vy -= pos.y * 0.012 * alpha;
  }
  const repulsion = 2600;
  for (let i = 0; i < count; i += 1) {
    const posA = state.positions.get(uids[i]);
    for (let j = i + 1; j < count; j += 1) {
      const posB = state.positions.get(uids[j]);
      let dx = posB.x - posA.x;
      let dy = posB.y - posA.y;
      let dist2 = dx * dx + dy * dy;
      if (dist2 < 0.01) {
        dx = ((i % 7) - 3) * 0.12 + 0.05;
        dy = ((j % 5) - 2) * 0.12 + 0.05;
        dist2 = dx * dx + dy * dy + 0.01;
      }
      if (dist2 > 640000) continue;
      const dist = Math.sqrt(dist2);
      const force = (repulsion * alpha) / dist2;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;
      if (!posA.pinned) {
        posA.vx -= fx;
        posA.vy -= fy;
      }
      if (!posB.pinned) {
        posB.vx += fx;
        posB.vy += fy;
      }
    }
  }
  const linkStrength = 0.08;
  for (const edge of state.edges.values()) {
    const posA = state.positions.get(edge.source_uid);
    const posB = state.positions.get(edge.target_uid);
    if (!posA || !posB || edge.source_uid === edge.target_uid) continue;
    const dx = posB.x - posA.x;
    const dy = posB.y - posA.y;
    const dist = Math.sqrt(dx * dx + dy * dy) || 0.01;
    const desired = 96;
    const force = (dist - desired) * linkStrength * alpha;
    const fx = (dx / dist) * force;
    const fy = (dy / dist) * force;
    if (!posA.pinned) {
      posA.vx += fx;
      posA.vy += fy;
    }
    if (!posB.pinned) {
      posB.vx -= fx;
      posB.vy -= fy;
    }
  }
  for (const uid of uids) {
    const pos = state.positions.get(uid);
    if (pos.pinned) {
      pos.vx = 0;
      pos.vy = 0;
      continue;
    }
    const speed = Math.hypot(pos.vx, pos.vy);
    if (speed > 24) {
      pos.vx = (pos.vx / speed) * 24;
      pos.vy = (pos.vy / speed) * 24;
    }
    pos.x += pos.vx;
    pos.y += pos.vy;
  }
}

function frame() {
  state.animationHandle = null;
  if (state.alpha > 0.02) {
    const iterations = state.labels.size > 160 ? 1 : 2;
    for (let i = 0; i < iterations; i += 1) {
      simulateStep();
      state.alpha *= 0.97;
      if (state.alpha <= 0.02) break;
    }
  }
  if (state.alpha <= 0.02 && state.autoFitAfterSim) {
    state.autoFitAfterSim = false;
    fitView();
    return;
  }
  draw();
  if (state.alpha > 0.02 || state.drag) scheduleFrame();
}

function fitView() {
  if (!state.positions.size || !state.width || !state.height) {
    draw();
    return;
  }
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const uid of state.labels.keys()) {
    const pos = state.positions.get(uid);
    if (!pos) continue;
    if (pos.x < minX) minX = pos.x;
    if (pos.y < minY) minY = pos.y;
    if (pos.x > maxX) maxX = pos.x;
    if (pos.y > maxY) maxY = pos.y;
  }
  if (!Number.isFinite(minX)) {
    draw();
    return;
  }
  const padding = 64;
  const usableWidth = Math.max(160, state.width - padding * 2);
  const usableHeight = Math.max(140, state.height - padding * 2);
  const spanX = Math.max(1, maxX - minX);
  const spanY = Math.max(1, maxY - minY);
  const scale = clamp(Math.min(usableWidth / spanX, usableHeight / spanY), 0.18, 1.45);
  const centerX = (minX + maxX) / 2;
  const centerY = (minY + maxY) / 2;
  state.camera.scale = scale;
  state.camera.tx = state.width / 2 - centerX * scale;
  state.camera.ty = state.height / 2 - centerY * scale;
  draw();
}

function worldToScreen(pos) {
  return {
    x: pos.x * state.camera.scale + state.camera.tx,
    y: pos.y * state.camera.scale + state.camera.ty,
  };
}

function zoomAt(point, factor) {
  const oldScale = state.camera.scale;
  const newScale = clamp(oldScale * factor, 0.08, 4.5);
  if (newScale === oldScale) return;
  const worldX = (point.x - state.camera.tx) / oldScale;
  const worldY = (point.y - state.camera.ty) / oldScale;
  state.camera.scale = newScale;
  state.camera.tx = point.x - worldX * newScale;
  state.camera.ty = point.y - worldY * newScale;
  draw();
}

function centerNode(uid) {
  const pos = state.positions.get(uid);
  if (!pos || !state.width || !state.height) return;
  state.camera.tx = state.width / 2 - pos.x * state.camera.scale;
  state.camera.ty = state.height / 2 - pos.y * state.camera.scale;
  draw();
}

// ----------------------------------------------------------------- rendering

function edgeLabelVisible() {
  return state.edges.size <= 220;
}

function draw() {
  const canvas = dom.canvas;
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const width = state.width;
  const height = state.height;
  if (!width || !height) return;
  const palette = state.palette;
  const scale = state.camera.scale;
  ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const selected = state.selected;
  const selectedNodeUid = selected && selected.kind === 'node' ? selected.id : null;
  const selectedEdgeId = selected && selected.kind === 'edge' ? selected.id : null;
  const hovered = state.hovered;
  const hoveredNodeUid = hovered && hovered.kind === 'node' ? hovered.id : null;
  const hoveredEdgeId = hovered && hovered.kind === 'edge' ? hovered.id : null;

  // Edges first (under nodes).
  for (const edge of state.edges.values()) {
    const posA = state.positions.get(edge.source_uid);
    const posB = state.positions.get(edge.target_uid);
    if (!posA || !posB) continue;
    const a = worldToScreen(posA);
    const b = worldToScreen(posB);
    const id = edgeId(edge);
    const isSelectedEdge = id === selectedEdgeId;
    const isHoveredEdge = id === hoveredEdgeId;
    const incidentSelectedNode =
      selectedNodeUid !== null &&
      (edge.source_uid === selectedNodeUid || edge.target_uid === selectedNodeUid);
    const emphasized = isSelectedEdge || isHoveredEdge || incidentSelectedNode;
    const color = edgeColor(edge.edge_type);
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.strokeStyle = color;
    ctx.globalAlpha = emphasized ? 0.95 : 0.34;
    ctx.lineWidth = emphasized ? 2.2 : 1.1;
    ctx.stroke();
    ctx.globalAlpha = 1;

    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const length = Math.hypot(dx, dy);
    if (length > 10) {
      const targetNode = state.labels.get(edge.target_uid);
      const targetRadius = targetNode
        ? Math.max(3.5, nodeRadius(targetNode.label) * clamp(scale, 0.65, 1.5))
        : 8;
      const ux = dx / length;
      const uy = dy / length;
      const tipX = b.x - ux * (targetRadius + 3);
      const tipY = b.y - uy * (targetRadius + 3);
      const size = emphasized ? 7 : 5;
      ctx.beginPath();
      ctx.moveTo(tipX, tipY);
      ctx.lineTo(tipX - ux * size - uy * size * 0.55, tipY - uy * size + ux * size * 0.55);
      ctx.lineTo(tipX - ux * size + uy * size * 0.55, tipY - uy * size - ux * size * 0.55);
      ctx.closePath();
      ctx.fillStyle = color;
      ctx.globalAlpha = emphasized ? 0.95 : 0.5;
      ctx.fill();
      ctx.globalAlpha = 1;
      if (isSelectedEdge && edgeLabelVisible()) {
        const label = truncateText(edge.edge_type, 26);
        ctx.font = `700 10px ${FONT_STACK}`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        const midX = (a.x + b.x) / 2;
        const midY = (a.y + b.y) / 2;
        ctx.lineWidth = 3;
        ctx.strokeStyle = palette.panelStrong;
        ctx.strokeText(label, midX, midY);
        ctx.fillStyle = palette.ink;
        ctx.fillText(label, midX, midY);
      }
    }
  }

  // Nodes.
  const labelsToDraw = [];
  const total = state.labels.size;
  for (const node of state.labels.values()) {
    const pos = state.positions.get(node.uid);
    if (!pos) continue;
    const point = worldToScreen(pos);
    const radius = Math.max(3.5, nodeRadius(node.label) * clamp(scale, 0.65, 1.5));
    const isSelectedNode = node.uid === selectedNodeUid;
    const isHoveredNode = node.uid === hoveredNodeUid;
    const isFocusNode = node.uid === state.focusUid;
    ctx.beginPath();
    ctx.arc(point.x, point.y, radius, 0, Math.PI * 2);
    ctx.fillStyle = nodeColor(node.label);
    ctx.globalAlpha = node.stub ? 0.52 : 0.95;
    ctx.fill();
    ctx.globalAlpha = 1;
    if (node.stub) {
      ctx.save();
      ctx.setLineDash([3, 3]);
      ctx.lineWidth = 1.4;
      ctx.strokeStyle = palette.ink;
      ctx.stroke();
      ctx.restore();
    } else {
      ctx.lineWidth = 1;
      ctx.strokeStyle = palette.ruleStrong;
      ctx.stroke();
    }
    if (isSelectedNode || isHoveredNode || isFocusNode) {
      ctx.beginPath();
      ctx.arc(point.x, point.y, radius + (isSelectedNode ? 4 : 2.5), 0, Math.PI * 2);
      ctx.strokeStyle = isSelectedNode ? palette.oxblood : palette.brass;
      ctx.lineWidth = isSelectedNode ? 2.4 : 1.6;
      ctx.stroke();
    }
    labelsToDraw.push({ node, point, radius, isSelectedNode, isHoveredNode, isFocusNode });
  }

  const showAllLabels = total <= 65 || scale >= 1.15;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'bottom';
  for (const item of labelsToDraw) {
    const important =
      item.isSelectedNode ||
      item.isHoveredNode ||
      item.isFocusNode ||
      total <= 22 ||
      ((item.node.label === 'Statute' || item.node.label === 'Chapter') && total <= 140);
    if (!showAllLabels && !important) continue;
    const text = shortNodeLabel(item.node, item.isSelectedNode ? 42 : 22);
    ctx.font = `600 ${item.isSelectedNode ? 12 : 11}px ${FONT_STACK}`;
    const labelX = item.point.x;
    const labelY = item.point.y - item.radius - 5;
    ctx.lineWidth = 3;
    ctx.strokeStyle = palette.panelStrong;
    ctx.strokeText(text, labelX, labelY);
    ctx.fillStyle = item.isSelectedNode ? palette.ink : palette.inkSoft;
    ctx.fillText(text, labelX, labelY);
  }
}

function resizeCanvas() {
  const canvas = dom.canvas;
  if (!canvas || !dom.canvasWrap) return;
  const rect = dom.canvasWrap.getBoundingClientRect();
  const width = Math.max(1, Math.floor(rect.width));
  const height = Math.max(1, Math.floor(rect.height));
  const dpr = clamp(window.devicePixelRatio || 1, 1, 3);
  const previousWidth = state.width;
  const previousHeight = state.height;
  state.width = width;
  state.height = height;
  state.dpr = dpr;
  canvas.width = Math.max(1, Math.floor(width * dpr));
  canvas.height = Math.max(1, Math.floor(height * dpr));
  if (previousWidth > 0 && previousHeight > 0 && state.labels.size) {
    state.camera.tx += (width - previousWidth) / 2;
    state.camera.ty += (height - previousHeight) / 2;
  }
  draw();
}

// -------------------------------------------------------------- hit testing

function pointFromEvent(event) {
  const rect = dom.canvas.getBoundingClientRect();
  return { x: event.clientX - rect.left, y: event.clientY - rect.top };
}

function hitTestNode(point) {
  const scale = clamp(state.camera.scale, 0.65, 1.5);
  const nodes = [...state.labels.values()];
  for (let index = nodes.length - 1; index >= 0; index -= 1) {
    const node = nodes[index];
    const pos = state.positions.get(node.uid);
    if (!pos) continue;
    const screen = worldToScreen(pos);
    const radius = Math.max(7, nodeRadius(node.label) * scale) + 6;
    const dx = point.x - screen.x;
    const dy = point.y - screen.y;
    if (dx * dx + dy * dy <= radius * radius) return node;
  }
  return null;
}

function distanceToSegment(point, a, b) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const lengthSq = dx * dx + dy * dy;
  if (lengthSq === 0) return Math.hypot(point.x - a.x, point.y - a.y);
  let t = ((point.x - a.x) * dx + (point.y - a.y) * dy) / lengthSq;
  t = clamp(t, 0, 1);
  const projX = a.x + t * dx;
  const projY = a.y + t * dy;
  return Math.hypot(point.x - projX, point.y - projY);
}

function hitTestEdge(point) {
  let best = null;
  let bestDistance = 6;
  for (const edge of state.edges.values()) {
    const posA = state.positions.get(edge.source_uid);
    const posB = state.positions.get(edge.target_uid);
    if (!posA || !posB) continue;
    const distance = distanceToSegment(point, worldToScreen(posA), worldToScreen(posB));
    if (distance <= bestDistance) {
      bestDistance = distance;
      best = edge;
    }
  }
  return best;
}

// ------------------------------------------------------------- detail panel

function formatPropertyValue(value) {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value, null, 2);
  } catch (_err) {
    return String(value);
  }
}

function renderProperties(properties) {
  const entries = Object.keys(properties || {})
    .sort()
    .map((key) => [key, properties[key]]);
  if (!entries.length) {
    return h('p', { class: 'graph-note', text: 'No properties recorded.' });
  }
  const list = h('dl', { class: 'graph-props' });
  for (const [key, value] of entries) {
    list.appendChild(h('dt', { text: key }));
    const formatted = formatPropertyValue(value);
    if (value !== null && typeof value === 'object') {
      list.appendChild(h('dd', null, h('pre', { class: 'graph-prop-json', text: formatted })));
    } else {
      list.appendChild(h('dd', { text: formatted }));
    }
  }
  return list;
}

function makeBadge(text, variant = '') {
  return h('span', { class: variant ? `graph-badge ${variant}` : 'graph-badge' }, text);
}

function nodeBadges(node) {
  const wrap = h('div', { class: 'graph-badges' });
  wrap.appendChild(
    h(
      'span',
      { class: 'graph-badge' },
      h('span', { class: 'graph-swatch', dataset: { label: node.label } }),
      node.label,
    ),
  );
  if (node.statute_code) wrap.appendChild(makeBadge(node.statute_code));
  if (node.stub) wrap.appendChild(makeBadge('Stub · full text not loaded', 'graph-badge-stub'));
  else if (node.has_full_text) wrap.appendChild(makeBadge('Full text', 'graph-badge-muted'));
  if (node.properties && typeof node.properties.mapping_type === 'string') {
    wrap.appendChild(makeBadge(`Mapping: ${node.properties.mapping_type}`));
  }
  return wrap;
}

function handleExpandSelected() {
  let target = null;
  if (state.selected && state.selected.kind === 'node') target = state.selected.id;
  if (!target) target = state.focusUid;
  if (!target || !state.labels.has(target)) return;
  selectNode(target);
  loadNeighborhood(target, { expand: true });
}

function renderChunkSection(container, uid) {
  const section = h('section', { class: 'graph-detail-card' });
  section.appendChild(h('h3', null, 'Expanded text'));
  if (state.chunkLoadingUid === uid) {
    section.appendChild(h('p', { class: 'graph-loading-note', text: 'Loading expanded blocks…' }));
    container.appendChild(section);
    return;
  }
  if (state.chunkCache.has(uid)) {
    const payload = state.chunkCache.get(uid);
    const blocks = Array.isArray(payload.blocks) ? payload.blocks : [];
    const total = Number(payload.total_blocks) || blocks.length;
    const summary = payload.blocks_truncated
      ? `Showing ${formatNumber(blocks.length)} of ${formatNumber(total)} blocks (list capped).`
      : `${formatNumber(blocks.length)} expanded ${blocks.length === 1 ? 'block' : 'blocks'}.`;
    section.appendChild(h('p', { class: 'graph-note', text: summary }));
    if (!blocks.length) {
      section.appendChild(
        h('p', {
          class: 'graph-placeholder',
          text: 'No loaded text chunk for this UID (it may be a graph-only stub or metadata node).',
        }),
      );
      container.appendChild(section);
      return;
    }
    for (const block of blocks) {
      const card = h('article', { class: 'graph-chunk-block' });
      const head = h('div', { class: 'graph-chunk-head' });
      head.appendChild(makeBadge(block.entity_type));
      if (block.stub) head.appendChild(makeBadge('Stub', 'graph-badge-stub'));
      if (block.mapping_type) head.appendChild(makeBadge(`Mapping: ${block.mapping_type}`));
      if (block.pack_id) head.appendChild(makeBadge(`Pack: ${block.pack_id}`, 'graph-badge-pack'));
      if (block.content_truncated) {
        head.appendChild(makeBadge('Preview truncated', 'graph-badge-muted'));
      }
      card.appendChild(head);
      if (block.title) card.appendChild(h('div', { class: 'graph-chunk-title', text: block.title }));
      card.appendChild(h('div', { class: 'graph-result-uid', text: block.uid }));
      if (block.context_header && block.context_header !== block.title) {
        card.appendChild(h('div', { class: 'graph-result-uid', text: block.context_header }));
      }
      if (block.pack_id && (block.revision || block.issuer)) {
        const bits = [];
        if (block.revision) bits.push(`revision ${block.revision}`);
        if (block.issuer) bits.push(block.issuer);
        card.appendChild(h('div', { class: 'graph-result-uid', text: bits.join(' · ') }));
      }
      card.appendChild(h('pre', { class: 'graph-block-content', text: block.content }));
      if (block.content_truncated) {
        card.appendChild(
          h('p', {
            class: 'graph-note',
            text: 'Content preview is capped by the server; this is not the full block text.',
          }),
        );
      }
      section.appendChild(card);
    }
    container.appendChild(section);
    return;
  }
  if (state.chunkErrors.has(uid)) {
    section.appendChild(
      h('p', { class: 'graph-status is-error', text: state.chunkErrors.get(uid) }),
    );
  }
  const loadBtn = h('button', {
    class: 'ghost-btn small',
    type: 'button',
    text: state.chunkErrors.has(uid) ? 'Retry expanded text' : 'Load expanded text',
  });
  loadBtn.addEventListener('click', () => loadChunk(uid));
  section.appendChild(loadBtn);
  section.appendChild(
    h('p', {
      class: 'graph-note',
      text: 'Fetches this UID with its parent/siblings and nested sub-sections. No LLM call; preview capped.',
    }),
  );
  container.appendChild(section);
}

function renderNodeDetail(container, node) {
  const card = h('section', { class: 'graph-detail-card' });
  card.appendChild(h('div', { class: 'graph-detail-title', text: nodeDisplayName(node) }));
  card.appendChild(h('div', { class: 'graph-code', text: node.uid }));
  card.appendChild(nodeBadges(node));

  const actions = h('div', { class: 'graph-actions' });
  const expandBtn = h('button', {
    class: 'ghost-btn small',
    type: 'button',
    text: 'Expand neighbors',
    title: 'Load and merge this node\'s neighborhood',
  });
  expandBtn.addEventListener('click', () => {
    selectNode(node.uid);
    loadNeighborhood(node.uid, { expand: true });
  });
  const centerBtn = h('button', {
    class: 'ghost-btn small',
    type: 'button',
    text: 'Center',
    title: 'Recenter the canvas on this node',
  });
  centerBtn.addEventListener('click', () => centerNode(node.uid));
  actions.appendChild(expandBtn);
  actions.appendChild(centerBtn);
  card.appendChild(actions);
  container.appendChild(card);

  const propsCard = h('section', { class: 'graph-detail-card' });
  propsCard.appendChild(h('h3', null, 'Properties'));
  propsCard.appendChild(renderProperties(node.properties));
  container.appendChild(propsCard);

  const incident = [];
  for (const edge of state.edges.values()) {
    if (edge.source_uid === node.uid || edge.target_uid === node.uid) {
      incident.push(edge);
    }
  }
  incident.sort((a, b) => {
    const typeOrder = compareByOrder(EDGE_TYPE_ORDER)(a.edge_type, b.edge_type);
    if (typeOrder !== 0) return typeOrder;
    return edgeId(a).localeCompare(edgeId(b));
  });
  const edgesCard = h('section', { class: 'graph-detail-card' });
  edgesCard.appendChild(h('h3', null, `Incident edges (${formatNumber(incident.length)})`));
  if (!incident.length) {
    edgesCard.appendChild(h('p', { class: 'graph-note', text: 'No loaded edges for this node.' }));
  } else {
    const list = h('ul', { class: 'graph-link-list' });
    for (const edge of incident.slice(0, MAX_DETAIL_EDGES)) {
      const other = edge.source_uid === node.uid ? edge.target_uid : edge.source_uid;
      const directionMark = edge.source_uid === node.uid ? '→' : '←';
      const btn = h('button', {
        class: 'graph-link-btn',
        type: 'button',
        title: `${edge.edge_type} ${directionMark} ${other}`,
      });
      btn.appendChild(h('span', { class: 'graph-edge-swatch', dataset: { edge: edge.edge_type } }));
      btn.appendChild(
        h('span', {
          class: 'graph-link-text',
          text: `${edge.edge_type} ${directionMark} ${other}`,
        }),
      );
      btn.addEventListener('click', () => selectEdge(edgeId(edge)));
      list.appendChild(h('li', null, btn));
    }
    edgesCard.appendChild(list);
    if (incident.length > MAX_DETAIL_EDGES) {
      edgesCard.appendChild(
        h('p', {
          class: 'graph-note',
          text: `Showing the first ${MAX_DETAIL_EDGES} of ${incident.length} edges.`,
        }),
      );
    }
  }
  container.appendChild(edgesCard);

  renderChunkSection(container, node.uid);
}

function renderEdgeDetail(container, edge) {
  const card = h('section', { class: 'graph-detail-card' });
  card.appendChild(
    h('div', { class: 'graph-detail-title', text: `${edge.source_uid} → ${edge.target_uid}` }),
  );
  const badges = h('div', { class: 'graph-badges' });
  badges.appendChild(
    h(
      'span',
      { class: 'graph-badge' },
      h('span', { class: 'graph-edge-swatch', dataset: { edge: edge.edge_type } }),
      edge.edge_type,
    ),
  );
  if (edge.mapping_type) badges.appendChild(makeBadge(`Mapping: ${edge.mapping_type}`));
  if (edge.key) badges.appendChild(makeBadge(`Key: ${edge.key}`, 'graph-badge-muted'));
  card.appendChild(badges);

  const actions = h('div', { class: 'graph-actions' });
  if (state.labels.has(edge.source_uid)) {
    const sourceBtn = h('button', {
      class: 'ghost-btn small',
      type: 'button',
      text: 'Select source',
    });
    sourceBtn.addEventListener('click', () => selectNode(edge.source_uid));
    actions.appendChild(sourceBtn);
  }
  if (state.labels.has(edge.target_uid)) {
    const targetBtn = h('button', {
      class: 'ghost-btn small',
      type: 'button',
      text: 'Select target',
    });
    targetBtn.addEventListener('click', () => selectNode(edge.target_uid));
    actions.appendChild(targetBtn);
  }
  card.appendChild(actions);
  container.appendChild(card);

  const nodesCard = h('section', { class: 'graph-detail-card' });
  nodesCard.appendChild(h('h3', null, 'Endpoints'));
  nodesCard.appendChild(
    renderProperties({
      source_uid: edge.source_uid,
      target_uid: edge.target_uid,
      edge_type: edge.edge_type,
      key: edge.key || '',
    }),
  );
  container.appendChild(nodesCard);

  const propsCard = h('section', { class: 'graph-detail-card' });
  propsCard.appendChild(h('h3', null, 'Properties'));
  propsCard.appendChild(renderProperties(edge.properties));
  container.appendChild(propsCard);
}

function renderDetail() {
  if (!dom.detailBody || !dom.detailTitle) return;
  clearNode(dom.detailBody);
  const selected = state.selected;
  if (!selected) {
    dom.detailTitle.textContent = 'Selection';
    if (dom.detailClearBtn) dom.detailClearBtn.hidden = true;
    dom.detailBody.appendChild(
      h('p', {
        class: 'graph-placeholder',
        text: 'Select a node or edge to see its properties and provenance.',
      }),
    );
    updateExpandState();
    return;
  }
  if (dom.detailClearBtn) dom.detailClearBtn.hidden = false;
  if (selected.kind === 'node') {
    const node = state.labels.get(selected.id);
    if (!node) {
      state.selected = null;
      renderDetail();
      return;
    }
    dom.detailTitle.textContent = nodeDisplayName(node);
    renderNodeDetail(dom.detailBody, node);
  } else {
    const edge = state.edges.get(selected.id);
    if (!edge) {
      state.selected = null;
      renderDetail();
      return;
    }
    dom.detailTitle.textContent = `${edge.edge_type} edge`;
    renderEdgeDetail(dom.detailBody, edge);
  }
  updateExpandState();
}

function updateExpandState() {
  if (!dom.expandBtn) return;
  const target =
    state.selected && state.selected.kind === 'node' ? state.selected.id : state.focusUid;
  dom.expandBtn.disabled = !target || !state.labels.has(target);
}

async function loadChunk(uid) {
  if (state.chunkLoadingUid === uid) return;
  state.chunkLoadingUid = uid;
  state.chunkErrors.delete(uid);
  renderDetail();
  try {
    const payload = await fetchJSON(`/api/graph/chunk?uid=${encodeURIComponent(uid)}`);
    state.chunkCache.set(uid, payload);
  } catch (err) {
    state.chunkErrors.set(uid, errorMessage(err));
  } finally {
    if (state.chunkLoadingUid === uid) state.chunkLoadingUid = null;
  }
  if (state.selected && state.selected.kind === 'node' && state.selected.id === uid) {
    renderDetail();
  }
}

function selectNode(uid) {
  if (!state.labels.has(uid)) return;
  state.selected = { kind: 'node', id: uid };
  renderDetail();
  draw();
  announce(`Selected node ${uid}`);
}

function selectEdge(id) {
  const edge = state.edges.get(id);
  if (!edge) return;
  state.selected = { kind: 'edge', id };
  renderDetail();
  draw();
  announce(`Selected ${edge.edge_type} edge from ${edge.source_uid} to ${edge.target_uid}`);
}

function clearSelection() {
  state.selected = null;
  renderDetail();
  draw();
}

// -------------------------------------------------------------- graph state

function setGraphStatus(text, isError = false) {
  if (!dom.graphStatus) return;
  dom.graphStatus.textContent = text || '';
  dom.graphStatus.classList.toggle('is-error', Boolean(isError));
}

function setSearchStatus(text, isError = false) {
  if (!dom.searchStatus) return;
  dom.searchStatus.textContent = text || '';
  dom.searchStatus.classList.toggle('is-error', Boolean(isError));
}

function updateOverviewText() {
  const overview = state.overview;
  if (!overview) return;
  if (dom.summaryChip) {
    dom.summaryChip.textContent = `${formatNumber(overview.nodes)} nodes · ${formatNumber(overview.edges)} edges`;
  }
  if (dom.overviewNote) {
    const docs = Array.isArray(overview.documents) ? overview.documents.length : 0;
    const limits = overview.limits || {};
    const parts = [
      `${formatNumber(overview.nodes)} nodes and ${formatNumber(overview.edges)} edges across ${formatNumber(docs)} learned ${docs === 1 ? 'document' : 'documents'}.`,
    ];
    if (limits.max_neighborhood_nodes) {
      parts.push(
        `Views are capped at ${formatNumber(limits.max_neighborhood_nodes)} nodes (${formatNumber(limits.max_neighborhood_edges)} edges) per request.`,
      );
    }
    dom.overviewNote.textContent = parts.join(' ');
  }
}

function setGraphStatusSummary() {
  if (!state.labels.size) {
    setGraphStatus('');
    if (dom.focusLabel) dom.focusLabel.textContent = 'No node selected';
    if (dom.truncatedNote) dom.truncatedNote.hidden = true;
    if (dom.empty) dom.empty.hidden = false;
    return;
  }
  const focusNode = state.focusUid ? state.labels.get(state.focusUid) : null;
  if (dom.focusLabel) {
    dom.focusLabel.textContent = focusNode
      ? `Focus: ${shortNodeLabel(focusNode, 44)}`
      : 'Graph view';
  }
  setGraphStatus(
    `${formatNumber(state.labels.size)} nodes · ${formatNumber(state.edges.size)} edges shown`,
  );
  if (dom.truncatedNote) dom.truncatedNote.hidden = !state.truncated;
  if (dom.empty) dom.empty.hidden = true;
}

function resetGraphState() {
  state.labels.clear();
  state.edges.clear();
  state.positions.clear();
  state.selected = null;
  state.hovered = null;
  state.focusUid = null;
  state.truncated = false;
}

function applyNeighborhood(payload, { expand }) {
  const nodes = Array.isArray(payload.nodes) ? payload.nodes : [];
  const edges = Array.isArray(payload.edges) ? payload.edges : [];
  if (!nodes.length) return;
  if (!expand || !state.labels.size) {
    resetGraphState();
    for (const node of nodes) state.labels.set(node.uid, node);
    for (const edge of edges) state.edges.set(edgeId(edge), edge);
    initPositions(nodes, payload.uid);
    state.focusUid = payload.uid;
    state.camera.tx = state.width / 2;
    state.camera.ty = state.height / 2;
    state.camera.scale = 1;
    state.autoFitAfterSim = true;
    state.selected = { kind: 'node', id: payload.uid };
    state.truncated = Boolean(payload.truncated);
    fitView();
    reheat(0.9);
  } else {
    for (const node of nodes) state.labels.set(node.uid, node);
    const newNodes = nodes.filter((node) => !state.positions.has(node.uid));
    const seedPos = state.positions.get(payload.uid) || { x: 0, y: 0 };
    const startIndex = state.positions.size;
    addPositionsNear(newNodes, seedPos, startIndex);
    for (const edge of edges) state.edges.set(edgeId(edge), edge);
    state.focusUid = payload.uid;
    state.truncated = state.truncated || Boolean(payload.truncated);
    if (!state.selected) state.selected = { kind: 'node', id: payload.uid };
    reheat(0.55);
  }
  setGraphStatusSummary();
  renderDetail();
  const focusNode = state.labels.get(state.focusUid);
  announce(
    `Loaded ${formatNumber(state.labels.size)} nodes and ${formatNumber(state.edges.size)} edges around ${focusNode ? nodeDisplayName(focusNode) : payload.uid}.`,
  );
}

function selectedEdgeTypesForRequest() {
  const all = state.overview ? Object.keys(state.overview.edge_types) : [];
  if (!all.length) return null;
  if (state.enabledEdgeTypes.size >= all.length) return null;
  const enabled = all.filter((edgeType) => state.enabledEdgeTypes.has(edgeType));
  return enabled.length ? enabled : null;
}

async function loadNeighborhood(uid, options = {}) {
  const expand = Boolean(options.expand);
  const seq = (state.neighborhoodSeq += 1);
  const params = new URLSearchParams();
  params.set('uid', uid);
  params.set('hops', dom.hopsSelect ? dom.hopsSelect.value : '1');
  params.set('limit', String(NEIGHBORHOOD_LIMIT));
  const edgeTypes = selectedEdgeTypesForRequest();
  if (edgeTypes) params.set('edge_types', edgeTypes.join(','));
  setGraphStatus(expand ? 'Expanding neighborhood…' : 'Loading neighborhood…');
  try {
    const payload = await fetchJSON(`/api/graph/neighborhood?${params.toString()}`);
    if (seq !== state.neighborhoodSeq) return;
    applyNeighborhood(payload, { expand });
  } catch (err) {
    if (seq !== state.neighborhoodSeq) return;
    const message = errorMessage(err);
    setGraphStatus(message, true);
    toast(message);
    announce(message);
  }
}

function expandNode(uid) {
  if (!state.labels.has(uid)) return;
  selectNode(uid);
  loadNeighborhood(uid, { expand: true });
}

// ------------------------------------------------------------------ filters

function renderSearchResults(payload) {
  if (!dom.searchResults) return;
  clearNode(dom.searchResults);
  const results = Array.isArray(payload.results) ? payload.results : [];
  const total = Number(payload.total) || results.length;
  if (!results.length) {
    setSearchStatus(payload.query ? `No matching nodes for “${payload.query}”.` : 'No matching nodes.');
    return;
  }
  setSearchStatus(
    payload.truncated
      ? `Showing ${formatNumber(results.length)} of ${formatNumber(total)} matches`
      : `${formatNumber(total)} ${total === 1 ? 'match' : 'matches'}`,
  );
  for (const node of results) {
    const title = nodeDisplayName(node);
    const btn = h('button', {
      class: 'graph-result-btn',
      type: 'button',
      title: `Open ${node.uid}`,
    });
    const top = h('span', { class: 'graph-result-top' });
    top.appendChild(h('span', { class: 'graph-swatch', dataset: { label: node.label } }));
    top.appendChild(h('span', { class: 'graph-result-title', text: title }));
    btn.appendChild(top);
    btn.appendChild(h('span', { class: 'graph-result-uid', text: node.uid }));
    const meta = h('span', { class: 'graph-result-meta' });
    meta.appendChild(makeBadge(node.label));
    if (node.statute_code) meta.appendChild(makeBadge(node.statute_code));
    if (node.stub) meta.appendChild(makeBadge('Stub', 'graph-badge-stub'));
    btn.appendChild(meta);
    btn.addEventListener('click', () => openNode(node.uid));
    dom.searchResults.appendChild(h('li', null, btn));
  }
}

async function runSearch(query, options = {}) {
  const seq = (state.searchSeq += 1);
  const label = options.label !== undefined ? options.label : dom.labelFilter.value;
  const params = new URLSearchParams();
  const cleaned = String(query || '').trim();
  if (cleaned) params.set('q', cleaned);
  if (label) params.set('label', label);
  params.set('limit', String(SEARCH_LIMIT));
  setSearchStatus(cleaned ? 'Searching…' : 'Loading nodes…');
  try {
    const payload = await fetchJSON(`/api/graph/search?${params.toString()}`);
    if (seq !== state.searchSeq) return null;
    renderSearchResults(payload);
    if (options.autoLoadExact && cleaned) {
      const needle = cleaned.toLowerCase();
      const exact = (payload.results || []).find(
        (node) => String(node.uid).toLowerCase() === needle,
      );
      if (exact) openNode(exact.uid);
    }
    return payload;
  } catch (err) {
    if (seq !== state.searchSeq) return null;
    clearNode(dom.searchResults);
    setSearchStatus(errorMessage(err), true);
    return null;
  }
}

async function openNode(uid) {
  if (!uid) return;
  if (state.labels.has(uid)) selectNode(uid);
  await loadNeighborhood(uid, { expand: false });
}

function renderLabelLegend() {
  if (!dom.labelLegend || !state.overview) return;
  clearNode(dom.labelLegend);
  const counts = state.overview.node_labels || {};
  const labels = Object.keys(counts).sort(compareByOrder(NODE_LABEL_ORDER));
  if (!labels.length) {
    dom.labelLegend.appendChild(h('p', { class: 'graph-note', text: 'No nodes stored.' }));
    return;
  }
  for (const label of labels) {
    const btn = h('button', {
      class: 'graph-legend-btn',
      type: 'button',
      title: `Show nodes labelled ${label}`,
    });
    btn.appendChild(h('span', { class: 'graph-swatch', dataset: { label } }));
    btn.appendChild(h('span', { class: 'graph-check-name', text: label }));
    btn.appendChild(h('span', { class: 'graph-legend-count', text: formatNumber(counts[label]) }));
    btn.addEventListener('click', () => {
      if (dom.labelFilter) dom.labelFilter.value = label;
      runSearch(dom.searchInput ? dom.searchInput.value.trim() : '', { label });
    });
    dom.labelLegend.appendChild(btn);
  }
}

function populateLabelFilter() {
  if (!dom.labelFilter || !state.overview) return;
  const current = dom.labelFilter.value;
  clearNode(dom.labelFilter);
  dom.labelFilter.appendChild(h('option', { value: '', text: 'All labels' }));
  const counts = state.overview.node_labels || {};
  const labels = Object.keys(counts).sort(compareByOrder(NODE_LABEL_ORDER));
  for (const label of labels) {
    dom.labelFilter.appendChild(
      h('option', { value: label, text: `${label} (${formatNumber(counts[label])})` }),
    );
  }
  if (labels.includes(current) || current === '') dom.labelFilter.value = current;
}

function renderEdgeFilters() {
  if (!dom.edgeTypeFilters || !state.overview) return;
  clearNode(dom.edgeTypeFilters);
  const counts = state.overview.edge_types || {};
  const types = Object.keys(counts).sort(compareByOrder(EDGE_TYPE_ORDER));
  if (!types.length) {
    dom.edgeTypeFilters.appendChild(h('p', { class: 'graph-note', text: 'No edges stored.' }));
    return;
  }
  if (!state.edgeTypesInitialized) {
    state.enabledEdgeTypes = new Set(types);
    state.edgeTypesInitialized = true;
  }
  for (const edgeType of types) {
    const input = h('input', { type: 'checkbox' });
    input.checked = state.enabledEdgeTypes.has(edgeType);
    input.addEventListener('change', () => handleEdgeFilterToggle(edgeType, input));
    const row = h('label', { class: 'graph-check' });
    row.appendChild(input);
    row.appendChild(h('span', { class: 'graph-edge-swatch', dataset: { edge: edgeType } }));
    row.appendChild(h('span', { class: 'graph-check-name', text: edgeType }));
    row.appendChild(h('span', { class: 'graph-check-count', text: formatNumber(counts[edgeType]) }));
    dom.edgeTypeFilters.appendChild(row);
  }
}

function handleEdgeFilterToggle(edgeType, input) {
  if (!input.checked) {
    if (state.enabledEdgeTypes.size <= 1 && state.enabledEdgeTypes.has(edgeType)) {
      input.checked = true;
      toast('Keep at least one edge type enabled.');
      return;
    }
    state.enabledEdgeTypes.delete(edgeType);
  } else {
    state.enabledEdgeTypes.add(edgeType);
  }
  renderEdgeLegend();
  if (state.focusUid) loadNeighborhood(state.focusUid, { expand: false });
}

function enableAllEdgeTypes() {
  if (!state.overview) return;
  state.enabledEdgeTypes = new Set(Object.keys(state.overview.edge_types || {}));
  renderEdgeFilters();
  renderEdgeLegend();
  if (state.focusUid) loadNeighborhood(state.focusUid, { expand: false });
}

function renderEdgeLegend() {
  if (!dom.edgeLegend || !state.overview) return;
  clearNode(dom.edgeLegend);
  const counts = state.overview.edge_types || {};
  const types = Object.keys(counts)
    .filter((edgeType) => state.enabledEdgeTypes.has(edgeType))
    .sort(compareByOrder(EDGE_TYPE_ORDER));
  if (!types.length) {
    dom.edgeLegend.appendChild(h('span', { class: 'graph-note', text: 'No edge types enabled.' }));
    return;
  }
  for (const edgeType of types) {
    const item = h('span', { class: 'graph-legend-item' });
    item.appendChild(h('span', { class: 'graph-edge-swatch', dataset: { edge: edgeType } }));
    item.appendChild(h('span', { text: `${edgeType} (${formatNumber(counts[edgeType])})` }));
    dom.edgeLegend.appendChild(item);
  }
}

async function loadOverview() {
  const overview = await fetchJSON('/api/graph/overview');
  state.overview = overview;
  state.enabledEdgeTypes = new Set(Object.keys(overview.edge_types || {}));
  state.edgeTypesInitialized = true;
  populateLabelFilter();
  renderEdgeFilters();
  renderLabelLegend();
  renderEdgeLegend();
  updateOverviewText();
  updateExpandState();
  if (overview.nodes === 0) {
    setSearchStatus('The local graph is empty. Learn a document first.');
    if (dom.empty) {
      dom.empty.textContent = 'The local graph is empty. Learn a document with virtual-ca learn, then reload this page.';
      dom.empty.hidden = false;
    }
    return;
  }
  if ((overview.node_labels || {}).Statute) {
    if (dom.labelFilter) dom.labelFilter.value = 'Statute';
    const initial = await runSearch('', { label: 'Statute' });
    if (initial && initial.results.length === 0) {
      if (dom.labelFilter) dom.labelFilter.value = '';
      await runSearch('');
    }
  } else {
    await runSearch('');
  }
}

// -------------------------------------------------------------- interactions

function handlePointerDown(event) {
  if (event.button !== undefined && event.button !== 0) return;
  if (!state.labels.size) return;
  const point = pointFromEvent(event);
  const node = hitTestNode(point);
  state.drag = null;
  if (node) {
    selectNode(node.uid);
    const pos = state.positions.get(node.uid);
    if (!pos) return;
    state.drag = {
      kind: 'node',
      pointerId: event.pointerId,
      uid: node.uid,
      startX: point.x,
      startY: point.y,
      startWorldX: pos.x,
      startWorldY: pos.y,
      moved: false,
    };
    pos.pinned = true;
    state.alpha = 0;
    state.autoFitAfterSim = false;
    try {
      dom.canvas.setPointerCapture(event.pointerId);
    } catch (_err) {
      /* pointer capture can fail on synthetic events */
    }
    dom.canvas.classList.add('is-dragging');
    event.preventDefault();
    return;
  }
  state.drag = {
    kind: 'pan',
    pointerId: event.pointerId,
    startX: point.x,
    startY: point.y,
    startTx: state.camera.tx,
    startTy: state.camera.ty,
    moved: false,
  };
  try {
    dom.canvas.setPointerCapture(event.pointerId);
  } catch (_err) {
    /* pointer capture can fail on synthetic events */
  }
  dom.canvas.classList.add('is-dragging');
  event.preventDefault();
}

function handlePointerMove(event) {
  const point = pointFromEvent(event);
  const drag = state.drag;
  if (drag && drag.pointerId === event.pointerId) {
    const moved =
      drag.moved ||
      Math.hypot(point.x - drag.startX, point.y - drag.startY) > 3;
    drag.moved = moved;
    if (drag.kind === 'node') {
      if (moved) {
        const pos = state.positions.get(drag.uid);
        if (pos) {
          pos.x = drag.startWorldX + (point.x - drag.startX) / state.camera.scale;
          pos.y = drag.startWorldY + (point.y - drag.startY) / state.camera.scale;
          pos.vx = 0;
          pos.vy = 0;
          draw();
        }
      }
    } else if (moved) {
      state.camera.tx = drag.startTx + (point.x - drag.startX);
      state.camera.ty = drag.startTy + (point.y - drag.startY);
      draw();
    }
    return;
  }
  if (!state.labels.size) {
    state.hovered = null;
    dom.canvas.classList.remove('is-over-node');
    return;
  }
  const node = hitTestNode(point);
  const edge = node ? null : hitTestEdge(point);
  const hovered = node
    ? { kind: 'node', id: node.uid }
    : edge
      ? { kind: 'edge', id: edgeId(edge) }
      : null;
  const changed =
    (hovered && hovered.kind) !== (state.hovered && state.hovered.kind) ||
    (hovered && hovered.id) !== (state.hovered && state.hovered.id);
  state.hovered = hovered;
  dom.canvas.classList.toggle('is-over-node', Boolean(node));
  if (changed) draw();
}

function handlePointerUp(event) {
  const drag = state.drag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  state.drag = null;
  dom.canvas.classList.remove('is-dragging');
  try {
    dom.canvas.releasePointerCapture(event.pointerId);
  } catch (_err) {
    /* ignore */
  }
  const point = pointFromEvent(event);
  if (drag.kind === 'node') {
    const pos = state.positions.get(drag.uid);
    if (pos) pos.pinned = false;
    if (!drag.moved) selectNode(drag.uid);
    reheat(0.35);
    return;
  }
  if (!drag.moved) {
    const edge = hitTestEdge(point);
    if (edge) selectEdge(edgeId(edge));
    else clearSelection();
  }
}

function handlePointerCancel(event) {
  const drag = state.drag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  if (drag.kind === 'node') {
    const pos = state.positions.get(drag.uid);
    if (pos) pos.pinned = false;
  }
  state.drag = null;
  dom.canvas.classList.remove('is-dragging');
}

function handleDoubleClick(event) {
  if (!state.labels.size) return;
  const node = hitTestNode(pointFromEvent(event));
  if (node) {
    event.preventDefault();
    expandNode(node.uid);
  }
}

function handleWheel(event) {
  if (!state.labels.size) return;
  event.preventDefault();
  const point = pointFromEvent(event);
  const factor = Math.exp(-event.deltaY * 0.0015);
  zoomAt(point, factor);
}

function zoomCenter(factor) {
  if (!state.labels.size) return;
  zoomAt({ x: state.width / 2, y: state.height / 2 }, factor);
}

function handleDocumentKeydown(event) {
  if (event.key !== 'Escape') return;
  const target = event.target;
  if (target && typeof target.tagName === 'string') {
    const tag = target.tagName.toLowerCase();
    if (tag === 'input' || tag === 'select' || tag === 'textarea') return;
  }
  if (state.selected) clearSelection();
}

function cacheDom() {
  const ids = [
    'graph-summary-chip',
    'theme-toggle',
    'graph-search-form',
    'graph-search-input',
    'graph-search-btn',
    'graph-label-filter',
    'graph-hops-select',
    'graph-search-status',
    'graph-search-results',
    'edge-type-filters',
    'edge-filter-reset',
    'node-label-legend',
    'graph-overview-note',
    'graph-focus-label',
    'graph-status',
    'graph-truncated-note',
    'zoom-out-btn',
    'zoom-in-btn',
    'zoom-reset-btn',
    'graph-expand-btn',
    'graph-canvas',
    'graph-canvas-wrap',
    'graph-empty',
    'graph-edge-legend',
    'detail-title',
    'detail-clear-btn',
    'graph-detail-body',
    'graph-toast',
    'sr-announcer',
  ];
  for (const id of ids) {
    const camel = id.replace(/-([a-z])/g, (_match, letter) => letter.toUpperCase());
    dom[camel] = document.getElementById(id);
  }
  dom.summaryChip = dom.graphSummaryChip;
  dom.searchForm = dom.graphSearchForm;
  dom.searchInput = dom.graphSearchInput;
  dom.searchBtn = dom.graphSearchBtn;
  dom.labelFilter = dom.graphLabelFilter;
  dom.hopsSelect = dom.graphHopsSelect;
  dom.searchStatus = dom.graphSearchStatus;
  dom.searchResults = dom.graphSearchResults;
  dom.edgeTypeFilters = dom.edgeTypeFilters;
  dom.edgeFilterReset = dom.edgeFilterReset;
  dom.labelLegend = dom.nodeLabelLegend;
  dom.overviewNote = dom.graphOverviewNote;
  dom.focusLabel = dom.graphFocusLabel;
  dom.status = dom.graphStatus;
  dom.truncatedNote = dom.graphTruncatedNote;
  dom.canvas = dom.graphCanvas;
  dom.canvasWrap = dom.graphCanvasWrap;
  dom.empty = dom.graphEmpty;
  dom.edgeLegend = dom.graphEdgeLegend;
  dom.detailTitle = dom.detailTitle;
  dom.detailClearBtn = dom.detailClearBtn;
  dom.detailBody = dom.graphDetailBody;
  dom.toast = dom.graphToast;
  dom.srAnnouncer = dom.srAnnouncer;
  dom.themeToggle = dom.themeToggle;
  dom.expandBtn = dom.graphExpandBtn;
  dom.zoomOutBtn = dom.zoomOutBtn;
  dom.zoomInBtn = dom.zoomInBtn;
  dom.zoomResetBtn = dom.zoomResetBtn;
}

function bindEvents() {
  if (dom.themeToggle) dom.themeToggle.addEventListener('click', toggleTheme);
  if (dom.searchForm) {
    dom.searchForm.addEventListener('submit', (event) => {
      event.preventDefault();
      const query = dom.searchInput ? dom.searchInput.value.trim() : '';
      const label = dom.labelFilter ? dom.labelFilter.value : '';
      runSearch(query, { label, autoLoadExact: true });
    });
  }
  if (dom.labelFilter) {
    dom.labelFilter.addEventListener('change', () => {
      runSearch(dom.searchInput ? dom.searchInput.value.trim() : '', {
        label: dom.labelFilter.value,
      });
    });
  }
  if (dom.edgeFilterReset) {
    dom.edgeFilterReset.addEventListener('click', enableAllEdgeTypes);
  }
  if (dom.expandBtn) dom.expandBtn.addEventListener('click', handleExpandSelected);
  if (dom.detailClearBtn) dom.detailClearBtn.addEventListener('click', clearSelection);
  if (dom.zoomOutBtn) dom.zoomOutBtn.addEventListener('click', () => zoomCenter(0.8));
  if (dom.zoomInBtn) dom.zoomInBtn.addEventListener('click', () => zoomCenter(1.25));
  if (dom.zoomResetBtn) dom.zoomResetBtn.addEventListener('click', fitView);
  if (dom.canvas) {
    dom.canvas.addEventListener('pointerdown', handlePointerDown);
    dom.canvas.addEventListener('pointermove', handlePointerMove);
    dom.canvas.addEventListener('pointerup', handlePointerUp);
    dom.canvas.addEventListener('pointercancel', handlePointerCancel);
    dom.canvas.addEventListener('pointerleave', () => {
      if (!state.drag) {
        state.hovered = null;
        dom.canvas.classList.remove('is-over-node');
        draw();
      }
    });
    dom.canvas.addEventListener('dblclick', handleDoubleClick);
    dom.canvas.addEventListener('wheel', handleWheel, { passive: false });
    dom.canvas.addEventListener('keydown', (event) => {
      if (event.key === '+' || event.key === '=') {
        event.preventDefault();
        zoomCenter(1.25);
      } else if (event.key === '-' || event.key === '_') {
        event.preventDefault();
        zoomCenter(0.8);
      } else if (event.key === '0') {
        event.preventDefault();
        fitView();
      }
    });
  }
  document.addEventListener('keydown', handleDocumentKeydown);
  window.addEventListener('resize', resizeCanvas);
}

async function init() {
  cacheDom();
  initTheme();
  initTextSize();
  bindEvents();
  resizeCanvas();
  if (typeof window.ResizeObserver === 'function' && dom.canvasWrap) {
    state.resizeObserver = new window.ResizeObserver(() => resizeCanvas());
    state.resizeObserver.observe(dom.canvasWrap);
  }
  renderDetail();
  try {
    await loadOverview();
  } catch (err) {
    const message = errorMessage(err);
    setSearchStatus(message, true);
    setGraphStatus(message, true);
    toast(message);
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => {
    init();
  });
} else {
  init();
}
