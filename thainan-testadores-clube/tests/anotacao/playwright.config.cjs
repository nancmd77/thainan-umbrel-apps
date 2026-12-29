const { defineConfig } = require('@playwright/test');

module.exports = defineConfig({
  testDir: '.',
  workers: 1,
  retries: 0,
  reporter: [['json', { outputFile: 'replay/passadas/passada-1.json' }]],
});
