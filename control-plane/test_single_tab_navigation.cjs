const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const home = fs.readFileSync(__dirname + "/home.js", "utf8");
const shell = fs.readFileSync(__dirname + "/page-shell.js", "utf8");
const helpers = home.slice(home.indexOf("function chatUrl("), home.indexOf("function el("));
const article = home.slice(home.indexOf("async function openNewsArticle("), home.indexOf("async function submitSignalFeedback("));
const signal = home.slice(home.indexOf("async function openSignalTldr("), home.indexOf("async function promoteSignalToVault("));
const calls = [];
const context = vm.createContext({URL, Date, TLDR_PROMPT: "Summary", state: {sessionId: "session", chatId: "old", selectedToolIds: new Set()},
  document: {querySelector: () => ({value: "all"})},
  window: {location: {origin: "https://ariadne.test", assign: url => calls.push(["navigate", url])}, open: () => { throw Error("popup"); }},
  postWithSessionRecovery: async (url, body) => { calls.push([url, body]); return url.endsWith("/new") ? {chat: {chat_id: "new-chat"}} : {ok: true}; },
  rememberChat: id => calls.push(["remember", id]), closeSession: () => calls.push(["close"])});
vm.runInContext(helpers + article + signal + "globalThis.news = openNewsArticle; globalThis.signal = openSignalTldr;", context);
async function run() {
  const status = {textContent: ""}, root = {querySelector: () => status};
  await context.news("article-id", "tldr_opened", {disabled: false}, root, "Summary");
  let url = new URL(calls.find(x => x[0] === "navigate")[1], "https://ariadne.test");
  assert.equal(url.pathname, "/chat");
  assert.equal(url.searchParams.get("chat_id"), "new-chat");
  assert.equal(url.searchParams.get("article_id"), "article-id");
  assert.equal(url.searchParams.get("article_action"), "tldr_opened");
  assert.equal(url.searchParams.get("prompt"), "Summary");
  assert.ok(calls.findIndex(x => x[0] === "close") < calls.findIndex(x => x[0] === "navigate"));
  calls.length = 0;
  await context.signal("signal-id", {disabled: false}, root);
  url = new URL(calls.find(x => x[0] === "navigate")[1], "https://ariadne.test");
  assert.equal(url.searchParams.get("signal_id"), "signal-id");
  assert.ok(calls.some(x => x[0] === "/api/home/signals/interaction"));
}
run().catch(error => { console.error(error); process.exitCode = 1; });
