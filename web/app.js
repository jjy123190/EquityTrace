const $ = id => document.getElementById(id);
const labels = {
  yes: '已达阈值',
  no: '低于阈值',
  wait: '待确认'
};
const percent = (x, unit = data.unit) => `${+(100*x/unit).toFixed(10)}%`;
const escapeHTML = value => String(value).replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
})[char]);
const escapeAttribute = value => escapeHTML(value).replace(/`/g, '&#96;');
const range = s => s.low === s.high ? percent(s.low) : `${percent(s.low)} – ${percent(s.high)}`;
const edgeText = e => `${data.names[e.a]} → ${data.names[e.b]}`;
const edgeId = i => `E${Number(i)+1}`;
let data, summary, budgetData, index = 0,
  timer, version = 0,
  view = 'work';
let methodNames, samples = [];
const current = () => data.methods[$('method').value].history;
const layouts = {
  unicom: {P: [65, 136], A: [275, 41], B: [482, 106], C: [370, 224], T: [683, 136]},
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
const compactLayouts = {
  unicom: {P: [170, 30], A: [60, 142], B: [97, 258], C: [280, 160], T: [170, 380]},
  demo: {P: [64, 30], A: [64, 145], B: [276, 145], T: [170, 267]},
  near: {P: [170, 30], A: [64, 145], B: [276, 145], T: [170, 267]},
  joint: {P: [170, 30], A: [64, 142], B: [276, 142], C: [170, 254], T: [170, 366]}
};

function graph(s) {
  $('diagram').classList.toggle('imported', data.key === 'custom');
  $('diagramTitle').textContent = data.key === 'custom' ? '持股路径与证据编号' : '持股关系图';
  if (data.key === 'custom') {
    $('diagram').replaceChildren();
    for (const [route] of data.routes) {
      const line = document.createElement('div');
      line.append(data.names.P);
      for (const i of route) {
        const edge = data.edges[i];
        const tag = document.createElement('strong');
        tag.className = i === s.choice ? 'focus' : ['bad', 'ok'][s.seen[i]] || '';
        tag.textContent = `${edgeId(i)} · ${edge.pct}% →`;
        line.append(tag, data.names[edge.b]);
      }
      $('diagram').append(line);
    }
    return;
  }
  const compact = $('diagram').clientWidth < 550;
  const places = (compact ? compactLayouts : layouts)[data.disclosure ? 'unicom' : data.key];
  const box = compact ? `0 0 340 ${places.T[1] + 30}` : '0 0 748 268';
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
    if (compact && dx === 0) {
      tx += 48;
      ty += 14;
    }
    if (!compact && data.key === 'demo' && i === 3) {
      line = 'M261 157 C261 258 679 258 679 157';
      ty = 221;
      tx = 470;
    }
    if (data.disclosure && compact) {
      [tx, ty] = [[70, 79], [53, 209], [168, 187], [104, 323], [272, 93], [267, 278]][i];
    }
    if (data.disclosure && !compact && i === 2) ty += 31;
    if (data.key === 'joint' && i >= 5) {
      if (compact) {
        line = `M${x} 166 Q${i === 5 ? 15 : 325} 366 ${i === 5 ? 114 : 226} 366`;
        tx = i === 5 ? 45 : 295;
        ty = 271;
      } else {
        line = `M285 ${y} Q630 ${i === 5 ? -16 : 281} 670 ${i === 5 ? 109 : 157}`;
        tx = 499;
        ty = i === 5 ? 22 : 254;
      }
    }
    const state = i === s.choice ? 'focus' : s.seen[i] === 1 ? 'ok' : s.seen[i] === 0 ? 'bad' : '';
    return `<path class="edge ${state}" d="${line}" marker-end="url(#a${['','ok','bad','focus'].indexOf(state)})"/><text class="annot ${state}" x="${tx}" y="${ty}">${edgeId(i)} · ${e.pct}%${state==='bad'?' ×':''}</text>`;
  }).join('');
  const nodes = Object.entries(places).map(([id, [x, y]]) =>
    `<rect x="${x-54}" y="${y-22}" width="108" height="44" rx="8" class="node ${id==='T'?'final':''}"/><text class="${id==='T'?'white':''}" x="${x}" y="${y+6}">${data.names[id]}</text>`
    ).join('');
  $('diagram').innerHTML =
    `<svg viewBox="${box}" role="img" aria-label="当前持股路径与核验状态"><defs>${arrows}</defs>${edges}${nodes}</svg>`;
}

let diagramWidth = 0;
new ResizeObserver(([entry]) => {
  const width = entry.contentRect.width;
  if (width && width !== diagramWidth && data && view === 'work') {
    diagramWidth = width;
    graph(current()[index]);
  }
}).observe($('diagram'));

function draw() {
  const list = current(),
    s = list[index],
    e = data.edges[s.choice],
    end = index === list.length - 1;
  graph(s);
  $('status').textContent = s.verdict === 'wait' && end ? '暂缓判断' : labels[s.verdict];
  $('status').className = s.verdict;
  $('bounds').textContent = range(s);
  $('bounds').classList.toggle('long', range(s).length > 16);
  const cap = Math.min(100, Math.ceil(Math.max(list[0].high * 100 / data.unit, data.threshold) / 10) * 10);
  $('certain').style.width = `${s.low/data.unit*10000/cap}%`;
  $('possible').style.width = `${s.high/data.unit*10000/cap}%`;
  $('marker').style.left = `${data.threshold*100/cap}%`;
  $('maxLabel').textContent = cap + '%';
  $('thresholdInfo').textContent = `筛查阈值 ${data.threshold}%`;
  $('cost').textContent = `${s.cost} / ${data.budget}`;
  $('checked').textContent = `${index} / ${data.edges.length}`;
  $('step').max = list.length - 1;
  $('step').disabled = list.length === 1;
  $('step').value = index;
  $('count').textContent = `${index} / ${list.length-1} 步`;
  $('next').disabled = end;
  $('reset').disabled = index === 0 && !timer;
  $('reason').textContent = {
    yes: `已确认的持股贡献为 ${percent(s.low)}，达到 ${data.threshold}% 的筛查标准。`,
    no: `已列路径和候选图外预留全部取上限后，持股比例仍仅为 ${percent(s.high)}，低于 ${data.threshold}%。`,
    wait: `当前下界为 ${percent(s.low)}，上界为 ${percent(s.high)}。${data.unmodeled_percent ? `候选图外最多预留 ${data.unmodeled_percent}%。` : ''}${end?'剩余预算不足以继续核验。':'核验结果将决定路径是否计入下界。'}`
  } [s.verdict];
  $('action').textContent = e ? `下一条  ${edgeId(s.choice)}　${edgeText(e)}　·　成本 ${e.cost}` : s.verdict ===
    'wait' ? '增加预算后可重新核验。' : `判断已确定 · 节省 ${data.edges.reduce((a,b)=>a+b.cost,0)-s.cost} 单位成本`;
  if (s.pass_low !== undefined) {
    $('reason').textContent = `核验 ${edgeId(s.choice)}：若有效，下界为 ${percent(s.pass_low)}；若失效，上界为 ${percent(s.fail_high)}。`;
  }
  if (s.reachable_low !== undefined) {
    $('reason').textContent = `在剩余预算内，下界至多为 ${percent(s.reachable_low)}，上界至少为 ${percent(s.unavoidable_high)}。两种方向都无法判定。`;
    $('action').textContent = `提前暂缓 · 剩余 ${data.budget - s.cost} 单位预算`;
  } else if (end && s.verdict === 'wait' && data.unmodeled_percent && !data.routes.some(([route]) =>
    route.every(i => s.seen[i] !== 0) && route.some(i => s.seen[i] === undefined))) {
    $('reason').textContent = '图内路径均已确定，图外预留仍使权益区间跨越阈值。';
    $('action').textContent = '请核实候选关系的覆盖范围。';
  }
  if (s.widening_bound !== undefined) {
    const widening = +(100 * s.widening_bound / data.unit).toFixed(10);
    const bound = `此时早停，区间最多额外加宽 ${widening} 个百分点`;
    if (end) $('reason').textContent += `${bound}。`;
    else $('reason').textContent = `${bound}，超过设定的 ${data.max_widening_pp} 个百分点，继续核验以缩小区间。`;
  }
  $('edgeNote').textContent = e ? '高亮行是当前策略选出的下一条证据' : '本轮核验结束';
  $('edges').innerHTML = data.edges.map((e, i) =>
    `<tr class="${s.choice===i?'highlight':''}"><td>${edgeId(i)}</td><td>${escapeHTML(edgeText(e))}</td><td>${e.pct}%</td><td>${data.sources[e.src]}</td><td>${e.cost}</td><td class="${s.seen[i]===1?'ok':s.seen[i]===0?'bad':''}">${['失效','有效'][s.seen[i]]||'待核验'}</td></tr>`
    ).join('');
  $('routes').innerHTML = data.routes.map(([r, w]) =>
    `<div class="route"><span>${escapeHTML([data.names.P,...r.map(i=>data.names[data.edges[i].b])].join(' → '))}</span><b>${percent(w)} · ${r.some(i=>s.seen[i]===0)?'已排除':r.every(i=>s.seen[i])?'已确认':'待核验'}</b></div>`
    ).join('');
  $('run').disabled = list.length === 1;
  if (list.length === 1) {
    $('run').textContent = s.verdict === 'wait' ? '暂缓判断' : '无需核验';
  } else {
    $('run').textContent = timer ? '暂停' : end ? '重新核验' : index ? '继续核验' : '开始核验';
  }
}

function compare() {
  $('compRows').innerHTML = Object.entries(data.methods).reverse().map(([key, r]) => {
    const checked = r.history.slice(0, -1).map(s => edgeId(s.choice)).join(' → ');
    const stopped = r.history[0].reachable_low !== undefined;
    const empty = stopped ? '提前暂缓' : r.verdict === 'wait' ? '无可查记录' : '无需核验';
    return `<tr class="${key === $('method').value ? 'highlight' : ''}">
      <td><button class="link" data-key="${key}">${data.labels[key]}</button></td>
      <td>${range(r)}</td><td>${checked || empty}</td><td>${r.cost}</td>
      <td>${r.verdict === 'wait' ? '暂缓判断' : labels[r.verdict]}</td></tr>`;
  }).join('');
}

function research() {
  if (!summary || !methodNames) return;
  const b = $('ratio').value,
    set = summary[$('split').value];
  $('scope').textContent = `每张图 8 个证据快照，共 ${set.metrics.gain[b].N} 次查询。每类来源提供 5 条历史记录，暂缓判断计入分母。`;
  $('researchRows').innerHTML = Object.entries(set.metrics).sort((a, c) => c[1][b].acc - a[1][b].acc).map(([
    k, v
  ]) => {
    const r = v[b];
    return `<tr class="${k==='gain'?'strong highlight':''}"><td>${methodNames[k]}</td><td>${r.acc.toFixed(2)}% <span class="bar"><i style="width:${r.acc}%"></i></span></td><td>${r.count} / ${r.N}</td><td>${r.cost.toFixed(2)}%</td><td>${r.checks.toFixed(2)}</td><td>${r.errors}</td></tr>`;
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
  if (view === 'replication' && name !== view) pauseTiming();
  view = name;
  const interactive = name === 'work' || name === 'compare';
  for (const el of document.querySelectorAll('nav button')) {
    const active = el.dataset.view === name;
    el.classList.toggle('active', active);
    if (active) el.setAttribute('aria-current', 'page');
    else el.removeAttribute('aria-current');
    $(el.dataset.view).hidden = !active || (interactive && !data);
  }
  $('settings').hidden = !interactive;
  $('scopeHelp').hidden = !interactive;
  $('issue').hidden = !interactive || !$('issue').textContent.trim();
  $('run').hidden = name !== 'work';
  $('export').hidden = name !== 'work';
  $('headline').textContent = {
    work: '股权穿透核验',
    compare: '核验策略对比',
    audit: '多路径复核', research: '实验结果', budgetReview: '预算分析', replication: '选边复测',
    publicEvidence: '公开证据检索'
  } [name];
  $('tag').textContent = {
    audit: '同题对照 · 逐边失效',
    research: '合成图谱 · 5 个随机种子',
    budgetReview: '论文表 2 · 预算曲线',
    replication: '筛查阈值 25% · 按图配对复测',
    publicEvidence: '官方年报 · 离线索引 · 来源可追溯'
  }[name] || '教学图谱 · 模拟证据';
  if (interactive && data?.key === 'custom') $('tag').textContent = '本地 CSV · 模拟核验';
  $('sourceNote').hidden = !interactive || !data?.disclosure;
  if (interactive && data?.disclosure) {
    const ref = data.disclosure;
    const scenario = $('invalid').value === '1' ? '模拟 E4 失效' : '按披露比例复算';
    $('tag').textContent = `${ref.year} 年末 · ${scenario}`;
    $('sourceNote').innerHTML = `<a href="${ref.local}" target="_blank" rel="noopener">联通香港 ${ref.year} 年报第 ${ref.page} 页</a> · 三条路径涉及六条记录，其中两条路径共用 E4。每条记录计 1 个模拟成本单位。<a href="${ref.url}" target="_blank" rel="noopener">官网原图 ↗</a>`;
  }
  if (data && interactive) {
    if (name === 'work') draw();
    else compare();
  }
  if (name === 'research') research();
  if (name === 'budgetReview' && budgetData) drawBudget();
  if (name === 'replication') loadReplication();
  if (name === 'publicEvidence') {
    $('evidenceQuery').focus({preventScroll:true});
    if (!$('publicEvidenceStatus').textContent && $('evidenceQuery').value.trim()) {
      searchPublicEvidence($('evidenceQuery').value.trim());
    }
  }
}
async function getJson(url, options) {
  const res = await fetch(url, options);
  const d = await res.json();
  if (!res.ok) throw new Error(d.error || '数据读取失败');
  return d;
}

let evidenceVersion = 0;
function renderPublicEvidence(payload, request) {
  const results = $('publicEvidenceResults');
  const audit = $('publicEvidenceAudit');
  audit.hidden = true;
  audit.replaceChildren();
  results.replaceChildren();
  if (payload.answer_status === 'insufficient_evidence') {
    $('publicEvidenceStatus').textContent = '证据不足，暂缓判断。';
    audit.hidden = false;
    audit.className = 'abstention-card';
    audit.innerHTML = '<strong>请核对报告年份和持股方向</strong><p>现有证据无法支持这项查询。可依次写出年份、股东名称、被投资企业和所需的权益比例。</p>';
    return;
  }

  const first = payload.results[0];
  $('publicEvidenceStatus').textContent = `检索到 ${payload.results.length} 条披露。首条证据来自 ${first.year} 年报第 ${first.pdf_page} 页，原件哈希与摘录均已核对。`;
  for (const item of payload.results) {
    const card = document.createElement('article');
    card.className = 'evidence-card';
    const heading = document.createElement('div');
    heading.className = 'row';
    heading.innerHTML = `<h2>${escapeHTML(item.title)}</h2><span class="evidence-score">匹配分 ${item.score.toFixed(3)}</span>`;
    card.append(heading);

    const snippet = document.createElement('blockquote');
    snippet.textContent = item.snippet;
    card.append(snippet);

    const source = document.createElement('p');
    source.className = 'description evidence-source';
    source.innerHTML = `年报 ${item.year} · PDF 第 ${item.pdf_page} 页 · SHA-256 <code>${escapeHTML(item.sha256)}</code> · <a href="/sources/${item.year}.pdf#page=${item.pdf_page}" target="_blank" rel="noopener noreferrer">查看本地存档</a> · <a href="${escapeAttribute(item.url)}#page=${item.pdf_page}" target="_blank" rel="noopener noreferrer">访问官方来源</a>`;
    card.append(source);

    const table = document.createElement('div');
    table.className = 'scroll evidence-table';
    const body = item.facts.map(fact => `<tr><td>${escapeHTML(fact.subject)}</td><td>${escapeHTML(fact.relation)}</td><td>${escapeHTML(fact.object)}</td><td><strong>${escapeHTML(fact.value)}${escapeHTML(fact.unit)}</strong></td><td>${escapeHTML(fact.as_of)}</td><td>${escapeHTML(fact.kind === 'derived' ? `算术派生 · ${fact.formula}` : '年报披露')}</td></tr>`).join('');
    table.innerHTML = `<table><thead><tr><th>主体</th><th>关系</th><th>对象</th><th>比例</th><th>时点</th><th>数值性质</th></tr></thead><tbody>${body}</tbody></table>`;
    card.append(table);

    const derivedFacts = item.facts.filter(fact => fact.kind === 'derived' && fact.sources?.length > 0);
    for (const fact of derivedFacts) {
      const derivation = document.createElement('p');
      derivation.className = 'description evidence-derivation';
      derivation.textContent = `该派生值按 ${fact.formula} 重算，输入来源为 ${fact.sources.map(source => `${source.title}，PDF 第 ${source.pdf_page} 页`).join('；')}。`;
      card.append(derivation);
    }

    const qualifier = document.createElement('p');
    qualifier.className = 'description';
    qualifier.textContent = item.facts.map(fact => fact.qualifier).filter(Boolean).join(' ');
    card.append(qualifier);
    results.append(card);
  }
  getJson('/api/public-evidence/audit').then(report => {
    if (request !== evidenceVersion) return;
    audit.hidden = false;
    audit.className = 'audit-strip';
    audit.textContent = `八条定向查询 Hit@1 ${report.hit_at_1.toFixed(2)} · 双语挑战 ${report.challenge_answer_relevant_top1}/${report.challenge_query_count} 条首位相关命中 · 范围外拒答 ${report.unrelated_queries_abstained}/${report.unrelated_query_count} · 派生算式 ${report.numeric_cases_passed}/${report.numeric_cases} 通过`;
  }).catch(() => {});
}

async function searchPublicEvidence(query) {
  const request = ++evidenceVersion;
  $('publicEvidenceResults').replaceChildren();
  $('publicEvidenceAudit').hidden = true;
  $('publicEvidenceError').hidden = true;
  $('publicEvidenceStatus').textContent = '正在检索本地证据索引…';
  const params = new URLSearchParams({q: query, top_k: $('evidenceTopK').value});
  try {
    const payload = await getJson('/api/public-evidence?' + params);
    if (request === evidenceVersion) renderPublicEvidence(payload, request);
  } catch (error) {
    if (request !== evidenceVersion) return;
    $('publicEvidenceStatus').textContent = '';
    $('publicEvidenceError').textContent = error.message;
    $('publicEvidenceError').hidden = false;
  }
}

for (const button of $('evidenceExamples').querySelectorAll('button')) {
  button.onclick = () => {
    $('evidenceQuery').value = button.dataset.query;
    searchPublicEvidence(button.dataset.query);
  };
}
$('evidenceQuery').oninput = () => {
  evidenceVersion++;
  $('publicEvidenceStatus').textContent = '';
  $('publicEvidenceResults').replaceChildren();
  $('publicEvidenceAudit').hidden = $('publicEvidenceError').hidden = true;
};

$('evidenceSearch').addEventListener('submit', event => {
  event.preventDefault();
  const query = $('evidenceQuery').value.trim();
  if (query) searchPublicEvidence(query);
});

$('evidenceTopK').addEventListener('change', () => {
  const query = $('evidenceQuery').value.trim();
  if (query && view === 'publicEvidence') searchPublicEvidence(query);
});
let customCase;
function requestImport(payload) {
  return getJson('/api/import', {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
  });
}

$('importFile').onchange = async () => {
  const file = $('importFile').files[0];
  if (!file) return;
  try {
    if (file.size > 65536) throw new Error('请使用小于 64 KB 的 CSV 文件。');
    const bytes = await file.arrayBuffer();
    $('importText').value = new TextDecoder('utf-8', {fatal:true}).decode(bytes);
    $('importError').textContent = '';
  } catch (err) {
    $('importText').value = '';
    $('importError').textContent = err instanceof TypeError ? '请将 CSV 文件另存为 UTF-8 编码。' : err.message;
  }
};
$('importForm').onsubmit = async event => {
  event.preventDefault();
  const payload = {csv: $('importText').value, start: $('importStart').value.trim(), target: $('importTarget').value.trim()};
  const previous = version;
  $('applyImport').disabled = true;
  $('importError').textContent = '';
  try {
    const result = await requestImport({...payload, threshold: $('threshold').value,
      unmodeled: $('unmodeled').value, max_widening_pp: $('widthLimit').value});
    if (previous !== version) return;
    customCase = payload;
    let option = $('case').querySelector('[value="custom"]');
    if (!option) {
      option = new Option('', 'custom');
      $('case').add(option);
      $('invalid').add(new Option('按导入状态', 'custom'));
    }
    option.text = `${payload.start} → ${payload.target}`;
    $('case').value = 'custom';
    $('importPanel').open = false;
    setCase(result);
  } catch (err) {
    $('importError').textContent = err.message;
  } finally {
    $('applyImport').disabled = false;
  }
};

async function load(imported) {
  pause();
  const request = ++version;
  const ok = $('settings').checkValidity();
  data = null;
  $('method').disabled = true;
  $('run').disabled = true;
  $('export').disabled = true;
  $('issue').textContent = ok ? '' : `请输入有效阈值、预算和0%至100%的候选图外上限。`;
  selectPage(view);
  if (!ok) return;
  const params = new URLSearchParams({case: $('case').value, invalid: $('invalid').value,
    threshold: $('threshold').valueAsNumber, budget: $('budget').valueAsNumber,
    unmodeled: $('unmodeled').valueAsNumber, max_widening_pp: $('widthLimit').value});
  try {
    const result = imported || await ($('case').value === 'custom'
      ? requestImport({...customCase, ...Object.fromEntries(params)}) : getJson('/api/run?' + params));
    if (request !== version) return;
    data = result;
    methodNames = data.labels;
    index = 0;
    const method = $('method').value;
    $('method').replaceChildren(...Object.entries(data.labels).reverse().map(([key, text]) => new Option(
      text, key)));
    $('method').value = method;
    $('method').disabled = false;
    $('export').disabled = false;
    selectPage(view);
  } catch (e) {
    if (request === version) {
      $('issue').textContent = e.message;
      selectPage(view);
    }
  }
}
let reportSelected = $('case').value.startsWith('unicom');
function setCase(imported) {
  const custom = $('case').value === 'custom';
  const max = {
    demo: 4,
    joint: 14,
    near: 6,
    unicom2024: 6,
    unicom2025: 6,
    custom: imported?.budget ?? Number($('case').dataset.full)
  } [$('case').value];
  if (imported) $('case').dataset.full = max;
  const isReport = $('case').value.startsWith('unicom');
  if (!custom && isReport !== reportSelected) $('threshold').value = isReport ? 50 : 25;
  reportSelected = isReport;
  $('budget').value = $('budget').max = max;
  $('invalid').disabled = custom;
  $('invalid').value = custom ? 'custom' : '0';
  const option = $('invalid').querySelector('[value="custom"]');
  if (option) option.hidden = !custom;
  load(imported);
}
$('case').onchange = () => setCase();
for (const key of ['budget', 'threshold', 'unmodeled']) $(key).oninput = () => load();
$('invalid').onchange = () => load();
$('widthLimit').onchange = () => load();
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
    disclosure: data.disclosure,
    names: data.names,
    edges: data.edges,
    sources: data.sources,
    unit: data.unit,
    threshold: data.threshold,
    budget: data.budget,
    unmodeled_percent: data.unmodeled_percent,
    max_widening_pp: data.max_widening_pp,
    scenario: $('invalid').selectedOptions[0].text,
    method: $('method').value,
    history: current().slice(0, index + 1)
  };
  downloadJson(record, 'EquityTrace-' + data.key + '.json');
};
function downloadJson(record, filename) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify(record, null, 2)], {
    type: 'application/json'
  }));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
load();
getJson('/api/finqa').then(report => {
  $('finqaSummary').textContent = `FinQA 开发集的 ${report.questions} 道纯文本证据题，按页检索。首位命中 ${report.hit1} 题，前三位命中 ${report.hit3} 题，前三位包含所需全部证据的有 ${report.full3} 题。`;
  $('externalEval').hidden = false;
}).catch(() => { $('externalEval').hidden = true; });
getJson('/api/research').then(x => {
  summary = x;
  research();
}).catch(e => {
  $('researchError').hidden = false;
  $('researchError').textContent = e.message;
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
  $('auditError').hidden = false;
  $('auditError').textContent = error.message;
});

function auditPercent(value) {
  return `${Number((100 * value / budgetData.unit).toFixed(10))}%`;
}

function showReplay() {
  const pair = budgetData.replays[$('replayId').value];
  const extra = Number($('extra').value);
  const adjacent = $('budgetBase').value === 'previous';
  const original = pair[adjacent ? extra - 1 : 0], raised = pair[extra];
  const first = raised.steps.findIndex((step, i) => step.edge !== original.steps[i]?.edge);
  $('originalBudget').textContent = `${adjacent ? '上一档' : '原预算'} ${original.budget}`;
  $('raisedBudget').textContent = `${adjacent ? '当前档' : '追加后'} ${raised.budget}`;
  const before = original.steps[first], after = raised.steps[first];
  const spent = raised.steps[first - 1]?.cost || 0;
  const change = before ? `策略从 E${before.edge} 改查 E${after.edge}` : `上一档已停止，当前档继续核验 E${after.edge}`;
  $('turningPoint').textContent = `第 ${first + 1} 步，${change}。` +
    `此时剩余 ${raised.budget - spent} 个单位，核验 E${after.edge} 花费 ${after.cost - spent} 个单位。`;
  const result = run => `${run.verdict === 'wait' ? '暂缓判断' : labels[run.verdict]} · ` +
    `[${auditPercent(run.low)}, ${auditPercent(run.high)}]`;
  $('originalResult').textContent = result(original);
  $('raisedResult').textContent = result(raised);
  $('replaySteps').replaceChildren();
  for (let i = 0; i < Math.max(original.steps.length, raised.steps.length); i++) {
    const row = $('replaySteps').insertRow();
    row.classList.toggle('highlight', i === first);
    row.insertCell().textContent = i + 1;
    for (const run of [original, raised]) {
      const step = run.steps[i];
      row.insertCell().textContent = step
        ? `E${step.edge} ${step.valid ? '有效' : '失效'} · 累计 ${step.cost}` : '已停止';
    }
  }
}

function updateReplay(point, adjacent) {
  const lost = adjacent ? point.prev_lost_ids : point.lost_ids;
  const gained = adjacent ? point.prev_gained_ids : [];
  const count = lost.length + gained.length;
  $('replay').hidden = count === 0;
  if (!count) return;
  $('replayTitle').textContent = adjacent
    ? `查看与上一档相比结论发生变化的 ${count} 个快照`
    : `查看 ${count} 个由判定转为暂缓的快照`;
  const selected = $('replay').open ? $('replayId').value : 'test-461-22-4';
  const options = [...lost, ...gained].map(id => {
    const change = lost.includes(id) ? '转为暂缓' : '新增判定';
    return new Option(adjacent ? `${change} · ${id}` : id, id, false, id === selected);
  });
  $('replayId').replaceChildren(...options);
  showReplay();
}

function drawBudget() {
  const points = budgetData.curve;
  const point = points[Number($('extra').value)];
  $('budgetBase').disabled = point.extra === 0;
  const adjacent = point.extra > 0 && $('budgetBase').value === 'previous';
  const from = adjacent ? points[point.extra - 1] : points[0];
  const gained = adjacent ? point.prev_gained : point.gained;
  const lost = adjacent ? point.prev_lost : point.lost;
  const net = point.online - from.online;
  const delta = net === 0 ? '判定总数持平' : `${net > 0 ? '净增' : '净减'} ${Math.abs(net)} 次`;
  const baseLabel = adjacent ? `上一档（+${from.extra}）` : '原预算';
  $('extraLabel').textContent = `+${point.extra} 单位`;
  $('onlineCount').textContent = `${point.online} / 1,000`;
  $('upperCount').textContent = `${point.ceiling} 次`;
  $('roomCount').textContent = `${point.ceiling - point.online} 次`;
  $('deltaText').textContent = point.extra === 0
    ? `按原预算运行，仍有 ${1000 - point.online} 个快照暂缓判断。`
    : `相对${baseLabel}，新增 ${gained} 次判定，${lost} 次转为暂缓，${delta}。`;
  $('curveNote').textContent = lost
    ? '更高的预算让部分高成本记录提前入选，可能挤占其他关键记录的费用。'
    : '在线核验需要逐条付费才能知道记录是否有效。两条曲线的差距反映了寻找充分证据的难度。';
  updateReplay(point, adjacent);
  drawCurve();
}

function drawCurve() {
  const points = budgetData.curve;
  const point = points[Number($('extra').value)];
  const canvas = $('curve');
  const {width, height} = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext('2d');
  ctx.scale(scale, scale);
  const theme = getComputedStyle(canvas);
  const color = name => theme.getPropertyValue('--' + name).trim();
  const x = k => 43 + (width - 57) * k / (points.length - 1);
  const y = n => 14 + (height - 44) * (1000 - n) / 300;
  ctx.font = '12px system-ui';
  ctx.textAlign = 'right';
  ctx.fillStyle = color('muted');
  ctx.strokeStyle = color('line');
  for (const n of [700, 800, 900, 1000]) {
    ctx.fillText(n, 35, y(n) + 4);
    ctx.beginPath();
    ctx.moveTo(x(0), y(n));
    ctx.lineTo(x(points.length - 1), y(n));
    ctx.stroke();
  }
  ctx.textAlign = 'center';
  for (const k of [0, 10, 20, 30, 40, points.length - 1]) {
    ctx.fillText(k, x(k), height - 8);
  }
  ctx.strokeStyle = color('pending');
  ctx.beginPath();
  ctx.moveTo(x(point.extra), y(700));
  ctx.lineTo(x(point.extra), y(1000));
  ctx.stroke();
  for (const key of ['ceiling', 'online']) {
    ctx.strokeStyle = color(key === 'online' ? 'primary' : 'good');
    ctx.lineWidth = 2.4;
    ctx.lineJoin = 'round';
    ctx.setLineDash(key === 'online' ? [] : [6, 4]);
    ctx.beginPath();
    for (const p of points) ctx.lineTo(x(p.extra), y(p[key]));
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(x(point.extra), y(point[key]), 4.5, 0, 2 * Math.PI);
    ctx.fillStyle = ctx.strokeStyle;
    ctx.fill();
  }
}

function showSample() {
  const i = $('sampleId').selectedIndex;
  const row = samples[i];
  $('sampleId').disabled = !row;
  $('prevSample').disabled = i <= 0;
  $('nextSample').disabled = i + 1 >= samples.length;
  $('sampleCount').textContent = row ? `第 ${i + 1} / ${samples.length} 题` : '0 题';
  if (!row) {
    $('sampleInfo').textContent = '所选条件下没有暂缓记录。可切换路径类型或暂缓原因查看其他快照。';
    return;
  }
  const outcome = categoryLabels[row.category];
  const evidence = row.edge_ids_1based.split(' ').join('、');
  const methods = row.other_deciding_methods.join('、');
  const reason = row.gap ? `预算至少还差 ${row.gap} 个单位` : '原预算内可判定';
  const other = methods ? `主实验中已判定的策略有${methods}。` : '原预算下，主实验的 11 种策略均暂缓。';
  const bound = row.positive ? `下界达到 ${auditPercent(row.low)} ≥ 25%` : `上界降至 ${auditPercent(row.high)} < 25%`;
  const lines = [
    `原预算 ${row.budget}，自适应校准最终区间为 [${auditPercent(row.gain_low)}, ${auditPercent(row.gain_high)}]。全量核验得到 ${auditPercent(row.truth)}，${outcome}。`,
    `核验 ${evidence} 后，${bound}。最低证据成本为 ${row.min_cost}，${reason}。`,
    other
  ];
  $('sampleInfo').replaceChildren(...lines.map(text => {
    const p = document.createElement('p');
    p.textContent = text;
    return p;
  }));
}

function filterSamples() {
  const cause = $('cause').value;
  const category = $('category').value;
  samples = budgetData.rows.filter(row => row.split === $('sampleSplit').value &&
    (category === 'all' || row.category === category) &&
    (cause === 'all' || row.feasible === Number(cause)));
  const selected = $('sampleId').value || 'test-227-17-1';
  $('sampleId').replaceChildren(...samples.map(row => new Option(row.id, row.id, false, row.id === selected)));
  showSample();
}

const categoryLabels = {single: '单径达标', multi: '多径达标', negative: '未达标'};
for (const [key, label] of Object.entries(categoryLabels)) {
  $('category').add(new Option(label, key));
}
$('sampleSplit').onchange = $('category').onchange = $('cause').onchange = filterSamples;
$('replayId').onchange = showReplay;
$('sampleId').onchange = showSample;
$('prevSample').onclick = () => { $('sampleId').selectedIndex--; showSample(); };
$('nextSample').onclick = () => { $('sampleId').selectedIndex++; showSample(); };
$('extra').oninput = drawBudget;
$('budgetBase').onchange = drawBudget;
new ResizeObserver(() => {
  if (view === 'budgetReview' && budgetData) drawCurve();
}).observe($('curve'));

getJson('/api/budget').then(report => {
  budgetData = report;
  $('extra').max = report.curve.length - 1;
  $('budgetBase').hidden = !('prev_gained' in report.curve[0]);
  for (const [split, label] of [['test', '常规测试'], ['shift', '分布偏移']]) {
    for (const [category, title] of Object.entries(categoryLabels)) {
      const total = report.totals[`${split}_${category}`] ?? 0;
      const rows = report.rows.filter(r => r.split === split && r.category === category);
      const possible = rows.filter(r => r.feasible).length;
      const resolved = rows.filter(r => r.other_deciding_methods.length).length;
      const tr = $('budgetRows').insertRow();
      for (const value of [label, title, total, total - rows.length, rows.length - possible, possible, resolved]) {
        tr.insertCell().textContent = value;
      }
    }
  }
  $('budgetContent').hidden = false;
  filterSamples();
  if (view === 'budgetReview') drawBudget();
}).catch(error => {
  $('budgetError').hidden = false;
  $('budgetError').textContent = error.message;
});

let replication, fetchingReplication = false;

function showPolicies() {
  const sample = replication.comparison[$('policySet').value];
  const {methods, n, saved, earlier_stops, width_increase_pp} = sample;
  const format = number => number.toLocaleString('en-US');
  const ratio = 100 * saved / methods.decisive.cost;
  $('policySummary').textContent = `共 ${format(n)} 个快照，保留全部 ${format(methods.decisive.decided)} 次双向必判结果。${earlier_stops} 次提前暂缓，节省 ${format(saved)} 个成本单位（${ratio.toFixed(2)}%）。`;
  if ($('policySet').value === 'fresh') {
    const {all, deferred} = replication.filing_costs.fresh;
    $('policySummary').textContent = `共 ${format(n)} 个快照，保留全部 ${format(methods.gain.decided)} 次判定。完整方法比自适应校准节省 ${all.vs_gain.toFixed(2)}%。在双向必判基础上加早停，${earlier_stops} 次提前暂缓，总支出下降 ${ratio.toFixed(2)}%，其中 ${deferred.n} 次暂缓的支出下降 ${deferred.vs_decisive.toFixed(2)}%。`;
  }
  $('policyRows').replaceChildren();
  for (const [key, value] of Object.entries(methods)) {
    const row = $('policyRows').insertRow();
    row.classList.toggle('highlight', key === 'guarded');
    const change = key === 'gain' ? ['—', '—'] : [value.added, value.lost];
    for (const text of [replication.labels[key], format(value.decided), `${(100 * value.decided / n).toFixed(2)}%`, ...change, format(value.cost)]) {
      row.insertCell().textContent = text;
    }
  }
  $('policyTradeoff').textContent = `新增和转缓均相对自适应校准。相对双向必判优先，早停后最终区间平均加宽 ${width_increase_pp.toFixed(2)} 个百分点。每题平均节约 ${sample.mean_saving.toFixed(3)} 个单位，按图配对重采样的 95% 区间为 [${sample.saving_ci95.map(x => x.toFixed(3)).join(', ')}]。`;
  const f = sample.factorial;
  $('factorial').textContent = `两条规则的配对消融　沿用自适应校准，早停省 ${format(f.stopping_without_priority)} 个单位。优先核验双向必判记录时，早停省 ${format(f.stopping_with_priority)} 个单位。两者相差 ${f.interaction} 个单位。启用早停后再调整顺序，额外节省 ${f.priority_with_stopping} 个单位，新增 ${methods.guarded.added} 次判定。`;
}
$('policySet').onchange = showPolicies;

function showSensitivity() {
  const body = $('sensitivityRows');
  body.replaceChildren();
  for (const point of replication.sensitivity) {
    const row = body.insertRow();
    row.classList.toggle('highlight', point.budget_percent === 25);
    row.insertCell().textContent = `${point.budget_percent}%`;
    for (const value of [point.decided, point.stopped, point.decisive_cost, point.basic_cost, point.guarded_cost]) {
      row.insertCell().textContent = value.toLocaleString('en-US');
    }
    row.insertCell().textContent = `${point.saved_percent.toFixed(2)}%`;
    row.insertCell().textContent = point.width_increase_pp.toFixed(2);
  }
}

function showAblation() {
  const point = replication.sensitivity[$('ablationBudget').selectedIndex];
  const extra = point.knapsack_saved;
  const interval = point.knapsack_mean_ci95.map(x => x.toFixed(3)).join(', ');
  $('ablationDetail').textContent = `基础早停省下 ${point.decisive_cost - point.basic_cost} 个单位。加入分数背包后，${point.knapsack_affected} 个快照进一步减少支出，共多省 ${extra} 个单位。每题增量节省的 95% 配对区间为 [${interval}]。`;
}

function showWidthLimits() {
  const batch = replication.tradeoff[$('widthBatch').value];
  $('widthSummary').textContent = `${batch.n.toLocaleString('en-US')} 个快照均保留原结论，含 ${batch.decided.toLocaleString('en-US')} 次判定。节省比例以同序无早停的 ${batch.baseline.toLocaleString('en-US')} 个成本单位为分母。`;
  const body = $('widthRows');
  body.replaceChildren();
  for (const point of batch.limits) {
    const row = body.insertRow();
    row.insertCell().textContent = point.limit_pp === 100 ? '不限' : `${point.limit_pp} 个百分点`;
    row.insertCell().textContent = point.saved.toLocaleString('en-US');
    row.insertCell().textContent = `${point.saved_percent.toFixed(2)}%`;
    row.insertCell().textContent = point.stopped.toLocaleString('en-US');
    row.insertCell().textContent = point.max_pp.toFixed(2);
  }
}

$('widthBatch').onchange = showWidthLimits;

function selectedFilingGroup(groups) {
  const threshold = Number($('filingThreshold').value);
  return groups.find(group => group.threshold === threshold && group.pricing === $('filingPricing').value);
}

function showStress() {
  const {groups, total} = replication.filing_costs.stress;
  const prices = {uniform: '1 / 1', terminal: '1 / 2', intermediate: '2 / 1'};
  $('stressSummary').textContent = `在 8 张披露图上逐条将 57 条记录中的一条设为失效，其余保持有效。每个阈值下，同一条记录只统计一次状态变化。${total.n.toLocaleString('en-US')} 组回放共作出 ${total.decided.toLocaleString('en-US')} 次确定判定，早停前后逐组一致。失效为反事实假设。`;
  $('stressRows').replaceChildren();
  for (const group of groups) {
    const tr = $('stressRows').insertRow();
    for (const value of [`${group.threshold}%`, prices[group.pricing], `${group.flips} / ${group.edge_thresholds}`,
      group.n, group.decided, group.stopped, group.before, group.after, `${group.saved_percent.toFixed(2)}%`]) {
      tr.insertCell().textContent = value;
    }
  }
}

function currentFiling() {
  const item = replication.filing_costs.graphs[$('filingCase').selectedIndex];
  const group = selectedFilingGroup(item.groups);
  return {item, group, run: group.runs[$('filingBudget').selectedIndex]};
}

function drawFilingTrace(item, group, run) {
  const trace = $('filingTrace');
  const names = {uniform: '等成本', terminal: '末端加倍', intermediate: '中间加倍'};
  const verdict = {yes: '达标', no: '未达标', wait: '暂缓'}[run.verdict];
  const title = document.createElement('strong');
  title.textContent = `${item.company} ${item.year}　阈值 ${group.threshold}% · ${names[group.pricing]} · 预算 ${run.budget}`;
  trace.replaceChildren(title);
  for (const [name, order, cost] of [['双向必判', run.baseline_checked, run.before], ['加入早停', run.checked, run.after]]) {
    const row = document.createElement('div');
    const route = document.createElement('span');
    const expense = document.createElement('b');
    route.textContent = order.map(n => `E${n}`).join(' → ') || '无需核验';
    expense.textContent = `支出 ${cost}`;
    row.append(name, route, expense);
    trace.append(row);
  }
  const result = document.createElement('p');
  const interval = (a, b) => `[${percent(a, replication.unit)}, ${percent(b, replication.unit)}]`;
  const after = interval(run.lower, run.upper);
  const before = interval(run.before_lower, run.before_upper);
  result.textContent = before === after ? `均为${verdict}　权益区间 ${after}` : `均为${verdict}　权益区间由 ${before} 变为 ${after}`;
  trace.append(result);
}

function showFilingBudget() {
  const {item, group, run} = currentFiling();
  const saving = run.before - run.after;
  const change = saving ? `提前暂缓节省 ${saving} 个单位` : '两种策略支出相同';
  $('filingDetail').textContent = `${change}。年报第 ${item.pages.join('、')} 页，边号按下载文件中的记录顺序排列。`;
  drawFilingTrace(item, group, run);
  updateTimingControls();
}

function showFiling() {
  const item = replication.filing_costs.graphs[$('filingCase').selectedIndex];
  const group = selectedFilingGroup(item.groups);
  const select = $('filingBudget');
  select.replaceChildren(...group.runs.map(run => {
    const note = run.before > run.after ? ' · 提前暂缓' : '';
    return new Option(`${run.budget} 个单位${note}`, run.budget);
  }));
  const firstSaving = group.runs.findIndex(run => run.before > run.after);
  select.selectedIndex = firstSaving >= 0 ? firstSaving : group.runs.length - 1;
  showFilingBudget();
}

function showFilingComparison() {
  const panel = replication.filing_costs;
  const summary = selectedFilingGroup(panel.summaries);
  $('filingSummary').textContent = `${summary.n} 次回放，保留 ${summary.decided} 次判定，提前暂缓 ${summary.stopped} 次。早停前后模拟总支出分别为 ${summary.before} 和 ${summary.after}，节省 ${summary.saved_percent.toFixed(2)}%。`;
  const table = $('filingRows');
  table.replaceChildren();
  const previous = $('filingCase').value;
  $('filingCase').replaceChildren();
  for (const item of panel.graphs) {
    const group = selectedFilingGroup(item.groups);
    const row = table.insertRow();
    const source = document.createElement('a');
    source.href = item.local;
    source.target = '_blank';
    source.rel = 'noopener';
    source.textContent = item.company;
    row.insertCell().append(source);
    const maximum = Math.max(...item.paths_percent).toFixed(2);
    const result = group.runs.at(-1).verdict === 'yes' ? '达标' : '未达标';
    const first = group.runs.find(run => run.verdict !== 'wait');
    const values = [item.year, item.paths_percent.length, `${maximum}%`, `${item.percent.toFixed(2)}%`,
      result, first.after, group.n, group.stopped];
    for (const value of values) row.insertCell().textContent = value;
    $('filingCase').add(new Option(`${item.company} · ${item.year}`, item.key));
  }
  if (previous) $('filingCase').value = previous;
  showFiling();
}
$('filingThreshold').onchange = showFilingComparison;
$('filingPricing').onchange = showFilingComparison;
$('filingCase').onchange = showFiling;
$('filingBudget').onchange = showFilingBudget;
$('ablationBudget').onchange = showAblation;

let round, tick, startedAt, elapsedMs = 0;
const resultButtons = document.querySelectorAll('[data-result]');
const timingInputs = ['filingCase', 'filingBudget', 'filingThreshold', 'filingPricing', 'timingPolicy', 'roundId'];

function plannedChecks(run) {
  return $('timingPolicy').value === 'guarded' ? run.checked : run.baseline_checked;
}

function updateTimingControls() {
  const active = round?.status === 'active';
  const empty = !plannedChecks(currentFiling().run).length;
  for (const key of timingInputs) $(key).disabled = active;
  $('timingStart').hidden = active;
  $('timingStart').disabled = empty || !$('roundId').value.trim();
  $('timingStep').hidden = $('timingPause').hidden = $('timingEnd').hidden = !active;
  $('timingExport').disabled = !round?.entries.length;
  if (active) {
    $('timingPause').textContent = tick ? '暂停' : '继续计时';
    for (const button of resultButtons) button.disabled = !tick;
    $('timingState').textContent = `第 ${round.entries.length + 1} / ${round.order.length} 条${tick ? '，计时中' : '，已暂停'}`;
    return;
  }
  const completed = round ? `${round.company} ${round.year} · ${round.id} 已${round.status === 'complete' ? '完成' : '中止'}，记录 ${round.entries.length} 条。` : '';
  $('timingState').textContent = completed + (empty ? '当前设置无需查阅记录。' : round ? '新一轮开始前请导出本轮记录。' : '');
}

function displayTime() {
  const ms = elapsedMs + (tick ? performance.now() - startedAt : 0);
  $('elapsed').textContent = `${(ms / 1000).toFixed(1)} 秒`;
}
function resumeTiming() {
  startedAt = performance.now();
  tick = setInterval(displayTime, 100);
  displayTime();
  updateTimingControls();
}
function pauseTiming() {
  if (!tick) return;
  elapsedMs += performance.now() - startedAt;
  clearInterval(tick);
  tick = null;
  displayTime();
  updateTimingControls();
}
function startCheck() {
  const id = round.order[round.entries.length];
  const {item} = currentFiling();
  const [a, b, pct] = item.links[id - 1];
  $('timingEdge').textContent = `E${id}　${item.entities[a]} → ${item.entities[b]}　${pct}%`;
  elapsedMs = 0;
  resumeTiming();
}
function endTiming(status) {
  pauseTiming();
  round.status = status;
  round.ended = new Date().toISOString();
  updateTimingControls();
}
$('roundId').oninput = $('timingPolicy').onchange = updateTimingControls;
$('timingStart').onclick = () => {
  const {item, group, run} = currentFiling();
  const order = plannedChecks(run);
  if (!order.length || !$('roundId').value.trim()) return;
  if (round?.entries.length && !round.exported && !confirm('本轮记录尚未导出，确定开始新一轮并清空记录吗？')) return;
  round = {id: $('roundId').value.trim(), status: 'active', started: new Date().toISOString(),
    key: item.key, company: item.company, year: item.year, pages: item.pages, pricing: group.pricing,
    threshold: group.threshold, budget: run.budget, policy: $('timingPolicy').value, order,
    protocol: '人工复核固定回放顺序，逐条计时，暂停时间除外', entries: []};
  $('timingSource').href = item.local;
  $('timingSource').textContent = `打开年报第 ${item.pages.join('、')} 页 ↗`;
  $('timingPage').replaceChildren(...item.pages.map(page => new Option(`第 ${page} 页`, page)), new Option('未定位', ''));
  $('timingLog').replaceChildren();
  startCheck();
};
for (const button of resultButtons) button.onclick = () => {
  if (!tick || round?.status !== 'active') return;
  pauseTiming();
  const edge = round.order[round.entries.length];
  const page = Number($('timingPage').value) || null;
  const access = !page ? '未定位' : round.entries.some(e => e.page === page) ? '同页追加' : '首次查页';
  const result = button.dataset.result;
  const ms = Math.round(elapsedMs);
  round.entries.push({edge, relation: $('timingEdge').textContent, page, access, result, ms});
  round.exported = false;
  const li = document.createElement('li');
  li.textContent = `E${edge}　${result} · ${page ? `第 ${page} 页 · ` : ''}${access} · ${(ms / 1000).toFixed(2)} 秒`;
  $('timingLog').append(li);
  if (round.entries.length === round.order.length) endTiming('complete');
  else startCheck();
};
$('timingPause').onclick = () => tick ? pauseTiming() : resumeTiming();
$('timingEnd').onclick = () => endTiming('partial');
$('timingPanel').ontoggle = () => { if (!$('timingPanel').open) pauseTiming(); };
$('timingExport').onclick = () => {
  pauseTiming();
  round.exported = true;
  downloadJson(round, `核验计时-${round.key}-${round.id}.json`);
};

function showExample() {
  const sample = replication.examples[$('exampleKey').value];
  const {gain, decisive, budget, threshold} = sample;
  const pct = value => percent(value, replication.unit);
  const first = decisive.findIndex((s, i) => s.choice !== gain[i].choice);
  const branch = decisive[first];
  const checked = gain.slice(0, first).map(s => edgeId(s.choice)).join('、');
  const next = edgeId(branch.choice);
  const left = budget - branch.cost;
  $('commonSteps').textContent = `两种策略先后查验 ${checked}，用去 ${branch.cost} / ${budget} 个成本单位。当前权益为 ${pct(branch.low)} 至 ${pct(branch.high)}，筛查阈值为 ${threshold}%。`;
  $('branchTitle').textContent = `第 ${first + 1} 步 · 核验 ${next} 的两种可能`;
  $('ifValid').textContent = `${pct(branch.pass_low)} ≥ ${threshold}%`;
  $('ifInvalid').textContent = `${pct(branch.fail_high)} < ${threshold}%`;
  const outcome = decisive.at(-1);
  const state = outcome.seen[branch.choice] ? '有效' : '失效';
  $('observed').textContent = `实际核验：${next} ${state}，${labels[outcome.verdict]}`;
  const cost = outcome.cost - branch.cost;
  const alternativeCost = gain[first + 1].cost - branch.cost;
  $('explanation').textContent = `核验 ${next} 需要 ${cost} 个单位，两种结果都能确定结论。若先用 ${alternativeCost} 个单位查 ${edgeId(gain[first].choice)}，余下 ${left - alternativeCost} 个单位就无法支付 ${next}。`;
  $('exampleRows').replaceChildren();
  for (const [name, history] of [['自适应校准', gain], ['双向必判优先', decisive]]) {
    const row = $('exampleRows').insertRow();
    const end = history.at(-1);
    const order = history.slice(first, -1).map(s => edgeId(s.choice)).join(' → ');
    const verdict = end.verdict === 'wait' ? '暂缓判断' : labels[end.verdict];
    row.classList.toggle('highlight', history === decisive);
    for (const value of [name, order, `${end.cost} / ${budget}`, `[${pct(end.low)}, ${pct(end.high)}]`, verdict]) {
      row.insertCell().textContent = value;
    }
  }
}

function showCohort() {
  const split = $('distribution').value;
  const cohort = $('cohort').value;
  const group = cohort === 'holdout' ? replication.holdout[split]
    : replication.original[cohort === 'new' ? split + '_new' : split];
  $('studyScope').textContent = `${group.n / 8} 张图，共 ${group.n} 个快照。各项变化均相对自适应校准，按图配对重采样。`;
  $('replicationRows').replaceChildren();
  for (const method of ['gain', 'decision_first', 'decisive', 'ga', 'mass', 'mass_per_cost', 'immediate']) {
    const row = $('replicationRows').insertRow();
    const r = group[method];
    const [delta, low, high] = r.delta_ci_vs_gain.map(x => x.toFixed(2));
    const change = method === 'gain' ? ['—', '—', '基准']
      : [r.wins_vs_gain, r.losses_vs_gain, `${delta}  [${low}, ${high}]`];
    row.classList.toggle('highlight', method === 'decisive');
    for (const value of [replication.labels[method], r.decided, ...change, group.total_cost[method]]) {
      row.insertCell().textContent = value;
    }
  }
  const {reduced, saved} = group.common_cost;
  $('costComparison').textContent = `双向必判优先保留了自适应校准已判定的 ${group.gain.decided} 个快照，其中 ${reduced} 个降低了成本，共节省 ${saved} 个单位。表中总成本还包含新增判定和暂缓的快照。`;

  const ceilings = replication.policy_ceiling.groups;
  $('policyCeiling').textContent = `原测试集共${ceilings.test.snapshots}个常规、${ceilings.shift.snapshots}个偏移快照。常规组逐题上限${ceilings.test.per_snapshot}个，首查一致后${ceilings.test.shared_first_check}个，完整策略树${ceilings.test.shared_policy}个；偏移组三档依次为${ceilings.shift.per_snapshot}、${ceilings.shift.shared_first_check}和${ceilings.shift.shared_policy}个。策略树按本批快照的已知结果拟合，因此是样本内上限，不是未知快照的部署性能。`;
}

async function loadReplication() {
  if (replication || fetchingReplication) return;
  fetchingReplication = true;
  $('replicationError').hidden = true;
  $('replicationLoading').hidden = false;
  try {
    replication = await getJson('/api/replication');
    showPolicies();
    showSensitivity();
    $('ablationBudget').replaceChildren(...replication.sensitivity.map(point =>
      new Option(`预算 ${point.budget_percent}%`, point.budget_percent)));
    $('ablationBudget').value = '25';
    showAblation();
    showWidthLimits();
    showFilingComparison();
    const pages = replication.tradeoff.pages;
    $('pageReplaySummary').textContent = `${pages.n} 组回放中，${pages.fewer_edges} 组少查记录，${pages.fewer_pages} 组少查页面。每轮按印刷页码去重，累计页次从 ${pages.before_pages} 降至 ${pages.after_pages}。`;
    showStress();
    showExample();
    showCohort();
    $('replicationContent').hidden = false;
  } catch (error) {
    replication = null;
    $('replicationError').hidden = false;
    $('replicationError').textContent = error.message;
  } finally {
    fetchingReplication = false;
    $('replicationLoading').hidden = true;
  }
}

$('exampleKey').onchange = showExample;
$('cohort').onchange = $('distribution').onchange = showCohort;
