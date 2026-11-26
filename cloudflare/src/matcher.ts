// Поиск ключевых слов: та же логика, что в src/matcher.py, но вместо pymorphy3
// (его нет в Workers) слова сравниваются по основам (стеммер Портера для русского).

export type Span = [number, number];
export type Rule = { keywords: string[]; exclude_words?: string[] };
export type MatchConfig = {
  rules?: Rule[];
  keywords?: string[];
  exclude_words?: string[];
  regex?: string[];
  use_morphology?: boolean;
};
export type MatchResult = { matched: boolean; spans: Span[]; excludedBy?: string };

type Token = { start: number; end: number; text: string; stem?: string };
type Compiled = string[] | string;
type Phrase = { source: string; compiled: Compiled };

const TOKEN = /[\p{L}\p{N}_]+/gu;
const NEGATION_BEFORE = /(?:^|[^\p{L}\p{N}_])не[^\S\r\n]+$/u;
const WORD_CHAR = /[\p{L}\p{N}_]/u;

const norm = (text: string): string => text.toLowerCase().replace(/ё/g, 'е');

const PERFECTIVE_GERUND = /((ив|ивши|ившись|ыв|ывши|ывшись)|((?<=[ая])(в|вши|вшись)))$/;
const REFLEXIVE = /(с[яь])$/;
const ADJECTIVE = /(ее|ие|ые|ое|ими|ыми|ей|ий|ый|ой|ем|им|ым|ом|его|ого|ему|ому|их|ых|ую|юю|ая|яя|ою|ею)$/;
const PARTICIPLE = /((ивш|ывш|ующ)|((?<=[ая])(ем|нн|вш|ющ|щ)))$/;
const VERB = /((ила|ыла|ена|ейте|уйте|ите|или|ыли|ей|уй|ил|ыл|им|ым|ен|ило|ыло|ено|ят|ует|уют|ит|ыт|ены|ить|ыть|ишь|ую|ю)|((?<=[ая])(ла|на|ете|йте|ли|й|л|ем|н|ло|но|ет|ют|ны|ть|ешь|нно)))$/;
const NOUN = /(а|ев|ов|ие|ье|е|иями|ями|ами|еи|ии|и|ией|ей|ой|ий|й|иям|ям|ием|ем|ам|ом|о|у|ах|иях|ях|ы|ь|ию|ью|ю|ия|ья|я)$/;
const RV = /^(.*?[аеиоуыэюя])(.*)$/;
const DERIVATIONAL = /.*[^аеиоуыэюя]+[аеиоуыэюя].*ость?$/;

/** Основа русского слова; латиница и числа возвращаются как есть. */
export function stem(word: string): string {
  if (!/[а-я]/.test(word)) return word;
  const match = RV.exec(word);
  if (!match || !match[2]) return word;
  const prefix = match[1];
  let rv = match[2];
  let temp = rv.replace(PERFECTIVE_GERUND, '');
  if (temp === rv) {
    rv = rv.replace(REFLEXIVE, '');
    temp = rv.replace(ADJECTIVE, '');
    if (temp !== rv) {
      rv = temp.replace(PARTICIPLE, '');
    } else {
      temp = rv.replace(VERB, '');
      rv = temp === rv ? rv.replace(NOUN, '') : temp;
    }
  } else {
    rv = temp;
  }
  rv = rv.replace(/и$/, '');
  if (DERIVATIONAL.test(rv)) rv = rv.replace(/ость?$/, '');
  temp = rv.replace(/ь$/, '');
  if (temp === rv) {
    rv = rv.replace(/ейше?$/, '').replace(/нн$/, 'н');
  } else {
    rv = temp;
  }
  return prefix + rv;
}

function tokenize(normText: string): Token[] {
  return Array.from(normText.matchAll(TOKEN), (m) => ({
    start: m.index,
    end: m.index + m[0].length,
    text: m[0],
  }));
}

function tokenStem(token: Token): string {
  token.stem ??= stem(token.text);
  return token.stem;
}

export class Matcher {
  private readonly morph: boolean;
  private readonly excludes: Phrase[];
  private readonly rules: Array<{ keywords: Phrase[]; excludes: Phrase[] }>;
  private readonly regex: RegExp[];

  constructor(config: MatchConfig) {
    this.morph = config.use_morphology ?? true;
    this.excludes = this.compileAll(config.exclude_words);
    this.rules = [{ keywords: this.compileAll(config.keywords), excludes: [] }];
    for (const rule of config.rules ?? []) {
      this.rules.push({ keywords: this.compileAll(rule.keywords), excludes: this.compileAll(rule.exclude_words) });
    }
    this.regex = (config.regex ?? []).map((pattern) => new RegExp(pattern, 'giu'));
  }

  private compileAll(phrases: string[] | undefined): Phrase[] {
    return (phrases ?? []).filter((p) => p.trim()).map((source) => ({ source, compiled: this.compile(source) }));
  }

  private compile(phrase: string): Compiled {
    if (!this.morph) return norm(phrase.trim());
    return tokenize(norm(phrase)).map((t) => stem(t.text));
  }

  private find(compiled: Compiled, normText: string, tokens: Token[]): Span[] {
    if (typeof compiled === 'string') {
      const spans: Span[] = [];
      if (!compiled) return spans;
      for (let i = normText.indexOf(compiled); i >= 0; i = normText.indexOf(compiled, i + 1)) {
        spans.push([i, i + compiled.length]);
      }
      return spans;
    }
    const n = compiled.length;
    const spans: Span[] = [];
    if (!n) return spans;
    for (let i = 0; i + n <= tokens.length; i += 1) {
      let ok = true;
      for (let j = 0; j < n && ok; j += 1) ok = tokenStem(tokens[i + j]) === compiled[j];
      if (ok) spans.push([tokens[i].start, tokens[i + n - 1].end]);
    }
    return spans;
  }

  match(text: string | undefined | null): MatchResult {
    if (!text) return { matched: false, spans: [] };
    const normText = norm(text);
    const tokens = this.morph ? tokenize(normText) : [];
    for (const ex of this.excludes) {
      if (this.find(ex.compiled, normText, tokens).length) {
        return { matched: false, spans: [], excludedBy: ex.source };
      }
    }
    const spans = new Map<string, Span>();
    let blockedBy: string | undefined;
    for (const rule of this.rules) {
      const hits = rule.keywords.flatMap((k) => this.find(k.compiled, normText, tokens));
      if (!hits.length) continue;
      const blocker = rule.excludes.find((ex) => {
        const matches = this.find(ex.compiled, normText, tokens);
        if (norm(ex.source.trim()) !== 'егэ') return matches.length > 0;
        return matches.some(([start, end]) =>
          WORD_CHAR.test(normText[end] ?? '') || !NEGATION_BEFORE.test(normText.slice(0, start)),
        );
      });
      if (blocker) blockedBy = blocker.source;
      else for (const s of hits) spans.set(`${s[0]}:${s[1]}`, s);
    }
    for (const rx of this.regex) {
      for (const m of text.matchAll(rx)) {
        if (m[0].length) spans.set(`${m.index}:${m.index + m[0].length}`, [m.index, m.index + m[0].length]);
      }
    }
    const sorted = [...spans.values()].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    if (!sorted.length && blockedBy) return { matched: false, spans: [], excludedBy: blockedBy };
    return { matched: sorted.length > 0, spans: sorted };
  }
}
