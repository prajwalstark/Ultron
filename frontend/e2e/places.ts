import { resolve } from "node:path";

/** Ports of their own, so the tests never touch an installation on this machine. */
export const APP = "http://localhost:8791";
export const MODEL = "http://127.0.0.1:11998";
export const LOG = resolve(import.meta.dirname, "../test-results/server.log");
