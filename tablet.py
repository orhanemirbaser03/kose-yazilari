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
    # eski kayıtları şişirmemek için son 600 kayıt
    keys = list(extra)[-600:]
    extra = {k: extra[k] for k in keys}
    json.dump(extra, open("extra.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    run("git", "add", "extra.json")
    if run("git", "diff", "--cached", "--quiet").returncode == 0:
        print("değişiklik yok")
        return
    run("git", "commit", "-m", "tablet: yazar adları")
    run("git", "pull", "--rebase", "origin", "main")
    r = run("git", "push", "origin", "main")
    print("gönderildi" if r.returncode == 0 else "push hatası: " + r.stderr[-300:])


if __name__ == "__main__":
    main()
