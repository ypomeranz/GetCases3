/* A scan, drawn by pdf.js a page at a time as it is come to, with its words
   laid over it to be selected.  `Gc` is ReaderWeb.kt's bridge; the app calls
   the functions of `scan`. */
import * as pdfjs from "./pdfjs/pdf.min.mjs";

pdfjs.GlobalWorkerOptions.workerSrc = "pdfjs/pdf.worker.min.mjs";

const asked = new URLSearchParams(location.search);
const holder = document.getElementById("pages");
/* No canvas is drawn larger than this, which phones' memory allows. */
const MOST_PIXELS = 9e6;

let doc = null;
let pages = [];     // {box, sheet, width, height, crop, near, drawn, …}
let trim = null;    // the part of a page its words are in, all pages' alike
let sharper = 1;    // how far the reader has zoomed in

document.documentElement.classList.toggle("dark", asked.get("dark") === "1");

function cleaned(text) {
  return text.replace(/(\p{Ll})[-\u00ad]\s*\n\s*(\p{Ll})/gu, "$1$2")
    .replace(/\s*\n\s*/g, " ").replace(/\s{2,}/g, " ").trim();
}

/* The page of a scan at the top of the window. */
function pageInView() {
  const line = innerHeight / 3;
  let at = pages.findIndex((p) => p.box.getBoundingClientRect().bottom > line);
  return at < 0 ? Math.max(0, pages.length - 1) : at;
}

/* A page as wide as the window, less its margins, which on a phone would
   leave its words too small to read. */
function placed(page) {
  const width = Math.min(document.documentElement.clientWidth, 900);
  const crop = page.crop || { x: 0, y: 0, w: page.width, h: page.height };
  page.scale = width / crop.w;
  page.box.style.width = `${width}px`;
  page.box.style.height = `${crop.h * page.scale}px`;
  Object.assign(page.sheet.style, {
    left: `${-crop.x * page.scale}px`, top: `${-crop.y * page.scale}px`,
    width: `${page.width * page.scale}px`,
    height: `${page.height * page.scale}px` });
}

/* Where the words of a page are, {left, top, right, bottom}, or null for one
   with none, or one set on its side. */
async function wordsIn(got) {
  if (got.rotate) return null;
  const view = got.getViewport({ scale: 1 });
  let edges = null;
  for (const item of (await got.getTextContent()).items) {
    if (!item.str || !item.str.trim()) continue;
    if (Math.abs(item.transform[1]) > .01) return null;
    const [x, y] = view.convertToViewportPoint(item.transform[4],
      item.transform[5]);
    edges = edges || { left: x, top: y, right: x, bottom: y };
    edges.left = Math.min(edges.left, x);
    edges.right = Math.max(edges.right, x + item.width);
    edges.top = Math.min(edges.top, y - (item.height || 10));
    edges.bottom = Math.max(edges.bottom, y + 3);
  }
  return edges;
}

function within(page, edges) {
  return edges && trim && Math.abs(page.width - trim.width) < 1
    && edges.left >= trim.x && edges.right <= trim.x + trim.w
    && edges.top >= trim.y && edges.bottom <= trim.y + trim.h;
}

/* The margins to leave out: what is outside the words of some pages from all
   through the scan, a little let be around them. */
async function findTrim(width, height) {
  const n = doc.numPages, some = new Set();
  for (let k = 0; k < Math.min(n, 9); k++) {
    some.add(1 + Math.round(k * (n - 1) / Math.max(1, Math.min(n, 9) - 1)));
  }
  let all = null;
  for (const number of some) {
    const edges = await wordsIn(await doc.getPage(number));
    if (!edges) continue;
    all = all ? { left: Math.min(all.left, edges.left),
      top: Math.min(all.top, edges.top),
      right: Math.max(all.right, edges.right),
      bottom: Math.max(all.bottom, edges.bottom) } : edges;
  }
  if (!all) return;
  const room = width * .035;
  const x = Math.max(0, all.left - room), y = Math.max(0, all.top - room);
  trim = { width, x, y, w: Math.min(width, all.right + room) - x,
    h: Math.min(height, all.bottom + room) - y };
  if (trim.w < width * .3) trim = null;
}

async function draw(page, index) {
  const want = Math.min(devicePixelRatio * Math.max(1.25, sharper),
    Math.sqrt(MOST_PIXELS / (page.width * page.height)) / page.scale);
  if (page.drawn && Math.abs(page.drawn - want) < .3) return;
  if (page.task) page.task.cancel();
  page.drawn = want;
  const got = await doc.getPage(index + 1);
  if (!page.near || page.drawn !== want) return;
  const canvas = document.createElement("canvas");
  const viewport = got.getViewport({ scale: page.scale * want });
  canvas.width = Math.floor(viewport.width);
  canvas.height = Math.floor(viewport.height);
  const task = got.render({ canvasContext: canvas.getContext("2d",
    { alpha: false }), viewport });
  page.task = task;
  try {
    await task.promise;
  } catch (error) {
    if (error.name !== "RenderingCancelledException") console.error(error);
    return;
  } finally {
    if (page.task === task) page.task = null;
  }
  if (!page.near) return;
  page.box.querySelector("canvas")?.remove();
  page.sheet.prepend(canvas);
  if (!page.layer) await layText(page, got);
}

async function layText(page, got) {
  const layer = page.layer = document.createElement("div");
  layer.className = "textLayer";
  layer.style.setProperty("--scale-factor", page.scale);
  await new pdfjs.TextLayer({
    textContentSource: await got.getTextContent(), container: layer,
    viewport: got.getViewport({ scale: page.scale }) }).render();
  if (page.layer === layer) {
    page.sheet.append(layer);
    if (finding.words) mark(page);
  }
}

function undraw(page) {
  page.task?.cancel();
  page.task = null;
  page.drawn = 0;
  const canvas = page.box.querySelector("canvas");
  if (canvas) { canvas.width = canvas.height = 0; canvas.remove(); }
  /* Not from under a selection. */
  const sel = getSelection();
  if (page.layer && !(sel.rangeCount && sel.containsNode(page.layer, true)
      && !sel.isCollapsed)) {
    page.layer.remove();
    page.layer = null;
  }
}

const watch = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    const index = Number(entry.target.dataset.i);
    const page = pages[index];
    page.near = entry.isIntersecting;
    if (page.near) draw(page, index); else undraw(page);
  }
}, { rootMargin: "120% 0px" });

/* ---- Finding words ---------------------------------------------------- */

const finding = { words: "", hits: [], at: -1, turn: 0 };

function wordsPattern(words) {
  return new RegExp(words.trim().split(/\s+/).map((w) =>
    w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/['’‘]/g, "['’‘]")
      .replace(/["“”]/g, "[\"“”]")).join("[\\s\\u00ad-]*"), "giu");
}

/* The hits on one page, marked over its picture. */
function mark(page) {
  if (!CSS.highlights) return;
  const nodes = [], walk = document.createTreeWalker(page.layer, 4);
  let text = "";
  while (walk.nextNode()) {
    nodes.push([text.length, walk.currentNode]);
    text += walk.currentNode.data + " ";
  }
  const spot = (at) => {
    let i = nodes.length - 1;
    while (i > 0 && nodes[i][0] > at) i--;
    return [nodes[i][1], Math.min(at - nodes[i][0], nodes[i][1].length)];
  };
  const index = pages.indexOf(page);
  let nth = 0;
  for (const m of text.matchAll(wordsPattern(finding.words))) {
    const range = document.createRange();
    range.setStart(...spot(m.index));
    range.setEnd(...spot(m.index + m[0].length));
    const now = finding.hits[finding.at];
    const here = now && now.page === index && now.nth === nth++;
    const name = here ? "found-now" : "found";
    if (!CSS.highlights.has(name)) CSS.highlights.set(name, new Highlight());
    CSS.highlights.get(name).add(range);
    if (here) {
      const box = range.getBoundingClientRect();
      if (box.top < 60 || box.bottom > innerHeight - 60) {
        scrollBy(0, box.top - innerHeight / 3);
      }
    }
  }
}

function showHit() {
  CSS.highlights?.clear();
  const hit = finding.hits[finding.at];
  Gc.found(finding.at + 1, finding.hits.length);
  if (!hit) return;
  const page = pages[hit.page];
  const box = page.box.getBoundingClientRect();
  if (box.bottom < 60 || box.top > innerHeight - 60) scan.go(hit.page);
  for (const other of pages) if (other.layer?.isConnected) mark(other);
}

/* To the page of the original report a citation gives: a reprint marks where
   each begins, "[354]".  Where the scan's words have lost that mark, it is
   placed between the nearest either side (as eng_rep_pdf.pin_page does). */
async function goToMark(wanted) {
  let below = null, above = null;       // [original page, page of the scan]
  for (let i = 0; i < doc.numPages; i++) {
    const got = await (await doc.getPage(i + 1)).getTextContent();
    const words = got.items.map((item) => item.str).join(" ");
    for (const [, said] of words.matchAll(/\[\s*(\d{1,5})\s*\]/g)) {
      const n = Number(said);
      if (n === wanted) { scan.go(i); return; }
      if (n < wanted && n >= wanted - 10 && (!below || n >= below[0])) {
        below = [n, i];
      }
      if (n > wanted && n <= wanted + 10 && (!above || n < above[0])) {
        above = [n, i];
      }
    }
  }
  if (!below) return;
  scan.go(below[1] + (above ? Math.round((wanted - below[0])
    / (above[0] - below[0]) * (above[1] - below[1])) : 0));
}

/* ---- What the app calls ------------------------------------------------ */

const scan = {
  go(index) {
    const page = pages[Math.max(0, Math.min(index, pages.length - 1))];
    if (page) scrollTo(0, page.box.offsetTop - 4);
  },

  selection() {
    const text = cleaned(getSelection().toString());
    return text ? { text, notes: 0, from: "", to: "", path: "" } : null;
  },

  async find(words) {
    const turn = ++finding.turn;
    Object.assign(finding, { words, hits: [], at: -1 });
    if (!words.trim()) { showHit(); return; }
    const from = pageInView();
    for (let i = 0; i < pages.length; i++) {
      if (pages[i].text === undefined) {
        const got = await (await doc.getPage(i + 1)).getTextContent();
        pages[i].text = got.items.map((item) => item.str).filter(Boolean)
          .join(" ");
      }
      if (turn !== finding.turn) return;
      const n = [...pages[i].text.matchAll(wordsPattern(words))].length;
      for (let nth = 0; nth < n; nth++) finding.hits.push({ page: i, nth });
    }
    finding.at = finding.hits.findIndex((hit) => hit.page >= from);
    if (finding.at < 0 && finding.hits.length) finding.at = 0;
    showHit();
  },

  findNext(step) {
    const n = finding.hits.length;
    if (!n) return;
    finding.at = (finding.at + step + n) % n;
    showHit();
  },

  look(dark) { document.documentElement.classList.toggle("dark", dark); },
};
window.scan = scan;

document.addEventListener("copy", (event) => {
  const text = cleaned(getSelection().toString());
  if (!text) return;
  event.clipboardData.setData("text/plain", text);
  event.preventDefault();
});

let waiting = 0;
addEventListener("scroll", () => {
  clearTimeout(waiting);
  waiting = setTimeout(() => {
    if (pages.length) Gc.page(pageInView(), pages.length);
  }, 120);
}, { passive: true });

/* Zoomed in, the pages in view are drawn again as sharp as they are seen. */
let zooming = 0;
visualViewport.addEventListener("resize", () => {
  clearTimeout(zooming);
  zooming = setTimeout(() => {
    sharper = visualViewport.scale;
    pages.forEach((page, i) => { if (page.near) draw(page, i); });
  }, 250);
});

let width = document.documentElement.clientWidth;
addEventListener("resize", () => {
  if (document.documentElement.clientWidth === width || !pages.length) return;
  width = document.documentElement.clientWidth;
  const at = pageInView();
  for (const page of pages) { undraw(page); placed(page); }
  scan.go(at);
  pages.forEach((page, i) => { if (page.near) draw(page, i); });
});

try {
  doc = await pdfjs.getDocument({ url: asked.get("file"),
    isEvalSupported: false, disableRange: true, disableStream: true }).promise;
  const first = (await doc.getPage(1)).getViewport({ scale: 1 });
  await findTrim(first.width, first.height);
  for (let i = 0; i < doc.numPages; i++) {
    const box = document.createElement("div");
    const sheet = document.createElement("div");
    box.className = "page";
    sheet.className = "sheet";
    box.dataset.i = i;
    box.append(sheet);
    pages.push({ box, sheet, width: first.width, height: first.height,
      crop: trim });
    placed(pages[i]);
    holder.append(box);
  }
  scan.go(Number(asked.get("page")) || 0);
  pages.forEach((page) => watch.observe(page.box));
  Gc.page(pageInView(), pages.length);
  const marked = Number(asked.get("mark"));
  if (marked) await goToMark(marked);
  /* The pages that are not the size of the first, or with something in the
     margins: shown whole. */
  const at = pageInView();
  let moved = false;
  for (let i = 0; i < doc.numPages; i++) {
    const got = await doc.getPage(i + 1);
    const { width, height } = got.getViewport({ scale: 1 });
    const page = pages[i];
    const crop = within({ width }, await wordsIn(got)) ? trim : null;
    if (Math.abs(width - page.width) + Math.abs(height - page.height) < 1
        && crop === page.crop) {
      continue;
    }
    Object.assign(page, { width, height, crop });
    undraw(page);
    placed(page);
    moved ||= i < at;
    if (page.near) draw(page, i);
  }
  if (moved && pageInView() !== at) scan.go(at);
} catch (error) {
  console.error(error);
  Gc.failed(String(error && error.message || error));
}
