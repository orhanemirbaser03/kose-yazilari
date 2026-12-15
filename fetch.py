"""sources.json'daki siteleri tarar, articles.json üretir.
Sadece başlık, yazar, tarih, link ve (isteğe bağlı) yazar fotoğrafı saklanır;
yazı metni kopyalanmaz."""
import json, re, datetime as dt
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (kisisel kose yazisi okuyucu)"}
KEEP_DAYS = 30
MAX_PAGE_FETCH = 40  # bir çalıştırmada yazar için en fazla bu kadar sayfa açılır
NOW = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
MRSS = "{http://search.yahoo.com/mrss/}"
STATE = {"err": 0, "dbg": 0}   # kaynak başına sıfırlanan log sayaçları
TR_MAP = str.maketrans("çğıöşüÇĞİÖŞÜâîû", "cgiosucgiosuaiu")
TR_CHARS = set("çğıöşüÇĞİÖŞÜ")


def get(url):
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    return r


def soup_of(url):
    # .content: ham veri. BeautifulSoup karakter kodunu sayfanın kendisinden okur.
    return BeautifulSoup(get(url).content, "html.parser")


def clean(s):
    """Her türlü boşluğu (görünmeyen boşluklar dahil) tek boşluğa çevirir."""
    return re.sub(r"\s+", " ", s or "").strip()


def has_tr(s):
    return any(c in TR_CHARS for c in s or "")


def tr_title(s):
    """BÜYÜK HARFLİ ya da küçük harfli adı Türkçe kurallarıyla 'Büyük Harfli' yapar."""
    def fix(w):
        w = w.replace("I", "ı").replace("İ", "i").lower()
        first = "İ" if w[:1] == "i" else w[:1].upper()
        return first + w[1:]
    return " ".join(fix(w) for w in s.split())


def slugify(s):
    s = (s or "").translate(TR_MAP).lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def image_stem(url):
    """Resim dosya adından yazar adı kalıbını çıkarır (sondaki boyut, sayaç ve rastgele kodlar atılır):
    .../sule-perincek-rxbb-tp2x.jpg -> sule-perincek
    .../akin-cavdarli-1wg1-1-1280x720.jpg -> akin-cavdarli
    .../murteza-ocakli-kose-yazari-aydinlik-rv4m.jpg -> murteza-ocakli"""
    name = urlparse(url).path.rsplit("/", 1)[-1]
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", name).lower()
    parts = stem.split("-")

    def junk(t):
        if re.fullmatch(r"\d+x\d+", t) or re.fullmatch(r"\d{1,4}", t):
            return True
        return bool(re.fullmatch(r"[a-z0-9]{4}", t)
                    and (re.search(r"\d", t) or not re.search(r"[aeiou]", t)))

    first = True
    while len(parts) > 2:
        t = parts[-1]
        if junk(t) or (first and re.fullmatch(r"[a-z0-9]{4}", t)):
            parts.pop()
            first = False
        else:
            break
    stem = "-".join(parts)
    stem = re.sub(r"-kose-yazari(-[a-z]+)?$", "", stem)
    return stem


def match_known(stem, known):
    """Dosya adının başından, tanınan yazar adlarından en uzun eşleşmeyi bulur."""
    parts = re.sub(r"\.[A-Za-z0-9]+$", "", stem).split("-")
    for n in range(len(parts), 1, -1):
        s = "-".join(parts[:n])
        if s in known:
            return known[s]
    return ""


def lookup_slug(slug, table):
    """slug tam eşleşmezse, tabloda slug'ın başı olan en uzun (en az 2 kelimelik) girişi bulur:
    'gokcer-tahincioglu-yuzlesme' -> 'gokcer-tahincioglu'."""
    if slug in table:
        return table[slug]
    best = ""
    for k in table:
        if "-" in k and slug.startswith(k + "-") and len(k) > len(best):
            best = k
    return table[best] if best else ""


def looks_like_title(stem, title):
    """Dosya adı yazı başlığıyla başlıyorsa bu yazının görselidir, yazar portresi değildir."""
    t = slugify(title)
    n = min(len(stem), len(t), 15)
    return n >= 6 and stem[:n] == t[:n]


def fix_name(author, fixes):
    """Elle düzeltme listesi (anahtarlar slug biçiminde): harf farklarını (İ/i, ç/c...) yok sayar.
    Tam eşleşme ya da 'kısmi başlangıç' eşleşmesi ('Sule Perincek Rxbb' -> 'Şule Perinçek')."""
    s = slugify(author)
    if s in fixes:
        return fixes[s]
    for k, v in fixes.items():
        if s.startswith(k + "-"):
            return v
    return author


def restore_word(w, tok):
    sw = slugify(w)
    if sw in tok:
        return tok[sw]
    if len(w) > 4 and re.search(r"oglu$", w, re.I):   # Tahincioglu -> Tahincioğlu
        return w[:-4] + "oğlu"
    return w


def restore_name(name, book, tok):
    """Türkçe karakteri kaybolmuş adı, diğer kaynaklardan öğrenilen adlarla onarır."""
    s = slugify(name)
    if s in book:
        return book[s]
    return " ".join(restore_word(w, tok) for w in name.split())


def finalize_names(arts, manual):
    """1) Doğru adlardan 'yazar defteri' öğren. 2) names.json'daki elle listeyi uygula.
    3) Linkten çıkarılmış (derived) adları defterle onar."""
    book, tok = {}, {}
    for a in arts:
        n = a.get("author") or ""
        if n and not a.get("derived") and has_tr(n):
            book[slugify(n)] = n
            for w in n.split():
                if has_tr(w):
                    tok[slugify(w)] = w.strip(".,|")
    for a in arts:
        n = a.get("author") or ""
        if not n:
            continue
        new = fix_name(n, manual)
        if new == n and a.get("derived") and not has_tr(n):
            new = restore_name(n, book, tok)
        a["author"] = new


def img_url(img, base):
    """<img> etiketinden gerçek adresi çıkarır (tembel yüklemede data-src'e bakar)."""
    if img is None:
        return ""
    for key in ("data-src", "data-original", "data-lazy-src", "src"):
        v = (img.get(key) or "").strip()
        if v and not v.startswith("data:"):
            return urljoin(base, v)
    return ""


def rss_photo(it):
    """RSS kaydındaki resim: media:content, media:thumbnail, enclosure ya da açıklamadaki <img>."""
    for tag in (MRSS + "content", MRSS + "thumbnail", "enclosure"):
        el = it.find(tag)
        if el is not None and el.get("url"):
            return el.get("url").strip()
    m = re.search(r'<img[^>]+src="([^"]+)"', it.findtext("description") or "")
    return m.group(1).strip() if m else ""


def title_author(url):
    """Yazı sayfasının <title> etiketinden yazar adını okur:
    'Yazı başlığı | Yazar Adı | Gazete' -> 'Yazar Adı' (author_from_title)."""
    try:
        soup = BeautifulSoup(get(url).content, "html.parser")
    except Exception as e:
        if STATE["err"] < 2:
            print(f'    sayfa okunamadı: {e}')
            STATE["err"] += 1
        return ""
    t = clean(soup.title.get_text()) if soup.title else ""
    parts = [x.strip() for x in t.split(" | ")]
    return parts[-2] if len(parts) >= 3 else ""


def page_author(url, box=None, img_rx=None):
    """Yazı sayfasından (yazar adı, yazar fotoğrafı) okur.
    Ad: <meta name/property="author" ya da "articleAuthor">.
    box (kalıp verilirse): bu kalıba uyan yazar sayfası linkinin içindeki resim;
    resmin alt metni yazar adı, kendisi yazar portresidir."""
    try:
        r = get(url)
        soup = BeautifulSoup(r.content, "html.parser")
    except Exception as e:
        if STATE["err"] < 2:
            print(f'    sayfa okunamadı: {e}')
            STATE["err"] += 1
        return "", ""
    name = ""
    for key in ("author", "articleAuthor"):
        for attr in ("name", "property"):
            tag = soup.find("meta", attrs={attr: key})
            if tag and tag.get("content") and clean(tag["content"]):
                name = clean(tag["content"])
                break
        if name:
            break
    photo = ""
    if box:
        rx = re.compile(box)
        for a in soup.find_all("a", href=True):
            if not rx.search(urlparse(a["href"]).path):
                continue
            img = a.find("img")
            alt = clean(img.get("alt")) if img else ""
            if img and alt and alt.lower() != "yazar":
                name = name or alt
                photo = img_url(img, url)
                break
    if img_rx:
        # img_rx: src'si bu kalıba uyan ve alt metni (yazar adı) dolu ilk resim
        rx = re.compile(img_rx)
        for img in soup.find_all("img"):
            src_ = img.get("src") or img.get("data-src") or ""
            alt = clean(img.get("alt"))
            if src_ and alt and rx.search(src_):
                name = alt
                photo = img_url(img, url)
                break
    if (not name or ((box or img_rx) and not photo)) and STATE["dbg"] < 2:
        STATE["dbg"] += 1
        metas = [clean(m.get("name") or m.get("property") or "") for m in soup.find_all("meta")]
        yaz = [a["href"] for a in soup.find_all("a", href=True) if "/yazarlar/" in a["href"]]
        print(f'    teşhis: {url} | {len(r.content)} bayt | başlık: '
              f'{clean(soup.title.string) if soup.title and soup.title.string else None} | '
              f'author içeren meta: {[m for m in metas if "uthor" in m]} | '
              f'/yazarlar/ link: {len(yaz)} | ad: {name!r} | foto: {bool(photo)}')
    return name, photo


def author_page_photo(url, selector):
    """Yazar sayfasından (yazar adı, portre) okur. selector: portre <img> için CSS seçici."""
    try:
        soup = BeautifulSoup(get(url).content, "html.parser")
    except Exception as e:
        if STATE["err"] < 2:
            print(f'    yazar sayfası okunamadı: {e}')
            STATE["err"] += 1
        return "", ""
    img = soup.select_one(selector)
    if not img:
        return "", ""
    return clean(img.get("alt")), img_url(img, url)


def from_rss(src):
    root = ET.fromstring(get(src["url"]).content)
    dc = {"dc": "http://purl.org/dc/elements/1.1/"}
    use_feed_photo = (src.get("photo") and not src.get("photo_from_page")
                      and not src.get("author_from_image") and not src.get("author_page"))
    out = []
    for it in root.iter("item"):
        link = (it.findtext("link") or "").strip()
        if src.get("link_filter") and not re.search(src["link_filter"], link):
            continue
        try:
            date = parsedate_to_datetime(it.findtext("pubDate")).isoformat()
        except Exception:
            date = NOW
        img = rss_photo(it)
        out.append({
            "title": (it.findtext("title") or "").strip(),
            "link": link,
            "author": (it.findtext("dc:creator", namespaces=dc)
                       or it.findtext("author") or "").strip(),
            "date": date,
            "photo": img if use_feed_photo else "",
            "_img": img,
        })
    return out


def dup_prefix(s):
    """'A ... A' biçimindeki metinde baştaki ve sondaki aynı kelimeleri bulur."""
    w = s.split()
    for k in range(len(w) // 2, 0, -1):
        if w[:k] == w[-k:]:
            return " ".join(w[:k]), " ".join(w[k:len(w) - k])
    return "", s


def load_directory(src, names):
    """name_directory: yazarların doğru adlarını (ve fotoğraflarını) listeleyen bir sayfadan
    slug -> ad ve slug -> fotoğraf tabloları kurar. names'i yerinde doldurur, fotoğraf tablosunu döndürür."""
    photos = {}
    url = src.get("name_directory")
    if not url:
        return photos
    try:
        dsoup = soup_of(url)
        drx = re.compile(src.get("directory_regex", r"^/yazarlar?/([^/]+)/?$"))
        for a in dsoup.find_all("a", href=True):
            m = drx.search(urlparse(a["href"]).path)
            if not m:
                continue
            slug = m.group(1)
            img = a.find("img")
            text = clean(a.get_text(" ", strip=True)) or (clean(img.get("alt")) if img else "")
            low = text.lower()
            if img and img_url(img, url) and slug not in photos:
                photos[slug] = img_url(img, url)
            if not text or ("tüm" in low and "yazı" in low):
                continue
            names.setdefault(slug, text)
        print(f'  {src["name"]}: yazar dizininden {len(names)} ad, {len(photos)} fotoğraf okundu')
    except Exception as e:
        print(f'  {src["name"]}: yazar dizini okunamadı: {e}')
    return photos


TR_MONTHS = {"ocak": 1, "şubat": 2, "mart": 3, "nisan": 4, "mayıs": 5, "haziran": 6,
             "temmuz": 7, "ağustos": 8, "eylül": 9, "ekim": 10, "kasım": 11, "aralık": 12}
DATE_RX = re.compile(r"(\d{1,2})\s+(Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|"
                     r"Eylül|Ekim|Kasım|Aralık)\s+(\d{4})", re.I)


def parse_tr_date(text):
    """'11 Aralık 2026' -> ISO tarih (Türkiye saati). Bulunamazsa None."""
    m = DATE_RX.search(text or "")
    if not m:
        return None
    try:
        d = dt.datetime(int(m.group(3)), TR_MONTHS[m.group(2).lower()], int(m.group(1)), 12, 0,
                        tzinfo=dt.timezone(dt.timedelta(hours=3)))
    except Exception:
        return None
    return d.isoformat(timespec="seconds")


def date_near(el, levels=3):
    """Linkin birkaç üst kutusunda 'GG Ay YYYY' biçiminde tarih arar."""
    node = el
    for _ in range(levels):
        node = node.parent
        if node is None:
            break
        txt = node.get_text(" ", strip=True)
        if len(DATE_RX.findall(txt)) > 1:   # birden çok yazının kutusu: yanlış tarih alma
            return None
        d = parse_tr_date(txt)
        if d:
            return d
    return None


def from_html(src):
    soup = soup_of(src["url"])
    n_links = len(soup.find_all("a"))
    page_title = soup.title.string if soup.title else None
    print(f'  {src["name"]} sayfası: {n_links} link, başlık: {page_title}')
    link_re = re.compile(src["link_regex"])
    mode = src.get("author_from", "")
    names = {}  # slug -> düzgün yazar adı (Türkçe karakterli)
    if src.get("author_index_regex"):
        idx = re.compile(src["author_index_regex"])
        for a in soup.find_all("a", href=True):
            m = idx.search(urlparse(a["href"]).path)
            text = clean(a.get_text(strip=True))
            low = text.lower()
            if "tüm" in low and "yazı" in low:   # "Tüm Yazıları" bağlantısı ad değildir
                continue
            if m and text:
                names.setdefault(m.group(1), text)
    dir_photos = load_directory(src, names)

    # Aynı yazıya giden tüm linkleri grupla (sayfa sırasıyla)
    groups = {}
    current = None
    last_img = None
    for el in soup.find_all(["a", "img"]):
        if el.name == "img":
            last_img = el
            # Star: yazı linkinden hemen sonra gelen görselin alt metni yazar adıdır
            if (mode == "next_img_alt" and current and el.get("alt")
                    and not groups[current]["alt"]):
                groups[current]["alt"] = clean(el["alt"])
                groups[current]["photo"] = (groups[current]["photo"]
                                            or img_url(el, src["url"]))
            continue
        if not el.get("href"):
            continue
        full = urljoin(src["url"], el["href"])
        m = link_re.search(urlparse(full).path)
        if not m:
            continue
        current = full
        g = groups.setdefault(
            full, {"slug": m.group(1), "texts": [], "title": "", "alt": "",
                   "bold": "", "strings": [], "photo": "", "date": None})
        if mode == "prev_img_alt" and last_img is not None and not g["alt"]:
            # Oksijen: yazı linkinden hemen önce gelen görselin alt metni yazar adıdır
            g["alt"] = clean(last_img.get("alt"))
            g["photo"] = img_url(last_img, src["url"])
        if src.get("dates_from_parent") and not g["date"]:
            g["date"] = date_near(el)
        text = clean(el.get_text(" ", strip=True))
        if text:
            g["texts"].append(text)
        g["title"] = g["title"] or clean(el.get("title"))
        img = el.find("img")
        if img and img.get("alt") and not g["alt"]:
            g["alt"] = clean(img["alt"])
        if not g["photo"]:
            g["photo"] = img_url(img, src["url"])
        if src.get("title_selector") and not g.get("sel_title"):
            st = el.select_one(src["title_selector"])
            g["sel_title"] = clean(st.get_text(" ", strip=True)) if st else ""
        if src.get("author_selector") and not g.get("sel_author"):
            sa = el.select_one(src["author_selector"])
            g["sel_author"] = clean(sa.get_text(" ", strip=True)) if sa else ""
        bold = el.find(["strong", "b"])
        if bold and not g["bold"]:
            g["bold"] = clean(bold.get_text(" ", strip=True))
        if not g["strings"]:
            g["strings"] = [clean(s) for s in el.stripped_strings if clean(s)]
    print(f'  {src["name"]}: link kalıbına uyan {len(groups)} link')

    shown = 0
    out = []
    for full, g in groups.items():
        texts, title = g["texts"], g["title"]
        text = texts[0] if texts else ""
        author = lookup_slug(g["slug"], names)
        if mode == "link_pair" and len(texts) >= 2:
            author, title = texts[0], texts[1]          # 1. link yazar, 2. link başlık
        elif mode == "strings_pair" and len(g["strings"]) >= 2:
            # T24: link içindeki ilk metin yazar, son metin başlık
            author, title = g["strings"][0], g["strings"][-1]
            if shown < 2:
                print(f'    örnek metinler: {g["strings"]!r}')
                shown += 1
        elif mode == "before_title" and title and title in text:
            author = text[: text.find(title)].strip() or author
        elif mode == "bold_title" and g["bold"]:        # Sabah: "YAZAR **Başlık** özet"
            title = g["bold"]
            if title in text:
                author = text[: text.find(title)].strip() or author
        elif mode == "prev_img_alt":
            author = g["alt"] or author
        elif mode in ("img_alt", "next_img_alt"):
            author = g["alt"] or author                 # yazar adı görselin alt metninde
            if mode == "img_alt":
                t = text
                if author and t.startswith(author):
                    t = t[len(author):].strip()
                t = re.sub(r"\s*\d{1,2}\s+\S+\s+\d{4}\s*$", "", t)  # sondaki tarihi at
                title = t or title
        elif mode == "text":
            if title and text.endswith(title):
                author = dup_prefix(text[: -len(title)].strip())[0] or author
            elif not title:
                t, a2 = dup_prefix(text)                # "Başlık Yazar Başlık"
                if t:
                    title, author = t, a2

        if g.get("sel_title"):                          # Karar: başlık/yazar kendi öğelerinde
            title = g["sel_title"]
        if g.get("sel_author"):
            author = g["sel_author"]

        # title_regex: link metninden başlığı kalıpla ayıkla ((?P<t>...) grubu başlıktır).
        # Kalıba uymayan linkler atlanır.
        if src.get("title_regex"):
            for t in texts:
                mt = re.search(src["title_regex"], t)
                if mt:
                    title = mt.group("t").strip()
                    break
            else:
                if shown < 3:
                    print(f'    kalıba uymayan metin: {texts[:2]!r}')
                    shown += 1
                continue
        if src.get("author"):                           # tek yazarlı site: sabit yazar adı
            author = src["author"]

        title = title or text
        if author and author.isupper():
            author = tr_title(author)
        derived = False
        if not author and not g["slug"].isdigit():
            author = re.sub(r"-\d+$", "", g["slug"]).replace("-", " ").title()
            derived = True                              # linkten çıkarıldı: Türkçe karakter eksik olabilir
        if not title:
            continue
        if src.get("photo_from_directory"):
            photo = lookup_slug(g["slug"], dir_photos)  # yalnızca yazar dizinindeki portre
        else:
            photo = g["photo"] if src.get("photo") else ""
        rec = {"title": title, "link": full, "author": author, "date": g["date"] or NOW,
               "photo": photo}
        if derived:
            rec["derived"] = True
        out.append(rec)
    return out


PARSERS = {"rss": from_rss, "html": from_html}


def apply_image_author(src, it, known):
    """RSS resminin dosya adından yazar ve portre çıkarır (author_from_image).
    authors_only: ad yalnızca 'known' (names.json) listesindeki bir yazara uyuyorsa kabul edilir.
    Uymayan adayın adını döndürür (log için), aksi halde None."""
    img = it.get("_img") or ""
    stem = image_stem(img) if img else ""
    if not stem or looks_like_title(stem, it["title"]):
        return None                                     # yazının kendi görseli: kullanma
    if src.get("authors_only"):
        name = match_known(urlparse(img).path.rsplit("/", 1)[-1].lower(), known)
        if name:
            it["author"] = it["author"] or name
            if src.get("photo"):
                it["photo"] = img
            return None
        return tr_title(stem.replace("-", " "))
    slug = ""
    if src.get("author_regex"):
        ma = re.search(src["author_regex"], it["link"])
        slug = ma.group(1) if ma else ""
    if slug:                                            # link yazarı veriyor: resim ona ait mi?
        if stem[:10] == slug[:10] and src.get("photo"):
            it["photo"] = img
    else:                                               # yazarı dosya adından çıkar
        if not it["author"] and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+){0,4}", stem):
            it["author"] = tr_title(stem.replace("-", " "))
            it["derived"] = True
        if it["author"] and src.get("photo"):
            it["photo"] = img
    return None


def main():
    sources = json.load(open("sources.json", encoding="utf-8"))
    try:
        old = json.load(open("articles.json", encoding="utf-8"))["articles"]
    except Exception:
        old = []
    try:   # isteğe bağlı: tüm kaynaklarda geçerli elle düzeltme listesi + tanınan yazarlar
        manual = {slugify(k): v for k, v in
                  json.load(open("names.json", encoding="utf-8")).items()}
    except Exception:
        manual = {}
    known = {}     # slug -> doğru yazar adı (authors_only kaynaklar için izin listesi)
    for k, v in manual.items():
        known[k] = v
        known[slugify(v)] = v
    by_link = {a["link"]: a for a in old}  # eski kayıtlar (ilk görülme tarihi korunur)

    for src in sources:
        STATE["err"] = 0
        STATE["dbg"] = 0
        if src.get("via") == "tablet":      # bu kaynağı GitHub değil, telefon (tablet.py) toplar
            continue
        try:
            items = PARSERS[src["type"]](src)
            print(f'{src["name"]}: {len(items)} yazı')
        except Exception as e:
            print(f'{src["name"]}: HATA {e}')
            continue
        from_page = src.get("author_from_page")
        photo_page = src.get("photo_from_page")
        from_img = src.get("author_from_image")
        fixes = {slugify(k): v for k, v in (src.get("name_fixes") or {}).items()}
        fetched = 0
        page_cache = {}
        ap_cache = {}
        ap_fetched = 0
        title_fetched = 0
        rejected = set()
        for it in items:
            if not (it["link"] and it["title"]):
                continue
            it["source"] = src["name"]
            prev = by_link.get(it["link"])
            if src.get("photo_sub"):
                pat, rep = src["photo_sub"]
                for rec in (it, prev):
                    if rec and rec.get("photo"):
                        rec["photo"] = re.sub(pat, rep, rec["photo"])
            if prev:
                # Eski kayıtta fotoğraf yoksa akıştaki bulunanı ekle
                if it.get("photo") and not prev.get("photo"):
                    prev["photo"] = it["photo"]
                # from_img: ağ isteği gerektirmediği için her çalıştırmada yeniden hesaplanır
                need = ((from_page and not prev.get("author"))
                        or (photo_page and not prev.get("photo"))
                        or (src.get("author_page") and not prev.get("photo"))
                        or (src.get("photo_template") and not prev.get("photo"))
                        or from_img
                        or (prev.get("derived") and src.get("name_directory")))
                if not need:
                    continue
            if from_page and (not it["author"] or photo_page) and fetched < MAX_PAGE_FETCH:
                ckey = None
                if src.get("photo_img_regex"):
                    mk = re.search(src["link_regex"], it["link"]) if src.get("link_regex") else None
                    ckey = mk.group(1) if mk else None
                if ckey and ckey in page_cache:
                    name, photo = page_cache[ckey]
                else:
                    name, photo = page_author(it["link"], src.get("author_box"),
                                              src.get("photo_img_regex"))
                    fetched += 1
                    if ckey:
                        page_cache[ckey] = (name, photo)
                if src.get("photo_img_regex") and name:
                    it["author"] = name
                    it.pop("derived", None)
                else:
                    it["author"] = it["author"] or name
                if photo and src.get("photo"):
                    it["photo"] = photo
            # author_page: yazar sayfasından portre (yazar başına bir kez)
            if src.get("author_page") and not it.get("photo"):
                mp = re.search(src.get("author_page_slug_regex", r"/yazarlar/([^/]+)/"), it["link"])
                if mp:
                    pk = mp.group(1)
                    if pk not in ap_cache:
                        if ap_fetched < MAX_PAGE_FETCH:
                            ap_cache[pk] = author_page_photo(
                                src["author_page"].format(slug=pk, link=it["link"]),
                                src.get("author_page_img", "img.photo"))
                            ap_fetched += 1
                        else:
                            ap_cache[pk] = ("", "")
                    it["photo"] = ap_cache[pk][1]
                    if ap_cache[pk][0] and (not it["author"] or it.get("derived")):
                        it["author"] = ap_cache[pk][0]
                        it.pop("derived", None)
            # photo_template: yazar adresindeki slug'tan tahmin edilen portre adresi
            if src.get("photo_template") and not it.get("photo"):
                mt = re.search(src.get("photo_slug_regex", r"/yazarlar/([^/]+)/"), it["link"])
                if mt:
                    it["photo"] = src["photo_template"].format(slug=re.sub(r"-\d+$", "", mt.group(1)))
            # Yazar hâlâ yoksa linkten çıkar (author_regex: ilk grup yazar adı slug'ıdır)
            if not it["author"] and src.get("author_regex"):
                ma = re.search(src["author_regex"], it["link"])
                if ma:
                    it["author"] = tr_title(ma.group(1).replace("-", " "))
                    it["derived"] = True
            if from_img:
                rej = apply_image_author(src, it, known)
                if rej:
                    rejected.add(rej)
            if (not it["author"] and src.get("author_from_title")
                    and title_fetched < MAX_PAGE_FETCH):
                it["author"] = title_author(it["link"])
                title_fetched += 1
            if it["author"]:
                it["author"] = fix_name(it["author"], fixes)
            it.pop("_img", None)
            if prev:
                it["date"] = prev["date"]
            by_link[it["link"]] = it
        if rejected:
            print(f'  {src["name"]}: tanınmayan resim adları (yazarsa names.json\'a ekle): '
                  + "; ".join(sorted(rejected)[:60]))

    # extra.json: başka bir cihazın (tablet.py) topladığı yazar adı/portre; link -> {author, photo}
    try:
        extra = json.load(open("extra.json", encoding="utf-8"))
    except Exception:
        extra = {}
    tablet_src = {x["name"] for x in sources if x.get("via") == "tablet"}
    for link, e in extra.items():           # telefonun topladığı kaynakların kayıtlarını ekle
        if e.get("source") in tablet_src and e.get("title") and link not in by_link:
            by_link[link] = {"title": e["title"], "link": link, "source": e["source"],
                             "author": e.get("author", ""), "date": e.get("date") or NOW,
                             "photo": e.get("photo", ""), **({"derived": True} if e.get("derived") else {})}
    for a in by_link.values():
        e = extra.get(a["link"])
        if not e:
            continue
        if e.get("author") and not a.get("author"):
            a["author"] = fix_name(e["author"], {})
            a.pop("derived", None)
        if e.get("photo"):
            a["photo"] = e["photo"]
    # author_list_page: yazar listesi sayfalarından doğru portreler (yazar yolu / ad -> resim)
    for src in sources:
        lps = src.get("author_list_page")
        if not lps:
            continue
        if isinstance(lps, str):
            lps = [lps]
        pmap, nmap, info = {}, {}, []
        for lp in lps:
            try:
                resp = get(lp)
                soup = BeautifulSoup(resp.content, "html.parser")
            except Exception as e:
                info.append(f"{lp}: okunamadı ({e})")
                continue
            k0 = len(pmap)
            for a in soup.select("a[href$='/arsiv/getall']"):
                im = a.find("img")
                m = re.search(r"/yazarlar/(.+?)/arsiv/getall", a.get("href", ""))
                u = img_url(im, lp) if im else ""
                if m and u:
                    pmap.setdefault(m.group(1), u)
                    pmap.setdefault(m.group(1).split("/")[-1], u)
                    if im.get("alt") and im["alt"].isupper():
                        nmap.setdefault(slugify(im["alt"]), u)
            info.append(f"{lp}: {len(pmap) - k0} yeni portre, sayfa {len(resp.content)} bayt")
        n = 0
        for a in by_link.values():
            if a.get("source") != src["name"]:
                continue
            mk = re.search(src.get("author_list_key", r"/yazarlar/(.+?)/\d{4}/\d{2}/\d{2}/"), a["link"])
            key = mk.group(1) if mk else ""
            u = pmap.get(key) or pmap.get(key.split("/")[-1]) or nmap.get(slugify(a.get("author", "")))
            if u:
                a["photo"] = u
                n += 1
        print(f'  {src["name"]}: yazar listesi -> {len(pmap)} portre anahtarı, {n} yazıya uygulandı | ' + " ; ".join(info))
    # photo_unique: aynı fotoğraf birden fazla yazarda çıkıyorsa genel/yanlış resimdir, kaldır
    for sname in {s["name"] for s in sources if s.get("photo_unique")}:
        users = {}
        for a in by_link.values():
            if a.get("source") == sname and a.get("photo"):
                users.setdefault(a["photo"], set()).add(slugify(a.get("author", "")))
        bad = {p for p, u in users.items() if len(u) > 1}
        for a in by_link.values():
            if a.get("source") == sname and a.get("photo") in bad:
                a.pop("photo", None)
        if bad:
            print(f"  {sname}: {len(bad)} ortak (genel) fotoğraf kaldırıldı")
    # authors_only kaynaklarda eski, tahmini adları temizle
    strict = {s["name"] for s in sources if s.get("authors_only")}
    for a in by_link.values():
        if a.get("source") in strict and a.get("derived"):
            a["author"] = ""
            a.pop("photo", None)
            a.pop("derived", None)

    arts_all = list(by_link.values())
    finalize_names(arts_all, manual)
    # names.json'da adı geçen yazarlar kontrol listesine girmez
    confirmed = set(manual.keys()) | {slugify(v) for v in manual.values()}
    todo = sorted({a["author"] for a in arts_all
                   if a.get("derived") and a.get("author") and not has_tr(a["author"])
                   and slugify(a["author"]) not in confirmed})
    if todo:
        print("Linkten/resimden çıkarılan, Türkçe karakter içermeyen adlar "
              "(eksik olabilir): " + "; ".join(todo[:80]))

    limit = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=KEEP_DAYS)).isoformat()
    arts = sorted((a for a in arts_all if a["date"] >= limit),
                  key=lambda a: a["date"], reverse=True)
    for a in arts:
        if not a.get("photo"):
            a.pop("photo", None)
    json.dump({"updated": NOW, "articles": arts},
              open("articles.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
