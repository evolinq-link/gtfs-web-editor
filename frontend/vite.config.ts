import { fileURLToPath } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");

  // 開発時は Vite が /api をバックエンドへ転送する。これによりブラウザから見た
  // オリジンが 1 つになり、CORS 設定も Cookie の SameSite 問題も発生しない
  // （設計書 I-5）。本番は Caddy が同じ役割を担う。
  const apiTarget = env.VITE_API_PROXY_TARGET ?? "http://localhost:8000";

  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      // tsconfig.app.json の paths と対応させる
      alias: {
        "@": fileURLToPath(new URL("./src", import.meta.url)),
      },
    },
    server: {
      host: true, // コンテナ外からアクセスできるようにする
      port: 5173,
      strictPort: true,
      proxy: {
        "/api": {
          target: apiTarget,
          changeOrigin: false,
          // Export の ZIP ダウンロードなど大きな応答を通すため
          timeout: 0,
        },
      },
      watch: {
        // Docker の bind mount ではネイティブのファイル監視が届かないことがある
        usePolling: true,
        interval: 300,
      },
    },
    build: {
      outDir: "dist",
      sourcemap: mode !== "production",
      rollupOptions: {
        output: {
          // 地図と表は別ルートで遅延読み込みする（UI 設計 20章）。
          // ベンダを分けておくと初回ロードのキャッシュ効率が上がる。
          manualChunks: {
            react: ["react", "react-dom"],
          },
        },
      },
    },
  };
});
