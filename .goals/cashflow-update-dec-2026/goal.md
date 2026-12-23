# תזרים מימון 2026 — נתונים עד 21.12.2026

הסיכום בשורש המאגר כולל 86 חברות ו־248 דוחות: 81 למרץ, 86 ליוני ו־81 לספטמבר. חמישה מנפיקים דיווחו על בסיס חצי־שנתי. דוחות מרץ של חמישה מנפיקים נוספים אותרו בתשקיפים. [אינדקס המקורות](coverage.csv) כולל הפניות למאיה, גרסאות, עמודים ותקופות.

בגיליון **נתונים** סננו בעמודה J את `כן` לדיווח העיקרי לפי מנפיק, תאריך סיום ומשך. בתאריך 30.09.2026 בחרו **9 חודשים** למצטבר או **3 חודשים** לרבעון בלבד. אין לחבר את התקופות החופפות. בדקו מטבע ויחידות ב־K ו־L. עמודה AJ מפנה לקובץ הראיות של החברה, בנתיב יחסי לשורש המאגר.

## אימות

לבדיקת הנתונים ב־Windows, מתוך עץ עבודה נפרד שנוצר באמצעות `git worktree add` (לא תיקיית השיבוט הראשית), עם Python 3.12 וספריות הפרויקט:

```powershell
$D = '.goals\cashflow-update-dec-2026'
$W = '.goals\financing-cashflow-breakdown-2026\work'
New-Item -ItemType Directory -Force -Path "$D\.scratch" | Out-Null
python -B "$D\coverage.py" --versions
python -B "$D\amounts.py"
python -B "$W\checks.py" --verified-only --out "$D\.scratch\checks.json"
python -B "$W\validate.py" --out "$D\.scratch\validate.txt"
python -B "$W\tool_integrity.py"
```

[תוצאות](results.json) · [הפרשים והסברים](exceptions.csv) · [מפתח תמונות](visual_index.csv) · [שינויי מטא־נתונים](history_diff.csv).

גרסת הפרסום כוללת את התוצרים הסופיים, לא את טיוטות העבודה. ההשוואות ההיסטוריות ב־`disclosures.py`, ב־`audit.py` וב־`revision3.py` מצריכות גם את גרסאות הביניים המקומיות. האפשרות `--supplied` מיועדת רק לבדיקת כפילויות בחומרי הקלט המקוריים ואינה נדרשת לבדיקת המקורות במאגר.
