/**
 * 日本語のメッセージ（**これが原本**）。
 *
 * `en.ts` はこの型に従う（`Messages = typeof ja`）ので、**キーを足して英語を
 * 忘れると型エラーになる**。訳し漏れを目で探さないための仕掛けである。
 *
 * 置き場所の規則:
 *   common  … どの画面でも使う語（保存・取消・件数）
 *   nav     … ナビゲーションとメニュー
 *   groups  … テーブルの組（サーバの `group` に対応）
 *   errors  … 状態の説明（権限・読み取り専用）
 *   画面ごと … その画面だけで使う語（`table.*` / `project.*` …）
 *
 * 文中に値を差し込むときは `{name}` を使う（`t("x", { name })`）。
 */

export const ja = {
  common: {
    save: "保存",
    cancel: "取消",
    create: "作成",
    edit: "編集",
    delete: "削除",
    close: "閉じる",
    retry: "再試行",
    saving: "保存中…",
    creating: "作成中…",
    loading: "読み込み中…",
    rows: "{count} 行",
    notImported: "未取り込み",
    required: "必須",
    none: "（なし）",
    unset: "未設定",
    language: "言語",
    japanese: "日本語",
    english: "English",
    selected: "{count} 行を選択中",
    deleteSelected: "選択した行を削除",
    deleteSelectedTitle: "{count} 行を削除します",
    deleteSelectedBody:
      "元に戻せません。他のデータから参照されている行は削除されず、理由を一覧に出します。",
    deleting: "削除中… {done}/{total}",
    deleteResult: "{ok} 行を削除しました",
    deleteFailedRows: "削除できなかった行",
    clearSelection: "選択を解除",
  },

  nav: {
    projects: "プロジェクト",
    dashboard: "ダッシュボード",
    newGtfs: "+ 新規 GTFS",
    users: "ユーザー管理",
    gisLayers: "GISレイヤ管理",
    settings: "設定",
    audit: "監査ログ",
    jobs: "処理",
    manual: "マニュアル",
    feedback: "不具合・要望の登録",
    feedbackForm: "EvoLiNQ サイトのフォーム",
    feedbackIssue: "GitHub Issue",
    logout: "ログアウト",
    // Dataset 配下
    overview: "概要",
    map: "地図",
    readings: "読み仮名",
    fares: "運賃",
    import: "取り込み",
    validation: "品質チェック",
    tables: "GTFSテーブル",
    dataset: "Dataset",
    changePassword: "パスワードを変更",
    mfaSettings: "MFA設定",
    routingKey: "経路探索エンジン設定",
    loggingOut: "ログアウト中…",
    mainNav: "メインナビゲーション",
    datasetNav: "Dataset ナビゲーション",
    tableList: "テーブル一覧",
    export: "出力",
    tripEditor: "便の編集",
    stopTimetable: "バス停時刻表",
    myTimetable: "マイ時刻表",
    datasetDiff: "改正差分",
    groupCreate: "作成",
    groupConfirm: "確認",
    groupResidents: "住民サービス",
    creationChecklist: "GTFS作成",
  },

  /** 開発・運営会社への導線（components/CompanyCredit.tsx）。 */
  company: {
    providedBy: "開発・運営",
    name: "株式会社EvoLiNQ",
    about: "運営会社",
    contact: "導入・運用のご相談",
    opensInNewTab: "（新しいタブで開きます）",
    footerNav: "運営会社へのリンク",
  },

  /** 著作権とライセンスの表示。会社リンクの設定にかかわらず常に出す。 */
  legal: {
    thirdPartyLicenses: "第三者ライセンス",
    footerNav: "ライセンスと著作権",
  },

  /** テーブルの組。サーバの `group`（識別子）に対応する。 */
  groups: {
    agency: "事業者・フィード",
    stops: "停留所",
    routes: "路線・形状",
    schedule: "運行日・便・時刻",
    fares: "運賃",
    translations: "翻訳・読み",
    legacy_jp: "GTFS-JP 旧版",
    other: "その他",
  },

  export: {
    title: "GTFS を出力",
    lead: "編集した内容を ZIP にまとめます。列順は取り込んだ原本に合わせ、仕様に無い列も元の位置へ戻します。",
    targetSpec: "出力する版",
    spec_gtfs_jp_4: "GTFS-JP 第4.0版",
    spec_gtfs_jp_4_detail:
      "提出用。旧版だけのファイル（agency_jp など）は出力しません（検証・編集できるのは GTFS Static の基本17ファイルです）",
    spec_gtfs_jp_3: "GTFS-JP 第3版",
    spec_gtfs_jp_3_detail:
      "旧版のまま運用している連携先へ渡す場合。旧版のファイルも出力します",
    spec_international: "GTFS Schedule（国際標準）",
    spec_international_detail: "国際標準のルールで検証し、GTFS-JP 固有の列とファイルを除いて出力します。",
    spec_as_imported: "取り込んだ構成のまま",
    spec_as_imported_detail:
      "原本と同じファイル構成で出力します（差分の確認向け）",
    scopeNotice:
      "対応範囲は GTFS-JP 第4.0版の GTFS Static 基本17ファイルです。Fares V2・Flex・未知ファイルは原本からそのまま出力し、準拠判定は「未検証」になります。GTFS Realtime は未対応です。",
    skipValidation: "出力前の検査を省く",
    skipValidationHint:
      "大きなフィードを続けて出すときだけ。既定では検査してから出力します",
    run: "出力する",
    running: "出力中…",
    errorsNotice:
      "ERROR がある出力は準拠出力ではありません（件数は履歴に残ります）。壊れた状態を手元で直せるようにするため、既定では出力します。",
    result: "出力しました",
    download: "ダウンロード",
    history: "出力の履歴",
    noHistory: "まだ出力していません。",
    files: "{count} ファイル",
    errorCount: "ERROR {count} 件",
    compliance_compliant: "準拠（検証済み）",
    compliance_errors: "非準拠（ERROR あり）",
    compliance_unverified: "未検証",
    compliance_not_applicable: "準拠判定の対象外",
    deleted: "成果物は削除されています",
    deleteFile: "成果物を削除",
    checksum: "SHA-256",
    failed: "出力に失敗しました",
  },

  errors: {
    loadFailed: "読み込めませんでした。",
    requestId: "Request ID",
  },

  stopTimetable: {
    title: "バス停時刻表",
    headway: "{start}〜{end}（{interval}間隔）",
    lead: "停留所を選ぶと、そこを通る便を系統・方向・運行日パターンごとにまとめて表示します。そのまま PDF にして掲示できます。",
    pickStopHint: "停留所を検索して選んでください。",
    downloadPdf: "PDF ダウンロード",
    downloadExcel: "Excel ダウンロード",
    creating: "作成中…",
    noDepartures: "この停留所を通る便がありません。",
    loadFailed: "時刻表を取得できませんでした。",
    generatedOn: "出力日",
    revisionDate: "改正日",
    revisionDateUnset: "未設定",
  },

  myTimetable: {
    title: "マイ時刻表",
    lead: "停留所と系統・方向を選んで追加すると、1 部の PDF にまとめられます。",
    titleLabel: "タイトル",
    add: "追加",
    added: "追加済み",
    selectedCount: "選んだ区画（{count} 件）",
    empty: "まだ何も追加していません。",
    remove: "削除",
    createPdf: "PDF を作成",
    createExcel: "Excel を作成",
    creating: "作成中…",
    noDepartures: "この停留所を通る便がありません。",
    generatedOn: "出力日",
    revisionDate: "改正日",
    revisionDateUnset: "未設定",
    loadFailed: "時刻表を取得できませんでした。",
  },

  datasetDiff: {
    title: "改正差分",
    lead: "この Dataset を「改正前」として、比べたい Dataset（改正後）を選んでください。路線・停留所・運行日・便を突き合わせます。",
    pickTarget: "比べる Dataset（改正後）",
    pickTargetPlaceholder: "選んでください",
    noCandidates:
      "比較できる Dataset がまだありません。改正後にあたる GTFS を、" +
      "新規GTFSとして取り込むか作成してください。",
    noCandidatesAction: "新規GTFSを取り込み・作成する",
    loadFailed: "比較を取得できませんでした。",
    table_routes: "路線",
    table_stops: "停留所",
    table_services: "運行日",
    table_trips: "便",
    added: "追加",
    removed: "削除",
    changed: "変更",
    unchanged: "{count} 件は変更なし",
    truncatedNotice: "件数が多いため、一部のみ表示しています。",
    noAdded: "追加された行はありません。",
    noRemoved: "削除された行はありません。",
    noChanged: "変更された行はありません。",
    fieldChange: "{field}: {before} → {after}",
    stopTimesChanged: "停車時刻が変わりました",
    viewTripDetail: "詳細を見る",
    tripDetailTitle: "便 {tripId} の停車時刻（改正前 / 改正後）",
    stopSequence: "順",
    stopName: "停留所",
    arrival: "到着",
    departure: "出発",
    close: "閉じる",
    empty: "（なし）",
  },

  creationChecklist: {
    title: "GTFS作成",
    lead: "GTFSを一から作るときのおすすめの順番です。設定済みの項目にはチェックが付きます。",
    loadFailed: "Dataset を読み込めませんでした。",
    done: "済み",
    pending: "未設定",
    optional: "任意",
    goTo: "この画面へ",
    stepAgency: "事業者情報",
    stepAgencyDetail: "起点。何にも依存しません。",
    stepStops: "停留所",
    stepStopsDetail: "位置情報だけで作れます。",
    stepServices: "運行日 ID",
    stepServicesDetail:
      "停留所・路線に依存しません。便より先に決めておきます。" +
      "service_id（例: 平日、土日祝）を作ります。候補から選ぶか自由入力できます。",
    stepCalendar: "運行日の内容設定（Calendar）",
    stepCalendarDetail:
      "運行日 ID ごとに曜日パターン（月〜日の運行/運休）を設定します。" +
      "一覧の行から 📅 で開く画面（Calendar Editor）で行います。",
    stepCalendarDates: "運行日の例外設定（Calendar_dates）",
    stepCalendarDatesDetail:
      "祝日の追加運行・特定日の運休など、曜日パターンの例外を設定します。" +
      "曜日パターンと同じ画面（📅）から行います。",
    stepRoutes: "路線",
    stepRoutesDetail: "事業者情報を参照します。",
    stepShapes: "形状",
    stepShapesDetail: "地図上に経路を引きます。便の前でも後でも作れます。",
    stepTrips: "便・停車時刻",
    stepTripsDetail: "路線・運行日・停留所がすべて揃って初めて作れます。",
    stepFares: "運賃",
    stepFaresDetail: "路線・ゾーン（停留所）を参照します。",
    stepReadings: "読み仮名・翻訳",
    stepReadingsDetail:
      "停留所名・路線名が確定してから埋めるほうが手戻りが少ないです。",
    stepValidation: "品質チェック",
    stepValidationDetail: "ERROR が無いことを確かめます。",
    stepExport: "出力",
    stepExportDetail: "GTFS を ZIP にまとめます。",
  },
} as const;

/**
 * メッセージの形（キーの集合）。
 *
 * `as const` のままだと値まで型になり（`"保存"` 型）、英語を入れられない。
 * **キーは固定・値は文字列**へ広げる。これで `en.ts` は「同じキーを全部持つ」
 * ことだけを要求される。
 */
type Widen<T> = { [K in keyof T]: T[K] extends string ? string : Widen<T[K]> };

export type Messages = Widen<typeof ja>;
