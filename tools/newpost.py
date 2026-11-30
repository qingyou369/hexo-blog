#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
newpost.py —— 新建文章一条命令：生成封面 + 写好 front-matter

用法（在仓库根目录执行）：
    python3 scripts/newpost.py \
      --slug gannan-qicheng-shougoushang-fenji-dingjia \
      --title "赣南脐橙收购商怎么分级定价？果农视角的 5 个指标" \
      --cover-title "收购商怎么分级定价？" \
      --cover-sub "果农视角的 5 个指标" \
      --chips "果径,糖度,果面,次果率,装箱" \
      --tag "赣南脐橙 · 实操记录" \
      --cat 赣南脐橙

产出：
    source/img/covers/cover-<slug>.webp      # 1200×630 封面
    source/_posts/<slug>.md                  # 带 cover / top_img 的骨架文章

注意：
    - 重复执行不会覆盖已有 md（除非加 --force）
    - 封面每次都重画
"""

import argparse
import datetime
import os
import subprocess
import sys

TPL = """---
title: {title}
date: {date}
categories: {cat}
tags:
  - {cat}
description: "{desc}"
cover: /img/covers/{coverfile}
top_img: /img/covers/{coverfile}
permalink: posts/{slug}/
abbrlink: {abbr}
---

<!-- 开头 100 字内先给结论，GEO/搜索摘要会直接抓这段 -->

## 一、先说结论

（在这里写 3–5 行结论，让读者和搜索引擎都能一眼拿到要点）

## 二、{q1}

## 三、{q2}

## 四、{q3}

## 五、常见问题

**Q：**
A：

**Q：**
A：

---

想直接买果 / 聊具体情况的，加微信说清楚「要什么规格、几箱、什么时候要」，我先报价再动手。
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--slug', required=True)
    ap.add_argument('--title', required=True)
    ap.add_argument('--cover-title', default='')
    ap.add_argument('--cover-sub', default='')
    ap.add_argument('--chips', default='')
    ap.add_argument('--tag', default='赣南脐橙 · 实操记录')
    ap.add_argument('--cat', default='赣南脐橙')
    ap.add_argument('--desc', default='')
    ap.add_argument('--date', default='')
    ap.add_argument('--force', action='store_true')
    a = ap.parse_args()

    root = os.getcwd()
    coverfile = 'cover-%s.webp' % a.slug
    coverpath = os.path.join(root, 'source', 'img', 'covers', coverfile)

    ctitle = a.cover_title or a.title
    if len(ctitle) > 22:
        ctitle = ctitle.split('？')[0].split('?')[0][:20]

    here = os.path.dirname(os.path.abspath(__file__))
    cmd = [sys.executable, os.path.join(here, 'make_cover.py'),
           '--title', ctitle, '--out', coverpath, '--tag', a.tag]
    if a.cover_sub:
        cmd += ['--sub', a.cover_sub]
    if a.chips:
        cmd += ['--chips', a.chips]
    subprocess.run(cmd, check=True)

    mdp = os.path.join(root, 'source', '_posts', a.slug + '.md')
    if os.path.exists(mdp) and not a.force:
        print('⚠️  %s 已存在，未覆盖（要覆盖加 --force）' % mdp)
    else:
        date = a.date or datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        desc = a.desc or (a.title if len(a.title) <= 60 else a.title[:58] + '……')
        open(mdp, 'w', encoding='utf-8').write(TPL.format(
            title=a.title, date=date, cat=a.cat, desc=desc,
            coverfile=coverfile, slug=a.slug,
            abbr=abs(hash(a.slug)) % 1000000,
            q1='（第一个信源问题）', q2='（第二个信源问题）', q3='（第三个信源问题）'))
        print('✅ %s' % mdp)

    print("""
下一步：
  hexo generate > /tmp/build.log 2>&1 && git add -A && git commit -m "post: %s" && git push
  node scripts/indexnow-push.js      # 发新文才推一次
""" % a.slug)


if __name__ == '__main__':
    main()
