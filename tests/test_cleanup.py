import unittest

from srt_fixing.cleanup import is_credit, plain, without_counterpart
from srt_fixing.matching import Match


class Signs(unittest.TestCase):
    def test_plain_undoes_decoration(self):
        self.assertEqual(plain('<font color="red">\u202bتــــرجــــمـــــة\u202c</font>\n {\\an8}فُلان'), "ترجمة\nفلان")

    def test_credits(self):
        for text in ("ترجمة فلان الفلاني", 'ترجمة "سامي العلي"', "تــرجــمــة\nفلان", "ABC+ ترجمة", "..XyZ...سحب وتعديل",
                     "توقيت\nsomeone", "تمت الترجمة بواسطة\nفلان", "ترجمة و تعديل\nفلان - د. فلان", "ترجمه: فلان",
                     "تابعونا على Facebook.com/abc", "Email: a.b@example.com", "Re-Synced By: abc", "www.example.com",
                     "مع تحيات\nتجمع فلان", "ترجمة وتعديل\n\"سامي ! د. نور ! علي\"", ": إستخراج وتعديل\nSomeTv", "استخراج و تعديل فلان",
                     "الى اللقاء في الحلقة القادمة\nترجمة - سامي العلي", "مع تحيات\n\"تجمع فلان\"\nسامي ! نور ! علي", 'ترجمة "سامي"\n..XyZ...سحب وتعديل'):
            self.assertTrue(is_credit(text), text)

    def test_dialogue(self):
        for text in ("عــام 2043", "الموسم الأول\nالحلقة السابعة", "سحبت كلامي", "سحب المكتب ذلك العرض", "", "OK",
                     "الترجمة الحرفية هي شخص طماع", "توقيت سيئ يا صديقي", "رائع. توقيت مثالي.", "هذا توقيت جيد، هذا...",
                     "وتعديل أقوالها بعد شهرين\nمن الاستجواب", "انقر على \"اعرض الترجمة\"", "أحتاج إلى ترجمة هذه الرسالة",
                     "ستجد الحل في كتابه\nترجمة أ. (فلان) للرواية", "ترجمة هذه الرسالة صعبة جداً علي الآن",
                     "ما رأيك؟\nترجمة فلان", "ترجمة وتعديل النص صعب!", "أريد أمرين\nالترجمة - 2", "استخراج البيانات"):
            self.assertFalse(is_credit(text), text)

    def test_without_counterpart(self):
        matches = [Match(slice(0, 1), slice(0, 1), True), Match(slice(1, 3), slice(1, 1), False),
                   Match(slice(3, 4), slice(1, 2), False), Match(slice(4, 4), slice(2, 3), False)]
        self.assertEqual(without_counterpart(matches), {1, 2, 3})


if __name__ == "__main__":
    unittest.main()
