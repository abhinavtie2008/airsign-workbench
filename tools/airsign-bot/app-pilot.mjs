// Standalone Node 22+ entry point. No packages, checkout imports or stored tokens.
import {createPrivateKey, sign} from "node:crypto";
import {readFileSync, realpathSync, statSync} from "node:fs";
import {isAbsolute, relative, sep} from "node:path";
import {fileURLToPath, pathToFileURL} from "node:url";

const app = 6506863;
const installation = 200502001;
const owner = 245568536;
const repo = 1518064886;
const name = "abhinavtie2008/airsign-workbench";
const slug = "airsign-bot";
const grants = {metadata: "read", issues: "read"};
const inventory = {metadata: "read"};

function requireMatch(ok) {
  if (!ok) throw new Error("Evidence unavailable or outside scope");
}

function permissions(actual, expected) {
  requireMatch(actual && Object.keys(actual).length === Object.keys(expected).length &&
    Object.entries(expected).every(([key, value]) => actual[key] === value));
}

function account(value) {
  requireMatch(value.id === owner && value.login === "abhinavtie2008" && value.type === "User");
}

function repository(value) {
  requireMatch(value.id === repo && value.full_name === name &&
    value.private === false && value.fork === false);
}

function noEvents(value) {
  requireMatch(Array.isArray(value.events) && value.events.length === 0);
  permissions(value.permissions, grants);
}

function jwt(pem) {
  const key = createPrivateKey({key: pem, format: "pem"});
  requireMatch(key.asymmetricKeyType === "rsa");
  const now = Math.floor(Date.now() / 1000);
  const encode = obj => Buffer.from(JSON.stringify(obj)).toString("base64url");
  const header = encode({alg: "RS256", typ: "JWT"});
  const body = encode({iss: String(app), iat: now - 60, exp: now + 300});
  const payload = header + "." + body;
  return payload + "." + sign("RSA-SHA256", Buffer.from(payload), key).toString("base64url");
}

async function request(method, path, credential, data) {
  const response = await fetch("https://api.github.com" + path, {
    method, redirect: "error", signal: AbortSignal.timeout(12000),
    headers: {
      "User-Agent": "AirSign-Workbench-read-pilot",
      "X-GitHub-Api-Version": "2026-03-10",
      "Accept": "application/vnd.github+json",
      "Content-Type": "application/json",
      "Authorization": "Bearer " + credential,
    },
    body: data && JSON.stringify(data),
  });
  requireMatch(response.status === {GET: 200, POST: 201, DELETE: 204}[method]);
  if (method === "DELETE") return;
  const chunks = [];
  let length = 0;
  for await (const chunk of response.body) {
    length += chunk.byteLength;
    requireMatch(length <= 4194304);
    chunks.push(chunk);
  }
  const more = response.headers.get("link")?.includes('rel="next"') ?? false;
  return {value: JSON.parse(Buffer.concat(chunks).toString("utf8")), more};
}

async function single(api, path, key) {
  const {value, more} = await api("GET", path, key);
  requireMatch(!more);
  return value;
}

async function withToken(api, auth, scope, work) {
  const result = await api("POST", `/app/installations/${installation}/access_tokens`, auth, scope);
  const issued = result.value;
  requireMatch(typeof issued.token === "string" && issued.token.length > 0);
  try {
    permissions(issued.permissions, scope.permissions);
    requireMatch(typeof issued.expires_at === "string" && Date.parse(issued.expires_at) > Date.now());
    return await work(issued.token);
  } finally {
    try {
      await api("DELETE", "/installation/token", issued.token);
    } catch {
      throw new Error("cleanup");
    }
  }
}

async function verifyInventory(api, key) {
  const list = await single(api, "/installation/repositories?per_page=2", key);
  requireMatch(list.total_count === 1 && Array.isArray(list.repositories) && list.repositories.length === 1);
  repository(list.repositories[0]);
}

async function counts(api, key) {
  const seen = new Map();
  let open = 0, unassigned = 0, blocked = 0;
  for (let page = 1; page <= 5; page++) {
    const {value, more} = await api("GET",
      `/repos/${name}/issues?state=open&sort=created&direction=asc&per_page=100&page=${page}`, key);
    requireMatch(Array.isArray(value) && value.length <= 100);
    for (const row of value) {
      requireMatch(row.repository_url === "https://api.github.com/repos/" + name &&
        Number.isSafeInteger(row.number) && row.number > 0 && row.state === "open");
      const pull = Object.hasOwn(row, "pull_request");
      if (pull) {
        requireMatch(row.pull_request && typeof row.pull_request === "object" &&
          !Array.isArray(row.pull_request));
      } else {
        requireMatch(Array.isArray(row.labels) && row.labels.every(label =>
          typeof label?.name === "string" && label.name.length > 0));
        requireMatch(Array.isArray(row.assignees) && row.assignees.every(user =>
          Number.isSafeInteger(user?.id) && user.id > 0));
      }
      const free = !pull && row.assignees.length === 0;
      const held = !pull && row.labels.some(label => label.name === "status:blocked");
      const flags = [pull, free, held].join(",");
      if (seen.has(row.number)) {
        // A changed assignment or blocker across pages makes this count unreliable.
        requireMatch(seen.get(row.number) === flags);
        continue;
      }
      seen.set(row.number, flags);
      if (pull) continue;
      open++;
      if (free) unassigned++;
      if (held) blocked++;
    }
    if (!more) return {open_issues: open, unassigned, blocked};
  }
  throw new Error("partial");
}

export async function pilot(pem, api = request) {
  let stage = "signing";
  try {
    const auth = jwt(pem);
    stage = "app";
    const identity = await single(api, "/app", auth);
    requireMatch(identity.id === app && identity.slug === slug);
    account(identity.owner);
    noEvents(identity);
    stage = "installation";
    const all = await single(api, "/app/installations?per_page=2", auth);
    requireMatch(Array.isArray(all) && all.length === 1);
    const item = all[0];
    requireMatch(item.id === installation && item.app_id === app && item.app_slug === slug &&
      item.repository_selection === "selected" && item.suspended_at === null &&
      item.target_type === "User" && item.target_id === owner);
    account(item.account);
    noEvents(item);
    stage = "inventory";
    // Request no issue access until we have checked the entire installation.
    await withToken(api, auth, {permissions: inventory}, key => verifyInventory(api, key));
    stage = "issue_token";
    const report = await withToken(api, auth, {repository_ids: [repo], permissions: grants}, async key => {
      stage = "repository";
      await verifyInventory(api, key);
      repository(await single(api, "/repos/" + name, key));
      stage = "issues";
      return counts(api, key);
    });
    return {status: "ok", writes_enabled: false, ...report};
  } catch (error) {
    return {status: "refused", stage: error?.message === "cleanup" ? "cleanup" : stage};
  }
}

function readKey() {
  if (process.env.GITHUB_ACTIONS) {
    requireMatch(process.argv.length === 2 && process.env.GITHUB_REPOSITORY === name &&
      process.env.GITHUB_REPOSITORY_ID === String(repo) && process.env.GITHUB_REF_PROTECTED === "true" &&
      process.env.GITHUB_REF === "refs/heads/main" && process.env.GITHUB_EVENT_NAME === "workflow_dispatch" &&
      process.env.GITHUB_ACTOR_ID === String(owner) && process.env.GITHUB_RUN_ATTEMPT === "1");
    const pem = process.env.AIRSIGN_APP_PRIVATE_KEY;
    delete process.env.AIRSIGN_APP_PRIVATE_KEY;
    requireMatch(pem && pem.length <= 16384);
    return Buffer.from(pem);
  }
  const path = process.argv[3];
  requireMatch(!process.env.CI && process.argv.length === 4 && process.argv[2] === "--key-file" && isAbsolute(path));
  const file = realpathSync(path);
  const root = realpathSync(fileURLToPath(new URL("../../", import.meta.url)));
  const rel = relative(root, file);
  requireMatch(isAbsolute(rel) || rel.startsWith(".." + sep));
  const info = statSync(file);
  requireMatch(info.isFile() && info.size <= 16384 && info.nlink === 1);
  if (process.platform !== "win32") requireMatch(info.uid === process.getuid() && !(info.mode & 0o077));
  return readFileSync(file);
}

if (process.argv[1] && pathToFileURL(realpathSync(process.argv[1])).href === import.meta.url) {
  let key;
  let report = {status: "refused", stage: "configuration"};
  try {
    key = readKey();
    report = await pilot(key);
  } catch {
    // Never print file paths, HTTP response bodies or crypto exceptions.
  } finally {
    key?.fill(0);
  }
  console.log(JSON.stringify(report));
  process.exitCode = report.status === "ok" ? 0 : 1;
}
