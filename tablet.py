# Ev internetinden çalışan toplayıcı (telefon/tablet/bilgisayar).
# Siteler GitHub sunucularını engellediğinde, yazar adı ve portreyi buradan toplar,
# extra.json dosyasına yazar ve depoya gönderir. Kullanım: python tablet.py
import json, subprocess, time, sys
import fetch

FEEDS = [
    # (RSS adresi, yazar kutusu kalıbı)
    ("https://www.aydinlik.com.tr/export/rss/yazarlar", "/yazarlar/[^/]+/?$"),
]
MAX_PER_RUN = 60


def meta(soup, key):
    tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
    return fetch.clean(tag["content"]) if tag and tag.get("content") else ""


def stem_name(url):
    """Resim adından yazar adı: seyfettin-gursel-zksh.jpg / fidan-ataselim-yazdi-3-epze_cover.jpg."""
    import re
    f = url.split("?")[0].rsplit("/", 1)[-1].rsplit(".", 1)[0]
    f = re.sub(r"[-_]cover$", "", f)
    f = re.sub(r"-yazdi.*$", "", f)
    f = re.sub(r"-(?=[a-z0-9]*\d)[a-z0-9]{4}$", "", f)   # sondaki rastgele 4 harflik kod (rakamlı)
    f = re.sub(r"-[a-z0-9]{4}$", "", f) if len(f.split("-")) > 2 else f
    return fetch.tr_title(f.replace("-", " ")) if f else ""


def meta_author(link):
    """Yazı sayfasından yazar adı: önce 'Ad Soyad yazdı' açıklaması, olmazsa og:image dosya adı."""
    import re
    from bs4 import BeautifulSoup
    try:
        soup = BeautifulSoup(fetch.get(link).content, "html.parser")
    except Exception as e:
        print("  sayfa okunamadı:", e)
        return "", False
    m = re.match(r"\s*(.{3,40}?)\s+yazdı", meta(soup, "og:description") or meta(soup, "description"))
    if m:
        return fetch.tr_title(m.group(1)), False
    img = meta(soup, "og:image")
    return (stem_name(img), True) if img else ("", False)


def run_sources(extra):
    """sources.json içinde "via": "tablet" olan kaynakları buradan topla."""
    done = 0
    for src in json.load(open("sources.json", encoding="utf-8")):
        if src.get("via") != "tablet":
            continue
        try:
            items = fetch.PARSERS[src["type"]](src)
        except Exception as e:
            print(f'{src["name"]}: HATA {e}')
            continue
        print(f'{src["name"]}: {len(items)} yazı')
        for it in items:
            link = it["link"]
            old = extra.get(link, {})
            if old.get("title") and old.get("author"):
                continue
            if done >= MAX_PER_RUN:
                break
            author, derived = it.get("author", ""), False
            if src.get("author_from_meta"):
                author, derived = meta_author(link)
                time.sleep(1)
                done += 1
            if not author and src.get("author") :
                author = src["author"]
            extra[link] = {"title": it["title"], "source": src["name"], "date": it["date"],
                           "author": author, "photo": it.get("photo", ""),
                           **({"derived": True} if derived else {})}
            if author:
                print("  +", src["name"], "|", author)


def run_photo_pages(extra):
    """sources.json'da "photo_via_tablet": true olan kaynaklarda yazı sayfasından portre al (yazar başına bir kez)."""
    import re
    for src in json.load(open("sources.json", encoding="utf-8")):
        if not src.get("photo_via_tablet"):
            continue
        try:
            items = fetch.PARSERS[src["type"]](src)
        except Exception as e:
            print(f'{src["name"]}: HATA {e}')
            continue
        links = [i["link"] for i in items]
        old = []
        try:
            old = json.load(open("articles.json", encoding="utf-8"))["articles"]
            links += [a["link"] for a in old if a.get("source") == src["name"]]
        except Exception:
            pass
        rx = src.get("author_page_slug_regex", r"/yazarlar/([^/]+)/")
        by_author = src.get("photo_key_author")
        amap, has = {}, set()
        if by_author:  # linkte yazar adı yoksa (Aydınlık): yazar adına göre, sadece fotoğrafı eksik olanlara
            pool = list(items)
            try:
                pool += [a for a in old if a.get("source") == src["name"]]
            except Exception:
                pass
            for a in pool:
                k = fetch.slugify(a.get("author", ""))
                if not k:
                    continue
                amap.setdefault(a["link"], k)
                if a.get("photo"):
                    has.add(k)
        if by_author:  # adı hiç okunamayan yazılar: ad ve fotoğrafı yazı sayfasından al
            n = 0
            for a in pool:
                if a.get("author") or n >= 15 or extra.get(a["link"], {}).get("author"):
                    continue
                nm, ph = fetch.author_page_photo(a["link"], src.get("author_page_img", "img.photo"))
                n += 1
                time.sleep(1)
                if nm:
                    extra.setdefault(a["link"], {}).update({"author": nm, **({"photo": ph} if ph else {})})
                    print("  ad +", src["name"], nm)
        cache, fetched = {}, 0
        for link in dict.fromkeys(links):
            if by_author:
                slug = amap.get(link)
                if not slug or (slug in has and slug not in cache):
                    continue
            else:
                m = re.search(rx, link)
                if not m:
                    continue
                slug = m.group(1)
            if slug not in cache:
                if fetched >= 40:
                    continue
                cache[slug] = fetch.author_page_photo(link, src.get("author_page_img", "img.photo"))[1]
                fetched += 1
                time.sleep(1)
                if cache[slug]:
                    print("  foto +", src["name"], slug)
            if cache.get(slug) and extra.get(link, {}).get("photo") != cache[slug]:
                extra.setdefault(link, {})["photo"] = cache[slug]


def load():
    try:
        return json.load(open("extra.json", encoding="utf-8"))
    except Exception:
        return {}


def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def main():
    extra = load()
    done = 0
    for url, box in FEEDS:
        try:
            items = fetch.from_rss({"name": "tablet", "url": url})
        except Exception as e:
            print("akış okunamadı:", e)
            continue
        print(f"{url}: {len(items)} yazı")
        # Akıştan düşmüş ama sayfada hâlâ adsız duran yazıları da ekle
        have = {i["link"] for i in items}
        host = url.split("/")[2]
        try:
            old = json.load(open("articles.json", encoding="utf-8"))["articles"]
        except Exception:
            old = []
        for a in old:
            if host in a["link"] and not a.get("author") and a["link"] not in have:
                items.append({"link": a["link"]})
        for it in items:
            link = it["link"]
            if link in extra and extra[link].get("author"):
                continue
            if done >= MAX_PER_RUN:
                break
            name, photo = fetch.page_author(link, box)
            name = name or fetch.title_author(link)
            if name:
                extra[link] = {"author": name, "photo": photo or ""}
                print("  +", name)
            done += 1
            time.sleep(1)
    run_sources(extra)
    run_photo_pages(extra)
    try:
        import mansetler
        mansetler.main(tablet=True)
    except Exception as e:
        print("manşetler alınamadı:", e)
    # eski kayıtları şişirmemek için son 600 kayıt
    keys = list(extra)[-600:]
    extra = {k: extra[k] for k in keys}
    json.dump(extra, open("extra.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    run("git", "add", "extra.json", "mansetler_tablet.json")
    if run("git", "diff", "--cached", "--quiet").returncode == 0:
        print("değişiklik yok")
        return
    run("git", "commit", "-m", "tablet: yazar adları")
    run("git", "pull", "--rebase", "origin", "main")
    r = run("git", "push", "origin", "main")
    print("gönderildi" if r.returncode == 0 else "push hatası: " + r.stderr[-300:])


if __name__ == "__main__":
    main()
