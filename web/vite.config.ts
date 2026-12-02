import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Built output lands in ../gate/static, which the FastAPI app serves (index.html at /, hashed assets under /assets).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: { outDir: "../gate/static", emptyOutDir: true, sourcemap: false, chunkSizeWarningLimit: 700 },
  server: {
    port: 5173,
    proxy: Object.fromEntries(["/api", "/login", "/logout", "/auth", "/health"].map((p) => [p, { target: "http://localhost:8090", changeOrigin: true }])),
  },
});
