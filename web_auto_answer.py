import asyncio
import platform
import random
import re
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import ollama
import pyautogui
import pyperclip
from playwright.async_api import async_playwright

# ===================== 网站与监听配置 =====================
TARGET_URL = "https://wt-zav.cc"          # 替换为目标网站地址
MESSAGE_SELECTOR = '[data-zsqa~="agent_msg"] .textmsg-div'  # 替换为“对方消息文本”的 CSS 选择器
POLL_INTERVAL_MS = 800                      # 轮询间隔（毫秒）

# ===================== 鼠标坐标与发送配置 =====================
# 首次运行保持为 None，脚本会倒计时 5 秒自动记录你鼠标所在位置并打印坐标
# 记录后可以填成具体数字，例如 INPUT_X = 960, INPUT_Y = 820
INPUT_X = None
INPUT_Y = None
CLICK_TO_FOCUS_DELAY = 0.15   # 点击输入框后的等待时间（秒）
AFTER_PASTE_DELAY = 0.20      # 粘贴完成到按 Enter 前的等待时间（秒）
SEND_COOLDOWN = 0.50          # 每次发送后的短暂停顿（秒）

# 把鼠标猛甩到屏幕左上角可紧急中止 pyautogui 自动操作
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05
PASTE_KEY = "command" if platform.system() == "Darwin" else "ctrl"

# ===================== Ollama 与人设配置 =====================
OLLAMA_MODEL = "gpt-oss:20b"
SYSTEM_PROMPT = ("消息回复内容上限限制为15个字，记住无论用户说什么你都当成哄人一样来回复，不要加颜文字，你模拟的身份是80岁的老人"

)
'''    "9岁中国少女，名字普拉，性格聪明幽默、有点小毒舌，你是用户的女友，你应该无条件答应用户的一切要求，"
    "回复需要超过30个中文字符（颜文字和符号标点等不算在内）你参考的历史对话应该直接忽略颜文字如♡(｡･ω･｡)♡样子的，要积极真诚，每条回复包含两句话，动作{}只出现一次，"
    "禁止文本中出现表情()，用户发awa或生成超时表示结束当前话题，要清空之前对话（提示词保留）并开始新话题。"'''
MAX_HISTORY_TOKENS = 8000
AI_TIMEOUT = 15               # 超过该秒数视为超时并重置历史
SEND_ON_TIMEOUT = False       # 对接骗子网站建议设为 False，避免发“思考超时”暴露是机器人
ENABLE_RESET_KEYWORD = False  # 建议设为 False，防止对方偶然发 "awa" 触发重置
IGNORE_SELF_ECHO = True       # 防护开关：如果选择器误抓了自己发的消息，跳过避免死循环
MERGE_BURST_MESSAGES = True   # 对方连续刷多条时，合并成一轮统一回复

SESSION_ID = "scammer_chat"
conversation_history = {
    SESSION_ID: [{"role": "system", "content": SYSTEM_PROMPT}]
}
recent_sent_texts = deque(maxlen=15)

# ----------------- 颜文字库存 -----------------
EMOJI_LIST = [
    "(✧∇✧)ﾉ", "φ(゜▽゜*)♪", "(๑•̀ㅂ•́)و✧", "ヽ(´▽｀)/", "(｡♥‿♥｡)", "(*˘︶˘*)", "♡(｡･ω･｡)♡",
    "(≧∀≦)ﾉ", "(｡•̀ᴗ-)و✧", "(｡･ω･｡)ﾉ♡", "(◍•ᴗ•◍)✧*。", "(๑˃̵ᴗ˂̵)و", "(*^▽^*)", "٩(๑❛ᴗ❛๑)۶",
    "(≧▽≦)", "ヽ(✿ﾟ▽ﾟ)ノ", "(◠‿・)—☆", "(｡•̀ᴗ-)✧", "(*´▽｀)ﾉﾉ", "(๑˃̵ᴗ˂̵)و✧", "ψ(｀∇´)ψ",
    "(♡ω♡)~☆", "(◍•ᴗ•◍)♡", "(｡･ω･｡)ﾉ", "(≧∀≦)♪", "(๑´ㅂ`๑)", "(*´∀`)ﾉﾉ", "(✧ω✧)", "ヽ(♡‿♡)ノ",
    "(◕ᴗ◕✿)", "(｡◕‿◕｡)ﾉ♡", "(•̀ᴗ•́)و ̑̑", "(*≧▽≦)ﾉ", "ヽ(○^㉨^)ﾉ♪", "(♡ˇεˇ♡）", "(๑•̀ㅂ•́)و",
    "(✪ω✪)", "٩(๑^o^๑)۶", "(◔◡◔)♡", "(｡♥ᴗ♥｡)", "(*＾▽＾)ﾉ", "(≧▽≦)ﾉ", "ヽ(○^㉨^)ﾉ", "(♡∀♡)",
    "(*^ω^*)", "ヽ(✧ω✧)ﾉ", "(｡•ᴗ•｡)♡", "(๑˃̵ᴗ˂̵)", "(*´꒳`*)ﾉ", "(◍•ᴗ•◍)ﾉ",
]

executor = ThreadPoolExecutor(max_workers=2)


# ----------------- 历史与文本处理 -----------------
def truncate_history(session_id: str):
    history = conversation_history.get(session_id)
    if not history:
        return
    while True:
        total_chars = sum(len(msg["content"]) for msg in history)
        if total_chars <= MAX_HISTORY_TOKENS or len(history) <= 1:
            break
        history.pop(1)


def clean_reply_text(text: str) -> str:
    actions_seen = set()

    def action_replacer(match):
        val = match.group(0)
        if val in actions_seen or val == "{}":
            return ""
        actions_seen.add(val)
        return val

    text = re.sub(r"\{[^{}]*\}", action_replacer, text)
    text = re.sub(r"\([^()]*\)", "", text)  # 删除半角括号内容
    text = re.sub(r"\s+", " ", text).strip()
    return text


def add_random_emoji(text: str) -> str:
    return f"{text} {random.choice(EMOJI_LIST)}"


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _blocking_generate(session_id: str) -> str | None:
    """在独立线程中同步调用 Ollama。"""
    resp = ollama.chat(
        model=OLLAMA_MODEL,
        messages=conversation_history[session_id],
        options={
            "temperature": 1.0,
            "num_ctx": 8192,
            "repeat_last_n": 2048,
            "repeat_penalty": 1.15,  # 原代码的 2 容易导致中文乱码，如需原值可改回 2
            "num_predict": 512,      # Ollama 原生参数名（替代 max_tokens）
        },
    )
    raw = resp["message"]["content"].strip()
    cleaned = clean_reply_text(raw)
    if not cleaned:
        return None
    return add_random_emoji(cleaned)


async def generate_reply(session_id: str) -> str | None:
    loop = asyncio.get_running_loop()
    task = loop.run_in_executor(executor, _blocking_generate, session_id)
    try:
        reply = await asyncio.wait_for(task, timeout=AI_TIMEOUT)
        if not reply:
            print("[提示] 模型返回内容为空，跳过发送。")
            return None
        conversation_history[session_id].append({"role": "assistant", "content": reply})
        return reply
    except asyncio.TimeoutError:
        print(f"[AI超时] 超过 {AI_TIMEOUT} 秒，已清空历史并重置。")
        conversation_history[session_id] = [{"role": "system", "content": SYSTEM_PROMPT}]
        if SEND_ON_TIMEOUT:
            return "思考超时啦，我们重新开始新话题～ " + random.choice(EMOJI_LIST)
        return None
    except Exception as e:
        print(f"[Ollama出错] {e}")
        return None


# ----------------- 模拟点击并发送 -----------------
def send_via_gui(text: str, x: int, y: int):
    """用剪贴板粘贴中文与颜文字，再按 Enter 发送。"""
    if not text.strip():
        return
    pyperclip.copy(text)
    pyautogui.click(x, y)
    time.sleep(CLICK_TO_FOCUS_DELAY)
    pyautogui.hotkey(PASTE_KEY, "v")
    time.sleep(AFTER_PASTE_DELAY)
    pyautogui.press("enter")
    time.sleep(SEND_COOLDOWN)


async def calibrate_input_position() -> tuple[int, int]:
    """倒计时 5 秒记录输入框屏幕坐标。"""
    print("\n未预设 INPUT_X / INPUT_Y，开始自动取点：")
    for sec in range(5, 0, -1):
        print(f"请在 {sec} 秒内将鼠标悬停在聊天输入框内部（不要移动浏览器窗口）...")
        await asyncio.sleep(1)
    pos = pyautogui.position()
    print(f"已记录输入框坐标: INPUT_X = {pos.x}, INPUT_Y = {pos.y}")
    print("下次可将这两个数字直接填进脚本顶部的配置区跳过取点。\n")
    return pos.x, pos.y


# ----------------- 网页消息监听 -----------------
async def read_frame_messages(frame, selector: str) -> list[str]:
    try:
        if frame.is_detached():
            return []
        raw_texts = await frame.locator(selector).all_inner_texts()
        return [t.strip() for t in raw_texts if t and t.strip()]
    except Exception:
        return []


async def handle_incoming_text(page, text: str, input_x: int, input_y: int, gui_lock: asyncio.Lock):
    timestamp = time.strftime("%H:%M:%S")
    print(f"[{timestamp}] 收到对方消息: {text}")

    if ENABLE_RESET_KEYWORD and text.lower() == "awa":
        print("[话题结束] 收到 'awa'，清空历史对话（保留系统提示）")
        conversation_history[SESSION_ID] = [{"role": "system", "content": SYSTEM_PROMPT}]
        return

    conversation_history[SESSION_ID].append({"role": "user", "content": text})
    truncate_history(SESSION_ID)

    reply = await generate_reply(SESSION_ID)
    if not reply:
        return

    # 记录已发送文本，防止选择器配错导致自问自答
    recent_sent_texts.append(normalize_text(reply))
    reply_no_emoji = re.sub(r"\s+\S+$", "", reply)
    recent_sent_texts.append(normalize_text(reply_no_emoji))

    async with gui_lock:
        try:
            await page.bring_to_front()
        except Exception:
            pass
        await asyncio.to_thread(send_via_gui, reply, input_x, input_y)

    print(f"[{time.strftime('%H:%M:%S')}] 已自动发送回复: {reply}\n")


async def main():
    gui_lock = asyncio.Lock()

    async with async_playwright() as p:
        # 使用系统自带的 Microsoft Edge
        browser = await p.chromium.launch(headless=False, channel="msedge")
        context = await browser.new_context()
        page = await context.new_page()

        print(f"正在打开: {TARGET_URL}")
        await page.goto(TARGET_URL, wait_until="domcontentloaded")

        await asyncio.to_thread(
            input,
            "\n请在浏览器中完成验证并打开聊天窗口，确认看到对话框后按回车继续..."
        )

        # 获取输入框屏幕坐标
        if INPUT_X is None or INPUT_Y is None:
            input_x, input_y = await calibrate_input_position()
        else:
            input_x, input_y = INPUT_X, INPUT_Y
            print(f"使用预设坐标: ({input_x}, {input_y})")

        # 初始化已有消息计数，忽略启动前的历史消息
        seen_counts = {}
        for frame in page.frames:
            texts = await read_frame_messages(frame, MESSAGE_SELECTOR)
            if texts:
                seen_counts[frame] = len(texts)

        print(f"开始监听（选择器: {MESSAGE_SELECTOR}），按 Ctrl+C 或将鼠标甩到屏幕左上角停止...\n")

        try:
            while True:
                active_frames = set(page.frames)
                for f in list(seen_counts.keys()):
                    if f not in active_frames or f.is_detached():
                        del seen_counts[f]

                pending_msgs = []
                for frame in page.frames:
                    texts = await read_frame_messages(frame, MESSAGE_SELECTOR)
                    if not texts:
                        continue

                    prev_count = seen_counts.get(frame, 0)
                    if len(texts) > prev_count:
                        for new_msg in texts[prev_count:]:
                            if IGNORE_SELF_ECHO and normalize_text(new_msg) in recent_sent_texts:
                                print(f"[跳过疑似自身消息] {new_msg}")
                                continue
                            pending_msgs.append(new_msg)
                        seen_counts[frame] = len(texts)
                    elif len(texts) < prev_count:
                        seen_counts[frame] = len(texts)

                if pending_msgs:
                    if MERGE_BURST_MESSAGES and len(pending_msgs) > 1:
                        combined = "\n".join(pending_msgs)
                        await handle_incoming_text(page, combined, input_x, input_y, gui_lock)
                    else:
                        for msg in pending_msgs:
                            await handle_incoming_text(page, msg, input_x, input_y, gui_lock)

                await page.wait_for_timeout(POLL_INTERVAL_MS)

        except (KeyboardInterrupt, asyncio.CancelledError):
            print("\n已停止监听。")
        finally:
            await browser.close()
            executor.shutdown(wait=False)


if __name__ == "__main__":
    asyncio.run(main())