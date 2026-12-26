#!/bin/bash
# إزالة «أوامر أوبونتو».
#
#   bash uninstall.sh           تشيل البرنامج، وأوامرك وأقسامك بتفضل في مكانها
#   bash uninstall.sh --purge   تشيل كل حاجة، وبتعمل نسخة من أوامرك في مجلد البيت
set -u

DEST="$HOME/.local/share/ubuntu-commands"
APPS="$HOME/.local/share/applications"
USER_FILE="$DEST/user-commands.json"
BACKUP="$HOME/ubuntu-commands-user-commands.backup.json"

PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

if [ ! -d "$DEST" ] && [ ! -f "$APPS/ubuntu-commands.desktop" ]; then
  echo "البرنامج مش متثبت أصلًا."
  exit 0
fi

if [ "$PURGE" = "1" ]; then
  if [ -f "$USER_FILE" ]; then
    cp "$USER_FILE" "$BACKUP" 2>/dev/null && \
      echo "نسخة من أوامرك اتحفظت في: $BACKUP"
  fi
  rm -rf "$DEST"
  echo "البرنامج وبياناته اتشالوا."
else
  # ملفات البرنامج بس. ملف أوامرك بيتفضل عشان لو رجّعت البرنامج تلاقي شغلك.
  rm -f "$DEST/ubuntu_commands.py" \
        "$DEST/uc_cat1.py" "$DEST/uc_cat2.py" "$DEST/uc_cat3.py" \
        "$DEST/uc_cat4.py" "$DEST/uc_cat5.py" "$DEST/uc_catalog.py" \
        "$DEST/ubuntu-commands.desktop"
  rm -rf "$DEST/__pycache__"
  echo "ملفات البرنامج اتشالت."
  if [ -f "$USER_FILE" ]; then
    echo "أوامرك وأقسامك لسه في: $USER_FILE"
  fi
fi

rm -f "$APPS/ubuntu-commands.desktop"
update-desktop-database "$APPS" 2>/dev/null || true

echo "لو البرنامج كان مفتوح، اقفله وافتحه تاني لو رجّعته."
