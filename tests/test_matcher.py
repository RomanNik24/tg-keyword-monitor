import unittest

from src.matcher import Matcher


class MorphologyTests(unittest.TestCase):
    def test_case_forms(self):
        m = Matcher(keywords=["вакансия"])
        for text in ("Новая вакансия", "Много вакансий", "О вакансиях", "ВАКАНСИЮ ищу"):
            self.assertTrue(m.match(text).matched, text)

    def test_keyword_in_any_form(self):
        m = Matcher(keywords=["вакансии"])
        self.assertTrue(m.match("одна вакансия").matched)

    def test_verb_forms(self):
        # Совершенный и несовершенный вид — разные слова: продать ≠ продавать.
        m = Matcher(keywords=["продать", "продавать"])
        self.assertTrue(m.match("Продаю велосипед").matched)
        self.assertTrue(m.match("продам недорого").matched)
        self.assertTrue(m.match("продали вчера").matched)

    def test_no_false_substring(self):
        m = Matcher(keywords=["кот"])
        self.assertFalse(m.match("который час").matched)
        self.assertTrue(m.match("видел котов").matched)

    def test_phrase(self):
        m = Matcher(keywords=["удалённая работа"])
        self.assertTrue(m.match("Ищу удаленную работу в IT").matched)
        self.assertFalse(m.match("работа не удалённая").matched)

    def test_yo(self):
        m = Matcher(keywords=["ёлка"])
        self.assertTrue(m.match("купил елку").matched)

    def test_spans_point_to_original_text(self):
        text = "Срочно: ВАКАНСИЯ Python"
        result = Matcher(keywords=["вакансия"]).match(text)
        self.assertEqual([text[s:e] for s, e in result.spans], ["ВАКАНСИЯ"])

    def test_latin_and_numbers(self):
        m = Matcher(keywords=["iPhone 15"])
        self.assertTrue(m.match("продаю iphone 15 pro").matched)
        self.assertFalse(m.match("продаю iphone 14").matched)

    def test_hyphenated(self):
        m = Matcher(keywords=["санкт-петербург"])
        self.assertTrue(m.match("Офис в Санкт-Петербурге").matched)


class ExcludeAndRegexTests(unittest.TestCase):
    def test_exclude_word_blocks(self):
        m = Matcher(keywords=["вакансия"], exclude_words=["реклама"])
        result = m.match("Вакансия! Рекламу не предлагать")
        self.assertFalse(result.matched)
        self.assertEqual(result.excluded_by, "реклама")

    def test_regex(self):
        m = Matcher(regex=[r"\b\d{3,}\s?(руб|₽)"])
        result = m.match("Цена 5000 руб")
        self.assertTrue(result.matched)

    def test_invalid_regex(self):
        with self.assertRaises(ValueError):
            Matcher(regex=["(oops"])

    def test_empty_text(self):
        self.assertFalse(Matcher(keywords=["a"]).match("").matched)

    def test_no_match(self):
        self.assertFalse(Matcher(keywords=["вакансия"]).match("Просто текст").matched)


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.m = Matcher(
            exclude_words=["набираю учеников"],
            rules=[(["информатика"], []), (["математика"], ["егэ", "профильный"])],
        )

    def test_rule_exclude_only_blocks_its_rule(self):
        self.assertTrue(self.m.match("Нужен репетитор по информатике, ЕГЭ").matched)
        result = self.m.match("Нужен репетитор по математике, ЕГЭ")
        self.assertFalse(result.matched)
        self.assertEqual(result.excluded_by, "егэ")

    def test_other_rule_still_matches(self):
        result = self.m.match("Математика и информатика, подготовка к ЕГЭ")
        self.assertTrue(result.matched)
        text = "Математика и информатика, подготовка к ЕГЭ"
        self.assertEqual([text[s:e] for s, e in result.spans], ["информатика"])

    def test_rule_without_exclude(self):
        self.assertTrue(self.m.match("Ищу репетитора по математике, 7 класс").matched)
        self.assertFalse(self.m.match("Профильная математика").matched)

    def test_hyphen_and_negated_ege(self):
        self.assertTrue(self.m.match("ОГЭ-математика").matched)
        self.assertTrue(self.m.match("Математика, не ЕГЭ").matched)
        for text in (
            "Математика-ЕГЭ",
            "Математика, не ЕГЭ или всё-таки ЕГЭ",
            "Математика, не только ЕГЭ",
            "Математика, не. ЕГЭ",
            "Математика, не\nЕГЭ",
        ):
            self.assertFalse(self.m.match(text).matched, text)

    def test_global_exclude_wins(self):
        self.assertFalse(self.m.match("Набираю учеников на информатику").matched)


class SubstringModeTests(unittest.TestCase):
    def test_substring(self):
        m = Matcher(keywords=["Вакан"], use_morphology=False)
        result = m.match("Есть ВАКАНСИЯ")
        self.assertTrue(result.matched)
        self.assertEqual(result.spans, ((5, 10),))

    def test_substring_exclude(self):
        m = Matcher(keywords=["работа"], exclude_words=["спам"], use_morphology=False)
        self.assertFalse(m.match("работа спам").matched)


if __name__ == "__main__":
    unittest.main()
