import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  // Dev proxy target; override with CSDEMO_API_URL or VITE_API_TARGET (e.g. to run
  // several stacks side by side). loadEnv also reads these from the process env.
  const env = loadEnv(mode, ".", ["VITE_", "CSDEMO_"]);
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        "/api": { target: env.CSDEMO_API_URL || env.VITE_API_TARGET || "http://localhost:8000", changeOrigin: true },
      },
    },
  };
});
