import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import mdx from "@mdx-js/rollup";
import { readFileSync, realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";

const frontendRoot = fileURLToPath(new URL(".", import.meta.url));

const releaseSha = process.env.SWIFTCHART_RELEASE_SHA
  || process.env.VERCEL_GIT_COMMIT_SHA
  || "development";

function releaseManifest() {
  return {
    name: "swiftchart-release-manifest",
    apply: "build",
    generateBundle() {
      this.emitFile({
        type: "asset",
        fileName: "release.json",
        source: `${JSON.stringify({ release: releaseSha })}\n`,
      });
    },
  };
}

function oryVerificationFile() {
  return {
    name: "ory-verification-file",
    apply: "build",
    generateBundle() {
      this.emitFile({
        type: "asset",
        fileName: ".well-known/ory-verify.txt",
        source: readFileSync(new URL("./public/.well-known/ory-verify.txt", import.meta.url)),
      });
    },
  };
}

export default defineConfig({
  plugins: [mdx(), react(), releaseManifest(), oryVerificationFile()],
  server: {
    fs: {
      allow: [resolve(frontendRoot, ".."), realpathSync(resolve(frontendRoot, "node_modules"))],
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("@supabase")) return "supabase";
          if (id.includes("lightweight-charts")) return "charts";
          if (id.includes("node_modules")) return "vendor";
        },
      },
    },
  },
});
