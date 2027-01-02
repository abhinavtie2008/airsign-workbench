// Run locally from a trusted checkout with node --test scripts/test-maintainer-workflows.mjs.
// Evaluate the actual fixed workflow bodies with fixture services and no GitHub client.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { test } from "node:test";
import vm from "node:vm";

const source = name => readFileSync(new URL(`../.github/workflows/${name}.yml`, import.meta.url), "utf8");
const watcher = source("failure-watcher").split("          script: |\n")[1];
const bot = { login: "github-actions[bot]", type: "Bot" };
const red = {
  head_branch: "main", head_repository: { id: 1518064886 }, workflow_id: 7,
  html_url: "https://github.com/abhinavtie2008/airsign-workbench/actions/runs/10", event: "push", name: "CI", id: 10, run_number: 3, run_attempt: 1,
  status: "completed", conclusion: "failure", head_sha: "a".repeat(40)
};

function fixture() {
  const open = [], comments = [], errors = [], notes = [];
  const issues = {
    listForRepo: () => open,
    listComments: () => comments,
    getLabel: () => ({}),
    create: item => open.push({ ...item, state: "open", user: bot, number: 1 }),
    createComment: item => comments.push({ ...item, user: bot }),
    update: () => open.pop(),
  };
  async function send(run, latest = run) {
    const actions = {
      listWorkflowRuns: () => ({ data: { workflow_runs: [latest].flat() } }),
      listJobsForWorkflowRun: () => [],
    };
    const context = { repo: { owner: "owner", repo: "repo" }, payload: { workflow_run: run } };
    const github = { rest: { actions, issues }, paginate: (fn, args) => fn(args) };
    await vm.runInNewContext(`(async () => {\n${watcher}\n})()`, {
      context, github, core: { info: m => notes.push(m), setFailed: message => errors.push(message) },
    });
  }
  return { open, comments, errors, send, notes };
}

test("deliveries deduplicate by attempt and stale success cannot close a newer failure", async () => {
  const {open, comments, send} = fixture();
  await send(red);
  await send(red);
  assert.equal(open.length, 1);
  assert.equal(comments.length, 0);
  const retry = {...red, run_attempt: 2};
  await send(retry);
  await send(retry);
  assert.equal(comments.length, 1);
  const green = {...red, id: 11, run_number: 4, conclusion: "success"};
  await send(green, {...red, id: 12, run_number: 5});
  assert.equal(open.length, 1);
  await send(green);
  await send(green);
  assert.equal(open.length, 0);
  assert.equal(comments.length, 2);
});

test("ignore foreign runs and refuse a same-title human issue", async () => {
  const {open, comments, errors, send} = fixture();
  await send({...red, head_repository: { id: 2 }});
  await send({...red, event: "pull_request"});
  await send({...red, conclusion: "cancelled"});
  assert.equal(open.length, 0);
  open.push({state: "open", title: "CI failed on main", user: {login: "alice", type: "User"}});
  await send(red);
  assert.equal(errors.length, 1);
  assert.equal(comments.length, 0);
});

test("OSV summaries preserve the lock path, deduplicate and omit raw descriptions", () => {
  const filter = source("osv").split('--arg path "$path" \'')[1].split("' report.json")[0];
  const entry = {package:{name:"example", version:"1.0"}, vulnerabilities:[
    { id:"TEST-1", details:"fixture marker" }, { id:"TEST-1" },
  ]};
  for (const path of ["uv.lock", "tools/airsign-bot/uv.lock"]) {
    const scan = input => spawnSync("jq", ["-ce", "--arg", "path", path, filter],
      {input: JSON.stringify(input), encoding:"utf8"});
    const result = scan({results:[{packages:[entry]}]});
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(JSON.parse(result.stdout), {path,count:1,findings:[
      {provider:"OSV",path,advisory:"TEST-1",package:"example",version:"1.0"},
    ]});
    assert.equal(JSON.parse(scan({results:[]}).stdout).count, 0);
    assert.notEqual(scan({}).status, 0);
    assert.notEqual(scan({results: [{}]}).status, 0);
    assert.notEqual(scan({results: [{packages: [{vulnerabilities: {}}]}]}).status, 0);
  }
});

test("ignore malformed attempt and never close another automation's thread", async () => {
  const {open, comments, errors, send} = fixture();
  await send({...red, run_attempt: 0});
  assert.equal(open.length, 0);
  open.push({state: "open", user: bot, title: "CI failed on main", body: "unrelated"});
  await send({...red, id: 11, conclusion: "success"});
  assert.equal(errors.length, 1);
  assert.equal(comments.length, 0);
  assert.equal(open.length, 1);
});

test("a replay cannot recreate a manually closed opening incident", async () => {
  const {open, send} = fixture();
  await send(red);
  open[0].state = "closed";
  await send(red);
  assert.equal(open.length, 1);
  await send({...red, run_attempt: 2});
  assert.equal(open.length, 2);
});

test("recover original and marked CRLF watcher incidents", async () => {
  for (const legacy of [true, false]) {
    const {open, errors, send} = fixture();
    await send(red);
    if (legacy) open[0].body = open[0].body.split("\n").slice(1).join("\n");
    open[0].body = open[0].body.replaceAll("\n", "\r\n");
    await send({...red, id:11, conclusion:"success"});
    assert.equal(open.length, 0);
    assert.deepEqual(errors, []);
  }
});

test("respect closed follow-up comments and allow a genuinely new failure", async () => {
  const {open, comments, notes, send} = fixture();
  await send(red);
  const retry = {...red, run_attempt: 2};
  await send(retry);
  comments[0].body = comments[0].body.replaceAll("\n","\r\n");
  open[0].state = "closed";
  await send(retry);
  assert.equal(open.length, 1);
  assert.match(notes.at(-1), /closed incident/);
  await send({...retry, run_attempt: 3});
  assert.equal(open.length, 2);
});

test("select the latest trusted result from an unordered mix", async () => {
  const {open, notes, send} = fixture();
  const newer = {...red, id: 20, run_number: 8};
  await send(red, [red, newer]);
  assert.equal(open.length, 0);
  assert.match(notes.at(-1), /superseded/);
  await send(red, [{...newer, event:"pull_request"}, {...newer, workflow_id:9},
    {...newer, head_branch:"dev"}, {...newer, conclusion:"cancelled"}, red]);
  assert.equal(open.length, 1);
});

test("scanner stderr is bounded and surrounded by a per-run stop token", () => {
  const script = source("osv").split("          diagnostics() {")[1].split("          result=0")[0];
  const check = () => spawnSync("bash", ["-e", "-c",
    "diagnostics() {" + script.replace("8192 scanner.log", "8192") +
    "\nstatus=42; path=uv.lock; diagnostics"], {
      input: "::warning::untrusted\n" + "x".repeat(9000) + "TRUNCATED",
      encoding: "utf8",
    });
  const result = check();
  assert.equal(result.status, 0, result.stderr);
  const [heading, stop, warning, data, resume] = result.stdout.split("\n");
  assert.match(heading, /exit 42 for uv.lock/);
  assert.match(stop, /^::stop-commands::[a-f0-9-]{36}$/);
  assert.equal(warning, "::warning::untrusted");
  assert.equal(resume, "::" + stop.split("::")[2] + "::");
  assert.ok(data.length < 8192 && !result.stdout.includes("TRUNCATED"));
  assert.notEqual(stop, check().stdout.split("\n")[1]);
});
