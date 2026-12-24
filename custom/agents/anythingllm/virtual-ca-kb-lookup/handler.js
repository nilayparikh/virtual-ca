"use strict";

/**
 * Virtual CA KB Lookup — AnythingLLM custom agent skill.
 *
 * Focused, controlled follow-up lookups over the user's local Virtual CA MCP
 * server:
 *   action = chunk        full parent-document-expanded chunk text via MCP resource (or capped via get_chunk)
 *   action = mapping      old <-> new Act section mapping (auto or explicit direction)
 *   action = neighborhood related rules/forms/xrefs/notes/mappings/pack units
 *   action = search       filtered vector+FTS5 hybrid search
 *   action = ask          optional Virtual CA verified grounded answer (server LLM)
 *   action = stats        KB status, counts, LLM gate and limits
 *
 * Always returns a string; never throws to AnythingLLM; never exposes model
 * reasoning/thinking content.
 */

// Bulk evidence lookup: return full block text up to a generous transport
// safety ceiling; never slice an included chunk. Blocks over the ceiling are
// listed as deferred UIDs so later rounds can request them explicitly.
const MAX_OUTPUT_CHARS = 110000;
const MAX_SEARCH_RESULTS = 20;
const MAX_BATCH_UIDS = 8;
const MAX_BATCH_NEIGHBORHOOD = 6;

const ALLOWED_NEIGHBORHOOD = [
  "provisos",
  "subsections",
  "rules",
  "forms",
  "xrefs",
  "notes",
  "mapping",
  "supplements",
];

const ALLOWED_ENTITY_TYPES = [
  "section",
  "subsection",
  "proviso",
  "explanation",
  "rule",
  "form",
  "circular",
  "notification",
  "schedule",
  "table_fact",
  "memory_note",
  "info_unit",
];

const ALLOWED_FILTER_KEYS = ["statute_code", "entity_type", "doc_id", "track", "pack_id"];
const ALLOWED_TRACKS = ["statutory", "mandatory", "developmental"];

function introspectSafely(context, message) {
  try {
    if (context && typeof context.introspect === "function") {
      context.introspect(String(message).slice(0, 300));
    }
  } catch (_error) {
    // ignore
  }
}

function logSafely(context, message) {
  try {
    if (context && typeof context.logger === "function") {
      context.logger(String(message).slice(0, 400));
    }
  } catch (_error) {
    // ignore
  }
}

function oneLine(value, maxLength = 220) {
  const text = String(value == null ? "" : value).replace(/\s+/g, " ").trim();
  return text.length > maxLength ? `${text.slice(0, maxLength - 1)}…` : text;
}

function splitRefTokens(raw) {
  const rawValues = Array.isArray(raw) ? raw : [raw];
  const parts = [];
  for (const entry of rawValues) {
    if (Array.isArray(entry)) {
      parts.push(...splitRefTokens(entry));
      continue;
    }
    if (entry == null) continue;
    for (const piece of String(entry).split(/[\s,;]+/)) {
      const trimmed = piece.trim();
      if (trimmed) parts.push(trimmed);
    }
  }
  return parts;
}

function parseUidList(raw, mcp, maxCount = MAX_BATCH_UIDS) {
  const unique = [...new Set(splitRefTokens(raw))];
  if (unique.length === 0) {
    // Let validateUid produce the standard "'uid' is required" message.
    mcp.validateUid("");
  }
  const selected = unique.slice(0, maxCount);
  return {
    uids: selected.map((uid) => mcp.validateUid(uid)),
    omitted: Math.max(0, unique.length - selected.length),
  };
}

function parseRefList(raw, maxCount = MAX_BATCH_UIDS) {
  const unique = [...new Set(splitRefTokens(raw))];
  const selected = unique.slice(0, maxCount);
  return {
    refs: selected.map((ref) => {
      if (ref.length > 128) {
        const error = new Error("'section' must be at most 128 characters.");
        error.code = "validation";
        throw error;
      }
      return ref;
    }),
    omitted: Math.max(0, unique.length - selected.length),
  };
}

async function runPool(items, limit, worker) {
  const results = new Array(items.length);
  let nextIndex = 0;
  async function runner() {
    for (;;) {
      const current = nextIndex++;
      if (current >= items.length) return;
      try {
        results[current] = { ok: true, value: await worker(items[current], current) };
      } catch (error) {
        results[current] = { ok: false, error };
      }
    }
  }
  const runners = [];
  const count = Math.min(Math.max(1, limit), items.length);
  for (let i = 0; i < count; i += 1) runners.push(runner());
  await Promise.all(runners);
  return results;
}

function isHeadingOnlySectionBlock(block) {
  if (!block || block.entity_type !== "section") return false;
  const text = typeof block.content === "string" ? block.content.trim() : "";
  if (!text || text.length > 140) return false;
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (lines.length !== 2) return false;
  return /^\d{1,3}[A-Z]{0,4}\.?$/.test(lines[1]);
}

function blockFlagLine(block, extraFlags = []) {
  const flags = [
    `uid=${block.uid}`,
    `entity=${block.entity_type || "unknown"}`,
    `statute=${block.statute_code || "n/a"}`,
    `full_text=${block.has_full_text !== false}`,
    `stub=${Boolean(block.stub)}`,
    `mcp_truncated=${Boolean(block.content_truncated)}`,
    `track=${block.track || "statutory"}`,
    `pack=${block.pack_id || "none"}`,
    `mapping_type=${block.mapping_type || "none"}`,
  ];
  if (block.authority_tier) flags.push(`tier=${block.authority_tier}`);
  if (block.mapping_remarks) flags.push(`mapping_remarks=${oneLine(block.mapping_remarks, 100)}`);
  if (block.fact_key) flags.push(`fact_key=${block.fact_key}`);
  if (Array.isArray(block.anchors) && block.anchors.length > 0) {
    flags.push(`anchors=${block.anchors.slice(0, 5).join(",")}`);
  }
  for (const flag of extraFlags) flags.push(flag);
  return `[EVIDENCE ${flags.join(" | ")}]`;
}

function relationSummary(relations) {
  if (!Array.isArray(relations) || relations.length === 0) return "";
  const parts = [];
  for (const relation of relations.slice(0, 6)) {
    if (typeof relation === "string") parts.push(relation);
    else if (relation && typeof relation === "object") {
      const label = relation.relation || relation.type || relation.kind || "related";
      parts.push(String(label));
    }
  }
  return [...new Set(parts)].join(",");
}

function formatBlock(block, content, extraFlags = []) {
  const lines = [];
  lines.push(blockFlagLine(block, extraFlags));
  lines.push(`title: ${oneLine(block.title || "", 200)}`);
  const rel = relationSummary(block.relations);
  if (rel) lines.push(`relations: ${rel}`);
  lines.push(content);
  lines.push("[/EVIDENCE]");
  return lines.join("\n");
}

/**
 * Add blocks in full to an output section, respecting only the total transport
 * safety budget. Chunk text is never sliced; blocks that do not fit are
 * returned as deferred UIDs so a later lookup round can request them.
 */
function appendBlocks(lines, blocks, options = {}) {
  const totalBudget = options.totalBudgetChars || MAX_OUTPUT_CHARS - 1500;
  const flagsFor =
    typeof options.extraFlagsFor === "function" ? options.extraFlagsFor : () => [];
  let used = 0;
  let included = 0;
  let skipped = 0;
  const deferredUids = [];
  for (const block of blocks) {
    if (!block || typeof block.uid !== "string") {
      skipped += 1;
      continue;
    }
    const content = typeof block.content === "string" ? block.content.trim() : "";
    if (!content) {
      skipped += 1;
      continue;
    }
    const rendered = formatBlock(block, content, flagsFor(block));
    if (included > 0 && used + rendered.length + 1 > totalBudget) {
      skipped += 1;
      deferredUids.push(block.uid);
      continue;
    }
    lines.push(rendered);
    lines.push("");
    used += rendered.length + 1;
    included += 1;
  }
  return { included, skipped, deferredUids };
}

function parseInclude(raw) {
  if (raw == null || raw === "") return null;
  let values = [];
  if (Array.isArray(raw)) values = raw.map((item) => String(item).trim().toLowerCase());
  else {
    const text = String(raw).trim();
    if (!text) return null;
    values = text.split(/[\s,;]+/).map((item) => item.trim().toLowerCase()).filter(Boolean);
  }
  if (values.length === 0) return null;
  const invalid = values.filter((item) => !ALLOWED_NEIGHBORHOOD.includes(item));
  if (invalid.length > 0) {
    const error = new Error(
      `invalid include categories: ${invalid.join(", ")}. Allowed: ${ALLOWED_NEIGHBORHOOD.join(", ")}`,
    );
    error.code = "validation";
    throw error;
  }
  return [...new Set(values)];
}

function parseFilters(raw, mcp) {
  let filterObject = {};
  if (raw == null || raw === "") {
    filterObject = {};
  } else if (typeof raw === "object" && !Array.isArray(raw)) {
    filterObject = { ...raw };
  } else {
    const text = String(raw).trim();
    if (!text) filterObject = {};
    else if (text.startsWith("{")) {
      try {
        const parsed = JSON.parse(text);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          throw new Error("not an object");
        }
        filterObject = parsed;
      } catch (_error) {
        const error = new Error(
          "invalid filters JSON; use key=value pairs such as statute_code=ITA_2025,entity_type=rule",
        );
        error.code = "validation";
        throw error;
      }
    } else {
      for (const pair of text.split(/[,;\n]+/)) {
        const trimmed = pair.trim();
        if (!trimmed) continue;
        const index = trimmed.indexOf("=");
        if (index <= 0) {
          const error = new Error(
            `invalid filters entry '${oneLine(trimmed, 60)}'; use key=value pairs such as statute_code=ITA_2025,entity_type=rule`,
          );
          error.code = "validation";
          throw error;
        }
        const key = trimmed.slice(0, index).trim().toLowerCase();
        const value = trimmed.slice(index + 1).trim();
        filterObject[key] = value;
      }
    }
  }
  const normalized = {};
  for (const [key, value] of Object.entries(filterObject)) {
    if (!ALLOWED_FILTER_KEYS.includes(key)) {
      const error = new Error(
        `unsupported filter key '${key}'. Allowed: ${ALLOWED_FILTER_KEYS.join(", ")}`,
      );
      error.code = "validation";
      throw error;
    }
    if (typeof value !== "string" || !value.trim()) continue;
    let normalizedValue = value.trim();
    if (key === "statute_code") {
      normalizedValue = normalizedValue.toUpperCase();
      if (!/^[A-Z0-9][A-Z0-9_-]{0,31}$/.test(normalizedValue)) {
        const error = new Error(`invalid statute_code filter '${oneLine(value, 40)}'`);
        error.code = "validation";
        throw error;
      }
    } else if (key === "entity_type") {
      normalizedValue = normalizedValue.toLowerCase();
      if (!ALLOWED_ENTITY_TYPES.includes(normalizedValue)) {
        const error = new Error(
          `invalid entity_type '${oneLine(value, 40)}'. Allowed: ${ALLOWED_ENTITY_TYPES.join(", ")}`,
        );
        error.code = "validation";
        throw error;
      }
    } else if (key === "track") {
      normalizedValue = normalizedValue.toLowerCase();
      if (!ALLOWED_TRACKS.includes(normalizedValue)) {
        const error = new Error(
          `invalid track '${oneLine(value, 40)}'. Allowed: ${ALLOWED_TRACKS.join(", ")}`,
        );
        error.code = "validation";
        throw error;
      }
    }
    normalized[key] = normalizedValue;
  }
  void mcp;
  return normalized;
}

function friendlyActionError(mcp, error) {
  if (error && error.code === "validation") return error.message;
  return mcp.describeError(error);
}

async function fetchChunkPayload(url, mcp, uid, full) {
  if (full) {
    try {
      const data = await mcp.readFullChunk(url, uid, 25000);
      return { data, source: "full untruncated parent-document-expanded resource (virtualca://chunks/{uid})" };
    } catch (error) {
      if (error && (error.kind === "connection" || error.kind === "timeout" || error.kind === "http")) {
        throw error;
      }
      // Fall back to the tool (capped at 1600 chars per block) on older/non-resource servers.
      const data = await mcp.callTool(url, "get_chunk", { uid }, 25000);
      return { data, source: "get_chunk tool (blocks capped at 1600 chars); full resource read failed" };
    }
  }
  const data = await mcp.callTool(url, "get_chunk", { uid }, 25000);
  return { data, source: "get_chunk tool (blocks capped at 1600 chars by MCP)" };
}

async function expandHeadingOnlySection(url, mcp, block) {
  if (!isHeadingOnlySectionBlock(block)) return [];
  try {
    const result = await mcp.callTool(
      url,
      "get_section_neighborhood",
      { uid: block.uid, hops: 1, include: ["subsections", "provisos"] },
      25000,
    );
    const blocks = Array.isArray(result && result.blocks) ? result.blocks : [];
    return blocks.filter((item) => item && typeof item.uid === "string" && item.uid !== block.uid);
  } catch (_error) {
    return [];
  }
}

async function actionChunk(context, mcp, url, args) {
  const parsed = parseUidList(args.uid, mcp, MAX_BATCH_UIDS);
  const full = mcp.asBool(args.full, true);
  const batch = parsed.uids.length > 1;
  const fetched = await runPool(parsed.uids, 3, async (uid) => {
    const payload = await fetchChunkPayload(url, mcp, uid, full);
    return { uid, ...payload };
  });
  if (!batch && !fetched[0].ok) throw fetched[0].error;

  const requestedBlocks = [];
  const hydratedBlocks = [];
  const seen = new Set();
  const sources = new Set();
  const errors = [];
  for (let index = 0; index < fetched.length; index += 1) {
    const uid = parsed.uids[index];
    const outcome = fetched[index];
    if (!outcome.ok) {
      errors.push(`- ${uid}: ${mcp.describeError(outcome.error)}`);
      continue;
    }
    const { data, source } = outcome.value;
    sources.add(source);
    const rawBlocks = Array.isArray(data && data.blocks) ? data.blocks : [];
    if (rawBlocks.length === 0) continue;
    const requested = rawBlocks.find((block) => block && block.uid === uid);
    if (requested && !seen.has(requested.uid)) {
      seen.add(requested.uid);
      requestedBlocks.push(requested);
    }
    if (requested && full && isHeadingOnlySectionBlock(requested)) {
      const expanded = await expandHeadingOnlySection(url, mcp, requested);
      if (expanded.length > 0) {
        sources.add("neighborhood sub-units");
        for (const block of expanded) {
          if (!block || typeof block.uid !== "string" || seen.has(block.uid)) continue;
          seen.add(block.uid);
          hydratedBlocks.push(block);
        }
      }
    }
    for (const block of rawBlocks) {
      if (!block || typeof block.uid !== "string" || seen.has(block.uid)) continue;
      seen.add(block.uid);
      hydratedBlocks.push(block);
    }
  }
  // Requested units always come first across the whole batch, then parent-document expansion.
  const ordered = [...requestedBlocks, ...hydratedBlocks];

  if (ordered.length === 0) {
    if (!batch) return `Virtual CA KB Lookup (chunk) found no blocks for ${parsed.uids[0]}.`;
    const lines = [
      "# Virtual CA chunk lookup",
      `Requested UIDs (${parsed.uids.length}; max ${MAX_BATCH_UIDS} per call): ${parsed.uids.join(", ")}`,
      ...errors,
      "No blocks returned.",
    ];
    return lines.join("\n");
  }

  const lines = [];
  const sourceNote = [...sources].join("; ") || "no data";
  const hydratedUids = ordered.map((block) => block.uid).join(", ");
  lines.push("# Virtual CA chunk lookup");
  if (!batch) {
    lines.push(`Requested UID: ${parsed.uids[0]}`);
    lines.push(`Expanded blocks: ${ordered.length} (requested unit first) | source: ${sourceNote}`);
    lines.push(`Expanded UIDs: ${hydratedUids}`);
  } else {
    lines.push(
      `Requested UIDs (${parsed.uids.length}; max ${MAX_BATCH_UIDS} per call): ${parsed.uids.join(", ")} | full=${full}`,
    );
    lines.push(`Expanded blocks: ${ordered.length} (requested units first) | source: ${sourceNote}`);
    lines.push(`Expanded UIDs: ${hydratedUids}`);
  }
  if (parsed.omitted > 0) {
    lines.push(`[${parsed.omitted} extra requested UID(s) omitted; max ${MAX_BATCH_UIDS} UIDs per call.]`);
  }
  for (const errorLine of errors) lines.push(errorLine);
  lines.push("");
  const outcome = appendBlocks(lines, ordered, {
    totalBudgetChars: MAX_OUTPUT_CHARS - 1500,
  });
  if (outcome.deferredUids.length > 0) {
    const shown = outcome.deferredUids.slice(0, 40);
    lines.push(
      `[${outcome.deferredUids.length} expanded block(s) deferred by the transport safety ceiling (${MAX_OUTPUT_CHARS} chars); no block text was truncated. Deferred UIDs: ${shown.join(", ")}${outcome.deferredUids.length > shown.length ? `, and ${outcome.deferredUids.length - shown.length} more` : ""}. Request needed deferred UIDs in another batched lookup round.]`,
    );
    lines.push("");
  }
  const emptySkipped = outcome.skipped - outcome.deferredUids.length;
  if (emptySkipped > 0) {
    lines.push(`[${emptySkipped} empty/invalid expanded block(s) skipped.]`);
  }
  return lines.join("\n").trimEnd();
}

async function actionMapping(context, mcp, url, args) {
  const sectionRaw = mcp.asString(args.section).trim() || mcp.asString(args.uid).trim();
  if (!sectionRaw) {
    return "Virtual CA KB Lookup (mapping) error: 'section' is required (e.g. 111A, 80C, or a section UID). Provide from_act/to_act to force a direction.";
  }
  let parsedRefs;
  try {
    parsedRefs = parseRefList(sectionRaw, MAX_BATCH_UIDS);
  } catch (error) {
    return `Virtual CA KB Lookup (mapping) error: ${friendlyActionError(mcp, error)}`;
  }
  if (parsedRefs.refs.length === 0) {
    return "Virtual CA KB Lookup (mapping) error: 'section' is required (e.g. 111A, 80C, or a section UID). Provide from_act/to_act to force a direction.";
  }
  const hasFrom = mcp.asString(args.from_act).trim() !== "";
  const hasTo = mcp.asString(args.to_act).trim() !== "";
  let explicitFrom = null;
  let explicitTo = null;
  if (hasFrom || hasTo) {
    try {
      if (hasFrom && hasTo) {
        explicitFrom = mcp.normalizeActCode(args.from_act, "from_act");
        explicitTo = mcp.normalizeActCode(args.to_act, "to_act");
      } else if (hasFrom) {
        explicitFrom = mcp.normalizeActCode(args.from_act, "from_act");
        explicitTo =
          explicitFrom === "ITA_1961" ? "ITA_2025"
            : explicitFrom === "ITA_2025" ? "ITA_1961"
              : explicitFrom === "ITR_1962" ? "ITR_2026"
                : explicitFrom === "ITR_2026" ? "ITR_1962"
                  : "";
        if (!explicitTo) {
          return "Virtual CA KB Lookup (mapping) error: could not infer to_act for this from_act; provide both from_act and to_act (e.g. ITA_1961 → ITA_2025 or ITR_1962 → ITR_2026).";
        }
      } else {
        explicitTo = mcp.normalizeActCode(args.to_act, "to_act");
        explicitFrom =
          explicitTo === "ITA_1961" ? "ITA_2025"
            : explicitTo === "ITA_2025" ? "ITA_1961"
              : explicitTo === "ITR_1962" ? "ITR_2026"
                : explicitTo === "ITR_2026" ? "ITR_1962"
                  : "";
        if (!explicitFrom) {
          return "Virtual CA KB Lookup (mapping) error: could not infer from_act for this to_act; provide both from_act and to_act (e.g. ITA_1961 → ITA_2025 or ITR_1962 → ITR_2026).";
        }
      }
    } catch (error) {
      return `Virtual CA KB Lookup (mapping) error: ${friendlyActionError(mcp, error)}`;
    }
  }

  const batch = parsedRefs.refs.length > 1;
  const resolved = await runPool(parsedRefs.refs, 3, async (ref) => {
    let attempts = [];
    if (hasFrom || hasTo) {
      attempts = [
        {
          section: ref,
          from_act: explicitFrom,
          to_act: explicitTo,
          label: `${explicitFrom} → ${explicitTo}`,
        },
      ];
    } else {
      // Auto: try current→prior first, then old→new; letter-suffixed tokens are more
      // likely old-Act references, so try old→new first for those.
      const looksOld = /[A-Za-z]/.test(ref.replace(/^[^:]+:/, "")) && !/^ITA_2025:SEC:/i.test(ref);
      const first = looksOld
        ? { from_act: "ITA_1961", to_act: "ITA_2025" }
        : { from_act: "ITA_2025", to_act: "ITA_1961" };
      const second = looksOld
        ? { from_act: "ITA_2025", to_act: "ITA_1961" }
        : { from_act: "ITA_1961", to_act: "ITA_2025" };
      attempts = [
        { section: ref, from_act: first.from_act, to_act: first.to_act, label: `${first.from_act} → ${first.to_act}` },
        { section: ref, from_act: second.from_act, to_act: second.to_act, label: `${second.from_act} → ${second.to_act}` },
      ];
    }
    const results = [];
    for (const attempt of attempts) {
      try {
        const payload = await mcp.callTool(
          url,
          "resolve_mapping",
          { section: attempt.section, from_act: attempt.from_act, to_act: attempt.to_act },
          15000,
        );
        results.push({ ...attempt, payload, error: null });
        if (hasFrom || hasTo) break;
        if (payload && payload.found === true) break;
      } catch (error) {
        results.push({ ...attempt, payload: null, error: mcp.describeError(error) });
        if (hasFrom || hasTo) break;
      }
    }
    return results;
  });
  if (!batch && !resolved[0].ok) throw resolved[0].error;

  const lines = [];
  lines.push("# Virtual CA section mapping");
  const mode = hasFrom || hasTo ? "explicit direction" : "auto direction";
  if (!batch) {
    lines.push(`Section: ${oneLine(parsedRefs.refs[0], 120)} | mode: ${mode}`);
  } else {
    lines.push(
      `Sections (${parsedRefs.refs.length}; max ${MAX_BATCH_UIDS} per call): ${parsedRefs.refs.map((ref) => oneLine(ref, 80)).join(", ")} | mode: ${mode} (per ref)`,
    );
  }
  if (parsedRefs.omitted > 0) {
    lines.push(`[${parsedRefs.omitted} extra requested section(s) omitted; max ${MAX_BATCH_UIDS} refs per call.]`);
  }
  lines.push("");
  for (let index = 0; index < parsedRefs.refs.length; index += 1) {
    const ref = parsedRefs.refs[index];
    const outcome = resolved[index];
    if (!outcome.ok) {
      lines.push(`## ${batch ? `${ref} — ` : ""}lookup error`);
      lines.push(`Lookup error: ${mcp.describeError(outcome.error)}`);
      lines.push("");
      continue;
    }
    for (const result of outcome.value) {
      const heading = batch ? `${ref} — ${result.label}` : `${result.label}`;
      lines.push(`## ${heading}`);
      if (result.error) {
        lines.push(`Lookup error: ${result.error}`);
        lines.push("");
        continue;
      }
      const payload = result.payload || {};
      lines.push(`found: ${Boolean(payload.found)}`);
      if (!payload.found) {
        lines.push("No mapping row exists for this section in this direction.");
        lines.push("");
        continue;
      }
      lines.push(
        `status: ${payload.status || "n/a"} | mapping_statuses: ${(payload.mapping_statuses || []).join(", ") || "n/a"}`,
      );
      if (payload.source_uid) {
        lines.push(`source: ${payload.source_uid} (source_has_full_text=${Boolean(payload.source_has_full_text)})`);
      }
      lines.push("mappings:");
      for (const mapping of payload.mappings || []) {
        const parts = [
          `old=${mapping.old_uid}`,
          `new=${mapping.new_uid}`,
          `mapping_type=${mapping.mapping_type}`,
          `direction_target_has_full_text=${Boolean(mapping.has_full_text)}`,
        ];
        if (mapping.raw_reference) parts.push(`raw_reference=${mapping.raw_reference}`);
        if (mapping.remarks) parts.push(`remarks=${oneLine(mapping.remarks, 160)}`);
        lines.push(`- ${parts.join(" | ")}`);
      }
      const rawBlocks = Array.isArray(payload.blocks) ? payload.blocks : [];
      const targetBlocks = rawBlocks.filter(
        (block) => block && !block.stub && block.has_full_text !== false,
      );
      if (targetBlocks.length > 0) {
        lines.push(
          `full_text_targets: ${targetBlocks.map((block) => block.uid).join(", ")} (use action="chunk" with comma-separated uid if text is needed)`,
        );
      } else if (rawBlocks.length > 0) {
        lines.push(
          "No full-text mapped blocks returned (only stub/empty blocks). Full prior-law or mapped text may not be loaded; disclose has_full_text=false instead of filling from memory.",
        );
      }
      lines.push("");
    }
  }
  return lines.join("\n").trimEnd();
}

async function actionNeighborhood(context, mcp, url, args) {
  const parsed = parseUidList(args.uid, mcp, MAX_BATCH_NEIGHBORHOOD);
  const hops = mcp.asInt(args.hops, 1, 1, 2);
  let include;
  try {
    include = parseInclude(args.include);
  } catch (error) {
    return `Virtual CA KB Lookup (neighborhood) error: ${friendlyActionError(mcp, error)}`;
  }
  const batch = parsed.uids.length > 1;
  const fetched = await runPool(parsed.uids, 3, async (uid) => {
    const toolArgs = { uid, hops };
    if (include !== null) toolArgs.include = include;
    const result = await mcp.callTool(url, "get_section_neighborhood", toolArgs, 25000);
    return Array.isArray(result && result.blocks) ? result.blocks : [];
  });
  if (!batch && !fetched[0].ok) throw fetched[0].error;

  const blocks = [];
  const seen = new Set();
  const errorLines = [];
  for (let index = 0; index < parsed.uids.length; index += 1) {
    const uid = parsed.uids[index];
    const outcome = fetched[index];
    if (!outcome.ok) {
      errorLines.push(`- ${uid}: ${mcp.describeError(outcome.error)}`);
      continue;
    }
    for (const block of outcome.value) {
      if (!block || typeof block.uid !== "string" || seen.has(block.uid)) continue;
      seen.add(block.uid);
      blocks.push(block);
    }
  }
  if (!batch && blocks.length === 0) {
    return `Virtual CA KB Lookup (neighborhood) found no related blocks for ${parsed.uids[0]}.`;
  }
  const hydrated = await mcp.hydrateFullBlocks(url, blocks, { timeoutMs: 30000, concurrency: 4 });
  const fullBlocks = hydrated.blocks;
  const lines = [];
  lines.push("# Virtual CA section neighborhood");
  if (!batch) {
    lines.push(
      `UID: ${parsed.uids[0]} | hops: ${hops} | include: ${include ? include.join(", ") : "all categories"}`,
    );
  } else {
    lines.push(
      `UIDs (${parsed.uids.length}; max ${MAX_BATCH_NEIGHBORHOOD} per call): ${parsed.uids.join(", ")} | hops: ${hops} | include: ${include ? include.join(", ") : "all categories"}`,
    );
  }
  if (parsed.omitted > 0) {
    lines.push(`[${parsed.omitted} extra requested UID(s) omitted; max ${MAX_BATCH_NEIGHBORHOOD} UIDs per call.]`);
  }
  for (const errorLine of errorLines) lines.push(errorLine);
  for (const warning of hydrated.warnings) lines.push(`Warning: ${warning}`);
  lines.push(`Blocks: ${fullBlocks.length} (full block text; no per-block truncation)`);
  lines.push("");
  if (fullBlocks.length === 0) {
    lines.push("No blocks returned.");
    return lines.join("\n");
  }
  const outcome = appendBlocks(lines, fullBlocks, {
    totalBudgetChars: MAX_OUTPUT_CHARS - 1500,
  });
  if (outcome.deferredUids.length > 0) {
    const shown = outcome.deferredUids.slice(0, 40);
    lines.push(
      `[${outcome.deferredUids.length} block(s) deferred by the transport safety ceiling (${MAX_OUTPUT_CHARS} chars); no block text was truncated. Deferred UIDs: ${shown.join(", ")}${outcome.deferredUids.length > shown.length ? `, and ${outcome.deferredUids.length - shown.length} more` : ""}. Request needed deferred UIDs in another lookup round.]`,
    );
    lines.push("");
  }
  const emptySkipped = outcome.skipped - outcome.deferredUids.length;
  if (emptySkipped > 0) lines.push(`[${emptySkipped} empty/invalid block(s) skipped.]`);
  return lines.join("\n").trimEnd();
}

async function actionSearch(context, mcp, url, args) {
  const query = mcp.validateQuestion(args.query, "query", 8000);
  const topK = mcp.asInt(args.top_k, 8, 1, 20);
  let filters;
  try {
    filters = parseFilters(args.filters, mcp);
  } catch (error) {
    return `Virtual CA KB Lookup (search) error: ${friendlyActionError(mcp, error)}`;
  }
  const statute = mcp.normalizeStatuteCode(args.statute_code);
  if (statute) filters.statute_code = statute;

  const toolArgs = { query, top_k: topK };
  if (Object.keys(filters).length > 0) toolArgs.filters = filters;
  const result = await mcp.callTool(url, "hybrid_search", toolArgs, 25000);
  const results = Array.isArray(result && result.results) ? result.results : [];
  const lines = [];
  lines.push("# Virtual CA hybrid search");
  lines.push(`Query: ${oneLine(query, 300)}`);
  lines.push(
    `Filters: ${Object.keys(filters).length > 0 ? Object.entries(filters).map(([key, value]) => `${key}=${value}`).join(", ") : "none"} | requested top_k=${topK} | returned=${results.length} | embedding_degraded=${Boolean(result && result.embedding_degraded)}`,
  );
  if (result && result.embedding_degraded) {
    lines.push("Note: embedding gateway was unavailable/degraded; results are FTS-only.");
  }
  lines.push("");
  if (results.length === 0) {
    lines.push("No results.");
    return lines.join("\n");
  }
  const slices = results.slice(0, MAX_SEARCH_RESULTS);
  const hydrated = await mcp.hydrateFullBlocks(
    url,
    slices.map((block) => ({ ...block })),
    { timeoutMs: 30000, concurrency: 4 },
  );
  const fullResults = hydrated.blocks;
  const linesWithMeta = [];
  const outcome = appendBlocks(linesWithMeta, fullResults, {
    totalBudgetChars: MAX_OUTPUT_CHARS - 1500,
    extraFlagsFor: (block) => {
      const scoreText =
        typeof block.score === "number" && Number.isFinite(block.score)
          ? `score=${block.score.toFixed(4)}`
          : "score=n/a";
      return [scoreText];
    },
  });
  lines.push(...linesWithMeta);
  for (const warning of hydrated.warnings) lines.push(`Warning: ${warning}`);
  if (outcome.deferredUids.length > 0) {
    const shown = outcome.deferredUids.slice(0, 40);
    lines.push(
      `[${outcome.deferredUids.length} result block(s) deferred by the transport safety ceiling (${MAX_OUTPUT_CHARS} chars); no block text was truncated. Deferred UIDs: ${shown.join(", ")}${outcome.deferredUids.length > shown.length ? `, and ${outcome.deferredUids.length - shown.length} more` : ""}. Request needed deferred UIDs via action="chunk" in another round.]`,
    );
  }
  const emptySkipped = outcome.skipped - outcome.deferredUids.length;
  if (emptySkipped > 0) lines.push(`[${emptySkipped} empty/invalid result(s) skipped.]`);
  return lines.join("\n").trimEnd();
}

async function actionAsk(context, mcp, url, args) {
  const questionRaw = mcp.asString(args.question || args.query).trim();
  if (!questionRaw) {
    return "Virtual CA KB Lookup (ask) error: 'query' (or 'question') is required for action=\"ask\". For retrieval without the server LLM use action=\"search\" or the Virtual CA Tax Research skill.";
  }
  const question = mcp.validateQuestion(questionRaw, "query", 8000);
  const topK = mcp.asInt(args.top_k, 8, 1, 20);
  const statute = mcp.normalizeStatuteCode(args.statute_code);
  const sessionId = mcp.validateSessionId(args.session_id);
  const toolArgs = { question, top_k: topK };
  if (statute) toolArgs.statute_code = statute;
  if (sessionId) toolArgs.session_id = sessionId;
  try {
    const result = await mcp.callTool(url, "ask", toolArgs, 180000);
    const lines = [];
    lines.push("# Virtual CA verified answer");
    lines.push(
      `Model: ${result && result.model ? result.model : "unknown"} | LLM calls: ${result && result.llm_calls != null ? result.llm_calls : "n/a"} | session_id: ${(result && result.session_id) || "none (ephemeral)"} | session_updated: ${Boolean(result && result.session_updated)}`,
    );
    const verification = (result && result.verification) || {};
    lines.push(
      `Verification: ${verification.passed ? "PASSED" : "FAILED"} | hard_failures=${Array.isArray(verification.hard_failures) ? verification.hard_failures.length : 0} | warnings=${Array.isArray(verification.warnings) ? verification.warnings.length : 0}`,
    );
    for (const failure of verification.hard_failures || []) {
      const code = failure && (failure.code || failure.check || failure.kind);
      const message = failure && (failure.message || failure.detail || JSON.stringify(failure));
      lines.push(`- hard failure: ${code ? `${code}: ` : ""}${oneLine(message, 260)}`);
    }
    for (const warning of result && result.warnings ? result.warnings : []) {
      lines.push(`- warning: ${oneLine(warning, 260)}`);
    }
    lines.push("");
    lines.push("## Answer");
    lines.push(mcp.asString(result && result.answer).trim() || "(empty answer)");
    lines.push("");
    lines.push("## Citations");
    const citations = Array.isArray(result && result.citations) ? result.citations : [];
    lines.push(citations.length > 0 ? citations.map((uid) => `- [${uid}]`).join("\n") : "- None returned.");
    lines.push("");
    lines.push("## Sources");
    const sources = Array.isArray(result && result.sources) ? result.sources : [];
    if (sources.length === 0) lines.push("- None returned.");
    for (const source of sources) {
      const parts = [
        `[${source.uid}]`,
        source.title || "",
        `statute=${source.statute_code || "n/a"}`,
        `type=${source.entity_type || "unknown"}`,
        `tier=${source.authority_tier || "n/a"}`,
        `has_full_text=${Boolean(source.has_full_text)}`,
        `stub=${Boolean(source.stub)}`,
        `mapping_type=${source.mapping_type || "none"}`,
        `track=${source.track || "statutory"}`,
        `pack_id=${source.pack_id || "none"}`,
      ];
      lines.push(`- ${parts.filter(Boolean).join(" | ")}`);
    }
    if (result && result.usage) {
      lines.push("");
      lines.push(
        `Usage: total_tokens=${result.usage.total_tokens ?? "?"} (prompt=${result.usage.prompt_tokens ?? "?"}, completion=${result.usage.completion_tokens ?? "?"}, cached=${result.usage.cached_tokens ?? "?"})`,
      );
    }
    lines.push("");
    lines.push("Note: this is Virtual CA's server-verified answer. Keep [uid] citations; disclose stub/supplement/mapping flags as shown. No model reasoning is returned or exposed.");
    return lines.join("\n").trimEnd();
  } catch (error) {
    return [
      "# Virtual CA verified answer unavailable",
      `Reason: ${mcp.describeError(error)}`,
      "Fallback: use Virtual CA Tax Research (no server LLM) or Virtual CA KB Lookup action=\"search\" / action=\"chunk\" / action=\"mapping\" to retrieve statutory evidence directly.",
    ].join("\n");
  }
}

async function actionStats(context, mcp, url) {
  const stats = await mcp.callTool(url, "get_stats", {}, 15000);
  const kb = (stats && stats.stats) || {};
  const lines = [];
  lines.push("# Virtual CA KB status");
  lines.push(`Version: ${stats.version || "unknown"} | LLM: ${stats.llm_enabled ? `enabled (${stats.llm_model || "unknown"})` : "disabled (retrieval tools only)"}`);
  const transport = (stats && stats.transport) || {};
  lines.push(
    `Transport: ${transport.type || "streamable-http"} ${transport.path || "/mcp"} | stateless=${Boolean(transport.stateless)} | json_response=${Boolean(transport.json_response)}`,
  );
  lines.push(
    `Counts: documents=${kb.documents ?? "?"} | chunks=${kb.chunks ?? "?"} | vectors=${kb.vectors ?? "?"} | nodes=${kb.nodes ?? "?"} | edges=${kb.edges ?? "?"} | sections=${kb.sections ?? "?"} | subsections=${kb.subsections ?? "?"} | rules=${kb.rules ?? "?"} | forms=${kb.forms ?? "?"} | schedules=${kb.schedules ?? "?"} | table_facts=${kb.table_facts ?? "?"} | memory_notes=${kb.memory_notes ?? "?"} | info_packs=${kb.info_packs ?? 0}`,
  );
  const packs = Array.isArray(stats && stats.packs) ? stats.packs : [];
  if (packs.length === 0) {
    lines.push("Information packs: none");
  } else {
    lines.push("Information packs:");
    for (const pack of packs) {
      lines.push(
        `- ${pack.pack_id} | track=${pack.track} | revision=${pack.revision || "n/a"} | title=${oneLine(pack.title || "", 100)} | units=${pack.unit_count ?? "?"} | facts=${pack.fact_count ?? "?"} | anchors=${pack.anchor_count ?? "?"}`,
      );
    }
  }
  if (stats && stats.limits) {
    const limits = stats.limits;
    lines.push(
      `Limits: message_chars=${limits.message_chars ?? "?"} | top_k_max=${limits.top_k_max ?? "?"} | block_content_chars=${limits.block_content_chars ?? "?"} | max_body_bytes=${limits.max_body_bytes ?? "?"} | thinking_budget_presets=${(limits.thinking_budget_presets || []).join(",") || "n/a"}`,
    );
  }
  return lines.join("\n");
}

module.exports.runtime = {
  handler: async function (args = {}) {
    const skillName = "Virtual CA KB Lookup";
    let mcp = null;
    try {
      mcp = require("./mcp-client.js");
      const safeArgs = args && typeof args === "object" ? args : {};
      const url = mcp.resolveMcpUrl(this && this.runtimeArgs);
      const action = mcp.asString(safeArgs.action).trim().toLowerCase();
      if (!action) {
        return `${skillName} error: 'action' is required. Valid actions: chunk, mapping, neighborhood, search, ask, stats.`;
      }
      introspectSafely(this, `Virtual CA KB Lookup: ${action}`);
      switch (action) {
        case "chunk":
          return await actionChunk(this, mcp, url, safeArgs);
        case "mapping":
          return await actionMapping(this, mcp, url, safeArgs);
        case "neighborhood":
          return await actionNeighborhood(this, mcp, url, safeArgs);
        case "search":
          return await actionSearch(this, mcp, url, safeArgs);
        case "ask":
          return await actionAsk(this, mcp, url, safeArgs);
        case "stats":
          return await actionStats(this, mcp, url);
        default:
          return `${skillName} error: unknown action '${oneLine(action, 40)}'. Valid actions: chunk, mapping, neighborhood, search, ask, stats.`;
      }
    } catch (error) {
      const message = mcp
        ? friendlyActionError(mcp, error)
        : `failed to load skill helper: ${String(error && error.message ? error.message : error)}`;
      logSafely(this, `[virtual-ca-kb-lookup] ${message}`);
      introspectSafely(this, `Virtual CA KB Lookup failed: ${message}`);
      return `${skillName} failed: ${message}`;
    }
  },
};
