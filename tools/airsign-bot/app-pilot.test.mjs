import test from "node:test";
import assert from "node:assert/strict";
import {generateKeyPairSync, verify} from "node:crypto";
import {spawnSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {pilot} from "./app-pilot.mjs";

const {privateKey, publicKey} = generateKeyPairSync("rsa", {modulusLength: 2048});
const pem = privateKey.export({type: "pkcs1", format: "pem"});
const account = {id: 245568536, login: "abhinavtie2008", type: "User"};
const repo = {id: 1518064886, full_name: "abhinavtie2008/airsign-workbench", private: false, fork: false};
const grants = {metadata: "read", issues: "read"};
const issue = {number: 8, state: "open", labels: [{name: "status:blocked"}], assignees: [],
  repository_url: "https://api.github.com/repos/" + repo.full_name, body: "do not print"};
const mint = "/app/installations/200502001/access_tokens";

function fixture(t, change = () => {}) {
  const calls = [];
  let sequence = 0;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    const path = new URL(url).pathname;
    const {method, headers, body, redirect} = options;
    const key = headers.Authorization.slice(7);
    calls.push({method, path, key, url, redirect, scope: body && JSON.parse(body)});
    const result = {status: 200, headers: {}};
    if (path === "/app") result.value = {id: 6506863, slug: "airsign-bot", owner: account,
      permissions: grants, events: []};
    else if (path === "/app/installations") result.value = [{
      id: 200502001, app_id: 6506863, app_slug: "airsign-bot", account, target_type: "User",
      target_id: account.id, repository_selection: "selected", suspended_at: null, permissions: grants, events: [],
    }];
    else if (path === mint) {
      result.status = 201;
      result.value = {token: "fixture" + ++sequence, permissions: JSON.parse(body).permissions,
        expires_at: new Date(Date.now() + 3600000).toISOString()};
    } else if (path === "/installation/token") result.status = 204;
    else if (path === "/installation/repositories") result.value = {total_count: 1, repositories: [repo]};
    else if (path === "/repos/" + repo.full_name) result.value = repo;
    else if (path.endsWith("/issues")) result.value = [
      issue, {...issue, number: 9, pull_request: {}}, {...issue, number: 10, labels: [], assignees: [{id: 12}]},
    ];
    else throw new Error("unexpected route");
    change(path, result, sequence, url);
    return new Response(JSON.stringify(result.value), result);
  });
  return calls;
}

test("only metadata before inventory, exact issue scope, duplicate pages and repeat reads", async t => {
  const calls = fixture(t, (path, result, _, url) => {
    if (path.endsWith("/issues") && url.endsWith("&page=1")) result.headers.link = '<https://invalid.example>; rel="next"';
  });
  for (let i = 0; i < 2; i++) {
    assert.deepEqual(await pilot(pem), {status: "ok", writes_enabled: false, open_issues: 2, unassigned: 1, blocked: 1});
  }
  const [header, claims, signature] = calls[0].key.split(".");
  assert.ok(verify("RSA-SHA256", Buffer.from(header + "." + claims), publicKey, Buffer.from(signature, "base64url")));
  assert.equal(JSON.parse(Buffer.from(claims, "base64url")).iss, "6506863");
  assert.ok(calls.every(c => c.redirect === "error" && new URL(c.url).origin === "https://api.github.com"));
  assert.deepEqual(calls.filter(c => c.method !== "GET").map(c => [c.method, c.path, c.scope]),
    [1, 2].flatMap(() => [
      ["POST", mint, {permissions: {metadata: "read"}}], ["DELETE", "/installation/token", undefined],
      ["POST", mint, {permissions: grants, repository_ids: [repo.id]}], ["DELETE", "/installation/token", undefined],
    ]));
  assert.deepEqual(calls.filter(c => c.method === "DELETE").map(c => c.key), [1,2,3,4].map(i => "fixture" + i));
});

for (const [stage, reason, mutate] of [
  ["app", "incorrect app", r => r.value.id++],
  ["app", "unexpected permission", r => r.value.permissions = {...grants, contents: "read"}],
  ["app", "subscription", r => r.value.events = ["issues"]],
  ["installation", "wrong ID", r => r.value[0].id++],
  ["installation", "wrong owner", r => r.value[0].account = {...account, id: 1}],
  ["installation", "all repositories", r => r.value[0].repository_selection = "all"],
  ["installation", "suspended", r => r.value[0].suspended_at = "today"],
  ["installation", "missing evidence", r => delete r.value[0].target_id],
  ["installation", "more installations", r => r.headers.link = '<x>; rel="next"'],
]) {
  test("reject " + reason + " before issuing tokens", async t => {
    const calls = fixture(t, (path, r) => {
      if (path === (stage === "app" ? "/app" : "/app/installations")) mutate(r);
    });
    assert.deepEqual(await pilot(pem), {status: "refused", stage});
    assert.ok(calls.every(c => c.method === "GET"));
  });
}

for (const [stage, route, mutate, tokens] of [
  ["inventory", "/installation/repositories", r => r.value.total_count++, 1],
  ["inventory", "/installation/repositories", r => r.value.repositories = [{...repo, fork: true}], 1],
  ["cleanup", "/installation/token", r => r.status = 500, 1],
  ["issue_token", mint, r => r.value.permissions.issues = "write", 2],
  ["issue_token", mint, r => r.value.expires_at = "invalid", 2],
  ["repository", "/repos/" + repo.full_name, r => r.value = {...repo, private: true}, 2],
  ["issues", "/issues", r => r.value = [{}], 2],
  ["issues", "/issues", r => r.value = [{...issue, labels: [{}]}], 2],
  ["issues", "/issues", r => r.value = [{...issue, assignees: [null]}], 2],
  ["issues", "/issues", r => r.value = [{...issue, pull_request: false}], 2],
  ["issues", "/issues", r => r.value.push({...issue, labels: []}), 2],
  ["issues", "/issues", r => r.headers.link = '<x>; rel="next"', 2],
  ["issues", "/issues", r => r.status = 403, 2],
  ["issues", "/issues", () => {throw new Error("do not print")}, 2],
  ["cleanup", "/installation/token", r => r.status = 403, 2],
]) {
  test("refuse and attempt cleanup at " + stage + " for " + mutate, async t => {
    const calls = fixture(t, (path, r, n) => {
      if (path.endsWith(route) && n === tokens) mutate(r);
    });
    assert.deepEqual(await pilot(pem), {status: "refused", stage});
    assert.equal(calls.filter(c => c.method === "DELETE").length, tokens);
    assert.equal(calls.at(-1).method, "DELETE");
  });
}

test("missing key, PR, rerun, wrong actor and unprotected ref fail before signing", () => {
  const env = {GITHUB_ACTIONS: "true", GITHUB_REPOSITORY: repo.full_name, GITHUB_REPOSITORY_ID: String(repo.id),
    GITHUB_REF: "refs/heads/main", GITHUB_REF_PROTECTED: "true", GITHUB_EVENT_NAME: "workflow_dispatch",
    GITHUB_ACTOR_ID: String(account.id), GITHUB_RUN_ATTEMPT: "1", AIRSIGN_APP_PRIVATE_KEY: "invalid"};
  for (const override of [{AIRSIGN_APP_PRIVATE_KEY: ""}, {GITHUB_EVENT_NAME: "pull_request"},
    {GITHUB_RUN_ATTEMPT: "2"}, {GITHUB_ACTOR_ID: "1"}, {GITHUB_REF_PROTECTED: "false"}, {GITHUB_REF: "refs/heads/dev"}]) {
    const result = spawnSync(process.execPath, [fileURLToPath(new URL("./app-pilot.mjs", import.meta.url))],
      {env: {...env, ...override}, encoding: "utf8"});
    assert.equal(result.status, 1);
    assert.equal(result.stderr, "");
    assert.deepEqual(JSON.parse(result.stdout), {status: "refused", stage: "configuration"});
  }
});

test("disagreeing assignment evidence on a later page suppresses all counts", async t => {
  const calls = fixture(t, (path, result, _, url) => {
    if (!path.endsWith("/issues")) return;
    if (url.endsWith("&page=1")) result.headers.link = '<x>; rel="next"';
    else result.value = [{...issue, assignees: [{id: 55}]}];
  });
  assert.deepEqual(await pilot(pem), {status: "refused", stage: "issues"});
  assert.equal(calls.at(-1).method, "DELETE");
  assert.equal(calls.filter(c => c.method === "DELETE").length, 2);
});
