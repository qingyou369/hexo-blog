/**
 * z-auto-cover.js —— 每篇文章自动兜底封面
 *
 * 规则（before_generate 阶段执行，不改源文件）：
 *   1. 有 top_img  → 不动
 *   2. 无 top_img 但 cover 有 → top_img = cover（文章页顶部大图直接复用卡片图）
 *   3. 两个都没有 → 按分类给默认图：
 *        赣南脐橙 → cover-orange-harvest.webp
 *        教程     → cover-kaggle-comfyui.webp
 *        其他     → cover-orange-harvest.webp
 *
 * 这样做的好处：新文章即使忘了写 cover 也不会出现"没有封面"或 404，
 * 而写了 cover 的文章，顶部大图会自动跟着卡片图走。
 */

const DEFAULTS = {
  '赣南脐橙': '/img/covers/cover-orange-harvest.webp',
  '教程': '/img/covers/cover-kaggle-comfyui.webp',
  'fallback': '/img/covers/cover-orange-harvest.webp',
};

hexo.extend.filter.register('before_generate', function () {
  const posts = this.locals.get('posts');
  if (!posts || !posts.length) return;

  let fixedTop = 0;
  let fixedAll = 0;

  posts.forEach(function (post) {
    const cover = post.cover || '';
    const topImg = post.top_img || post.topimg || '';

    if (topImg) return;                       // 已配置，不动

    if (cover) {
      post.top_img = cover;                   // 复用卡片图
      fixedTop++;
      return;
    }

    // 两个都没有：按分类兜底
    let cat = '';
    if (post.categories && post.categories.length) {
      cat = post.categories.toArray ? post.categories.toArray()[0].name : String(post.categories);
    }
    post.cover = DEFAULTS[cat] || DEFAULTS.fallback;
    post.top_img = post.cover;
    fixedAll++;
  });

  if (fixedTop || fixedAll) {
    hexo.log.info('[auto-cover] 补 top_img %d 篇，补默认封面 %d 篇', fixedTop, fixedAll);
  }
});
