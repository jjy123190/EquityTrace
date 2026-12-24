const $ = id => document.getElementById(id);
const labels = {
  yes: '已达阈值',
  no: '低于阈值',
  wait: '待确认'
};
const percent = x => `${+(100*x/data.unit).toFixed(5)}%`;
const range = s => s.low === s.high ? percent(s.low) : `${percent(s.low)} – ${percent(s.high)}`;
const edgeText = e => `${data.names[e.a]} → ${data.names[e.b]}`;
const edgeId = i => `E${Number(i)+1}`;
let data, summary, index = 0,
  timer, version = 0,
  view = 'work';
const current = () => data.methods[$('method').value].history;
const layouts = {
  demo: {
    P: [68, 133],
    A: [261, 133],
    B: [462, 48],
    T: [679, 133]
  },
  near: {
    P: [68, 133],
    A: [368, 50],
    B: [368, 215],
    T: [679, 133]
  },
  joint: {
    P: [64, 131],
    A: [229, 52],
    B: [229, 218],
    C: [441, 133],
    T: [683, 133]
  }
};

function graph(s) {
  const places = layouts[data.key];
  const arrows = ['', 'ok', 'bad', 'focus'].map((v, i) =>
    `<marker id="a${i}" markerWidth="7" markerHeight="7" refX="6.2" refY="3.5" orient="auto"><path d="M0 0L7 3.5L0 7Z" fill="var(--${['pending','good','bad','primary'][i]})"/></marker>`
    ).join('');
  const edges = data.edges.map((e, i) => {
    const [x, y] = places[e.a], [u, v] = places[e.b];
    const dx = u - x,
      dy = v - y,
      offset = Math.min(56 / Math.abs(dx), 24 / Math.abs(dy));
    let line = `M${x+dx*offset} ${y+dy*offset}L${u-dx*offset} ${v-dy*offset}`;
    let tx = (x + u) / 2,
      ty = (y + v) / 2 - 10;
    if (data.key === 'demo' && i === 3) {
      line = 'M261 157 C261 258 679 258 679 157';
      ty = 221;
      tx = 470;
    }
    if (data.key === 'joint' && i >= 5) {
      const top = i === 5;
      line = `M285 ${y} Q630 ${top?-16:281} 670 ${top?109:157}`;
      tx = 499;
      ty = top ? 22 : 254;
    }
    const state = i === s.choice ? 'focus' : s.seen[i] === 1 ? 'ok' : s.seen[i] === 0 ? 'bad' : '';
    return `<path class="edge ${state}" d="${line}" marker-end="url(#a${['','ok','bad','focus'].indexOf(state)})"/><text class="annot ${state}" x="${tx}" y="${ty}">${edgeId(i)} · ${e.pct}%${state==='bad'?' ×':''}</text>`;
  }).join('');
  const nodes = Object.entries(places).map(([id, [x, y]]) =>
    `<rect x="${x-54}" y="${y-22}" width="108" height="44" rx="8" class="node ${id==='T'?'final':''}"/><text class="${id==='T'?'white':''}" x="${x}" y="${y+6}">${data.names[id]}</text>`
    ).join('');
  $('diagram').innerHTML =
    `<svg viewBox="0 0 748 268" role="img" aria-label="当前持股路径与核验状态"><defs>${arrows}</defs>${edges}${nodes}</svg>`;
}

function draw() {
  const list = current(),
    s = list[index],
    e = data.edges[s.choice],
    end = index === list.length - 1;
  graph(s);
  $('status').textContent = s.verdict === 'wait' && end ? '暂缓判断' : labels[s.verdict];
  $('status').className = s.verdict;
  $('bounds').textContent = range(s);
  const cap = Math.min(100, Math.ceil(Math.max(list[0].high * 100 / data.unit, data.threshold) / 10) * 10);
  $('certain').style.width = `${s.low/data.unit*10000/cap}%`;
  $('possible').style.width = `${s.high/data.unit*10000/cap}%`;
  $('marker').style.left = `${data.threshold*100/cap}%`;
  $('maxLabel').textContent = cap + '%';
  $('thresholdInfo').textContent = `筛查阈值 ${data.threshold}%`;
  $('cost').textContent = `${s.cost} / ${data.budget}`;
  $('checked').textContent = `${index} / ${data.edges.length}`;
  $('step').max = list.length - 1;
  $('step').value = index;
  $('count').textContent = `${index} / ${list.length-1} 步`;
  $('next').disabled = end;
  $('reset').disabled = index === 0 && !timer;
  $('reason').textContent = {
    yes: `已确认的持股贡献为 ${percent(s.low)}，达到 ${data.threshold}% 的筛查标准。`,
    no: `剩余路径全部有效时，持股比例也仅为 ${percent(s.high)}，低于 ${data.threshold}%。`,
    wait: `当前下界低于 ${data.threshold}%，上界仍可能达标。${end?'剩余预算不足以继续核验。':'核验结果将决定路径是否计入下界。'}`
  } [s.verdict];
  $('action').textContent = e ? `下一条  ${edgeId(s.choice)}　${edgeText(e)}　·　成本 ${e.cost}` : s.verdict ===
    'wait' ? '增加预算后可重新核验。' : `判断已确定 · 节省 ${data.edges.reduce((a,b)=>a+b.cost,0)-s.cost} 单位成本`;
  $('edgeNote').textContent = e ? '高亮行是当前策略选出的下一条证据' : '本轮核验结束';
  $('edges').innerHTML = data.edges.map((e, i) =>
    `<tr class="${s.choice===i?'highlight':''}"><td>${edgeId(i)}</td><td>${edgeText(e)}</td><td>${e.pct}%</td><td>${data.sources[e.src]}</td><td>${e.cost}</td><td class="${s.seen[i]===1?'ok':s.seen[i]===0?'bad':''}">${['失效','有效'][s.seen[i]]||'待核验'}</td></tr>`
    ).join('');
  $('routes').innerHTML = data.routes.map(([r, w]) =>
    `<div class="route"><span>${[data.names.P,...r.map(i=>data.names[data.edges[i].b])].join(' → ')}</span><b>${percent(w)} · ${r.some(i=>s.seen[i]===0)?'已排除':r.every(i=>s.seen[i])?'已确认':'待核验'}</b></div>`
    ).join('');
  $('run').textContent = timer ? '暂停' : end ? '重新核验' : index ? '继续核验' : '开始核验';
}

function compare() {
  $('compRows').innerHTML = Object.entries(data.methods).reverse().map(([key, r]) =>
    `<tr class="${key===$('method').value?'highlight':''}"><td><button class="link" data-key="${key}">${data.labels[key]}</button></td><td>${range(r)}</td><td>${r.history.slice(0,-1).map(s=>edgeId(s.choice)).join(' → ')||'无需核验'}</td><td>${r.cost}</td><td>${r.verdict==='wait'?'暂缓判断':labels[r.verdict]}</td></tr>`
    ).join('');
}

function research() {
  const b = $('ratio').value,
    set = summary[$('split').value];
  $('scope').textContent = `每张图 8 个证据快照，共 ${set.metrics.gain[b].N} 次查询。每类来源提供 5 条历史记录，暂缓判断计入分母。`;
  $('researchRows').innerHTML = Object.entries(set.metrics).sort((a, c) => c[1][b].acc - a[1][b].acc).map(([
    k, v
  ]) => {
    const r = v[b];
    return `<tr class="${k==='gain'?'strong highlight':''}"><td>${data.labels[k]}</td><td>${r.acc.toFixed(2)}% <span class="bar"><i style="width:${r.acc}%"></i></span></td><td>${r.count} / ${r.N}</td><td>${r.cost.toFixed(2)}%</td><td>${r.checks.toFixed(2)}</td><td>${r.errors}</td></tr>`;
  }).join('');
  const ci = set['ci' + b]?.mass;
  $('interval').textContent = ci ?
    `自适应校准相对累计贡献的正确判定率差值为 ${ci[0].toFixed(2)} 个百分点。按图配对重采样 2,000 次，95% 区间为 [${ci[1].toFixed(2)}, ${ci[2].toFixed(2)}]。` :
    '每个预算独立执行，成本占比的分母是所有相关边的全量核验成本。';
}

function pause() {
  clearInterval(timer);
  timer = null;
}

function selectPage(name) {
  pause();
  view = name;
  for (const el of document.querySelectorAll('nav button')) {
    el.classList.toggle('active', el.dataset.view === name);
    $(el.dataset.view).hidden = el.dataset.view !== name;
  }
  $('settings').hidden = ['research','audit'].includes(name);
  $('run').hidden = name !== 'work';
  $('export').hidden = name !== 'work';
  $('headline').textContent = {
    work: '股权穿透核验',
    compare: '核验策略对比',
    audit: '多路径复核', research: '实验结果'
  } [name];
  $('tag').textContent = name === 'audit' ? '同题对照 · 逐边失效' : name === 'research' ? '合成图谱 · 5 个随机种子' : '教学图谱 · 模拟证据';
  if (data) {
    draw();
    compare();
    if (summary) research();
  }
}
async function getJson(url) {
  const res = await fetch(url);
  const d = await res.json();
  if (!res.ok) throw new Error(d.error || '数据读取失败');
  return d;
}
async function load() {
  pause();
  const request = ++version;
  const ok = $('settings').checkValidity();
  $('run').disabled = true;
  $('export').disabled = true;
  $('issue').hidden = true;
  if (!ok) {
    $('issue').textContent = `请输入 1–100 的整数阈值和 0–${$('budget').max} 的整数预算。`;
    $('issue').hidden = false;
    return;
  }
  const params = new URLSearchParams(['case', 'invalid', 'threshold', 'budget'].map(id => [id, $(id)
    .value]));
  try {
    const result = await getJson('/api/run?' + params);
    if (request !== version) return;
    data = result;
    index = 0;
    const method = $('method').value;
    $('method').replaceChildren(...Object.entries(data.labels).reverse().map(([key, text]) => new Option(
      text, key)));
    $('method').value = method;
    $('run').disabled = false;
    $('export').disabled = false;
    selectPage(view);
  } catch (e) {
    if (request === version) {
      $('issue').hidden = false;
      $('issue').textContent = e.message;
    }
  }
}
$('case').onchange = () => {
  const max = {
    demo: 4,
    joint: 14,
    near: 6
  } [$('case').value];
  $('budget').value = $('budget').max = max;
  $('invalid').value = 0;
  load();
};
for (const key of ['budget', 'threshold']) $(key).oninput = load;
$('invalid').onchange = load;
$('method').onchange = () => {
  pause();
  index = 0;
  draw();
  compare();
};
$('settings').onsubmit = ev => {
  ev.preventDefault();
  if (view !== 'work' || !data) return;
  if (timer) {
    pause();
    draw();
    return;
  }
  if (index === current().length - 1) index = 0;
  if (current().length > 1) timer = setInterval(() => {
    index++;
    if (index === current().length - 1) pause();
    draw();
  }, 1250);
  draw();
};
$('reset').onclick = () => {
  pause();
  index = 0;
  draw();
};
$('next').onclick = () => {
  pause();
  index = Math.min(index + 1, current().length - 1);
  draw();
};
$('step').oninput = () => {
  pause();
  index = +$('step').value;
  draw();
};
for (const button of document.querySelectorAll('nav button')) button.onclick = () => selectPage(button
  .dataset.view);
$('compRows').onclick = e => {
  if (e.target.dataset.key) {
    $('method').value = e.target.dataset.key;
    index = 0;
    selectPage('work');
  }
};
$('ratio').onchange = $('split').onchange = research;
$('export').onclick = () => {
  const record = {
    case: data.key,
    names: data.names,
    edges: data.edges,
    sources: data.sources,
    unit: data.unit,
    threshold: data.threshold,
    budget: data.budget,
    scenario: $('invalid').selectedOptions[0].text,
    method: $('method').value,
    history: current().slice(0, index + 1)
  };
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify(record, null, 2)], {
    type: 'application/json'
  }));
  link.download = 'EquityTrace-' + data.key + '.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};
load();
getJson('/api/research').then(x => {
  summary = x;
  if (data) research();
}).catch(e => {
  $('issue').hidden = false;
  $('issue').textContent = e.message;
});

getJson('/api/evidence').then(record => {
  $('matchedRows').innerHTML = ['test', 'shift'].map(key => {
    const row = record.paired[key];
    const rate = (100 * row.missed / row.positive).toFixed(2);
    return `<tr><td>${key==='test'?'常规测试':'分布偏移'}</td><td>${row.n}</td><td>${row.positive}</td><td>${row.single}</td><td>${row.missed}</td><td>${rate}%</td></tr>`;
  }).join('');
  $('counterRows').innerHTML = record.counterfactual.map(r => {
    const order = r.order.map(i => `E${i}`).join(' → ');
    return `<tr><td>${r.failed?'E'+r.failed:'全部有效'}</td><td>${r.value}%</td><td>${order}</td><td>${r.low}% – ${r.high}%</td><td>${r.cost}</td></tr>`;
  }).join('');
}).catch(error => {
  $('issue').hidden = false;
  $('issue').textContent = error.message;
});
