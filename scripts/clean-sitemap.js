// ============================================================
// clean-sitemap.js —— 自定义生成 sitemap.xml（供 Google / Bing）
// 从源头遍历文章与独立页，剔除归档/标签/分类聚合页后输出 XML。
// 百度站长已放弃收录，不再生成 baidusitemap.xml。
// 位置：仓库根目录 scripts/ 下
// ============================================================

'use strict';

const SITE = (hexo.config.url || '').replace(/\/+$/, '');
// 聚合页路径：archives / tags / categories 主页及子页
const BAD = /^\/?(archives|tags|categories|404)(\/|$)/;
// 静态资源扩展名：CSS/JS/图片/字体/音视频等不进 sitemap（不含 html，避免误杀文章页）
const ASSET = /\.(css|js|json|xml|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|eot|mp4|mp3|pdf|txt|zip)$/i;

function ts(x) {
  const d = x.updated || x.date || new Date();
  return d ? new Date(d).getTime() : 0;
}

function entry(p) {
  let loc = p.permalink || (SITE + '/' + (p.path || ''));
  loc = encodeURI(loc);
  let lastmod = '';
  try { lastmod = new Date(p.updated || p.date || new Date()).toISOString().slice(0, 10); } catch (e) {}
  return { loc, lastmod };
}

function collect(locals) {
  return []
    .concat(locals.posts.toArray(), locals.pages.toArray())
    .filter(function (p) {
      if (!p) return false;
      if (p.layout === '404') return false;
      const path = String(p.path || '');
      if (ASSET.test(path)) return false;
      return !BAD.test(path);
    })
    .sort(function (a, b) { return ts(b) - ts(a); })
    .map(entry);
}

function sitemapXml(entries, today) {
  const urls = entries.map(function (e) {
    return '  <url>\n' +
      '    <loc>' + e.loc + '</loc>\n' +
      (e.lastmod ? '    <lastmod>' + e.lastmod + '</lastmod>\n' : '') +
      '    <changefreq>monthly</changefreq>\n' +
      '    <priority>0.6</priority>\n' +
      '  </url>';
  }).join('\n');
  const home = '  <url>\n' +
    '    <loc>' + SITE + '/</loc>\n' +
    '    <lastmod>' + today + '</lastmod>\n' +
    '    <changefreq>daily</changefreq>\n' +
    '    <priority>1.0</priority>\n' +
    '  </url>';
  return '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
    urls + '\n' + home + '\n</urlset>';
}

hexo.extend.generator.register('clean_sitemap', function (locals) {
  const today = new Date().toISOString().slice(0, 10);
  const entries = collect(locals);
  return [
    { path: 'sitemap.xml', data: sitemapXml(entries, today) }
  ];
});
