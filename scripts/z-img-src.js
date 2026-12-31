/**
 * scripts/z-img-src.js  ·  极搜 GEO 修图脚本
 *
 * 解决的问题：
 *   AnZhiYu 主题开了懒加载，页面里的 <img> 真实地址写在 data-lazy-src，
 *   src 是一个 1×1 的 base64 占位 GIF。人能看（JS 会替换），
 *   但 GPTBot / PerplexityBot / OAI-SearchBot / 头条蜘蛛这类不执行 JS 的
 *   AI 爬虫拿不到图片地址，等于图片对生成式搜索完全不可见。
 *
 * 做法：
 *   渲染完成后把 data-lazy-src 的真实地址提升到 src，
 *   同时补 loading="lazy" / decoding="async"，保留 data-lazy-src 不影响主题 JS 与灯箱。
 *
 * 只处理带 data-lazy-src 的 <img>，不碰其他标签；无 data-lazy-src 的页面原样返回。
 */

'use strict';

var LAZY_ATTR = /data-lazy-src=\s*(["'])(.*?)\1/;
var PLACEHOLDER_SRC = /src=\s*(["'])data:image\/[^"']*\1/;

function fixImg(tag) {
  var m = tag.match(LAZY_ATTR);
  if (!m) return tag;
  var real = (m[2] || '').trim();
  if (!real || /^data:/i.test(real)) return tag;

  var out = tag;

  if (PLACEHOLDER_SRC.test(out)) {
    out = out.replace(PLACEHOLDER_SRC, 'src="' + real + '"');
  } else if (!/\ssrc=/.test(out)) {
    out = out.replace(/^<img/i, '<img src="' + real + '"');
  }

  if (!/\sloading=/.test(out)) out = out.replace(/^<img/i, '<img loading="lazy"');
  if (!/\sdecoding=/.test(out)) out = out.replace(/^<img/i, '<img decoding="async"');

  return out;
}

hexo.extend.filter.register('after_render:html', function (str) {
  if (typeof str !== 'string' || str.indexOf('data-lazy-src') === -1) return str;
  return str.replace(/<img\b[^>]*>/gi, fixImg);
});
