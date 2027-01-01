import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/**
 * frontend の単体テスト（`npm test`）。画面の結合は Playwright（`e2e/`）が受け持つ。
 *
 * テストは `src/**\/*.test.{ts,tsx}` に置く。`tsconfig.app.json` の対象に入るので、
 * 本体と同じ厳しさで型検査される（`vitest` の関数は明示的に import する）。
 */
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.ts"],
    restoreMocks: true,
    // Node 25 以降は標準の localStorage（既定では undefined）を持ち、jsdom の
    // localStorage が使われなくなる。テストではブラウザと同じ jsdom 側を使う。
    execArgv: ["--no-experimental-webstorage"],
  },
});
