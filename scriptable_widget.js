// Sports Radar widget for Scriptable.
// Widget "Parameter": the page number (1, 2, 3...). Add ",rows" to cap the games per page, e.g. "1,5".
const SITE = "https://enriqueespinal.github.io/sports-radar/";
const data = await new Request(SITE + "upcoming.json?t=" + Date.now()).loadJSON();

const family = config.widgetFamily || "large";
const [pageArg, rowsArg] = String(args.widgetParameter || "1").split(",").map(Number);
// usable height in points for each widget size; a game row takes about 44, a day header 26
const height = { small: 50, medium: 100, large: 296 }[family] || 480;
const games = data.games.filter(g => g.st !== "final" && g.d >= data.today && (g.s >= 55 || g.small))
  .sort((a, b) => a.d.localeCompare(b.d) || b.s - a.s);
// fill each page until it is full; a new day on a page needs room for its header
const book = [[]];
let used = 0, dayOnPage = "";
for (const g of games) {
  let cur = book[book.length - 1];
  const header = family !== "small" && g.d !== dayOnPage ? 26 : 0;
  if (cur.length && (used + header + 44 > height || (rowsArg && cur.length >= rowsArg))) {
    book.push(cur = []);
    used = 0;
    dayOnPage = "";
  }
  used += 44 + (family !== "small" && g.d !== dayOnPage ? 26 : 0);
  dayOnPage = g.d;
  cur.push(g);
}
// the medium size uses one compact line per game, three to a page
const compact = family === "medium";
if (compact) {
  const per = Math.min(rowsArg || 3, 3);
  book.length = 0;
  for (let i = 0; i === 0 || i < games.length; i += per) book.push(games.slice(i, i + per));
}
const pages = book.length;
const page = Math.min(Math.max(pageArg || 1, 1), pages);
const shown = book[page - 1];

const gray = new Color("#9aa0a9");
const fm = FileManager.local();
async function logo(t) {
  if (t.logo) {
    try {
      const path = fm.joinPath(fm.cacheDirectory(), "sr_" + t.logo.replace(/\W/g, "").slice(-80) + ".png");
      if (fm.fileExists(path)) return fm.readImage(path);
      const img = await new Request(t.logo).loadImage();
      fm.writeImage(path, img);
      return img;
    } catch (e) { console.log("Logo failed for " + t.n + ": " + e); }
  }
  const letter = (t.n.match(/[a-z]/i) || ["x"])[0].toLowerCase();
  return SFSymbol.named(letter + ".circle.fill").image;
}

// one line inside a fixed-width column, aligned left (-1), center (0) or right (1)
function line(column, width, align, add) {
  const s = column.addStack();
  s.size = new Size(width, 0);
  if (align >= 0) s.addSpacer();
  add(s);
  if (align <= 0) s.addSpacer();
}
function text(s, value, font, color) {
  const t = s.addText(value);
  t.font = font;
  t.textColor = color || Color.white();
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.6;
}
async function side(row, t, align, prefix) {
  const col = row.addStack();
  col.layoutVertically();
  const img = await logo(t);
  line(col, 118, align, s => { s.addImage(img).imageSize = new Size(22, 22); });
  const name = prefix + (t.rank ? "#" + t.rank + " " : "") + (t.move > 0 ? "▲" + t.move + " " : t.move < 0 ? "▼" + -t.move + " " : "") + t.n;
  line(col, 118, align, s => text(s, name, Font.mediumSystemFont(11), gray));
}

const dayName = d => {
  const diff = Math.round((new Date(d + "T12:00") - new Date(new Date().setHours(12, 0, 0, 0))) / 864e5);
  if (diff === 0) return "Today";
  if (diff === 1) return "Tomorrow";
  return new Date(d + "T12:00").toLocaleDateString("en-US", { weekday: "long", month: "short", day: "numeric" });
};
const clock = t => { if (!t) return "TBD"; const [h, m] = t.split(":"); return (h % 12 || 12) + ":" + m + (h < 12 ? " AM" : " PM"); };

async function compactRow(g) {
  const row = w.addStack();
  row.centerAlignContent();
  const arrow = t => t.move > 0 ? "▲" + t.move + " " : t.move < 0 ? "▼" + -t.move + " " : "";
  const label = t => (t.rank ? "#" + t.rank + " " : "") + arrow(t) + (t.abbr || t.n);
  const first = g.vs ? g.h : g.a, second = g.vs ? g.a : g.h;
  const imgs = [await logo(first), await logo(second)];
  line(row, 110, -1, s => {
    s.centerAlignContent();
    s.addImage(imgs[0]).imageSize = new Size(24, 24);
    s.addSpacer(5);
    text(s, label(first), Font.semiboldSystemFont(13));
  });
  row.addSpacer();
  const mid = row.addStack();
  mid.layoutVertically();
  const today = dayName(g.d) === "Today";
  const day = today ? "" : " " + new Date(g.d + "T12:00").toLocaleDateString("en-US", { weekday: "short" });
  line(mid, 80, 0, s => text(s, g.st === "live" ? "LIVE" : clock(g.time), Font.boldSystemFont(13), g.st === "live" ? Color.red() : null));
  line(mid, 80, 0, s => text(s, "★ " + g.s + day, Font.boldSystemFont(10), g.s >= 75 ? Color.red() : g.s >= 55 ? Color.orange() : gray));
  row.addSpacer();
  line(row, 110, 1, s => {
    s.centerAlignContent();
    text(s, (g.vs ? "" : "@ ") + label(second), Font.semiboldSystemFont(13));
    s.addSpacer(5);
    s.addImage(imgs[1]).imageSize = new Size(24, 24);
  });
}

const w = new ListWidget();
w.backgroundColor = new Color("#1c1f24");
w.setPadding(12, 12, 10, 12);
w.url = SITE;
w.refreshAfterDate = new Date(Date.now() + 15 * 60 * 1000);

const head = w.addStack();
text(head, "Sports Radar", Font.boldSystemFont(15));
head.addSpacer();
text(head, page + "/" + pages, Font.systemFont(12), gray);

let last = "";
for (const g of shown) {
  if (compact) { w.addSpacer(6); await compactRow(g); continue; }
  if (g.d !== last && family !== "small") {
    last = g.d;
    w.addSpacer(6);
    const pill = w.addStack();
    pill.backgroundColor = new Color("#101216");
    pill.cornerRadius = 9;
    pill.setPadding(3, 0, 3, 0);
    pill.addSpacer();
    text(pill, dayName(g.d), Font.semiboldSystemFont(11));
    pill.addSpacer();
  }
  w.addSpacer(5);
  const row = w.addStack();
  row.centerAlignContent();
  await side(row, g.vs ? g.h : g.a, -1, "");
  row.addSpacer();
  const mid = row.addStack();
  mid.layoutVertically();
  line(mid, 78, 0, s => text(s, g.st === "live" ? "LIVE" : clock(g.time), Font.boldSystemFont(14), g.st === "live" ? Color.red() : null));
  line(mid, 78, 0, s => text(s, "★ " + g.s, Font.boldSystemFont(11), g.s >= 75 ? Color.red() : g.s >= 55 ? Color.orange() : gray));
  line(mid, 78, 0, s => text(s, g.why || g.l, Font.systemFont(9), gray));
  row.addSpacer();
  await side(row, g.vs ? g.a : g.h, 1, g.vs ? "" : "@ ");
}
if (!shown.length) { w.addSpacer(8); text(w, "No big games coming up", Font.systemFont(12), gray); }
w.addSpacer();

console.log("Size: " + family + ", " + games.filter(g => g.a.logo).length + " of " + games.length + " games have logos");
Script.setWidget(w);
if (!config.runsInWidget) await (config.widgetFamily === "medium" ? w.presentMedium() : w.presentLarge());
Script.complete();
