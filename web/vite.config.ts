import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev proxy target; override with CSDEMO_API_URL (e.g. to run several stacks side by side).
declare const process: { env: Record<string, string | undefined> };

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: process.env.CSDEMO_API_URL ?? "http://localhost:8000", changeOrigin: true },
    },
  },
});
