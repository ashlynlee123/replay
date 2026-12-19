# -*- coding: utf-8 -*-
"""
看剧学外语 · 本地小工具
- 按 F9：截「字幕区域」发给豆包（火山方舟）讲这句台词
- 按 F8：截整个屏幕再讲
- 网页 http://127.0.0.1:8770 ：看台账、改设置、手机选截图上传
每讲一条，自动追加进 台账/台词台账.md
"""
import base64
import io
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image, ImageGrab

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

# ---------- 高 DPI 屏幕：让截图坐标和实际像素一致（仅 Windows） ----------
if IS_WIN:
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

BASE = Path(__file__).resolve().parent
CFG_PATH = BASE / "config.json"
LEDGER_DIR = BASE / "台账"
IMG_DIR = LEDGER_DIR / "images"
ENTRIES_PATH = LEDGER_DIR / "entries.json"
MD_PATH = LEDGER_DIR / "台词台账.md"
STATIC = BASE / "static"

# 每种语言要盯的重点不同。改这里就能加语言，不用动别的代码。
LANGUAGES = {
    "韩语": "这句的敬语等级和身份关系；换成对平辈、对长辈说会变成什么说法、什么感觉。",
    "日语": "这句用敬体还是简体、为什么；谁对谁说决定了什么称呼和什么结尾；换成对上级、对朋友会怎么说。",
    "自定义": "",
}

DEFAULT_CFG = {
    "api_key": "",
    "base_url": "https://ark.cn-beijing.volces.com/api/v3",
    "model": "doubao-seed-2-2-turbo-261215",
    "region": None,          # [x, y, w, h] 屏幕像素；None = 整屏
    "auto_focus": False,     # 截图前把百度网盘置前并移开鼠标；默认关，避免窗口跳出挡字幕
    "capture_delay": 0,      # 按键后延时几秒再截；默认0=按下立刻截，避免窗口跳出挡字幕
    "hotkey_region": "Shift+F9",   # 截字幕区域的热键，可改
    "hotkey_full": "Shift+F8",     # 截整屏的热键，可改
    "show_name": "继承者们",
    "episode": "",           # 默认空，不再写死第1集
    "language": "韩语",
    "custom_focus": "",      # 选“自定义”时，由这里填要盯的重点
    "port": 8770,
}


def build_prompt(cfg):
    lang = cfg.get("language") or "韩语"
    focus = cfg.get("custom_focus", "") if lang == "自定义" else LANGUAGES.get(lang, "")
    if not focus:
        focus = "这句为什么用这个语气；换成对长辈、对熟人分别会怎么说。"
    show = cfg.get("show_name", "") or "影视剧"
    return _PROMPT_TEMPLATE.format(lang=lang, focus=focus, show=show, source="这是一张影视剧播放画面")


def build_audio_prompt(cfg):
    """音频版：同一套拆解逻辑，只是信息来源从画面换成录音。"""
    lang = cfg.get("language") or "韩语"
    focus = cfg.get("custom_focus", "") if lang == "自定义" else LANGUAGES.get(lang, "")
    if not focus:
        focus = "这句为什么用这个语气；换成对长辈、对熟人分别会怎么说。"
    show = cfg.get("show_name", "") or "影视剧"
    return _PROMPT_TEMPLATE.format(lang=lang, focus=focus, show=show, source="这是一段影视剧台词录音")


_PROMPT_TEMPLATE = """{source}（《{show}》）。请只针对"正在说的那一句"台词，做一份给语言学习者看的讲解。正在学的语言是：{lang}。

要求：
1. 原句：把那句{lang}台词一字不差抄下来（画面里就照字幕抄，录音里就照听到的写），保留标点、空格、语气词。听不清或没有就写 "未识别"，不要凭翻译反推原文。
2. 判断情境：谁在说话、对谁说话、两人什么关系（长辈/平辈/上级/陌生人等）、什么情境和情绪。用一句人话说清。看不出来就写"看不出来"，不要编。
3. 讲语气：这句为什么用这个语气？重点看这里：{focus} 2~4 句，说人话，不堆术语。
4. 语法词尾：挑 2~3 个真正影响理解的地方（词尾、助词、惯用表达），每个用一句白话讲"它在这里是干什么的"。每个都要给一个短标签 tag（如"敬语词尾""主题助词""过去时""惯用型""连接语尾"），标签要简短、可复用，方便以后把很多句子里同类语法归到一起。
5. 生词：挑 1~4 个最值得记的，写字典里的原形 + 中文意思。
6. 发音提示 sound：只标字面看不出来的音变处——韩语指连读、鼻音化、紧音化、同化等（比如收音和后面音节连起来读）；{lang}里没有明显音变就给空数组。每个音变写：part（原句里发生音变的片段）、roman（实际读法的罗马音，韩语用改订罗马字）、why（一句白话说明为什么变音）。**普通词、没有音变的地方不要标罗马音**，避免学习者依赖罗马音认字。
7. 全部用中文写，除原句和要拆的片段外不写{lang}长句。

只输出一个 JSON，不要代码块、不要别的文字：
{{"original": "原句", "chinese": "这句中文意思", "speaker": "谁对谁说、什么关系", "tone": "为什么用这个语气", "points": [{{"tag": "语法短标签", "part": "原句里的片段", "explain": "白话解释"}}], "words": [{{"word": "原形", "meaning": "中文意思"}}], "sound": [{{"part": "发生音变的片段", "roman": "实际读法罗马音", "why": "为什么变音"}}]}}"""

_lock = threading.Lock()
APP_STATE = {"last": None}   # {"ok": bool, "msg": str, "ts": str}


# ---------------- 配置 ----------------
def load_cfg():
    cfg = dict(DEFAULT_CFG)
    if CFG_PATH.exists():
        try:
            cfg.update(json.loads(CFG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    return cfg


def save_cfg(cfg):
    CFG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ---------------- 截图 ----------------
def focus_player():
    """把播放窗口（百度网盘）置前，并把鼠标移到屏幕角落，让播放控制栏自动隐藏。仅 Windows。"""
    if not IS_WIN:
        return
    try:
        u = ctypes.windll.user32
        cb_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        found = []

        def cb(hwnd, _):
            n = u.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                title = buf.value
                if u.IsWindowVisible(hwnd) and any(k in title for k in ("百度网盘", "BaiduNetdisk")):
                    found.append(hwnd)
            return True

        u.EnumWindows(cb_type(cb), 0)
        if found:
            u.ShowWindow(found[0], 9)       # SW_RESTORE
            u.SetForegroundWindow(found[0])
            time.sleep(0.4)
        # 鼠标移到右下角，避开画面中央的播放控制栏；控制栏几秒后自动淡出
        w = u.GetSystemMetrics(0)
        h = u.GetSystemMetrics(1)
        u.SetCursorPos(w - 2, h - 2)
        time.sleep(1.2)                     # 等控制栏消失
    except Exception as e:
        print("置前播放窗口失败（不影响截图）：", e, flush=True)


def grab(region=None, focus=False, delay=0):
    if delay:
        time.sleep(delay)
    if focus:
        focus_player()
    if region:
        x, y, w, h = [int(v) for v in region]
        return ImageGrab.grab(bbox=(x, y, x + w, y + h)).convert("RGB")
    return ImageGrab.grab().convert("RGB")


def downscale(img, max_w=1400):
    if img.width <= max_w:
        return img
    r = max_w / img.width
    return img.resize((max_w, int(img.height * r)), Image.LANCZOS)


def img_to_png(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------- 调模型 ----------------
def _post(url, key, payload):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")
        try:
            body = json.loads(body)
        except Exception:
            pass
        return e.code, body


def explain_http_error(status, body):
    txt = json.dumps(body, ensure_ascii=False) if not isinstance(body, str) else body
    if status == 401:
        return "API Key 不对或已失效（401）。去设置里重新填一次。"
    if status == 403:
        return "没有权限（403）：这个模型可能还没在火山方舟控制台开通，或 Key 没绑定。"
    if status == 404:
        return "模型 ID 找不到（404）。去火山方舟控制台看当前模型 ID（或 ep- 开头的接入点 ID），填到设置里。"
    if status == 429:
        return "请求太频繁或额度用完了（429）。"
    return f"接口报错（{status}）：{txt[:200]}"


def call_model(cfg, img_bytes, mime="image/png"):
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    b64 = base64.b64encode(img_bytes).decode()
    payload = {
        "model": cfg["model"],
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": build_prompt(cfg)},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            ],
        }],
        "max_tokens": 1500,
        "thinking": {"type": "disabled"},   # 要快，不要它长篇思考；不支持这个字段的模型会自动重试
    }
    try:
        status, data = _post(url, cfg["api_key"], payload)
    except Exception as e:
        raise RuntimeError("连不上接口：" + str(e))
    if status == 400 and isinstance(data, dict) and "thinking" in json.dumps(data, ensure_ascii=False):
        payload.pop("thinking", None)
        status, data = _post(url, cfg["api_key"], payload)
    if status != 200:
        raise RuntimeError(explain_http_error(status, data))
    try:
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    except Exception:
        raise RuntimeError("返回格式看不懂：" + json.dumps(data, ensure_ascii=False)[:200])
    return content or ""


def call_model_audio(cfg, audio_bytes, mime="audio/wav"):
    """把音频直接交给多模态模型听，输出与分析版相同的 JSON。"""
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    fmt = "mp3" if "mpeg" in mime or "mp3" in mime else ("wav" if "wav" in mime else "mp3")
    b64 = base64.b64encode(audio_bytes).decode()
    payload = {
        "model": cfg["model"],
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": build_audio_prompt(cfg)},
                {"type": "input_audio", "input_audio": {"data": b64, "format": fmt}},
            ],
        }],
        "max_tokens": 1500,
        "thinking": {"type": "disabled"},
    }
    try:
        status, data = _post(url, cfg["api_key"], payload)
    except Exception as e:
        raise RuntimeError("连不上接口：" + str(e))
    if status == 400 and isinstance(data, dict) and "thinking" in json.dumps(data, ensure_ascii=False):
        payload.pop("thinking", None)
        status, data = _post(url, cfg["api_key"], payload)
    if status != 200:
        raise RuntimeError(explain_http_error(status, data))
    try:
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    except Exception:
        raise RuntimeError("返回格式看不懂：" + json.dumps(data, ensure_ascii=False)[:200])
    return content or ""


def call_model_text(cfg, messages):
    """纯文本对话：追问用。messages = [{"role","content"}, ...]"""
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    payload = {"model": cfg["model"], "messages": messages, "max_tokens": 1200,
               "thinking": {"type": "disabled"}}
    try:
        status, data = _post(url, cfg["api_key"], payload)
    except Exception as e:
        raise RuntimeError("连不上接口：" + str(e))
    if status == 400 and isinstance(data, dict) and "thinking" in json.dumps(data, ensure_ascii=False):
        payload.pop("thinking", None)
        status, data = _post(url, cfg["api_key"], payload)
    if status != 200:
        raise RuntimeError(explain_http_error(status, data))
    try:
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    except Exception:
        raise RuntimeError("返回格式看不懂：" + json.dumps(data, ensure_ascii=False)[:200])
    return content or ""


def entry_context(entry):
    """把一条台账讲解整理成追问用的上下文。"""
    parts = [f"台词（{entry.get('language','')}）：{entry.get('original') or entry.get('korean','')}"]
    if entry.get("chinese"): parts.append(f"中文：{entry['chinese']}")
    if entry.get("speaker"): parts.append(f"情境：{entry['speaker']}")
    if entry.get("tone"): parts.append(f"语气：{entry['tone']}")
    for p in (entry.get("points") or []):
        parts.append(f"语法 {p.get('tag','')}：{p.get('part','')} — {p.get('explain','')}")
    for w in (entry.get("words") or []):
        parts.append(f"生词 {w.get('word','')}：{w.get('meaning','')}")
    for s in (entry.get("sound") or []):
        parts.append(f"音变 {s.get('part','')} → {s.get('roman','')}：{s.get('why','')}")
    return "\n".join(parts)


def analyze_audio_and_store(audio_bytes, mime, cfg=None):
    cfg = cfg or load_cfg()
    if not cfg.get("api_key"):
        raise RuntimeError("还没填 API Key：打开网页 → 设置 → 填火山方舟的 API Key → 保存。")
    raw = call_model_audio(cfg, audio_bytes, mime)
    result = parse_result(raw)
    return store_result(None, result, cfg)


def parse_result(raw):
    s = raw.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s[:4].lower() == "json":
            s = s[4:]
    i, j = s.find("{"), s.rfind("}")
    try:
        obj = json.loads(s[i:j + 1])
        if not isinstance(obj, dict):
            raise ValueError
    except Exception:
        # 模型没按 JSON 来：原文留着，能认多少认多少
        return {"original": "未识别", "chinese": "", "speaker": "",
                "tone": s[:1200], "points": [], "words": [], "sound": [], "raw": raw}
    def sl(k):
        v = obj.get(k, "")
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    points = [p for p in (obj.get("points") or []) if isinstance(p, dict)]
    words = [w for w in (obj.get("words") or []) if isinstance(w, dict)]
    sound = [s for s in (obj.get("sound") or []) if isinstance(s, dict)]
    return {
        "original": sl("original") or sl("korean") or "未识别",
        "chinese": sl("chinese"),
        "speaker": sl("speaker"),
        "tone": sl("tone"),
        "points": points,
        "words": words,
        "sound": sound,
        "raw": "",
    }


# ---------------- 存台账 ----------------
def load_entries():
    if ENTRIES_PATH.exists():
        try:
            return json.loads(ENTRIES_PATH.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def to_markdown(rec):
    lines = [f"## {rec['time']} · {rec['show']} {rec['episode']} · {rec.get('language','')}", ""]
    lines.append(f"**原句**：{rec.get('original') or rec.get('korean','')}")
    if rec.get("chinese"):
        lines.append(f"**中文**：{rec['chinese']}")
    if rec.get("speaker"):
        lines.append(f"**谁对谁说**：{rec['speaker']}")
    if rec.get("tone"):
        lines.append(f"**为什么用这个语气**：{rec['tone']}")
    pts = rec.get("points") or []
    if pts:
        lines.append("")
        for p in pts:
            lines.append(f"- `{p.get('part','')}` {p.get('explain','')}")
    ws = rec.get("words") or []
    if ws:
        lines.append("")
        lines.append("**生词**：" + "；".join(f"{w.get('word','')}（{w.get('meaning','')}）" for w in ws))
    snd = rec.get("sound") or []
    if snd:
        lines.append("")
        lines.append("**音变提示**：")
        for s in snd:
            lines.append(f"- `{s.get('part','')}` → {s.get('roman','')}　{s.get('why','')}")
    if rec.get("raw"):
        lines.append("")
        lines.append("**原文（模型没按格式回）**：")
        lines.append(rec["raw"])
    lines.append("")
    if rec.get("image"):
        lines.append(f"![截图](images/{rec['image']})")
    else:
        lines.append("（来源：音频转写）")
    lines.append("")
    return "\n".join(lines)


def store_result(img, result, cfg):
    ts = datetime.now()
    img_name = ""
    if img is not None:
        IMG_DIR.mkdir(parents=True, exist_ok=True)
        img_name = ts.strftime("%Y%m%d_%H%M%S") + ".jpg"
        img.save(IMG_DIR / img_name, format="JPEG", quality=85)
    rec = {
        "id": ts.strftime("%Y%m%d%H%M%S") + f"{int(ts.microsecond/1000):03d}",
        "time": ts.strftime("%Y-%m-%d %H:%M:%S"),
        "show": cfg.get("show_name", ""),
        "episode": cfg.get("episode", ""),
        "language": cfg.get("language", "韩语"),
        "image": img_name,
        **result,
    }
    with _lock:
        entries = load_entries()
        entries.append(rec)
        ENTRIES_PATH.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
        header = "" if MD_PATH.exists() else f"# 台词台账 · {cfg.get('show_name','')}\n\n"
        with MD_PATH.open("a", encoding="utf-8") as f:
            f.write(header + to_markdown(rec))
        build_summary(entries)
    return rec


def rebuild_ledger(entries, cfg=None):
    """删除/归档后，按现有 entries 重写台账 md 与语法梳理。"""
    cfg = cfg or load_cfg()
    ENTRIES_PATH.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    header = f"# 台词台账 · {cfg.get('show_name','')}\n\n"
    MD_PATH.write_text(header + "\n".join(to_markdown(e) for e in entries), encoding="utf-8")
    build_summary(entries)


SUMMARY_PATH = LEDGER_DIR / "语法梳理.md"


def build_summary(entries=None):
    """把所有条目的语法点按标签归类，生成一份可回看的语法梳理。"""
    entries = entries if entries is not None else load_entries()
    groups = {}
    for e in entries:
        for p in (e.get("points") or []):
            tag = (p.get("tag") or "其他").strip() or "其他"
            item = {
                "part": p.get("part", ""),
                "explain": p.get("explain", ""),
                "original": e.get("original") or e.get("korean", ""),
                "time": e.get("time", ""),
            }
            groups.setdefault(tag, []).append(item)
    # 出现次数多的排前面
    ordered = sorted(groups.items(), key=lambda kv: -len(kv[1]))
    lines = [f"# 语法梳理 · 共 {len(entries)} 条台词 / {sum(len(v) for v in groups.values())} 个语法点", ""]
    if not ordered:
        lines.append("还没有记录。按 Shift+F9 收下第一句。")
    for tag, items in ordered:
        lines.append(f"## {tag}（{len(items)}）")
        seen = set()
        for it in items:
            key = it["part"]
            if key in seen:
                continue
            seen.add(key)
            lines.append(f"- **{it['part']}**　{it['explain']}")
            lines.append(f"  - 例：{it['original']}　（{it['time']}）")
        lines.append("")
    SUMMARY_PATH.write_text("\n".join(lines), encoding="utf-8")
    return {"groups": len(ordered), "points": sum(len(v) for v in groups.values())}


def analyze_and_store(img, cfg=None):
    cfg = cfg or load_cfg()
    if not cfg.get("api_key"):
        raise RuntimeError("还没填 API Key：打开网页 → 设置 → 填火山方舟的 API Key → 保存。")
    small = downscale(img)
    raw = call_model(cfg, img_to_png(small))
    result = parse_result(raw)
    return store_result(img, result, cfg)


# ---------------- 热键 ----------------
def _beep_seq(seq):
    def run():
        try:
            if IS_WIN:
                import winsound
                for freq, dur in seq:
                    winsound.Beep(freq, dur)
            elif IS_MAC:
                import subprocess
                for freq, dur in seq:
                    subprocess.run(["afplay", "/System/Library/Sounds/Ping.aiff"],
                                   capture_output=True, timeout=2)
                    time.sleep(dur / 1000.0)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


def hotkey_job(use_region=True):
    cfg = load_cfg()
    _beep_seq([(880, 80)])
    try:
        region = cfg.get("region") if use_region else None
        delay = int(cfg.get("capture_delay", 0) or 0)
        img = grab(region, focus=bool(cfg.get("auto_focus", False)), delay=delay)
        rec = analyze_and_store(img, cfg)
        APP_STATE["last"] = {"ok": True, "msg": f"已记录：{rec.get('original') or rec.get('korean','')[:40]}", "ts": now_str()}
        _beep_seq([(1320, 90), (1760, 90)])
        print(f"[{now_str()}] 已记录：{(rec.get('original') or rec.get('korean',''))[:60]}", flush=True)
    except Exception as e:
        APP_STATE["last"] = {"ok": False, "msg": str(e), "ts": now_str()}
        _beep_seq([(300, 300)])
        print(f"[{now_str()}] 失败：{e}", flush=True)


MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x0008, 0x4000
_VK = {**{f"F{i}": 0x6F + i for i in range(1, 25)},
       **{c: ord(c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"}}
_MOD = {"Alt": MOD_ALT, "Ctrl": MOD_CONTROL, "Shift": MOD_SHIFT, "Win": MOD_WIN}
HK_STATE = {"1": None, "2": None}   # id -> (mods, vk) 当前已注册
RELOAD_HOTKEY = {"needed": False}   # 网页改键后置 True，主线程下次轮询时重注册


def parse_hotkey(text):
    """'Shift+F9' -> (mods, vk)。不合法返回 None。"""
    if not isinstance(text, str):
        return None
    parts = [p.strip() for p in text.replace(" ", "").split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    key = None
    for p in parts:
        matched = False
        for name, flag in _MOD.items():
            if p.lower() == name.lower():
                mods |= flag; matched = True; break
        if matched:
            continue
        up = p.upper()
        if up in _VK:
            key = _VK[up]
        else:
            return None
    if key is None:
        return None
    return mods | MOD_NOREPEAT, key


def register_hotkeys(u, cfg):
    """按配置重新注册两个热键，返回 (ok, message)。"""
    for hid, key_name in (("1", "hotkey_region"), ("2", "hotkey_full")):
        old = HK_STATE.get(hid)
        if old:
            u.UnregisterHotKey(None, int(hid))
            HK_STATE[hid] = None
        parsed = parse_hotkey(cfg.get(key_name))
        if not parsed:
            continue
        mods, vk = parsed
        if u.RegisterHotKey(None, int(hid), mods, vk):
            HK_STATE[hid] = (mods, vk)
        else:
            return False, f"热键 {cfg.get(key_name)} 注册失败，可能被别的软件占用"
    return True, "已注册：" + cfg.get("hotkey_region", "") + " / " + cfg.get("hotkey_full", "")


def _hotkey_to_pynput(text):
    """'Shift+F9' -> {Key.shift, Key.f9}；非法返回 None。"""
    from pynput import keyboard as K
    parts = [p.strip() for p in text.replace(" ", "").split("+") if p.strip()]
    mods, key = set(), None
    mod_map = {"alt": K.Key.alt, "ctrl": K.Key.ctrl, "shift": K.Key.shift, "cmd": K.Key.cmd}
    for p in parts:
        low = p.lower()
        if low in mod_map:
            mods.add(mod_map[low]); continue
        if low.startswith("f") and low[1:].isdigit():
            key = getattr(K.Key, low, None)
        elif len(p) == 1:
            key = K.KeyCode.from_char(low)
        else:
            return None
        if key is None:
            return None
    return frozenset(mods), key


def start_hotkeys_mac():
    """macOS 全局热键：用 pynput，需要「辅助功能」授权；网页上传始终可用。"""
    try:
        from pynput import keyboard as K
    except Exception as e:
        print("热键启动失败：缺少 pynput（" + str(e) + "）；网页上传仍可用。", flush=True)
        return
    cfg = load_cfg()
    combos = {}
    for hid, name in (("1", "hotkey_region"), ("2", "hotkey_full")):
        parsed = _hotkey_to_pynput(cfg.get(name))
        if parsed:
            combos[parsed] = hid
    if not combos:
        print("热键配置无效；网页上传仍可用。", flush=True)
        return
    pressed = set()

    def on_press(key):
        pressed.add(key)
        for (mods, main), hid in combos.items():
            if main in pressed and mods.issubset(pressed):
                threading.Thread(target=hotkey_job, args=(hid == "1",), daemon=True).start()
                pressed.clear()
                return

    def on_release(key):
        pressed.discard(key)

    listener = K.Listener(on_press=on_press, on_release=on_release)
    listener.start()
    trusted = getattr(K.Listener, "IS_TRUSTED", None)
    if trusted is False:
        print("热键警告：macOS 未授予辅助功能权限，热键可能无效；网页上传仍可用。", flush=True)
    else:
        print("热键已就绪：" + " / ".join(load_cfg().get(n) for n in ("hotkey_region", "hotkey_full")), flush=True)
    listener.join()


def start_hotkeys():
    """Windows 用原生全局热键；macOS 用 pynput。"""
    if IS_MAC:
        start_hotkeys_mac()
        return
    try:
        from ctypes import wintypes
        u = ctypes.windll.user32
        ok, msg = register_hotkeys(u, load_cfg())
        print(("热键已就绪：" if ok else "热键警告：") + msg, flush=True)
        msg_obj = wintypes.MSG()
        while True:
            if RELOAD_HOTKEY.get("needed"):
                RELOAD_HOTKEY["needed"] = False
                ok2, m2 = register_hotkeys(u, load_cfg())
                print(("热键已更新：" if ok2 else "热键更新失败：") + m2, flush=True)
            ret = u.PeekMessageW(ctypes.byref(msg_obj), None, 0, 0, 1)  # PM_REMOVE
            if ret:
                if msg_obj.message == 0x0312:  # WM_HOTKEY
                    if msg_obj.wParam == 1:
                        threading.Thread(target=hotkey_job, args=(True,), daemon=True).start()
                    elif msg_obj.wParam == 2:
                        threading.Thread(target=hotkey_job, args=(False,), daemon=True).start()
                u.TranslateMessage(ctypes.byref(msg_obj))
                u.DispatchMessageW(ctypes.byref(msg_obj))
            else:
                time.sleep(0.1)
    except Exception as e:
        print("热键启动失败：", e, flush=True)


# ---------------- HTTP 服务 ----------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 30 * 1024 * 1024:
            raise ValueError("图片太大")
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/" or path == "/index.html":
            try:
                html = (STATIC / "index.html").read_text(encoding="utf-8")
            except Exception as e:
                return self._send(500, f"index.html 读不到：{e}", "text/plain; charset=utf-8")
            return self._send(200, html, "text/html; charset=utf-8")
        if path == "/api/state":
            cfg = load_cfg()
            return self._send(200, {
                "configured": bool(cfg.get("api_key")),
                "show_name": cfg.get("show_name", ""),
                "episode": cfg.get("episode", ""),
                "language": cfg.get("language", "韩语"),
                "custom_focus": cfg.get("custom_focus", ""),
                "languages": list(LANGUAGES.keys()),
                "model": cfg.get("model", ""),
                "base_url": cfg.get("base_url", ""),
                "region": cfg.get("region"),
                "auto_focus": bool(cfg.get("auto_focus", False)),
                "capture_delay": int(cfg.get("capture_delay", 0)),
                "hotkey_region": cfg.get("hotkey_region", "Shift+F9"),
                "hotkey_full": cfg.get("hotkey_full", "Shift+F8"),
                "last": APP_STATE.get("last"),
                "count": len(load_entries()),
            })
        if path == "/api/entries":
            return self._send(200, load_entries()[::-1])
        if path == "/api/summary":
            entries = load_entries()
            groups = {}
            for e in entries:
                for p in (e.get("points") or []):
                    tag = (p.get("tag") or "其他").strip() or "其他"
                    groups.setdefault(tag, []).append({
                        "part": p.get("part", ""),
                        "explain": p.get("explain", ""),
                        "original": e.get("original") or e.get("korean", ""),
                        "time": e.get("time", ""),
                        "image": e.get("image", ""),
                        "entry_id": e.get("id", ""),
                    })
            ordered = [{"tag": k, "items": v} for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))]
            md = SUMMARY_PATH.read_text(encoding="utf-8") if SUMMARY_PATH.exists() else ""
            return self._send(200, {
                "total_entries": len(entries),
                "total_points": sum(len(v) for v in groups.values()),
                "groups": ordered,
                "markdown": md,
            })
        if path.startswith("/assets/"):
            name = path[len("/assets/"):]
            if "/" in name or "\\" in name or ".." in name:
                return self._send(404, {"error": "not found"})
            f = STATIC / "assets" / name
            if f.exists():
                ctype = "application/octet-stream"
                if name.endswith((".png",)):
                    ctype = "image/png"
                elif name.endswith((".jpg", ".jpeg")):
                    ctype = "image/jpeg"
                elif name.endswith(".woff2"):
                    ctype = "font/woff2"
                elif name.endswith(".svg"):
                    ctype = "image/svg+xml"
                return self._send(200, f.read_bytes(), ctype)
            return self._send(404, {"error": "not found"})
        if path.startswith("/api/images/"):
            name = path[len("/api/images/"):]
            if "/" in name or "\\" in name or ".." in name:
                return self._send(404, {"error": "not found"})
            f = IMG_DIR / name
            if f.exists():
                return self._send(200, f.read_bytes(), "image/jpeg")
            return self._send(404, {"error": "not found"})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            body = self._read_json()
        except Exception as e:
            return self._send(400, {"error": f"请求有问题：{e}"})

        if path == "/api/config":
            cfg = load_cfg()
            if body.get("api_key"):
                cfg["api_key"] = body["api_key"].strip()
            hotkey_changed = False
            for k in ("base_url", "model", "show_name", "episode", "language", "custom_focus",
                      "hotkey_region", "hotkey_full"):
                if isinstance(body.get(k), str):
                    val = body[k].strip()
                    if k in ("hotkey_region", "hotkey_full") and val and val != cfg.get(k):
                        hotkey_changed = True
                    if k not in ("episode", "custom_focus") and not val:
                        continue
                    cfg[k] = val
            if hotkey_changed:
                RELOAD_HOTKEY["needed"] = True
            if "auto_focus" in body:
                cfg["auto_focus"] = bool(body["auto_focus"])
            if "capture_delay" in body:
                try:
                    cfg["capture_delay"] = max(0, min(20, int(body["capture_delay"])))
                except (ValueError, TypeError):
                    pass
            if cfg.get("language") == "自定义" and not cfg.get("custom_focus"):
                cfg["language"] = "韩语"
            if "region" in body:
                r = body["region"]
                if r is None:
                    cfg["region"] = None
                elif isinstance(r, list) and len(r) == 4:
                    x, y, w, h = [int(v) for v in r]
                    if w >= 20 and h >= 10:
                        cfg["region"] = [x, y, w, h]
            save_cfg(cfg)
            return self._send(200, {"ok": True, "configured": bool(cfg.get("api_key")), "region": cfg.get("region")})

        if path == "/api/capture":
            try:
                cfg = load_cfg()
                region = (body or {}).get("region") or None
                img = grab(region, focus=bool(cfg.get("auto_focus", False)))
                small = downscale(img, 1400)
                b64 = base64.b64encode(img_to_png(small)).decode()
                return self._send(200, {"dataURL": "data:image/png;base64," + b64, "w": img.width, "h": img.height})
            except Exception as e:
                return self._send(500, {"error": f"截图失败：{e}"})

        if path == "/api/analyze":
            try:
                url = body.get("dataURL") or ""
                if "," not in url:
                    return self._send(400, {"error": "没有图片"})
                img = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")
                rec = analyze_and_store(img)
                APP_STATE["last"] = {"ok": True, "msg": f"已记录：{(rec.get('original') or rec.get('korean',''))[:40]}", "ts": now_str()}
                return self._send(200, rec)
            except Exception as e:
                APP_STATE["last"] = {"ok": False, "msg": str(e), "ts": now_str()}
                return self._send(500, {"error": str(e)})

        if path == "/api/analyze-audio":
            try:
                url = body.get("dataURL") or ""
                if "," not in url:
                    return self._send(400, {"error": "没有音频"})
                head, b64 = url.split(",", 1)
                mime = "audio/wav"
                if "mpeg" in head or "mp3" in head:
                    mime = "audio/mpeg"
                elif "ogg" in head:
                    mime = "audio/ogg"
                elif "mp4" in head or "m4a" in head:
                    mime = "audio/mp4"
                rec = analyze_audio_and_store(base64.b64decode(b64), mime)
                APP_STATE["last"] = {"ok": True, "msg": f"已记录：{(rec.get('original') or '')[:40]}", "ts": now_str()}
                return self._send(200, rec)
            except Exception as e:
                APP_STATE["last"] = {"ok": False, "msg": str(e), "ts": now_str()}
                return self._send(500, {"error": str(e)})

        if path == "/api/entry":
            eid = body.get("id") or ""
            action = body.get("action") or ""
            if not eid or action not in ("delete", "archive", "unarchive"):
                return self._send(400, {"error": "参数不对"})
            with _lock:
                entries = load_entries()
                hit = next((e for e in entries if e.get("id") == eid), None)
                if not hit:
                    return self._send(404, {"error": "找不到这条台词"})
                if action == "delete":
                    img = hit.get("image")
                    entries = [e for e in entries if e.get("id") != eid]
                    rebuild_ledger(entries)
                    # 只有没有其他条目引用这张图时才删文件
                    if img and not any(e.get("image") == img for e in entries):
                        p = IMG_DIR / img
                        try:
                            if p.exists(): p.unlink()
                        except Exception:
                            pass
                    return self._send(200, {"ok": True, "action": "deleted"})
                hit["archived"] = (action == "archive")
                rebuild_ledger(entries)
                return self._send(200, {"ok": True, "action": action})

        if path == "/api/followup":
            eid = body.get("id") or ""
            question = (body.get("question") or "").strip()
            if not eid or not question:
                return self._send(400, {"error": "缺少条目或问题"})
            if len(question) > 500:
                return self._send(400, {"error": "问题太长了"})
            with _lock:
                entries = load_entries()
                hit = next((e for e in entries if e.get("id") == eid), None)
                if not hit:
                    return self._send(404, {"error": "找不到这条台词"})
                cfg = load_cfg()
                if not cfg.get("api_key"):
                    return self._send(400, {"error": "还没填 API Key"})
                try:
                    messages = [
                        {"role": "system", "content": "你是语言学习助手。针对下面这条台词的讲解回答追问，用中文、说人话、简洁。别重复已经讲过的，重点回答她问的那点。"},
                        {"role": "user", "content": "台词讲解：\n" + entry_context(hit)},
                        {"role": "assistant", "content": "好的，我已了解这条台词和它的讲解。"},
                        {"role": "user", "content": question},
                    ]
                    answer = call_model_text(cfg, messages)
                except Exception as e:
                    return self._send(500, {"error": str(e)})
                hit.setdefault("followups", []).append({
                    "q": question, "a": answer, "time": now_str()
                })
                ENTRIES_PATH.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
                return self._send(200, {"q": question, "a": answer})

        if path == "/api/test":
            cfg = load_cfg()
            if not cfg.get("api_key"):
                return self._send(400, {"error": "还没填 API Key"})
            url = cfg["base_url"].rstrip("/") + "/chat/completions"
            payload = {"model": cfg["model"], "messages": [{"role": "user", "content": "只回复：OK"}], "max_tokens": 10}
            try:
                status, data = _post(url, cfg["api_key"], payload)
            except Exception as e:
                return self._send(200, {"ok": False, "error": "连不上接口：" + str(e)})
            if status != 200:
                return self._send(200, {"ok": False, "error": explain_http_error(status, data)})
            return self._send(200, {"ok": True, "msg": "连上了，模型有回应。"})
        return self._send(404, {"error": "not found"})


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


def main():
    cfg = load_cfg()
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    port = int(cfg.get("port", 8770))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("=" * 56, flush=True)
    print("  看剧学外语 已启动", flush=True)
    print(f"  电脑打开：http://127.0.0.1:{port}", flush=True)
    print(f"  手机打开：http://{lan_ip()}:{port}   （手机和电脑连同一个 WiFi）", flush=True)
    print("  字幕亮起时按 Shift+F9（字幕区域）或 Shift+F8（整屏）", flush=True)
    print("  关掉这个黑窗口就停了", flush=True)
    print("=" * 56, flush=True)
    start_hotkeys()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
