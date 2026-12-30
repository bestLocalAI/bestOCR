---
name: ocr
description: 任意 PDF/圖片 → 文字輸出的單一標準入口——先測量式分診(triage)再決定路徑:原生文字層直出(未做 OCR，仍需檢查版面)、公式/表格頁 render 後多模態直讀、掃描件走證據導向 OCR 鏈(auto routing + fallback,可升級多引擎共識)。當使用者說「幫我 OCR 這個」「這個 PDF 轉文字/Markdown」「掃描檔辨識」「這張截圖的字抓出來」並附上檔案時使用。不必先判斷檔案類型——分診就是本 skill 的第一步。VLM 依已安裝版本與本機引擎探測結果決定可用性;cloud.* 引擎會把文件送出本機,只在使用者明確要求時用。
---

# ocr — 單一入口:triage 先行,三路徑分流

這是**對話式 skill**,也是 bestOCR 的**單一標準入口**:使用者要把 PDF/圖片變成文字,一律從這裡進。你先跑 MCP `triage` tool 拿分診報告,再依 route 展開對應路徑——**不要**要求使用者自行選擇 `ocr` / `consensus` / `ocr-to`。

## 流程(TaskCreate flowchart)

用 TaskCreate 把實際走到的節點展開成可追蹤 tasks(triage → 路徑執行 → 輸出 → evidence 建議),每個分支決策**必須轉述驅動它的測量值**(字元數、碎片密度、divergence 分數)——路由要透明。

### 讀圖前先確認資料去向（含 mixed 的每一頁）

- 分診只提供建議。**先列出本次選取範圍內的疑似頁碼，再說明讀圖會把這些整頁圖片交給目前的模型，使用雲端模型時會送出本機**。在 render、Read、委派讀圖或上傳之前，讓使用者選擇指定頁面讀圖或本機 OCR。一般的 OCR 要求、分診結果與同意使用某個 `cloud.*` 引擎都不授權代理讀圖。
- **未明確同意讀圖的疑似頁一律留在本機處理**。使用者已要求本機時直接走本機，不再詢問。先以 `list_engines` 確認可用且確實在本機執行的引擎，逐頁呼叫 MCP `ocr`，指定 `engine`（例如 `tesseract`）、`pages: "N"` 與各頁獨立的 `out_dir`。不可改用 auto、遠端端點、雲端引擎或代理讀圖。無法確認或執行失敗就列出未完成頁碼，停止交付完整稿。
- 本機處理時，輸入檔、圖片與轉錄內容均不經代理讀取，組稿也用本機檔案操作，避免把正文或錯誤原文印進對話。只回報路徑、頁碼、分診依據和成敗。本機限制也適用於混合頁、分診失敗與後續重試。這是操作規則，無法提供系統層的保密隔離。

### Task 1 — triage(必走)

1. **確認輸入**:絕對路徑的 PDF 或圖片(png/jpg/jpeg/tiff/heic/bmp)。沒給就問。
2. 呼叫 MCP `triage` tool:`{input_path, pages?, divergence?}`。首輪不帶 `divergence`;報告有 suspect_pages 且想確認公式頁時再帶 `divergence: true` 重跑(只對疑似頁多花兩次抽取)。
3. **degraded 必轉述**:報告帶 `degraded` 時,向使用者說明「路徑分診未執行:{reason}」+ 安裝提示(如 `brew install poppler`),在原選頁範圍與本機限制內走路徑 C。選頁無效時先停止，不得擴大到全件。

### Task 2 — 依 route 分流

| route | 路徑 | 執行 |
|---|---|---|
| `text_direct` | A 原生文字 | 逐頁用 `pdftotext -f N -l N -layout "$input" "$out"`。回報已跳過 OCR 和實際字元數。若有 `sparse_text`，說明頁面字少但有可用文字，仍需檢查版面。 |
| `render_suspect_pages` | B 複雜頁 | 先依上方規則告知並確認。只對明確同意的頁碼用 `pdftoppm -f N -l N -r 200 -png "$input" "$prefix"` 產生圖片，再用 Read 轉錄（公式用 LaTeX）。其餘頁面走指定的本機引擎。 |
| `ocr_full` | C OCR | 呼叫 MCP `ocr`，保留原選頁及本機限制。未限制引擎時依原有 auto 與 fallback 流程，長文件可用 `async: true`。標有 `possible_scan` 時，說明短文字可能只覆蓋部分頁面。 |
| `mixed` | 逐頁分流 | 僅對 `per_page_routes` 所列頁碼分別執行 A、B 或 C。先集中列出 B 的頁碼取得選擇，每頁僅執行一次，按原頁碼合併。 |

有 `signals` 時一併回報。即使整頁碎片比例低，`equation` 或 `aligned_columns` 也會觸發複核。優先複核 divergence 高的頁面。品質不足時可在使用者允許的範圍內升級至本機 `consensus`，不得自行將內容帶入對話。

### Task 3 — 輸出與收尾

4. **組裝輸出**:單一 Markdown(mixed 時按頁序合併),回報輸出路徑 + 每頁走了哪條路徑與理由。
5. **順手建議**:這次 run 若值得成為證據(條件乾淨、文件典型),提醒可用 `/bestocr:evidence-ingest` 升級成 T2 row——triage 判準本身也在 evidence 體系內(`triage.route_accuracy@v1`,目前 defined-unmeasured)。

## 路徑安全

- 優先走 MCP tool 的 `input_path` 參數(JSON 傳值,不經 shell 解析)。
- 組 bash 指令(pdftotext / pdftoppm)時,危險在**把 raw 檔名直接內插進會被 shell 解析的 command 字串**——內插的 `$( )`/反引號/`"` 會被執行或破壞語法;安全作法是經變數傳遞(`"$input"` 的展開不會再觸發 command substitution)。
- 檔名以 `-` 開頭時用絕對路徑;無法安全傳遞就先改名。

## 引擎與下游備忘

- 除了 `cloud.*`，代理讀圖也可能讓文件離機。兩者各自需要使用者明確同意。

- 路徑 C 的 `auto`(預設)= recommend 排序 + fallback;明確指定 `engine` 則不 fallback。引擎狀態:MCP `list_engines`。
- `vlm.*` 依本機引擎探測結果使用對應服務;`ext.*` 需要對應 Python 套件;`cloud.*` **文件離機**,只在使用者明說時用。
- `/bestocr:consensus`、`/bestocr:ocr-to`、`/bestocr:compare`、`/bestocr:evidence-ingest` 維持原契約可直接使用——本 skill 是調度它們的入口,不取代它們。
- 閾值可用 env 覆寫:`BESTOCR_TRIAGE_TEXT_MIN`(預設 200 字元/頁)、`BESTOCR_TRIAGE_FRAG_MAX`(預設 0.6)——預設值為單樣本歸納,evidence-pending。
