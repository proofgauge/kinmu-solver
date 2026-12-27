# kinmu-solver — 看護・介護の勤務表を「作る」「検査する」オープンソース

> 毎月何時間もかかる勤務表づくりを、数秒に。手作りの表のルール違反も、根拠つきで一覧に。
> データはすべて手元のPCの中だけ。APIキー不要・無料（MIT）。

![自動作成した勤務表（架空の病棟）](docs/img/solve.png)

## できること

| | |
|---|---|
| **作る** `kinmu solve` | 職員・希望休・勤務帯の必要人数・ルールから、1か月の勤務表を自動作成（Google OR-Tools CP-SAT）。Excel(.xlsx) と CSV で出力 |
| **検査する** `kinmu check` | **どのツールで作った表でも**（手作りのExcelでも）同じルールで検査し、違反を日本語で一覧。違反セルを赤字にしたExcelを返す |
| **言葉でルール** | 「夜勤明けは必ず休み」「新人は夜勤にベテランと組む」「加藤さんは月4回まで夜勤」を Grok Bot がルールに変換。厳密なスキーマと検証器で検品。10件の試運転の記録: [examples/grok_trial/TRIAL.md](examples/grok_trial/TRIAL.md) |
| **根拠つき** | 組み込みルールは 日本看護協会ガイドライン・労働基準法・診療報酬の通知から、**開いて確認した箇所と原文**を引用。法令（義務）と指針（推奨）を区別して表示 |
| **公平性** | 夜勤回数・土日祝の勤務・希望休の反映を人ごとに集計し、差が小さくなるよう最適化 |

## デモ（架空の病棟・22人・3交代・2027年1月）

```
$ kinmu solve examples/demo_ward/ward.yaml -o result
■ 自動作成した勤務表の検査  架空総合病院 東3階病棟（内科・40床）  2027年1月（職員22人）
  必須設定のルール違反: 0件 / 努力目標の未達: 0件
[参考] 月平均夜勤時間数 65.3時間（基準72時間以下。対象20人・この勤務表のみで計算）
■ 公平性
  夜勤回数をできるだけ均等に: 最少7〜最多8（差1、平均7.12、対象17人）
  土日祝の勤務をできるだけ均等に: 最少7〜最多8（差1、対象19人）
  希望の反映: 68/68件（必須の希望 46/46件）
完了: 探索2.5秒で最初の案、合計20.8秒で候補案（FEASIBLE）→ result/roster.xlsx, result/roster.csv
```

手作業で直した「よくある間違い」入りの表を検査すると（[examples/demo_ward/handmade_roster.xlsx](examples/demo_ward/handmade_roster.xlsx)）:

```
$ kinmu check examples/demo_ward/ward.yaml examples/demo_ward/handmade_roster.xlsx -o 検査結果.xlsx
  必須設定のルール違反: 67件 / 努力目標の未達: 7件
[必須設定][法令] lsa-35-holidays  根拠: 第35条（休日）第1項・第2項
   - 小林 香織 1/1(金)〜1/28(木)の28日間で暦日の休日が1日（4日以上）。夜勤明け・準夜明けの日は暦日の休日に数えません
[必須設定][法令] lsa-66-3-no-night  根拠: 第66条第3項（妊産婦）
   - 藤井 京子 1/16(土): 「準」は入れられない日です
[必須設定][指針(推奨)] jna-k1-rest-11h  根拠: 第4章Ⅲ A 勤務編成の基準 基準1 勤務間隔（冊子p.35）
   - 木村 早苗 1/13(水)「準」→1/14(木)「日」の勤務間隔が7時間30分（11時間以上が必要）
[必須設定][指針(推奨)] jna-k10-forward-rotation  根拠: 基準10 交代の方向（冊子p.35）／解説（冊子p.51）
   - 木村 早苗 1/14(木)〜: 逆循環「日→深」（間隔7時間30分・連続する日）
[必須設定][指針(推奨)] jna-k4-consec-nights  根拠: 基準4 夜勤の連続回数
   - 高橋 奈々 1/12(火)〜: 「深/準」が3回連続（2回まで）
[必須設定][施設ルール] fac-newbie-pair  根拠: 新人は夜勤にベテランと組む
   - 1/20(水)「準」: 新人（西田 遥）がいるのにベテランが0人（1人以上）
…
```

![手作りの表の検査結果](docs/img/check.png)

ローカルのWeb画面: `kinmu serve examples/demo_ward/ward.yaml` → http://127.0.0.1:8765

## 必須条件を満たす候補だけを保存する

```sh
kinmu solve examples/demo_ward/ward.yaml --strict --time 20 -o reviewed
```

`--strict` では必須条件を緩和しません。解が見つかった後に独立した検査を行い、必須条件の違反があれば終了コード 1 で停止します。
候補を作れなかった場合は終了コード 2 です。どちらの場合も以前の出力を更新しません。自動処理では終了コード 0 を確認してから新しいファイルを使ってください。
Web 画面では「必須条件を緩和しない」を選びます。どちらも未指定時は、必須条件を同時に満たせないと証明された場合に限り、残り時間で条件を緩和した参考案を探します。

`--time` は通常探索と緩和探索で共有する秒数です。モデルの準備、事後検査、保存に要する時間は別です。
並列で希望や公平性を最適化するときは、まず1つの探索で必須条件を満たす候補を探します。
初回の時間配分は、制限時間の3分の1と3秒の短い方が基本です。モデルを組み立てるのに時間がかかった場合は、探索の準備を繰り返す負担を減らすため、組み立て時間の5倍まで配分を増やします。初回の配分は制限時間の90%が上限です。実際に使った探索時間だけを差し引くので、候補が早く出れば残りを改善に回せます。
候補が出た場合はその割り当てを次の探索のヒントに使い、残り時間で改善します。後半の探索が時間切れになったり、評価が悪化したりした場合は最初の候補を残します。
初回で解が確定した場合や、並列数が1の場合、目的関数がない場合、緩和した参考案の探索では段階を分けません。
同じ勤務区分の必要人数が割当上限を超える場合は、延べ人数の不足を報告します。個別の上限で判断できない条件は通常の探索で確認します。
結果の `first_solution_seconds` は最初の案が出るまでの探索時間、`seconds` はモデルの準備を含めた計算時間です。
`UNKNOWN` は実行可能性が未確定です。混雑時には計算が間に合わない場合があります。必須条件を維持したまま時間を延ばして再実行できます。
`FEASIBLE` の候補は最適性が未確定です。結果には担当者による確認が必要です。

勤務の間隔は終了時刻から次の開始時刻までで判定します。たとえば1日の24時に勤務が終わり、
7日の8時に再開する場合の間隔は128時間です。必要な休息が128時間なら条件を満たし、
129時間なら不足します。月初の判定には、前月末の勤務と休日を必要な日数分だけ
`prev_month_tail` に入力してください。未入力の月の勤務状況は推定しません。

勤務間隔と連続勤務後の休息は設定できる400時間まで、逆循環の `within_reset` は168時間まで、
勤務帯の開始・終了時刻に応じて対象になる組み合わせを求めます。`adjacent_days` は隣り合う日だけが対象です。
長い間隔の設定を使っていた場合は保管済みの表も `kinmu check` で再検査してください。
旧版の自動作成は4日または5日より先の一部の組み合わせを見落としていました。

画面で検査できる Excel / CSV の上限は 8 MiB です。同じサーバーの別タブでも次の作成や検査を始めると、前の結果のダウンロードは失効します。
検査結果の `download` に含まれる固有のアドレスから、その結果に対応する Excel だけを取得できます。固定の `/download` は廃止しました。

## 検査前の取り違え防止

日付の列は1日から月末まで各1列です。列順は自由です。年月日（例 `2027-01-02`、`2027/1/2`、Excelの日付）、月日（`1/2`）、日だけ（`2`、`2日`）を読めます。省略した年や月は設定ファイルの値を使います。日だけの表では年月を検証できないため、他のツールから取り込む場合は年月日を推奨します。本ツールのExcel出力は1行目の年月も照合します。

日付列の左に職員IDか氏名を入れてください。同姓同名にはIDが必要です。日付の重複や対象月違い、名簿にある別の人のIDと氏名の組み合わせ、同じ職員の重複行を検出すると、`kinmu check` は理由を表示して終了コード2で止まり、結果を上書きしません。

同じ職員・時間範囲・勤務帯・連続の数え方を使う制約は、連続日数の計算を共有します。「明け」のない勤務体系では、明けを挟む場合だけに必要な変数は作りません。サンプル病棟で、探索前の変数が67,135個から15,754個になりました（OR-Tools 9.15）。前処理の反復を1回に設定しています。探索順が変わるため、同じ設定でも出力する勤務表や目的関数値は変わり得ます。制限時間内の解を保証するものではありません。

## 使い方

```bash
pip install -e .          # Python 3.10+（ortools, openpyxl, PyYAML, jsonschema）
kinmu solve ward.yaml -o result            # 作成
kinmu check ward.yaml 今月の勤務表.xlsx -o 検査結果.xlsx   # 検査（終了コード1=違反あり。CIにも使える）
kinmu presets                              # 組み込みルールと出典の一覧
kinmu validate-rules rules.yaml --ward ward.yaml   # ルールの検品
kinmu rules-prompt ward.yaml "夜勤明けは必ず休み"   # Grokに貼るプロンプト（キー不要）
```

### Windows での準備（はじめての方へ）

1. [python.org のダウンロードページ](https://www.python.org/downloads/) から Python 3.10 以上を入れます。インストーラの最初の画面で **「Add python.exe to PATH」にチェック**を入れてください。
2. このリポジトリの緑の **Code** ボタン → **Download ZIP** でダウンロードし、右クリック →「すべて展開」します（Git が使える方は `git clone` でも構いません）。
3. 展開したフォルダの中で、アドレスバーに `cmd` と打って Enter するとコマンドプロンプトがそのフォルダで開きます。そこで次を実行します。

```bat
python -m pip install -e .
kinmu solve examples\demo_ward\ward.yaml -o result
```

- `kinmu` が「認識されていません」と出るときは、`python -m kinmu solve ...` のように先頭に `python -m` を付けてください。
- 必要なライブラリ（OR-Tools など）はインストール時に自動で入ります。

`ward.yaml` には勤務記号と時刻、職員（資格・雇用形態・希望休・前月末の勤務）、勤務帯ごとの必要人数、ルールを書きます。
雛形は [examples/demo_ward/ward.yaml](examples/demo_ward/ward.yaml)（3交代の病棟）と [examples/care_2shift/ward.yaml](examples/care_2shift/ward.yaml)（2交代の介護施設）。

- 勤務は**始業・終業の時刻**で定義するので、3交代・2交代・早番遅番のどれでも同じルールで判定できます（「25:00」=翌1時）。
- 前月末の数日分（`prev_month_tail`）を書くと、月をまたぐ連続夜勤や勤務間隔も判定します。
- 組めない月は「ルールをどれだけ破れば組めるか」が最小になる案を出し、何を緩めるべきかを一覧にします。

## 似たツールとの違い

無料のシフト作成ツール（[ナースイズシフト](https://shift.nurseis.jp/) など、無料だがクローズドなもの）はありますが、このツールは **オープンソース**で、**どのツールで作った勤務表でも検査**でき、**全ルールに出典**があり、**普通の言葉でルール**を足せます。

## 組み込みルールと出典

`level`（必須設定 / 努力目標）は施設ごとに上書きできます。根拠の種類: **法令**=法的義務、**診療報酬**=算定要件、**指針**=推奨（義務ではない）。

| ID | 内容 | 種類 | 出典（実際に開いて確認した箇所） |
|---|---|---|---|
| jna-k1-rest-11h | 勤務間隔11時間以上 | 指針 | 日本看護協会「看護職の夜勤・交代制勤務に関するガイドライン」(2013) 第4章Ⅲ A 勤務編成の基準 基準1（冊子p.35） |
| jna-k2-span-13h | 拘束時間13時間以内（シフト定義の検査） | 指針 | 同 基準2 |
| jna-k3-nights-3shift | 3交代の夜勤は月8回以内 | 指針 | 同 基準3（2交代は数値の定めがないため施設が設定） |
| jna-k4-consec-nights | 夜勤は2連続まで（「連続」の数え方は `chain_mode` で選べる） | 指針 | 同 基準4（夜勤=22時〜5時にかかる勤務: 冊子p.42 基準4解説）、図4-5 |
| jna-k5-consec-work | 連続勤務5日以内 | 指針 | 同 基準5 |
| jna-k6-night-break | 夜勤の休憩1時間以上（シフト定義） | 指針 | 同 基準6 |
| jna-k8-rest-after-2nights | 2連続夜勤後48時間以上（「おおむね」の許容 30分） | 指針 | 同 基準8。許容幅は日本看護協会Q&A「47時間30分…基準8を満たすものと解釈」 |
| jna-k8-rest-after-1night | 1回の夜勤後24時間以上（努力目標） | 指針 | 同 基準8「望ましい」 |
| jna-k9-weekend | 月1回は土日とも休み（土曜0:00〜月曜5:00に勤務なし。`guard` で変更可） | 指針 | 同 基準9、日本看護協会Q&A（基準9の解説） |
| jna-k10-forward-rotation | 正循環（開始時刻が早くなる並びを禁止。範囲は `scope` で変更可） | 指針 | 同 基準10・解説（冊子p.51）、日本看護協会Q&A |
| jna-k11-early-start | 早出の始業は7時より前を避ける | 指針 | 同 基準11 |
| lsa-35-holidays | 4週4日以上の休日（暦日で数える） | 法令 | 労働基準法 第35条第1項・第2項（e-Gov）。暦日の扱い: 上記ガイドライン 第4章Ⅱ B（冊子p.33） |
| lsa-32-2-monthly-hours | 1か月単位の変形労働時間制の枠（40h×暦日数÷7） | 法令 | 労働基準法 第32条第1項・第32条の2第1項 |
| lsa-34-break | 6時間超45分・8時間超60分の休憩（シフト定義） | 法令 | 労働基準法 第34条第1項 |
| lsa-66-3-no-night | 請求した妊産婦に深夜業をさせない | 法令 | 労働基準法 第66条第3項 |
| hoshu-72h | 月平均夜勤時間数72時間以下（目安。休憩は含める、申し送りを除くかは `handover` で選ぶ） | 診療報酬 | 保医発0305第7号（令和8年3月5日、令和8年6月1日適用）別添2 第2 4(3)ア・オ・カ、疑義解釈（平成18年3月23日 問8・問9、平成30年3月30日 問49） |

各ルールの原文の引用は `kinmu presets` と Excel の「ルールと出典」シートに出ます。テスト（`tests/test_presets.py`）で、引用が出典の本文に**一字一句そのまま**あることを確認しています。

## どこまでが原文で、どこからが解釈か

看護師長さんや社労士さんの確認を前提にせず、**公開されている資料だけで**確かめ、確かめきれなかったところは**施設が選べる設定**にしています。
根拠の原文引用と開いた URL は [docs/interpretations.yaml](docs/interpretations.yaml)（機械可読。引用が本文に一字一句あることはテストで確認）と [docs/SOURCES.md](docs/SOURCES.md) にあります。

| ルール | 原文どおり／解釈 | 解釈した点と、公開資料で確かめた結果 | 変え方（ルールYAML） |
|---|---|---|---|
| jna-k1, k2, k3, k5, k6, k11（基準1・2・3・5・6・11） | **原文どおり** | 数値・文言をそのまま使用。基準6は夜勤の休憩のみ（日勤の休憩は数値の定めがなく対象外） | `level` / 数値を上書き |
| lsa-32-2, lsa-34, lsa-35, lsa-66-3（労基法） | **原文どおり**（法令） | 条文の数値・文言のまま。36協定の上限・年休付与は対象外 | — |
| jna-k9 週末の連続休日 | 解釈（**確認のうえ既定を修正**） | 「前後に夜勤のない」を金・月に夜勤なしと読んでいたが、日本看護協会Q&Aは金曜の深夜勤・月曜の準夜勤を可としていた。Q&Aどおり「土曜0:00〜月曜5:00に勤務なし」に変更 | `guard: jna_faq`（既定）/ `calendar_days` / `adjacent_labels`（旧既定） |
| jna-k4, k8 夜勤の連続 | 解釈（**一部確認・一部未決着**） | 3交代の「準夜→非番→深夜」は図4-5が連続と示す。2交代の「夜勤→明け→夜勤」を連続と数えるかは、ガイドライン・Q&A・調査報告書に記載を見つけられなかった。**既定は厳しい側** | `chain_mode: either`（既定）/ `adjacent_nights` / `through_ake` |
| jna-k8 おおむね48時間 | 解釈（**確認**） | Q&Aが「47時間30分」を基準8を満たすと明示。許容30分を既定に（24時間側の「望ましい」には根拠がないので許容なし） | `tolerance_minutes: 30`（既定）/ `0`（厳密） |
| jna-k10 正循環 | 解釈（**方向は確認、定義を一般化**） | 「連続する勤務日の開始時刻をより遅く」（Q&A）。旧実装の「深夜→翌日準夜」だけでなく「日→深夜」「準夜→日勤」も逆循環。休みをはさむ場合は資料に明確な基準がなく、コラムの「48時間以上で逆循環でもリセット（一つの目安）」を選択肢に | `scope: adjacent_days`（既定）/ `within_reset`（`reset_hours: 48`） |
| hoshu-72h 夜勤時間帯 | **施設が定める**（通知の文言） | 「各保険医療機関が定める…22時〜5時を含む連続16時間」。16:00-08:00 は例示。16時間・22〜5時を含まない設定は検証でエラー | `window` |
| hoshu-72h 休憩・残業・申し送り | 解釈（**確認**） | 休憩は含める（疑義解釈 問8）、残業は含めない（問9）、申し送りは除いて差し支えないが病棟全体・月単位で選ぶ（通知カ(ホ)・問49）。既定は申し送りを除かない（多めに出る側） | `handover: {minutes, shifts}` / `exclude_below_hours`（16 または 8） |
| 必要人数・公休数・2交代の夜勤回数など | **施設の設定** | 資料に数値がないものは入れていない（施設が書く） | `ward.yaml` |

**現場の運用を教えてください。** 上の「解釈」の行は、公開資料だけでは決着しなかったところ（とくに2交代の連続夜勤、休みをはさむ逆循環）が残っています。
皆さんの施設ではどう運用していますか？ GitHub の Issue（[.github/ISSUE_TEMPLATE/field-practice.yml](.github/ISSUE_TEMPLATE/field-practice.yml) の雛形）で、**どのルールを、どう解釈して運用しているか、可能なら出典（就業規則の条文、都道府県看護協会の資料など）**を教えてください。個人名・施設名・実在の勤務表は書かないでください。集まった事例は選択肢や既定の見直しに使います。

## Grok で、言葉からルールへ（APIキー不要）

[skills/kinmu-rules/SKILL.md](skills/kinmu-rules/SKILL.md) は Grok Bot 用のスキルです。師長さんが普通の言葉で話したルールを、Grok Bot が病棟の名簿と勤務記号に合わせてルールYAMLに変換し、`kinmu validate-rules` で検品してから使います。

- スキーマ外の種別・未定義の勤務記号・名簿にいない人・**出典なしの「法律では〜」**は検証器が拒否します。
- 曖昧な文はルールにせず、質問として返します。
- 16例のゴールデンテスト（`tests/golden/nl_rules.yaml`）は、「正しいYAMLか」だけでなく「違反する表を本当に違反と判定し、守っている表を通すか」まで確かめます。
- 任意・**未検証**: 自分の xAI API キーがある場合だけ `XAI_API_KEY=... kinmu nl ward.yaml "夜勤は2連続まで" --xai`。この経路は一度も実行していません（キーと課金が必要なため）。テストは Grok を呼ばずに、変換結果のファイルだけを検証器とゴールデン例で確かめています。
- Grok Bot スキルは**まだ実際の Grok Bot で試していません**（大規模な試行も未実施）。検証器が検品するので、通らない変換結果が使われることはありませんが、変換の精度は未確認です。

## できないこと・注意（必ずお読みください）

- **法的助言・労務相談ではありません。** 結果は確認の補助です。就業規則・労使協定（36協定、変形労働時間制の協定）・自治体や監督署の判断が優先します。
- 日本看護協会のガイドラインは**推奨**で、ガイドライン自身が「すべての項目を一度に満たさなければならないということではありません」としています。必須にするか努力目標にするかは施設が決めてください。
- 72時間要件は本来「同一の入院基本料を算定する病棟全体」で計算します。このツールは1病棟・1か月の目安です。夜勤時間帯は施設の定めに合わせて設定が必要です（例示の 16:00-08:00 のまま使わないでください）。休憩は含めて数え、申し送り時間を除くかどうかは `handover` で選べます（既定は除かない＝多めに出る側）。診療報酬は2年ごとに改定されるため、使う前に最新の通知を確認してください（2026-12-08時点で令和8年版を確認）。
- 判定できないもの: 夜勤中の仮眠（基準7）、日勤の休憩の適否、時間外労働・36協定の上限、年次有給休暇の付与日数、看護配置基準（患者数に対する人数）、年少者の深夜業、育児・介護の短時間勤務の個別事情、スキルの細かな相性。
- 一部のルールは**解釈**です（上の表）。公開資料で確かめられなかった点は選択式にしてあります。施設の運用と違う場合は表の「変え方」で切り替えてください。
- 作成結果は最適とは限りません（制限時間内で最良の案）。人間が確認してから掲示してください。
- 同梱のデータはすべて架空です。

---

## English: a Grok-powered roster solver for Japanese nurses and care workers

**The problem.** In Japan, a head nurse or care-home manager builds the shift roster by hand each month. That means 3 to 15 hours in Excel, solving requested days off, night quotas, rookie–veteran pairing and labor-law rest rules by eye. Commercial tools are pricey. The free ones are closed web apps or need a terminal and a TOML file. Nothing open lets a non-engineer type rules in plain language and get a roster that is **provably checked against cited rules**.

**What kinmu-solver does**
- **Solve** a full month for a 22-nurse, 3-shift ward with Google OR-Tools CP-SAT (Apache-2.0). The demo shares a 20-second search budget between finding a feasible plan and improving it. Model construction and report generation take additional time. On busy hosts the first pass can use up to 90% of the budget. A timeout without a plan leaves feasibility undecided.
- **Check:** lints *any* roster (hand-made Excel, another vendor's export) against the same rules, in plain Japanese, with the violating cells marked in red. In the demo it catches all 10 seeded hand-edit mistakes plus their knock-on effects.
- **Cited presets:** every built-in rule quotes the exact clause it comes from: the Japanese Nursing Association 2013 night-shift guideline, the Labor Standards Act (e-Gov) and the MHLW reimbursement notice. Each is labelled *law*, *reimbursement* or *guideline (recommendation)*. A test asserts each quote appears verbatim in the source text.
- **Fairness report:** spread of nights, weekend work and honoured requests per person.

**Where Grok comes in: plain language → validated constraints, at zero API cost**
- Managers say things like 「夜勤明けは必ず休み」 ("always a day off after nights") or 「加藤さんは月4回まで夜勤」 ("Kato-san: at most 4 nights a month").
- A **Grok Bot skill** (`skills/kinmu-rules/SKILL.md`) turns each sentence into one rule. It resolves nicknames to the roster and asks back when a sentence is ambiguous.
- A **strict JSON Schema and ward-aware validator** then gate every rule. Unknown rule types, undefined shift codes, people not on the roster and *legal claims without a citation* are all rejected. The model's output can't silently corrupt a schedule or invent law.
- 16 golden examples test both the YAML and its **behaviour**: does the rule flag a violating roster and pass a compliant one?
- An optional `--xai` mode calls the xAI API with the user's own key (structured outputs, temperature 0). **It is untested: it has never been run.** It is never used in tests.
- The Grok Bot skill has **not yet been trialed in a live Grok Bot session**, let alone at scale; the validator checks its output, but its conversion accuracy is unverified.

So Grok does the part only a language model can do: understand a nurse manager's words. The solver and checker guarantee the result is correct.

**Engineering:** pure Python, about 2k lines. Every rule type is implemented twice: as CP-SAT constraints and as an independent checker, and solver output is always re-verified by the checker. Rules use a time model built on real start and end clock times, so 2-shift, 3-shift and care-home patterns share one rule set. It handles month boundaries, legal calendar-day holidays (a "day off" after an evening shift that ends at 01:00 is not a legal holiday) and infeasible months: it returns the minimum-violation plan and says what had to give. A pytest suite covers all of this, and it runs fully offline.

**Interpretations are explicit, sourced and switchable.** No nurse manager or labor consultant has reviewed this, so instead of asking users to trust our reading of the guideline we checked each ambiguous point against public material (JNA's FAQ for roster makers via the Internet Archive, the MHLW notice and its Q&A) and recorded the opened URL plus a verbatim quote in `docs/interpretations.yaml` (a test verifies every quote). Where the sources contradicted our first reading we fixed the default (the weekend rule). Where they confirmed it we cite it. Where they were silent (for example whether two nights separated only by a day-off-after-night count as consecutive in a 2-shift roster) the rule has a documented option and the default is the stricter reading. The README table lists which rules are verbatim and which are interpretations, and how to switch each. Field practice reports are welcome as GitHub issues (template in `.github/ISSUE_TEMPLATE/`).

**Not legal advice.** See the limitations section above. MIT licensed. All demo data is fictional.

## 出力の更新と入力エラー

`kinmu check` では勤務表・設定ファイル・検査結果の Excel・JSON にそれぞれ別のパスを指定してください。
`check` と `solve` は、設定の `include` から読み込んだファイルも保護します。例えば `include: [policies/result.json]` の場合、`check --json policies/result.json` と `solve -o policies` は終了コード 2 で止まり、既存の設定と結果を維持します。

```sh
kinmu check ward.yaml roster.csv -o reports/checked.xlsx --json reports/issues.json
```

`check` の `-o` には `.xlsx`、`--json` には `.json` を指定してください。拡張子の大文字・小文字は区別しません。既存のスクリプト向けに拡張子のない出力名も使えます。`.csv` や `.xlsm` の入力を検査した場合も、結果の表は `.xlsx` 形式です。

勤務記号が空欄または未定義の場合は、該当する職員と日付を表示して終了コード 2 で停止します。
不完全な勤務表から公平性や労働時間を計算しません。Excel 内の職員名や根拠欄は文字列として出力します。

`check` と `solve` の CLI は、一式を作成できてからファイルを順に置き換えます。書き込みに失敗すると以前のファイルに戻します。
出力先には新旧のファイルを置ける空き容量が必要です。電源断や復元中の再障害には対応していません。
複数の処理で同じ出力先を使わず、完了後に出力を開いてください。
