// Keep the two tills' shared logic identical. Each set of files has ONE source; the other
// till's copy is generated, and --check fails when a copy has drifted.
//
//   web -> mobile   The order, menu, payment and API rules live in web/src/lib; the mobile
//                   till uses the same files, copied verbatim, and the web tests that cover
//                   them (vitest -> jest). Mobile-only modules (config, money, till, storage)
//                   are not touched.
//   mobile -> web   The offline engine lives in mobile/src/offline (events, projection,
//                   totals, the store interface, sync); the web till uses the same files in
//                   web/src/lib/offline, and the mobile tests that cover them (jest ->
//                   vitest). Only the path to the shared lib differs ("../lib/" there, "../"
//                   here). The device stores (sqliteStore.ts, the web's idbStore.ts) and
//                   everything else in web/src/lib/offline belong to their own till.
//
//   node scripts/sync-lib.mjs           copy both ways (each from its source)
//   node scripts/sync-lib.mjs --check   fail if any copy has drifted (CI runs this)

import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const WEB = join(here, "..", "..", "web", "src", "lib");
const MOBILE = join(here, "..", "src", "lib");
const ENGINE = join(here, "..", "src", "offline");
const WEB_ENGINE = join(WEB, "offline");

const SHARED = ["types", "ulid", "menu", "order", "placed", "payments", "commands", "api"];
// The web tests for the shared modules; api.test.ts also covers the web-only config.
const TESTED = ["ulid", "menu", "order", "placed", "payments", "commands"];

// The offline engine (source: mobile) and the fixtures its tests share.
const ENGINE_SHARED = ["events", "projection", "totals", "store", "sync", "testkit"];
// The mobile tests for the engine; sync.e2e runs only when pointed at a live API.
const ENGINE_TESTED = ["events", "projection", "totals", "sync", "nested", "sync.e2e"];

/** A vitest file as jest runs it: jest's globals instead of vitest's imports, and jest's
 *  names for the few matchers that differ. */
function toJest(source) {
  return source
    .replace(/^import \{[^}]*\} from "vitest";\r?\n/m, "")
    .replace(/\bvi\.(fn|spyOn|useFakeTimers|useRealTimers|advanceTimersByTime)\b/g, "jest.$1")
    .replace(/\.toHaveBeenCalledOnce\(\)/g, ".toHaveBeenCalledTimes(1)");
}

// The checkout's own line endings (CRLF on a Windows clone), so --check passes on any OS.
const eol = (source) => (source.includes("\r\n") ? "\r\n" : "\n");

const header = (from, source) =>
  `// Generated from web/src/lib/${from} by mobile/scripts/sync-lib.mjs — edit the web copy.` +
  eol(source);

const engineHeader = (from, source) =>
  `// Generated from mobile/src/offline/${from} by mobile/scripts/sync-lib.mjs — edit the mobile copy.` +
  eol(source);

/** An engine file as it sits in web/src/lib/offline: the shared lib is one folder up. */
function toWebPaths(source) {
  return source.replace(/(\bfrom\s+")\.\.\/lib\//g, "$1../");
}

/** A jest file as vitest runs it: vitest's imports instead of jest's globals. */
function toVitest(source) {
  const body = source
    .replace(/\bjest\.setTimeout\(([^)]*)\)/g, "vi.setConfig({ testTimeout: $1 })")
    .replace(/\bjest\.(fn|spyOn|useFakeTimers|useRealTimers|advanceTimersByTime)\b/g, "vi.$1");
  const used = [
    ["afterAll", /\bafterAll\(/],
    ["afterEach", /\bafterEach\(/],
    ["beforeAll", /\bbeforeAll\(/],
    ["beforeEach", /\bbeforeEach\(/],
    ["describe", /\bdescribe\b/],
    ["expect", /\bexpect\(/],
    ["it", /(?<![.\w])it(\.[a-z]+)?\(/],
    ["test", /(?<![.\w])test(\.[a-z]+)?\(/],
    ["vi", /\bvi\./],
  ]
    .filter(([, pattern]) => pattern.test(body))
    .map(([name]) => name);
  return `import { ${used.join(", ")} } from "vitest";${eol(source)}${body}`;
}

function planned() {
  const files = SHARED.map((name) => ({
    target: join(MOBILE, `${name}.ts`),
    content: readFileSync(join(WEB, `${name}.ts`), "utf8"),
  }));
  for (const name of TESTED) {
    const source = readFileSync(join(WEB, `${name}.test.ts`), "utf8");
    files.push({
      target: join(MOBILE, `${name}.test.ts`),
      content: header(`${name}.test.ts`, source) + toJest(source),
    });
  }
  for (const name of ENGINE_SHARED) {
    const source = readFileSync(join(ENGINE, `${name}.ts`), "utf8");
    files.push({
      target: join(WEB_ENGINE, `${name}.ts`),
      content: engineHeader(`${name}.ts`, source) + toWebPaths(source),
    });
  }
  for (const name of ENGINE_TESTED) {
    const source = readFileSync(join(ENGINE, `${name}.test.ts`), "utf8");
    files.push({
      target: join(WEB_ENGINE, `${name}.test.ts`),
      content: engineHeader(`${name}.test.ts`, source) + toVitest(toWebPaths(source)),
    });
  }
  return files;
}

const check = process.argv.includes("--check");
const drifted = [];
for (const { target, content } of planned()) {
  const current = existsSync(target) ? readFileSync(target, "utf8") : null;
  if (current === content) continue;
  if (check) drifted.push(target);
  else {
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, content);
  }
}
if (check && drifted.length) {
  console.error(
    "The tills' shared files have drifted from their source (web/src/lib for the shared lib, " +
      "mobile/src/offline for the offline engine); run `npm run sync-lib` in mobile/:",
  );
  for (const file of drifted) console.error(`  ${file}`);
  process.exit(1);
}
console.log(check ? "mobile/src/lib matches web/src/lib" : "mobile/src/lib synced from web/src/lib");
console.log(
  check
    ? "web/src/lib/offline matches mobile/src/offline"
    : "web/src/lib/offline synced from mobile/src/offline",
);
