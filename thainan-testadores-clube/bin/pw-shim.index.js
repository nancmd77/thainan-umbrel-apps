// Calço do @playwright/test SÓ para o replay dos testes compilados (não muda nenhum byte do teste).
// O teste do wat faz `import { test, expect, devices } from "@playwright/test"`; na pasta do replay esse nome
// resolve pra cá, e aqui reexportamos o @playwright/test REAL (o mesmo que o cli.js carrega, caminho absoluto em
// REPLAY_PW_REAL, então só existe uma cópia da biblioteca) com um `page` estendido que, quando o teste falha,
// anota a URL onde ele estava (`replay-url-na-falha`). O classifica.py usa isso pra saber a tela da falha.
"use strict";
const real = require(process.env.REPLAY_PW_REAL);

const test = real.test.extend({
  page: async ({ page }, use, testInfo) => {
    let ultima = "";
    const nav = (f) => { try { if (f === page.mainFrame()) ultima = f.url(); } catch (_) { /* página fechada */ } };
    page.on("framenavigated", nav);
    await use(page);
    // No Playwright 1.63, o worker encerra as fixtures de teste antes de enviar status e annotations em testEnd.
    if (testInfo.status !== testInfo.expectedStatus) {
      let url = ultima;
      try { if (!page.isClosed()) url = page.url(); } catch (_) { /* mantém a última navegação */ }
      testInfo.annotations.push({ type: "replay-url-na-falha", description: url || "" });
    }
  },
});

module.exports = { ...real, test, default: test };
