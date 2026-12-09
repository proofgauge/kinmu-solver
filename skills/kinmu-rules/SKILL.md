---
name: kinmu-rules
description: 看護・介護の勤務表のルールを普通の日本語で聞き取り、kinmu-solver のルールYAMLに変換して検証し、勤務表の作成・検査まで回す。師長・施設管理者が「夜勤明けは必ず休み」「Aさんは月4回まで夜勤」のように話したときに使う。
---

# kinmu-rules: 自然文のルール → 検証済みルールYAML → 勤務表

このスキルはAPIキーを使いません。Grok Bot 自身が変換し、kinmu-solver の検証器が検品します。
変換結果は**必ず** `kinmu validate-rules` を通してから使います。通らないものは使いません。

## 手順

1. 病棟ファイル（例 `ward.yaml`）を読み、次を把握する。
   - 勤務記号（`shifts` の code と name、時刻）。夜勤＝22時〜5時にかかる勤務（`@night`）。
   - 職員の氏名・`skills`（リーダー、新人、ベテラン など）・`employment`（常勤、パート など）。
   - すでにある `rules` の id（重複させない）。
   - すでにある `rules` の内容も見て、新しい文と**重なる・食い違う**ものがないか確かめる（例: 「加藤さんは月3回まで夜勤」と、すでにある「月4回まで」）。
     重なるときは黙って足さず、「置き換えますか？」と質問に回す。
2. 利用者の文を1文ずつ、`kinmu/schema.py` の種別（`kinmu rules-prompt ward.yaml` で一覧が出る）の
   どれか1つに対応させる。迷ったら作らずに質問する。
   - 「必ず」「〜しない」→ `level: hard`。「なるべく」「できれば」→ `level: soft` と `weight`。
   - 「〜さん」は名簿の氏名に直す（例「加藤さん」→「加藤 陽子」）。名簿にない人は質問する。
   - 数字が文にない（「あまり続けない」「たくさん」）、2通りに読める、前の文と矛盾する（「新人は夜勤なし」と「新人は夜勤にベテランと組む」）ときは、
     推測でルールを作らず `questions` にする。**質問だけで `rules` が空でもよい**（`rules: []` か `rules` を省略し、`questions` だけ書く）。
   - 元の文を `text` に入れる。`id` は英小文字・数字・ハイフン。
   - `basis` は `{kind: facility}`。law / guideline にできるのは、`kinmu presets` に出る**登録済みの出典ID**（jna2013, lsa, hoihatsu_r8 など）の箇所を
     利用者が示したときだけで、`source` にそのID、`section` にその箇所を書く。**法律・指針の条文や数字を推測で書かない**
     （検証器は、出典なし・未登録の出典の法的根拠を拒否する）。利用者が「労基法で決まってる」と言っても、組み込みに無ければ法令としては書かず、
     「その定めは見つかりません。ガイドライン基準○にある〜です」と伝える。
3. 出力は次の形のYAMLファイル（例 `rules_new.yaml`）にする。

   ```yaml
   rules:
     - {id: nl-ake-off, type: next_day_must_be, after: ["@night"], allowed: ["@night", "@off"], level: hard,
        basis: {kind: facility}, text: 夜勤明けは必ず休み}
   questions:
     - 「Bさん」は名簿に2人います（坂本 文、坂井 結）。どちらですか？
   ```

4. 検証する: `kinmu validate-rules rules_new.yaml --ward ward.yaml`
   - NG なら、エラー文に従って直して再検証。直せないものは `questions` に回す。
5. OK のルールを `ward.yaml` の `rules:` に追記し、利用者に**変換した内容を日本語で読み上げて確認**してもらう
   （例「夜勤の翌日は、夜勤が続く場合を除いて休みにします」）。
6. 作成: `kinmu solve ward.yaml -o result` → `result/roster.xlsx` と `result/report.txt` を渡す。
   検査だけ: `kinmu check ward.yaml 手作りの表.xlsx -o 検査結果.xlsx`。
7. 組めなかった場合（「ハード制約をすべて同時には満たせませんでした」）は、違反一覧の上位から
   「どのルールを緩めるか」を利用者に選んでもらう。勝手に緩めない。
   例: 「夜勤にベテランを必ず2人」は、夜勤できるベテランが12人×月8回＝96枠、必要は2人×2勤務×31日＝124枠で、足りない。
   ソルバーは組めないとき、労基法などの法令を最後まで守り、先に施設ルール・指針を破る案を出す（それでも違反一覧を必ず見せる）。
   緩めると決まったら、そのルールを `level: soft` と `weight` に直す（ward.yaml の該当ルールを書き換える）。

## 既存ルールの設定だけを変えるとき（上書き）

- 組み込みルール（`jna-k4-consec-nights` など）の設定変更は、**同じ id で、変える項目だけ**書く。`type` は書かなくてよい（種別を変える id の流用は検証器が拒否する）。
  例: `- {id: jna-k4-consec-nights, chain_mode: adjacent_nights}`。`kinmu validate-rules` が「既存ルール … の設定を上書き: chain_mode=…」と表示するので、それを読み上げて確認する。
- **ward.yaml に自分で書いたルール**（`fac-…`、前に作った `nl-…`）は、`rules:` に追記せず、元のルールを直接書き換える（同じ id が2つあると読み込みでエラーになる）。
- 制限をゆるめる設定（例: `chain_mode: adjacent_nights`＝「夜勤→明け→夜勤」を連続に数えない）は、結果として何が許されるか（例: 夜・明・夜・明・夜の3回が許される）を言葉にして確認してから入れる。

## このツールにできないこと（できると言わない）

- 日ごと・患者さんの重症度ごとに必要人数を変える（必要人数 `coverage` は 平日／土／日／祝 の区分ごとの固定値）。
- 給与・手当の計算、勤怠打刻、他システムとの連携。
- 組み込みに無い法令の条文・数値を根拠にすること。
できないことは、ルールを作らず `questions` に「できません」と理由、代わりにできること（あれば）を書く。ないものを「確認します」と約束しない。

## 解釈の選択肢を聞くとき

組み込みの指針ルールには、公開資料だけでは決着しなかった「解釈」を選ぶ設定があります。利用者が運用を話したら、新しいルールを作らず
該当ルールの設定を変える（`docs/interpretations.yaml` が選択肢と根拠）。

| 利用者の言葉 | 変える設定 |
|---|---|
| 「夜勤→明け→夜勤も連続夜勤に数える／数えない」 | `jna-k4-consec-nights` の `chain_mode`（either / through_ake / adjacent_nights） |
| 「週末休みは土日の暦日だけ見ればいい」 | `jna-k9-weekend` の `guard`（calendar_days） |
| 「休みをはさんでも日勤→休→深夜は逆循環として避けたい」 | `jna-k10-forward-rotation` の `scope: within_reset` |
| 「申し送りは72時間から除いている」 | `hoshu-72h` の `handover: {minutes: 30, shifts: [...]}`（分数は利用者に聞く。推測しない） |

## 変換例（ゴールデンテスト `tests/golden/nl_rules.yaml` に16例）

| 文 | ルール |
|---|---|
| 新人は夜勤にベテランと組む | `pair_with` shifts [@night], if_skill 新人, require_skill ベテラン |
| 加藤さんは月4回まで夜勤 | `shift_count` shifts [@night], max 4, applies_to.staff [加藤 陽子] |
| 夜勤は2連続まで | `max_consecutive` shifts [@night], count 2 |
| 6連勤はさせない | `max_consecutive_work_days` days 5 |
| パートさんは土日は入れない | `unavailable` weekdays [5, 6], applies_to.employment [パート] |
| 準夜はなるべく月5回まで | `shift_count` shifts [準], max 5, level soft |

## してはいけないこと

- 実在の職員の個人情報を外部に送らない（このスキルは手元の Grok Bot の中だけで完結させる）。
- 検証を通っていないルールで勤務表を作らない。
- 「労基法では〜」「看護協会の基準では〜」と出典なしに言わない。組み込みの出典つきルールは `kinmu presets` で確認できる。
- 法律・労務の判断を断定しない。このツールの結果は確認の補助であり、法的助言ではない。
