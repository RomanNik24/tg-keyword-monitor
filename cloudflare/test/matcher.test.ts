import assert from 'node:assert/strict';
import { test } from 'node:test';
import { formatMessage } from '../src/format.ts';
import { Matcher, stem } from '../src/matcher.ts';

const tutoringMatcher = new Matcher({
  rules: [
    { keywords: ['информатика', 'инфа', 'python', 'it', 'ит', 'айти', 'кодинг'] },
    {
      keywords: ['математика', 'алгебра', 'геометрия'],
      exclude_words: ['егэ', 'профильная математика'],
    },
  ],
  exclude_words: ['набираю учеников'],
});

test('стеммер сводит падежи к одной основе', () => {
  for (const group of [
    ['математика', 'математике', 'математики', 'математику', 'математикой'],
    ['информатика', 'информатике', 'информатики', 'информатику'],
    ['алгебра', 'алгебре', 'алгебру', 'алгебры'],
    ['геометрия', 'геометрии', 'геометрию'],
    ['репетитор', 'репетитора', 'репетиторов'],
  ]) {
    assert.equal(new Set(group.map(stem)).size, 1, group.join(','));
  }
  assert.equal(stem('python'), 'python');
});

test('правила мониторинга включают информатику и Python', () => {
  assert.ok(tutoringMatcher.match('Нужен репетитор по информатике, 9 класс').matched);
  assert.ok(tutoringMatcher.match('Информатика ЕГЭ, 11 класс').matched);
  assert.ok(tutoringMatcher.match('Ищу преподавателя Python для школьника').matched);
});

test('правила мониторинга исключают математику ЕГЭ', () => {
  assert.ok(tutoringMatcher.match('Нужен репетитор по математике, 7 класс').matched);
  assert.ok(tutoringMatcher.match('Алгебра и геометрия, 8 класс').matched);
  const ege = tutoringMatcher.match('Математика ЕГЭ профиль, 11 класс');
  assert.equal(ege.matched, false);
  assert.ok(ege.excludedBy);
  assert.equal(tutoringMatcher.match('Профильная математика').matched, false);
});

test('дефис разделяет слова, а «не ЕГЭ» не блокирует математику', () => {
  const text = 'ОГЭ-математика, не ЕГЭ';
  const result = tutoringMatcher.match(text);
  assert.deepEqual(result.spans.map(([start, end]) => text.slice(start, end)), ['математика']);
  assert.equal(tutoringMatcher.match('Математика-ЕГЭ').matched, false);
  assert.equal(tutoringMatcher.match('Математика, не ЕГЭ или всё-таки ЕГЭ').matched, false);
  assert.equal(tutoringMatcher.match('Математика, не только ЕГЭ').matched, false);
  assert.equal(tutoringMatcher.match('Математика, не. ЕГЭ').matched, false);
  assert.equal(tutoringMatcher.match('Математика, не\nЕГЭ').matched, false);
});

test('разговорные варианты информатики срабатывают целыми словами', () => {
  for (const text of ['Пробник по инфе', 'IT-репетитор', 'Преподаватель ИТ', 'Занятия по айти', 'Кодинг для школьников']) {
    assert.ok(tutoringMatcher.match(text).matched, text);
  }
  assert.equal(tutoringMatcher.match('Нужен аудит, учебник на GitHub').matched, false);
});

test('прочее отсекается', () => {
  assert.equal(tutoringMatcher.match('Нужен репетитор по физике').matched, false);
  assert.equal(tutoringMatcher.match('Набираю учеников на информатику').matched, false);
  assert.equal(tutoringMatcher.match('').matched, false);
});

test('позиции указывают на исходный текст', () => {
  const text = 'Срочно: ИНФОРМАТИКА, Python';
  const result = tutoringMatcher.match(text);
  assert.deepEqual(result.spans.map(([s, e]) => text.slice(s, e)), ['ИНФОРМАТИКА', 'Python']);
});

test('нет ложного совпадения по подстроке', () => {
  const m = new Matcher({ keywords: ['кот'] });
  assert.equal(m.match('который час').matched, false);
  assert.ok(m.match('видел котов').matched);
});

test('фразы и регулярки', () => {
  const m = new Matcher({ keywords: ['удалённая работа'], regex: ['\\d{4,}\\s?руб'] });
  assert.ok(m.match('Ищу удаленную работу').matched);
  assert.equal(m.match('работа не удалённая').matched, false);
  assert.ok(m.match('Цена 5000 руб').matched);
});

test('режим подстроки', () => {
  const m = new Matcher({ keywords: ['Вакан'], use_morphology: false });
  assert.deepEqual(m.match('Есть ВАКАНСИЯ').spans, [[5, 10]]);
});

test('формат уведомления совпадает с Python-версией', () => {
  const text = 'a <b> вакансия & c';
  const start = text.indexOf('вакансия');
  const html = formatMessage({ chatTitle: 'Чат <1>', text, spans: [[start, start + 8]], author: 'Ivan', link: 'https://t.me/x/1' });
  assert.equal(html, '🔔 <b>Чат &lt;1&gt;</b>\n👤 Ivan\n\na &lt;b&gt; <b>вакансия</b> &amp; c\n\n<a href="https://t.me/x/1">Открыть сообщение</a>');
  const long = formatMessage({ chatTitle: 'c', text: 'x'.repeat(1050), spans: [[998, 1010]] });
  assert.ok(long.endsWith('</b>…'));
});
