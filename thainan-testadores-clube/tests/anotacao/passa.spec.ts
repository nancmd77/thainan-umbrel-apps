import { expect, test } from './pagina.js';

test('passa depois de acessar a página fictícia', async ({ page }) => {
  expect(page.url()).toBe('http://localhost:8080/setup');
});
