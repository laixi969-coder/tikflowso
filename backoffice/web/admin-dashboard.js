import {localeTag} from './locale.js';

const number = value => value.toLocaleString(localeTag());
const money = micros => '$' + (micros / 1e6).toLocaleString(localeTag(), {
  minimumFractionDigits: 2, maximumFractionDigits: micros > 0 && micros < 10000 ? 6 : 2
});
const percent = (part, total) => total ? (100 * part / total).toLocaleString(localeTag(), {maximumFractionDigits: 1}) + '%' : '—';
const label = text => '<span data-ui-label>' + text + '</span>';
const mark = (color, text) => '<span class="ad-key"><i class="ad-' + color + '"></i>' + label(text) + '</span>';
const legend = (a, b) => '<div class="ad-legend">' + a + b + '</div>';
const card = (title, body, action = '') => '<section class="ad-panel"><header><h3 data-ui-label>' + title + '</h3>' + action + '</header>' + body + '</section>';
const empty = text => '<p class="ad-empty" data-ui-label>' + text + '</p>';
const table = (headers, body) => '<div class="ad-scroll"><table><thead><tr>' +
  headers.map(text => '<th scope="col" data-ui-label>' + text + '</th>').join('') +
  '</tr></thead><tbody>' + body + '</tbody></table></div>';
const cells = items => items.map(value => '<td>' + value + '</td>').join('');
const details = body => '<details class="ad-details"><summary data-ui-label>查看图表数据</summary>' + body + '</details>';
const action = (tab, text) => '<button type="button" class="text-link" data-tab="' + tab + '">' + label(text) + ' ↗</button>';
const rankLabels = {metered: '已计量费用', tokens: '已计量 Token', calls: '调用次数', pending: '待结算预留'};
export {number, money, percent, label, table, cells, card, empty};

function costTrend(rows) {
  const maximum = Math.max(...rows.map(r => r.metered + r.pending));
  const keys = legend(mark('measured', '已计量费用'), mark('pending', '待结算预留'));
  if (!rows.some(r => r.calls)) return card('六个月模型费用', keys + empty('这六个月还没有平台模型调用记录。'));
  const bars = rows.map(r => {
    const total = r.metered + r.pending;
    const height = maximum ? 100 * total / maximum : 0;
    return '<button type="button" class="ad-month" data-period="' + r.month + '"' +
      (r.month < '1970-01' ? ' disabled' : '') + '>' +
      '<span class="ad-bar-slot"><span class="ad-stack" style="height:' + height + '%">' +
      '<i class="ad-pending" style="flex:' + r.pending + '"></i><i class="ad-measured" style="flex:' + r.metered + '"></i>' +
      '</span></span><b>' + money(total) + '</b><span>' + r.month + '</span></button>';
  }).join('');
  return card('六个月模型费用', keys + '<div class="ad-columns">' + bars + '</div>' +
    details(table(['月份', '已计量费用', '待结算预留', '调用次数'], rows.map(r =>
      '<tr>' + cells([r.month, money(r.metered), money(r.pending), number(r.calls)]) + '</tr>').join(''))));
}

function budgetPanel(data, row) {
  const used = row.metered + row.pending;
  const {budget} = data;
  let body = '<div class="ad-budget-value">' + money(used) + '</div>' + label('已计量费用与待结算预留合计');
  if (budget === null) {
    body += '<p data-ui-label>' + (data.month === data.current_month ? '当前预算配置无法读取。' : '历史月份未保存预算上限。') + '</p>';
  } else {
    const width = budget > 0 ? Math.min(100, used / budget * 100) : used ? 100 : 0;
    body += '<div class="ad-budget-usage"><div class="ad-budget-meter"><i style="width:' + width + '%"></i></div>' +
      (budget ? '<b>' + percent(used, budget) + '</b>' : '') + '</div><dl>' +
      '<div><dt data-ui-label>平台月预算</dt><dd>' + money(budget) + '</dd></div>' +
      '<div><dt data-ui-label>' + (used > budget ? '超出预算' : '可用余额') + '</dt><dd>' + money(Math.abs(budget - used)) + '</dd></div></dl>';
  }
  return '<section class="ad-budget"><header><h3 data-ui-label>预算占用</h3><span>USD</span></header>' + body + '</section>';
}

function attribution(data, group, esc) {
  const metric = data.rank_by;
  const amount = r => metric === 'tokens' ? r.input_tokens + r.output_tokens : r[metric];
  const rows = data[group];
  const monthly = data.trend.at(-1);
  const tabs = '<div class="ad-switch">' + [['models','按模型'], ['workspaces','按工作区']].map(([key, title]) =>
    '<button type="button" data-group="' + key + '" aria-pressed="' + (group === key) + '">' + label(title) + '</button>').join('') + '</div>';
  const sort = '<label class="ad-order">' + label('排序指标') + '<select name="rank_by">' +
    Object.entries(rankLabels).map(([key, title]) => '<option data-ui-label value="' + key + '"' +
      (metric === key ? ' selected' : '') + '>' + title + '</option>').join('') + '</select></label>';
  let body = '<div class="ad-rank-tools">' + tabs + sort + '</div>';
  if (!rows.length) return card('消耗排行', body + empty('所选月份没有平台模型调用记录。'));

  const name = r => group === 'models' ? esc(r.name) : '#' + number(r.name);
  if (amount(monthly) > 0) {
    const leader = rows[0];
    body += '<div class="ad-leader"><strong data-source-text>' + name(leader) + '</strong>' +
      label(({metered:'占平台已计量费用',pending:'占平台待结算预留',calls:'占平台模型调用',tokens:'占平台已计量 Token'})[metric]) +
      '<b>' + percent(amount(leader), amount(monthly)) + '</b>';
    if (metric === 'metered') {
      const relativeCost = (leader.metered / leader.metered_calls) / (monthly.metered / monthly.metered_calls);
      body += '<span class="ad-separator">·</span>' + label('已计量调用占比') + '<b>' +
        percent(leader.metered_calls, monthly.metered_calls) + '</b><span class="ad-separator">·</span>' +
        label('单次费用相对平台均值') + '<b>' + relativeCost.toLocaleString(localeTag(), {maximumFractionDigits: 2}) + '×</b>';
    }
    body += '</div>';
  }
  const bodyRows = rows.map((r, i) => {
    const width = amount(rows[0]) ? 100 * amount(r) / amount(rows[0]) : 0;
    const head = '<th scope="row"><span class="ad-rank-num">' + (i + 1) + '</span><span data-source-text>' + name(r) + '</span>' +
      '<span class="ad-mini"><i style="width:' + width + '%"></i></span></th>';
    return '<tr>' + head + cells([money(r.metered), percent(r.metered, monthly.metered), money(r.pending),
      number(r.calls), r.metered_calls ? number(r.input_tokens) : '—', r.metered_calls ? number(r.output_tokens) : '—',
      r.metered_calls ? money(r.metered / r.metered_calls) : '—']) + '</tr>';
  }).join('');
  body += table([group === 'models' ? '模型' : '工作区', '已计量费用', '费用占比', '待结算预留', '调用次数',
    '输入 Token', '输出 Token', '每次已计量费用'], bodyRows);
  return card('消耗排行', body + '<p class="ad-note" data-ui-label>最多展示前八名。Token 与单次均价仅统计已返回用量的调用。</p>');
}

function productionCosts(costs, kind, esc) {
  const units = costs.units.filter(r => r.kind === kind);
  const total = units.find(r => r.model === null);
  const models = units.filter(r => r.model !== null);
  const tabs = '<div class="ad-switch">' + [['film','成片'],['creative','素材制作'],['research','研究任务']].map(([key,title]) =>
    '<button type="button" data-output-kind="' + key + '" aria-pressed="' + (key === kind) + '">' + label(title) + '</button>').join('') + '</div>';
  const unitPrice = value => value === null ? '—' : money(value);
  const modelName = r => '<th scope="row" data-source-text>' + esc(r.model) + '</th>';
  let view = empty('本月没有关联到平台模型调用的成功产出。');
  if (total) {
    const maximum = models.reduce((max,r) => Math.max(max,r.average || 0),0);
    const unitBar = price => price === null ? '—' : unitPrice(price) +
      '<span class="ad-unit-bar" aria-hidden="true"><i style="width:' + (maximum ? price / maximum * 100 : 0) + '%"></i></span>';
    view = '<div class="ad-unit-overview"><div>' + label(kind === 'film' ? '平均每条成片' : kind==='creative'?'平均每项素材制作':'平均每次研究任务') +
      '<strong>' + unitPrice(total.average) + '</strong></div><div>' + label('完整计量样本 / 成功产出') +
      '<strong>' + number(total.settled) + ' / ' + number(total.outputs) + '</strong></div></div>' +
      table(['模型','参与成功产出','完整计量样本','平均每份成本','已计量费用','待结算预留'], models.map(r => '<tr>' +
        modelName(r) + cells([number(r.outputs),number(r.settled),unitBar(r.average),money(r.metered),money(r.pending)]) + '</tr>').join(''));
  }
  view += '<p class="ad-note" data-ui-label>按 UTC 交付月统计，均值仅使用费用已完整计量的样本。每个模型仅计自身费用，平台均值按产出去重。</p>' +
    '<p class="ad-note" data-ui-label>' + (kind === 'film' ?
      '一条成片按一个成功保存的 MP4 版本计，包含该版本拆解、分镜、渲染及重试。复用素材仅计新增调用。' :
      kind==='creative'?'按单项场景图、拍法分析或微动任务统计，不含本机编辑与合成。':
      '一次研究任务按一次成功的模型回答计，本地模板和云端失败后的本地回答单独处理。') + '</p>';
  const rows = costs.attempts.filter(r => r.kind === kind);
  const totals = rows.filter(r => r.model === null);
  let attempts = empty('本月没有已结束的失败或重试尝试。');
  if (totals.length) {
    const amounts = selected => selected.reduce((s,r) => ({
      attempts:s.attempts+r.attempts, metered:s.metered+r.metered, pending:s.pending+r.pending
    }), {attempts:0, metered:0, pending:0});
    const summary = (title, selected) => {
      const t = amounts(selected);
      return '<div>' + label(title) + '<strong>' + money(t.metered) + '</strong><small>' + label('尝试次数') +
        ' ' + number(t.attempts) + ' · ' + label('待结算预留') + ' ' + money(t.pending) + '</small></div>';
    };
    attempts = '<div class="ad-unit-overview">' + summary('失败尝试已计量', totals.filter(r => r.state === 'failed')) +
      summary('重试尝试已计量', totals.filter(r => r.retry)) + '</div>';
    const breakdown = rows.filter(r => r.model !== null);
    if (breakdown.length) attempts += table(['模型','尝试结果','尝试次数','已计量费用','待结算预留'],breakdown.map(r => '<tr>' + modelName(r) +
      cells([label(r.retry ? (r.state === 'failed' ? '重试失败' : '重试成功') : '首次失败'),
        number(r.attempts),money(r.metered),money(r.pending)]) + '</tr>').join(''));
  }
  attempts += '<p class="ad-note" data-ui-label>按 UTC 尝试结束月统计。失败的重试同时计入两项合计，明细按互斥结果拆分。仅恢复轮询不会产生新的模型调用。</p>';
  return '<div class="ad-production">' + card('每条成功产出的成本', view, tabs) +
    card(kind === 'film' ? '成片的失败与重试消耗' : kind==='creative'?'素材制作的失败与重试消耗':'研究任务的失败与重试消耗', attempts) +
    '<p class="ad-foot" data-ui-label>成本归因从启用后新建的作品版本和研究任务开始，历史未关联调用仅计入总消耗。</p></div>';
}

function researchActivity(data) {
  const rows = data.activity;
  const keys = legend(mark('measured', '导入数据'), mark('demo', '演示数据'));
  const open = action('weekly', '研究周报');
  if (!data.active) return card('每日研究活跃工作区', keys + empty('所选月份暂无商品研究活动。'), open);
  const max = Math.max(...rows.map(r => Math.max(r.imported, r.demo)), 1);
  // Keep the scale and date labels in HTML so they remain legible at narrow widths.
  const x = i => rows.length === 1 ? 50 : 1 + 98 * i / (rows.length - 1);
  const y = count => 97 - 94 * count / max;
  const lines = ['demo', 'imported'].map(key => {
    const points = rows.map((r, i) => x(i) + ',' + y(r[key])).join(' ');
    const last = rows.at(-1);
    return '<g class="ad-line-' + key + '"><polyline vector-effect="non-scaling-stroke" points="' + points + '"/>' +
      '<circle cx="' + x(rows.length - 1) + '" cy="' + y(last[key]) + '" r="0.8"/></g>';
  }).join('');
  const chart = '<div class="ad-lineplot" aria-hidden="true"><div class="ad-scale"><span>' + number(max) + '</span><span>0</span></div>' +
    '<svg viewBox="0 0 100 100" preserveAspectRatio="none">' + lines + '</svg></div><div class="ad-axis"><span>' +
    rows[0].day + '</span><span>' + (rows.length > 1 ? rows.at(-1).day : '') + '</span></div>';
  return card('每日研究活跃工作区', keys + chart + details(table(['日期', '导入数据', '演示数据'],
    rows.map(r => '<tr>' + cells([r.day, number(r.imported), number(r.demo)]) + '</tr>').join(''))), open);
}

function jobPanel(jobs) {
  const states = {passed: '通过', failed: '失败', interrupted: '已中断', running: '执行中', pending_key: '等待密钥'};
  const total = Object.values(jobs).reduce((sum, n) => sum + n, 0);
  const bars = Object.entries(states).filter(([key]) => jobs[key]).map(([key, text]) =>
    '<div class="ad-job-row">' + label(text) + '<div><i class="ad-job-' + key + '" style="width:' + (100 * jobs[key] / total) +
    '%"></i></div><b>' + number(jobs[key]) + '</b></div>').join('');
  return card('云平台任务状态', total ? '<p class="ad-note" data-ui-label>按所选月份发起的模型同步、连接测试和验收任务统计。</p>' + bars :
    empty('所选月份未发起模型同步、连接测试或验收任务。'), action('history','运行记录'));
}

export function dashboardView(data, group, esc, outputKind) {
  const row = data.trend.at(-1);
  const metrics = [
    ['已计量费用', money(row.metered), '已返回用量的调用', number(row.metered_calls)],
    ['待结算预留', money(row.pending), '未返回完整用量的调用', number(row.calls - row.metered_calls)],
    ['已计量 Token', number(row.input_tokens + row.output_tokens), '输出 Token', number(row.output_tokens)],
    ['研究活跃工作区', number(data.active), '本月跨来源去重', '']
  ];
  const kpis = metrics.map(([title, value, note, detail]) => '<div><dt data-ui-label>' + title + '</dt><dd>' + value +
    '</dd><small>' + label(note) + ' ' + detail + '</small></div>').join('');
  return '<div class="ad-dashboard"><div class="ad-title"><h2 data-ui-label>平台运营总览</h2><div class="ad-controls">' +
    '<label>' + label('统计月份') + ' <input name="dashboard_month" type="month" min="1970-01" max="' + data.current_month +
    '" value="' + data.month + '" required></label><span>UTC</span><button class="btn" type="button" data-period="' + data.month +
    '" data-ui-label>刷新</button></div></div><dl class="ad-kpis">' + kpis + '</dl><div class="ad-grid">' +
    costTrend(data.trend) + budgetPanel(data, row) + '</div>' + attribution(data, group, esc) + productionCosts(data.output_costs, outputKind, esc) + '<div class="ad-grid">' +
    researchActivity(data) + jobPanel(data.jobs) + '</div><p class="ad-foot" data-ui-label>费用按平台费率表以美元估算。个人密钥与受信任的本地模型不计入平台账本。</p></div>';
}
