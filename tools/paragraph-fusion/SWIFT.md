# Swift 整合與驗收

此版整合 bestOCR PR #84 的 bd656b27 與段落融合實驗包。此實驗保留既有 `ocr`、`consensus`、MCP 路由及引擎排名。從原始碼編譯的 `bestocr-fuse` 另行啟用。正式整合前應先用合成資料核對輸出與來源。

## macOS 上執行

在完整的 bestOCR 工作樹根目錄操作。請使用 macOS 15 以上、可解析專案依賴的 Swift 6 工具鏈、Python 3.12 虛擬環境、Poppler 及含英文模型的 Tesseract。這裡的 `python3` 必須能以 `-E -s` 匯入 PyMuPDF。

```bash
worker="$PWD/tools/paragraph-fusion"
python3 -m pip install -r "$worker/requirements.txt"
python3 -E -s -c 'import pymupdf'
swift build --product bestocr-fuse
swift test --filter ParagraphFusionBridgeTests
out="$(mktemp -d)"
swift run --skip-build bestocr-fuse "$(command -v python3)" "$worker" \
  "$worker/fixtures/paper.pdf" "$out/all" tesseract
swift run --skip-build bestocr-fuse "$(command -v python3)" "$worker" \
  "$worker/fixtures/paper.pdf" "$out/subset" tesseract --pages 4,2
python3 - "$out/subset/fusion.json" <<'PY'
import json, pathlib, sys
pages = json.loads(pathlib.Path(sys.argv[1]).read_text())["pages"]
assert [(p["page"], p["needs_ocr"]) for p in pages] == [(2, False), (4, True)]
assert pages[0]["condition"] is None and pages[1]["condition"]["platform"] == "tesseract"
PY
```

`--pages` 放在引擎後面，限一組逗號分隔的原始頁碼。正整數從 1 起算，不接受範圍、省略值、重複或前導零。輸出依 PDF 頁序排列。若任一要求頁碼超出文件範圍，整組在規劃前停止。省略選項才處理全件。CLI 仍會在私有暫存目錄複製整份 PDF，限制選頁控制的是分診、辨識與輸出範圍。

## Swift 與工作程式的分工

| 階段 | 輸入與處理 | 驗收條件 |
|---|---|---|
| 逐頁分診 | 對同一份暫存 PDF 呼叫 `TriageProbe.run(inputPath:pages:)`。向 `ParagraphFusionBridge.execute` 同時提供報告及原始 `requestedPages`。 | 報告不可降級。原始選頁、測量頁及 `perPageRoutes` 全部一致。`mixed` 只代表整份文件。 |
| 取得計畫 | 工作程式收到版本 1 的 JSON，內含 `per_page_routes`、`text_chars_min` 及空的 `ocr`。先呼叫 `run.py --plan`。 | 所有頁的 `upstream`、`route`、`needs_ocr` 先核對完畢，才可排入 OCR。已標疑的頁不可直出。舊版 `ocr_full` 只有在 `usable_short_layer` 時可轉直出。 |
| 取得逐頁轉錄 | 只對 `needs_ocr` 為真的頁，以原頁碼呼叫本機引擎。轉錄必須提供實際 `engine`、`platform`、`model`、`runtime`、`quant`、`dpi`、`text` 與 `degenerate`。 | CLI 驗證所選引擎與平台。第一次辨識失敗即回傳缺少轉錄，交由明確回退規則處理，不會自動換引擎。 |
| 合併與核對 | 帶入收據，再執行一次 `run.py`。橋接逐頁核對計畫、最終路線、理由及六個條件欄位。 | 每頁正文必須等於 `items` 的文字以兩個換行連接。保留工作程式原始 JSON 位元組及未知欄位。 |
| 交付 | 新目錄包含 [document.json](DOCUMENT.md)、`transcript.md`、`fusion.json`。前端應先顯示 `review` 頁碼及原因，讓使用者定位原始行與辨識區塊。 | 退出碼 0 仍可能需要複核。退出碼 2 代表轉錄不完整。退出碼 1 為輸入、分診、協定或執行錯誤。不得把非零退出碼當作完整交付。 |

### 讀取標準文件

CLI 先驗證工作程式的稽核檔，再由相同的本機匯出程式產生標準文件。Swift 核對頁碼、區塊來源、Unicode 碼位區間與原稿，最後才產生閱讀稿。若需完整 Schema 驗證，請使用 [格式文件](DOCUMENT.md) 中的核對指令。

~~~swift
let document = try JSONDecoder().decode(BestOCRDocument.self, from: documentData)
let audit = try JSONDecoder().decode(ParagraphFusionBridge.Response.self, from: auditData)
try document.validate(against: audit)
let needsReview = document.pages.filter { $0.review }.map { $0.page }
~~~

### 來源一致性

- 原生行或結構 ID 的全集等於所有 `refs`、移除行號 `removed`、完全重畫的 `overprints` 鍵、組合結構 `members` 的不重複聯集。每個組合結構本身必須出現在 `refs`。每個 OCR ID 須被使用一次或被明確排除。
- `ocr_structure` 逐位元組核對 OCR 原區塊。`native_verified_structure` 必須對應 Tesseract 純文字證據、相同的 `verified_for` 與 `refs`、相同的 `rendering` 與輸出、`plain_ocr_verified` 理由及複核標記。後者的標記語法來自原生版面。
- `ocr_page` 僅接受整頁 OCR 原樣傳遞。掃描頁若有可抽取的頁尾，原生行保留於 `raw` 供查核，正文不必引用這些行。缺失的掃描頁不能只交付頁尾。
- 未配對、字詞衝突、OCR 欄序修復及回退都要求複核。即使缺漏 order_repaired，橋接也會比對 OCR ID 序列。Swift 僅驗證附檔內部一致性，不重做 PDF 幾何辨識。顯示中文字詞位置時，請依 Python 碼位偏移對 `String.unicodeScalars` 取範圍，別直接使用 UTF-16 的 `NSRange`。
- JSON 與正文都可能含完整文件。正式產品應把它們放在同一保護層級，只對外回報頁碼與統計，避免把原文附進日誌或評測資料庫。

## 可攜式回放

以下從工作樹根目錄編譯，僅需 Swift Foundation、現有 `TriageReport.swift`、Python 與套件內的 Tesseract 轉錄。回放不啟動 OCR，也不下載模型。

```bash
set -eu
worker="$PWD/tools/paragraph-fusion"
out="$(mktemp -d)"
swiftc -swift-version 6 -parse-as-library \
  Sources/BestOCRKit/Triage/TriageReport.swift \
  Sources/BestOCRKit/Fusion/ParagraphFusionBridge.swift \
  Sources/BestOCRKit/Fusion/BestOCRDocument.swift \
  "$worker/BridgeReplay.swift" -o "$out/replay"
for suite in paper challenge; do
  python3 "$worker/evaluate.py" --suite "$suite" --replay-tesseract --out "$out/$suite"
  "$out/replay" "$out/$suite"
done
```

也可直接把 `evaluate.py --tesseract --out 新目錄` 的完整結果目錄傳給回放程式。它檢查送入工作程式的收據、頁碼與整份附檔。固定分診回放與實際分診要分別記錄。第 5 頁在原始八頁案例中由測試刻意標疑，以測試重複段落的歧義。實際舊版分診可以將這頁判為直接抽取。

## #80、#82 後續接線

1. #80 若增加局部結構訊號與路由理由，先擴充協定版本，同步兩端解碼與逐頁測試。上游能明確指示可用短頁後，才移除目前工作程式的字數相容判斷。
2. #82 完成原生 Swift oMLX 後，可以在 `recognize` 閉包直接傳回 `Receipt`。既有試行入口的 `glm` 與 `ovis` 使用本機 `127.0.0.1` 的 oMLX，請先核對服務版本、模型清單及回覆模型。金鑰由執行環境提供，不得放入參數、收據或附檔。模型別名與量化標籤不足以確定權重修訂，正式比較應另存可追溯版本，與舊 Ollama 評測分開。
3. 正式啟用前，須以完整專案執行 macOS 建置、XCTest、選頁與全件測試，再以相同合成頁、DPI、提示詞及實測版本比較本機模型。本次 Linux 的 Foundation 回放、純量測 XCTest 及替換 macOS 分頁器的 CLI 測試，未涵蓋 CoreGraphics、正式 SDK 依賴或真實 oMLX 服務。
