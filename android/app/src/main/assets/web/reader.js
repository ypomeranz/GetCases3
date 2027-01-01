/* The reader's side of an opinion or a statute.  `Gc` is ReaderWeb.kt's
   bridge; the app calls the functions of `reader`. */
"use strict";

/* The paragraphs of an opinion, numbered as page_html.py numbers them. */
const PARAGRAPHS = ".part > p, .part > h3, .part > blockquote,"
  + " .part > .notes > p, .part > .notes > h3, .part > .notes > blockquote";
const BLOCKS = "p, h2, h3, blockquote, li, tr, .label, summary";
/* The styles of a run of words, as passages.py reads them. */
const STYLES = [["i", "i, em"], ["b", "b, strong"], ["u", "u"], ["s", "sup"],
  ["c", "small"]];

/* The words of *range* as they are read, without the report's page numbers
   and the numbers of the notes: [{node, from, to}]. */
function wordsIn(range) {
  const root = range.commonAncestorContainer;
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const out = [];
  for (let node = root.nodeType === 3 ? root : walk.nextNode(); node;
    node = walk.nextNode()) {
    if (!range.intersectsNode(node)) continue;
    const on = node.parentElement;
    if (on.closest(".pg, a.fnr, a.fnd, #sheet, script, style")) continue;
    const from = node === range.startContainer ? range.startOffset : 0;
    const to = node === range.endContainer ? range.endOffset : node.length;
    if (to > from && on.closest(BLOCKS)) out.push({ node, from, to });
  }
  return out;
}

/* The same as paragraphs of [text, styles] runs. */
function runsOf(words) {
  const paras = [];
  let block = null;
  for (const { node, from, to } of words) {
    const on = node.parentElement, at = on.closest(BLOCKS);
    if (at !== block) { block = at; paras.push([]); }
    const runs = paras.at(-1), last = runs.at(-1);
    const styles = STYLES.filter(([, tags]) => {
      const styled = on.closest(tags);
      return styled && at.contains(styled);
    }).map(([mark]) => mark).join("");
    let text = node.data.slice(from, to).replace(/\s+/g, " ");
    if (!last || last[0].endsWith(" ")) text = text.trimStart();
    if (!text) continue;
    if (last && last[1] === styles) last[0] += text;
    else runs.push([text, styles]);
  }
  for (const runs of paras) {
    const last = runs.at(-1);
    if (last) last[0] = last[0].trimEnd();
    if (last && !last[0]) runs.pop();
  }
  return paras.filter((runs) => runs.length);
}

const plainOf = (paras) =>
  paras.map((runs) => runs.map(([text]) => text).join("")).join("\n\n");

/* Runs as HTML, for what is copied without its citation. */
function htmlOf(paras) {
  const box = document.createElement("div");
  const tag = { i: "i", b: "b", u: "u", s: "sup", c: "small" };
  for (const runs of paras) {
    const para = document.createElement("p");
    for (const [text, styles] of runs) {
      let run = document.createTextNode(text);
      for (const mark of styles) {
        const styled = document.createElement(tag[mark]);
        styled.append(run);
        run = styled;
      }
      para.append(run);
    }
    box.append(para);
  }
  return paras.length === 1 ? box.firstChild.innerHTML : box.innerHTML;
}

/* The report's page that begins last before (*node*, *offset*), or "". */
function pageAt(node, offset) {
  const point = document.createRange();
  point.setStart(node, offset);
  let page = "";
  for (const mark of document.querySelectorAll(".pg")) {
    if (point.comparePoint(mark, 0) > 0) break;
    page = mark.dataset.p || page;     // a second report's has none
  }
  return page;
}

/* The numbers a court gives its paragraphs, before (*node*, *offset*). */
function paragraphsBy(node, offset) {
  const said = document.createRange();
  said.setStart(document.body, 0);
  said.setEnd(node, offset);
  return [...said.toString().matchAll(/(?:¶\s*|\[\s*¶\s*)(\d{1,5})/g)]
    .map((found) => found[1]);
}

/* The footnotes any of whose words are among *words*:
   [{number, id, first}], *first* the paragraph it begins with. */
function notesIn(words) {
  const found = new Map();
  for (const { node } of words) {
    let para = node.parentElement.closest(".notes > *");
    while (para && !para.querySelector("a.fnd")) {
      para = para.previousElementSibling;
    }
    if (!para || found.has(para)) continue;
    const head = para.querySelector("a.fnd");
    found.set(para, { number: head.textContent.replace(/[\s[\]().]/g, ""),
      id: head.id.slice(2), first: para });
  }
  return [...found.values()];
}

const reader = {
  /* What is selected and where it is:
     text, runs   the words, and as paragraphs of [text, styles]
     from, to     the report's pages its text begins and ends on
     body         whether any of it is outside the footnotes
     quoted       the footnotes it takes in: number, page, para
     notes        how many it calls that it does not take in
     part, block  whose writing it is in, and which paragraph; of one in a
                  footnote, the paragraph that calls it
     paras        the first and last of the court's own paragraph numbers
     path         a statute's subdivision */
  selection() {
    const sel = getSelection();
    if (!sel || sel.isCollapsed) return null;
    const range = sel.getRangeAt(0);
    const words = wordsIn(range);
    const said = words.filter(({ node, from, to }) =>
      node.data.slice(from, to).trim());
    if (!said.length) return null;
    const runs = runsOf(words);
    const caller = (id) => document.getElementById(`r-${id}`);
    const quoted = notesIn(said);
    const text = said.filter(({ node }) =>
      !node.parentElement.closest(".notes"));
    const first = said[0], last = text.at(-1);
    const calls = new Set([...document.querySelectorAll("a.fnr")]
      .filter((ref) => range.intersectsNode(ref) && !ref.closest(".notes"))
      .map((ref) => decodeURIComponent(ref.getAttribute("href").slice(3))));
    for (const note of quoted) calls.delete(note.id);
    const at = first.node.parentElement;
    const place = text.length || !quoted.length ? at : caller(quoted[0].id);
    const numbers = [];
    const marked = document.body.textContent.includes("¶");
    if (marked && last) {
      const before = paragraphsBy(first.node, first.from);
      const through = paragraphsBy(last.node, last.to);
      if (through.length) {
        numbers.push(before.at(-1) || through[0], through.at(-1));
      }
    }
    const part = at.closest(".part"), path = at.closest("[data-path]");
    return { text: plainOf(runs), runs, notes: calls.size,
      from: last ? pageAt(first.node, first.from) : "",
      to: last ? pageAt(last.node, last.to) : "",
      body: text.length > 0,
      quoted: quoted.map(({ number, id }) => {
        const ref = caller(id);
        return { number, page: ref ? pageAt(ref, 0) : "",
          para: ref && marked ? paragraphsBy(ref, 0).at(-1) || "" : "" };
      }),
      part: part ? part.id : "",
      block: place ? [...document.querySelectorAll(PARAGRAPHS)]
        .indexOf(place.closest(PARAGRAPHS)) : -1,
      paras: numbers, path: path ? path.dataset.path : "" };
  },

  go(id) {
    const at = document.getElementById(id);
    if (!at) return;
    for (let up = at.parentElement; up; up = up.parentElement) {
      if (up.tagName === "DETAILS") up.open = true;
    }
    at.scrollIntoView({ block: "start" });
    scrollBy(0, -12);
    if (at.classList.contains("part")) this.wentTo = { id, y: scrollY };
    /* The paragraph a citation pins stands out. */
    if (at.dataset.path !== undefined) at.classList.add("target");
  },

  /* The part being read: the last to have begun by a quarter of the way down
     the screen.  One too short to be brought up that far is the one read when
     it was gone to, or at the very end. */
  part() {
    const went = this.wentTo;
    if (went && Math.abs(scrollY - went.y) < 4) return went.id;
    const parts = [...document.querySelectorAll(".part")];
    if (!parts.length) return "";
    const end = document.documentElement.scrollHeight - innerHeight;
    if (scrollY > 0 && scrollY >= end - 2) return parts.at(-1).id;
    const begun = parts.filter(
      (p) => p.getBoundingClientRect().top <= innerHeight / 4);
    return (begun.at(-1) || parts[0]).id;
  },

  /* Tells the app of the part being read, when it is another. */
  tellPart() {
    const now = this.part();
    if (now && now !== this.told) Gc.part(this.told = now);
  },

  goPage(number) {
    const at = document.querySelector(`.pg[data-p="${number}"]`);
    if (at) { at.scrollIntoView({ block: "start" }); scrollBy(0, -40); }
    return !!at;
  },

  /* To the words that cite the case this one was opened from, which stand
     out: "12:30:12:95", as page_html.py's place_in says it. */
  goWords(said) {
    this.words = said;
    const range = this.markWords();
    if (!range) return;
    const [first] = range.getClientRects();
    scrollBy(0, (first || range.getBoundingClientRect()).top
      - innerHeight / 4);
  },

  markWords() {
    if (!this.words) return null;
    const [from, start, to, end] = this.words.split(":").map(Number);
    const all = document.querySelectorAll(PARAGRAPHS);
    if (!all[from] || !all[to]) return null;
    const spot = (para, at) => {
      const walk = document.createTreeWalker(para, NodeFilter.SHOW_TEXT);
      let node = walk.nextNode(), last = para;
      for (; node; node = walk.nextNode()) {
        if (at <= node.length) return [node, at];
        at -= node.length;
        last = node;
      }
      return [last, last.length || 0];
    };
    const range = document.createRange();
    range.setStart(...spot(all[from], start));
    range.setEnd(...spot(all[to], end));
    if (CSS.highlights) CSS.highlights.set("words", new Highlight(range));
    else all[from].classList.add("target");
    return range;
  },

  /* Where the reader is, as the first paragraph in view and how far into
     it: that holds when the text is set larger. */
  place() {
    const all = document.querySelectorAll("p, h2, h3");
    let low = 0, high = all.length - 1;
    while (low < high) {
      const mid = (low + high) >> 1;
      if (all[mid].getBoundingClientRect().bottom > 0) high = mid;
      else low = mid + 1;
    }
    const box = all[low] && all[low].getBoundingClientRect();
    return box ? `${low}:${(-box.top / (box.height || 1)).toFixed(3)}` : "";
  },

  restore(place) {
    const [index, part] = place.split(":").map(Number);
    const at = document.querySelectorAll("p, h2, h3")[index];
    if (!at) return;
    const box = at.getBoundingClientRect();
    scrollTo(0, scrollY + box.top + box.height * part);
  },

  /* The links of a long opinion, found after it was shown: the paragraphs
     they are in, as [number, words].  One being selected from waits. */
  relink(changed) {
    const all = document.querySelectorAll(PARAGRAPHS);
    const put = () => {
      const sel = getSelection();
      const until = performance.now() + 12;
      const held = [];
      while (changed.length && performance.now() < until) {
        const one = changed.pop(), at = all[one[0]];
        if (!at) continue;
        if (!sel.isCollapsed && sel.containsNode(at, true)) held.push(one);
        else at.innerHTML = one[1];
      }
      changed.push(...held);
      if (changed.length) setTimeout(put, held.length ? 600 : 0);
      this.markWords();
    };
    changed.reverse();
    put();
  },

  look(dark, size) {
    const place = this.place();
    document.documentElement.classList.toggle("dark", dark);
    document.body.style.fontSize = `${size}px`;
    this.restore(place);
  },
};

addEventListener("DOMContentLoaded", () => {
  const sheet = document.createElement("div");
  sheet.id = "sheet";
  document.body.append(sheet);

  document.addEventListener("click", (event) => {
    const ref = event.target.closest("a.fnr");
    if (!ref) {
      if (!event.target.closest("#sheet")) sheet.classList.remove("open");
      return;
    }
    const id = decodeURIComponent(ref.getAttribute("href").slice(1));
    const mark = document.getElementById(id);
    if (!mark) return;
    event.preventDefault();
    sheet.replaceChildren();
    /* The note: from its number to the next one's. */
    for (let p = mark.closest("p, blockquote, h3"); p;
      p = p.nextElementSibling) {
      if (sheet.childElementCount && p.querySelector("a.fnd")) break;
      const copy = p.cloneNode(true);
      copy.querySelectorAll("[id]").forEach((e) => e.removeAttribute("id"));
      sheet.append(copy);
    }
    sheet.classList.add("open");
    sheet.scrollTop = 0;
  }, true);

  document.addEventListener("copy", (event) => {
    const sel = getSelection();
    if (!sel || sel.isCollapsed) return;
    const runs = runsOf(wordsIn(sel.getRangeAt(0)));
    if (!runs.length) return;
    event.clipboardData.setData("text/plain", plainOf(runs));
    event.clipboardData.setData("text/html", htmlOf(runs));
    event.preventDefault();
  });

  reader.tellPart();
  let waiting = 0;
  let drawing = false;
  addEventListener("scroll", () => {
    if (!drawing) {
      drawing = true;
      requestAnimationFrame(() => { drawing = false; reader.tellPart(); });
    }
    clearTimeout(waiting);
    waiting = setTimeout(() => Gc.at(reader.place()), 250);
  }, { passive: true });
});
