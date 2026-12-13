#!/data/data/com.termux/files/usr/bin/bash
# Termux'ta sürekli çalışır: 3 saatte bir Aydınlık'tan yazar adlarını toplar ve depoya gönderir.
# Başlat: bash tablet.sh      Durdur: CTRL + c
cd "$(dirname "$0")" || exit 1
termux-wake-lock 2>/dev/null
while true; do
  echo "=== $(date '+%d.%m %H:%M') ==="
  git pull -q --rebase --autostash origin main
  python tablet.py
  sleep 10800
done
