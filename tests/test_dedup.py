import unittest

from src.dedup import Deduplicator


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class DedupTests(unittest.TestCase):
    def test_same_text_is_duplicate(self):
        d = Deduplicator(60, FakeClock())
        self.assertFalse(d.is_duplicate("Привет мир"))
        self.assertTrue(d.is_duplicate("  привет   МИР "))

    def test_yo_normalized(self):
        d = Deduplicator(60, FakeClock())
        d.is_duplicate("ёлка")
        self.assertTrue(d.is_duplicate("елка"))

    def test_expires(self):
        clock = FakeClock()
        d = Deduplicator(1, clock)
        d.is_duplicate("a")
        clock.now += 61
        self.assertFalse(d.is_duplicate("a"))

    def test_disabled(self):
        d = Deduplicator(0, FakeClock())
        d.is_duplicate("a")
        self.assertFalse(d.is_duplicate("a"))


if __name__ == "__main__":
    unittest.main()
