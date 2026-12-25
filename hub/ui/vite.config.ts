import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The hub serves a fixed list of files (PAGES in secure_hub/web.py), so the names must not change per build.
const names: Record<string, string> = { css: "style.css", woff2: "inter.woff2" };

export default defineConfig({
  base: "/static/",
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "../secure_hub/static",
    emptyOutDir: true,
    assetsDir: "",
    assetsInlineLimit: 0, // the page's security policy refuses fonts inside the CSS
    modulePreload: false,
    license: { fileName: "LICENSES.md" },
    rolldownOptions: {
      output: {
        codeSplitting: false, // the animation library would load parts later, from files the hub does not serve
        entryFileNames: "app.js",
        assetFileNames: ({ names: [name] }) => names[name.split(".").pop() ?? ""] ?? "[name].[ext]",
      },
    },
  },
});
