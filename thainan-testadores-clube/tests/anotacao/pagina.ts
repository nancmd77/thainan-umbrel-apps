import { test as base } from '@playwright/test';
import type { BrowserContext } from '@playwright/test';

export { expect } from '@playwright/test';

// Substitui só o contexto: o Playwright real cria a fixture page, e o calço a estende.
export const test = base.extend({
  context: async ({}, use) => {
    const pagina = {
      on() {},
      isClosed: () => false,
      url: () => 'http://localhost:8080/setup',
    };
    await use({ newPage: async () => pagina } as unknown as BrowserContext);
  },
});
