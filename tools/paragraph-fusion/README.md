# bestOCR #83　學術 PDF 段落融合原型

本試行版預設關閉，須從原始碼工作樹執行。內附八頁合成 PDF、人工指定的段落真值、故意帶錯的 OCR 轉錄，以及一次本機 Tesseract 實跑結果。僅明確選用 oMLX 時呼叫本機模型，沒有雲端回退或寫入 bestOCR evidence 的步驟。

## 先看結果

五頁進入段落融合，分別為第 1、4、5、7、8 頁。第 2、6 頁只讀原生文字，第 3 頁為真正沒有文字層的影像，走完整 OCR。下表只比較五頁，分母是同一組 263 個真值 token。

| 轉錄方法 | token 編輯次數 | 編輯率 | 全頁逐字相符 |
|---|---:|---:|---:|
| Poppler 25.03.0 的 pdftotext -layout | 137 | 52.09% | 0/5 |
| 原生文字加座標排序與段落整理 | 108 | 41.06% | 1/5 |
| Tesseract 5.5.0，英文，200 dpi | 139 | 52.85% | 0/5 |
| 同一份 Tesseract 轉錄融合後 | 108 | 41.06% | 1/5 |
| 人工設計的結構化 OCR 輸入 | 23 | 8.75% | 1/5 |
| 同一份模擬轉錄融合後 | 0 | 0% | 5/5 |

**實測尚未驗證 Tesseract 比單用原生座標排序多帶來改善。** 它沒有提供符合核對條件的 LaTeX 或表格，五個展示結構全部回退，未把錯誤公式當成有效內容。分數涵蓋 Markdown、HTML、LaTeX 的符號和標籤，不能解讀成一般文字的錯字率。

模擬資料能檢查「已有可靠結構時，如何融合」。全文件 8/8 頁與真值相符，仍如實標記 4 個字詞衝突、4 個原生區塊回退及 2 個排除的 OCR 區塊，需複核第 1、4、5、7 頁。三個展示公式、兩張表均逐字保留，另驗證一處行內公式。這是同一批開發案例的回歸測試，不可推估真實文件準確率。沒有重跑 #83 當日 48 項逐行 consensus。低共識比例與這裡的編輯率、回退次數是不同統計量。

## 重跑

使用 Python 3.12。安裝 requirements.txt 後可在離線環境執行。只用既有 PDF 時僅需 PyMuPDF。重新產生 PDF 才會用到 ReportLab。Tesseract 英文資料與 Poppler 僅供選用的實測。下列命令都從 tools/paragraph-fusion 目錄執行，輸出目錄必須是新的。

~~~bash
python -m unittest -v
python run.py fixtures/paper.pdf fixtures/input.json --plan
python run.py fixtures/paper.pdf fixtures/input.json --out demo
python evaluate.py --out replay
python evaluate.py --out subset --pages 8 2 7 --poppler
python evaluate.py --out measured --tesseract --poppler
~~~

最後一行會在本機重新辨識合成 PDF，Tesseract 版本、字庫、渲染器或系統字型改變可能造成差異。若要重建 fixtures，可在副本中執行 python make_fixture.py，會重寫 fixtures 下三個檔案。真值以作者指定的段落陣列保存，部分內容也拿來排版 PDF，執行融合時完全不讀真值。evaluate.py 完成各組轉錄後才載入真值。

選頁以 PDF 原頁碼為準，重複或超出範圍會報錯。範例的評測稿依序包含第 2、7、8 頁，複雜頁比較只取第 7、8 頁。沒有真值 token 的組別會將 TER 記為 null。缺頁或無效轉錄不能計入完整成績。各引擎分開記錄失敗，缺少 Tesseract 或 Poppler 時，其他有效結果仍會保留，程序回傳 2。

## 比較兩個 oMLX 模型

確認本機服務已啟動，需要金鑰時由受保護環境提供 OMLX_API_KEY。不要把金鑰打在指令列。使用同一批合成頁，兩個模型各跑 6 頁，控制提示詞、溫度與 DPI。預設選用 GLM-OCR-8bit 與 ovisocr2-int8-mlx。若模型已設定別名，請依服務回傳的模型 ID 指定 --glm-model 和 --ovis-model。只會連到 127.0.0.1，忽略代理設定且不接受重新導向。沒有自動下載或切換引擎。

~~~bash
python evaluate.py --omlx glm ovis --tesseract --poppler --dpi 200 --port 8000 --out local-study
~~~

啟用 oMLX 時，先查 /health 和 /v1/models，核對版本及模型，再送該頁的 PNG 到 /v1/chat/completions。核對回覆模型，使用模型 ID 中明示的量化標籤，無標籤時記 unknown。這不是模型權重雜湊或修訂版本。若缺模型、連線失敗、輸出截斷、明顯重複或條件改變，評測會保留成功組別、寫出 unavailable.json 並回傳 2，失敗組別不計分。兩組皆未取得真實 oMLX 測量。若比較正式版，須另記實際模型修訂並重新驗證，勿納入既有 Ollama 排名。

## Swift 入口

從專案根目錄執行，需 macOS 15 以上、可解析現有 MCP SDK 的 Swift 6.2.3 以上、Poppler 及已裝好依賴的本機 Python。下方示範先用 Tesseract。最後一個參數換成 glm 或 ovis 時會使用本機預設連接埠 8000 和相應模型。Python 參數必須是可信任的絕對路徑。正式發行的套件尚未內建 Python 工作者。

~~~bash
swift test --filter ParagraphFusionBridgeTests
swift test
worker="$PWD/tools/paragraph-fusion"
swift run bestocr-fuse "$(command -v python3)" "$worker" "$worker/fixtures/paper.pdf" ./fusion-demo tesseract
~~~

bestocr-fuse 建立私有 PDF 副本，以 TriageProbe.run 的實際報告取代模擬的分診意見。故實跑與固定路線的回放可能選到不同頁面。分診降級時此命令停止，由既有入口明確處理降級。橋接分兩次呼叫 run.py，先驗證整組頁碼與規劃結果，再依原頁碼逐一呼叫 local_ocr.py，最後驗證輸出並保存完整 fusion.json 與 transcript.md。Swift 入口預設全件，Python 與橋接亦可處理指定頁。原生可用時缺少 OCR 會回退並標記。無轉錄的純掃描頁使 Swift 命令失敗，不能交付為完整稿。沒有新增 MCP 工具或替換既有 VLMEngine。

GitHub Actions 在 Linux 以 Swift 6 編譯橋接程式，回放 Python 處理固定 Tesseract 轉錄所產生的 JSON。macOS 15 另建置 CLI、執行 5 項橋接 XCTest，並以真實分診、Poppler 和 Tesseract 驗證八頁合成 PDF 的輸出。

## 檔案與案例

| 路徑 | 用途 |
|---|---|
| fixtures/paper.pdf、gold.json、input.json | 原始合成頁、按頁列出的目標段落、模擬的既有路線與 OCR 轉錄 |
| layout.py | PyMuPDF 行框、表格與分數結構、閱讀順序、分診修正 |
| fusion.py | 區塊解析、欄序核對、段落動態規劃與字詞來源 |
| math_validation.py | 驗證 LaTeX 控制字、運算子、括號、上下標及分數結構 |
| run.py、evaluate.py | JSON 介面、Markdown 和稽核附檔、對照實驗 |
| test_fusion.py、test_local_ocr.py、test_regressions.py | 原有 58 項 Python 測試，包括 48 個合成實體行重新斷為 8 段，與歷史資料無關 |
| test_columns.py、test_paragraph_evidence.py、test_math_validation.py | 31 項回歸測試，涵蓋不等寬雙欄、反向欄序、欄內標題、段落證據與實際排版的上下標 |
| test_table_evidence.py | 14 項格線表測試，涵蓋換行、豎線、空白格、合併格、數值衝突與儲存格來源 |
| results/metrics.json、results/tesseract.json | 參考分數和本機轉錄，其他報表由 evaluate.py 在指定目錄產生 |
| local_ocr.py | 逐頁呼叫明確指定的本機模型，支援 Tesseract 及迴路介面上的 oMLX |
| Sources/bestocr-fuse、Sources/BestOCRKit/Fusion、Tests/BestOCRKitTests | 從專案根目錄尋找 Swift 入口、橋接與 XCTest |

| 頁 | 刻意安排的情況 | 應有行為 |
|---|---|---|
| 1 | 右欄先寫入 PDF、行號 1–8、跨欄句、斷字、漏標題、數字 12O、展示公式與 Markdown 表 | 左欄讀完再讀右欄，標題回退，保留 120，兩個結構完整 |
| 2 | 短標題和一句話，上游送整頁 OCR | 無影像且文字可用，改為直接抽取 |
| 3 | 整頁點陣圖 | 原樣保留 OCR，缺轉錄時要報缺頁 |
| 4 | 多行 HTML 表加上無關的假段落 | 表格整塊核對，排除假段落，原文保留 |
| 5 | 原文刻意重複同一句，OCR 漏掉一次 | 保留兩次，兩段均註記歧義 |
| 6 | 一般長文字 | 不請求 OCR |
| 7 | 行內下標、展示式及 sc0re 錯字 | 保留行內分隔符與展示式，還原 score |
| 8 | 分子、分母、左側等號、水平線分開繪製 | 依位置檢查分數方向，若分子分母互換則拒收 |

## 如何判讀一次融合

假設左欄是 A 組的結果與 x²，右欄是 B 組的結果與 x₂。PDF 的兩個公式都可能只抽出 x2。若數字的位置及大小可核對，而且 OCR 先完整輸出右欄再輸出左欄，程式會按左、右欄排列正文，保留各自的公式標記。原來的 OCR 區塊不會重新編號。若缺一段、兩段無法區分或有不相干的文字穿插，就不重排整區，僅使用保守配對成功的部分。對不上者保留原段並標記複核。

在 fusion.json 中，raw 的 column 為 0 或 1，依序代表左、右欄。跨欄物件或單欄沒有這個欄位。items 的 order_repaired 表示程式重排了該區域的 OCR，整頁會標記 review。若以基線和字級辨識行內上下標，projection 保留加入上下標記號後、套入 OCR 前的比對字串，該段 offset、inline 和 cuts 均相對於它。原始文字仍保存在 raw。

另有一組測試將每欄兩段文字與一個公式按欄內原序交錯排列。20 種交錯順序各測完整輸入和任意缺一塊，共 140 種情形。完整時檢查用字、公式及 OCR 原始編號，缺塊時檢查不重排整區、原文與 OCR 證據各只計入一次。

## 演算法

1. **逐頁分診。** 以 1 起算的 per_page_routes 為起點，保留 upstream、route、why、signals。已被標疑的頁面不因字多而降級。局部公式、格線表、雙欄或下標可提升為複雜頁。無可用文字層或影像占優且文字很少時保留 OCR。上游指定整頁 OCR 且圖像占比超過 10% 時，即使找到公式或表格，仍保留整頁辨識，以免遺漏只存在於影像中的文字。對舊版因字少而送整頁辨識的候選頁，只有在無局部警訊、所有圖像在 256 × 256 網格上的聯集占比不超過 10%、可用字數少於 text_chars_min 時才改直出。Swift 入口沿用上游的 text_chars_min，獨立回放未提供時預設為 200。正式接入 #80 後應用上游的結構旗標與原因取代這層相容判斷。
2. **幾何順序。** 先辨認格線表和簡單分數。只刪除頁邊或欄間固定位置、旁有較大文字、至少三個連號的小字。在頁面中央三分之一搜尋欄間空白，要求至少兩對獨立且高度相近的行，容許兩欄的基線錯開。每個跨欄物件切開上下區段，欄內標題、公式和表格留在原欄。各區先左後右，欄內由上而下。每頁共用一條欄間線，同頁變換欄寬或可用行太少時可能誤判。
3. **段落配對。** 以各頁為界，OCR 先解析成段落、展示式、表格。雙欄區段只有在所有區塊均能唯一核對、OCR 區塊連續且兩欄內各自順序不變時才允許重排。最短路徑允許兩邊各跳一段（代價 0.62），以及各 1 至 3 個相鄰文字段合併配對。候選須有等長 token 序列，NFKC 與 casefold 僅用於比對。兩側每個原始段落各自的 token 位置一致率都須達到 0.76，避免長段掩蓋短段差異。兩側斷點相同時分開核對。跨欄續句須左欄尚未結句、右欄以小寫英文字母或中日文字起頭，且欄界兩側字詞均吻合。17 點以上的標題不可與相鄰段合併。以整組位置一致率為 s，選定路徑後再用 SequenceMatcher 檢查錯位，配對代價是 (1−s)(u+v)+0.09(u+v−2)。保護區只容許同類 1 對 1。每側超過 100 塊、兩側總長超過 50,000 字元或單一候選超過 400 token 時放棄相關比對。這些值均為原型設定，分數未校準，不是機率。
4. **投回原文。** token 由英數詞、單個中日文字與標點構成。保留原生字串，只有句末與下一字都吻合時轉移 OCR 的段落切點。OCR 在句中拆出的空行會被合併。一般字詞差異記錄原生值與 OCR 值。遇插刪、錯位、連續逾兩個替換、差異過多或重複段落數量不等時，整段回退。跨行連字號必須有同一匹配區內的合字證據才刪除，否則只接行保留連字號。直接抽取頁沒有 OCR 佐證，可能留下假連字號。
5. **結構保護。** 支援獨立成行的雙錢號與反斜線方括號展示式、簡單行內數學、有或沒有外側豎線的 Markdown 表，以及無屬性的矩形 HTML 表。先辨識完整的 LaTeX 控制字，再核對大小寫、括號、運算子與上下標作用範圍。例如 x₁₂ 可對應 x_{12}，而 x_12 只有第一個數字位於下標。分數核對橫線上下位置與分子、分母的群組。若 PDF 將上下標抽成普通字元，僅接受緊鄰底字、字級為主要字級 45% 至 85%、基線位移為主要字級 15% 至 65% 的簡單字母或數字。行內公式還須核對左右鄰字，任何推定的上下標都必須落在已核對的公式內。未知指令或結構不符時保留原文待查。表格保留空白儲存格，核對分隔列欄數，再逐列逐格核對，通過時整塊採 OCR。未閉合的展示式或 HTML 表遇到空行或另一個結構時即停止，避免連帶排除下一段。關閉符缺失、數字差異、無配對結構都進複核，OCR 孤段不附加在文末。複雜多行推導、無框表、跨欄表格儲存格、純圖片公式或原生字形缺碼仍可能退回碎片，必須查看原頁。
6. **複核與評分。** 每段原生區塊只消耗一次，排除的 OCR 也有 ID。TER 是各頁 token Levenshtein 距離總和除以真值 token 總數，空白變化另由逐頁全字串相等檢查。五頁複雜子集、六頁請求 OCR 子集、全文件不可混用。實跑 Tesseract 的全文件逐字相符為 4/8，未產生受保護結構 5 個，需複核 1、4、5、7、8 頁。

## 儲存格核對與回退

原生表格與 OCR 表格各自保留二維的 cells。PDF 格線決定儲存格邊界，表格轉成純文字後的豎線和換行只供閱讀。表格中的 A|B 仍是一格，可對應 Markdown 的 A\|B 或 HTML 的 A&#124;B。同格多行文字比對時將空白合併，輸出仍保留通過核對的 OCR 原稿。空白格、0 和合併格分開處理。

原生表在 raw 使用 members 保存全部原始行 ID。可逐格定位時，cell_refs 的列、欄順序與 cells 一致，每格列出原始行 ID，空白格為空陣列。表格擷取器和原始行對同一格的文字不一致時，保留原始行，另以 extracted_cells 保存擷取結果。若遇合併格、跨格文字、無法確認的上下標或格線異常，記錄 table_issue 並回退複核。未核對的表格不逐格拼補。舊版手寫測試資料若只提供純文字，仍須使用不含格內豎線或換行的簡單格式。

## 輸入、來源與失敗語意

input.json 的 version 為 1，per_page_routes 的鍵是所選 PDF 原始頁碼字串，可指定不連續的子集。ocr 以同樣頁碼索引。第一次規劃可傳空物件。支援 text_direct、render_suspect_pages 和 ocr_full，mixed 僅能用於檔案總結。CLI 的 --plan 不辨識文件，只回報 needs_ocr。第二次輸入只需補上指定頁的轉錄。單頁欄位限 engine、platform、model、runtime、quant、dpi、degenerate、text。synthetic 僅供測試。不能傳 URL、金鑰、整份 HTTP 回應或環境變數。run.py 不開網路連線。

fusion.json 的 items 依輸出順序列出。refs 對應 raw 的原生行或組合區塊，members 可追到各行。ocr 對應 ocr_blocks 的頁內編號，lines 為自 1 起算的含首尾行號。source 可能是 native、native_words_ocr_layout、ocr_structure、native_fallback、ocr_page。conflicts 的 token 與 offset 從零起算，offset、inline 與 cuts 使用整理後、插入 OCR 標記之前的原生群組字串，單位是 Unicode 碼位，右端不含。Swift 不可直接當作 UTF-16 索引。joins、removed、excluded、issues、reason 分別追蹤斷字、移除行號、排除區塊、頁級異常和回退理由。僅在原生行文字、行框及字級均相同時合併重畫的行，座標和字級取到小數點後兩位。raw 保存所有原始行，overprints 將重畫行 ID 對應到保留行 ID。相同位置與字級卻有不同文字時保留兩者。上述兩種情形分別標記 overprint_collapsed 與 overlap_conflict，皆須複核。此處理不涵蓋表格擷取器自行產生的重複字元。使用者應同時取得正文與稽核檔。附檔含全文，保護等級應與原件相同。

OCR 失敗且只有頁碼、部分影像文字層或無可用原生文字時，run.py 回傳 2 並標記 no_transcript。使用 --out 時只寫入稽核檔，不產生缺頁的 Markdown。其餘需複核頁看 review，不能單靠程序成功判定。輸出 Markdown 及 HTML 應視為不受信任文字，顯示前由下游安全渲染。這個原型只適合離線實驗，沒有完整支援直排、旋轉、右至左、多於兩欄或頁面交疊。禁止推定已通過正式環境驗收。
