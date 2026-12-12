"""
月次レビューレポート・軽量版。1回の生成で書く。

run_llm_analysis から切り出し、共通ヘッダ（施設プロファイルと固定ルール）を
付けたもの。渡すデータは月の合計値だけで、月の中の推移は持たない。推移まで
読ませる多段版(report_review_staged)の対になる、軽い機械向けの版。
"""

from dateutil.relativedelta import relativedelta
from django.db.models import Avg, Sum

from ..models import Ta215Attnd, Tz101WeatherReport, Tz301AttendanceForecast, Tz305MonthlyRemark
from .com_remark import com_build_remark_section
from .report_common import com_build_common_header, com_generate_single
from .report_data import (
    com_cutoff_day, com_preliminary_note, com_preliminary_notice, com_preliminary_outlook,
    com_preliminary_rule, com_render_outlook_block, com_same_day,
)

ENGINE_NAME = 'single'

# v1.0.0: 正式版として開始。共通ヘッダに移し、提案・助言を全面的に禁止した。
#         v0.2.0 までは「悪化しているときだけ簡潔に提案」を許していたが、
#         その条件付きの許可が想像の入口になり、提案部分でレポートが崩れていた。
# v1.0.1: レポートの題名を「月次振り返りレポート」から「月次レビューレポート」へ。
#         用語の統一（画面・docs も同時に変えた）。プロンプトに渡る文言が
#         変わるので、公開済みの v1.0.0 と区別できるよう版を上げる
# v1.0.2: 共通の前置きに「出力は日本語で書いてください」を足した（github #41）
# v1.1.0: 月の途中で作ると「速報」にする（github #47）。当月・前年・予測・天候を
#         締め日までの同じ日付の範囲で集計し、月末の見込みを渡して、月全体の結論を
#         書かせない。月末までそろった月の材料と指示は変わらない
# v1.2.0: 共通の前置きに「数値には単位を付けてください」を足した（github #52）。
#         速報の月末の見込みの材料にも、来場者数の単位（人）を付けた
PROMPT_VERSION = 'v1.2.0'


def com_build_context(pMode, pBaseMonth, pCustomText):
    ym_str = pBaseMonth.strftime('%Y-%m')
    target_start = pBaseMonth
    # 速報なら締め日まで。前年も同じ日付まで（多段版と同じ締め方。report_data）
    target_end = com_cutoff_day(pBaseMonth)
    prev_start = pBaseMonth - relativedelta(years=1)
    prev_end = com_same_day(prev_start, target_end)

    def get_attnd_stats(start_d, end_d):
        aggs = Ta215Attnd.objects.filter(business_day__range=[start_d, end_d]).aggregate(
            m=Sum('member'), v=Sum('visitor'), s=Sum('school_total'),
            e=Sum('early_morn'), mo=Sum('morning'), a=Sum('afternoon'),
            n=Sum('night'), ln=Sum('late_night')
        )
        mem = aggs['m'] or 0
        vis = aggs['v'] or 0
        sch = aggs['s'] or 0
        return {
            'total': mem + vis + sch,
            'member': mem,
            'visitor': vis,
            'morning': (aggs['e'] or 0) + (aggs['mo'] or 0),
            'afternoon': aggs['a'] or 0,
            'night': (aggs['n'] or 0) + (aggs['ln'] or 0)
        }

    def get_weather_stats(start_d, end_d):
        wea = Tz101WeatherReport.objects.filter(weather_day__range=[start_d, end_d]).aggregate(
            avg_max=Avg('temp_max'),
            total_rain=Sum('rainfall_hour_max')
        )
        return {
            'avg_max': round(wea['avg_max'], 1) if wea['avg_max'] else 0.0,
            'total_rain': round(wea['total_rain'], 1) if wea['total_rain'] else 0.0
        }

    act = get_attnd_stats(target_start, target_end)
    prev = get_attnd_stats(prev_start, prev_end)
    wea_act = get_weather_stats(target_start, target_end)
    wea_prev = get_weather_stats(prev_start, prev_end)

    fcst_total = Tz301AttendanceForecast.objects.filter(
        business_day__range=[target_start, target_end], target_cls='total'
    ).aggregate(total=Sum('yhat'))['total'] or 0

    header = com_build_common_header(pCustomText)

    # 速報（github #47）。月末までそろった月では、どれも空で、文面は v1.0.2 と同じになる
    pre = com_preliminary_outlook(target_start, target_end, prev_start, act['total'], prev['total'])
    period = ''
    outlook = ''
    if pre:
        ym_str += f"（速報: {pre['start']:%m/%d}〜{pre['cutoff']:%m/%d}、{pre['days']}日分）"
        period = (f"[期間] 当月・前年同月・予測とも {pre['start']:%m/%d}〜{pre['cutoff']:%m/%d} の同じ期間で"
                  "集計しています。月全体の結果ではありません。\n")
        outlook = '\n' + com_render_outlook_block(pre) + '\n'
    rule = com_preliminary_rule(pre, '「予測と実績・前年比較」', number=4, pTablePlaced=False)

    body = f"""以下の【提供データ】のみを使用して、{ym_str}の「月次レビューレポート」を作成してください。

【出力の形】
1. 必ずMarkdown形式で出力してください。見出し（###）を使い、比較データはMarkdownの表（テーブル）を使って視覚的にわかりやすく整理してください。
2. レポートは以下の3つの見出しで構成してください。
   - 「予測と実績・前年比較」
   - 「時間帯別の動向」
   - 「天候の影響考察」
3. 好調・不調にかかわらず、事実の分析と総括にとどめてください。{rule}

【提供データ】
{period}■ 1. 全体・属性別 来場者数
[当月実績] 総来場者: {act['total']}人 (メンバー: {act['member']}人 / ビジター: {act['visitor']}人)
[前年同月] 総来場者: {prev['total']}人 (メンバー: {prev['member']}人 / ビジター: {prev['visitor']}人)
[当月予測] 総来場者: {round(fcst_total)}人

■ 2. 時間帯別 来場者数実績
[当月実績] 朝: {act['morning']}人 / 昼: {act['afternoon']}人 / 夜: {act['night']}人
[前年同月] 朝: {prev['morning']}人 / 昼: {prev['afternoon']}人 / 夜: {prev['night']}人

■ 3. 天候情報
[当月実績] 平均最高気温: {wea_act['avg_max']}℃ / 降水指標(最大雨量合計): {wea_act['total_rain']}mm
[前年同月] 平均最高気温: {wea_prev['avg_max']}℃ / 降水指標(最大雨量合計): {wea_prev['total_rain']}mm
{outlook}"""

    # 運営者の所見。対象月のレビュー所見を、確定済みのものだけ差し込む
    remark_section, remark_snapshot = com_build_remark_section(
        [pBaseMonth], Tz305MonthlyRemark.REMARK_CLS_REVIEW)

    return {
        'prompts': [{'name': 'main', 'text': header + '\n\n' + body + remark_section}],
        'remark_snapshot': remark_snapshot,
        # 速報の断りと、実行の記録の備考（run_llm_analysis がレポートの冒頭と tz310 に置く）
        'preface': com_preliminary_notice(pre),
        'note': com_preliminary_note(pre),
    }


def com_generate(pClient, pModel, pParams, pContext, pOnText, pOnThink):
    return com_generate_single(
        pClient, pModel, pParams, pContext['prompts'][0]['text'], pOnText, pOnThink)
