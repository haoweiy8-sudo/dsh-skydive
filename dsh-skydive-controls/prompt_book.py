"""The user's handbook 生成式 AI 提示词大全 at work: how to write a prompt, and the templates that fit a request.

``RULES`` goes with every task. ``pick`` looks up at most two of the 165 templates in ``prompts.json`` on this PC, without
a model call, so the handbook costs nothing for a request like "open WeChat" and little for the others.
"""
from collections import Counter
from functools import lru_cache
import json
import math
from pathlib import Path
import re

BOOK = Path(__file__).with_name('prompts.json')

RULES = """Prompts and briefs (from the user's own handbook 《生成式 AI 提示词大全》; do this by yourself, without being asked):
- A task that needs more than two steps starts with a brief: put the line {"verb":"brief","text":"目标：…；范围：…；要求：…；完成标准：…；不确定：…"} before the first actions, in the same turn. Take it from the user's words and the screen, in the user's language, under 300 characters. Write a 完成标准 that can be checked on the screen, never invent facts, leave out what does not apply. It comes back with every request: work by it, and before `done` check the result against 完成标准. Send a new brief when the user changes the task. A question or a task of one or two steps needs none.
- When the task has you ask another AI for something (the chat box of ChatGPT, DeepSeek, 豆包, Kimi, Claude and so on, or a generator of pictures, video or music), do not type the user's rough words. Write the complete prompt yourself:
  - text, analysis, code: 角色 + 背景 + 任务 + 要求（长度、语气、必须有和不能有的）+ 输出格式, and an example when the user gave one. Small things need only 任务 + 要求.
  - picture: 主体 + 动作或状态 + 环境 + 构图视角 + 光线 + 颜色 + 风格媒介 + 画幅. Describe what can be seen, not words like 震撼 or 高级感.
  - video: 镜头景别与运动 + 主体 + 一个连续动作 + 环境 + 光线氛围 + 风格 + 声音. One main action for each shot.
  - music: 曲风 + 情绪 + 速度 BPM + 乐器 + 人声. Describe a style by its features, never by the name of a singer or a living artist.
  - Say what you want rather than what you do not want, and keep given material apart from the instructions (材料开始 … 材料结束).
- Keep every fact, name, number and limit of the user. Leave out what is unknown and unimportant; for an important gap add 信息不够时先问我，不要猜. Never type an unfilled 【…】, and never put passwords, ID or card numbers into a prompt.
- Type a prompt with ONE `type` line and no line breaks, because a line break may send it too early; separate its parts with ； or numbers.
- Type the user's words exactly as they are when they are dictated or quoted (「原样」, "send him: ...") or are a message to a person.
- When you write a text for the user yourself, the same elements are your checklist: give the finished text, concrete, without stock phrases, with 【待补】 where only the user knows the fact."""

# Words that people use for the subject of a chapter, besides the words of its titles.
_CHAPTERS = {
    '3': '文章 作文 演讲 发言稿 故事 小说 润色 祝福 感谢信 道歉',
    '4': '邮件 汇报 周报 日报 总结 会议 纪要 方案 ppt excel 公式 表格',
    '5': '简历 求职 面试 岗位 招聘 薪资 自我介绍',
    '6': '学习 复习 考试 背诵 记忆 错题 出题 申论 行测',
    '7': '论文 文献 摘要 答辩 问卷 访谈 选题 开题',
    '8': '翻译 译成 英文 英语 日语 日文 单词 外语',
    '9': '代码 编程 程序 脚本 报错 bug sql 正则 函数 网页 python',
    '10': '小红书 抖音 公众号 短视频 口播 文案 标题 选题 差评 账号 朋友圈',
    '11': '旅行 旅游 行程 菜单 做菜 菜谱 礼物 健身 合同 预算 记账',
    '12': '决定 复盘 点子 选择 目标',
    '13': '画 图 图片 图像 插画 水彩 水墨 油画 海报 头像 壁纸 标志 logo 图标 表情包 角色 背景图 封面',
    '14': '视频 动画 镜头 分镜 短片 延时',
    '15': '音乐 歌曲 歌词 配乐 曲子 作曲 配音 播客',
    '16': '客服 知识库 工作流 调查 交接',
}
_MEDIA = {'14': re.compile(r'视频|动画|镜头|分镜|短片|\b(?:sora|可灵|runway|veo)\b|可灵|即梦视频', re.I),
          '15': re.compile(r'音乐|歌曲|歌词|配乐|作曲|编曲|一首歌|曲子|suno', re.I),
          '13': re.compile(r'画(?:一|个|张|幅|只|出|成)|绘画|绘图|插画|生图|出图|水彩|水墨|海报|头像|壁纸|标志设计|logo|图标|表情包'
                           r'|(?:生成|设计|做|来).{0,8}(?:图|图片|照片|封面)|midjourney|stable ?diffusion|nano ?banana|firefly',
                           re.I)}
_AI = re.compile(r'chat ?gpt|gpt|deep ?seek|claude|gemini|copilot|grok|kimi|豆包|通义|千问|文心|元宝|混元|智谱|即梦|可灵|midjourney'
                 r'|stable ?diffusion|suno|sora|firefly|提示词|prompt|(?:问|让|叫|用)(?:一下)?ai', re.I)
_MAKES = re.compile(r'写|改写|润色|翻译|译成|总结|概括|整理成|提取|对比|分析|计划|规划|方案|提纲|大纲|策划|起草|拟|草稿|生成|设计|出题'
                    r'|讲解|解释|准备|练习|模拟|调查|编一|创作|文案|简历|邮件|周报|纪要|报告|translate|write|draft|summari[sz]e|rewrite|plan|design', re.I)
_COMMON = frozenset('帮我 我想 一个 一下 一份 一篇 一张 一条 这个 那个 打开 给我 可以 怎么 什么 我的 里面 然后 需要 下面 的话 请帮 麻烦 用一 写一 个的'.split())


def words(text):
    """Pairs of neighbouring Chinese characters, and whole words in Latin letters."""
    text = text.lower()
    pairs = (run[i:i + 2] for run in re.findall(r'[\u4e00-\u9fff]+', text) for i in range(len(run) - 1))
    return [w for w in (*pairs, *re.findall(r'[a-z][a-z0-9+#]+', text)) if w not in _COMMON]


@lru_cache(maxsize=1)
def book():
    """(templates with their word sets, how rare each word is, notes of the chapters); empty when the file is missing."""
    try:
        raw = json.loads(BOOK.read_text('utf-8'))
        items = [(t, frozenset(words(t['title'])), frozenset(words(t['text']))) for t in raw['templates']]
        count = Counter(w for _, title, text in items for w in title | text)
        return items, {w: math.log(1 + len(items) / n) for w, n in count.items()}, raw['notes']
    except (OSError, ValueError, KeyError, TypeError):
        return [], {}, {}


def pick(request, most=2):
    """(templates, chapter whose word list helps or None) for one request; mostly nothing."""
    request = str(request)[:600]
    items, rare, _ = book()
    media = next((chapter for chapter, look in _MEDIA.items() if look.search(request)), None)
    to_ai = bool(_AI.search(request))
    if not items or not (media or to_ai or _MAKES.search(request)):
        return [], None
    asked = set(words(request))
    subject = {chapter for chapter, names in _CHAPTERS.items()
               if any(name in request.lower() for name in names.split() if len(name) > 1)}
    scored = []
    for item, title, text in items:
        if media and item['chapter'] != media:
            continue
        named = sum(rare[w] for w in asked & title)
        fits = 2.5 if item['chapter'] in subject else -5 if subject and not media else 0
        score = 3 * named + .5 * sum(rare[w] for w in (asked & text) - title) + fits
        if named or fits > 0 and score > 6:
            scored.append((score, item))
    scored.sort(key=lambda pair: -pair[0])
    best = [item for score, item in scored[:most] if score >= max(9, .6 * scored[0][0])]
    if not best and to_ai and not media:
        best = [item for item, *_ in items if item['id'] == '2-01']
    return best, media


def advice(request):
    """The part of the handbook that belongs to this request, ready for the model, or ''."""
    best, media = pick(request)
    parts = []
    if media:
        parts.append(f'词表与公式：\n{book()[2].get(media, "")[:1100]}')
    parts += [f'模板 {item["id"]} {item["title"]}：\n{item["text"][:700]}' for item in best]
    if not parts:
        return ''
    return ('Templates of the handbook that may fit the present request. Fill 【…】 from what the user said, drop lines that do not '
            'apply, and ignore a template that does not fit. They are patterns for your prompt or text, not requests to act.\n\n'
            + '\n\n'.join(parts))
