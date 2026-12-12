"""
月次レビューレポートに渡すデータの集計と、その文字列化。

多段版(report_review_staged)の段1〜4が読む。LLM は呼ばない。
天候の材料は report_weather にあり、ここは来場者側の集計と表を持つ。

数値はここで確定させ、プロンプトには「そのまま引用する」よう指示する。
LLM に集計や比率の計算をさせると、転記や割り算で数値が変わる。
表もここで Markdown にしておき、段4には「この表をそのまま使う」と渡す。

月の中の区切りは旬（上旬 1〜10日・中旬 11〜20日・下旬 21日〜末日）。
日付で区切るので、前年の同じ旬と並べて比べられ、年末年始・お盆のように
日付で決まる出来事も両年でそろう。以前の「1日から7日ごと」の週は、一般的な
週（日曜・月曜始まり）と区切りが違い、読み手に違和感があった。暦の週にして
前年を52週前の同じ曜日と比べる案は、日付で決まる出来事がずれるので採らない
（github issue #31）。
旬では両年で曜日の構成が変わるので、旬ごとに土日祝の日数を添える。
曜日構成の違いは、平日/休日の平均のほうでも見る。

比較はすべてここで済ませる。「雨の日は多かったか」「連休は休日平均より
多かったか」を日別の表から LLM に読み取らせると、日を数え間違え、
日付を列挙して終わる。群ごとの平均と差をこちらで出し、LLM には
「どちらが多かったか」を述べさせるだけにする。

月の途中で作るときは「速報」にする（github #47）。当月のデータがある最後の日を
締め日とし、前年・予測・天候も同じ日付の範囲で集計する。途中までの実績を
前年の月全体と比べると、前年比が大きなマイナスになり、まとめもそれを前提に
書かれる。速報のときだけ、月末の見込み（前年並みに必要な残りの来場と、
残りの日数の予測）をコードで計算して添える。月が締まった後に作り直せば、
締め日が月末になり、普通のレポートになる。
"""

import calendar
from collections import defaultdict
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from django.db.models import Sum

from ..models import Ta215Attnd, Ta220Memo, Tz301AttendanceForecast, Tz810Holiday2
from .com_remark import com_memo_marks
from .com_utils import com_get_holiday2_calendars
from .report_weather import DEKAD_NAMES, com_collect_weather, com_day_weather_facts, com_dekad_no

WEEKDAY_JA = '月火水木金土日'

# 客層の推移を見る月数。季節要因を打ち消すため各月の前年同月比で渡す
SEGMENT_TREND_MONTHS = 6

# 「連休」と呼ぶ最小の日数。土日だけでは連休にしない
LONG_HOLIDAY_MIN_DAYS = 3

# 予測とのずれを内訳で示す旬の閾値（予測比の絶対値、%）と、挙げる日数
FORECAST_MISS_PCT = 10
FORECAST_MISS_DAYS = 3

# 休業の印。com_memo_marks が返す「終日休業」「朝・昼計画休業（夜は営業）」等に
# 共通する語。時間帯だけの休業でも母数から除く。半日しか開けていない日を
# 平均に含めると平日平均が下がり、その日を不振と読ませてしまう
CLOSED_WORD = '休業'

# 時間帯の並び。営業の流れどおり朝・昼・夜と並べ、合計は最後
SLOT_KEYS = (('morning', '朝'), ('afternoon', '昼'), ('night', '夜'), ('total', '合計'))

# 日の区分。まとめて「休日」にせず分けて平均を出す。
#
# 第2休日は特定の勤め先の休日で、暦の上では平日。その勤め先が第2休日
# カレンダーで稼働する月〜金の祝日は、土日とは違う動きになる。土日に
# 重なった祝日は普通の土日と同じ動きなので土日に含める。
#
# 第2休日の区分はカレンダーごとに1つで、表にはカレンダーの名称（tz901）で
# 出す。「第2休日」はシステム内の呼び名で、読み手には通じない。
# ENABLE_HOLIDAY2 が無効なら区分そのものが無い（sub_daytype_keys）
DAYTYPE_BASE_KEYS = (('weekday', '平日'), ('weekend', '土日'), ('national', '祝日'))
HOLIDAY2_KEY = 'holiday2_{cls}'
HOLIDAY2_LABEL = '{name}休日'


def com_collect_review_data(pBaseMonth):
    """
    対象月のレビューに必要なデータをまとめて返す。

    戻り値の各項目は sub_render_* が文字列にする。段ごとに必要な部分だけを
    渡すので、1つの dict にまとめても段の独立性は崩れない。
    """
    month_start = pBaseMonth.replace(day=1)
    # 速報なら締め日まで。以降の集計は当月・前年とも、この日付の範囲で揃える
    month_end = com_cutoff_day(month_start)
    prev_start = month_start - relativedelta(years=1)
    prev_end = com_same_day(prev_start, month_end)

    cur_days = sub_daily_attendance(month_start, month_end)
    prev_days = sub_daily_attendance(prev_start, prev_end)
    holidays = sub_holiday_set(month_start, month_end) | sub_holiday_set(prev_start, prev_end)
    marks = sub_marks_by_day(month_start, month_end)
    marks.update(sub_marks_by_day(prev_start, prev_end))

    calendars = com_get_holiday2_calendars()
    daytype_keys = sub_daytype_keys(calendars)
    holidays2 = sub_holiday2_map(prev_start, month_end, calendars)
    nationals = sub_national_holiday_set(prev_start, month_end)

    for row in cur_days + prev_days:
        row['holiday'] = row['day'] in holidays        # 土日または祝日（連休の判定用）
        row['weekend'] = row['day'].weekday() >= 5
        row['national'] = row['day'] in nationals
        row['holiday2'] = holidays2.get(row['day'])     # 第2休日ならカレンダー種別
        row['marks'] = marks.get(row['day'], [])
        row['closed'] = any(CLOSED_WORD in m for m in row['marks'])
        row['daytype'] = sub_daytype_key(row)                # 天候の影響の期待値は同じ区分で取る

    forecast_by_day = sub_forecast_by_day(month_start, month_end)
    forecast_total = sum(forecast_by_day.values())

    daytype_cur = sub_daytype_average(cur_days, daytype_keys)
    weather = com_collect_weather(month_start, month_end, cur_days, prev_start, prev_end, prev_days)
    dekads = sub_dekad_pairs(month_start, month_end, cur_days, prev_days, forecast_by_day)
    totals_cur = sub_totals(cur_days)
    totals_prev = sub_totals(prev_days)

    return {
        'month': month_start,
        'prev_month': prev_start,
        'cutoff': month_end,
        'prev_cutoff': prev_end,
        # 速報（締め日が月末より前）のときだけ、月末の見込み。普通のレポートでは None
        'preliminary': com_preliminary_outlook(
            month_start, month_end, prev_start, totals_cur['total'], totals_prev['total']),
        'cur_days': cur_days,
        'prev_days': prev_days,
        'dekads': dekads,
        'forecast_misses': sub_forecast_misses(dekads, cur_days, forecast_by_day, weather['cur']['flags'], daytype_keys),
        'daytype_keys': daytype_keys,
        'daytype_avg': {
            'cur': daytype_cur,
            'prev': sub_daytype_average(prev_days, daytype_keys),
        },
        'periods': sub_periods(month_start, month_end, cur_days, daytype_cur),
        'segments': sub_segments(month_start, month_end, cur_days, prev_days),
        # 天候は report_weather が集計する（営業時間内の雨、時間帯別、強風・猛暑・冬日・雪）
        'weather': weather,
        'totals': {
            'cur': totals_cur,
            'prev': totals_prev,
            'forecast': round(forecast_total),
        },
    }


# ----------------------------------------------------------------------
# 集計
# ----------------------------------------------------------------------

def sub_month_end(pMonthStart):
    return pMonthStart.replace(day=calendar.monthrange(pMonthStart.year, pMonthStart.month)[1])


def com_cutoff_day(pMonthStart):
    """
    レビューの締め日。当月の来場者データ(ta215)がある最後の日。

    月末までそろっていれば月末で、普通のレポートになる。データが1日も無い月は
    月末とする（比べる相手を切り詰めても意味が無く、490 の警告で止める前提）。
    途中の欠けた日は見ない（休業日は行が無いこともある）。490 の警告と同じ判定
    """
    month_end = sub_month_end(pMonthStart)
    last = Ta215Attnd.objects.filter(
        business_day__range=[pMonthStart, month_end],
    ).order_by('-business_day').values_list('business_day', flat=True).first()
    return last or month_end


def com_same_day(pMonthStart, pDay):
    """
    前年同月の、締め日と同じ日付。2/29 のように前年に無い日は、その月の末日。

    締め日が月末なら前年も月末（2/28 で締まった月を、前年 2/29 の手前で切らない）
    """
    if pDay == sub_month_end(pDay.replace(day=1)):
        return sub_month_end(pMonthStart)
    return pMonthStart.replace(day=min(pDay.day, sub_month_end(pMonthStart).day))


def com_period_label(pStart, pEnd):
    """集計の期間。月の全体なら「2025年11月」、締め日までなら「2025年11月1日〜27日」"""
    if pEnd == sub_month_end(pStart):
        return f'{pStart:%Y年%m月}'
    return f'{pStart:%Y年%m月}{pStart.day}日〜{pEnd.day}日'


def com_preliminary_outlook(pMonthStart, pCutoff, pPrevStart, pActual, pPrevSame):
    """
    速報の月末の見込み。締め日が月末なら（普通のレポート）None。
    計算はすべてここで行い、LLM には書き写させるだけにする。

    pActual / pPrevSame は締め日までの当月の実績と、前年の同じ期間の実績（総来場者）。
    残りの日数は暦日（休業日も含む）。予測も日別に暦日の分を持つので、1日あたりの
    数は同じ母数で比べられる。残りの日に予測の無い日が1日でもあれば、予測を使う
    項目（残りの予測・着地見込み）は出さない。部分の合計を見込みとして読ませない
    （旬の予測と同じ扱い）。前年並みに必要な数は予測に頼らないので、常に出す
    """
    month_end = sub_month_end(pMonthStart)
    if pCutoff >= month_end:
        return None
    remaining_start = pCutoff + timedelta(days=1)
    remaining_days = (month_end - pCutoff).days
    actual = pActual

    prev_rows = sub_daily_attendance(pPrevStart, sub_month_end(pPrevStart))
    prev_month_total = sum(r['total'] for r in prev_rows) if prev_rows else None

    needed = None
    if prev_month_total is not None:
        needed = max(prev_month_total - actual, 0)

    forecast = sub_forecast_by_day(remaining_start, month_end)
    remaining_forecast = round(sum(forecast.values())) if len(forecast) == remaining_days else None
    landing = actual + remaining_forecast if remaining_forecast is not None else None

    return {
        'start': pMonthStart,
        'cutoff': pCutoff,
        'month_end': month_end,
        'days': (pCutoff - pMonthStart).days + 1,
        'remaining_start': remaining_start,
        'remaining_days': remaining_days,
        'actual': actual,
        'prev_same': pPrevSame,
        'prev_month': pPrevStart,
        'prev_month_total': prev_month_total,
        # 締め日までで前年の月全体を超えていれば 0（「もう届いている」）
        'needed': needed,
        'needed_per_day': round(needed / remaining_days) if needed is not None else None,
        'remaining_forecast': remaining_forecast,
        'remaining_forecast_per_day': (round(remaining_forecast / remaining_days)
                                       if remaining_forecast is not None else None),
        'landing': landing,
    }


def sub_daily_attendance(pStart, pEnd):
    """日別の来場者数。朝は早朝を、夜は深夜を含める（軽量版と同じ合算）"""
    rows = []
    for r in Ta215Attnd.objects.filter(business_day__range=[pStart, pEnd]).order_by('business_day'):
        rows.append({
            'day': r.business_day,
            'total': (r.member or 0) + (r.visitor or 0) + (r.school_total or 0),
            'member': r.member or 0,
            'visitor': r.visitor or 0,
            'morning': (r.early_morn or 0) + (r.morning or 0),
            'afternoon': r.afternoon or 0,
            'night': (r.night or 0) + (r.late_night or 0),
        })
    return rows


def sub_holiday_set(pStart, pEnd):
    """土日と祝日の集合。先行予測の休日数え方と同じ基準"""
    days = set()
    d = pStart
    while d <= pEnd:
        if d.weekday() >= 5:
            days.add(d)
        d += timedelta(days=1)

    for r in Ta220Memo.objects.filter(business_day__range=[pStart, pEnd], holiday_flg=True):
        days.add(r.business_day)
    return days


def sub_national_holiday_set(pStart, pEnd):
    """祝日（ta220 の祝日フラグ）の集合。土日と重なる日も含む"""
    return set(Ta220Memo.objects.filter(
        business_day__range=[pStart, pEnd], holiday_flg=True,
    ).values_list('business_day', flat=True))


def sub_daytype_keys(pCalendars):
    """日の区分の (key, 表示名) の並び。第2休日はカレンダーごとに「名称＋休日」で1つ"""
    return list(DAYTYPE_BASE_KEYS) + [
        (HOLIDAY2_KEY.format(cls=cal['cls']), HOLIDAY2_LABEL.format(name=cal['name']))
        for cal in pCalendars]


def sub_holiday2_map(pStart, pEnd, pCalendars):
    """
    第2休日の日 → 区分キー。カレンダーが無い環境では空。

    同じ日が複数のカレンダーで休日なら、tz901 の並びで先のカレンダーに数える
    """
    days = {}
    for cal in reversed(pCalendars):
        key = HOLIDAY2_KEY.format(cls=cal['cls'])
        for day in Tz810Holiday2.objects.filter(
            calendar_cls=cal['cls'], day_cls=Tz810Holiday2.HOLIDAY,
            business_day__range=[pStart, pEnd],
        ).values_list('business_day', flat=True):
            days[day] = key
    return days


def sub_daytype_key(pRow):
    """
    日の区分。重なりは 第2休日 ＞ 土日 ＞ 祝日 ＞ 平日 の順で決める。

    土日に重なった祝日は土日として数える（人の動きは普通の土日と同じ）。
    月〜金の祝日だけが「祝日」になる
    """
    if pRow.get('holiday2'):
        return pRow['holiday2']
    if pRow.get('weekend'):
        return 'weekend'
    if pRow.get('national'):
        return 'national'
    return 'weekday'


def sub_marks_by_day(pStart, pEnd):
    """休業・特別営業の印。#36 の備考の要約と同じ規則"""
    marks = {}
    for r in Ta220Memo.objects.filter(business_day__range=[pStart, pEnd]):
        m = com_memo_marks(r)
        if m:
            marks[r.business_day] = m
    return marks


def sub_dekad_range(pMonthStart, pNo):
    """旬の初日と末日。下旬は月末まで（8〜11日になる）"""
    start = pMonthStart.replace(day=(pNo - 1) * 10 + 1)
    end = sub_month_end(pMonthStart) if pNo == 3 else pMonthStart.replace(day=pNo * 10)
    return start, end


def sub_forecast_by_day(pStart, pEnd):
    """当月の日別予測（tz301 の total）。予測が無い日は入らない"""
    return {
        r.business_day: float(r.yhat)
        for r in Tz301AttendanceForecast.objects.filter(
            business_day__range=[pStart, pEnd], target_cls='total', yhat__isnull=False)
    }


def sub_dekad_pairs(pCurStart, pCutoff, pCurDays, pPrevDays, pForecast):
    """
    旬別の実績・予測・前年。予測は日別の合計で、その旬に予測の無い日があれば
    出さない（部分の合計を旬の予測として読ませない）。

    速報では、締め日より後の旬は出さず、締め日を含む旬は締め日までにする
    （「下旬 11/21〜11/25」）。前年・予測も締め日までしか集計していないので、
    同じ日付の範囲で比べることになる。

    旬は両年で曜日の構成が変わるので、土日祝の日数を両年分添える。下旬は
    月によって8〜11日と長さが変わるので、旬どうしを比べられるよう1日平均も出す。

    平日平均（祝日を除く）と土日祝平均も出す。旬の合計や1日平均は曜日の構成で
    上下するので、平日と土日祝に分けて見られるようにする。母数は日の区分ごとの
    平均（sub_daytype_average）と同じく、休業日と来場0の日を除く。1日平均は
    旬の合計を暦日で割ったもの（旬どうしの規模を比べるため）
    """
    cur = defaultdict(int)
    prev = defaultdict(int)
    cur_off = defaultdict(int)
    prev_off = defaultdict(int)
    cur_rows = defaultdict(list)
    fc = defaultdict(float)
    fc_days = defaultdict(int)
    for r in pCurDays:
        cur[com_dekad_no(r['day'])] += r['total']
        cur_rows[com_dekad_no(r['day'])].append(r)
        if sub_is_off_day(r):
            cur_off[com_dekad_no(r['day'])] += 1
    for r in pPrevDays:
        prev[com_dekad_no(r['day'])] += r['total']
        if sub_is_off_day(r):
            prev_off[com_dekad_no(r['day'])] += 1
    for day, value in pForecast.items():
        fc[com_dekad_no(day)] += value
        fc_days[com_dekad_no(day)] += 1

    dekads = []
    for no in (1, 2, 3):
        d_start, d_end = sub_dekad_range(pCurStart, no)
        if d_start > pCutoff:
            break
        full_end = d_end
        d_end = min(d_end, pCutoff)
        days = (d_end - d_start).days + 1
        forecast = round(fc[no]) if fc_days.get(no) == days else None
        cur_total = cur.get(no)
        open_rows = sub_open_days(cur_rows[no])
        dekads.append({
            'no': no, 'name': DEKAD_NAMES[no], 'start': d_start, 'end': d_end,
            'days': days,
            'partial': d_end < full_end,    # 締め日で切った旬
            'cur': cur_total, 'prev': prev.get(no),
            'cur_avg': round(cur_total / days) if cur_total is not None else None,
            'cur_weekday_avg': sub_avg_total([r for r in open_rows if not sub_is_off_day(r)]),
            'cur_off_avg': sub_avg_total([r for r in open_rows if sub_is_off_day(r)]),
            'cur_off': cur_off.get(no, 0), 'prev_off': prev_off.get(no, 0),
            'pct': sub_pct(cur_total, prev.get(no)),
            'forecast': forecast,
            'forecast_pct': sub_pct(cur_total, forecast),
        })
    return dekads


def sub_is_off_day(pRow):
    """土日祝（土日・祝日）。旬ごとの曜日構成を示すのに使う"""
    return pRow['weekend'] or pRow['national']


def sub_avg_total(pRows):
    """来場者数の1日平均。日が無ければ None（その旬に平日・土日祝が無い）"""
    if not pRows:
        return None
    return round(sum(r['total'] for r in pRows) / len(pRows))


def sub_forecast_misses(pDekads, pDays, pForecast, pWeatherFlags, pDaytypeKeys):
    """
    予測から大きくずれた旬の内訳。ずれの大きい日と、その日の事実（天候・印・区分）。

    旬の予測比だけ渡すと LLM は理由を想像する。どの日がずれを作ったかと、
    その日に何があったか（雨・雪・強風・休業・カレンダー休日）はデータに
    あるので、事実として渡す。因果の断定は段4に任せず、「その日は雨だった」まで
    """
    labels = dict(pDaytypeKeys)
    by_day = {r['day']: r for r in pDays}
    misses = []
    for w in pDekads:
        if w['forecast_pct'] is None or abs(w['forecast_pct']) < FORECAST_MISS_PCT:
            continue
        days = []
        for day in com_expand_days(w['start'], w['end']):
            row = by_day.get(day)
            expected = pForecast.get(day)
            if row is None or not expected:
                continue
            pct = round((row['total'] / expected - 1) * 100)
            facts = com_day_weather_facts(pWeatherFlags.get(day))
            facts += row['marks']
            if row['daytype'] not in ('weekday', 'weekend'):
                facts.append(labels.get(row['daytype'], row['daytype']))
            days.append({'day': day, 'pct': pct, 'facts': facts})
        # ずれの向きが旬と同じ日を、大きい順に
        sign = 1 if w['forecast_pct'] > 0 else -1
        same_side = sorted((d for d in days if d['pct'] * sign > 0), key=lambda d: -abs(d['pct']))
        misses.append({'dekad': w, 'days': same_side[:FORECAST_MISS_DAYS]})
    return misses


def sub_pct(pCur, pPrev):
    """前年同月比（%）。比べられなければ None"""
    if not pPrev or pCur is None:
        return None
    return round((pCur / pPrev - 1) * 100)


def sub_open_days(pDays):
    """平均の母数にする日。休業の印がある日と来場0の日は除く"""
    return [r for r in pDays if not r.get('closed') and r['total'] > 0]


def sub_daytype_average(pDays, pKeys):
    """
    日の区分（平日・土日・祝日・第2休日カレンダー）ごとの1日平均。時間帯も同じ母数で出す。

    時間帯は合計を分けたものなので、日別の表から読み取らせると足し忘れが
    起きる。どの時間帯が動いたかはレビューの見出しの1つなので、ここで出す。
    """
    buckets = {key: [] for key, _label in pKeys}
    for r in sub_open_days(pDays):
        buckets[sub_daytype_key(r)].append(r)

    result = {}
    for key, rows in buckets.items():
        avg = {'days': len(rows)}
        for slot, _label in SLOT_KEYS:
            avg[slot] = round(sum(r[slot] for r in rows) / len(rows)) if rows else None
        result[key] = avg
    return result


def sub_periods(pMonthStart, pMonthEnd, pDays, pDaytypeAvg):
    """
    連休・特別営業・第2休日のまとまりと、その期間の1日平均。

    「お盆の週が伸びた」のような話は日別の表からは読み取れない。連休が
    どこからどこまでかを数えさせると外す。期間をこちらで切り出し、
    平日/休日の平均と並べて渡す。

    比較先は期間の構成で選ぶ。土日祝が半分以上なら土日平均、そうでなければ
    平日平均。連休を平日平均と比べると当たり前に多くなり、意味が無い。
    祝日平均を比較先にしないのは、月に1〜2日しか無く基準として不安定なため
    """
    by_day = {r['day']: r for r in pDays}
    runs = (sub_long_holiday_runs(pMonthStart, pMonthEnd)
            + sub_mark_runs(pDays, '特別営業')
            + sub_holiday2_runs(pMonthStart, pMonthEnd))

    periods = []
    for run in runs:
        rows = [by_day[d] for d in com_expand_days(run['start'], run['end']) if d in by_day]
        open_rows = sub_open_days(rows)
        if not open_rows:
            continue

        holiday_count = sum(1 for r in open_rows if r['holiday'])
        base = 'weekend' if holiday_count * 2 >= len(open_rows) else 'weekday'
        run.update({
            'days': (run['end'] - run['start']).days + 1,
            'open_days': len(open_rows),
            'avg': round(sum(r['total'] for r in open_rows) / len(open_rows)),
            'base': base,
            'base_label': '土日平均' if base == 'weekend' else '平日平均',
            'base_avg': pDaytypeAvg[base]['total'],
        })
        periods.append(run)

    return sorted(periods, key=lambda p: (p['start'], p['kind']))


def com_expand_days(pStart, pEnd):
    days = []
    d = pStart
    while d <= pEnd:
        days.append(d)
        d += timedelta(days=1)
    return days


def sub_long_holiday_runs(pMonthStart, pMonthEnd):
    """
    3日以上続く休日のかたまり。月をまたぐ連休も取りこぼさないよう前後に幅を持たせる。

    土日だけの2連休は日常なので連休と呼ばない。
    """
    margin = timedelta(days=LONG_HOLIDAY_MIN_DAYS * 2)
    holidays = sub_holiday_set(pMonthStart - margin, pMonthEnd + margin)

    runs = []
    start = None
    prev = None
    for d in com_expand_days(pMonthStart - margin, pMonthEnd + margin):
        if d in holidays:
            start = d if start is None else start
            prev = d
            continue
        if start is not None:
            runs.append((start, prev))
        start = None
    if start is not None:
        runs.append((start, prev))

    return [{'kind': '連休', 'name': '連休', 'start': s, 'end': e}
            for s, e in runs
            if (e - s).days + 1 >= LONG_HOLIDAY_MIN_DAYS and s <= pMonthEnd and e >= pMonthStart]


def sub_mark_runs(pDays, pMark):
    """同じ印が続いた区間。特別営業が3日続けばひとまとまりとして扱う"""
    runs = []
    current = None
    for r in pDays:
        if pMark in r['marks'] and current and current['end'] + timedelta(days=1) == r['day']:
            current['end'] = r['day']
            continue
        if pMark in r['marks']:
            current = {'kind': pMark, 'name': pMark, 'start': r['day'], 'end': r['day']}
            runs.append(current)
        else:
            current = None
    return runs


def sub_holiday2_runs(pMonthStart, pMonthEnd):
    """
    第2休日カレンダーの休日区間。ENABLE_HOLIDAY2 が無効なら何も返さない。

    登録があるのは通常の週パターンと食い違う日だけなので、1日でも意味がある。
    """
    calendars = com_get_holiday2_calendars()
    if not calendars:
        return []

    margin = timedelta(days=LONG_HOLIDAY_MIN_DAYS * 2)
    runs = []
    for cal in calendars:
        rows = list(Tz810Holiday2.objects.filter(
            calendar_cls=cal['cls'], day_cls=Tz810Holiday2.HOLIDAY,
            business_day__range=[pMonthStart - margin, pMonthEnd + margin],
        ).order_by('business_day').values('business_day', 'memo'))

        current = None
        for row in rows:
            day = row['business_day']
            memo = (row['memo'] or '').strip()
            if current and current['end'] + timedelta(days=1) == day and current['memo'] == memo:
                current['end'] = day
                continue
            # 種類は「カレンダーの名称＋休日」で出す（「第2休日」は読み手に通じない）。
            # 備考があれば期間の名前にする（夏期休業など）
            label = HOLIDAY2_LABEL.format(name=cal['name'])
            current = {'kind': label, 'name': memo or label,
                       'memo': memo, 'start': day, 'end': day}
            runs.append(current)

    return [r for r in runs if r['start'] <= pMonthEnd and r['end'] >= pMonthStart]


def sub_segments(pMonthStart, pCutoff, pCurDays, pPrevDays):
    """
    客層（来場回数）。当月・前年同月と、直近6か月のメンバーの前年同月比。

    月合計を順に並べても季節の波しか見えないため、各月を前年同月と比べた
    率で渡す。「マイナスが何か月続いているか」がそのまま読める。
    人数（アクティブ会員数）はこのシステムのデータでは分からないので扱わない。
    速報では、当月の分だけ両年とも締め日までで比べる（途中の月を前年の月全体と
    比べると、それだけで「マイナス」に数えてしまう）
    """
    def monthly_member(pMonth, pEnd=None):
        end = pEnd or sub_month_end(pMonth)
        return Ta215Attnd.objects.filter(business_day__range=[pMonth, end]).aggregate(
            m=Sum('member'))['m'] or 0

    trend = []
    for i in range(SEGMENT_TREND_MONTHS - 1, -1, -1):
        m = pMonthStart - relativedelta(months=i)
        prev_m = m - relativedelta(years=1)
        if i == 0:
            cur = monthly_member(m, pCutoff)
            prev = monthly_member(prev_m, com_same_day(prev_m, pCutoff))
        else:
            cur = monthly_member(m)
            prev = monthly_member(prev_m)
        pct = round((cur / prev - 1) * 100) if prev else None
        trend.append({'month': m, 'pct': pct})

    return {
        'cur': {'member': sum(r['member'] for r in pCurDays), 'visitor': sum(r['visitor'] for r in pCurDays)},
        'prev': {'member': sum(r['member'] for r in pPrevDays), 'visitor': sum(r['visitor'] for r in pPrevDays)},
        'member_yoy': trend,
    }


def sub_totals(pDays):
    return {
        'total': sum(r['total'] for r in pDays),
        'member': sum(r['member'] for r in pDays),
        'visitor': sum(r['visitor'] for r in pDays),
        'morning': sum(r['morning'] for r in pDays),
        'afternoon': sum(r['afternoon'] for r in pDays),
        'night': sum(r['night'] for r in pDays),
    }


# ----------------------------------------------------------------------
# 文字列化（段ごとの入力）
# ----------------------------------------------------------------------

def sub_fmt(pValue, pSuffix=''):
    return '—' if pValue is None else f'{pValue}{pSuffix}'


# 材料の文に書く来場者数の単位。表（| の行）は見出しに単位があるので付けない。
# 材料で単位を落とすと、モデルはそのまま「期間平均 416」と書き写す（github #52）
UNIT_PERSON = '人'
# 客層は来場回数（同じ人の2回の来場は2と数える）なので「回」
UNIT_VISIT = '回'


def sub_day_label(pDay):
    return f"{pDay:%m/%d}({WEEKDAY_JA[pDay.weekday()]})"


def com_render_attendance_block(pData):
    """
    段1（来場者推移）の入力。

    日別の表は渡さない。31行の表を渡すと日付を列挙して終わり、旬や期間の
    まとまりで語らない。日付が要るのは休業・特別営業の日だけなので、
    それだけを別に並べる。
    """
    pym = com_prev_label(pData)
    lines = sub_preliminary_lines(pData)
    lines.append(f'■ 旬別合計（上旬 1〜10日・中旬 11〜20日・下旬 21日〜末日。'
                 f'当月の実績 / 1日平均 / 平日平均（祝日を除く） / 土日祝平均 / 予測 / 予測比 / {pym} / 前年比。'
                 f'土日祝の日数は旬によって両年で違う。平日・土日祝の平均は休業日を除く）')
    for w in pData['dekads']:
        # 土日祝の日数は、当月と前年を並べて差と向きを付ける。離れた位置に書くと、
        # 多い・少ないを逆に読むモデルがあった（github #38。06 の上旬 2日・前年 3日を
        # 4件中4件で取り違えた）
        lines.append(
            f"{w['name']}{'（締め日まで）' if w['partial'] else ''} "
            f"({w['start']:%m/%d}〜{w['end']:%m/%d}、{w['days']}日・"
            f"土日祝 {w['cur_off']}日（前年 {w['prev_off']}日、{sub_count_diff(w['cur_off'], w['prev_off'])}）) "
            f"実績 {sub_fmt(w['cur'], UNIT_PERSON)} / 1日平均 {sub_fmt(w['cur_avg'], UNIT_PERSON)}"
            f" / 平日平均 {sub_fmt(w['cur_weekday_avg'], UNIT_PERSON)}"
            f" / 土日祝平均 {sub_fmt(w['cur_off_avg'], UNIT_PERSON)}"
            f" / 予測 {sub_fmt(w['forecast'], UNIT_PERSON)} / {sub_fmt_pct(w['forecast_pct'])}"
            f" / 前年 {sub_fmt(w['prev'], UNIT_PERSON)} / {sub_fmt_pct(w['pct'])}")

    lines.append('')
    lines.append(f'■ 日の区分ごとの1日平均と時間帯の内訳（当月 / {pym} / 前年比。休業日は除く）')
    for key, label in sub_daytype_rows(pData):
        lines.extend(sub_render_daytype_lines(label, pData['daytype_avg'], key))

    lines.append('')
    lines.append('■ 期間のまとまり（当月。期間の1日平均と、比べる相手の平均）')
    if pData['periods']:
        for p in pData['periods']:
            # 連休・特別営業は名前が種別と同じなので付けない
            name = f"「{p['name']}」" if p['name'] != p['kind'] else ''
            lines.append(
                f"{p['kind']}{name} {sub_day_label(p['start'])}〜{sub_day_label(p['end'])} "
                f"{sub_period_days(p)}: 期間平均 {sub_fmt(p['avg'], UNIT_PERSON)}"
                f" / 当月の{p['base_label']} {sub_fmt(p['base_avg'], UNIT_PERSON)}"
                f" / 差 {sub_fmt_pct(sub_pct(p['avg'], p['base_avg']))}")
    else:
        lines.append('該当なし')

    lines.append('')
    lines.append(f'■ 予測とのずれ（予測比が ±{FORECAST_MISS_PCT}% を超えた旬。ずれの大きい日と、その日の事実）')
    if pData['forecast_misses']:
        for m in pData['forecast_misses']:
            w = m['dekad']
            days = ', '.join(
                f"{sub_day_label(d['day'])} {sub_fmt_pct(d['pct'])}（{'・'.join(d['facts']) if d['facts'] else '特記なし'}）"
                for d in m['days'])
            lines.append(f"{w['name']} {sub_fmt_pct(w['forecast_pct'])}: {days or '—'}")
    else:
        lines.append('該当なし')

    lines.append('')
    lines.append('■ 休業・特別営業のあった日（当月）')
    marked = [r for r in pData['cur_days'] if r['marks']]
    if marked:
        for r in marked:
            lines.append(f"{sub_day_label(r['day'])} {'・'.join(r['marks'])} 来場 {sub_fmt(r['total'], UNIT_PERSON)}")
    else:
        lines.append('該当なし')

    s = pData['segments']
    lines.append('')
    lines.append('■ 客層（来場回数）')
    lines.append(f"当月     メンバー {sub_fmt(s['cur']['member'], UNIT_VISIT)}"
                 f" / ビジター {sub_fmt(s['cur']['visitor'], UNIT_VISIT)}")
    lines.append(f"{pym} メンバー {sub_fmt(s['prev']['member'], UNIT_VISIT)}"
                 f" / ビジター {sub_fmt(s['prev']['visitor'], UNIT_VISIT)}")
    yoy = ', '.join(f"{t['month']:%m}月 {sub_fmt_pct(t['pct'])}" for t in s['member_yoy'])
    lines.append(f'メンバーの前年同月比: {yoy}')
    return '\n'.join(lines)


def sub_period_days(pPeriod):
    """月をまたぐ期間は、平均に使った当月分の日数も添える"""
    if pPeriod['open_days'] < pPeriod['days']:
        return f"{pPeriod['days']}日（うち当月の営業日 {pPeriod['open_days']}日）"
    return f"{pPeriod['days']}日"


def sub_daytype_rows(pData):
    """表に出す区分。当月にも前年にも日が無い区分（その月に第2休日が無い等）は出さない"""
    avg = pData['daytype_avg']
    return [(key, label) for key, label in pData['daytype_keys']
            if avg['cur'][key]['days'] or avg['prev'][key]['days']]


def sub_count_diff(pCur, pPrev):
    """日数の差と向き（「同じ」「1日多い」「2日少ない」）。当月から見た向き"""
    if pCur is None or pPrev is None:
        return '比較なし'
    diff = pCur - pPrev
    if diff == 0:
        return '同じ'
    return f"{abs(diff)}日{'多い' if diff > 0 else '少ない'}"


def sub_render_daytype_lines(pLabel, pAvg, pKey):
    """平日または休日の行。合計と朝・昼・夜を当月 / 前年 / 前年比で並べる"""
    cur = pAvg['cur'][pKey]
    prev = pAvg['prev'][pKey]
    parts = []
    for slot, slot_label in SLOT_KEYS:
        parts.append(f"{slot_label} {sub_fmt(cur[slot], UNIT_PERSON)} / {sub_fmt(prev[slot], UNIT_PERSON)}"
                     f" / {sub_fmt_pct(sub_pct(cur[slot], prev[slot]))}")
    return [f"{pLabel}（当月 {cur['days']}日、前年 {prev['days']}日）", '  ' + '　'.join(parts)]


def sub_fmt_pct(pPct):
    """前年同月比。符号付きで、前年が無ければ —"""
    return '—' if pPct is None else f'{pPct:+d}%'


def com_render_headline_table(pData):
    """
    段4（まとめ）に渡す数値表。Markdown で組み立て、LLM には書き換えさせない。

    前年比は当月÷前年同月-1。前年が0なら「—」。
    """
    c = pData['totals']['cur']
    p = pData['totals']['prev']
    pym = com_prev_label(pData)
    yoy = sub_yoy_text

    rows = [
        ('総来場者', c['total'], p['total'], pData['totals']['forecast']),
        ('メンバー', c['member'], p['member'], None),
        ('ビジター', c['visitor'], p['visitor'], None),
        ('朝', c['morning'], p['morning'], None),
        ('昼', c['afternoon'], p['afternoon'], None),
        ('夜', c['night'], p['night'], None),
    ]
    # 速報では当月・予測の列にも期間を出す。前年の列（締め日までの範囲）と並べて
    # 同じ日付の範囲どうしの比較だと読めるように
    cur_label, fc_label = '当月', '当月予測'
    if pData['preliminary']:
        cur_label = f"当月（{pData['month']:%m/%d}〜{pData['cutoff']:%m/%d}）"
        fc_label = '予測（同じ期間）'
    lines = [f'| 項目 | {cur_label} | {pym} | 前年比 | {fc_label} |',
             '| :--- | ---: | ---: | ---: | ---: |']
    for name, cur, prev, fc in rows:
        lines.append(f'| {name} | {cur} | {prev} | {yoy(cur, prev)} | {sub_fmt(fc)} |')
    return '\n'.join(lines)


def sub_yoy_text(pCur, pPrev):
    """数値表の前年比。小数1桁・符号付き。前年が無ければ —"""
    return f"{(pCur / pPrev - 1) * 100:+.1f}%" if pPrev and pCur is not None else '—'


def com_prev_label(pData):
    """前年の列の名前。速報なら締め日までの範囲（「2025年11月1日〜27日」）"""
    return com_period_label(pData['prev_month'], pData['prev_cutoff'])


# ----------------------------------------------------------------------
# 速報（github #47）
#
# 締め日までの実績を同じ期間の前年・予測と比べたうえで、月末に前年並みへ届くかの
# 材料を置く。計算はコードが行い、LLM には「必要な1日あたり」と「予測の1日あたり」を
# 比べて届きそうかを述べさせるだけにする（断定させない）
# ----------------------------------------------------------------------

def com_preliminary_notice(pPre):
    """
    速報のときだけ、レポートの冒頭に置く一文（Markdown）。普通のレポートでは空。

    LLM には書かせない。期間の日付を書き違えると、速報であること自体が読み違えられる
    """
    if not pPre:
        return ''
    return (f"> **速報**: {pPre['start']:%Y年%m月}{pPre['start'].day}日〜{pPre['cutoff'].day}日"
            f"（{pPre['days']}日分。月末は{pPre['month_end'].day}日）のデータで作成しています。"
            f"前年・予測も同じ期間で比べています。月が締まった後に作り直すと、月全体のレポートになります。")


def com_preliminary_note(pPre):
    """実行の記録(tz310)の備考。410 の履歴で速報だと分かるように。普通のレポートでは空"""
    if not pPre:
        return ''
    return f"速報（{pPre['start']:%m/%d}〜{pPre['cutoff']:%m/%d}）"


def com_preliminary_rule(pPre, pWhere, number, pTablePlaced=True):
    """
    速報のときだけ、まとめの指示の最後に足す1項（先頭に改行付き）。普通のレポートでは空。

    pWhere は見込みを書かせる場所（「総括」の見出し、軽量版では最初の見出し）。
    月末の見込みのどの行があるかで書かせ方を変える。予測が無いのに「届きそうか」を
    聞くと、必要な数だけを見て想像で結論を書く。
    pTablePlaced は見込みの表をシステムが置くか（多段版は置く。軽量版は表を置く
    仕組みが無い）
    """
    if not pPre:
        return ''
    lines = [f'\n{number}. これは月の途中（{pPre["start"]:%m/%d}〜{pPre["cutoff"]:%m/%d}、{pPre["days"]}日分）の速報です。'
             '月全体の結論（「今月は減少した」など）を書かないでください。'
             '前年比・予測比は「締め日までの期間では」のように、期間を付けて述べてください。']
    if pPre['needed'] == 0:
        lines.append(f'   {pWhere}では、締め日までで前年同月の月全体に届いていることを1文で述べてください。')
    elif pPre['needed'] is None:
        lines.append(f'   前年同月の実績が無いため、{pWhere}で月末の見込みには触れないでください。')
    elif pPre['remaining_forecast'] is None:
        lines.append(f'   {pWhere}では、月末の見込みにある「前年並みに必要な残りの来場」の1日あたりの数を1文で示してください。'
                     '残りの日数の予測が無いため、届きそうかどうかは述べないでください。')
    else:
        lines.append(f'   {pWhere}の最後に、月末の見込みにある「前年並みに必要な残りの来場」の1日あたりの数と、'
                     '「残りの日数の予測」の1日あたりの数を比べて、前年並みに届きそうかを1〜2文で述べてください。'
                     '「届く見込み」「届かない見込み」程度にとどめ、断定しないでください。')
    lines.append('   数値は月末の見込みにある値をそのまま使ってください。'
                 + ('月末の見込みの表はシステムが置くので、自分で作らないでください。' if pTablePlaced else ''))
    return '\n'.join(lines)


def sub_preliminary_lines(pData):
    """段1の材料の頭に置く、速報の断り。普通のレポートでは空"""
    pre = pData['preliminary']
    if not pre:
        return []
    return [f"※ 速報: 当月のデータは {pre['start']:%m/%d}〜{pre['cutoff']:%m/%d}（{pre['days']}日分）まで。"
            f"前年・予測もこの日付の範囲で集計している。月全体の結果ではない。", '']


def sub_outlook_rows(pPre):
    """
    月末の見込みの行。(項目, 来場者数, 補足)。材料の文と表の両方がこれを使う。

    予測を使う行は、残りの日の予測がそろっているときだけ出す（com_preliminary_outlook）
    """
    rest = (f"{pPre['remaining_start']:%m/%d}〜{pPre['month_end']:%m/%d}、"
            f"{pPre['remaining_days']}日")
    prev_ym = f"{pPre['prev_month']:%Y年%m月}"
    rows = [(f"締め日までの実績（{pPre['start']:%m/%d}〜{pPre['cutoff']:%m/%d}）", pPre['actual'],
             f"前年の同じ期間 {sub_fmt(pPre['prev_same'], UNIT_PERSON)}（前年比 {sub_yoy_text(pPre['actual'], pPre['prev_same'])}）")]
    if pPre['prev_month_total'] is not None:
        rows.append((f'{prev_ym}の月全体', pPre['prev_month_total'], ''))
        if pPre['needed'] == 0:
            rows.append((f'前年並みに必要な残りの来場（{rest}）', 0,
                         f'締め日までで{prev_ym}の月全体に届いている'))
        else:
            rows.append((f'前年並みに必要な残りの来場（{rest}）', pPre['needed'],
                         f"1日あたり {sub_fmt(pPre['needed_per_day'], UNIT_PERSON)}"))
    if pPre['remaining_forecast'] is not None:
        rows.append((f'残りの日数の予測（{rest}）', pPre['remaining_forecast'],
                     f"1日あたり {sub_fmt(pPre['remaining_forecast_per_day'], UNIT_PERSON)}"))
        rows.append(('着地見込み（締め日までの実績＋残りの予測）', pPre['landing'],
                     (f"{prev_ym}の月全体と比べて {sub_yoy_text(pPre['landing'], pPre['prev_month_total'])}"
                      if pPre['prev_month_total'] else '')))
    return rows


def com_render_outlook_block(pPre):
    """まとめの段に渡す月末の見込み（文）。普通のレポートでは空"""
    if not pPre:
        return ''
    lines = ['■ 月末の見込み（速報。計算済みの値）']
    for name, value, note in sub_outlook_rows(pPre):
        lines.append(f"{name}: {sub_fmt(value, UNIT_PERSON)}" + (f"（{note}）" if note else ''))
    return '\n'.join(lines)


def com_render_outlook_table(pPre):
    """「総括」の下に置く月末の見込みの表。普通のレポートでは空"""
    if not pPre:
        return ''
    lines = ['*月末の見込み（速報。残りの日数は休業日を含む暦日。予測は先行予測の日別値の合計）*', '',
             '| 項目 | 来場者数 | 補足 |',
             '| :--- | ---: | :--- |']
    for name, value, note in sub_outlook_rows(pPre):
        lines.append(f'| {name} | {value} | {note} |')
    return '\n'.join(lines)


# ----------------------------------------------------------------------
# 段4の見出しの下に置く表
#
# まとめの文章は「朝が +27%」のように観察の数値を引く。数値表が無いと
# 何を根拠に言っているのか読み手が追えない。LLM に表を作らせると数値が
# 変わるので、観察と同じ数値からコードが組み立て、生成後に見出しの下へ置く
# ----------------------------------------------------------------------

def com_render_dekad_table(pData):
    """
    「予測と実績・前年比較」の下。旬別の実績・予測・前年。予測と実績の動きを並べて読める。

    旬は両年で曜日の構成が変わるので、土日祝の日数を「当月（前年）」で添える。
    前年比の大きさが、曜日の違いによるものかを読み手が見分けられるように
    """
    # iPad 縦でも升の中で折り返さないよう、列と升の文字を詰める。
    # - 期間の列は持たない。旬の名前で区切りは分かり、月で変わるのは下旬の
    #   終わりだけなので、表の上の説明に書く
    # - 予測比・前年比は、それぞれ予測・前年の後ろに括弧で添える
    # - 日数の単位は升に繰り返さず、説明に1回だけ書く
    # - 平均の見出しは「1日平均・平日平均・土日祝平均」と書き切る。「平均・平日・
    #   土日祝」まで削ると3つの関係が読み取れなかった。期間の列を外したので
    #   この長さでも iPad 縦で折り返さない
    dekads = pData['dekads']
    ranges = '・'.join(
        f"{w['name']} {w['start']:%m/%d}〜{w['end']:%m/%d}" + (f"〔{w['days']}日〕" if w['no'] == 3 else '')
        for w in dekads)
    lines = [f'*旬別の来場者数（{ranges}。'
             '平日平均は祝日を除き、平日平均・土日祝平均は休業日を除く。'
             '土日祝日数は当月（前年）。予測は先行予測の日別値の合計。括弧内は予測比・前年比）*', '',
             '| 旬 | 土日祝日数 | 実績 | 1日平均 | 平日平均 | 土日祝平均 | 予測（予測比） | 前年（前年比） |',
             '| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    for w in dekads:
        lines.append(f"| {w['name']} | {w['cur_off']}（{w['prev_off']}）"
                     f" | {sub_fmt(w['cur'])} | {sub_fmt(w['cur_avg'])}"
                     f" | {sub_fmt(w['cur_weekday_avg'])} | {sub_fmt(w['cur_off_avg'])}"
                     f" | {sub_fmt(w['forecast'])}（{sub_fmt_pct(w['forecast_pct'])}）"
                     f" | {sub_fmt(w['prev'])}（{sub_fmt_pct(w['pct'])}） |")
    return '\n'.join(lines)


def com_render_daytype_table(pData):
    """
    「時間帯別の動向」の下。日の区分 × 朝・昼・夜・合計の1日平均を横持ちで。

    縦持ち（区分×時間帯で1行）だと16行になり読みにくい。1つの升に
    「当月の1日平均（前年比）」を入れて区分ごと1行にする。前年の実数は文章と
    段1の材料に残る。当月にその区分の日が無ければ行を出さない
    """
    lines = ['*日の区分ごとの1日平均（休業日を除く）。升は当月の値（前年比）*', '',
             '| 区分 | ' + ' | '.join(label for _slot, label in SLOT_KEYS) + ' |',
             '| :--- |' + ' ---: |' * len(SLOT_KEYS)]
    for key, label in sub_daytype_rows(pData):
        cur = pData['daytype_avg']['cur'][key]
        prev = pData['daytype_avg']['prev'][key]
        if not cur['days']:
            continue
        cells = [f"{sub_fmt(cur[slot])} ({sub_fmt_pct(sub_pct(cur[slot], prev[slot]))})"
                 for slot, _label in SLOT_KEYS]
        lines.append(f'| {label} | ' + ' | '.join(cells) + ' |')
    return '\n'.join(lines)
