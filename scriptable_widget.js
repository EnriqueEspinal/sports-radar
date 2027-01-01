// Home Screen widget for the free Scriptable app. Put your site address below.
const SITE = "https://EnriqueEspinal.github.io/sports-radar/";
const data = await new Request(SITE + "upcoming.json?t=" + Date.now()).loadJSON();
const large = config.widgetFamily === "large";
const w = new ListWidget();
w.url = SITE;
w.addText("Sports Radar · coming up").font = Font.boldSystemFont(13);
// the biggest games of the next 7 days, listed in date order
const end = new Date(data.today + "T12:00"); end.setDate(end.getDate() + 7);
const top = data.games.filter(g => new Date(g.d + "T12:00") <= end)
  .sort((a, b) => b.s - a.s).slice(0, large ? 8 : 3)
  .sort((a, b) => a.d.localeCompare(b.d) || b.s - a.s);
async function addTeam(row, t) {
  if (t.logo) {
    try {
      const img = row.addImage(await new Request(t.logo).loadImage());
      img.imageSize = new Size(18, 18);
      row.addSpacer(3);
    } catch (e) {}
  }
  row.addText((t.rank ? "#" + t.rank + " " : "") + (t.abbr || t.n)).font = Font.semiboldSystemFont(12);
}
for (const g of top) {
  w.addSpacer(5);
  const row = w.addStack();
  row.centerAlignContent();
  const when = new Date(g.d + "T12:00").toLocaleDateString("en-US", { weekday: "short" });
  const head = row.addText(when + " " + g.s);
  head.font = Font.systemFont(11);
  head.textColor = g.s >= 75 ? Color.red() : g.s >= 55 ? Color.orange() : Color.gray();
  row.addSpacer(8);
  await addTeam(row, g.vs ? g.h : g.a);
  row.addText(g.vs ? "  vs  " : "  @  ").font = Font.systemFont(11);
  await addTeam(row, g.vs ? g.a : g.h);
  row.addSpacer();
}
Script.setWidget(w);
if (!config.runsInWidget) await w.presentLarge();
Script.complete();
