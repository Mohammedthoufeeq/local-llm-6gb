// Runs the real page and chat server against a scripted model, so every run is the same.
const { defineConfig } = require("@playwright/test");
module.exports = defineConfig({
  testDir: "e2e", testMatch: "chat.spec.js", workers: 1, timeout: 30000,
  reporter: [["list"]],
  use: { baseURL: "http://127.0.0.1:8971", channel: process.platform === "win32" ? "msedge" : undefined,
         screenshot: "only-on-failure" },
  webServer: { command: "python e2e/fake_stack.py", url: "http://127.0.0.1:8971/api/status", reuseExistingServer: false },
});
