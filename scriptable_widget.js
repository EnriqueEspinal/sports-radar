// Home Screen widget for the free Scriptable app. Put your site address below.
const SITE = "https://EnriqueEspinal.github.io/sports-radar/";
const data = await new Request(SITE + "upcoming.json?t=" + Date.now()).loadJSON();
const large = config.widgetFamily === "large";
const w = new ListWidget();
w.url = SITE + "upcoming.html";
w.addText("Sports Radar · coming up").font = Font.boldSystemFont(13);
// the biggest games of the next 7 days, listed in date order
const end = new Date(data.today + "T12:00"); end.setDate(end.getDate() + 7);
const top = data.games.filter(g => new Date(g.d + "T12:00") <= end)
  .sort((a, b) => b.s - a.s).slice(0, large ? 8 : 3)
  .sort((a, b) => a.d.localeCompare(b.d) || b.s - a.s);
const tag = t => (t.rank ? "#" + t.rank + " " : "") + t.n;
for (const g of top) {
  w.addSpacer(4);
  const when = new Date(g.d + "T12:00").toLocaleDateString("en-US", { weekday: "short" });
  const line = w.addText(when + "  " + g.s + "  " + (g.event || tag(g.a) + (g.vs ? " vs " : " @ ") + tag(g.h)));
  line.font = Font.systemFont(12);
  line.lineLimit = 1;
  line.minimumScaleFactor = 0.7;
}
Script.setWidget(w);
if (!config.runsInWidget) await w.presentLarge();
Script.complete();
