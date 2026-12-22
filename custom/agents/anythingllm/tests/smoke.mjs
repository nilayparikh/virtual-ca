#!/usr/bin/env node
/**
 * Live smoke test for the two Virtual CA AnythingLLM custom skills.
 *
 * Usage (from the Virtual CA repo root, with `virtual-ca mcp` running):
 *   node custom/agents/anythingllm/tests/smoke.mjs
 *
 * Env:
 *   VIRTUAL_CA_MCP_URL   override MCP endpoint (default http://127.0.0.1:8001/mcp)
 *   SMOKE_INCLUDE_ASK=1  also run the slower optional `ask` action
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const packageRoot = path.resolve(__dirname, "..");
const mcpUrl = process.env.VIRTUAL_CA_MCP_URL || "http://127.0.0.1:8001/mcp";

const failures = [];
function check(name, condition, detail = "") {
  if (condition) {
    console.log(`ok - ${name}`);
  } else {
    console.error(`FAIL - ${name}${detail ? `: ${detail}` : ""}`);
    failures.push(name);
  }
}

function makeContext(skillName, hubId, url = mcpUrl) {
  const introspection = [];
  return {
    runtimeArgs: { VIRTUAL_CA_MCP_URL: url },
    config: { name: skillName, hubId, version: "1.0.0" },
    introspect: (message) => introspection.push(String(message)),
    logger: () => {},
    introspection,
  };
}

function validateManifest(folder, expectedHubId) {
  const file = path.join(packageRoot, folder, "plugin.json");
  const manifest = JSON.parse(fs.readFileSync(file, "utf8"));
  check(`${expectedHubId}: plugin.json active`, manifest.active === true);
  check(`${expectedHubId}: hubId matches folder`, manifest.hubId === expectedHubId);
  check(`${expectedHubId}: schema skill-1.0.0`, manifest.schema === "skill-1.0.0");
  check(`${expectedHubId}: imported true`, manifest.imported === true);
  check(`${expectedHubId}: name/version/description present`, Boolean(manifest.name && manifest.version && manifest.description));
  check(`${expectedHubId}: entrypoint handler.js + params`, manifest.entrypoint?.file === "handler.js" && manifest.entrypoint?.params && typeof manifest.entrypoint.params === "object");
  check(`${expectedHubId}: setup_args VIRTUAL_CA_MCP_URL`, Boolean(manifest.setup_args?.VIRTUAL_CA_MCP_URL?.input?.default));
  check(`${expectedHubId}: 1-3 examples`, Array.isArray(manifest.examples) && manifest.examples.length >= 1 && manifest.examples.length <= 3);
  for (const [index, example] of (manifest.examples || []).entries()) {
    let parsed;
    try {
      parsed = JSON.parse(example.call);
    } catch (error) {
      check(`${expectedHubId}: example ${index + 1} call is valid JSON`, false, String(error));
      continue;
    }
    const allowed = new Set(Object.keys(manifest.entrypoint.params || {}));
    const unknown = Object.keys(parsed).filter((key) => !allowed.has(key));
    check(`${expectedHubId}: example ${index + 1} call uses known params`, unknown.length === 0, unknown.join(","));
    for (const [key, value] of Object.entries(manifest.entrypoint.params || {})) {
      if (key in parsed) {
        const expectedType = value.type;
        const actualType = typeof parsed[key];
        const typeOk =
          expectedType === "number"
            ? actualType === "number"
            : expectedType === "boolean"
              ? actualType === "boolean"
              : actualType === "string";
        check(`${expectedHubId}: example ${index + 1} ${key} is ${expectedType}`, typeOk);
      }
    }
  }
  for (const [name, parameter] of Object.entries(manifest.entrypoint.params || {})) {
    check(`${expectedHubId}: param ${name} has description/type`, Boolean(parameter.description && ["string", "number", "boolean"].includes(parameter.type)));
  }
  check(`${expectedHubId}: handler.js exists`, fs.existsSync(path.join(packageRoot, folder, "handler.js")));
  check(`${expectedHubId}: mcp-client.js exists`, fs.existsSync(path.join(packageRoot, folder, "mcp-client.js")));
  return manifest;
}

async function main() {
  console.log(`Virtual CA AnythingLLM skills smoke test @ ${mcpUrl}`);
  console.log("");

  validateManifest("virtual-ca-tax-research", "virtual-ca-tax-research");
  validateManifest("virtual-ca-kb-lookup", "virtual-ca-kb-lookup");

  const researchSkill = require(path.join(packageRoot, "virtual-ca-tax-research", "handler.js"));
  const lookupSkill = require(path.join(packageRoot, "virtual-ca-kb-lookup", "handler.js"));
  const research = researchSkill.runtime;
  const lookup = lookupSkill.runtime;
  const researchCtx = makeContext("Virtual CA Tax Research", "virtual-ca-tax-research");
  const lookupCtx = makeContext("Virtual CA KB Lookup", "virtual-ca-kb-lookup");

  // ---- Lookup: validation + all retrieval actions -----------------------
  let out = await lookup.handler.call(lookupCtx, {});
  check("lookup: missing action returns string error", typeof out === "string" && out.includes("'action' is required"));
  out = await lookup.handler.call(lookupCtx, { action: "learn" });
  check("lookup: unknown action returns clear error", typeof out === "string" && out.includes("unknown action"));
  out = await lookup.handler.call(lookupCtx, { action: "chunk", uid: "../evil" });
  check("lookup: invalid uid rejected without network call", typeof out === "string" && out.includes("invalid uid"));
  out = await lookup.handler.call(lookupCtx, { action: "search", query: "cess", filters: "foo=bar" });
  check("lookup: unsupported filter key rejected", typeof out === "string" && out.includes("unsupported filter key"));
  out = await lookup.handler.call(lookupCtx, { action: "neighborhood", uid: "ITA_2025:SEC:202", include: "subsections,bogus" });
  check("lookup: invalid include category rejected", typeof out === "string" && out.includes("invalid include categories"));
  out = await lookup.handler.call(makeContext("Virtual CA KB Lookup", "virtual-ca-kb-lookup", "http://127.0.0.1:9/mcp"), { action: "stats" });
  check("lookup: unreachable server returns actionable error", typeof out === "string" && out.includes("cannot reach Virtual CA MCP"));

  out = await lookup.handler.call(lookupCtx, { action: "stats" });
  check("lookup stats: string + KB counts", typeof out === "string" && out.includes("# Virtual CA KB status") && out.includes("documents="));

  out = await lookup.handler.call(lookupCtx, { action: "chunk", uid: "ITA_2025:SEC:73", full: true });
  check("lookup chunk full: includes Sl. 4 specified security row", typeof out === "string" && out.includes("ITA_2025:SEC:73") && out.includes("specified security or sweat equity shares") && out.includes("Fair market value taken into account"));
  check("lookup chunk full: bulk full text without excerpt flag", !out.includes("excerpted=true") && out.includes("Electronic Gold Receipt") && out.length > 7000, `length=${out.length}`);
  out = await lookup.handler.call(lookupCtx, { action: "chunk", uid: "ITA_2025:SEC:202", full: false });
  check("lookup chunk compact: includes section 202 slab table", typeof out === "string" && out.includes("Upto ` 400000 | Nil") && out.includes("get_chunk tool"));
  out = await lookup.handler.call(lookupCtx, { action: "chunk", uid: "ITA_2025:SEC:202, ITA_2025:SEC:516", full: false });
  check(
    "lookup chunk batched: both requested UIDs returned in one call",
    typeof out === "string" && out.includes("ITA_2025:SEC:202") && out.includes("ITA_2025:SEC:516") && out.includes("Requested UIDs (2") && out.length <= 110500,
    `length=${typeof out === "string" ? out.length : "n/a"}`,
  );
  const batch8 = ["ITA_2025:SEC:73", "ITA_2025:SEC:19", "ITA_2025:SEC:202", "ITA_2025:SEC:196", "ITA_2025:SEC:198", "ITA_2025:SEC:156", "ITA_2025:SEC:93", "ITA_2025:SEC:516"];
  out = await lookup.handler.call(lookupCtx, { action: "chunk", uid: batch8.join(","), full: true });
  check(
    "lookup chunk batch-8: all requested full blocks prioritized",
    typeof out === "string" &&
      out.includes("Requested UIDs (8; max 8 per call)") &&
      batch8.every((uid) => out.includes(`[EVIDENCE uid=${uid} |`)) &&
      out.length <= 110500 &&
      !out.includes("excerpted=true"),
    `length=${typeof out === "string" ? out.length : "n/a"}`,
  );

  out = await lookup.handler.call(lookupCtx, { action: "mapping", section: "111A" });
  check("lookup mapping 111A auto: direct to ITA_2025:SEC:196", typeof out === "string" && out.includes("ITA_1961 → ITA_2025") && out.includes("status: direct") && out.includes("ITA_2025:SEC:196"));
  out = await lookup.handler.call(lookupCtx, { action: "mapping", section: "80C", from_act: "ITA_1961", to_act: "ITA_2025" });
  check("lookup mapping 80C: split to ITA_2025:SEC:123", typeof out === "string" && out.includes("status: split") && out.includes("ITA_2025:SEC:123"));
  out = await lookup.handler.call(lookupCtx, { action: "mapping", section: "202" });
  check("lookup mapping 202 auto: direct from old 115BAC", typeof out === "string" && out.includes("ITA_1961:SEC:115BAC") && out.includes("ITA_2025:SEC:202"));
  out = await lookup.handler.call(lookupCtx, { action: "mapping", section: "111A,80C" });
  check(
    "lookup mapping batched: both mappings resolved in one call",
    typeof out === "string" && out.includes("Sections (2") && out.includes("ITA_2025:SEC:196") && out.includes("ITA_2025:SEC:123") && out.includes("status: direct") && out.includes("status: split"),
  );

  out = await lookup.handler.call(lookupCtx, { action: "neighborhood", uid: "ITA_2025:SEC:196", include: "subsections,xrefs" });
  check("lookup neighborhood 196: includes subsection 196-1 and relations", typeof out === "string" && out.includes("ITA_2025:SUB:196-1") && out.includes("relations:"));
  out = await lookup.handler.call(lookupCtx, { action: "neighborhood", uid: "ITA_2025:SEC:196,ITA_2025:SEC:198", include: "subsections" });
  check(
    "lookup neighborhood batched: both UIDs return blocks",
    typeof out === "string" && out.includes("UIDs (2; max 6 per call)") && out.includes("ITA_2025:SUB:196-1") && out.includes("ITA_2025:SUB:198-1"),
  );

  out = await lookup.handler.call(lookupCtx, { action: "search", query: "Health and Education Cess", filters: "statute_code=ITA_2025,entity_type=subsection", top_k: 3 });
  check("lookup search filtered: returns cess subsection with score", typeof out === "string" && out.includes("ITA_2025:SUB:536-15") && out.includes("score="));
  check("lookup search filtered: returns full block text", typeof out === "string" && out.includes("4% of such income-tax and surcharge") && !out.includes("excerpted=true"));

  // ---- Research: validation --------------------------------------------
  out = await research.handler.call(researchCtx, { question: "   " });
  check("research: blank question returns error", typeof out === "string" && out.includes("'question' is required"));
  out = await research.handler.call(researchCtx, { question: "cess", statute_code: "bad code!" });
  check("research: invalid statute code returns error", typeof out === "string" && out.includes("invalid statute code"));
  out = await research.handler.call(makeContext("Virtual CA Tax Research", "virtual-ca-tax-research", "not a url ::"), { question: "cess" });
  check("research: invalid URL returns error", typeof out === "string" && out.includes("invalid VIRTUAL_CA_MCP_URL"));

  // ---- Research: full FY 2026-27 / AY 2027-28 scenario ----------------
  const started = Date.now();
  out = await research.handler.call(researchCtx, {
    question:
      "For FY 2026-27 (AY 2027-28), I am a resident individual aged 35 under the new tax regime. I have salary income, an ESOP perquisite from listed shares, short-term capital gains on listed equity, long-term capital gains on listed equity, dividend income and interest income. What statutory provisions, rates, thresholds, rebate, surcharge marginal relief and cess apply to compute my total tax liability?",
    statute_code: "ITA_2025",
    sections: "111A,112A,196,198,202,156,19,73,93,516",
    top_k: 5,
  });
  const elapsed = Date.now() - started;
  check("research full: string return", typeof out === "string");
  check("research full: full-text bulk dossier within safety ceiling", out.length > 50000 && out.length <= 205000, `length=${out.length}`);
  check("research full: dossier sections", ["# Virtual CA Tax Research", "## Section mappings", "## Coverage checks", "## Statutory evidence", "## Warnings and gaps", "## How to use this dossier"].every((header) => out.includes(header)));
  const researchBlocks = (out.match(/\[EVIDENCE uid=/g) || []).length;
  check("research full: bulk evidence blocks included", researchBlocks >= 80 && researchBlocks <= 150, `blocks=${researchBlocks}`);
  check("research full: no per-block excerpt flags", !out.includes("excerpted=true"));
  check("research full: full section 73 table included", out.includes("Fair market value taken into account for the purposes of the said clause"));
  check("research full: full section 19 deduction table included", out.includes("where income-tax is computed under section 202(1)"));
  for (const uid of [
    "ITA_2025:SEC:202",
    "ITA_2025:SUB:17-4-h",
    "ITA_2025:SUB:17-1-d",
    "ITA_2025:SEC:73",
    "ITA_2025:SEC:19",
    "ITA_2025:SUB:196-1-b-i",
    "ITA_2025:SUB:198-2-a",
    "ITA_2025:SUB:156-2-b",
    "ITA_2025:SUB:536-15",
    "ITA_2025:SUB:93-1-h",
    "ITA_2025:SUB:516-b",
  ]) {
    check(`research full: includes key evidence ${uid}`, out.includes(uid));
  }
  check("research full: mapping 111A → ITA_2025:SEC:196", out.includes("ITA_1961:SEC:111A → ITA_2025:SEC:196"));
  check("research full: mapping 112A → ITA_2025:SEC:198", out.includes("ITA_1961:SEC:112A → ITA_2025:SEC:198"));
  check("research full: mapping 87A → ITA_2025:SEC:156", out.includes("ITA_1961:SEC:87A → ITA_2025:SEC:156"));
  check("research full: stub exclusion disclosed", out.includes("has_full_text=false"));
  check("research full: no reasoning fields leaked", !out.includes("reasoning_content") && !out.includes("stm_delta") && !out.includes("thinking_budget_tokens"));
  check("research full: introspected completion", researchCtx.introspection.some((message) => message.includes("dossier ready")));
  console.log(`   (research full scenario took ${elapsed} ms, output ${out.length} chars)`);

  // ---- Research: section mapping controls + small query ----------------
  out = await research.handler.call(researchCtx, {
    question: "How is old section 80C mapped to the Income-tax Act 2025 and what deduction provision corresponds?",
    sections: "80C",
    top_k: 4,
  });
  check("research 80C: mapping status split", typeof out === "string" && out.includes("status=split") && out.includes("ITA_2025:SEC:123"));
  check("research 80C: output bounded", out.length < 20000);

  out = await research.handler.call(researchCtx, {
    question: "Deduction for interest on securities under old:57",
    sections: "old:57,new:93",
    top_k: 3,
  });
  check("research old:57 marker: maps old 57 → new 93", typeof out === "string" && out.includes("ITA_1961:SEC:57 → ITA_2025:SEC:93"));
  check("research old:57 marker: evidence includes 93-1", out.includes("ITA_2025:SUB:93-1"));

  // ---- Optional ask action (slow; server LLM) --------------------------
  if (process.env.SMOKE_INCLUDE_ASK === "1") {
    const askStarted = Date.now();
    out = await lookup.handler.call(lookupCtx, {
      action: "ask",
      query: "What is the tax rate on long-term capital gains on listed equity for a resident individual under section 198?",
      statute_code: "ITA_2025",
      top_k: 4,
    });
    check("lookup ask (optional): returns verified answer shell", typeof out === "string" && out.includes("# Virtual CA verified answer") && out.includes("Verification:") && out.includes("[ITA_2025:"));
    check("lookup ask (optional): no reasoning/trace leaked", !out.includes("reasoning_content") && !out.includes("stm_delta"));
    console.log(`   (optional ask took ${Date.now() - askStarted} ms)`);
  } else {
    console.log("skip - optional ask action (set SMOKE_INCLUDE_ASK=1 to run; can take ~60s)");
  }

  console.log("");
  if (failures.length > 0) {
    console.error(`FAILED: ${failures.length} check(s): ${failures.join("; ")}`);
    process.exit(1);
  }
  console.log("All live smoke checks passed.");
}

main().catch((error) => {
  console.error("Smoke test aborted with unexpected error:", error && error.stack ? error.stack : error);
  process.exit(1);
});
