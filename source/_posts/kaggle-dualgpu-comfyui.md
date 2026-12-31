title: Kaggle 双卡 GPU 跑 ComfyUI 视频：两张 T4 协同，1280×736 实测流程
permalink: posts/kaggle-dualgpu-comfyui/
categories: 教程
tags:
  - Kaggle
  - ComfyUI
  - AI视频
  - 免费GPU
  - MiniMax
description: >-
  Kaggle 开 T4×2 跑 ComfyUI 视频生成：一键脚本部署、双卡工作流怎么选、百万像素 0.8/0.9/0.98 怎么定，附已验证的
  1280×736 4 秒参数与没验证部分的说明。
cover: /img/covers/cover-kaggle-dualgpu.webp
faq:
  - q: Kaggle 开两张 T4，显存会自动合起来变成 30 GiB 吗？
    a: 不会。每张卡的上限仍然各是 15 GiB，两份模型要分别放到两张卡上，靠改过的双卡工作流做切分。模板不会因为你开了双卡就自动拆模型。
  - q: 只开 T4×2，不换工作流行不行？
    a: 不行。Kaggle 里开双卡只是把两张卡给你，ComfyUI 里还得选对应的双卡工作流，否则跑的仍是单卡，显存也只用到一张。
  - q: 临时网址打不开怎么办？
    a: 手动复制脚本输出的完整网址，粘贴到浏览器地址栏回车，不要直接点链接。能进到左侧有工作流入口的界面就算部署成功。
  - q: 0.98 档位（1344×768）能正常跑吗？
    a: 没有验证结果。这次演示里确认成功的最高档位是 0.9，对应 1280 × 736。0.98 属于可以自己试的档位，试不出来就退回 0.9。
  - q: 免费额度每周能用多久？
    a: 演示里说 Kaggle 每周最多约 30 小时免费 GPU 时间，一周后重置。具体额度以你账号里显示的为准，用完只能等下周。
  - q: 速度真的快将近一倍吗？
    a: 这是原作者的说法，没有同分辨率、同时长下的单卡对照数据。所以本文把它当参考信息，不当结论；能确认的只有分辨率上限提高了。
nanoid: rIBSRpPi
date: 2026-12-31 20:00:00
---

> <strong>一句话答案</strong>：Kaggle 能把 GPU 开到 T4×2，但两张卡的显存不会自动合成一块，必须用改过的双卡工作流分别吃卡。已经跑通的配置是百万像素 0.9 加 4 秒，出 1280 × 736 的视频，免费额度每周约 30 小时。

这套流程整理自一份演示，我把能照着做的地方拆成了步骤，把没验证过的地方单独标出来。所以你在文中会看到两种句子：「已经跑通」和「我没验证」，后者不建议当成结论用。

## 一、先说清楚：双卡到底解决了什么

单卡跑视频生成，卡在显存上。ComfyUI 里把百万像素往上调一点，模型就装不进 15 GiB，报显存不足直接中断。

两张 T4 加起来是 30 GiB 左右，腾出的空间就能撑更高的分辨率。这次演示里真正跑通的最高一档是：

| 项目 | 结果 |
|---|---|
| GPU 配置 | T4 ×2 |
| 单卡显存上限 | 15 GiB |
| 双卡显存合计 | 约 30 GiB |
| 百万像素 | 0.9 |
| 视频分辨率 | 1280 × 736 |
| 视频时长 | 4 秒 |
| 运行结果 | 正常出片 |

同一份演示里，此前单卡跑的时候，百万像素只到 0.2 就已经有些吃力。这就是双卡最实在的收益：<strong>能上的分辨率档位不一样了。</strong>

至于速度，原作者反馈说优化后快了将近一倍，但没有给出同参数下的对照数据，所以这条我只当参考，不当结论。

## 二、两张 T4 的显存会不会自动加成 30 GiB

不会。这是最容易误解的一点。

Kaggle 把两张卡给你，每张卡在系统里显示的显存上限仍然是 15 GiB，不是一个 30 GiB 的大池子。模型要分开放在两张卡上，中间靠通信对齐，这件事得由工作流里的节点来做。

所以流程里有两个动作，缺一不可：

1. 在 Kaggle 里把 GPU 设成 `T4 ×2`；
2. 在 ComfyUI 里选<strong>双卡工作流</strong>。

只做第一步，跑的还是单卡。

## 三、准备工作：三样东西

| 项目 | 用什么 | 干什么 |
|---|---|---|
| 运行环境 | Kaggle Notebook | 跑部署脚本 |
| 操作界面 | ComfyUI | 选工作流、调参数、出片 |
| 视频模型 | MiniMax-H3 | 生成视频 |
| 外网访问 | Cloudflare 免费隧道 | 把 Kaggle 里的服务映射成临时网址 |

另外还要准备两件小的：一个能登录的 Kaggle 账号，一句写好的提示词，或者一张要转成视频的图。

Kaggle 的入口在 [kaggle.com/work/code](https://www.kaggle.com/work/code)。没账号的先注册，这一篇不展开。

## 四、开双卡：Notebook 五步

<strong>第一步，进个人工作区。</strong>登录后左侧菜单点 `Your Work`。第一次用这里是空的，需要先建一个。

<strong>第二步，建 Notebook。</strong>点 `Create`，选 `Notebook`。默认会带一段示例内容，不用管，先配 GPU。

<strong>第三步，打开设置。</strong>在 Notebook 右上角打开 `Settings`，找到 GPU 那一项。

<strong>第四步，选 `GPU T4 ×2`。</strong>注意是双卡，不是单张 T4。选完点 `Turn on` 确认。

<strong>第五步，核对。</strong>确认设置里显示的是 `T4 ×2`，其他保持默认。

这里有个坑：如果你已经开着一个跑起来的会话，是开不了第二个的。先看是不是有会话在跑，关掉再开。

## 五、一键脚本：自动装 ComfyUI 并开隧道

脚本一千三百多行，贴进正文没法读，我把它单独放在站内，右键另存成 `.py` 就行：[下载双卡一键运行脚本](/file/comfyui-h3-dualgpu.py)。

用法只有四步：

1. 打开脚本，全选复制；
2. 粘贴到 Kaggle Notebook 的一个代码单元里；
3. 点代码单元左边的运行按钮；
4. 等它自己跑完。

它会依次做三件事：下载模型和依赖文件、装 ComfyUI、用 Cloudflare 免费隧道把服务映射成一个临时网址。整个过程不用你手动一个个装。

<strong>跑完之后，输出里会有一行 `https://xxxx.trycloudflare.com` 这样的网址。</strong>这就是你的 ComfyUI 入口，复制它，别关这个单元。

## 六、临时网址打不开怎么办

这个坑我见过不止一个人踩：直接点输出里那条链接，浏览器蹦出空白页或者报错。

原因是链接在终端里被截断或者带了多余字符。做法很简单：

1. 手动选中整条网址，`Ctrl+C` 复制；
2. 点地址栏，`Ctrl+A` 全选，`Ctrl+V` 粘贴；
3. 回车。

能进到一个左边有「工作流」入口的界面，就算通了。进不去就检查脚本是不是还在跑、那条临时网址有没有过期。

## 七、选工作流：这一步选错就白开双卡

进 ComfyUI 之后点左侧的「工作流」，会看到一个列表。<strong>列表里不是所有工作流都是双卡的</strong>，选错了等于白折腾。

演示里能用的两个：

| 工作流 | 输入什么 | 用途 |
|---|---|---|
| 文生视频 | 提示词 | 从文字描述生成视频 |
| 图生视频 | 一张图 | 把图变成视频 |

靠 `T2V`、`VAE2` 这类标识去找对应的双卡版。完整的工作流名称演示里没给全，你按标识找，列表里另外两个这次不用。

下面以文生视频为例。

## 八、参数怎么定：0.8、0.9、0.98 三档

打开双卡文生视频工作流，先找百万像素那个参数。它决定出片分辨率：

| 百万像素 | 对应分辨率 | 状态 |
|---|---|---|
| 0.8 | 演示里没写具体数值 | 有画面展示，周围景物和汽车看着自然 |
| 0.9 | 1280 × 736 | 已验证，能正常出 4 秒视频 |
| 0.98 | 1344 × 768 | 参数里的最高档，没有验证结果 |

<strong>第一次跑，直接用 0.9 加 4 秒这组。</strong>确认工作流本身没问题，再去试别的档位。0.98 我没验证过，跑崩了退回 0.9 就行。

像素越高，画面越清楚，生成也越慢，这个得自己权衡。

时长这一栏这次选的是 4 秒，更长的没试。

提示词直接用这段，四秒四段，一段一秒：

```text
A spectacular 4-second photorealistic cinematic VFX sequence, captured in a single continuous shot.

0-1s: A mysterious golden energy sphere materializes in the middle of an empty city street. The surrounding air violently distorts, bending light and architectural reflections through gravitational lensing.

1-2s: Reality suddenly fractures like enormous sheets of glass. Hundreds of transparent spatial fragments break apart and float toward the camera, revealing a swirling cosmic nebula behind the shattered dimension.

2-3s: The energy sphere rapidly implodes and releases a massive circular shockwave. Asphalt fragments, dust, sparks and suspended debris spiral outward with realistic physical interactions.

3-4s: The fractured space violently collapses into a brilliant golden singularity, followed by an instantaneous flash of white light. As the light fades, the entire street is revealed to have transformed into a breathtaking alien landscape.

Hollywood blockbuster visual effects, realistic refraction, gravitational lensing, volumetric energy, intricate particle simulation, physically accurate destruction, dynamic lighting, seamless environmental transformation, smooth camera movement, cinematic motion blur, ultra-detailed 4K, no cuts, no text.
```

粘进提示词框，其他参数先默认，点「运行」。

跑的时候盯一眼 Kaggle 那边的 GPU 状态，看两张卡是不是都在动。<strong>这里要说明：演示没有给具体的 GPU 利用率，所以「两张卡持续满载」这句话我不写，只能说确实协同出片了。</strong>

## 九、片子在哪，怎么拿下来

别去 Kaggle 的文件目录里翻。ComfyUI 里就能直接下载：

1. 点「媒体资产」；
2. 找到刚出的那条；
3. 点开看效果；
4. 点下载，存到本地。

下来之后核对四件事：分辨率是不是 1280 × 736、时长是不是 4 秒、近景细节糊不糊、整体跟提示词对不对得上。

## 十、单卡和双卡，差别到底在哪

| 对比项 | 单卡 | 双卡 T4 |
|---|---|---|
| 参与运行的 GPU | 1 张 | 2 张 |
| 百万像素 | 0.2 时已有些吃力 | 0.9 仍可正常运行 |
| 已确认分辨率 | 演示未给 | 1280 × 736 |
| 已确认时长 | 演示未给 | 4 秒 |
| 生成速度 | 作为对照 | 原作者反馈快了将近一倍 |

六条边界，写在这里免得你踩：

- <strong>显存不合并</strong>：合计约 30 GiB，但每张卡还是 15 GiB。
- <strong>0.9 不是极限</strong>：只是这次验证成功的最高档，不代表双卡的真实上限。
- <strong>0.98 没验证</strong>：1344 × 768 能不能稳定出片，得自己试。
- <strong>时长只到 4 秒</strong>：更长的没测。
- <strong>满载没测</strong>：协同出片确认了，持续满载没测。
- <strong>额度有数</strong>：每周约 30 小时，调高分辨率会明显吃时间，别一上来就试最贵的档。

## 十一、常见问题

<strong>Kaggle 开两张 T4，显存会自动合起来变成 30 GiB 吗？</strong>
不会。每张卡上限仍然各是 15 GiB，两份模型要分别放到两张卡上，靠改过的双卡工作流做切分。

<strong>只开 T4×2，不换工作流行不行？</strong>
不行。Kaggle 里开双卡只是把两张卡给你，ComfyUI 里还得选对应的双卡工作流。

<strong>临时网址打不开怎么办？</strong>
手动复制完整网址，粘贴到地址栏回车，别直接点链接。

<strong>0.98 档位（1344×768）能正常跑吗？</strong>
没有验证结果。这次确认成功的最高档位是 0.9，0.98 属于可以自己试的档位。

<strong>免费额度每周能用多久？</strong>
演示里说是每周约 30 小时，一周后重置，以你账号里显示的为准。

<strong>速度真的快将近一倍吗？</strong>
原作者的说法，没有同参数对照数据。能确认的只有分辨率上限提高了。

## 十二、接着看

- 想先跑单卡的 ComfyUI 生图：[Kaggle 免费 GPU 跑 ComfyUI 完整流程](/posts/kaggle-comfyui-flux1/)
- 想跑单卡的视频：[Kaggle 免费 GPU 跑 MiniMax-H3 完整流程](/posts/kaggle-minimax-h3/)
- 出了片子想剪成能发的短视频：[5图5提示词一键生成15秒开箱视频](/posts/5tu-15miao-shipin/)
- 拍了片子不知道拿来干嘛：[果农怎么做 AI 商品图和短视频](/posts/nongfu-ai-xuanchuan/)
