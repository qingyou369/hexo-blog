// ============================================================
// inlink.js —— 自动给每篇文章末尾追加站内重点页内链
// 用法：放到 Hexo 仓库根目录的 scripts/ 文件夹下，无需改其他文件
// 作用范围：只处理 _posts 下的文章，页面/归档/分类不动
// ============================================================

hexo.extend.filter.register('before_post_render', function (data) {
    if (!data || !data.content) return data;
  
    // 只处理 _posts 文章；data.source 形如 "_posts/xxx.md"
    if (data.source && !/^_posts\//.test(data.source)) return data;
  
    // 文章里已经链过 /buy/ 就不重复加
    if (/\/buy\//.test(data.content)) return data;
  
    data.content = data.content +
      '\n\n---\n完整价目表与规格对照：[购买与价目表](/buy/) ｜ 脐橙速查卡：[四张速查卡](/cards/)\n';
  
    return data;
  });
  