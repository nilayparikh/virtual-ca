"use strict";

/**
 * Minimal, dependency-free MCP Streamable HTTP client for Virtual CA.
 *
 * Virtual CA's MCP endpoint is stateless and returns JSON-RPC responses as
 * application/json. This client also tolerates SSE-framed responses so it keeps
 * working if a proxy or future server configuration uses event-stream framing.
 *
 * No reasoning/thinking content is requested or returned anywhere in this file.
 */

const DEFAULT_MCP_URL = "http://127.0.0.1:8001/mcp";
const DEFAULT_RETRIEVAL_TIMEOUT_MS = 25000;
const DEFAULT_ASK_TIMEOUT_MS = 180000;
let nextRequestId = 1;

class VirtualCaMcpError extends Error {
  constructor(message, kind = "mcp_error") {
    super(message);
    this.name = "VirtualCaMcpError";
    this.kind = kind;
  }
}

function sanitizeText(value, maxLength = 320) {
  const text = String(value == null ? "" : value)
    .replace(/\s+/g, " ")
    .trim();
  if (text.length <= maxLength) return text;
  return `${text.slice(0, maxLength - 1)}…`;
}

function resolveMcpUrl(runtimeArgs) {
  const raw =
    runtimeArgs && typeof runtimeArgs.VIRTUAL_CA_MCP_URL === "string"
      ? runtimeArgs.VIRTUAL_CA_MCP_URL.trim()
      : "";
  let value = raw || DEFAULT_MCP_URL;
  if (!/^https?:\/\//i.test(value)) value = `http://${value}`;
  let url;
  try {
    url = new URL(value);
  } catch (_error) {
    throw new VirtualCaMcpError(
      `invalid VIRTUAL_CA_MCP_URL (${sanitizeText(raw, 120)}); expected e.g. ${DEFAULT_MCP_URL}`,
      "config",
    );
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new VirtualCaMcpError(
      `invalid VIRTUAL_CA_MCP_URL protocol (${url.protocol}); use http:// or https://`,
      "config",
    );
  }
  if (!url.pathname || url.pathname === "/") {
    url.pathname = "/mcp";
  }
  url.pathname = url.pathname.replace(/\/+$/, "");
  return url.toString();
}

function asString(value) {
  if (typeof value === "string") return value;
  if (value == null) return "";
  return String(value);
}

function asInt(value, fallback, min, max) {
  let parsed = NaN;
  if (typeof value === "number") parsed = value;
  else if (typeof value === "string" && value.trim() !== "") parsed = Number(value);
  if (!Number.isFinite(parsed)) parsed = fallback;
  parsed = Math.trunc(parsed);
  if (parsed < min) return min;
  if (parsed > max) return max;
  return parsed;
}

function asBool(value, fallback = false) {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value !== 0;
  if (typeof value === "string") {
    const normalized = value.trim().toLowerCase();
    if (["true", "1", "yes", "y", "on"].includes(normalized)) return true;
    if (["false", "0", "no", "n", "off"].includes(normalized)) return false;
  }
  return fallback;
}

function normalizeStatuteCode(value) {
  const text = asString(value).trim().toUpperCase();
  if (!text) return null;
  if (!/^[A-Z0-9][A-Z0-9_-]{0,31}$/.test(text)) {
    throw new VirtualCaMcpError(
      `invalid statute code '${sanitizeText(text, 40)}'; expected letters/digits/underscore/hyphen, e.g. ITA_2025 or ITR_2026`,
      "validation",
    );
  }
  return text;
}

function normalizeActCode(value, fieldName) {
  const text = asString(value).trim().toUpperCase();
  if (!text) {
    throw new VirtualCaMcpError(`'${fieldName}' must not be blank`, "validation");
  }
  if (!/^[A-Z0-9][A-Z0-9_-]{0,31}$/.test(text)) {
    throw new VirtualCaMcpError(
      `invalid '${fieldName}' value '${sanitizeText(text, 40)}'; expected a statute code such as ITA_2025 or ITA_1961`,
      "validation",
    );
  }
  return text;
}

function validateUid(value) {
  const uid = asString(value).trim();
  if (!uid) {
    throw new VirtualCaMcpError("'uid' is required, e.g. ITA_2025:SEC:202", "validation");
  }
  if (uid.length > 128) {
    throw new VirtualCaMcpError("'uid' must be at most 128 characters", "validation");
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9:_.-]*$/.test(uid)) {
    throw new VirtualCaMcpError(
      `invalid uid '${sanitizeText(uid, 60)}'; expected a UID such as ITA_2025:SEC:202`,
      "validation",
    );
  }
  return uid;
}

function validateSessionId(value) {
  const sessionId = asString(value).trim();
  if (!sessionId) return null;
  if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(sessionId)) {
    throw new VirtualCaMcpError(
      "invalid session_id; use 1-64 characters: letters, digits, underscore or hyphen, starting with a letter or digit",
      "validation",
    );
  }
  return sessionId;
}

function validateQuestion(value, fieldName = "question", maxChars = 8000) {
  const text = asString(value).trim();
  if (!text) {
    throw new VirtualCaMcpError(
      `'${fieldName}' is required and must not be blank`,
      "validation",
    );
  }
  if (text.length > maxChars) {
    throw new VirtualCaMcpError(
      `'${fieldName}' is ${text.length} characters; the Virtual CA MCP limit is ${maxChars}. Shorten it and keep only the essential facts.`,
      "validation",
    );
  }
  return text;
}

function httpStatusHint(status) {
  switch (status) {
    case 403:
      return " The MCP server rejected the request (Origin/transport security); connect from a local Node client via a loopback URL or configure MCP_ALLOWED_ORIGINS.";
    case 404:
      return " Endpoint not found; VIRTUAL_CA_MCP_URL should point to /mcp (default http://127.0.0.1:8001/mcp).";
    case 413:
      return " Request body exceeded the Virtual CA MCP 256 KiB limit.";
    case 421:
      return " Host header rejected by Virtual CA's DNS-rebinding allowlist; use 127.0.0.1/localhost or configure MCP_ALLOWED_HOSTS/--allow-remote.";
    case 500:
      return " The Virtual CA MCP server hit an internal error; check its server logs.";
    default:
      return status >= 500
        ? " The Virtual CA MCP server is unavailable or errored."
        : "";
  }
}

function parseSseResponse(text) {
  const events = [];
  let dataLines = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.replace(/\r$/, "");
    if (line.trim() === "") {
      if (dataLines.length > 0) {
        events.push(dataLines.join("\n"));
        dataLines = [];
      }
      continue;
    }
    if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).replace(/^ /, ""));
    }
  }
  if (dataLines.length > 0) events.push(dataLines.join("\n"));

  let parsed = null;
  for (const payload of events) {
    const trimmed = payload.trim();
    if (!trimmed || trimmed === "[DONE]") continue;
    try {
      const candidate = JSON.parse(trimmed);
      if (candidate && (candidate.result !== undefined || candidate.error !== undefined)) {
        parsed = candidate;
      }
    } catch (_error) {
      // Ignore malformed/non-JSON frames.
    }
  }
  return parsed;
}

async function rpc(url, method, params, timeoutMs = DEFAULT_RETRIEVAL_TIMEOUT_MS) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), Math.max(1000, timeoutMs));
  let response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json, text/event-stream",
      },
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: nextRequestId++,
        method,
        params,
      }),
      signal: controller.signal,
    });
  } catch (error) {
    if (error && error.name === "AbortError") {
      throw new VirtualCaMcpError(
        `timed out after ${Math.round(timeoutMs / 1000)}s calling Virtual CA MCP at ${url}`,
        "timeout",
      );
    }
    const cause =
      (error && error.cause && (error.cause.code || error.cause.message)) ||
      (error && error.message) ||
      "network error";
    throw new VirtualCaMcpError(
      `cannot reach Virtual CA MCP at ${url} (${sanitizeText(cause, 160)}). Start it with 'virtual-ca mcp' and check VIRTUAL_CA_MCP_URL in the skill settings.`,
      "connection",
    );
  } finally {
    clearTimeout(timer);
  }

  let rawText = "";
  try {
    rawText = await response.text();
  } catch (error) {
    throw new VirtualCaMcpError(
      `failed reading Virtual CA MCP response: ${sanitizeText(error && error.message, 160)}`,
      "protocol",
    );
  }

  if (!response.ok) {
    throw new VirtualCaMcpError(
      `Virtual CA MCP returned HTTP ${response.status}.${httpStatusHint(response.status)}`,
      "http",
    );
  }

  const contentType = (response.headers.get("content-type") || "").toLowerCase();
  const trimmed = rawText.trim();
  let message = null;
  if (
    contentType.includes("text/event-stream") ||
    trimmed.startsWith("event:") ||
    trimmed.startsWith("data:")
  ) {
    message = parseSseResponse(rawText);
  } else {
    try {
      message = JSON.parse(trimmed);
    } catch (_error) {
      message = null;
    }
  }
  if (!message || typeof message !== "object") {
    throw new VirtualCaMcpError(
      `unexpected non-JSON response from Virtual CA MCP at ${url}`,
      "protocol",
    );
  }
  if (message.error) {
    const code =
      message.error && message.error.code != null ? ` (${message.error.code})` : "";
    throw new VirtualCaMcpError(
      `Virtual CA MCP error${code}: ${sanitizeText(message.error.message || "request failed", 240)}`,
      "rpc",
    );
  }
  if (message.result === undefined) {
    throw new VirtualCaMcpError("Virtual CA MCP response did not include a result", "protocol");
  }
  return message.result;
}

function extractContentText(result) {
  if (!result || !Array.isArray(result.content)) return "";
  return result.content
    .filter((item) => item && item.type === "text" && typeof item.text === "string")
    .map((item) => item.text)
    .join("\n");
}

function parseToolResult(result, toolName) {
  if (!result || typeof result !== "object") {
    throw new VirtualCaMcpError(
      `Virtual CA tool '${toolName}' returned an empty result`,
      "protocol",
    );
  }
  if (result.isError) {
    const message = extractContentText(result) || "tool call failed";
    throw new VirtualCaMcpError(
      `Virtual CA tool '${toolName}' failed: ${sanitizeText(message, 400)}`,
      "tool",
    );
  }
  if (result.structuredContent && typeof result.structuredContent === "object") {
    return result.structuredContent;
  }
  const text = extractContentText(result);
  if (!text) {
    throw new VirtualCaMcpError(
      `Virtual CA tool '${toolName}' returned no content`,
      "protocol",
    );
  }
  try {
    return JSON.parse(text);
  } catch (_error) {
    return { text };
  }
}

async function callTool(
  url,
  name,
  args = {},
  timeoutMs = DEFAULT_RETRIEVAL_TIMEOUT_MS,
) {
  const result = await rpc(
    url,
    "tools/call",
    { name, arguments: args || {} },
    timeoutMs,
  );
  return parseToolResult(result, name);
}

async function readResource(
  url,
  uri,
  timeoutMs = DEFAULT_RETRIEVAL_TIMEOUT_MS,
) {
  const result = await rpc(url, "resources/read", { uri }, timeoutMs);
  if (!result || !Array.isArray(result.contents) || result.contents.length === 0) {
    throw new VirtualCaMcpError(
      `Virtual CA resource '${uri}' returned no contents`,
      "protocol",
    );
  }
  const textItem =
    result.contents.find((item) => item && typeof item.text === "string") ||
    result.contents[0];
  const text = textItem && typeof textItem.text === "string" ? textItem.text : "";
  if (!text) {
    throw new VirtualCaMcpError(
      `Virtual CA resource '${uri}' returned empty text`,
      "protocol",
    );
  }
  try {
    return JSON.parse(text);
  } catch (_error) {
    return text;
  }
}

async function readFullChunk(url, uid, timeoutMs = DEFAULT_RETRIEVAL_TIMEOUT_MS) {
  const normalizedUid = validateUid(uid);
  const data = await readResource(url, `virtualca://chunks/${normalizedUid}`, timeoutMs);
  if (!data || typeof data !== "object" || !Array.isArray(data.blocks)) {
    throw new VirtualCaMcpError(
      `Virtual CA chunk resource for '${normalizedUid}' returned unexpected data`,
      "protocol",
    );
  }
  return data;
}

/**
 * Replace MCP tool excerpts with full chunk resource text in parallel.
 * Only non-stub blocks marked `content_truncated` are fetched; no chunk text is
 * sliced. Returns the block list in original order plus per-UID failure notes.
 */
async function hydrateFullBlocks(url, blocks, options = {}) {
  const list = Array.isArray(blocks) ? blocks : [];
  const timeoutMs =
    typeof options.timeoutMs === "number" && options.timeoutMs > 0
      ? options.timeoutMs
      : DEFAULT_RETRIEVAL_TIMEOUT_MS;
  const concurrency = Math.max(1, Math.min(8, Number(options.concurrency) || 4));
  const result = list.slice();
  const warnings = [];
  const pending = new Map();
  const jobs = [];
  for (let index = 0; index < list.length; index += 1) {
    const block = list[index];
    if (!block || typeof block !== "object" || typeof block.uid !== "string") continue;
    if (block.stub === true || block.has_full_text === false) continue;
    if (!block.content_truncated) continue;
    jobs.push(index);
  }
  let cursor = 0;
  async function worker() {
    for (;;) {
      const jobIndex = cursor;
      cursor += 1;
      if (jobIndex >= jobs.length) return;
      const index = jobs[jobIndex];
      const block = list[index];
      let job = pending.get(block.uid);
      if (!job) {
        job = (async () => {
          try {
            const data = await readFullChunk(url, block.uid, timeoutMs);
            const matching = (Array.isArray(data && data.blocks) ? data.blocks : []).find(
              (item) => item && item.uid === block.uid,
            );
            if (!matching || typeof matching.content !== "string") {
              return {
                ok: false,
                error: new Error("chunk resource returned no matching block content"),
              };
            }
            return { ok: true, block: matching };
          } catch (error) {
            return { ok: false, error };
          }
        })();
        pending.set(block.uid, job);
      }
      const hydrated = await job;
      if (!hydrated.ok) {
        warnings.push(
          `Full text resource read for ${block.uid} failed: ${describeError(hydrated.error)}`,
        );
        continue;
      }
      const current = result[index];
      if (hydrated.block.content.length >= (current.content || "").length) {
        result[index] = { ...current, ...hydrated.block };
      }
    }
  }
  const workers = [];
  for (let i = 0; i < Math.min(concurrency, jobs.length); i += 1) workers.push(worker());
  await Promise.all(workers);
  return { blocks: result, warnings };
}

function describeError(error) {
  if (error instanceof VirtualCaMcpError) return error.message;
  if (error && error.name === "AbortError") return "request timed out";
  const message = error && error.message ? error.message : String(error || "unknown error");
  return `unexpected error: ${sanitizeText(message, 300)}`;
}

module.exports = {
  DEFAULT_MCP_URL,
  DEFAULT_RETRIEVAL_TIMEOUT_MS,
  DEFAULT_ASK_TIMEOUT_MS,
  VirtualCaMcpError,
  asBool,
  asInt,
  asString,
  callTool,
  describeError,
  hydrateFullBlocks,
  normalizeActCode,
  normalizeStatuteCode,
  parseToolResult,
  readFullChunk,
  readResource,
  resolveMcpUrl,
  sanitizeText,
  validateQuestion,
  validateSessionId,
  validateUid,
};
