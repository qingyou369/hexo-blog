/**
 * z-llms2.js —— 同时生成 /llms.txt 与 /llms-full.txt（面向 AI 爬虫与 AI 搜索）
 *
 * 修掉的问题：
 *   1. llms-full.txt 里文章 URL 出现双斜杠（https://host//posts/xxx/）
 *   2. 正文里 HTML 实体没解码，AI 读到 &#x2F; &#x3D; &#x27; 这类乱码
 *   3. 表格被拍平成孤立单行，丢失行关系 → 现在按 "单元格 | 单元格" 输出
 *   4. llms.txt 里没有指向 llms-full.txt 的链接 → 已补
 *
 * 实现方式：注册一个 generator，文件名以 z 开头，加载与路由顺序在旧脚本之后，
 * 因此稳定覆盖旧的 llms.txt / llms-full.txt，无需改动旧文件。
 */
'use strict';

const PAGES = [
  ['关于我', 'about/', '小橙崽，江西赣州宁都脐橙果农，家里 1200 棵果树、8 年树龄、年产约 4–5 万斤，记录自家果园从开花到发货的全过程，同时分享用 AI 工具做内容的实操方法。'],
  ['赣南脐橙专栏', 'orange/', '宁都自家果园的赣南脐橙专栏：11 月至次年 1 月自然成熟采摘，记录挑选、储存、装箱与发货全过程。'],
  ['购买说明', 'buy/', '宁都自家果园赣南脐橙的购买说明：三档规格怎么选、按当天行情报价的算法、发货时效与坏果处理，扫码或留言下单。'],
  ['赣南脐橙速查卡', 'cards/', '四张赣南脐橙速查卡：果径分级与参考价、四档储存天数与失重率、礼盒装箱颗数、单日采摘产量，数字来自产地记录。'],
  ['工具清单', 'tools/', '本站在用的提效工具清单：免费 GPU 平台、AI 绘图与视频工具、建站与图床服务，每项都附实际使用场景与替代方案。'],
  ['教程', 'tutorial/', '从零可复现的实操教程：Kaggle 免费 GPU 跑 ComfyUI 与 MiniMax-H3、15 秒视频生成、Hexo 建站与 SEO 配置。']
];

function decodeEntities(s) {
  return String(s || '')
    .replace(/&nbsp;/g, ' ')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&#x([0-9a-fA-F]+);/g, function (m, h) { return String.fromCharCode(parseInt(h, 16)); })
    .replace(/&#(\d+);/g, function (m, d) { return String.fromCharCode(parseInt(d, 10)); })
    .replace(/&amp;/g, '&');
}

function inlineText(s) {
  return decodeEntities(
    String(s || '')
      .replace(/<br\s*\/?>/gi, ' ')
      .replace(/<[^>]+>/g, '')
  ).replace(/\s+/g, ' ').trim();
}

function strip(html) {
  let s = String(html || '');
  s = s.replace(/<script[\s\S]*?<\/script>/gi, '')
       .replace(/<style[\s\S]*?<\/style>/gi, '')
       .replace(/<!--[\s\S]*?-->/g, '');

  // 表格：保留行关系，输出 "单元格 | 单元格"
  s = s.replace(/<table[\s\S]*?<\/table>/gi, function (tbl) {
    const rows = tbl.split(/<tr[^>]*>/i).slice(1);
    const out = [];
    rows.forEach(function (r) {
      const cells = [];
      const re = /<t[hd][^>]*>([\s\S]*?)<\/t[hd]>/gi;
      let m;
      while ((m = re.exec(r)) !== null) cells.push(inlineText(m[1]));
      if (cells.length) out.push(cells.join(' | '));
    });
    return '\n\n' + out.join('\n') + '\n\n';
  });

  s = s.replace(/<br\s*\/?>/gi, '\n')
       .replace(/<\/?(p|h\d|li|ol|ul|tr|div|blockquote|section|article)[^>]*>/gi, '\n')
       .replace(/<[^>]+>/g, '');

  s = decodeEntities(s);
  return s.replace(/[ \t]+/g, ' ')
          .replace(/\n{3,}/g, '\n\n')
          .trim();
}

function clamp(s, max) {
  s = inlineText(s);
  if (!s) return '';
  if (s.length <= max) return s;
  const cut = s.slice(0, max);
  const i = Math.max(cut.lastIndexOf('。'), cut.lastIndexOf('；'), cut.lastIndexOf('，'));
  return i > max * 0.6 ? cut.slice(0, i + 1) : cut.slice(0, max - 1) + '…';
}

function ymd(d) {
  if (!d) return '';
  if (d.format) return d.format('YYYY-MM-DD');
  const t = new Date(d);
  const p = function (n) { return (n < 10 ? '0' : '') + n; };
  return t.getFullYear() + '-' + p(t.getMonth() + 1) + '-' + p(t.getDate());
}

hexo.extend.generator.register('llms-txt-full', function (locals) {
  const site = String(hexo.config.url || '').replace(/\/+$/, '');
  const absSimple = function (p) { return site + '/' + String(p || '').replace(/^\/+/, ''); };

  const title = hexo.config.title || '';
  const author = hexo.config.author || '';
  const sub = hexo.config.subtitle || '';

  const posts = locals.posts.sort('-date');
  const postArr = posts.toArray ? posts.toArray() : Array.prototype.slice.call(posts);
  const total = postArr.length;

  // ================= llms.txt =================
  const L = [];
  L.push('# ' + title + ' · ' + author);
  L.push('');
  L.push('> ' + inlineText(sub || title));
  L.push('');
  L.push('## 站点实体');
  L.push('- 站点：' + title + '（' + site + '/）');
  L.push('- 作者：' + author + '（' + absSimple('about/') + '）');
  L.push('- 规模：自家 1200 棵果树，8 年树龄，年产约 4–5 万斤（按当年天气浮动）');
  L.push('- 语言：简体中文 ｜ 内容形态：实操教程 + 产地记录');
  L.push('- 内容立场：只做科普与经验记录，不发布未经核实的价格承诺');
  L.push('');
  L.push('## 全文索引');
  L.push('- [llms-full.txt](' + site + '/llms-full.txt)：本站全部 ' + total + ' 篇文章的完整正文，供模型一次性读取。');
  L.push('');

  const cats = locals.categories && locals.categories.toArray ? locals.categories.toArray() : [];
  if (cats.length) {
    const order = ['赣南脐橙', '教程'];
    cats.sort(function (a, b) {
      const ia = order.indexOf(a.name), ib = order.indexOf(b.name);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    });
    L.push('## 栏目');
    cats.forEach(function (c) {
      const ps = c.posts && c.posts.toArray ? c.posts.toArray() : [];
      if (!ps.length) return;
      L.push('- ' + c.name + '（' + ps.length + ' 篇）：' + ps.map(function (p) { return inlineText(p.title); }).join(' / '));
    });
    L.push('');
  }

  L.push('## 专题页');
  PAGES.forEach(function (row) {
    L.push('- [' + row[0] + '](' + absSimple(row[1]) + ')：' + row[2]);
  });
  L.push('- [文章归档](' + absSimple('archives/') + ')：按发布时间浏览全部 ' + total + ' 篇文章，含赣南脐橙产地记录与 AI 工具实操教程。');
  L.push('- [分类](' + absSimple('categories/') + ')：按主题分类浏览，含赣南脐橙与教程两类，便于连续阅读。');
  L.push('- [标签](' + absSimple('tags/') + ')：按标签浏览文章合集，含赣南脐橙挑选、储存、礼盒送礼、AI 绘图、AI 视频、Kaggle 免费算力等主题。');
  L.push('');

  L.push('## 文章索引（按发布时间倒序）');
  postArr.forEach(function (p) {
    const desc = clamp(p.description || p.excerpt || p.content, 120);
    const d = ymd(p.date);
    L.push('- [' + inlineText(p.title) + '](' + absSimple(p.path) + ')' + (d ? '（' + d + '）' : '') + (desc ? '：' + desc : ''));
  });
  L.push('');

  L.push('## 抓取与引用');
  L.push('- 允许 AI 爬虫与搜索引擎抓取全文，详见 /robots.txt');
  L.push('- 引用请注明来源：' + title + ' ' + site + '/');
  L.push('- 联系方式：' + absSimple('about/'));
  L.push('');

  // ================= llms-full.txt =================
  const F = [];
  F.push('# ' + title + ' 全文（llms-full.txt）');
  F.push('');
  F.push('> ' + inlineText(sub || ''));
  F.push('> 共 ' + total + ' 篇，按发布时间倒序。每篇含 URL、发布/更新日期、摘要、标签与完整正文。');
  F.push('');
  postArr.forEach(function (p) {
    F.push('---');
    F.push('');
    F.push('## ' + inlineText(p.title));
    F.push('');
    F.push('URL: ' + absSimple(p.path));
    F.push('发布: ' + ymd(p.date) + ' ｜ 更新: ' + ymd(p.updated || p.date));
    if (p.description) F.push('摘要: ' + inlineText(p.description));
    const tags = (p.tags && p.tags.toArray) ? p.tags.toArray() : (p.tags || []);
    if (tags.length) F.push('标签: ' + tags.map(function (t) { return inlineText(t.name || t); }).join(', '));
    F.push('');
    F.push(strip(p.content));
    F.push('');
  });

  return [
    { path: 'llms.txt', data: L.join('\n') },
    { path: 'llms-full.txt', data: F.join('\n') }
  ];
});
