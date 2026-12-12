"""
所見の自由文を、補正定義(events)へ変換する。

AIの役割は「自然言語 → 構造化データの変換」に限る。予測モデルの
ハイパーパラメータを触らせない。数値を動かしても因果が説明できず、
過学習かどうか判別できないため。

この処理は任意である。推論エンジンを用意できない環境では、所見メンテナンス
画面から同じ形を手で入力すれば同じ経路で補正が効く。com_remark の検証は
どちらの経路から来ても通るので、出力の信頼性はここではなく検証側が担保する。
"""

import json
import re
import sys

from django.conf import settings

from .com_llm import LlmUnavailable, com_get_llm_client
from .com_remark import (
    EVENT_TYPE_NOTE, EVENT_TYPES, FACTOR_MAX, FACTOR_MIN, com_closure_kind, com_event_has_quantity,
)

# 解析プロンプトの版。文面の構成を変えたら上げること。
#
# v0.2.0: 終了日の推測を禁じた。v0.1.0 は period に終了日を必須としており、
#         終わりが書かれていない所見に対して開始日を複写する挙動を誘発した。
# v0.3.0: 休業・営業時間の変更の扱いを決めた（github #42）。終日休業に係数 0.0 を出して
#         範囲外で解析が失敗した。時間帯の区切りに合う変更は計画休業の印と二重に効いた
# v0.4.0: 天候の見込みと、時間帯に限った影響は、数量があっても記録のみにした（github #44）。
#         「猛暑日が多くなる予報。昼の来場は2割ほど減りそう」に、ほぼすべてのモデルが
#         1日全体の係数 0.8 を置いた。気温は予測モデルの回帰変数で、係数は1日全体に掛かる
PARSE_PROMPT_VERSION = "v0.4.0"

# 解析に使うコンテキスト長の上限。
#
# レポート生成と違い、入力は数行の所見で出力も小さなJSONにとどまる。
# 大きく取っても速度を損なうだけなので、既定値より小さい場合はそちらを使う。
PARSE_NUM_CTX = 4096

PROMPT_TEMPLATE = """あなたはゴルフ練習場の運営データを扱うアシスタントです。
運営者が書いた「所見」を読み取り、来場者数の予測に反映できる形へ変換してください。

【対象月】{target_month}

【所見】
{remark_text}

【出力の形式】
次のJSONだけを出力してください。説明文やコードブロックの記号は付けないでください。

{{"events": [
  {{
    "name": "イベント名（簡潔に）",
    "type": "{types}",
    "start_date": "YYYY-MM-DD",
    "end_date": "YYYY-MM-DD",
    "factor_mid": 1.00,
    "factor_low": 1.00,
    "factor_high": 1.00,
    "rationale": "その係数にした理由",
    "use_for_forecast": true,
    "use_for_report": true
  }}
]}}

【変換のルール】
1. type の意味
   - level_shift: 元に戻らない恒久的な変化（競合の開店・閉店など）。end_date は null
   - period: 終わる時期が所見に書かれている変化（工事やイベントなど）
   - note: 来場者数への影響が読めない出来事。係数は3つとも null にする
2. **終了日を推測して埋めないでください。**
   所見に終わりの時期が書かれていない場合は end_date を null にします。
   開始日を終了日に複写してはいけません。1日だけの出来事に変わってしまいます。
   終わりが書かれていない出来事は period のまま end_date を null にして構いません。
   人が確認して補います。
3. 係数は「通常を1.00とした倍率」です。増えるなら1より大きく、減るなら小さくします。
   factor_low <= factor_mid <= factor_high の順にしてください。
   範囲は {factor_min} 〜 {factor_max} です。この範囲を超える値は出さないでください。
4. **所見に数量の手がかりが無い場合は、係数を推測しないでください。**
   type を note にし、係数は null にします。根拠のない数値は害になります。
5. rationale には、所見のどの記述からその判断をしたかを書いてください。
6. 日付が月までしか分からない場合は、その月の初日を開始日にします。
   終わりが書かれていなければ end_date は null のままにします。
7. 予測に関係しない出来事（設備の更新など）も、レポートの材料になるので
   note として残してください。
8. 休業・営業時間の変更は、変わり方で扱いを分けてください。
   - 終日休業: type を note にし、係数は3つとも null にします。**係数 0.0 は出さないでください。**
     休業は休業・祝日カレンダーの印で予測に反映します。
   - 朝・昼・夜の区切り（12時・17時）や、営業の始まり・終わり（8時・23時）で変わる変更
     （「17時より営業開始」「17時で閉店」など）: type を note にし、係数は null にします。
     rationale に「休業・祝日カレンダーに計画休業の印を付ける」と書いてください。
   - 区切りの途中で変わる変更（「15時より営業開始」「14時で閉店」など）: 所見に数量があれば、
     その日の来場者数への影響を係数にしてください。数量が無ければ note にします。
9. 天候の見込み（猛暑・冷夏・暖冬・長雨・台風などの予報や見通し）は、所見に数量があっても
   type を note にし、係数は3つとも null にしてください。気温の影響は予測モデルが扱っています。
10. 影響が時間帯に限られる出来事（「昼の来場が減る」「夜だけ混む」など）は、係数が1日全体に
   掛かるため表せません。所見に数量があっても type を note にし、係数は null にしてください。
   ただし営業時間の変更で、その日の来場者数全体への影響が書かれている場合（「当日は4割減」など）は 8. に従います。
11. 所見が空、または変換できる内容が無い場合は {{"events": []}} と出力してください。

JSONのみを出力してください。"""


# 日次備考の要約プロンプトの版。文面の構成を変えたら上げること。
#
# v0.2.0: 出力の例を1行示し、「その他」の分類を廃止した。v0.1.0 では記号や
#         日付の形式がモデルごとに揺れ、あるモデルは天候による休業を「その他」へ
#         誤分類して理由と時刻を本文から落とした。分類を求めると誤分類が起きる。
# v0.2.1: 休業の範囲を印のとおりに書くよう明記した。時間帯の休業を「終日休業」と
#         言い換えるモデルが2つあった。印の側にも営業している時間帯を添えた。
SUMMARY_PROMPT_VERSION = "v0.2.1"

# 要約は入力も出力も小さい。解析と同じ上限で足りる
SUMMARY_NUM_CTX = PARSE_NUM_CTX

SUMMARY_PROMPT_TEMPLATE = """あなたはゴルフ練習場の運営データを扱うアシスタントです。
運営者が日々書き残した備考を読み、月次のレビュー所見の下書きを作ってください。

【対象月】{target_month}

【日次備考】
{memo_lines}

【出力の形】
1日1行の箇条書きです。次の形にそろえてください。

・06/05(木)：台風接近のため 20:00 に営業終了

【書き方】
1. 来場者数に影響しそうな出来事を拾ってください。
   休業、臨時休業、特別営業、天候による影響、設備の不調、イベント、料金の変更など。
2. **日付・時刻・人数・理由は備考に書かれたとおり残してください。** 短くまとめる
   ために落とさないでください。同じ出来事が複数日にわたる場合だけ
   「06/05(木)〜06/07(土)」のように1行にまとめます。
3. 角括弧の印（[終日休業] など）は文章にしてください。印をそのまま写さないでください。
   **休業の範囲は印のとおりに書いてください。** 「（夜は営業）」のように営業している
   時間帯が書かれている日は終日休業ではありません。終日休業と書かないでください。
4. **備考に書かれていないことは書かないでください。** 原因や影響を推測して
   補わないでください。来場者数の増減も、備考に書かれていなければ書きません。
5. **人名は書かないでください。** 「担当者」「講師」「お客様」のように役割で表します。
6. 来場者数に関係しない事務的な記録（発注、書類の提出など）は省いてください。
   見出しや「その他」の行は作らないでください。
7. 前置きや説明は付けず、箇条書きだけを出力してください。

箇条書きのみを出力してください。"""


def com_build_summary_prompt(pTargetMonth, pMemoLines):
    return SUMMARY_PROMPT_TEMPLATE.format(
        target_month=pTargetMonth.strftime('%Y年%m月'),
        memo_lines='\n'.join(line['text'] for line in pMemoLines),
    )


def com_summarize_memos(pTargetMonth, pMemoLines, pModel=None, pTimeout=None,
                        pOnProgress=None, pOnText=None):
    """
    日次備考を要約して、所見の下書きの文章を返す。

    戻り値は (text, info)。保存はしない。出力は本文の textarea へ挿入され、
    人が読んで直してから保存する。要約は原文の言い換えであり、AI の推測が
    混ざる余地は解析より小さいが、備考に無い因果を補う癖はどのモデルにもある。
    挿入前に目で通す一段は外さない。
    """
    client = com_get_llm_client()

    model = pModel or getattr(settings, 'OLLAMA_MODEL', '')
    if not model:
        raise RemarkParseError('AIモデルが設定されていません。')

    timeout = pTimeout or getattr(settings, 'OLLAMA_TIMEOUT', 300)
    num_ctx = min(SUMMARY_NUM_CTX, getattr(settings, 'OLLAMA_NUM_CTX', SUMMARY_NUM_CTX))

    prompt = com_build_summary_prompt(pTargetMonth, pMemoLines)

    sub_ensure_alive(client, pOnProgress)

    if pOnProgress:
        pOnProgress('モデルを読み込んでいます（初回や大きなモデルでは時間がかかります）...')

    load_seconds = client.preload(model, max(timeout, 600))

    if pOnProgress:
        if load_seconds is None:
            pOnProgress('モデルの読み込み状況は取得できません。そのまま要約へ進みます。')
        else:
            pOnProgress(f'モデルの読み込みが完了しました（{load_seconds:.1f}秒）。')
        pOnProgress('備考の要約を依頼しています...')

    try:
        # 思考は無効。言い換えの作業で恩恵が無く、文脈を埋めて本文が空になる
        # 事象を避ける。文章は出来た端から流す（待つ間に何も起きないと止まって
        # 見える）
        result = client.generate(prompt, model, num_ctx, timeout, False,
                                 pOnText is not None, pOnText=pOnText)
    except Exception as e:
        raise RemarkParseError(f'{client.name} の呼び出しに失敗しました: {e}')

    text = (result.text or '').strip()
    if not text:
        raise RemarkParseError('AIが応答を返しませんでした。')

    info = {
        'model': model,
        'engine': client.name,
        'prompt_version': SUMMARY_PROMPT_VERSION,
        'finish_reason': (result.stats or {}).get('finish_reason'),
    }
    return text, info


class RemarkParseError(Exception):
    """解析結果を扱えないときに投げる。利用者へそのまま見せる文面にする"""


def sub_ensure_alive(pClient, pOnProgress):
    """
    推論サーバが応答するかを、モデルの読み込みの前に確かめる（github #46）。

    読み込み（最大600秒）と生成（OLLAMA_TIMEOUT）は長く待つので、サーバを起動し
    忘れていると、そのまま何分も固まったように見える。数秒で分かるようにする
    """
    if pOnProgress:
        pOnProgress('推論サーバに接続しています...')
    try:
        pClient.ensure_alive()
    except LlmUnavailable as e:
        raise RemarkParseError(str(e))


def com_build_parse_prompt(pRemarkText, pTargetMonth):
    """所見を構造化させるプロンプトを組み立てる"""
    return PROMPT_TEMPLATE.format(
        target_month=pTargetMonth.strftime('%Y年%m月'),
        remark_text=(pRemarkText or '').strip() or '（記載なし）',
        types='/'.join(EVENT_TYPES),
        factor_min=FACTOR_MIN,
        factor_max=FACTOR_MAX,
    )


def com_parse_remark_with_ai(pRemarkText, pTargetMonth, pModel=None, pTimeout=None,
                             pOnProgress=None, pClient=None):
    """
    所見を解析して events の生データを返す。

    戻り値は (raw_events, info)。raw_events はこのあと com_normalize_events に
    かける前提の未検証データ。ここで検証しないのは、手入力と同じ経路を通す
    ためで、検証を二重に持つと片方だけ緩い状態を招く。
    """
    # 既定は設定で選ばれているエンジン。比較のために別のエンジンを
    # 使いたい場合だけ、呼び出し側がクライアントを渡す
    client = pClient or com_get_llm_client()

    model = pModel or getattr(settings, 'OLLAMA_MODEL', '')
    if not model:
        raise RemarkParseError('AIモデルが設定されていません。')

    timeout = pTimeout or getattr(settings, 'OLLAMA_TIMEOUT', 300)
    num_ctx = min(PARSE_NUM_CTX, getattr(settings, 'OLLAMA_NUM_CTX', PARSE_NUM_CTX))

    prompt = com_build_parse_prompt(pRemarkText, pTargetMonth)

    sub_ensure_alive(client, pOnProgress)

    # 生成のAPIはモデルの読み込みが終わるまで何も返さない。先に読み込みだけを
    # 済ませ、その間も動いていることを伝える。読み込みは生成より時間がかかる
    # ことがあるため、タイムアウトは長めに取る
    if pOnProgress:
        pOnProgress('モデルを読み込んでいます（初回や大きなモデルでは時間がかかります）...')

    load_seconds = client.preload(pModel or model, max(timeout, 600))

    if pOnProgress:
        if load_seconds is None:
            pOnProgress('モデルの読み込み状況は取得できません。そのまま解析へ進みます。')
        else:
            pOnProgress(f'モデルの読み込みが完了しました（{load_seconds:.1f}秒）。')
        pOnProgress('所見の解析を依頼しています...')

    try:
        # 思考は無効で呼ぶ。構造を取り出すだけの処理で恩恵が無いうえ、
        # 思考が文脈を埋めきって本文が空になる事象が既に起きている。
        result = client.generate(prompt, model, num_ctx, timeout, False, False)
    except Exception as e:
        raise RemarkParseError(f'{client.name} の呼び出しに失敗しました: {e}')

    # 解析の応答は、後始末（係数を外す・休業を記録に回す）で書き換わる。後から
    # 「AIが何を返したか」を確かめられるよう、ログを有効にしているときは生のまま残す
    # （github #53。残っておらず、係数が誰によって入ったか分からなかった）
    if getattr(settings, 'OLLAMA_LOG_PROMPT', False):
        sys.stdout.write(
            '\n[REMARK PARSE RESPONSE] ======================================\n'
            f'TARGET YM: {pTargetMonth} / ENGINE: {client.name} / MODEL: {model}'
            f' / PROMPT: {PARSE_PROMPT_VERSION}\n'
            '--------------------------------------------------\n'
            f'{result.text}\n'
            '==================================================\n')
        sys.stdout.flush()

    raw_events = sub_drop_guessed_factors(
        sub_closure_factor_to_note(sub_extract_events(result.text), pRemarkText), pRemarkText)

    info = {
        'model': model,
        'engine': client.name,
        'prompt_version': PARSE_PROMPT_VERSION,
        'finish_reason': (result.stats or {}).get('finish_reason'),
    }

    return raw_events, info


# 推測の係数を外したときに根拠へ添える文。画面の聞き返しと対で読まれる
GUESSED_FACTOR_NOTE = '所見に数量が無いため、AI の係数は外した（予測に効かせる場合は画面で見立てを選ぶ）'


def sub_drop_guessed_factors(pRawEvents, pRemarkText):
    """
    所見に数量が無いのに AI が置いた係数を外す（github #45）。

    プロンプトで「数量が無ければ係数を置かない」と指示しても、置くモデルがある
    （qwen3.6-27b はデモの所見9件すべてに置いた）。推測の係数は運営者が考える機会を
    奪うので外し、画面で聞き返す。休業（#42 で記録のみ）はここに来る前に直してある
    """
    out = []
    for raw in pRawEvents or []:
        if (isinstance(raw, dict)
                and any(isinstance(raw.get(k), (int, float)) for k in ('factor_low', 'factor_mid', 'factor_high'))
                and not com_closure_kind(raw, pRemarkText)
                and not com_event_has_quantity(raw, pRemarkText)):
            raw = dict(raw)
            raw.update({'factor_low': None, 'factor_mid': None, 'factor_high': None})
            raw['rationale'] = ' / '.join(p for p in (raw.get('rationale'), GUESSED_FACTOR_NOTE) if p)
        out.append(raw)
    return out


def sub_closure_factor_to_note(pRawEvents, pRemarkText=''):
    """
    休業に範囲外の係数（0.0 など）を付けたイベントを、記録のみに直す（github #42）。

    プロンプトで禁じても、終日休業を「来場0」と読んで係数 0.0 を出すモデルがある。
    係数の範囲（FACTOR_MIN〜）の外なので、そのままだと検証で除外され、出来事そのものが
    消える。休業は計画休業の印で予測に反映するので、係数を外して記録として残す
    """
    out = []
    for raw in pRawEvents or []:
        if isinstance(raw, dict) and com_closure_kind(raw, pRemarkText):
            factors = [raw.get(k) for k in ('factor_low', 'factor_mid', 'factor_high')]
            if any(isinstance(f, (int, float)) and f < FACTOR_MIN for f in factors):
                raw = dict(raw)
                raw.update({'type': EVENT_TYPE_NOTE, 'factor_low': None, 'factor_mid': None,
                            'factor_high': None})
                note = '休業は係数ではなく、休業・祝日カレンダーの計画休業の印で予測に反映する'
                raw['rationale'] = ' / '.join(p for p in (raw.get('rationale'), note) if p)
        out.append(raw)
    return out


def sub_extract_events(pText):
    """
    応答からJSONを取り出す。

    「JSONだけを出せ」と指示しても、コードブロックで囲ったり前置きを付ける
    モデルがある。応答をそのまま json.loads に渡すと、内容は正しいのに
    形式で落ちる。取り出せる範囲は取り出す。
    """
    text = (pText or '').strip()
    if not text:
        raise RemarkParseError('AIが応答を返しませんでした。')

    # ```json ... ``` の囲みを外す
    fenced = re.search(r'```(?:json)?\s*(.+?)\s*```', text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()

    # 前置きが付く場合に備え、最初の { から最後の } までを取る
    start = text.find('{')
    end = text.rfind('}')
    if start < 0 or end <= start:
        raise RemarkParseError(
            'AIの応答からJSONを取り出せませんでした。'
            'モデルを変えるか、所見を短く区切って試してください。')

    try:
        data = json.loads(text[start:end + 1])
    except ValueError as e:
        raise RemarkParseError(f'AIの応答がJSONとして壊れています: {e}')

    if not isinstance(data, dict) or 'events' not in data:
        raise RemarkParseError('AIの応答に events がありません。')

    events = data.get('events')
    if not isinstance(events, list):
        raise RemarkParseError('AIの応答の events が配列ではありません。')

    return events
