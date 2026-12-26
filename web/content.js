import { editImage, subtitleStrip } from './content-editor.js';

const base = 'content-remakes';
const url = (id) => '/api/' + base + '/file?id=' + encodeURIComponent(id);
const apiUrl = (path) => '/api/' + base + '/' + path;
const statuses = {
  queued: '排队中',
  running: '处理中',
  done: '已完成',
  failed: '失败',
  cancelled: '已取消',
  uncertain: '待核账',
  review: '待质检',
  approved: '可使用',
  adopted: '已采用',
  rejected: '待重做',
  blocked: '不可用',
};
const reasons = {other:'其他返修', mismatch:'错款或规格不符', unverified:'无法核验'};
const rights = { reference: '仅参考', generate: '可生成', export: '可交付' };
const kinds = {
  still: '生成场景图',
  motion: '生成微动',
  place: '复制到分镜',
  sequence: '合成图集短片',
  analyse: '分析拍法',
};
const locks = {
  服饰: '领口、版型、衣长、纹路、图案和面料',
  发饰: '尺寸、数量、佩戴位置与朝向',
  首饰: '镶嵌、数量、色泽和佩戴位置',
  包装: '实物字样、容量、封口和 Logo',
  通用: '真实比例、颜色、数量和材质',
};
const ratios = ['3:4', '9:16', '1:1', '4:3', '16:9'];
const cost = (v) => (v == null ? '外部费用未知' : '$' + (v / 1e6).toFixed(4));
const bytes = (file) =>
  new Promise((ok, no) => {
    const r = new FileReader();
    r.onload = () => ok(r.result.split(',')[1]);
    r.onerror = no;
    r.readAsDataURL(file);
  });
const btn = (id, name, primary = false) =>
  `<button type="button" class="btn${primary ? ' primary' : ''}" data-do="${id}">${name}</button>`;
const fileTypes = 'image/png,image/jpeg,image/webp';

export async function renderContent(root, c, { get, esc, download }) {
  const product = c.params.product_id || '';
  const context = {source:c.source,market:c.market,date:c.date,days:c.days,product_id:product};
  const handoff = Object.fromEntries(['chat','turn','revision','decision_id','decision_version']
    .filter(k => c.params[k]).map(k => [k,c.params[k]]));
  const [me,brief] = await Promise.all([get('me'),product ? get('product-brief?'+new URLSearchParams({...context,locale:document.documentElement.lang})) : null]);
  const en=document.documentElement.lang==='en-US';
  const t=(zh,english)=>en?english:zh;
  const hint=brief?.shot_hint || (brief?.category?.includes("数码") ? t("先拍桌面全景，再展示接口和佩戴或使用动作。","Start wide, then show a detail and how to use it.") :
    t("先交代使用场景，再拍材质细节，最后用手持或实物对照交代尺寸。","Show the setting, a close-up of the finish and an object for scale."));
  if (me.guest) {
    const signin=esc("#account?"+new URLSearchParams({resume:"content",...context,...handoff}));
    root.innerHTML=`<section class="panel brief-preview"><div>
      <small>${esc(c.market)} · ${esc(c.date)} · ${esc(product)}</small>
      <h2 data-source-text>${esc(brief?.name||t("商品场景图与图文复刻","Product images and galleries"))}</h2>
      <h3>${t("拍摄建议","Shot ideas")}</h3><p>${esc(hint)}</p>
      <p>${t("正式制作需确认款色和 SKU，提供有权使用的实拍图。榜单图仅供研究。","Confirm the SKU and supply a licensed product photo. Ranking thumbnails are for research only.")}</p>
      <a class="btn primary" href="${signin}" data-resume-content>${t("登录后继续制作","Sign in to continue")}</a>
      <a class="btn" href="#creative?tool=remake">${t("视频复刻示例","Try video remake")}</a></div>
      <div><h3>${t("预计交付与额度","Output and quota")}</h3>
      <p>${t("单张场景图 · 1 次生成","Single image · 1 generation")}</p>
      <p>${t("三张商品图 · 3 次生成","Three images · 3 generations")}</p>
      <p>${t("单张场景图与 3 秒静音微动 · 分两步，共 2 次生成","One image and a 3-second silent clip · 2 generations")}</p>
      <small>${t("单款、每景一版。预览不扣额度。外部费用按服务商账单结算，正式提交前可核对报价。","One SKU, one version per scene. This preview is free. Check the quote before submitting. External providers bill separately.")}</small>
      <p><a class="text-link" href="#plans">${t("比较套餐与额度","Compare plans")} →</a></p></div></section>`;
    return;
  }
  const api = (path, data) => get(base + (path ? '/' + path : ''), data);
  let lib = await api(''),
    selected = [],
    draft = null,
    imports = null,
    busy = false,
    queueTimer;
  const q = (selector) => host.querySelector(selector);
  const field = (name) => q('[name="' + name + '"]');
  const val = (name) => field(name).value.trim();
  const options = (list, active) =>
    list.map((k) => `<option${k === active ? ' selected' : ''}>${esc(k)}</option>`).join('');
  const input = (label, key, value = '', attrs = '') =>
    `<label>${label}<input name="${key}" value="${esc(value)}" ${attrs}></label>`;
  const select = (label, key, list, active) =>
    `<label>${label}<select name="${key}">${options(list, active)}</select></label>`;
  const multi = (label, key, hint) =>
    `<label>${label}<textarea rows="3" name="${key}" placeholder="${hint}"></textarea></label>`;
  const levels = ['保持', '低', '中', '高'];
  const assets = () => lib.assets.filter((a) => a.market === val('market') && a.state !== 'blocked');
  const find = (id) => assets().find((a) => a.id === id);
  const picked = () => selected.map(find).filter(Boolean);
  const images = () => assets().filter((a) => a.mime.startsWith('image/'));
  const scope = { source: c.params.product_id ? c.source : '', date: c.date, days: Number(c.days) };
  root.innerHTML = `<div class="ct">
    <div class="ct-line"><a class="tf-back" href="#creative">← AI 创作工具</a><a class="tf-back" href="#creative?tool=remake">视频链接与原片拆镜 →</a></div>
    <section class="panel tf-panel"><div class="ct-line"><h2>商品场景图与图文复刻</h2><div class="ct-line"><select aria-label="已存草稿" name="draft"></select>${btn('open', '打开') + btn('save', '保存方案') + btn('copy', '另存') + btn('removeDraft', '删除草稿')}</div></div>
    <div class="tf-form ct-meta">${input('内部方案名称', 'title', product ? brief.name.slice(0,120) + ' · 商品素材' : '灵感创作 · ' + new Date().toISOString().slice(0, 10), 'maxlength="150"') + select('目标市场', 'market', lib.markets, c.market) + select('制作语言', 'language', ['zh-CN','en-US'], en ? 'en-US' : 'zh-CN') + input('平台', 'platform', c.market === 'CN' ? '抖音' : 'TikTok Shop') + input('商品 ID（可选）', 'product', product) + input('款色 / 尺码 / 临时 SKU', 'sku', '', 'maxlength="80"')}</div>
    <p class="muted" data-context></p><aside data-shot-hint hidden></aside><aside data-confirmed-script hidden></aside></section>
    <output class="ct-message" role="status"></output>
    <div class="ct-layout">
    <section class="panel tf-panel">
      <div class="ct-line"><h2>01　素材库</h2>${btn('refresh', '刷新')}</div>
      <div class="tf-form"><div class="tf-fields">
        <label>本次导入权限<select name="rights"><option value="reference">仅供参考</option><option value="generate">允许用于生成</option><option value="export">允许生成与对外交付</option></select></label>
        ${input('授权截止（可选）', 'expires', '', 'type="date"')}
      </div>
      <label class="ct-check"><input type="checkbox" name="consent">我已核实所选市场、素材及肖像的使用权限</label>
      <label class="ct-drop">拖入或选择图片、实拍片段、品牌素材<input type="file" name="files" accept="${fileTypes},video/mp4" multiple><small>JPG / PNG / WebP / MP4　每项 10 MiB，合计 50 MiB。视频限 1–15 秒，导入后仅保留静音画面，审核后可用于合成</small></label>
      ${btn('upload', '上传到当前市场', true)}
      <details><summary>从图文分享链接提图</summary>
        ${multi('小红书、抖音或 TikTok 图文', 'link', '粘贴授权分享链接')}
        <div class="ct-line">${btn('resolve', '确认解析')}<small>${lib.caps.share ? esc(lib.caps.share.host) : '待配置分享服务'}</small></div>
        <div data-imports></div>
      </details>
      <details><summary>从已核验的视频分镜提图</summary>
        <label>选择正式作品<select name="board"></select></label><div data-frames></div>${btn('frames', '确认分镜可用并导入')}</details>
      <details><summary>图片溯源 · 在工作区内匹配原文件</summary><input type="file" name="match" accept="${fileTypes}">${btn('match', '查找出处')}</details>
      <label>筛选名称 / SKU<input type="search" name="search"></label>
      <div class="ct-line">${btn('all', '全选可用') + btn('clear', '清空选择')}</div>
      <div data-assets class="ct-assets"></div><div data-blocked></div></div>
    </section>
    <section class="panel tf-panel"><div class="ct-line"><h2>02　制作与交付</h2><a href="#account?section=models">模型设置 ↗</a></div>
      <p class="muted">按选择顺序排列，可单页编辑。静图生成先选实物，再指定拍法与其他参考。</p>
      <div data-order></div>
      <nav class="ct-line ct-tabs">${btn('tab-still', '场景图') + btn('tab-gallery', '图文排版') + btn('tab-motion', '微动与分镜')}</nav>
      <div class="tf-form" data-tab="still">
        <div class="tf-fields">${
          select('品类', 'category', Object.keys(locks), '通用') +
          select('画幅', 'ratio', ratios, '3:4') +
          select('背景变化', 'background', levels, '中') +
          select('展示变化', 'display', levels, '保持')
        }</div>
        <small data-lock></small>
        ${multi('场景 · 每行一个', 'scene', '例如：窗边自然光、木色桌面') + multi('拍法、动作与不可改区域', 'prompt', '保持服装颜色，仅让模特轻侧身。不要添加未提供的卖点。')}
        <label class="ct-check"><input name="batch" type="checkbox">按选中的多张实物图分别制作（每张须绑定 SKU）</label>
        <label class="ct-check"><input name="swap" type="checkbox">逐页换品（首图为新商品，每张「拍法」图各做一页，其他用途作共用参考）</label>
        ${input('每景版本数', 'copies', '1', 'type="number" min="1" max="4"')}
        <div class="ct-line">${btn('analyse', '分析首图') + btn('plan', '展开生成清单', true)}</div>
        <small data-image-cap></small>
      </div>
      <div class="tf-form" data-tab="gallery" hidden>
        ${input('对外标题（可留空）', 'publicTitle') + multi('图文正文', 'body', '在此改写商品卖点、步骤和规格') + input('标签', 'tags') + input('每张静图展示秒数', 'seconds', '3', 'type="number" min="0.25" max="15" step="0.25"')}
        <div data-preflight hidden></div>
        <div data-timing hidden>
          <label class="ct-check"><input type="checkbox" name="timed">按已保存脚本配时，将口播写入共享视频和交付包字幕</label>
          <small data-timing-note></small>
          <label class="ct-check" hidden><input type="checkbox" name="illustration">标明结构示意</label>
        </div>
        <label class="ct-check"><input type="checkbox" name="checkCopy">已核对商品、页内文字、标题、正文及标签的语言、规格、价格和事实依据</label>
        <label class="ct-check"><input type="checkbox" name="checkOrder">已按交付顺序复核所选版本</label>
        <div class="ct-line">${btn('review-delivery', '确认交付文案')}<small data-review-status></small></div>
        <div class="ct-line">${btn('export', '按顺序下载 ZIP', true) + btn('sequence', '合成静音竖屏短片')}</div>
        <small>整包仅含交付文件、标题正文、标签与规格清单。视频采用完整画幅，空余区域留边。</small>
      </div>
      <div class="tf-form" data-tab="motion" hidden>
        <div class="tf-fields">${select('动作预设', 'preset', ['通用', '手持手机', '自定义']) + select('输出比例', 'motionRatio', ['沿用静图', ...ratios])}</div>
        <label>短边档位<select name="resolution">${['480p', '720p', '1080p'].map((x) => `<option ${lib.motion_sizes.includes(x) ? '' : 'disabled'} value="${x}">${x}${lib.motion_sizes.includes(x) ? '' : ' · 服务未开放'}</option>`).join('')}</select></label>
        ${multi('轻动作', 'action', '例如：镜头缓慢前后轻晃，只做一次')}
        <small>一次轻动作，首中尾帧需完整核验。请求 4 秒，截取前 3 秒，交付静音 MP4。原生 Live Photo 尚未开放。</small>
        ${btn('motion', '预览微动清单', true)}
        <details><summary>复制到已完成视频的分镜</summary><label>目标作品<select name="work"></select></label><label>插入位置<select name="shot"></select></label><div data-target></div>
        <p>选中一张静图或一条视频。生成独立静音副本，不修改原时间轴。静图按镜头时长展示。</p><label class="ct-check"><input type="checkbox" name="placement">已核实目标作品的再创作与交付权限</label>${btn('place', '预览分镜替换')}</details>
      </div>
      <div data-plan></div>
    </section></div>
    <section class="panel tf-panel"><div class="ct-line"><h2>03　任务与质检</h2>${btn('refresh', '刷新任务')}</div><div data-tasks></div></section>
    </div>`;
  const host = root.querySelector('.ct');
  const message = (str, bad = false) => {
    const out = q('.ct-message');
    out.textContent = str;
    out.classList.toggle('bad', bad);
  };
  let script = null, linked = {}, linkedProduct, linkedMarket;
  const sameTarget = () => val('product') === linkedProduct && val('market') === linkedMarket;
  const provenance = () => {
    const record = {...scope, language: val('language'), ...(sameTarget() ? linked : {})};
    if (script && script.locale !== record.language) {
      for (const key of ['script_chat','script_turn','script_revision']) delete record[key];
    }
    return record;
  };
  async function loadScript(data) {
    field('timed').checked = field('illustration').checked = false;
    script = null;
    linked = {};
    linkedProduct = val('product');
    linkedMarket = val('market');
    if (data.decision_id) Object.assign(linked, {
      decision_id: Number(data.decision_id), decision_version: data.decision_version,
    });
    if (!data.script_chat) return;
    const params = new URLSearchParams({
      chat: data.script_chat, turn: data.script_turn, revision: data.script_revision,
      ...scope, market: linkedMarket, product_id: linkedProduct,
    });
    script = await get('assistant/draft?' + params);
    if (script.decision_id !== linked.decision_id || script.decision_version !== linked.decision_version)
      throw Error('稿件与判断版本不一致，请从已保存的稿件重新进入');
    field('language').value = script.locale;
    Object.assign(linked, {script_chat: script.chat, script_turn: script.turn, script_revision: script.revision});
  }
  function timing() {
    field('seconds').disabled = field('timed').checked;
    field('illustration').closest('label').hidden = !field('timed').checked;
  }
  function showScript() {
    const box = q('[data-confirmed-script]');
    box.hidden = !sameTarget() || !script || script.locale !== val('language');
    const available = !box.hidden && script.skill === 'video_script';
    q('[data-timing]').hidden = !available;
    const cues = available && script.timeline;
    field('timed').disabled = !cues?.length;
    if (!cues?.length) field('timed').checked = false;
    q('[data-timing-note]').textContent = cues?.length ?
      cues.length + ' 镜，共 ' + cues.at(-1).end + ' 秒。按顺序每镜选一项。静图自动配时，视频须等长。' :
      '自动配时需要从第 0 秒开始的连续分镜，每行保留时间、画面、带引号的口播。请检查每镜字数和时长。';
    timing();
    if (box.hidden) return box.replaceChildren();
    const community = script.skill === 'community';
    box.innerHTML = '<b>已保存' + (community ? '短文' : '脚本') + ' v' + script.revision + '</b> · ' +
      esc(script.locale) + '<p>仅供本人查看。采用的画面、正文可随方案共享或提交生成。勾选配时后，口播将随视频共享。</p>' +
      script.draft.split(/\n/).map((line,i) => '<div class="ct-line"><span data-source-text>' + esc(line) + '</span>' +
        (community || !line.trim() ? '' : '<button class="btn" data-do="use-shot" data-use-shot="' + i + '">采用画面</button>') + '</div>').join('') +
      (community ? btn('use-body','采用为图文正文') : '');
  }
  const delivery = () => ({
    ids: [...selected], market: val('market'), plan: val('title'), title: val('publicTitle'),
    body: val('body'), tags: val('tags'), language: val('language'),
  });
  let review = null, previous = '';
  function updateReview() {
    const key = JSON.stringify(delivery());
    if (previous !== key) {
      previous = key;
      field('checkCopy').checked = field('checkOrder').checked = false;
    }
    if (!field('checkCopy').checked || !field('checkOrder').checked) review = null;
    q('[data-review-status]').textContent = review ? '已确认当前版本' : '含文案时请先逐项确认';
  }
  const auth = () => {
    if (!field('consent').checked) throw Error('请先核实素材使用范围并勾选确认');
    return {
      confirmed: true,
      market: val('market'),
      platform: val('platform'),
      sku: val('sku'),
      product: val('product'),
      ...provenance(),
      rights: val('rights'),
      expires: val('expires'),
    };
  };
  const thumb = (a) =>
    a.mime.startsWith('video')
      ? `<video src="${url(a.id)}" controls loop playsinline preload="metadata"></video>`
      : `<img src="${url(a.id)}" loading="lazy" alt="${esc(a.name)}">`;
  const roles = new Map();
  function line(a) {
    const m = a.details;
    return esc(
      [
        a.sku,
        m.width + ' × ' + m.height,
        m.seconds ? m.seconds + ' s · ' + m.fps + ' fps' : '',
        m.ai ? 'AI 生成' : '',
        rights[a.rights],
        statuses[a.state],
      ]
        .filter(Boolean)
        .join(' · '),
    );
  }
  const filtered = () =>
    assets().filter((a) => (a.name + ' ' + a.sku).toLowerCase().includes(val('search').toLowerCase()));
  function library() {
    q('[data-context]').textContent = scope.source
      ? '来源 ' +
        scope.source +
        ' · ' +
        scope.date +
        ' · ' +
        scope.days +
        ' 天。榜单图片只作研究参考，请上传有权使用的实物。'
      : '可先保存方案。无需参考视频，制作记录不会写入销量或 GMV。';
    const tip=q('[data-shot-hint]');
    showScript();
    tip.hidden=!q('[data-confirmed-script]').hidden || scope.date!==c.date || Number(scope.days)!==Number(c.days) || !brief || val('product')!==product || val('market')!==c.market || scope.source!==c.source;
    tip.textContent=tip.hidden ? '' : brief.name+' · '+hint;
    field('draft').innerHTML =
      '<option value="">已存草稿</option>' +
      lib.drafts
        .map(
          (d) =>
            `<option value="${d.id}" ${d.id === draft?.id ? 'selected' : ''}>${esc(d.title)} · v${d.revision}</option>`,
        )
        .join('');
    const blocked = lib.assets.filter(
      (a) => a.market === val('market') && a.state === 'blocked' && a.removable,
    );
    q('[data-blocked]').innerHTML = blocked.length
      ? `<details><summary>失效或已撤销 · ${blocked.length} 项</summary>${blocked.map((a) => `<p data-id="${a.id}">编号 ${a.id.slice(-8)} ${btn('purge', '删除')}</p>`).join('')}</details>`
      : '';
    q('[data-assets]').innerHTML =
      filtered()
        .map(
          (a) => `<article data-id="${a.id}" class="${selected.includes(a.id) ? 'chosen' : ''}">
      <button class="ct-pick" type="button" data-do="pick" aria-pressed="${selected.includes(a.id)}">${selected.includes(a.id) ? '✓ ' + (selected.indexOf(a.id) + 1) : '＋ 选择'}</button>
      ${thumb(a)}<b>${esc(a.name)}</b><small>${line(a)}</small><div class="ct-line">${btn('inspect', '查看 / 审核') + (!a.mime.startsWith('video') ? btn('edit', '编辑') : '')}</div></article>`,
        )
        .join('') || '<p class="muted">该市场暂无匹配的素材。</p>';
    order();
  }
  function preflight() {
    const panel=q('[data-preflight]'), items=picked();
    panel.hidden=!items.length;
    if (panel.hidden) return panel.replaceChildren();
    const first=items[0], clips=items.filter(a=>a.mime==='video/mp4');
    const notes=[items.length+t(' 项',' items')];
    const review=items.filter(a=>!['approved','adopted'].includes(a.state) || a.rights!=='export');
    if (review.length) notes.push(review.length+t(' 项待质检或授权',' need review or rights'));
    if (new Set(items.map(a=>a.sku).filter(Boolean)).size>1) notes.push(t('多个 SKU，请逐页核对','Multiple SKUs. Check each page.'));
    const still=first.mime.startsWith('image/');
    const frame=still?'<div class="ct-proof-pair"><img alt="'+t('首图','Cover')+'" src="'+url(first.id)+'">'+
      '<img alt="'+t('居中方裁预览','Square preview')+'" src="'+url(first.id)+'"></div>':'';
    const clipNotes=clips.map(a=>{
      const m=a.details;
      const state=m.audio===false?t('静音','Silent'):m.audio?t('有音轨','Audio track present'):t('音轨待核对','Check audio');
      return '<li data-source-text>'+esc([a.name,state,m.seconds+' s',m.timeline?.length && m.timeline.length+t(' 段字幕',' captions'),
        m.illustration && t('结构示意','Illustration')].filter(Boolean).join(' · '))+'</li>';
    }).join('');
    panel.innerHTML='<strong>'+t('交付预览','Delivery preview')+'</strong> · '+esc(notes.join(' · '))+frame+
      (still?'<small>'+t('首图与方裁预览。核对主体和规格是否完整，下载保留原比例。','First image and square crop. Check subject and specs. Downloads keep the original ratio.')+'</small>':'')+
      (clipNotes?'<ul>'+clipNotes+'</ul>':'');
  }
  function order() {
    selected = selected.filter(find);
    if (!q('[data-tab="gallery"]').hidden) preflight();
    updateReview();
    q('[data-order]').innerHTML =
      picked()
        .map(
          (a, i) => `<div class="ct-line ct-item" draggable="true" data-id="${a.id}">
      <span>${i + 1}. ${esc(a.name)}</span><select aria-label="素材用途" data-role>${options(['商品实物', '拍法', '人物', '服装', '背景', '品牌'], roles.get(a.id) || (i ? '拍法' : '商品实物'))}</select>
      ${btn('up', '↑') + btn('down', '↓') + btn('pick', '移除')}</div>`,
        )
        .join('') || '<p class="ct-empty">从素材库选择实拍图或图文页</p>';
    q('[data-plan]').replaceChildren();
  }
  let target;
  function setup() {
    const cap = lib.caps.wardrobe;
    for (const [id, role] of [
      ['analyse', 'vision'],
      ['plan', 'wardrobe'],
      ['motion', 'video'],
      ['resolve', 'share'],
    ]) {
      const button = q('[data-do="' + id + '"]');
      button.disabled = id !== 'plan' && !lib.caps[role];
      button.title = button.disabled ? '请在模型设置中配置相应服务' : '';
    }
    q('[data-image-cap]').textContent = cap
      ? '场景图模型 · ' + cap.name
      : '尚未配置参考图生成模型，可先本地编辑与导出。';
    q('[data-lock]').textContent = '锁定 ' + locks[val('category')] + '。保持全部且没有新要求时只预览原图。';
  }
  function tab(id) {
    if (id==='gallery') preflight();
    root.querySelectorAll('[data-tab]').forEach((el) => (el.hidden = el.dataset.tab !== id));
    root
      .querySelectorAll('.ct-tabs button')
      .forEach((el) => el.classList.toggle('primary', el.dataset.do === 'tab-' + id));
    q('[data-plan]').replaceChildren();
  }
  function tasks() {
    q('[data-tasks]').innerHTML =
      lib.tasks
        .map(
          (t) => `<article class="ct-task" data-id="${t.id}">
      <div><b>${esc(t.spec.name)} · ${kinds[t.spec.kind]}</b><p>${esc(statuses[t.state])} · ${esc(t.spec.provider.label)} ${t.metered != null ? '· 已计 ' + cost(t.metered) + ' / 待结 ' + cost(t.pending) : ''}</p>
      <small>${esc(t.message)}</small>
      ${t.state==='failed' && t.period ? '<p>次数已退回 '+esc(t.period)+'，外部费用需另核对。'+(t.resumable?'续查已提交的原任务，避免重复提交。':'请先修正问题，再重新核价。')+'</p>':''}</div><div class="ct-line">
      ${t.output && find(t.output) ? btn('result', '对照与审核', true) : ''}
      ${t.state === 'queued' && !t.resumable ? btn('cancel', '取消') : ''}
      ${t.state === 'uncertain' ? btn('settle', '已核对账单') : ''}
      ${t.state === 'failed' ? btn('retry', t.resumable ? '续查原任务' : '重新报价') : ''}
      ${t.state === 'done' && t.spec.kind === 'analyse' ? btn('advice', '填入建议') : ''}</div></article>`,
        )
        .join('') || '<p class="muted">还没有制作任务。</p>';
    clearTimeout(queueTimer);
    if (lib.tasks.some((t) => ['queued', 'running'].includes(t.state)))
      queueTimer = setTimeout(async () => {
        if (!view.isConnected) return;
        if (busy) {
          tasks();
          return;
        }
        try {
          await reload(false);
        } catch (err) {
          message(err.message, true);
        }
      }, 2400);
  }
  async function reload(full = true) {
    if (!view.isConnected) return;
    const before = lib.assets.map((a) => a.id + a.state).join();
    lib = await api('');
    if (!view.isConnected) return;
    if (full || before !== lib.assets.map((a) => a.id + a.state).join()) library();
    tasks();
  }

  function inspect(a) {
    if (!a) throw Error('当前市场无权访问该素材');
    const d = document.createElement('dialog'),
      m = a.details;
    d.className = 'ct-modal';
    const originals = a.parents.map(find).filter(Boolean);
    d.innerHTML = `<div class="ct-line"><h2>${esc(a.name)}</h2>${btn('close', '关闭')}</div>
      <div class="ct-compare">${[...originals, a].map((x) => `<figure>${thumb(x)}<figcaption>${esc(x.name)} · ${line(x)}</figcaption></figure>`).join('')}</div>
      <p>${esc([a.market, m.platform, m.product, m.origin, m.page ? '第 ' + m.page + ' 页' : '', m.scene, a.exported ? '首次导出 ' + new Date(a.exported * 1000).toLocaleString() : '', m.provider?.label, m.work ? '源作品 ' + m.work + ' v' + m.revision : '', a.expires ? '授权至 ' + a.expires : ''].filter(Boolean).join(' · '))}</p>
      <details><summary>制作记录与文件指纹</summary><p>${esc(m.prompt)}</p><code>${esc(a.digest)}</code></details>
      ${(m.timeline || []).map(cue => '<p>' + esc(cue.start + '–' + cue.end + ' 秒 · ' + cue.text) + '</p>').join('')}
      <p>${esc(m.labels?.map(x=>x.text).join(' · ') || '')}</p>
      ${a.reviews?.length ? '<details data-reviews><summary>最近质检记录</summary>' + a.reviews.map(x =>
        '<p>'+esc([new Date(x.reviewed*1000).toLocaleString(),x.mine?'本人':'团队成员',statuses[x.action],reasons[x.reason],x.note].filter(Boolean).join(' · '))+'</p>').join('')+'</details>' : ''}
      <div class="tf-form"><label>退回原因（仅退回时使用）<select data-reason>${Object.entries(reasons).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('')}</select></label>
      <label>质检备注（可填写页码、时间码与返修要求）<input maxlength="500" value="${esc(m.note)}"></label>
      <label class="ct-check"><input type="checkbox" data-check="product">已对照实物核验款色、件数、比例、细节及可读文字</label>
      <label class="ct-check"><input type="checkbox" data-check="brand">已检查品牌、标识、包装、旧字残留及遮挡</label>
      <label class="ct-check"><input type="checkbox" data-check="rights">已核实素材、肖像和交付范围，生成画面不作性能证明</label>
      ${a.mime === 'video/mp4' ? '<label class="ct-check"><input type="checkbox" data-check="motion">已完整回放，核对手物接触、跨镜一致性、闪烁、切点、声音与字幕（如有）</label>' : ''}</div>
      <div class="ct-line">${btn('approved', '通过', true) + btn('rejected', '退回') + btn('adopted', '采用') + btn('file', '下载原尺寸') + btn('revoke', '撤销授权') + btn('delete', '删除素材')}</div><output role="status"></output>`;
    root.append(d);
    d.onclose = () => d.remove();
    d.showModal();
    const player = [...d.querySelectorAll('figure video')].at(-1);
    if (player && a.mime === 'video/mp4') {
      const seek = document.createElement('div');
      seek.className = 'ct-line';
      for (const [name, offset] of [
        ['首帧', 0],
        ['中帧', m.seconds / 2],
        ['尾帧', Math.max(0, m.seconds - 1 / (m.fps || 24))],
      ]) {
        const b = document.createElement('button');
        b.className = 'btn';
        b.textContent = name;
        b.onclick = () => {
          player.pause();
          player.currentTime = offset;
        };
        seek.append(b);
      }
      player.after(seek);
    }
    d.onclick = async (e) => {
      const b = e.target.closest('[data-do]');
      if (!b) {
        if (e.target.matches('figure img')) e.target.classList.toggle('zoom');
        return;
      }
      e.stopPropagation();
      const action = b.dataset.do;
      if (action === 'close') return d.close();
      b.disabled = true;
      try {
        if (action === 'file') {
          const r = await fetch(url(a.id) + '&download=1');
          if (!r.ok) throw Error((await r.json()).error);
          const blob = await r.blob();
          return download(blob, a.name.replace(/\.[^.]+$/, '') + '.' + blob.type.split('/')[1]);
        }
        if (
          ['revoke', 'delete'].includes(action) &&
          !confirm('该素材及所有引用它的派生成果将不可用，确认继续？')
        )
          return;
        const checks = Object.fromEntries([...d.querySelectorAll('[data-check]')].map(f => [f.dataset.check,f.checked]));
        await api('review', {
          id: a.id,
          action,
          note: d.querySelector('input').value, reason: d.querySelector('[data-reason]').value,
          checks, checked: Object.values(checks).every(Boolean),
        });
        d.close();
        previous = "";
        await reload();
      } catch (err) {
        d.querySelector('output').textContent = err.message;
      } finally {
        b.disabled = false;
      }
    };
  }
  const planBox = q('[data-plan]');
  let rows = [],
    quote = null;
  function plan(kind) {
    const list = picked();
    if (!list.length) throw Error('请先在素材库选择图片或视频');
    const baseSpec = {
      kind,
      market: val('market'),
      platform: val('platform'),
      product: val('product'),
      sku: val('sku') || list[0].sku,
      ...provenance(),
      name: val('title'),
      refs: selected.slice(),
      roles: [...root.querySelectorAll('[data-role]')].map((f) => f.value),
    };
    if (kind === 'analyse')
      return [{ ...baseSpec, refs: selected.slice(0, 1), roles: baseSpec.roles.slice(0, 1) }];
    if (kind === 'sequence' && field('timed').checked) {
      const cues = script.timeline;
      if (list.length !== cues.length) throw Error('脚本共 ' + cues.length + ' 镜，请按顺序每镜选择一项素材');
      const illustration = field('illustration').checked;
      return [{ ...baseSpec, ratio:'9:16', timeline:cues, illustration,
        subtitle_png:subtitleStrip(cues, illustration, val('language')) }];
    }
    if (kind === 'sequence') return [{ ...baseSpec, seconds: Number(val('seconds')), ratio: '9:16' }];
    if (kind === 'place') {
      if (!field('placement').checked) throw Error('请核验目标视频的再创作与交付权限');
      if (!target || list.length !== 1) throw Error('请选择一个素材与已完成的目标作品');
      return [
        {
          ...baseSpec,
          confirmed: true,
          work: target.id,
          revision: target.revision,
          index: Number(val('shot')),
          seconds: 3,
          ratio: '9:16',
        },
      ];
    }
    if (kind === 'motion') {
      if (!val('resolution')) throw Error('未开放微动档位');
      if (val('preset') === '自定义' && !val('action')) throw Error('请描述一个轻动作');
      const preset = {
        通用: '固定构图，镜头缓慢推近',
        手持手机: '手持手机自然轻微晃动，避免剧烈转场',
        自定义: '',
      };
      return list.map((a) => {
        const distance = (s) => {
          const [x, y] = s.split(':');
          return Math.abs(x / y - a.details.width / a.details.height);
        };
        const ratio =
          val('motionRatio') === '沿用静图'
            ? [...ratios].sort((x, y) => distance(x) - distance(y))[0]
            : val('motionRatio');
        return {
          ...baseSpec,
          ratio,
          resolution: val('resolution'),
          sku: a.sku || val('sku'),
          roles: ['首帧'],
          refs: [a.id],
          name: a.name.slice(0, 160) + ' · 微动',
          prompt: val('action') || preset[val('preset')],
        };
      });
    }
    const copies = Number(val('copies'));
    if (!Number.isInteger(copies) || copies < 1 || copies > 4) throw Error('每景可选 1–4 版');
    const scenes = val('scene')
      .split(/\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (
      !scenes.length &&
      !val('prompt') &&
      !field('swap').checked &&
      val('background') === '保持' &&
      val('display') === '保持' &&
      (list.length === 1 || field('batch').checked)
    ) {
      inspect(list[0]);
      return [];
    }
    const swap = field('swap').checked;
    if (swap && list.length < 2) throw Error('请另选原图作为拍法参考');
    if (!lib.caps.wardrobe) message('未配置参考图模型，当前可以预览清单，暂不能提交。');
    let groups = field('batch').checked
      ? list.map((a) => ({ ...baseSpec, refs: [a.id], roles: ['商品实物'], sku: a.sku }))
      : [baseSpec];
    if (swap) {
      const pages = list.filter((a, i) => baseSpec.roles[i] === '拍法');
      if (baseSpec.roles[0] !== '商品实物' || !pages.length)
        throw Error('逐页换品时先选商品实物，再指定至少一张拍法图');
      const common = list.slice(1).filter((a, i) => baseSpec.roles[i + 1] !== '拍法');
      groups = pages.map((a, i) => ({
        ...baseSpec,
        page: i + 1,
        refs: [list[0].id, a.id, ...common.map((x) => x.id)],
        roles: ['商品实物', '拍法', ...baseSpec.roles.slice(1).filter((r) => r !== '拍法')],
      }));
    }
    if (!scenes.length) scenes.push(swap ? '延续图2的版式和拍法' : '延续实物场景');
    if (groups.length * scenes.length * copies > 40) throw Error('一次最多 40 项，请减少场景、实物或版本数');
    return groups.flatMap((g) =>
      scenes.flatMap((scene) =>
        Array.from({ length: copies }, (_, i) => ({
          ...g,
          ratio: val('ratio'),
          scene,
          name: `${g.sku} · ${swap ? '第 ' + g.page + ' 页 · ' : ''}${scene.slice(0, 72)} · v${i + 1}`,
          prompt: `${swap ? '仅以图2为构图参考，用图1实物替换图2原商品，保留握持、接触阴影和留白。' : ''}场景：${scene}。背景变化：${val('background')}。展示变化：${val('display')}。保持表示原样保留，低仅微调，中允许部分重构，高允许重设。锁定${locks[val('category')]}。${val('prompt')}`,
        })),
      ),
    );
  }
  function preview(items) {
    rows = items;
    quote = null;
    planBox.innerHTML = items.length
      ? `<h3>本次清单 · ${items.length} 项</h3>
      ${items
        .map(
          (
            s,
            i,
          ) => `<label class="ct-check"><input type="checkbox" data-row="${i}" checked><span>${kinds[s.kind]} · ${esc(s.market)} · ${esc(s.name)} · ${esc(s.ratio)} ${s.kind === 'place' ? (s.index === -1 ? '追加到末尾' : '替换第 ' + (s.index + 1) + ' 镜') : s.kind === 'motion' ? esc(s.resolution) + ' · 4 秒计费 → 3 秒交付' : ''}
      ${(s.timeline || []).map((cue, j) => '<small>' + esc(cue.start + '–' + cue.end + ' 秒 · ' +
        find(s.refs[j])?.name + ' · ' + cue.text) + '</small>').join('')}
      <small>${esc(s.refs.map((r, j) => s.roles[j] + ' ' + find(r)?.name).join(' / '))}</small><small>${esc(s.prompt)}</small></span></label>`,
        )
        .join('')}
      ${btn('quote', '获取所选报价', true)}<div data-cost></div>`
      : '';
    if (items.length) planBox.scrollIntoView({ block: 'nearest' });
  }
  async function quotation() {
    const items = [...planBox.querySelectorAll('[data-row]:checked')].map((f) => rows[Number(f.dataset.row)]);
    if (!items.length) throw Error('请先选择制作项目');
    const response = await api('quotes', { items });
    if (
      !q('[data-cost]') ||
      JSON.stringify(items) !==
        JSON.stringify(
          [...planBox.querySelectorAll('[data-row]:checked')].map((f) => rows[Number(f.dataset.row)]),
        )
    )
      return;
    quote = response;
    const providers = quote.items.map((i) => i.provider);
    const shortfall=quote.quota-quote.remaining;
    const reserved=providers.reduce((sum,p)=>sum+(p.reserve??0),0);
    const budget=quote.quota>0 ? '<p>共享平台预留上限合计 '+cost(reserved)+
      (providers.some(p=>p.reserve==null)?'，另有个人平台费用未知':'')+'。</p>' : '';
    const sending=quote.items.filter(i=>['still','analyse','motion'].includes(i.kind));
    const info=sending.length ? '仅在确认后发送所选素材与提示词。个人平台由个人账户结算，共享平台计入工作区预算。预留不等于实付，最终以服务商账单为准。失败退回工作区次数，外部费用需另核对。' :
      '本机合成，不向模型平台发送素材，不占生成次数。';
    const reduce=quote.remaining>0 && quote.items.length>1 ? btn('limit-one','仅试第一项并重新报价') : '';
    q('[data-cost]').innerHTML =
      `<h3>提交前确认 · ${quote.items.length} 项</h3>
      <p>本次使用 ${quote.quota} 次，当前剩余 ${quote.remaining} 次${shortfall>0?'，还差 '+shortfall+' 次':'，完成后剩余 '+(-shortfall)+' 次'}。</p>
      ${budget}
      ${[...new Set(providers.map(p=>p.label+' · '+(p.reserve==null?'外部费用未知':'每项预留上限 '+cost(p.reserve))))].map(s=>`<p>${esc(s)}</p>`).join('')}
      <small>报价有效 15 分钟。${info}</small>
      <div class="ct-line">${shortfall>0?reduce+'<a class="btn" target="_blank" rel="noopener" href="#plans">比较套餐与额度</a>':btn('confirm','确认并开始处理',true)}</div>`;
  }

  const savedFields =
    'title publicTitle language market platform product sku category ratio background display scene prompt copies body tags seconds preset motionRatio resolution action'.split(
      ' ',
    );
  async function drafts(action) {
    if (action === 'open') {
      const r = await api('draft?id=' + encodeURIComponent(val('draft')));
      draft = { id: r.id, revision: r.revision };
      const data = r.data;
      scope.source = data.source || '';
      scope.days = data.days == null ? undefined : Number(data.days);
      scope.date = data.date;
      field('publicTitle').value = '';
      field('language').value = en ? 'en-US' : 'zh-CN';
      q('[data-confirmed-script]').replaceChildren();
      q('[data-shot-hint]').hidden = true;
      for (const name of savedFields) if (typeof data[name] === 'string') field(name).value = data[name];
      await loadScript(data);
      previous = '';
      roles.clear();
      selected = Array.isArray(data.selected) ? data.selected.filter(find) : [];
      selected.forEach((id) => {
        if (data.roles?.[id]) roles.set(id, data.roles[id]);
      });
      field('swap').checked = !!data.swap;
      field('batch').checked = !!data.batch;
      field('consent').checked = false;
      library();
      setup();
      tab(['gallery', 'motion'].includes(data.tab) ? data.tab : 'still');
      return message(selected.length === data.selected?.length ? '已恢复方案。' : '已跳过不可用的素材。');
    }
    if (action === 'removeDraft') {
      const r = lib.drafts.find((d) => d.id === val('draft'));
      if (!r || !confirm('确认删除所选草稿？已入库的素材会保留。')) return;
      await api('delete-draft', { id: r.id, revision: r.revision });
      if (r.id === draft?.id) draft = null;
      message('已删除草稿');
    } else {
      const data = Object.fromEntries(savedFields.map((k) => [k, val(k)]));
      draft = await api('drafts', {
        ...(action === 'save' ? draft : {}),
        title: val('title'),
        data: {
          ...provenance(),
          ...data,
          selected,
          roles: Object.fromEntries(roles),
          swap: field('swap').checked,
          batch: field('batch').checked,
          tab: q('[data-tab]:not([hidden])').dataset.tab,
        },
      });
      message('已保存 v' + draft.revision);
    }
    await reload();
  }
  async function importFiles(remote) {
    const meta = auth(),
      files = remote ? [...q('[data-imports]').querySelectorAll('input:checked')] : [...field('files').files];
    if (!files.length || files.length > 20) throw Error('一次请选择 1–20 项素材');
    if (
      !remote &&
      (files.some((f) => f.size > 10 * 1024 * 1024) || files.reduce((n, f) => n + f.size, 0) > 50 * 1024 * 1024)
    )
      throw Error('单项最多 10 MiB，合计最多 50 MiB');
    const errors = [],
      added = [];
    let reused = 0;
    for (const f of files) {
      const name = remote ? val('title') + ' · 第 ' + (Number(f.value) + 1) + ' 页' : f.name;
      message('正在导入 ' + name);
      try {
        const data = remote ? { import: imports.id, index: Number(f.value) } : { bytes: await bytes(f) };
        const a = await api('assets', { ...meta, name, ...data });
        added.push(a.id);
        if (a.reused) reused++;
        if (remote) f.checked = false;
      } catch (err) {
        errors.push(name + '：' + err.message);
      }
    }
    if (!remote) field('files').value = '';
    selected.push(...added);
    await reload();
    message(
      '已导入 ' + added.length + ' 项，其中复用 ' + reused + ' 项。' + errors.join('；'),
      !!errors.length,
    );
  }
  async function frameChoices() {
    const el = q('[data-frames]'),
      id = val('board');
    el.replaceChildren();
    if (!id) return;
    const r = await get('remakes/' + id);
    if (id !== val('board')) return;
    el.dataset.revision = r.revision;
    el.innerHTML = r.shots
      .map(
        (s, i) =>
          `<label class="ct-check"><input type="checkbox" value="${i}"><img loading="lazy" src="/api/remakes/${r.id}/media/board-${i}" alt="">第 ${i + 1} 镜 · ${esc(s.title)}</label>`,
      )
      .join('');
  }
  async function targetWork() {
    target = null;
    field('placement').checked = false;
    field('shot').replaceChildren();
    q('[data-target]').replaceChildren();
    const id = val('work');
    if (!id) return;
    const r = await get('remakes/' + encodeURIComponent(id));
    if (val('work') !== id) return;
    target = r;
    field('shot').innerHTML =
      '<option value="-1">追加到末尾</option>' +
      r.shots
        .map((s, i) => `<option value="${i}">替换镜头 ${i + 1} · ${s.seconds}s · ${esc(s.title)}</option>`)
        .join('');
    q('[data-target]').innerHTML =
      `<video preload="metadata" controls src="/api/remakes/${r.id}/media/final"></video>`;
  }
  async function handle(b) {
    const action = b.dataset.do,
      id = b.closest('[data-id]')?.dataset.id,
      a = find(id),
      t = lib.tasks.find((t) => t.id === id);
    if (action === 'use-shot' || action === 'use-body') {
      const body = action === 'use-body';
      const target = field(body ? 'body' : 'prompt');
      const line = body ? script.draft : script.draft.split(/\n/)[Number(b.dataset.useShot)];
      if (target.value.trim() && !confirm('用所选内容替换当前已填写的文字？')) return;
      target.value = body ? line : (line.split(/[|｜]/)[1] || line).trim();
      target.dispatchEvent(new Event('input', {bubbles:true}));
      tab(body ? 'gallery' : 'still');
      target.focus();
      return;
    }
    if (['open', 'save', 'copy', 'removeDraft'].includes(action)) return drafts(action);
    if (action.startsWith('tab-')) {
      tab(action.slice(4));
      return;
    }
    if (action === 'purge') {
      if (!confirm('永久删除失效记录？')) return;
      await api('review', { id, action: 'delete' });
      return reload();
    }
    if (action === 'frames') {
      const indexes = [...root.querySelectorAll('[data-frames] input:checked')].map((f) => Number(f.value));
      const { ids } = await api('frames', {
        ...auth(),
        work: val('board'),
        revision: Number(q('[data-frames]').dataset.revision),
        indexes,
      });
      selected.push(...ids);
      await reload();
      tab('gallery');
      return;
    }
    if (action === 'pageAll' || action === 'pageNone') {
      q('[data-imports]')
        .querySelectorAll('input')
        .forEach((f) => (f.checked = action === 'pageAll'));
      return;
    }
    if (action === 'upload' || action === 'pages') return importFiles(action === 'pages');
    if (action === 'resolve') {
      if (!lib.caps.share) throw Error('请先配置分享解析服务，或上传本地图文');
      if (!confirm('将分享链接发给 ' + lib.caps.share.host + '，可能产生解析费用，是否继续？')) return;
      imports = await api('imports', {
        url: val('link'),
        confirm: true,
        fingerprint: lib.caps.share.fingerprint,
      });
      if (imports.title) field('title').value = imports.title;
      if (imports.body) field('body').value = imports.body;
      field('tags').value = imports.tags || '';
      q('[data-imports]').innerHTML =
        btn('pageAll', '全选') +
        btn('pageNone', '取消全选') +
        imports.pages
          .map((ok, i) =>
            ok
              ? `<label class="ct-check"><input type="checkbox" value="${i}" checked>第 ${i + 1} 页<img loading="lazy" src="${apiUrl('page?id=' + imports.id + '&index=' + i)}" alt="原图不可读，请手动补图"></label>`
              : `<p>第 ${i + 1} 页缺失，请本地补图</p>`,
          )
          .join('') +
        btn('pages', '导入勾选页');
      tab('gallery');
      return;
    }
    if (action === 'match') {
      const f = field('match').files[0];
      if (!f || f.size > 100 * 1024 * 1024) throw Error('请选择 100 MiB 内的原文件');
      const digest = Array.from(
        new Uint8Array(await crypto.subtle.digest('SHA-256', await f.arrayBuffer())),
        (x) => x.toString(16).padStart(2, '0'),
      ).join('');
      const { ids } = await api('match?digest=' + digest);
      const matches = ids.map(find).filter(Boolean);
      if (matches.length) inspect(matches[0]);
      return message(
        matches.length
          ? '当前市场找到 ' + matches.length + ' 个相同文件：' + matches.map((a) => a.name).join('、')
          : '当前市场没有完全相同的原文件，压缩或改图后无法精确匹配。',
      );
    }
    if (action === 'inspect' || action === 'result') return inspect(a || find(t?.output));
    if (action === 'edit') {
      if (a.rights === 'reference' || !['approved', 'adopted'].includes(a.state))
        throw Error('仅可编辑授权生成且已通过审核的素材');
      return editImage(
        root,
        a,
        images().filter((x) => x.rights !== 'reference' && ['approved', 'adopted'].includes(x.state)),
        {
          url,
          esc,
          save: async (bytes, parents, labels) => {
            const r = await api('assets', {
              bytes,
              parents, labels,
              ...Object.fromEntries(['date','days','language','decision_id','decision_version','script_chat','script_turn','script_revision']
                .filter(k => a.details[k] != null).map(k => [k,a.details[k]])),
              confirmed: true,
              rights: a.rights,
              name: a.name.slice(0, 160) + ' · 编辑版',
              market: a.market,
              sku: a.sku,
              product: a.details.product,
              platform: a.details.platform,
              source: a.details.source,
            });
            selected = selected.includes(id) ? selected.map((x) => (x === id ? r.id : x)) : [...selected, r.id];
            if (roles.has(id)) roles.set(r.id, roles.get(id));
            await reload();
            message('新版本已保存，审核通过后可继续制作或交付。');
          },
        },
      );
    }
    if (action === 'pick')
      selected = selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id];
    if (action === 'all')
      selected = filtered()
        .filter((a) => a.rights !== 'reference' && ['approved', 'adopted'].includes(a.state))
        .map((a) => a.id);
    if (action === 'clear') selected = [];
    if (action === 'up' || action === 'down') {
      const i = selected.indexOf(id),
        j = i + (action === 'up' ? -1 : 1);
      if (j >= 0 && j < selected.length) [selected[i], selected[j]] = [selected[j], selected[i]];
    }
    if (['pick', 'all', 'clear', 'up', 'down'].includes(action)) return library();
    if (['plan', 'analyse', 'sequence', 'motion', 'place'].includes(action))
      return preview(plan(action === 'plan' ? 'still' : action));
    if (action === 'limit-one') {
      const selected=planBox.querySelectorAll('[data-row]:checked');
      selected.forEach((el,i)=>el.checked=i===0);
      quote=null;
      q('[data-cost]').replaceChildren();
      return quotation();
    }
    if (action === 'quote') return quotation();
    if (action === 'confirm') {
      if (!quote) throw Error('请重新报价');
      const r = await api('jobs', { quote: quote.id, confirm: true });
      preview([]);
      message('已提交 ' + r.jobs.length + ' 项，可离开页面后返回查看。');
    }
    if (action === 'review-delivery') {
      const item = delivery();
      const result = await api(action, {...item, checks: {
        copy: field('checkCopy').checked, order: field('checkOrder').checked,
      }});
      if (JSON.stringify(item) === previous) review = result.review;
      updateReview();
      return;
    }
    if (action === 'export') {
      const item = delivery();
      if ((item.title || item.body || item.tags) && !review) throw Error('请先确认当前版本的交付文案及顺序');
      const r = await fetch(apiUrl('export'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({...item, review}),
      });
      if (!r.ok) throw Error((await r.json()).error);
      return download(await r.blob(), 'tikflowso-content.zip');
    }
    if (action === 'advice') {
      tab('still');
      field('prompt').value = t.message;
      field('prompt').focus();
      return;
    }
    if (['retry', 'cancel', 'settle'].includes(action)) {
      if (action === 'retry' && !t.resumable) {
        const {timeline, illustration, language} = t.spec;
        return preview([timeline ? {...t.spec, subtitle_png:subtitleStrip(timeline, illustration, language)} : t.spec]);
      }
      if (
        action === 'settle' &&
        !confirm('请先确认平台账单及任务状态。本操作仅释放工作区次数，不会变更外部费用。')
      )
        return;
      await api('control', { id, action });
    }
    await reload();
    setup();
  }
  const view = host;
  view.oninput = (e) => {
    if (e.target.closest('dialog')) return;
    updateReview();
    if (e.target.matches('[name=language],[name=market],[name=product]')) showScript();
    if (e.target.hasAttribute('data-row')) {
      quote = null;
      q('[data-cost]')?.replaceChildren();
      return;
    }
    planBox.replaceChildren();
    if (e.target.matches('[name=search]')) library();
  };
  view.onchange = (e) => {
    const f = e.target;
    if (f === field('timed')) timing();
    if (f.hasAttribute('data-role')) roles.set(f.closest('[data-id]').dataset.id, f.value);
    if (f === field('market')) {
      selected = [];
      field('consent').checked = false;
      library();
    }
    if (f === field('product') || f === field('language')) library();
    if (f === field('category')) setup();
    if (f === field('swap') && f.checked) field('batch').checked = false;
    if (f === field('batch') && f.checked) field('swap').checked = false;
    if (f === field('board')) frameChoices().catch((err) => message(err.message, true));
    if (f === field('work')) targetWork().catch((err) => message(err.message, true));
    if (f === field('shot') && target && Number(f.value) >= 0)
      q('[data-target] video').currentTime = target.shots
        .slice(0, Number(f.value))
        .reduce((n, s) => n + s.seconds, 0);
  };
  view.onclick = async (e) => {
    const b = e.target.closest('[data-do]');
    if (!b || busy) return;
    busy = true;
    b.disabled = true;
    message('');
    try {
      await handle(b);
    } catch (err) {
      message(err.message, true);
    } finally {
      busy = false;
      b.disabled = false;
    }
  };
  const orderBox = q('[data-order]');
  let dragging;
  orderBox.ondragstart = (e) => {
    dragging = e.target.closest('[data-id]')?.dataset.id;
  };
  orderBox.ondragover = (e) => e.preventDefault();
  orderBox.ondrop = (e) => {
    e.preventDefault();
    const at = selected.indexOf(e.target.closest('[data-id]')?.dataset.id);
    if (at < 0 || !selected.includes(dragging)) return;
    selected.splice(selected.indexOf(dragging), 1);
    selected.splice(at, 0, dragging);
    library();
    dragging = null;
  };
  const drop = q('.ct-drop');
  drop.ondragover = (e) => e.preventDefault();
  drop.ondrop = (e) => {
    e.preventDefault();
    field('files').files = e.dataTransfer.files;
  };
  await loadScript({...handoff,script_chat:handoff.chat,script_turn:handoff.turn,script_revision:handoff.revision});
  library();
  setup();
  tasks();
  tab('still');
  const works = (await get('remakes')).works.filter(
    (w) => w.mode === 'live' && ['board', 'complete'].includes(w.stage),
  );
  field('board').innerHTML =
    '<option value="">选择已保存的分镜</option>' +
    works.map((w) => `<option value="${w.id}">${esc(w.title)}</option>`).join('');
  field('work').innerHTML =
    '<option value="">选择已完成视频</option>' +
    works
      .filter((w) => w.stage === 'complete')
      .map((w) => `<option value="${w.id}">${esc(w.title)}</option>`)
      .join('');
  if (works.some((w) => w.id === c.params.board)) {
    field('board').value = c.params.board;
    field('board').closest('details').open = true;
    await frameChoices();
  }
}
