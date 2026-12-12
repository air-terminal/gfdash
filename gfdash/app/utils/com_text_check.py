"""
LLM の本文に紛れた日本語以外の文字・語を見つける（github #50）。

モデルによっては、日本語の文章に簡体字（「减」）・ハングル（「대비」）・英単語
（「slowly」）が混ざる。字の形が近いものは読み流すと気づかないため、プログラムで
見つけて知らせる。直しはしない。置き換えてよい字は限られ、語の混入には効かないため。

検出するのは次の3つ。特定のモデルの出力を読んで足した語の一覧は持たない
（日本語として正しい使い方まで拾うおそれがあるため）。

- 日本語で使わない漢字: cp932 で表せない漢字（簡体字・繁体字の大半）と、cp932 に
  あっても日本語ではまず使わない簡体字。JIS X 0213 の常用漢字の字体は除く
- 日本語のレポートに出ない文字: ハングル・キリル文字など。ピンインのような
  発音記号付きのラテン文字も含める
- 日本語の文中に紛れた英単語: 前後が日本語の、小文字だけの4文字以上の語。
  略語（GW・MAE）や固有名詞（TrackMan）は大文字を含むので拾わない
"""

import re
import unicodedata

# cp932 にあるが、日本語の文章ではまず使わない簡体字（気・個・麼・並・無 の簡体字）
EXTRA_SIMPLIFIED = frozenset('气个么并无')

# cp932 に無いが、JIS X 0213 の常用漢字の字体として日本語で使うもの
JIS2004_OK = frozenset('\U00020B9F剝頰塡')

OTHER_SCRIPTS = ('HANGUL', 'CYRILLIC', 'THAI', 'ARABIC', 'HEBREW', 'DEVANAGARI', 'BOPOMOFO',
                 'LAO', 'KHMER', 'TAMIL', 'BENGALI', 'GEORGIAN', 'ARMENIAN')

# 前後が日本語の、小文字だけの英単語。空白で続く語（sole reason）は1つにまとめる
JA = r'[ぁ-んァ-ヶ一-龠々、。「」（）]'
LATIN_WORD_RE = re.compile(r'(?<=' + JA + r')\s?([a-z]{4,}(?: [a-z]{2,})*)\s?(?=' + JA + r')')

# レポートの末尾に付けるモデルと版の表記（run_llm_analysis）。モデル名は英字なので外す
FOOTER_RE = re.compile(r'\n-{3,}\n\* \*\*Model\*\*.*\Z', re.S)

KIND_NAMES = {'han': '日本語で使わない漢字', 'script': '日本語以外の文字', 'word': '英単語'}

# 前後の文として示す文字数
CONTEXT_CHARS = 12


def sub_char_kind(pChar):
    """'han' / 'script' / None"""
    if pChar in JIS2004_OK:
        return None
    if pChar in EXTRA_SIMPLIFIED:
        return 'han'
    name = unicodedata.name(pChar, '')
    if name.startswith(('CJK UNIFIED IDEOGRAPH', 'CJK COMPATIBILITY IDEOGRAPH')):
        try:
            pChar.encode('cp932')
            return None
        except UnicodeEncodeError:
            return 'han'
    if name.startswith(OTHER_SCRIPTS):
        return 'script'
    if name.startswith('LATIN') and ' WITH ' in name:
        return 'script'
    return None


def sub_context(pText, pStart, pEnd):
    return pText[max(0, pStart - CONTEXT_CHARS):pEnd + CONTEXT_CHARS].replace('\n', ' ').strip()


def com_find_foreign_text(pText, pIgnoreWords=()):
    """
    本文に紛れた日本語以外の文字・語を返す。

    pIgnoreWords は英単語として拾わない語。所見の解析の根拠は、JSON の項目名や値
    （note・null・type など）を指して書かれることがあり、それは混入ではない。

    戻り値は [{'kind': 'han'|'script'|'word', 'text': 見つけた字・語, 'count': 回数,
    'context': 最初に出た箇所の前後}, ...]。出た順。無ければ空。
    続けて出た字（「대비」）は1つの語として返す。
    英単語は表の行（| で始まる）では探さない。表は数値と見出しの語が並び、文ではないため
    """
    text = FOOTER_RE.sub('', pText or '')
    found = {}

    def sub_add(pKind, pValue, pStart, pEnd):
        key = (pKind, pValue)
        if key in found:
            found[key]['count'] += 1
        else:
            found[key] = {'kind': pKind, 'text': pValue, 'count': 1,
                          'context': sub_context(text, pStart, pEnd)}

    i = 0
    while i < len(text):
        kind = sub_char_kind(text[i])
        if kind is None:
            i += 1
            continue
        start = i
        while i < len(text) and sub_char_kind(text[i]) == kind:
            i += 1
        sub_add(kind, text[start:i], start, i)

    offset = 0
    for line in text.splitlines(keepends=True):
        if not line.lstrip().startswith('|'):
            for m in LATIN_WORD_RE.finditer(line):
                if m.group(1) in pIgnoreWords:
                    continue
                sub_add('word', m.group(1), offset + m.start(1), offset + m.end(1))
        offset += len(line)

    return list(found.values())


def com_foreign_text_message(pFindings, pWithContext=True):
    """見つけたものを1行の文にする。ログ・実行の記録・画面で同じ文を使う"""
    parts = []
    for f in pFindings:
        part = f"{f['text']}（{KIND_NAMES[f['kind']]}"
        if f['count'] > 1:
            part += f"、{f['count']}か所"
        part += '）'
        if pWithContext:
            part += f"「…{f['context']}…」"
        parts.append(part)
    return '日本語以外の文字・語が含まれています: ' + ' / '.join(parts)
