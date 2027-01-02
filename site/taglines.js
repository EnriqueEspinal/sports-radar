// Nickname under each score, plus a history line for famous rivalries.
// RIVALS rows: [league, team, team, nickname, history]
const RIVALS = [
 ["NFL","Packers","Bears","The Old Grudge","The NFL’s oldest, most-played rivalry: 215+ meetings since 1921"],
 ["NFL","Bears","Lions","Division Dogfight","Played every season since 1930"],
 ["NFL","Cowboys","Eagles","Bad Blood","One of the NFC East’s fiercest feuds"],
 ["NFL","Steelers","Ravens","Bruise Bowl","The AFC North’s hardest-hitting rivalry"],
 ["NFL","Chiefs","Raiders","AFL Old Guard","Rivals since the AFL’s first season in 1960"],
 ["NBA","Celtics","Lakers","The Eternal War","12 NBA Finals meetings, the league’s defining rivalry"],
 ["NBA","Celtics","76ers","Old Acquaintances","The NBA’s most frequent playoff pairing"],
 ["NHL","Canadiens","Maple Leafs","Hockey’s Oldest Feud","Rivals since the NHL began in 1917"],
 ["NHL","Canadiens","Bruins","Original Six War","No two NHL teams have met more often in the playoffs"],
 ["NHL","Flames","Oilers","Battle of Alberta","One province, two very loud cities"],
 ["NHL","Rangers","Islanders","Battle of New York","Bragging rights for the whole metro area"],
 ["NHL","Flyers","Penguins","Keystone Clash","The Battle of Pennsylvania"],
 ["MLB","Yankees","Red Sox","The Rivalry","Home of 2004’s comeback from 0–3 down"],
 ["MLB","Dodgers","San Francisco Giants","Coast to Coast Grudge","Born in New York, moved west together in 1958"],
 ["MLB","Cubs","Cardinals","Route 66 Feud","Chicago against St. Louis since the 1800s"],
 ["College Football","Michigan Wolverines","Ohio State","The Game","Usually the last word on the Big Ten season"],
 ["College Football","Alabama Crimson","Auburn","Iron Bowl","A whole state picks a side"],
 ["College Football","Texas Longhorns","Oklahoma Sooners","Red River","Played at the State Fair of Texas"],
 ["College Football","Army","Navy","Duty and Pride","First played in 1890"],
 ["College Football","USC Trojans","Notre Dame","Jeweled Shillelagh","A coast-to-coast classic since 1926"],
 ["College Basketball","Duke","North Carolina Tar Heels","Tobacco Road","Campuses only about 10 miles apart"],
 ["College Basketball","Kentucky Wildcats","Louisville","Bluegrass Brawl","One state, no neutral fans"],
 ["Premier League","Arsenal","Tottenham","North London Derby","The battle for one half of London’s pride"],
 ["Premier League","Liverpool","Everton","Merseyside Derby","Neighbors split across Stanley Park"],
 ["Premier League","Manchester City","Manchester United","Manchester Derby","Who owns Manchester?"],
 ["Premier League","Liverpool","Manchester United","North West Derby","Two of England’s most decorated clubs"],
 ["Premier League","Leeds","Manchester United","Roses Rivalry","Yorkshire against Lancashire"],
 ["Premier League","Newcastle","Sunderland","Tyne–Wear Derby","The North East’s biggest day"],
 ["MLS","LAFC","LA Galaxy","El Tráfico","Los Angeles settles it"],
 ["MLS","Seattle Sounders","Portland Timbers","Cascadia Clash","A Pacific Northwest grudge older than their MLS days"],
 ["Champions League","Real Madrid","Barcelona","El Clásico","Spain’s giants on Europe’s stage"],
 ["Gold Cup","United States","Mexico","Dos a Cero Country","CONCACAF’s biggest rivalry"],
 ["Call of Duty","OpTic","FaZe","The CoD Classic","The scene’s best-known rivalry"],
];
function tagline(g){
 const a=g.a.n,h=g.h.n,why=g.why||"",ra=g.a.rank,rh=g.h.rank;
 const pick=list=>list[[...a+h].reduce((n,c)=>n+c.charCodeAt(0),0)%list.length];
 const r=RIVALS.find(r=>r[0]===g.l&&((a.includes(r[1])&&h.includes(r[2]))||(a.includes(r[2])&&h.includes(r[1]))));
 if(r)return{tag:r[3],story:r[4]};
 const table=ra&&rh&&g.a.group===g.h.group,gap=table?Math.abs(ra-rh):null;
 const knockout=/quarterfinal|semifinal|wild card|divisional|first round|round of|knockout/i.test(why);
 let tag;
 if(/winner takes all/i.test(why))tag="Win or Go Home";
 else if(/super bowl|national championship|stanley cup final|world series|nba finals|mls cup|grand final/i.test(why))tag="Crown Night";
 else if(knockout)tag=gap>=6?"David vs. Goliath":pick(["Survive & Advance","No Tomorrow"]);
 else if(/relegation/.test(why)&&!(gap>=8))tag="Fight to Stay Up";
 else if(table&&ra<=2&&rh<=2)tag="Race for First";
 else if(gap>=8)tag="David vs. Goliath";
 else if(/direct rivals/.test(why))tag="Six-Pointer";
 else if(/both teams in/.test(why))tag=pick(["Coliseum Battle","Heavyweight Bout","Playoff Preview"]);
 else if(/race|chasing|off it/.test(why))tag="Crash the Party";
 else if(table&&gap<=1)tag="Neck and Neck";
 else if(g.s>=75)tag="Clear Your Night";
 else if(g.s>=55)tag=pick(["Sneaky Good","Keep an Eye"]);
 else tag=pick(["Deep Cut","Second Screen"]);
 return{tag,story:""};
}
