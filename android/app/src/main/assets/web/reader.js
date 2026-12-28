/* The reader's side of an opinion or a statute.  `Gc` is ReaderWeb.kt's
   bridge; the app calls the functions of `reader`. */
"use strict";

/* The words selected, as they are read: without the report's page numbers
   and the numbers of the notes. */
function selectedWords(sel) {
  const box = document.createElement("div");
  for (let i = 0; i < sel.rangeCount; i++) {
    box.append(sel.getRangeAt(i).cloneContents());
  }
  const notes = box.querySelectorAll("a.fnr, a.fnd").length;
  box.querySelectorAll(".pg, a.fnr, a.fnd").forEach((e) => e.remove());
  const blocks = "p, h2, h3, blockquote, li, tr, .label, summary";
  box.querySelectorAll(blocks).forEach((e) => e.append("\n\n"));
  const text = box.textContent.replace(/[ \t\u00a0]+/g, " ")
    .replace(/ *\n */g, "\n").replace(/\n{2,}/g, "\n\n").trim();
  return { text, notes };
}

const reader = {
  /* What is selected and where it is: {text, notes, from, to, path}: the
     report's pages it begins and ends on, or a statute's subdivision. */
  selection() {
    const sel = getSelection();
    if (!sel || sel.isCollapsed) return null;
    const range = sel.getRangeAt(0);
    const { text, notes } = selectedWords(sel);
    const pageAt = (node, offset) => {
      const point = document.createRange();
      point.setStart(node, offset);
      let page = "";
      for (const mark of document.querySelectorAll(".pg")) {
        if (point.comparePoint(mark, 0) > 0) break;
        page = mark.dataset.p;
      }
      return page;
    };
    const at = range.startContainer.nodeType === 1
      ? range.startContainer : range.startContainer.parentElement;
    const para = at.closest("[data-path]");
    return { text, notes,
      from: pageAt(range.startContainer, range.startOffset),
      to: pageAt(range.endContainer, range.endOffset),
      path: para ? para.dataset.path : "" };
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
    const all = document.querySelectorAll(
      ".part > p, .part > h3, .part > blockquote,"
      + " .part > .notes > p, .part > .notes > h3,"
      + " .part > .notes > blockquote");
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
    event.clipboardData.setData("text/plain", selectedWords(sel).text);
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
