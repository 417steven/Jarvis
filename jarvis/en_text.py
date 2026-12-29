"""把英文句子整理成 Lewis（Kokoro v1.0，只靠字典發音）念得出來的樣子。

Kokoro 的英文模型遇到字典裡沒有的「字」會整個跳過，所以：
- 數字、時間、日期、金額、百分比、序數 → 英文單字（3:45 → three forty five）
- 符號（& % + @ ° …）→ 英文單字
- 字典沒有的字：去掉 's、拆成兩個認得的字、或逐字母拼（API → A P I）
- 另外產生一個補充字典 data/lexicon-en-extra.txt：常用字的複數 / 第三人稱 -s 形（emails、meetings…）
  以及 Jarvis 之類的專有名詞。
"""
from __future__ import annotations

import re
from pathlib import Path

_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_ORD = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}

# 字典沒有、但 Jarvis 常講的字（音標用 Kokoro 的符號）
CUSTOM = {
    "jarvis": "ʤ ˈ ɑ ː v ɪ s",
    "telegram": "t ˈ ɛ l ɪ ɡ ɹ a m",
    "gmail": "ʤ ˈ i ː m A l",
    "github": "ɡ ˈ ɪ t h ʌ b",
    "netbird": "n ˈ ɛ t b ɜ ː d",
    "tmux": "t ˈ i ː m ʌ k s",
    "spotify": "s p ˈ ɒ t ɪ f I",
    "taipei": "t ˌ I p ˈ A",
    "hsinchu": "ʃ ˈ ɪ n ʧ u ː",
    # 常講的科技字：以前照外來語規則猜，念得很怪（wifi → weefee、multi → mooltee）
    "wifi": "w ˈ I f I", "multi": "m ˈ ʌ l t i", "json": "ʤ ˈ A s ə n", "readme": "ɹ ˈ i ː d m i ː", "todo": "t ə d ˈ u ː",
    "sudo": "s ˈ u ː d u ː", "symlink": "s ˈ ɪ m l ɪ ŋ k", "eval": "ɪ v ˈ a l", "venv": "v ˈ ɛ n v", "lofi": "l ˈ Q f I",
    "uber": "ˈ u ː b ə", "tokenizer": "t ˈ Q k ə n I z ə", "tokenization": "t ˌ Q k ə n I z ˈ A ʃ ə n", "cgroup": "s ˈ i ː ɡ ɹ u ː p",
    "qwen": "k w ˈ ɛ n", "rebekah": "ɹ ɪ b ˈ ɛ k ə", "ismir": "ˈ ɪ z m ɪ ə", "unslop": "ʌ n s l ˈ ɒ p", "gaussian": "ɡ ˈ W s i ə n",
    # 常見台灣姓氏（字典裡沒有的）
    "lin": "l ˈ ɪ n", "chen": "ʧ ˈ ɛ n", "wang": "w ˈ ɑ ŋ", "huang": "h w ˈ ɑ ŋ", "zhang": "ʤ ˈ ɑ ŋ",
    "chang": "ʧ ˈ ɑ ŋ", "liu": "l i ˈ u ː", "hsu": "ʃ ˈ u ː", "tsai": "t s ˈ I", "kuo": "k w ˈ Q",
    "cheng": "ʧ ˈ ʌ ŋ", "tseng": "t s ˈ ʌ ŋ", "hsieh": "ʃ j ˈ ɛ", "lai": "l ˈ I", "kao": "k ˈ W",
    "chou": "ʤ ˈ Q", "yeh": "j ˈ ɛ", "hung": "h ˈ ʊ ŋ", "chiu": "ʧ ˈ u ː", "chiang": "ʧ j ˈ ɑ ŋ",
    "su": "s ˈ u ː", "lu": "l ˈ u ː", "tu": "t ˈ u ː", "hu": "h ˈ u ː", "kuan": "k w ˈ ɑ n",
}


def num_words(n: int) -> str:
    if n < 0:
        return "minus " + num_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " and " + num_words(n % 100))
    for size, name in ((10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (1000, "thousand")):
        if n >= size:
            hi, lo = divmod(n, size)
            rest = "" if lo == 0 else (" and " if lo < 100 else " ") + num_words(lo)
            return num_words(hi) + " " + name + rest
    return str(n)


def ordinal_words(n: int) -> str:
    w = num_words(n).split(" ")
    last = w[-1]
    if last in _ORD:
        w[-1] = _ORD[last]
    elif last.endswith("y"):
        w[-1] = last[:-1] + "ieth"
    else:
        w[-1] = last + "th"
    return " ".join(w)


def year_words(n: int) -> str:
    if 2000 <= n <= 2009:
        return "two thousand" + ("" if n == 2000 else " and " + _ONES[n - 2000])
    hi, lo = divmod(n, 100)
    if lo == 0:
        return num_words(hi) + " hundred"
    return num_words(hi) + " " + (("oh " + _ONES[lo]) if lo < 10 else num_words(lo))


def _int(s: str) -> int:
    return int(s.replace(",", ""))


def _time(m: re.Match) -> str:
    h, mi = int(m.group(1)), int(m.group(2))
    ampm = m.group(3)
    if mi == 0:
        out = num_words(h) + ("" if ampm else " o'clock")
    elif mi < 10:
        out = num_words(h) + " oh " + _ONES[mi]
    else:
        out = num_words(h) + " " + num_words(mi)
    return out + (" " + _ampm(ampm) if ampm else "")


def _ampm(s: str) -> str:
    return "A M" if s.lower().startswith("a") else "P M"


def _decimal(m: re.Match) -> str:
    whole, frac = m.group(1), m.group(2)
    return num_words(_int(whole)) + " point " + " ".join(_ONES[int(d)] for d in frac)


def _number(m: re.Match) -> str:
    s = m.group(0)
    n = _int(s)
    if "," not in s and len(s) == 4 and 1100 <= n <= 2099:
        return year_words(n)
    if len(s) > 1 and s.startswith("0"):  # 007、0912 → 逐位念
        return " ".join("oh" if d == "0" else _ONES[int(d)] for d in s)
    if n >= 10**15:
        return " ".join(_ONES[int(d)] for d in s if d.isdigit())
    return num_words(n)


_CURRENCY = {"NT$": "Taiwan dollars", "US$": "US dollars", "$": "dollars", "€": "euros", "£": "pounds", "¥": "yen"}


def _money(m: re.Match) -> str:
    unit = _CURRENCY[m.group(1)]
    whole, cents = m.group(2), m.group(3)
    out = num_words(_int(whole)) + " " + unit
    if cents and int(cents):
        out += " and " + num_words(int(cents.ljust(2, "0")[:2])) + " cents"
    return out


def normalize_numbers(t: str) -> str:
    t = t.replace("–", "-").replace("—", ", ").replace("…", "...")
    t = re.sub(r"(NT\$|US\$|\$|€|£|¥)\s?(\d[\d,]*)(?:\.(\d{1,2}))?\b", _money, t)
    t = re.sub(r"\b(\d{1,2}):(\d{2})(?::\d{2})?\s*(a\.?m\.?|p\.?m\.?)?(?![\w])", _time, t, flags=re.I)
    t = re.sub(r"\b(\d{1,2})\s*(a\.?m\.?|p\.?m\.?)(?![\w])", lambda m: num_words(int(m.group(1))) + " " + _ampm(m.group(2)), t, flags=re.I)
    t = re.sub(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", lambda m: f"{_MONTHS[int(m.group(2))]} {ordinal_words(int(m.group(3)))}, {year_words(int(m.group(1)))}" if 1 <= int(m.group(2)) <= 12 else m.group(0), t)
    t = re.sub(r"(\d)\s*-\s*(\d)", r"\1 to \2", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 percent", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*°\s*C\b", r"\1 degrees Celsius", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*°\s*F\b", r"\1 degrees Fahrenheit", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*°", r"\1 degrees", t)
    t = re.sub(r"\b(\d[\d,]*)(st|nd|rd|th)\b", lambda m: ordinal_words(_int(m.group(1))), t, flags=re.I)
    t = re.sub(r"(?<![\d.])(\d[\d,]*)\.(\d+)\b", _decimal, t)
    t = re.sub(r"(?<!\w)-(?=\d)", "minus ", t)
    t = re.sub(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", t)  # m5 → m five（以前黏成 mfive，被當成新單字去學）
    t = re.sub(r"\d{1,3}(?:,\d{3})+(?!\d)|\d+", _number, t)
    return t


_MONTHS = [""] + "January February March April May June July August September October November December".split()

_SYMBOLS = [
    (r"&", " and "), (r"\+", " plus "), (r"@", " at "), (r"=", " equals "), (r"#", " number "),
    (r"/", " "), (r"\\", " "), (r"[_~^*|<>{}\[\]]", " "), (r'["“”„«»]', " "), (r"[‘’`]", "'"),
    (r"[()（）]", ", "),
]


def british(w: str) -> str:
    """美式的 -ize／-yze 拼法換成英式（字典是英式的）。"""
    return re.sub(r"yz(e[ds]?|ing)$", r"ys\1", re.sub(r"iz(e[ds]?|ing|ations?|ers?)$", r"is\1", w))


def normalize(text: str, words: set[str], guessed: dict[str, str] | None = None) -> str:
    """回傳 Lewis 念得出來的文字；words 是字典裡有的字（小寫）。
    guessed：給一個 dict 的話，字典沒有但猜得出發音的字會留著不拆，並把「字 → 音標」記在裡面（由呼叫的人加進字典）。"""
    t = normalize_numbers(text)
    for pat, rep in _SYMBOLS:
        t = re.sub(pat, rep, t)
    t = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", t)  # stand-up → stand up（字典沒有連字號的字）
    t = re.sub(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", t)

    def fix(m: re.Match) -> str:
        w = m.group(0)
        lw = w.lower()
        if lw in words:
            return w
        if lw.endswith("'s") and lw[:-2] in words:
            return w[:-2]
        if "'" in lw:
            return " ".join(fix(re.match(r".+", p)) for p in w.split("'") if p)
        parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", w)
        if len(parts) > 1:  # camelCase、GPUServer
            return " ".join(fix(re.match(r".+", p)) for p in parts)
        alt = british(lw)
        if alt != lw and alt in words:  # 美式拼法（analyzed、organization）：英式字典收的是 -ise，念法一樣
            return alt
        if len(w) > 1 and w.isupper() or len(w) <= 3:
            return " ".join(w.upper())  # 縮寫逐字母念
        # 拆成兩個認得的字（notebooklm → notebook lm）
        for i in range(len(lw) - 2, 2, -1):
            if lw[:i] in words and (lw[i:] in words and len(lw) - i >= 3):
                return w[:i] + " " + w[i:]
        if guessed is not None and (ph := guess_phonemes(lw)):
            guessed[lw] = ph
            return w
        return " ".join(w.upper())

    t = re.sub(r"[A-Za-z][A-Za-z']*", fix, t)
    t = re.sub(r"\s*,\s*(,\s*)+", ", ", t)
    t = re.sub(r"[ \t]{2,}", " ", t).strip(" ,")
    return t


# ---------- 字典裡沒有的字（多半是人名、外來語）：照拼字規則猜發音 ----------
# 以前是逐字母念（Yiruma → Y I R U M A）。規則照字典裡外來名字的念法（sakura、suzuki、kimono…）：
# 母音用歐陸念法，重音放倒數第二個音節。念不出來的（沒有母音、子音太多）才逐字母念。
_G_CONS = [
    ("sch", "ʃ"), ("tch", "ʧ"), ("tsu", "t s ʊ"), ("ch", "ʧ"), ("sh", "ʃ"), ("th", "θ"), ("ph", "f"), ("wh", "w"), ("ck", "k"),
    ("ng", "ŋ"), ("qu", "k w"), ("ts", "t s"), ("zh", "ʤ"), ("kh", "k"), ("gh", "ɡ"), ("dj", "ʤ"), ("hs", "ʃ"),
    ("b", "b"), ("c", "k"), ("d", "d"), ("f", "f"), ("g", "ɡ"), ("h", "h"), ("j", "ʤ"), ("k", "k"), ("l", "l"), ("m", "m"),
    ("n", "n"), ("p", "p"), ("q", "k"), ("r", "ɹ"), ("s", "s"), ("t", "t"), ("v", "v"), ("w", "w"), ("x", "k s"), ("z", "z"),
]
# 母音：(拼法, 重音時, 非重音時)
_G_VOW = [
    ("eau", "Q", "Q"), ("ai", "I", "I"), ("ay", "A", "A"), ("ei", "A", "A"), ("ey", "A", "i"), ("au", "W", "W"), ("ao", "W", "W"),
    ("ou", "Q", "Q"), ("oo", "u ː", "ʊ"), ("ee", "i ː", "i"), ("ea", "i ː", "i"), ("oi", "Y", "Y"), ("oy", "Y", "Y"),
    ("ie", "i ː", "i"), ("ue", "u ː", "ʊ"), ("eu", "j u ː", "j ʊ"), ("ae", "A", "A"),
    ("a", "ɑ ː", "ə"), ("e", "ɛ", "ɪ"), ("i", "i ː", "ɪ"), ("o", "Q", "Q"), ("u", "u ː", "ʊ"), ("y", "i ː", "i"),
]
_VOWELS = set("aeiouy")


def guess_phonemes(word: str) -> str | None:
    """猜一個字的發音（Kokoro 的音標，空白分隔）；不像念得出來的字回傳 None。"""
    w = word.lower()
    if not re.fullmatch(r"[a-z]{3,24}", w) or not (set(w) & set("aeiou")):
        return None
    if re.search(r"[^aeiouy]{5,}", w):
        return None
    w = re.sub(r"([b-df-hj-np-tv-z])\1", r"\1", w)  # 雙子音念一個（tt → t）
    w = re.sub(r"(?<=[aeiou])h$", "", w)  # 字尾母音後的 h 不發音（Hsieh、Noah）
    if w.startswith("x"):  # 字首的 x（拼音）念成 sh
        w = "sh" + w[1:]
    units: list[tuple[str, str, str]] = []  # (類型 C/V, 重音念法, 非重音念法)
    i = 0
    while i < len(w):
        ch, nxt = w[i], w[i + 1] if i + 1 < len(w) else ""
        if ch == "y" and nxt in "aeiou" and nxt:  # y 後面接母音：當子音（Yiruma、Toyota）
            units.append(("C", "j", "j"))
            i += 1
            continue
        if ch == "c" and nxt in ("e", "i", "y") and nxt:
            units.append(("C", "s", "s"))
            i += 1
            continue
        table = _G_VOW if ch in _VOWELS else _G_CONS
        for sp, a, b in ((t[0], t[1], t[2] if len(t) > 2 else t[1]) for t in table):
            if w.startswith(sp, i):
                units.append(("V" if table is _G_VOW else "C", a, b))
                i += len(sp)
                break
        else:
            return None
    vowels = [k for k, u in enumerate(units) if u[0] == "V"]
    if not vowels or len(vowels) > 8:
        return None
    if len(vowels) > 1 and w.endswith("e") and not w.endswith(("ee", "ie", "ue", "ae")) and len(vowels) == 2 and units[-1][0] == "V":
        # 英文式的字尾不發音 e（name、stone）不是我們要處理的；兩個音節又以 e 結尾的當外來語念 A（Kobe、anime）
        units[-1] = ("V", "A", "A")
    stress = vowels[-2] if len(vowels) >= 2 else vowels[0]
    out: list[str] = []
    for k, (kind, strong, weak) in enumerate(units):
        if kind == "C":
            out.append(strong)
        elif k == stress:
            out.append("ˈ " + strong)
        elif k == vowels[-1] and weak == "ɪ":
            out.append("i")  # 字尾的 i 念成 happy 的那個音（suzuki、sushi）
        else:
            out.append(weak)
    return " ".join(out)


# ---------- 英文句子裡夾中文專有名詞（路名、地名、人名） ----------
CJK_RUN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff][\u3400-\u9fff\uf900-\ufaff0-9·・]*")
_FUNC = {
    "the", "a", "an", "to", "of", "in", "on", "at", "for", "from", "with", "by", "and", "or", "but", "is", "are", "was", "were",
    "be", "it", "its", "this", "that", "your", "you", "i", "we", "my", "will", "would", "can", "have", "has", "there", "then",
    "sir", "not", "as", "about", "near", "take", "via", "until", "shall", "should", "do", "does", "no", "yes", "please",
}


def is_english_matrix(text: str) -> bool:
    """整句是英文、只是夾了幾個中文名字（"Take 忠孝東路 to 台北車站, sir."）→ True。
    中文句子夾英文術語（「幫我看 server5 的 GPU」）→ False。"""
    runs = CJK_RUN.findall(text)
    if not runs:
        return False
    words = [w.lower() for w in re.findall(r"[A-Za-z]{2,}|\b[aAI]\b", text)]
    return len(words) >= max(2, len(runs)) and any(w in _FUNC for w in words)


def split_mixed(text: str) -> list[tuple[str, str]]:
    """把英文句子切成 [("en", …), ("zh", …), …]，中文片段另外用中文發音念。"""
    out: list[tuple[str, str]] = []
    pos = 0
    for m in CJK_RUN.finditer(text):
        if m.start() > pos:
            out.append(("en", text[pos:m.start()]))
        out.append(("zh", m.group(0)))
        pos = m.end()
    if pos < len(text):
        out.append(("en", text[pos:]))
    return out


# ---------- 補充字典 ----------
_VOICELESS = {"p", "t", "k", "f", "θ"}
_SIBILANT = {"s", "z", "ʃ", "ʒ", "ʧ", "ʤ"}


def _plural(word: str, ph: str) -> tuple[str, str] | None:
    if not word.isalpha() or len(word) < 3:
        return None
    last = ph.split()[-1]
    if word.endswith(("s", "x", "z", "ch", "sh")):
        sp = word + "es"
    elif word.endswith("y") and word[-2] not in "aeiou":
        sp = word[:-1] + "ies"
    else:
        sp = word + "s"
    if last in _SIBILANT:
        if not word.endswith(("s", "x", "z", "ch", "sh", "ge", "ce", "se", "ze")):
            return None
        suf = "ɪ z"
    elif last in _VOICELESS:
        suf = "s"
    else:
        suf = "z"
    return sp, ph + " " + suf


_ED_VOICELESS = {"p", "k", "f", "θ", "ʃ", "s", "ʧ"}


def _past(known: dict[str, str]):
    """規則動詞的過去式（asked、created、logged、copied）：英式字典只收了一小部分，沒收的以前第一次逐字母念、之後照外來語規則猜。
    字典有 -ing 形的才當動詞，照它的拼法推：asking → asked、creating → created、logging → logged、copying → copied。"""
    for w in known:
        if len(w) < 5 or not w.endswith("ing") or not w.isalpha():
            continue
        s = w[:-3]
        if s in known:
            base = s
            sp = s[:-1] + "ied" if s.endswith("y") and s[-2:-1] not in ("a", "e", "i", "o", "u") else s + ("d" if s.endswith("e") else "ed")
        elif s + "e" in known:
            base, sp = s + "e", s + "ed"
        elif len(s) > 2 and s[-1] == s[-2] and s[:-1] in known:
            base, sp = s[:-1], s + "ed"
        else:
            continue
        ph = known[base]
        last = ph.split()[-1]
        yield sp, ph + " " + ("t" if last in _ED_VOICELESS else "ɪ d" if last in ("t", "d") else "d")
    for w, ph in known.items():  # 子音 + y 結尾的字典連 -ing 形都沒收（copying、querying）：兩種都補
        if len(w) >= 4 and w.isalpha() and w.endswith("y") and w[-2] not in "aeiou":
            yield w[:-1] + "ied", ph + " d"
            yield w + "ing", ph + " ɪ ŋ"
        elif len(w) >= 6 and w.isalpha() and w.endswith(("ise", "ize", "yse", "yze")):  # 一定是動詞，但字典常常只收原形（prioritise）
            yield w + "d", ph + " d"
            yield w[:-1] + "ing", ph + " ɪ ŋ"


def prune_guessed(guessed: Path, *better: Path) -> int:
    """猜出來的發音檔裡，字典或補充字典現在有的字拿掉（猜的比較差）。回傳拿掉幾個。"""
    if not guessed.exists():
        return 0
    have = load_words(*better)
    lines = guessed.read_text(encoding="utf-8").splitlines(keepends=True)
    keep = [x for x in lines if (w := x.split(" ", 1)[0].lower()) not in have and british(w) not in have]
    if len(keep) != len(lines):
        tmp = guessed.with_suffix(".tmp")
        tmp.write_text("".join(keep), encoding="utf-8")
        tmp.replace(guessed)
    return len(lines) - len(keep)


def build_extra_lexicon(base: Path, out: Path) -> Path:
    """產生補充字典（複數形 + 規則動詞的過去式 + 專有名詞）；字典沒變就沿用舊檔。"""
    if out.exists() and out.stat().st_mtime >= max(base.stat().st_mtime, Path(__file__).stat().st_mtime):
        return out
    known: dict[str, str] = {}
    with open(base, encoding="utf-8") as fh:
        for line in fh:
            w, _, ph = line.rstrip("\n").partition(" ")
            if w and ph:
                known.setdefault(w, ph)
    extra: dict[str, str] = {}
    for w, ph in CUSTOM.items():
        if w not in known:
            extra[w] = ph
            if (p := _plural(w, ph)) and p[0] not in known:
                extra[p[0]] = p[1]
    for w, ph in known.items():
        p = _plural(w, ph)
        if p and p[0] not in known and p[0] not in extra:
            extra[p[0]] = p[1]
    for sp, ph in _past(known):
        if sp not in known:
            extra[sp] = ph  # 蓋掉同拼法的複數形（noted 之類不會撞，撞到時過去式比較常用）
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.writelines(f"{w} {ph}\n" for w, ph in extra.items())
    tmp.replace(out)
    return out


def load_words(*files: Path) -> set[str]:
    words: set[str] = set()
    for f in files:
        if f.exists():
            with open(f, encoding="utf-8") as fh:
                words.update(line.split(" ", 1)[0].lower() for line in fh if line.strip())
    return words
