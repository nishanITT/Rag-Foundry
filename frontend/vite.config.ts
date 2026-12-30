import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  const apiTarget = env.VITE_API_PROXY_TARGET || "http://127.0.0.1:8000";
  return {
    plugins: [react()],
    server: {
      proxy: {
        "/collections": apiTarget,
        "/retrieval": apiTarget,
        "/evaluation": apiTarget,
        "/auth": apiTarget,
        "/health": apiTarget,
        "/workspaces": apiTarget,
        "/providers": apiTarget,
        "/workspace": apiTarget,
        "/admin": apiTarget,
      },
    },
  };
});
