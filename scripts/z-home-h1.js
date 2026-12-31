/**
 * scripts/z-home-h1.js  ·  极搜首页静态内容补齐（承上启下版）
 *
 * 问题：主题首页是 JS 渲染的卡片流，静态 HTML 里没有 H1、没有正文、没有入站内链。
 *      GSC 里首页一直"已发现未编入"，Bing/Google 都拿不到首页主题。
 *
 * 做法：只在首页（data.path === 'index.html'，不含 page/2/ 分页）的 </body> 前，
 *      注入一段带 H1、两段实体说明、最新 8 篇内链的静态区块。
 *      带 class="seo-home-intro" 做幂等判断，重复执行不会叠加。
 *
 * 补充：本脚本不改主题模板、不改 seo-enhance.js，出问题删掉本文件即恢复原样。
 */

'use strict';

function esc(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function day(d) {
  try { return new Date(d).toISOString().slice(0, 10); } catch (e) { return ''; }
}

hexo.extend.filter.register('after_render:html', function (str, data) {
  var p = (data && data.path) || '';
  if (p !== 'index.html') return str;
  if (str.indexOf('class="seo-home-intro"') !== -1) return str;
  if (str.indexOf('</body>') === -1) return str;

  var all = [];
  try {
    all = hexo.locals.get('posts').toArray()
      .filter(function (x) { return x.published !== false; })
      .sort(function (a, b) { return new Date(b.date) - new Date(a.date); });
  } catch (e) { all = []; }
  var posts = all.slice(0, 8);

  var lis = posts.map(function (post) {
    var cat = '';
    try {
      var list = post.categories && post.categories.length
        ? (post.categories.toArray ? post.categories.toArray() : post.categories)
        : [];
      if (list && list.length) cat = list[0].name || '';
    } catch (e) { cat = ''; }
    var meta = (cat ? esc(cat) + ' · ' : '') + day(post.date);
    var url = (post.path || '').replace(/^\/+/, '');
    if (url && url.charAt(url.length - 1) !== '/') url += '/';
    return '<li style="margin:0 0 12px">' +
      '<a href="' + esc(url ? '/' + url : '#') + '" style="font-weight:600;color:#1f2328;text-decoration:none">' +
      esc(post.title) + '</a>' +
      '<span style="margin:0 8px;color:#9aa3af;font-size:12px">' + meta + '</span>' +
      '</li>';
  }).join('');

  var more = posts.length
    ? '<p style="margin:12px 0 0"><a href="/archives/" style="color:#e8590c">查看全部 ' + all.length + ' 篇文章 →</a></p>'
    : '';

  var intro =
    '<section class="seo-home-intro" style="max-width:860px;margin:32px auto 0;padding:0 20px 40px;color:#5b6470;font-size:14px;line-height:1.9;font-family:inherit">' +
      '<h1 style="font-size:19px;font-weight:700;color:#26282c;margin:0 0 10px;line-height:1.5">极搜｜赣南脐橙挑选与 AI 实操教程</h1>' +
      '<p style="margin:0">江西赣州宁都自家果园，1200 棵果树、8 年树龄，一年四到五万斤。这里记录从开花、采摘、分级到发货的全过程，也写用免费 AI 工具做商品图、短视频和文案的具体步骤。</p>' +
      '<p style="margin:8px 0 0">内容分两块：一是赣南脐橙怎么挑、多少钱一斤、怎么保存、怎么送礼；二是 Kaggle 免费 GPU、ComfyUI、AI 生图与生视频的完整流程，按月更新。所有价格、规格和流程只写自己核对过或跑通过的，跑不通的地方直接注明。</p>' +
      (lis ? '<ul style="list-style:none;padding:0;margin:16px 0 0">' + lis + '</ul>' : '') +
      more +
    '</section>\n';

  return str.replace('</body>', intro + '</body>');
}, 999);
