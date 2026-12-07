"""Build the dashboard: one self-contained HTML file at dashboard/index.html.

Each day shows locally computed values when they exist and WHOOP's exported values otherwise;
the source is named in every tooltip and in the table.
"""
import datetime as dt
import json
import os

import store

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "dashboard", "index.html")
FIELDS = ["recovery", "rhr", "hrv", "strain", "asleep_min", "in_bed_min", "sleep_need_min", "sleep_perf",
          "resp_rate", "skin_temp_c", "spo2", "sleep_onset", "sleep_wake", "coverage",
          "z1_min", "z2_min", "z3_min", "z4_min", "z5_min"]


def merged_days(db) -> list:
    by_date = {}
    for r in db.execute("SELECT * FROM days ORDER BY date"):
        by_date.setdefault(r["date"], {})[r["source"]] = dict(r)
    out = []
    for date in sorted(by_date):
        local, whoop = by_date[date].get("local"), by_date[date].get("whoop")
        row = {"date": date, "source": "local" if local else "whoop", "both": bool(local and whoop)}
        for f in FIELDS:
            lv = local.get(f) if local else None
            wv = whoop.get(f) if whoop else None
            row[f] = lv if lv is not None else wv
            if local and whoop and f in ("recovery", "rhr", "hrv", "strain", "asleep_min"):
                row["whoop_" + f] = wv
        out.append(row)
    filled = []
    for row in out:
        if filled:
            day = dt.date.fromisoformat(filled[-1]["date"]) + dt.timedelta(days=1)
            while day.isoformat() < row["date"]:
                filled.append({"date": day.isoformat(), "source": None})
                day += dt.timedelta(days=1)
        filled.append(row)
    return filled


def all_workouts(db) -> list:
    """WHOOP's logged workouts, plus locally detected activities where WHOOP has none overlapping."""
    rows = [dict(r) for r in db.execute("SELECT * FROM workouts ORDER BY start")]
    whoop = [r for r in rows if r["source"] != "local"]
    out = whoop + [r for r in rows if r["source"] == "local"
                   and not any(w["start"] < r["end"] and r["start"] < w["end"] for w in whoop)]
    for r in out:
        mins = (r["end"] - r["start"]) / 60
        r["zones"] = [round((r[f"z{k}"] or 0) / 100 * mins, 1) for k in range(1, 6)]
    return sorted(out, key=lambda r: r["start"])


def recent_workouts(db, n: int = 25) -> list:
    return all_workouts(db)[-n:][::-1]


def activity_summary(db, days: int = 90) -> list:
    rows = all_workouts(db)
    if not rows:
        return []
    groups = {}
    for r in rows:
        if r["start"] >= rows[-1]["start"] - days * 86400:
            groups.setdefault(r["name"], []).append(r)
    mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    return sorted(({"name": k, "n": len(g), "strain": mean([r["strain"] for r in g if r["strain"] is not None]),
                    "hours": sum(r["end"] - r["start"] for r in g) / 3600,
                    "avg_hr": mean([r["avg_hr"] for r in g if r["avg_hr"] is not None]),
                    "zones": [sum(r["zones"][k] for r in g) for k in range(5)]} for k, g in groups.items()),
                  key=lambda a: -a["n"])


def build(db, out: str = OUT) -> str:
    days = merged_days(db)
    fit = json.loads(store.get_setting(db, "recovery_fit", "null"))
    span = db.execute("SELECT MIN(unix_s) lo, MAX(unix_s) hi, COUNT(*) n FROM samples").fetchone()
    meta = {"built": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "fit": fit,
            "strain_fit": json.loads(store.get_setting(db, "strain_fit", "null")),
            "samples": span["n"], "newest_sample": span["hi"],
            "local_days": sum(1 for d in days if d["source"] == "local"),
            "whoop_days": sum(1 for d in days if d["source"] == "whoop")}
    html = TEMPLATE.replace("/*DATA*/", json.dumps({"days": days, "meta": meta, "workouts": recent_workouts(db), "activities": activity_summary(db)}, separators=(",", ":")))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        f.write(html)
    return out


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Band dashboard</title>
<style>
.viz-root{color-scheme:light;--surface:#ffffff;--page:#f6f6f6;--text:#191919;--text2:#666666;--grid:#e6e6e6;
  --series:#257de0;--series-soft:#9dc8f7;--neutral:#b5b5b5;--good:#0aac23;--warn:#fbb315;--crit:#dc3c3d;--tip:#191919;--tiptext:#fff;
  --z1:#bcd9f9;--z2:#86b9f3;--z3:#4f97e8;--z4:#1f6fd0;--z5:#0b3f8f}
@media (prefers-color-scheme:dark){.viz-root{color-scheme:dark;--surface:#191919;--page:#101010;--text:#efefef;
  --text2:#9c9c9c;--grid:#2e2e2e;--series:#338ced;--series-soft:#1757ac;--neutral:#5a5a5a;--tip:#efefef;--tiptext:#191919;
  --z1:#173d6e;--z2:#1c5aa8;--z3:#2f7fdc;--z4:#69a9f2;--z5:#b9d8fb}}
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
.viz-root{background:var(--page);color:var(--text);min-height:100vh;padding:20px}
.wrap{max-width:1040px;margin:0 auto}
h1{font-size:20px;margin:0 0 2px} h2{font-size:14px;margin:0;font-weight:600}
.sub{color:var(--text2);font-size:12.5px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:16px 0}
.tile,.card{background:var(--surface);border-radius:10px;padding:14px}
.tile .label{color:var(--text2);font-size:12px}
.tile .value{font-size:28px;font-weight:650;line-height:1.15;margin-top:2px}
.tile .value small{font-size:13px;font-weight:500;color:var(--text2);margin-left:3px}
.tile .note{color:var(--text2);font-size:12px;margin-top:2px}
.status{display:inline-flex;align-items:center;gap:5px;font-size:12px}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block}
.bar{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin:6px 0 10px}
.seg{display:inline-flex;background:var(--surface);border-radius:8px;padding:3px}
.seg button{border:0;background:none;color:var(--text2);font:inherit;padding:5px 12px;border-radius:6px;cursor:pointer}
.seg button[aria-pressed=true]{background:var(--series);color:#fff}
.card{margin-bottom:10px;position:relative}
.card .head{display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:6px}
.legend{display:flex;gap:12px;color:var(--text2);font-size:12px;flex-wrap:wrap}
.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;vertical-align:middle;margin-right:5px}
.legend i.box{height:9px;width:9px}
svg{display:block;width:100%;overflow:visible}
svg text{fill:var(--text2);font-size:11px}
.tip{position:absolute;pointer-events:none;background:var(--tip);color:var(--tiptext);padding:6px 9px;border-radius:6px;
  font-size:12px;white-space:nowrap;transform:translate(-50%,-100%);display:none;z-index:2}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{text-align:right;padding:5px 8px;border-bottom:1px solid var(--grid);white-space:nowrap}
th:first-child,td:first-child{text-align:left} th{color:var(--text2);font-weight:500}
.scroll{overflow-x:auto}
.zbar{display:inline-flex;gap:2px;width:120px;height:9px;vertical-align:middle}
.zbar i{display:block;height:100%;border-radius:2px;min-width:2px}
.foot{color:var(--text2);font-size:12px;margin-top:14px}
</style></head>
<body><div class="viz-root"><div class="wrap">
<h1>Band dashboard</h1><div class="sub" id="fresh"></div>
<div class="tiles" id="tiles"></div>
<div class="bar"><h2>Trends</h2><div class="seg" id="range" role="group" aria-label="Date range"></div></div>
<div id="charts"></div>
<div class="card"><div class="head"><h2>Last 14 days</h2></div><div class="scroll"><table id="table"></table></div></div>
<div class="card"><div class="head"><h2>Activities, last 90 days</h2></div><div class="scroll"><table id="acts"></table></div></div>
<div class="card"><div class="head"><h2>Recent activities (zone columns are minutes; grey is time below zone 1)</h2></div><div class="scroll"><table id="workouts"></table></div></div>
<div class="foot" id="foot"></div>
</div></div>
<script>
const DATA = /*DATA*/;
const days = DATA.days, meta = DATA.meta;
const css = n => getComputedStyle(document.querySelector('.viz-root')).getPropertyValue(n).trim();
const fmt = (v, d=0) => v == null ? '–' : Number(v).toFixed(d);
const hm = m => m == null ? '–' : Math.floor(m/60) + 'h ' + String(Math.round(m%60)).padStart(2,'0') + 'm';
const dlabel = s => new Date(s + 'T12:00:00').toLocaleDateString(undefined, {month:'short', day:'numeric'});
const zone = r => r == null ? null : r >= 67 ? {c:'--good', t:'Recovered'} : r >= 34 ? {c:'--warn', t:'Moderate'} : {c:'--crit', t:'Low'};
const srcName = d => d.source === 'local' ? 'computed locally' : d.source ? 'WHOOP export' : 'no data';
function mean(a){a = a.filter(v => v != null); return a.length ? a.reduce((x,y)=>x+y,0)/a.length : null}
function baseline(key, i, n=30){return mean(days.slice(Math.max(0,i-n), i).map(d => d[key]))}

// ---- tiles ----
let li = days.length - 1; while (li > 0 && !days[li].source) li--; const L = days[li] || {};
document.getElementById('fresh').textContent = days.length
  ? `Latest day: ${dlabel(L.date)} (${srcName(L)}) · built ${meta.built}` : 'No data yet';
function delta(key, d, unit, goodUp){
  const b = baseline(key, li); if (b == null || L[key] == null) return '';
  const x = L[key] - b, arrow = x > 0 ? '▲' : x < 0 ? '▼' : '■';
  return `${arrow} ${Math.abs(x).toFixed(d)}${unit} vs 30-day average`;
}
const z = zone(L.recovery);
const tiles = [
  ['Recovery', fmt(L.recovery), '%', z ? `<span class="status"><span class="dot" style="background:var(${z.c})"></span>${z.t}</span>` : ''],
  ['Sleep', hm(L.asleep_min), '', L.sleep_perf != null ? `${fmt(L.sleep_perf)}% of the ${hm(L.sleep_need_min)} needed` : ''],
  ['Strain', fmt(L.strain,1), '/ 21', L.strain == null ? 'Day still in progress' : delta('strain',1,'')],
  ['HRV', fmt(L.hrv), 'ms', delta('hrv',0,' ms')],
  ['Resting heart rate', fmt(L.rhr), 'bpm', delta('rhr',0,' bpm')],
  ['Respiratory rate', fmt(L.resp_rate,1), '/min', delta('resp_rate',1,'')],
  ['Skin temperature', fmt(L.skin_temp_c,1), '°C', delta('skin_temp_c',1,'°')],
  ['Blood oxygen', fmt(L.spo2,1), '%', ''],
];
document.getElementById('tiles').innerHTML = tiles.map(t =>
  `<div class="tile"><div class="label">${t[0]}</div><div class="value">${t[1]}<small>${t[2]}</small></div><div class="note">${t[3]}</div></div>`).join('');

// ---- charts ----
const ZK = ['z1_min','z2_min','z3_min','z4_min','z5_min'];
const ZN = ['Zone 1 (40–60%)','Zone 2 (60–70%)','Zone 3 (70–80%)','Zone 4 (80–90%)','Zone 5 (90%+)'];
const zsum = d => ZK.reduce((a,k) => a + (d[k] || 0), 0);
const zhas = d => ZK.some(k => d[k] != null);
const zbar = (z, total) => { const t = z.reduce((a,b) => a + b, 0), rest = Math.max(0, (total || t) - t);
  return '<span class="zbar">' + z.map((v,i) => v >= 0.5 ? `<i style="flex:${v};background:var(--z${i+1})"></i>` : '').join('') +
    (rest >= 0.5 ? `<i style="flex:${rest};background:var(--grid)" title="below zone 1"></i>` : '') + '</span>'; };
const CHARTS = [
  {key:'recovery', title:'Recovery', unit:'%', type:'bar', min:0, max:100, color:d => { const q = zone(d.recovery); return q ? `var(${q.c})` : 'var(--neutral)'; },
   legend:[['box','--good','Recovered (67+)'],['box','--warn','Moderate (34–66)'],['box','--crit','Low (under 34)']]},
  {key:'hrv', title:'Heart rate variability', unit:' ms', type:'line', avg:true, legend:[['line','--series','Nightly'],['line','--neutral','30-day average']]},
  {key:'rhr', title:'Resting heart rate', unit:' bpm', type:'line', avg:true, legend:[['line','--series','Nightly'],['line','--neutral','30-day average']]},
  {key:'asleep_min', title:'Sleep', unit:'', type:'bar', min:0, scale:1/60, line:'sleep_need_min', tip:hm, color:() => 'var(--series)',
   legend:[['box','--series','Asleep (hours)'],['line','--neutral','Sleep needed']]},
  {key:'strain', title:'Day strain', unit:'', type:'bar', min:0, max:21, dec:1, color:() => 'var(--series)'},
  {key:'z1_min', title:'Time in heart-rate zones', unit:' min', type:'stack', min:0, keys:ZK,
   legend:ZK.map((k,i) => ['box','--z'+(i+1),ZN[i]])},
];
const RANGES = [['2W',14],['1M',30],['3M',90],['1Y',365]];
let range = 30;
const rangeEl = document.getElementById('range');
rangeEl.innerHTML = RANGES.map(r => `<button data-n="${r[1]}" aria-pressed="${r[1]===range}">${r[0]}</button>`).join('');
rangeEl.onclick = e => { const n = +e.target.dataset.n; if (!n) return; range = n;
  rangeEl.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', +b.dataset.n === n)); draw(); };

function draw(){
  const start = Math.max(0, days.length - range), view = days.slice(start);
  const host = document.getElementById('charts'); host.innerHTML = '';
  CHARTS.forEach(c => {
    const card = document.createElement('div'); card.className = 'card';
    const legend = (c.legend||[]).map(l => `<span><i class="${l[0]==='box'?'box':''}" style="background:var(${l[1]})"></i>${l[2]}</span>`).join('');
    card.innerHTML = `<div class="head"><h2>${c.title}</h2><div class="legend">${legend}</div></div><div class="tip"></div>`;
    host.appendChild(card);
    const W = Math.max(320, card.clientWidth - 28), H = 150, m = {l:34, r:8, t:8, b:20}, iw = W - m.l - m.r, ih = H - m.t - m.b;
    const s = c.scale || 1, val = d => c.type === 'stack' ? (zhas(d) ? zsum(d) : null) : d[c.key] == null ? null : d[c.key] * s;
    const avg = view.map((d,i) => c.avg ? baseline(c.key, start + i + 1) : null);
    const extra = view.map(d => c.line && d[c.line] != null ? d[c.line] * s : null);
    const all = view.map(val).concat(avg, extra).filter(v => v != null);
    let lo = c.min != null ? c.min : Math.min(...all), hi = c.max != null ? c.max : Math.max(...all);
    if (!all.length) { lo = 0; hi = 1; }
    if (c.min == null) { const pad = (hi - lo) * 0.12 || 1; lo -= pad; hi += pad; } else if (c.max == null) hi *= 1.08;
    const n = view.length, step = iw / Math.max(1, n), x = i => m.l + step * (i + 0.5), y = v => m.t + ih * (1 - (v - lo) / (hi - lo));
    let g = '';
    for (let k = 0; k <= 3; k++) { const v = lo + (hi - lo) * k / 3, yy = y(v);
      g += `<line x1="${m.l}" x2="${W - m.r}" y1="${yy}" y2="${yy}" stroke="var(--grid)"/><text x="${m.l - 6}" y="${yy + 4}" text-anchor="end">${v.toFixed(hi - lo < 6 ? 1 : 0)}</text>`; }
    const every = Math.ceil(n / 7);
    view.forEach((d,i) => { if ((n - 1 - i) % every === 0) g += `<text x="${x(i)}" y="${H - 4}" text-anchor="middle">${dlabel(d.date)}</text>`; });
    const path = arr => { let p = '', pen = false; arr.forEach((v,i) => { if (v == null) { pen = false; return; } p += (pen ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(v).toFixed(1); pen = true; }); return p; };
    if (c.type === 'stack') {
      const bw = Math.max(1.5, Math.min(22, step - 2));
      view.forEach((d,i) => { if (!zhas(d)) return; let base = 0;
        c.keys.forEach((k,j) => { const v = d[k] || 0; if (v <= 0) return; const y0 = y(base), y1 = y(base + v), h = Math.max(1, y0 - y1 - (base > 0 ? 2 : 0));
          g += `<rect x="${x(i)-bw/2}" y="${y1}" width="${bw}" height="${h}" rx="${Math.min(2,h/2)}" fill="var(--z${j+1})"/>`; base += v; }); });
    } else if (c.type === 'bar') {
      const bw = Math.max(1.5, Math.min(22, step - 2));
      view.forEach((d,i) => { const v = val(d); if (v == null) return; const top = y(v), h = Math.max(1, y(lo) - top), r = Math.min(4, bw / 2, h);
        g += `<path d="M${x(i)-bw/2} ${top+h}V${top+r}q0 ${-r} ${r} ${-r}h${bw-2*r}q${r} 0 ${r} ${r}V${top+h}z" fill="${c.color(d)}"/>`; });
      if (c.line) g += `<path d="${path(extra)}" fill="none" stroke="var(--neutral)" stroke-width="2"/>`;
    } else {
      g += `<path d="${path(avg)}" fill="none" stroke="var(--neutral)" stroke-width="2"/>`;
      g += `<path d="${path(view.map(val))}" fill="none" stroke="var(--series)" stroke-width="2" stroke-linejoin="round"/>`;
      if (n <= 31) view.forEach((d,i) => { const v = val(d); if (v != null) g += `<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="var(--series)" stroke="var(--surface)" stroke-width="2"/>`; });
    }
    g += `<line class="cross" y1="${m.t}" y2="${m.t + ih}" stroke="var(--text2)" stroke-dasharray="3 3" visibility="hidden"/>`;
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('height', H); svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', `${c.title} over the last ${n} days`); svg.innerHTML = g; card.appendChild(svg);
    const tip = card.querySelector('.tip'), cross = svg.querySelector('.cross');
    svg.onmousemove = svg.ontouchstart = e => {
      const box = svg.getBoundingClientRect(), px = ((e.touches ? e.touches[0].clientX : e.clientX) - box.left) * W / box.width;
      const i = Math.max(0, Math.min(n - 1, Math.floor((px - m.l) / step))), d = view[i];
      const show = c.type === 'stack' ? (zhas(d) ? c.keys.map((k,j) => `Z${j+1} ${fmt(d[k])}`).join(' · ') + ' min' : 'no band data')
        : c.tip ? c.tip(d[c.key]) : fmt(d[c.key], c.dec || 0) + c.unit;
      let t = `<b>${dlabel(d.date)}</b> · ${d.source ? show : 'no data'}`;
      if (c.line && d[c.line] != null) t += ` of ${hm(d[c.line])} needed`;
      if (avg[i] != null) t += ` · avg ${fmt(avg[i])}${c.unit}`;
      if (d['whoop_' + c.key] != null) t += ` · WHOOP ${c.tip ? c.tip(d['whoop_' + c.key]) : fmt(d['whoop_' + c.key], c.dec || 0)}`;
      tip.innerHTML = t + `<br><span style="opacity:.7">${srcName(d)}</span>`;
      tip.style.display = 'block'; tip.style.left = (14 + x(i) * box.width / W) + 'px'; tip.style.top = (svg.offsetTop + 4) + 'px';
      cross.setAttribute('x1', x(i)); cross.setAttribute('x2', x(i)); cross.setAttribute('visibility', 'visible');
    };
    svg.onmouseleave = () => { tip.style.display = 'none'; cross.setAttribute('visibility', 'hidden'); };
  });
}
draw(); let rt; window.onresize = () => { clearTimeout(rt); rt = setTimeout(draw, 150); };

// ---- table ----
const clock = t => t == null ? '–' : new Date(t * 1000).toLocaleTimeString(undefined, {hour:'numeric', minute:'2-digit'});
document.getElementById('table').innerHTML =
  '<tr><th>Day</th><th>Recovery</th><th>HRV</th><th>Resting HR</th><th>Asleep</th><th>Sleep perf.</th><th>Bed</th><th>Wake</th><th>Strain</th><th>Resp.</th><th>Skin °C</th><th>Source</th></tr>' +
  days.filter(d => d.source).slice(-14).reverse().map(d => `<tr><td>${dlabel(d.date)}</td><td>${fmt(d.recovery)}%</td><td>${fmt(d.hrv)}</td><td>${fmt(d.rhr)}</td><td>${hm(d.asleep_min)}</td><td>${fmt(d.sleep_perf)}%</td><td>${clock(d.sleep_onset)}</td><td>${clock(d.sleep_wake)}</td><td>${fmt(d.strain,1)}</td><td>${fmt(d.resp_rate,1)}</td><td>${fmt(d.skin_temp_c,1)}</td><td>${d.source === 'local' ? 'Local' : 'WHOOP'}</td></tr>`).join('');

const when = t => new Date(t * 1000).toLocaleDateString(undefined, {weekday:'short', month:'short', day:'numeric'}) + ', ' + clock(t);
const zcells = z => z.map(v => `<td>${v >= 0.5 ? fmt(v) : '–'}</td>`).join('');
document.getElementById('workouts').innerHTML =
  '<tr><th>Activity</th><th>When</th><th>Duration</th><th>Strain</th><th>Avg HR</th><th>Max HR</th><th>Zones</th><th>Z1</th><th>Z2</th><th>Z3</th><th>Z4</th><th>Z5</th><th>Source</th></tr>' +
  DATA.workouts.map(w => `<tr><td>${w.name}</td><td>${when(w.start)}</td><td>${hm((w.end - w.start) / 60)}</td><td>${fmt(w.strain,1)}</td><td>${fmt(w.avg_hr)}</td><td>${fmt(w.max_hr)}</td><td>${zbar(w.zones, (w.end - w.start) / 60)}</td>${zcells(w.zones)}<td>${w.source === 'local' ? 'Detected' : 'WHOOP'}</td></tr>`).join('');
document.getElementById('acts').innerHTML =
  '<tr><th>Activity</th><th>Sessions</th><th>Total time</th><th>Avg strain</th><th>Avg HR</th><th>Zones</th><th>Z1</th><th>Z2</th><th>Z3</th><th>Z4</th><th>Z5</th></tr>' +
  DATA.activities.map(a => `<tr><td>${a.name}</td><td>${a.n}</td><td>${hm(a.hours * 60)}</td><td>${fmt(a.strain,1)}</td><td>${fmt(a.avg_hr)}</td><td>${zbar(a.zones, a.hours * 60)}</td>${zcells(a.zones)}</tr>`).join('');
const f = meta.fit, sf = meta.strain_fit;
document.getElementById('foot').innerHTML =
  `${meta.whoop_days} days from the WHOOP export, ${meta.local_days} computed locally from ${meta.samples.toLocaleString()} seconds of band data.` +
  (f && f.fitted ? ` Local recovery uses a personal model fitted on ${f.nights} WHOOP nights; on ${f.holdout_nights} nights held out from the fit it was off by ${f.holdout_mean_error.toFixed(1)} points on average.` : '') +
  (sf && sf.fitted ? ` Local strain uses a curve fitted on ${sf.workouts} WHOOP workouts (off by ${sf.holdout_mean_error.toFixed(1)} on ${sf.holdout_workouts} held-out workouts; weightlifting reads about ${sf.weightlifting_reads_low_by.toFixed(1)} low).` : '') +
  ' Locally computed values are approximations of WHOOP\'s, not the same scores. Not medical advice.';
</script></body></html>
"""

if __name__ == "__main__":
    print(build(store.connect()))
