USAGE = """  trans FILE --to CODE [--from CODE] [--format EXT] [-o FILE] [options]
  trans DIRECTORY --to CODE [--recursive] [options]
  trans --help [--help-lang en|he]"""

EXAMPLES = r"""  trans "C:\My Movies\Movie.srt" --to he
  trans Notes.txt --from he --to en -o Notes.en.txt
  trans Movie.srt --to he --format docx
  trans Notes.txt --to en --format docx -o Result.docx
  trans Report.docx --to fr --overwrite
  trans .\Subtitles --to he --recursive --verbose
  trans --formats --details
  trans --help --help-lang he"""

EN = r"""TRANS — Translate files with Google Translate

Basic usage
{usage}

  Translation requires desktop Chrome installed on Windows.
  Chrome runs in the background and closes when TRANS exits.
  TRANS uploads each complete document to Google once. Do not send private files.

Examples
{examples}

Input and output
  Quote paths that contain spaces. By default, TRANS saves the translation
  beside the source with the target language in the name and the same extension.
  Movie.srt -> Movie-TRANS-he.srt
  -o, --output FILE  Set a path for one file only. Match the output extension.

Languages
  --to CODE          Choose the target language (required).
  --from CODE        Specify the source language instead of auto-detecting it.
  --languages        List language codes, e.g. en for English and he for Hebrew.

Directories and recursion
  Check the folder before uploading. By default, TRANS skips subdirectories.
  -r, --recursive    Include subdirectories. Scans skip links, unsupported files
                     and previous outputs with -TRANS- in the name.

Format selection
  DOCX, PPTX, PDF    Original upload; PDF requires simple text pages without images.
  SRT, TXT           TRANS uploads a plain DOCX and saves the result as SRT or TXT.
  --format EXT       Set the output extension without a dot.
  --format docx      For SRT or TXT, save the raw Word download from Google.
  --formats          List supported formats and conversions for this version.
  --details          Add to --formats to see requirements and limits.

  Document uploads only: no text batches, no added markers and no fallback.
  Google may change tags or numbers. TRANS does not correct them. Review the result.

Overwrite
  Existing files are protected by default.
  --overwrite        Replace an existing output, never the source.

Verbosity
  By default, TRANS shows progress and a summary. Choose at most one:
  -q, --quiet        Show only errors and essential warnings.
  -v, --verbose      Show diagnostics and the time spent on each step.

Diagnostics and troubleshooting
  --timeout SECONDS  Limit each browser action to 1–3600 seconds (default: 45).
  --version          Show the installed version.
  -h, --help         Show this guide.
  --help-lang en|he  Choose English (default) or Hebrew for help only.

  Install: see https://github.com/David-Abravanel/TRANS for pipx and ZIP instructions.
  If an upload fails, check Chrome and your connection. Retry with --verbose.
  A sign-in, consent or CAPTCHA prompt stops the run."""

HE = r"""TRANS — תרגום קבצים באמצעות Google Translate

שימוש בסיסי
{usage}

  התרגום מחייב התקנה של גרסת המחשב של Google Chrome ב־Windows
  הדפדפן פועל ברקע ונסגר בסיום. אין צורך בחלון גלוי.
  כל מסמך נשלח בשלמותו לגוגל פעם אחת. אין לשלוח קבצים חסויים.

דוגמאות
{examples}

קלט ופלט
  יש להקיף במירכאות נתיבים שמכילים רווחים. כברירת מחדל התרגום נשמר
  לצד המקור, עם קוד שפת היעד בשם הקובץ ועם הסיומת המקורית.
  Movie.srt -> Movie-TRANS-he.srt
  -o, --output FILE  בחירת נתיב לקובץ יחיד. הסיומת חייבת להתאים לפורמט הפלט

שפות
  --to CODE          בחירת שפת היעד. חובה לציין קוד שפה
  --from CODE        בחירת שפת המקור במקום זיהוי אוטומטי
  --languages        הצגת רשימת השפות והקודים שלהן

תיקיות וסריקה רקורסיבית
  חשוב לבדוק את תוכן התיקייה לפני ההעלאה. כברירת מחדל אין סריקה של תיקיות משנה.
  -r, --recursive    סריקה גם בתיקיות המשנה
  הסריקה מדלגת על קישורים, קבצים שאינם נתמכים ופלט קודם עם הסימון -TRANS-

בחירת פורמט
  DOCX, PPTX, PDF    העלאה ישירה של המקור. בקובצי PDF נתמך טקסט פשוט ללא תמונות
  SRT, TXT           הקובץ נשלח כמסמך וורד פשוט והתרגום נשמר בפורמט המקורי
  --format EXT       בחירת סיומת הפלט ללא נקודה
  --format docx      לכתוביות או לטקסט, שמירת מסמך וורד כפי שהתקבל מגוגל
  --formats          הצגת הפורמטים וההמרות הנתמכים בגרסה זו
  --details          הוספת הדרישות והמגבלות לרשימת הפורמטים

  התרגום נעשה בהעלאת מסמכים בלבד, ללא חלוקה למקטעי טקסט וללא הוספת סימונים.
  אם ההעלאה נכשלת אין שיטת תרגום חלופית.
  גוגל עשויה לשנות תגים או מספרים. הכלי אינו מתקן אותם ולכן חשוב לבדוק את הפלט.

דריסת קבצים
  כברירת מחדל קבצים קיימים מוגנים מפני דריסה.
  --overwrite        החלפת פלט קיים בלבד. קובץ המקור לעולם לא יוחלף

רמת פירוט
  כברירת מחדל מוצגים ההתקדמות והסיכום. אפשר לבחור לכל היותר אפשרות אחת:
  -q, --quiet        הצגת שגיאות ואזהרות חיוניות בלבד
  -v, --verbose      הצגת פרטי אבחון וזמני ביצוע לכל שלב

אבחון ופתרון תקלות
  --timeout SECONDS  זמן מרבי לכל פעולת דפדפן בשניות. טווח: 1–3600. ברירת מחדל: 45
  --version          גרסה
  -h, --help         הצגת מדריך השימוש
  --help-lang en|he  בחירת שפת העזרה בלבד. ברירת המחדל היא אנגלית

  התקנה: הוראות התקנה והורדת קובץ ZIP זמינות בכתובת
  https://github.com/David-Abravanel/TRANS
  לאחר חילוץ הקובץ ניתן להריץ מתיקיית הפרויקט:
  .\install.ps1
  אם ההעלאה נכשלה, יש לבדוק את כרום ואת החיבור לרשת ולנסות שוב עם פירוט מלא.
  דרישה לכניסה לחשבון, להסכמה או לאימות אנושי עוצרת את הפעולה."""


def guide(language="en"):
    return (HE if language == "he" else EN).format(usage=USAGE, examples=EXAMPLES)
