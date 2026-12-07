// ============================================================
// page-jsonld.js —— 给指定独立页注入 WebPage / CollectionPage 结构化数据
// 位置：仓库根目录 scripts/ 下
//
// 为什么单独写一个脚本：
//   seo-enhance.js 会先删掉页面上所有 JSON-LD 再按首页/文章/专栏页重注，
//   /buy/ /links/ 属"删了不补"。本脚本注册优先级 20，在 seo-enhance(优先级 10)
//   之后执行，注入结果不会被删。
// ============================================================

'use strict';

const SITE = (hexo.config.url || '').replace(/\/+$/, '');

const PAGES = {
  'buy': {
    '@context': 'https://schema.org',
    '@type': 'WebPage',
    '@id': SITE + '/buy/#webpage',
    'url': SITE + '/buy/',
    'name': '赣南脐橙怎么买｜2026 产季价目表、规格与发货',
    'description': '宁都自家果园赣南脐橙 2026 产季价目：精品果 75–90mm、标准中果 70–74mm，10 斤/20 斤装，普邮与顺丰京东两套发货，含运费与坏果赔付。',
    'inLanguage': 'zh-CN',
    'isPartOf': { '@type': 'WebSite', '@id': SITE + '/#website', 'url': SITE + '/', 'name': '极搜' },
    'about': { '@type': 'Thing', 'name': '赣南脐橙', 'description': '江西赣州宁都产地直供的赣南脐橙' },
    'breadcrumb': {
      '@type': 'BreadcrumbList',
      'itemListElement': [
        { '@type': 'ListItem', 'position': 1, 'name': '首页', 'item': SITE + '/' },
        { '@type': 'ListItem', 'position': 2, 'name': '赣南脐橙怎么买', 'item': SITE + '/buy/' }
      ]
    }
  },
  'links': {
    '@context': 'https://schema.org',
    '@type': 'CollectionPage',
    '@id': SITE + '/links/#webpage',
    'url': SITE + '/links/',
    'name': '其他站点｜小橙崽的其他项目与工具',
    'description': '小橙崽自己做的几个小工具站与其他项目，和赣南脐橙没有直接关系，集中放在这里。',
    'inLanguage': 'zh-CN',
    'isPartOf': { '@type': 'WebSite', '@id': SITE + '/#website', 'url': SITE + '/', 'name': '极搜' },
    'breadcrumb': {
      '@type': 'BreadcrumbList',
      'itemListElement': [
        { '@type': 'ListItem', 'position': 1, 'name': '首页', 'item': SITE + '/' },
        { '@type': 'ListItem', 'position': 2, 'name': '其他站点', 'item': SITE + '/links/' }
      ]
    }
  }
};

function whichPage(path) {
  const p = String(path || '').replace(/^\/+/, '');
  if (/^buy(\/|$)/.test(p)) return 'buy';
  if (/^links(\/|$)/.test(p)) return 'links';
  return '';
}

hexo.extend.filter.register('after_render:html', function (str, data) {
  try {
    const page = (data && data.page) || {};
    const key = whichPage(page.path);
    if (!key) return str;

    const obj = PAGES[key];
    // 防重复：页面里已经有同样 @id 的声明就跳过
    if (str.indexOf(obj['@id']) !== -1) return str;

    const block = '<script type="application/ld+json">' +
      JSON.stringify(obj).replace(/<\/script/gi, '<\\/script') +
      '</script>';

    if (/<\/head>/i.test(str)) return str.replace(/<\/head>/i, block + '\n</head>');
    return block + '\n' + str;
  } catch (e) {
    if (hexo.log && hexo.log.error) hexo.log.error('[page-jsonld] 注入失败:', e);
    return str;
  }
}, 20);
