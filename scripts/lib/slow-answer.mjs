// The app's own answer, sent in two parts: its first bytes at once, the rest when the test says so, as on a slow line. Or a
// server that takes a request whole and never answers it (silent).
import http from "node:http";

export class SlowAnswer {
  constructor(baseUrl, { silent = false } = {}) {
    this.silent = silent;
    const rest = new Promise((resolve) => { this.sendRest = resolve; });
    this.server = http.createServer(async (request, response) => {
      const sent = [];
      for await (const part of request) sent.push(part);
      if (silent) return;
      const { host: _host, connection: _connection, "content-length": _length, "transfer-encoding": _encoding, ...headers } = request.headers;
      const answer = await fetch(baseUrl + request.url, { method: request.method, headers, ...(sent.length ? { body: Buffer.concat(sent) } : {}) });
      const body = Buffer.from(await answer.arrayBuffer());
      response.writeHead(answer.status, { "Content-Type": "application/json", "Content-Length": body.length });
      response.write(body.subarray(0, 200));
      await rest;
      response.end(body.subarray(200));
    });
  }

  async start() {
    await new Promise((resolve) => { this.server.listen(0, "127.0.0.1", resolve); });
    return this;
  }

  // For page.route: the request goes to this server instead.
  route = (route) => route.continue({ url: `http://127.0.0.1:${this.server.address().port}${new URL(route.request().url()).pathname}` });

  close() {
    this.sendRest();
    this.server.close();
    // Answers on their way are finished first; only what is silent is cut off.
    if (this.silent) this.server.closeAllConnections();
  }
}
