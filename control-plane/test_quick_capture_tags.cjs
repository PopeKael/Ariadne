const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "home.js"), "utf8");
const start = source.indexOf("function parseQuickCaptureSubjectTags");
const end = source.indexOf("function initializeQuickCapture", start);
assert.ok(start >= 0 && end > start, "subject tag parser is present");
const context = {};
vm.createContext(context);
vm.runInContext(source.slice(start, end), context);

const parsed = context.parseQuickCaptureSubjectTags("  local AI , project planning, LOCAL ai,, #calendar planning ");
assert.deepEqual(Array.from(parsed.tags), ["local AI", "project planning", "calendar planning"]);
assert.equal(parsed.error, "");

const existing = ["Knowledge Vault"];
const rejected = context.parseQuickCaptureSubjectTags("valid, " + "x".repeat(81), existing);
assert.equal(rejected.error, "Each subject tag must be 80 characters or fewer.");
assert.equal(rejected.tags, existing, "invalid input does not partially add tags");

console.log("PASS: comma-separated multiword tags trim, deduplicate case-insensitively, and reject overlong tags atomically.");
