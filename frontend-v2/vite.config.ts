import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(() => {
  const target = process.env.PPE_API_ORIGIN || "http://127.0.0.1:8000";
  const proxy = {
    "/api": { target, changeOrigin: true },
  };

  return {
    plugins: [react()],
    server: {
      host: process.env.PPE_DEV_SERVER_HOST || "0.0.0.0",
      port: Number(process.env.PORT || 8443),
      strictPort: true,
      proxy,
    },
    preview: {
      host: "127.0.0.1",
      port: Number(process.env.PORT || 8443),
      strictPort: true,
      proxy,
    },
  };
});
