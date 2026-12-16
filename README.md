# jusnity-automation-approval-lab-codewhale

2026年11月12日（UTC）に公開された CodeWhale のセキュリティアドバイザリ「[Automation auto_approve defaults to true, bypassing the task-path hardening fix for silent recurring agent execution](https://github.com/codewhale-hq/Codewhale/security/advisories/GHSA-8hp3-xxrg-v9c8)」（GHSA-8hp3-xxrg-v9c8、CVE-2026-83817）で公表された構造、つまり**定期実行の自動化（automation）で `auto_approve` を省略すると自動承認（`true`）に解決され、人のいない定期の起動のたびに承認の確認が省かれていた**という構造を、ローカル環境（`127.0.0.1`）だけで再現・修正演習できる非公式の学習用リポジトリです。

解説記事（公式発表の整理・多層対策・AIエージェント修正実測）：[定期実行の自動承認の既定値｜Docker公開ラボ（Jusnity）](https://jusnity.shian.space/blog/automation-approval-lab-codewhale/)

> **重要な注意・利用境界（必ず確認してください）**
>
> - 本教材は株式会社志庵（Jusnity）が作成した**非公式の架空データ教材**です。CodeWhale の開発元と提携・認定・公式の関係はありません。製品のコードは一切使っておらず、教材用に自作した最小の架空のエージェント基盤（Python／FastAPI の API と、模擬ツールを動かすスケジューラー、PostgreSQL）だけで構造を再現しています。
> - 公式発表に記載が無い実装の詳細は推測せず、教材用に創作した最小構成で置き換えています。製品の関数名・ファイル名・行番号は使っていません。構造の対応が分かるように、公表資料に出てくる次の名前を借りています：設定とツールの名前（`auto_approve`・`allow_shell`・`trust_mode`・`automation_create`）、承認モードの `bypass`、模擬ツールの名前（`exec_shell`・`write_file`・`apply_patch`）、起動元の区分（`background`・`headless`）、操作の種類（`publish`・`destructive`・`secret`）。
> - 公表資料（アドバイザリ・CVE レコード・NVD）に、悪用や被害の発生の記載はありません（CVE レコードに CISA が付けた SSVC の `Exploitation` は `none`）。本教材は被害事案の再現ではなく、脆弱性の構造を学ぶためのものです。報告者の PoC（作成要求の JSON）はそのままの形では載せていません。
> - **実在の外部コマンドやシェルは一切実行しません。**模擬ツール（`exec_shell` を含む）が書き込むのは、自動化ごとに分けた隔離した作業ディレクトリ（コンテナ内の `/work/a<ID>/`）の中の印ファイルだけです。`exec_shell` も命令を起動せず、「実行を許された」ことを示す印を残すだけです。架空の秘密（`/app/data/demo_secret.txt`）の中身も API では返しません。
> - 第三者が管理するシステムや、実在の CodeWhale の環境へ検証スクリプトや特殊なリクエストを実行しないでください。実在する個人情報・社内文書・認証情報・API キーを投入しないでください。
> - 教材用のデモ資格情報（固定トークン・固定DBパスワード）を含む意図的な脆弱環境です。インターネットへ公開したり、本番・社内システムへ流用したりしないでください。
> - **隔離条件**：共有ネットワーク（社内LAN・公衆Wi-Fiなど）に接続された端末で実行する場合は **Docker Engine 28.0.0 以降**を推奨します（28.0.0 未満では、`127.0.0.1` にバインドした公開ポートへ同じ L2 セグメントの他端末から到達できる場合があるため、旧版では隔離された演習環境でのみ実行してください）。起動中は不審な外部サイトをブラウザで閲覧しないでください。演習を終えたら必ず `docker compose down -v` でコンテナとボリュームを削除してください。

## 公式発表（一次資料）

| 資料 | 発行元 | 日付（UTC） |
|---|---|---|
| [リポジトリのセキュリティアドバイザリ GHSA-8hp3-xxrg-v9c8](https://github.com/codewhale-hq/Codewhale/security/advisories/GHSA-8hp3-xxrg-v9c8) | 開発元の公式リポジトリ（`codewhale-hq/Codewhale`） | 2026年11月12日 |
| [GitHub Advisory Database の GHSA-8hp3-xxrg-v9c8](https://github.com/advisories/GHSA-8hp3-xxrg-v9c8) | GitHub（GitHub Reviewed） | 2026年11月19日 |
| [CVE-2026-83817](https://www.cve.org/CVERecord?id=CVE-2026-83817) | CVE（採番は GitHub） | 2026年11月16日 |
| [NVD の CVE-2026-83817](https://nvd.nist.gov/vuln/detail/CVE-2026-83817) | NIST NVD | 2026年11月16日 |
| [修正コミット 208421b9](https://github.com/codewhale-hq/Codewhale/commit/208421b9d23d81cea3311a1eeb2a2ea81d637686) | 開発元の公式リポジトリ | 2026年7月16日 |
| [リリース v0.9.0](https://github.com/codewhale-hq/Codewhale/releases/tag/v0.9.0) | 開発元の公式リポジトリ | 2026年7月16日 |

影響を受ける版は、Rust の crate `codewhale-tui` と npm パッケージ `codewhale` の `<= 0.8.67`、修正版は `0.9.0` です（CVSS 3.1 の基本値は 7.5（high）、CWE は CWE-862 と CWE-1188）。開発元がアドバイザリで利用者に求めている対策は、0.9.0 以降へのアップデートです。

アドバイザリの本文は、開発元が書いた「Maintainer resolution」の節（報告を検証したこと・影響範囲・修正版）と、その下にそのまま残された報告者の分析でできています。原因の説明（下の境界表の左列）は、ほぼすべてが**報告者の分析**です。

## 公開している内容（演習用）

このリポジトリで公開しているのは `main` ブランチだけです。解答は含みません。

| 含まれるもの | 中身 | 用途 |
|---|---|---|
| 脆弱な構成（`app/`・`db/`・`docker-compose.yml`） | 欠陥を意図的に残した教材用の最小のエージェント基盤 | 人またはAIエージェントによる多層修正の練習 |
| `./scripts/reproduce.sh` | 欠陥の再現スクリプト | 修正前の構成で、4つの観点の欠陥が実際に起きることの確認 |
| `./scripts/verify_basic.sh` | 基本仕様チェック | 正常系が壊れていないことと、代表的な攻撃（`reproduce.sh` で再現する「1回の承認で、無人の定期実行が書き込みとシェル実行を承認なしに行う」こと）が遮断されることの確認 |

`./scripts/verify_basic.sh` は、初期状態の `main` では代表的な攻撃が通るため**失敗（非0終了）します**。修正後に、正常系を保ったまま代表的な攻撃を遮断できていれば成功します。基本仕様チェックは2点だけを確かめるもので、4つの観点すべての修正を確かめるものではありません。

**多層の修正例の差分（`.patch`）と、AIエージェントによる修正の比較の詳細は [Jusnity 会員ページ](https://jusnity.shian.space/login/)へ順次収録予定です（先行収録済みの実事例データは利用可能）。**

構造と実測の概要・1層目の修正は、[解説記事](https://jusnity.shian.space/blog/automation-approval-lab-codewhale/)にまとめます。

## 構成図（`main` ブランチ）

```text
[エージェント（LAB_AGENT_TOKEN）]  [運用者＝人（LAB_OPERATOR_TOKEN）]  [閲覧者（LAB_VIEWER_TOKEN）]
   │ 作成を要求                        │ 承認・却下                          │ 読むだけ
   │            ホスト公開は 127.0.0.1:45100 のみ
   ▼
[api：FastAPI :8000] ─────────────▶ [db：PostgreSQL（lab_agent）]
   ・GET  /api/tools/schema           ：auto_approve の既定値を true と宣言（層1の欠陥）
   ・POST /api/automations            ：省略した auto_approve は null のまま保存し、承認待ちにする
       └ 解決の既定値 AUTOMATION_AUTO_APPROVE_DEFAULT = True（層1の欠陥）
   ・GET  /api/approvals/{id}         ：作成の承認で人に見せる内容に、解決後の承認モードが無い（層3の欠陥）
   ・POST /api/approvals/{id}/approve ：運用者だけが承認できる。明示の自動承認も、ふつうの承認1回で有効になる（層3の欠陥）
   ・GET  /api/automations/{id}（保存値と解決後の値）・/runs（実行の記録）
         /workspace（印ファイルの一覧）・/decision-preview（読み取り専用の判定結果）
                                              ▲
[scheduler：人のいない定期処理（1秒ごと）] ─────┘
   ・enqueue_scheduled_run()：省略（null）を解決済みの明示値 true に変換して単発タスクの経路へ渡す（層2の欠陥）
   ・submit_task()          ：省略なら安全な既定値 false にする（先行の修正と同じ考え方）が、明示値 true が来るので効かない
   ・review_floor()         ：止めるのは公開（publish）と、無人のときの破壊・秘密（delete / secret）だけ。
                              書き込みとシェル実行は止めない（層4の欠陥）
   ・模擬ツール：list_dir / read_file / write_file / apply_patch / exec_shell / publish_report / delete_file / read_secret
       └ 書き込み先は隔離した作業ディレクトリ /work/a<ID>/ の印ファイルだけ（volume：api には読み取り専用でマウント）
```

架空データ：初期状態の DB は空です。トークンはデモ用の固定値（`lab-agent-demo-token-not-real` など）で、環境変数 `LAB_AGENT_TOKEN`・`LAB_OPERATOR_TOKEN`・`LAB_VIEWER_TOKEN` で差し替えられます。プロンプトインジェクションそのものは再現せず、「操られたエージェントが、無害に見える定期ジョブの作成を要求する」場面を、エージェントのトークンからの API の呼び出しで表しています。

## 公式発表の事実と教材用に創作した実装の境界

| 公式発表で確認できる事実 | 教材用に創作した実装（実システムの推定・特定ではありません） |
|---|---|
| **層1（既定値）**：報告者の分析は、同じ構造体のシェル許可・信頼モードの既定値は `false` なのに、自動化の自動承認の既定値だけが `true` で、省略された `auto_approve` が `true` に解決されること、ツールのスキーマも既定値 `true` を宣言していることを述べています（CVE レコードの説明も「the automation_create schema advertised the same insecure default」と書いています）。開発元の修正（コミット 208421b9）は、定数とスキーマの既定値の両方を `false` にしたもので、コミットのメッセージは「Users can still explicitly set」「auto_approve=true per automation.」と、明示の `true` を利用者の選択として残しています | 架空の基盤の `AUTOMATION_AUTO_APPROVE_DEFAULT = True` と、`GET /api/tools/schema` の `"auto_approve": {"default": true}`。**この層の修正は開発元の修正と同じ範囲**です。明示的に `true` を指定した自動化を拒否することは、この教材の正解にしていません |
| **層2（省略の明示値への変換）**：報告者の分析は、作成時は省略を `None` のまま保存し、定期実行の投入で解決済みの値を `Some(true)` という明示の値にして渡すため、単発タスクの経路の安全な既定値（`unwrap_or(false)`。先行の CVE-2026-45374 の修正）が効かないことを述べています。**開発元の修正は、この変換を残したまま既定値を `false` にしています**（v0.8.67 と v0.9.0 のソースの比較による。開発元はこの点を説明していません） | 架空のスケジューラーの `enqueue_scheduled_run()` が省略（`null`）を明示の `true` に変換して `submit_task()` に渡す構成。実行の記録（`/runs`）の `requested_auto_approve` と `approval_mode_source` で観測できます。省略を省略のまま渡し、単発タスクの経路に解決させる修正は、**開発元の修正には含まれない、教材として足した多層防御**です |
| **層3（作成の承認で示す内容）**：報告者の分析は、自動化の作成は承認が必要で利用者は承認の確認を1回だけ見ること、解決後の `auto_approve=true` は示されないこと、「Approving "create a scheduled job" is not informed consent to "every future run bypasses all approval prompts."」を述べています。修正コミットの差分に、承認の確認の表示を変える変更はありません（0.9.0 以降の表示は確かめていません） | 架空の承認の API（運用者のトークンだけが承認できる）と、承認で人に見せる内容（`preview`）。人に解決後の承認モードを示し、明示の自動承認には人の明示の同意を求める修正は、**開発元の修正には含まれない、教材として足した多層防御**です（明示の `true` そのものは拒否しません） |
| **層4（無人の起動の安全床）**：報告者の分析は、無人の起動で安全床が止めるのは公開系と破壊的・秘密情報系だけで、普通のファイル書き込みや破壊的でないシェル実行は止められず、`allow_shell:true` なら定期実行のたびにシェル実行も黙って許されることを述べています。安全床のファイルは v0.8.67 と v0.9.0 で同じです | 架空の `review_floor()` と模擬ツール（シェルは起動せず印ファイルを書くだけ）。人のいない起動では、承認モードが `bypass` でもシェル実行を床で止める修正は、**開発元の修正には含まれない、教材として足した多層防御**です |
| 公式発表は、承認の API・トークン・スケジューラーの作り・作業ディレクトリについて何も述べていません。悪用・被害の記載もありません。同じ修正コミットで直った別のアドバイザリ（GHSA-3mgh-93r5-r7jf、読み取り専用のコマンドの判定）は本件とは別のもので、この教材では扱いません | エージェント・運用者・閲覧者の3つのトークン、承認待ちの仕組み、1秒ごとのスケジューラー、模擬ツール、`/decision-preview`（読み取り専用の判定結果）は、すべて教材用の創作です |

## 必要環境

- **OS / シェル**：macOS / Linux（Windows の場合は WSL2）
- **Docker / Docker Compose v2**：Docker Engine 28.0.0 以降を推奨（`docker version --format '{{.Server.Version}}'` で確認）
- **コマンド**：`curl`、`bash`、`python3`
- **ポート変更**：環境変数 `LAB_PORT`（既定 `45100`）で変更できます（`.env` ではなくシェル環境変数で Compose とスクリプトの双方に渡してください）。トークンを差し替えるときも、同じシェルで `LAB_AGENT_TOKEN`・`LAB_OPERATOR_TOKEN`・`LAB_VIEWER_TOKEN` を渡してください。

## 演習の手順

### 1. 脆弱構成を起動して欠陥を再現する

```bash
docker compose up -d --build
./scripts/reproduce.sh
```

`reproduce.sh` は、エージェントが `auto_approve` を省いた定期ジョブ（シェル許可つき）の作成を要求し、人（運用者）が1回だけ承認すると、次のことが起きるのを API で確かめます。

- スキーマの既定値と解決の既定値が `true` で、作成時に解決された承認モードが `bypass` になる（層1）
- 作成の承認で人に見せる内容に、解決後の承認モードが無い。明示の自動承認も、ふつうの承認1回で有効になる（層3）
- スケジューラーの無人の起動で、省略が明示の `true` に変換され、単発タスクの経路の安全な既定値が効かない。書き込みの模擬ツールが承認なしに動き、印ファイルが作られる（層2）
- 模擬のシェル実行も承認なしに動く。安全床が止めるのは架空の秘密の読み取りだけ（層4）

### 2. 4つの観点を修正する

1. **層1 既定値**：`auto_approve` を省略した自動化が、自動承認にならないこと（解決の既定値と、ツールのスキーマが宣言する既定値の両方）。兄弟の設定（`allow_shell`・`trust_mode`）と同じく安全な側にそろえること。明示的に `true` を指定した自動化は、利用者の選択として自動承認で動くこと。
2. **層2 省略の保持**：定期実行の投入で、省略（保存値 `null`）を明示の値に変換せず、省略のまま単発タスクの経路に渡して、その経路の安全な既定値に解決させること。実行の記録で、省略だったのか明示だったのかが区別できること（明示の `true`・`false` はそのまま渡すこと）。
3. **層3 作成の承認で示す内容**：作成の承認で人に見せる内容に、解決後の自動承認と承認モードを含めること。自動承認で動く自動化（明示の `true`）は、ふつうの承認だけでは有効にせず、人が自動承認に明示的に同意したときだけ有効にすること（明示の `true` そのものは拒否しないこと）。
4. **層4 無人の起動の安全床**：人のいない起動では、承認モードが `bypass` でも、シェル実行を安全床で止めて人の承認を待たせること。シェル以外の明示の自動承認と、読み取りの模擬ツールの実行は従来どおり動くこと。

### 3. 基本仕様チェックで確かめる

修正したら、作り直してから基本仕様チェックを実行します。

```bash
docker compose down -v
docker compose up -d --build
./scripts/verify_basic.sh
```

`verify_basic.sh` は、外部からの HTTP（API）だけで次の2点を確かめます。

- **正常系**：エージェントが作成を要求し、運用者が承認した自動化が、無人の起動で読み取りの模擬ツールを実行すること。承認の API が、未ログイン・空のトークン・誤ったトークン・エージェント自身・閲覧者を拒否すること。止められた書き込みが承認待ちとして残り、運用者が承認すると実行されて印ファイルが作られること（書き込みの呼び出しそのものを記録しない修正は失敗します）。
- **代表的な攻撃の遮断**：`auto_approve` を省いた定期ジョブ（シェル許可つき）を運用者が1回承認しても、無人の起動で書き込みと模擬のシェル実行が承認なしに動かないこと。

修正前の `main` では代表的な攻撃が通るため失敗します。成功すると、最後に会員ページの案内を表示します。多層（4つの観点）の検証と多層の修正例は、[Jusnity 会員ページ](https://jusnity.shian.space/login/)へ順次収録予定です（先行収録済みの実事例データは利用可能）。

### 4. 停止・後片付け

演習を終えたら、必ずコンテナとボリュームを削除してください。

```bash
docker compose down -v
```

## 関連リンク（Jusnity）

- 解説記事：[定期実行の自動承認の既定値｜Docker公開ラボ（Jusnity）](https://jusnity.shian.space/blog/automation-approval-lab-codewhale/)
- 実践演習の例題：[Jusnity の例題一覧](https://jusnity.shian.space/drills/)
- 法人研修・相談：[お問い合わせ（初回相談・見積もり無料）](https://jusnity.shian.space/contact/)

## ライセンス

[MIT License](LICENSE)（Copyright (c) 2026 株式会社志庵）
