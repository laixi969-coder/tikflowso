// Render text at export resolution in the browser, which has the author's fonts.
function line(ctx, text, left, top, width, height, weight, min, color) {
  const font = size => weight + ' ' + size + 'px "PingFang SC", "Microsoft YaHei", sans-serif';
  ctx.font = font(100);
  const size = Math.floor(Math.min(height * .85, 98 * width / ctx.measureText(text).width));
  if (size < min) throw Error('文字过长，请精简后再排版');
  ctx.font = font(size);
  ctx.fillStyle = color;
  ctx.textBaseline = 'middle';
  ctx.fillText(text, left, top + height / 2);
  return { text, box: [left, top, width, height] };
}

function heading(ctx, kicker, title, sub) {
  if (!title) throw Error('请填写标题');
  const { width, height } = ctx.canvas;
  const unit = Math.min(width / 720, height / 920);
  const pad = Math.round(unit * 48);
  const span = width - 2 * pad;
  let y = pad;
  const shade = ctx.createLinearGradient(0, 0, 0, unit * 370);
  shade.addColorStop(0, 'rgba(5,20,42,.94)');
  shade.addColorStop(.58, 'rgba(5,20,42,.72)');
  shade.addColorStop(1, 'rgba(5,20,42,0)');
  ctx.fillStyle = shade;
  ctx.fillRect(0, 0, width, unit * 370);
  const labels = [];
  function add(text, h, weight, min, color) {
    if (!text) return;
    const block = Math.round(h * unit);
    labels.push(line(ctx, text, pad, y, span, block, weight, Math.max(8, min * unit), color));
    y += block + Math.round(9 * unit);
  }
  add(kicker, 28, 600, 19, '#ffbc81');
  add(title, 74, 700, 36, '#fff');
  add(sub, 36, 500, 23, '#f2f7ff');
  return labels;
}

export function subtitleStrip(cues, illustration, language) {
  const canvas = document.createElement('canvas');
  canvas.width = 720;
  canvas.height = 160 * cues.length;
  const ctx = canvas.getContext('2d');
  cues.forEach(({text}, index) => {
    const y = index * 160;
    ctx.fillStyle = 'rgba(7,22,43,.88)';
    ctx.beginPath();
    ctx.roundRect(36, y + 4, 632, 140, 18);
    ctx.fill();
    const note = illustration ? (language === 'en-US' ? 'Illustration only    ' : '结构示意    ') : '';
    const count = note + (index + 1) + ' / ' + cues.length;
    ctx.font = '600 100px "PingFang SC", "Microsoft YaHei", sans-serif';
    if (ctx.measureText(text).width * .31 <= 564) {
      line(ctx, count, 62, y + 24, 578, 28, 600, 20, '#ffbc81');
      line(ctx, text, 62, y + 63, 578, 56, 600, 27, '#fff');
      return;
    }
    // Balance two lines at a word or CJK boundary. Never truncate a condition or unit.
    const words = Array.from(new Intl.Segmenter(language, {granularity:'word'}).segment(text));
    let best = Infinity, lines;
    for (const {index:cut} of words.slice(1)) {
      const pair = [text.slice(0,cut).trim(), text.slice(cut).trim()];
      if (/^[，。？！、,.?!]/.test(pair[1])) continue;
      const width = Math.max(...pair.map(s => ctx.measureText(s).width));
      if (width < best) [best, lines] = [width, pair];
    }
    if (best * .27 > 564) throw Error('第 ' + (index + 1) + ' 镜字幕超过两行，请精简口播后重新保存');
    line(ctx, count, 62, y + 13, 578, 28, 600, 20, '#ffbc81');
    const block = Math.min(42, Math.floor(578 * 115 / best));
    lines.forEach((str,i) => line(ctx, str, 62, y + 48 + 42*i, 578, block, 600, 26, '#fff'));
  });
  return canvas.toDataURL('image/png').split(',')[1];
}

// Destructive edits only affect the working canvas. A save creates a new asset.
export async function editImage(host, asset, options, { esc, url, save }) {
  const dialog = document.createElement('dialog');
  dialog.className = 'ct-modal';
  dialog.innerHTML =
    '<div class="ct-line"><h2>局部编辑 · ' +
    esc(asset.name) +
    '</h2><button class="btn" data-act="close">关闭</button></div>' +
    '<div class="ct-layout"><div class="ct-stage"><canvas></canvas></div><div class="tf-form">' +
    '<p>在图上拖出选区，或填写下方坐标。原图始终保留。</p>' +
    '<div class="tf-fields">' +
    ['左', '上', '宽', '高']
      .map((k, i) => '<label>' + k + '（像素）<input type="number" min="0" data-box="' + i + '"></label>')
      .join('') +
    '</div>' +
    '<div class="ct-line"><button class="btn" data-act="crop">裁切</button><button class="btn" data-act="rotate">旋转 90°</button><button class="btn" data-act="undo">撤销</button></div>' +
    '<label>文字或底色<input type="color" value="#ffffff"></label><button class="btn" data-act="fill">填充选区</button>' +
    '<label>标题、规格或价格<input name="copy" maxlength="150"></label><button class="btn" data-act="type">在选区排字</button>' +
    '<details><summary>图文页头 · 使用上方标题</summary>' +
    '<label>栏目或页码（可选）<input name="kicker" maxlength="70"></label>' +
    '<label>副标题（可选）<input name="subhead" maxlength="100"></label>' +
    '<button class="btn" data-act="heading">在顶部排版</button> 排版后请检查主体有无遮挡，可撤销。</details>' +
    '<small>点击已排文字可定位选区。改字先填充原选区，再排新字。原图印字需人工核对。</small><div data-labels class="ct-line"></div>' +
    '<label>商品、Logo 或其他图层<select>' +
    options.map((a) => '<option value="' + a.id + '">' + esc(a.name) + '</option>').join('') +
    '</select></label>' +
    '<button class="btn" data-act="overlay">等比放入选区</button><button class="btn primary" data-act="save">另存为新版本</button><output role="status"></output></div></div>';
  host.append(dialog);
  dialog.addEventListener('close', () => dialog.remove());
  dialog.showModal();
  const canvas = dialog.querySelector('canvas'),
    ctx = canvas.getContext('2d');
  const image = async (id) => {
    const im = new Image();
    im.src = url(id);
    await im.decode();
    return im;
  };
  const source = await image(asset.id);
  let frame = document.createElement('canvas'),
    refs = [asset.id],
    labels = asset.details.labels || [],
    start;
  frame.width = source.naturalWidth;
  frame.height = source.naturalHeight;
  if (frame.width * frame.height > 16777216) throw Error('原图过大');
  frame.getContext('2d').drawImage(source, 0, 0);
  const fields = [...dialog.querySelectorAll('[data-box]')],
    history = [];
  const rect = () => fields.map((f) => Math.round(Number(f.value)));
  function draw(box) {
    if (box) fields.forEach((f, i) => (f.value = Math.round(box[i])));
    canvas.width = frame.width;
    canvas.height = frame.height;
    ctx.drawImage(frame, 0, 0);
    ctx.strokeStyle = '#27bd83';
    ctx.lineWidth = Math.max(2, canvas.width / 300);
    ctx.strokeRect(...rect());
  }
  function showLabels() {
    dialog.querySelector('[data-labels]').innerHTML = labels.map((label,i) =>
      '<button class="btn" data-act="locate" data-i="'+i+'">'+esc(label.text)+'</button>').join('');
  }
  function point(e) {
    const r = canvas.getBoundingClientRect();
    return [
      Math.round(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * canvas.width),
      Math.round(Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)) * canvas.height),
    ];
  }
  function all() {
    draw([0, 0, frame.width, frame.height]);
  }
  all();
  showLabels();
  fields.forEach((f) => (f.oninput = () => draw()));
  canvas.onpointerdown = (e) => {
    start = point(e);
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove = (e) => {
    if (start) {
      const [x, y] = point(e),
        [a, b] = start;
      draw([Math.min(a, x), Math.min(b, y), Math.abs(a - x), Math.abs(b - y)]);
    }
  };
  canvas.onlostpointercapture = () => {
    start = null;
  };
  dialog.onclick = async (e) => {
    const button = e.target.closest('[data-act]');
    if (!button) return;
    const action = button.dataset.act,
      message = dialog.querySelector('output');
    message.textContent = '';
    if (action === 'close') return dialog.close();
    if (action === 'locate') {
      const label = labels[Number(button.dataset.i)];
      dialog.querySelector('[name=copy]').value = label.text;
      return draw(label.box);
    }
    if (action === 'undo') {
      if (history.length) {
        [frame, refs, labels] = history.pop();
        all();
        showLabels();
      }
      return;
    }
    button.disabled = true;
    try {
      if (action === 'save') {
        await save(frame.toDataURL('image/png').split(',')[1], refs, labels);
        dialog.close();
        return;
      }
      const [x, y, w, h] = rect();
      if (!(x >= 0 && y >= 0 && w > 0 && h > 0 && x + w <= frame.width && y + h <= frame.height))
        throw Error('请框选图内区域');
      const next = document.createElement('canvas'),
        c = next.getContext('2d');
      next.width = action === 'crop' ? w : action === 'rotate' ? frame.height : frame.width;
      next.height = action === 'crop' ? h : action === 'rotate' ? frame.width : frame.height;
      let layer, nextLabels = labels;
      if (action === 'rotate') {
        c.translate(next.width, 0);
        c.rotate(Math.PI / 2);
        c.drawImage(frame, 0, 0);
        nextLabels = labels.map(({text, box:[a,b,u,v]}) =>
          ({text, box:[frame.height-b-v,a,v,u]}));
      } else if (action === 'crop') {
        c.drawImage(frame, x, y, w, h, 0, 0, w, h);
        nextLabels = labels.flatMap(({text, box:[a,b,u,v]}) => {
          const left=Math.max(a,x), top=Math.max(b,y),
            width=Math.min(a+u,x+w)-left, height=Math.min(b+v,y+h)-top;
          return width>0 && height>0 ? [{text,box:[left-x,top-y,width,height]}] : [];
        });
      } else {
        c.drawImage(frame, 0, 0);
        c.fillStyle = dialog.querySelector('[type=color]').value;
        if (action === 'fill') {
          c.fillRect(x, y, w, h);
          nextLabels = labels.filter(({box:[a,b,u,v]}) => a<x || b<y || a+u>x+w || b+v>y+h);
        }
        if (action === 'overlay') {
          layer = dialog.querySelector('select').value;
          const im = await image(layer),
            scale = Math.min(w / im.width, h / im.height);
          c.drawImage(
            im,
            x + (w - im.width * scale) / 2,
            y + (h - im.height * scale) / 2,
            im.width * scale,
            im.height * scale,
          );
          const overlay = options.find(a => a.id===layer);
          const left=x+(w-im.width*scale)/2, top=y+(h-im.height*scale)/2;
          nextLabels = labels.concat((overlay?.details.labels || []).map(({text, box:[a,b,u,v]}) => {
            const l=Math.floor(left+a*scale), t=Math.floor(top+b*scale);
            return {text,box:[l,t,Math.min(x+w,Math.ceil(left+(a+u)*scale))-l,
              Math.min(y+h,Math.ceil(top+(b+v)*scale))-t]};
          }));
        }
        if (action === 'heading') {
          const values = ['kicker', 'copy', 'subhead'].map(key => dialog.querySelector('[name=' + key + ']').value.trim());
          nextLabels = labels.concat(heading(c, ...values));
        }
        if (action === 'type') {
          const str = dialog.querySelector('[name=copy]').value.trim();
          if (!str) throw Error('请填写文字');
          c.font = 'bold 100px sans-serif';
          const size = Math.floor(Math.min(h * 0.8, (100 * w) / c.measureText(str).width));
          if (size < 8) throw Error('文字放不下，请扩大选区或缩短文字');
          c.font = 'bold ' + size + 'px sans-serif';
          c.textAlign = 'center';
          c.textBaseline = 'middle';
          c.fillText(str, x + w / 2, y + h / 2);
          nextLabels = [...labels, {text:str, box:[x,y,w,h]}];
        }
      }
      if (nextLabels.length > 100) throw Error('单图最多保留 100 段排字，请先核对选区');
      history.push([frame, refs, labels]);
      labels = nextLabels;
      showLabels();
      while (history.length > 1 && history.reduce((s, [f]) => s + f.width * f.height, 0) > 24000000)
        history.shift();
      frame = next;
      if (layer) refs = [...new Set([...refs, layer])];
      if (['crop', 'rotate'].includes(action)) all();
      else draw();
    } catch (err) {
      message.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  };
}
