/*
    各画面専用javascript
    480monthly_remark.html

    月次所見を書き、AIに補正の形へ変換させ、内容を確認して確定する。
    確定したものだけが予測とレポートに使われる。
*/

// 影響の見立ての選択肢。プリセットはサーバ(com_remark.py)が計算した値をそのまま使う。
// 画面で式を持たない理由はテンプレート側のコメントを参照。
var RMK_PCT_KEY = 'percent';      // 率で指定する
var RMK_MANUAL_KEY = 'manual';    // 係数を直接入力する

$(document).ready(function() {
    // 他の画面から対象月と区分を引き継いで開く（485 の「本文を修正」など）。
    // datepicker より先に値を入れる。初期化時に入力欄の値を読むため
    sub480_applyUrlParams();

    if (typeof($.fn.datepicker) !== 'undefined') {
        $('.input-group.date').datepicker({
            language: 'ja',
            minViewMode: 1,
            maxViewMode: 2,
            format: 'yyyy-mm',
            autoclose: true
        });
    }

    // イベントは component 要素(.input-group.date)側で拾う。
    //
    // datepicker('update', date) は changeDate を出さず、component 要素に対して
    // change() を発火する（bootstrap-datepicker の update() の fromArgs 分岐）。
    // input に張ると前月・翌月ボタンで反応せず、changeDate に張ると
    // ボタン経由では発火しない。input の change はここまでバブルするので、
    // component 要素で change を見れば手入力・カレンダー選択・ボタンの
    // すべてを拾える。
    $('.input-group.date').on('change changeDate', sub480_onYmChanged);
    sub480_applyClsView();

    // 本文を編集したら、保存しないと次へ進めないことを示す
    $('#remark_text').on('input', sub480_syncButtons);

    // 所見の欄は本文の長さに合わせて伸ばす。実運用では10行を超えて書くため、
    // 固定の高さでは途中から隠れ、別の所で下書きする必要があった（github issue #27）。
    // 伸びる上限は CSS の max-height で決め、それを超えたら欄の中でスクロールする
    if (typeof autosize !== 'undefined') {
        autosize($('#remark_text'));
    }

    sub480_load();
});

// 直近に読み込んだ対象月。changeDate と change が両方飛ぶ場合に二重で
// 読み込まないようにする
var gLoadedYm = '';

function sub480_applyUrlParams() {
    var params = new URLSearchParams(location.search);

    // 書式を確かめてから入れる。おかしな値を入れるとカレンダーが
    // 初期化に失敗し、画面全体が使えなくなる
    var ym = params.get('ym');
    if (ym && /^\d{4}-\d{2}$/.test(ym)) {
        $('#remark_ym').val(ym);
    }

    var cls = params.get('cls');
    if (cls === 'forecast' || cls === 'review') {
        gRemarkCls = cls;
    }

    // デモの「AIで解析」で記録の月へ開き直したとき。読み込みが終わったら再生する。
    // 再読み込みで再生が繰り返されないよう、URL からは外しておく
    if (sub480_isDemo() && params.get('demo_parse') === '1') {
        gDemoAutoParse = true;
        params.delete('demo_parse');
        var query = params.toString();
        history.replaceState(null, '', location.pathname + (query ? '?' + query : ''));
    }
}

/* ------------------------------------------------------------------
   デモの擬似実行（#43）

   デモでは「AIで解析」で、実際に AI で解析したときの記録を再生する。記録は
   特定の月の所見を解析したものなので、開いている月が違えばその月を開き直す。
   見えている所見の本文と、流れる解析のログを一致させるため。
   ------------------------------------------------------------------ */

var gDemoAutoParse = false;

function sub480_isDemo() {
    return (typeof gDemoReplay !== 'undefined' && gDemoReplay);
}

function sub480_demoParse() {
    var target = (typeof gDemoReplayTarget !== 'undefined') ? gDemoReplayTarget : {};
    if (!target.ym || (target.ym === sub480_ym() && (target.cls || 'forecast') === gRemarkCls)) {
        sub480_startParse();
        return;
    }
    var parts = target.ym.split('-');
    Swal.fire({
        title: 'デモの解析を再生します',
        html: 'デモでは、' + parseInt(parts[0], 10) + '年' + parseInt(parts[1], 10) + '月の予測所見を'
            + 'AIで解析したときの記録を再生します。<br>その月の所見を開いてから再生します。',
        icon: 'info',
        showCancelButton: true,
        confirmButtonText: '開いて再生する',
        cancelButtonText: 'やめる',
        customClass: { popup: 'gf-rmk-dialog' }
    }).then(function(result) {
        if (!result.isConfirmed) { return; }
        location.href = location.pathname + '?ym=' + encodeURIComponent(target.ym)
                      + '&cls=' + encodeURIComponent(target.cls || 'forecast') + '&demo_parse=1';
    });
}

/* ------------------------------------------------------------------
   区分（予測所見 / レビュー所見）

   予測所見は「保存→解析→確定」で補正の表を持つ。レビュー所見は本文だけで
   「保存→確定」。必要な操作が大きく違うため、タブで別のフォームとして見せ、
   区分ごとに出す要素を切り替える。
   ------------------------------------------------------------------ */

var gRemarkCls = 'forecast';

function btnRemarkSwitchCls(pCls) {
    if (pCls === gRemarkCls) { return false; }
    gRemarkCls = pCls;
    sub480_applyClsView();
    sub480_load();
    return false;   // href="#" で画面の先頭へ飛ばない
}

// 区分に合わせて、タブの選択と要素の表示を切り替える。
// 表示の切り替えはここだけで行い、他の場所で個別に toggle しない
function sub480_applyClsView() {
    var isReview = (gRemarkCls === 'review');

    $('#remark_cls_tabs > li').each(function() {
        $(this).toggleClass('active', $(this).data('cls') === gRemarkCls);
    });
    $('.gf_rmk_intro').each(function() {
        $(this).toggle($(this).data('for') === gRemarkCls);
    });
    $('.gf_rmk_only_forecast').toggle(!isReview);
    $('.gf_rmk_only_review').toggle(isReview);
}

function sub480_onYmChanged() {
    var ym = $('#remark_ym').val();
    if (ym === gLoadedYm) { return; }
    sub480_load();
}

/* ------------------------------------------------------------------
   対象月
   ------------------------------------------------------------------ */

function sub480_moveMonth(pDiff) {
    var $group = $('#remark_ym').closest('.input-group.date');
    var current = $group.datepicker('getDate');

    if (!current) {
        var val = $('#remark_ym').val();
        if (val) { current = new Date(val + '-01'); }
    }
    if (!current) { return; }

    current.setMonth(current.getMonth() + pDiff);
    $group.datepicker('update', current);

    // イベント任せにせず、ここでも読み直す。ライブラリがどのイベントを
    // 出すかに依存すると、版が変わったときに黙って動かなくなる
    sub480_onYmChanged();
}

function btnRemarkPrevMonth() { sub480_moveMonth(-1); }
function btnRemarkNextMonth() { sub480_moveMonth(1); }

function sub480_ym()  { return $('#remark_ym').val(); }
function sub480_cls() { return gRemarkCls; }

/* ------------------------------------------------------------------
   読み書き
   ------------------------------------------------------------------ */

function sub480_post(pData, pOnDone) {
    pData.ym = sub480_ym();
    pData.cls = sub480_cls();

    $.ajax({
        type: 'POST',
        url: location.pathname,
        dataType: 'json',
        data: pData,
        beforeSend: function(xhr) {
            if (typeof com_csrftoken !== 'undefined') {
                xhr.setRequestHeader('X-CSRFToken', com_csrftoken);
            }
            if (typeof NProgress != 'undefined') { NProgress.start(); }
        }
    }).done(function(res) {
        if (!res.remark_success) {
            sub480_message('danger', res.err_message, res.parse_errors);
            return;
        }
        pOnDone(res);
    }).fail(function() {
        sub480_message('danger', '通信に失敗しました。');
    }).always(function() {
        if (typeof NProgress != 'undefined') { NProgress.done(); }
    });
}

function sub480_load() {
    gLoadedYm = sub480_ym();

    sub480_post({ getMode: 'get' }, function(res) {
        sub480_setText(res.remark_text);
        sub480_render(res);
        $('#remark_msg').empty();

        // デモで記録の月へ開き直したときは、所見が見えてから再生を始める
        if (gDemoAutoParse) {
            gDemoAutoParse = false;
            sub480_startParse();
        }
    });
}

function btnRemarkSave() {
    var text = $('#remark_text').val();

    // 本文を空にして保存した場合も削除とみなす。保存を押せなくすると、
    // 本文を消したあとに進む先が無くなる
    if (text.trim() === '') {
        sub480_confirmDelete();
        return;
    }

    sub480_post({ getMode: 'save', text: text }, function(res) {
        sub480_render(res);
        sub480_message('success', res.message);
    });
}

function btnRemarkDelete() {
    sub480_confirmDelete();
}

function sub480_confirmDelete() {
    Swal.fire({
        title: '所見を削除しますか？',
        html: 'この月の所見と、そこから作った補正の内容をすべて削除します。',
        icon: 'warning',
        showCancelButton: true,
        confirmButtonText: '削除する',
        cancelButtonText: 'キャンセル',
        customClass: { popup: 'gf-rmk-dialog' }
    }).then(function(r) {
        if (!r.isConfirmed) { return; }

        sub480_post({ getMode: 'delete' }, function(res) {
            sub480_setText('');
            sub480_render(res);
            sub480_message('success', res.message);
        });
    });
}

/* ------------------------------------------------------------------
   操作の順序

   保存 → 解析または手で追加 → 確定 の順にしか進めないようにする。
   4つのボタンが常に押せると、どれから押すのか読み取れない。

   順序を強制する実務上の理由もある。解析はサーバに保存済みの本文を
   読むため、編集したまま解析すると前の本文が解析される。
   ------------------------------------------------------------------ */

// サーバに保存されている本文。編集中かどうかの判定に使う
var gSavedText = null;
var gParseStatus = 'none';
// この月・区分の所見が登録されているか。本文が空かどうかでは判断しない
var gExists = false;

/* 確定版(tz305)と下書き(tz306)の状態。サーバの view_state をそのまま持つ。
     none / draft / confirmed / confirmed_draft
   表に出しているのは、下書きがあれば下書き、無ければ確定版。確定版は
   「予測に何が使われているか」を見せるために別に持つ */
var gViewState = 'none';
var gHasDraft = false;
var gConfirmedEvents = [];

function sub480_syncButtons() {
    var text = $('#remark_text').val();
    var saved = (gSavedText !== null);
    var dirty = saved ? (text !== gSavedText) : (text.trim() !== '');
    var eventCount = $('#remark_events_list .gf_ev_card').length;

    // 空にして押したときは削除になる。保存済みの所見がある間は押せるままにする
    var canSave = dirty && (text.trim() !== '' || (gSavedText || '').trim() !== '');
    // 解析と追加は、保存済みの本文に対して行う
    var ready = saved && !dirty && (gSavedText || '').trim() !== '';
    var isReview = (sub480_cls() === 'review');
    // レビュー所見は本文だけなので、保存できていれば確定できる。
    // 予測所見は補正の内容が要る。下書きがあれば0件でも確定できる
    // （解析した結果「補正するものは無い」と確定する場合がある）
    var canConfirm = isReview ? ready
                              : ready && (eventCount > 0 || gHasDraft);

    $('#btn_remark_save').prop('disabled', !canSave);
    // AIが使えない環境では、順序に関わらず解析は押させない
    // デモでは記録を再生するだけなので、月や保存の状態に関わらず押せる（#43）
    $('#btn_remark_parse').prop('disabled', sub480_isDemo() ? false : (!ready || gAiDisabled));
    // 要約は手順の外なので保存状態に依らない。AIが無い環境では押せない。
    // レビュー所見だけで使える。予測所見の対象月は未来で、備考にあるのは
    // 計画休業程度であり、それは予測が別の経路で既に織り込んでいる
    $('#btn_remark_summary')
        .prop('disabled', gAiDisabled || !isReview)
        .attr('title', isReview
            ? 'その月の日次備考（休業・祝日カレンダーの備考欄）をAIが要約し、本文に挿入します'
            : '日次備考の要約はレビュー所見でのみ使えます');
    $('#btn_remark_add').prop('disabled', !ready);
    $('#btn_remark_confirm, #btn_remark_confirm_text').prop('disabled', !canConfirm);

    // 確定版と下書きの両方があるときの確定は、確定版を置き換える操作になる。
    // 「確定」のままだと、何を何で置き換えるのかが読み取れない
    $('#btn_remark_confirm_label').text(
        gViewState === 'confirmed_draft' ? '下書きで確定する' : '確定');

    // 破棄は下書きがあるときだけ。予測所見だけの操作（レビュー所見は解析しない）
    $('#btn_remark_discard').toggle(gHasDraft && !isReview);
    $('#btn_remark_discard_label').text(
        gViewState === 'confirmed_draft' ? '破棄して確定済みに戻す' : '下書きを破棄');
    // 削除は登録済みの所見がある月でだけ押せる
    $('#btn_remark_delete').prop('disabled', !gExists);

    // ヒントは2枠に出し分ける。所見の枠では本文の操作、補正の枠では表の操作。
    // 1箇所にまとめると、どちらの枠の話をしているのか分からない
    var hint = '';
    if (canSave && text.trim() === '') {
        hint = '「所見を保存」を押すと、この月の所見を削除します。';
    } else if (canSave) {
        hint = 'まず「所見を保存」を押してください。';
    } else if (!ready) {
        hint = isReview ? '所見を入力して保存すると、確定できます。'
                        : '所見を入力して保存すると、解析や追加ができます。';
    } else if (isReview) {
        hint = (gParseStatus === 'confirmed')
             ? '確認済みです。本文を変えた場合はもう一度「確定」を押してください。'
             : '「確定」を押すと、レビューレポートの材料になります。';
    } else {
        hint = '「AIで解析」を押すと、所見から補正の内容を作ります。';
    }
    $('#remark_hint').text(hint);

    var hint2 = '';
    if (!ready) {
        hint2 = '先に所見を保存してください。';
    } else if (gViewState === 'confirmed_draft') {
        hint2 = '誤って解析した場合は「破棄して確定済みに戻す」で元に戻せます。';
    } else if (!canConfirm) {
        hint2 = '「手で追加」または上の「AIで解析」で補正の内容を作ってください。';
    } else if (gParseStatus === 'confirmed') {
        hint2 = '確認済みです。内容を変えた場合はもう一度「確定」を押してください。';
    } else {
        hint2 = '内容を確認して「確定」を押すと、予測とレポートに反映されます。';
    }
    $('#remark_hint2').text(hint2);
}

function btnRemarkConfirm() {
    // レビュー所見は補正を持たない。表が無いので集めても空になるが、
    // 意図を明示するため区分で分ける
    var isReview = (sub480_cls() === 'review');
    var events = isReview ? [] : sub480_collect();

    Swal.fire({
        title: '確定しますか？',
        html: isReview
            ? 'この本文をレビューレポートの材料として確定します。'
            : '確定すると、' + events.length + '件が予測とレポートの補正に使われます。',
        icon: 'question',
        showCancelButton: true,
        confirmButtonText: '確定する',
        cancelButtonText: 'キャンセル',
        customClass: { popup: 'gf-rmk-dialog' }
    }).then(function(r) {
        if (!r.isConfirmed) { return; }

        sub480_post({
            getMode: 'events',
            events: JSON.stringify(events),
            confirm: 'true'
        }, function(res) {
            sub480_render(res);
            sub480_message('success', res.message, res.warnings, '注意');
        });
    });
}

/* ------------------------------------------------------------------
   AI解析（ログをストリームで受け取る）
   ------------------------------------------------------------------ */

// ダイアログに溜めたログ。閉じたあと画面下の実行ログへ書き写す
var gParseLog = '';

function btnRemarkParse() {
    // デモは記録を再生するだけ。本文の有無や下書きの確認は要らない
    if (sub480_isDemo()) {
        sub480_demoParse();
        return;
    }
    if (!$('#remark_text').val().trim()) {
        Swal.fire({ title: '確認', text: '所見が入力されていません。', icon: 'warning',
                    customClass: { popup: 'gf-rmk-dialog' } });
        return;
    }

    /* 下書きがあるときだけ確かめる。解析は下書きを上書きするので、手で直した
       内容が消える。確定版は解析で書き換わらないので、下書きが無いとき
       （確定済みだけのとき）は聞かない。押し間違えても破棄で戻せるため、
       意図した再解析のたびに確認を挟む手間のほうが大きい */
    if (!gHasDraft) {
        sub480_startParse();
        return;
    }

    Swal.fire({
        title: '下書きを上書きしますか？',
        html: '未確定の下書きがあります。<br>解析すると下書きは上書きされます'
            + (gViewState === 'confirmed_draft' ? '（確定済みの内容は残ります）。' : '。'),
        icon: 'warning',
        showCancelButton: true,
        confirmButtonText: '解析する',
        cancelButtonText: 'やめる',
        customClass: { popup: 'gf-rmk-dialog' }
    }).then(function(result) {
        if (result.isConfirmed) { sub480_startParse(); }
    });
}

function sub480_startParse() {
    gParseLog = '';
    $('#remark_msg').empty();

    // ログはダイアログに出す。画面下の実行ログ欄は補正の内容より下にあり、
    // 実行中に目が届かない。処理が進んでいるかを見せる場所は、操作した
    // 位置の近くに要る
    Swal.fire({
        title: 'AIで解析しています',
        html: '<div style="text-align:left;">'
            + '<p id="dlg_parse_status" class="text-muted">AIに問い合わせています...</p>'
            + '<pre id="dlg_parse_log" class="gf_dlg_log"></pre></div>',
        width: 760,
        // 処理中に閉じられると、進行中かどうか分からなくなる
        allowOutsideClick: false,
        allowEscapeKey: false,
        confirmButtonText: '閉じる',
        customClass: { popup: 'gf-rmk-dialog' },
        didOpen: function() {
            Swal.getConfirmButton().disabled = true;
            sub480_runParse();
        }
    }).then(function() {
        // 閉じたあとに画面下のログへ書き写す。あとから読み返せるようにする
        $('#remark_console').text(gParseLog);
        sub480_parseFinished();
    });
}

function sub480_runParse() {
    // デモでは本物の解析ではなく、記録の再生を頼む（#43）。DB には書かれない
    var demo = (typeof gDemoReplay !== 'undefined' && gDemoReplay);
    var postData = { getMode: demo ? 'demo_replay' : 'parse', ym: sub480_ym(), cls: sub480_cls() };
    if ($('#remark_model').length > 0) { postData.model = $('#remark_model').val(); }

    // fetch で少しずつ読む。応答を待ってからまとめて出すと、数分かかる
    // 解析の間なにも起きていないように見える
    fetch(location.pathname, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/x-www-form-urlencoded',
            'X-CSRFToken': (typeof com_csrftoken !== 'undefined') ? com_csrftoken : ''
        },
        body: $.param(postData)
    }).then(function(response) {
        if (!response.ok) { throw new Error('ネットワークの応答に問題があります。'); }

        var reader = response.body.getReader();
        var decoder = new TextDecoder('utf-8');

        function readChunks() {
            return reader.read().then(function(r) {
                if (r.done) {
                    sub480_parseDone('解析が完了しました。');
                    return;
                }
                sub480_appendLog(decoder.decode(r.value, { stream: true }));
                return readChunks();
            });
        }
        return readChunks();
    }).catch(function(error) {
        sub480_appendLog('\n[通信エラー] ' + error.message + '\n');
        sub480_parseDone('通信エラーで中断しました。');
    });
}

function sub480_appendLog(pText) {
    gParseLog += pText;

    var el = document.getElementById('dlg_parse_log');
    if (!el) { return; }
    el.textContent = gParseLog;
    el.scrollTop = el.scrollHeight;
}

function sub480_parseDone(pMessage) {
    $('#dlg_parse_status').text(pMessage);

    var $btn = Swal.getConfirmButton();
    if ($btn) { $btn.disabled = false; }
}

/* ------------------------------------------------------------------
   日次備考の要約（所見の下書き）

   月末に備考を読み返して書き起こす手間と読み落としを減らす。要約は
   textarea へ挿入するだけで保存しない。人が読んで直してから保存する。
   ------------------------------------------------------------------ */

// サーバが流すテキストの区切り。前がログ、後が要約の本文
var SUMMARY_MARKER = '<<<SUMMARY>>>';

var gSummaryRaw = '';

function btnRemarkSummary() {
    gSummaryRaw = '';
    $('#remark_msg').empty();

    Swal.fire({
        title: '日次備考から下書きを作ります',
        html: '<div style="text-align:left;">'
            + '<p id="dlg_sum_status" class="text-muted">AIに問い合わせています...</p>'
            + '<pre id="dlg_sum_log" class="gf_dlg_log gf_dlg_log_small"></pre>'
            + '<textarea id="dlg_sum_text" class="form-control gf_dlg_summary"'
            + ' placeholder="要約がここに流れます。挿入前に直せます。"></textarea>'
            + '<p class="text-muted" style="margin: 6px 0 0 0;">'
            + '備考に書かれていない原因や影響が補われていないか、人名が残っていないかを確かめてから挿入してください。'
            + '</p></div>',
        width: 760,
        allowOutsideClick: false,
        allowEscapeKey: false,
        showCancelButton: true,
        confirmButtonText: '本文に挿入',
        cancelButtonText: '閉じる',
        customClass: { popup: 'gf-rmk-dialog' },
        didOpen: function() {
            // 要約が終わるまで挿入させない。途中の文章を入れると、続きが来ない
            Swal.getConfirmButton().disabled = true;
            sub480_runSummary();
        },
        preConfirm: function() {
            return $(Swal.getPopup()).find('#dlg_sum_text').val();
        }
    }).then(function(r) {
        if (!r.isConfirmed) { return; }
        sub480_insertSummary(r.value);
    });
}

function sub480_runSummary() {
    var postData = { getMode: 'summarize', ym: sub480_ym(), cls: sub480_cls() };
    if ($('#remark_model').length > 0) { postData.model = $('#remark_model').val(); }

    fetch(location.pathname, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/x-www-form-urlencoded',
            'X-CSRFToken': (typeof com_csrftoken !== 'undefined') ? com_csrftoken : ''
        },
        body: $.param(postData)
    }).then(function(response) {
        if (!response.ok) { throw new Error('ネットワークの応答に問題があります。'); }

        var reader = response.body.getReader();
        var decoder = new TextDecoder('utf-8');

        function readChunks() {
            return reader.read().then(function(r) {
                if (r.done) {
                    sub480_summaryDone();
                    return;
                }
                gSummaryRaw += decoder.decode(r.value, { stream: true });
                sub480_renderSummary();
                return readChunks();
            });
        }
        return readChunks();
    }).catch(function(error) {
        gSummaryRaw += '\n[通信エラー] ' + error.message + '\n';
        sub480_renderSummary();
        sub480_summaryDone();
    });
}

// 届いた分を、区切りの前後でログと本文に振り分けて描き直す
function sub480_renderSummary() {
    var at = gSummaryRaw.indexOf(SUMMARY_MARKER);
    var log = (at < 0) ? gSummaryRaw : gSummaryRaw.substring(0, at);
    var text = (at < 0) ? '' : gSummaryRaw.substring(at + SUMMARY_MARKER.length).replace(/^\n/, '');

    var logEl = document.getElementById('dlg_sum_log');
    if (logEl) {
        logEl.textContent = log;
        logEl.scrollTop = logEl.scrollHeight;
    }
    var textEl = document.getElementById('dlg_sum_text');
    if (textEl && at >= 0) {
        textEl.value = text;
        textEl.scrollTop = textEl.scrollHeight;
    }
}

function sub480_summaryDone() {
    var ok = (gSummaryRaw.indexOf(SUMMARY_MARKER) >= 0)
          && $('#dlg_sum_text').val().trim() !== '';

    $('#dlg_sum_status').text(ok ? '要約ができました。内容を確かめて「本文に挿入」を押してください。'
                                 : '要約できませんでした。ログを確認してください。');

    var $btn = Swal.getConfirmButton();
    if ($btn) { $btn.disabled = !ok; }
}

// 所見の欄に本文を入れる。val() で入れただけでは autosize が高さを測り直さない
function sub480_setText(pText) {
    var $area = $('#remark_text');
    $area.val(pText);
    if (typeof autosize !== 'undefined') {
        autosize.update($area);
    }
}

// 本文の末尾に足す。上書きしないのは、既に書いた文章を消さないため。
// 保存はしない。挿入しただけでは「未保存の編集」になり、保存ボタンが押せる
function sub480_insertSummary(pText) {
    var text = (pText || '').trim();
    if (!text) { return; }

    var $area = $('#remark_text');
    var current = $area.val();
    sub480_setText(current.trim() === '' ? text : current.replace(/\s+$/, '') + '\n\n' + text);

    // 手で打ったときと同じ経路で「編集中」にする
    $area.trigger('input');
    $area.focus();

    sub480_message('info', '下書きを本文に挿入しました。内容を確かめて「所見を保存」を押してください。');
}

function sub480_parseFinished() {
    // デモの再生は何も保存していない。表はそのままで、そのことを伝える
    if (typeof gDemoReplay !== 'undefined' && gDemoReplay) {
        sub480_message('info', 'デモのため、解析結果は保存していません。'
            + '表示中の補正は、登録済みの内容です。');
        return;
    }
    // 保存はサーバ側で終わっているので、表は読み直して反映する
    sub480_post({ getMode: 'get' }, function(res) {
        sub480_render(res);
        // 確定済みがあるときは、予測にはまだ確定版が使われていると伝える。
        // 解析で補正が置き換わったと受け取られないようにする
        sub480_message('info', res.view_state === 'confirmed_draft'
            ? '解析結果を下書きとして読み込みました。「下書きで確定する」を押すまで、'
              + '予測には確定済みの内容が使われます。'
            : '解析結果を読み込みました。内容を確認して「確定」を押してください。');
    });
}

/* ------------------------------------------------------------------
   表示
   ------------------------------------------------------------------ */

// 状態ごとのバッジ。draft は旧来の「解析済み（未確認）」と同じ見え方にする
var REMARK_STATE_BADGE = {
    none:            { cls: 'gf_rmk_none',            label: '未解析' },
    draft:           { cls: 'gf_rmk_parsed',          label: '解析済み（未確認）' },
    confirmed:       { cls: 'gf_rmk_confirmed',       label: '確認済み' },
    confirmed_draft: { cls: 'gf_rmk_confirmed_draft', label: '確認済み｜下書きあり' }
};

function sub480_render(pRes) {
    gSavedText = pRes.remark_text;
    gParseStatus = pRes.parse_status;
    gExists = !!pRes.exists;
    gViewState = pRes.view_state || 'none';
    gHasDraft = !!pRes.has_draft;
    gConfirmedEvents = pRes.confirmed_events || [];

    var badge = REMARK_STATE_BADGE[gViewState] || REMARK_STATE_BADGE.none;
    $('#remark_status_badge')
        .removeClass('gf_rmk_none gf_rmk_parsed gf_rmk_confirmed gf_rmk_confirmed_draft')
        .addClass(badge.cls)
        .text(badge.label);

    sub480_renderDraftBanner(pRes);

    var meta = [];
    if (pRes.updated_at) {
        meta.push('更新 ' + pRes.updated_at + (pRes.updated_by ? '（' + pRes.updated_by + '）' : ''));
    }
    if (pRes.parsed_at) {
        meta.push('解析 ' + pRes.parsed_at + (pRes.parsed_model ? '（' + pRes.parsed_model + '）' : ''));
    }
    $('#remark_meta').text(meta.join(' / '));

    sub480_renderEvents(pRes.events || [], pRes.grounding || [], null, pRes.asks || []);
    sub480_syncButtons();
}

/* 確定版と下書きの両方があるときの案内。

   予測に何が使われているかを必ず書く。解析した時点で補正が置き換わった
   ように見えると、確定済みの補正が消えたと受け取られる（実際は確定版が
   そのまま予測に使われている）。件数を並べて、確定版と下書きの差を見せる */
function sub480_renderDraftBanner(pRes) {
    var $banner = $('#remark_draft_banner');
    if (gViewState !== 'confirmed_draft') {
        $banner.hide().empty();
        return;
    }

    var draftCount = (pRes.events || []).length;
    var when = pRes.parsed_at ? '（AI解析 ' + sub480_escape(pRes.parsed_at) + '）' : '';

    $banner.html(
        '<i class="fa-solid fa-triangle-exclamation"></i> '
        + '<b>未確定の下書きがあります</b>' + when + '<br>'
        + '予測には確定済みの内容（' + gConfirmedEvents.length + '件）が使われています。'
        + '下書きは ' + draftCount + '件です。 '
        + '<a href="#" onclick="return btnRemarkShowConfirmed()">確定済みの内容を見る</a>'
    ).show();
}

/* 確定版を読み取り専用で見せる。表には下書きが出ているので、見比べる手段が要る */
function btnRemarkShowConfirmed() {
    var html;
    if (gConfirmedEvents.length === 0) {
        html = '<p class="text-muted">確定済みの補正はありません。</p>';
    } else {
        html = '<table class="table table-condensed" style="text-align:left; font-size:13px;">'
             + '<thead><tr><th>イベント</th><th>種別</th><th>期間</th><th class="text-right">係数</th></tr></thead><tbody>';
        for (var i = 0; i < gConfirmedEvents.length; i++) {
            var e = gConfirmedEvents[i];
            html += '<tr><td>' + sub480_escape(e.name || '(名称なし)') + '</td>'
                  + '<td>' + sub480_escape(gTypeNames[e.type] || e.type || '') + '</td>'
                  + '<td>' + sub480_escape(e.start_date || '') + '〜'
                  + sub480_escape(e.end_date || '（終了期限なし）') + '</td>'
                  + '<td class="text-right">'
                  + (e.factor_mid !== null && e.factor_mid !== undefined && e.factor_mid !== ''
                        ? sub480_escape(String(e.factor_mid)) : '—')
                  + '</td></tr>';
        }
        html += '</tbody></table>';
    }

    Swal.fire({
        title: '確定済みの内容（予測に使われています）',
        html: html,
        width: 760,
        customClass: { popup: 'gf-rmk-dialog' },
        confirmButtonText: '閉じる'
    });
    return false;
}

/* 下書きを捨てる。誤って解析を押したときの戻し方。

   確定版は解析で書き換わらないので、下書きを消せば元どおりになる。
   ただし下書きに手で直した内容があればそれも消えるので、1回確かめる */
function btnRemarkDiscard() {
    var toConfirmed = (gViewState === 'confirmed_draft');
    Swal.fire({
        title: toConfirmed ? '確定済みの内容に戻しますか？' : '下書きを破棄しますか？',
        html: toConfirmed
            ? '下書きを破棄して、確定済みの内容（' + gConfirmedEvents.length + '件）に戻します。<br>'
              + '下書きで手を加えた内容も消えます。'
            : '下書きを破棄します。この月には確定済みの補正がないため、補正は空になります。',
        icon: 'warning',
        showCancelButton: true,
        confirmButtonText: toConfirmed ? '破棄して戻す' : '破棄する',
        cancelButtonText: 'やめる',
        customClass: { popup: 'gf-rmk-dialog' }
    }).then(function(result) {
        if (!result.isConfirmed) { return; }
        sub480_post({ getMode: 'discard' }, function(res) {
            sub480_render(res);
            sub480_message('info', res.message || '下書きを破棄しました。');
        });
    });
}

function btnRemarkAddEvent() {
    var events = sub480_collect();
    // 描き直しで開閉が既定に戻らないよう、今の開閉を控えておく。
    // 追加したカードは名前が空なので開いて描かれる
    var openStates = $('#remark_events_list .gf_ev_card').map(function() {
        return !$(this).hasClass('gf_ev_collapsed');
    }).get();
    events.push({
        name: '', type: 'period', start_date: '', end_date: '',
        factor_low: '', factor_mid: '', factor_high: '',
        rationale: '', use_for_forecast: true, use_for_report: true
    });
    sub480_renderEvents(events, null, openStates);
    sub480_syncButtons();

    // 描き直しで指摘が消えるため、付け直す。追加した行だけでなく、
    // 既にあった行の指摘まで消えてしまう
    sub480_groundingLater();
}

function sub480_renderEvents(pEvents, pGrounding, pOpenStates, pAsks) {
    var html = '';

    for (var i = 0; i < pEvents.length; i++) {
        html += sub480_eventCard(pEvents[i], i + 1);
    }

    var $list = $('#remark_events_list');
    $list.html(html);

    $list.off('change', '.rmk_level').on('change', '.rmk_level', function() {
        sub480_applyLevel($(this).closest('.gf_ev_card'));
    });
    $list.off('input change', '.rmk_pct').on('input change', '.rmk_pct', function() {
        sub480_applyLevel($(this).closest('.gf_ev_card'));
    });
    // 根拠の強さを変えたら係数の幅を作り直す（推測なら効果なしまで広げる。gitea issue #53）
    $list.off('change', '.rmk_conf').on('change', '.rmk_conf', function() {
        sub480_applyLevel($(this).closest('.gf_ev_card'));
    });

    // 指摘の対象になる項目を直したら洗い直す。名前空間を付けて、上の
    // ハンドラを外さないようにする。
    // 日付は changeDate も見る。bootstrap-datepicker はカレンダーから
    // 選んだときに change を出さない経路がある
    $list.off('.grd').on('change.grd changeDate.grd',
                         '.rmk_type, .rmk_start, .rmk_end, .rmk_level, .rmk_conf,'
                         + ' .rmk_low, .rmk_mid, .rmk_high',
                         function() {
                             // 値が変われば、前の確認はその値に対するものでは
                             // なくなる。承知を持ち越すと、見ていない値まで
                             // 黙って通ってしまう
                             $(this).closest('.gf_ev_card').data('ack', false);
                             sub480_groundingLater();
                         });
    // 名前も指摘の対象（日本語以外の文字・語の混入。github #50）。値ではないので、
    // 承知は外さない
    $list.on('change.grd', '.rmk_name', function() {
        sub480_groundingLater();
    });
    $list.on('input.grd', '.rmk_pct', function() {
        $(this).closest('.gf_ev_card').data('ack', false);
        sub480_groundingLater();
    });

    // 承知の切り替えは値を変えないので、そのまま出し直す
    $list.on('change.grd', '.rmk_ack', function() {
        $(this).closest('.gf_ev_card').data('ack', $(this).is(':checked'));
        sub480_groundingLater();
    });

    // 日付はカレンダーから選ぶ。カードは描き直すたびに作り直されるので、
    // ここで毎回付け直す
    if (typeof($.fn.datepicker) !== 'undefined') {
        $list.find('.rmk_day').datepicker({
            language: 'ja',
            format: 'yyyy-mm-dd',
            todayHighlight: true,
            autoclose: true,
            clearBtn: true      // 終了日は「無し」にできる必要がある
        });
    }

    // 開閉と要約（github issue #27）。
    // 見出しの空いた所か開閉ボタンを押すと開閉する。名前の欄・削除ボタン・
    // 指摘の目印を押したときは開閉しない（名前の編集や削除の邪魔になる）
    $list.off('.sum');
    $list.on('click.sum', '.gf_ev_head', function(ev) {
        var $t = $(ev.target);
        if (!$t.closest('.gf_ev_toggle').length
            && $t.closest('input, select, button, a, label').length) {
            return;
        }
        var $card = $(this).closest('.gf_ev_card');
        sub480_setCardOpen($card, $card.hasClass('gf_ev_collapsed'));
    });
    // 値を変えたら要約を書き直す。率や見立ての変更では、係数が別のハンドラで
    // 入るので、その後に読む
    $list.on('input.sum change.sum changeDate.sum', 'input, select', function() {
        var $card = $(this).closest('.gf_ev_card');
        setTimeout(function() { sub480_updateSummary($card); }, 0);
    });

    // 保存済みの値に合わせて、率の入力欄の出し分けと係数の編集可否を整える
    $list.find('.gf_ev_card').each(function() {
        sub480_syncRow($(this));
        sub480_syncRationale($(this));
        sub480_updateSummary($(this));
    });

    // 描き直す前の開閉を引き継ぐ（イベントの追加で全体を描き直すため）
    if (pOpenStates) {
        $list.find('.gf_ev_card').each(function(i) {
            if (i < pOpenStates.length) { sub480_setCardOpen($(this), pOpenStates[i]); }
        });
    }

    sub480_applyGrounding(pGrounding, pAsks);
    sub480_bindAsk($list);

    $('#remark_events_wrap').toggle(pEvents.length > 0);
    $('.gf_ev_toggle_all').toggle(pEvents.length > 0);
    $('#remark_events_empty').toggle(pEvents.length === 0);
}

/* ------------------------------------------------------------------
   本文から導けない値の指摘

   読み込み時に一度出すだけでは、日付や種別を直して矛盾が無くなっても
   指摘が残る。消えない指摘は確認の役に立たず、無視する癖を付けてしまう。

   判定はサーバに問い合わせる。式を画面へ写すと、片方だけ直された状態を
   招く（係数の計算式で既に同じ危うさを抱えている）。
   ------------------------------------------------------------------ */

var gGroundingTimer = null;

function sub480_applyGrounding(pGrounding, pAsks) {
    var map = {};
    if (pGrounding) {
        for (var g = 0; g < pGrounding.length; g++) {
            map[pGrounding[g].index] = pGrounding[g];
        }
    }
    var asks = {};
    for (var a = 0; a < (pAsks || []).length; a++) { asks[pAsks[a]] = true; }

    $('#remark_events_list .gf_ev_card').each(function(i) {
        sub480_setCardWarnings($(this), map[i]);
        // 聞き返しは、問い合わせの結果が来たときだけ出し入れする（pAsks が null なら触らない）
        if (pAsks) { sub480_setCardAsk($(this), !!asks[i]); }
    });
}

/* ------------------------------------------------------------------
   数量の書かれていない所見の聞き返し（github #45）

   所見に数量が無く係数を置かなかったイベントに、「予測に効かせますか、
   効かせるならどれくらいですか」と聞く。答えは「影響の見立て」で選び、
   根拠に「運営者の見立て:」として残す。確定は止めない（未回答なら記録として使う）
   ------------------------------------------------------------------ */

var RMK_ASK_TEMPLATE = '運営者の見立て: （例: 1割増。期間中の来場がどれくらい増減しそうか）\n理由: ';

function sub480_setCardAsk($pCard, pAsk) {
    var $box = $pCard.find('.gf_ev_ask');
    var wasAsk = $box.is(':visible') || $pCard.data('asked');
    if (pAsk) {
        $box.html('<div><i class="fa fa-question-circle"></i> 所見に数量が書かれていないため、係数を置いていません。'
                + '<b>予測に効かせますか？</b> 効かせるなら、どれくらい増減しそうですか（例: 1割増）。</div>'
                + '<div class="gf_ev_ask_btns">'
                + '<button type="button" class="btn btn-default btn-xs rmk_ask_no">効かせない（記録のみ）</button>'
                + '<button type="button" class="btn btn-primary btn-xs rmk_ask_yes">効かせる（見立てを入力）</button>'
                + '</div>').show();
        // 聞き返しが新しく付いたカードは開く。畳んだままだと見落とす
        if (!wasAsk) { sub480_setCardOpen($pCard, true); }
        $pCard.data('asked', true);
    } else {
        $box.empty().hide();
        $pCard.data('asked', false);
    }
}

function sub480_bindAsk($pList) {
    $pList.off('click', '.rmk_ask_no').on('click', '.rmk_ask_no', function() {
        var $card = $(this).closest('.gf_ev_card');
        // 記録のみにする。種別の変更は指摘の洗い直しも起こす
        $card.find('.rmk_type').val('note').trigger('change');
        sub480_setCardAsk($card, false);
    });
    $pList.off('click', '.rmk_ask_yes').on('click', '.rmk_ask_yes', function() {
        var $card = $(this).closest('.gf_ev_card');
        sub480_setCardOpen($card, true);
        // 係数の無いイベントは「予測」が外れている（正規化で外す）。効かせるなら付ける
        $card.find('.rmk_fc').prop('checked', true);
        $card.find('.rmk_level').focus();
        sub480_openRationale($card.find('.rmk_rationale_btn')[0], RMK_ASK_TEMPLATE);
    });
}

function sub480_setCardWarnings($pCard, pFinding) {
    var messages = (pFinding && pFinding.messages) || [];
    var has = (messages.length > 0);
    // 承知できる指摘か（github #54）。直せば消える指摘（文字の混入など）だけのカードには
    // チェックボックスを出さず、承知済みとしても扱わない。直すまで要確認のまま残す
    var ackable = has && (pFinding.ackable === undefined || !!pFinding.ackable);
    // 承知の状態はカード側を正とする。押した直後はまだサーバへ届いていない
    var ack = ackable && !!$pCard.data('ack');
    var html = '';

    for (var i = 0; i < messages.length; i++) {
        html += '<div><i class="fa fa-exclamation-triangle"></i> '
              + sub480_escape(messages[i]) + '</div>';
    }

    // 承知の操作は指摘と同じ枠に置く。指摘を読んだ流れで押せる位置にないと、
    // 何に対する確認なのか分からなくなる
    // 文面はどの指摘にも当てはまる言い方にする（github #54）。何を承知するかは、
    // すぐ上の指摘の文が説明する
    if (ackable) {
        html += '<label class="gf_ev_ack">'
              + '<input type="checkbox" class="rmk_ack"' + (ack ? ' checked' : '') + '> '
              + sub480_escape(gAckLabel)
              + '</label>';
    } else if (has) {
        html += '<div class="gf_ev_fix_hint">直すと指摘は消えます。</div>';
    }

    // 要確認になったカードは開く。畳んだままだと指摘を見落とす。
    // 要確認のままのカードを毎回開き直すと、畳んでおけなくなるので、
    // 要確認に変わったときだけ開く
    var wasWarn = $pCard.hasClass('gf_ev_card_warn');
    if (has && !ack && !wasWarn) {
        sub480_setCardOpen($pCard, true);
    }

    $pCard.toggleClass('gf_ev_card_warn', has && !ack);

    // 承知しても目印は残す。消してしまうと、指摘があった行かどうかが
    // 畳んだ状態から読めない
    $pCard.find('.gf_ev_warn_badge')
          .toggleClass('gf_ev_warn_badge_ack', has && ack)
          .html(has && ack ? '<i class="fa fa-check"></i> 確認済み'
                           : '<i class="fa fa-exclamation-triangle"></i> 要確認')
          .toggle(has);

    $pCard.find('.gf_ev_warns')
          .toggleClass('gf_ev_warns_ack', has && ack)
          .html(html)
          .toggle(has);
}

// 入力のたびに問い合わせない。日付は1文字ずつ変わるため、打ち終わるのを待つ
function sub480_groundingLater() {
    if (gGroundingTimer) { clearTimeout(gGroundingTimer); }
    gGroundingTimer = setTimeout(sub480_groundingCheck, 400);
}

function sub480_groundingCheck() {
    gGroundingTimer = null;

    if ($('#remark_events_list .gf_ev_card').length === 0) {
        return;
    }

    // 判定は保存済みの本文に対して行う。編集中の本文を送らないのは、
    // 保存していない文章を根拠に指摘を消してしまわないため
    $.ajax({
        type: 'POST',
        url: location.pathname,
        dataType: 'json',
        data: {
            getMode: 'check',
            ym: sub480_ym(),
            cls: sub480_cls(),
            events: JSON.stringify(sub480_collect())
        },
        beforeSend: function(xhr) {
            if (typeof com_csrftoken !== 'undefined') {
                xhr.setRequestHeader('X-CSRFToken', com_csrftoken);
            }
        }
    }).done(function(res) {
        // 失敗しても画面は止めない。指摘は確定時にもう一度出る
        if (res.remark_success) { sub480_applyGrounding(res.grounding, res.asks); }
    });
}

// 1イベント分のカード。項目は Bootstrap のグリッドで並べ、狭い画面では
// 各項目が縦に積まれる。表に詰めるとプルダウンや日付が見切れる
function sub480_eventCard(pEvent, pNo) {
    var e = pEvent;
    // 承知したかどうかはカードに持たせる。指摘の枠に置くと、枠が出ていない
    // 間に保存したときに落ちる
    // 既定は畳む（見出しの1行だけ）。件数が増えると縦に長くなり、一覧として
    // 見渡せなくなるため。要確認の指摘が付いたカードは、指摘を付けるときに開く。
    // 名前の無いカード（手で追加した直後）は入力するので開いておく（github issue #27）
    var collapsed = !!(e.name || '').trim();
    var html = '<div class="gf_ev_card' + (collapsed ? ' gf_ev_collapsed' : '') + '"'
             + ' data-ack="' + (e.ack ? '1' : '') + '">';

    // 指摘の入れ物は常に置き、中身だけを差し替える。カードごと描き直すと
    // 入力中の値と焦点が飛ぶ（指摘は編集のたびに出し入れするため）
    html += '<div class="gf_ev_head">'
          + '<span class="gf_ev_no">' + pNo + '</span>'
          + '<input type="text" class="rmk_name" placeholder="イベント名" value="' + sub480_attr(e.name) + '">'
          + '<span class="gf_ev_summary"></span>'
          + '<span class="gf_ev_warn_badge" style="display:none;">'
          + '<i class="fa fa-exclamation-triangle"></i> 要確認</span>'
          + '<button type="button" class="btn btn-default btn-xs"'
          + ' onclick="sub480_removeCard(this)" title="このイベントを削除">'
          + '<i class="fa fa-trash"></i></button>'
          + '<button type="button" class="btn btn-default btn-xs gf_ev_toggle" title="開く／畳む">'
          + '<i class="fa ' + (collapsed ? 'fa-chevron-down' : 'fa-chevron-up') + '"></i></button>'
          + '</div>';

    // 本文から導けない値の指摘。AIの出力を鵜呑みにしないよう、カードの
    // 先頭に出す。確定は止めない（推定であって証明ではない）
    html += '<div class="gf_ev_warns" style="display:none;"></div>';
    // 数量が無く係数の無いイベントへの聞き返し（github #45）
    html += '<div class="gf_ev_ask" style="display:none;"></div>';

    html += '<div class="gf_ev_body">';

    // 1段目: いつ・どんな種類の出来事か
    html += '<div class="row">';
    html += '<div class="col-md-3 col-sm-6 col-xs-12 gf_ev_field"><label>種別</label>'
          + '<select class="rmk_type">' + sub480_typeOptions(e.type) + '</select></div>';
    html += '<div class="col-md-3 col-sm-6 col-xs-12 gf_ev_field"><label>開始日</label>'
          + '<input type="text" class="rmk_start rmk_day" placeholder="YYYY-MM-DD" value="'
          + sub480_attr(e.start_date) + '" autocomplete="off"></div>';
    html += '<div class="col-md-3 col-sm-6 col-xs-12 gf_ev_field"><label>終了日</label>'
          + '<input type="text" class="rmk_end rmk_day" placeholder="終了期限なし" value="'
          + sub480_attr(e.end_date) + '" autocomplete="off"></div>';
    html += '<div class="col-md-3 col-sm-6 col-xs-12 gf_ev_field gf_ev_use"><label>用途</label>'
          + '<label><input type="checkbox" class="rmk_fc"' + (e.use_for_forecast ? ' checked' : '') + '> 予測</label>'
          + '<label><input type="checkbox" class="rmk_rp"' + (e.use_for_report ? ' checked' : '') + '> レポート</label>'
          + '</div>';
    html += '</div>';

    // 2段目: どれだけ影響するか
    html += '<div class="row">';
    html += '<div class="col-md-3 col-sm-6 col-xs-12 gf_ev_field"><label>影響の見立て</label>'
          + '<select class="rmk_level">' + sub480_levelOptions(e) + '</select>'
          + '<div class="rmk_pct_wrap" style="display:none; margin-top:4px;">'
          + '<input type="number" class="rmk_pct" step="1" placeholder="例 -7（%）" value="'
          + sub480_attr(sub480_percentOf(e)) + '"></div></div>';

    // 根拠の強さ（gitea issue #53）。評価のときに「見立てが外れた」のか「自信が無いと
    // 言っていたとおり効かなかった」のかを区別するために残す。推測なら幅を効果なしまで広げる
    html += '<div class="col-md-2 col-sm-6 col-xs-12 gf_ev_field"><label>根拠の強さ</label>'
          + '<select class="rmk_conf">' + sub480_confidenceOptions(e.confidence) + '</select></div>';

    html += '<div class="col-md-3 col-sm-6 col-xs-12 gf_ev_field">'
          + '<label>係数（下限 / 中央 / 上限）</label>'
          + '<div class="gf_ev_factors">'
          + '<input type="text" class="rmk_low"  value="' + sub480_attr(e.factor_low) + '" readonly>'
          + '<input type="text" class="rmk_mid"  value="' + sub480_attr(e.factor_mid) + '" readonly>'
          + '<input type="text" class="rmk_high" value="' + sub480_attr(e.factor_high) + '" readonly>'
          + '</div></div>';

    html += '<div class="col-md-4 col-sm-6 col-xs-12 gf_ev_field"><label>根拠・補足情報</label>'
          + '<input type="hidden" class="rmk_rationale" value="' + sub480_attr(e.rationale) + '">'
          + '<div class="gf_ev_rationale">'
          + '<button type="button" class="btn btn-info btn-xs rmk_rationale_btn"'
          + ' onclick="sub480_openRationale(this)"><i class="fa fa-pencil"></i> 入力</button>'
          + '<span class="rmk_rationale_state"></span>'
          + '</div></div>';
    html += '</div>';

    html += '</div></div>';
    return html;
}

/* ------------------------------------------------------------------
   カードの開閉と要約（github issue #27）

   補正の件数が増えると、全部を開いたカードでは縦に長くなり一覧として
   見渡せない。畳んだときは見出しの1行に、期間・増減率・用途を出す。
   入力欄は畳んでも DOM に残すので、保存・確定・指摘の処理は変わらない
   ------------------------------------------------------------------ */

function sub480_setCardOpen($pCard, pOpen) {
    $pCard.toggleClass('gf_ev_collapsed', !pOpen);
    $pCard.find('.gf_ev_toggle .fa')
          .toggleClass('fa-chevron-up', !!pOpen)
          .toggleClass('fa-chevron-down', !pOpen);
}

function btnRemarkToggleAll(pOpen) {
    $('#remark_events_list .gf_ev_card').each(function() {
        sub480_setCardOpen($(this), pOpen);
    });
}

// 「10/10　+1%　予測・レポート」の形。日付は年を省く（対象月の前後に限られるため）
function sub480_updateSummary($pCard) {
    var md = function(pDay) {
        var m = /^\d{4}-(\d{2})-(\d{2})$/.exec((pDay || '').trim());
        return m ? m[1] + '/' + m[2] : '';
    };
    var start = md($pCard.find('.rmk_start').val());
    var end = md($pCard.find('.rmk_end').val());
    var period = start ? (end && end !== start ? start + '〜' + end : (end ? start : start + '〜')) : '日付未入力';

    var mid = parseFloat($pCard.find('.rmk_mid').val());
    var effect;
    if (isNaN(mid)) {
        effect = '記録のみ';
    } else {
        var pct = Math.round((mid - 1) * 100);
        effect = (pct > 0 ? '+' : '') + pct + '%';
    }

    var uses = [];
    if ($pCard.find('.rmk_fc').is(':checked')) { uses.push('予測'); }
    if ($pCard.find('.rmk_rp').is(':checked')) { uses.push('レポート'); }

    // 根拠の強さは選ばれているときだけ添える（gitea issue #53）
    var conf = sub480_confidenceName($pCard.find('.rmk_conf').val());

    $pCard.find('.gf_ev_summary').html(
        '<span class="gf_ev_sum_period">' + sub480_escape(period) + '</span>'
        + '<span class="gf_ev_sum_effect">' + sub480_escape(effect) + '</span>'
        + '<span class="gf_ev_sum_conf">' + sub480_escape(conf) + '</span>'
        + '<span class="gf_ev_sum_use">' + sub480_escape(uses.join('・') || '用途なし') + '</span>');
}

function sub480_removeCard(pButton) {
    $(pButton).closest('.gf_ev_card').remove();

    // 番号を振り直す。削除したあと番号が飛ぶと、何件あるのか読み取れない
    $('#remark_events_list .gf_ev_no').each(function(i) {
        $(this).text(i + 1);
    });

    var left = $('#remark_events_list .gf_ev_card').length;
    $('#remark_events_wrap').toggle(left > 0);
    $('.gf_ev_toggle_all').toggle(left > 0);
    $('#remark_events_empty').toggle(left === 0);
    sub480_syncButtons();

    // 削除で番号が繰り上がる。指摘は位置で対応させているので付け直す
    sub480_groundingLater();
}

/* ------------------------------------------------------------------
   根拠

   表の中では有無だけを示し、編集は別窓で行う。根拠は半年後に妥当性を
   見直すための文章で、短く切り詰められると役に立たない。
   ------------------------------------------------------------------ */

function sub480_openRationale(pButton, pTemplate) {
    // 親は根拠の欄(.gf_ev_field)。表の時代は td だったが、カードに変えたとき
    // ここだけ残り、何にも当たらないまま黙って書き込みが消えていた(gitea #54)
    var $cell = $(pButton).closest('.gf_ev_field');
    var $input = $cell.find('.rmk_rationale');
    var name = $cell.closest('.gf_ev_card').find('.rmk_name').val() || '(名称なし)';

    Swal.fire({
        title: '補足入力',
        html: '<div style="text-align:left;">'
            + '<p style="margin-bottom:6px;">' + sub480_escape(name) + '</p>'
            + '<p class="text-muted" style="margin-bottom:6px;">'
            + 'なぜその見立てにしたのかを書いてください。'
            + '所見のどの記述を根拠にしたか、過去に似た事例があったかなど。</p>'
            // 評価に耐える根拠の3要素を、空欄のときに型として見せる（gitea issue #53）。
            // 何を書けば十分か示されていないと、係数と食い違う根拠になりやすい
            + '<textarea id="dlg_rationale" class="form-control" rows="6" placeholder="'
            + '①何が起きるか　②なぜ来場に効くか　③どれくらい自信があるか&#10;'
            + '例: 4/23 に設備更新。店頭掲示と LINE で告知するため来場増を見込む。&#10;'
            + '　　実績の裏付けは無いので中値は控えめ、下限は効果なしとする。"></textarea>'
            + '</div>',
        width: 640,
        showCancelButton: true,
        confirmButtonText: '決定',
        cancelButtonText: 'キャンセル',
        customClass: { popup: 'gf-rmk-dialog' },
        didOpen: function() {
            // value 属性に入れるとHTMLとして解釈される余地が残る。
            // 要素へ値として設定する
            // 聞き返しから開いたときは、見立てのひな形を足す（github #45）。既に書いてあれば足さない
            var value = $input.val();
            if (pTemplate && value.indexOf('運営者の見立て') < 0) {
                value = (value ? value + '\n' : '') + pTemplate;
            }
            $(Swal.getPopup()).find('#dlg_rationale').val(value).focus();
        },
        preConfirm: function() {
            return $(Swal.getPopup()).find('#dlg_rationale').val();
        }
    }).then(function(r) {
        if (!r.isConfirmed) { return; }
        var $card = $cell.closest('.gf_ev_card');
        var changed = ($input.val() !== r.value);
        $input.val(r.value);
        sub480_syncRationale($card);

        // 根拠も指摘の対象（係数との食い違い。gitea issue #52）。書き換えたら洗い直す。
        // 前の確認は前の根拠に対するものなので、ほかの値を変えたときと同じく外す
        if (changed) {
            $card.data('ack', false);
            sub480_groundingLater();
        }
    });
}

function sub480_syncRationale($pRow) {
    var text = $pRow.find('.rmk_rationale').val() || '';
    var $state = $pRow.find('.rmk_rationale_state');

    if (text.trim() === '') {
        // 根拠が無いと確定できない。表を見た時点で分かるようにする
        $state.html('<span style="color:#C0392B;">未入力</span>');
        return;
    }

    var head = text.trim().replace(/\s+/g, ' ');
    if (head.length > 18) { head = head.substring(0, 18) + '…'; }
    $state.html('<span style="color:#4B5F71;" title="'
              + sub480_attr(text) + '">' + sub480_escape(head) + '</span>');
}

/* ------------------------------------------------------------------
   影響の見立て → 係数
   ------------------------------------------------------------------ */

function sub480_levelOptions(pEvent) {
    var selected = sub480_levelOf(pEvent);
    var html = '';

    for (var i = 0; i < gFactorPresets.length; i++) {
        var p = gFactorPresets[i];
        var text = p.name + (p.percent === 0 ? '' : '（' + (p.percent > 0 ? '+' : '') + p.percent + '%）');
        html += '<option value="' + p.key + '"' + (p.key === selected ? ' selected' : '') + '>' + text + '</option>';
    }

    html += '<option value="' + RMK_PCT_KEY + '"' + (selected === RMK_PCT_KEY ? ' selected' : '') + '>% で指定</option>';
    html += '<option value="' + RMK_MANUAL_KEY + '"' + (selected === RMK_MANUAL_KEY ? ' selected' : '') + '>個別指定</option>';
    return html;
}

// 保存済みの係数が、どのプリセットから作られたものかを引き直す
function sub480_levelOf(pEvent) {
    if (pEvent.factor_mid === null || pEvent.factor_mid === undefined || pEvent.factor_mid === '') {
        return 'none';
    }

    // 推測なら幅を広げた形で保存されているので、プリセットにも同じ直しを当てて比べる
    for (var i = 0; i < gFactorPresets.length; i++) {
        var p = sub480_applyConfidence(gFactorPresets[i], pEvent.confidence);
        if (sub480_sameFactors(p, pEvent)) { return gFactorPresets[i].key; }
    }
    return RMK_MANUAL_KEY;
}

function sub480_percentOf(pEvent) {
    if (pEvent.factor_mid === null || pEvent.factor_mid === undefined || pEvent.factor_mid === '') {
        return '';
    }
    return Math.round((parseFloat(pEvent.factor_mid) - 1) * 1000) / 10;
}

function sub480_sameFactors(pA, pB) {
    return sub480_num(pA.factor_low) === sub480_num(pB.factor_low)
        && sub480_num(pA.factor_mid) === sub480_num(pB.factor_mid)
        && sub480_num(pA.factor_high) === sub480_num(pB.factor_high);
}

function sub480_num(pValue) {
    if (pValue === null || pValue === undefined || pValue === '') { return null; }
    return Math.round(parseFloat(pValue) * 10000) / 10000;
}

function sub480_applyLevel($pRow) {
    var key = $pRow.find('.rmk_level').val();

    if (key === RMK_MANUAL_KEY) {
        sub480_syncRow($pRow);
        return;
    }

    var factors;
    if (key === RMK_PCT_KEY) {
        factors = sub480_factorsFromPercent($pRow.find('.rmk_pct').val());
    } else {
        factors = sub480_presetByKey(key);
    }
    // 個別指定では手で入れた幅を尊重し、根拠の強さでは直さない（上で return 済み）
    factors = sub480_applyConfidence(factors, $pRow.find('.rmk_conf').val());

    $pRow.find('.rmk_low').val(factors.factor_low === null ? '' : factors.factor_low);
    $pRow.find('.rmk_mid').val(factors.factor_mid === null ? '' : factors.factor_mid);
    $pRow.find('.rmk_high').val(factors.factor_high === null ? '' : factors.factor_high);

    sub480_syncRow($pRow);
}

function sub480_syncRow($pRow) {
    var key = $pRow.find('.rmk_level').val();
    $pRow.find('.rmk_pct_wrap').toggle(key === RMK_PCT_KEY);
    // 個別指定のときだけ係数を直接触れるようにする。プリセットで作った値を
    // 手で書き換えられると、選択と実際の値がずれたまま保存される
    $pRow.find('.rmk_low, .rmk_mid, .rmk_high').prop('readonly', key !== RMK_MANUAL_KEY);
}

function sub480_presetByKey(pKey) {
    for (var i = 0; i < gFactorPresets.length; i++) {
        if (gFactorPresets[i].key === pKey) { return gFactorPresets[i]; }
    }
    return { factor_low: null, factor_mid: null, factor_high: null };
}

// com_remark.com_factors_from_percent と同じ式。片方だけ変えないこと
function sub480_factorsFromPercent(pPercent) {
    var percent = parseFloat(pPercent);
    if (isNaN(percent) || percent === 0) {
        return { factor_low: null, factor_mid: null, factor_high: null };
    }

    var mid = 1 + percent / 100;
    var half = Math.max(0.03, Math.abs(percent) / 100 * 0.5);

    return {
        factor_low: Math.round(Math.max(0.1, mid - half) * 10000) / 10000,
        factor_mid: Math.round(mid * 10000) / 10000,
        factor_high: Math.round(Math.min(3.0, mid + half) * 10000) / 10000
    };
}

// com_remark.com_apply_confidence と同じ式。片方だけ変えないこと。
// 推測のときだけ、幅に効果なし（1.00）を含める。中央は変えない
function sub480_applyConfidence(pFactors, pConfidence) {
    var f = {
        factor_low: pFactors.factor_low,
        factor_mid: pFactors.factor_mid,
        factor_high: pFactors.factor_high
    };
    var mid = sub480_num(f.factor_mid);
    if (pConfidence !== 'guess' || mid === null) { return f; }

    if (mid > 1) {
        f.factor_low = 1;
    } else if (mid < 1) {
        f.factor_high = 1;
    }
    return f;
}

function sub480_confidenceOptions(pConfidence) {
    var html = '<option value=""' + (pConfidence ? '' : ' selected') + '>（未選択）</option>';
    for (var i = 0; i < gConfidenceNames.length; i++) {
        var key = gConfidenceNames[i][0];
        html += '<option value="' + key + '"' + (key === pConfidence ? ' selected' : '') + '>'
              + sub480_escape(gConfidenceNames[i][1]) + '</option>';
    }
    return html;
}

function sub480_confidenceName(pConfidence) {
    for (var i = 0; i < gConfidenceNames.length; i++) {
        if (gConfidenceNames[i][0] === pConfidence) { return gConfidenceNames[i][1]; }
    }
    return '';
}

/* ------------------------------------------------------------------
   共通
   ------------------------------------------------------------------ */

function sub480_collect() {
    var events = [];

    $('#remark_events_list .gf_ev_card').each(function() {
        var $card = $(this);
        events.push({
            name: $card.find('.rmk_name').val(),
            type: $card.find('.rmk_type').val(),
            start_date: $card.find('.rmk_start').val(),
            end_date: $card.find('.rmk_end').val(),
            factor_low: $card.find('.rmk_low').val(),
            factor_mid: $card.find('.rmk_mid').val(),
            factor_high: $card.find('.rmk_high').val(),
            rationale: $card.find('.rmk_rationale').val(),
            use_for_forecast: $card.find('.rmk_fc').prop('checked'),
            use_for_report: $card.find('.rmk_rp').prop('checked'),
            confidence: $card.find('.rmk_conf').val() || null,
            // 指摘の枠が出ていないときもカード側から拾う
            ack: !!$card.data('ack')
        });
    });

    return events;
}

function sub480_typeOptions(pType) {
    var html = '';
    for (var key in gTypeNames) {
        if (!gTypeNames.hasOwnProperty(key)) { continue; }
        html += '<option value="' + key + '"' + (key === pType ? ' selected' : '') + '>'
             + gTypeNames[key] + '</option>';
    }
    return html;
}

function sub480_message(pLevel, pText, pDetails, pDetailTitle) {
    var html = '<div class="alert alert-' + pLevel + '" style="margin-bottom: 0;">'
             + sub480_escape(pText);

    if (pDetails && pDetails.length) {
        html += '<div style="margin-top:6px;"><b>' + (pDetailTitle || '確認してください')
              + '</b><ul style="margin:4px 0 0 0; padding-left:18px;">';
        for (var i = 0; i < pDetails.length; i++) {
            html += '<li>' + sub480_escape(pDetails[i]) + '</li>';
        }
        html += '</ul></div>';
    }

    $('#remark_msg').html(html + '</div>');
}

function sub480_escape(pText) {
    return $('<div>').text(pText === undefined || pText === null ? '' : pText).html();
}

function sub480_attr(pValue) {
    return sub480_escape(pValue).replace(/"/g, '&quot;');
}
