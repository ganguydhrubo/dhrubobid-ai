import { execFileSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const desktop = dirname(fileURLToPath(import.meta.url));
const root = resolve(desktop, "..");
const frontend = join(root, "frontend");
const source = join(frontend, "dist");
const output = join(desktop, "dist");
if (!existsSync(join(source, "index.html"))) {
  throw new Error("Build frontend first with VITE_API_BASE=/api/v1.");
}
rmSync(output, { recursive: true, force: true });
cpSync(source, output, { recursive: true });
const notices = join(output, "licenses");
mkdirSync(notices);
cpSync(join(root, "LICENSE"), join(notices, "DhruboBid-Source-LICENSE.txt"));
cpSync(join(root, "NOTICE"), join(notices, "DhruboBid-NOTICE.txt"));
const goroot = execFileSync("go", ["env", "GOROOT"], { encoding: "utf8" }).trim();
cpSync(join(goroot, "LICENSE"), join(notices, "Go-LICENSE.txt"));

const { packages } = JSON.parse(readFileSync(join(frontend, "package-lock.json"), "utf8"));
const licenseText = ["Frontend dependency notices (production dependency tree)"];
for (const [rel, entry] of Object.entries(packages)) {
  if (!rel.startsWith("node_modules/") || entry.dev) continue;
  const directory = resolve(frontend, rel);
  if (!directory.startsWith(join(frontend, "node_modules") + sep) || !existsSync(directory)) continue;
  const metadata = JSON.parse(readFileSync(join(directory, "package.json"), "utf8"));
  const names = readdirSync(directory, { withFileTypes: true }).filter((file) => file.isFile() &&
    /^(?:license|licence|copying|notice|copyright)(?:[-_.].*)?$/i.test(file.name)).map((file) => file.name);
  licenseText.push(`\n--- ${metadata.name}@${metadata.version} (${metadata.license ?? "See package notices"}) ---`);
  for (const name of names) {
    licenseText.push(name, readFileSync(join(directory, name), "utf8"));
  }
}
writeFileSync(join(notices, "Frontend-THIRD-PARTY.txt"), licenseText.join("\n"));
