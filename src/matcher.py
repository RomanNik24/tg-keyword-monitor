from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

_TOKEN = re.compile(r"\w+")
_NEGATION_BEFORE = re.compile(r"(?<!\w)не[^\S\r\n]+$")
_WORD_CHAR = re.compile(r"\w")

Span = tuple[int, int]


def _norm(text: str) -> str:
    # lower() и замена ё→е не меняют длину строки, поэтому позиции совпадают с оригиналом.
    return text.lower().replace("ё", "е")


@lru_cache(maxsize=1)
def _analyzer():
    import pymorphy3

    return pymorphy3.MorphAnalyzer()


@lru_cache(maxsize=100_000)
def _word_lemmas(word: str) -> frozenset[str]:
    """Все возможные начальные формы слова из сообщения (берём с запасом)."""
    if word.isdigit():
        return frozenset((word,))
    forms = {_norm(p.normal_form) for p in _analyzer().parse(word)}
    forms.add(word)
    return frozenset(forms)


@lru_cache(maxsize=10_000)
def _keyword_lemma(word: str) -> str:
    """Начальная форма ключевого слова: только самый вероятный разбор."""
    if word.isdigit():
        return word
    return _norm(_analyzer().parse(word)[0].normal_form)


@dataclass(frozen=True)
class MatchResult:
    matched: bool
    spans: tuple[Span, ...] = ()
    excluded_by: str | None = None


class Matcher:
    """Ищет ключевые слова и фразы с учётом словоформ, минус-слова и регулярки.

    exclude_words блокируют сообщение целиком. rules — пары (keywords, exclude_words):
    минус-слова правила отключают только его собственные ключевые слова."""

    def __init__(
        self,
        keywords=(),
        exclude_words=(),
        regex=(),
        use_morphology: bool = True,
        rules=(),
    ):
        self._morph = use_morphology
        self._excludes = self._compile_all(exclude_words)
        self._rules = [(self._compile_all(keywords), [])]
        self._rules += [(self._compile_all(kw), self._compile_all(ex)) for kw, ex in rules]
        self._regex = []
        for pattern in regex:
            try:
                self._regex.append(re.compile(pattern, re.IGNORECASE))
            except re.error as exc:
                raise ValueError(f"Неверная регулярка {pattern!r}: {exc}") from exc

    def _compile_all(self, phrases) -> list:
        return [(p, self._compile(p)) for p in phrases if p.strip()]

    def _compile(self, phrase: str):
        if self._morph:
            return tuple(_keyword_lemma(t) for t in _TOKEN.findall(_norm(phrase)))
        return _norm(phrase.strip())

    def _find(self, compiled, norm_text: str, tokens) -> list[Span]:
        if not compiled:
            return []
        if not self._morph:
            return [(m.start(), m.end()) for m in re.finditer(re.escape(compiled), norm_text)]
        n = len(compiled)
        spans = []
        for i in range(len(tokens) - n + 1):
            if all(compiled[j] in _word_lemmas(tokens[i + j][2]) for j in range(n)):
                spans.append((tokens[i][0], tokens[i + n - 1][1]))
        return spans

    def _rule_excludes(self, word, compiled, norm_text: str, tokens) -> bool:
        hits = self._find(compiled, norm_text, tokens)
        if _norm(word.strip()) != "егэ":
            return bool(hits)
        return any(
            _WORD_CHAR.match(norm_text, end) or not _NEGATION_BEFORE.search(norm_text, 0, start)
            for start, end in hits
        )

    def match(self, text: str) -> MatchResult:
        if not text:
            return MatchResult(False)
        norm_text = _norm(text)
        tokens = (
            [(m.start(), m.end(), m.group()) for m in _TOKEN.finditer(norm_text)]
            if self._morph
            else []
        )
        for word, compiled in self._excludes:
            if self._find(compiled, norm_text, tokens):
                return MatchResult(False, excluded_by=word)

        spans: set[Span] = set()
        blocked_by = None
        for keywords, excludes in self._rules:
            hits = [s for _, c in keywords for s in self._find(c, norm_text, tokens)]
            if not hits:
                continue
            blocker = next((w for w, c in excludes if self._rule_excludes(w, c, norm_text, tokens)), None)
            if blocker:
                blocked_by = blocker
            else:
                spans.update(hits)
        for rx in self._regex:
            spans.update(m.span() for m in rx.finditer(text) if m.end() > m.start())
        if not spans and blocked_by:
            return MatchResult(False, excluded_by=blocked_by)
        return MatchResult(bool(spans), tuple(sorted(spans)))
