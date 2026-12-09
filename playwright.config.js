const { defineConfig } = require('@playwright/test');
module.exports = defineConfig({
  testDir: './tests/browser',
  use: { baseURL: 'http://localhost:8080', browserName: 'chromium' },
  reporter: 'list',
  retries: 0,
});
