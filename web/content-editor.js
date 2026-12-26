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

const tr = (zh, en) => document.documentElement.lang === 'en-US' ? en : zh;
const layouts = ['top','bottom','paper'];
function intersects([x,y,w,h],[a,b,u,v]) {
  return x < a+u && a < x+w && y < b+v && b < y+h;
}

// Rank actual visual clutter in each potential text area. A flat region is no
// guarantee of subject clearance, so keep the original and all three previews.
function suggested(frame, labels) {
  if (labels.length) return 'paper';
  const sample = document.createElement('canvas');
  sample.width = 48;
  sample.height = 64;
  const ctx = sample.getContext('2d');
  ctx.drawImage(frame,0,0,48,64);
  const {data} = ctx.getImageData(0,0,48,64);
  function clutter(start) {
    let edges=0;
    for (let y=start; y<start+16; y++) for (let x=1; x<48; x++) {
      const i=(48*y+x)*4;
      if ([0,1,2].some(n=>Math.abs(data[i+n]-data[i+n-4])>16)) edges++;
    }
    return edges;
  }
  const top=clutter(0), bottom=clutter(48);
  if (Math.min(top,bottom)>18) return 'paper';
  return top <= bottom+3 ? 'top' : 'bottom';
}

function heading(ctx, frame, labels, layout, [kicker,title,sub]) {
  if (!title) throw Error(tr('请填写标题','Enter a title'));
  const {width:w,height:h}=frame;
  const u=Math.min(w/720,h/960);
  const px=n=>Math.round(n*u);
  const pad=px(44), span=w-2*pad;
  ctx.font='800 100px "PingFang SC", "Microsoft YaHei", sans-serif';
  const measure=s=>ctx.measureText(s).width;
  let lines=[title];
  if (measure(title)*u*.53 > span) {
    let best=measure(title);
    for (const {index:i} of new Intl.Segmenter(undefined,{granularity:'word'}).segment(title)) {
      const pair=[title.slice(0,i).trim(),title.slice(i).trim()];
      if (!pair[0] || /^[，。？！、：,.?!:）)%％]/.test(pair[1]) || /[（(￥$]$/.test(pair[0])) continue;
      if (/\d$/.test(pair[0]) && /^(元|克|毫升|厘米|kg|ml|cm|mm|oz|g\b)/i.test(pair[1])) continue;
      const max=Math.max(...pair.map(measure));
      if (max<best) [best,lines]=[max,pair];
    }
  }
  const block=Math.min(px(88),Math.floor(114*span/Math.max(...lines.map(measure))));
  const titleHeight=block*lines.length;
  const band=2*pad+(kicker?px(50):0)+titleHeight+(sub?px(55):0);
  const bottom=layout==='bottom', paper=layout==='paper';
  const origin=bottom?h-band:0;
  let y=origin+pad;
  let out=[];
  const ink=bottom?'#ffffff':'#132036';
  if (paper) {
    const scale=(h-band-px(30))/h, left=(w-w*scale)/2;
    ctx.fillStyle='#f5f3ed';
    ctx.fillRect(0,0,w,h);
    ctx.drawImage(frame,left,band,w*scale,h*scale);
    out=labels.map(({text,box:[x,y,a,b]})=>{
      const l=Math.floor(left+x*scale), t=Math.floor(band+y*scale);
      return {text,box:[l,t,Math.ceil(left+(x+a)*scale)-l,Math.min(h,Math.ceil(band+(y+b)*scale))-t]};
    });
  } else {
    const reach=band+px(46);
    if (labels.some(l=>intersects(l.box,[0,bottom?h-reach:0,w,reach])))
      throw Error(tr('已有排字，先撤销或选择完整留图','Text would overlap. Undo or keep the full image.'));
    ctx.drawImage(frame,0,0);
    const wash=ctx.createLinearGradient(0,bottom?h:0,0,bottom?h-reach:reach);
    const base=bottom?'9,19,34':'250,249,244';
    for(const [at,alpha] of [[0,.98],[(band-pad)/reach,.88],[1,0]])
      wash.addColorStop(at,'rgba('+base+','+alpha+')');
    ctx.fillStyle=wash;
    ctx.fillRect(0,bottom?h-reach:0,w,reach);
    out=labels.slice();
  }
  function add(text,indent,height,weight,min,color) {
    const label=line(ctx,text,pad+indent,y,span-indent,height,weight,Math.max(8,px(min)),color);
    y+=height;
    return label;
  }
  if (kicker) {
    ctx.fillStyle=bottom?'#ffb086':'#ec5726';
    ctx.fillRect(pad,y+px(3),px(8),px(24));
    out.push(add(kicker,px(24),px(30),600,18,bottom?'#ffe2cc':'#334963'));
    y+=px(20);
  }
  const box=[pad,y,span,titleHeight];
  lines.forEach(s=>add(s,0,block,800,37,ink));
  out.push({text:title,box});
  if (sub) {
    y+=px(15);
    out.push(add(sub,0,px(40),500,22,bottom?'#f0f5ff':'#283b50'));
  }
  return out;
}


export function subtitleStrip(cues, illustration, language) {
  const canvas = document.createElement('canvas');
  canvas.width = 720;
  canvas.height = 160 * cues.length;
  const ctx = canvas.getContext('2d');
  cues.forEach(({text}, index) => {
    const y = index * 160;
    ctx.fillStyle = 'rgba(10,23,41,.93)';
    ctx.beginPath();
    ctx.roundRect(36, y + 4, 632, 140, 12);
    ctx.fill();
    // Keep chapter position visible at feed size, without covering the action.
    ctx.fillStyle='rgba(255,255,255,.22)';
    ctx.fillRect(64,y+132,574,3);
    ctx.fillStyle='#ff9859';
    ctx.fillRect(64,y+132,574*(index+1)/cues.length,3);
    const note = illustration ? (language === 'en-US' ? 'Illustration only    ' : '结构示意    ') : '';
    const count = note + (index + 1) + ' / ' + cues.length;
    ctx.font = '600 100px "PingFang SC", "Microsoft YaHei", sans-serif';
    if (ctx.measureText(text).width * .31 <= 564) {
      line(ctx, count, 62, y + 24, 578, 28, 600, 20, '#ffbc81');
      line(ctx, text, 62, y + 58, 578, 56, 600, 27, '#fff');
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
    lines.forEach((str,i) => line(ctx, str, 62, y + 44 + 42*i, 578, block, 600, 26, '#fff'));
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
    '<details><summary>'+tr('封面与内页排版 · 使用上方标题','Cover & page layouts · use title above')+'</summary>' +
    '<label>栏目或页码（可选）<input name="kicker" maxlength="70"></label>' +
    '<label>副标题（可选）<input name="subhead" maxlength="100"></label>' +
    '<div class="ct-layouts">'+layouts.map((k,i)=>'<button type="button" data-layout="'+k+'"><canvas></canvas>'+
      [tr('上方留白','Light top'),tr('下方深色','Dark base'),tr('完整留图','Full image')][i]+'</button>').join('')+'</div>'+
    '<label class="ct-check"><input type="checkbox" data-square>'+tr('预览居中方裁','Preview center square')+'</label>'+
    '<small>'+tr('默认按留白选版。请核对商品、人脸和条件是否完整。方裁仅供预览。','Suggested by available space. Check product, faces and conditions. Square preview only.')+'</small>'+
    '<button class="btn" data-act="heading">'+tr('应用所选排版','Apply layout')+'</button></details>' +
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
  let layout=suggested(frame,labels);
  const values=()=>['kicker','copy','subhead'].map(key=>dialog.querySelector('[name='+key+']').value.trim());
  const choices=[...dialog.querySelectorAll('[data-layout]')];
  function preview() {
    if (!dialog.querySelector('details').open) return;
    const square=dialog.querySelector('[data-square]').checked;
    const side=Math.min(frame.width,frame.height);
    const scale=320/(square?side:Math.max(frame.width,frame.height));
    const copy=values();
    choices.forEach(b=>{
      b.setAttribute('aria-pressed',String(layout===b.dataset.layout));
      const tile=b.querySelector('canvas');
      tile.width=square?320:Math.max(1,Math.round(frame.width*scale));
      tile.height=square?320:Math.max(1,Math.round(frame.height*scale));
      const c=tile.getContext('2d');
      c.scale(scale,scale);
      if (square) c.translate((side-frame.width)/2,(side-frame.height)/2);
      try {
        heading(c,frame,labels,b.dataset.layout,copy);
        b.title='';
      } catch (err) {
        c.drawImage(frame,0,0);
        b.title=err.message;
      }
    });
  }
  choices.forEach(b=>b.onclick=()=>{layout=b.dataset.layout;preview();});
  dialog.querySelector('details').ontoggle=preview;
  for (const field of dialog.querySelectorAll('[name], [data-square]')) field.oninput=preview;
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
      preview();
      return draw(label.box);
    }
    if (action === 'undo') {
      if (history.length) {
        [frame, refs, labels] = history.pop();
        layout=suggested(frame,labels);
        all();
        showLabels();
        preview();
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
      const affected=labels.filter(l=>intersects(l.box,[x,y,w,h]));
      if ((['crop','fill'].includes(action) && affected.some(({box:[a,b,u,v]})=>a<x||b<y||a+u>x+w||b+v>y+h)) ||
          (action==='type' && affected.length))
        throw Error(tr('请保留或清除整段文字，避免截断价格、规格或条件','Keep or remove each label in full to preserve prices and conditions.'));
      if (action === 'heading') {
        nextLabels = heading(c,frame,labels,layout,values());
      } else if (action === 'rotate') {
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
          if (labels.some(l=>intersects(l.box,[x+(w-im.width*scale)/2,y+(h-im.height*scale)/2,im.width*scale,im.height*scale])))
            throw Error(tr('图层会遮挡已有文字，请调整选区','Layer overlaps existing text. Adjust selection.'));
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
      layout=suggested(frame,labels);
      if (action==='heading') dialog.querySelector('details').open=false;
      preview();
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
