<div dir="rtl">

# SRT Fixing

<a href="README.md"><img src="docs/read-english.svg" alt="Read in English" height="36"></a>

يصلح توقيت الترجمات العربية ويحذف أسطر الحقوق، لفيديو واحد أو لمكتبة كاملة. يشتغل على ماك وويندوز وLinux، وكله على جهازك، ويترك ملفاتك الأصلية مثل ما هي.

كثير من الترجمات العربية معمولة لنسخة ثانية من الفيديو، فتطلع متأخرة، أو سرعتها غلط، أو تقفز بعد مشهد محذوف. البرنامج يقارن العربي بالإنجليزي الموجود في نفس الفيديو، ويتأكد من النتيجة على كلام الصوت، ثم يكتب ملفاً مصححاً بجانب الفيديو:

</div>

```
Show S01E03.mkv
Show S01E03.fixed.ar.srt   <- new
```

<div dir="rtl">

مشغل Jellyfin يلقاه من اسمه. في المشغلات الثانية، اختره كترجمة خارجية لو ما طلع لحاله.

## التثبيت

تحتاج macOS أو Linux أو ويندوز 10/11، وPython 3.11 أو أحدث. أول شيء ثبّت pipx:

</div>

```bash
brew install pipx && pipx ensurepath              # macOS
sudo apt install pipx ffmpeg && pipx ensurepath   # Debian, Ubuntu
```

<div dir="rtl">

على ويندوز استخدم PowerShell، وافتح نافذة جديدة بعد كل خطوة عشان يلقى البرامج الجديدة:

</div>

```powershell
winget install --exact --id Python.Python.3.13
```

```powershell
py -m pip install --user pipx; py -m pipx ensurepath
```

<div dir="rtl">

ثم في نافذة جديدة على أي نظام:

</div>

```bash
pipx install https://github.com/Rayan-sh7/srt-fixing/archive/refs/heads/main.zip
```

<div dir="rtl">

للتحديث لاحقاً، شغّل نفس الأمر وأضف <code dir="ltr">--force</code> في آخره.

البرنامج يحتاج ffmpeg. على ماك مع Homebrew وعلى ويندوز، يعرض عليك تثبيته أول مرة تشغله.

أما برنامج Tesseract فاختياري. يقرأ الترجمة الإنجليزية المخزنة كصور (PGS). بدونه يستخدم البرنامج توقيتها فقط، وهذا يكفي غالباً. ومعه تكون المطابقة أدق شوي لكن أبطأ. ولو عندك فيديو يستفيد منه، يقول لك البرنامج كيف تثبته.

## الاستخدام

| الأمر | وش يسوي |
|---|---|
| <code dir="ltr">srt-fixing ~/Movies</code> | يفحص كل جديد أو متغير |
| <code dir="ltr">srt-fixing ~/Movies/film.mkv</code> | فيديو واحد |
| <code dir="ltr">srt-fixing ~/Movies --dry-run</code> | يعرض التقرير بدون كتابة أي ملف |
| <code dir="ltr">srt-fixing ~/Movies --only "Show"</code> | المسارات اللي فيها هذا الاسم فقط |
| <code dir="ltr">srt-fixing ~/Movies --all</code> | يفحص الكل من جديد |
| <code dir="ltr">srt-fixing review ~/Movies</code> | تقرر في الحالات المشكوك فيها |
| <code dir="ltr">srt-fixing embed ~/Movies</code> | يدمج الترجمة المصححة داخل الفيديو |

على ويندوز اكتب مسار المجلد كالعادة، مثل <code dir="ltr">srt-fixing "D:\My Films"</code>.

الطرفية تعرض ملخصاً قصيراً بالإنجليزي، لأن أغلب الطرفيات تخربط العربي إذا اختلط بالأرقام:

</div>

```
$ srt-fixing ~/Movies
13 videos in 2 min
  Fixed 9 | Healthy 3 | Needs your decision 1 | Skipped 0 | Errors 0

Fixed
  Show S01E03
      wrong speed (x0.9590), 12.9s early
      41.0s -> <0.1s off, 96% within 0.5s
      2 credit lines removed
  ...

Full report (Arabic): file:///home/me/Movies/.srt-fixing/runs/20261231-155519.html
```

<div dir="rtl">

التقرير الكامل صفحة ويب بالعربي. تبين حالة كل فيديو قبل وبعد، ووين بالضبط انحذفت أسطر أو فيها شك أو ناقصة. الصفحة ملف واحد ما يحتاج إنترنت. أضف <code dir="ltr">--open</code> عشان تنفتح مباشرة.

![التقرير بأسماء وهمية](docs/report.jpg)

اضغط Ctrl+C للإيقاف. الفيديوهات اللي خلصت محفوظة، والتشغيل الجاي يكمل الباقي.

### مجلد <code dir="ltr">.srt-fixing</code>

بعد فحص أي مجلد بتلقى داخله مجلد اسمه <code dir="ltr">.srt-fixing</code>. ماك وLinux يخفونه، وويندوز يظهره. فيه ملف <code dir="ltr">state.json</code> اللي يتذكر وش انفحص، والتقارير داخل <code dir="ltr">runs</code>. تقدر تحذفه بدون ما تتأثر الفيديوهات ولا الترجمات، بس بيعيد الفحص من الصفر وتروح التقارير القديمة.

## كيف يشتغل

1. **يلقى المسارات:** العربي النصي داخل الفيديو أو ملف <code dir="ltr">.srt</code> بجانبه بنفس الاسم، والإنجليزي النصي أو PGS كمرجع.
2. **يتأكد من المرجع:** كشف الكلام في الصوت يبين إذا الإنجليزي نفسه في مكانه.
3. **يصحح التوقيت:** معادلة واحدة للسرعة والإزاحة، ثم تصحيح محلي للقفزات والانحراف.
4. **يحذف الحقوق:** السطر ينحذف فقط إذا صيغته صيغة حقوق **و**ما له مقابل إنجليزي.
5. **يقبل أو يرفض:** لازم النتيجة تطابق المرجع والصوت، وكل سطر عربي باقٍ يكون مثل ما كان بالحرف. غير كذا ما ينكتب شيء، وينتظر الفيديو قرارك في <code dir="ltr">srt-fixing review</code>.

## الأمان

- الفحص يضيف فقط ملفات <code dir="ltr">.fixed.ar.srt</code> ومجلد <code dir="ltr">.srt-fixing</code>. الأصل يبقى مثل ما هو. وتقرير التجربة (<code dir="ltr">--dry-run</code>) أو الفيديو الواحد ينحفظ في مجلد النظام المؤقت.
- أمر <code dir="ltr">embed</code> هو الوحيد اللي يستبدل الفيديو، ويسألك أول. يسوي نسخة، ويقارن كل مسار قديم مع الأصل ببصمته، وما يستبدل إلا إذا تطابق كل شيء. بعدها ينحذف ملف <code dir="ltr">.fixed.ar.srt</code> لأنه صار داخل الفيديو. كل فيديو يحتاج مساحة فارغة لنسخة كاملة وفوقها 2 GB.

## الحدود المعروفة

- بدون ترجمة إنجليزية، يقبل العربي فقط إذا كان راكب على الكلام أصلاً، وما يقدر يصلحه.
- الترجمة العربية المخزنة كصور ما تتصلح.
- حذف الحقوق يعرف الصيغ العربية والإنجليزية الشائعة، فممكن تبقى صيغة غريبة.
- أمر <code dir="ltr">embed</code> يدعم <code dir="ltr">.mkv</code> و<code dir="ltr">.mp4</code> و<code dir="ltr">.m4v</code>. وعلى ويندوز، سكّر الفيديو في المشغل أول.
- التقرير بالعربي فقط، والطرفية بالإنجليزي فقط.

## الرخصة

[MIT](LICENSE)

</div>
