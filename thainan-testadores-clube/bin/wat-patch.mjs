// Ajustes do clube no web-agent-testers (MIT, commit af82597), aplicados na cópia instalada pelo prep:
// 1) dois aparelhos próprios em Chromium: "Clube Celular 390" (390x844, dsf 3, toque) e "Clube Desktop 1440"
//    (1440x900), as larguras da checklist do clube, usados na exploração e nos testes compilados;
// 2) personas pt-BR do clube no lugar das do plugin; 3) proveniência do trace diz Pi.
// Uso: node wat-patch.mjs <pasta do wat> <personas.json>. Falha alto se o código de cima mudou.
import { readFileSync, writeFileSync, copyFileSync, statSync } from "node:fs";
import { join } from "node:path";
const [wat, personas] = process.argv.slice(2);
if (process.argv.length !== 4 || !wat || !personas ||
    !statSync(wat, { throwIfNoEntry: false })?.isDirectory() ||
    !statSync(personas, { throwIfNoEntry: false })?.isFile()) {
  console.error("Uso: node wat-patch.mjs <pasta do wat> <personas.json>");
  process.exit(1);
}
const S = join(wat, "plugins/web-agent-testers/scripts");
const UA_ANDROID = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Mobile Safari/537.36";
const UA_DESKTOP = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36";
const devices = {
  "Clube Celular 390": { userAgent: UA_ANDROID, viewport: { width: 390, height: 844 }, screen: { width: 390, height: 844 },
    deviceScaleFactor: 3, isMobile: true, hasTouch: true, defaultBrowserType: "chromium" },
  "Clube Desktop 1440": { userAgent: UA_DESKTOP, viewport: { width: 1440, height: 900 }, screen: { width: 1440, height: 900 },
    deviceScaleFactor: 1, isMobile: false, hasTouch: false, defaultBrowserType: "chromium" },
};
writeFileSync(join(S, "clube-devices.ts"), `// aparelhos do clube (wat-patch.mjs)\nexport const CUSTOM_DEVICES: Record<string, any> = ${JSON.stringify(devices, null, 1)};\n`);
function troca(file, de, para, importLine) {
  const p = join(S, file);
  let s = readFileSync(p, "utf8");
  if (!s.includes(de)) throw new Error(`wat-patch: não achei em ${file}: ${de}`);
  s = s.replace(de, para);
  if (importLine && !s.includes(importLine)) {
    s = s.replace(/^(import [^\n]*\n)/m, `$1${importLine}\n`);
    if (!s.includes(importLine)) throw new Error(`wat-patch: não consegui inserir o import em ${file}`);
  }
  writeFileSync(p, s);
}
const IMP = 'import { CUSTOM_DEVICES } from "./clube-devices.ts";';
troca("browser.ts", "const descriptor = this.pw.devices[device];", "const descriptor = this.pw.devices[device] ?? CUSTOM_DEVICES[device];", IMP);
troca("browser.ts", 'agent: "web-agent-testers (Claude Code)"', 'agent: "web-agent-testers (Pi, pi_agent.py)"');
troca("wat.ts", "return loadPlaywright(HOME).devices as Devices;", "return { ...loadPlaywright(HOME).devices, ...CUSTOM_DEVICES } as Devices;", IMP);
troca("compile.ts", "const options = [`...devices[${q(device)}]`];",
  "const options = [CUSTOM_DEVICES[device] ? `...${JSON.stringify(CUSTOM_DEVICES[device])}` : `...devices[${q(device)}]`];", IMP);
copyFileSync(personas, join(wat, "plugins/web-agent-testers/personas.json"));
console.log("wat-patch: ok");
