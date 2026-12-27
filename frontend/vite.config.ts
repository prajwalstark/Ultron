import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const backend = process.env["OPENTEAMMATE_DEV_API"] ?? "http://localhost:8700";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": { target: backend, ws: true } },
  },
  build: {
    outDir: "../backend/openteammate/static",
    emptyOutDir: true,
    // Fonts stay separate files: the content security policy refuses data: fonts.
    assetsInlineLimit: 0,
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.ts"],
    restoreMocks: true,
  },
});
