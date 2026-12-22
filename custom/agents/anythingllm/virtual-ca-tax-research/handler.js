"use strict";

/**
 * Virtual CA Tax Research — AnythingLLM custom agent skill.
 *
 * Controlled, multi-query retrieval workbench over the user's local Virtual CA
 * MCP server. It uses deterministic MCP retrieval tools only (no server-side
 * answer LLM): get_stats, hybrid_search, query_context, resolve_mapping,
 * get_section_neighborhood, and resources/read for full untruncated chunks.
 *
 * It always returns a string. It never throws to AnythingLLM and never exposes
 * model reasoning/thinking content.
 */

// Bulk evidence mode: gather relevant chunks in full and let the host LLM
// reason over them across bounded tool rounds. These ceilings are only a
// context safety net; any block not included is listed in warnings with its UID
// so the agent can fetch it explicitly in a later KB Lookup round.
const MAX_EVIDENCE_BLOCKS = 150;
const MAX_EVIDENCE_CHARS = 150000;
const MAX_FULL_READS = 200;
const MAX_SECTION_REFS = 32;
const MAX_QUERIES = 32;
const MAX_NEIGHBORHOOD_TARGETS = 24;
const MAX_FINAL_CHARS = 200000;

const TIER_ORDER = [
  "current_act",
  "prior_act",
  "rules",
  "forms",
  "circulars",
  "schedules",
  "mandatory",
  "developmental",
  "memory",
];

const TOPICS = [
  {
    id: "new_regime",
    label: "New tax regime slabs (section 202)",
    uidPattern: /^ITA_2025:(?:SEC:202|SUB:202-)/,
    test: /new[\s-]*(?:tax[\s-]*)?regime|\b202\b|\bslabs?\b/i,
    oldSections: ["115BAC"],
    queries: ["new tax regime slab rates section 202 total income individual"],
    coverage: [/400000[\s\S]{0,500}(?:5\s*%|Nil)/i],
    gap: "No retrieved block showed the section 202 new-regime slab table.",
  },
  {
    id: "esop",
    label: "ESOP / sweat-equity perquisite and cost of acquisition",
    uidPattern: /^ITA_2025:(?:SEC:17$|SUB:17-|SEC:73$|SUB:73-)/,
    test: /\besop\b|employee\s+stock|sweat\s+equity|specified\s+security|restricted\s+stock|\brsu\b|perquisite/i,
    queries: [
      "ESOP specified security sweat equity shares perquisite fair market value exercise date section 17",
      "cost of acquisition specified security sweat equity shares section 73",
    ],
    coverage: [
      /specified security[\s\S]{0,400}(?:fair market value|sweat equity)|sweat equity[\s\S]{0,400}fair market value|specified security or sweat equity shares allotted|17-4-h/i,
    ],
    gap: "No retrieved block linked ESOP/sweat-equity perquisite valuation or cost of acquisition.",
  },
  {
    id: "salary",
    label: "Salary deductions and standard deduction (section 19)",
    uidPattern: /^ITA_2025:(?:SEC:19$|SUB:19-)/,
    test: /\bsalar(?:y|ies)\b|standard\s+deduction|\bwages?\b|payroll|employer/i,
    queries: ["Deductions from salaries Standard deduction table section 19"],
    coverage: [/standard deduction[\s\S]{0,300}(?:75000|75,000)|(?:75000|75,000)[\s\S]{0,200}standard deduction/i],
    gap: "No retrieved block showed the section 19 salary deductions table or standard deduction.",
  },
  {
    id: "stcg",
    label: "Short-term capital gains on listed equity (section 196)",
    uidPattern: /^ITA_2025:(?:SEC:196$|SUB:196-)/,
    test: /\bstcg\b|short[\s-]*term\s+capital|\b111A\b|\b196\b/i,
    oldSections: ["111A"],
    queries: [
      "income-tax calculated on short-term capital gains equity shares STT section 196 twenty per cent",
      "section 196 sub-section (1) short-term capital gains equity share STT paid",
    ],
    coverage: [/short[\s-]*term\s+capital\s+gains[\s\S]{0,400}20\s*%|20\s*%[\s\S]{0,400}short[\s-]*term\s+capital\s+gains/i],
    gap: "No retrieved block showed the special short-term capital gains rate/conditions.",
  },
  {
    id: "ltcg",
    label: "Long-term capital gains on listed equity (section 198)",
    uidPattern: /^ITA_2025:(?:SEC:198$|SUB:198-)/,
    test: /\bltcg\b|long[\s-]*term\s+capital|\b112A\b|\b198\b/i,
    oldSections: ["112A"],
    queries: [
      "income-tax calculated on long-term capital gains equity shares section 198 exemption 125000 twelve and half per cent",
      "long-term capital gains section 198(1)(b) equity share STT paid clause (a) total income includes",
    ],
    coverage: [/(?:125000|1,25,000)[\s\S]{0,300}12\.5\s*%|12\.5\s*%[\s\S]{0,300}(?:125000|1,25,000)/i],
    gap: "No retrieved block showed the section 198 ₹125,000 threshold or 12.5% rate.",
  },
  {
    id: "dividend",
    label: "Dividend income and deduction bar (sections 92/93)",
    uidPattern: /^ITA_2025:(?:SEC:92$|SUB:92-|SEC:93$|SUB:93-)/,
    test: /\bdividend/i,
    queries: [
      "dividend income section 92(2)(a) income from other sources",
      "dividend income or income from units of a Mutual Fund specified under Schedule VII no deduction shall be allowed section 93(2)",
    ],
    coverage: [/dividend[\s\S]{0,500}(?:no deduction|income from other sources)|income from other sources[\s\S]{0,500}dividend/i],
    gap: "No retrieved block showed how dividend income is charged or the section 93(2) deduction bar.",
  },
  {
    id: "interest",
    label: "Interest and other-sources deductions (sections 92/93)",
    uidPattern: /^ITA_2025:(?:SEC:92$|SUB:92-|SEC:93$|SUB:93-)/,
    test: /\binterest\b|fixed\s+deposit|savings\s+account|other\s+sources/i,
    queries: ["income from other sources interest deductions section 93 section 92"],
    coverage: [/income from other sources|other sources[\s\S]{0,300}interest|interest[\s\S]{0,300}other sources/i],
    gap: "No retrieved block showed the income-from-other-sources deduction rules.",
  },
  {
    id: "surcharge",
    label: "Surcharge rates and marginal relief (First Schedule / section 536)",
    uidPattern: /^ITA_2025:(?:SEC:536$|SUB:536-)/,
    test: /\bsurcharge\b|marginal\s+relief|fifty\s+lakh|50\s*lakh|one\s+crore|1\s*crore|two\s+crore|2\s*crore|five\s+crore|5\s*crore/i,
    queries: [
      "surcharge on income-tax individual rates marginal relief Table 1 Table 2 Paragraph F First Schedule",
      "surcharge on income-tax computed paragraph A to E section 196 197 198 Table 1",
    ],
    coverage: [/surcharge[\s\S]{0,1500}(?:exceeds|exceeding)[\s\S]{0,300}(?:10|15|25|37)\s*%|(?:10|15|25|37)\s*%[\s\S]{0,300}surcharge[\s\S]{0,100}(?:total income|exceeds)/i],
    gap: "No retrieved block states explicit surcharge rate tiers/thresholds or the marginal-relief Table 2 amounts. Treat surcharge rates as unverified: do not invent them; ask the user to confirm or load the First Schedule table.",
  },
  {
    id: "rebate",
    label: "Rebate and marginal relief (section 156)",
    uidPattern: /^ITA_2025:(?:SEC:156$|SUB:156-|SEC:202$)/,
    test: /\brebate\b|\b87A\b|section\s*156\b|twelve\s+lakh|12\s*lakh/i,
    oldSections: ["87A"],
    queries: ["rebate marginal relief total income exceeds twelve lakh section 156"],
    coverage: [
      /(?:twelve\s+lakh|12,00,000|1200000)[\s\S]{0,400}(?:\b60000\b|60,000|100%\s+of\s+the\s+income-tax)|(?:\b60000\b|60,000)[\s\S]{0,300}(?:twelve\s+lakh|12,00,000|1200000)/i,
      /income-tax\s+payable[\s\S]{0,200}exceeds[\s\S]{0,200}excess\s+of\s+twelve\s+lakh/i,
    ],
    gap: "No retrieved block showed the section 156 rebate thresholds/amounts or marginal relief.",
  },
  {
    id: "cess",
    label: "Health and Education Cess (section 536)",
    uidPattern: /^ITA_2025:SUB:536-1[56]$/,
    test: /\bcess\b|health\s+and\s+education/i,
    queries: ["Health and Education Cess four per cent income-tax surcharge"],
    coverage: [/cess[\s\S]{0,300}(?:4\s*%|four\s+per\s+cent)|(?:4\s*%|four\s+per\s+cent)[\s\S]{0,300}cess/i],
    gap: "No retrieved block showed the Health and Education Cess rate.",
  },
  {
    id: "rounding",
    label: "Rounding of total income/tax (section 516)",
    uidPattern: /^ITA_2025:(?:SEC:516$|SUB:516-)/,
    test: /\bround(?:ing|ed|s)?\b|\b516\b/i,
    queries: ["rounding off amount of total income payable refundable nearest multiple of ten section 516"],
    coverage: [/multiple\s+of\s+ten|rounded\s+off|rounding\s+off/i],
    gap: "No retrieved block showed the section 516 rounding rule.",
  },
  {
    id: "holding_period",
    label: "Holding period / short-term capital asset definition (section 2)",
    uidPattern: /^ITA_2025:SUB:2-10[12]/,
    test: /holding\s+period|capital\s+gain|short[\s-]*term|long[\s-]*term|\besop\b|sweat\s+equity/i,
    queries: [
      "short-term capital asset definition held twenty-four months section 2(101)",
    ],
    coverage: [/(?:twenty-four|24)\s+months/i],
    gap: "No retrieved block showed the holding-period definition for short-term/long-term capital assets.",
  },
];

// ---------------------------------------------------------------------------
// Small utilities
// ---------------------------------------------------------------------------

function introspectSafely(context, message) {
  try {
    if (context && typeof context.introspect === "function") {
      context.introspect(String(message).slice(0, 300));
    }
  } catch (_error) {
    // UI introspection must never break the skill.
  }
}

function logSafely(context, message) {
  try {
    if (context && typeof context.logger === "function") {
      context.logger(String(message).slice(0, 400));
    }
  } catch (_error) {
    // Logging must never break the skill.
  }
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

function tierRank(block) {
  let tier = block && block.authority_tier;
  if (!tier) {
    if (block.entity_type === "info_unit") {
      tier = block.track === "mandatory" ? "mandatory" : "developmental";
    } else if (block.entity_type === "form") tier = "forms";
    else if (block.entity_type === "rule") tier = "rules";
    else if (block.entity_type === "schedule") tier = "schedules";
    else if (["memory_note", "table_fact"].includes(block.entity_type)) tier = "memory";
    else tier = "current_act";
  }
  const index = TIER_ORDER.indexOf(tier);
  return index === -1 ? TIER_ORDER.length : index;
}

function normalizeRefToken(raw) {
  let token = String(raw == null ? "" : raw)
    .trim()
    .replace(/^(?:sections?|sec\.?|u\/s)\s+/i, "")
    .replace(/^[.,;:]+|[.,;:]+$/g, "")
    .trim();
  if (!token) return null;
  let forced = null;
  const forcedMatch = /^(old|new):(.+)$/i.exec(token);
  if (forcedMatch) {
    forced = forcedMatch[1].toLowerCase();
    token = forcedMatch[2].trim();
  }
  token = token.toUpperCase();
  return { token, forced };
}

function parseExplicitSections(raw) {
  if (typeof raw !== "string") return [];
  const specs = [];
  const seen = new Set();
  for (const part of raw.split(/[\s,;]+/)) {
    const parsed = normalizeRefToken(part);
    if (!parsed) continue;
    const key = `${parsed.forced || ""}:${parsed.token}`;
    if (seen.has(key)) continue;
    seen.add(key);
    specs.push({ ...parsed, explicit: true });
  }
  return specs;
}

function extractAutoSections(question, topics, preferOldNumeric) {
  const found = [];
  const seen = new Set();
  const add = (token) => {
    const parsed = normalizeRefToken(token);
    if (!parsed || parsed.token.length > 40) return;
    if (seen.has(parsed.token)) return;
    seen.add(parsed.token);
    found.push({ ...parsed, explicit: false });
  };
  const explicitRefRegex =
    /\b(?:sections?|sec\.?|u\/s)\s*([0-9]{1,3}[A-Za-z]{0,4}(?:\([0-9A-Za-z]+\))?)/gi;
  let match;
  while ((match = explicitRefRegex.exec(question)) !== null) add(match[1]);
  const letteredRegex = /\b(\d{1,3}[A-Z]{1,4})\b/g;
  while ((match = letteredRegex.exec(question)) !== null) add(match[1]);
  for (const topic of topics) {
    for (const token of topic.oldSections || []) add(token);
  }
  // Numeric auto refs are intentionally not harvested from arbitrary numbers
  // (amounts/years); only explicit "section N" and known topic refs above.
  void preferOldNumeric;
  return found;
}

function parseSectionRefKey(ref) {
  if (/^ITA_2025:SEC:/i.test(ref)) return { kind: "new_uid" };
  if (/^ITA_1961:SEC:/i.test(ref)) return { kind: "old_uid" };
  return { kind: "section" };
}

function mappingPlanFor(spec, explicit, preferOldNumeric) {
  const token = spec.token;
  const info = parseSectionRefKey(token);
  if (info.kind === "new_uid") {
    return {
      directions: [
        { section: token, from: "ITA_2025", to: "ITA_1961" },
        { section: token, from: "ITA_1961", to: "ITA_2025" },
      ],
      directCurrentUid: token,
      tryFallback: false,
    };
  }
  if (info.kind === "old_uid") {
    return {
      directions: [{ section: token, from: "ITA_1961", to: "ITA_2025" }],
      directCurrentUid: null,
      tryFallback: false,
    };
  }
  if (spec.forced === "old") {
    return {
      directions: [{ section: token, from: "ITA_1961", to: "ITA_2025" }],
      directCurrentUid: null,
      tryFallback: false,
    };
  }
  if (spec.forced === "new") {
    return {
      directions: [{ section: token, from: "ITA_2025", to: "ITA_1961" }],
      directCurrentUid: /^\d{1,3}[A-Z]{0,4}$/.test(token)
        ? `ITA_2025:SEC:${token}`
        : null,
      tryFallback: false,
    };
  }
  const looksOld = /[A-Z]/.test(token) || preferOldNumeric;
  const primary = looksOld
    ? { section: token, from: "ITA_1961", to: "ITA_2025" }
    : { section: token, from: "ITA_2025", to: "ITA_1961" };
  const reverse = looksOld
    ? { section: token, from: "ITA_2025", to: "ITA_1961" }
    : { section: token, from: "ITA_1961", to: "ITA_2025" };
  return {
    directions: explicit ? [primary, reverse] : [primary],
    directCurrentUid: null,
    tryFallback: explicit,
  };
}

async function resolveSectionRef(url, mcp, spec, options) {
  const record = {
    ref: spec.token,
    forced: spec.forced || null,
    explicit: Boolean(spec.explicit),
    directions: [],
    found: false,
    directUid: null,
    targetUids: [],
    blocks: [],
  };
  const plan = mappingPlanFor(spec, Boolean(spec.explicit), options.preferOldNumeric);
  record.directUid = plan.directCurrentUid;
  if (plan.directCurrentUid) record.targetUids.push(plan.directCurrentUid);

  for (let i = 0; i < plan.directions.length; i += 1) {
    const direction = plan.directions[i];
    const attempt = {
      from_act: direction.from,
      to_act: direction.to,
      found: false,
      status: null,
      payload: null,
      error: null,
    };
    try {
      const payload = await mcp.callTool(
        url,
        "resolve_mapping",
        { section: direction.section, from_act: direction.from, to_act: direction.to },
        15000,
      );
      attempt.payload = payload;
      attempt.found = payload && payload.found === true;
      attempt.status = payload && payload.status ? payload.status : null;
      if (attempt.found) {
        record.found = true;
        const mappings = Array.isArray(payload.mappings) ? payload.mappings : [];
        for (const mapping of mappings) {
          if (mapping && typeof mapping.new_uid === "string") {
            record.targetUids.push(mapping.new_uid);
          }
          if (mapping && typeof mapping.old_uid === "string" && mapping.old_uid.startsWith("ITA_1961:")) {
            // Prior-Act text is generally a stub; it is reported in the mapping
            // line but not added as evidence content.
          }
        }
        const payloadBlocks = Array.isArray(payload.blocks) ? payload.blocks : [];
        for (const block of payloadBlocks) {
          if (block && typeof block.uid === "string") record.blocks.push(block);
        }
      }
    } catch (error) {
      attempt.error = mcp.describeError(error);
    }
    record.directions.push(attempt);
    if (attempt.found) break;
    // Explicit refs may try the reverse direction when the first is absent.
    if (!spec.explicit) break;
    if (plan.tryFallback === false && i === 0) break;
  }

  if (
    spec.explicit &&
    !record.found &&
    /^\d{1,3}[A-Z]{0,4}$/.test(spec.token) &&
    !record.directUid
  ) {
    record.directUid = `ITA_2025:SEC:${spec.token}`;
    record.targetUids.push(record.directUid);
  }
  record.targetUids = [...new Set(record.targetUids)];
  return record;
}

function topicMatchesBlock(topic, block) {
  if (!topic || !block) return false;
  if (topic.uidPattern && !topic.uidPattern.test(block.uid || "")) return false;
  const text = `${block.title || ""}\n${block.content || ""}`;
  return topic.coverage.some((pattern) => pattern.test(text));
}

function collectBlock(store, block, source, priority, skippedStubs) {
  if (!block || typeof block.uid !== "string" || !block.uid.trim()) return;
  if (block.has_full_text === false || block.stub === true) {
    skippedStubs.add(block.uid);
    return;
  }
  const content = typeof block.content === "string" ? block.content : "";
  if (!content.trim()) return;
  const existing = store.get(block.uid);
  if (!existing) {
    store.set(block.uid, {
      block: { ...block },
      priority,
      sources: new Set([source]),
    });
    return;
  }
  existing.priority += priority;
  existing.sources.add(source);
  if (content.length > (existing.block.content || "").length) {
    existing.block = { ...existing.block, ...block };
  }
}

function belongsToMappedSection(uid, mappedUid) {
  if (!uid || !mappedUid) return false;
  if (uid === mappedUid) return true;
  const match = /^(.+):SEC:(.+)$/.exec(mappedUid);
  if (!match) return false;
  const [, prefix, section] = match;
  const escaped = section.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`^${prefix}:(?:SUB|PROV|EXPL|CLAUSE):${escaped}(?:-|$)`).test(uid);
}

function previewSingleLine(value, maxLength = 220) {
  const text = String(value == null ? "" : value).replace(/\s+/g, " ").trim();
  return text.length > maxLength ? `${text.slice(0, maxLength - 1)}…` : text;
}

/**
 * Section lead chunks often contain only the heading and section number; the
 * operative text lives in child SubSection chunks. Printing those leads as if
 * they were empty evidence invites redundant lookup calls.
 */
function isHeadingOnlySection(block, content) {
  if (!block || block.entity_type !== "section") return false;
  const text = String(content || "").trim();
  if (!text || text.length > 140) return false;
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (lines.length !== 2) return false;
  return /^\d{1,3}[A-Z]{0,4}\.?$/.test(lines[1]);
}

// ---------------------------------------------------------------------------
// Skill runtime
// ---------------------------------------------------------------------------

module.exports.runtime = {
  handler: async function (args = {}) {
    const skillName = "Virtual CA Tax Research";
    let mcp = null;
    try {
      mcp = require("./mcp-client.js");
      const safeArgs = args && typeof args === "object" ? args : {};

      const rawQuestion = typeof safeArgs.question === "string" ? safeArgs.question : "";
      const question = rawQuestion.trim();
      if (!question) {
        return `${skillName} error: 'question' is required. Provide the full income-tax question, including tax year, regime, residential status and amounts where available.`;
      }
      if (question.length > 8000) {
        return `${skillName} error: question is ${question.length} characters; the Virtual CA MCP limit is 8,000. Shorten it and keep the essential facts, amounts, tax year and regime.`;
      }
      const url = mcp.resolveMcpUrl(this && this.runtimeArgs);
      const statute = mcp.normalizeStatuteCode(safeArgs.statute_code);
      const topK = mcp.asInt(safeArgs.top_k, 5, 2, 8);
      const explicitRaw = typeof safeArgs.sections === "string" ? safeArgs.sections : "";
      const preferOldNumeric =
        /\bold\s+(?:tax\s+)?(?:act|regime|section)|\b1961\b|repealed|prior\s+act/i.test(
          `${question} ${explicitRaw}`,
        );

      const stats = await mcp.callTool(url, "get_stats", {}, 15000);
      const kbStats = (stats && stats.stats) || {};

      // ----- topic detection ------------------------------------------------
      const topicText = `${question}\n${explicitRaw}`;
      const selectedTopicIds = new Set();
      for (const topic of TOPICS) {
        if (topic.test.test(topicText)) selectedTopicIds.add(topic.id);
      }
      const looksComputation =
        /\b(?:compute|calculate|calculation|tax liability|total tax|how much tax|tax payable|refund|surcharge|marginal relief)\b/i.test(
          question,
        );
      if (looksComputation) {
        selectedTopicIds.add("surcharge");
        selectedTopicIds.add("cess");
        if (!/\bold\s+(?:tax\s+)?regime|\b1961\b/i.test(question)) {
          selectedTopicIds.add("new_regime");
        }
      }
      const selectedTopics = TOPICS.filter((topic) => selectedTopicIds.has(topic.id));

      // ----- query plan -----------------------------------------------------
      const queryTasks = [];
      const seenQueries = new Set();
      const addQuery = (task) => {
        const key = task.query.trim().toLowerCase();
        if (!key || seenQueries.has(key)) return;
        if (queryTasks.length >= MAX_QUERIES) return;
        seenQueries.add(key);
        queryTasks.push(task);
      };
      addQuery({
        id: "question",
        query: question,
        top_k: topK,
        weight: 1.0,
      });
      for (const topic of selectedTopics) {
        for (const queryText of topic.queries) {
          addQuery({
            id: topic.id,
            query: queryText,
            top_k: Math.min(8, Math.max(6, topK)),
            weight: 1,
          });
        }
      }

      // ----- section mapping plan ------------------------------------------
      const explicitSpecs = parseExplicitSections(explicitRaw);
      const autoSpecs = extractAutoSections(question, selectedTopics, preferOldNumeric);
      const explicitTokens = new Set(explicitSpecs.map((s) => s.token));
      const refSpecs = [...explicitSpecs];
      const seenRefTokens = new Set(explicitTokens);
      for (const spec of autoSpecs) {
        if (seenRefTokens.has(spec.token)) continue;
        seenRefTokens.add(spec.token);
        refSpecs.push(spec);
      }
      const refsTruncated = refSpecs.length > MAX_SECTION_REFS;
      const refsToResolve = refSpecs.slice(0, MAX_SECTION_REFS);

      const warnings = [];
      if (refsTruncated) {
        warnings.push(
          `Only the first ${MAX_SECTION_REFS} section references were mapped; supply the rest in 'sections' if needed.`,
        );
      }

      // ----- Phase 1: retrieval queries + mapping resolution ---------------
      const queryPromise = runPool(queryTasks, 4, async (task) => {
        const toolArgs = { query: task.query, top_k: task.top_k };
        if (statute) toolArgs.filters = { statute_code: statute };
        const result = await mcp.callTool(url, "hybrid_search", toolArgs, 20000);
        return result;
      });

      const contextPromise = (async () => {
        try {
          const contextArgs = { question, top_k: Math.min(Math.max(topK, 5), 8) };
          if (statute) contextArgs.statute_code = statute;
          return await mcp.callTool(url, "query_context", contextArgs, 30000);
        } catch (error) {
          return { __error: mcp.describeError(error) };
        }
      })();

      const mappingPromise = runPool(refsToResolve, 4, async (spec) => {
        return resolveSectionRef(url, mcp, spec, { preferOldNumeric });
      });

      const [queryResults, contextResult, mappingResults] = await Promise.all([
        queryPromise,
        contextPromise,
        mappingPromise,
      ]);

      const store = new Map();
      const skippedStubs = new Set();
      const queryOutcomes = [];

      queryResults.forEach((outcome, index) => {
        const task = queryTasks[index];
        if (!outcome.ok) {
          queryOutcomes.push({
            id: task.id,
            count: 0,
            error: mcp.describeError(outcome.error),
          });
          warnings.push(`Query '${task.id}' failed: ${mcp.describeError(outcome.error)}`);
          return;
        }
        const results = Array.isArray(outcome.value && outcome.value.results)
          ? outcome.value.results
          : [];
        queryOutcomes.push({ id: task.id, count: results.length, error: null });
        const rankCurve = [10, 7, 5, 3.5, 2.5, 1.5];
        results.forEach((block, rank) => {
          const base = rankCurve[rank] ?? 1;
          collectBlock(store, block, task.id, base * task.weight, skippedStubs);
        });
      });

      if (contextResult && contextResult.__error) {
        warnings.push(`query_context failed: ${contextResult.__error}`);
      } else if (contextResult && Array.isArray(contextResult.blocks)) {
        const contextBlocks = contextResult.blocks;
        queryOutcomes.push({ id: "question_context", count: contextBlocks.length, error: null });
        contextBlocks.forEach((block, rank) => {
          const rankPoints = Math.max(1, topK - rank) * 0.9;
          collectBlock(store, block, "question_context", rankPoints, skippedStubs);
        });
      }

      const mappingRecords = [];
      for (let i = 0; i < mappingResults.length; i += 1) {
        const spec = refsToResolve[i];
        const outcome = mappingResults[i];
        if (!outcome.ok) {
          mappingRecords.push({
            ref: spec.token,
            forced: spec.forced || null,
            explicit: Boolean(spec.explicit),
            directions: [
              {
                from_act: null,
                to_act: null,
                found: false,
                status: null,
                payload: null,
                error: mcp.describeError(outcome.error),
              },
            ],
            found: false,
            directUid: null,
            targetUids: [],
            blocks: [],
          });
          continue;
        }
        mappingRecords.push(outcome.value);
      }

      // Collect mapping payload blocks and mapped target UIDs.
      const mappedTargets = [];
      const mappedTargetSet = new Set();
      for (const record of mappingRecords) {
        for (const block of record.blocks) {
          collectBlock(store, block, "mapping", 4, skippedStubs);
        }
        for (const targetUid of record.targetUids) {
          if (!mappedTargetSet.has(targetUid)) {
            mappedTargetSet.add(targetUid);
            mappedTargets.push(targetUid);
          }
        }
      }

      // ----- Phase 2: neighborhoods for mapped/explicit current sections ---
      const neighborhoodTargets = mappedTargets.slice(0, MAX_NEIGHBORHOOD_TARGETS);
      const neighborhoodResults = await runPool(neighborhoodTargets, 2, async (uid) => {
        return await mcp.callTool(
          url,
          "get_section_neighborhood",
          {
            uid,
            hops: 1,
            include: ["subsections", "provisos"],
          },
          20000,
        );
      });
      const neighborhoodCounts = new Map();
      neighborhoodResults.forEach((outcome, index) => {
        const targetUid = neighborhoodTargets[index];
        if (!outcome.ok) {
          warnings.push(
            `Neighborhood lookup for ${targetUid} failed: ${mcp.describeError(outcome.error)}`,
          );
          return;
        }
        const blocks =
          outcome.value && Array.isArray(outcome.value.blocks) ? outcome.value.blocks : [];
        neighborhoodCounts.set(targetUid, blocks.length);
        blocks.forEach((block, rank) => {
          const priority = Math.max(1.2, 4.2 - Math.min(rank, 20) * 0.15);
          collectBlock(store, block, "neighborhood", priority, skippedStubs);
        });
      });

      // Promote mapped/explicit targets so the exact current-Act unit and its
      // family outrank incidental search hits.
      for (const entry of store.values()) {
        const uid = entry.block.uid;
        for (const target of mappedTargets) {
          if (uid === target) {
            entry.priority += 24;
          } else if (belongsToMappedSection(uid, target)) {
            entry.priority += 8;
          }
        }
      }

      // Guarantee that each triggered topic's best available evidence survives
      // the output budget: boost the first collected block(s) that satisfy the
      // topic's coverage pattern.
      for (const topic of selectedTopics) {
        let boosted = 0;
        for (const entry of store.values()) {
          if (topicMatchesBlock(topic, entry.block)) {
            entry.priority += boosted === 0 ? 18 : boosted === 1 ? 12 : 10;
            boosted += 1;
            if (boosted >= 3) break;
          }
        }
      }

      // ----- Phase 3: rank, load full text in bulk, and select evidence ------
      const rankedCandidates = [...store.values()]
        .filter((entry) => entry.block && entry.block.uid)
        .map((entry) => {
          const rank = tierRank(entry.block);
          const sortScore = entry.priority + (TIER_ORDER.length - rank) * 1.5;
          return { entry, sortScore };
        })
        .sort((a, b) => b.sortScore - a.sortScore);

      // Replace MCP tool excerpts with full resource text in parallel. No
      // per-block trim happens here or during selection: a block is included in
      // full, or listed as deferred when a context safety ceiling is reached.
      const preloadCandidates = rankedCandidates.slice(0, MAX_FULL_READS);
      const hydrated = await mcp.hydrateFullBlocks(
        url,
        preloadCandidates.map((candidate) => candidate.entry.block),
        { timeoutMs: 30000, concurrency: 4 },
      );
      preloadCandidates.forEach((candidate, index) => {
        if (hydrated.blocks[index]) candidate.entry.block = hydrated.blocks[index];
      });
      warnings.push(...hydrated.warnings);

      const candidates = rankedCandidates.map((candidate) => {
        const block = candidate.entry.block;
        const content = typeof block.content === "string" ? block.content.trim() : "";
        return {
          ...candidate,
          content,
          cost: content.length + 220,
        };
      });

      const selected = [];
      const deferredForCap = [];
      let usedChars = 0;
      let headingOnlySkipped = 0;
      for (const candidate of candidates) {
        if (!candidate.content) continue;
        if (isHeadingOnlySection(candidate.entry.block, candidate.content)) {
          headingOnlySkipped += 1;
          continue;
        }
        if (selected.length >= MAX_EVIDENCE_BLOCKS) {
          deferredForCap.push(candidate.entry.block.uid);
          continue;
        }
        if (selected.length > 0 && usedChars + candidate.cost > MAX_EVIDENCE_CHARS) {
          deferredForCap.push(candidate.entry.block.uid);
          continue;
        }
        selected.push({
          entry: candidate.entry,
          block: candidate.entry.block,
          content: candidate.content,
        });
        usedChars += candidate.cost;
      }
      const deferredCount = deferredForCap.length;

      // Output order: authority tier, then priority within the tier.
      selected.sort((a, b) => {
        const tierDiff = tierRank(a.block) - tierRank(b.block);
        if (tierDiff !== 0) return tierDiff;
        return b.entry.priority - a.entry.priority;
      });

      // ----- Coverage checks ------------------------------------------------
      const evidenceText = selected
        .map((item) => `${item.block.title || ""}\n${item.content}`)
        .join("\n\n");
      const coverageLines = [];
      let gapCount = 0;
      for (const topic of selectedTopics) {
        let matchedUid = null;
        for (const item of selected) {
          if (topicMatchesBlock(topic, { ...item.block, content: item.content })) {
            matchedUid = item.block.uid;
            break;
          }
        }
        if (matchedUid) {
          coverageLines.push(`- [covered] ${topic.label} (${matchedUid})`);
        } else {
          gapCount += 1;
          coverageLines.push(`- [GAP] ${topic.label} — ${topic.gap}`);
        }
      }

      // ----- Build dossier --------------------------------------------------
      const versionText = stats && stats.version ? stats.version : "unknown";
      const llmText =
        stats && stats.llm_enabled
          ? `enabled (${stats.llm_model || "unknown model"})`
          : "disabled (retrieval tools only)";
      const packCount = Array.isArray(stats && stats.packs) ? stats.packs.length : 0;
      const scopeText = statute || "all loaded statutes";

      const lines = [];
      lines.push("# Virtual CA Tax Research — evidence dossier");
      lines.push(`Question: ${previewSingleLine(question, 520)}`);
      lines.push(
        `KB: Virtual CA ${versionText} | docs=${kbStats.documents ?? "?"} | chunks=${kbStats.chunks ?? "?"} | sections=${kbStats.sections ?? "?"} | rules=${kbStats.rules ?? "?"} | forms=${kbStats.forms ?? "?"} | schedules=${kbStats.schedules ?? "?"} | info_packs=${packCount} | server LLM: ${llmText}`,
      );
      lines.push(
        `Scope: ${scopeText} | Retrieval: ${queryTasks.length} hybrid queries + query_context | Topics: ${selectedTopics.map((t) => t.id).join(", ") || "main question only"} | Section refs resolved: ${mappingRecords.length} | Neighborhood families: ${neighborhoodTargets.length}`,
      );
      lines.push("");

      lines.push("## Section mappings (current Act ITA_2025 ↔ prior Act ITA_1961)");
      const mappingLines = [];
      for (const record of mappingRecords) {
        if (!record.found && !record.explicit && !record.directUid) continue;
        for (const direction of record.directions) {
          const dirLabel =
            direction.from_act && direction.to_act
              ? `${direction.from_act} → ${direction.to_act}`
              : "lookup";
          if (direction.error) {
            mappingLines.push(
              `- \`${record.ref}\` (${dirLabel}): lookup error — ${mcp.sanitizeText(direction.error, 200)}`,
            );
            continue;
          }
          const payload = direction.payload || {};
          if (!payload.found) {
            mappingLines.push(`- \`${record.ref}\` (${dirLabel}): found=false (no mapping)`);
            continue;
          }
          const mappings = Array.isArray(payload.mappings) ? payload.mappings : [];
          const mapText = mappings
            .map((mapping) => {
              const raw = mapping && mapping.raw_reference;
              const oldSection = String((mapping && mapping.old_uid) || "").split(":").pop();
              const extraRaw = raw && raw !== oldSection ? `; raw_ref=${raw}` : "";
              const remarks = mapping && mapping.remarks ? `; remarks=${mcp.sanitizeText(mapping.remarks, 100)}` : "";
              return `${mapping.old_uid} → ${mapping.new_uid} [${mapping.mapping_type}${extraRaw}${remarks}; target_full_text=${Boolean(mapping.has_full_text)}]`;
            })
            .join("; ");
          const statuses = Array.isArray(payload.mapping_statuses)
            ? payload.mapping_statuses.join(", ")
            : "";
          const statusText = payload.status || "n/a";
          const extraStatuses = statuses && statuses !== statusText ? ` (${statuses})` : "";
          mappingLines.push(
            `- \`${record.ref}\` (${dirLabel}): status=${statusText}${extraStatuses} | ${mapText || "no mapping rows"}${payload.source_uid ? ` | source=${payload.source_uid} source_full_text=${Boolean(payload.source_has_full_text)}` : ""}`,
          );
        }
        if (record.directUid) {
          mappingLines.push(`- \`${record.ref}\`: current-Act unit fetched directly (${record.directUid}).`);
        }
      }
      lines.push(mappingLines.length > 0 ? mappingLines.join("\n") : "- No section references were detected or supplied.");
      lines.push("");

      lines.push("## Coverage checks");
      lines.push(coverageLines.length > 0 ? coverageLines.join("\n") : "- No topic-specific coverage checks were triggered.");
      lines.push("");

      lines.push(
        `## Statutory evidence (${selected.length} blocks; ordered current Act → prior Act → rules → forms → schedules → packs → memory)`,
      );
      if (selected.length === 0) {
        lines.push("No full-text evidence blocks were retrieved. Check the KB status and question wording, or use Virtual CA KB Lookup with action=\"search\".");
      }
      for (const item of selected) {
        const block = item.block;
        const flagParts = [
          `entity=${block.entity_type || "unknown"}`,
          `full_text=${block.has_full_text !== false}`,
          `stub=${Boolean(block.stub)}`,
          `track=${block.track || "statutory"}`,
        ];
        if (block.mapping_type && block.mapping_type !== "none") {
          flagParts.push(`mapping_type=${block.mapping_type}`);
        }
        if (block.pack_id) flagParts.push(`pack=${block.pack_id}`);
        if (block.content_truncated) flagParts.push("mcp_truncated=true");
        if (block.statute_code) flagParts.push(`statute=${block.statute_code}`);
        if (block.authority_tier) flagParts.push(`tier=${block.authority_tier}`);
        if (block.mapping_remarks) flagParts.push(`mapping_remarks=${mcp.sanitizeText(block.mapping_remarks, 100)}`);
        lines.push(
          `[EVIDENCE uid=${block.uid} | ${flagParts.join(" | ")}]`,
        );
        lines.push(`title: ${previewSingleLine(block.title || "", 200)}`);
        lines.push(`sources: ${[...item.entry.sources].slice(0, 5).join(", ")}`);
        lines.push(item.content);
        lines.push("[/EVIDENCE]");
        lines.push("");
      }

      lines.push("## Warnings and gaps");
      const warningLines = [];
      for (const warning of warnings) warningLines.push(`- ${warning}`);
      if (skippedStubs.size > 0) {
        warningLines.push(
          `- ${skippedStubs.size} stub/prior-Act block(s) with has_full_text=false were excluded from evidence content (mappings record them); disclose that full prior-law text is not loaded.`,
        );
      }
      if (headingOnlySkipped > 0) {
        warningLines.push(
          `- ${headingOnlySkipped} heading-only section lead block(s) omitted as redundant; the operative sub-section evidence is included where retrieved.`,
        );
      }
      const truncatedUids = selected
        .filter((item) => item.block.content_truncated)
        .map((item) => item.block.uid);
      if (truncatedUids.length > 0) {
        const shown = truncatedUids.slice(0, 12);
        warningLines.push(
          `- Full-text resource reads failed or remained truncated for: ${shown.join(", ")}${truncatedUids.length > shown.length ? `, and ${truncatedUids.length - shown.length} more` : ""}. Fetch these UIDs in a Virtual CA KB Lookup action="chunk" round before relying on a cut-off condition.`,
        );
      }
      if (deferredCount > 0) {
        const shown = deferredForCap.slice(0, 30);
        warningLines.push(
          `- ${deferredCount} candidate block(s) were deferred by the output safety ceilings (max_blocks=${MAX_EVIDENCE_BLOCKS}, evidence_budget=${MAX_EVIDENCE_CHARS} chars, total_candidates=${candidates.length}; no block text was truncated).${shown.length > 0 ? ` Deferred UIDs: ${shown.join(", ")}${deferredCount > shown.length ? `, and ${deferredCount - shown.length} more` : ""}.` : ""} Use additional Virtual CA KB Lookup action="chunk" round(s) for UIDs relevant to the calculation.`,
        );
      }
      if (gapCount > 0) {
        warningLines.push(
          `- ${gapCount} listed coverage gap(s) are KB limitations. Do not search repeatedly for them; state the missing input as unverified and ask the user to confirm it or load the source document.`,
        );
      }
      const supplemental = selected.filter(
        (item) => item.block.track && item.block.track !== "statutory",
      );
      if (supplemental.length > 0) {
        const packs = [...new Set(supplemental.map((item) => `${item.block.pack_id || "unknown-pack"} (${item.block.track})`))];
        warningLines.push(
          `- Supplemental Information Pack evidence included: ${packs.join(", ")}. Label it as supplemental, not statute, and prefer statutory text on conflict.`,
        );
      }
      if (warningLines.length === 0) warningLines.push("- None.");
      lines.push(warningLines.join("\n"));
      lines.push("");
      lines.push("## How to use this dossier");
      lines.push("- Understand + Gaps/Assumptions: read the full dossier above (full chunk text, not excerpts), the Coverage checks and Warnings; list supplied facts, material gaps and explicit assumptions.");
      lines.push("- Plan + Execute: if a needed condition/rate is missing, `mcp_truncated=true`, or a UID is deferred, plan and run batched Virtual CA KB Lookup rounds (up to 8 UIDs/sections for chunk/mapping, 6 for neighborhood). Never one call per UID, repeat an identical lookup, or re-fetch full blocks already shown.");
      lines.push("- Grounding loop with circuit breaker: keep fetching only while a missing material condition could change the result; stop at the soft cap of 4 lookup rounds or the host AGENT_MAX_TOOL_CALLS limit (recommended 8), then finalize with assumptions, limitations and gaps explicit.");
      lines.push("- Final results: cite exact [uid] values; keep special-rate capital gains separate from slab-rate income; apply rebate, surcharge/marginal relief, cess, rounding and taxes paid in the evidenced order; disclose stubs, mapping status (split/merged/omitted) and pack attribution.");
      lines.push("- For amendment footnotes (\"Substituted for ...\"), the main provision text is the operative current text and the footnote is history; do not loop to reconcile. Evidence dossier from the local Virtual CA KB — educational/reference information only, not legal or tax advice.");

      let output = lines.join("\n");
      if (output.length > MAX_FINAL_CHARS) {
        output = `${output.slice(0, MAX_FINAL_CHARS - 200).trimEnd()}\n\n[Output safety slice applied; some evidence was cut by the transport ceiling. Request omitted UIDs in another batched KB Lookup round or answer from the complete blocks above.]`;
      }
      introspectSafely(
        this,
        `Virtual CA: dossier ready — ${selected.length} evidence blocks, ${mappingRecords.length} section refs, ${gapCount} coverage gap(s).`,
      );
      return output;
    } catch (error) {
      const message = mcp ? mcp.describeError(error) : `failed to load skill helper: ${String(error && error.message ? error.message : error)}`;
      logSafely(this, `[virtual-ca-tax-research] ${message}`);
      introspectSafely(this, `Virtual CA Tax Research failed: ${message}`);
      return `${skillName} failed: ${message}`;
    }
  },
};
