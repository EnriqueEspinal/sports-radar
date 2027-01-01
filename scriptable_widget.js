// Home Screen widget for the free Scriptable app. Put your site address below.
const SITE = "https://YOURNAME.github.io/YOURREPO/";
const data = await new Request(SITE + "today.json?t=" + Date.now()).loadJSON();
const w = new ListWidget();
w.url = SITE;
w.addText("Sports Radar · " + data.updated).font = Font.boldSystemFont(13);
const top = data.games.filter(g => g.st !== "final").sort((a, b) => b.s - a.s).slice(0, 3);
for (const g of top) {
  w.addSpacer(5);
  w.addText(g.s + "  " + (g.vs ? g.h + " vs " + g.a : g.a + " @ " + g.h)).font = Font.systemFont(12);
}
if (!top.length) w.addText("Nothing coming up today").font = Font.systemFont(12);
Script.setWidget(w);
if (!config.runsInWidget) await w.presentMedium();
Script.complete();
