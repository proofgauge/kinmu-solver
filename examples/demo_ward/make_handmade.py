"""Make a deliberately messy "hand-made" roster (fictional) for the checker demo.

Starts from a valid roster and applies the kinds of mistakes people make when
they fix an Excel roster by hand. Each mistake is listed in SEEDED so the tests
can assert the checker catches every one. Layout differs from our own output on
purpose (no ID column, names without spaces, 1日..31日 headers, '公' for 休).
"""
import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

HERE = Path(__file__).parent
WD = "月火水木金土日"
import datetime as dt

rows = list(csv.reader(open(HERE / "base_roster.csv", encoding="utf-8-sig")))
head, body = rows[0], rows[1:]
R = {r[1]: r[2:] for r in body}


def put(name, day, codes):
    for k, c in enumerate(codes):
        R[name][day - 1 + k] = c


PART = {"松本 典子", "森 弘美", "青木 美咲", "藤井 京子"}  # 日勤のみの職員とは夜勤を入れ替えない


def swap(day, name, code, avoid=()):
    """Give `name` the code `code` on `day` by trading with a colleague (keeps head counts)."""
    old = R[name][day - 1]
    if old == code:
        return
    for other, codes in R.items():
        if other != name and other not in PART and other not in avoid and codes[day - 1] == code:
            codes[day - 1] = old
            R[name][day - 1] = code
            return
    R[name][day - 1] = code


SEEDED = []
# 1) 日勤の翌日に深夜（勤務間隔7.5時間）: 交代を頼まれて入れ替えた想定
swap(6, "鈴木 千尋", "日"); swap(7, "鈴木 千尋", "深"); SEEDED.append(("jna-k1-rest-11h", "鈴木 千尋"))
# 2) 7連勤
for d in range(18, 25):
    swap(d, "田村 綾乃", "日")
SEEDED.append(("jna-k5-consec-work", "田村 綾乃"))
# 3) 深夜3連続
for d, c in zip(range(11, 17), ["休", "深", "深", "深", "休", "休"]):
    swap(d, "高橋 奈々", c)
SEEDED.append(("jna-k4-consec-nights", "高橋 奈々"))
# 5) 新人の準夜にベテランがいない日（ベテラン同士の交代で起きた想定）
day = 20
swap(day, "西田 遥", "準")
for other, codes in R.items():
    if codes[day - 1] == "準" and other != "西田 遥":
        swap(day, "鈴木 千尋", "準", avoid=("西田 遥",)) if other != "鈴木 千尋" else None
        if R["鈴木 千尋"][day - 1] != "準":
            continue
        break
SEEDED.append(("fac-newbie-pair", None))
# 6) 深夜業免除を請求している職員に準夜
swap(16, "藤井 京子", "準"); SEEDED.append(("lsa-66-3-no-night", "藤井 京子"))
# 7) 希望休を見落として日勤
swap(18, "石川 由紀", "日"); SEEDED.append(("requests", "石川 由紀"))
# 8) 深夜が1人だけの日（急な休みを埋め忘れ）
d8 = 27
deep = [n for n, codes in R.items() if codes[d8 - 1] == "深"]
R[deep[0]][d8 - 1] = "休"; SEEDED.append(("coverage", None))
# 9) 準夜の翌日に日勤
swap(13, "木村 早苗", "準"); swap(14, "木村 早苗", "日"); SEEDED.append(("jna-k1-rest-11h", "木村 早苗"))
# 10) 休みの多くが準夜明けで、暦日の休日が4週で4日に届かない
for d, c in enumerate(["日", "準", "休", "日", "日", "準", "休", "日", "日", "準", "休", "日", "日", "準",
                       "休", "日", "日", "準", "休", "日", "日", "準", "休", "日", "日", "準", "休", "休"], start=1):
    swap(d, "小林 香織", c)
SEEDED.append(("lsa-35-holidays", "小林 香織"))

# 4) 夜勤9回（応援で追加した想定。最後に適用）
n = sum(c in ("準", "深") for c in R["大野 恵"])
for d in range(31, 0, -1):
    if n >= 9:
        break
    if R["大野 恵"][d - 1] == "日":
        swap(d, "大野 恵", "準", avoid=("小林 香織", "高橋 奈々", "木村 早苗", "鈴木 千尋", "西田 遥", "藤井 京子"))
        n = sum(c in ("準", "深") for c in R["大野 恵"])
SEEDED.append(("jna-k3-nights-3shift", "大野 恵"))

wb = Workbook()
ws = wb.active
ws.title = "1月"
ws["A1"] = "東3階 1月勤務表（手作業・架空データ）"
ws["A1"].font = Font(bold=True)
ws.cell(3, 1, "氏名")
for d in range(31):
    ws.cell(3, 2 + d, f"{d + 1}日")
    ws.cell(4, 2 + d, WD[dt.date(2027, 1, d + 1).weekday()])
for i, (name, codes) in enumerate(R.items()):
    ws.cell(5 + i, 1, name.replace(" ", ""))
    for d, c in enumerate(codes):
        ws.cell(5 + i, 2 + d, "公" if c == "休" else c)
wb.save(HERE / "handmade_roster.xlsx")
with open(HERE / "handmade_seeded.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["rule_id", "staff"])
    for r in SEEDED:
        w.writerow([r[0], r[1] or ""])
print("wrote handmade_roster.xlsx with", len(SEEDED), "seeded mistakes")
