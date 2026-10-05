import fs from "node:fs";
import http from "node:http";
import https from "node:https";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { apiGatewayPrefix, rewriteApiGatewayPath } from "./gateway-rules.mjs";

const listenHost = "0.0.0.0";
const listenPort = 5173;
const staticRoot = path.join(path.dirname(fileURLToPath(import.meta.url)), "dist");
const apiOrigin = new URL(process.env.NODETRUST_API_ORIGIN ?? "http://api:8000");
const hopByHopHeaders = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

const contentTypes = new Map([
  [".css", "text/css; charset=utf-8"],
  [".html", "text/html; charset=utf-8"],
  [".ico", "image/x-icon"],
  [".js", "text/javascript; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".map", "application/json; charset=utf-8"],
  [".svg", "image/svg+xml"],
  [".txt", "text/plain; charset=utf-8"],
  [".woff", "font/woff"],
  [".woff2", "font/woff2"],
]);

function filteredHeaders(headers) {
  return Object.fromEntries(
    Object.entries(headers).filter(
      ([name, value]) => value !== undefined && !hopByHopHeaders.has(name),
    ),
  );
}

function proxyApi(request, response, requestUrl) {
  const upstreamPath = rewriteApiGatewayPath(requestUrl);
  const transport = apiOrigin.protocol === "https:" ? https : http;
  const headers = filteredHeaders(request.headers);
  headers.host = apiOrigin.host;

  const upstream = transport.request(
    apiOrigin,
    {
      method: request.method,
      path: upstreamPath,
      headers,
    },
    (upstreamResponse) => {
      response.writeHead(
        upstreamResponse.statusCode ?? 502,
        filteredHeaders(upstreamResponse.headers),
      );
      upstreamResponse.pipe(response);
    },
  );

  upstream.on("error", () => {
    if (!response.headersSent) {
      response.writeHead(502, { "content-type": "application/json; charset=utf-8" });
    }
    response.end('{"detail":{"code":"API_GATEWAY_UNAVAILABLE"}}\n');
  });
  request.on("aborted", () => upstream.destroy());
  request.pipe(upstream);
}

function staticPath(pathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    return undefined;
  }
  const relative = decoded.replace(/^\/+/, "");
  const candidate = path.resolve(staticRoot, relative);
  if (candidate !== staticRoot && !candidate.startsWith(`${staticRoot}${path.sep}`)) {
    return undefined;
  }
  return candidate;
}

function serveFile(request, response, filename) {
  let stats;
  try {
    stats = fs.statSync(filename);
  } catch {
    return false;
  }
  if (!stats.isFile()) {
    return false;
  }

  response.writeHead(200, {
    "cache-control": filename.endsWith("index.html")
      ? "no-cache"
      : "public, max-age=31536000, immutable",
    "content-length": stats.size,
    "content-type": contentTypes.get(path.extname(filename)) ?? "application/octet-stream",
  });
  if (request.method === "HEAD") {
    response.end();
  } else {
    fs.createReadStream(filename).pipe(response);
  }
  return true;
}

const server = http.createServer((request, response) => {
  const requestUrl = new URL(
    request.url ?? "/",
    `http://${request.headers.host ?? "localhost"}`,
  );

  if (requestUrl.pathname === "/health") {
    const body = '{"status":"ready"}\n';
    response.writeHead(200, {
      "content-length": Buffer.byteLength(body),
      "content-type": "application/json; charset=utf-8",
    });
    response.end(body);
    return;
  }

  if (requestUrl.pathname === apiGatewayPrefix || requestUrl.pathname.startsWith(`${apiGatewayPrefix}/`)) {
    proxyApi(request, response, requestUrl);
    return;
  }

  if (request.method !== "GET" && request.method !== "HEAD") {
    response.writeHead(405, { allow: "GET, HEAD" }).end();
    return;
  }

  const requested = staticPath(requestUrl.pathname);
  if (requested !== undefined && serveFile(request, response, requested)) {
    return;
  }
  if (serveFile(request, response, path.join(staticRoot, "index.html"))) {
    return;
  }
  response.writeHead(404).end();
});

server.listen(listenPort, listenHost);

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
