"""
Auto Metadata Generator (Professional Edition)
------------------------------------------------
Aplikasi desktop offline untuk generate metadata (Title, Description, Keywords,
Category, Author, Copyright) pada gambar secara otomatis menggunakan AI vision
model lokal (BLIP), dengan alur kerja review-sebelum-tulis, backup otomatis,
dan validasi sesuai panduan Adobe Stock -- lalu ditulis ke file gambar via
ExifTool (tanpa mengubah kualitas/ukuran pixel).

Alur kerja:
    1. Pilih Gambar/Folder
    2. Klik "Analisis (AI)"      -> AI membaca gambar, mengisi tabel review
    3. (Opsional) double-click baris untuk edit Title/Description/Keywords
    4. Klik "Tulis ke File"      -> metadata ditulis ke file yang sudah dianalisis

Cara pakai:
    1. Install Python 3.9+ dan ExifTool (lihat README.md)
    2. pip install -r requirements.txt
    3. python app.py
"""

import csv
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, ttk, messagebox

RASTER_EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")
VECTOR_EXT = (".svg", ".pdf", ".ai", ".eps")
SUPPORTED_EXT = RASTER_EXT + VECTOR_EXT

STOPWORDS = set("""
a an the is are was were be been being of in on at to for with and or but
this that these those it its as by from into over under near up down out
photo image picture close view background shot taken there here
his her hers their theirs them they he she we you your our my me him us
who whom whose which what when where why how also very just has have had
having do does did doing not no like look looks make makes something someone
anyone everything lot lots many much more most some any all both each other
another such only own same than then so too can could will would should may
might must about above across after against along among around before behind
below beside between beyond during except inside outside through throughout
toward towards until upon within without while whether either neither one
wear wearing featuring
""".split())

# Adobe Stock guide: adjectives should be descriptive, not subjective.
# These subjective/marketing words get filtered out of keywords.
SUBJECTIVE_WORDS = set("""
cute sensual beautiful gorgeous stunning amazing awesome lovely pretty
adorable perfect incredible wonderful fabulous fantastic charming
attractive sexy handsome breathtaking magnificent
funny silly cool nice weird strange crazy epic fancy great best fun
""".split())

# Nama brand / karakter berhak cipta. BLIP kadang "menebak" karakter terkenal;
# Adobe Stock menolak brand/IP, jadi kata-kata ini dibuang dari title & keyword.
BRAND_WORDS = set("""
mickey minnie pooh winnie marvin martian disney pixar marvel mario luigi
pokemon pikachu snoopy spiderman batman superman hulk simpsons homer
spongebob looney tunes daffy tweety garfield doraemon naruto goku minion
nintendo sonic coca cola pepsi nike adidas mcdonald kfc starbucks lego
ronald elmo kermit shrek barbie popeye tintin asterix smurf
""".split())

# Istilah prompt/AI (dilarang di guide) dan kata sampah khas BLIP.
JARGON_WORDS = set("""
8k 4k 2k hd uhd ultra detailed masterpiece trending quality sharp focus
resolution wallpaper artstation deviantart unreal octane arafed araffe
""".split())

# Pecahan kata hasil decode BLIP yang bukan kata utuh.
JUNK_FRAGMENTS = set("ished thi sery dahoooo ing img dsc dscn untitled copy final export".split())

# Guide Adobe: kata kerja pakai bentuk dasar (run, jump, cook, play).
VERB_ROOTS = {
    "running": "run", "holding": "hold", "wearing": "wear", "smiling": "smile",
    "throwing": "throw", "pointing": "point", "jumping": "jump", "dancing": "dance",
    "drinking": "drink", "eating": "eat", "standing": "stand", "sitting": "sit",
    "walking": "walk", "playing": "play", "riding": "ride", "cooking": "cook",
    "flying": "fly", "swimming": "swim", "posing": "pose", "selling": "sell",
    "growing": "grow", "cutting": "cut", "pouring": "pour", "singing": "sing",
    "working": "work", "writing": "write", "reading": "read", "laughing": "laugh",
    "sleeping": "sleep", "waving": "wave", "carrying": "carry", "climbing": "climb",
    "driving": "drive", "shooting": "shoot", "jogging": "jog", "making": "make",
    "illustrated": "illustration", "drawn": "drawing", "cartoons": "cartoon",
}

IRREGULAR_PLURALS = {
    "clothes": "clothing", "potatoes": "potato", "tomatoes": "tomato",
    "leaves": "leaf", "wolves": "wolf", "loaves": "loaf", "shelves": "shelf",
    "mice": "mouse", "feet": "foot", "teeth": "tooth", "knives": "knife",
}

# Karakter/maskot belum tentu "tanpa orang" -> jangan otomatis tambah "no people".
CHARACTER_WORDS = set("""
character mascot creature monster robot alien humanoid anthropomorphic puppet
""".split())

# Frasa baku (compound) yang boleh jadi satu keyword menurut guide.
COMPOUNDS = [
    "ice cream", "hot dog", "french fries", "fast food", "still life", "close up",
    "copy space", "flat lay", "social media", "soft drink", "coffee cup",
    "tennis racket", "speech bubble", "gold bar", "sewing machine", "rubber hose",
]

# Mode jumlah keyword: (min_df, target). min_df = kata dari caption AI harus muncul
# di minimal sekian caption. 'many' menerima kata yang hanya muncul 1x (lebih banyak,
# tapi sebagian bisa meleset -- diletakkan paling belakang agar mudah dipangkas).
KEYWORD_MODES = {"strict": (2, 15), "balanced": (2, 25), "many": (1, 32)}
DEFAULT_KEYWORD_MODE = "many"
# Pelengkap generik untuk file vector (tidak mengarang detail gambar).
VECTOR_PAD_TERMS = ["art", "design", "digital", "drawing", "artwork", "creative",
                    "decorative", "concept"]

# Kata yang tidak boleh jadi akhir title ("... headphones on", "... with a").
DANGLING = set("""
a an the of with and in on at to for by from his her their its or but is are that
""".split())

# Common irregular plural -> singular exceptions where naive "strip s" would
# be wrong (these already look "plural" but should stay as-is).
SINGULAR_EXCEPTIONS = set("""
glass grass class dress kiss boss chess cross bass tennis lens news
business focus circus canvas gas plus bonus series species
sunglasses eyeglasses pants jeans shorts scissors trousers leggings
""".split())

PERSON_WORDS = set("""
man woman men women boy girl child children kid kids person people
baby babies teen teenager adult human face portrait couple family
""".split())

# Very small concept map: if enough of a category's trigger words show up
# in the caption(s), we tag that concept -- mirrors Adobe's "Concept" field.
CONCEPT_MAP = {
    "lifestyle": {"lifestyle", "relax", "home", "family", "friend", "casual"},
    "business": {"business", "office", "meeting", "work", "laptop", "desk", "corporate"},
    "food": {"food", "meal", "dish", "cook", "kitchen", "eat", "restaurant", "plate"},
    "nature": {"nature", "forest", "mountain", "landscape", "outdoor", "tree", "sky", "water"},
    "travel": {"travel", "tourist", "vacation", "trip", "landmark", "journey"},
    "fashion": {"fashion", "model", "outfit", "clothing", "dress", "wardrobe"},
    "technology": {"technology", "computer", "digital", "device", "screen", "tech"},
    "sport": {"sport", "fitness", "exercise", "gym", "athlete"},
    "architecture": {"architecture", "building", "structure", "interior", "exterior"},
    "3d render": {"3d", "render", "rendering"},
    "illustration": {"illustration", "graphic", "vector", "icon"},
}

# Rough mapping of our internal concept keys to Adobe Stock's public category
# names. This is a best-effort SUPPLEMENTAL tag written into file metadata --
# it is NOT the same as the category dropdown you pick when actually
# uploading to the Adobe Stock Contributor portal (that can only be set on
# their website at upload time, not via embedded file metadata).
CATEGORY_LABELS = {
    "lifestyle": "Lifestyle",
    "business": "Business",
    "food": "Food and drink",
    "nature": "Landscapes",
    "travel": "Travel",
    "fashion": "Lifestyle",
    "technology": "Technology",
    "sport": "Sports",
    "architecture": "Buildings and Architecture",
    "3d render": "Graphic Resources",
    "illustration": "Graphic Resources",
}

# Daftar kategori resmi Adobe Stock (ID angka 1-21). Kolom "Category" di CSV
# Adobe HARUS berupa angka ini, bukan teks.
ADOBE_CATEGORY_IDS = {
    "animals": 1,
    "buildings and architecture": 2,
    "business": 3,
    "drinks": 4,
    "the environment": 5,
    "states of mind": 6,
    "food": 7,
    "graphic resources": 8,
    "hobbies and leisure": 9,
    "industry": 10,
    "landscapes": 11,
    "lifestyle": 12,
    "people": 13,
    "plants and flowers": 14,
    "culture and religion": 15,
    "science": 16,
    "social issues": 17,
    "sports": 18,
    "technology": 19,
    "transport": 20,
    "travel": 21,
}
# Alias untuk label yang dihasilkan CATEGORY_LABELS di atas
ADOBE_CATEGORY_ALIASES = {
    "food and drink": 7,
}
ADOBE_DEFAULT_CATEGORY = 8  # Graphic Resources -- paling umum untuk file vector
ADOBE_MAX_KEYWORDS = 49
ADOBE_MAX_TITLE = 200
ADOBE_CSV_HEADER = ["Filename", "Title", "Keywords", "Category", "Releases"]

# --- Record statuses (drives both the review table and the write step) -----
STATUS_PENDING = "Menunggu"
STATUS_SKIPPED_EXISTING = "Dilewati (sudah ada metadata)"
STATUS_ANALYZED = "Teranalisis"
STATUS_EDITED = "Diedit (siap ditulis)"
STATUS_WRITTEN = "Selesai ditulis"
STATUS_EXPORTED_CSV = "Diekspor ke CSV (vector)"
STATUS_ERROR_ANALYZE = "Gagal analisis"
STATUS_ERROR_WRITE = "Gagal tulis"

WRITABLE_STATUSES = (STATUS_ANALYZED, STATUS_EDITED)

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
DEFAULT_CONFIG = {
    "author": "",
    "copyright": "",
    "credit": "",
    "always_keywords": [],
    "backup_enabled": True,
    "skip_existing": True,
    "keyword_mode": DEFAULT_KEYWORD_MODE,
}


# ============================================================================
# Pure logic helpers (no GUI / no AI model needed -- easiest to test/verify)
# ============================================================================

def is_vector_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in VECTOR_EXT


def singularize(word: str) -> str:
    """Heuristik kecil: cats -> cat, boxes -> box, glasses -> glass,
    houses -> house. Bukan lemmatizer penuh."""
    if word in SINGULAR_EXCEPTIONS:
        return word
    if word in IRREGULAR_PLURALS:
        return IRREGULAR_PLURALS[word]
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        return word[:-1]
    return word


def extract_words(text: str):
    return re.findall(r"[a-z0-9]+", text.lower())


def _blocked(w: str) -> bool:
    return (w in STOPWORDS or w in SUBJECTIVE_WORDS or w in BRAND_WORDS
            or w in JARGON_WORDS or w in JUNK_FRAGMENTS)


def normalize_word(w: str):
    """Ubah satu kata caption jadi kandidat keyword sesuai guide Adobe
    (singular, bentuk dasar verba, bukan stopword/subjektif/brand/jargon).
    Mengembalikan None kalau kata harus dibuang."""
    w = w.lower()
    if w == "3d":
        return w
    if w.isdigit() or _blocked(w):
        return None
    w = VERB_ROOTS.get(w) or singularize(w)
    if len(w) < 3 or _blocked(w):
        return None
    if re.search(r"(.)\1\1", w):          # 'dahoooo', 'aaaa'
        return None
    if not re.search(r"[aeiouy]", w):       # tanpa vokal = pecahan/typo
        return None
    return w


_LEAD_PATTERNS = [
    (r"^(there (is|are)|this is|here (is|are)|it is|these are|those are)\s+", ""),
    (r"^(an?|the|some)\s+", ""),
    (r"^(cartoon|animated)\s+(image|picture|drawing|illustration|photo)\s+of\s+(an?\s+|the\s+)?", "cartoon "),
    (r"^(close up|closeup)\s+(photo|image|picture)?\s*of\s+(an?\s+|the\s+)?", ""),
    (r"^(image|picture|photo|photograph|drawing|painting|illustration|sketch|view|screenshot)\s+of\s+(an?\s+|the\s+)?", ""),
]


def _strip_dangling(tokens):
    while tokens and tokens[-1] in DANGLING:
        tokens.pop()
    while tokens and tokens[0] in DANGLING:
        tokens.pop(0)
    return tokens


def clean_caption(caption: str) -> str:
    """Bersihkan caption mentah BLIP jadi frasa subjek yang natural:
    buang 'There is a...', 'that is', kata ganti (his/her), kata subjektif,
    brand, kata ganda, dan kata menggantung di ujung."""
    text = caption.lower().strip()
    text = re.sub(r"[^a-z0-9\s,'-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    changed = True
    while changed:
        changed = False
        for pat, repl in _LEAD_PATTERNS:
            new = re.sub(pat, repl, text)
            if new != text:
                text, changed = new, True

    text = re.sub(r"^cartoon of (an?\s+|the\s+)?", "cartoon ", text)
    text = re.sub(r"\s+(in|on|at) (it|there|here)$", "", text)
    text = re.sub(r"\b(that|who|which)\s+(is|are)\s+", "", text)
    text = re.sub(r"\s+(in|on|with|by|at)\s+(his|her|their|its|the)\s+\w+$", "", text)
    text = re.sub(r"\b(his|her|their|its)\s+", "", text)
    text = re.sub(r"\b(\w+)\s+and\s+\1\b", r"\1", text)   # 'spoon and spoon'
    text = re.sub(r"\b(\w+)\s+\1\b", r"\1", text)         # 'spoon spoon'

    tokens = [t for t in text.split()
              if t.strip(",") not in SUBJECTIVE_WORDS
              and t.strip(",") not in BRAND_WORDS
              and t.strip(",") not in JARGON_WORDS]
    tokens = _strip_dangling(tokens)
    return " ".join(tokens).strip(" ,.;:")


def make_title(caption: str, max_chars=70, is_vector=False) -> str:
    """Title sesuai guide: <=70 karakter (batas keras 200), subjek utama di
    depan, tanpa brand/kata subjektif/titik akhir. Untuk vector, medium
    disebut di depan seperti contoh resmi Adobe ('Illustration of ...')."""
    subject = clean_caption(caption)
    if not subject:
        return "Untitled"
    if is_vector and not re.search(r"\b(vector|illustration)\b", subject):
        subject = "vector illustration of " + subject

    if len(subject) > max_chars:
        subject = subject[:max_chars].rsplit(" ", 1)[0]
        subject = " ".join(_strip_dangling(subject.split()))
    title = subject.strip(" ,.;:")
    return (title[:1].upper() + title[1:]) if title else "Untitled"


def make_description(caption: str) -> str:
    desc = clean_caption(caption)
    return (desc[:1].upper() + desc[1:]) if desc else caption.strip()


def find_blocked_terms(all_captions):
    """Nama brand/karakter berhak cipta yang 'ditebak' AI -- dipakai untuk
    memberi peringatan agar gambarnya dicek manual."""
    found = set()
    for cap in all_captions:
        found.update(w for w in extract_words(cap) if w in BRAND_WORDS)
    return sorted(found)


def _color_name(r, g, b):
    import colorsys
    h, sat, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    h *= 360
    if v < 0.2:
        return "black"
    if sat < 0.12:
        return "white" if v > 0.85 else "gray"
    if h < 15 or h >= 345:
        return "pink" if (sat < 0.5 and v > 0.8) else "red"
    if h < 40:
        return "orange" if v > 0.6 else "brown"
    if h < 65:
        return "yellow" if v > 0.6 else "brown"
    if h < 170:
        return "green"
    if h < 200:
        return "turquoise"
    if h < 255:
        return "blue"
    if h < 300:
        return "purple"
    return "pink"


def dominant_colors(image_path, max_colors=4, min_share=0.06):
    """Warna dominan dari gambar itu sendiri (terukur, bukan tebakan AI).
    Warna latar (yang menutupi tepi gambar) diabaikan. Gagal -> []."""
    try:
        from collections import Counter
        from PIL import Image
        im = Image.open(image_path).convert("RGBA")
        im.thumbnail((96, 96))
        w, h = im.size

        def name(px):
            return None if px[3] < 128 else _color_name(*px[:3])

        border = [name(im.getpixel((x, y))) for x in range(w) for y in (0, h - 1)]
        border += [name(im.getpixel((x, y))) for y in range(h) for x in (0, w - 1)]
        bg, bg_n = Counter(border).most_common(1)[0]
        background = bg if bg_n / max(len(border), 1) > 0.6 else "__none__"

        counts = Counter(name(px) for px in im.getdata())
        counts.pop(None, None)
        counts.pop(background, None)
        total = sum(counts.values()) or 1
        return [n for n, c in counts.most_common() if c / total >= min_share][:max_colors]
    except Exception:
        return []


def filename_hints(path, max_terms=8):
    """Kata deskriptif dari NAMA FILE buatan pengguna (mis. 'retro-rubber-hose-
    cartoon-mascot'). Timestamp, nomor '(4)', dan kata sampah dibuang. Kata brand
    otomatis tersaring oleh normalize_word."""
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    stem = re.sub(r"\(\d+\)", " ", stem)
    stem = re.sub(r"\d{6,}", " ", stem)
    low = " " + " ".join(re.findall(r"[a-z0-9]+", stem)) + " "
    terms, used = [], set()
    for phrase in COMPOUNDS:
        if f" {phrase} " in low:
            terms.append(phrase)
            used.update(phrase.split())
    for w in low.split():
        nw = normalize_word(w)
        if nw and nw not in terms and w not in used and nw not in used:
            terms.append(nw)
    return terms[:max_terms]


def build_keywords(all_captions, title: str, min_kw=15, max_kw=35, is_vector=False,
                   mode=DEFAULT_KEYWORD_MODE, hints=None, colors=None):
    """Keyword sesuai guide Adobe / MASTER_METADATA.
    Urutan (yang di depan paling berbobot di pencarian Adobe):
      1. semua kata penting dari title (10 pertama)
      2. frasa baku + medium (vector/illustration/graphic) + kata dari nama file
      3. kata dari caption AI yang disepakati >=2 caption (atau ada di caption utama)
      4. warna dominan hasil analisis gambar
      5. (mode 'many') kata yang hanya muncul di 1 caption -> kurang pasti
      6. (vector) pelengkap generik sampai target
      7. 'no people', 'nobody' paling akhir bila tidak ada orang/karakter
    """
    min_df, target = KEYWORD_MODES.get(mode, KEYWORD_MODES[DEFAULT_KEYWORD_MODE])
    target = min(target, max_kw - 2)

    # Caption yang menyebut brand/karakter berlisensi ("mickey mouse ...") tidak
    # dipercaya: kata-kata lain di dalamnya (mis. 'mouse') ikut dibuang.
    clean_caps = [c for c in all_captions
                  if not any(w in BRAND_WORDS for w in extract_words(c))]
    if clean_caps:
        all_captions = clean_caps

    title_words = []
    for w in extract_words(title):
        nw = normalize_word(w)
        if nw and nw not in title_words:
            title_words.append(nw)

    df, order = {}, []
    for cap in all_captions:
        seen = set()
        for w in extract_words(cap):
            nw = normalize_word(w)
            if nw and nw not in seen:
                seen.add(nw)
                if nw not in df:
                    df[nw] = 0
                    order.append(nw)
                df[nw] += 1

    main_words = set()
    if all_captions:
        for w in extract_words(all_captions[0]):
            nw = normalize_word(w)
            if nw:
                main_words.add(nw)

    sure = [w for w in order if w not in title_words and (df[w] >= 2 or w in main_words)]
    sure.sort(key=lambda w: -df[w])
    unsure = [w for w in order if w not in title_words and w not in sure] if min_df <= 1 else []

    compounds = []
    low_caps = [" " + " ".join(extract_words(c)) + " " for c in all_captions]
    for phrase in COMPOUNDS:
        hits = sum(1 for c in low_caps if f" {phrase} " in c)
        in_main = bool(low_caps) and f" {phrase} " in low_caps[0]
        if hits >= 2 or in_main:
            if all(p in title_words for p in phrase.split()):
                continue
            compounds.append(phrase)

    hint_terms = list(hints or [])
    for phrase in compounds + [h for h in hint_terms if " " in h]:
        parts = phrase.split()
        sure = [w for w in sure if w not in parts]
        unsure = [w for w in unsure if w not in parts]
        hint_terms = [h for h in hint_terms if h not in parts]

    medium = ["vector", "illustration", "graphic"] if is_vector else []

    ordered = []
    for w in title_words + compounds + medium + hint_terms + sure + list(colors or []) + unsure:
        if w not in ordered:
            ordered.append(w)

    if is_vector:
        for extra in VECTOR_PAD_TERMS:
            if len(ordered) >= target:
                break
            if extra not in ordered:
                ordered.append(extra)

    has_person = any(w in PERSON_WORDS for w in ordered)
    has_character = any(w in CHARACTER_WORDS for w in ordered)
    if not has_person and not has_character:
        keywords = ordered[:max_kw - 2] + ["no people", "nobody"]
    else:
        keywords = ordered[:max_kw]
    return keywords[:max_kw], min_kw


def detect_concepts(all_captions, min_df=2):
    counts = {}
    for cap in all_captions:
        for w in set(extract_words(cap)):
            counts[w] = counts.get(w, 0) + 1
    main = set(extract_words(all_captions[0])) if all_captions else set()
    words = {w for w, c in counts.items() if c >= min_df or w in main}
    scored = []
    for name, triggers in CONCEPT_MAP.items():
        overlap = words & triggers
        if overlap:
            scored.append((len(overlap), name))
    scored.sort(key=lambda pair: -pair[0])
    return [name for _, name in scored]


def map_category(concepts):
    """Best-effort supplemental category label from detected concepts."""
    for c in concepts:
        if c in CATEGORY_LABELS:
            return CATEGORY_LABELS[c]
    return ""


def validate_and_trim(title: str, keywords: list, max_title_chars=ADOBE_MAX_TITLE,
                      max_keywords=ADOBE_MAX_KEYWORDS):
    """Enforce Adobe Stock's HARD limits (200 char title, 49 keywords) as a
    safety net, regardless of what produced the title/keywords. Juga membuang
    duplikat dan menyamakan keyword jadi huruf kecil."""
    warnings = []
    clean, seen = [], set()
    for kw in keywords:
        k = kw.strip().lower()
        if k and k not in seen:
            seen.add(k)
            clean.append(k)
    keywords = clean
    if len(title) > max_title_chars:
        trimmed = title[:max_title_chars].rsplit(" ", 1)[0]
        title = trimmed.rstrip(",.;: ") or title[:max_title_chars]
        warnings.append(f"Title dipotong ke {max_title_chars} karakter (batas keras Adobe Stock).")
    if len(keywords) > max_keywords:
        keywords = keywords[:max_keywords]
        warnings.append(f"Keyword dipotong ke {max_keywords} (batas keras Adobe Stock).")
    return title, keywords, warnings


def parse_existing_metadata_json(json_text: str) -> dict:
    """Parse the JSON exiftool -j output (a list with one object) into a
    plain dict. Returns {} for anything unexpected instead of raising, since
    this only gates an optional 'skip existing' convenience feature."""
    try:
        data = json.loads(json_text)
    except (ValueError, TypeError):
        return {}
    if isinstance(data, list) and data:
        return data[0]
    return {}


def load_config() -> dict:
    cfg = DEFAULT_CONFIG.copy()
    if os.path.isfile(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                cfg.update(saved)
        except (ValueError, OSError):
            pass  # corrupt config -> fall back to defaults rather than crash
    return cfg


def save_config(cfg: dict):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


def adobe_category_id(category, default=ADOBE_DEFAULT_CATEGORY) -> int:
    """Ubah isi kolom Category (angka, atau teks seperti 'Graphic Resources')
    menjadi ID angka 1-21 yang diminta Adobe Stock. Kalau tidak dikenali,
    pakai default (Graphic Resources)."""
    text = str(category or "").strip().lower()
    if not text:
        return default
    if text.isdigit():
        n = int(text)
        return n if 1 <= n <= 21 else default
    if text in ADOBE_CATEGORY_IDS:
        return ADOBE_CATEGORY_IDS[text]
    if text in ADOBE_CATEGORY_ALIASES:
        return ADOBE_CATEGORY_ALIASES[text]
    return default


def export_csv_report(csv_path, records):
    """Ekspor metadata ke CSV dengan format template Adobe Stock:
    Filename,Title,Keywords,Category,Releases
    - Keywords dipisah koma (maks 49), Title maks 200 karakter
    - Category berupa angka 1-21
    - Releases dikosongkan (header tetap ada)
    Adobe tidak punya kolom Description, jadi Description tidak diekspor."""
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(ADOBE_CSV_HEADER)
        for r in records:
            title, keywords, _ = validate_and_trim(
                r.title, list(r.keywords),
                max_title_chars=ADOBE_MAX_TITLE, max_keywords=ADOBE_MAX_KEYWORDS,
            )
            writer.writerow([
                os.path.basename(r.path),
                title,
                ", ".join(keywords),
                adobe_category_id(r.category),
                "",
            ])


def backup_file(path):
    """Copy the original file into a sibling _metadata_backup folder before
    it gets overwritten, so mistakes are always recoverable. Skips if a
    backup already exists (won't clobber an earlier, cleaner backup)."""
    backup_dir = os.path.join(os.path.dirname(path), "_metadata_backup")
    os.makedirs(backup_dir, exist_ok=True)
    dest = os.path.join(backup_dir, os.path.basename(path))
    if not os.path.exists(dest):
        shutil.copy2(path, dest)


# ============================================================================
# ExifTool integration
# ============================================================================

def find_exiftool():
    """Look for exiftool on PATH first, then next to this script (common
    on Windows where users just drop exiftool.exe in the app folder)."""
    found = shutil.which("exiftool") or shutil.which("exiftool.exe")
    if found:
        return found

    script_dir = os.path.dirname(os.path.abspath(__file__))
    for name in ("exiftool.exe", "exiftool"):
        candidate = os.path.join(script_dir, name)
        if os.path.isfile(candidate):
            return candidate

    return None


def check_exiftool():
    return find_exiftool() is not None


def find_ghostscript():
    """Look for Ghostscript, needed to rasterize PDF/AI/EPS files into a
    PNG preview for the AI model. Checks common binary names on each OS,
    then PATH, then next to this script."""
    if os.name == "nt":
        candidates = ["gswin64c.exe", "gswin64c", "gswin32c.exe", "gswin32c"]
    else:
        candidates = ["gs"]

    for name in candidates:
        found = shutil.which(name)
        if found:
            return found

    script_dir = os.path.dirname(os.path.abspath(__file__))
    for name in candidates:
        candidate = os.path.join(script_dir, name)
        if os.path.isfile(candidate):
            return candidate

    return None


def find_resvg():
    """Look for the resvg CLI (standalone SVG renderer, no system
    dependencies -- preferred over cairosvg, especially on Windows where
    cairosvg needs a native Cairo library that's often missing)."""
    candidates = ["resvg.exe", "resvg"] if os.name == "nt" else ["resvg"]

    for name in candidates:
        found = shutil.which(name)
        if found:
            return found

    script_dir = os.path.dirname(os.path.abspath(__file__))
    for name in candidates:
        candidate = os.path.join(script_dir, name)
        if os.path.isfile(candidate):
            return candidate

    return None


def check_cairosvg() -> bool:
    """True if the cairosvg PYTHON PACKAGE can be imported. Note this can
    still fail later at actual render time on Windows if the native Cairo
    graphics library isn't installed on the system (a separate, non-pip
    dependency) -- that failure surfaces as an OSError, not ImportError,
    which is why this catches broadly rather than just ImportError."""
    try:
        import cairosvg  # noqa: F401
        return True
    except Exception:
        return False


def rasterize_svg_with_resvg(resvg_path, svg_path, out_path, width=1024):
    """Render an SVG to PNG using the standalone resvg CLI. No system
    graphics library needed -- this is why it's tried first. Only touches
    the temp preview file -- the original .svg is never modified here."""
    result = subprocess.run(
        [resvg_path, "-w", str(width), svg_path, out_path],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "resvg gagal me-render SVG")
    if not os.path.isfile(out_path):
        raise RuntimeError("resvg tidak menghasilkan file preview")


def rasterize_svg_with_cairosvg(svg_path, out_path, width=1024):
    """Render an SVG to PNG using cairosvg (pure Python, but needs the
    native Cairo graphics library installed on the system -- commonly
    missing on Windows). Only touches the temp preview file.

    Some SVGs (rare, but real) declare neither width/height nor a
    viewBox on the root <svg> element, which makes cairosvg unable to
    infer a canvas size on its own. parent_width/parent_height gives it
    a fallback size to resolve against instead of raising ValueError."""
    import cairosvg
    cairosvg.svg2png(
        url=svg_path, write_to=out_path,
        output_width=width, parent_width=width, parent_height=width,
    )


def rasterize_svg(svg_path, out_path, width=1024):
    """Render an SVG to a PNG preview, trying resvg first (standalone
    binary, most reliable, no system dependencies) and falling back to
    cairosvg if resvg isn't installed. Never lets a native-library error
    (like the missing-Cairo-DLL issue on Windows) crash the whole app --
    it's always converted into one clear, actionable RuntimeError."""
    resvg_path = find_resvg()
    if resvg_path:
        rasterize_svg_with_resvg(resvg_path, svg_path, out_path, width)
        return

    if check_cairosvg():
        try:
            rasterize_svg_with_cairosvg(svg_path, out_path, width)
            return
        except Exception as e:
            cairosvg_error = str(e)
    else:
        cairosvg_error = "package 'cairosvg' belum terinstall"

    raise RuntimeError(
        "Tidak bisa me-render preview SVG. Install salah satu dari ini:\n"
        "  1) resvg (DISARANKAN -- satu file .exe, tanpa dependency sistem, "
        "lihat README.md) -- tidak ditemukan, atau\n"
        "  2) cairosvg + Cairo graphics library -- error saat dicoba: " + cairosvg_error
    )


def rasterize_with_ghostscript(gs_path, src_path, out_path, dpi=150, eps_crop=False):
    """Render the first page/artboard of a PDF/AI/EPS file to a PNG preview
    using Ghostscript. Only touches the temp preview file -- the original
    vector file is never modified here."""
    cmd = [
        gs_path,
        "-dNOPAUSE", "-dBATCH", "-dSAFER",
        "-sDEVICE=png16m",
        f"-r{dpi}",
        "-dFirstPage=1", "-dLastPage=1",
    ]
    if eps_crop:
        cmd.append("-dEPSCrop")
    cmd += [f"-sOutputFile={out_path}", src_path]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Ghostscript gagal me-render file")
    if not os.path.isfile(out_path):
        raise RuntimeError("Ghostscript tidak menghasilkan file preview")


def get_captioning_image(path, tmp_dir):
    """Return (image_path_for_ai, is_temp_file) that the BLIP model can
    read. Raster files are returned as-is. Vector files are rasterized
    into a temp PNG inside tmp_dir first, since BLIP works on pixels, not
    vector drawing commands -- the ORIGINAL vector file is never touched
    by this step. Raises RuntimeError with an actionable message if a
    required external tool is missing."""
    ext = os.path.splitext(path)[1].lower()

    if ext in RASTER_EXT:
        return path, False

    if ext == ".svg":
        out_path = os.path.join(tmp_dir, "preview.png")
        rasterize_svg(path, out_path)
        return out_path, True

    if ext in (".pdf", ".ai", ".eps"):
        gs_path = find_ghostscript()
        if not gs_path:
            raise RuntimeError(
                "File PDF/AI/EPS butuh Ghostscript, belum ditemukan di sistem (lihat README.md)"
            )
        out_path = os.path.join(tmp_dir, "preview.png")
        rasterize_with_ghostscript(gs_path, path, out_path, eps_crop=(ext == ".eps"))
        return out_path, True

    raise RuntimeError(f"Format file tidak didukung: {ext}")


def read_existing_metadata(exiftool_path, image_path) -> dict:
    """Best-effort read of existing Title/Keywords. Returns {} on any
    failure instead of raising -- this only gates the optional 'skip
    existing metadata' convenience feature, it should never block the
    main flow."""
    try:
        result = subprocess.run(
            [exiftool_path, "-j", "-Title", "-Keywords", image_path],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            return {}
        return parse_existing_metadata_json(result.stdout)
    except Exception:
        return {}


SVG_NS = "http://www.w3.org/2000/svg"
RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
DC_NS = "http://purl.org/dc/elements/1.1/"


def write_svg_metadata(svg_path, title, description, keywords, category="", config=None):
    """ExifTool can only READ SVG metadata, not write it (confirmed via
    `exiftool -listwf` -- SVG is read-only in every ExifTool version).
    So for SVG we write metadata directly into the file's own XML: a
    <title>/<desc> pair (the standard SVG accessibility elements) plus an
    embedded RDF block using Dublin Core terms -- the same convention
    Inkscape and Illustrator use. This only adds elements; it never
    touches any path/shape/gradient data, so the artwork itself is
    untouched. Re-running this on an already-tagged file replaces the
    previous tags instead of stacking duplicates.

    Caveat: Python's built-in XML writer does not preserve XML comments or
    a DOCTYPE if the original file had one (rare in typical exported
    SVGs). This has no effect on how the SVG renders.
    """
    import xml.etree.ElementTree as ET

    config = config or {}
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("rdf", RDF_NS)
    ET.register_namespace("dc", DC_NS)

    tree = ET.parse(svg_path)
    root = tree.getroot()

    title_el = root.find(f"{{{SVG_NS}}}title")
    if title_el is None:
        title_el = ET.Element(f"{{{SVG_NS}}}title")
        root.insert(0, title_el)
    title_el.text = title

    desc_el = root.find(f"{{{SVG_NS}}}desc")
    if desc_el is None:
        desc_el = ET.Element(f"{{{SVG_NS}}}desc")
        root.insert(1, desc_el)
    desc_el.text = description

    # Drop any metadata block we previously added, so re-runs replace
    # rather than stack duplicate RDF blocks.
    for old_md in root.findall(f"{{{SVG_NS}}}metadata"):
        root.remove(old_md)

    metadata_el = ET.Element(f"{{{SVG_NS}}}metadata")
    rdf_el = ET.SubElement(metadata_el, f"{{{RDF_NS}}}RDF")
    rdf_desc = ET.SubElement(rdf_el, f"{{{RDF_NS}}}Description")
    rdf_desc.set(f"{{{RDF_NS}}}about", "")

    ET.SubElement(rdf_desc, f"{{{DC_NS}}}title").text = title
    ET.SubElement(rdf_desc, f"{{{DC_NS}}}description").text = description

    if keywords:
        subject_el = ET.SubElement(rdf_desc, f"{{{DC_NS}}}subject")
        bag_el = ET.SubElement(subject_el, f"{{{RDF_NS}}}Bag")
        for kw in keywords:
            ET.SubElement(bag_el, f"{{{RDF_NS}}}li").text = kw

    author = (config.get("author") or "").strip()
    if author:
        ET.SubElement(rdf_desc, f"{{{DC_NS}}}creator").text = author

    copyright_text = (config.get("copyright") or "").strip()
    if copyright_text:
        ET.SubElement(rdf_desc, f"{{{DC_NS}}}rights").text = copyright_text

    if category:
        ET.SubElement(rdf_desc, f"{{{DC_NS}}}type").text = category

    root.insert(2, metadata_el)

    tree.write(svg_path, encoding="utf-8", xml_declaration=True)


def write_exiftool_metadata(image_path, title, description, keywords, category="", config=None):
    """Writes metadata via ExifTool -- used for raster formats plus
    PDF/AI/EPS (all confirmed writable: `exiftool -listwf`)."""
    exiftool_path = find_exiftool()
    if not exiftool_path:
        raise RuntimeError("exiftool tidak ditemukan")

    kw_args = []
    for kw in keywords:
        kw_args += [f"-Keywords={kw}", f"-XMP-dc:Subject={kw}"]

    extra_args = []
    config = config or {}
    author = (config.get("author") or "").strip()
    copyright_text = (config.get("copyright") or "").strip()
    credit = (config.get("credit") or "").strip()
    if author:
        extra_args += [
            f"-Artist={author}",
            f"-XMP-dc:Creator={author}",
            f"-IPTC:By-line={author}",
        ]
    if copyright_text:
        extra_args += [
            f"-Copyright={copyright_text}",
            f"-XMP-dc:Rights={copyright_text}",
            f"-IPTC:CopyrightNotice={copyright_text}",
        ]
    if credit:
        extra_args += [f"-IPTC:Credit={credit}"]
    if category:
        extra_args += [f"-IPTC:SupplementalCategories={category}"]

    cmd = [
        exiftool_path,
        "-overwrite_original",  # tidak menyisakan file backup _original bawaan exiftool
        f"-Title={title}",
        f"-XMP-dc:Title={title}",
        f"-ImageDescription={description}",
        f"-XMP-dc:Description={description}",
        f"-IPTC:Caption-Abstract={description}",
        *extra_args,
        *kw_args,
        image_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "ExifTool gagal menulis metadata")


def write_metadata(image_path, title, description, keywords, category="", config=None):
    """Dispatches to the right writer: SVG needs its own XML-based writer
    (ExifTool cannot write SVG); everything else (raster + PDF/AI/EPS)
    goes through ExifTool.

    Note: the app's GUI flow currently only calls this for RASTER files --
    vector files (SVG/PDF/AI/EPS) have their metadata exported to a CSV
    instead of being embedded (see App._write_worker). This function is
    kept fully working for all formats regardless, in case that ever
    needs to change or the function is reused outside the GUI."""
    ext = os.path.splitext(image_path)[1].lower()
    if ext == ".svg":
        write_svg_metadata(image_path, title, description, keywords, category, config)
    else:
        write_exiftool_metadata(image_path, title, description, keywords, category, config)


# ============================================================================
# AI captioning
# ============================================================================

class Captioner:
    """Wraps a local BLIP model for image captioning. Loaded lazily so the
    app starts instantly and only downloads/loads the model on first use."""

    def __init__(self, log_fn=print):
        self.model = None
        self.processor = None
        self.device = "cpu"
        self.log = log_fn

    def load(self):
        if self.model is not None:
            return
        self.log("Memuat model AI lokal (BLIP-large)... (pertama kali akan mengunduh ±1.9GB)")
        from transformers import BlipProcessor, BlipForConditionalGeneration
        import torch
        self.torch = torch
        self.processor = BlipProcessor.from_pretrained(
            "Salesforce/blip-image-captioning-large"
        )
        self.model = BlipForConditionalGeneration.from_pretrained(
            "Salesforce/blip-image-captioning-large"
        )
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model.to(self.device)
        self.log(f"Model siap. Berjalan di: {self.device.upper()}")

    def caption_variants(self, image_path, n_samples=6):
        """Generate one high-quality beam-search caption (used for Title/
        Description) plus several sampled variants (used to enrich the
        keyword pool)."""
        from PIL import Image
        raw_image = Image.open(image_path).convert("RGB")
        inputs = self.processor(raw_image, return_tensors="pt").to(self.device)

        main_out = self.model.generate(
            **inputs,
            max_new_tokens=60,
            num_beams=5,
            repetition_penalty=1.5,
            length_penalty=1.0,
        )
        main_caption = self.processor.decode(main_out[0], skip_special_tokens=True).strip()

        sample_out = self.model.generate(
            **inputs,
            max_new_tokens=50,
            do_sample=True,
            top_p=0.9,
            temperature=0.8,
            num_return_sequences=n_samples,
        )
        variants = [
            self.processor.decode(o, skip_special_tokens=True).strip()
            for o in sample_out
        ]

        all_captions = [main_caption] + [v for v in variants if v and v != main_caption]
        return main_caption, all_captions


# ============================================================================
# Data model
# ============================================================================

class MetadataRecord:
    def __init__(self, path):
        self.path = path
        self.main_caption = ""
        self.all_captions = []
        self.title = ""
        self.description = ""
        self.keywords = []
        self.concepts = []
        self.category = ""
        self.status = STATUS_PENDING
        self.error = ""


# ============================================================================
# Dialogs
# ============================================================================

class EditDialog(tk.Toplevel):
    """Lets the user review/correct AI-generated metadata for one image
    before it gets written to disk."""

    def __init__(self, parent, record: MetadataRecord, on_save):
        super().__init__(parent)
        self.record = record
        self.on_save = on_save
        self.title(f"Edit metadata - {os.path.basename(record.path)}")
        self.geometry("520x460")
        self.resizable(True, True)
        self.transient(parent)
        self.grab_set()

        pad = {"padx": 10, "pady": (6, 2)}

        ttk.Label(self, text="Title:").pack(anchor="w", **pad)
        self.title_var = tk.StringVar(value=record.title)
        ttk.Entry(self, textvariable=self.title_var).pack(fill="x", padx=10)

        ttk.Label(self, text="Description:").pack(anchor="w", **pad)
        self.desc_text = tk.Text(self, height=4, wrap="word")
        self.desc_text.pack(fill="x", padx=10)
        self.desc_text.insert("1.0", record.description)

        ttk.Label(self, text="Keywords (pisahkan dengan koma):").pack(anchor="w", **pad)
        self.kw_text = tk.Text(self, height=8, wrap="word")
        self.kw_text.pack(fill="both", expand=True, padx=10)
        self.kw_text.insert("1.0", ", ".join(record.keywords))

        ttk.Label(self, text="Category (teks atau angka 1-21 Adobe; kosong = 8 Graphic Resources):").pack(
            anchor="w", padx=10, pady=(6, 2)
        )
        self.category_var = tk.StringVar(value=record.category)
        ttk.Entry(self, textvariable=self.category_var).pack(fill="x", padx=10)

        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill="x", padx=10, pady=10)
        ttk.Button(btn_frame, text="Simpan", command=self._save).pack(side="right", padx=(6, 0))
        ttk.Button(btn_frame, text="Batal", command=self.destroy).pack(side="right")

    def _save(self):
        title = self.title_var.get().strip() or "Untitled"
        description = self.desc_text.get("1.0", "end").strip()
        raw_keywords = self.kw_text.get("1.0", "end").strip()
        keywords = []
        for kw in raw_keywords.split(","):
            kw = kw.strip()
            if kw and kw not in keywords:
                keywords.append(kw)

        title, keywords, warnings = validate_and_trim(title, keywords)

        self.record.title = title
        self.record.description = description
        self.record.keywords = keywords
        self.record.category = self.category_var.get().strip()
        self.record.status = STATUS_EDITED

        self.on_save(self.record, warnings)
        self.destroy()


class SettingsDialog(tk.Toplevel):
    """Author/Copyright/Credit, always-include keywords, and behavior
    toggles (backup, skip-existing, CSV report). Persisted to config.json."""

    def __init__(self, parent, config: dict, on_save):
        super().__init__(parent)
        self.on_save = on_save
        self.title("Pengaturan")
        self.geometry("460x480")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        pad = {"padx": 10, "pady": (6, 2)}

        ttk.Label(self, text="Author / Creator:").pack(anchor="w", **pad)
        self.author_var = tk.StringVar(value=config.get("author", ""))
        ttk.Entry(self, textvariable=self.author_var).pack(fill="x", padx=10)

        ttk.Label(self, text="Copyright (mis. '© 2026 Nama Anda'):").pack(anchor="w", **pad)
        self.copyright_var = tk.StringVar(value=config.get("copyright", ""))
        ttk.Entry(self, textvariable=self.copyright_var).pack(fill="x", padx=10)

        ttk.Label(self, text="Credit line:").pack(anchor="w", **pad)
        self.credit_var = tk.StringVar(value=config.get("credit", ""))
        ttk.Entry(self, textvariable=self.credit_var).pack(fill="x", padx=10)

        ttk.Label(self, text="Keyword yang selalu ditambahkan (pisahkan koma):").pack(
            anchor="w", **pad
        )
        self.always_kw_var = tk.StringVar(
            value=", ".join(config.get("always_keywords", []))
        )
        ttk.Entry(self, textvariable=self.always_kw_var).pack(fill="x", padx=10)

        ttk.Label(self, text="Jumlah keyword:").pack(anchor="w", **pad)
        self._mode_labels = {
            "Ketat (±15, paling akurat)": "strict",
            "Seimbang (±25)": "balanced",
            "Banyak (±30+, sebagian bisa meleset)": "many",
        }
        current = config.get("keyword_mode", DEFAULT_KEYWORD_MODE)
        self.mode_var = tk.StringVar(value=next(
            (k for k, v in self._mode_labels.items() if v == current),
            "Banyak (±30+, sebagian bisa meleset)"))
        ttk.Combobox(self, textvariable=self.mode_var, state="readonly",
                     values=list(self._mode_labels)).pack(fill="x", padx=10)

        self.backup_var = tk.BooleanVar(value=config.get("backup_enabled", True))
        ttk.Checkbutton(
            self, text="Backup file asli sebelum menulis metadata (disarankan)",
            variable=self.backup_var,
        ).pack(anchor="w", padx=10, pady=(12, 2))

        self.skip_var = tk.BooleanVar(value=config.get("skip_existing", True))
        ttk.Checkbutton(
            self, text="Lewati file yang sudah punya Title/metadata",
            variable=self.skip_var,
        ).pack(anchor="w", padx=10, pady=2)

        ttk.Label(
            self,
            text="Catatan: file vector (SVG/PDF/AI/EPS) tidak ditulis ke dalam\n"
                 "file -- metadatanya selalu diekspor ke CSV format Adobe Stock saat\n"
                 "'Tulis ke File' diklik (akan diminta lokasi simpan CSV-nya).",
            foreground="#555555", justify="left",
        ).pack(anchor="w", padx=10, pady=(12, 2))

        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill="x", padx=10, pady=16)
        ttk.Button(btn_frame, text="Simpan", command=self._save).pack(side="right", padx=(6, 0))
        ttk.Button(btn_frame, text="Batal", command=self.destroy).pack(side="right")

    def _save(self):
        always_kw = [
            w.strip() for w in self.always_kw_var.get().split(",") if w.strip()
        ]
        cfg = {
            "author": self.author_var.get().strip(),
            "copyright": self.copyright_var.get().strip(),
            "credit": self.credit_var.get().strip(),
            "always_keywords": always_kw,
            "backup_enabled": self.backup_var.get(),
            "skip_existing": self.skip_var.get(),
            "keyword_mode": self._mode_labels.get(self.mode_var.get(), DEFAULT_KEYWORD_MODE),
        }
        save_config(cfg)
        self.on_save(cfg)
        self.destroy()


# ============================================================================
# Main application
# ============================================================================

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Auto Metadata Generator (Offline) - Professional Edition")
        self.geometry("880x620")
        self.resizable(True, True)

        self.records = {}  # path -> MetadataRecord (path also used as Treeview iid)
        self.config = load_config()
        self.captioner = Captioner(log_fn=self.log)
        self.exiftool_path = None

        self._build_ui()

        if not check_exiftool():
            self.log(
                "PERINGATAN: ExifTool tidak ditemukan di sistem. "
                "Install dulu (lihat README.md) sebelum generate metadata."
            )

        if not find_resvg() and not check_cairosvg():
            self.log(
                "Catatan: file SVG belum bisa diproses -- butuh 'resvg' (disarankan, "
                "lihat README.md) atau package 'cairosvg'. File raster (jpg/png/dll) tetap normal."
            )
        if not find_ghostscript():
            self.log(
                "Catatan: file PDF/AI/EPS belum bisa diproses -- Ghostscript belum "
                "ditemukan di sistem (lihat README.md). File raster (jpg/png/dll) tetap normal."
            )

    # -- UI construction -----------------------------------------------

    def _build_ui(self):
        # Row 1: file selection
        row1 = ttk.Frame(self, padding=10)
        row1.pack(fill="x")

        ttk.Button(row1, text="Pilih Gambar...", command=self.pick_files).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(row1, text="Pilih Folder...", command=self.pick_folder).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(row1, text="Hapus Terpilih", command=self.remove_selected).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(row1, text="Bersihkan Semua", command=self.clear_all).pack(
            side="left", padx=(0, 8)
        )
        self.count_label = ttk.Label(row1, text="0 file")
        self.count_label.pack(side="left", padx=(8, 0))

        ttk.Button(row1, text="Pengaturan...", command=self.open_settings).pack(
            side="right"
        )

        # Row 2: main actions
        row2 = ttk.Frame(self, padding=(10, 0))
        row2.pack(fill="x")

        self.analyze_btn = ttk.Button(
            row2, text="1) Analisis (AI)", command=self.start_analyze
        )
        self.analyze_btn.pack(side="left", padx=(0, 8))

        self.write_btn = ttk.Button(
            row2, text="2) Tulis ke File", command=self.start_write
        )
        self.write_btn.pack(side="left", padx=(0, 8))

        ttk.Label(
            row2, text="Tip: double-click baris di tabel untuk edit metadata sebelum ditulis."
        ).pack(side="left", padx=(12, 0))

        # Progress bar
        prog_frame = ttk.Frame(self, padding=10)
        prog_frame.pack(fill="x")
        self.progress = ttk.Progressbar(prog_frame, mode="determinate")
        self.progress.pack(fill="x")

        # Review table
        table_frame = ttk.Frame(self, padding=(10, 0))
        table_frame.pack(fill="both", expand=True)

        columns = ("file", "title", "kwcount", "status")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings")
        self.tree.heading("file", text="File")
        self.tree.heading("title", text="Title")
        self.tree.heading("kwcount", text="#Kw")
        self.tree.heading("status", text="Status")
        self.tree.column("file", width=200)
        self.tree.column("title", width=320)
        self.tree.column("kwcount", width=50, anchor="center")
        self.tree.column("status", width=180)
        self.tree.pack(fill="both", expand=True, side="left")
        self.tree.bind("<Double-1>", self.on_row_double_click)

        tree_scroll = ttk.Scrollbar(table_frame, command=self.tree.yview)
        tree_scroll.pack(side="right", fill="y")
        self.tree.config(yscrollcommand=tree_scroll.set)

        # Log panel
        log_frame = ttk.LabelFrame(self, text="Log", padding=8)
        log_frame.pack(fill="both", expand=False, padx=10, pady=10)
        self.log_text = tk.Text(log_frame, height=8, state="disabled")
        self.log_text.pack(fill="both", expand=True)

    def log(self, msg):
        self.log_text.config(state="normal")
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")
        self.log_text.config(state="disabled")
        self.update_idletasks()

    # -- File list management -------------------------------------------

    def pick_files(self):
        paths = filedialog.askopenfilenames(
            title="Pilih gambar / vector",
            filetypes=[
                ("Semua didukung", "*.jpg *.jpeg *.png *.tif *.tiff *.webp *.svg *.pdf *.ai *.eps"),
                ("Gambar raster", "*.jpg *.jpeg *.png *.tif *.tiff *.webp"),
                ("Vector", "*.svg *.pdf *.ai *.eps"),
            ],
        )
        self._add_files(paths)

    def pick_folder(self):
        folder = filedialog.askdirectory(title="Pilih folder berisi gambar")
        if not folder:
            return
        paths = [
            os.path.join(folder, f)
            for f in os.listdir(folder)
            if f.lower().endswith(SUPPORTED_EXT)
        ]
        self._add_files(paths)

    def _add_files(self, paths):
        for p in paths:
            if p in self.records:
                continue
            record = MetadataRecord(p)
            self.records[p] = record
            self.tree.insert(
                "", "end", iid=p,
                values=(os.path.basename(p), "-", 0, STATUS_PENDING),
            )
        self._update_count_label()

    def remove_selected(self):
        for path in self.tree.selection():
            self.tree.delete(path)
            self.records.pop(path, None)
        self._update_count_label()

    def clear_all(self):
        for path in list(self.records.keys()):
            self.tree.delete(path)
        self.records.clear()
        self._update_count_label()

    def _update_count_label(self):
        self.count_label.config(text=f"{len(self.records)} file")

    def _update_row(self, record: MetadataRecord):
        display_title = record.title if len(record.title) <= 45 else record.title[:42] + "..."
        self.tree.item(
            record.path,
            values=(os.path.basename(record.path), display_title or "-", len(record.keywords), record.status),
        )

    # -- Dialogs ----------------------------------------------------------

    def open_settings(self):
        SettingsDialog(self, self.config, on_save=self._on_settings_saved)

    def _on_settings_saved(self, new_config):
        self.config = new_config
        self.log("Pengaturan disimpan.")

    def on_row_double_click(self, event):
        selection = self.tree.selection()
        if not selection:
            return
        path = selection[0]
        record = self.records.get(path)
        if not record:
            return
        EditDialog(self, record, on_save=self._on_record_edited)

    def _on_record_edited(self, record, warnings):
        self._update_row(record)
        for w in warnings:
            self.log(f"    Peringatan: {w}")
        self.log(f"Metadata untuk {os.path.basename(record.path)} diperbarui manual.")

    # -- Step 1: Analisis (AI) --------------------------------------------

    def start_analyze(self):
        if not self.records:
            messagebox.showwarning("Kosong", "Pilih gambar dulu.")
            return
        if not check_exiftool():
            messagebox.showerror(
                "ExifTool tidak ditemukan",
                "Install ExifTool terlebih dahulu. Lihat README.md untuk caranya.",
            )
            return
        self.exiftool_path = find_exiftool()

        pending = [r for r in self.records.values() if r.status == STATUS_PENDING]
        if not pending:
            messagebox.showinfo(
                "Tidak ada yang perlu dianalisis",
                "Semua file sudah dianalisis, diedit, atau dilewati. "
                "Tambahkan file baru jika ingin menganalisis lagi.",
            )
            return

        self.analyze_btn.config(state="disabled")
        self.write_btn.config(state="disabled")
        threading.Thread(target=self._analyze_worker, args=(pending,), daemon=True).start()

    def _analyze_worker(self, pending_records):
        try:
            self.captioner.load()
        except Exception as e:
            self.log(f"Gagal memuat model AI: {e}")
            self.analyze_btn.config(state="normal")
            self.write_btn.config(state="normal")
            return

        total = len(pending_records)
        self.progress.config(maximum=total, value=0)

        for i, record in enumerate(pending_records, start=1):
            name = os.path.basename(record.path)
            try:
                if self.config.get("skip_existing", True):
                    existing = read_existing_metadata(self.exiftool_path, record.path)
                    if existing.get("Title"):
                        record.status = STATUS_SKIPPED_EXISTING
                        self._update_row(record)
                        self.log(f"[{i}/{total}] Dilewati (sudah ada metadata): {name}")
                        self.progress.config(value=i)
                        continue

                is_vector = is_vector_path(record.path)
                tmp_dir = tempfile.mkdtemp(prefix="metagen_") if is_vector else None
                try:
                    if is_vector:
                        self.log(f"[{i}/{total}] Me-render preview vector untuk {name}...")
                    caption_source, _ = get_captioning_image(record.path, tmp_dir or "")

                    self.log(f"[{i}/{total}] Menganalisis {name}...")
                    main_caption, all_captions = self.captioner.caption_variants(caption_source)
                    colors = dominant_colors(caption_source)
                finally:
                    if tmp_dir:
                        shutil.rmtree(tmp_dir, ignore_errors=True)
                title = make_title(main_caption, is_vector=is_vector)
                keywords, min_kw = build_keywords(
                    all_captions, title, is_vector=is_vector,
                    mode=self.config.get("keyword_mode", DEFAULT_KEYWORD_MODE),
                    hints=filename_hints(record.path), colors=colors,
                )
                blocked = find_blocked_terms(all_captions)

                always_kw = self.config.get("always_keywords", [])
                keywords = keywords + [w for w in always_kw if w and w not in keywords]

                concepts = detect_concepts(all_captions)
                category = "Graphic Resources" if is_vector else map_category(concepts)
                title, keywords, warnings = validate_and_trim(title, keywords)

                record.main_caption = main_caption
                record.all_captions = all_captions
                record.title = title
                record.description = make_description(main_caption)
                record.keywords = keywords
                record.concepts = concepts
                record.category = category
                record.status = STATUS_ANALYZED

                self._update_row(record)
                self.log(f"    -> Title: {title}")
                self.log(f"    -> Keywords ({len(keywords)}): {', '.join(keywords)}")
                if category:
                    self.log(f"    -> Category (perkiraan): {category}")
                if len(keywords) < min_kw:
                    self.log(f"    (catatan: di bawah {min_kw} keyword ideal Adobe Stock)")
                if blocked:
                    self.log(
                        f"    PERINGATAN: AI mendeteksi kemungkinan karakter/brand berhak cipta "
                        f"({', '.join(blocked)}). Kata itu dibuang dari metadata -- cek gambar "
                        f"secara manual, Adobe menolak brand/karakter berlisensi."
                    )
                for w in warnings:
                    self.log(f"    Peringatan: {w}")
            except Exception as e:
                record.status = STATUS_ERROR_ANALYZE
                record.error = str(e)
                self._update_row(record)
                self.log(f"    GAGAL analisis {name}: {e}")
            self.progress.config(value=i)

        self.log("Analisis selesai. Silakan review tabel, lalu klik 'Tulis ke File'.")
        self.analyze_btn.config(state="normal")
        self.write_btn.config(state="normal")

    # -- Step 2: Tulis ke File ---------------------------------------------

    def start_write(self):
        writable = [r for r in self.records.values() if r.status in WRITABLE_STATUSES]
        if not writable:
            messagebox.showinfo(
                "Tidak ada yang siap ditulis",
                "Belum ada file yang teranalisis. Klik 'Analisis (AI)' dulu.",
            )
            return

        raster_writable = [r for r in writable if not is_vector_path(r.path)]
        vector_writable = [r for r in writable if is_vector_path(r.path)]

        vector_csv_path = None
        if vector_writable:
            messagebox.showinfo(
                "File vector terdeteksi",
                f"{len(vector_writable)} file vector (SVG/PDF/AI/EPS) ada di daftar.\n\n"
                "Metadata untuk file vector TIDAK ditulis ke dalam file itu sendiri -- "
                "akan diekspor ke satu file CSV terpisah. Pilih lokasi simpan CSV-nya "
                "di jendela berikutnya.",
            )
            vector_csv_path = filedialog.asksaveasfilename(
                title="Simpan metadata vector sebagai CSV",
                defaultextension=".csv",
                initialfile="vector_metadata.csv",
                filetypes=[("CSV", "*.csv")],
            )
            if not vector_csv_path:
                messagebox.showwarning(
                    "Dibatalkan",
                    "Tidak ada lokasi CSV yang dipilih, jadi proses 'Tulis ke File' "
                    "dibatalkan sepenuhnya (tidak ada file yang ditulis) supaya metadata "
                    "vector tidak hilang begitu saja. Coba lagi dan pilih lokasi simpan CSV.",
                )
                return

        parts = []
        if raster_writable:
            backup_note = (
                "akan di-backup otomatis sebelum ditimpa"
                if self.config.get("backup_enabled", True)
                else "PERINGATAN: backup otomatis NONAKTIF -- tidak bisa dibatalkan"
            )
            parts.append(f"{len(raster_writable)} file raster akan ditulis langsung ke metadata file ({backup_note}).")
        if vector_writable:
            parts.append(f"{len(vector_writable)} file vector metadatanya akan disimpan ke:\n{vector_csv_path}")

        proceed = messagebox.askyesno("Konfirmasi tulis metadata", "\n\n".join(parts) + "\n\nLanjutkan?")
        if not proceed:
            return

        self.analyze_btn.config(state="disabled")
        self.write_btn.config(state="disabled")
        threading.Thread(
            target=self._write_worker,
            args=(raster_writable, vector_writable, vector_csv_path),
            daemon=True,
        ).start()

    def _write_worker(self, raster_records, vector_records, vector_csv_path):
        total = len(raster_records) + len(vector_records)
        done = 0
        self.progress.config(maximum=max(total, 1), value=0)

        for record in raster_records:
            name = os.path.basename(record.path)
            done += 1
            try:
                if self.config.get("backup_enabled", True):
                    backup_file(record.path)
                write_metadata(
                    record.path, record.title, record.description, record.keywords,
                    category=record.category, config=self.config,
                )
                record.status = STATUS_WRITTEN
                self._update_row(record)
                self.log(f"[{done}/{total}] Ditulis ke file: {name}")
            except Exception as e:
                record.status = STATUS_ERROR_WRITE
                record.error = str(e)
                self._update_row(record)
                self.log(f"[{done}/{total}] GAGAL menulis {name}: {e}")
            self.progress.config(value=done)

        if vector_records:
            try:
                for record in vector_records:
                    record.status = STATUS_EXPORTED_CSV
                export_csv_report(vector_csv_path, vector_records)
                for record in vector_records:
                    done += 1
                    self._update_row(record)
                    self.log(f"[{done}/{total}] Diekspor ke CSV: {os.path.basename(record.path)}")
                    self.progress.config(value=done)
                self.log(f"CSV metadata vector disimpan: {vector_csv_path}")
            except Exception as e:
                for record in vector_records:
                    record.status = STATUS_ERROR_WRITE
                    record.error = str(e)
                    self._update_row(record)
                self.log(f"GAGAL menyimpan CSV vector: {e}")

        self.log("Selesai.")
        self.analyze_btn.config(state="normal")
        self.write_btn.config(state="normal")
        messagebox.showinfo("Selesai", "Proses menulis/ekspor metadata selesai.")


if __name__ == "__main__":
    App().mainloop()
