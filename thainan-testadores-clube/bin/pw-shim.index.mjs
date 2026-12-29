// Caso o teste seja carregado como ESM: os testes do wat só importam test, expect e devices (tipos somem no build).
import m from "./index.js";
export const test = m.test;
export const expect = m.expect;
export const devices = m.devices;
export const defineConfig = m.defineConfig;
export default m.test;
