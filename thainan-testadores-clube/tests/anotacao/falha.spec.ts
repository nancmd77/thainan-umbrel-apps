import { expect, test } from './pagina.js';

test('falha depois de acessar a página fictícia', async ({ page }) => {
  expect(page.url()).toBe('http://localhost:8080/outra-tela');
});
