// Talk to a fresh, user-controlled Chromium profile over an anonymous pipe.
// Authentication and any challenges are handled by the browser's normal UI.
import {spawn} from "node:child_process";
import {randomUUID} from "node:crypto";
import {createInterface} from "node:readline";
import {StringDecoder} from "node:string_decoder";

const ORIGIN = "https://www.monsieur-cuisine.com";
const API = "api/v3/auth/user/recipes";
const [binary, profile, locale, editPath] = process.argv.slice(2);
const args = [
  "--remote-debugging-pipe", `--user-data-dir=${profile}`, "--no-first-run",
  "--no-default-browser-check", "about:blank",
];
const chrome = spawn(binary, args, {stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"]});
const pending = new Map();
const decoder = new StringDecoder();
let sequence = 0;
let buffer = "";
let closed = false;

function browserClosed() {
  closed = true;
  for (const {reject, timer} of pending.values()) {
    clearTimeout(timer);
    reject(new Error("browser_closed"));
  }
  pending.clear();
}

chrome.on("error", browserClosed);
chrome.on("exit", browserClosed);
chrome.stdio[3].on("error", browserClosed);
chrome.stdio[4].on("error", browserClosed);
chrome.stdio[4].on("data", chunk => {
  buffer += decoder.write(chunk);
  const frames = buffer.split("\0");
  buffer = frames.pop();
  if (buffer.length > 12_000_000) {
    browserClosed();
    chrome.kill();
    return;
  }
  for (const frame of frames) {
    const message = JSON.parse(frame);
    const handler = pending.get(message.id);
    if (!handler) continue;
    pending.delete(message.id);
    clearTimeout(handler.timer);
    if (message.error) handler.reject(new Error("browser_protocol_error"));
    else handler.resolve(message.result);
  }
});

function call(method, params = {}, sessionId) {
  if (closed) return Promise.reject(new Error("browser_closed"));
  const id = ++sequence;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error("browser_timeout"));
    }, 55_000);
    pending.set(id, {resolve, reject, timer});
    chrome.stdio[3].write(JSON.stringify({id, method, params, sessionId}) + "\0");
  });
}

function send(value) {
  process.stdout.write(JSON.stringify(value) + "\n");
}

function allowed({endpoint, method, payload}) {
  if (typeof endpoint !== "string") return false;
  const detail = /^api\/v3\/auth\/user\/recipes\/[1-9][0-9]{0,15}$/.test(endpoint);
  if (method === "GET") {
    return payload === null && (endpoint === "api/v1/users" || detail || endpoint.startsWith(API + "?"));
  }
  if (method === "PATCH") {
    return detail && payload?.status === "private-publish" && Object.keys(payload).length === 1;
  }
  if (payload?.status !== "draft" || payload.allowSocialSharing !== false || payload.source !== "member"
      || JSON.stringify(payload.deviceTypeIds) !== "[13]" || payload.languageLocale !== locale) return false;
  return (method === "PUT" && detail) || (method === "POST" && endpoint === API + "/");
}

async function browserFetch(message) {
  const {endpoint, method, payload, locale, editPath} = message;
  const body = {endpoint, method, lang: locale};
  if (payload !== null) body.payload = payload;
  const pathname = `/${locale.slice(0, 2)}/${editPath}`;
  if (location.origin !== message.origin || location.pathname.replace(/\/$/, "") !== pathname) {
    return {error: "login_required"};
  }
  try {
    const response = await fetch("/proxy-api", {
      method: "POST",
      credentials: "same-origin",
      redirect: "error",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "device-type": "web",
        "x-request-id": message.requestId,
      },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(method === "GET" ? 20_000 : 45_000),
    });
    if (!response.ok) {
      let code;
      if (response.headers.get("content-type")?.includes("json")) {
        const detail = await response.json().catch(() => null);
        if (Number.isSafeInteger(detail?.code)) code = detail.code;
      }
      return {error: "vendor_http_error", status: response.status, code};
    }
    if (!response.headers.get("content-type")?.includes("json")) return {error: "login_or_challenge"};
    const content = await response.json();
    if (!content || Array.isArray(content) || typeof content !== "object") return {error: "vendor_format"};
    if (content.code !== undefined && content.code !== 0) {
      return {error: "vendor_business_error", code: Number.isSafeInteger(content.code) ? content.code : null};
    }
    const data = content.data;
    if (method === "PUT" || method === "PATCH") return {data: {}};
    if (!data || Array.isArray(data) || typeof data !== "object") return {error: "vendor_format"};
    if (endpoint === "api/v1/users") return {data: {id: (data.user ?? data).id}};
    if (endpoint.startsWith("api/v3/auth/user/recipes?")) {
      return {data: {
        totalPage: data.totalPage,
        total: data.total,
        currentPage: data.currentPage,
        recipes: data.recipes?.map(({id, title}) => ({id, title})),
      }};
    }
    if (method === "POST") return {data: {recipe: {id: (data.recipe ?? data).id}}};
    return {data: {recipe: data.recipe}};
  } catch {
    return {error: "browser_request_failed"};
  }
}

// Only evaluate this self-contained, same-origin request in the official page.
const action = browserFetch.toString();

async function main() {
  const {targetInfos} = await call("Target.getTargets");
  const tab = targetInfos.find(({type, url}) => type === "page" && url === "about:blank");
  const {targetId} = tab ?? await call("Target.createTarget", {url: "about:blank"});
  const {sessionId} = await call("Target.attachToTarget", {targetId, flatten: true});
  await call("Page.navigate", {url: `${ORIGIN}/${locale.slice(0, 2)}/${editPath}?devices=mc-smart`}, sessionId);
  send({ready: true});
  const input = createInterface({input: process.stdin, crlfDelay: Infinity});
  for await (const line of input) {
    try {
      const message = JSON.parse(line);
      if (!allowed(message)) {
        send({error: "unsupported_operation"});
        continue;
      }
      const request = {...message, locale, editPath, origin: ORIGIN, requestId: randomUUID()};
      const reply = await call("Runtime.evaluate", {
        expression: `(${action})(${JSON.stringify(request)})`,
        awaitPromise: true, returnByValue: true,
      }, sessionId);
      send(reply.result?.value ?? {error: "browser_protocol_error"});
    } catch (error) {
      send({error: error.message === "browser_closed" ? "browser_closed" : "browser_protocol_error"});
    }
  }
}

try {
  await main();
} catch (error) {
  send({error: error.message === "browser_closed" ? "browser_closed" : "browser_start_failed"});
  process.exitCode = 1;
} finally {
  chrome.kill();
}
