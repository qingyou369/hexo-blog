#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_cover.py —— 一键生成博客封面（1200×630 WebP）

用法：
    python3 scripts/make_cover.py \
      --title "收购商怎么分级定价？" \
      --sub "果农视角的 5 个指标" \
      --chips "果径,糖度,果面,次果率,装箱" \
      --tag "赣南脐橙 · 实操记录" \
      --out source/img/covers/cover-orange-buyer.webp

要点：
    - 内容装在一个固定 1200×630 的画布里，截图后按画布裁切，绝不留白边
    - 标题按字数自动调号，避免单字掉行
    - 右侧指标竖排编号，左文右图
"""

import argparse
import os
import subprocess
import tempfile
import sys

HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><style>
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{background:#ffffff}}
.page{{
  position:absolute;left:0;top:0;width:1200px;height:630px;overflow:hidden;
  font-family:"Noto Sans CJK SC","Source Han Sans SC","PingFang SC","Microsoft YaHei",sans-serif;
  background:linear-gradient(135deg,#FFF9F2 0%,#FFEFDD 50%,#FFE2C7 100%);
  color:#2A1A10;
}}
.g1{{position:absolute;width:700px;height:700px;border-radius:50%;right:-260px;top:-300px;
  background:radial-gradient(circle,#FFAE68 0%,#FF9A4D44 42%,transparent 68%)}}
.g2{{position:absolute;width:420px;height:420px;border-radius:50%;left:-180px;bottom:-200px;
  background:radial-gradient(circle,#FFCC96 0%,transparent 68%)}}
.bar{{position:absolute;left:0;top:0;width:14px;height:630px;
  background:linear-gradient(180deg,#FF7A18,#FFB067)}}
.left{{position:absolute;left:96px;top:66px;width:680px}}
.tag{{display:inline-block;font-size:22px;letter-spacing:1px;color:#B4501A;
  background:#FFFFFFB8;border:1.5px solid #FFC79A;border-radius:999px;padding:7px 20px}}
.title{{margin-top:30px;font-size:{tsize}px;font-weight:800;line-height:1.22;
  letter-spacing:-0.5px;max-width:680px;text-shadow:0 2px 0 #ffffff70}}
.sub{{margin-top:20px;font-size:28px;color:#9A5C2E;letter-spacing:0.5px}}
.right{{position:absolute;right:74px;top:152px;width:352px}}
.item{{display:flex;align-items:center;gap:14px;background:#FFFFFFE6;border:1px solid #FFD9B8;
  border-radius:13px;padding:12px 16px;margin-bottom:12px;box-shadow:0 5px 14px #B4501A12}}
.num{{font-size:21px;font-weight:800;color:#FF7A18;font-family:ui-monospace,monospace;width:34px}}
.lab{{font-size:26px;font-weight:700;color:#6B3A18}}
.foot{{position:absolute;left:96px;bottom:36px;display:flex;align-items:center;gap:13px}}
.dot{{width:12px;height:12px;border-radius:50%;background:#FF7A18}}
.brand{{font-size:23px;font-weight:700;color:#5B3318}}
.site{{position:absolute;right:74px;bottom:38px;font-size:20px;color:#A87A5A;letter-spacing:0.5px}}
</style></head><body>
<div class="page">
  <div class="g1"></div><div class="g2"></div><div class="bar"></div>
  <div class="left">
    <span class="tag">{tag}</span>
    <div class="title">{title}</div>
    {subhtml}
  </div>
  {chipshtml}
  <div class="foot"><span class="dot"></span><span class="brand">极搜 · 小橙崽</span></div>
  <div class="site">jisou.dpdns.org</div>
</div>
</body></html>
"""

CHROMIUM = ['chromium', 'chromium-browser', 'google-chrome', '/usr/local/bin/chromium', '/usr/bin/chromium']


def find_chromium():
    from shutil import which
    for c in CHROMIUM:
        if c.startswith('/') and os.path.exists(c):
            return c
        if not c.startswith('/'):
            w = which(c)
            if w:
                return w
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--title', required=True)
    ap.add_argument('--sub', default='')
    ap.add_argument('--chips', default='')
    ap.add_argument('--tag', default='赣南脐橙 · 实操记录')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()

    n = len(a.title)
    if n <= 8:
        tsize = 96
    elif n <= 11:
        tsize = 86
    elif n <= 15:
        tsize = 74
    elif n <= 22:
        tsize = 62
    else:
        tsize = 54

    subhtml = '<div class="sub">%s</div>' % a.sub if a.sub else ''

    chips = [c.strip() for c in a.chips.split(',') if c.strip()][:5]
    if chips:
        items = ''.join(
            '<div class="item"><span class="num">%02d</span><span class="lab">%s</span></div>' % (i + 1, c)
            for i, c in enumerate(chips)
        )
        chipshtml = '<div class="right">%s</div>' % items
    else:
        chipshtml = ''

    # 标题里用 \n 可以强制换行，避免出现"差在 / 哪?"这种单字掉行
    title_html = a.title.replace('\\n', '<br>')

    html = HTML.format(tsize=tsize, tag=a.tag, title=title_html, subhtml=subhtml, chipshtml=chipshtml)

    ch = find_chromium()
    if not ch:
        print('ERROR: 找不到 chromium', file=sys.stderr)
        sys.exit(1)

    tmp = tempfile.mkdtemp()
    hp = os.path.join(tmp, 'cover.html')
    open(hp, 'w', encoding='utf-8').write(html)

    raw = os.path.join(tmp, 'raw.png')
    # 窗口比画布高，截图后按画布裁，避免底部白边
    subprocess.run([ch, '--headless=new', '--no-sandbox', '--disable-gpu', '--hide-scrollbars',
                    '--force-device-scale-factor=2', '--window-size=1200,760',
                    '--screenshot=' + raw, 'file://' + hp],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    from PIL import Image
    im = Image.open(raw).convert('RGB')
    im = im.crop((0, 0, 2400, 1260)).resize((1200, 630), Image.LANCZOS)

    os.makedirs(os.path.dirname(a.out) or '.', exist_ok=True)
    im.save(a.out, 'WEBP', quality=88, method=6)
    print('✅ %s  (%dx%d, %d KB)' % (a.out, im.width, im.height, os.path.getsize(a.out) // 1024))


if __name__ == '__main__':
    main()
