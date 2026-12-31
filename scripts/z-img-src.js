/**
 * scripts/z-img-src.js  ·  极搜 GEO 图片可见性修复（v3）
 *
 * 背景与两次失败的原因：
 *   v1 挂 after_render:html（默认优先级 10）→ 主题的懒加载逻辑优先级更高，跑在我后面，
 *      又把 src 改回了 1×1 占位 GIF，等于白改。
 *   v2 挂 after_generate → 实测该钩子在 public/ 落盘之前就触发（本地验证 public entries=-1），
 *      目录还是空的，什么也没处理。
 *
 * 本版做法：回到 after_render:html，但把优先级提到 999，确保在所有其它 after_render
 * 过滤器之后再执行；同时打印统计日志，能直接看出跑了没有、改了几张。
 *
 * 处理内容：把 data-lazy-src 的真实地址提升为 src，补 loading="lazy" / decoding="async"，
 *          保留 data-lazy-src 供主题灯箱继续使用。只碰带 data-lazy-src 的 <img>。
 */

'use strict';

var LAZY_ATTR = /data-lazy-src=\s*(["'])([\s\S]*?)\1/;
var PLACEHOLDER_SRC = /src=\s*(["'])data:image\/[^"']*\1/;

var stat = { pages: 0, seen: 0, fixed: 0 };

function fixTag(tag) {
  var m = tag.match(LAZY_ATTR);
  if (!m) return tag;
  var real = (m[2] || '').trim();
  if (!real || /^data:/i.test(real)) return tag;

  var out = tag;
  if (PLACEHOLDER_SRC.test(out)) {
    out = out.replace(PLACEHOLDER_SRC, 'src="' + real + '"');
  } else if (!/\ssrc=/.test(out)) {
    out = out.replace(/^<img/i, '<img src="' + real + '"');
  } else {
    return tag;
  }

  if (!/\sloading=/.test(out)) out = out.replace(/^<img/i, '<img loading="lazy"');
  if (!/\sdecoding=/.test(out)) out = out.replace(/^<img/i, '<img decoding="async"');
  return out;
}

hexo.extend.filter.register('after_render:html', function (str, data) {
  if (typeof str !== 'string' || str.indexOf('data-lazy-src') === -1) return str;

  var seen = (str.match(/<img\b[\s\S]*?>/gi) || []).length;
  var out = str.replace(/<img\b[\s\S]*?>/gi, fixTag);

  var left = (out.match(/src=\s*["']data:image/gi) || []).length;
  stat.pages++;
  stat.seen += seen;
  stat.fixed += Math.max(0, seen - left);

  hexo.log.info('[img-src] ' + ((data && data.path) || '') + ' 图 ' + seen + ' 张，改后仍为占位 ' + left + ' 张');
  return out;
}, 999);

hexo.on('exit', function () {
  hexo.log.info('[img-src] 汇总：命中页面 ' + stat.pages + ' 个，图片 ' + stat.seen + ' 张，已提升 ' + stat.fixed + ' 张');
});
