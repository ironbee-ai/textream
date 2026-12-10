// The sprint 0 probe app: a page with a counter on :3000, a small API on :4100.
import http from 'node:http';

const startedAt = Date.now();
let count = 0;
let ticks = 0;

const page = `<!doctype html><html><head><title>Probe counter</title></head><body>
<h1>Probe counter</h1>
<p>Count: <span id="count">0</span></p>
<button id="inc" onclick="fetch('/inc',{method:'POST'}).then(r=>r.json()).then(j=>{document.getElementById('count').textContent=j.count})">Increment</button>
<p>Uptime seconds: <span id="uptime">0</span></p>
<script>
fetch('/count').then(r=>r.json()).then(j=>{document.getElementById('count').textContent=j.count});
setInterval(()=>fetch('/uptime').then(r=>r.json()).then(j=>{document.getElementById('uptime').textContent=j.seconds}),1000);
</script></body></html>`;

function json(res, body) {
  res.writeHead(200, { 'content-type': 'application/json' });
  res.end(JSON.stringify(body));
}

http.createServer((req, res) => {
  if (req.url === '/inc' && req.method === 'POST') { count += 1; json(res, { count }); return; }
  if (req.url === '/count') { json(res, { count }); return; }
  if (req.url === '/uptime') { json(res, { seconds: Math.floor((Date.now() - startedAt) / 1000) }); return; }
  res.writeHead(200, { 'content-type': 'text/html' });
  res.end(page);
}).listen(3000, '127.0.0.1');

http.createServer((req, res) => {
  if (req.url === '/health') { json(res, { ok: true }); return; }
  if (req.url === '/tick') { ticks += 1; json(res, { ticks, seconds: Math.floor((Date.now() - startedAt) / 1000) }); return; }
  res.writeHead(404, { 'content-type': 'application/json' });
  res.end('{"error":"not found"}');
}).listen(4100, '127.0.0.1');
