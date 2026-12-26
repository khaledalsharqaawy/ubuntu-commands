#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""أوامر أوبونتو — برنامج بالعربي بيجمع أوامر التيرمينال في أقسام.

الطريقة: بالأسهم تختار القسم، وبـTab تنزل لقائمة الأوامر، وبالأسهم تختار الأمر،
وEnter ينفّذ الأمر ويعرض النتيجة في مكان يقراه Orca، وبعدها زرار «انسخ الأمر».

البرنامج بينفّذ أوامر ثابتة مكتوبة جوه الكود بس، من غير شل ومن غير أي إدخال
من المستخدم، والأوامر اللي بتغيّر النظام بتطلب تأكيد قبل التنفيذ أو بتتنسخ بس.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable, Optional

APP_NAME = "أوامر أوبونتو"
HOME = os.path.expanduser("~")

# --------------------------------------------------------------------------
# أدوات مساعدة
# --------------------------------------------------------------------------

_BIN_DIRS = ["/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def resolve(binary: str) -> Optional[str]:
    """مكان الأداة على الجهاز، أو None لو مش متثبتة."""
    found = shutil.which(binary)
    if found:
        return found
    for d in _BIN_DIRS:
        p = os.path.join(d, binary)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def run_env() -> dict:
    env = dict(os.environ)
    env["LC_ALL"] = "C.UTF-8"
    env["LANG"] = "C.UTF-8"
    env["DEBIAN_FRONTEND"] = "noninteractive"
    env["PATH"] = ":".join(_BIN_DIRS + [env.get("PATH", "")])
    return env


def ar_unit(n: int, singular: str, dual: str, plural: str) -> str:
    if n == 1:
        return singular
    if n == 2:
        return dual
    if 3 <= n <= 10:
        return f"{n} {plural}"
    return f"{n} {singular.split()[0]}"


def human_size(num: float) -> str:
    for unit in ("بايت", "كيلو", "ميجا", "جيجا"):
        if num < 1024 or unit == "جيجا":
            if unit == "بايت":
                return f"{int(num)} بايت"
            return f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} جيجا"


_SIZE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGTP]?)", re.I)
_SIZE_MULT = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4, "P": 1024 ** 5}


def parse_size(text: str) -> float:
    """بيحوّل «1.2G» لعدد بايتات، عشان نقدر نرتّب."""
    m = _SIZE_RE.match(text or "")
    if not m:
        return 0.0
    return float(m.group(1)) * _SIZE_MULT.get(m.group(2).upper(), 1)


def desktop_dir() -> str:
    try:
        p = subprocess.run(
            ["xdg-user-dir", "DESKTOP"],
            capture_output=True, text=True, timeout=5, env=run_env(),
        )
        d = p.stdout.strip()
        if p.returncode == 0 and d and os.path.isdir(d):
            return d
    except Exception:
        pass
    return os.path.join(HOME, "Desktop")


def trim(text: str, limit: int = 4000) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n... (الباقي اتقصّر)"


def first_nonempty(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def clip(text: str, limit: int = 110) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def soft_wrap(text: str, limit: int = 32) -> str:
    """بيحط فرصة قطع كل شوية حرف عشان سطر طويل ما يكبّرش النافذة."""
    out = []
    for line in (text or "").splitlines():
        if len(line) <= limit:
            out.append(line)
            continue
        parts = []
        for word in line.split(" "):
            while len(word) > limit:
                parts.append(word[:limit] + "\u200b")
                word = word[limit:]
            parts.append(word)
        out.append(" ".join(parts))
    return "\n".join(out)


def count_lines(text: str) -> int:
    return len([l for l in (text or "").splitlines() if l.strip()])


# --------------------------------------------------------------------------
# نتيجة الأمر وتعريفه
# --------------------------------------------------------------------------


@dataclass
class RunResult:
    ok: bool
    summary: str
    detail: str = ""


@dataclass
class Action:
    id: str
    section: str
    title: str
    desc: str
    command: object  # نص، أو دالة بترجّع النص
    argv: Optional[list] = None
    root: bool = False
    confirm: Optional[str] = None
    timeout: int = 90
    summary: Optional[Callable] = None
    runner: Optional[Callable] = None
    needs_dir: Optional[str] = None
    online: bool = False
    example: Optional[str] = None
    tolerant: bool = False
    template: Optional[object] = None

    @property
    def copies_only(self) -> bool:
        return self.argv is None and self.runner is None and self.template is None

    @property
    def needs_input(self) -> bool:
        """أمر بمدخل: بيسأل على قيمة متحقّقة قبل ما ينفّذ."""
        return self.template is not None

    def command_text(self) -> str:
        return self.command() if callable(self.command) else str(self.command)


# --------------------------------------------------------------------------
# الأقسام
# --------------------------------------------------------------------------

SECTIONS = [
    ("info", "معلومات سريعة", "أوامر بتقرا من الجهاز بس، مفيش حاجة بتتغيّر."),
    ("time", "التاريخ والوقت", "الساعة والتوقيت ومزامنة الوقت مع الإنترنت."),
    ("disks", "الأقراص والمساحة", "كل قرص وكام فاضي فيه، وإيه اللي واخد المساحة."),
    ("memory", "الذاكرة والأداء", "الذاكرة والتحميل على الجهاز."),
    ("processes", "البرامج اللي شغالة", "البرامج اللي بتشتغل دلوقتي وبتاخد معالج أو ذاكرة."),
    ("apps", "البرامج والتحديثات", "اللي بيتنفّذ بيطلب تأكيد، واللي بيغيّر برامج بيتنسخ بس."),
    ("files", "الملفات والمجلدات", "تشوف ملفاتك وتعمل مجلدات وتفضّي سلة المهملات."),
    ("search", "البحث عن الملفات", "تدوّر على ملف بالاسم أو على نص جوه الملفات."),
    ("text", "النصوص والملفات", "تقرا ملفات نصية وتشوف عدد سطورها."),
    ("archive", "الضغط وفك الضغط", "تعمل أرشيف أو تفك أرشيف أو تشوف اللي جواه."),
    ("backup", "النسخ الاحتياطي", "نسخة من مستنداتك وسطح مكتبك تحتفظ بيها."),
    ("images", "الصور", "عدد صورك، وتحويل وتصغير الصور."),
    ("audio", "الصوتيات", "معلومات عن ملفات الصوت وتحويلها."),
    ("video", "الفيديو", "معلومات عن الفيديو، وتقطيعه وضغطه."),
    ("pdf", "ملفات PDF", "معلومات عن ملف PDF، واستخراج نص، ودمج وتقسيم."),
    ("net", "الشبكة والإنترنت", "عنوان جهازك، والاتصال، والمنافذ المفتوحة."),
    ("wifi", "الواي فاي", "الشبكات القريبة، والاتصال، وقوة الإشارة."),
    ("bluetooth", "البلوتوث", "الأجهزة المتوصلة والقريبة."),
    ("printer", "الطباعة", "الطابعات وطلبات الطباعة."),
    ("display", "الشاشة والعرض", "الدقة وحجم النص على الشاشة."),
    ("sound", "الصوت والميكروفون", "مستوى الصوت وكتمه وكتم الميكروفون."),
    ("power", "البطارية والطاقة", "حالة البطارية ووضع الطاقة والإسبند."),
    ("users", "المستخدمين والجلسات", "مين داخل على الجهاز ومين عنده صلاحيات مدير."),
    ("perms", "الصلاحيات", "مين يقدر يقرا أو يعدّل ملف."),
    ("security", "الأمان", "جدار الحماية والتحديثات الأمنية."),
    ("services", "خدمات النظام", "الخدمات الشغالة واللي وقفت."),
    ("logs", "سجل النظام", "الأخطاء والرسائل المسجّلة."),
    ("boot", "بدء التشغيل والنواة", "وقت الإقلاع وإعدادات النواة."),
    ("hardware", "العتاد والحرارة", "المعالج والكروت وحرارة الجهاز."),
    ("orca", "أوركا قارئ الشاشة", "تشغيل أوركا وإعداداته، ومفاتيح مفيدة للقراءة."),
    ("env", "الشل والبيئة", "متغيرات البيئة وملفات إعدادات الشل."),
    ("fonts", "الخطوط والعربية", "الخطوط المثبتة والخطوط اللي بتدعم العربي."),
    ("desktop", "سطح المكتب والإعدادات", "إعدادات جنوم: الشكل والخلفية والدوك والوضع الليلي."),
    ("accessibility", "إمكانية الوصول", "التكبير والمفاتيح المساعدة والتنبيه البصري."),
    ("keyboard", "الكيبورد", "تخطيط الكيبورد وسرعة التكرار والتنويعات."),
    ("peripherals", "الماوس واللمس", "إعدادات الماوس ولوحة اللمس."),
    ("browser", "المتصفح", "المتصفح الافتراضي ونسخ المتصفحات وحجم بياناتها."),
    ("office", "أوفيس والمستندات", "ليبر أوفيس وملفات وورد وإكسل والعروض."),
    ("usb", "الفلاشات والوسائط", "الفلاشات المتوصلة وفصلها بأمان."),
    ("checksums", "التحقق من الملفات", "البصمات والمقارنة والتأكد إن الملف سليم."),
    ("timers", "المهام المجدولة", "المهام اللي بتشتغل لوحدها في مواعيد."),
    ("tools", "الأدوات المثبتة", "إصدارات البرامج والأدوات اللي على الجهاز."),
    ("help", "مساعدة وتعلّم", "شرح الأوامر وإزاي تستخدمها بأمان."),
]

# الأقسام اللي المستخدم بيعملها بنفسه، بتتحفظ في ملف بياناته.
USER_SECTIONS: list = []


def sections_all() -> list:
    """كل الأقسام: أقسام البرنامج، وبعدها أقسام المستخدم."""
    out = list(SECTIONS)
    for sec in USER_SECTIONS:
        out.append((sec["id"], sec["title"], sec.get("desc") or ""))
    return out


def section_title(sec_id: str) -> str:
    for sid, title, _ in sections_all():
        if sid == sec_id:
            return title
    return sec_id


def section_desc(sec_id: str) -> str:
    for sid, _, desc in sections_all():
        if sid == sec_id:
            return desc
    return ""


def user_section_by_id(sec_id: str):
    for sec in USER_SECTIONS:
        if sec["id"] == sec_id:
            return sec
    return None



# --------------------------------------------------------------------------
# ملخّصات عامة بالعربي
# --------------------------------------------------------------------------


def s_lines(rc, out, err):
    if rc != 0:
        return None
    n = count_lines(out)
    if n == 0:
        return "الأمر خلص، ومفيش ناتج."
    return f"النتيجة فيها {n} سطر."


def s_first(rc, out, err):
    if rc != 0:
        return None
    line = first_nonempty(out)
    if not line:
        return "الأمر خلص، ومفيش ناتج."
    return f"أول سطر في النتيجة: {clip(line)}."


def s_auto(rc, out, err):
    """ملخّص عام: أول سطر من الناتج، ولو الناتج طويل بيقول فيه كام سطر."""
    if rc != 0:
        return None
    line = first_nonempty(out)
    if not line:
        return "الأمر خلص، ومفيش ناتج يتعرض."
    n = count_lines(out)
    if n <= 1:
        return clip(line, 170)
    return f"فيه {ar_unit(n, 'سطر', 'سطرين', 'سطور')}. أول سطر: {clip(line, 110)}"


def s_journal_auto(rc, out, err):
    text = (out or "").strip()
    if not text or "-- No entries --" in text or "No journal files" in text:
        return "مفيش رسائل مسجّلة في السجل دلوقتي."
    return s_auto(0, out, err)


def s_auto_first(rc, out, err):
    if rc != 0:
        return None
    line = first_nonempty(out)
    if not line:
        return "الأمر خلص، ومفيش ناتج يتعرض."
    return clip(line, 200)


def s_value(label: str, extract: Callable, fallback: Optional[str] = None):
    """ملخّص بياخد قيمة واحدة من الناتج."""

    def f(rc, out, err):
        if rc != 0:
            return fallback
        value = extract(out)
        if not value:
            return fallback
        return f"{label}: {value}."

    return f


def s_count(label: str, empty: str, unit=None, plural: str = ""):
    """ملخّص بيعدّ السطور اللي فيها محتوى."""

    def f(rc, out, err):
        if rc != 0:
            return None
        n = count_lines(out)
        if n == 0:
            return empty
        if unit is None:
            return f"{label}: {n}."
        if unit == "سطر":
            return f"{label}: {n} سطر."
        return f"{label}: {n} {plural or unit}."

    return f


def s_service_state(label: str):
    def f(rc, out, err):
        value = (out or "").strip().lower()
        if value == "active":
            return f"{label}: شغال."
        if value in ("inactive", "failed"):
            return f"{label}: مش شغال."
        if value == "unknown":
            return f"{label}: الجهاز مش قادر يقول حالته."
        if rc != 0 and not value:
            return None
        return f"{label}: {clip(value) or 'مش معروف'}."

    return f

# --------------------------------------------------------------------------
# ملخّصات مخصوصة لكل أمر
# --------------------------------------------------------------------------


def s_df_type(rc, out, err):
    if rc != 0:
        return None
    parts = []
    for line in out.splitlines()[1:]:
        cols = line.split()
        if len(cols) >= 7 and cols[0].startswith("/dev/"):
            mount = " ".join(cols[6:])
            parts.append(f"{mount}: فاضي {cols[4]} من {cols[2]}، مستخدم {cols[5]}")
    if not parts:
        return "مفيش أقراص ظاهرة."
    return "؛ ".join(parts[:4]) + "."


def s_env(label: str):
    def f(rc, out, err):
        value = (out or "").strip()
        if rc == 0 and value:
            return f"{label}: {value}."
        return f"{label}: مش متعرّف على الجهاز ده."

    return f


def s_df(rc, out, err):
    if rc != 0:
        return None
    parts = []
    for line in out.splitlines()[1:]:
        cols = line.split()
        if len(cols) >= 6 and cols[0].startswith("/dev/"):
            mount = " ".join(cols[5:])
            parts.append(f"{mount}: فاضي {cols[3]} من {cols[1]}، مستخدم {cols[4]}")
    if not parts:
        return "مفيش أقراص ظاهرة."
    return "؛ ".join(parts[:4]) + "."


def s_free(rc, out, err):
    if rc != 0:
        return None
    header = None
    for line in out.splitlines():
        if line.strip().startswith("total"):
            header = line.split()
        elif line.startswith("Mem:"):
            cols = line.split()
            if not header or "total" not in header:
                return None
            total = cols[header.index("total")] if header.index("total") < len(cols) else ""
            avail = ""
            if "available" in header and header.index("available") < len(cols):
                avail = cols[header.index("available")]
            if total and avail:
                return f"الذاكرة: فاضي {avail} من {total}."
            if total:
                return f"الذاكرة الكلية: {total}."
    return None


def s_meminfo(rc, out, err):
    if rc != 0:
        return None
    values = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                values[parts[0][:-1]] = int(parts[1]) * 1024
            except ValueError:
                continue
    total = values.get("MemTotal")
    avail = values.get("MemAvailable")
    if not total:
        return None
    if avail:
        return f"الذاكرة: فاضي {human_size(avail)} من {human_size(total)}."
    return f"الذاكرة الكلية: {human_size(total)}."


def s_swap(rc, out, err):
    if rc != 0:
        return None
    rows = [l for l in out.splitlines()[1:] if l.strip()]
    if not rows:
        return "مفيش سواب مفعّل على الجهاز."
    total = 0
    for line in rows:
        cols = line.split()
        if len(cols) >= 3:
            total += parse_size(cols[2])
    return f"السواب: {ar_unit(len(rows), 'مساحة واحدة', 'مساحتين', 'مساحات')}، بحجم {human_size(total)}."


def s_load(rc, out, err):
    if rc != 0:
        return None
    cols = out.split()
    if len(cols) >= 3:
        return f"التحميل دلوقتي: {cols[0]}، وخلال 5 دقايق: {cols[1]}، وخلال ربع ساعة: {cols[2]}."
    return None


def s_uptime(rc, out, err):
    if rc != 0:
        return None
    text = out.strip()
    if text.startswith("up "):
        text = text[3:]
    days = hours = mins = 0
    for m in re.finditer(r"(\d+)\s+(week|day|hour|minute)s?", text):
        value, unit = int(m.group(1)), m.group(2)
        if unit == "week":
            days += value * 7
        elif unit == "day":
            days += value
        elif unit == "hour":
            hours += value
        else:
            mins += value
    parts = []
    if days:
        parts.append(ar_unit(days, "يوم", "يومين", "أيام"))
    if hours:
        parts.append(ar_unit(hours, "ساعة", "ساعتين", "ساعات"))
    if mins:
        parts.append(ar_unit(mins, "دقيقة", "دقيقتين", "دقايق"))
    if not parts:
        return "الجهاز لسه فاتح دلوقتي."
    return "الجهاز شغال من " + " و".join(parts) + "."


def s_ls(rc, out, err):
    if rc != 0:
        return None
    lines = [l for l in out.splitlines() if l.strip()]
    count = max(0, len(lines) - 1)
    if count == 0:
        return "المجلد فاضي."
    return f"فيه {ar_unit(count, 'عنصر واحد', 'عنصرين', 'عناصر')}."


def s_du(rc, out, err):
    first = (out or "").strip().split()
    if not first:
        return None
    if rc != 0 and len(first) == 1:
        return None
    return f"الحجم: {first[0]}."


def s_du_top(rc, out, err):
    if rc != 0:
        return None
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            rows.append((parse_size(parts[0]), parts[0], parts[1].strip()))
    if not rows:
        return "مفيش مجلدات ظاهرة."
    rows.sort(reverse=True)
    top = [f"{os.path.basename(p) or p} {size}" for _, size, p in rows[:3] if not p.endswith(HOME)]
    if not top:
        return None
    return "أكبر المجلدات: " + "، ".join(top) + "."


def s_inodes(rc, out, err):
    if rc != 0:
        return None
    worst = 0
    for line in out.splitlines()[1:]:
        cols = line.split()
        if len(cols) >= 5 and cols[0].startswith("/dev/"):
            try:
                worst = max(worst, int(cols[4].rstrip("%")))
            except ValueError:
                continue
    if not worst:
        return "مفيش أقراص ظاهرة."
    if worst < 80:
        return f"استهلاك الأينود تمام، أعلى قرص {worst}%."
    return f"خد بالك، أعلى استهلاك أينود {worst}%."


def s_find(rc, out, err):
    if rc != 0 and not out.strip():
        return None
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            rows.append((int(parts[0]), parts[1]))
    if not rows:
        return "مفيش ملفات أكبر من 100 ميجا في مجلد البيت."
    rows.sort(reverse=True)
    biggest = rows[0]
    return f"أكبر {len(rows[:10])} ملفات، أكبرها {human_size(biggest[0])} في {biggest[1]}."


def s_upgradable(rc, out, err):
    if rc != 0 and not out.strip():
        return None
    names = []
    for line in out.splitlines():
        if "upgradable from" in line and "/" in line:
            names.append(line.split("/")[0].strip())
    if not names:
        return "مفيش برامج ليها تحديث دلوقتي."
    listed = "، ".join(names[:10])
    extra = "" if len(names) <= 10 else f"، وكمان {len(names) - 10}"
    return f"{len(names)} برنامج ليهم تحديث: {listed}{extra}."


def s_apt_update(rc, out, err):
    if rc != 0:
        return None
    m = re.search(r"(\d+) packages? can be upgraded", out)
    if m:
        return f"قائمة البرامج اتحدّثت. {m.group(1)} برنامج ليهم تحديث."
    return "قائمة البرامج اتحدّثت."


def s_snap(rc, out, err):
    if rc != 0:
        return None
    if "up to date" in out.lower():
        return "كل برامج سناب محدّثة."
    rows = [l for l in out.splitlines() if l.strip() and not l.lower().startswith("name")]
    if rows:
        return f"فيه {len(rows)} برنامج سناب على الجهاز."
    return "مفيش برامج سناب."


def s_dpkg_audit(rc, out, err):
    if rc != 0:
        return None
    n = count_lines(out)
    if n == 0:
        return "مفيش برامج مكسورة. كل حاجة تمام."
    return f"فيه {n} سطر محتاج مراجعة في قاعدة بيانات البرامج."


def s_sim_autoremove(rc, out, err):
    if rc != 0:
        return None
    removed = [l for l in out.splitlines() if l.startswith("Remv")]
    if not removed:
        return "مفيش برامج زيادة تتشال دلوقتي."
    names = [l.split()[1] for l in removed[:8] if len(l.split()) > 1]
    return f"ممكن يتشال {len(removed)} برنامج: " + "، ".join(names) + "."


def s_security_updates(rc, out, err):
    if rc != 0:
        return None
    sec = [l for l in out.splitlines() if "-security" in l and l.startswith("Inst")]
    inst = [l for l in out.splitlines() if l.startswith("Inst")]
    if not inst:
        return "مفيش تحديثات متاحة دلوقتي."
    if not sec:
        return f"فيه {len(inst)} تحديث متاح، ومفيش منهم تحديث أمني."
    return f"فيه {len(sec)} تحديث أمني من إجمالي {len(inst)} تحديث متاح."


def s_ip(rc, out, err):
    if rc != 0:
        return None
    rows = []
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 3 and cols[1] == "UP" and cols[0] != "lo":
            rows.append(f"{cols[0]}: {cols[2]}")
    if not rows:
        return "مفيش كارت شبكة شغال دلوقتي."
    return "عناوين الشبكة: " + "، ".join(rows) + "."


def s_ping(rc, out, err):
    m = re.search(r"(\d+) (?:packets )?received", out)
    if m and int(m.group(1)) > 0:
        return f"الإنترنت شغال. وصل {m.group(1)} رد من 4."
    if rc != 0:
        if not out.strip() and not err.strip():
            return "ping ما اشتغلش على الجهاز ده، ومن غير رسالة خطأ."
        return "الاتصال مش شغال، أو مفيش إنترنت دلوقتي."
    return None


def s_wifi(rc, out, err):
    if rc != 0:
        return None
    for line in out.splitlines():
        parts = line.split(":")
        if len(parts) >= 2 and parts[0].strip().lower() == "yes":
            name = ":".join(parts[1:]).strip()
            if name:
                return f"متصل بشبكة: {name}."
    return "مش متصل بأي شبكة واي فاي، أو الشبكة سلكية."


def s_route(rc, out, err):
    if rc != 0:
        return None
    for line in out.splitlines():
        cols = line.split()
        if cols and cols[0] == "default" and "via" in cols:
            return f"البوابة: {cols[cols.index('via') + 1]}."
    return "مفيش بوابة افتراضية ظاهرة."


def s_resolv(rc, out, err):
    if rc != 0:
        return None
    servers = [l.split()[1] for l in out.splitlines() if l.strip().startswith("nameserver")]
    if not servers:
        return "مفيش سيرفرات أسماء (DNS) ظاهرة."
    return "سيرفرات الأسماء: " + "، ".join(servers[:4]) + "."


def s_lsblk(rc, out, err):
    if rc != 0:
        return None
    disks = []
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 4 and cols[0].startswith(("sd", "nvme", "vd", "mmcblk")):
            disks.append(f"{cols[0]} بحجم {cols[3]}")
    if not disks:
        return "مفيش أقراص ظاهرة."
    return "الأقراص: " + "، ".join(disks[:6]) + "."


def s_ps(rc, out, err):
    if rc != 0:
        return None
    lines = [l for l in out.splitlines()[1:] if l.strip()]
    if not lines:
        return None
    top = []
    for line in lines[:5]:
        cols = line.split()
        if len(cols) >= 3:
            top.append(f"{cols[2]} {cols[0]}%")
    return "أكتر برامج بتاخد معالج: " + "، ".join(top) + "."


def s_ps_mem(rc, out, err):
    if rc != 0:
        return None
    lines = [l for l in out.splitlines()[1:] if l.strip()]
    if not lines:
        return None
    top = []
    for line in lines[:5]:
        cols = line.split()
        if len(cols) >= 3:
            top.append(f"{cols[2]} {cols[0]}%")
    return "أكتر برامج واخدة ذاكرة: " + "، ".join(top) + "."


def s_my_procs(rc, out, err):
    if rc != 0:
        return None
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    rows = []
    for line in out.splitlines()[1:]:
        cols = line.split(None, 2)
        if len(cols) >= 3 and (not user or cols[0] == user):
            rows.append(cols[2].strip())
    if not rows:
        return "مفيش برامج شغالة باسم المستخدم بتاعك دلوقتي."
    return f"عندك {len(rows)} برنامج شغال، زي: " + "، ".join(rows[:5]) + "."


def s_failed(rc, out, err):
    if rc != 0:
        return "مش قادر أقرا حالة الخدمات على الجهاز ده."
    units = [l.split()[0] for l in out.splitlines() if l.strip()]
    if not units:
        return "مفيش خدمات فاشلة. النظام سليم."
    return f"فيه {len(units)} خدمة فاشلة: " + "، ".join(units[:6]) + "."


def s_journal(rc, out, err):
    if rc != 0:
        return "مش قادر أقرا سجل النظام من غير صلاحيات إضافية."
    lines = [l for l in out.splitlines() if l.strip() and not l.strip().startswith("--")]
    if not lines:
        return "مفيش أخطاء مسجّلة في آخر تشغيل."
    return f"فيه {len(lines)} سطر أخطاء في آخر تشغيل."


def s_cpu(rc, out, err):
    if rc != 0:
        return None
    model = ""
    cores = ""
    for line in out.splitlines():
        if line.lower().startswith("model name"):
            model = line.split(":", 1)[1].strip()
        elif line.startswith("CPU(s):"):
            cores = line.split(":", 1)[1].strip()
    if model and cores:
        return f"المعالج: {clip(model, 70)}، وعدد الأنوية {cores}."
    if model:
        return f"المعالج: {clip(model, 70)}."
    return None


def s_osrelease(rc, out, err):
    if rc != 0:
        return None
    for line in out.splitlines():
        if line.startswith("PRETTY_NAME="):
            return "النظام: " + line.split("=", 1)[1].strip().strip('"') + "."
    return None


def s_xrandr(rc, out, err):
    if rc != 0:
        return None
    for line in out.splitlines():
        if "*" in line:
            cols = line.split()
            if len(cols) >= 2:
                return f"الدقة الحالية: {cols[0]}."
    return "مش قادر أقرا دقة الشاشة."


def s_pactl_info(rc, out, err):
    if rc != 0:
        return None
    for line in out.splitlines():
        if line.lower().startswith("server name:"):
            return "نظام الصوت: " + line.split(":", 1)[1].strip() + "."
    return None


def s_pactl_volume(rc, out, err):
    if rc != 0:
        return None
    m = re.search(r"(\d+)%", out)
    if m:
        return f"مستوى الصوت: {m.group(1)}%."
    return None


def s_pactl_mute(rc, out, err):
    if rc != 0:
        return None
    low = out.lower()
    if "yes" in low:
        return "الصوت مكتوم دلوقتي."
    if "no" in low:
        return "الصوت مش مكتوم."
    return None


def s_boot_time(rc, out, err):
    if rc != 0:
        return None
    m = re.search(r"=\s*([0-9.]+)s", out)
    if m:
        return f"الجهاز بياخد {m.group(1)} ثانية عشان يفتح."
    return s_first(rc, out, err)


def s_blame(rc, out, err):
    if rc != 0:
        return None
    rows = [l.strip() for l in out.splitlines() if l.strip()][:3]
    if not rows:
        return None
    return "أبطأ خدمات في الإقلاع: " + "، ".join(clip(r, 40) for r in rows) + "."


def s_sensors(rc, out, err):
    if rc != 0:
        return None
    temps = re.findall(r"([+-]?[0-9.]+)°C", out)
    if not temps:
        return "مفيش حساسات حرارة ظاهرة على الجهاز."
    hottest = max(float(t) for t in temps)
    return f"أعلى حرارة مقروءة: {hottest:.0f} درجة."


def s_last(rc, out, err):
    if rc != 0:
        return None
    rows = [l for l in out.splitlines() if l.strip() and not l.startswith("wtmp")]
    if not rows:
        return "مفيش سجل دخول قديم."
    return f"آخر {len(rows[:10])} مرة دخلت على الجهاز موجودة في النتيجة."


def s_who(rc, out, err):
    if rc != 0:
        return None
    n = count_lines(out)
    if n == 0:
        return "مفيش حد داخل على الجهاز دلوقتي غيرك."
    return f"فيه {n} جلسة مفتوحة دلوقتي."


def s_sudo_group(rc, out, err):
    if rc != 0:
        return None
    members = ""
    for line in out.splitlines():
        parts = line.split(":")
        if len(parts) >= 4:
            members = parts[3].strip()
    if not members:
        return "مفيش مستخدم عادي في مجموعة المديرين، غير الجذر."
    return "اللي عندهم صلاحيات مدير: " + members + "."


def s_id(rc, out, err):
    if rc != 0:
        return None
    m = re.search(r"uid=\d+\(([^)]+)\)", out)
    if m:
        return f"إنت داخل باسم: {m.group(1)}."
    return s_first(rc, out, err)


def s_world_writable(rc, out, err):
    if rc != 0:
        return None
    n = count_lines(out)
    if n == 0:
        return "مفيش ملفات في مجلد البيت أي حد يقدر يعدّلها."
    return f"فيه {n} ملف في مجلد البيت أي حد على الجهاز يقدر يعدّله."


def s_public_ip(rc, out, err):
    text = out.strip()
    if rc == 0 and re.match(r"^[0-9a-fA-F:.]{6,45}$", text):
        return f"عنوانك العام على الإنترنت: {text}."
    return None


def s_sysctl_value(label: str):
    return s_value(label, lambda o: (o.strip() or None))


def s_system_state(rc, out, err):
    value = (out or "").strip()
    table = {
        "running": "النظام شغال تمام.",
        "degraded": "النظام شغال بس فيه خدمة أو أكتر فشلت.",
        "starting": "النظام لسه بيبدأ.",
        "maintenance": "النظام في وضع صيانة.",
        "offline": "مش قادر أوصل لخدمات النظام على الجهاز ده.",
    }
    return table.get(value, None)


# --------------------------------------------------------------------------
# أوامر بتتنفّذ بكود بايثون جوه البرنامج (بدون شل)
# --------------------------------------------------------------------------


def month_end() -> RunResult:
    today = date.today()
    year = today.year + (1 if today.month == 12 else 0)
    month = 1 if today.month == 12 else today.month + 1
    last = date(year, month, 1) - timedelta(days=1)
    return RunResult(True, f"آخر يوم في الشهر: {last.isoformat()}", last.isoformat())


def make_desktop_folder() -> RunResult:
    base = desktop_dir()
    if not os.path.isdir(base):
        return RunResult(False, f"مفيش مجلد سطح مكتب في {base}.")
    name = "مجلد جديد"
    target = os.path.join(base, name)
    counter = 2
    while os.path.exists(target):
        target = os.path.join(base, f"{name} {counter}")
        counter += 1
    try:
        os.makedirs(target)
    except OSError as exc:
        return RunResult(False, f"ما قدرتش أعمل المجلد: {exc}")
    return RunResult(True, f"اتعمل مجلد جديد: {os.path.basename(target)} على سطح المكتب.", target)


def _make_backup(folder: str, label: str) -> RunResult:
    src = os.path.join(HOME, folder)
    if not os.path.isdir(src):
        return RunResult(False, f"مفيش مجلد «{folder}» في مجلد البيت.")
    base = desktop_dir()
    if not os.path.isdir(base):
        return RunResult(False, "مفيش مجلد سطح مكتب عشان أحط النسخة فيه.")
    dest = os.path.join(base, f"{label}-{date.today().isoformat()}.tar.gz")
    tar = resolve("tar")
    if not tar:
        return RunResult(False, "أداة tar مش موجودة على الجهاز.")
    try:
        proc = subprocess.run(
            [tar, "-czf", dest, "-C", HOME, folder],
            capture_output=True, text=True, timeout=1800, env=run_env(),
        )
    except subprocess.TimeoutExpired:
        return RunResult(False, "النسخة الاحتياطية خدت وقت أطول من المسموح واتوقفت.")
    except OSError as exc:
        return RunResult(False, f"ما قدرتش أعمل النسخة: {exc}")
    if proc.returncode != 0:
        return RunResult(False, "النسخة الاحتياطية فشلت.", trim(proc.stderr))
    size = os.path.getsize(dest) if os.path.exists(dest) else 0
    return RunResult(
        True,
        f"اتعملت نسخة احتياطية بحجم {human_size(size)} على سطح المكتب: {os.path.basename(dest)}.",
        dest,
    )


def backup_documents() -> RunResult:
    return _make_backup("Documents", "مستندات")


def backup_desktop() -> RunResult:
    return _make_backup("Desktop", "سطح-المكتب")


def list_backups() -> RunResult:
    base = desktop_dir()
    if not os.path.isdir(base):
        return RunResult(False, "مفيش مجلد سطح مكتب على الجهاز ده.")
    files = []
    try:
        for name in os.listdir(base):
            if name.endswith((".tar.gz", ".tgz", ".zip")):
                path = os.path.join(base, name)
                if os.path.isfile(path):
                    files.append((os.path.getmtime(path), name, os.path.getsize(path)))
    except OSError as exc:
        return RunResult(False, f"ما قدرتش أقرا سطح المكتب: {exc}")
    if not files:
        return RunResult(True, "مفيش نسخ احتياطية على سطح المكتب.")
    files.sort(reverse=True)
    total = sum(f[2] for f in files)
    newest = files[0]
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(newest[0]))
    detail = "\n".join(f"{human_size(s)}  {n}" for _, n, s in files[:20])
    return RunResult(
        True,
        f"فيه {len(files)} نسخة على سطح المكتب، بحجم كلي {human_size(total)}. "
        f"أحدثها {newest[1]} بتاريخ {when}.",
        detail,
    )


_MEDIA_EXT = {
    "images": (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".svg"),
    "audio": (".mp3", ".ogg", ".wav", ".flac", ".m4a", ".opus", ".aac", ".wma"),
    "video": (".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v"),
    "pdf": (".pdf",),
}
_MEDIA_LABEL = {"images": "صور", "audio": "ملفات صوت", "video": "ملفات فيديو", "pdf": "ملفات PDF"}


def media_count(kind: str, folder: str):
    def run() -> RunResult:
        base = os.path.join(HOME, folder)
        if not os.path.isdir(base):
            return RunResult(False, f"مفيش مجلد «{folder}» في مجلد البيت.")
        exts = _MEDIA_EXT[kind]
        count = 0
        total = 0
        biggest = ""
        biggest_size = 0
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                if name.lower().endswith(exts):
                    path = os.path.join(root, name)
                    try:
                        size = os.path.getsize(path)
                    except OSError:
                        continue
                    count += 1
                    total += size
                    if size > biggest_size:
                        biggest_size, biggest = size, name
        label = _MEDIA_LABEL[kind]
        if count == 0:
            return RunResult(True, f"مفيش {label} في مجلد {folder}.")
        summary = f"فيه {count} {label} في مجلد {folder}، بحجم {human_size(total)}."
        if biggest:
            summary += f" أكبرها {biggest} بحجم {human_size(biggest_size)}."
        return RunResult(True, summary)

    return run


def battery_status() -> RunResult:
    base = "/sys/class/power_supply"
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return RunResult(False, "مفيش معلومات بطارية على الجهاز ده.")
    bat = None
    for name in entries:
        if name.upper().startswith("BAT"):
            bat = os.path.join(base, name)
            break
    if bat is None:
        return RunResult(True, "الجهاز ده مفيش فيه بطارية، أو مش بيقراها.")
    try:
        with open(os.path.join(bat, "capacity")) as f:
            capacity = f.read().strip()
        status = ""
        p = os.path.join(bat, "status")
        if os.path.exists(p):
            with open(p) as f:
                status = f.read().strip()
    except OSError as exc:
        return RunResult(False, f"ما قدرتش أقرا البطارية: {exc}")
    table = {
        "Charging": "وبتشحن",
        "Discharging": "وبتفرغ",
        "Full": "ومليانة",
        "Not charging": "ومش بتشحن دلوقتي",
    }
    extra = table.get(status, "")
    return RunResult(True, f"البطارية فيها {capacity}% {extra}.".replace("  ", " "))


def thermal_status() -> RunResult:
    base = "/sys/class/thermal"
    temps = []
    try:
        for name in sorted(os.listdir(base)):
            if not name.startswith("thermal_zone"):
                continue
            p = os.path.join(base, name, "temp")
            try:
                with open(p) as f:
                    value = int(f.read().strip())
            except (OSError, ValueError):
                continue
            if value > 1000:
                value = value / 1000.0
            if 0 < value < 200:
                temps.append(value)
    except OSError:
        return RunResult(False, "مفيش حساسات حرارة متاحة على الجهاز ده.")
    if not temps:
        return RunResult(True, "مفيش حساسات حرارة متاحة على الجهاز ده.")
    return RunResult(True, f"أعلى حرارة دلوقتي {max(temps):.0f} درجة.")


def reboot_required() -> RunResult:
    if os.path.exists("/var/run/reboot-required") or os.path.exists("/run/reboot-required"):
        return RunResult(True, "الجهاز محتاج إعادة تشغيل عشان تحديثات اتثبتت.")
    return RunResult(True, "مفيش حاجة محتاجة إعادة تشغيل دلوقتي.")


def timezone_now() -> RunResult:
    tz = os.environ.get("TZ", "")
    return RunResult(True, "المنطقة الزمنية للتيرمينال: " + (tz or "افتراضي النظام") + ".")

# --------------------------------------------------------------------------
# جدول الأوامر
# --------------------------------------------------------------------------


def A(sec, key, title, purpose, example, argv=None, root=False, confirm=None,
      s=None, timeout=90, runner=None, dir=None, online=False, tolerant=False):
    """سطر واحد لكل أمر: القسم، المفتاح، العنوان، الغرض، المثال، وطريقة التنفيذ.

    لو فيه argv يبقى الأمر بيتنفّذ جوه البرنامج. لو مفيش، يبقى بيتنسخ بس.
    """
    return Action(
        id=f"{sec}-{key}", section=sec, title=title, desc=purpose, command=example,
        example=example, argv=argv, root=root, confirm=confirm, summary=s,
        timeout=timeout, runner=runner, needs_dir=dir, online=online,
        tolerant=tolerant,
    )


_AR_DAYS = {
    "Monday": "الاتنين", "Tuesday": "الثلاثاء", "Wednesday": "الأربع",
    "Thursday": "الخميس", "Friday": "الجمعة", "Saturday": "السبت", "Sunday": "الحد",
}
_AR_MONTHS = {
    "January": "يناير", "February": "فبراير", "March": "مارس", "April": "أبريل",
    "May": "مايو", "June": "يونيو", "July": "يوليو", "August": "أغسطس",
    "September": "سبتمبر", "October": "أكتوبر", "November": "نوفمبر", "December": "ديسمبر",
}


def s_today(rc, out, err):
    if rc != 0:
        return None
    parts = out.strip().split()
    if len(parts) >= 4:
        day = _AR_DAYS.get(parts[0], parts[0])
        month = _AR_MONTHS.get(parts[2], parts[2])
        return f"النهارده {day} {parts[1]} {month} {parts[3]}."
    return s_first(rc, out, err)


ACTIONS: list[Action] = [
    # ============================== ١. معلومات سريعة
    A("info", "os", "إصدار أوبونتو", "اسم وإصدار النظام اللي على الجهاز.",
      "lsb_release -ds", argv=["lsb_release", "-ds"],
      s=s_value("إصدار النظام", lambda o: o.strip() or None)),
    A("info", "kernel", "نسخة النواة", "نسخة نواة لينكس اللي شغالة.",
      "uname -sr", argv=["uname", "-sr"],
      s=s_value("النواة", lambda o: o.strip() or None)),
    A("info", "uname-all", "كل معلومات النظام", "النواة والمعمارية واسم الجهاز في سطر واحد.",
      "uname -a", argv=["uname", "-a"], s=s_first),
    A("info", "hostname", "اسم الجهاز", "الاسم اللي الجهاز معروف بيه على الشبكة.",
      "hostname", argv=["hostname"],
      s=s_value("اسم الجهاز", lambda o: o.strip() or None)),
    A("info", "whoami", "اسم المستخدم", "اسم المستخدم اللي إنت داخل بيه.",
      "whoami", argv=["whoami"], s=s_id),
    A("info", "cores", "عدد أنوية المعالج", "كام نواة في المعالج.",
      "nproc", argv=["nproc"], s=s_value("عدد الأنوية", lambda o: o.strip() or None)),
    A("info", "arch", "نوع المعمارية", "الجهاز 64 بت ولا 32.",
      "arch", argv=["arch"], s=s_value("نوع المعمارية", lambda o: o.strip() or None)),
    A("info", "cpu", "تفاصيل المعالج", "اسم المعالج وعدد الأنوية.",
      "lscpu", argv=["lscpu"], s=s_cpu),
    A("info", "uptime", "مدة التشغيل", "من إمتى الجهاز شغال من غير ما يتقفل.",
      "uptime -p", argv=["uptime", "-p"], s=s_uptime),
    A("info", "desktop", "بيئة سطح المكتب", "اسم بيئة سطح المكتب اللي شغالة.",
      "printenv XDG_CURRENT_DESKTOP", argv=["printenv", "XDG_CURRENT_DESKTOP"],
      s=s_env("سطح المكتب"), tolerant=True),
    A("info", "session", "نوع الجلسة", "الجلسة رسومية ولا من طرفية.",
      "printenv XDG_SESSION_TYPE", argv=["printenv", "XDG_SESSION_TYPE"],
      s=s_env("نوع الجلسة"), tolerant=True),
    A("info", "home-path", "مسار مجلد البيت", "المكان الكامل لمجلدك الأساسي.",
      "printenv HOME", argv=["printenv", "HOME"],
      s=s_value("مجلد البيت", lambda o: o.strip() or None)),
    A("info", "shell", "الشل اللي بتستخدمه", "اسم برنامج الطرفية اللي بيشتغل معاك.",
      "printenv SHELL", argv=["printenv", "SHELL"],
      s=s_env("الشل"), tolerant=True),
    A("info", "locale-all", "لغة النظام", "اللغة والترميز المضبوطين على الجهاز.",
      "locale", argv=["locale"], s=s_first),

    # ============================== ٢. التاريخ والوقت
    A("time", "now", "الساعة والتاريخ", "التاريخ والوقت الحالي على الجهاز.",
      "date '+%Y-%m-%d %H:%M %Z'", argv=["date", "+%Y-%m-%d %H:%M %Z"],
      s=s_value("الساعة دلوقتي", lambda o: o.strip() or None)),
    A("time", "today", "تاريخ النهارده", "إحنا في أنهي يوم وتاريخ كام.",
      "date '+%A %d %B %Y'", argv=["date", "+%A %d %B %Y"], s=s_today),
    A("time", "utc", "الوقت العالمي", "الساعة بتوقيت جرينتش.",
      "date -u '+%H:%M UTC'", argv=["date", "-u", "+%H:%M UTC"],
      s=s_value("التوقيت العالمي", lambda o: o.strip() or None)),
    A("time", "tz", "المنطقة الزمنية", "المنطقة الزمنية المضبوطة على الجهاز.",
      "timedatectl show -p Timezone --value",
      argv=["timedatectl", "show", "-p", "Timezone", "--value"],
      s=s_value("المنطقة الزمنية", lambda o: o.strip() or None), timeout=30),
    A("time", "ntp", "مزامنة الوقت", "الجهاز بيظبط ساعته من الإنترنت ولا لأ.",
      "timedatectl show -p NTP --value", argv=["timedatectl", "show", "-p", "NTP", "--value"],
      s=s_value("مزامنة الوقت",
                lambda o: {"yes": "شغالة", "no": "مقفولة"}.get(o.strip().lower())),
      timeout=30),
    A("time", "clock-state", "حالة الساعة", "ملخص حالة الساعة والمزامنة من النظام.",
      "timedatectl", argv=["timedatectl"], s=s_first, timeout=30),
    A("time", "boot-time", "وقت فتح الجهاز", "الساعة اللي الجهاز فتح فيها.",
      "uptime -s", argv=["uptime", "-s"],
      s=s_value("الجهاز فتح", lambda o: o.strip() or None)),
    A("time", "epoch", "الوقت بالثواني", "عدد الثواني من 1970، بيستخدم في السكربتات.",
      "date +%s", argv=["date", "+%s"],
      s=s_value("الوقت بالثواني", lambda o: o.strip() or None)),
    A("time", "cal", "تقويم الشهر (بالنسخ)", "بيعرض تقويم الشهر الحالي في الطرفية.",
      "cal"),
    A("time", "cal-year", "تقويم السنة (بالنسخ)", "بيعرض تقويم السنة كلها.",
      "cal -y"),
    A("time", "tz-list", "قائمة المناطق الزمنية (بالنسخ)", "كل أسماء المناطق الزمنية اللي النظام يعرفها.",
      "timedatectl list-timezones"),
    A("time", "tz-set", "تغيير المنطقة الزمنية (بالنسخ)",
      "بيتنسخ بس. القاهرة مكتوبة كمثال، بدّلها بمدينتك.", "sudo timedatectl set-timezone Africa/Cairo"),
    A("time", "ntp-on", "تشغيل مزامنة الوقت (بالنسخ)",
      "بيتنسخ بس. بيخلي الجهاز يظبط الوقت من الإنترنت.", "sudo timedatectl set-ntp true"),
    A("time", "date-set", "ظبط الساعة بإيدك (بالنسخ)",
      "بيتنسخ بس. غيّر التاريخ والوقت اللي بين «» الأول.", "sudo date -s \"2026-01-01 12:00\""),
    A("time", "hwclock", "ظبط ساعة العتاد (بالنسخ)",
      "بيتنسخ بس. بيحفظ وقت النظام في ساعة اللوحة عشان يفضل بعد القفل.",
      "sudo hwclock --systohc"),

    # ============================== ٣. الأقراص والمساحة
    A("disks", "df", "مساحة الأقراص", "بيوريك كل قرص وكام فاضي فيه.",
      "df -h", argv=["df", "-h"], s=s_df),
    A("disks", "df-type", "المساحة ونوع الملفات", "نفس المساحة، وكمان نوع نظام الملفات لكل قرص.",
      "df -hT", argv=["df", "-hT"], s=s_df_type),
    A("disks", "lsblk", "الأقراص والبارتيشنات", "بيعرض الأقراص والبارتيشنات اللي على الجهاز.",
      "lsblk", argv=["lsblk"], s=s_lsblk),
    A("disks", "lsblk-f", "نظام الملفات على كل بارتيشن", "بيقولك كل بارتيشن عليه نظام ملفات إيه.",
      "lsblk -f", argv=["lsblk", "-f"], s=s_lines),
    A("disks", "mounts", "المساحات المتوصلة", "كل مساحة متوصلة على الجهاز دلوقتي.",
      "findmnt", argv=["findmnt"], s=s_count("المساحات المتوصلة", "مفيش مساحات متوصلة.")),
    A("disks", "inodes", "استهلاك الأينود", "لو قرص بيقول فاضي وفيه مشكلة، ده بيوضّح عدد الملفات.",
      "df -i", argv=["df", "-i"], s=s_inodes),
    A("disks", "du-home", "أكبر مجلدات في مجلد البيت", "بيحسب حجم كل مجلد جوه مجلد البيت. ممكن ياخد وقت.",
      "du -h --max-depth=1 ~", argv=["du", "-h", "--max-depth=1", HOME],
      s=s_du_top, timeout=300, tolerant=True),
    A("disks", "du-downloads", "حجم مجلد التنزيلات", "بيقولك مجلد التنزيلات واخد مساحة قد إيه.",
      "du -sh ~/Downloads", argv=["du", "-sh", os.path.join(HOME, "Downloads")],
      s=s_du, timeout=300, dir=os.path.join(HOME, "Downloads"), tolerant=True),
    A("disks", "bigfiles", "أكبر 10 ملفات في مجلد البيت",
      "بيدوّر على الملفات الأكبر من 100 ميجا عشان تعرف إيه اللي واخد المساحة.",
      "find ~ -type f -size +100M -printf '%s %p\\n' | sort -rn | head -10",
      argv=["find", HOME, "-type", "f", "-size", "+100M", "-printf", "%s %p\n"],
      s=s_find, timeout=240, tolerant=True),
    A("disks", "trash-size", "حجم سلة المهملات", "بيقولك سلة المهملات واخدة مساحة قد إيه.",
      "du -sh ~/.local/share/Trash",
      argv=["du", "-sh", os.path.join(HOME, ".local", "share", "Trash")],
      s=s_du, timeout=120, dir=os.path.join(HOME, ".local", "share", "Trash"), tolerant=True),
    A("disks", "fdisk", "تقسيم الأقراص كامل (بالنسخ)", "بيتنسخ بس. محتاج صلاحيات مدير.",
      "sudo fdisk -l"),
    A("disks", "smart", "فحص صحة القرص (بالنسخ)",
      "بيتنسخ بس. محتاج حزمة smartmontools، وبيوريك عمر القرص وأخطاءه.",
      "sudo smartctl -a /dev/sda"),
    A("disks", "du-sorted", "أكبر المجلدات مرتّبة (بالنسخ)",
      "بيتنسخ بس. بيرتّب المجلدات من الأكبر للأصغر.", "du -h --max-depth=1 ~ | sort -h"),
    A("disks", "mount-usb", "توصيل فلاشة (بالنسخ)",
      "بيتنسخ بس. بدّل اسم الفلاشة والمكان اللي عايز توصّلها فيه.",
      "sudo mount /dev/sdb1 /media/«اسمك»/USB"),
    A("disks", "umount", "فصل فلاشة بأمان (بالنسخ)",
      "بيتنسخ بس. بيفصل المساحة من غير ما تضيع بيانات.", "sudo umount /media/«اسمك»/USB"),
    A("disks", "fsck", "فحص وإصلاح قرص (بالنسخ)",
      "بيتنسخ بس. بيشتغل على قرص مش متوصل، وخُد نسخة احتياطية الأول.",
      "sudo fsck -f /dev/sdb1"),

    # ============================== ٤. الذاكرة والأداء
    A("memory", "free", "الذاكرة", "كام ذاكرة فاضية وكام مستخدمة.",
      "free -h", argv=["free", "-h"], s=s_free),
    A("memory", "meminfo", "تفاصيل الذاكرة", "الذاكرة الكلية والمتاحة بالتفصيل.",
      "cat /proc/meminfo", argv=["cat", "/proc/meminfo"], s=s_meminfo),
    A("memory", "swap", "السواب", "المساحة البديلة اللي النظام بيستخدمها لما الذاكرة تتملي.",
      "swapon --show", argv=["swapon", "--show"], s=s_swap),
    A("memory", "load", "التحميل على الجهاز", "معدل التحميل دلوقتي وخلال 5 و15 دقيقة.",
      "cat /proc/loadavg", argv=["cat", "/proc/loadavg"], s=s_load),
    A("memory", "top-mem", "أكتر برامج واخدة ذاكرة", "بيعرض البرامج اللي بتاخد أكبر نسبة من الذاكرة.",
      "ps -eo pmem,pcpu,comm --sort=-pmem",
      argv=["ps", "-eo", "pmem,pcpu,comm", "--sort=-pmem"], s=s_ps_mem),
    A("memory", "swappiness", "ميل النظام للسواب", "رقم بيقول النظام بيستخدم السواب قد إيه (من 0 لـ100).",
      "cat /proc/sys/vm/swappiness", argv=["cat", "/proc/sys/vm/swappiness"],
      s=s_value("ميل السواب", lambda o: o.strip() or None)),
    A("memory", "vmstat", "حركة الذاكرة (بالنسخ)",
      "بيتنسخ بس. بيعرض إحصائيات الذاكرة والمعالج كل ثانية.", "vmstat 1 5"),
    A("memory", "drop-cache", "تفضية الكاش (بالنسخ)",
      "بيتنسخ بس. محتاج صلاحيات مدير، وبيبطّأ الجهاز شوية بعدها.",
      "sudo sysctl vm.drop_caches=3"),
    A("memory", "swappiness-set", "تقليل استخدام السواب (بالنسخ)",
      "بيتنسخ بس. بيخلي النظام يفضّل الذاكرة على السواب.", "sudo sysctl vm.swappiness=10"),
    A("memory", "lsof-count", "عدد الملفات المفتوحة (بالنسخ)",
      "بيتنسخ بس. رقم كبير أوي ممكن يعني برنامج بيسرّب ملفات.", "lsof | wc -l"),

    # ============================== ٥. البرامج اللي شغالة
    A("processes", "top-procs", "البرامج اللي بتاخد معالج أكتر",
      "بيعرض أول البرامج اللي بتستهلك المعالج دلوقتي.",
      "ps -eo pcpu,pmem,comm --sort=-pcpu",
      argv=["ps", "-eo", "pcpu,pmem,comm", "--sort=-pcpu"], s=s_ps),
    A("processes", "proc-count", "عدد البرامج الشغالة", "كام برنامج شغال على الجهاز دلوقتي.",
      "ps -e --no-headers", argv=["ps", "-e", "--no-headers"],
      s=s_count("عدد البرامج الشغالة", "مفيش برامج شغالة.")),
    A("processes", "proc-old", "أقدم البرامج شغالة", "البرامج اللي شغالة من أطول وقت.",
      "ps -eo etime,comm --sort=-etime",
      argv=["ps", "-eo", "etime,comm", "--sort=-etime"], s=s_lines),
    A("processes", "my-procs", "برامجك إنت", "البرامج اللي شغالة باسم المستخدم بتاعك.",
      "ps -eo user,pid,comm", argv=["ps", "-eo", "user,pid,comm"], s=s_my_procs),
    A("processes", "pgrep", "تدوّر على برنامج شغال (بالنسخ)",
      "بيتنسخ بس. بدّل «اسم البرنامج» بالاسم اللي بتدوّر عليه.", "pgrep -a «اسم البرنامج»"),
    A("processes", "kill", "تقفل برنامج برقمه (بالنسخ)",
      "بيتنسخ بس. بدّل «رقم العملية» بالرقم اللي شوفته. متأكد إنك عايز تقفله؟",
      "kill «رقم العملية»"),
    A("processes", "pkill", "تقفل برنامج باسمه (بالنسخ)",
      "بيتنسخ بس. بيقفل كل البرامج اللي اسمها زي اللي هتكتبه.", "pkill -f «اسم البرنامج»"),
    A("processes", "killall", "تقفل كل نسخ برنامج (بالنسخ)",
      "بيتنسخ بس. زي pkill بس بالاسم بالظبط من غير أي مطابقة جزئية.",
      "killall «اسم البرنامج»"),
    A("processes", "top", "متابعة البرامج لحظة بلحظة (بالنسخ)",
      "بيتنسخ بس. بيفتح شاشة بتتحدّث لوحدها؛ اقفلها بحرف q.", "top"),
    A("processes", "htop", "متابعة أسهل للبرامج (بالنسخ)",
      "بيتنسخ بس. محتاج يتثبت الأول: sudo apt install htop.", "htop"),
    A("processes", "lsof-file", "مين فاتح الملف ده (بالنسخ)",
      "بيتنسخ بس. بيقولك أنهي برنامج شغال ماسك الملف.",
      "lsof «مسار الملف»"),
    A("processes", "zombie", "البرامج المعلّقة (بالنسخ)",
      "بيتنسخ بس. البرامج اللي خلصت بس لسه مسجّلة عند النظام.", "ps aux | awk '$8 ~ /Z/'"),

    # ============================== ٦. البرامج والتحديثات
    A("apps", "upgradable", "البرامج اللي ليها تحديث",
      "بيقولك إيه البرامج اللي محتاجة تحديث، من غير ما يغيّر حاجة.",
      "apt list --upgradable", argv=["apt", "list", "--upgradable"], timeout=180,
      s=s_upgradable),
    A("apps", "installed-count", "عدد البرامج المثبتة", "كام برنامج متثبت على الجهاز.",
      "dpkg-query -f '.\\n' -W", argv=["dpkg-query", "-f", ".\n", "-W"],
      s=s_count("عدد البرامج المثبتة", "مفيش برامج مثبتة."), timeout=120),
    A("apps", "dpkg-audit", "البرامج اللي فيها مشكلة",
      "بيقولك لو فيه برنامج اتثبت نصّه أو قاعدة البرامج فيها خلل.",
      "dpkg --audit", argv=["dpkg", "--audit"], s=s_dpkg_audit, timeout=120),
    A("apps", "autoremove-sim", "اللي ممكن يتشال من غير ما يتشال",
      "محاكاة بس: بيوريك البرامج الزيادة اللي apt ممكن يشيلها.",
      "apt-get -s autoremove", argv=["apt-get", "-s", "autoremove"], s=s_sim_autoremove,
      timeout=120),
    A("apps", "snap-list", "برامج سناب", "كل برامج سناب المتثبتة على الجهاز.",
      "snap list", argv=["snap", "list"], s=s_snap, timeout=120),
    A("apps", "flatpak-list", "برامج فلاتباك", "كل برامج فلاتباك المتثبتة على الجهاز.",
      "flatpak list", argv=["flatpak", "list"],
      s=s_count("عدد برامج فلاتباك", "مفيش برامج فلاتباك."), timeout=120),
    A("apps", "apt-update", "تحديث قائمة البرامج",
      "بيجيب آخر قائمة بالبرامج من سيرفرات أوبونتو. مش بينزّل تحديثات.",
      "sudo apt update", argv=["apt-get", "update"], root=True, timeout=600,
      confirm="هيحدّث قائمة البرامج من الإنترنت، ومحتاج كلمة سر المدير.",
      s=s_apt_update),
    A("apps", "apt-clean", "تنظيف ملفات التثبيت المؤقتة",
      "بيمسح ملفات التنزيل المؤقتة بتاعة أوبونتو. آمن وبيفضّي مساحة.",
      "sudo apt clean", argv=["apt-get", "clean"], root=True, timeout=180,
      confirm="هيمسح ملفات التثبيت المؤقتة بس. محتاج كلمة سر المدير.",
      s=lambda rc, o, e: "تم مسح ملفات التثبيت المؤقتة." if rc == 0 else None),
    A("apps", "apt-upgrade", "تحديث البرامج المثبتة (بالنسخ)",
      "بيتنسخ بس. الطرفية بتعرضلك قائمة التحديثات وتسألك قبل ما تكمّل.",
      "sudo apt upgrade"),
    A("apps", "apt-full-upgrade", "تحديث كامل مع إزالة الزيادة (بالنسخ)",
      "بيتنسخ بس. زي upgrade بس ممكن يشيل برامج عشان يحدّث الباقي.",
      "sudo apt full-upgrade"),
    A("apps", "apt-autoremove", "إزالة البرامج اللي مش محتاجة (بالنسخ)",
      "بيتنسخ بس. الأمر في الطرفية بيعرضلك اللي هيشيله ويسألك.",
      "sudo apt autoremove"),
    A("apps", "snap-refresh", "تحديث برامج سناب (بالنسخ)",
      "بيتنسخ بس. سناب مش بيعرض اللي هيتغيّر قبل ما يحدّث.", "sudo snap refresh"),
    A("apps", "install", "تثبيت برنامج (بالنسخ)",
      "بيتنسخ بس. بدّل «اسم البرنامج» بالاسم اللي عايزه.", "sudo apt install «اسم البرنامج»"),
    A("apps", "remove", "إزالة برنامج (بالنسخ)",
      "بيتنسخ بس. بدّل «اسم البرنامج» بالاسم اللي عايز تشيله.", "sudo apt remove «اسم البرنامج»"),
    A("apps", "purge", "إزالة برنامج مع إعداداته (بالنسخ)",
      "بيتنسخ بس. بيمسح البرنامج وملفات إعداداته كمان.", "sudo apt purge «اسم البرنامج»"),
    A("apps", "apt-search", "تدوّر على برنامج (بالنسخ)",
      "بيتنسخ بس. بدّل «كلمة البحث» باللي بتدوّر عليه.", "apt search «كلمة البحث»"),
    A("apps", "apt-show", "تفاصيل برنامج (بالنسخ)",
      "بيتنسخ بس. بيوريك وصف البرنامج وحجمه وإصداره.",
      "apt show «اسم البرنامج»"),
    A("apps", "apt-policy", "إصدارات البرنامج المتاحة (بالنسخ)",
      "بيتنسخ بس. بيقولك أنهي إصدار متاح ومن أنهي مصدر.",
      "apt-cache policy «اسم البرنامج»"),
    A("apps", "apt-hold", "تجميد برنامج على إصداره (بالنسخ)",
      "بيتنسخ بس. بيمنع التحديثات إنها تغيّر البرنامج ده.",
      "sudo apt-mark hold «اسم البرنامج»"),
    A("apps", "apt-repo-add", "إضافة مصدر برامج (بالنسخ)",
      "بيتنسخ بس. بدّل الرابط بمصدر موثوق تعرفه.",
      "sudo add-apt-repository «ppa:اسم/المصدر»"),
    A("apps", "apt-repo-remove", "إزالة مصدر برامج (بالنسخ)",
      "بيتنسخ بس. بيشيل المصدر من غير ما يشيل البرامج المثبتة منه.",
      "sudo add-apt-repository --remove «ppa:اسم/المصدر»"),
    A("apps", "apt-fix", "إصلاح تثبيت مكسور (بالنسخ)",
      "بيتنسخ بس. بيحاول يكمّل تثبيت ناقص أو يظبط التبعيات.",
      "sudo apt --fix-broken install"),

    # ============================== ٧. الملفات والمجلدات
    A("files", "ls-home", "محتويات مجلد البيت", "كل الملفات والمجلدات في مجلدك الأساسي، بالمخفي.",
      "ls -la ~", argv=["ls", "-la", HOME], s=s_ls),
    A("files", "ls-downloads", "محتويات التنزيلات", "بيعرض اللي نزّلته في مجلد التنزيلات.",
      "ls -la ~/Downloads", argv=["ls", "-la", os.path.join(HOME, "Downloads")],
      s=s_ls, dir=os.path.join(HOME, "Downloads")),
    A("files", "ls-desktop", "محتويات سطح المكتب", "بيعرض اللي على سطح المكتب.",
      "ls -la ~/Desktop", argv=["ls", "-la", os.path.join(HOME, "Desktop")],
      s=s_ls, dir=os.path.join(HOME, "Desktop")),
    A("files", "ls-documents", "محتويات المستندات", "بيعرض ملفات مجلد المستندات.",
      "ls -la ~/Documents", argv=["ls", "-la", os.path.join(HOME, "Documents")],
      s=s_ls, dir=os.path.join(HOME, "Documents")),
    A("files", "ls-pictures", "محتويات الصور", "بيعرض ملفات مجلد الصور.",
      "ls -la ~/Pictures", argv=["ls", "-la", os.path.join(HOME, "Pictures")],
      s=s_ls, dir=os.path.join(HOME, "Pictures")),
    A("files", "ls-music", "محتويات الموسيقى", "بيعرض ملفات مجلد الموسيقى.",
      "ls -la ~/Music", argv=["ls", "-la", os.path.join(HOME, "Music")],
      s=s_ls, dir=os.path.join(HOME, "Music")),
    A("files", "new-folder", "مجلد جديد على سطح المكتب",
      "بيعمل مجلد فاضي جديد على سطح المكتب باسم «مجلد جديد».",
      "mkdir -p ~/Desktop/«مجلد جديد»", runner=make_desktop_folder),
    A("files", "trash-list", "اللي في سلة المهملات", "كل الملفات اللي في السلة.",
      "ls -la ~/.local/share/Trash/files",
      argv=["ls", "-la", os.path.join(HOME, ".local", "share", "Trash", "files")],
      s=s_ls, dir=os.path.join(HOME, ".local", "share", "Trash", "files")),
    A("files", "trash-empty", "تفضية سلة المهملات (بالنسخ)",
      "بيتنسخ بس. اللي في السلة بيتشال نهائي.", "gio trash --empty"),
    A("files", "rm-file", "حذف ملف (بالنسخ)",
      "بيتنسخ بس. الحذف في التيرمينال نهائي، مفيش سلة مهملات.", "rm «اسم الملف»"),
    A("files", "rm-dir", "حذف مجلد (بالنسخ)",
      "بيتنسخ بس. بيمسح المجلد وكل اللي جواه نهائي.", "rm -r «اسم المجلد»"),
    A("files", "cp", "نسخ ملف (بالنسخ)",
      "بيتنسخ بس. أول مكان للملف الأصلي، والتاني للنسخة.",
      "cp «الملف الأصلي» «مكان النسخة»"),
    A("files", "cp-dir", "نسخ مجلد كامل (بالنسخ)",
      "بيتنسخ بس. بينسخ المجلد وكل اللي جواه.", "cp -r «المجلد» «المكان الجديد»"),
    A("files", "mv", "نقل ملف أو تغيير اسمه (بالنسخ)",
      "بيتنسخ بس. بيغيّر الاسم أو ينقل الملف لمكان تاني.",
      "mv «الاسم القديم» «الاسم الجديد»"),
    A("files", "mkdir", "إنشاء مجلد (بالنسخ)",
      "بيتنسخ بس. بدّل «اسم المجلد» بالاسم اللي عايزه.", "mkdir «اسم المجلد»"),
    A("files", "stat", "تفاصيل ملف (بالنسخ)",
      "بيتنسخ بس. الحجم وتاريخ الإنشاء والتعديل والصلاحيات.", "stat «اسم الملف»"),

    # ============================== ٨. البحث عن الملفات
    A("search", "recent", "الملفات اللي اتغيّرت في آخر يوم",
      "بيوريك الملفات اللي اتعدّلت أو اتضافت في آخر 24 ساعة.",
      "find ~ -type f -mtime -1", argv=["find", HOME, "-type", "f", "-mtime", "-1"],
      s=s_count("الملفات اللي اتغيّرت في آخر يوم", "مفيش ملفات اتغيّرت في آخر يوم."),
      timeout=240, tolerant=True),
    A("search", "empty-dirs", "المجلدات الفاضية",
      "بيدوّر على المجلدات اللي مفيش فيها أي حاجة.",
      "find ~ -type d -empty", argv=["find", HOME, "-type", "d", "-empty"],
      s=s_count("المجلدات الفاضية", "مفيش مجلدات فاضية."), timeout=240, tolerant=True),
    A("search", "home-files", "عدد الملفات في مجلد البيت",
      "كام ملف موجود في أول مستوى من مجلدك.",
      "find ~ -maxdepth 1 -type f", argv=["find", HOME, "-maxdepth", "1", "-type", "f"],
      s=s_count("عدد الملفات في مجلد البيت", "مفيش ملفات في مجلد البيت.")),
    A("search", "find-size", "تدوّر على ملفات بحجم معيّن (بالنسخ)",
      "بيتنسخ بس. +50M معناها أكبر من 50 ميجا.",
      "find ~ -type f -size +50M"),
    A("search", "find-date", "تدوّر على ملفات بتاريخ (بالنسخ)",
      "بيتنسخ بس. +7 معناه أقدم من أسبوع، و-7 معناه أحدث.",
      "find ~ -type f -mtime -7"),
    A("search", "locate", "بحث سريع في قاعدة الملفات (بالنسخ)",
      "بيتنسخ بس. أسرع من find لكن محتاج تحديث القاعدة: sudo updatedb.", "locate «اسم الملف»"),
    A("search", "which", "مكان أداة على الجهاز (بالنسخ)",
      "بيتنسخ بس. بيقولك الأمر ده متثبت فين.", "which «اسم الأمر»"),
    A("search", "whereis", "مكان الأداة وملفات شرحها (بالنسخ)",
      "بيتنسخ بس. بيوريك البرنامج وشرحه وملفات مصدره.", "whereis «اسم الأمر»"),
    A("search", "count-files", "عدد الملفات في مجلد (بالنسخ)",
      "بيتنسخ بس. بيعدّ كل الملفات في المجلد اللي إنت فيه.", "find . -type f | wc -l"),
    A("search", "grep-history", "تدوّر في الأوامر اللي كتبتها (بالنسخ)",
      "بيتنسخ بس. بيدوّر في سجل الطرفية على أمر استخدمته قبل كده.",
      "history | grep «كلمة»"),

    # ============================== ٩. النصوص والملفات
    A("text", "wc-osrelease", "عدد سطور ملف تعريف النظام", "كام سطر في ملف تعريف أوبونتو على الجهاز.",
      "wc -l /etc/os-release", argv=["wc", "-l", "/etc/os-release"],
      s=s_value("عدد سطور ملف التعريف", lambda o: o.split()[0] if o.split() else None)),
    A("text", "cat-osrelease", "بيانات تعريف النظام", "محتوى ملف تعريف أوبونتو اللي على الجهاز.",
      "cat /etc/os-release", argv=["cat", "/etc/os-release"], s=s_osrelease),
    A("text", "ls-etc-hostname", "ملف اسم الجهاز", "محتوى الملف اللي فيه اسم الجهاز.",
      "cat /etc/hostname", argv=["cat", "/etc/hostname"], s=s_first),
    A("text", "cat", "قراءة ملف كامل (بالنسخ)",
      "بيتنسخ بس. بيطبع كل الملف في الطرفية.", "cat «اسم الملف»"),
    A("text", "tail-follow", "متابعة ملف بيتحدّث (بالنسخ)",
      "بيتنسخ بس. بيفضل يعرض السطور الجديدة؛ اقفله بـCtrl+C.", "tail -f «اسم الملف»"),
    A("text", "grep-file", "تدوّر على نص في ملف (بالنسخ)",
      "بيتنسخ بس. بيعرض السطر ورقمه.", "grep -n «النص» «اسم الملف»"),
    A("text", "sort", "ترتيب ملف (بالنسخ)",
      "بيتنسخ بس. بيرتّب سطور الملف أبجديًا.", "sort «اسم الملف»"),
    A("text", "uniq", "إزالة السطور المكرّرة (بالنسخ)",
      "بيتنسخ بس. بيدوّر على السطور المتكررة ويشيلها.", "sort «اسم الملف» | uniq"),
    A("text", "diff", "مقارنة ملفين (بالنسخ)",
      "بيتنسخ بس. بيوريك الفرق بين نسختين من نفس الملف.",
      "diff «الملف الأول» «الملف الثاني»"),
    A("text", "sed", "استبدال نص في ملف (بالنسخ)",
      "بيتنسخ بس. بيستبدل كلمة بكلمة تانية ويحفظ نسخة.", "sed 's/«القديم»/«الجديد»/g' «الملف»"),
    A("text", "nano", "تعديل ملف (بالنسخ)",
      "بيتنسخ بس. محرّر بسيط بالكيبورد؛ الحفظ بـCtrl+O والخروج بـCtrl+X.",
      "nano «اسم الملف»"),
    A("text", "less", "قراءة ملف صفحة صفحة (بالنسخ)",
      "بيتنسخ بس. بيتنقّل بالأسهم، والخروج بحرف q.", "less «اسم الملف»"),

    # ============================== ١٠. الضغط وفك الضغط
    A("archive", "tar-version", "أداة الضغط", "بيتأكد إن أداة tar موجودة ويقول إصدارها.",
      "tar --version", argv=["tar", "--version"], s=s_first),
    A("archive", "tar-create", "ضغط مجلد (بالنسخ)",
      "بيتنسخ بس. بيحوّل المجلد لملف مضغوط واحد.",
      "tar -czf «اسم الأرشيف».tar.gz «اسم المجلد»"),
    A("archive", "tar-extract", "فك ضغط أرشيف (بالنسخ)",
      "بيتنسخ بس. بيفك الأرشيف في المكان اللي إنت فيه.",
      "tar -xzf «اسم الأرشيف».tar.gz"),
    A("archive", "tar-list", "اللي جوه الأرشيف (بالنسخ)",
      "بيتنسخ بس. بيعرض الملفات من غير ما يفك الضغط.",
      "tar -tzf «اسم الأرشيف».tar.gz"),
    A("archive", "tar-to-dir", "فك الضغط في مجلد معيّن (بالنسخ)",
      "بيتنسخ بس. بيفك الأرشيف في مكان تحدده إنت.",
      "tar -xzf «اسم الأرشيف».tar.gz -C «اسم المجلد»"),
    A("archive", "tar-exclude", "ضغط من غير ملفات معيّنة (بالنسخ)",
      "بيتنسخ بس. بيستثني مجلد أو نوع ملفات من الضغط.",
      "tar -czf «اسم الأرشيف».tar.gz --exclude='*.mp4' «اسم المجلد»"),
    A("archive", "gzip", "ضغط ملف واحد (بالنسخ)",
      "بيتنسخ بس. بيضغط ملف واحد ويطلّع جنبه ملف .gz.", "gzip «اسم الملف»"),
    A("archive", "gunzip", "فك ضغط ملف gz (بالنسخ)",
      "بيتنسخ بس. بيرجّع الملف لحالته الأصلية.", "gunzip «اسم الملف».gz"),
    A("archive", "zip-create", "ضغط بصيغة zip (بالنسخ)",
      "بيتنسخ بس. صيغة تفتح على ويندوز كمان.", "zip -r «اسم الأرشيف».zip «اسم المجلد»"),
    A("archive", "zip-extract", "فك ضغط zip (بالنسخ)",
      "بيتنسخ بس. بيفك الأرشيف في المكان اللي إنت فيه.", "unzip «اسم الأرشيف».zip"),
    A("archive", "zip-list", "اللي جوه zip (بالنسخ)",
      "بيتنسخ بس. بيعرض الملفات من غير فك.", "unzip -l «اسم الأرشيف».zip"),
    A("archive", "seven-zip", "ضغط بصيغة 7z (بالنسخ)",
      "بيتنسخ بس. محتاج p7zip-full، وبيضغط أقوى من zip.", "7z a «اسم الأرشيف».7z «اسم المجلد»"),
    A("archive", "test-archive", "فحص أرشيف تالف (بالنسخ)",
      "بيتنسخ بس. بيتأكد إن الأرشيف سليم قبل ما تعتمد عليه.", "gzip -t «اسم الأرشيف».tar.gz"),

    # ============================== ١١. النسخ الاحتياطي
    A("backup", "backup-documents", "نسخة احتياطية من المستندات",
      "بيضغط مجلد المستندات ويحط نسخة على سطح المكتب بتاريخ النهارده.",
      "tar -czf ~/Desktop/مستندات-اليوم.tar.gz -C ~ Documents", runner=backup_documents,
      confirm="هيضغط مجلد المستندات ويحط نسخة على سطح المكتب. ممكن ياخد وقت لو المستندات كبيرة."),
    A("backup", "backup-desktop", "نسخة احتياطية من سطح المكتب",
      "بيضغط كل اللي على سطح المكتب ويحط نسخة عليه بتاريخ النهارده.",
      "tar -czf ~/Desktop/سطح-المكتب-اليوم.tar.gz -C ~ Desktop", runner=backup_desktop,
      confirm="هيضغط مجلد سطح المكتب ويحط نسخة. ممكن ياخد وقت لو الملفات كبيرة."),
    A("backup", "list-backups", "النسخ الاحتياطية الموجودة",
      "بيعرض النسخ اللي على سطح المكتب وحجم كل واحدة.",
      "ls -lh ~/Desktop/*.tar.gz", runner=list_backups),
    A("backup", "backup-home", "نسخة من مجلد البيت كله (بالنسخ)",
      "بيتنسخ بس. ممكن تكون كبيرة أوي؛ خُد بالك من المساحة.",
      "tar -czf ~/Desktop/بيت-$(date +%F).tar.gz -C ~ ."),
    A("backup", "rsync-usb", "نسخة على فلاشة (بالنسخ)",
      "بيتنسخ بس. بيمزامن مجلد مع فلاشة، والمرة الجاية بينقل الجديد بس.",
      "rsync -av --progress ~/Documents /media/«اسمك»/USB/"),
    A("backup", "restore", "استرجاع من نسخة (بالنسخ)",
      "بيتنسخ بس. بيفك النسخة في مجلد البيت. جرّبه في مجلد تجربة الأول.",
      "tar -xzf «اسم الأرشيف».tar.gz -C ~"),
    A("backup", "verify", "التأكد من سلامة النسخة (بالنسخ)",
      "بيتنسخ بس. بيتأكد إن الأرشيف يتفك من غير أخطاء.", "tar -tzf «اسم الأرشيف».tar.gz > /dev/null"),
    A("backup", "sync-two-dirs", "مزامنة مجلدين (بالنسخ)",
      "بيتنسخ بس. بيخلي مجلد نسخة طبق الأصل من التاني.",
      "rsync -av «المجلد الأصلي»/ «مجلد النسخة»/"),
    A("backup", "daily-backup", "نسخة يومية تلقائية (بالنسخ)",
      "بيتنسخ بس. سطر لجدول المهام اليومية؛ عدّله قبل ما تحطه.",
      "crontab -e"),
    A("images", "count", "عدد صورك", "كام صورة في مجلد الصور وحجمها.",
      "find ~/Pictures -type f | wc -l", runner=media_count("images", "Pictures")),
    A("images", "resize", "تصغير صورة (بالنسخ)",
      "بيتنسخ بس. بيصغّر الصورة للنص من مقاسها الأصلي.",
      "convert «الصورة» -resize 50% «صورة-صغيرة».jpg"),
    A("images", "resize-width", "تحديد عرض الصورة (بالنسخ)",
      "بيتنسخ بس. بيخلي عرض الصورة 800 بكسل والطول يتظبط لوحده.",
      "convert «الصورة» -resize 800x «صورة-جديدة».jpg"),
    A("images", "to-jpg", "تحويل صورة لـJPG (بالنسخ)",
      "بيتنسخ بس. مفيد لو الصورة بصيغة مش مدعومة في مكان معيّن.",
      "convert «الصورة».png «الصورة».jpg"),
    A("images", "rotate", "تدوير صورة (بالنسخ)",
      "بيتنسخ بس. بيلف الصورة 90 درجة.", "convert «الصورة» -rotate 90 «صورة-ملفوفة».jpg"),
    A("images", "crop", "قص صورة (بالنسخ)",
      "بيتنسخ بس. بيقص جزء من الصورة بمقاس تحدده.",
      "convert «الصورة» -crop 800x600+0+0 «صورة-مقصوصة».jpg"),
    A("images", "images-to-pdf", "تحويل صور لملف PDF (بالنسخ)",
      "بيتنسخ بس. بيجمع الصور في ملف PDF واحد.",
      "convert «صورة1».jpg «صورة2».jpg «الملف».pdf"),
    A("images", "strip-metadata", "شيل بيانات الصورة المخفية (بالنسخ)",
      "بيتنسخ بس. بيشيل المكان والكاميرا من بيانات الصورة.",
      "convert «الصورة» -strip «صورة-نضيفة».jpg"),
    A("images", "screenshot", "تصوير الشاشة (بالنسخ)",
      "بيتنسخ بس. بيحفظ صورة للشاشة على سطح المكتب.", "gnome-screenshot -f ~/Desktop/شاشة.png"),
    A("images", "exif", "بيانات الكاميرا في الصورة (بالنسخ)",
      "بيتنسخ بس. محتاج exiftool، وبيوريك وقت التصوير والجهاز.",
      "exiftool «اسم الصورة»"),
    A("images", "batch-resize", "تصغير كل الصور في مجلد (بالنسخ)",
      "بيتنسخ بس. بيعمل نسخ مصغّرة لكل الصور، والأصل ما بيتغيّرش.",
      "mogrify -path «مجلد الناتج» -resize 1200x «مجلد الصور»/*.jpg"),

    # ============================== ١٣. الصوتيات
    A("audio", "count", "عدد ملفات الصوت", "كام ملف صوت في مجلد الموسيقى وحجمها.",
      "find ~/Music -type f | wc -l", runner=media_count("audio", "Music")),
    A("audio", "to-mp3", "تحويل لـMP3 (بالنسخ)",
      "بيتنسخ بس. بيحوّل أي ملف صوت لصيغة MP3.",
      "ffmpeg -i «الملف الأصلي» «الملف».mp3"),
    A("audio", "extract-audio", "استخراج الصوت من فيديو (بالنسخ)",
      "بيتنسخ بس. بياخد الصوت بس من ملف فيديو.",
      "ffmpeg -i «الفيديو».mp4 -vn -c:a libmp3lame «الصوت».mp3"),
    A("audio", "louder", "تكبير صوت ملف (بالنسخ)",
      "بيتنسخ بس. بيضاعف مستوى الصوت مرتين.",
      "ffmpeg -i «الملف» -filter:a volume=2.0 «ملف-أعلى».mp3"),
    A("audio", "normalize", "تسوية مستوى الصوت (بالنسخ)",
      "بيتنسخ بس. بيخلي الصوت واضح ومتوازن من غير ما يقطّع.",
      "ffmpeg -i «الملف» -af loudnorm «ملف-متوازن».mp3"),
    A("audio", "trim", "تقطيع مقطع صوت (بالنسخ)",
      "بيتنسخ بس. من الدقيقة الأولى لمدة 30 ثانية.",
      "ffmpeg -ss 00:01:00 -t 30 -i «الملف» «المقطع».mp3"),
    A("audio", "join", "دمج ملفات صوت (بالنسخ)",
      "بيتنسخ بس. محتاج ملف قائمة بالأسماء؛ ابحث عن concat في شرح ffmpeg.",
      "ffmpeg -f concat -i «قائمة».txt -c copy «الناتج».mp3"),
    A("audio", "play", "تشغيل ملف صوت (بالنسخ)",
      "بيتنسخ بس. بيفتح نافذة تشغيل بسيطة.", "ffplay «اسم الملف»"),
    A("audio", "record", "تسجيل من الميكروفون (بالنسخ)",
      "بيتنسخ بس. بيسجّل 30 ثانية؛ اقفل التسجيل بـCtrl+C.",
      "arecord -f cd -t wav «تسجيل».wav"),
    A("video", "count", "عدد ملفات الفيديو", "كام ملف فيديو في مجلد الفيديو وحجمها.",
      "find ~/Videos -type f | wc -l", runner=media_count("video", "Videos")),
    A("video", "compress", "ضغط فيديو (بالنسخ)",
      "بيتنسخ بس. بيصغّر حجم الفيديو مع الحفاظ على جودة مقبولة.",
      "ffmpeg -i «الفيديو» -vcodec libx264 -crf 28 «فيديو-أصغر».mp4"),
    A("video", "trim", "تقطيع فيديو (بالنسخ)",
      "بيتنسخ بس. من الدقيقة الأولى لمدة 30 ثانية.",
      "ffmpeg -ss 00:01:00 -t 30 -i «الفيديو» -c copy «المقطع».mp4"),
    A("video", "extract-audio", "الصوت بس من الفيديو (بالنسخ)",
      "بيتنسخ بس. بيحوّل الفيديو لملف صوت.",
      "ffmpeg -i «الفيديو».mp4 -vn «الصوت».mp3"),
    A("video", "resize", "تصغير مقاس الفيديو (بالنسخ)",
      "بيتنسخ بس. بيعمل الفيديو بعرض 1280 بكسل.",
      "ffmpeg -i «الفيديو» -vf scale=1280:-2 «فيديو-أصغر».mp4"),
    A("video", "to-mp4", "تحويل لـMP4 (بالنسخ)",
      "بيتنسخ بس. صيغة MP4 بتشتغل على أغلب الأجهزة.",
      "ffmpeg -i «الفيديو».mkv -c copy «الفيديو».mp4"),
    A("video", "to-gif", "تحويل لمقطع GIF (بالنسخ)",
      "بيتنسخ بس. مقطع قصير متحرك؛ خلي المدة صغيرة.",
      "ffmpeg -i «الفيديو» -t 5 -vf fps=10 «المقطع».gif"),
    A("video", "rotate", "تدوير فيديو (بالنسخ)",
      "بيتنسخ بس. بيلف الفيديو 90 درجة في اتجاه عقارب الساعة.",
      "ffmpeg -i «الفيديو» -vf transpose=1 «فيديو-ملفوف».mp4"),
    A("video", "frame", "صورة من فيديو (بالنسخ)",
      "بيتنسخ بس. بياخد لقطة ثابتة عند الدقيقة الأولى.",
      "ffmpeg -ss 00:01:00 -i «الفيديو» -frames:v 1 «لقطة».png"),
    A("video", "join", "دمج فيديوهات (بالنسخ)",
      "بيتنسخ بس. محتاج ملف قائمة بالأسماء بنفس المقاس والصيغة.",
      "ffmpeg -f concat -i «قائمة».txt -c copy «الناتج».mp4"),
    A("video", "subtitles", "إضافة ترجمة لفيديو (بالنسخ)",
      "بيتنسخ بس. بيدمج ملف الترجمة جوه الفيديو.",
      "ffmpeg -i «الفيديو».mp4 -vf subtitles=«الترجمة».srt «الناتج».mp4"),

    # ============================== ١٥. ملفات PDF
    A("pdf", "tools", "أدوات PDF متاحة", "بيتأكد إن أدوات قراءة PDF متثبتة ويقول إصدارها.",
      "pdftotext -v", argv=["pdftotext", "-v"], s=s_first),
    A("pdf", "count", "عدد ملفات PDF", "كام ملف PDF في مجلد المستندات وحجمها.",
      "find ~/Documents -name '*.pdf' | wc -l", runner=media_count("pdf", "Documents")),
    A("pdf", "pdf-text", "استخراج نص من PDF (بالنسخ)",
      "بيتنسخ بس. بيحوّل الصفحات لنص تقدر تقرا منه أو تدوّر فيه.",
      "pdftotext «الملف».pdf «الملف».txt"),
    A("pdf", "pdf-merge", "دمج ملفات PDF (بالنسخ)",
      "بيتنسخ بس. بيجمع ملفين في ملف واحد.", "pdfunite «الأول».pdf «التاني».pdf «الناتج».pdf"),
    A("pdf", "pdf-split", "تقسيم PDF (بالنسخ)",
      "بيتنسخ بس. بيطلّع أول 5 صفحات في ملف لوحده.",
      "qpdf «الملف».pdf --pages . 1-5 -- «الناتج».pdf"),
    A("pdf", "pdf-compress", "تصغير حجم PDF (بالنسخ)",
      "بيتنسخ بس. بيقلّل الجودة شوية مقابل حجم أصغر.",
      "gs -sDEVICE=pdfwrite -dPDFSETTINGS=/ebook -o «الناتج».pdf «الأصلي».pdf"),
    A("pdf", "pdf-images", "تحويل صفحات PDF لصور (بالنسخ)",
      "بيتنسخ بس. بيطلّع كل صفحة صورة PNG.",
      "pdftoppm -png «الملف».pdf صفحة"),
    A("pdf", "pdf-rotate", "تدوير صفحات PDF (بالنسخ)",
      "بيتنسخ بس. بيلف كل الصفحات 90 درجة.", "qpdf «الملف».pdf --rotate=90 -- «الناتج».pdf"),
    A("pdf", "pdf-password", "حماية PDF بكلمة سر (بالنسخ)",
      "بيتنسخ بس. بيشفّر الملف بكلمة سر تحطها إنت.",
      "qpdf --encrypt «كلمة السر» «كلمة السر» 256 -- «الأصلي».pdf «المحمي».pdf"),

    # ============================== ١٦. الشبكة والإنترنت
    A("net", "ip", "عنوان الجهاز على الشبكة", "بيعرض كارت الشبكة وعنوانه على الشبكة.",
      "ip -brief address", argv=["ip", "-brief", "address"], s=s_ip),
    A("net", "ping", "اختبار الاتصال بالإنترنت", "بيبعت 4 طلبات لسيرفر 1.1.1.1 ويقولك الاتصال شغال ولا لأ.",
      "ping -c 4 1.1.1.1", argv=["ping", "-c", "4", "1.1.1.1"], timeout=40, s=s_ping,
      online=True),
    A("net", "gateway", "البوابة الافتراضية", "عنوان الراوتر اللي الجهاز متصل بيه.",
      "ip route", argv=["ip", "route"], s=s_route),
    A("net", "dns", "سيرفرات الأسماء", "السيرفرات اللي بتحوّل أسماء المواقع لعناوين.",
      "cat /etc/resolv.conf", argv=["cat", "/etc/resolv.conf"], s=s_resolv),
    A("net", "listen", "المنافذ المفتوحة", "البرامج اللي بتسمع على منافذ في الجهاز.",
      "ss -tuln", argv=["ss", "-tuln"], s=s_count("المنافذ المفتوحة", "مفيش منافذ مفتوحة.")),
    A("net", "established", "الاتصالات الشغالة", "الاتصالات المفتوحة دلوقتي من جهازك.",
      "ss -tun state established", argv=["ss", "-tun", "state", "established"],
      s=s_count("الاتصالات الشغالة", "مفيش اتصالات شغالة.")),
    A("net", "public-ip", "عنوانك على الإنترنت",
      "بيبعت طلب لسيرفر خارجي عشان يعرف عنوانك العام. محتاج إنترنت.",
      "curl -s --max-time 10 https://ifconfig.me",
      argv=["curl", "-s", "--max-time", "10", "https://ifconfig.me"], timeout=30,
      s=s_public_ip, online=True),
    A("net", "ssh", "الاتصال بجهاز تاني (بالنسخ)",
      "بيتنسخ بس. بدّل «المستخدم» و«العنوان» ببيانات الجهاز التاني.",
      "ssh «المستخدم»@«العنوان»"),
    A("net", "scp", "نقل ملف لجهاز تاني (بالنسخ)",
      "بيتنسخ بس. بينسخ ملف من جهازك لجهاز تاني عبر الشبكة.",
      "scp «الملف» «المستخدم»@«العنوان»:«المسار»"),
    A("net", "rsync-remote", "مزامنة مع جهاز تاني (بالنسخ)",
      "بيتنسخ بس. بينقل الجديد بس، وأسرع من النسخ الكامل.",
      "rsync -av «المجلد»/ «المستخدم»@«العنوان»:«المسار»/"),
    A("net", "wget", "تنزيل ملف من رابط (بالنسخ)",
      "بيتنسخ بس. بدّل «الرابط» برابط الملف اللي عايزه.", "wget «الرابط»"),
    A("net", "curl", "تنزيل أو اختبار رابط (بالنسخ)",
      "بيتنسخ بس. بيعرض رد السيرفر أو بينزّل الملف.", "curl -O «الرابط»"),
    A("net", "traceroute", "تتبّع طريق الاتصال (بالنسخ)",
      "بيتنسخ بس. بيوريك كل محطة بتمر بيها حزم البيانات.",
      "traceroute «اسم الموقع»"),
    A("net", "nslookup", "استعلام عن اسم موقع (بالنسخ)",
      "بيتنسخ بس. بيقولك الموقع ده بيتحوّل لأنهي عنوان.", "nslookup «اسم الموقع»"),
    A("net", "speedtest", "قياس سرعة الإنترنت (بالنسخ)",
      "بيتنسخ بس. محتاج يتثبت: sudo apt install speedtest-cli.", "speedtest-cli"),

    # ============================== ١٧. الواي فاي
    A("wifi", "current", "اسم شبكة الواي فاي", "بيقولك إنت متصل بأنهي شبكة واي فاي.",
      "nmcli -t -f ACTIVE,SSID dev wifi",
      argv=["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"], timeout=40, s=s_wifi),
    A("wifi", "status", "حالة الشبكة", "ملخص حالة اتصال الشبكة عند النظام.",
      "nmcli general status", argv=["nmcli", "general", "status"], timeout=40, s=s_first),
    A("wifi", "devices", "كروت الشبكة", "كل كروت الشبكة وحالتها.",
      "nmcli device status", argv=["nmcli", "device", "status"], timeout=40,
      s=s_count("كروت الشبكة", "مفيش كروت شبكة ظاهرة.")),
    A("wifi", "saved", "الشبكات المحفوظة", "الشبكات اللي اتوصلت بيها قبل كده.",
      "nmcli -t -f NAME,TYPE connection show",
      argv=["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"], timeout=40,
      s=s_count("الشبكات المحفوظة", "مفيش شبكات محفوظة.")),
    A("wifi", "nearby", "الشبكات القريبة", "بيعمل بحث عن شبكات الواي فاي حواليك.",
      "nmcli -t -f SSID,SIGNAL,SECURITY dev wifi list",
      argv=["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi", "list"],
      timeout=60, s=s_count("الشبكات القريبة", "مفيش شبكات ظاهرة.")),
    A("wifi", "signal", "قوة الإشارة", "قوة إشارة الشبكة المتوصلة بيها.",
      "nmcli -t -f IN-USE,SIGNAL dev wifi",
      argv=["nmcli", "-t", "-f", "IN-USE,SIGNAL", "dev", "wifi"], timeout=40,
      s=s_lines),
    A("wifi", "off", "إقفال الواي فاي (بالنسخ)",
      "بيتنسخ بس. بيقفل كارت الواي فاي؛ الشبكة السلكية بتفضل شغالة.",
      "nmcli radio wifi off"),
    A("wifi", "on", "تشغيل الواي فاي (بالنسخ)",
      "بيتنسخ بس. بيرجّع كارت الواي فاي يشتغل.", "nmcli radio wifi on"),
    A("wifi", "connect", "الاتصال بشبكة (بالنسخ)",
      "بيتنسخ بس. بيطلب كلمة سر الشبكة لو محتاجة.",
      "nmcli device wifi connect «اسم الشبكة» password «كلمة السر»"),
    A("wifi", "forget", "نسيان شبكة (بالنسخ)",
      "بيتنسخ بس. بيشيل الشبكة المحفوظة من غير ما يمسح أي ملفات.",
      "nmcli connection delete «اسم الشبكة»"),
    A("wifi", "hotspot", "تحويل الجهاز لواي فاي (بالنسخ)",
      "بيتنسخ بس. بيعمل شبكة من جهازك للموبايل.",
      "nmcli device wifi hotspot ssid «اسم الشبكة» password «كلمة السر»"),
    A("wifi", "restart", "إعادة تشغيل الشبكة (بالنسخ)",
      "بيتنسخ بس. بيفصل ويرجّع كارت الواي فاي، مفيد لو الاتصال علّق.",
      "nmcli radio wifi off && nmcli radio wifi on"),

    # ============================== ١٨. البلوتوث
    A("bluetooth", "list", "أجهزة البلوتوث", "الأجهزة اللي البلوتوث شايفها.",
      "bluetoothctl list", argv=["bluetoothctl", "list"], timeout=30,
      s=s_count("أجهزة البلوتوث", "مفيش أجهزة ظاهرة.")),
    A("bluetooth", "show", "حالة البلوتوث", "البلوتوث شغال ولا مقفول.",
      "bluetoothctl show", argv=["bluetoothctl", "show"], timeout=30, s=s_first),
    A("bluetooth", "devices", "الأجهزة المتعرّفة", "الأجهزة اللي اتوصلت بيها قبل كده.",
      "bluetoothctl devices", argv=["bluetoothctl", "devices"], timeout=30,
      s=s_count("الأجهزة المتعرّفة", "مفيش أجهزة متعرّفة.")),
    A("bluetooth", "rfkill", "هل البلوتوث مقفول", "بيقولك لو البلوتوث متوقف بمفتاح أو برمجيًا.",
      "rfkill list bluetooth", argv=["rfkill", "list", "bluetooth"], timeout=30, s=s_first),
    A("bluetooth", "scan", "بحث عن أجهزة (بالنسخ)",
      "بيتنسخ بس. بيفضل يبحث؛ اقفله بالأمر: bluetoothctl scan off.",
      "bluetoothctl scan on"),
    A("bluetooth", "pair", "تعريف جهاز (بالنسخ)",
      "بيتنسخ بس. بدّل العنوان بعنوان الجهاز من قائمة الأجهزة.",
      "bluetoothctl pair «العنوان»"),
    A("bluetooth", "connect", "توصيل جهاز (بالنسخ)",
      "بيتنسخ بس. بيوصّل جهاز متعرّف عليه.", "bluetoothctl connect «العنوان»"),
    A("bluetooth", "disconnect", "فصل جهاز (بالنسخ)",
      "بيتنسخ بس. بيفصل الجهاز من غير ما يشيل التعريف.",
      "bluetoothctl disconnect «العنوان»"),
    A("bluetooth", "remove", "شيل جهاز متعرّف (بالنسخ)",
      "بيتنسخ بس. بيمسح تعريف الجهاز، وهتحتاج تعرّفه من الأول.",
      "bluetoothctl remove «العنوان»"),
    A("bluetooth", "power", "تشغيل البلوتوث (بالنسخ)",
      "بيتنسخ بس. بيشغّل خدمة البلوتوث من جوه bluetoothctl.", "bluetoothctl power on"),

    # ============================== ١٩. الطباعة
    A("printer", "printers", "الطابعات", "كل الطابعات المضبوطة على الجهاز.",
      "lpstat -p", argv=["lpstat", "-p"], timeout=40,
      s=s_count("الطابعات", "مفيش طابعات مضبوطة.")),
    A("printer", "jobs", "طلبات الطباعة", "الطلبات اللي في الطابور دلوقتي.",
      "lpstat -o", argv=["lpstat", "-o"], timeout=40,
      s=s_count("طلبات الطباعة", "مفيش طلبات طباعة.")),
    A("printer", "default", "الطابعة الافتراضية", "الطابعة اللي بتطبع عليها لو مش اخترت.",
      "lpstat -d", argv=["lpstat", "-d"], timeout=40, s=s_first),
    A("printer", "all", "حالة الطباعة كاملة", "ملخص كل الطابعات والطلبات.",
      "lpstat -t", argv=["lpstat", "-t"], timeout=40, s=s_first),
    A("printer", "print", "طباعة ملف (بالنسخ)",
      "بيتنسخ بس. بيطبع الملف على الطابعة الافتراضية.", "lp «اسم الملف»"),
    A("printer", "print-pages", "طباعة صفحات معيّنة (بالنسخ)",
      "بيتنسخ بس. بيطبع من صفحة 1 لـ5 بس.", "lp -o page-ranges=1-5 «الملف».pdf"),
    A("printer", "cancel", "إلغاء طلب طباعة (بالنسخ)",
      "بيتنسخ بس. بدّل «رقم الطلب» بالرقم من قائمة الطلبات.",
      "cancel «رقم الطلب»"),
    A("printer", "cancel-all", "إلغاء كل الطلبات (بالنسخ)",
      "بيتنسخ بس. بيفضّي طابور الطباعة كله.", "cancel -a"),
    A("printer", "enable", "تشغيل طابعة (بالنسخ)",
      "بيتنسخ بس. بيرجّع الطابعة تستقبل طلبات.", "cupsenable «اسم الطابعة»"),
    A("printer", "disable", "إيقاف طابعة (بالنسخ)",
      "بيتنسخ بس. بيوقف الطابعة عن استقبال طلبات جديدة.",
      "cupsdisable «اسم الطابعة»"),
    A("printer", "add", "إضافة طابعة (بالنسخ)",
      "بيتنسخ بس. محتاج بيانات الطابعة من الشبكة.",
      "lpadmin -p «اسم الطابعة» -E -v «العنوان» -m everywhere"),

    # ============================== ٢٠. الشاشة والعرض
    A("display", "xrandr", "دقة الشاشة", "الدقة الحالية والشاشات المتوصلة.",
      "xrandr", argv=["xrandr"], timeout=30, s=s_xrandr),
    A("display", "monitors", "عدد الشاشات", "كام شاشة متوصلة على الجهاز.",
      "xrandr --listmonitors", argv=["xrandr", "--listmonitors"], timeout=30,
      s=s_count("عدد الشاشات", "مفيش شاشات ظاهرة.")),
    A("display", "text-scale", "حجم النص", "مقياس تكبير النص في سطح المكتب.",
      "gsettings get org.gnome.desktop.interface text-scaling-factor",
      argv=["gsettings", "get", "org.gnome.desktop.interface", "text-scaling-factor"],
      timeout=30, s=s_first),
    A("display", "theme", "شكل النظام", "اسم الثيم المستخدم في سطح المكتب.",
      "gsettings get org.gnome.desktop.interface gtk-theme",
      argv=["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"],
      timeout=30, s=s_first),
    A("display", "big-text", "تكبير النص شوية",
      "بيخلّي نص النظام أكبر 1.5 مرة، وبينفع ترجّعه في أي وقت.",
      "gsettings set org.gnome.desktop.interface text-scaling-factor 1.5",
      argv=["gsettings", "set", "org.gnome.desktop.interface", "text-scaling-factor", "1.5"],
      timeout=30, confirm="هيكبّر نص النظام 1.5 مرة. تقدر ترجّعه بأمر «رجّع حجم النص الأصلي».",
      s=lambda rc, o, e: "تم تكبير نص النظام." if rc == 0 else None),
    A("display", "normal-text", "رجّع حجم النص الأصلي",
      "بيرجّع نص النظام لحجمه الطبيعي 1.0.",
      "gsettings set org.gnome.desktop.interface text-scaling-factor 1.0",
      argv=["gsettings", "set", "org.gnome.desktop.interface", "text-scaling-factor", "1.0"],
      timeout=30, confirm="هيرجّع نص النظام لحجمه الأصلي.",
      s=lambda rc, o, e: "تم رجوع نص النظام لحجمه الأصلي." if rc == 0 else None),
    A("display", "resolution", "تغيير الدقة (بالنسخ)",
      "بيتنسخ بس. بدّل «الشاشة» و«الدقة» من قائمة xrandr.",
      "xrandr --output «الشاشة» --mode «الدقة»"),
    A("display", "dimensions", "مقاس الشاشة بالبكسل (بالنسخ)",
      "بيتنسخ بس. المقاس الكامل للشاشة.", "xdpyinfo | grep dimensions"),
    A("display", "brightness", "تغيير سطوع الشاشة (بالنسخ)",
      "بيتنسخ بس. محتاج حزمة brightnessctl.", "brightnessctl set 50%"),
    A("display", "night-light", "الضوء الليلي (بالنسخ)",
      "بيتنسخ بس. بيقلّل الضوء الأزرق بالليل.",
      "gsettings set org.gnome.settings-daemon.plugins.color night-light-enabled true"),
    A("display", "single-display", "شاشة واحدة بس (بالنسخ)",
      "بيتنسخ بس. بيقفل الشاشة التانية ويفضل على الأساسية.",
      "xrandr --output «الشاشة التانية» --off"),

    # ============================== ٢١. الصوت والميكروفون
    A("sound", "info", "نظام الصوت", "نظام الصوت الشغال على الجهاز.",
      "pactl info", argv=["pactl", "info"], timeout=30, s=s_pactl_info),
    A("sound", "sinks", "مخارج الصوت", "كل الأجهزة اللي ممكن يطلع منها الصوت.",
      "pactl list short sinks", argv=["pactl", "list", "short", "sinks"], timeout=30,
      s=s_count("مخارج الصوت", "مفيش مخارج صوت ظاهرة.")),
    A("sound", "sources", "الميكروفونات", "كل أجهزة الإدخال الصوتي.",
      "pactl list short sources", argv=["pactl", "list", "short", "sources"], timeout=30,
      s=s_count("الميكروفونات", "مفيش ميكروفونات ظاهرة.")),
    A("sound", "volume", "مستوى الصوت", "نسبة الصوت الحالية.",
      "pactl get-sink-volume @DEFAULT_SINK@",
      argv=["pactl", "get-sink-volume", "@DEFAULT_SINK@"], timeout=30, s=s_pactl_volume),
    A("sound", "mute-state", "هل الصوت مكتوم", "بيقولك الصوت مكتوم ولا شغال.",
      "pactl get-sink-mute @DEFAULT_SINK@",
      argv=["pactl", "get-sink-mute", "@DEFAULT_SINK@"], timeout=30, s=s_pactl_mute),
    A("sound", "mic-mute", "هل الميكروفون مكتوم", "بيقولك الميكروفون مكتوم ولا شغال.",
      "pactl get-source-mute @DEFAULT_SOURCE@",
      argv=["pactl", "get-source-mute", "@DEFAULT_SOURCE@"], timeout=30, s=s_pactl_mute),
    A("sound", "vol-up", "تعلية الصوت 5%", "بيزوّد مستوى الصوت خطوة صغيرة.",
      "pactl set-sink-volume @DEFAULT_SINK@ +5%",
      argv=["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+5%"], timeout=30,
      s=lambda rc, o, e: "تم تعلية الصوت 5%." if rc == 0 else None),
    A("sound", "vol-down", "توطية الصوت 5%", "بيقلّل مستوى الصوت خطوة صغيرة.",
      "pactl set-sink-volume @DEFAULT_SINK@ -5%",
      argv=["pactl", "set-sink-volume", "@DEFAULT_SINK@", "-5%"], timeout=30,
      s=lambda rc, o, e: "تم توطية الصوت 5%." if rc == 0 else None),
    A("sound", "mute-on", "اكتم الصوت", "بيكتم مخرج الصوت، وممكن ترجّعه في أي وقت.",
      "pactl set-sink-mute @DEFAULT_SINK@ 1",
      argv=["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"], timeout=30,
      s=lambda rc, o, e: "الصوت اتكتم." if rc == 0 else None),
    A("sound", "mute-off", "شغّل الصوت", "بيرجّع الصوت بعد الكتم.",
      "pactl set-sink-mute @DEFAULT_SINK@ 0",
      argv=["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], timeout=30,
      s=lambda rc, o, e: "الصوت رجع شغال." if rc == 0 else None),
    A("sound", "set-volume", "تحديد مستوى صوت معيّن (بالنسخ)",
      "بيتنسخ بس. 50% مكتوبة كمثال.", "pactl set-sink-volume @DEFAULT_SINK@ 50%"),

    # ============================== ٢٢. البطارية والطاقة
    A("power", "battery", "حالة البطارية", "نسبة البطارية وهل بتشحن ولا بتفرغ.",
      "cat /sys/class/power_supply/BAT0/capacity", runner=battery_status),
    A("power", "profile", "وضع الطاقة", "الوضع الحالي: توفير طاقة ولا أداء.",
      "powerprofilesctl get", argv=["powerprofilesctl", "get"], timeout=30, s=s_first),
    A("power", "idle", "وقت السكون", "بعد قد إيه الجهاز بينام لو مش بتستخدمه.",
      "gsettings get org.gnome.settings-daemon.plugins.power sleep-inactive-ac-timeout",
      argv=["gsettings", "get", "org.gnome.settings-daemon.plugins.power",
            "sleep-inactive-ac-timeout"], timeout=30, s=s_first),
    A("power", "upower", "تفاصيل الطاقة (بالنسخ)",
      "بيتنسخ بس. معلومات مفصّلة عن البطارية والشاحن.", "upower -d"),
    A("power", "suspend", "إسبند الجهاز (بالنسخ)",
      "بيتنسخ بس. الجهاز بينام؛ بيرجع بأي زرار. اتأكد إن شغلك محفوظ.",
      "systemctl suspend"),
    A("power", "hibernate", "إسبند كامل للقرص (بالنسخ)",
      "بيتنسخ بس. بيحفظ الجلسة على القرص؛ مش كل الأجهزة بتدعمه.",
      "systemctl hibernate"),
    A("power", "reboot", "إعادة تشغيل (بالنسخ)",
      "بيتنسخ بس. بيقفل كل البرامج ويفتح الجهاز من جديد.", "systemctl reboot"),
    A("power", "poweroff", "إطفاء الجهاز (بالنسخ)",
      "بيتنسخ بس. بيقفل الجهاز خالص.", "systemctl poweroff"),
    A("power", "inhibit", "منع السكون وقت طويل (بالنسخ)",
      "بيتنسخ بس. بيمنع الجهاز ينام لحد ما الأمر يخلص.",
      "systemd-inhibit --what=sleep «الأمر»"),

    # ============================== ٢٣. المستخدمين والجلسات
    A("users", "who", "مين داخل على الجهاز", "الجلسات المفتوحة دلوقتي.",
      "who", argv=["who"], timeout=30, s=s_who),
    A("users", "w", "تفاصيل الجلسات", "مين داخل وبيعمل إيه من إمتى.",
      "w", argv=["w"], timeout=30, s=s_lines),
    A("users", "last", "آخر مرات الدخول", "آخر 10 مرات دخل فيها حد على الجهاز.",
      "last -n 10", argv=["last", "-n", "10"], timeout=30, s=s_last),
    A("users", "id", "هويتك على النظام", "رقم المستخدم والمجموعات اللي إنت فيها.",
      "id", argv=["id"], timeout=30, s=s_id),
    A("users", "groups", "مجموعاتك", "كل المجموعات اللي مستخدمك عضو فيها.",
      "groups", argv=["groups"], timeout=30, s=s_first),
    A("users", "sudo-group", "اللي عندهم صلاحيات مدير", "مين في مجموعة sudo.",
      "getent group sudo", argv=["getent", "group", "sudo"], timeout=30, s=s_sudo_group),
    A("users", "sessions", "جلسات النظام", "كل الجلسات المسجّلة عند النظام.",
      "loginctl list-sessions", argv=["loginctl", "list-sessions"], timeout=30,
      s=s_count("جلسات النظام", "مفيش جلسات ظاهرة.")),
    A("users", "users-list", "كل المستخدمين", "كل حسابات المستخدمين على الجهاز.",
      "getent passwd", argv=["getent", "passwd"], timeout=30,
      s=s_count("عدد المستخدمين", "مفيش مستخدمين ظاهرين.")),
    A("users", "add", "إضافة مستخدم (بالنسخ)",
      "بيتنسخ بس. بيطلب كلمة سر وبيانات المستخدم الجديد.", "sudo adduser «اسم المستخدم»"),
    A("users", "delete", "حذف مستخدم (بالنسخ)",
      "بيتنسخ بس. بيمسح الحساب؛ ملفاته بتفضل إلا لو طلبت مسحها.",
      "sudo deluser «اسم المستخدم»"),
    A("users", "password", "تغيير كلمة السر (بالنسخ)",
      "بيتنسخ بس. بيسألك كلمة السر القديمة والجديدة من غير ما تظهر.",
      "passwd"),
    A("users", "lock", "قفل حساب (بالنسخ)",
      "بيتنسخ بس. بيمنع الدخول بالحساب من غير ما يمسحه.", "sudo passwd -l «اسم المستخدم»"),
    A("users", "unlock", "فتح حساب مقفول (بالنسخ)",
      "بيتنسخ بس. بيرجّع الحساب يشتغل.", "sudo passwd -u «اسم المستخدم»"),
    A("users", "sudo-check", "صلاحيات مستخدم (بالنسخ)",
      "بيتنسخ بس. بيوريك المستخدم ده مسموح له يعمل إيه بالمدير.",
      "sudo -l -U «اسم المستخدم»"),

    # ============================== ٢٤. الصلاحيات
    A("perms", "ls-home-perm", "صلاحيات مجلد البيت", "مين مالك مجلدك ومين يقدر يقراه.",
      "ls -ld ~", argv=["ls", "-ld", HOME], timeout=30, s=s_first),
    A("perms", "world-writable", "ملفات أي حد يقدر يعدّلها",
      "بيدوّر في مجلدك على ملفات مفتوحة للكل للتعديل.",
      "find ~ -maxdepth 3 -type f -perm -o+w",
      argv=["find", HOME, "-maxdepth", "3", "-type", "f", "-perm", "-o+w"],
      s=s_world_writable, timeout=180, tolerant=True),
    A("perms", "ls-l", "صلاحيات ملف في قائمة (بالنسخ)",
      "بيتنسخ بس. أول حروف السطر بتقول مين يقرا ويكتب.", "ls -l «اسم الملف»"),
    A("perms", "chmod-644", "خلي الملف للقراءة بس (بالنسخ)",
      "بيتنسخ بس. المالك يقرا ويكتب، والباقي يقرا بس.",
      "chmod 644 «اسم الملف»"),
    A("perms", "chmod-x", "خلي الملف يتنفّذ (بالنسخ)",
      "بيتنسخ بس. بيدي الملف صلاحية إنه يتشغّل كبرنامج.", "chmod +x «اسم الملف»"),
    A("perms", "chown", "تغيير مالك ملف (بالنسخ)",
      "بيتنسخ بس. محتاج صلاحيات مدير.", "sudo chown «المستخدم»:«المجموعة» «الملف»"),
    A("perms", "chgrp", "تغيير مجموعة ملف (بالنسخ)",
      "بيتنسخ بس. بيحوّل الملف لمجموعة تانية.", "sudo chgrp «المجموعة» «الملف»"),
    A("perms", "namei", "مسار الملف وصلاحيات كل مجلد (بالنسخ)",
      "بيتنسخ بس. بيوريك كل خطوة في المسار وصلاحيتها.",
      "namei -l «المسار»"),
    A("perms", "getfacl", "صلاحيات متقدمة (بالنسخ)",
      "بيتنسخ بس. بيعرض صلاحيات إضافية لمستخدمين معيّنين.", "getfacl «اسم الملف»"),
    A("perms", "setfacl", "إضافة صلاحية لمستخدم معيّن (بالنسخ)",
      "بيتنسخ بس. بيدي مستخدم قراءة ملف من غير ما تغيّر مالكه.",
      "setfacl -m u:«المستخدم»:r «اسم الملف»"),

    # ============================== ٢٥. الأمان
    A("security", "ufw-state", "جدار الحماية شغال؟", "بيقولك جدار الحماية ufw شغال ولا لأ.",
      "systemctl is-active ufw", argv=["systemctl", "is-active", "ufw"], timeout=30,
      s=s_service_state("جدار الحماية")),
    A("security", "apparmor-state", "حماية البرامج (AppArmor)", "نظام حماية البرامج شغال ولا لأ.",
      "systemctl is-active apparmor", argv=["systemctl", "is-active", "apparmor"],
      timeout=30, s=s_service_state("حماية البرامج")),
    A("security", "auto-upgrades", "التحديثات التلقائية", "هل التحديثات الأمنية بتتثبت لوحدها.",
      "cat /etc/apt/apt.conf.d/20auto-upgrades",
      argv=["cat", "/etc/apt/apt.conf.d/20auto-upgrades"], timeout=30, s=s_first),
    A("security", "reboot-needed", "الجهاز محتاج إعادة تشغيل؟",
      "بيقولك لو فيه تحديثات محتاجة إعادة تشغيل عشان تكمّل.",
      "ls /var/run/reboot-required", runner=reboot_required),
    A("security", "ports", "المنافذ المفتوحة بالتفصيل (بالنسخ)",
      "بيتنسخ بس. بيوريك البرنامج المسؤول عن كل منفذ؛ محتاج صلاحيات مدير.",
      "sudo ss -tulpn"),
    A("security", "ufw-status", "تفاصيل جدار الحماية (بالنسخ)",
      "بيتنسخ بس. القواعد المسموحة والممنوعة.", "sudo ufw status verbose"),
    A("security", "ufw-enable", "تشغيل جدار الحماية (بالنسخ)",
      "بيتنسخ بس. اتأكد إنك مش هتقفل اتصال محتاجه قبل ما تشغّله.",
      "sudo ufw enable"),
    A("security", "ufw-ssh", "السماح بالاتصال بالجهاز (بالنسخ)",
      "بيتنسخ بس. بيفتح منفذ SSH لو محتاج تدخل على الجهاز من بعيد.",
      "sudo ufw allow ssh"),
    A("security", "lastb", "محاولات الدخول الفاشلة (بالنسخ)",
      "بيتنسخ بس. محتاج صلاحيات مدير.", "sudo lastb"),
    A("security", "unattended", "تثبيت التحديثات التلقائي (بالنسخ)",
      "بيتنسخ بس. بيثبت حزمة التحديثات التلقائية.", "sudo apt install unattended-upgrades"),
    A("security", "perms-check", "ملفات مفتوحة للكل في النظام (بالنسخ)",
      "بيتنسخ بس. بيدوّر على ملفات إعدادات مفتوحة للكتابة للكل.",
      "sudo find /etc -type f -perm -o+w"),

    # ============================== ٢٦. خدمات النظام
    A("services", "failed", "الخدمات اللي وقفت", "خدمات النظام اللي فشلت في التشغيل.",
      "systemctl --failed --no-legend --plain",
      argv=["systemctl", "--failed", "--no-legend", "--plain"], timeout=60, s=s_failed),
    A("services", "running", "الخدمات الشغالة", "كام خدمة شغالة دلوقتي.",
      "systemctl list-units --type=service --state=running --no-legend --plain",
      argv=["systemctl", "list-units", "--type=service", "--state=running",
            "--no-legend", "--plain"], timeout=60,
      s=s_count("الخدمات الشغالة", "مفيش خدمات شغالة ظاهرة.")),
    A("services", "enabled", "الخدمات اللي بتشتغل مع الجهاز", "الخدمات المفعّلة عند بدء التشغيل.",
      "systemctl list-unit-files --state=enabled --no-legend",
      argv=["systemctl", "list-unit-files", "--state=enabled", "--no-legend"],
      timeout=60, s=s_count("الخدمات المفعّلة", "مفيش خدمات مفعّلة.")),
    A("services", "timers", "المهام المجدولة", "المهام اللي النظام بيشغّلها في أوقات محددة.",
      "systemctl list-timers --no-legend", argv=["systemctl", "list-timers", "--no-legend"],
      timeout=60, s=s_count("المهام المجدولة", "مفيش مهام مجدولة.")),
    A("services", "state", "حالة النظام", "هل النظام شغال تمام ولا فيه مشكلة.",
      "systemctl is-system-running", argv=["systemctl", "is-system-running"],
      timeout=30, s=s_system_state),
    A("services", "user-services", "خدمات المستخدم", "الخدمات اللي شغالة باسمك إنت.",
      "systemctl --user list-units --type=service --no-legend",
      argv=["systemctl", "--user", "list-units", "--type=service", "--no-legend"],
      timeout=60, s=s_count("خدمات المستخدم", "مفيش خدمات مستخدم ظاهرة.")),
    A("services", "restart", "إعادة تشغيل خدمة (بالنسخ)",
      "بيتنسخ بس. بدّل «اسم الخدمة» من قائمة الخدمات.",
      "sudo systemctl restart «اسم الخدمة»"),
    A("services", "stop", "إيقاف خدمة (بالنسخ)",
      "بيتنسخ بس. بيوقف الخدمة لحد ما تشغّلها تاني.", "sudo systemctl stop «اسم الخدمة»"),
    A("services", "start", "تشغيل خدمة (بالنسخ)",
      "بيتنسخ بس. بيشغّل خدمة متوقفة.", "sudo systemctl start «اسم الخدمة»"),
    A("services", "enable", "تفعيل خدمة مع بدء التشغيل (بالنسخ)",
      "بيتنسخ بس. بتشتغل لوحدها كل مرة الجهاز يفتح.",
      "sudo systemctl enable «اسم الخدمة»"),
    A("services", "disable", "إلغاء تفعيل خدمة (بالنسخ)",
      "بيتنسخ بس. بتمنعها تشتغل مع بدء التشغيل.", "sudo systemctl disable «اسم الخدمة»"),
    A("services", "status", "حالة خدمة (بالنسخ)",
      "بيتنسخ بس. آخر رسائل الخدمة وحالتها.", "systemctl status «اسم الخدمة»"),
    A("services", "daemon-reload", "إعادة قراءة ملفات الخدمات (بالنسخ)",
      "بيتنسخ بس. بعد تعديل ملف خدمة، لازم تعمل ده.", "sudo systemctl daemon-reload"),

    # ============================== ٢٧. سجل النظام
    A("logs", "journal", "آخر أخطاء النظام", "آخر 20 سطر أخطاء من سجل النظام.",
      "journalctl -b -p err -n 20 --no-pager",
      argv=["journalctl", "-b", "-p", "err", "-n", "20", "--no-pager"],
      timeout=60, s=s_journal),
    A("logs", "usage", "حجم سجل النظام", "السجل واخد مساحة قد إيه.",
      "journalctl --disk-usage", argv=["journalctl", "--disk-usage"], timeout=60,
      s=s_first),
    A("logs", "dmesg", "أخطاء العتاد", "رسائل النواة عن الأخطاء والمشاكل.",
      "dmesg --level=err", argv=["dmesg", "--level=err"], timeout=60,
      s=s_count("رسائل أخطاء العتاد", "مفيش أخطاء عتاد مسجّلة.")),
    A("logs", "last-boot", "آخر رسائل التشغيل", "آخر 15 سطر من سجل التشغيل الحالي.",
      "journalctl -b -n 15 --no-pager", argv=["journalctl", "-b", "-n", "15", "--no-pager"],
      timeout=60, s=s_lines),
    A("logs", "log-size", "حجم مجلد السجلات", "مجلد سجلات النظام واخد مساحة قد إيه.",
      "du -sh /var/log", argv=["du", "-sh", "/var/log"], timeout=120, s=s_du, tolerant=True),
    A("logs", "today", "سجل النهارده (بالنسخ)",
      "بيتنسخ بس. كل رسائل النظام من بداية اليوم.", "journalctl --since today"),
    A("logs", "unit-log", "سجل خدمة معيّنة (بالنسخ)",
      "بيتنسخ بس. رسائل خدمة واحدة بس.", "journalctl -u «اسم الخدمة» -n 50"),
    A("logs", "follow", "متابعة السجل لحظة بلحظة (بالنسخ)",
      "بيتنسخ بس. بيفضل يعرض الجديد؛ اقفله بـCtrl+C.", "journalctl -f"),
    A("logs", "vacuum", "تقليم السجل القديم (بالنسخ)",
      "بيتنسخ بس. بيمسح السجلات الأقدم من أسبوع ويفضّي مساحة.",
      "sudo journalctl --vacuum-time=7d"),
    A("logs", "dpkg-log", "سجل تثبيت البرامج (بالنسخ)",
      "بيتنسخ بس. كل حاجة اتثبتت أو اتشالت.", "tail -n 50 /var/log/dpkg.log"),
    A("logs", "auth-log", "سجل الدخول (بالنسخ)",
      "بيتنسخ بس. محاولات الدخول للنظام؛ محتاج صلاحيات مدير.",
      "sudo tail -n 50 /var/log/auth.log"),

    # ============================== ٢٨. بدء التشغيل والنواة
    A("boot", "boot-time", "وقت الإقلاع", "الجهاز بياخد وقت قد إيه عشان يفتح.",
      "systemd-analyze", argv=["systemd-analyze"], timeout=30, s=s_boot_time),
    A("boot", "blame", "أبطأ خدمات في الإقلاع", "الخدمات اللي بتطوّل وقت فتح الجهاز.",
      "systemd-analyze blame", argv=["systemd-analyze", "blame"], timeout=30, s=s_blame),
    A("boot", "cmdline", "إعدادات النواة", "الخيارات اللي النواة بتبدأ بيها.",
      "cat /proc/cmdline", argv=["cat", "/proc/cmdline"], timeout=30,
      s=s_value("خيارات النواة", lambda o: clip(o.strip(), 80) or None)),
    A("boot", "default-target", "وضع بدء التشغيل", "الجهاز بيفتح على الواجهة الرسومية ولا نص.",
      "systemctl get-default", argv=["systemctl", "get-default"], timeout=30,
      s=s_first),
    A("boot", "boot-files", "ملفات الإقلاع", "الملفات اللي في مجلد الإقلاع.",
      "ls /boot", argv=["ls", "/boot"], timeout=30,
      s=s_count("ملفات الإقلاع", "مفيش ملفات إقلاع ظاهرة.")),
    A("boot", "update-grub", "تحديث إعدادات الإقلاع (بالنسخ)",
      "بيتنسخ بس. بعد تعديل إعدادات الإقلاع لازم تعمل ده.",
      "sudo update-grub"),
    A("boot", "grub-edit", "تعديل إعدادات الإقلاع (بالنسخ)",
      "بيتنسخ بس. خد نسخة من الملف قبل التعديل.", "sudo nano /etc/default/grub"),
    A("boot", "last-reboot", "آخر إعادة تشغيل (بالنسخ)",
      "بيتنسخ بس. سجل مرات إعادة التشغيل.", "last reboot"),
    A("boot", "kernels", "الأنوية المثبتة (بالنسخ)",
      "بيتنسخ بس. كل نسخ النواة الموجودة على الجهاز.",
      "dpkg --list 'linux-image*'"),

    # ============================== ٢٩. العتاد والحرارة
    A("hardware", "pci", "كروت الجهاز", "كل الكروت المتوصلة على اللوحة.",
      "lspci", argv=["lspci"], timeout=30,
      s=s_count("كروت الجهاز", "مفيش كروت ظاهرة.")),
    A("hardware", "usb", "أجهزة USB", "كل الأجهزة المتوصلة بمنفذ USB.",
      "lsusb", argv=["lsusb"], timeout=30,
      s=s_count("أجهزة USB", "مفيش أجهزة USB ظاهرة.")),
    A("hardware", "sensors", "حرارة الجهاز", "قراءات حساسات الحرارة والمراوح.",
      "sensors", argv=["sensors"], timeout=30, s=s_sensors),
    A("hardware", "cpu-freq", "تردد المعالج (بالنسخ)",
      "بيتنسخ بس. سرعة المعالج الحالية.", "lscpu | grep MHz"),
    A("hardware", "lshw", "معلومات العتاد الكاملة (بالنسخ)",
      "بيتنسخ بس. محتاج صلاحيات مدير وحزمة lshw.", "sudo lshw -short"),
    A("hardware", "dmi", "موديل الجهاز (بالنسخ)",
      "بيتنسخ بس. الشركة والموديل من الـBIOS.", "sudo dmidecode -t system"),
    A("hardware", "vga", "كارت الشاشة (بالنسخ)",
      "بيتنسخ بس. نوع كارت الرسوميات.", "lspci | grep -i vga"),
    A("hardware", "disk-health", "صحة القرص (بالنسخ)",
      "بيتنسخ بس. محتاج smartmontools.", "sudo smartctl -H /dev/sda"),

    # ============================== ٣٠. أوركا قارئ الشاشة
    # الخيارات هنا مأخوذة من دليل أوركا الرسمي (man orca) على أوبونتو.
    # كل أوامر القسم ده للنسخ بس، لأن أوركا مش متاح للتجربة على جهاز الإعداد،
    # وأي أمر بيوقف القراءة لازم يعدّي على إيدك إنت.
    A("orca", "orca-start", "تشغيل أوركا (بالنسخ)",
      "بيشغّل قارئ الشاشة لو مش شغال. لو شغال بالفعل، أوركا ما بيفتحش نسخة تانية لوحده.",
      "orca"),
    A("orca", "orca-settings", "فتح إعدادات أوركا (بالنسخ)",
      "بيشغّل أوركا مع نافذة الإعدادات عشان تظبط الصوت والتفاصيل.",
      "orca -s"),
    A("orca", "orca-restart", "إعادة تشغيل أوركا (بالنسخ - بحرص)",
      "بيقفل النسخة الشغالة ويفتح واحدة جديدة، وده خيار موثّق في دليل أوركا اسمه --replace، "
      "وشغّال مع أي سطح مكتب. لو القراءة وقفت بعده، شغّل أوركا من قايمة التطبيقات "
      "أو من إعدادات إمكانية الوصول في سطح مكتبك.",
      "orca --replace"),
    A("orca", "orca-off", "إيقاف قارئ الشاشة من إعدادات GNOME (بالنسخ - بحرص)",
      "ده مفتاح GNOME تحديدًا، ومعمول للنسخ بس. لو سطح مكتبك مش GNOME، اقفله من إعدادات "
      "إمكانية الوصول في سطح مكتبك بدل الأمر ده. للرجوع: أمر «تشغيل قارئ الشاشة من إعدادات GNOME» "
      "تحت، أو مفتاح قارئ الشاشة في سطح المكتب. دليل أوركا نفسه ما فيهوش خيار إيقاف.",
      "gsettings set org.gnome.desktop.a11y.applications screen-reader-enabled false"),
    A("orca", "orca-on", "تشغيل قارئ الشاشة من إعدادات GNOME (بالنسخ)",
      "ده مفتاح GNOME، وبيرجّع قارئ الشاشة يشتغل لو قفلته من نفس الإعداد. "
      "لو سطح مكتبك مش GNOME، شغّله من إعدادات إمكانية الوصول فيه.",
      "gsettings set org.gnome.desktop.a11y.applications screen-reader-enabled true"),
    A("orca", "orca-help", "مساعدة أوركا (بالنسخ)", "قائمة خيارات أوركا الرسمية.",
      "orca --help"),
    A("orca", "orca-apps", "البرامج اللي أوركا شايفها (بالنسخ)",
      "بيتحقق إن أوركا شايف البرامج المفتوحة؛ مفيد لو قارئ الشاشة مش بيقرا برنامج.",
      "orca -l"),
    A("orca", "orca-speech", "تشغيل الكلام بس (بالنسخ)",
      "بيشغّل أوركا بالكلام من غير برايل.", "orca -e speech"),
    A("orca", "orca-braille", "تشغيل البرايل بس (بالنسخ)",
      "بيشغّل أوركا بسطر البرايل من غير كلام.", "orca -e braille"),
    A("orca", "orca-no-braille", "تشغيل من غير برايل (بالنسخ)",
      "بيشغّل أوركا ويقفل البرايل لو كان شغال.", "orca -d braille"),
    A("orca", "orca-debug", "سجل تصحيح أوركا (بالنسخ)",
      "بيشغّل أوركا ويكتب سجل مفصّل في مجلدك، مفيد لو فيه مشكلة.",
      "orca --debug"),
    A("orca", "orca-alt-prefs", "أوركا بإعدادات تجربة (بالنسخ)",
      "بيشغّل أوركا بمجلد إعدادات تاني عشان تجرّب من غير ما تغيّر إعداداتك.",
      "orca -u ~/orca-تجربة"),
    A("orca", "orca-prefs-dir", "مجلد إعدادات أوركا",
      "بيعرض ملفات إعدادات أوركا عندك.",
      "ls -la ~/.local/share/orca",
      argv=["ls", "-la", os.path.join(HOME, ".local", "share", "orca")], timeout=30,
      s=s_ls, dir=os.path.join(HOME, ".local", "share", "orca")),
    A("orca", "orca-prefs-size", "حجم إعدادات أوركا", "إعدادات أوركا واخدة مساحة قد إيه.",
      "du -sh ~/.local/share/orca",
      argv=["du", "-sh", os.path.join(HOME, ".local", "share", "orca")], timeout=60,
      s=s_du, dir=os.path.join(HOME, ".local", "share", "orca")),
    A("orca", "key-where", "مفتاح «فين أنا» (بالنسخ)",
      "بيقرا اسم النافذة والعنصر اللي عليه الفوكس. في التخطيط المكتبي Insert+Enter، "
      "وفي المحمول CapsLock+Enter.",
      "Insert+Enter"),
    A("orca", "key-learn", "وضع التعلّم (بالنسخ)",
      "بيعرّفك مفاتيح أوركا واحدة واحدة من غير ما تنفّذها. الخروج بـEscape.",
      "Insert+H"),
    A("orca", "key-say-all", "قراءة الكل (بالنسخ)",
      "بيقرا من مكان المؤشر لآخر المستند.", "Numpad+Plus"),
    A("orca", "key-line", "قراءة السطر الحالي (بالنسخ)", "بيقرا السطر اللي عليه المؤشر.",
      "Numpad+8"),
    A("orca", "key-word", "قراءة الكلمة الحالية (بالنسخ)", "بيقرا الكلمة اللي عليها المؤشر.",
      "Numpad+5"),
    A("orca", "key-config", "قائمة إعدادات أوركا (بالنسخ)",
      "بيفتح إعدادات أوركا من غير ما تسيب البرنامج اللي إنت فيه.", "Insert+Space"),
    A("orca", "key-reload", "إعادة تحميل إعدادات أوركا (بالنسخ)",
      "بيقرا إعداداتك من جديد لو غيّرتها من برّه.", "Insert+Ctrl+Space"),
    A("orca", "key-speech-toggle", "كتم كلام أوركا وترجيعه (بالنسخ - بحرص)",
      "ده مفتاح تبديل: كل ضغطة بتقلب الكلام. لو الكلام وقف، نفس المفتاح بيرجّعه.",
      "Insert+S"),

    # ============================== ٣١. مساعدة وتعلّم
    A("help", "man", "شرح أمر بالكامل (بالنسخ)",
      "بيتنسخ بس. بيفتح دليل الأمر؛ الخروج بحرف q.", "man «اسم الأمر»"),
    A("help", "apropos", "تدوّر على أمر بكلمة (بالنسخ)",
      "بيتنسخ بس. بيدوّر في شرح الأوامر عن كلمة معيّنة.", "apropos «كلمة»"),
    A("help", "whatis", "تعريف سريع بأمر (بالنسخ)",
      "بيتنسخ بس. سطر واحد بيقول الأمر بيعمل إيه.", "whatis «اسم الأمر»"),
    A("help", "help-flag", "مساعدة مختصرة لأمر (بالنسخ)",
      "بيتنسخ بس. أغلب الأوامر بتقبل --help وبتعرض الخيارات بسرعة.",
      "«اسم الأمر» --help"),
    A("help", "info", "دليل تفصيلي لأمر (بالنسخ)",
      "بيتنسخ بس. زي man بس بشكل صفحات.", "info «اسم الأمر»"),
    A("help", "history", "آخر الأوامر اللي كتبتها (بالنسخ)",
      "بيتنسخ بس. سجل الطرفية.", "history | tail -20"),
    A("help", "alias", "الأسماء المختصرة (بالنسخ)",
      "بيتنسخ بس. الاختصارات المضبوطة في الطرفية.", "alias"),
    A("help", "type", "نوع الأمر (بالنسخ)",
      "بيتنسخ بس. بيقولك الأمر ده برنامج ولا وظيفة جوه الشل.",
      "type «اسم الأمر»"),
    A("help", "source", "إعادة تحميل إعدادات الشل (بالنسخ)",
      "بيتنسخ بس. بعد تعديل ملف الإعدادات.", "source ~/.bashrc"),
    A("help", "edit-bashrc", "تعديل إعدادات الشل (بالنسخ)",
      "بيتنسخ بس. خد نسخة من الملف قبل التعديل.", "nano ~/.bashrc"),
    A("help", "local-bin", "أوامرك الخاصة", "الأوامر اللي حطيتها في مجلدك الخاص.",
      "ls ~/.local/bin", argv=["ls", os.path.join(HOME, ".local", "bin")], timeout=30,
      s=s_ls, dir=os.path.join(HOME, ".local", "bin")),
]


def T(sec, key, title, purpose, tpl, example=None):
    """أمر بمدخل: بيسأل على قيمة متحقّقة، وبعدها ينفّذ ويعرض النتيجة."""
    ex = example or tpl.example
    return Action(
        id=f"{sec}-{key}", section=sec, title=title, desc=purpose, command=ex,
        example=ex, template=tpl,
    )


_SUMS = {
    "auto": s_auto,
    "journal_auto": s_journal_auto,
    "auto1": s_auto_first,
    "lines": s_lines,
    "first": s_first,
    "df": s_df,
    "free": s_free,
    "ls": s_ls,
    "du": s_du,
    "ip": s_ip,
    "uptime": s_uptime,
    "meminfo": s_meminfo,
    "swap": s_swap,
    "load": s_load,
    "inodes": s_inodes,
    "upgradable": s_upgradable,
    "apt_update": s_apt_update,
    "snap": s_snap,
    "dpkg_audit": s_dpkg_audit,
    "sim_autoremove": s_sim_autoremove,
    "security_updates": s_security_updates,
    "ping": s_ping,
    "wifi": s_wifi,
    "route": s_route,
    "resolv": s_resolv,
    "lsblk": s_lsblk,
    "ps": s_ps,
    "ps_mem": s_ps_mem,
    "my_procs": s_my_procs,
    "failed": s_failed,
    "journal": s_journal,
    "cpu": s_cpu,
    "osrelease": s_osrelease,
    "xrandr": s_xrandr,
    "pactl_info": s_pactl_info,
    "pactl_volume": s_pactl_volume,
    "pactl_mute": s_pactl_mute,
    "boot_time": s_boot_time,
    "blame": s_blame,
    "sensors": s_sensors,
    "last": s_last,
    "who": s_who,
    "sudo_group": s_sudo_group,
    "id": s_id,
    "world_writable": s_world_writable,
    "public_ip": s_public_ip,
    "system_state": s_system_state,
    "du_top": s_du_top,
    "find": s_find,
    "ps_mem2": s_ps_mem,
}


RUNNERS = {
    "month_end": month_end,
}


def _sum_for(key):
    if not key:
        return None
    if isinstance(key, str) and key.startswith("count:"):
        label = key[6:]
        return s_count(label, f"مفيش {label}.")
    return _SUMS.get(key)


def build_catalog(rows):
    """بيحوّل صفوف الكتالوج لأوامر. الصف: (قسم، مفتاح، عنوان، شرح، تنفيذ، ملخّص)."""
    out = []
    seen = set()
    for row in rows:
        if len(row) < 5:
            continue
        sec, key, title, desc, spec = row[0], row[1], row[2], row[3], row[4]
        sumkey = row[5] if len(row) > 5 else None
        extra = row[6] if len(row) > 6 else {}
        aid = f"{sec}-{key}"
        if aid in seen:
            continue
        seen.add(aid)
        if isinstance(spec, str) and spec.startswith("py:"):
            fn = RUNNERS.get(spec[3:])
            if fn is None:
                continue
            out.append(Action(id=aid, section=sec, title=title, desc=desc,
                              command=extra.get("example", title), example=extra.get("example", title),
                              runner=fn))
            continue
        if isinstance(spec, str) and spec.startswith("tpl:"):
            tpl = template_by_id(spec[4:])
            if tpl is None:
                continue
            out.append(T(sec, key, title, desc, tpl, extra.get("example")))
            continue
        if isinstance(spec, list):
            out.append(Action(
                id=aid, section=sec, title=title, desc=desc,
                command=" ".join(spec), example=" ".join(spec), argv=spec,
                root=bool(extra.get("root")), confirm=extra.get("confirm"),
                summary=_sum_for(sumkey), timeout=extra.get("timeout", 90),
                needs_dir=extra.get("dir"), online=bool(extra.get("online")),
                tolerant=bool(extra.get("tolerant")),
            ))
            continue
        out.append(Action(id=aid, section=sec, title=title, desc=desc,
                          command=spec, example=spec))
    return out


def actions_for(section_id: str) -> list[Action]:
    return [a for a in ACTIONS if a.section == section_id]


def find_action(action_id: str) -> Optional[Action]:
    for a in ACTIONS:
        if a.id == action_id:
            return a
    return None

# --------------------------------------------------------------------------
# التنفيذ
# --------------------------------------------------------------------------


def build_argv(action: Action) -> Optional[list]:
    argv = list(action.argv or [])
    if not argv:
        return None
    if action.root:
        pkexec = resolve("pkexec")
        program = resolve(argv[0]) or argv[0]
        if not pkexec:
            return None
        return [pkexec, program] + argv[1:]
    return [resolve(argv[0]) or argv[0]] + argv[1:]


def run_action(action: Action) -> RunResult:
    """بينفّذ أمر ثابت من الجدول. مفيش شل، ومفيش أي إدخال من المستخدم."""
    if action.runner is not None:
        return action.runner()
    if action.needs_dir and not os.path.isdir(action.needs_dir):
        return RunResult(
            False,
            f"مفيش مجلد «{os.path.basename(action.needs_dir)}» في مجلد البيت، فمفيش حاجة تتعرض.",
        )
    if action.argv is None:
        return RunResult(False, "الأمر ده بيتنسخ بس، مش بيتنفّذ من البرنامج.")
    if resolve(action.argv[0]) is None:
        return RunResult(False, f"الأداة «{action.argv[0]}» مش متثبتة على الجهاز.")
    if action.root and resolve("pkexec") is None:
        return RunResult(
            False,
            "الأمر ده محتاج صلاحيات المدير، ومفيش pkexec على الجهاز. "
            "استخدم زرار «انسخ الأمر» والصقه في الطرفية بعد sudo.",
        )
    argv = build_argv(action)
    if not argv:
        return RunResult(False, "مش قادر أجهّز الأمر ده.")
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=action.timeout,
            env=run_env(), stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return RunResult(False, "الأمر خد وقت أطول من المسموح واتوقف.")
    except FileNotFoundError:
        return RunResult(False, "الأداة اللي بينفّذها الأمر مش موجودة.")
    except OSError as exc:
        return RunResult(False, f"حصل خطأ وأنا بنفّذ: {exc}")
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    summary = None
    if action.summary is not None:
        try:
            summary = action.summary(proc.returncode, proc.stdout or "", proc.stderr or "")
        except Exception:
            summary = None
    ok = proc.returncode == 0 or (action.tolerant and bool(summary))
    if not summary:
        if proc.returncode == 0:
            summary = "تم."
        else:
            summary = f"الأمر رجّع خطأ (كود {proc.returncode})."
    detail_parts = [out]
    if err:
        detail_parts.append(err)
    return RunResult(ok, summary, trim("\n".join(p for p in detail_parts if p)))


# --------------------------------------------------------------------------
# أوامر المستخدم: قوالب محدودة ومعرّفة، بمعاملات متحقّقة
# --------------------------------------------------------------------------

DATA_DIR = os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"),
    "ubuntu-commands",
)
USER_FILE = os.path.join(DATA_DIR, "user-commands.json")

_BAD_CHARS = set(";&|$`<>(){}\"'\\\n\r\t*?![]")


@dataclass
class Template:
    id: str
    title: str
    arg_label: str
    arg_kind: str  # folder | file | pdf | image | media | name | text | none
    build: Callable[[str], list]
    summary: Optional[Callable] = None
    desc: str = ""
    example: str = ""

    def hint(self) -> str:
        return self.desc or self.title


_DU_OK = ("/usr", "/var", "/opt", "/tmp", "/etc", "/home", "/boot")
_DU_BAD = ("/proc", "/sys", "/dev", "/run")


def _du_allowed(path: str) -> bool:
    real = os.path.realpath(path)
    if _home_inside(real):
        return True
    if any(real == p or real.startswith(p + os.sep) for p in _DU_BAD):
        return False
    return any(real == p or real.startswith(p + os.sep) for p in _DU_OK)


def _home_inside(path: str) -> bool:
    real = os.path.realpath(path)
    home = os.path.realpath(HOME)
    return real == home or real.startswith(home + os.sep)


IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".avif")
MEDIA_EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac", ".wma",
              ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".3gp")


def _t_list_folder(path):
    return ["ls", "-la", path]


def _t_du_folder(path):
    return ["du", "-sh", path]


def _t_count_files(path):
    return ["find", path, "-maxdepth", "1", "-type", "f"]


def _t_find_name(name):
    return ["find", HOME, "-iname", f"*{name}*", "-maxdepth", "5"]


def _t_read_file(path):
    return ["head", "-n", "40", path]


def _t_tail_file(path):
    return ["tail", "-n", "20", path]


def _t_wc_file(path):
    return ["wc", "-l", "-w", "-c", path]


def _t_file_kind(path):
    return ["file", path]


def _t_sha_file(path):
    return ["sha256sum", path]


def _t_pdf_info(path):
    return ["pdfinfo", path]


def _t_image_info(path):
    return ["identify", path]


def _t_media_info(path):
    return ["ffprobe", "-hide_banner", path]


def _t_open_folder(path):
    return ["xdg-open", path]


def _t_grep_text(text):
    dirs = [d for d in (os.path.join(HOME, "Documents"), desktop_dir()) if os.path.isdir(d)]
    if not dirs:
        dirs = [HOME]
    cmd = ["grep", "-r", "-I", "-i", "-l", "-m", "1", text]
    for d in dirs:
        cmd.append(d)
    return cmd


def _t_systemctl_state(unit):
    return ["systemctl", "is-active", unit]


TEMPLATES = [
    Template("list_folder", "عرض محتويات مجلد", "مسار المجلد", "folder", _t_list_folder, s_ls,
             "بيسألك على مسار مجلد، ويعرض كل اللي جواه بالتفصيل.",
             "ls -la «مسار المجلد»"),
    Template("count_files", "عدد الملفات في مجلد", "مسار المجلد", "folder", _t_count_files,
             s_count("عدد الملفات", "مفيش ملفات في المجلد."),
             "بيسألك على مسار مجلد، ويعدّ الملفات اللي فيه على طول.",
             "find «مسار المجلد» -maxdepth 1 -type f"),
    Template("du_folder", "حجم مجلد", "مسار مجلد جوه مجلد البيت", "folder", _t_du_folder, s_du,
             "بيسألك على مجلد جوه مجلد البيت، ويقولك واخد مساحة قد إيه.",
             "du -sh «مسار المجلد»"),
    Template("find_name", "تدوّر على ملف بالاسم", "جزء من اسم الملف", "name", _t_find_name,
             s_count("الملفات اللي لقيتها", "مفيش ملفات بالاسم ده."),
             "بيسألك على جزء من اسم الملف، ويدوّر في مجلد البيت.",
             "find ~ -iname «جزء من الاسم» -maxdepth 5"),
    Template("read_file", "أول 40 سطر من ملف نصي", "مسار الملف", "file", _t_read_file, s_lines,
             "بيسألك على مسار ملف نصي، ويعرض أول 40 سطر منه.",
             "head -n 40 «مسار الملف»"),
    Template("tail_file", "آخر 20 سطر من ملف نصي", "مسار الملف", "file", _t_tail_file, s_lines,
             "بيسألك على مسار ملف نصي، ويعرض آخر 20 سطر منه.",
             "tail -n 20 «مسار الملف»"),
    Template("wc_file", "عدد سطور وكلمات وحروف ملف", "مسار الملف", "file", _t_wc_file, s_auto,
             "بيسألك على مسار ملف، ويقولك عدد السطور والكلمات والحروف.",
             "wc -l -w -c «مسار الملف»"),
    Template("file_kind", "نوع ملف", "مسار الملف", "file", _t_file_kind, s_first,
             "بيسألك على مسار ملف، ويقولك نوعه: صورة ولا نص ولا برنامج.",
             "file «مسار الملف»"),
    Template("sha_file", "بصمة ملف (SHA-256)", "مسار الملف", "file", _t_sha_file, s_auto_first,
             "بيسألك على مسار ملف، ويطلع بصمته للمقارنة. القراءة بس، مفيش تعديل.",
             "sha256sum «مسار الملف»"),
    Template("pdf_info", "معلومات ملف PDF", "مسار ملف PDF", "pdf", _t_pdf_info, s_auto,
             "بيسألك على ملف PDF، ويقولك عدد صفحاته ومقاسه.",
             "pdfinfo «ملف».pdf"),
    Template("image_info", "معلومات صورة", "مسار الصورة", "image", _t_image_info, s_auto,
             "بيسألك على صورة، ويقولك مقاسها وصيغتها.",
             "identify «الصورة»"),
    Template("media_info", "معلومات ملف صوت أو فيديو", "مسار الملف", "media", _t_media_info,
             s_auto, "بيسألك على ملف صوت أو فيديو، ويقولك مدته ومقاسه وصيغته.",
             "ffprobe -hide_banner «الملف»"),
    Template("open_folder", "افتح مجلد في مدير الملفات", "مسار المجلد", "folder", _t_open_folder,
             None, "بيسألك على مجلد، ويفتحه في مدير الملفات عشان تشوفه بعينك.",
             "xdg-open «مسار المجلد»"),
    Template("grep_text", "تدوّر على كلمة جوه مستنداتك", "الكلمة اللي بتدوّر عليها", "text",
             _t_grep_text, s_count("الملفات اللي فيها الكلمة", "مفيش ملف فيه الكلمة دي."),
             "بيسألك على كلمة، ويدوّر عليها في المستندات وسطح المكتب.",
             "grep -r -I -i -l -m 1 «الكلمة» ~/Documents ~/Desktop"),
    Template("date_now", "الساعة والتاريخ", "مفيش", "none", lambda _: ["date", "+%Y-%m-%d %H:%M"],
             s_first, "من غير مدخلات. بيقولك الساعة والتاريخ دلوقتي.", "date '+%Y-%m-%d %H:%M'"),
    Template("disk_free", "مساحة الأقراص", "مفيش", "none", lambda _: ["df", "-h"], s_df,
             "من غير مدخلات. بيعرض مساحة كل قرص.", "df -h"),
]


def template_by_id(tpl_id: str) -> Optional[Template]:
    for t in TEMPLATES:
        if t.id == tpl_id:
            return t
    return None


def clean_argument(tpl: Template, raw: str) -> tuple:
    """بيرجّع (القيمة النضيفة، رسالة الخطأ). مفيش شل، والمعامل بيتحقّق منه بالنوع."""
    text = (raw or "").strip()
    if tpl.arg_kind == "none":
        return "", None
    if not text:
        return "", f"اكتب {tpl.arg_label} الأول."
    if len(text) > 200:
        return "", "اللي كتبته طويل أوي."
    if any(ch in _BAD_CHARS for ch in text):
        return "", "فيه رموز مش مسموحة هنا. اكتب مسار أو اسم عادي بس."
    if text.startswith("-"):
        return "", "ما ينفعش يبدأ بشرطة، عشان ما يتعاملش كخيار للأمر."
    if tpl.arg_kind == "name":
        if "/" in text:
            return "", "اكتب اسم الملف بس، من غير مسار."
        if len(text) > 60:
            return "", "الاسم طويل أوي."
        return text, None
    if tpl.arg_kind == "text":
        if len(text) > 60:
            return "", "الكلمة طويلة أوي."
        return text, None
    path = os.path.expanduser(text)
    if not os.path.isabs(path):
        return "", "اكتب المسار كامل، زي /home/اسمك/Documents."
    if tpl.arg_kind == "folder":
        if not os.path.isdir(path):
            return "", "المجلد ده مش موجود على الجهاز."
        if tpl.id in ("du_folder",) and not _du_allowed(path):
            return "", "اختار مجلد جوه مجلد البيت أو مجلد نظام معروف زي /var."
        return os.path.realpath(path), None
    if not os.path.isfile(path):
        return "", "الملف ده مش موجود على الجهاز."
    low = path.lower()
    if tpl.arg_kind == "pdf" and not low.endswith(".pdf"):
        return "", "اختار ملف بامتداد PDF."
    if tpl.arg_kind == "image" and not low.endswith(IMAGE_EXTS):
        return "", "اختار ملف صورة معروف (JPG أو PNG أو غيره)."
    if tpl.arg_kind == "media" and not low.endswith(MEDIA_EXTS):
        return "", "اختار ملف صوت أو فيديو معروف."
    try:
        if tpl.arg_kind == "file" and os.path.getsize(path) > 5 * 1024 * 1024:
            return "", "الملف كبير أوي على العرض هنا."
    except OSError:
        return "", "مش قادر أقرا حجم الملف."
    return os.path.realpath(path), None


def custom_action(entry: dict) -> Action:
    """بيحوّل سطر محفوظ لعنصر في القائمة. النص الحر بيتنسخ بس، والقوالب بتتنفّذ."""
    sec = entry.get("section") or "info"
    title = entry.get("title") or "أمر من عندي"
    purpose = entry.get("purpose") or ""
    kind = entry.get("kind") or "text"
    if kind == "template":
        tpl = template_by_id(entry.get("template", ""))
        if tpl is None:
            return Action(id=entry.get("id", ""), section=sec, title=title, desc=purpose,
                          command=entry.get("arg", ""), example=entry.get("arg", ""))
        clean, err = clean_argument(tpl, entry.get("arg", ""))
        if err:
            return Action(
                id=entry.get("id", ""), section=sec, title=title,
                desc=f"{purpose} (محتاج تعديل: {err})".strip(),
                command=f"{tpl.title}: {entry.get('arg', '')}",
                example=f"{tpl.title}: {entry.get('arg', '')}",
            )
        argv = tpl.build(clean)
        return Action(
            id=entry.get("id", ""), section=sec, title=title, desc=purpose,
            command=" ".join(argv), example=" ".join(argv), argv=argv,
            summary=tpl.summary,
        )
    text = entry.get("text", "")
    return Action(id=entry.get("id", ""), section=sec, title=title, desc=purpose,
                  command=text, example=text)


USER_ENTRIES: list = []


def _read_user_file() -> tuple:
    try:
        with open(USER_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return [], []
    if not isinstance(data, dict):
        return [], []
    entries = data.get("entries")
    sections = data.get("sections")
    good_entries = []
    for e in entries if isinstance(entries, list) else []:
        if isinstance(e, dict) and e.get("id") and e.get("title"):
            good_entries.append(e)
    good_sections = []
    for s in sections if isinstance(sections, list) else []:
        if isinstance(s, dict) and s.get("id") and s.get("title"):
            good_sections.append(s)
    return good_entries, good_sections


def load_user_data() -> None:
    """بيقرا أوامر المستخدم وأقسامه. الملف القديم من غير أقسام بيفضل شغال."""
    global USER_ENTRIES
    entries, sections = _read_user_file()
    USER_ENTRIES = entries
    USER_SECTIONS[:] = sections


def save_user_data() -> bool:
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = USER_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 2, "entries": USER_ENTRIES, "sections": USER_SECTIONS},
                      f, ensure_ascii=False, indent=2)
        os.replace(tmp, USER_FILE)
        return True
    except OSError:
        return False


def backup_user_data() -> Optional[str]:
    """نسخة من ملف بيانات المستخدم قبل أي تغيير كبير، وبيرجّع مسارها."""
    if not os.path.isfile(USER_FILE):
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(DATA_DIR, f"user-commands-backup-{stamp}.json")
    try:
        shutil.copyfile(USER_FILE, dest)
        return dest
    except OSError:
        return None


def add_user_section(title: str, desc: str) -> Optional[dict]:
    sec = {"id": "usec-" + uuid.uuid4().hex[:10], "title": title[:60], "desc": desc[:160]}
    USER_SECTIONS.append(sec)
    if not save_user_data():
        USER_SECTIONS.pop()
        return None
    return sec


def remove_user_section(sec_id: str) -> tuple:
    """بيشيل قسم المستخدم وأوامره، وبيرجّع (نجح، مسار النسخة الاحتياطية)."""
    sec = user_section_by_id(sec_id)
    if sec is None:
        return False, None
    backup = backup_user_data()
    USER_SECTIONS[:] = [s for s in USER_SECTIONS if s["id"] != sec_id]
    USER_ENTRIES[:] = [e for e in USER_ENTRIES if e.get("section") != sec_id]
    if not save_user_data():
        return False, backup
    return True, backup


def new_entry_id() -> str:
    return "user-" + uuid.uuid4().hex[:10]


# --------------------------------------------------------------------------
# الواجهة
# --------------------------------------------------------------------------


def _gtk():
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, Gdk, GLib

    return Gtk, Gdk, GLib


class App:
    def __init__(self):
        Gtk, Gdk, GLib = _gtk()
        self.Gtk = Gtk
        self.Gdk = Gdk
        self.GLib = GLib

        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL)

        self.window = Gtk.Window(title=APP_NAME)
        self.window.set_default_size(1000, 760)
        self.window.set_position(Gtk.WindowPosition.CENTER)
        self.window.connect("destroy", Gtk.main_quit)

        provider = Gtk.CssProvider()
        provider.load_from_data(
            b"""
            .row-title { font-weight: bold; }
            .row-note { opacity: 0.72; font-size: 0.85em; }
            .row-example { font-family: monospace; font-size: 0.82em; opacity: 0.9; }
            .hint { opacity: 0.85; }
            .mono { font-family: monospace; }
            row:selected { background-image: none; background-color: #e3eeeb; }
            row:selected .row-title, row:selected .row-note, row:selected .row-example { color: #251f21; }
            """
        )
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.set_border_width(12)
        self.window.add(outer)

        hint = Gtk.Label(
            label=(
                "بالأسهم تختار القسم، وبـTab تنزل لأوامر القسم ده. Enter ينفّذ الأمر لو جاهز، "
                "أو ينسخه لو محتاج اسم ملف. بعد النتيجة، Tab واحدة توصّلك لزرار «انسخ الأمر». "
                "زرار «معلومات عن الأمر» بيشرح الأمر من غير ما ينفّذه."
            )
        )
        hint.set_line_wrap(True)
        hint.set_xalign(0)
        hint.get_style_context().add_class("hint")
        outer.pack_start(hint, False, False, 0)

        panes = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        outer.pack_start(panes, True, True, 0)

        sec_frame = Gtk.Frame(label="الأقسام")
        sec_scroll = Gtk.ScrolledWindow()
        sec_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sec_scroll.set_min_content_width(300)
        sec_scroll.set_size_request(310, -1)
        self.section_list = Gtk.ListBox()
        self.section_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.section_list.set_activate_on_single_click(False)
        self.section_list.get_accessible().set_name("الأقسام")
        sec_scroll.add(self.section_list)
        sec_frame.add(sec_scroll)
        panes.pack_start(sec_frame, False, False, 0)

        cmd_frame = Gtk.Frame(label="الأوامر")
        cmd_scroll = Gtk.ScrolledWindow()
        cmd_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        cmd_scroll.set_min_content_width(420)
        self.command_list = Gtk.ListBox()
        self.command_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.command_list.set_activate_on_single_click(False)
        self.command_list.get_accessible().set_name("أوامر القسم")
        cmd_scroll.add(self.command_list)
        cmd_frame.add(cmd_scroll)
        panes.pack_start(cmd_frame, True, True, 0)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        outer.pack_start(bar, False, False, 0)
        self.info_btn = Gtk.Button(label="معلومات عن الأمر")
        self.info_btn.set_tooltip_text("بيشرح الأمر من غير ما ينفّذه")
        self.info_btn.connect("clicked", self.on_info)
        bar.pack_start(self.info_btn, False, False, 0)
        self.copy_btn = Gtk.Button(label="انسخ الأمر")
        self.copy_btn.connect("clicked", self.on_copy)
        bar.pack_start(self.copy_btn, False, False, 0)
        self.copy_result_btn = Gtk.Button(label="نسخ النتيجة")
        self.copy_result_btn.set_tooltip_text("بينسخ نص النتيجة اللي ظاهرة")
        self.copy_result_btn.get_accessible().set_name("نسخ النتيجة")
        self.copy_result_btn.connect("clicked", self.on_copy_result)
        bar.pack_start(self.copy_result_btn, False, False, 0)
        self.add_btn = Gtk.Button(label="إضافة أمر")
        self.add_btn.set_tooltip_text("بيضيف أمر في القسم اللي إنت واقف عليه")
        self.add_btn.connect("clicked", self.on_add)
        bar.pack_start(self.add_btn, False, False, 0)
        self.remove_btn = Gtk.Button(label="شيل أمر من عندي")
        self.remove_btn.set_sensitive(False)
        self.remove_btn.connect("clicked", self.on_remove)
        bar.pack_start(self.remove_btn, False, False, 0)
        self.add_section_btn = Gtk.Button(label="إضافة قسم")
        self.add_section_btn.set_tooltip_text("بيعمل قسم جديد من عندك، وتحط فيه أوامرك")
        self.add_section_btn.get_accessible().set_name("إضافة قسم")
        self.add_section_btn.connect("clicked", self.on_add_section)
        bar.pack_start(self.add_section_btn, False, False, 0)
        self.remove_section_btn = Gtk.Button(label="شيل قسم من عندي")
        self.remove_section_btn.set_sensitive(False)
        self.remove_section_btn.set_tooltip_text("بيشيل قسم إنت اللي عملته، بعد ما يقولك اللي هيتمسح")
        self.remove_section_btn.get_accessible().set_name("شيل قسم من عندي")
        self.remove_section_btn.connect("clicked", self.on_remove_section)
        bar.pack_start(self.remove_section_btn, False, False, 0)
        self.status_label = Gtk.Label(label="")
        self.status_label.set_xalign(0)
        self.status_label.set_line_wrap(True)
        self.status_label.set_selectable(True)
        self.status_label.set_max_width_chars(38)
        self.status_label.set_width_chars(20)
        bar.pack_start(self.status_label, True, True, 0)

        res_frame = Gtk.Frame(label="النتيجة")
        res_scroll = Gtk.ScrolledWindow()
        # أفقي مقفول عشان سطر طويل ما يكبّرش النافذة، والالتفاف هو اللي يتعامل مع الطول
        res_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        res_scroll.set_size_request(-1, 220)
        res_scroll.set_min_content_width(320)
        self.result_view = Gtk.TextView()
        self.result_view.set_editable(False)
        self.result_view.set_cursor_visible(True)
        self.result_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.result_view.get_style_context().add_class("mono")
        self.result_view.get_accessible().set_name("النتيجة")
        self.result_view.get_accessible().set_description(
            "نتيجة الأمر اللي اتشغّل. تنقّل بالنص بالأسهم."
        )
        self.result_buffer = self.result_view.get_buffer()
        res_scroll.add(self.result_view)
        res_frame.add(res_scroll)
        outer.pack_start(res_frame, False, False, 0)

        self.selected_action_obj: Optional[Action] = None
        self.selected_section = SECTIONS[0][0]
        self._copy_timer = None
        self.full_result_text = ""
        self.busy = False
        self.row_actions = {}
        load_user_data()
        self.user_entries = USER_ENTRIES
        self.user_actions = {}
        self.last_built = {}
        self._reload_user_actions()

        self._build_sections()
        self.section_list.connect("row-selected", self.on_section_selected)
        self.command_list.connect("row-activated", self.on_command_activated)
        self.command_list.connect("row-selected", self.on_command_selected)
        self.section_list.connect("row-activated", self.on_section_activated)
        self.window.connect("key-press-event", self.on_window_key)
        self._fill_commands(SECTIONS[0][0])

        self._set_result_text("لسه مفيش نتيجة. اختار أمر واضغط Enter.")
        self.result_view.get_accessible().set_name("النتيجة: لسه مفيش نتيجة.")
        self._set_copy_name(None)

    # ------------------------------------------------------------------ بناء

    def focus_start(self):
        row = self.section_list.get_selected_row()
        if row is not None:
            row.grab_focus()

    def sections(self) -> list:
        return sections_all()

    def _build_sections(self, select_id: Optional[str] = None):
        Gtk = self.Gtk
        for child in self.section_list.get_children():
            self.section_list.remove(child)
        for index, (sec_id, title, desc) in enumerate(self.sections()):
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_border_width(8)
            t = Gtk.Label(label=title)
            t.set_xalign(0)
            t.set_line_wrap(True)
            t.get_style_context().add_class("row-title")
            d = Gtk.Label(label=desc)
            d.set_xalign(0)
            d.set_line_wrap(True)
            d.get_style_context().add_class("row-note")
            box.pack_start(t, False, False, 0)
            box.pack_start(d, False, False, 0)
            row.add(box)
            row.section_id = sec_id
            count = len(actions_for(sec_id)) + len(self._user_for(sec_id))
            row.get_accessible().set_name(f"{title}. {desc} فيه {count} أمر.")
            row.show_all()
            self.section_list.add(row)
        target = select_id or self.selected_section
        chosen = None
        for row in self.section_list.get_children():
            if row.section_id == target:
                chosen = row
                break
        if chosen is None:
            chosen = self.section_list.get_row_at_index(0)
        if chosen is not None:
            self.section_list.select_row(chosen)

    def _user_for(self, section_id: str) -> list:
        return [a for a in self.user_actions.values() if a.section == section_id]

    def _row_note(self, action: Action) -> str:
        if action.needs_input:
            tpl = action.template
            return f" بيسألك على {tpl.arg_label} وبعدين ينفّذ ويعرض النتيجة."
        if action.id in self.user_actions:
            if action.copies_only:
                return " أمر من عندك، للعرض والنسخ بس، مش بيتنفّذ."
            return " أمر من عندك، بيتنفّذ من البرنامج."
        if action.copies_only:
            return " بيتنسخ بس، مش بيتنفّذ من البرنامج."
        if action.confirm:
            return " بيطلب تأكيد قبل التنفيذ."
        return " بيتنفّذ من البرنامج على طول."

    def _fill_commands(self, section_id: str):
        Gtk = self.Gtk
        self.selected_section = section_id
        for child in self.command_list.get_children():
            self.command_list.remove(child)
        self.row_actions = {}
        items = list(actions_for(section_id)) + self._user_for(section_id)
        for action in items:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_border_width(8)
            t = Gtk.Label(label=action.title)
            t.set_xalign(0)
            t.set_line_wrap(True)
            t.get_style_context().add_class("row-title")
            d = Gtk.Label(label=action.desc)
            d.set_xalign(0)
            d.set_line_wrap(True)
            d.get_style_context().add_class("row-note")
            box.pack_start(t, False, False, 0)
            box.pack_start(d, False, False, 0)
            example = action.example or ""
            if example:
                ex = Gtk.Label(label="مثال: " + clip(example, 90))
                ex.set_xalign(0)
                ex.set_line_wrap(True)
                ex.get_style_context().add_class("row-example")
                box.pack_start(ex, False, False, 0)
            row.add(box)
            note = self._row_note(action)
            row.get_accessible().set_name(
                f"{action.title}. {action.desc}{' مثال: ' + example if example else ''}.{note}"
            )
            row.action_id = action.id
            row.show_all()
            self.command_list.add(row)
            self.row_actions[action.id] = row
        self.selected_action_obj = None
        self._set_copy_name(None)
        self.remove_btn.set_sensitive(False)
        if not items:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_border_width(8)
            empty = Gtk.Label(
                label="مفيش أوامر في القسم ده لسه. اضغط «إضافة أمر» عشان تحط أول أمر فيه."
            )
            empty.set_xalign(0)
            empty.set_line_wrap(True)
            empty.get_style_context().add_class("row-note")
            box.pack_start(empty, False, False, 0)
            row.add(box)
            row.action_id = None
            row.show_all()
            self.command_list.add(row)
            row.get_accessible().set_name("مفيش أوامر في القسم ده لسه.")
        rows = self.command_list.get_children()
        if rows:
            self.command_list.select_row(rows[0])

    # ------------------------------------------------------------------ أحداث

    def _focus_stop(self, widget):
        Gtk = self.Gtk
        if isinstance(widget, Gtk.ListBox):
            row = widget.get_selected_row()
            if row is not None:
                row.grab_focus()
                return
        widget.grab_focus()

    @staticmethod
    def _is_in(widget, container):
        while widget is not None:
            if widget is container:
                return True
            widget = widget.get_parent()
        return False

    def on_window_key(self, widget, event):
        """الترتيب: الأقسام ← أوامر القسم ← معلومات ← نسخ ← إضافة ← شيل."""
        Gdk = self.Gdk
        if event.keyval not in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            return False
        backward = event.keyval == Gdk.KEY_ISO_Left_Tab or bool(
            event.state & Gdk.ModifierType.SHIFT_MASK
        )
        focus = self.window.get_focus()
        if focus is not None and self._is_in(focus, self.result_view):
            # بعد تنفيذ أمر: Tab يودّي للنسخ، وShift+Tab يرجّع لقائمة الأوامر
            self._focus_stop(self.command_list if backward else self.copy_btn)
            return True
        stops = [w for w in (self.section_list, self.command_list, self.info_btn,
                             self.copy_btn, self.copy_result_btn, self.add_btn,
                             self.remove_btn, self.add_section_btn,
                             self.remove_section_btn, self.result_view) if w.get_sensitive()]
        index = -1
        for i, stop in enumerate(stops):
            if focus is not None and self._is_in(focus, stop):
                index = i
                break
        step = -1 if backward else 1
        self._focus_stop(stops[(index + step) % len(stops)])
        return True

    def on_section_selected(self, listbox, row):
        if row is None:
            return
        self._fill_commands(row.section_id)
        self.remove_section_btn.set_sensitive(user_section_by_id(row.section_id) is not None)

    def on_section_activated(self, listbox, row):
        self.selected_action_obj = None
        self._set_copy_name(None)
        self.remove_btn.set_sensitive(False)
        if not items:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_border_width(8)
            empty = Gtk.Label(
                label="مفيش أوامر في القسم ده لسه. اضغط «إضافة أمر» عشان تحط أول أمر فيه."
            )
            empty.set_xalign(0)
            empty.set_line_wrap(True)
            empty.get_style_context().add_class("row-note")
            box.pack_start(empty, False, False, 0)
            row.add(box)
            row.action_id = None
            row.show_all()
            self.command_list.add(row)
            row.get_accessible().set_name("مفيش أوامر في القسم ده لسه.")
        rows = self.command_list.get_children()
        if rows:
            self.command_list.select_row(rows[0])
            rows[0].grab_focus()

    def on_command_selected(self, listbox, row):
        if row is None or getattr(row, "action_id", None) is None:
            self.selected_action_obj = None
            self._set_copy_name(None)
            self.remove_btn.set_sensitive(False)
            return
        action = find_action(row.action_id) or self.user_actions.get(row.action_id)
        self.selected_action_obj = action
        self._set_copy_name(action)
        self.remove_btn.set_sensitive(action is not None and action.id in self.user_actions)

    def on_command_activated(self, listbox, row):
        if row is None or getattr(row, "action_id", None) is None:
            self._set_status("القسم ده لسه فاضي. اضغط «إضافة أمر» تحط فيه أمر.")
            return
        action = find_action(row.action_id) or self.user_actions.get(row.action_id)
        if action is None:
            return
        self.selected_action_obj = action
        if action.needs_input:
            self._run_with_input(action)
            return
        if action.copies_only:
            self._do_copy(action)
            self.copy_btn.grab_focus()
            return
        if self.busy:
            self._set_status("استنى شوية، فيه أمر لسه شغال. لما يخلص هعرض نتيجته.")
            return
        if action.confirm and not self._confirm(action):
            self._set_status("اتلغى. مفيش حاجة اتعملت.")
            return
        self.busy = True
        self._set_status("بيشتغل...")
        threading.Thread(target=self._work, args=(action,), daemon=True).start()

    def _run_with_input(self, action: Action):
        """أمر بمدخل: بيسأل على قيمة، ويتحقّق منها، وبعدين ينفّذ ويعرض النتيجة."""
        Gtk = self.Gtk
        tpl = action.template
        if self.busy:
            self._set_status("استنى شوية، فيه أمر لسه شغال. لما يخلص هعرض نتيجته.")
            return
        value = ""
        error_text = ""
        while True:
            dialog = Gtk.Dialog(title=action.title, transient_for=self.window, modal=True)
            dialog.set_default_size(560, 210)
            dialog.add_button("نفّذ", Gtk.ResponseType.OK)
            dialog.add_button("إلغاء", Gtk.ResponseType.CANCEL)
            dialog.set_default_response(Gtk.ResponseType.OK)
            area = dialog.get_content_area()
            area.set_border_width(12)
            area.set_spacing(8)
            info = Gtk.Label(label=action.desc + "\n" + tpl.hint())
            info.set_xalign(0)
            info.set_line_wrap(True)
            area.pack_start(info, False, False, 0)
            entry = Gtk.Entry()
            entry.set_hexpand(True)
            entry.set_text(value)
            entry.set_placeholder_text(tpl.arg_label)
            entry.get_accessible().set_name(tpl.arg_label)
            area.pack_start(entry, False, False, 0)
            note = Gtk.Label(label=error_text)
            note.set_xalign(0)
            note.set_line_wrap(True)
            area.pack_start(note, False, False, 0)
            area.show_all()
            entry.grab_focus()
            entry.connect("activate", lambda *_: dialog.response(Gtk.ResponseType.OK))
            response = dialog.run()
            value = entry.get_text()
            dialog.destroy()
            if response != Gtk.ResponseType.OK:
                self._set_status("اتلغى. مفيش حاجة اتعملت.")
                return
            clean, message = clean_argument(tpl, value)
            if message:
                error_text = message
                continue
            argv = tpl.build(clean)
            concrete = Action(
                id=action.id, section=action.section, title=action.title, desc=action.desc,
                command=" ".join(argv), example=" ".join(argv), argv=argv,
                summary=tpl.summary, timeout=120,
            )
            self.last_built[action.id] = " ".join(argv)
            self.busy = True
            self._set_status("بيشتغل...")
            threading.Thread(target=self._work, args=(concrete,), daemon=True).start()
            return

    def on_add_section(self, button=None):
        Gtk = self.Gtk
        dialog = Gtk.Dialog(title="إضافة قسم", transient_for=self.window, modal=True)
        dialog.set_default_size(600, 280)
        dialog.add_button("احفظ", Gtk.ResponseType.OK)
        dialog.add_button("إلغاء", Gtk.ResponseType.CANCEL)
        dialog.set_default_response(Gtk.ResponseType.OK)
        area = dialog.get_content_area()
        area.set_border_width(12)
        area.set_spacing(8)
        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        grid.set_hexpand(True)
        area.pack_start(grid, False, False, 0)
        l1 = Gtk.Label(label="اسم القسم")
        l1.set_xalign(1)
        grid.attach(l1, 0, 0, 1, 1)
        title_entry = Gtk.Entry()
        title_entry.set_hexpand(True)
        title_entry.get_accessible().set_name("اسم القسم")
        grid.attach(title_entry, 1, 0, 1, 1)
        l2 = Gtk.Label(label="وصف قصير (اختياري)")
        l2.set_xalign(1)
        grid.attach(l2, 0, 1, 1, 1)
        desc_entry = Gtk.Entry()
        desc_entry.set_hexpand(True)
        desc_entry.get_accessible().set_name("وصف القسم")
        grid.attach(desc_entry, 1, 1, 1, 1)
        hint = Gtk.Label(
            label="القسم بيظهر في آخر قايمة الأقسام. بعد ما تحفظه، تقدر تضيف فيه أوامر "
                  "من زرار «إضافة أمر»."
        )
        hint.set_xalign(0)
        hint.set_line_wrap(True)
        hint.get_style_context().add_class("hint")
        area.pack_start(hint, False, False, 0)
        error = Gtk.Label(label="")
        error.set_xalign(0)
        error.set_line_wrap(True)
        area.pack_start(error, False, False, 0)
        area.show_all()
        # Enter جوه خانة الاسم يحفظ على طول
        title_entry.connect("activate", lambda *_: dialog.response(Gtk.ResponseType.OK))
        desc_entry.connect("activate", lambda *_: dialog.response(Gtk.ResponseType.OK))
        while True:
            response = dialog.run()
            if response != Gtk.ResponseType.OK:
                dialog.destroy()
                return
            title = title_entry.get_text().strip()
            desc = desc_entry.get_text().strip()
            if not title:
                error.set_text("اكتب اسم القسم الأول.")
                continue
            if len(title) > 60:
                error.set_text("اسم القسم طويل أوي. خلّيه أقصر شوية.")
                continue
            if any(t.strip() == title for _, t, _ in self.sections()):
                error.set_text("فيه قسم بنفس الاسم. اختار اسم تاني.")
                continue
            sec = add_user_section(title, desc)
            if sec is None:
                error.set_text("ما قدرتش أحفظ القسم. اتأكد إن مجلد البيانات متاح.")
                continue
            self.selected_section = sec["id"]
            self._build_sections(sec["id"])
            self._fill_commands(sec["id"])
            self.remove_section_btn.set_sensitive(True)
            self._set_status(f"اتعمل قسم «{title}». تقدر تضيف فيه أوامر من «إضافة أمر».")
            dialog.destroy()
            self.command_list.grab_focus()
            return

    def on_remove_section(self, button=None):
        Gtk = self.Gtk
        sec = user_section_by_id(self.selected_section)
        if sec is None:
            self._set_status("القسم ده من أقسام البرنامج، ما ينفعش يتشال. اللي ينفع تشيله أقسامك إنت.")
            return
        items = self._user_for(sec["id"])
        lines = [f"هيتشال القسم «{sec['title']}» من قايمة أقسامك."]
        if items:
            names = "، ".join(a.title for a in items[:6])
            more = "…" if len(items) > 6 else ""
            lines.append(
                f"ومعاه {ar_unit(len(items), 'أمر واحد', 'أمرين', 'أوامر')} من عندك: {names}{more}"
            )
        else:
            lines.append("مفيش أوامر جواه، فمش هيتشال غير القسم نفسه.")
        lines.append("قبل الحذف بيتعمل ملف نسخة احتياطية في مجلد بيانات البرنامج.")
        lines.append("بالكيبورد: التركيز على «إلغاء». Tab يودّيك على «شيل»، وبعدها مسافة تأكيد. Esc إلغاء.")
        dialog = Gtk.MessageDialog(
            transient_for=self.window, modal=True,
            message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE,
            text=f"هتشيل القسم «{sec['title']}»؟",
        )
        dialog.format_secondary_text("\n".join(lines))
        ok_btn = dialog.add_button("شيل", Gtk.ResponseType.OK)
        cancel_btn = dialog.add_button("إلغاء", Gtk.ResponseType.CANCEL)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        # التركيز والافتراضي على «إلغاء»: Enter على طول يلغي، والحذف محتاج Tab صريح.
        dialog.set_focus(cancel_btn)
        cancel_btn.grab_focus()
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            self._set_status("اتلغى. مفيش حاجة اتشالت.")
            return
        ok, backup = remove_user_section(sec["id"])
        if not ok:
            self._set_status("ما قدرتش أحفظ التغيير. اتأكد إن مجلد البيانات متاح.")
            return
        self._reload_user_actions()
        self.selected_section = SECTIONS[0][0]
        self._build_sections(self.selected_section)
        self._fill_commands(self.selected_section)
        self.selected_action_obj = None
        self.remove_section_btn.set_sensitive(False)
        if backup:
            self._set_status(f"اتشال القسم «{sec['title']}».")
            self._set_result_text(
                f"اتشال القسم «{sec['title']}» هو وأوامره من قايمة أقسامك.\n"
                f"نسخة احتياطية من بياناتك محفوظة في:\n{backup}"
            )
            self.result_view.get_accessible().set_name(
                f"اتشال القسم {sec['title']}. النسخة الاحتياطية في {backup}"
            )
        else:
            self._set_status(f"اتشال القسم «{sec['title']}».")
            self._set_result_text("اتشال القسم. مفيش ملف بيانات قديم أتعمل له نسخة.")

    def _work(self, action: Action):
        try:
            result = run_action(action)
        except Exception as exc:  # ما ينفعش الواجهة تعلّق لو حصل خطأ غير متوقع
            result = RunResult(False, f"حصل خطأ غير متوقع: {exc}")
        self.GLib.idle_add(self._show_result, action, result)

    def _confirm(self, action: Action) -> bool:
        Gtk = self.Gtk
        dialog = Gtk.MessageDialog(
            transient_for=self.window,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text=action.confirm or "تأكيد التنفيذ",
        )
        dialog.format_secondary_text(
            "الأمر: " + action.command_text() + "\nاضغط Tab للوصول لزرار «نفّذ»، أو Esc للإلغاء."
        )
        dialog.add_button("نفّذ", Gtk.ResponseType.OK)
        dialog.add_button("إلغاء", Gtk.ResponseType.CANCEL)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.OK

    # ------------------------------------------------------------------ معلومات

    def on_info(self, button=None):
        action = self.selected_action_obj
        if action is None:
            self._set_status("اختار أمر الأول.")
            return
        Gtk = self.Gtk
        dialog = Gtk.MessageDialog(
            transient_for=self.window, modal=True,
            message_type=Gtk.MessageType.INFO, buttons=Gtk.ButtonsType.NONE,
            text=action.title,
        )
        dialog.add_button("تمام", Gtk.ResponseType.CLOSE)
        if action.needs_input:
            tpl = action.template
            kind = f"ده أمر بمدخل: بيسألك على {tpl.arg_label}، وبعدين ينفّذه ويعرض النتيجة."
        elif action.copies_only:
            kind = "ده أمر بيتنسخ بس، البرنامج ما بينفّذهوش."
        elif action.confirm:
            kind = "ده أمر بيتنفّذ من البرنامج، وبيسأل تأكيد الأول."
        elif action.id in self.user_actions:
            kind = "ده أمر من عندك، بيتنفّذ من البرنامج بالقالب الآمن."
        else:
            kind = "ده أمر بيتنفّذ من البرنامج على طول."
        lines = [action.desc, "", kind]
        if action.example:
            lines.append("مثال: " + action.example)
        if action.online:
            lines.append("الأمر ده بيكلّم الشبكة، فمحتاج إنترنت.")
        dialog.format_secondary_text("\n".join(lines))
        dialog.run()
        dialog.destroy()

    # ------------------------------------------------------------------ إضافة

    def on_add(self, button=None):
        Gtk = self.Gtk
        dialog = Gtk.Dialog(title="إضافة أمر", transient_for=self.window, modal=True)
        dialog.set_default_size(720, 540)
        dialog.add_button("احفظ", Gtk.ResponseType.OK)
        dialog.add_button("إلغاء", Gtk.ResponseType.CANCEL)
        dialog.set_default_response(Gtk.ResponseType.OK)
        area = dialog.get_content_area()
        area.set_border_width(12)
        area.set_spacing(8)

        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        grid.set_hexpand(True)
        area.pack_start(grid, False, False, 0)

        def label(text, row):
            l = Gtk.Label(label=text)
            l.set_xalign(1)
            grid.attach(l, 0, row, 1, 1)
            return l

        label("القسم", 0)
        sec_combo = Gtk.ComboBoxText()
        for sec_id, title, _ in self.sections():
            sec_combo.append(sec_id, title)
        sec_ids = [s[0] for s in self.sections()]
        if self.selected_section in sec_ids:
            sec_combo.set_active(sec_ids.index(self.selected_section))
        else:
            sec_combo.set_active(0)
        sec_combo.get_accessible().set_name("القسم")
        sec_combo.set_hexpand(True)
        grid.attach(sec_combo, 1, 0, 1, 1)

        label("عنوان الأمر", 1)
        title_entry = Gtk.Entry()
        title_entry.set_hexpand(True)
        title_entry.get_accessible().set_name("عنوان الأمر")
        grid.attach(title_entry, 1, 1, 1, 1)

        label("شرح قصير", 2)
        purpose_entry = Gtk.Entry()
        purpose_entry.set_hexpand(True)
        purpose_entry.get_accessible().set_name("شرح قصير")
        grid.attach(purpose_entry, 1, 2, 1, 1)

        label("نوع الأمر", 3)
        kind_combo = Gtk.ComboBoxText()
        kind_combo.append("text", "نص حر — للعرض والنسخ بس")
        for t in TEMPLATES:
            kind_combo.append("tpl:" + t.id, "يتنفّذ: " + t.title)
        kind_combo.set_active(0)
        kind_combo.get_accessible().set_name("نوع الأمر")
        kind_combo.set_hexpand(True)
        grid.attach(kind_combo, 1, 3, 1, 1)

        label("اللي هيتنفّذ أو يتنسخ", 4)
        text_view = Gtk.TextView()
        text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text_view.set_size_request(-1, 120)
        text_view.get_accessible().set_name("الأمر أو النص")
        text_scroll = Gtk.ScrolledWindow()
        text_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        text_scroll.set_hexpand(True)
        text_scroll.set_min_content_height(120)
        text_scroll.add(text_view)
        grid.attach(text_scroll, 1, 4, 1, 1)

        label("المعامل", 5)
        arg_entry = Gtk.Entry()
        arg_entry.set_hexpand(True)
        arg_entry.get_accessible().set_name("المعامل")
        grid.attach(arg_entry, 1, 5, 1, 1)

        hint = Gtk.Label(label="")
        hint.set_xalign(0)
        hint.set_line_wrap(True)
        hint.get_style_context().add_class("hint")
        area.pack_start(hint, False, False, 0)
        error = Gtk.Label(label="")
        error.set_xalign(0)
        error.set_line_wrap(True)
        area.pack_start(error, False, False, 0)

        def sync_kind(*_a):
            key = kind_combo.get_active_id() or "text"
            if key.startswith("tpl:"):
                tpl = template_by_id(key[4:])
                text_view.set_sensitive(False)
                arg_entry.set_sensitive(tpl.arg_kind != "none")
                arg_entry.set_placeholder_text(tpl.arg_label)
                hint.set_text(
                    "الأمر ده بيتنفّذ بقالب جاهز: " + tpl.title +
                    ". مفيش كتابة أوامر حرة هنا، والأمر بيتنفّذ من غير شل."
                )
            else:
                text_view.set_sensitive(True)
                arg_entry.set_sensitive(False)
                arg_entry.set_placeholder_text("")
                hint.set_text(
                    "النص الحر بيتحفظ ويتقرا ويتنسخ بس، والبرنامج ما بينفّذهوش أبدًا."
                )

        kind_combo.connect("changed", sync_kind)
        sync_kind()
        area.show_all()
        arg_entry.set_sensitive(False)

        while True:
            response = dialog.run()
            if response != Gtk.ResponseType.OK:
                dialog.destroy()
                return
            title = title_entry.get_text().strip()
            purpose = purpose_entry.get_text().strip()
            key = kind_combo.get_active_id() or "text"
            section = sec_combo.get_active_id() or SECTIONS[0][0]
            if not title:
                error.set_text("اكتب عنوان للأمر الأول.")
                continue
            entry = {
                "id": new_entry_id(), "section": section, "title": title[:80],
                "purpose": purpose[:300],
            }
            if key.startswith("tpl:"):
                tpl = template_by_id(key[4:])
                if tpl is None:
                    error.set_text("القالب ده مش موجود.")
                    continue
                clean, err = clean_argument(tpl, arg_entry.get_text())
                if err:
                    error.set_text(err)
                    continue
                entry["kind"] = "template"
                entry["template"] = tpl.id
                entry["arg"] = clean
            else:
                buf = text_view.get_buffer()
                text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False).strip()
                if not text:
                    error.set_text("اكتب النص أو الأمر اللي عايز تحفظه.")
                    continue
                entry["kind"] = "text"
                entry["text"] = text[:2000]
            USER_ENTRIES.append(entry)
            if not save_user_data():
                USER_ENTRIES.pop()
                error.set_text("ما قدرتش أحفظ الملف. اتأكد إن مجلد البيانات متاح.")
                continue
            self._reload_user_actions()
            self._refresh_section_counts()
            self._fill_commands(section)
            self._set_status(f"اتحفظ الأمر «{title}» في قسم «{section_title(section)}».")
            dialog.destroy()
            self.command_list.grab_focus()
            return

    def _section_title(self, sec_id: str) -> str:
        return section_title(sec_id)

    def _reload_user_actions(self):
        self.user_actions = {}
        for entry in self.user_entries:
            act = custom_action(entry)
            self.user_actions[act.id] = act

    def _refresh_section_counts(self):
        for row in self.section_list.get_children():
            sec_id = getattr(row, "section_id", None)
            if not sec_id:
                continue
            title = section_title(sec_id)
            desc = section_desc(sec_id)
            count = len(actions_for(sec_id)) + len(self._user_for(sec_id))
            row.get_accessible().set_name(f"{title}. {desc} فيه {count} أمر.")

    def on_remove(self, button=None):
        action = self.selected_action_obj
        if action is None or action.id not in self.user_actions:
            self._set_status("اختار أمر من عندك الأول.")
            return
        Gtk = self.Gtk
        dialog = Gtk.MessageDialog(
            transient_for=self.window, modal=True,
            message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE,
            text=f"هتشيل الأمر «{action.title}» من قايمتك؟",
        )
        dialog.format_secondary_text("الأمر ده من عندك إنت، ومش من أوامر البرنامج.")
        ok_btn = dialog.add_button("شيل", Gtk.ResponseType.OK)
        cancel_btn = dialog.add_button("إلغاء", Gtk.ResponseType.CANCEL)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        # التركيز والافتراضي على «إلغاء»: Enter على طول يلغي، والحذف محتاج Tab صريح.
        dialog.set_focus(cancel_btn)
        cancel_btn.grab_focus()
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            self._set_status("اتلغى. مفيش حاجة اتشالت.")
            return
        USER_ENTRIES[:] = [e for e in USER_ENTRIES if e.get("id") != action.id]
        save_user_data()
        self._reload_user_actions()
        self._refresh_section_counts()
        self._fill_commands(self.selected_section)
        self.selected_action_obj = None
        self.remove_btn.set_sensitive(False)
        self._set_status("اتشال الأمر من قايمتك.")

    # ------------------------------------------------------------------ عرض

    def _set_result_text(self, text: str):
        self.full_result_text = text
        self.result_buffer.set_text(soft_wrap(text))
        self.result_buffer.place_cursor(self.result_buffer.get_start_iter())

    def _show_result(self, action: Action, result: RunResult):
        self.busy = False
        head = ("تم: " if result.ok else "ما خلصش: ") + result.summary
        body = head
        if result.detail:
            body += "\n\n" + result.detail
        elif result.ok:
            body += "\n\nالأمر خلص، ومفيش ناتج إضافي يتعرض."
        else:
            body += "\n\nمفيش تفاصيل زيادة من الأمر."
        self._set_result_text(body)
        self.result_view.get_accessible().set_name("النتيجة: " + head)
        self._set_status(head)
        self.result_view.grab_focus()
        return False

    def _set_status(self, text: str):
        self.status_label.set_text(soft_wrap(clip(text, 240), 24))

    def _set_copy_name(self, action: Optional[Action]):
        if self._copy_timer:
            self.GLib.source_remove(self._copy_timer)
            self._copy_timer = None
        self.copy_btn.set_label("انسخ الأمر")
        if action is None:
            self.copy_btn.get_accessible().set_name("انسخ الأمر")
        else:
            self.copy_btn.get_accessible().set_name(f"انسخ الأمر: {action.title}")

    def on_copy(self, button):
        action = self.selected_action_obj
        if action is None:
            self._set_status("اختار أمر الأول.")
            return
        self._do_copy(action)

    def _do_copy(self, action: Action):
        text = self.last_built.get(action.id) if action.needs_input else None
        if text is None:
            text = action.command_text()
            if action.needs_input:
                self._set_status(
                    f"اتنسخ شكل الأمر. بدّل اللي بين «» بـ{action.template.arg_label} قبل التنفيذ."
                )
                clipboard = self.Gtk.Clipboard.get(self.Gdk.SELECTION_CLIPBOARD)
                clipboard.set_text(text, -1)
                clipboard.store()
                self.copy_btn.set_label("اتنسخ ✔")
                if self._copy_timer:
                    self.GLib.source_remove(self._copy_timer)
                self._copy_timer = self.GLib.timeout_add(2500, self._reset_copy_button)
                return
        clipboard = self.Gtk.Clipboard.get(self.Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(text, -1)
        clipboard.store()
        self._set_status(f"اتنسخ للحافظة: {text}")
        self.copy_btn.set_label("اتنسخ ✔")
        self.copy_btn.get_accessible().set_name(f"اتنسخ. الأمر اتنسخ للحافظة: {text}")
        if self._copy_timer:
            self.GLib.source_remove(self._copy_timer)
        self._copy_timer = self.GLib.timeout_add(2500, self._reset_copy_button)

    def on_copy_result(self, button=None):
        text = (self.full_result_text or "").strip()
        if not text or text.startswith("لسه مفيش نتيجة"):
            self._set_status("مفيش نتيجة ظاهرة تنسخها. شغّل أمر الأول.")
            return
        clipboard = self.Gtk.Clipboard.get(self.Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(text, -1)
        clipboard.store()
        self._set_status("اتنسخ نص النتيجة للحافظة.")
        self.copy_result_btn.get_accessible().set_name("اتنسخ. نص النتيجة اتنسخ للحافظة.")

    def _reset_copy_button(self):
        self._copy_timer = None
        self.copy_btn.set_label("انسخ الأمر")
        self._set_copy_name(self.selected_action_obj)
        return False


# --------------------------------------------------------------------------
# أوضاع الاختبار (من غير واجهة)
# --------------------------------------------------------------------------


def cli_list() -> int:
    total = 0
    for sec_id, title, _ in sections_all():
        items = actions_for(sec_id)
        total += len(items)
        runs = len([a for a in items if not a.copies_only])
        print(f"\n== {title} ({len(items)} أمر: {runs} تنفيذ، {len(items) - runs} نسخ)")
        for a in items:
            kind = "نسخ" if a.copies_only else ("مدير" if a.root else "تنفيذ")
            print(f"  [{kind}] {a.title}: {a.command_text()}")
    print(f"\nالأقسام: {len(sections_all())}")
    print(f"الإجمالي: {total} أمر")
    return 0


def cli_selftest() -> int:
    failures = 0
    skipped = 0
    ok_count = 0
    for a in ACTIONS:
        if a.copies_only:
            continue
        if a.needs_input:
            print(f"SKIP  {a.id}: أمر بمدخل (بيتجرب من الواجهة)")
            skipped += 1
            continue
        if a.root:
            print(f"SKIP  {a.id}: محتاج صلاحيات مدير (مش بيتجرب هنا)")
            skipped += 1
            continue
        if a.needs_dir and not os.path.isdir(a.needs_dir):
            print(f"SKIP  {a.id}: مفيش المجلد المطلوب على الجهاز ده")
            skipped += 1
            continue
        if a.runner is None and a.argv and resolve(a.argv[0]) is None:
            print(f"SKIP  {a.id}: الأداة «{a.argv[0]}» مش متثبتة هنا")
            skipped += 1
            continue
        result = run_action(a)
        status = "OK  " if result.ok else "FAIL"
        if result.ok:
            ok_count += 1
        else:
            failures += 1
        print(f"{status} {a.id}: {result.summary}")
        if result.detail:
            first = result.detail.splitlines()[0][:120]
            print(f"      {first}")
    print(f"\nنجح: {ok_count}، فشل: {failures}، اتخطّى: {skipped}")
    return 1 if failures else 0


def _norm_cmd(text: str) -> str:
    t = " ".join((text or "").split())
    t = re.sub(r"«[^»]*»", "<ARG>", t)
    t = t.replace(HOME, "~")
    return t


def _norm_loose(text: str) -> str:
    t = _norm_cmd(text)
    t = re.sub(r"(?<!\S)/[^\s]+", "<PATH>", t)
    return t


def cli_dupes() -> int:
    """بيدوّر على التكرار: أوامر متطابقة، أو نفس الأداة بمسار مختلف، أو عنوان متكرر."""
    groups = {}
    for a in ACTIONS:
        groups.setdefault(_norm_loose(a.command_text()), []).append(a)
    dups = {k: v for k, v in groups.items() if len(v) > 1}
    print(f"مجموعات أوامر متشابهة: {len(dups)}")
    for key, items in sorted(dups.items(), key=lambda kv: -len(kv[1])):
        print("== " + key)
        for a in items:
            print(f"   {a.id} | {a.section} | {a.title} | {a.command_text()}")
    titles = {}
    for a in ACTIONS:
        titles.setdefault((a.section, " ".join(a.title.split())), []).append(a)
    tdups = {k: v for k, v in titles.items() if len(v) > 1}
    print(f"\nعناوين متكررة في نفس القسم: {len(tdups)}")
    for key, items in tdups.items():
        print(f"   {key[0]}: {key[1]} -> " + ", ".join(a.id for a in items))
    return 0


def cli_stats() -> int:
    secs = sections_all()
    total = len(ACTIONS)
    runnable = [a for a in ACTIONS if not a.copies_only and not a.needs_input]
    with_input = [a for a in ACTIONS if a.needs_input]
    copy_only = [a for a in ACTIONS if a.copies_only]
    ids = [a.id for a in ACTIONS]
    dup_ids = sorted({i for i in ids if ids.count(i) > 1})
    cmds = [a.command_text() for a in ACTIONS]
    dup_cmds = sorted({c for c in cmds if cmds.count(c) > 1})
    titles = [(a.section, a.title) for a in ACTIONS]
    dup_titles = sorted({t for t in titles if titles.count(t) > 1})
    empty = [s[0] for s in secs if not actions_for(s[0]) and not [a for a in ACTIONS if a.section == s[0]]]
    print(f"الأقسام: {len(secs)}")
    print(f"الإجمالي: {total}")
    print(f"بيتنفّذ على طول: {len(runnable)}")
    print(f"بيتنفّذ بمدخل: {len(with_input)}")
    print(f"نسخ بس: {len(copy_only)}")
    print(f"نسبة التنفيذ: {round(100.0 * (len(runnable) + len(with_input)) / total, 1)}%")
    print(f"مفاتيح مكرّرة: {len(dup_ids)} {dup_ids[:10]}")
    print(f"أوامر مكرّرة: {len(dup_cmds)}")
    for c in dup_cmds[:15]:
        print("  - " + c)
    print(f"عناوين مكرّرة في نفس القسم: {len(dup_titles)}")
    for t in dup_titles[:15]:
        print(f"  - {t[0]}: {t[1]}")
    print(f"أقسام فاضية: {len(empty)} {empty}")
    print("أقل قسم فيه أوامر:")
    for sec_id, title, _ in sorted(secs, key=lambda s: len([a for a in ACTIONS if a.section == s[0]]))[:5]:
        print(f"  {title}: {len([a for a in ACTIONS if a.section == sec_id])}")
    return 0


def main(argv: list) -> int:
    if "--stats" in argv:
        return cli_stats()
    if "--dupes" in argv:
        return cli_dupes()
    if "--list-actions" in argv:
        return cli_list()
    if "--self-test" in argv:
        return cli_selftest()
    app = App()
    app.window.show_all()
    app.focus_start()
    app.Gtk.main()
    return 0


# --------------------------------------------------------------------------
# كتالوج الأوامر الإضافي (ملف منفصل عشان يسهل زيادته)
# --------------------------------------------------------------------------

try:
    from uc_catalog import ROWS as _CATALOG_ROWS
except Exception:  # لو الملف مش موجود، البرنامج بيفضل شغال بأوامره الأساسية
    _CATALOG_ROWS = []

ACTIONS.extend(build_catalog(_CATALOG_ROWS))
load_user_data()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
