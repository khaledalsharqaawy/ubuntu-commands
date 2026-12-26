#!/bin/bash
# تثبيت «أوامر أوبونتو» في مجلد المستخدم بتاعك، من غير صلاحيات مدير.
# التحديث بيستبدل البرنامج بس، وأوامرك اللي أضفتها بتفضل زي ما هي.
set -e

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="$HOME/.local/share/ubuntu-commands"
APPS="$HOME/.local/share/applications"

# الإزالة من نفس الملف: bash install.sh remove
case "${1:-}" in
  remove|--remove|uninstall)
    exec bash "$SRC/uninstall.sh" "${@:2}"
    ;;
esac

echo "بتثبّت في: $DEST"

if ! python3 -c "import gi" 2>/dev/null; then
  echo "ناقص python3-gi. ثبّته الأول بالأمر:"
  echo "  sudo apt install python3-gi"
  exit 1
fi

mkdir -p "$DEST" "$APPS"

# أوامرك المحفوظة في $DEST/user-commands.json ما بتتمسحش هنا.
# التحديث بيستبدل ملفات البرنامج بس (الكود وملفات الأوامر).
cp "$SRC"/ubuntu_commands.py "$DEST/ubuntu_commands.py"
for f in "$SRC"/uc_cat*.py "$SRC"/uc_catalog.py; do
  [ -f "$f" ] && cp "$f" "$DEST/"
done
chmod +x "$DEST/ubuntu_commands.py"

cat > "$DEST/ubuntu-commands.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=أوامر أوبونتو
Comment=أوامر التيرمينال بالعربي، بالأسهم وEnter
Exec=python3 $DEST/ubuntu_commands.py
Icon=utilities-terminal
Terminal=false
Categories=Utility;Accessibility;
StartupNotify=true
EOF

cp "$DEST/ubuntu-commands.desktop" "$APPS/ubuntu-commands.desktop"
update-desktop-database "$APPS" 2>/dev/null || true

echo
echo "خلص التثبيت."
echo "تفتحه من قايمة التطبيقات: أوامر أوبونتو"
echo "أو من الطرفية: python3 \"$DEST/ubuntu_commands.py\""
echo "أوامرك المضافة محفوظة في: $DEST/user-commands.json"
echo
echo "للإزالة: bash \"$SRC/install.sh\" remove"
echo "أو:      bash \"$SRC/uninstall.sh\"           (أوامرك بتفضل)"
echo "أو:      bash \"$SRC/uninstall.sh\" --purge   (كل حاجة، مع نسخة احتياطية من أوامرك)"
