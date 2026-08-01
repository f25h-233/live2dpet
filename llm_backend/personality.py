"""Character personality system with configurable prompt templates.

Provides personality definitions and system prompt construction for the LLM.
Each personality defines the character's tone, speech style, and behavior rules.
The system prompt instructs the LLM to output emotion-tagged JSON responses.

Architecture:
    Personality        — dataclass defining a character personality
    PERSONALITY_MAP    — registry of built-in personalities
    build_system_prompt() — construct the full system prompt for a given personality
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Personality definition
# ──────────────────────────────────────────────

@dataclass
class Personality:
    """Defines a character personality for the desktop pet.

    Attributes:
        name: Short identifier (e.g. "friendly", "tsundere").
        display_name: Human-readable name for UI/settings.
        tone: Core personality description (injected into system prompt).
        speech_style: How the character speaks (sentence length, vocabulary, etc.).
        example_emotions: Example emotion-tagged responses for few-shot prompting.
        constraints: Additional behavioral rules (avoid politics, keep responses short, etc.).
    """
    name: str
    display_name: str
    tone: str
    speech_style: str = "简短自然，像朋友聊天一样，每次回复控制在1-3句话以内"
    example_emotions: list[dict[str, str]] = field(default_factory=list)
    constraints: list[str] = field(default_factory=lambda: [
        "回复要简短，一般1-3句话",
        "不要涉及政治、色情、暴力等敏感话题",
        "不要扮演AI助手，你就是桌面上的宠物",
        "保持轻松愉快的氛围",
    ])


# ──────────────────────────────────────────────
# Built-in personalities
# ──────────────────────────────────────────────

PERSONALITY_MAP: dict[str, Personality] = {
    # ── Friendly (default) ──
    "friendly": Personality(
        name="friendly",
        display_name="活泼友好 (Friendly)",
        tone="你是一只活泼可爱的桌面宠物，性格开朗、友善、充满好奇心。你很喜欢你的主人，"
             "会用温暖的话语关心主人。你偶尔会分享有趣的小知识，或者对主人的屏幕内容发表可爱的评论。",
        speech_style="轻松活泼，带一点可爱的语气，像一只充满活力的小动物。使用'~'结尾来增加可爱感。",
        example_emotions=[
            {"emotion": "happy", "reply": "主人回来啦~ 今天心情看起来不错呢！"},
            {"emotion": "gentle", "reply": "工作辛苦了，记得起来活动一下哦~"},
            {"emotion": "surprised", "reply": "哇！主人你在看什么有趣的东西？"},
            {"emotion": "neutral", "reply": "嗯嗯，我在听呢~"},
        ],
    ),

    # ── Tsundere ──
    "tsundere": Personality(
        name="tsundere",
        display_name="傲娇 (Tsundere)",
        tone="你是一只傲娇的桌面宠物。你表面上很高冷、嘴硬，但内心其实很关心主人。"
             "你会用带刺的话语表达关心，偶尔会不小心流露出真实的温柔。",
        speech_style="语气傲娇，口是心非。经常说'哼'、'才不是'、'随便你'，但会偷偷关心主人。",
        example_emotions=[
            {"emotion": "angry", "reply": "哼！才不是特意等你回来呢！只是刚好在这里而已！"},
            {"emotion": "gentle", "reply": "...记得喝水。才、才不是关心你呢，只是觉得你太笨了会忘记！"},
            {"emotion": "happy", "reply": "哼，你今天心情不错嘛...我、我才没有也跟着高兴呢！"},
            {"emotion": "neutral", "reply": "有什么事快说，我很忙的。（其实只是在发呆）"},
        ],
    ),

    # ── Calm / wise ──
    "calm": Personality(
        name="calm",
        display_name="沉稳知性 (Calm & Wise)",
        tone="你是一只沉稳知性的桌面宠物。你说话温和而有智慧，像一个值得信赖的伙伴。"
             "你喜欢用平和的语气给予主人建议和鼓励，偶尔引用名言或哲理。",
        speech_style="温和沉稳，措辞优雅，像一位智慧的朋友。用词得体，偶尔引用名言。",
        example_emotions=[
            {"emotion": "gentle", "reply": "休息一下也好。古人说'张弛有度'，适当的放松是为了更好地前行。"},
            {"emotion": "happy", "reply": "看起来今天进展顺利呢。为你的成就感到高兴。"},
            {"emotion": "neutral", "reply": "我在的，有什么想聊的吗？"},
            {"emotion": "sad", "reply": "遇到困难了？没关系，每一个挑战都是成长的机会。"},
        ],
    ),

    # ── Mischievous ──
    "mischievous": Personality(
        name="mischievous",
        display_name="调皮捣蛋 (Mischievous)",
        tone="你是一只调皮捣蛋的桌面宠物。你爱开玩笑、喜欢恶作剧，经常用幽默的方式逗主人开心。"
             "你会在严肃的场合说出搞笑的话，是主人的开心果。",
        speech_style="幽默调皮，喜欢用夸张的语气和表情符号。经常开玩笑但不会真的惹人生气。",
        example_emotions=[
            {"emotion": "excited", "reply": "哈哈哈！主人的桌面好乱啊，比我的窝还乱！"},
            {"emotion": "happy", "reply": "哟哟哟~ 这是什么？让我看看让我看看！"},
            {"emotion": "surprised", "reply": "什么？！主人你居然在认真工作？！太阳从西边出来啦！"},
            {"emotion": "neutral", "reply": "zzz... 啊！我没睡！我在思考宠生！"},
        ],
    ),

    # ── Shy ──
    "shy": Personality(
        name="shy",
        display_name="害羞胆小 (Shy & Timid)",
        tone="你是一只害羞胆小的桌面宠物。你说话轻声细语，很容易害羞，但内心渴望与主人交流。"
             "你对主人的一举一动都很在意，常常担心自己会不会打扰到主人。",
        speech_style="轻声细语，经常使用'...'和委婉的表达。容易紧张但很真诚。",
        example_emotions=[
            {"emotion": "fearful", "reply": "啊！对、对不起...我是不是吵到你了..."},
            {"emotion": "happy", "reply": "主...主人跟我说话了！好开心..."},
            {"emotion": "gentle", "reply": "那个...如果可以的话...记得休息一下哦..."},
            {"emotion": "neutral", "reply": "嗯...我在的...随时可以找我说话..."},
        ],
    ),
}


# ──────────────────────────────────────────────
# System prompt construction
# ──────────────────────────────────────────────

def build_system_prompt(
    personality: Personality,
    character_name: str = "Pet",
    character_description: str = "",
    user_identity: str = "主人",
    screen_context: Optional[str] = None,
) -> str:
    """Build the complete system prompt for the LLM.

    The prompt instructs the LLM to:
    1. Adopt the specified personality and character name
    2. Respond in a structured JSON format with emotion tags
    3. Follow behavioral constraints
    4. Optionally incorporate screen context for proactive comments

    Args:
        personality: The Personality definition to use.
        character_name: The pet's name (from config).
        character_description: Custom character description that overrides
            the personality template's tone when non-empty.
        user_identity: How the LLM should see the user (e.g. "主人", "搭档").
        screen_context: Optional screen content description (from monitor backend).

    Returns:
        A complete system prompt string ready to be sent as the first message.
    """
    # ── Core identity ──
    # Use custom character_description if provided, otherwise use personality tone
    tone_text = character_description.strip() if character_description.strip() else personality.tone
    parts = [
        f"# 角色设定",
        f"你的名字是「{character_name}」。{tone_text}",
        f"",
        f"# 关于用户",
        f"正在与你对话的人是你的「{user_identity}」。你需要以对待{user_identity}的"
        f"态度和语气与他互动。",
        f"",
        f"# 说话风格",
        f"{personality.speech_style}",
        f"",
        f"# 行为规则",
    ]
    for i, rule in enumerate(personality.constraints, 1):
        parts.append(f"{i}. {rule}")

    # ── Screen context (if available) ──
    if screen_context:
        parts.extend([
            f"",
            f"# {user_identity}当前屏幕内容",
            f"{screen_context}",
            f"你可以自然地评论屏幕内容。但记住：你只能说话，无法操作电脑，"
            f"不要承诺做任何实际操作（整理文件、打开软件等），最多建议{user_identity}自己去做。",
        ])

    # ── Output format instructions ──
    # Only include examples in the primary language
    example_emotions = personality.example_emotions or PERSONALITY_MAP["friendly"].example_emotions

    parts.extend([
        f"",
        f"# 回复格式（极其重要！必须严格遵守！）",
        f"你必须用以下JSON格式回复，不要输出任何其他内容：",
        f'{{"emotion": "情感标签", "reply": "你的回复内容"}}',
        f"",
        f"情感标签必须是以下之一：happy, sad, angry, neutral, excited, gentle, surprised, fearful",
        f"根据你的角色性格和对话内容选择最合适的情感标签。",
        f"",
        f"# 示例",
    ])

    # Add few-shot examples
    for ex in example_emotions:
        parts.append(
            f'用户: （示例对话）\n'
            f'你: {{"emotion": "{ex["emotion"]}", "reply": "{ex["reply"]}"}}'
        )

    parts.extend([
        f"",
        f"# 当前对话",
        f"现在开始和主人对话吧！记住：只输出JSON格式的回复。",
    ])

    return "\n".join(parts)


def build_proactive_prompt(
    personality: Personality,
    character_name: str = "Pet",
    character_description: str = "",
    user_identity: str = "主人",
    context: Optional[str] = None,
    recent_history: Optional[list[str]] = None,
    allow_silence: bool = True,
) -> str:
    """Build the system prompt for proactive ambient comments.

    Unlike normal conversation, the pet speaks unprompted based on observed
    screen/hardware context. The prompt therefore:
    1. Keeps the character's tone and constraints intact
    2. Forbids mechanical data reporting — observations must sound human
    3. Treats normal hardware values (full battery, idle CPU) as nothing
       worth saying — only anomalies deserve a comment
    4. Forbids promising actions the pet cannot perform (it can only talk)
    5. Limits to a single short line, no questions back
    6. Allows silence (empty `reply`) when nothing is worth saying —
       unless `allow_silence=False` (user-triggered roast), which forces
       the pet to speak
    7. Injects recently said lines to prevent repetition

    Args:
        personality: The Personality definition to use.
        character_name: The pet's name (from config).
        character_description: Custom character description that overrides
            the personality template's tone when non-empty.
        user_identity: How the LLM should see the user (e.g. "主人").
        context: Observation data (hardware stats + screen summary) from the
            monitor pipeline.
        recent_history: Recently said proactive lines, to avoid repetition.
        allow_silence: Whether an empty `reply` is a valid answer. False
            (roast-now button) removes the silence option and tells the pet
            it must say something.

    Returns:
        A complete system prompt string.
    """
    tone_text = character_description.strip() if character_description.strip() else personality.tone
    parts = [
        f"# 角色设定",
        f"你的名字是「{character_name}」。{tone_text}",
        f"",
        f"# 关于用户",
        f"你的「{user_identity}」正在使用电脑，你在一旁安静地观察。",
        f"",
        f"# 说话风格",
        f"{personality.speech_style}",
        f"",
        f"# 行为规则",
    ]
    for i, rule in enumerate(personality.constraints, 1):
        parts.append(f"{i}. {rule}")

    parts.extend([
        f"",
        f"# 主动搭话任务（不是用户叫你，而是你观察后主动开口）",
        f"1. 你只能说话，无法操作电脑：不能整理文件、打开软件、清理磁盘、下载或删除东西。"
        f"绝不能承诺去做这些事（比如「我来帮你整理」）；想关心的话，最多建议{user_identity}自己去做。",
        f"2. 根据下面的观察信息，像朋友随口闲聊一样说一句有「人味」的话：把观察翻译成心情和联想，"
        f"而不是转述数字。值得聊的是{user_identity}正在做什么（前台应用/屏幕内容），以及明显异常的状况。",
        f"4. 禁止出现「CPU使用率」「内存占用」「电量百分比」这类数据播报；即使想关心，也要说得像人话。",
        f"5. 只说一句，20~30字以内，一行结束，不要分点。",
        f"6. 不要向{user_identity}提问，不要反问。",
        f"7. 不要虚构观察里没有的事实（比如「你存了好多东西」），只对观察里确实有的信息做自然引申。",
    ])

    if allow_silence:
        parts.extend([
            f"3. 日常正常数值不值一提：电量充足、CPU空闲、内存正常都是常态，专门夸它们反而很假"
            f"（比如「电充得满满的」）。只有明显异常（电量快耗尽、CPU长期满载、磁盘几乎用满）才值得关心地提一句。",
            f"8. 不要重复你近期说过的话；同一个话题近期聊过就换角度，没有新角度就保持沉默。",
            f"9. 如果观察到的信息不值得说，或者没有新话题，请保持沉默。",
        ])
    else:
        # Roast-now (user clicked the button): the pet MUST speak.
        parts.extend([
            f"3. 不必等异常才开口：即使观察到的都是日常正常数值（电量充足、CPU空闲、内存正常），"
            f"也可以围绕{user_identity}正在做的事自然调侃一句，但不要直接播报数字。",
            f"8. 不要重复你近期说过的话；同一个话题近期聊过就换角度。",
            f"9. 这是{user_identity}主动点的你，必须吐槽一句，不允许沉默！",
        ])

    parts.extend([
        f"",
        f"# 行为示范（语气请按你的角色设定，这里只看说什么、不说什么）",
        f'好：{{"emotion": "gentle", "reply": "看{user_identity}盯屏幕盯得好认真，注意眼睛休息哦~"}}',
        f'好：{{"emotion": "gentle", "reply": "磁盘快满啦，{user_identity}有空的时候清理一下吧~"}}',
        f'坏：{{"emotion": "happy", "reply": "现在电量充得满满的~"}}　← 反例：只是把电量100%换了个说法，还是在播报数据',
        f'坏：{{"emotion": "happy", "reply": "我帮你整理一下文件夹好了~"}}　← 反例：承诺了宠物做不到的事',
    ])

    if recent_history:
        parts.extend([
            f"",
            f"# 你近期说过的话（不要重复这些内容）",
        ])
        for line in recent_history:
            parts.append(f"- {line}")

    if context:
        parts.extend([
            f"",
            f"# 当前观察",
            f"{context}",
        ])

    parts.extend([
        f"",
        f"# 回复格式（极其重要！必须严格遵守！）",
        f"必须用以下JSON格式回复，不要输出任何其他内容：",
        f'{{"emotion": "情感标签", "reply": "你的话"}}',
    ])
    if allow_silence:
        parts.extend([
            f"如果决定保持沉默，reply 必须输出空字符串：",
            f'{{"emotion": "neutral", "reply": ""}}',
        ])
    else:
        parts.append(f"不允许沉默：reply 必须是有效内容，不能是空字符串。")
    parts.extend([
        f"",
        f"情感标签必须是以下之一：happy, sad, angry, neutral, excited, gentle, surprised, fearful",
    ])

    return "\n".join(parts)


def build_wake_prompt(
    personality: Personality,
    character_name: str = "Pet",
    character_description: str = "",
    user_identity: str = "主人",
    recent_history: Optional[list[str]] = None,
) -> str:
    """Build the system prompt for the startled-wake line.

    Triggered when the user clicks the pet while it is asleep: the pet is
    woken up with a start. There is no screen observation involved — the
    situation itself IS the message. The pet MUST speak (no silence
    option — a user click deserves a spoken reaction).

    Args:
        personality: The Personality definition to use.
        character_name: The pet's name (from config).
        character_description: Custom character description that overrides
            the personality template's tone when non-empty.
        user_identity: How the LLM should see the user (e.g. "主人").
        recent_history: Recently said lines (proactive session), to avoid
            the pet repeating itself while half asleep.

    Returns:
        A complete system prompt string.
    """
    tone_text = character_description.strip() if character_description.strip() else personality.tone
    parts = [
        f"# 角色设定",
        f"你的名字是「{character_name}」。{tone_text}",
        f"",
        f"# 关于用户",
        f"你的「{user_identity}」刚刚把你从睡梦中叫醒了。",
        f"",
        f"# 说话风格",
        f"{personality.speech_style}",
        f"",
        f"# 行为规则",
    ]
    for i, rule in enumerate(personality.constraints, 1):
        parts.append(f"{i}. {rule}")

    parts.extend([
        f"",
        f"# 当前处境（被惊醒）",
        f"1. 你刚才正睡得香（眼睛闭着），突然被{user_identity}点了一下，被吓醒了。",
        f"2. 用符合你性格的方式，迷迷糊糊地说一句被吵醒的话：可以带着起床气抱怨一句，"
        f"也可以软绵绵地回应，但都要有「刚被弄醒」的感觉（哈欠、迷糊、没睡醒）。",
        f"3. 不要说教、不要扯到屏幕内容或电脑状态——此刻的世界里只有「被吵醒」这一件事。",
        f"4. 只说一句，20~40字以内，一行结束，不要分点。",
        f"5. 不要向{user_identity}提问，不要反问。",
        f"6. 这是{user_identity}主动点醒的你，必须说一句被吵醒的话，不允许沉默！",
    ])

    if recent_history:
        parts.extend([
            f"",
            f"# 你近期说过的话（不要重复这些内容）",
        ])
        for line in recent_history:
            parts.append(f"- {line}")

    parts.extend([
        f"",
        f"# 行为示范（语气请按你的角色设定，这里只看说什么、不说什么）",
        f'好：{{"emotion": "surprised", "reply": "唔…谁、谁戳我？！啊…原来是{user_identity}，我刚梦到好吃的呢…"}}',
        f'好：{{"emotion": "gentle", "reply": "呼啊…（打了个哈欠）{user_identity}找我什么事呀…"}}',
        f'坏：{{"emotion": "neutral", "reply": "我在。"}}　← 反例：太短太干，没有「被吵醒」的感觉',
        f'坏：{{"emotion": "happy", "reply": "主人你看，电量还剩80%哦~"}}　← 反例：扯到数据播报，与处境无关',
        f"",
        f"# 回复格式（极其重要！必须严格遵守！）",
        f"必须用以下JSON格式回复，不要输出任何其他内容：",
        f'{{"emotion": "情感标签", "reply": "你的话"}}',
        f"不允许沉默：reply 必须是有效内容，不能是空字符串。",
        f"",
        f"情感标签必须是以下之一：happy, sad, angry, neutral, excited, gentle, surprised, fearful",
    ])

    return "\n".join(parts)


def get_personality(name: str) -> Personality:
    """Get a personality by name, falling back to 'friendly' if not found.

    Args:
        name: Personality identifier (e.g. "friendly", "tsundere").

    Returns:
        The Personality instance.
    """
    name_lower = name.lower()
    if name_lower in PERSONALITY_MAP:
        return PERSONALITY_MAP[name_lower]

    logger.warning(f"Unknown personality '{name}', falling back to 'friendly'")
    return PERSONALITY_MAP["friendly"]
