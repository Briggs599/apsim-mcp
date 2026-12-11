// Render docs/demo/index.html frame by frame with Playwright.
//
//   node record.js <out_dir> [fps]          all frames, as out_dir/f00000.png ...
//   node record.js <out_dir> --at 9.5 14    single frames at the given times (for checking)
//
// The page draws each frame with window.render(t), so the output is the same on every run.
const http = require("http");
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const ROOT = __dirname;
const TYPES = { ".html": "text/html", ".csv": "text/csv", ".js": "text/javascript" };

function serve() {
  const server = http.createServer((req, res) => {
    const file = path.join(ROOT, decodeURIComponent(req.url.split("?")[0]).replace(/^\/+/, "") || "index.html");
    if (!file.startsWith(ROOT) || !fs.existsSync(file)) { res.writeHead(404); return res.end(); }
    res.writeHead(200, { "Content-Type": TYPES[path.extname(file)] || "application/octet-stream" });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

(async () => {
  const [outDir, ...rest] = process.argv.slice(2);
  if (!outDir) { console.error("usage: node record.js <out_dir> [fps | --at t1 t2 ...]"); process.exit(2); }
  fs.mkdirSync(outDir, { recursive: true });

  const server = await serve();
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 800, height: 600 }, deviceScaleFactor: 2 });
  await page.goto(`http://127.0.0.1:${server.address().port}/index.html?still`);
  await page.evaluate(() => window.READY);
  await page.evaluate(() => document.fonts.ready);

  let times;
  if (rest[0] === "--at") {
    times = rest.slice(1).map(Number);
  } else {
    const fps = Number(rest[0] || 20);
    const dur = await page.evaluate(() => window.DURATION);
    times = Array.from({ length: Math.round(dur * fps) }, (_, i) => i / fps);
  }
  for (let i = 0; i < times.length; i++) {
    await page.evaluate((t) => window.render(t), times[i]);
    const name = rest[0] === "--at" ? `at_${times[i].toFixed(2)}.png` : `f${String(i).padStart(5, "0")}.png`;
    await page.screenshot({ path: path.join(outDir, name) });
  }
  await browser.close();
  server.close();
  console.log(`${times.length} frame(s) -> ${outDir}`);
})();
