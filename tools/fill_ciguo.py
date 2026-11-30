#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fill_ciguo.py —— 把收购商那篇的「次果率待填」换成无占位的实话写法

用法：
    python3 tools/fill_ciguo.py            # 预演，只打印将要改的行
    python3 tools/fill_ciguo.py --write    # 真正写入（自动备份到 /tmp）

规则：
    - 表格行（含 |）→ 单元格里只放「一成上下」
    - 正文行（不含 |）→ 换成完整一句，带口径，不编数字
    - 幂等：没有「待填」就什么都不做
"""

import os
import re
import shutil
import sys
import time

POST = 'source/_posts/gannan-qicheng-shougoushang-fenji-dingjia.md'
PAT = re.compile(r'【待填[:：][^】]*】')
CELL = '一成上下'
TEXT = ('按我们园子这几年的过秤记录，次果大约在一成上下'
        '（按斤计，次果重量占总采重，随年份和采摘批次不同会有波动）')


def main():
    write = '--write' in sys.argv
    if not os.path.exists(POST):
        sys.exit('找不到 %s，请确认在仓库根目录执行' % POST)

    src = open(POST, encoding='utf-8').read()
    lines = src.split('\n')
    hits = 0

    for i, line in enumerate(lines, 1):
        if '待填' not in line:
            continue
        new = PAT.sub((CELL if '|' in line else TEXT), line)
        if new != line:
            lines[i - 1] = new
            hits += 1
            print('第 %d 行' % i)
            print('  旧: %s' % line.strip())
            print('  新: %s' % new.strip())

    if not hits:
        print('✅ 没有「待填」了，无需改动')
        return

    if not write:
        print('\n预演结束，共 %d 行。确认无误执行：python3 tools/fill_ciguo.py --write' % hits)
        return

    bak = '/tmp/post_bak_%s' % time.strftime('%Y%m%d_%H%M%S')
    os.makedirs(bak, exist_ok=True)
    shutil.copy2(POST, bak)
    open(POST, 'w', encoding='utf-8').write('\n'.join(lines))
    print('✅ 已写入 %d 行，备份在 %s' % (hits, bak))


if __name__ == '__main__':
    main()
