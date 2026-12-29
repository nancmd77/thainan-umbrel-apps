// Encaminha 127.0.0.1:<porta> -> <host>:<porta destino>, pra o clube local abrir como http://localhost:8080
// (origem segura pro Chromium: crypto.subtle, service worker e cookies se comportam como em https).
import net from "node:net";
const [porta, host, destino] = process.argv.slice(2);
net.createServer((c) => {
  const s = net.connect(Number(destino), host);
  c.pipe(s); s.pipe(c);
  const fim = () => { c.destroy(); s.destroy(); };
  c.on("error", fim); s.on("error", fim); c.on("close", fim); s.on("close", fim);
}).listen(Number(porta), "127.0.0.1", () => console.log(`fwd: 127.0.0.1:${porta} -> ${host}:${destino}`));
