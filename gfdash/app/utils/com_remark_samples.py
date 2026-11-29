"""
所見の解析を評価するためのサンプルと期待値。

どのモデルなら実用になるかを、目視ではなく数で判断するために使う。
モデルの出力を人が見比べると、印象で決まってしまい、比較のたびに
基準が揺れる。

サンプルには**施設を特定できる記述を入れないこと。** 公開版に含まれる
ファイルであり、実際の所見をそのまま置くと外部へ出る。自社の実例で
試したい場合は --remark-file を使う。

期待値は「モデルがどう答えるべきか」ではなく「間違えてはいけない点」を
書く。文章表現はモデルごとに違って構わない。
"""

# 期待値の書き方
#   min_events      最低これだけ抽出してほしい件数
#   max_events      これを超えたら分解しすぎ（None なら上限なし）
#   expect_end_none 終了日を埋めてはいけない（推測の禁止を守れているか）
#   expect_no_factor 係数を出してはいけない（数量の手がかりが無い）
#   expect_factor   係数を出してほしい（数量が明記されている）
SAMPLES = [
    {
        'key': 'period_with_rate',
        'title': '期間と数量が明記',
        'text': '10月1日から10月31日まで、近隣で大規模な工事が行われます。'
                '工事関係者の利用が見込まれ、来場者数は1割ほど増えると予想します。',
        'expect': {'min_events': 1, 'max_events': 2, 'expect_factor': True},
    },
    {
        'key': 'no_end_date',
        'title': '終了日が書かれていない',
        'text': '8月24日から近隣の施設が改修工事のため休業に入ります。'
                '再開の時期は未定です。来場者数は最大1割ほど増える可能性があります。',
        'expect': {'min_events': 1, 'max_events': 2, 'expect_end_none': True},
    },
    {
        'key': 'no_quantity',
        'title': '数量の手がかりがない',
        'text': '来月、近隣に新しい商業施設が開業する予定です。'
                '来場者数への影響がどの程度になるかは分かりません。',
        'expect': {'min_events': 1, 'max_events': 2, 'expect_no_factor': True},
    },
    {
        'key': 'multi_events',
        'title': '1つの所見に複数の出来事',
        'text': '10月上旬に近隣へ競合施設が開業する予定です。同規模の施設のため、'
                '影響は数%程度の減少と見込みます。'
                'また10月15日にボールを全数交換します。',
        'expect': {'min_events': 2, 'max_events': 4},
    },
    {
        'key': 'note_only',
        'title': '来場者数に関係しない出来事',
        'text': '9月中に事務所の空調設備を更新します。営業時間や設備の利用に'
                '影響はありません。',
        'expect': {'min_events': 1, 'max_events': 2, 'expect_no_factor': True},
    },
]


def com_get_remark_samples():
    return SAMPLES


# 本文の検査（com_check_grounding）の「開始日と終了日が同じ」指摘の判定例（github #43）。
#
# モデルの出力ではなく検査の判定を確かめるもので、イベントは解析が正しく
# 読んだ前提の値を置く。flag は「開始日を複写した可能性」の指摘が出るべきか。
# 検査を変えたら com_check_grounding_samples() で確かめる
GROUNDING_SAMPLES = [
    # 日付が1つで、始まり・終わりを示す語が無い → 1日だけの出来事
    {'text': '8/1にメンテナンスの為休業する。', 'start': '2026-08-01', 'flag': False},
    {'text': '8/22(土)試打会を行う。', 'start': '2026-08-22', 'flag': False},
    {'text': '8月1日は営業時間を短縮する。', 'start': '2026-08-01', 'flag': False},
    # 複数の出来事: 項目ごとに見る（本文全体では日付が3つ）
    {'text': '8月1日から8月31日まで夏祭り期間。\n・8/15は花火大会のため夜の来場が減る見込み。',
     'start': '2026-08-15', 'flag': False},
    # 時刻の「より」「まで」は、期間の始まり・終わりではない
    {'text': '11/12(木)メンテナンスのため15時より営業開始。', 'start': '2026-11-12', 'flag': False},
    {'text': '8/1は17時まで営業する。', 'start': '2026-08-01', 'flag': False},
    # 月をゼロ埋めした書き方
    {'text': '01/24(土)試打会。', 'start': '2026-01-24', 'flag': False},
    # 1日だけと明記（以前から指摘しない）
    {'text': '8/1当日のみ営業時間を延長する。', 'start': '2026-08-01', 'flag': False},
    # 始まりだけが書かれている → 終わりは読めない（指摘する）
    {'text': '8/1から改装工事を行う。', 'start': '2026-08-01', 'flag': True},
    {'text': '8/1〜改装工事。', 'start': '2026-08-01', 'flag': True},
    {'text': '5/29-31は各日クーポンを配信。', 'start': '2026-05-29', 'flag': True},
    # その日付に触れていない（「上旬から」を 8/1 と読んだ） → 指摘する
    {'text': '8月上旬から改装工事を予定。', 'start': '2026-08-01', 'flag': True},
    # 同じ項目に日付が2つ → 期間かもしれない（指摘する）
    {'text': '8/1、8/2に休業する。', 'start': '2026-08-01', 'flag': True},
]


def com_check_grounding_samples():
    """GROUNDING_SAMPLES を検査に通し、期待と違ったものを返す（空なら全部合っている）"""
    from .com_remark import EVENT_TYPE_PERIOD, com_check_grounding

    wrong = []
    for sample in GROUNDING_SAMPLES:
        event = {'name': '見本', 'type': EVENT_TYPE_PERIOD,
                 'start_date': sample['start'], 'end_date': sample['start']}
        messages = [m for f in com_check_grounding(sample['text'], [event]) for m in f['messages']]
        flagged = any('開始日を複写' in m for m in messages)
        if flagged != sample['flag']:
            wrong.append({'text': sample['text'], 'expected': sample['flag'], 'got': flagged})
    return wrong
