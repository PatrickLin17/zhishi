import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

export default defineConfig({
  base: "./",
  plugins: [react(), {
    name: "bundled-third-party-notices",
    generateBundle() {
      const packages = new Map<string, string>();
      // PostCSS emits Tailwind's base CSS. Motion's entry point can be removed
      // after its re-exports are resolved. Neither is reliably a rendered module.
      const directories = new Set(["tailwindcss", "motion"].map(
        (name) => join(import.meta.dirname, "node_modules", name).replaceAll("\\", "/"),
      ));
      for (const id of this.getModuleIds()) {
        if (id.startsWith("\0") || !id.includes("node_modules") || !this.getModuleInfo(id)?.isIncluded) continue;
        const normalized = id.replaceAll("\\", "/").split("?")[0];
        const boundary = normalized.lastIndexOf("/node_modules/") + "/node_modules/".length;
        const parts = normalized.slice(boundary).split("/");
        directories.add(normalized.slice(0, boundary) + parts.slice(0, parts[0].startsWith("@") ? 2 : 1).join("/"));
      }
      for (const directory of directories) {
        const metadataPath = join(directory, "package.json");
        if (!existsSync(metadataPath)) this.error(`Missing bundled package metadata for ${directory}`);
        const metadata = JSON.parse(readFileSync(metadataPath, "utf8"));
        const key = `${metadata.name}@${metadata.version}`;
        if (packages.has(key)) continue;
        const legalFiles = readdirSync(directory).filter((name) => /^(licen[sc]e|notice|copying)(\.|$)/i.test(name));
        let legalText = legalFiles.map((name) => `${name}\n${readFileSync(join(directory, name), "utf8")}`).join("\n\n");
        if (!legalText) {
          const readme = readdirSync(directory).find((name) => /^readme\.md$/i.test(name));
          const section = readme && readFileSync(join(directory, readme), "utf8").match(/^## Licen[sc]e\s*\n([\s\S]*)/im);
          if (section && section[1].includes("Permission is hereby granted")) legalText = `${readme}\n${section[0]}`;
        }
        const retainedLicense = join(import.meta.dirname, "public", "licenses", `${metadata.name.replaceAll("/", "-")}@${metadata.version}.txt`);
        if (!legalText && existsSync(retainedLicense)) legalText = readFileSync(retainedLicense, "utf8");
        if (!legalText) this.error(`Missing bundled license for ${key}`);
        packages.set(key, `${key}\nLicense: ${metadata.license || "see below"}\n${legalText}`);
      }
      this.emitFile({
        type: "asset", fileName: "THIRD_PARTY_NOTICES.txt",
        source: [...packages.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([, notice]) => notice).join("\n\n----------------------------------------\n\n"),
      });
    },
  }],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
  },
  build: {
    outDir: "app-dist",
    emptyOutDir: true,
  },
});
