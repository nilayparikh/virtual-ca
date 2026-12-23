/* Virtual CA — local web UI (zero-build ES module, no dependencies).
   All model/document text is rendered through DOM text nodes; markdown
   rendering is intentionally minimal and safe (no raw HTML, http(s)-only
   links). LaTeX math is rendered to sanitized MathML with the bundled
   KaTeX script. Model reasoning is shown as plain text only. */

const STORAGE_KEYS = {
  session: 'virtual-ca.session.v1',
  toggles: 'virtual-ca.toggles.v1',
  theme: 'virtual-ca.theme.v1',
  textSize: 'virtual-ca.textSize.v1',
};

const SAVED_SESSIONS_KEY = 'virtual-ca.savedSessions.v2';
const LEGACY_SAVED_SESSIONS_KEY = 'virtual-ca.savedSessions.v1';
const SAVED_SESSIONS_VERSION = 2;
const LEGACY_SAVED_SESSIONS_VERSION = 1;
const SAVED_SESSION_LIMITS = {
  maxSessions: 30,
  maxTotalChars: 1500000,
  maxTitleChars: 120,
  maxQuestionChars: 8000,
  maxAnswerChars: 250000,
  maxTurnsPerSession: 200,
  maxCitedUids: 64,
  maxUidChars: 200,
};

const TEXT_SIZE_LEVELS = ['xs', 'sm', 'md', 'lg', 'xl'];
const DEFAULT_TEXT_SIZE = 'md';

const TOGGLE_DEFAULTS = {
  streaming: true,
  thinking: false,
  trace: true,
  sources: true,
  session: true,
  raw_events: false,
};

const TOGGLE_KEYS = Object.keys(TOGGLE_DEFAULTS);
const SESSION_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const STATUTE_CODE_RE = /^[A-Z0-9][A-Z0-9_-]{0,31}$/;

// Mirrors virtual_ca.serving.attachments limits (server re-validates).
const ATTACHMENT_LIMITS = {
  maxCount: 4,
  nameChars: 120,
  maxTextChars: 20000,
  maxTotalTextChars: 40000,
  maxImageBytes: 4 * 1024 * 1024,
  maxTotalImageBytes: 8 * 1024 * 1024,
};
const TEXT_ATTACHMENT_EXTENSIONS = {
  txt: 'text/plain',
  md: 'text/markdown',
  markdown: 'text/markdown',
  csv: 'text/csv',
  tsv: 'text/tab-separated-values',
  json: 'application/json',
  log: 'text/plain',
  xml: 'application/xml',
  yaml: 'application/yaml',
  yml: 'application/yaml',
};
const IMAGE_ATTACHMENT_EXTENSIONS = {
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  webp: 'image/webp',
  gif: 'image/gif',
};
const TEXT_ATTACHMENT_MEDIA_TYPES = new Set(Object.values(TEXT_ATTACHMENT_EXTENSIONS));
const IMAGE_ATTACHMENT_MEDIA_TYPES = new Set(Object.values(IMAGE_ATTACHMENT_EXTENSIONS));
const SVG_NS = 'http://www.w3.org/2000/svg';
const SVG_ICON_SHAPES = {
  copy: [
    ['rect', { x: '9', y: '9', width: '13', height: '13', rx: '2', ry: '2' }],
    ['path', { d: 'M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1' }],
  ],
  check: [['polyline', { points: '20 6 9 17 4 12' }]],
  download: [
    ['path', { d: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4' }],
    ['polyline', { points: '7 10 12 15 17 10' }],
    ['line', { x1: '12', y1: '15', x2: '12', y2: '3' }],
  ],
};

const STAGE_LABELS = {
  retrieval: 'Retrieving context',
  answering: 'Composing grounded answer',
  verification: 'Verifying citations',
  repair: 'Repairing answer',
  memory: 'Updating session memory',
};

const RESET_REASONS = {
  tool_call: 'tool call requested',
  retry: 'empty response retry',
  reconcile: 'draft reconciled to authoritative response',
  repair: 'verifier requested repair',
};

const STAT_ORDER = [
  ['documents', 'Documents', true],
  ['chunks', 'Chunks', true],
  ['sections', 'Sections', true],
  ['rules', 'Rules', true],
  ['forms', 'Forms', true],
  ['schedules', 'Schedules', true],
  ['vectors', 'Vectors', false],
  ['nodes', 'Graph nodes', false],
  ['edges', 'Graph edges', false],
  ['subsections', 'Subsections', false],
  ['provisos', 'Provisos', false],
  ['explanations', 'Explanations', false],
  ['table_facts', 'Table facts', false],
  ['memory_notes', 'Memory notes', false],
  ['concepts', 'Concepts', false],
];

const DEFAULT_THINKING_LEVELS = [
  { level: 'low', label: 'Low', reasoning_effort: 'low' },
  { level: 'mid', label: 'Mid', reasoning_effort: 'high' },
  { level: 'high', label: 'High', reasoning_effort: 'max' },
];

const DEFAULT_CAPABILITIES = {
  app: 'virtual-ca',
  version: '?',
  llm_enabled: false,
  llm_model: '',
  streaming: true,
  thinking_allowed: false,
  thinking_levels: DEFAULT_THINKING_LEVELS,
  defaults: {
    mode: 'ask',
    stream: true,
    thinking: false,
    thinking_level: 'low',
    max_tool_calls: 4,
    top_k: 8,
    statute_code: null,
  },
  limits: {
    message_chars: 8000,
    top_k: 50,
    max_body_bytes: 65536,
    heartbeat_seconds: 15,
    context_window_tokens: 262144,
  },
  toggles: TOGGLE_KEYS.slice(),
};

const TAB_ORDER = ['trace', 'sources', 'session', 'thinking', 'raw_events'];

const state = {
  caps: null,
  sessionId: null,
  sessionState: null,
  savedSessions: [],
  savedSelectKey: '',
  sessionLoadSeq: 0,
  stats: null,
  statsError: null,
  toggles: { ...TOGGLE_DEFAULTS },
  theme: 'light',
  textSize: DEFAULT_TEXT_SIZE,
  ready: false,
  activeTurn: null,
  selectedTurn: null,
  activeTab: 'trace',
  turns: [],
  memoSeq: 0,
  resetting: false,
  sending: false,
  pendingAttachments: [],
  attachmentSeq: 0,
  toastTimer: 0,
};

const dom = {};

// ------------------------------------------------------------------ helpers

function readStoredJSON(key, fallback) {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    return parsed ?? fallback;
  } catch (_err) {
    return fallback;
  }
}

function writeStoredJSON(key, value) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch (_err) {
    /* storage may be unavailable (private mode) */
  }
}

function tryWriteStoredText(key, text) {
  try {
    window.localStorage.setItem(key, text);
    return { ok: true };
  } catch (err) {
    return { ok: false, error: err };
  }
}

function writeStoredString(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch (_err) {
    /* ignore */
  }
}

function readStoredString(key) {
  try {
    return window.localStorage.getItem(key);
  } catch (_err) {
    return null;
  }
}

function removeStored(key) {
  try {
    window.localStorage.removeItem(key);
  } catch (_err) {
    /* ignore */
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
      else if (typeof value === 'function' && key.startsWith('on')) {
        const eventName = key.slice(2).toLowerCase();
        node.addEventListener(eventName, value);
      } else {
        node.setAttribute(key, value === true ? '' : String(value));
      }
    }
  }
  appendChildren(node, children);
  return node;
}

function clearNode(node) {
  if (node) node.replaceChildren();
}

function svgIcon(name) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', '16');
  svg.setAttribute('height', '16');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('class', `icon icon-${name}`);
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  for (const [tag, attrs] of SVG_ICON_SHAPES[name] || []) {
    const shape = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs)) shape.setAttribute(key, value);
    svg.appendChild(shape);
  }
  return svg;
}

function formatNumber(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return '0';
  return num.toLocaleString('en-US');
}

function formatMs(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
  const ms = Number(value);
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${Math.round(ms)} ms`;
}

function capabilityThinkingLevels() {
  const caps = state.caps;
  const source = caps && Array.isArray(caps.thinking_levels) ? caps.thinking_levels : [];
  const levels = [];
  for (const entry of source) {
    if (!entry || typeof entry !== 'object') continue;
    const level = String(entry.level || '').trim().toLowerCase();
    if (!['low', 'mid', 'high'].includes(level)) continue;
    const effort = String(entry.reasoning_effort || '').trim().toLowerCase();
    levels.push({
      level,
      label: String(entry.label || level.charAt(0).toUpperCase() + level.slice(1)),
      reasoning_effort: effort,
    });
  }
  return levels.length ? levels : DEFAULT_THINKING_LEVELS.slice();
}

function thinkingLevelOption(level) {
  return capabilityThinkingLevels().find((entry) => entry.level === level) || null;
}

function defaultThinkingLevel() {
  const caps = state.caps;
  const defaults = caps && caps.defaults ? caps.defaults : DEFAULT_CAPABILITIES.defaults;
  const preferred = String(defaults.thinking_level || 'low').toLowerCase();
  if (thinkingLevelOption(preferred)) return preferred;
  return capabilityThinkingLevels()[0].level;
}

function thinkingLevelSummary(level, effort) {
  const info = level ? thinkingLevelOption(level) : null;
  const label = info ? info.label : level ? String(level) : '';
  const effectiveEffort = effort || (info ? info.reasoning_effort : '');
  const parts = [];
  if (label) parts.push(label);
  if (effectiveEffort) parts.push(`effort ${effectiveEffort}`);
  return parts.join(' · ');
}

function renderThinkingLevelOptions() {
  if (!dom.budgetSelect) return;
  const levels = capabilityThinkingLevels();
  const options = levels.map((info) => {
    const option = document.createElement('option');
    option.value = info.level;
    option.textContent = info.label;
    option.title = info.reasoning_effort
      ? `${info.label}: gateway reasoning_effort ${info.reasoning_effort}`
      : info.label;
    return option;
  });
  dom.budgetSelect.replaceChildren(...options);
  dom.budgetSelect.value = defaultThinkingLevel();
}

function selectedThinkingLevel() {
  const value = dom.budgetSelect ? String(dom.budgetSelect.value || '').toLowerCase() : '';
  if (thinkingLevelOption(value)) return value;
  return defaultThinkingLevel();
}

function normalizeUsage(raw) {
  const usage = raw && typeof raw === 'object' ? raw : {};
  const prompt = Number(usage.prompt_tokens);
  const completion = Number(usage.completion_tokens);
  const cached = Number(usage.cached_tokens);
  const total = Number(usage.total_tokens);
  const calls = Number(usage.llm_calls);
  const promptTokens = Number.isFinite(prompt) ? prompt : 0;
  const completionTokens = Number.isFinite(completion) ? completion : 0;
  return {
    prompt_tokens: promptTokens,
    completion_tokens: completionTokens,
    total_tokens: Number.isFinite(total) ? total : promptTokens + completionTokens,
    cached_tokens: Number.isFinite(cached) ? cached : 0,
    llm_calls: Number.isFinite(calls) ? calls : undefined,
  };
}

function usageTotals(turn) {
  if (!turn || turn.restored) return null;
  const trace = turn.traceData || {};
  if (trace.usage && typeof trace.usage === 'object') {
    return normalizeUsage(trace.usage);
  }
  const calls = Array.isArray(turn.llmCalls) ? turn.llmCalls : [];
  if (!calls.length) return null;
  let promptTokens = 0;
  let completionTokens = 0;
  let cachedTokens = 0;
  calls.forEach((call) => {
    const usage = normalizeUsage(call && call.usage);
    promptTokens += usage.prompt_tokens;
    completionTokens += usage.completion_tokens;
    cachedTokens += usage.cached_tokens;
  });
  return {
    prompt_tokens: promptTokens,
    completion_tokens: completionTokens,
    total_tokens: promptTokens + completionTokens,
    cached_tokens: cachedTokens,
    llm_calls: calls.length,
  };
}

function modelForTurn(turn) {
  const fallback = (state.caps && state.caps.llm_model) || '';
  if (!turn) return fallback;
  const trace = turn.traceData || {};
  if (trace.model) return String(trace.model);
  const traceCalls = Array.isArray(trace.llm_calls) ? trace.llm_calls : [];
  for (let index = traceCalls.length - 1; index >= 0; index -= 1) {
    if (traceCalls[index] && traceCalls[index].model) return String(traceCalls[index].model);
  }
  if (turn.answer && turn.answer.trace && turn.answer.trace.model) {
    return String(turn.answer.trace.model);
  }
  const liveCalls = Array.isArray(turn.llmCalls) ? turn.llmCalls : [];
  for (let index = liveCalls.length - 1; index >= 0; index -= 1) {
    if (liveCalls[index] && liveCalls[index].model) return String(liveCalls[index].model);
  }
  return fallback;
}

function formatClock(ts) {
  if (!ts) return '';
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return '';
  const pad = (n, len = 2) => String(n).padStart(len, '0');
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}

function shortDate(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function prettyJson(value) {
  try {
    return JSON.stringify(value, null, 2);
  } catch (_err) {
    return String(value);
  }
}

function truncate(text, max = 160) {
  const value = String(text ?? '');
  if (value.length <= max) return value;
  return `${value.slice(0, max - 1)}…`;
}

function sleep(ms) {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms);
  });
}

function announce(message) {
  if (!dom.srAnnouncer) return;
  dom.srAnnouncer.textContent = '';
  window.setTimeout(() => {
    dom.srAnnouncer.textContent = message;
  }, 20);
}

function toast(message, duration = 3400) {
  if (!dom.toast) return;
  dom.toast.textContent = message;
  dom.toast.hidden = false;
  if (state.toastTimer) window.clearTimeout(state.toastTimer);
  state.toastTimer = window.setTimeout(() => {
    dom.toast.hidden = true;
    state.toastTimer = 0;
  }, duration);
}

async function copyTextToClipboard(text) {
  const value = String(text ?? '');
  if (!value) throw new Error('Nothing to copy');
  if (
    typeof navigator !== 'undefined' &&
    navigator.clipboard &&
    typeof navigator.clipboard.writeText === 'function'
  ) {
    try {
      await navigator.clipboard.writeText(value);
      return;
    } catch (_err) {
      /* fall back to the legacy selection path below */
    }
  }
  if (typeof document.execCommand !== 'function') {
    throw new Error('Clipboard access is unavailable');
  }
  const proxy = document.createElement('textarea');
  proxy.className = 'clipboard-proxy';
  proxy.value = value;
  proxy.setAttribute('readonly', '');
  proxy.setAttribute('aria-hidden', 'true');
  proxy.tabIndex = -1;
  const active = document.activeElement;
  const previousFocus = active && typeof active.focus === 'function' ? active : null;
  const selection = typeof document.getSelection === 'function' ? document.getSelection() : null;
  const previousRange = selection && selection.rangeCount > 0 ? selection.getRangeAt(0) : null;
  document.body.appendChild(proxy);
  let copied = false;
  try {
    proxy.focus({ preventScroll: true });
    proxy.select();
    proxy.setSelectionRange(0, value.length);
    copied = Boolean(document.execCommand('copy'));
  } catch (_err) {
    copied = false;
  }
  proxy.remove();
  if (selection) {
    selection.removeAllRanges();
    if (previousRange) selection.addRange(previousRange);
  }
  if (previousFocus) previousFocus.focus({ preventScroll: true });
  if (!copied) throw new Error('Clipboard access was denied');
}

function markCopiedButton(button) {
  if (!button) return;
  const label = button.querySelector('.memo-action-label');
  if (label && button.dataset.copyLabel === undefined) {
    button.dataset.copyLabel = label.textContent || '';
  }
  if (button.dataset.copyAria === undefined) {
    button.dataset.copyAria = button.getAttribute('aria-label') || '';
  }
  if (button.dataset.copyTitle === undefined) {
    button.dataset.copyTitle = button.getAttribute('title') || '';
  }
  if (label) label.textContent = 'Copied';
  button.classList.add('is-copied');
  button.setAttribute('aria-label', 'Copied to clipboard');
  if (button.dataset.copyTitle) button.setAttribute('title', 'Copied to clipboard');
  if (button._copyResetTimer) window.clearTimeout(button._copyResetTimer);
  button._copyResetTimer = window.setTimeout(() => {
    button._copyResetTimer = 0;
    if (!button.isConnected) return;
    button.classList.remove('is-copied');
    if (label && button.dataset.copyLabel !== undefined) {
      label.textContent = button.dataset.copyLabel;
    }
    if (button.dataset.copyAria) button.setAttribute('aria-label', button.dataset.copyAria);
    if (button.dataset.copyTitle) button.setAttribute('title', button.dataset.copyTitle);
  }, 1800);
}

async function copyTextWithFeedback(text, button, options = {}) {
  const value = String(text ?? '');
  if (!value.trim()) {
    toast(options.emptyMessage || 'Nothing to copy.');
    return false;
  }
  try {
    await copyTextToClipboard(value);
    markCopiedButton(button);
    const message = options.successMessage || 'Copied to clipboard.';
    toast(message);
    announce(options.announceMessage || message);
    return true;
  } catch (err) {
    const reason =
      err && err.message ? String(err.message).replace(/\.$/, '') : 'clipboard unavailable';
    toast(`Copy failed: ${reason}.`);
    return false;
  }
}

function downloadTextFile(filename, content) {
  if (
    typeof URL === 'undefined' ||
    typeof URL.createObjectURL !== 'function' ||
    typeof URL.revokeObjectURL !== 'function'
  ) {
    throw new Error('File download is not supported in this browser');
  }
  const blob = new Blob([String(content ?? '')], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.rel = 'noopener';
  link.className = 'clipboard-proxy';
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

function friendlyError(err) {
  if (err instanceof TypeError) {
    return 'Could not reach the local server. Is `virtual-ca ui` still running?';
  }
  return err && err.message ? err.message : String(err);
}

async function readErrorResponse(resp) {
  let detail = '';
  try {
    const data = await resp.json();
    detail = data && data.detail !== undefined ? data.detail : data;
  } catch (_err) {
    try {
      detail = await resp.text();
    } catch (_err2) {
      detail = '';
    }
  }
  if (Array.isArray(detail)) {
    detail = detail
      .map((item) => {
        if (item && typeof item === 'object') {
          const loc = Array.isArray(item.loc)
            ? item.loc.filter((part) => part !== 'body').join('.')
            : '';
          const msg = item.msg || 'invalid value';
          return loc ? `${loc}: ${msg}` : msg;
        }
        return String(item);
      })
      .join('; ');
  } else if (detail && typeof detail === 'object') {
    detail = JSON.stringify(detail);
  }
  const text = String(detail || '').trim();
  if (resp.status === 409) {
    return text || 'This session is already processing a turn. Wait for it to finish or stop it first.';
  }
  if (resp.status === 413) {
    return text || 'The request body is too large.';
  }
  if (resp.status === 422) {
    return text ? `Validation failed: ${text}` : 'Validation failed.';
  }
  if (resp.status === 403) {
    return text || 'Cross-origin requests are not allowed.';
  }
  return text ? `HTTP ${resp.status}: ${text}` : `HTTP ${resp.status}`;
}

async function fetchJSON(url, options) {
  const resp = await fetch(url, options);
  if (!resp.ok) {
    throw new Error(await readErrorResponse(resp));
  }
  return resp.json();
}

// ------------------------------------------------------- attachments (Ask)

function sanitizeAttachmentName(name, fallback = 'attachment') {
  const base = String(name || '').replace(/\\/g, '/').split('/').pop() || '';
  const cleaned = base
    .replace(/[\u0000-\u001f\u007f]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  const limited = cleaned.slice(0, ATTACHMENT_LIMITS.nameChars).trim();
  return limited || fallback;
}

function formatFileSize(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value < 0) return '';
  if (value >= 1024 * 1024) {
    const mb = value / (1024 * 1024);
    return `${mb >= 10 ? Math.round(mb) : mb.toFixed(1)} MB`;
  }
  if (value >= 1024) return `${Math.round(value / 1024)} KB`;
  return `${Math.round(value)} B`;
}

function classifyAttachmentFile(file) {
  const rawName = String((file && file.name) || '');
  const dot = rawName.lastIndexOf('.');
  const ext = dot >= 0 ? rawName.slice(dot + 1).toLowerCase() : '';
  if (Object.prototype.hasOwnProperty.call(IMAGE_ATTACHMENT_EXTENSIONS, ext)) {
    return { kind: 'image', mediaType: IMAGE_ATTACHMENT_EXTENSIONS[ext] };
  }
  if (Object.prototype.hasOwnProperty.call(TEXT_ATTACHMENT_EXTENSIONS, ext)) {
    return { kind: 'text', mediaType: TEXT_ATTACHMENT_EXTENSIONS[ext] };
  }
  const browserType = String((file && file.type) || '')
    .split(';')[0]
    .trim()
    .toLowerCase();
  if (IMAGE_ATTACHMENT_MEDIA_TYPES.has(browserType)) {
    return { kind: 'image', mediaType: browserType };
  }
  if (TEXT_ATTACHMENT_MEDIA_TYPES.has(browserType)) {
    return { kind: 'text', mediaType: browserType };
  }
  return null;
}

function renderPendingAttachments() {
  if (!dom.attachmentList) return;
  clearNode(dom.attachmentList);
  state.pendingAttachments.forEach((entry) => {
    const remove = h('button', {
      type: 'button',
      class: 'attachment-chip-remove',
      text: '\u00d7',
      'aria-label': `Remove attachment ${entry.name}`,
      title: `Remove ${entry.name}`,
      onClick: () => removePendingAttachment(entry.id),
    });
    dom.attachmentList.appendChild(
      h(
        'div',
        { class: 'attachment-chip', role: 'listitem' },
        h('span', {
          class: 'attachment-chip-kind',
          text: entry.kind === 'image' ? 'Image' : 'Text',
        }),
        h('span', { class: 'attachment-chip-name', text: entry.name, title: entry.name }),
        h('span', { class: 'attachment-chip-size', text: formatFileSize(entry.size) }),
        remove
      )
    );
  });
}

function updateAttachmentVisibility() {
  if (!dom.attachmentBar) return;
  const mode = dom.modeSelect ? dom.modeSelect.value : 'ask';
  const enabled = Boolean(state.caps && state.caps.llm_enabled);
  const show = mode === 'ask' && enabled;
  dom.attachmentBar.hidden = !show;
  const busy = Boolean(state.activeTurn) || state.resetting || state.sending || !state.ready;
  if (dom.attachBtn) dom.attachBtn.disabled = busy;
  if (dom.attachmentInput) dom.attachmentInput.disabled = busy || !show;
}

function removePendingAttachment(id) {
  const before = state.pendingAttachments.length;
  state.pendingAttachments = state.pendingAttachments.filter((entry) => entry.id !== id);
  if (state.pendingAttachments.length === before) return;
  renderPendingAttachments();
  updateComposerState();
  announce('Attachment removed.');
}

function addPendingFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  if (state.activeTurn || state.resetting || state.sending) {
    toast('Wait for the current turn to finish before adding attachments.');
    return;
  }
  if (!(dom.modeSelect && dom.modeSelect.value === 'ask')) {
    toast('Attachments are supported in Ask mode only.');
    return;
  }
  if (!(state.caps && state.caps.llm_enabled)) {
    toast('Attachments require Ask mode with the LLM enabled.');
    return;
  }
  let rejected = false;
  let added = 0;
  for (const file of files) {
    if (state.pendingAttachments.length >= ATTACHMENT_LIMITS.maxCount) {
      toast(`At most ${ATTACHMENT_LIMITS.maxCount} attachments are allowed per question.`);
      rejected = true;
      break;
    }
    const classified = classifyAttachmentFile(file);
    if (!classified) {
      const name = sanitizeAttachmentName(file && file.name, 'file');
      toast(
        `Unsupported file type for ${name}. Attach plain text (.txt, .md, .csv, .json, .log, .xml, .yaml) or PNG, JPEG, WebP or GIF images.`
      );
      rejected = true;
      continue;
    }
    const name = sanitizeAttachmentName(
      file && file.name,
      classified.kind === 'image' ? 'image' : 'attachment'
    );
    const size = Number(file && file.size) || 0;
    if (size <= 0) {
      toast(`${name} is empty.`);
      rejected = true;
      continue;
    }
    if (classified.kind === 'image' && size > ATTACHMENT_LIMITS.maxImageBytes) {
      toast(`${name} exceeds the 4 MB image limit.`);
      rejected = true;
      continue;
    }
    if (classified.kind === 'text' && size > ATTACHMENT_LIMITS.maxTextChars * 4) {
      toast(`${name} exceeds the 20,000 character limit.`);
      rejected = true;
      continue;
    }
    if (classified.kind === 'image') {
      const existing = state.pendingAttachments
        .filter((entry) => entry.kind === 'image')
        .reduce((sum, entry) => sum + entry.size, 0);
      if (existing + size > ATTACHMENT_LIMITS.maxTotalImageBytes) {
        toast('Total image attachments exceed the 8 MB limit.');
        rejected = true;
        continue;
      }
    }
    state.attachmentSeq += 1;
    state.pendingAttachments.push({
      id: `att-${Date.now()}-${state.attachmentSeq}`,
      file,
      name,
      kind: classified.kind,
      mediaType: classified.mediaType,
      size,
    });
    added += 1;
  }
  renderPendingAttachments();
  updateAttachmentVisibility();
  updateComposerState();
  if (added) {
    announce(`${added} attachment${added === 1 ? '' : 's'} added.`);
  }
}

function clearPendingAttachments() {
  if (!state.pendingAttachments.length) return;
  state.pendingAttachments = [];
  renderPendingAttachments();
  updateAttachmentVisibility();
  updateComposerState();
}

function readFileWithReader(file, method) {
  return new Promise((resolve, reject) => {
    const name = sanitizeAttachmentName(file && file.name, 'file');
    const reader = new FileReader();
    reader.onerror = () => reject(new Error(`Could not read ${name}.`));
    reader.onload = () => resolve(String(reader.result ?? ''));
    try {
      reader[method](file);
    } catch (_err) {
      reject(new Error(`Could not read ${name}.`));
    }
  });
}

function readFileAsText(file) {
  return readFileWithReader(file, 'readAsText');
}

function readFileAsDataURL(file) {
  return readFileWithReader(file, 'readAsDataURL');
}

async function prepareAttachmentPayloads(entries) {
  const payloads = [];
  let totalTextChars = 0;
  let totalImageBytes = 0;
  for (const entry of entries) {
    if (entry.kind === 'image') {
      if (entry.file.size > ATTACHMENT_LIMITS.maxImageBytes) {
        throw new Error(`${entry.name} exceeds the 4 MB image limit.`);
      }
      totalImageBytes += entry.file.size;
      if (totalImageBytes > ATTACHMENT_LIMITS.maxTotalImageBytes) {
        throw new Error('Total image attachments exceed the 8 MB limit.');
      }
      const dataUrl = await readFileAsDataURL(entry.file);
      const marker = ';base64,';
      const index = dataUrl.indexOf(marker);
      if (index < 0) throw new Error(`Could not encode image ${entry.name}.`);
      const content = dataUrl.slice(index + marker.length);
      if (!content) throw new Error(`Image ${entry.name} is empty.`);
      payloads.push({
        name: entry.name,
        kind: 'image',
        media_type: entry.mediaType,
        content,
      });
    } else {
      const content = await readFileAsText(entry.file);
      if (!content.trim()) throw new Error(`Text attachment ${entry.name} is empty.`);
      if (content.includes('\u0000')) {
        throw new Error(`Text attachment ${entry.name} contains unsupported NUL characters.`);
      }
      if (content.length > ATTACHMENT_LIMITS.maxTextChars) {
        throw new Error(`Text attachment ${entry.name} exceeds the 20,000 character limit.`);
      }
      totalTextChars += content.length;
      if (totalTextChars > ATTACHMENT_LIMITS.maxTotalTextChars) {
        throw new Error('Total text attachment content exceeds the 40,000 character limit.');
      }
      payloads.push({
        name: entry.name,
        kind: 'text',
        media_type: entry.mediaType,
        content,
      });
    }
  }
  return payloads;
}

// -------------------------------------------------------------- DOM caching

function cacheDom() {
  dom.capBadges = document.getElementById('cap-badges');
  dom.statsToggle = document.getElementById('stats-toggle');
  dom.featuresToggle = document.getElementById('features-toggle');
  dom.themeToggle = document.getElementById('theme-toggle');
  dom.statsPanel = document.getElementById('stats-panel');
  dom.featuresPanel = document.getElementById('features-panel');
  dom.statsGrid = document.getElementById('stats-grid');
  dom.statsNote = document.getElementById('stats-note');
  dom.thinkingGateCopy = document.getElementById('thinking-gate-copy');
  dom.sessionId = document.getElementById('session-id');
  dom.saveSession = document.getElementById('save-session');
  dom.savedSessionsSelect = document.getElementById('saved-sessions-select');
  dom.deleteSavedSession = document.getElementById('delete-saved-session');
  dom.newSession = document.getElementById('new-session');
  dom.resetSession = document.getElementById('reset-session');
  dom.inspectorToggle = document.getElementById('inspector-toggle');
  dom.inspectorClose = document.getElementById('inspector-close');
  dom.inspector = document.getElementById('inspector');
  dom.inspectorBackdrop = document.getElementById('inspector-backdrop');
  dom.inspectorBody = document.getElementById('inspector-body');
  dom.messages = document.getElementById('messages');
  dom.emptyState = document.getElementById('empty-state');
  dom.sessionBanner = document.getElementById('session-banner');
  dom.composer = document.getElementById('composer');
  dom.modeSelect = document.getElementById('mode-select');
  dom.budgetSelect = document.getElementById('budget-select');
  dom.maxToolCallsInput = document.getElementById('max-tool-calls-input');
  dom.statuteInput = document.getElementById('statute-input');
  dom.topkInput = document.getElementById('topk-input');
  dom.attachmentBar = document.getElementById('attachment-bar');
  dom.attachBtn = document.getElementById('attach-btn');
  dom.attachmentInput = document.getElementById('attachment-input');
  dom.attachmentList = document.getElementById('attachment-list');
  dom.attachmentNote = document.getElementById('attachment-note');
  dom.composerInput = document.getElementById('composer-input');
  dom.sendBtn = document.getElementById('send-btn');
  dom.stopBtn = document.getElementById('stop-btn');
  dom.composerStatus = document.getElementById('composer-status');
  dom.modelNote = document.getElementById('model-note');
  dom.thinkingGateNote = document.getElementById('thinking-gate-note');
  dom.srAnnouncer = document.getElementById('sr-announcer');
  dom.toast = document.getElementById('toast');
  dom.textSizeButtons = Array.from(document.querySelectorAll('.text-size-btn'));

  dom.toggleInputs = {};
  dom.toggleFields = {};
  document.querySelectorAll('[data-toggle]').forEach((input) => {
    const key = input.dataset.toggle;
    dom.toggleInputs[key] = input;
    dom.toggleFields[key] = input.closest('.switch-field');
  });

  dom.tabButtons = {};
  document.querySelectorAll('.inspector-tabs [role="tab"]').forEach((button) => {
    dom.tabButtons[button.dataset.panel] = button;
  });

  dom.panels = {};
  document.querySelectorAll('#inspector-body .panel').forEach((panel) => {
    dom.panels[panel.dataset.panel] = panel;
  });

  dom.inspectorEmpty = h('p', {
    id: 'inspector-empty',
    class: 'panel-placeholder',
    hidden: true,
  });
  dom.inspectorBody.appendChild(dom.inspectorEmpty);
  dom.promptChips = Array.from(document.querySelectorAll('.prompt-chip'));
}

// -------------------------------------------------------------------- theme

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
}

function initTheme() {
  const stored = readStoredString(STORAGE_KEYS.theme);
  let initial = stored === 'dark' || stored === 'light' ? stored : null;
  if (!initial) {
    const prefersDark =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-color-scheme: dark)').matches;
    initial = prefersDark ? 'dark' : 'light';
  }
  applyTheme(initial, false);
}

function toggleTheme() {
  applyTheme(state.theme === 'dark' ? 'light' : 'dark', true);
}

// -------------------------------------------------------------- text size

function applyTextSize(level, persist = true) {
  const size = TEXT_SIZE_LEVELS.includes(level) ? level : DEFAULT_TEXT_SIZE;
  state.textSize = size;
  document.documentElement.setAttribute('data-text-size', size);
  if (Array.isArray(dom.textSizeButtons)) {
    dom.textSizeButtons.forEach((button) => {
      const selected = button.dataset.textSize === size;
      button.setAttribute('aria-checked', selected ? 'true' : 'false');
      button.tabIndex = selected ? 0 : -1;
    });
  }
  if (persist) writeStoredString(STORAGE_KEYS.textSize, size);
}

function initTextSize() {
  const stored = readStoredString(STORAGE_KEYS.textSize);
  applyTextSize(TEXT_SIZE_LEVELS.includes(stored) ? stored : DEFAULT_TEXT_SIZE, false);
}

function handleTextSizeKeydown(event, index) {
  let nextIndex = null;
  if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
    nextIndex = (index + 1) % TEXT_SIZE_LEVELS.length;
  } else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
    nextIndex = (index - 1 + TEXT_SIZE_LEVELS.length) % TEXT_SIZE_LEVELS.length;
  } else if (event.key === 'Home') {
    nextIndex = 0;
  } else if (event.key === 'End') {
    nextIndex = TEXT_SIZE_LEVELS.length - 1;
  }
  if (nextIndex === null) return;
  event.preventDefault();
  const nextSize = TEXT_SIZE_LEVELS[nextIndex];
  applyTextSize(nextSize);
  if (dom.textSizeButtons) {
    const target = dom.textSizeButtons.find((button) => button.dataset.textSize === nextSize);
    if (target) target.focus();
  }
}

// ---------------------------------------------------------------- popovers

function setPopover(name, open) {
  const panel = name === 'stats' ? dom.statsPanel : dom.featuresPanel;
  const toggle = name === 'stats' ? dom.statsToggle : dom.featuresToggle;
  if (!panel || !toggle) return;
  panel.hidden = !open;
  toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open && name === 'stats') loadStats();
}

function closePopovers() {
  setPopover('stats', false);
  setPopover('features', false);
}

function togglePopover(name) {
  const panel = name === 'stats' ? dom.statsPanel : dom.featuresPanel;
  const isOpen = panel && !panel.hidden;
  closePopovers();
  if (!isOpen) setPopover(name, true);
}

// ------------------------------------------------------------------- stats

async function loadStats(options = {}) {
  if (!options.silent) {
    dom.statsGrid.replaceChildren(h('p', { class: 'placeholder', text: 'Reading local KB counts…' }));
  }
  try {
    const data = await fetchJSON('/api/stats');
    state.stats = data.stats || {};
    state.statsError = null;
  } catch (err) {
    state.statsError = friendlyError(err);
  }
  renderStats();
}

function renderStats() {
  if (!dom.statsGrid) return;
  if (state.statsError) {
    dom.statsGrid.replaceChildren(h('p', { class: 'placeholder', text: state.statsError }));
    dom.statsNote.textContent = '';
    return;
  }
  if (!state.stats) return;
  const cells = STAT_ORDER.map(([key, label, primary]) =>
    h(
      'div',
      { class: `stat-cell${primary ? ' is-primary' : ''}` },
      h('span', { class: 'stat-value', text: formatNumber(state.stats[key] ?? 0) }),
      h('span', { class: 'stat-label', text: label })
    )
  );
  dom.statsGrid.replaceChildren(...cells);
  dom.statsNote.textContent = 'Read from the local embedded KB. Nothing leaves this machine.';
}

// ------------------------------------------------------------ capabilities

function effectiveToggles() {
  const thinkingAllowed = Boolean(state.caps && state.caps.thinking_allowed);
  return {
    streaming: Boolean(state.toggles.streaming),
    thinking: Boolean(state.toggles.thinking) && thinkingAllowed,
    trace: Boolean(state.toggles.trace),
    sources: Boolean(state.toggles.sources),
    session: Boolean(state.toggles.session),
    raw_events: Boolean(state.toggles.raw_events),
  };
}

function featureVisible(name) {
  const toggles = effectiveToggles();
  if (name === 'raw_events') return toggles.raw_events;
  if (name === 'thinking') return toggles.thinking;
  return Boolean(toggles[name]);
}

function applyCapabilities() {
  const caps = state.caps;
  if (!caps) return;
  const maxChars = caps.limits.message_chars || 8000;
  dom.composerInput.maxLength = maxChars;
  dom.topkInput.max = String(caps.limits.top_k || 50);
  if (dom.maxToolCallsInput) {
    const defaultMaxToolCalls = Number(caps.defaults && caps.defaults.max_tool_calls);
    dom.maxToolCallsInput.placeholder = String(
      Number.isFinite(defaultMaxToolCalls) && defaultMaxToolCalls >= 0
        ? defaultMaxToolCalls
        : 4
    );
  }

  const askOption = dom.modeSelect.querySelector('option[value="ask"]');
  if (askOption) {
    askOption.disabled = !caps.llm_enabled;
    askOption.textContent = caps.llm_enabled
      ? 'Ask — grounded & cited'
      : 'Ask — unavailable (LLM disabled)';
  }
  if (!caps.llm_enabled && dom.modeSelect.value === 'ask') {
    dom.modeSelect.value = 'query';
  }

  renderThinkingLevelOptions();

  if (dom.thinkingGateCopy) {
    dom.thinkingGateCopy.textContent = caps.thinking_allowed
      ? 'Thinking is an ephemeral, unverified diagnostic feed. When enabled it streams model reasoning to this page only; it is never stored in the answer, trace, citations, session or exports.'
      : 'Thinking diagnostics are disabled by the server. Restart with --allow-thinking or set WEB_ALLOW_THINKING=true to make the per-turn toggle available.';
  }
  syncToggleInputs();
  renderCapBadges();
  updateComposerHint();
  updateAttachmentVisibility();
  updateTabVisibility();
  renderActivePanel();
}

function renderCapBadges() {
  if (!dom.capBadges || !state.caps) return;
  const caps = state.caps;
  const thinkingAllowed = Boolean(caps.thinking_allowed);
  const thinkingOn = thinkingAllowed && Boolean(state.toggles.thinking);
  const chips = [];
  const modelName = caps.llm_model ? String(caps.llm_model) : '';
  if (modelName) {
    const contextWindow = Number(caps.limits && caps.limits.context_window_tokens);
    const contextTitle =
      Number.isFinite(contextWindow) && contextWindow > 0
        ? ` · context window ${formatNumber(contextWindow)} tokens`
        : '';
    chips.push(
      h(
        'span',
        {
          class: 'cap-chip cap-chip-model',
          title: `Configured LLM model${contextTitle}`,
        },
        `Model ${modelName}`
      )
    );
  }
  chips.push(
    h(
      'span',
      {
        class: 'cap-chip',
        title: caps.llm_enabled
          ? 'LLM gateway is configured; Ask mode produces grounded answers.'
          : 'LLM disabled (LLM_ENABLED=false). Query mode still retrieves context.',
      },
      h('span', { class: `cap-dot ${caps.llm_enabled ? 'ok' : 'off'}` }),
      caps.llm_enabled ? 'LLM on' : 'LLM off'
    )
  );
  chips.push(
    h(
      'span',
      {
        class: 'cap-chip',
        title: 'Server-Sent Events streaming transport over POST /api/chat/stream.',
      },
      h('span', { class: `cap-dot ${caps.streaming ? 'ok' : 'off'}` }),
      'Streaming'
    )
  );
  chips.push(
    h(
      'span',
      {
        class: 'cap-chip',
        title: !thinkingAllowed
          ? 'Server gate off: start with --allow-thinking or WEB_ALLOW_THINKING=true.'
          : thinkingOn
            ? 'Ephemeral, unverified model reasoning will be requested for the next turn.'
            : 'Thinking diagnostics are allowed by the server but toggled off.',
      },
      h('span', {
        class: `cap-dot ${!thinkingAllowed ? 'off' : thinkingOn ? 'ok' : 'warn'}`,
      }),
      !thinkingAllowed ? 'Thinking gated' : thinkingOn ? 'Thinking on' : 'Thinking off'
    )
  );
  chips.push(
    h(
      'span',
      { class: 'cap-chip', title: `Virtual CA ${caps.version}` },
      `v${caps.version}`
    )
  );
  dom.capBadges.replaceChildren(...chips);
}

async function loadCapabilities() {
  const data = await fetchJSON('/api/capabilities');
  const limits = { ...DEFAULT_CAPABILITIES.limits, ...(data.limits || {}) };
  const defaults = { ...DEFAULT_CAPABILITIES.defaults, ...(data.defaults || {}) };
  state.caps = {
    ...DEFAULT_CAPABILITIES,
    ...data,
    limits,
    defaults,
    toggles: Array.isArray(data.toggles) ? data.toggles : DEFAULT_CAPABILITIES.toggles,
  };
  applyCapabilities();
}

// ----------------------------------------------------------------- toggles

function loadToggleState() {
  const stored = readStoredJSON(STORAGE_KEYS.toggles, {});
  const merged = { ...TOGGLE_DEFAULTS };
  for (const key of TOGGLE_KEYS) {
    if (stored && typeof stored[key] === 'boolean') merged[key] = stored[key];
  }
  state.toggles = merged;
}

function persistToggles() {
  const out = {};
  for (const key of TOGGLE_KEYS) out[key] = Boolean(state.toggles[key]);
  writeStoredJSON(STORAGE_KEYS.toggles, out);
}

function syncToggleInputs() {
  const caps = state.caps;
  const allowed = caps ? Boolean(caps.thinking_allowed) : false;
  const effective = effectiveToggles();
  for (const key of TOGGLE_KEYS) {
    const input = dom.toggleInputs[key];
    if (!input) continue;
    if (key === 'thinking') {
      input.checked = Boolean(effective.thinking);
      input.disabled = !allowed;
      if (dom.toggleFields[key]) {
        dom.toggleFields[key].classList.toggle('is-disabled', !allowed);
      }
    } else {
      input.checked = Boolean(state.toggles[key]);
    }
  }
}

function updateComposerHint() {
  if (dom.modelNote) {
    const caps = state.caps;
    const model = caps && caps.llm_model ? String(caps.llm_model) : '';
    const contextWindow = caps && caps.limits ? Number(caps.limits.context_window_tokens) : NaN;
    if (model) {
      dom.modelNote.textContent =
        Number.isFinite(contextWindow) && contextWindow > 0
          ? `Model ${model} · context ${formatNumber(contextWindow)} tokens`
          : `Model ${model}`;
      dom.modelNote.hidden = false;
    } else {
      dom.modelNote.hidden = true;
      dom.modelNote.textContent = '';
    }
  }
  if (!dom.thinkingGateNote) return;
  const on = Boolean(state.caps && state.caps.thinking_allowed && state.toggles.thinking);
  dom.thinkingGateNote.hidden = !on;
  dom.thinkingGateNote.textContent = on
    ? `Thinking diagnostics on · ${thinkingLevelSummary(selectedThinkingLevel())} · ephemeral, unverified`
    : '';
}

function applyToggleEffects() {
  persistToggles();
  syncToggleInputs();
  renderCapBadges();
  updateComposerHint();
  updateTabVisibility();
  renderActivePanel();
}

function handleToggleChange(key, checked) {
  if (!(key in TOGGLE_DEFAULTS)) return;
  if (key === 'thinking' && !(state.caps && state.caps.thinking_allowed)) {
    syncToggleInputs();
    return;
  }
  state.toggles[key] = Boolean(checked);
  applyToggleEffects();
}

// ------------------------------------------------------- safe markdown view

const MATHML_NS = 'http://www.w3.org/1998/Math/MathML';
const MATHML_TAGS = new Set([
  'annotation',
  'math',
  'menclose',
  'merror',
  'mfenced',
  'mfrac',
  'mi',
  'mmultiscripts',
  'mn',
  'mo',
  'mpadded',
  'mphantom',
  'mprescripts',
  'mroot',
  'mrow',
  'ms',
  'mspace',
  'msqrt',
  'mstyle',
  'msub',
  'msubsup',
  'msup',
  'mtable',
  'mtd',
  'mtext',
  'mtr',
  'munder',
  'munderover',
  'none',
  'semantics',
]);
const MATHML_ATTRS = new Set([
  'accent',
  'accentunder',
  'bevelled',
  'close',
  'columnalign',
  'columnlines',
  'columnspan',
  'columnspacing',
  'denomalign',
  'depth',
  'dir',
  'display',
  'displaystyle',
  'encoding',
  'equalcolumns',
  'equalrows',
  'fence',
  'form',
  'frame',
  'framespacing',
  'height',
  'largeop',
  'linethickness',
  'linebreak',
  'lspace',
  'mathbackground',
  'mathcolor',
  'mathsize',
  'mathvariant',
  'maxsize',
  'minsize',
  'movablelimits',
  'notation',
  'numalign',
  'open',
  'rowalign',
  'rowlines',
  'rowspacing',
  'rowspan',
  'rspace',
  'scriptlevel',
  'separator',
  'separators',
  'side',
  'stretchy',
  'subscriptshift',
  'superscriptshift',
  'symmetric',
  'voffset',
  'width',
]);

function sanitizeMathNode(node, ownerDocument) {
  if (node.nodeType === 3) {
    return ownerDocument.createTextNode(node.nodeValue ?? '');
  }
  if (node.nodeType !== 1) return null;
  const tag = String(node.localName || '').toLowerCase();
  if (!MATHML_TAGS.has(tag)) {
    const fragment = ownerDocument.createDocumentFragment();
    for (const child of Array.from(node.childNodes)) {
      const clean = sanitizeMathNode(child, ownerDocument);
      if (clean) fragment.appendChild(clean);
    }
    return fragment;
  }
  const element = ownerDocument.createElementNS(MATHML_NS, tag);
  for (const attr of Array.from(node.attributes || [])) {
    const name = String(attr.name || '').toLowerCase();
    if (!MATHML_ATTRS.has(name)) continue;
    element.setAttribute(name, attr.value);
  }
  for (const child of Array.from(node.childNodes)) {
    const clean = sanitizeMathNode(child, ownerDocument);
    if (clean) element.appendChild(clean);
  }
  return element;
}

function parseMathML(html) {
  if (typeof DOMParser !== 'function') return null;
  try {
    const parsed = new DOMParser().parseFromString(String(html || ''), 'text/html');
    const math = parsed.querySelector('math');
    if (!math) return null;
    const clean = sanitizeMathNode(math, document);
    if (!clean || clean.nodeType !== 1) return null;
    if (String(clean.localName || '').toLowerCase() !== 'math') return null;
    return clean;
  } catch (_err) {
    return null;
  }
}

function renderMathToken(parent, tex, displayMode, raw) {
  const source = String(tex ?? '').trim();
  const fallbackRaw = String(raw ?? source);
  const wrapper = h('span', { class: displayMode ? 'math-display' : 'math-inline' });
  const katex = typeof window !== 'undefined' ? window.katex : null;
  let clean = null;
  if (source && katex && typeof katex.renderToString === 'function') {
    try {
      const rendered = katex.renderToString(source, {
        displayMode: Boolean(displayMode),
        output: 'mathml',
        throwOnError: true,
        strict: 'ignore',
        trust: false,
      });
      clean = parseMathML(rendered);
    } catch (_err) {
      clean = null;
    }
  }
  if (clean) {
    wrapper.appendChild(clean);
  } else {
    wrapper.classList.add('math-fallback');
    wrapper.appendChild(h('code', { class: 'math-source', text: fallbackRaw }));
  }
  parent.appendChild(wrapper);
}

const INLINE_TOKEN_RE =
  /(?<code>`[^`\n]+`)|(?<bracketMath>\\\[(?<bracketMathText>(?:\\.|[^\\])+?)\\\])|(?<parenMath>\\\((?<parenMathText>(?:\\.|[^\\])+?)\\\))|(?<dollarDisplay>(?<!\\)\$\$(?<dollarDisplayText>(?:\\.|[^$])+?)\$\$)|(?<dollarMath>(?<!\\)\$(?!\s)(?<dollarMathText>(?:\\.|[^$\n])+?)(?<![\s\\])\$(?!\d))|(?<cite>\[(?<uid>[A-Za-z0-9_]+:[A-Za-z0-9_]+:[A-Za-z0-9._-]+)\])|(?<link>\[(?<label>[^\]\n]+)\]\((?<href>https?:\/\/[^\s)]+)\))|(?<triple>\*\*\*(?<tripleText>[^*\n]+)\*\*\*)|(?<bold>\*\*(?<boldText>[^*\n]+)\*\*)|(?<strike>~~(?<strikeText>[^~\n]+)~~)|(?<italic>(?<![\w*])\*(?!\s)(?<italicText>[^*\n]*?[^\s*])\*(?![\w*]))|(?<underItalic>(?<![\w_])_(?!\s)(?<underText>[^_\n]*?[^\s_])_(?![\w_]))/g;

function renderInline(parent, text, options) {
  const source = String(text ?? '');
  INLINE_TOKEN_RE.lastIndex = 0;
  let cursor = 0;
  let match;
  while ((match = INLINE_TOKEN_RE.exec(source)) !== null) {
    if (match.index > cursor) {
      parent.appendChild(document.createTextNode(source.slice(cursor, match.index)));
    }
    const groups = match.groups || {};
    if (groups.code) {
      parent.appendChild(h('code', { text: groups.code.slice(1, -1) }));
    } else if (groups.bracketMath) {
      renderMathToken(parent, groups.bracketMathText, true, match[0]);
    } else if (groups.parenMath) {
      renderMathToken(parent, groups.parenMathText, false, match[0]);
    } else if (groups.dollarDisplay) {
      renderMathToken(parent, groups.dollarDisplayText, true, match[0]);
    } else if (groups.dollarMath) {
      renderMathToken(parent, groups.dollarMathText, false, match[0]);
    } else if (groups.cite) {
      const uid = groups.uid;
      parent.appendChild(
        h('button', {
          type: 'button',
          class: 'citation',
          title: `Inspect source ${uid}`,
          text: `[${uid}]`,
          onClick: (event) => {
            event.preventDefault();
            if (options && typeof options.onCitation === 'function') {
              options.onCitation(uid);
            }
          },
        })
      );
    } else if (groups.link) {
      const link = h('a', {
        href: groups.href,
        target: '_blank',
        rel: 'noopener noreferrer',
        text: groups.label,
      });
      parent.appendChild(link);
    } else if (groups.triple) {
      parent.appendChild(h('strong', null, h('em', { text: groups.tripleText })));
    } else if (groups.bold) {
      parent.appendChild(h('strong', { text: groups.boldText }));
    } else if (groups.strike) {
      parent.appendChild(h('del', { text: groups.strikeText }));
    } else if (groups.italic) {
      parent.appendChild(h('em', { text: groups.italicText }));
    } else if (groups.underItalic) {
      parent.appendChild(h('em', { text: groups.underText }));
    } else {
      parent.appendChild(document.createTextNode(match[0]));
    }
    cursor = INLINE_TOKEN_RE.lastIndex;
  }
  if (cursor < source.length) {
    parent.appendChild(document.createTextNode(source.slice(cursor)));
  }
}

function findUnescapedDelimiter(line, delimiter) {
  let index = 0;
  while (index < line.length) {
    const found = line.indexOf(delimiter, index);
    if (found < 0) return -1;
    let backslashes = 0;
    for (let cursor = found - 1; cursor >= 0 && line[cursor] === '\\'; cursor -= 1) {
      backslashes += 1;
    }
    if (backslashes % 2 === 0) return found;
    index = found + delimiter.length;
  }
  return -1;
}

function parseDisplayMathBlock(lines, index) {
  const line = lines[index] ?? '';
  const indentMatch = /^\s{0,3}/.exec(line);
  const trimmed = line.slice(indentMatch ? indentMatch[0].length : 0);
  let opener = null;
  let closer = null;
  if (trimmed.startsWith('\\[')) {
    opener = '\\[';
    closer = '\\]';
  } else if (trimmed.startsWith('$$')) {
    opener = '$$';
    closer = '$$';
  } else {
    return null;
  }
  const first = trimmed.slice(opener.length);
  const sameLineClose = findUnescapedDelimiter(first, closer);
  if (sameLineClose >= 0) {
    const after = first.slice(sameLineClose + closer.length);
    if (!after.trim()) {
      return {
        tex: first.slice(0, sameLineClose),
        raw: line,
        nextIndex: index + 1,
      };
    }
    return null;
  }
  const collected = [first];
  for (let cursor = index + 1; cursor < lines.length; cursor += 1) {
    const current = lines[cursor];
    const closePos = findUnescapedDelimiter(current, closer);
    if (closePos >= 0) {
      const after = current.slice(closePos + closer.length);
      if (!after.trim()) {
        collected.push(current.slice(0, closePos));
        return {
          tex: collected.join('\n'),
          raw: lines.slice(index, cursor + 1).join('\n'),
          nextIndex: cursor + 1,
        };
      }
      return null;
    }
    collected.push(current);
  }
  return null;
}

function isDisplayMathBlockStart(line) {
  if (!line) return false;
  const indentMatch = /^\s{0,3}/.exec(line);
  const trimmed = line.slice(indentMatch ? indentMatch[0].length : 0);
  return trimmed.startsWith('\\[') || trimmed.startsWith('$$');
}

function isMarkdownBlockStart(line) {
  if (!line || !line.trim()) return true;
  if (/^\s*```/.test(line)) return true;
  if (isDisplayMathBlockStart(line)) return true;
  if (/^\s{0,3}#{1,6}\s+/.test(line)) return true;
  if (/^\s{0,3}>\s?/.test(line)) return true;
  if (/^\s{0,3}[-*+]\s+/.test(line)) return true;
  if (/^\s{0,3}\d+[.)]\s+/.test(line)) return true;
  if (/^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/.test(line)) return true;
  return false;
}

function splitMarkdownTableRow(line) {
  let raw = String(line ?? '').trim();
  if (!raw) return [];
  if (raw.startsWith('|')) raw = raw.slice(1);
  if (raw.endsWith('|') && !raw.endsWith('\\|')) raw = raw.slice(0, -1);
  const cells = [];
  let current = '';
  for (let index = 0; index < raw.length; index += 1) {
    const char = raw[index];
    if (char === '\\' && raw[index + 1] === '|') {
      current += '|';
      index += 1;
      continue;
    }
    if (char === '|') {
      cells.push(current.trim());
      current = '';
    } else {
      current += char;
    }
  }
  cells.push(current.trim());
  return cells;
}

function parseMarkdownTableDelimiter(line) {
  const trimmed = String(line ?? '').trim();
  if (!trimmed || !trimmed.includes('|')) return null;
  const cells = splitMarkdownTableRow(trimmed);
  if (!cells.length) return null;
  const alignments = [];
  for (const cell of cells) {
    if (!/^:?-+:?$/.test(cell)) return null;
    const left = cell.startsWith(':');
    const right = cell.endsWith(':');
    if (left && right) alignments.push('center');
    else if (right) alignments.push('right');
    else if (left) alignments.push('left');
    else alignments.push('');
  }
  return alignments;
}

function markdownTableAt(lines, index) {
  if (index + 1 >= lines.length) return null;
  const headerLine = lines[index];
  if (!headerLine || !headerLine.trim() || !headerLine.includes('|')) return null;
  if (isMarkdownBlockStart(headerLine)) return null;
  const alignments = parseMarkdownTableDelimiter(lines[index + 1]);
  if (!alignments) return null;
  const header = splitMarkdownTableRow(headerLine);
  if (!header.length || header.length !== alignments.length) return null;
  return { header, alignments };
}

function isMarkdownTableBodyRow(line) {
  if (!line || !line.trim() || !line.includes('|')) return false;
  if (/^\s*```/.test(line)) return false;
  if (/^\s{0,3}#{1,6}\s+/.test(line)) return false;
  if (/^\s{0,3}>\s?/.test(line)) return false;
  if (/^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/.test(line)) return false;
  if (/^\s{0,3}([-*+]|\d+[.)])\s+/.test(line) && !/^\s*\|/.test(line)) return false;
  return true;
}

function markdownAlignmentClass(alignment) {
  return alignment ? `md-align-${alignment}` : '';
}

function renderMarkdownTable(lines, start, table, options) {
  const wrapper = h('div', { class: 'md-table-wrap' });
  const tableEl = h('table', { class: 'md-table' });
  const thead = h('thead');
  const headRow = h('tr');
  table.header.forEach((cell, column) => {
    const th = h('th', { class: markdownAlignmentClass(table.alignments[column]) });
    renderInline(th, cell, options);
    headRow.appendChild(th);
  });
  thead.appendChild(headRow);
  tableEl.appendChild(thead);
  const tbody = h('tbody');
  let i = start + 2;
  while (i < lines.length && isMarkdownTableBodyRow(lines[i])) {
    const cells = splitMarkdownTableRow(lines[i]);
    const row = h('tr');
    for (let column = 0; column < table.header.length; column += 1) {
      const td = h('td', { class: markdownAlignmentClass(table.alignments[column]) });
      renderInline(td, cells[column] ?? '', options);
      row.appendChild(td);
    }
    tbody.appendChild(row);
    i += 1;
  }
  tableEl.appendChild(tbody);
  wrapper.appendChild(tableEl);
  return [wrapper, i];
}

function parseMarkdownListMarker(line) {
  if (!line) return null;
  if (/^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/.test(line)) return null;
  const match = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
  if (!match) return null;
  const indent = match[1].replace(/\t/g, '    ').length;
  return { indent, ordered: /\d/.test(match[2]), text: match[3] };
}

function leadingIndentWidth(line) {
  const match = String(line ?? '').match(/^\s*/);
  return match ? match[0].replace(/\t/g, '    ').length : 0;
}

function consumeMarkdownList(lines, start, options) {
  const first = parseMarkdownListMarker(lines[start]);
  if (!first) return [null, start];
  const baseIndent = first.indent;
  const ordered = first.ordered;
  const list = h(ordered ? 'ol' : 'ul');
  let i = start;
  let lastItem = null;
  while (i < lines.length) {
    const line = lines[i];
    const marker = parseMarkdownListMarker(line);
    if (!marker) {
      if (lastItem && line.trim() && leadingIndentWidth(line) > baseIndent) {
        const nestedTable = markdownTableAt(lines, i);
        if (nestedTable) {
          const [tableEl, nextIndex] = renderMarkdownTable(lines, i, nestedTable, options);
          lastItem.appendChild(tableEl);
          i = nextIndex;
          continue;
        }
        if (!isMarkdownBlockStart(line)) {
          lastItem.appendChild(document.createTextNode(' '));
          renderInline(lastItem, line.trim(), options);
          i += 1;
          continue;
        }
      }
      break;
    }
    if (marker.indent < baseIndent) break;
    if (marker.indent > baseIndent) {
      if (!lastItem) break;
      const [nested, nextIndex] = consumeMarkdownList(lines, i, options);
      if (!nested || nextIndex <= i) break;
      lastItem.appendChild(nested);
      i = nextIndex;
      continue;
    }
    if (marker.ordered !== ordered) break;
    const item = h('li');
    renderInline(item, marker.text, options);
    list.appendChild(item);
    lastItem = item;
    i += 1;
  }
  return [list, i];
}

function renderMarkdownParagraph(parent, textLines, options) {
  const p = h('p');
  textLines.forEach((line, index) => {
    if (index > 0) p.appendChild(h('br'));
    renderInline(p, line, options);
  });
  parent.appendChild(p);
}

function renderMarkdown(container, source, options = {}) {
  clearNode(container);
  const text = String(source ?? '').replace(/\r\n?/g, '\n');
  const lines = text.split('\n');
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }
    if (/^\s*```/.test(line)) {
      const codeLines = [];
      i += 1;
      while (i < lines.length && !/^\s*```/.test(lines[i])) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      container.appendChild(h('pre', null, h('code', { text: codeLines.join('\n') })));
      continue;
    }
    const mathBlock = parseDisplayMathBlock(lines, i);
    if (mathBlock) {
      renderMathToken(container, mathBlock.tex, true, mathBlock.raw);
      i = mathBlock.nextIndex;
      continue;
    }
    const heading = line.match(/^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/);
    if (heading) {
      const tag = heading[1].length >= 4 ? 'h4' : 'h3';
      const headingEl = h(tag);
      renderInline(headingEl, heading[2], options);
      container.appendChild(headingEl);
      i += 1;
      continue;
    }
    if (/^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/.test(line)) {
      container.appendChild(h('hr'));
      i += 1;
      continue;
    }
    if (/^\s{0,3}>\s?/.test(line)) {
      const quoteLines = [];
      while (i < lines.length && /^\s{0,3}>\s?/.test(lines[i])) {
        quoteLines.push(lines[i].replace(/^\s{0,3}>\s?/, ''));
        i += 1;
      }
      const blockquote = h('blockquote');
      renderMarkdown(blockquote, quoteLines.join('\n'), options);
      if (blockquote.childNodes.length) container.appendChild(blockquote);
      continue;
    }
    const table = markdownTableAt(lines, i);
    if (table) {
      const [tableEl, nextIndex] = renderMarkdownTable(lines, i, table, options);
      container.appendChild(tableEl);
      i = nextIndex;
      continue;
    }
    const listMarker = parseMarkdownListMarker(line);
    if (listMarker && listMarker.indent <= 3) {
      const [list, nextIndex] = consumeMarkdownList(lines, i, options);
      if (list && nextIndex > i) {
        container.appendChild(list);
        i = nextIndex;
        continue;
      }
    }
    const paragraph = [line];
    i += 1;
    while (
      i < lines.length &&
      !isMarkdownBlockStart(lines[i]) &&
      !markdownTableAt(lines, i)
    ) {
      paragraph.push(lines[i]);
      i += 1;
    }
    renderMarkdownParagraph(container, paragraph, options);
  }
}

// ------------------------------------------------------------- turn models

function makeTurn(options) {
  return {
    id: `local-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    turnId: null,
    mode: options.mode,
    question: options.question,
    attachments: Array.isArray(options.attachments) ? options.attachments : [],
    status: 'streaming',
    draft: '',
    preRepairAnswer: null,
    answerView: 'final',
    answer: null,
    result: null,
    error: null,
    rawEvents: [],
    traceEvents: [],
    llmCalls: [],
    thinkingBlocks: [],
    thinkingDom: new Map(),
    thinkingRendered: false,
    traceData: {},
    stmDelta: null,
    blocks: [],
    citations: [],
    verification: null,
    warnings: [],
    activeStage: null,
    stageStatus: null,
    stageData: null,
    queryDurationMs: null,
    restored: false,
    restoredSource: null,
    ui: null,
    _raf: 0,
    _thinkingRaf: 0,
    _resolveFinished: null,
    finished: null,
  };
}

function makeTurnFinished(turn) {
  turn.finished = new Promise((resolve) => {
    turn._resolveFinished = resolve;
  });
}

function finishTurnPromise(turn) {
  if (turn && typeof turn._resolveFinished === 'function') {
    turn._resolveFinished();
    turn._resolveFinished = null;
  }
}

function answerTabTexts(turn) {
  if (!turn || turn.mode !== 'ask') return null;
  const finalText = turn.answer && typeof turn.answer.answer === 'string' ? turn.answer.answer : '';
  const preRepair = typeof turn.preRepairAnswer === 'string' ? turn.preRepairAnswer : '';
  return { preRepair, final: finalText };
}

function hasAnswerTabs(turn) {
  if (!turn || turn.mode !== 'ask' || turn.status !== 'done') return false;
  const texts = answerTabTexts(turn);
  if (!texts) return false;
  const pre = texts.preRepair.trim();
  const final = texts.final.trim();
  return Boolean(pre && final && pre !== final);
}

function makeRestoredTurn(assistantTurn, question = '', source = 'server') {
  const turn = makeTurn({ mode: 'ask', question: String(question || '') });
  const cited = Array.isArray(assistantTurn.cited_uids)
    ? assistantTurn.cited_uids.filter((uid) => typeof uid === 'string' && uid)
    : [];
  turn.restored = true;
  turn.restoredSource = source;
  turn.status = 'done';
  turn.answer = {
    answer: String(assistantTurn.content || ''),
    citations: cited.map((uid) => ({ uid })),
    blocks: [],
    warnings: [],
    llm_calls: 0,
    trace: {},
    stm_delta: {},
    verification: null,
  };
  turn.draft = turn.answer.answer;
  turn.citations = turn.answer.citations;
  return turn;
}

function makeSnapshotTurn(record) {
  const question = record && typeof record.question === 'string' ? record.question : '';
  const answer = record && typeof record.answer === 'string' ? record.answer : '';
  const cited = record && Array.isArray(record.citedUids)
    ? record.citedUids.filter((uid) => typeof uid === 'string' && uid)
    : [];
  const savedPreRepair =
    record && typeof record.preRepairAnswer === 'string' ? record.preRepairAnswer : '';
  const preRepair =
    savedPreRepair.trim() && savedPreRepair.trim() !== answer.trim() ? savedPreRepair : null;
  const turn = makeTurn({ mode: 'ask', question });
  turn.restored = true;
  turn.restoredSource = 'browser';
  turn.status = 'done';
  turn.preRepairAnswer = preRepair;
  turn.answer = {
    answer,
    pre_repair_answer: preRepair,
    citations: cited.map((uid) => ({ uid })),
    blocks: [],
    warnings: [],
    llm_calls: 0,
    trace: {},
    stm_delta: {},
    verification: null,
  };
  turn.draft = answer;
  turn.citations = turn.answer.citations;
  if (record && record.verified === true) {
    turn.verification = { passed: true };
  } else if (record && record.verified === false) {
    turn.verification = { passed: false };
  }
  return turn;
}

function streamingStatusText(turn) {
  if (turn.mode === 'query') return 'Retrieving';
  switch (turn.activeStage) {
    case 'retrieval':
      return 'Retrieving';
    case 'answering':
      return turn.draft ? 'Drafting' : 'Composing';
    case 'verification':
      return 'Verifying';
    case 'repair':
      return 'Repairing';
    case 'memory':
      return 'Saving memory';
    default:
      return 'Working';
  }
}

function turnStatusInfo(turn) {
  if (turn.restored) return { text: 'Restored', cls: 'is-done' };
  if (turn.status === 'done') {
    if (turn.mode === 'query') return { text: 'Retrieved', cls: 'is-done' };
    const passed = !turn.verification || turn.verification.passed !== false;
    return passed
      ? { text: 'Verified', cls: 'is-done' }
      : { text: 'Needs review', cls: 'is-error' };
  }
  if (turn.status === 'error') return { text: 'Error', cls: 'is-error' };
  if (turn.status === 'stopped') return { text: 'Stopped', cls: 'is-stopped' };
  return { text: streamingStatusText(turn), cls: 'is-streaming' };
}

function activityText(turn) {
  if (turn.mode === 'query') {
    if (turn.activeStage === 'retrieval' && turn.stageStatus === 'done') {
      return 'Context blocks assembled…';
    }
    return 'Retrieving context blocks…';
  }
  const name = turn.activeStage;
  const phase = turn.stageStatus;
  if (name === 'retrieval') {
    return phase === 'done' ? 'Context retrieved — preparing the draft…' : 'Retrieving context blocks…';
  }
  if (name === 'answering') {
    if (turn.draft) return 'Streaming the grounded draft…';
    if (turn.thinkingBlocks.length) return 'Model reasoning in progress…';
    return phase === 'done' ? 'Draft complete — verifying…' : 'Composing grounded answer…';
  }
  if (name === 'verification') {
    return phase === 'done' ? 'Verifying citations…' : 'Running deterministic verifier…';
  }
  if (name === 'repair') {
    return phase === 'done' ? 'Repair complete — re-verifying…' : 'Repairing answer against verified context…';
  }
  if (name === 'memory') {
    return phase === 'done' ? 'Session memory updated…' : 'Updating session memory…';
  }
  return 'Working on the turn…';
}

function createUserMessage(text, attachments = []) {
  const bubble = h('div', { class: 'user-bubble' });
  if (!attachments.length) {
    bubble.textContent = text;
    return h('div', { class: 'message message-user' }, bubble);
  }
  bubble.appendChild(h('div', { class: 'user-bubble-text', text }));
  const list = h('div', {
    class: 'user-attachments',
    'aria-label': 'Attached documents',
  });
  attachments.forEach((entry) => {
    const kind = entry.kind === 'image' ? 'Image' : 'Text';
    list.appendChild(
      h('span', {
        class: 'user-attachment-pill',
        text: `${kind} · ${entry.name}`,
        title: entry.name,
      })
    );
  });
  bubble.appendChild(list);
  return h('div', { class: 'message message-user' }, bubble);
}

function responseMarkdownForTurn(turn) {
  if (!turn) return null;
  if (!turn.restored && turn.status !== 'done') return null;
  if (turn.mode === 'query') {
    if (turn.restored) return null;
    const result = turn.result && typeof turn.result === 'object' ? turn.result : {};
    const blocks = Array.isArray(result.blocks)
      ? result.blocks
      : Array.isArray(turn.blocks)
        ? turn.blocks
        : [];
    const question = String(result.question || turn.question || '')
      .replace(/\s+/g, ' ')
      .trim();
    const lines = ['# Retrieval memo', ''];
    if (question) lines.push(`**Question:** ${question}`, '');
    lines.push(
      `Retrieved ${blocks.length} context block${blocks.length === 1 ? '' : 's'}.`,
      ''
    );
    blocks.forEach((entry, index) => {
      const block = entry && typeof entry === 'object' ? entry : {};
      const uid = String(block.uid || `block-${index + 1}`);
      const title = String(block.title || block.entity_type || '').trim();
      const body = String(block.markdown_content || block.content || '').trim();
      lines.push(`## ${index + 1}. ${uid}${title ? ` — ${title}` : ''}`, '');
      lines.push(body || '_(no text)_', '');
    });
    return { kind: 'query', content: `${lines.join('\n').trimEnd()}\n` };
  }
  const usePreRepair = hasAnswerTabs(turn) && turn.answerView === 'pre_repair';
  const raw = usePreRepair
    ? typeof turn.preRepairAnswer === 'string'
      ? turn.preRepairAnswer
      : ''
    : turn.answer && typeof turn.answer.answer === 'string'
      ? turn.answer.answer
      : '';
  if (!raw.trim()) return null;
  return { kind: 'ask', view: usePreRepair ? 'pre_repair' : 'final', content: raw };
}

function responseDownloadFilename(turn, kind, view = 'final') {
  const indexText =
    turn && turn.ui && turn.ui.memoIndex ? String(turn.ui.memoIndex.textContent || '') : '';
  const match = /(\d+)/.exec(indexText);
  const sequence = match ? match[1].padStart(2, '0') : 'history';
  const now = new Date();
  const pad = (value) => String(value).padStart(2, '0');
  const date = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const stem =
    kind === 'query' ? 'retrieval' : view === 'pre_repair' ? 'pre-repair' : 'answer';
  return `virtual-ca-${stem}-${sequence}-${date}.md`;
}

function renderResponseActions(turn) {
  const container = turn && turn.ui ? turn.ui.actionsEl : null;
  if (!container) return;
  const payload = responseMarkdownForTurn(turn);
  const key = payload ? `${payload.kind}\u0000${payload.view || 'final'}\u0000${payload.content}` : '';
  if (turn.ui._lastActionKey === key) return;
  turn.ui._lastActionKey = key;
  clearNode(container);
  if (!payload) {
    container.hidden = true;
    return;
  }
  const isAsk = payload.kind === 'ask';
  const isPreRepair = isAsk && payload.view === 'pre_repair';
  const noun = isAsk ? (isPreRepair ? 'pre-repair draft' : 'answer') : 'retrieval memo';
  const copyButton = h(
    'button',
    {
      type: 'button',
      class: 'memo-action-btn',
      title: `Copy ${noun} Markdown to clipboard`,
      'aria-label': `Copy ${noun} Markdown to clipboard`,
    },
    svgIcon('copy'),
    svgIcon('check'),
    h('span', { class: 'memo-action-label', text: 'Copy' })
  );
  copyButton.addEventListener('click', () => {
    copyTextWithFeedback(payload.content, copyButton, {
      successMessage: isAsk
        ? isPreRepair
          ? 'Pre-repair draft copied to clipboard.'
          : 'Answer copied to clipboard.'
        : 'Retrieval memo copied to clipboard.',
      announceMessage: isAsk
        ? isPreRepair
          ? 'Pre-repair draft copied to clipboard.'
          : 'Answer copied to clipboard.'
        : 'Retrieval memo copied to clipboard.',
    });
  });
  const downloadButton = h(
    'button',
    {
      type: 'button',
      class: 'memo-action-btn',
      title: `Download ${noun} as Markdown`,
      'aria-label': `Download ${noun} as Markdown`,
    },
    svgIcon('download'),
    h('span', { class: 'memo-action-label', text: 'Download' })
  );
  downloadButton.addEventListener('click', () => {
    const filename = responseDownloadFilename(turn, payload.kind, payload.view || 'final');
    try {
      downloadTextFile(filename, payload.content);
      toast(`Downloaded ${filename}.`);
      announce(`Downloaded ${filename}.`);
    } catch (err) {
      const reason =
        err && err.message ? String(err.message).replace(/\.$/, '') : 'file download unavailable';
      toast(`Download failed: ${reason}.`);
    }
  });
  container.append(copyButton, downloadButton);
  container.hidden = false;
}

function answerTabFor(turn, view) {
  if (!turn || !turn.ui) return null;
  return view === 'pre_repair' ? turn.ui.preRepairTab : turn.ui.finalTab;
}

function setAnswerView(turn, view, options = {}) {
  if (!turn || !turn.ui || !hasAnswerTabs(turn)) return;
  const normalized = view === 'pre_repair' ? 'pre_repair' : 'final';
  if (turn.answerView !== normalized) {
    const scroller = dom.messages;
    const previousTop = scroller ? scroller.scrollTop : 0;
    turn.answerView = normalized;
    updateAssistantTurn(turn);
    if (scroller) scroller.scrollTop = previousTop;
  }
  if (options.focus) {
    const target = answerTabFor(turn, normalized);
    if (target) target.focus();
  }
}

function handleAnswerTabKeydown(event, turn, view) {
  if (!hasAnswerTabs(turn)) return;
  const views = ['pre_repair', 'final'];
  const index = views.indexOf(view);
  if (index === -1) return;
  let nextIndex = null;
  if (event.key === 'ArrowRight') nextIndex = (index + 1) % views.length;
  else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + views.length) % views.length;
  else if (event.key === 'Home') nextIndex = 0;
  else if (event.key === 'End') nextIndex = views.length - 1;
  if (nextIndex === null) return;
  event.preventDefault();
  setAnswerView(turn, views[nextIndex], { focus: true });
}

function updateAnswerTabs(turn, tabs, activeView) {
  const ui = turn.ui;
  if (!ui || !ui.answerTabsEl) return;
  ui.answerTabsEl.hidden = !tabs;
  const preTab = ui.preRepairTab;
  const finalTab = ui.finalTab;
  if (!tabs) {
    if (preTab) {
      preTab.setAttribute('aria-selected', 'false');
      preTab.tabIndex = -1;
    }
    if (finalTab) {
      finalTab.setAttribute('aria-selected', 'false');
      finalTab.tabIndex = -1;
    }
    ui.bodyHost.removeAttribute('role');
    ui.bodyHost.removeAttribute('aria-labelledby');
    return;
  }
  const verification = turn.verification || (turn.answer && turn.answer.verification) || {};
  const passed = !(verification && verification.passed === false);
  if (preTab) {
    preTab.textContent = 'Pre-repair draft';
    preTab.title =
      'Draft before deterministic verification repair; not the verified or saved answer.';
    preTab.setAttribute('aria-selected', activeView === 'pre_repair' ? 'true' : 'false');
    preTab.tabIndex = activeView === 'pre_repair' ? 0 : -1;
  }
  if (finalTab) {
    finalTab.textContent = passed ? 'Final verified' : 'Final · needs review';
    finalTab.title = passed
      ? 'Final verified answer saved to session memory.'
      : 'Final answer; deterministic verification still flagged issues.';
    finalTab.setAttribute('aria-selected', activeView === 'final' ? 'true' : 'false');
    finalTab.tabIndex = activeView === 'final' ? 0 : -1;
  }
  ui.bodyHost.setAttribute('role', 'tabpanel');
  const selectedTab = activeView === 'pre_repair' ? preTab : finalTab;
  if (selectedTab && selectedTab.id) {
    ui.bodyHost.setAttribute('aria-labelledby', selectedTab.id);
  }
}

function createAssistantTurn(turn) {
  const statusText = h('span', { text: 'Working' });
  const statusPill = h(
    'span',
    { class: 'memo-status is-streaming' },
    h('span', { class: 'status-dot' }),
    statusText
  );
  const memoLabel = turn.mode === 'query' ? 'Retrieval memo' : 'Grounded memo';
  const memoIndex = h('span', { class: 'memo-index' });
  if (turn.restored) {
    memoIndex.textContent = 'Session history';
  } else {
    state.memoSeq += 1;
    memoIndex.textContent = `Memo ${String(state.memoSeq).padStart(2, '0')}`;
  }
  const activityTextEl = h('span');
  const activityLine = h(
    'div',
    { class: 'activity-line' },
    h('span', { class: 'activity-dot' }),
    activityTextEl
  );
  const panelId = `answer-panel-${turn.id}`;
  const preRepairTab = h('button', {
    type: 'button',
    role: 'tab',
    class: 'answer-tab',
    id: `answer-tab-pre-${turn.id}`,
    'aria-controls': panelId,
    'aria-selected': 'false',
    tabindex: '-1',
    text: 'Pre-repair draft',
    onClick: () => setAnswerView(turn, 'pre_repair'),
    onKeyDown: (event) => handleAnswerTabKeydown(event, turn, 'pre_repair'),
  });
  const finalTab = h('button', {
    type: 'button',
    role: 'tab',
    class: 'answer-tab',
    id: `answer-tab-final-${turn.id}`,
    'aria-controls': panelId,
    'aria-selected': 'false',
    tabindex: '-1',
    text: 'Final verified',
    onClick: () => setAnswerView(turn, 'final'),
    onKeyDown: (event) => handleAnswerTabKeydown(event, turn, 'final'),
  });
  const answerTabsEl = h(
    'div',
    { class: 'answer-tabs', role: 'tablist', 'aria-label': 'Answer versions', hidden: true },
    preRepairTab,
    finalTab
  );
  const bodyHost = h('div', { class: 'answer-host', id: panelId });
  const actionsEl = h('div', {
    class: 'memo-actions',
    role: 'group',
    'aria-label': 'Response actions',
    hidden: true,
  });
  const extras = h('div', { class: 'memo-extras' });
  const metaEl = h('div', { class: 'memo-meta' });
  const memoHead = h(
    'div',
    { class: 'memo-head' },
    h('span', { class: 'memo-label', text: memoLabel }),
    memoIndex,
    actionsEl,
    statusPill
  );
  const card = h(
    'article',
    { class: 'memo-card' },
    memoHead,
    activityLine,
    answerTabsEl,
    bodyHost,
    extras,
    metaEl
  );
  const root = h('div', { class: 'message message-assistant' }, card);
  turn.ui = {
    root,
    card,
    memoIndex,
    statusPill,
    statusText,
    activityLine,
    activityText: activityTextEl,
    answerTabsEl,
    preRepairTab,
    finalTab,
    bodyHost,
    actionsEl,
    extras,
    metaEl,
    _lastDraft: null,
    _lastStatus: null,
    _lastRestored: null,
    _lastView: null,
    _lastHasTabs: false,
    _lastActionKey: null,
  };
  return root;
}

function badge(text, extraClass = '', title = '') {
  return h('span', { class: `badge ${extraClass}`.trim(), text, title: title || null });
}

function errorCard(error, title = 'Turn failed') {
  const info = error && typeof error === 'object' ? error : { message: String(error || 'Unknown error') };
  const kind = info.kind ? ` · ${info.kind}` : '';
  return h(
    'div',
    { class: 'error-card' },
    h('span', { class: 'error-title', text: `${title}${kind}` }),
    h('p', { class: 'error-detail', text: info.message || 'The turn failed.' })
  );
}

function collectedWarnings(turn) {
  const out = [];
  const seen = new Set();
  const push = (text) => {
    const value = String(text || '').trim();
    if (!value || seen.has(value)) return;
    seen.add(value);
    out.push(value);
  };
  const base = turn.answer && Array.isArray(turn.answer.warnings) ? turn.answer.warnings : turn.warnings;
  if (Array.isArray(base)) base.forEach(push);
  const verification = turn.verification;
  if (verification && verification.passed === false) {
    const failures = Array.isArray(verification.hard_failures) ? verification.hard_failures : [];
    failures.forEach((failure) => {
      const code = failure && failure.code ? `${failure.code}: ` : '';
      const message = failure && failure.message ? failure.message : prettyJson(failure);
      push(`Verification failed · ${code}${message}`);
    });
  }
  return out;
}

function citationChip(turn, uid) {
  return h('button', {
    type: 'button',
    class: 'citation-chip',
    title: `Inspect source ${uid}`,
    text: uid,
    onClick: () => focusSource(turn, uid),
  });
}

function renderQueryBody(turn) {
  const result = turn.result || {};
  const blocks = Array.isArray(result.blocks) ? result.blocks : [];
  const question = truncate(String(result.question || turn.question || '').replace(/\s+/g, ' ').trim(), 140);
  const wrapper = h('div', { class: 'query-results' });
  wrapper.appendChild(
    h('p', {
      class: 'query-summary',
      text: blocks.length
        ? `Retrieved ${blocks.length} context block${blocks.length === 1 ? '' : 's'} for “${question}”. Select a block to open its provenance in Sources.`
        : `No context blocks matched “${question}”.`,
    })
  );
  if (blocks.length) {
    const list = h('div', { class: 'query-block-list' });
    blocks.forEach((block, index) => {
      const snippet = truncate(String(block.markdown_content || '').replace(/\s+/g, ' ').trim(), 220);
      const item = h(
        'button',
        {
          type: 'button',
          class: 'query-block-item',
          title: 'Open this block in Sources',
          onClick: () => focusSource(turn, block.uid),
        },
        h('span', {
          class: 'query-block-uid',
          text: `${String(index + 1).padStart(2, '0')} · ${block.uid}`,
        }),
        h('span', { class: 'query-block-title', text: block.title || block.entity_type || '' }),
        h('span', { class: 'query-block-snippet', text: snippet || '(no text)' })
      );
      list.appendChild(item);
    });
    wrapper.appendChild(list);
  }
  return wrapper;
}

function updateTurnChrome(turn) {
  if (!turn || !turn.ui) return;
  const info = turnStatusInfo(turn);
  turn.ui.statusPill.className = `memo-status ${info.cls}`;
  turn.ui.statusText.textContent = info.text;
  const showActivity =
    !turn.restored && turn.status === 'streaming' && (turn.mode === 'query' || !turn.draft);
  turn.ui.activityLine.hidden = !showActivity;
  if (showActivity) turn.ui.activityText.textContent = activityText(turn);
}

function renderTurnExtras(turn) {
  const { extras, metaEl } = turn.ui;
  clearNode(extras);
  clearNode(metaEl);

  if (turn.restored) {
    const citations = Array.isArray(turn.citations) ? turn.citations : [];
    if (citations.length) {
      const row = h('div', { class: 'citations-row' }, h('span', { class: 'citations-label', text: 'Cited' }));
      citations.forEach((citation) => row.appendChild(citationChip(turn, citation.uid)));
      extras.appendChild(row);
    }
    metaEl.appendChild(h('span', { class: 'restored-tag', text: 'Restored' }));
    metaEl.appendChild(
      h('span', {
        class: 'meta-item',
        text:
          turn.restoredSource === 'browser'
            ? "Restored from this browser's saved copy. Live trace, sources and thinking were not stored."
            : 'Live trace, sources and thinking were not stored with session history.',
      })
    );
    return;
  }

  const status = turn.status;
  if (status === 'done') {
    if (turn.mode === 'query') {
      const trace = turn.traceData || {};
      const blocks = Array.isArray(turn.blocks) ? turn.blocks.length : 0;
      const row = h('div', { class: 'verification-row' }, badge('Context only', 'badge-brass'));
      row.appendChild(badge(`${blocks} block${blocks === 1 ? '' : 's'}`, 'badge-muted'));
      if (Number.isFinite(Number(turn.queryDurationMs))) {
        row.appendChild(badge(formatMs(turn.queryDurationMs), 'badge-muted'));
      }
      if (trace && trace.ranked_uids && Array.isArray(trace.ranked_uids)) {
        row.appendChild(badge(`${trace.ranked_uids.length} ranked`, 'badge-muted'));
      }
      extras.appendChild(row);
    } else {
      const answer = turn.answer || {};
      const verification = turn.verification || answer.verification || {};
      const trace = turn.traceData || answer.trace || {};
      const row = h('div', { class: 'verification-row' });
      row.appendChild(
        verification && verification.passed === false
          ? badge('Needs review', 'badge-oxblood')
          : badge('Verified', 'badge-teal')
      );
      const calls = Number(answer.llm_calls ?? 0);
      row.appendChild(badge(`${calls} LLM call${calls === 1 ? '' : 's'}`, 'badge-muted'));
      const usage = usageTotals(turn);
      if (usage) {
        row.appendChild(
          badge(
            `${formatNumber(usage.total_tokens)} tokens`,
            'badge-muted',
            `Prompt ${formatNumber(usage.prompt_tokens)} · completion ${formatNumber(usage.completion_tokens)} · cached ${formatNumber(usage.cached_tokens)}`
          )
        );
      }
      const repairs = Number(trace.repairs || 0);
      if (repairs > 0) {
        row.appendChild(badge(`${repairs} repair${repairs === 1 ? '' : 's'}`, 'badge-brass'));
      }
      const timings = trace.timings_ms || {};
      if (Number.isFinite(Number(timings.total_ms))) {
        row.appendChild(badge(formatMs(timings.total_ms), 'badge-muted'));
      }
      extras.appendChild(row);

      const warnings = collectedWarnings(turn);
      if (warnings.length) {
        const list = h('ul', { class: 'warnings-list' });
        warnings.forEach((text) => list.appendChild(h('li', { class: 'warning-item', text })));
        extras.appendChild(list);
      }
      const citations = Array.isArray(turn.citations) ? turn.citations : [];
      if (citations.length) {
        const rowCit = h(
          'div',
          { class: 'citations-row' },
          h('span', { class: 'citations-label', text: 'Citations' })
        );
        citations.forEach((citation) => {
          const uid = typeof citation === 'string' ? citation : citation.uid;
          if (uid) rowCit.appendChild(citationChip(turn, uid));
        });
        extras.appendChild(rowCit);
      }
    }
  } else if (status === 'error') {
    extras.appendChild(errorCard(turn.error || { message: 'The turn failed.' }));
  } else if (status === 'stopped') {
    const message = turn.draft
      ? 'Stopped before completion — the partial draft is unverified and was not saved to the session.'
      : 'Stopped before completion — no partial result was saved to the session.';
    extras.appendChild(h('ul', { class: 'warnings-list' }, h('li', { class: 'warning-item', text: message })));
  }

  // Footer metadata for live turns.
  const sourceCount = Array.isArray(turn.blocks) ? turn.blocks.length : 0;
  const metaParts = [];
  metaParts.push(h('span', { class: 'meta-item' }, 'Mode ', h('strong', { text: turn.mode })));
  if (status === 'done' && turn.mode === 'ask') {
    metaParts.push(
      h(
        'span',
        { class: 'meta-item' },
        h('strong', { text: String(sourceCount) }),
        ` source${sourceCount === 1 ? '' : 's'}`
      )
    );
    const citCount = Array.isArray(turn.citations) ? turn.citations.length : 0;
    metaParts.push(
      h(
        'span',
        { class: 'meta-item' },
        h('strong', { text: String(citCount) }),
        ` citation${citCount === 1 ? '' : 's'}`
      )
    );
  } else if (status === 'done' && turn.mode === 'query') {
    metaParts.push(
      h('span', { class: 'meta-item' }, h('strong', { text: String(sourceCount) }), ' context blocks')
    );
  } else if (status === 'streaming') {
    metaParts.push(h('span', { class: 'meta-item', text: 'Turn in progress' }));
  }
  if (turn.mode === 'ask') {
    const modelName = modelForTurn(turn);
    if (modelName) {
      metaParts.push(
        h(
          'span',
          { class: 'meta-item', title: 'LLM model configured for this turn' },
          'Model ',
          h('strong', { text: modelName })
        )
      );
    }
  }
  metaParts.push(
    h('button', {
      type: 'button',
      class: 'inspect-btn',
      text: 'Case file',
      onClick: () => {
        selectTurn(turn);
        ensureActiveTab();
        openInspector();
      },
    })
  );
  metaParts.forEach((item) => metaEl.appendChild(item));
}

function updateAssistantTurn(turn) {
  if (!turn || !turn.ui) return;
  const stick = isNearBottom();
  updateTurnChrome(turn);

  const { bodyHost, extras, metaEl } = turn.ui;
  clearNode(extras);
  clearNode(metaEl);

  const tabs = hasAnswerTabs(turn);
  if (!tabs && turn.answerView !== 'final') turn.answerView = 'final';
  const activeView = tabs && turn.answerView === 'pre_repair' ? 'pre_repair' : 'final';
  const usePreRepair = tabs && activeView === 'pre_repair';
  updateAnswerTabs(turn, tabs, activeView);

  let content = '';
  let showCursor = false;
  if (turn.mode === 'ask') {
    if (usePreRepair) {
      content = typeof turn.preRepairAnswer === 'string' ? turn.preRepairAnswer : '';
    } else if (turn.restored) {
      content = (turn.answer && turn.answer.answer) || '';
    } else if (turn.status === 'streaming') {
      content = turn.draft || '';
      showCursor = Boolean(content);
    } else if (turn.status === 'done') {
      content = (turn.answer && turn.answer.answer) ?? turn.draft ?? '';
    } else {
      content = turn.draft || '';
    }
  }

  if (turn.mode === 'query') {
    if (!turn.restored && turn.status === 'done' && turn.result) {
      bodyHost.replaceChildren(renderQueryBody(turn));
      turn.ui._lastDraft = null;
      turn.ui._lastStatus = turn.status;
    } else {
      clearNode(bodyHost);
      turn.ui._lastDraft = null;
      turn.ui._lastStatus = turn.status;
    }
  } else {
    const needsRender =
      turn.ui._lastDraft !== content ||
      turn.ui._lastStatus !== turn.status ||
      turn.ui._lastRestored !== turn.restored ||
      turn.ui._lastView !== activeView ||
      turn.ui._lastHasTabs !== tabs;
    if (content) {
      if (needsRender) {
        const answerEl = h('div', { class: 'answer-content' });
        renderMarkdown(answerEl, content, {
          onCitation: (uid) => focusSource(turn, uid),
        });
        if (showCursor) answerEl.appendChild(h('span', { class: 'stream-cursor', 'aria-hidden': 'true' }));
        if (usePreRepair) {
          const viewEl = h('div', { class: 'answer-view' });
          viewEl.appendChild(
            h(
              'p',
              { class: 'answer-view-note', role: 'note' },
              h('strong', { text: 'Pre-repair draft.' }),
              ' Draft before deterministic verification repair; not the verified or saved answer.'
            )
          );
          viewEl.appendChild(answerEl);
          bodyHost.replaceChildren(viewEl);
        } else {
          bodyHost.replaceChildren(answerEl);
        }
      } else if (showCursor) {
        // draft unchanged: cursor already present if previously streaming
      }
      turn.ui._lastDraft = content;
      turn.ui._lastStatus = turn.status;
      turn.ui._lastRestored = turn.restored;
      turn.ui._lastView = activeView;
      turn.ui._lastHasTabs = tabs;
    } else {
      clearNode(bodyHost);
      turn.ui._lastDraft = null;
      turn.ui._lastStatus = turn.status;
      turn.ui._lastRestored = turn.restored;
      turn.ui._lastView = activeView;
      turn.ui._lastHasTabs = tabs;
    }
  }

  renderResponseActions(turn);
  renderTurnExtras(turn);
  if (turn.ui._lastActivityHidden !== turn.ui.activityLine.hidden) {
    turn.ui._lastActivityHidden = turn.ui.activityLine.hidden;
  }
  if (stick) scrollToBottom(false);
}

function scheduleTurnRender(turn) {
  if (!turn || !turn.ui) return;
  if (turn._raf) return;
  turn._raf = window.requestAnimationFrame(() => {
    turn._raf = 0;
    updateAssistantTurn(turn);
  });
}

function cancelScheduledRender(turn) {
  if (turn && turn._raf) {
    window.cancelAnimationFrame(turn._raf);
    turn._raf = 0;
  }
}

// ------------------------------------------------------- inspector helpers

function isNearBottom() {
  if (!dom.messages) return true;
  return dom.messages.scrollHeight - dom.messages.scrollTop - dom.messages.clientHeight < 120;
}

function scrollToBottom(force = false) {
  if (!dom.messages) return;
  if (force || isNearBottom()) {
    dom.messages.scrollTop = dom.messages.scrollHeight;
  }
}

function panelPlaceholder(strongText, bodyText) {
  return h(
    'p',
    { class: 'panel-placeholder' },
    strongText ? h('strong', { text: strongText }) : null,
    bodyText || ''
  );
}

function panelHeading(label, count) {
  return h(
    'h3',
    { class: 'panel-heading' },
    h('span', { text: label }),
    count !== null && count !== undefined ? h('span', { class: 'count', text: String(count) }) : null
  );
}

function addPanelSection(panel, title, count, children) {
  const section = h('div', { class: 'panel-section' });
  section.appendChild(panelHeading(title, count));
  appendChildren(section, children);
  panel.appendChild(section);
  return section;
}

function formatMapping(mapping) {
  if (!mapping || typeof mapping !== 'object') return '';
  const oldUids = Array.isArray(mapping.old_uids) ? mapping.old_uids.join(', ') : '';
  const suffix = mapping.mapping_type ? ` (${mapping.mapping_type})` : '';
  return `${mapping.new_uid || '?'} → ${oldUids || '?'}${suffix}`;
}

function humanizeKey(key) {
  return String(key || '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

// -------------------------------------------------------------- tab state

function updateTabVisibility() {
  if (!dom.tabButtons || !dom.panels) return;
  const visible = [];
  for (const name of TAB_ORDER) {
    const button = dom.tabButtons[name];
    if (!button) continue;
    const show = featureVisible(name);
    button.hidden = !show;
    if (show) visible.push(name);
  }
  if (!state.activeTab || !visible.includes(state.activeTab)) {
    state.activeTab = visible.length ? visible[0] : null;
  }
  for (const name of TAB_ORDER) {
    const button = dom.tabButtons[name];
    const panel = dom.panels[name];
    const selected = state.activeTab === name;
    if (button) {
      button.setAttribute('aria-selected', selected ? 'true' : 'false');
      button.tabIndex = selected ? 0 : -1;
    }
    if (panel) panel.hidden = !selected;
  }
  if (dom.inspectorEmpty) dom.inspectorEmpty.hidden = Boolean(state.activeTab);
}

function selectTab(name, options = {}) {
  if (!featureVisible(name)) return;
  state.activeTab = name;
  updateTabVisibility();
  renderActivePanel();
  if (options.focus && dom.tabButtons[name]) dom.tabButtons[name].focus();
}

function ensureActiveTab() {
  if (!state.activeTab || !featureVisible(state.activeTab)) {
    updateTabVisibility();
  }
}

function selectTurn(turn) {
  const previous = state.selectedTurn;
  if (previous && previous.ui && previous.ui.root) {
    previous.ui.root.classList.remove('is-inspected');
  }
  state.selectedTurn = turn || null;
  if (turn && turn.ui && turn.ui.root) {
    turn.ui.root.classList.add('is-inspected');
  }
  renderActivePanel();
}

function openInspector() {
  const mobile =
    typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 1080px)').matches;
  if (!mobile) return;
  document.body.classList.add('inspector-open');
  if (dom.inspectorBackdrop) dom.inspectorBackdrop.hidden = false;
  if (dom.inspectorToggle) dom.inspectorToggle.setAttribute('aria-expanded', 'true');
}

function closeInspector() {
  document.body.classList.remove('inspector-open');
  if (dom.inspectorBackdrop) dom.inspectorBackdrop.hidden = true;
  if (dom.inspectorToggle) dom.inspectorToggle.setAttribute('aria-expanded', 'false');
}

function focusSource(turn, uid) {
  if (!turn) return;
  if (turn.restored) {
    toast('Sources are not stored with restored session history.');
    return;
  }
  if (!state.toggles.sources) {
    toast('Turn on “Sources & citations” in Features to inspect retrieved blocks.');
    return;
  }
  selectTurn(turn);
  selectTab('sources');
  openInspector();
  const cards = dom.panels.sources
    ? Array.from(dom.panels.sources.querySelectorAll('.source-card'))
    : [];
  const card = cards.find((node) => node.dataset.uid === uid);
  if (!card) {
    if (turn.status === 'streaming') {
      toast('Sources attach when the turn completes — this citation has no retrieved block yet.');
    } else {
      toast(`No retrieved source block with UID ${uid}.`);
    }
    return;
  }
  card.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  card.classList.remove('flash');
  void card.offsetWidth;
  card.classList.add('flash');
  window.setTimeout(() => card.classList.remove('flash'), 1600);
}

// ------------------------------------------------------------- trace panel

function renderTraceItem(event) {
  const li = h('li', {
    class: `timeline-item kind-${event.kind}${event.stateClass ? ` ${event.stateClass}` : ''}`,
  });
  const body = h('div', { class: 'timeline-body' });
  body.appendChild(
    h(
      'div',
      { class: 'timeline-title' },
      h('span', { text: event.title }),
      event.ts ? h('span', { class: 'timeline-time', text: formatClock(event.ts) }) : null
    )
  );
  if (event.detail) body.appendChild(h('p', { class: 'timeline-detail', text: event.detail }));
  if (event.data !== undefined) {
    body.appendChild(
      h(
        'details',
        { class: 'raw-details' },
        h('summary', { text: 'Event data' }),
        h('pre', { class: 'json-pre', text: prettyJson(event.data) })
      )
    );
  }
  li.appendChild(h('span', { class: 'timeline-dot' }));
  li.appendChild(body);
  return li;
}

function timingCell(label, value) {
  return h(
    'div',
    { class: 'timing-cell' },
    h('span', { class: 'timing-label', text: label }),
    h('span', { class: 'timing-value', text: formatMs(value) })
  );
}

function statCell(label, text) {
  return h(
    'div',
    { class: 'timing-cell' },
    h('span', { class: 'timing-label', text: label }),
    h('span', { class: 'timing-value', text: text || '—' })
  );
}

function renderTracePanel(panel) {
  const turn = state.selectedTurn;
  if (!turn) {
    panel.appendChild(
      panelPlaceholder(
        'No turn selected',
        'Ask a question or choose “Case file” on a memo to see stages, model calls, tools and verifier checks.'
      )
    );
    return;
  }
  if (turn.restored) {
    panel.appendChild(
      panelPlaceholder(
        'Trace not stored',
        'Restored session history keeps only the answer text and cited UIDs. Ask a new question for a live trace.'
      )
    );
    return;
  }

  panel.appendChild(
    panelHeading('Live trace', `${turn.traceEvents.length} event${turn.traceEvents.length === 1 ? '' : 's'}`)
  );
  const trace = turn.traceData || {};
  const timings = trace.timings_ms || {};
  const timingGrid = h(
    'div',
    { class: 'timing-grid' },
    timingCell('Total', timings.total_ms),
    timingCell('Retrieval', timings.retrieval_ms),
    timingCell('Answering', timings.answering_ms),
    timingCell('Verification', timings.verification_ms),
    timingCell('Repair', timings.repair_ms),
    timingCell('Memory', timings.memory_ms)
  );
  panel.appendChild(timingGrid);

  if (turn.mode === 'ask') {
    const usage = usageTotals(turn);
    const modelName = modelForTurn(turn);
    const level =
      trace.thinking_level !== undefined && trace.thinking_level !== null
        ? String(trace.thinking_level)
        : turn.turnMeta && turn.turnMeta.thinking_level;
    const effort =
      trace.reasoning_effort !== undefined && trace.reasoning_effort !== null
        ? String(trace.reasoning_effort)
        : turn.turnMeta && turn.turnMeta.reasoning_effort;
    const usageGrid = h(
      'div',
      { class: 'timing-grid usage-grid' },
      statCell('Model', modelName),
      statCell('Total tokens', usage ? formatNumber(usage.total_tokens) : ''),
      statCell(
        'Prompt → completion',
        usage
          ? `${formatNumber(usage.prompt_tokens)} → ${formatNumber(usage.completion_tokens)}`
          : ''
      ),
      statCell('Cached tokens', usage ? formatNumber(usage.cached_tokens) : ''),
      statCell(
        'LLM calls',
        usage && usage.llm_calls !== undefined ? formatNumber(usage.llm_calls) : ''
      ),
      statCell('Thinking level', level || effort ? thinkingLevelSummary(level || '', effort) : '')
    );
    panel.appendChild(usageGrid);
  }

  const metaRow = h('div', { class: 'trace-meta-row' });
  if (turn.status === 'streaming') metaRow.appendChild(badge('Live', 'badge-brass'));
  else if (turn.status === 'done') metaRow.appendChild(badge('Complete', 'badge-teal'));
  else if (turn.status === 'error') metaRow.appendChild(badge('Error', 'badge-oxblood'));
  else if (turn.status === 'stopped') metaRow.appendChild(badge('Stopped', 'badge-brass'));
  const meta = turn.turnMeta || {};
  metaRow.appendChild(badge(`mode ${meta.mode || turn.mode}`, 'badge-muted'));
  if (typeof meta.streaming === 'boolean') {
    metaRow.appendChild(badge(`streaming ${meta.streaming ? 'on' : 'off'}`, 'badge-muted'));
  }
  if (typeof meta.thinking === 'boolean') {
    metaRow.appendChild(badge(`thinking ${meta.thinking ? 'on' : 'off'}`, 'badge-muted'));
  }
  if (Number.isFinite(Number(trace.hot_path_llm_calls))) {
    metaRow.appendChild(badge(`${trace.hot_path_llm_calls} hot-path LLM`, 'badge-muted'));
  }
  if (Number.isFinite(Number(trace.repairs)) && Number(trace.repairs) > 0) {
    metaRow.appendChild(badge(`${trace.repairs} repair${Number(trace.repairs) === 1 ? '' : 's'}`, 'badge-brass'));
  }
  if (turn.verification) {
    metaRow.appendChild(
      turn.verification.passed === false
        ? badge('verification failed', 'badge-oxblood')
        : badge('verification passed', 'badge-teal')
    );
  }
  panel.appendChild(metaRow);

  if (!turn.traceEvents.length) {
    panel.appendChild(
      panelPlaceholder('Waiting for events…', 'Stages will appear here as the turn progresses.')
    );
    return;
  }
  const timeline = h('ol', { class: 'timeline' });
  turn.traceEvents.forEach((event) => timeline.appendChild(renderTraceItem(event)));
  panel.appendChild(timeline);

  if (trace && Object.keys(trace).length) {
    panel.appendChild(
      h(
        'details',
        { class: 'raw-details' },
        h('summary', { text: 'Final trace payload' }),
        h('pre', { class: 'json-pre', text: prettyJson(trace) })
      )
    );
  }
}

// ------------------------------------------------------------ sources panel

function renderSourceCard(turn, block, cited) {
  const content = String(block.markdown_content || '');
  const isStub = Boolean(block.stub) || block.has_full_text === false;
  const card = h('article', {
    class: `source-card${cited ? ' is-cited' : ''}${isStub ? ' is-stub' : ''}`,
    dataset: { uid: block.uid },
  });
  const head = h('div', { class: 'source-head' });
  head.appendChild(h('span', { class: 'source-uid', text: block.uid }));
  if (block.entity_type) head.appendChild(badge(block.entity_type, 'badge-muted'));
  if (block.statute_code) head.appendChild(badge(block.statute_code));
  if (block.mapping_type) head.appendChild(badge(`maps ${block.mapping_type}`, 'badge-brass'));
  if (block.stub) head.appendChild(badge('stub · full text not loaded', 'badge-brass'));
  else if (block.has_full_text === false) head.appendChild(badge('full text not loaded', 'badge-brass'));
  if (cited) head.appendChild(badge('cited', 'badge-oxblood'));
  card.appendChild(head);

  card.appendChild(h('h3', { class: 'source-title', text: block.title || '(untitled block)' }));
  if (block.context_header) {
    card.appendChild(h('p', { class: 'source-context', text: block.context_header }));
  }
  if (block.mapping_type || block.mapping_remarks) {
    const remarks = block.mapping_remarks ? ` — ${block.mapping_remarks}` : '';
    const kind = block.mapping_type ? `Mapping (${block.mapping_type})` : 'Mapping';
    card.appendChild(h('p', { class: 'source-context', text: `${kind}${remarks}` }));
  }
  const metaParts = [];
  if (block.section_number) metaParts.push(`Section ${block.section_number}`);
  if (Array.isArray(block.page_range) && block.page_range.length === 2) {
    metaParts.push(`pp. ${block.page_range[0]}–${block.page_range[1]}`);
  }
  if (block.authority_tier) metaParts.push(block.authority_tier);
  if (metaParts.length) card.appendChild(h('p', { class: 'source-meta', text: metaParts.join(' · ') }));

  const contentEl = h('div', {
    class: 'source-content',
    text: content || (isStub ? '(full statutory text is not loaded in the KB)' : '(empty content)'),
  });
  card.appendChild(contentEl);

  const foot = h('div', { class: 'source-foot' });
  const pageText = Array.isArray(block.page_range) && block.page_range.length === 2 ? `pp. ${block.page_range[0]}–${block.page_range[1]}` : '';
  foot.appendChild(h('span', { class: 'source-page', text: pageText }));
  if (content.length > 420) {
    let expanded = false;
    const toggle = h('button', {
      type: 'button',
      class: 'source-toggle',
      text: 'Expand',
      'aria-expanded': 'false',
      onClick: () => {
        expanded = !expanded;
        contentEl.classList.toggle('is-expanded', expanded);
        toggle.textContent = expanded ? 'Collapse' : 'Expand';
        toggle.setAttribute('aria-expanded', expanded ? 'true' : 'false');
      },
    });
    foot.appendChild(toggle);
  } else {
    foot.appendChild(h('span'));
  }
  card.appendChild(foot);
  return card;
}

function renderSourcesPanel(panel) {
  const turn = state.selectedTurn;
  if (!turn) {
    panel.appendChild(
      panelPlaceholder(
        'No turn selected',
        'Retrieved context blocks with provenance, mapping flags and stub disclosures appear here.'
      )
    );
    return;
  }
  if (turn.restored) {
    panel.appendChild(
      panelPlaceholder(
        'Sources not stored',
        'Restored session history keeps the answer and cited UIDs only. Ask a new question to inspect sources.'
      )
    );
    return;
  }
  const blocks = Array.isArray(turn.blocks) ? turn.blocks : [];
  if (turn.mode === 'ask' && turn.status === 'streaming' && !blocks.length) {
    panel.appendChild(
      panelPlaceholder(
        'Sources pending',
        'Retrieved context blocks attach to the memo as soon as the turn completes.'
      )
    );
    return;
  }
  panel.appendChild(
    panelHeading(
      'Retrieved context',
      `${blocks.length} block${blocks.length === 1 ? '' : 's'}`
    )
  );
  if (!blocks.length) {
    panel.appendChild(
      panelPlaceholder(
        turn.mode === 'query' ? 'No blocks retrieved' : 'No context blocks',
        'No context blocks were returned for this turn.'
      )
    );
    return;
  }
  const cited = new Set();
  (turn.citations || []).forEach((citation) => {
    const uid = typeof citation === 'string' ? citation : citation.uid;
    if (uid) cited.add(uid);
  });
  blocks.forEach((block) => panel.appendChild(renderSourceCard(turn, block, cited.has(block.uid))));
}

// ------------------------------------------------------------ session panel

const PROFILE_SLOTS = [
  ['assessee_type', 'Assessee type'],
  ['tax_regime', 'Tax regime'],
  ['assessment_year', 'Assessment year'],
  ['residential_status', 'Residential status'],
];

function chipList(items) {
  return h(
    'div',
    { class: 'chip-list' },
    items.map((item) => h('span', { class: 'uid-chip', text: String(item) }))
  );
}

function profileSlotRow(name, label, slot) {
  const evidence = slot.evidence_quote
    ? `“${truncate(slot.evidence_quote, 140)}”`
    : 'no evidence quote';
  const source = slot.source_turn !== null && slot.source_turn !== undefined ? `turn ${slot.source_turn}` : 'turn —';
  const confidence = Number.isFinite(Number(slot.confidence))
    ? `${Math.round(Number(slot.confidence) * 100)}%`
    : '—';
  return h(
    'div',
    { class: 'slot-row' },
    h('span', { class: 'slot-name', text: label || humanizeKey(name) }),
    h(
      'div',
      { class: 'slot-body' },
      h('span', { class: 'slot-value', text: slot.value ?? '—' }),
      h('span', { class: 'slot-evidence', text: `${evidence} · ${source} · confidence ${confidence}` })
    )
  );
}

function contextSlotRow(name, valueNode) {
  return h(
    'div',
    { class: 'slot-row' },
    h('span', { class: 'slot-name', text: humanizeKey(name) }),
    h('div', { class: 'slot-body' }, valueNode)
  );
}

function renderSessionPanel(panel) {
  panel.appendChild(panelHeading('Session memory', state.sessionId || ''));
  const session = state.sessionState;
  if (!session) {
    panel.appendChild(
      panelPlaceholder('Session unavailable', 'Session state has not been loaded from the server.')
    );
    return;
  }
  const turns = Array.isArray(session.turns) ? session.turns : [];
  const ctx = session.active_context || {};
  const overview = h(
    'div',
    { class: 'session-stats' },
    h(
      'div',
      { class: 'timing-cell' },
      h('span', { class: 'timing-label', text: 'Turns in buffer' }),
      h('span', { class: 'timing-value', text: String(turns.length) })
    ),
    h(
      'div',
      { class: 'timing-cell' },
      h('span', { class: 'timing-label', text: 'Active UIDs' }),
      h('span', {
        class: 'timing-value',
        text: String(Array.isArray(ctx.active_uids) ? ctx.active_uids.length : 0),
      })
    ),
    h(
      'div',
      { class: 'timing-cell' },
      h('span', { class: 'timing-label', text: 'Updated' }),
      h('span', { class: 'timing-value', text: shortDate(session.updated_at) })
    ),
    h(
      'div',
      { class: 'timing-cell' },
      h('span', { class: 'timing-label', text: 'Tokens (est.)' }),
      h('span', { class: 'timing-value', text: formatNumber(session.token_estimate || 0) })
    )
  );
  panel.appendChild(overview);

  const selected = state.selectedTurn;
  const delta = selected && selected.stmDelta ? selected.stmDelta : null;
  if (delta) {
    const lines = [];
    const applied = Array.isArray(delta.applied_slots) ? delta.applied_slots : [];
    lines.push(`Applied slots: ${applied.length ? applied.join(', ') : 'none'}`);
    if (delta.profile && typeof delta.profile === 'object') {
      const profileKeys = Object.keys(delta.profile).filter((key) => delta.profile[key]);
      if (profileKeys.length) {
        lines.push(`Profile slots set: ${profileKeys.join(', ')}`);
      }
    }
    lines.push(`Rolling summary updated: ${delta.summary_updated ? 'yes' : 'no'}`);
    if (Number.isFinite(Number(delta.turn_count))) lines.push(`Turn count: ${delta.turn_count}`);
    const working = delta.working_memory || {};
    if (working.active_section) lines.push(`Active section: ${working.active_section}`);
    if (working.active_mapping) lines.push(`Active mapping: ${formatMapping(working.active_mapping)}`);
    if (Array.isArray(working.last_provisos) && working.last_provisos.length) {
      lines.push(`Last provisos: ${working.last_provisos.join(', ')}`);
    }
    if (working.recent_topic) lines.push(`Recent topic: ${working.recent_topic}`);
    addPanelSection(
      panel,
      'This turn',
      null,
      h(
        'div',
        { class: 'delta-box' },
        lines.map((line) => h('div', { text: line }))
      )
    );
  }

  const profile = session.profile || {};
  const slotRows = [];
  for (const [name, label] of PROFILE_SLOTS) {
    if (profile[name]) slotRows.push(profileSlotRow(name, label, profile[name]));
  }
  if (profile.extras && typeof profile.extras === 'object') {
    for (const [name, slot] of Object.entries(profile.extras)) {
      if (slot) slotRows.push(profileSlotRow(name, humanizeKey(name), slot));
    }
  }
  addPanelSection(
    panel,
    'Taxpayer profile',
    slotRows.length || null,
    slotRows.length
      ? slotRows
      : h('p', {
          class: 'empty-line',
          text: 'No profile slots captured yet. Mention assessee type, regime, assessment year or residency.',
        })
  );

  const contextChildren = [];
  if (ctx.active_section) {
    contextChildren.push(
      contextSlotRow('active_section', h('span', { class: 'slot-value', text: ctx.active_section }))
    );
  }
  if (ctx.active_mapping) {
    contextChildren.push(
      contextSlotRow(
        'active_mapping',
        h('span', { class: 'slot-value', text: formatMapping(ctx.active_mapping) })
      )
    );
  }
  if (ctx.recent_topic) {
    contextChildren.push(
      contextSlotRow('recent_topic', h('span', { class: 'slot-value', text: ctx.recent_topic }))
    );
  }
  if (Array.isArray(ctx.last_provisos) && ctx.last_provisos.length) {
    contextChildren.push(contextSlotRow('last_provisos', chipList(ctx.last_provisos)));
  }
  if (Array.isArray(ctx.active_uids) && ctx.active_uids.length) {
    contextChildren.push(contextSlotRow('active_uids', chipList(ctx.active_uids)));
  }
  addPanelSection(
    panel,
    'Working memory',
    null,
    contextChildren.length
      ? contextChildren
      : h('p', { class: 'empty-line', text: 'No active legal context yet.' })
  );

  const summary = session.rolling_summary
    ? h('p', { class: 'summary-quote', text: session.rolling_summary })
    : h('p', { class: 'empty-line', text: 'No rolling summary yet.' });
  addPanelSection(panel, 'Rolling summary', null, summary);

  const turnRows = turns.map((turn) => {
    const isAssistant = turn.role === 'assistant';
    return h(
      'div',
      { class: `turn-row${isAssistant ? ' is-assistant' : ''}` },
      h('span', {
        class: 'turn-role',
        text: `${turn.role} · turn ${turn.turn_index}`,
      }),
      h('p', { class: 'turn-text', text: turn.content || '' })
    );
  });
  addPanelSection(
    panel,
    'Conversation buffer',
    turns.length || null,
    turnRows.length
      ? h('div', { class: 'turns-list' }, turnRows)
      : h('p', { class: 'empty-line', text: 'No conversation turns stored yet.' })
  );
}

// ----------------------------------------------------------- thinking panel

function createThinkingCopyButton(block) {
  const button = h(
    'button',
    {
      type: 'button',
      class: 'thinking-copy-btn',
      title: 'Copy reasoning text',
      'aria-label': `Copy reasoning from call ${block.call} to clipboard`,
    },
    svgIcon('copy'),
    svgIcon('check')
  );
  button.disabled = !String(block.text || '').trim();
  button.addEventListener('click', () => {
    copyTextWithFeedback(block.text, button, {
      successMessage: `Reasoning from call ${block.call} copied to clipboard.`,
      announceMessage: `Reasoning from call ${block.call} copied to clipboard.`,
      emptyMessage: 'No reasoning text to copy yet.',
    });
  });
  return button;
}

function renderThinkingPanel(panel) {
  const turn = state.selectedTurn;
  const count = turn && Array.isArray(turn.thinkingBlocks) ? turn.thinkingBlocks.length : 0;
  panel.appendChild(panelHeading('Model thinking', count || null));
  if (!turn) {
    panel.appendChild(
      panelPlaceholder(
        'No turn selected',
        'Enable “Show thinking” and ask a question to stream ephemeral model reasoning here.'
      )
    );
    return;
  }
  if (turn.restored) {
    panel.appendChild(
      panelPlaceholder(
        'Thinking not stored',
        'Reasoning is ephemeral and never written to session history, traces, citations or exports.'
      )
    );
    return;
  }
  if (!(state.caps && state.caps.thinking_allowed)) {
    panel.appendChild(
      panelPlaceholder(
        'Thinking gated by server',
        'Restart the UI with --allow-thinking or set WEB_ALLOW_THINKING=true to enable model thinking diagnostics.'
      )
    );
    return;
  }
  if (!state.toggles.thinking) {
    panel.appendChild(
      panelPlaceholder(
        'Thinking toggle off',
        'Turn on “Show thinking” in Features to request ephemeral reasoning_content for the next turn.'
      )
    );
    return;
  }
  panel.appendChild(
    h('p', {
      class: 'diagnostic-banner',
      text: 'Ephemeral model reasoning — unverified diagnostic output. Never part of the answer, trace, citations, session or exports.',
    })
  );
  const blocks = Array.isArray(turn.thinkingBlocks) ? turn.thinkingBlocks : [];
  if (!blocks.length) {
    if (turn.status === 'streaming') {
      panel.appendChild(
        panelPlaceholder(
          'Waiting for reasoning…',
          'No reasoning_content has arrived yet for this turn.'
        )
      );
    } else {
      panel.appendChild(
        panelPlaceholder(
          'No reasoning captured',
          'The model returned no reasoning_content for this turn, or thinking was toggled off when the turn started.'
        )
      );
    }
    turn.thinkingRendered = false;
    turn.thinkingDom = new Map();
    return;
  }
  const domMap = new Map();
  blocks.forEach((block) => {
    const pre = h('pre', { class: 'thinking-text', text: block.text });
    const copyButton = createThinkingCopyButton(block);
    pre._copyButton = copyButton;
    domMap.set(block.key, pre);
    panel.appendChild(
      h(
        'div',
        { class: 'thinking-block' },
        h(
          'div',
          { class: 'thinking-head' },
          h('span', { text: `Reasoning · call ${block.call}` }),
          h(
            'div',
            { class: 'thinking-head-tools' },
            h('span', { class: 'thinking-call', text: block.promptVersion || '' }),
            copyButton
          )
        ),
        pre
      )
    );
  });
  turn.thinkingDom = domMap;
  turn.thinkingRendered = true;
}

// ---------------------------------------------------------------- raw panel

function renderRawPanel(panel) {
  const turn = state.selectedTurn;
  const count = turn && Array.isArray(turn.rawEvents) ? turn.rawEvents.length : 0;
  panel.appendChild(panelHeading('Raw SSE events', count || null));
  if (!turn) {
    panel.appendChild(
      panelPlaceholder(
        'No turn selected',
        'Every Server-Sent Event envelope received for the selected live turn is listed here.'
      )
    );
    return;
  }
  if (turn.restored) {
    panel.appendChild(
      panelPlaceholder(
        'Events not stored',
        'Restored session history has no SSE event log. Ask a new question with Raw events enabled.'
      )
    );
    return;
  }
  const events = Array.isArray(turn.rawEvents) ? turn.rawEvents : [];
  if (!events.length) {
    panel.appendChild(
      panelPlaceholder(
        turn.status === 'streaming' ? 'Waiting for events…' : 'No events recorded',
        'Envelope frames from POST /api/chat/stream will appear here.'
      )
    );
    return;
  }
  const list = h('ul', { class: 'raw-list' });
  events.forEach((raw, index) => {
    const details = h('details', { class: 'raw-item' });
    const pre = h('pre');
    let filled = false;
    const fill = () => {
      if (filled) return;
      filled = true;
      pre.textContent = prettyJson(raw);
    };
    details.addEventListener('toggle', () => {
      if (details.open) fill();
    });
    const isLiveLatest =
      turn.status === 'streaming' && index === events.length - 1 && raw.type !== 'done' && raw.type !== 'error';
    if (isLiveLatest) {
      details.open = true;
      fill();
    }
    details.appendChild(
      h(
        'summary',
        null,
        h('span', { class: 'raw-seq', text: `#${raw.seq ?? index + 1}` }),
        h('span', { class: 'raw-type', text: raw.type || raw.event || 'event' }),
        h('span', { class: 'raw-time', text: formatClock(raw.ts) })
      )
    );
    details.appendChild(pre);
    list.appendChild(details);
  });
  panel.appendChild(list);
}

// ------------------------------------------------------------ panel router

function renderActivePanel() {
  if (!dom.inspectorBody) return;
  updateTabVisibility();
  if (!state.activeTab) {
    if (dom.inspectorEmpty) {
      dom.inspectorEmpty.replaceChildren(
        h('strong', { text: 'No case-file panels visible' }),
        'Turn on Trace timeline, Sources & citations, Session memory, Thinking or Raw events in Features.'
      );
    }
    return;
  }
  const panel = dom.panels[state.activeTab];
  if (!panel) return;
  clearNode(panel);
  switch (state.activeTab) {
    case 'trace':
      renderTracePanel(panel);
      break;
    case 'sources':
      renderSourcesPanel(panel);
      break;
    case 'session':
      renderSessionPanel(panel);
      break;
    case 'thinking':
      renderThinkingPanel(panel);
      break;
    case 'raw_events':
      renderRawPanel(panel);
      break;
    default:
      break;
  }
}

// ------------------------------------------------------ SSE + event intake

async function consumeEventStream(response, onEnvelope) {
  if (!response.body) {
    throw new Error('Streaming response has no readable body.');
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let dataLines = [];

  const dispatch = () => {
    if (!dataLines.length) return;
    const payload = dataLines.join('\n');
    dataLines = [];
    try {
      const envelope = JSON.parse(payload);
      if (envelope && typeof envelope === 'object') onEnvelope(envelope);
    } catch (_err) {
      /* ignore malformed frame payloads; stream guards terminal below */
    }
  };

  const processLine = (line) => {
    if (line === '') {
      dispatch();
      return;
    }
    if (line.startsWith(':')) return;
    const colon = line.indexOf(':');
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? '' : line.slice(colon + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'data') dataLines.push(value);
  };

  const feedLines = (text) => {
    buffer += text;
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';
    for (const rawLine of lines) {
      processLine(rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine);
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      if (value) feedLines(decoder.decode(value, { stream: true }));
    }
    const tail = decoder.decode();
    if (tail) feedLines(tail);
    if (buffer) {
      processLine(buffer.endsWith('\r') ? buffer.slice(0, -1) : buffer);
      buffer = '';
    }
    dispatch();
  } finally {
    try {
      reader.releaseLock();
    } catch (_err) {
      /* ignore */
    }
  }
}

function pushTrace(turn, kind, title, detail, data, ts, stateClass) {
  turn.traceEvents.push({
    kind,
    title,
    detail: detail || '',
    data,
    ts: ts || new Date().toISOString(),
    stateClass: stateClass || '',
  });
}

function stageDetail(data) {
  const parts = [];
  if (data.blocks !== undefined) parts.push(`blocks=${data.blocks}`);
  if (data.max_tool_calls !== undefined) parts.push(`max_tool_calls=${data.max_tool_calls}`);
  if (data.llm_calls !== undefined) parts.push(`llm_calls=${data.llm_calls}`);
  if (data.tools !== undefined) parts.push(`tools=${data.tools}`);
  if (data.passed !== undefined) parts.push(`passed=${data.passed}`);
  if (data.failures !== undefined) parts.push(`failures=${data.failures}`);
  if (data.calls !== undefined) parts.push(`calls=${data.calls}`);
  if (data.turn_count !== undefined) parts.push(`turn_count=${data.turn_count}`);
  if (Array.isArray(data.applied_slots) && data.applied_slots.length) {
    parts.push(`applied_slots=${data.applied_slots.join(',')}`);
  }
  if (data.duration_ms !== undefined) parts.push(`duration=${formatMs(data.duration_ms)}`);
  return parts.join(' · ');
}

function llmCallDetail(data) {
  const usage = data.usage || {};
  const promptTokens = usage.prompt_tokens ?? 0;
  const completionTokens = usage.completion_tokens ?? 0;
  const parts = [];
  if (data.model) parts.push(`model=${data.model}`);
  if (data.duration_ms !== undefined) parts.push(formatMs(data.duration_ms));
  parts.push(`tokens ${promptTokens}→${completionTokens}`);
  if (data.cached) parts.push('cached');
  if (Number(data.attempts) > 1) parts.push(`attempts=${data.attempts}`);
  if (data.finish_reason) parts.push(`finish=${data.finish_reason}`);
  if (Array.isArray(data.tool_calls) && data.tool_calls.length) {
    parts.push(`tools=[${data.tool_calls.join(', ')}]`);
  }
  return parts.join(' · ');
}

function verificationDetail(data) {
  const parts = [];
  const checks = data.checks && typeof data.checks === 'object' ? data.checks : {};
  const keys = Object.keys(checks);
  if (keys.length) {
    const passed = keys.filter((key) => checks[key]).length;
    parts.push(`checks ${passed}/${keys.length}`);
  }
  const failures = Array.isArray(data.hard_failures) ? data.hard_failures : [];
  failures.forEach((failure) => {
    const code = failure && failure.code ? `${failure.code}: ` : '';
    const message = failure && failure.message ? failure.message : '';
    parts.push(`${code}${message}`.trim());
  });
  const warnings = Array.isArray(data.warnings) ? data.warnings : [];
  warnings.slice(0, 3).forEach((warning) => parts.push(`warning: ${warning}`));
  return parts.filter(Boolean).join(' · ');
}

function refreshPanelsAfter(turn, panels) {
  if (state.selectedTurn !== turn) return;
  if (state.activeTab && panels.includes(state.activeTab)) {
    renderActivePanel();
  }
}

function schedulePanelRefresh(turn) {
  if (!turn || turn._panelRaf) return;
  turn._panelRaf = window.requestAnimationFrame(() => {
    turn._panelRaf = 0;
    if (state.selectedTurn === turn && state.activeTab === 'raw_events') {
      renderActivePanel();
    }
  });
}

function processThinkingEvent(turn, data) {
  const call = data.call ?? 0;
  const promptVersion = data.prompt_version || '';
  const key = `${call}|${promptVersion}`;
  let block = turn.thinkingBlocks.find((item) => item.key === key);
  let isNew = false;
  if (!block) {
    block = { key, call, promptVersion, text: '' };
    turn.thinkingBlocks.push(block);
    isNew = true;
  }
  block.text += String(data.text || '');

  if (state.selectedTurn === turn && state.activeTab === 'thinking') {
    if (!isNew && turn.thinkingRendered && turn.thinkingDom && turn.thinkingDom.has(key)) {
      const pre = turn.thinkingDom.get(key);
      const stick = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 48;
      pre.textContent = block.text;
      if (pre._copyButton) pre._copyButton.disabled = !block.text.trim();
      if (stick) pre.scrollTop = pre.scrollHeight;
    } else {
      renderActivePanel();
    }
  }
  if (state.selectedTurn === turn && state.activeTab === 'raw_events') {
    schedulePanelRefresh(turn);
  }
  updateTurnChrome(turn);
}

function processDoneEvent(turn, data, ts) {
  const mode = data.mode || turn.mode;
  if (turn.mode === 'query' || mode === 'query') {
    const result = data.result || {};
    turn.result = result;
    turn.blocks = Array.isArray(result.blocks) ? result.blocks : [];
    turn.traceData = result.trace || {};
    turn.activeStage = 'retrieval';
    turn.stageStatus = 'done';
    pushTrace(
      turn,
      'done',
      'Retrieval complete',
      `${turn.blocks.length} block${turn.blocks.length === 1 ? '' : 's'} · ${formatMs(turn.queryDurationMs)}`,
      {
        blocks: turn.blocks.length,
        ranked_uids: Array.isArray(turn.traceData.ranked_uids)
          ? turn.traceData.ranked_uids.length
          : undefined,
        duration_ms: turn.queryDurationMs,
      },
      ts
    );
  } else {
    const answer = data.answer || {};
    turn.answer = answer;
    turn.draft = typeof answer.answer === 'string' ? answer.answer : turn.draft || '';
    if (typeof answer.pre_repair_answer === 'string' && answer.pre_repair_answer.trim()) {
      turn.preRepairAnswer = answer.pre_repair_answer;
    }
    turn.answerView = 'final';
    turn.blocks = Array.isArray(answer.blocks) ? answer.blocks : [];
    turn.citations = Array.isArray(answer.citations) ? answer.citations : [];
    if (answer.verification) turn.verification = answer.verification;
    turn.warnings = Array.isArray(answer.warnings) ? answer.warnings : turn.warnings;
    turn.traceData = answer.trace && typeof answer.trace === 'object' ? answer.trace : {};
    if (answer.stm_delta && typeof answer.stm_delta === 'object') {
      turn.stmDelta = answer.stm_delta;
    }
    turn.activeStage = 'memory';
    turn.stageStatus = 'done';
    const timings = turn.traceData.timings_ms || {};
    const passed = turn.verification ? turn.verification.passed !== false : true;
    const usage = usageTotals(turn);
    const parts = [];
    if (Number.isFinite(Number(timings.total_ms))) parts.push(formatMs(timings.total_ms));
    parts.push(`${turn.blocks.length} source${turn.blocks.length === 1 ? '' : 's'}`);
    parts.push(`${turn.citations.length} citation${turn.citations.length === 1 ? '' : 's'}`);
    parts.push(`verification ${passed ? 'passed' : 'failed'}`);
    if (usage) parts.push(`${formatNumber(usage.total_tokens)} tokens`);
    pushTrace(
      turn,
      'done',
      'Turn complete',
      parts.join(' · '),
      {
        llm_calls: answer.llm_calls,
        repairs: turn.traceData.repairs,
        verification_passed: passed,
        session_id: answer.session_id,
        model: modelForTurn(turn) || undefined,
        total_tokens: usage ? usage.total_tokens : undefined,
      },
      ts
    );
  }
  turn.status = 'done';
  cancelScheduledRender(turn);
  updateAssistantTurn(turn);
  if (state.selectedTurn === turn) renderActivePanel();
}

function processEnvelope(turn, envelope) {
  turn.rawEvents.push(envelope);
  if (!turn.turnId && envelope.turn_id) turn.turnId = envelope.turn_id;
  const type = envelope.type || envelope.event || '';
  const data = envelope.data && typeof envelope.data === 'object' ? envelope.data : {};
  const ts = envelope.ts || new Date().toISOString();

  switch (type) {
    case 'turn_started': {
      const level = data.thinking_level ? String(data.thinking_level) : null;
      const effort = data.reasoning_effort ? String(data.reasoning_effort) : null;
      turn.turnMeta = {
        mode: data.mode || turn.mode,
        streaming: Boolean(data.streaming),
        thinking: Boolean(data.thinking),
        thinking_level: level,
        reasoning_effort: effort,
      };
      const levelNote =
        turn.turnMeta.mode === 'ask' && (level || effort)
          ? ` · ${thinkingLevelSummary(level || '', effort)}`
          : '';
      const attached = Array.isArray(data.attachments) ? data.attachments.length : 0;
      const attachmentNote = attached ? ` · attachments ${attached}` : '';
      pushTrace(
        turn,
        'turn',
        'Turn started',
        `${turn.turnMeta.mode} · streaming ${turn.turnMeta.streaming ? 'on' : 'off'} · thinking ${turn.turnMeta.thinking ? 'on' : 'off'}${levelNote}${attachmentNote}`,
        data,
        ts
      );
      updateTurnChrome(turn);
      refreshPanelsAfter(turn, ['trace', 'raw_events']);
      break;
    }
    case 'stage': {
      const name = data.name || '';
      const status = data.status || 'start';
      turn.activeStage = name || turn.activeStage;
      turn.stageStatus = status;
      turn.stageData = data;
      const label = STAGE_LABELS[name] || humanizeKey(name || 'stage');
      const title = `${label} · ${status === 'done' ? 'done' : 'started'}`;
      const detail = stageDetail(data);
      if (name === 'retrieval' && status === 'done' && Number.isFinite(Number(data.duration_ms))) {
        if (turn.mode === 'query') turn.queryDurationMs = Number(data.duration_ms);
      }
      pushTrace(turn, 'stage', title, detail, data, ts, status === 'done' && data.passed === false ? 'failed' : '');
      updateTurnChrome(turn);
      updateComposerForStage(turn, name, status, data);
      refreshPanelsAfter(turn, ['trace', 'raw_events', 'session']);
      break;
    }
    case 'thinking': {
      processThinkingEvent(turn, data);
      break;
    }
    case 'llm_call': {
      const index = data.index !== undefined ? data.index : '?';
      if (!Array.isArray(turn.llmCalls)) turn.llmCalls = [];
      turn.llmCalls.push({
        index: data.index,
        prompt_version: data.prompt_version || '',
        model: data.model || '',
        usage: data.usage && typeof data.usage === 'object' ? data.usage : {},
      });
      pushTrace(
        turn,
        'llm',
        `LLM call #${index} · ${data.prompt_version || 'model'}`,
        llmCallDetail(data),
        data,
        ts
      );
      updateAssistantTurn(turn);
      refreshPanelsAfter(turn, ['trace', 'raw_events']);
      break;
    }
    case 'answer_snapshot': {
      const stage = data.stage || 'pre_repair';
      const text = typeof data.text === 'string' ? data.text : '';
      if (stage === 'pre_repair' && text.trim()) turn.preRepairAnswer = text;
      pushTrace(
        turn,
        'snapshot',
        'Pre-repair draft captured',
        text ? `${text.length} characters` : '',
        { stage, characters: text.length },
        ts
      );
      updateTurnChrome(turn);
      refreshPanelsAfter(turn, ['trace', 'raw_events']);
      break;
    }
    case 'answer_reset': {
      const reason = RESET_REASONS[data.reason] || data.reason || 'reset';
      pushTrace(
        turn,
        'reset',
        `Draft reset · ${reason}`,
        data.call !== undefined ? `call #${data.call}` : '',
        data,
        ts
      );
      if (
        data.reason === 'repair' &&
        !turn.preRepairAnswer &&
        typeof turn.draft === 'string' &&
        turn.draft.trim()
      ) {
        turn.preRepairAnswer = turn.draft;
      }
      turn.draft = '';
      cancelScheduledRender(turn);
      updateAssistantTurn(turn);
      refreshPanelsAfter(turn, ['trace', 'raw_events']);
      break;
    }
    case 'answer_delta': {
      turn.draft += String(data.text || '');
      if (!turn.ui || !turn.ui.root) break;
      scheduleTurnRender(turn);
      if (state.selectedTurn === turn && state.activeTab === 'raw_events') {
        schedulePanelRefresh(turn);
      }
      break;
    }
    case 'tool_call': {
      pushTrace(
        turn,
        'tool_call',
        `Tool call · ${data.name || 'tool'}`,
        JSON.stringify(data.arguments ?? {}),
        data,
        ts
      );
      refreshPanelsAfter(turn, ['trace', 'raw_events']);
      break;
    }
    case 'tool_result': {
      const parts = [`${data.block_count ?? 0} block${data.block_count === 1 ? '' : 's'}`];
      if (data.error) parts.push(`error: ${data.error}`);
      if (Array.isArray(data.block_uids) && data.block_uids.length) {
        parts.push(`uids: ${truncate(data.block_uids.join(', '), 140)}`);
      }
      pushTrace(
        turn,
        'tool_result',
        `Tool result · ${data.name || 'tool'}`,
        parts.join(' · '),
        data,
        ts
      );
      refreshPanelsAfter(turn, ['trace', 'raw_events']);
      break;
    }
    case 'verification': {
      const stage = data.stage || 'initial';
      const passed = Boolean(data.passed);
      turn.verification = data;
      pushTrace(
        turn,
        'verification',
        `Verification · ${stage} ${passed ? 'passed' : 'failed'}`,
        verificationDetail(data),
        data,
        ts,
        passed ? 'passed' : 'failed'
      );
      refreshPanelsAfter(turn, ['trace', 'raw_events']);
      break;
    }
    case 'stm_update': {
      const delta = data.delta && typeof data.delta === 'object' ? data.delta : null;
      turn.stmDelta = delta;
      turn.stageStatus = 'done';
      const applied = delta && Array.isArray(delta.applied_slots) ? delta.applied_slots : [];
      const detail = delta
        ? `applied_slots=${applied.length ? applied.join(',') : 'none'} · summary_updated=${Boolean(delta.summary_updated)} · turn_count=${delta.turn_count ?? '?'}`
        : '';
      pushTrace(turn, 'stm', 'Session memory updated', detail, data, ts);
      updateComposerStatus('Updating session memory…', true);
      refreshPanelsAfter(turn, ['trace', 'raw_events', 'session']);
      break;
    }
    case 'warning': {
      const message = String(data.message || '').trim();
      if (message && !turn.warnings.includes(message)) turn.warnings.push(message);
      pushTrace(turn, 'warning', 'Warning', message, data, ts);
      refreshPanelsAfter(turn, ['trace', 'raw_events']);
      break;
    }
    case 'error': {
      turn.status = 'error';
      turn.error = {
        message: String(data.message || 'The turn failed.'),
        kind: String(data.kind || 'Error'),
      };
      pushTrace(
        turn,
        'error',
        'Stream error',
        `${turn.error.kind}: ${turn.error.message}`,
        data,
        ts
      );
      cancelScheduledRender(turn);
      updateAssistantTurn(turn);
      updateComposerStatus('Turn failed — see the memo for details.', false);
      if (state.selectedTurn === turn) renderActivePanel();
      return true;
    }
    case 'done': {
      processDoneEvent(turn, data, ts);
      return true;
    }
    default: {
      if (state.selectedTurn === turn && state.activeTab === 'raw_events') {
        schedulePanelRefresh(turn);
      }
      break;
    }
  }
  return false;
}

// ------------------------------------------- browser-saved sessions

function normalizeIsoTimestamp(value, fallback) {
  if (typeof value === 'string' && value) {
    const time = Date.parse(value);
    if (Number.isFinite(time)) return new Date(time).toISOString();
  }
  return fallback;
}

function sanitizeSavedTurn(raw) {
  if (!raw || typeof raw !== 'object') return null;
  if (typeof raw.question !== 'string' || typeof raw.answer !== 'string') return null;
  const question = raw.question.trim().slice(0, SAVED_SESSION_LIMITS.maxQuestionChars);
  const answer = raw.answer;
  if (!question || !answer.trim() || answer.length > SAVED_SESSION_LIMITS.maxAnswerChars) return null;
  const cited = [];
  if (Array.isArray(raw.citedUids)) {
    for (const value of raw.citedUids) {
      if (cited.length >= SAVED_SESSION_LIMITS.maxCitedUids) break;
      if (typeof value !== 'string') continue;
      const uid = value.trim().slice(0, SAVED_SESSION_LIMITS.maxUidChars);
      if (uid && !cited.includes(uid)) cited.push(uid);
    }
  }
  let preRepairAnswer = null;
  if (typeof raw.preRepairAnswer === 'string') {
    const candidate = raw.preRepairAnswer;
    if (
      candidate.trim() &&
      candidate.length <= SAVED_SESSION_LIMITS.maxAnswerChars &&
      candidate.trim() !== answer.trim()
    ) {
      preRepairAnswer = candidate;
    }
  }
  const turn = {
    question,
    answer,
    citedUids: cited,
    verified: typeof raw.verified === 'boolean' ? raw.verified : null,
  };
  if (preRepairAnswer) turn.preRepairAnswer = preRepairAnswer;
  return turn;
}

function deriveSavedSessionTitle(turns) {
  const first = Array.isArray(turns) && turns.length ? turns[0].question : '';
  const title = String(first || '').replace(/\s+/g, ' ').trim();
  return truncate(title || 'Untitled session', SAVED_SESSION_LIMITS.maxTitleChars);
}

function sanitizeSavedSession(raw, fallbackTime) {
  if (!raw || typeof raw !== 'object') return null;
  const sessionId = typeof raw.sessionId === 'string' ? raw.sessionId.trim() : '';
  if (!SESSION_ID_RE.test(sessionId)) return null;
  const rawTurns = Array.isArray(raw.turns)
    ? raw.turns.slice(0, SAVED_SESSION_LIMITS.maxTurnsPerSession)
    : [];
  const turns = [];
  for (const rawTurn of rawTurns) {
    const turn = sanitizeSavedTurn(rawTurn);
    if (turn) turns.push(turn);
  }
  if (!turns.length) return null;
  const createdAt = normalizeIsoTimestamp(raw.createdAt, fallbackTime);
  const updatedAt = normalizeIsoTimestamp(raw.updatedAt, createdAt);
  let title =
    typeof raw.title === 'string' ? raw.title.trim().slice(0, SAVED_SESSION_LIMITS.maxTitleChars) : '';
  if (!title) title = deriveSavedSessionTitle(turns);
  return { sessionId, title, createdAt, updatedAt, turns };
}

function sanitizeSavedSessionList(parsed) {
  if (!parsed || typeof parsed !== 'object' || !Array.isArray(parsed.sessions)) return null;
  const now = new Date().toISOString();
  const seen = new Set();
  const sessions = [];
  for (const item of parsed.sessions) {
    const clean = sanitizeSavedSession(item, now);
    if (!clean || seen.has(clean.sessionId)) continue;
    seen.add(clean.sessionId);
    sessions.push(clean);
  }
  sessions.sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt));
  return sessions.slice(0, SAVED_SESSION_LIMITS.maxSessions);
}

function loadSavedSessions() {
  const current = readStoredJSON(SAVED_SESSIONS_KEY, null);
  if (
    current &&
    typeof current === 'object' &&
    current.version === SAVED_SESSIONS_VERSION
  ) {
    const sessions = sanitizeSavedSessionList(current);
    if (sessions) return sessions;
  }
  const legacy = readStoredJSON(LEGACY_SAVED_SESSIONS_KEY, null);
  if (
    legacy &&
    typeof legacy === 'object' &&
    legacy.version === LEGACY_SAVED_SESSIONS_VERSION
  ) {
    const sessions = sanitizeSavedSessionList(legacy);
    if (sessions) {
      persistSavedSessions(sessions);
      return sessions;
    }
  }
  return [];
}

function savedStorageFailure(result) {
  if (result && result.reason === 'too-large') {
    return 'Saved sessions are too large for browser storage. Delete a saved session or start a new session.';
  }
  if (result && result.reason === 'limit') {
    return `Saved session limit reached (${SAVED_SESSION_LIMITS.maxSessions}). Delete a saved session first.`;
  }
  if (result && result.reason === 'quota') {
    return 'Browser storage is full. Delete a saved session to free space.';
  }
  if (result && result.reason === 'unavailable') {
    return 'Browser storage is unavailable (private mode or blocked). Could not save the session.';
  }
  return 'Could not save the session in this browser.';
}

function persistSavedSessions(sessions) {
  const payload = { version: SAVED_SESSIONS_VERSION, sessions };
  const serialized = JSON.stringify(payload);
  if (serialized.length > SAVED_SESSION_LIMITS.maxTotalChars) {
    const result = { ok: false, reason: 'too-large' };
    return { ...result, message: savedStorageFailure(result) };
  }
  const stored = tryWriteStoredText(SAVED_SESSIONS_KEY, serialized);
  if (!stored.ok) {
    const err = stored.error;
    const quota = Boolean(
      err &&
        (err.name === 'QuotaExceededError' ||
          err.name === 'NS_ERROR_DOM_QUOTA_REACHED' ||
          err.code === 22 ||
          err.code === 1014)
    );
    const result = { ok: false, reason: quota ? 'quota' : 'unavailable', error: err };
    return { ...result, message: savedStorageFailure(result) };
  }
  removeStored(LEGACY_SAVED_SESSIONS_KEY);
  return { ok: true };
}

function findSavedSession(sessionId) {
  if (!sessionId) return null;
  return state.savedSessions.find((entry) => entry.sessionId === sessionId) || null;
}

function activeSavedSelectValue() {
  return state.sessionId && findSavedSession(state.sessionId) ? state.sessionId : '';
}

function extractCitationUid(citation) {
  if (typeof citation === 'string') return citation.trim();
  if (citation && typeof citation === 'object' && typeof citation.uid === 'string') {
    return citation.uid.trim();
  }
  return '';
}

function buildSnapshotTurns() {
  const turns = [];
  for (const turn of state.turns) {
    if (!turn || turn.mode !== 'ask' || turn.status !== 'done') continue;
    const question = String(turn.question || '').trim();
    const answer = turn.answer && typeof turn.answer.answer === 'string' ? turn.answer.answer : '';
    if (!question || !answer.trim()) continue;
    if (answer.length > SAVED_SESSION_LIMITS.maxAnswerChars) {
      throw new Error('One answer is too large to save in browser storage.');
    }
    if (turns.length >= SAVED_SESSION_LIMITS.maxTurnsPerSession) {
      throw new Error(
        `A saved session can hold at most ${SAVED_SESSION_LIMITS.maxTurnsPerSession} exchanges.`
      );
    }
    const rawCitations =
      Array.isArray(turn.citations) && turn.citations.length
        ? turn.citations
        : turn.answer && Array.isArray(turn.answer.citations)
          ? turn.answer.citations
          : [];
    const citedUids = [];
    for (const citation of rawCitations) {
      const uid = extractCitationUid(citation);
      if (!uid || uid.length > SAVED_SESSION_LIMITS.maxUidChars || citedUids.includes(uid)) {
        continue;
      }
      if (citedUids.length >= SAVED_SESSION_LIMITS.maxCitedUids) break;
      citedUids.push(uid);
    }
    const verification = turn.verification || (turn.answer && turn.answer.verification) || null;
    const verified =
      verification && typeof verification.passed === 'boolean' ? verification.passed : null;
    const rawPreRepair =
      typeof turn.preRepairAnswer === 'string'
        ? turn.preRepairAnswer
        : turn.answer && typeof turn.answer.pre_repair_answer === 'string'
          ? turn.answer.pre_repair_answer
          : '';
    let preRepairAnswer = '';
    if (
      rawPreRepair.trim() &&
      rawPreRepair.length <= SAVED_SESSION_LIMITS.maxAnswerChars &&
      rawPreRepair.trim() !== answer.trim()
    ) {
      preRepairAnswer = rawPreRepair;
    }
    const record = {
      question: question.slice(0, SAVED_SESSION_LIMITS.maxQuestionChars),
      answer,
      citedUids,
      verified,
    };
    if (preRepairAnswer) record.preRepairAnswer = preRepairAnswer;
    turns.push(record);
  }
  return turns;
}

function snapshotTurnsSignature(turns) {
  return JSON.stringify(Array.isArray(turns) ? turns : []);
}

function upsertSavedSession(turns) {
  const sessionId = state.sessionId;
  if (!sessionId || !SESSION_ID_RE.test(sessionId)) {
    return { ok: false, reason: 'no-session', message: 'No active session to save yet.' };
  }
  const existing = findSavedSession(sessionId);
  if (!existing && state.savedSessions.length >= SAVED_SESSION_LIMITS.maxSessions) {
    const result = { ok: false, reason: 'limit' };
    return { ...result, message: savedStorageFailure(result) };
  }
  const now = new Date().toISOString();
  const entry = {
    sessionId,
    title: existing ? existing.title : deriveSavedSessionTitle(turns),
    createdAt: existing ? existing.createdAt : now,
    updatedAt: now,
    turns,
  };
  const next = existing
    ? state.savedSessions.map((item) => (item.sessionId === sessionId ? entry : item))
    : [entry, ...state.savedSessions];
  next.sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt));
  const saved = persistSavedSessions(next);
  if (!saved.ok) return saved;
  state.savedSessions = next;
  return { ok: true, entry, updated: Boolean(existing) };
}

function sessionsBusy() {
  return Boolean(state.activeTurn || state.sending || state.resetting);
}

function saveCurrentSession(options = {}) {
  const silent = Boolean(options.silent);
  if (sessionsBusy()) {
    if (!silent) toast('Wait for the current turn to finish before saving.');
    return { ok: false, reason: 'busy' };
  }
  let turns;
  try {
    turns = buildSnapshotTurns();
  } catch (err) {
    const message = friendlyError(err);
    if (!silent) toast(message);
    return { ok: false, reason: 'invalid', message };
  }
  if (!turns.length) {
    if (!silent) toast('Nothing to save yet — finish an Ask turn first.');
    return { ok: false, reason: 'empty' };
  }
  const result = upsertSavedSession(turns);
  if (!result.ok) {
    if (!silent) toast(result.message);
    updateSavedSessionControls();
    return result;
  }
  updateSavedSessionControls();
  if (!silent) {
    const message = result.updated
      ? 'Session updated in this browser.'
      : 'Session saved in this browser.';
    toast(message);
    announce(message);
  }
  return result;
}

function autoSaveCurrentSessionForLeave() {
  if (!state.sessionId || !SESSION_ID_RE.test(state.sessionId)) return true;
  let turns;
  try {
    turns = buildSnapshotTurns();
  } catch (_err) {
    return true;
  }
  if (!turns.length) return true;
  const existing = findSavedSession(state.sessionId);
  if (existing && snapshotTurnsSignature(existing.turns) === snapshotTurnsSignature(turns)) {
    return true;
  }
  const result = upsertSavedSession(turns);
  updateSavedSessionControls();
  if (result.ok) {
    toast('Current session saved in this browser.');
    return true;
  }
  if (typeof window.confirm !== 'function') return true;
  return window.confirm(
    'Could not save the current session in this browser. Continue and leave the visible conversation unsaved?'
  );
}

function autoUpdateSavedSessionAfterTurn() {
  if (!state.sessionId || sessionsBusy()) return;
  const existing = findSavedSession(state.sessionId);
  if (!existing) return;
  let turns;
  try {
    turns = buildSnapshotTurns();
  } catch (err) {
    toast(`Could not update saved session: ${friendlyError(err)}`);
    return;
  }
  if (!turns.length || snapshotTurnsSignature(turns) === snapshotTurnsSignature(existing.turns)) {
    return;
  }
  const result = upsertSavedSession(turns);
  if (!result.ok) toast(`Could not update saved session: ${result.message}`);
  updateSavedSessionControls();
}

function deleteSavedSessionLocal(sessionId) {
  const entry = findSavedSession(sessionId);
  if (!entry) return { ok: true, deleted: false };
  const next = state.savedSessions.filter((item) => item.sessionId !== sessionId);
  const saved = persistSavedSessions(next);
  if (!saved.ok) return saved;
  state.savedSessions = next;
  return { ok: true, deleted: true };
}

function deleteCurrentSavedCopy() {
  if (sessionsBusy()) return;
  const entry = findSavedSession(state.sessionId);
  if (!entry) return;
  if (typeof window.confirm === 'function') {
    const ok = window.confirm(
      `Delete the browser-saved copy of “${entry.title}”? Server session memory is not changed.`
    );
    if (!ok) return;
  }
  const result = deleteSavedSessionLocal(entry.sessionId);
  if (!result.ok) {
    toast(result.message || savedStorageFailure(result));
    return;
  }
  updateComposerState();
  toast('Saved copy deleted from this browser.');
  announce('Saved copy deleted from this browser.');
}

function renderSavedSessionsSelect() {
  if (!dom.savedSessionsSelect) return;
  const activeId = activeSavedSelectValue();
  const listKey = state.savedSessions
    .map((entry) => `${entry.sessionId}:${entry.updatedAt}:${entry.turns.length}`)
    .join('|');
  const key = `${activeId}\u0000${listKey}`;
  if (state.savedSelectKey === key) return;
  state.savedSelectKey = key;
  const options = [];
  const placeholder = document.createElement('option');
  placeholder.value = '';
  placeholder.textContent = state.savedSessions.length
    ? `Saved sessions (${state.savedSessions.length})…`
    : 'No saved sessions';
  options.push(placeholder);
  state.savedSessions.forEach((entry) => {
    const option = document.createElement('option');
    option.value = entry.sessionId;
    const count = entry.turns.length;
    option.textContent = `${truncate(entry.title || 'Untitled session', 48)} · ${count} ${
      count === 1 ? 'exchange' : 'exchanges'
    } · ${shortDate(entry.updatedAt)}`;
    option.title = `${entry.title}\nSaved ${shortDate(entry.updatedAt)} · ${entry.sessionId}`;
    options.push(option);
  });
  dom.savedSessionsSelect.replaceChildren(...options);
  dom.savedSessionsSelect.value = activeId;
}

function updateSavedSessionControls() {
  const entry = findSavedSession(state.sessionId);
  const busy = Boolean(state.activeTurn || state.sending || state.resetting || !state.ready);
  let turns = [];
  let snapshotError = '';
  try {
    turns = buildSnapshotTurns();
  } catch (err) {
    snapshotError = friendlyError(err);
    turns = [];
  }
  const hasTurns = turns.length > 0;
  const dirty = hasTurns && (!entry || snapshotTurnsSignature(turns) !== snapshotTurnsSignature(entry.turns));
  if (dom.saveSession) {
    dom.saveSession.disabled = busy || !hasTurns || !dirty;
    dom.saveSession.textContent = entry ? (dirty ? 'Save changes' : 'Saved') : 'Save session';
    dom.saveSession.classList.toggle('is-saved', Boolean(entry && !dirty));
    let title = 'Save this conversation in your browser';
    if (snapshotError) title = snapshotError;
    else if (entry && !dirty) title = `Saved in this browser (${shortDate(entry.updatedAt)})`;
    else if (entry && dirty) title = 'Save changes to the browser copy of this session';
    else if (!hasTurns) title = 'Finish an Ask turn before saving';
    dom.saveSession.title = title;
  }
  if (dom.deleteSavedSession) {
    dom.deleteSavedSession.hidden = !entry;
    dom.deleteSavedSession.disabled = busy;
    dom.deleteSavedSession.title = entry
      ? `Delete the browser-saved copy “${entry.title}” (server memory is unchanged)`
      : '';
  }
  renderSavedSessionsSelect();
  if (dom.savedSessionsSelect) {
    dom.savedSessionsSelect.disabled = busy || !state.savedSessions.length;
  }
}

function serverSessionHasMemory(session) {
  if (!session || typeof session !== 'object') return false;
  const turns = Array.isArray(session.turns) ? session.turns : [];
  if (turns.some((turn) => turn && (turn.role === 'assistant' || turn.role === 'user'))) return true;
  const profile = session.profile || {};
  if (profile.assessee_type || profile.tax_regime || profile.assessment_year || profile.residential_status) {
    return true;
  }
  if (profile.extras && Object.keys(profile.extras).length) return true;
  return Boolean(session.rolling_summary);
}

function serverMemoryMatchesSaved(session, entry) {
  const turns = session && Array.isArray(session.turns) ? session.turns : [];
  const assistantContents = turns
    .filter((turn) => turn && turn.role === 'assistant')
    .map((turn) => String(turn.content || '').trim())
    .filter(Boolean);
  const latest =
    entry && Array.isArray(entry.turns) && entry.turns.length
      ? String(entry.turns[entry.turns.length - 1].answer || '').trim()
      : '';
  if (assistantContents.length) {
    if (!latest) return true;
    return assistantContents.some((text) => text === latest);
  }
  return serverSessionHasMemory(session);
}

function buildSavedRestoreBanner(entry, options = {}) {
  const count = Array.isArray(entry.turns) ? entry.turns.length : 0;
  const when = shortDate(entry.updatedAt);
  const base = `Restored ${count} saved exchange${
    count === 1 ? '' : 's'
  } from browser storage (saved ${when}). Live trace, sources and thinking were not stored.`;
  if (options.serverUnreachable) {
    return `${base} Server session state could not be loaded; new answers will use the current server session if it still exists.`;
  }
  if (options.memoryActive === true) {
    return `${base} Server session memory is active for this conversation.`;
  }
  if (options.memoryActive === false) {
    return `${base} Server-side memory for this session is expired, reset, or differs, so new answers start a fresh server-side conversation; earlier visible turns are not sent to the model.`;
  }
  return base;
}

function renderSavedSnapshot(entry, options = {}) {
  clearRenderedMessages();
  state.memoSeq = 0;
  state.turns = [];
  state.selectedTurn = null;
  state.pendingAttachments = [];
  renderPendingAttachments();
  const records = Array.isArray(entry.turns) ? entry.turns : [];
  const nodes = [];
  for (const record of records) {
    const turn = makeSnapshotTurn(record);
    state.turns.push(turn);
    nodes.push(createUserMessage(String(record.question || '')));
    const node = createAssistantTurn(turn);
    nodes.push(node);
    updateAssistantTurn(turn);
  }
  if (nodes.length) {
    dom.emptyState.hidden = true;
    nodes.forEach((node) => dom.messages.appendChild(node));
    scrollToBottom(true);
  } else {
    dom.emptyState.hidden = false;
  }
  setSessionBanner(options.banner || buildSavedRestoreBanner(entry, {}));
  if (options.closeInspectorPanel) closeInspector();
  renderActivePanel();
  updateAttachmentVisibility();
  updateComposerState();
}

async function syncLoadedSavedSession(entry, seq) {
  try {
    const data = await fetchJSON(`/api/sessions/${encodeURIComponent(entry.sessionId)}`, {
      headers: { Accept: 'application/json' },
    });
    if (seq !== state.sessionLoadSeq || state.sessionId !== entry.sessionId) return;
    if (!data || !data.session || data.session.session_id !== entry.sessionId) return;
    state.sessionState = data.session;
    if (state.activeTab === 'session') renderActivePanel();
    const memoryActive = serverMemoryMatchesSaved(data.session, entry);
    setSessionBanner(buildSavedRestoreBanner(entry, { memoryActive }));
  } catch (_err) {
    if (seq !== state.sessionLoadSeq || state.sessionId !== entry.sessionId) return;
    setSessionBanner(buildSavedRestoreBanner(entry, { serverUnreachable: true }));
  }
}

function loadSavedSession(sessionId) {
  if (sessionsBusy()) {
    toast('Wait for the current turn to finish before switching sessions.');
    return false;
  }
  const entry = findSavedSession(sessionId);
  if (!entry) {
    toast('That saved session is no longer available in this browser.');
    updateSavedSessionControls();
    return false;
  }
  if (entry.sessionId === state.sessionId) {
    updateSavedSessionControls();
    return true;
  }
  if (!autoSaveCurrentSessionForLeave()) {
    updateSavedSessionControls();
    return false;
  }
  const seq = ++state.sessionLoadSeq;
  state.sessionId = entry.sessionId;
  state.sessionState = null;
  writeStoredString(STORAGE_KEYS.session, state.sessionId);
  renderSessionHeader();
  renderSavedSnapshot(entry, {
    banner: buildSavedRestoreBanner(entry, {}),
    closeInspectorPanel: true,
  });
  updateComposerStatus('Ready · saved session restored from browser.', false);
  toast(`Switched to “${truncate(entry.title, 60)}”.`);
  announce(`Restored saved session ${entry.title}.`);
  updateComposerState();
  syncLoadedSavedSession(entry, seq);
  return true;
}

function handleSavedSessionSelectChange() {
  if (!dom.savedSessionsSelect) return;
  const target = String(dom.savedSessionsSelect.value || '');
  if (!target) {
    dom.savedSessionsSelect.value = activeSavedSelectValue();
    return;
  }
  if (target === state.sessionId && findSavedSession(target)) {
    dom.savedSessionsSelect.value = activeSavedSelectValue();
    return;
  }
  const loaded = loadSavedSession(target);
  if (!loaded) dom.savedSessionsSelect.value = activeSavedSelectValue();
}

function handleSavedSessionsStorageChange(event) {
  if (
    event &&
    event.key !== null &&
    event.key !== SAVED_SESSIONS_KEY &&
    event.key !== LEGACY_SAVED_SESSIONS_KEY
  ) {
    return;
  }
  state.savedSessions = loadSavedSessions();
  state.savedSelectKey = '';
  updateComposerState();
}

// ---------------------------------------------------- session + composer UI

function renderSessionHeader() {
  if (!dom.sessionId) return;
  dom.sessionId.textContent = state.sessionId || '—';
  dom.sessionId.title = state.sessionId
    ? `Session ${state.sessionId} · short-term memory`
    : 'No session yet';
}

function setSessionBanner(text, isError = false) {
  if (!dom.sessionBanner) return;
  if (!text) {
    dom.sessionBanner.hidden = true;
    dom.sessionBanner.textContent = '';
    state.bannerError = false;
    return;
  }
  dom.sessionBanner.hidden = false;
  dom.sessionBanner.textContent = text;
  state.bannerError = Boolean(isError);
}

function adoptSession(session) {
  state.sessionId = session.session_id;
  state.sessionState = session;
  writeStoredString(STORAGE_KEYS.session, session.session_id);
  renderSessionHeader();
}

function clearRenderedMessages() {
  dom.messages.querySelectorAll('.message').forEach((node) => node.remove());
}

function applyFreshSession(session) {
  state.sessionLoadSeq += 1;
  adoptSession(session);
  state.memoSeq = 0;
  state.selectedTurn = null;
  state.turns = [];
  state.pendingAttachments = [];
  renderPendingAttachments();
  clearRenderedMessages();
  setSessionBanner('');
  dom.emptyState.hidden = false;
  closeInspector();
  renderActivePanel();
  updateAttachmentVisibility();
  updateComposerState();
}

function renderRestoredSession() {
  clearRenderedMessages();
  state.memoSeq = 0;
  state.turns = [];
  state.selectedTurn = null;
  const turns = state.sessionState && Array.isArray(state.sessionState.turns)
    ? state.sessionState.turns
    : [];
  const nodes = [];
  let pendingQuestion = '';
  for (const rawTurn of turns) {
    if (!rawTurn || typeof rawTurn !== 'object') continue;
    if (rawTurn.role === 'user') {
      pendingQuestion = String(rawTurn.content || '');
      nodes.push(createUserMessage(pendingQuestion));
    } else if (rawTurn.role === 'assistant') {
      const restored = makeRestoredTurn(rawTurn, pendingQuestion, 'server');
      pendingQuestion = '';
      state.turns.push(restored);
      const node = createAssistantTurn(restored);
      nodes.push(node);
      updateAssistantTurn(restored);
    }
  }
  if (nodes.length) {
    dom.emptyState.hidden = true;
    nodes.forEach((node) => dom.messages.appendChild(node));
    setSessionBanner(
      `Restored ${turns.length} stored turn${turns.length === 1 ? '' : 's'} from session ${state.sessionId}. Live trace, sources and thinking were not stored with session history.`
    );
    scrollToBottom(true);
  } else {
    dom.emptyState.hidden = false;
    setSessionBanner('');
  }
  renderActivePanel();
}

async function createServerSession() {
  const data = await fetchJSON('/api/sessions', {
    method: 'POST',
    headers: { Accept: 'application/json' },
  });
  if (!data || !data.session || !data.session.session_id) {
    throw new Error('The server returned an invalid session payload.');
  }
  return data.session;
}

async function initSession() {
  state.sessionId = null;
  state.sessionState = null;
  const stored = readStoredString(STORAGE_KEYS.session);
  if (stored) {
    if (SESSION_ID_RE.test(stored)) {
      const saved = findSavedSession(stored);
      try {
        const data = await fetchJSON(`/api/sessions/${encodeURIComponent(stored)}`, {
          headers: { Accept: 'application/json' },
        });
        if (data && data.session && data.session.session_id) {
          adoptSession(data.session);
          const serverTurns = Array.isArray(data.session.turns) ? data.session.turns : [];
          const assistantContents = serverTurns
            .filter((item) => item && item.role === 'assistant')
            .map((item) => String(item.content || '').trim())
            .filter(Boolean);
          const latestSavedAnswer =
            saved && saved.turns.length
              ? String(saved.turns[saved.turns.length - 1].answer || '').trim()
              : '';
          const serverHasNewer =
            Boolean(saved) &&
            assistantContents.length > 0 &&
            Boolean(latestSavedAnswer) &&
            !assistantContents.some((text) => text === latestSavedAnswer);
          if (saved && !serverHasNewer) {
            const memoryActive = serverMemoryMatchesSaved(data.session, saved);
            renderSavedSnapshot(saved, {
              banner: buildSavedRestoreBanner(saved, { memoryActive }),
              closeInspectorPanel: false,
            });
            updateComposerStatus(
              memoryActive
                ? 'Ready · session restored from this browser.'
                : 'Ready · session restored from this browser (server memory unavailable).'
            );
            return;
          }
          renderRestoredSession();
          updateComposerStatus('Ready · session restored.');
          return;
        }
      } catch (_err) {
        if (saved) {
          state.sessionId = stored;
          state.sessionState = null;
          writeStoredString(STORAGE_KEYS.session, stored);
          renderSessionHeader();
          renderSavedSnapshot(saved, {
            banner: buildSavedRestoreBanner(saved, { serverUnreachable: true }),
            closeInspectorPanel: false,
          });
          updateComposerStatus('Ready · session restored from this browser.');
          return;
        }
      }
    }
    removeStored(STORAGE_KEYS.session);
  }
  try {
    const session = await createServerSession();
    applyFreshSession(session);
    updateComposerStatus('Ready · ask a question.');
  } catch (err) {
    state.sessionId = null;
    state.sessionState = null;
    renderSessionHeader();
    setSessionBanner(
      `Could not load or create a session: ${friendlyError(err)}. A new session will be requested when you send a question.`,
      true
    );
    updateComposerStatus('Ready — a session will be created on first send.');
    renderActivePanel();
  }
}

async function ensureSession() {
  if (state.sessionId) return state.sessionId;
  if (!state._ensuringSession) {
    state._ensuringSession = (async () => {
      const session = await createServerSession();
      adoptSession(session);
      if (state.bannerError) setSessionBanner('');
      return state.sessionId;
    })().finally(() => {
      state._ensuringSession = null;
    });
  }
  return state._ensuringSession;
}

async function refreshSession() {
  if (!state.sessionId) return;
  const requested = state.sessionId;
  try {
    const data = await fetchJSON(`/api/sessions/${encodeURIComponent(requested)}`, {
      headers: { Accept: 'application/json' },
    });
    if (
      data &&
      data.session &&
      data.session.session_id === state.sessionId &&
      state.sessionId === requested
    ) {
      state.sessionState = data.session;
      if (state.activeTab === 'session') renderActivePanel();
    }
  } catch (_err) {
    /* silent: session panel keeps the last known snapshot */
  }
}

function updateComposerStatus(text, busy = false) {
  if (!dom.composerStatus) return;
  dom.composerStatus.textContent = text;
  dom.composerStatus.classList.toggle('is-busy', Boolean(busy));
}

function updateComposerForStage(turn, name, status, data) {
  if (state.activeTurn !== turn || turn.detached) return;
  if (turn.mode === 'query') {
    if (status === 'done') updateComposerStatus('Context retrieved.', false);
    else updateComposerStatus('Retrieving context blocks…', true);
    return;
  }
  if (name === 'retrieval') {
    updateComposerStatus(
      status === 'done' ? 'Context retrieved — composing…' : 'Retrieving context blocks…',
      true
    );
  } else if (name === 'answering') {
    updateComposerStatus(
      status === 'done' ? 'Answer drafted — verifying citations…' : 'Streaming grounded answer…',
      true
    );
  } else if (name === 'verification') {
    if (status === 'done') {
      updateComposerStatus(
        data.passed === false
          ? 'Verification flagged issues — repairing…'
          : 'Verified — updating session memory…',
        true
      );
    } else {
      updateComposerStatus('Verifying citations…', true);
    }
  } else if (name === 'repair') {
    if (status === 'done') {
      updateComposerStatus(
        data.passed === false
          ? 'Repair did not pass verification.'
          : 'Repair verified — updating session memory…',
        true
      );
    } else {
      updateComposerStatus('Repairing answer against verified context…', true);
    }
  } else if (name === 'memory') {
    updateComposerStatus('Updating session memory…', true);
  }
}

function updateComposerState() {
  if (!dom.sendBtn) return;
  const busy = Boolean(state.activeTurn);
  const sending = Boolean(state.sending);
  const hasText = Boolean(dom.composerInput.value.trim());
  dom.sendBtn.disabled = busy || sending || !state.ready || !hasText || state.resetting;
  dom.sendBtn.hidden = busy;
  if (dom.stopBtn) {
    dom.stopBtn.hidden = !busy;
    if (busy) dom.stopBtn.disabled = false;
  }
  if (dom.resetSession) dom.resetSession.disabled = Boolean(state.resetting) || sending;
  if (dom.newSession) dom.newSession.disabled = Boolean(state.resetting) || sending;
  if (dom.attachBtn) dom.attachBtn.disabled = busy || sending || !state.ready || state.resetting;
  if (dom.attachmentInput) {
    const show = Boolean(dom.attachmentBar && !dom.attachmentBar.hidden);
    dom.attachmentInput.disabled = busy || sending || !state.ready || state.resetting || !show;
  }
  if (Array.isArray(dom.promptChips)) {
    dom.promptChips.forEach((chip) => {
      chip.disabled = busy || sending || !state.ready || Boolean(state.resetting);
    });
  }
  updateSavedSessionControls();
}

function updateComposerPlaceholder() {
  if (!dom.composerInput) return;
  const query = dom.modeSelect && dom.modeSelect.value === 'query';
  dom.composerInput.placeholder = query
    ? 'Retrieve context blocks for a topic, section, rule or form…'
    : 'Ask about a provision, rule, form, or section mapping…';
  if (dom.budgetSelect) {
    dom.budgetSelect.disabled = query;
    dom.budgetSelect.title = query
      ? 'Thinking level applies to Ask mode only.'
      : 'Thinking level for Ask mode: Low/Mid/High select the gateway reasoning_effort tier.';
  }
  if (dom.maxToolCallsInput) {
    dom.maxToolCallsInput.disabled = query;
    dom.maxToolCallsInput.title = query
      ? 'Max tool calls applies to Ask mode only.'
      : 'Maximum tool calls in the Ask reasoning loop (0 disables tools). Blank uses SERVING_MAX_TOOL_CALLS.';
  }
}

function adjustComposerRows() {
  if (!dom.composerInput) return;
  const value = dom.composerInput.value || '';
  const lines = value.split('\n');
  let rows = 0;
  lines.forEach((line) => {
    rows += Math.max(1, Math.ceil(line.length / 72));
  });
  dom.composerInput.rows = Math.min(6, Math.max(1, rows));
}

function stopActiveTurn(options = {}) {
  const turn = state.activeTurn;
  if (!turn) return;
  if (options.detach) turn.detached = true;
  if (turn.controller) turn.controller.abort();
  if (!options.detach) {
    if (dom.stopBtn) dom.stopBtn.disabled = true;
    updateComposerStatus('Stopping…', true);
  }
}

// --------------------------------------------------------------- send flow

async function sendCurrentMessage() {
  if (state.activeTurn || state.resetting || state.sending) {
    if (state.activeTurn) toast('A turn is already in progress. Stop it or wait for it to finish.');
    return;
  }
  if (!state.ready || !state.caps) {
    toast('The local server is not ready yet.');
    return;
  }
  const text = dom.composerInput.value.trim();
  if (!text) {
    dom.composerInput.focus();
    return;
  }
  const maxChars = state.caps.limits.message_chars || 8000;
  if (text.length > maxChars) {
    toast(`Message is too long (${text.length}/${maxChars} characters).`);
    dom.composerInput.focus();
    return;
  }
  const mode = dom.modeSelect.value === 'query' ? 'query' : 'ask';
  if (mode === 'ask' && !state.caps.llm_enabled) {
    toast('Ask mode is unavailable because the LLM is disabled. Switch to Query mode.');
    return;
  }
  const topkRaw = dom.topkInput.value.trim();
  let topK = null;
  if (topkRaw) {
    const parsed = Number(topkRaw);
    const maxK = state.caps.limits.top_k || 50;
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > maxK) {
      toast(`Top K must be an integer between 1 and ${maxK}.`);
      dom.topkInput.focus();
      return;
    }
    topK = parsed;
  }
  let maxToolCalls = null;
  if (mode === 'ask' && dom.maxToolCallsInput) {
    const rawMaxCalls = dom.maxToolCallsInput.value.trim();
    if (rawMaxCalls) {
      const parsedMaxCalls = Number(rawMaxCalls);
      if (!Number.isInteger(parsedMaxCalls) || parsedMaxCalls < 0) {
        toast('Max tool calls must be an integer >= 0 (0 disables tools).');
        dom.maxToolCallsInput.focus();
        return;
      }
      maxToolCalls = parsedMaxCalls;
    }
  }
  let statute = dom.statuteInput.value.trim().toUpperCase();
  if (statute && !STATUTE_CODE_RE.test(statute)) {
    toast('Statute must be a short code such as ITA_2025.');
    dom.statuteInput.focus();
    return;
  }
  if (dom.statuteInput) dom.statuteInput.value = statute;

  const attachmentsToSend = mode === 'ask' ? state.pendingAttachments.slice() : [];
  if (mode === 'query' && state.pendingAttachments.length) {
    toast('Attachments are supported in Ask mode only and will not be sent.');
  }
  let attachmentPayloads = [];
  let sessionId;
  state.sending = true;
  updateComposerState();
  try {
    if (attachmentsToSend.length) {
      attachmentPayloads = await prepareAttachmentPayloads(attachmentsToSend);
    }
    sessionId = await ensureSession();
  } catch (err) {
    toast(friendlyError(err));
    dom.composerInput.focus();
    return;
  } finally {
    state.sending = false;
    updateComposerState();
  }
  if (!sessionId) return;

  const attachmentMeta = attachmentPayloads.map((entry) => ({
    name: entry.name,
    kind: entry.kind,
    media_type: entry.media_type,
  }));

  const toggles = effectiveToggles();
  const streamingRequested = Boolean(state.toggles.streaming);
  const thinkingRequested = mode === 'ask' && Boolean(toggles.thinking);
  const thinkingLevel = mode === 'ask' ? selectedThinkingLevel() : null;
  const thinkingInfo = thinkingLevel ? thinkingLevelOption(thinkingLevel) : null;
  const turn = makeTurn({ mode, question: text, attachments: attachmentMeta });
  makeTurnFinished(turn);
  turn.turnMeta = {
    mode,
    streaming: mode === 'ask' && streamingRequested,
    thinking: thinkingRequested,
    thinking_level: thinkingLevel,
    reasoning_effort: thinkingInfo ? thinkingInfo.reasoning_effort : null,
  };
  state.activeTurn = turn;
  state.turns.push(turn);

  dom.emptyState.hidden = true;
  const userNode = createUserMessage(text, attachmentMeta);
  const assistantNode = createAssistantTurn(turn);
  dom.messages.appendChild(userNode);
  dom.messages.appendChild(assistantNode);
  selectTurn(turn);
  updateAssistantTurn(turn);
  scrollToBottom(true);
  dom.composerInput.value = '';
  adjustComposerRows();
  if (mode === 'ask' && attachmentPayloads.length) {
    state.pendingAttachments = [];
    renderPendingAttachments();
  }
  updateAttachmentVisibility();
  updateComposerState();
  updateComposerStatus(
    mode === 'query' ? 'Retrieving context blocks…' : 'Starting turn…',
    true
  );
  announce('Question sent. Waiting for response.');

  const controller = new AbortController();
  turn.controller = controller;
  const payload = {
    message: text,
    session_id: sessionId,
    mode,
    top_k: topK,
    statute_code: statute || null,
    stream: streamingRequested,
    thinking: thinkingRequested,
    thinking_level: thinkingLevel,
  };
  if (mode === 'ask' && maxToolCalls !== null) payload.max_tool_calls = maxToolCalls;
  if (attachmentPayloads.length) payload.attachments = attachmentPayloads;
  let terminalReceived = false;

  try {
    const response = await fetch('/api/chat/stream', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    if (!response.ok) {
      throw new Error(await readErrorResponse(response));
    }
    const contentType = response.headers.get('content-type') || '';
    if (!contentType.includes('text/event-stream')) {
      throw new Error(`Unexpected response type: ${contentType || 'unknown'}`);
    }
    await consumeEventStream(response, (envelope) => {
      if (terminalReceived) return;
      const terminal = processEnvelope(turn, envelope);
      if (terminal) terminalReceived = true;
    });
    if (!terminalReceived && turn.status === 'streaming') {
      turn.status = 'error';
      turn.error = {
        message: 'The stream ended before a terminal event (done or error) arrived.',
        kind: 'StreamProtocolError',
      };
      pushTrace(
        turn,
        'error',
        'Stream error',
        turn.error.message,
        { kind: turn.error.kind },
        new Date().toISOString()
      );
      cancelScheduledRender(turn);
      if (!turn.detached) updateAssistantTurn(turn);
    }
  } catch (err) {
    if (err && err.name === 'AbortError') {
      turn.status = 'stopped';
      cancelScheduledRender(turn);
      updateAssistantTurn(turn);
      if (!turn.detached) {
        updateComposerStatus('Stopped — partial output was not saved to the session.', false);
        announce('Response stopped.');
      }
    } else {
      turn.status = 'error';
      const message = friendlyError(err);
      turn.error = {
        message,
        kind: err && err.name && err.name !== 'Error' ? err.name : 'RequestError',
      };
      pushTrace(
        turn,
        'error',
        'Request failed',
        message,
        { kind: turn.error.kind },
        new Date().toISOString()
      );
      cancelScheduledRender(turn);
      updateAssistantTurn(turn);
      if (!turn.detached) {
        updateComposerStatus('Turn failed — see the memo for details.', false);
        announce('The turn failed.');
      }
    }
  } finally {
    const wasCurrent = state.activeTurn === turn;
    if (wasCurrent) state.activeTurn = null;
    finishTurnPromise(turn);
    if (wasCurrent && !turn.detached) {
      if (turn.status === 'done') {
        if (turn.mode === 'query') {
          updateComposerStatus('Context retrieved.', false);
          announce('Context retrieved.');
        } else {
          const passed = !(turn.verification && turn.verification.passed === false);
          updateComposerStatus(
            passed
              ? 'Answer ready — verified locally.'
              : 'Answer ready — verification flagged issues; review the warnings.',
            false
          );
          announce(passed ? 'Answer complete.' : 'Answer complete with verification warnings.');
        }
        const answerSessionId = turn.answer && turn.answer.session_id;
        if (
          answerSessionId &&
          answerSessionId !== state.sessionId &&
          SESSION_ID_RE.test(String(answerSessionId))
        ) {
          state.sessionId = String(answerSessionId);
          writeStoredString(STORAGE_KEYS.session, state.sessionId);
          renderSessionHeader();
        }
        refreshSession();
        if (turn.mode === 'ask') autoUpdateSavedSessionAfterTurn();
      }
      updateComposerState();
      dom.composerInput.focus();
    }
  }
}

async function newSession() {
  if (state.resetting) return;
  if (!autoSaveCurrentSessionForLeave()) return;
  state.sessionLoadSeq += 1;
  if (state.activeTurn) {
    stopActiveTurn({ detach: true });
    state.activeTurn = null;
  }
  state.resetting = true;
  updateComposerState();
  try {
    const session = await createServerSession();
    applyFreshSession(session);
    updateComposerStatus('New session ready.', false);
    toast('New session started.');
    announce('New session started.');
  } catch (err) {
    updateComposerStatus('Could not start a new session.', false);
    toast(friendlyError(err));
  } finally {
    state.resetting = false;
    updateComposerState();
    dom.composerInput.focus();
  }
}

async function resetSession() {
  if (state.resetting) return;
  if (typeof window.confirm === 'function') {
    const ok = window.confirm(
      'Reset this session? This deletes the server-side session memory and any browser-saved copy of this conversation. This cannot be undone.'
    );
    if (!ok) return;
  }
  state.sessionLoadSeq += 1;
  state.resetting = true;
  updateComposerState();
  let oldSessionId = null;
  let serverDeleted = false;
  try {
    if (state.activeTurn) {
      const active = state.activeTurn;
      stopActiveTurn();
      await Promise.race([active.finished || Promise.resolve(), sleep(2000)]);
    }
    const sid = state.sessionId;
    oldSessionId = sid;
    if (sid) {
      let deleted = false;
      let lastError = null;
      for (let attempt = 0; attempt < 10 && !deleted; attempt += 1) {
        if (attempt > 0) await sleep(150);
        try {
          const resp = await fetch(`/api/sessions/${encodeURIComponent(sid)}`, {
            method: 'DELETE',
            headers: { Accept: 'application/json' },
          });
          if (resp.status === 409) {
            lastError = new Error(await readErrorResponse(resp));
            continue;
          }
          if (resp.ok || resp.status === 404) {
            deleted = true;
            break;
          }
          throw new Error(await readErrorResponse(resp));
        } catch (err) {
          lastError = err;
          if (attempt === 3) throw err;
        }
      }
      if (!deleted) throw lastError || new Error('Could not reset the session.');
      serverDeleted = true;
    }
    deleteSavedSessionLocal(sid);
    const session = await createServerSession();
    applyFreshSession(session);
    updateComposerStatus('Session reset — new session ready.', false);
    toast('Session reset. New session started.');
    announce('Session reset.');
  } catch (err) {
    updateComposerStatus('Reset failed.', false);
    toast(friendlyError(err));
    if (serverDeleted && oldSessionId) updateComposerState();
  } finally {
    state.resetting = false;
    updateComposerState();
    dom.composerInput.focus();
  }
}

// ------------------------------------------------------------- event wiring

function handleTabKeydown(event, name) {
  const visible = TAB_ORDER.filter((tab) => featureVisible(tab));
  const index = visible.indexOf(name);
  if (index === -1) return;
  let nextIndex = null;
  if (event.key === 'ArrowRight') nextIndex = (index + 1) % visible.length;
  else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + visible.length) % visible.length;
  else if (event.key === 'Home') nextIndex = 0;
  else if (event.key === 'End') nextIndex = visible.length - 1;
  if (nextIndex === null) return;
  event.preventDefault();
  const nextName = visible[nextIndex];
  selectTab(nextName, { focus: true });
}

function bindEvents() {
  dom.themeToggle.addEventListener('click', toggleTheme);
  if (Array.isArray(dom.textSizeButtons)) {
    dom.textSizeButtons.forEach((button, index) => {
      button.addEventListener('click', () => applyTextSize(button.dataset.textSize, true));
      button.addEventListener('keydown', (event) => handleTextSizeKeydown(event, index));
    });
  }
  dom.statsToggle.addEventListener('click', () => togglePopover('stats'));
  dom.featuresToggle.addEventListener('click', () => togglePopover('features'));

  document.querySelectorAll('[data-close-popover]').forEach((button) => {
    button.addEventListener('click', () => {
      const target = button.dataset.closePopover;
      setPopover(target === 'stats-panel' ? 'stats' : 'features', false);
    });
  });

  for (const key of TOGGLE_KEYS) {
    const input = dom.toggleInputs[key];
    if (!input) continue;
    input.addEventListener('change', () => handleToggleChange(key, input.checked));
  }

  dom.composer.addEventListener('submit', (event) => {
    event.preventDefault();
    sendCurrentMessage();
  });
  dom.composerInput.addEventListener('input', () => {
    adjustComposerRows();
    updateComposerState();
  });
  dom.composerInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!dom.sendBtn.disabled) sendCurrentMessage();
    }
  });
  dom.stopBtn.addEventListener('click', () => stopActiveTurn());
  dom.newSession.addEventListener('click', newSession);
  dom.resetSession.addEventListener('click', resetSession);
  if (dom.saveSession) dom.saveSession.addEventListener('click', () => saveCurrentSession());
  if (dom.savedSessionsSelect) {
    dom.savedSessionsSelect.addEventListener('change', handleSavedSessionSelectChange);
  }
  if (dom.deleteSavedSession) {
    dom.deleteSavedSession.addEventListener('click', deleteCurrentSavedCopy);
  }
  window.addEventListener('storage', handleSavedSessionsStorageChange);
  dom.inspectorToggle.addEventListener('click', openInspector);
  dom.inspectorClose.addEventListener('click', closeInspector);
  dom.inspectorBackdrop.addEventListener('click', closeInspector);
  dom.statuteInput.addEventListener('blur', () => {
    dom.statuteInput.value = dom.statuteInput.value.trim().toUpperCase();
  });
  dom.modeSelect.addEventListener('change', () => {
    updateComposerPlaceholder();
    updateAttachmentVisibility();
    updateComposerState();
  });
  if (dom.budgetSelect) dom.budgetSelect.addEventListener('change', updateComposerHint);

  if (dom.attachBtn && dom.attachmentInput) {
    dom.attachBtn.addEventListener('click', () => {
      if (dom.attachBtn.disabled) return;
      dom.attachmentInput.click();
    });
    dom.attachmentInput.addEventListener('change', () => {
      addPendingFiles(dom.attachmentInput.files);
      dom.attachmentInput.value = '';
    });
  }
  dom.composer.addEventListener('dragover', (event) => {
    if (!dom.attachmentBar || dom.attachmentBar.hidden) return;
    if (!event.dataTransfer) return;
    const types = Array.from(event.dataTransfer.types || []);
    if (!types.includes('Files')) return;
    event.preventDefault();
    dom.composer.classList.add('is-dragging');
  });
  dom.composer.addEventListener('dragleave', (event) => {
    if (event.target === dom.composer) dom.composer.classList.remove('is-dragging');
  });
  dom.composer.addEventListener('drop', (event) => {
    dom.composer.classList.remove('is-dragging');
    if (!dom.attachmentBar || dom.attachmentBar.hidden) return;
    const files = event.dataTransfer && event.dataTransfer.files ? event.dataTransfer.files : null;
    if (!files || !files.length) return;
    event.preventDefault();
    addPendingFiles(files);
  });
  dom.composerInput.addEventListener('paste', (event) => {
    if (!dom.attachmentBar || dom.attachmentBar.hidden) return;
    const files =
      event.clipboardData && event.clipboardData.files ? event.clipboardData.files : null;
    if (!files || !files.length) return;
    event.preventDefault();
    addPendingFiles(files);
  });

  dom.promptChips.forEach((chip) => {
    chip.addEventListener('click', () => {
      if (state.activeTurn || state.sending) {
        toast('Wait for the current turn to finish or stop it first.');
        return;
      }
      if (!state.ready) return;
      dom.composerInput.value = chip.dataset.prompt || '';
      adjustComposerRows();
      updateComposerState();
      sendCurrentMessage();
    });
  });

  for (const name of TAB_ORDER) {
    const button = dom.tabButtons[name];
    if (!button) continue;
    button.addEventListener('click', () => selectTab(name));
    button.addEventListener('keydown', (event) => handleTabKeydown(event, name));
  }

  document.addEventListener('click', (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    if (
      target.closest('.popover') ||
      target.closest('#stats-toggle') ||
      target.closest('#features-toggle')
    ) {
      return;
    }
    closePopovers();
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const popoverOpen =
      (dom.statsPanel && !dom.statsPanel.hidden) ||
      (dom.featuresPanel && !dom.featuresPanel.hidden);
    if (popoverOpen) {
      closePopovers();
      return;
    }
    if (document.body.classList.contains('inspector-open')) closeInspector();
  });

  window.addEventListener('resize', () => {
    if (
      typeof window.matchMedia === 'function' &&
      !window.matchMedia('(max-width: 1080px)').matches
    ) {
      closeInspector();
    }
  });

  window.addEventListener('pagehide', () => {
    if (state.activeTurn && state.activeTurn.controller) {
      state.activeTurn.controller.abort();
    }
  });
}

// -------------------------------------------------------------------- boot

async function init() {
  cacheDom();
  state.savedSessions = loadSavedSessions();
  renderSavedSessionsSelect();
  initTheme();
  initTextSize();
  loadToggleState();
  syncToggleInputs();
  bindEvents();
  adjustComposerRows();
  updateComposerPlaceholder();
  updateComposerState();
  updateAttachmentVisibility();
  updateTabVisibility();
  renderActivePanel();
  updateComposerStatus('Connecting to local server…', true);

  try {
    await loadCapabilities();
  } catch (err) {
    state.ready = false;
    updateComposerStatus('Offline — could not reach the local server.', false);
    setSessionBanner(
      `Could not connect to the local Virtual CA server: ${friendlyError(err)}. Start it with “virtual-ca ui” and reload this page.`,
      true
    );
    updateComposerState();
    return;
  }

  await initSession();
  state.ready = true;
  updateComposerState();
  updateComposerPlaceholder();
  loadStats({ silent: true });
  if (window.matchMedia && window.matchMedia('(min-width: 1081px)').matches) {
    dom.composerInput.focus();
  }
}

init();

