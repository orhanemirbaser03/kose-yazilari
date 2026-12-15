"""Gazete manşet görselleri: yalnızca BAĞLANTILARI toplar (görsel kopyalanmaz), mansetler.json yazar.
Kaynaklar: gazeteoku.com (her gazetenin sayfasındaki og:image) ve elle tanımlı tarihli adresler."""
import json, re, sys, time
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36"}
LIST = "https://www.gazeteoku.com/gazeteler"
TR = timezone(timedelta(hours=3))


def get(url, **kw):
    r = requests.get(url, headers=UA, timeout=30, **kw)
    r.raise_for_status()
    return r


def date_of(url):
    m = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url) or re.search(r"(\d{4})-(\d{2})-(\d{2})", url)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else ""


def from_gazeteoku(old=None):
    old = old or {}
    today = datetime.now(TR).strftime("%Y-%m-%d")
    out = []
    soup = BeautifulSoup(get(LIST).content, "html.parser")
    seen = {}
    for a in soup.find_all("a", href=True):
        m = re.search(r"/gazeteler/([^/]+)-gazetesi-manseti/?$", a["href"])
        if m and m.group(1) not in seen:
            name = (a.get("title") or a.get_text(" ", strip=True) or m.group(1)).strip()
            name = re.sub(r"\s*\d{1,2}\s+\S+\s+\d{4}\s*$", "", name).strip()
            seen[m.group(1)] = (name.title() if name.isupper() else name, urljoin(LIST, a["href"]))
    print(f"gazeteoku: {len(seen)} gazete bulundu")
    for slug, (name, page) in seen.items():
        o = old.get(name)
        if o and o.get("date") == today and o.get("src") == "gazeteoku":
            out.append(o)          # bugünün kapağı zaten var, siteyi yorma
            continue
        img, err = "", ""
        for k in range(4):
            try:
                ps = BeautifulSoup(get(page).content, "html.parser")
                og = ps.find("meta", property="og:image")
                img = og["content"] if og and og.get("content") else ""
                err = "" if img else "sayfada görsel adresi yok"
                break
            except Exception as e:
                err = str(e)[:120]
                time.sleep(20 if "429" in err else 3)
        if img:
            out.append({"name": name, "page": page, "image": img, "date": date_of(img), "src": "gazeteoku"})
        else:
            print(f"  {slug}: okunamadı -> {err}")
        time.sleep(4)
    return out


def from_templates(cfg):
    """mansetler_kaynak.json: {"name","page","image": ".../{y}/{m}/{d}/..."}. Bugün yoksa dünkü denenir."""
    out = []
    now = datetime.now(TR)
    for c in cfg:
        for back in (0, 1):
            d = now - timedelta(days=back)
            img = c["image"].format(y=d.strftime("%Y"), m=d.strftime("%m"), d=d.strftime("%d"))
            try:
                r = requests.get(img, headers=UA, timeout=30, stream=True)
                ok = r.status_code == 200 and r.headers.get("content-type", "").startswith("image")
                r.close()
            except Exception:
                ok = False
            if ok:
                out.append({"name": c["name"], "page": c["page"], "image": img,
                            "date": d.strftime("%Y-%m-%d"), "src": "sablon"})
                break
        else:
            print("  şablon görseli bulunamadı:", c["name"])
    return out


def main(tablet=False):
    out_file = "mansetler_tablet.json" if tablet else "mansetler.json"
    try:
        old = {i["name"]: i for i in json.load(open(out_file, encoding="utf-8"))["items"]}
    except Exception:
        old = {}
    new = []
    try:
        new += from_gazeteoku(old)
    except Exception as e:
        print("gazeteoku okunamadı:", e)
    if not tablet:
        try:
            cfg = json.load(open("mansetler_kaynak.json", encoding="utf-8"))
            new += from_templates(cfg)
        except Exception as e:
            print("şablon kaynakları okunamadı:", e)
    items = {i["name"]: i for i in new}
    for n, i in old.items():            # bu turda alınamayanın eskisini koru
        items.setdefault(n, i)
    if not items:
        print("hiç manşet yok; dosya değiştirilmedi")
        return
    res = sorted(items.values(), key=lambda i: i["name"].lower())
    json.dump({"updated": datetime.now(TR).isoformat(timespec="minutes"), "items": res},
              open(out_file, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{out_file}: {len(res)} manşet")


if __name__ == "__main__":
    main(tablet=len(sys.argv) > 1 and sys.argv[1] == "tablet")
