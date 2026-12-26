// Runs against the model that is currently loaded. Start it first: llm chat --no-browser
const { defineConfig } = require("@playwright/test");
module.exports = defineConfig({
  testDir: "e2e", testMatch: "live.spec.js", workers: 1, timeout: 180000, reporter: [["list"]],
  use: { baseURL: "http://127.0.0.1:8970", channel: process.platform === "win32" ? "msedge" : undefined },
});
