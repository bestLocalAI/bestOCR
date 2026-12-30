# bestOCR #83　原生文字層與 OCR 的段落融合

這是預設關閉的本機試行版。輸入為 PDF、原頁碼分診結果和必要頁面的 OCR 轉錄，輸出為 [標準文件 document.json v2](DOCUMENT.md)、閱讀稿 transcript.md 與稽核檔 fusion.json。一般文字以原生字詞為準。OCR 提供可核對的段落切點、公式與表格。掃描頁沿用整頁 OCR。

[需求 #83](https://github.com/bestLocalAI/bestOCR/issues/83)　·　[逐頁分診 #80](https://github.com/bestLocalAI/bestOCR/issues/80)　·　[oMLX 遷移 #82](https://github.com/bestLocalAI/bestOCR/issues/82)　·　[基準 PR #84](https://github.com/bestLocalAI/bestOCR/pull/84)　·　[Swift 整合與驗收](SWIFT.md)

## 快速重跑

下列指令從 tools/paragraph-fusion 執行。Python 3.12，PyMuPDF 1.26.6，ReportLab 4.4.10。安裝需求套件後，測試與固定轉錄回放都可離線執行。請使用新輸出目錄，避免覆寫舊結果。

~~~bash
python3 -m pip install -r requirements.txt
python3 -m unittest -v
python3 run.py fixtures/paper.pdf fixtures/input.json --plan
python3 run.py fixtures/paper.pdf fixtures/input.json --out demo
python3 document.py --validate demo/document.json
python3 document.py demo/fusion.json --check demo/document.json --markdown demo/transcript.md
python3 evaluate.py --suite paper --replay-tesseract --out base-replay
python3 evaluate.py --suite challenge --replay-tesseract --out challenge-replay
python3 evaluate.py --suite challenge --pages 5 3 2 --replay-tesseract --out subset
python3 audit.py review.html
~~~

如需重新辨識，加裝 Tesseract 英文資料與 Poppler。兩組實測均採 200 dpi。

~~~bash
python3 evaluate.py --suite paper --tesseract --poppler --out live-paper
python3 evaluate.py --suite challenge --tesseract --poppler --out live-challenge
~~~

audit.py 只讀兩組合成資料，在本機產生一個可離線開啟的 HTML。切換來源後，點方框或段落來核對字詞、原始行框、公式、表格與排除紀錄。查看進階第 3 頁的否定詞，再看第 4 頁有無八個段落切分的證據。正文與轉錄均視為文字顯示。請勿把含文件原文的附檔存進公開日誌。

## 測到什麼

歷史逐行 consensus 的 48 項中有 42 項低共識。那項比例衡量不同輸出的分歧，無法轉換成文字錯誤率。本次沒有使用原始文件，也沒有重跑那次實驗。以下均為自行設計的合成回歸案例。

### 同一份輸入，改版前後

整合前的對照固定在 PR #84 的 bd656b27e8ad6457e55da7f227b3066035de030a。舊版與本版取得同一套 PDF、分診與轉錄。表內是全文件 token 編輯次數與逐字相符頁數，包含直接抽取及掃描頁。

| 輸入 | 基礎 8 頁，324 token | 進階 5 頁，476 token |
|---|---:|---:|
| 結構化模擬轉錄，原 PR → 本版 | 0 → 0，8 → 8 頁 | 21 → 19，2 → 4 頁 |
| Tesseract 5.5.0，原 PR → 本版 | 108 → 93，4 → 4 頁 | 40 → 21，1 → 2 頁 |

### 限定需融合的九頁

基礎第 1、4、5、7、8 頁共 263 個真值 token 與 24 個區塊。進階第 1 至 4 頁共 454 個真值 token 與 28 個區塊。每欄用同一分母，表內以「編輯次數／按順序逐字吻合的完整區塊數」表示。兩項指標分開看，編輯愈少愈好，吻合區塊愈多愈好。

| 方法 | 基礎 5 頁 | 進階 4 頁 |
|---|---:|---:|
| Poppler 25.03.0 的 pdftotext -layout | 137／8 | 132／7 |
| 原生座標與閱讀順序 | 108／15 | 40／13 |
| 原生座標加相同的簡單結構排版，無 OCR 核對 | 89／16 | 2／17 |
| Tesseract 原始輸出 | 139／12 | 101／7 |
| Tesseract 融合 | 93／16 | 21／15 |
| 模擬 OCR 原始輸出 | 23／17 | 16／21 |
| 模擬 OCR 融合 | 0／24 | 19／26 |

**實測結論**　Tesseract 融合後共 114 次編輯，整合前為 148 次。較早的 402f0c66 版本為 189 次，差距含後續雙欄修正。直接對原生結構套用同一組排版規則則只有 91 次。新增的幾何處理與排版可解釋主要改善，這批樣本仍不足以支持預設啟用 OCR。純文字引擎未能提供進階第 4 頁的八段邊界。該頁保留 48 個句子各一次，單看 token 分數無法呈現段落差異。

結構化模擬轉錄融合後，全文件 12/13 頁逐字相符。進階第 3 頁故意錯置符號和數字，演算法保留 not、減號及 32，拒收錯誤公式、表格和虛構末段。回退保留原生字串，缺少真值的 Markdown 分隔符，所以這一組模擬資料在進階四頁的編輯次數從 16 增至 19，順序吻合區塊由 21 增至 26。此處把失敗計入分數。

兩套共九個展示公式與表格。模擬轉錄採納 7 個，逐字正確 7 個。真實 Tesseract 以純文字佐證 3 張表與 1 條公式，內容正確 4 個，標記也逐字相同的有 3 個。另一張表真值為 HTML，程式以 Markdown 呈現相同儲存格。其餘未核對通過的結構都回退。行內數學另外測試。這些是開發案例的結果，無法外推為新文件的準確率。

### 如何計分

- 編輯率 TER 為各頁 token Levenshtein 距離總和除以各頁真值 token 總和。標記、標點和數字都計入，空白不計。分母為零則回報 null。
- 每頁依空白行切區塊。ordered_exact_blocks 是輸出與真值區塊序列的最長共同子序列長度之和，不能重複計分。逐頁完全一致另含斷行及空白。
- exact_protected 比較原始標記。confirmed_content 逐頁比較表格的列與儲存格或以支援的數學記號正規化後的公式，依多重集合計數。accepted_wrong_content 檢查多出的已採用結構。這項內容檢查與融合共用解析器，不能取代獨立真值逐字比對。
- 完整統計在 results/metrics.json 與 results/challenge/metrics.json。分開保留整件、請求 OCR 的頁面、真正融合的頁面。缺轉錄或退化輸出不可當完整測量，某引擎失敗時其他有效組仍保留，另寫 unavailable.json 並回傳 2。

## 合成案例與真值

fixtures/ 是基礎組，fixtures/challenge/ 是進階組。各自含 paper.pdf、人工指定段落順序與內文的 gold.json、含既有分診和模擬 OCR 的 input.json。原生抽取直接讀 PDF，執行時不讀真值。評測在融合完成後才讀真值。重建時在工作副本執行 make_fixture.py 與 make_challenge.py，會重寫對應的三個檔案。繁體頁使用 Adobe-CNS1 對應表。

| 組別與頁碼 | 檢查重點 |
|---|---|
| 基礎 1 | 右欄先寫入、行號、跨欄句、斷字、標題遺漏、120 與 12O、展示式與 Markdown 表 |
| 基礎 2、6 | 短頁與一般長頁，各自走原生直出 |
| 基礎 3 | 無文字層的點陣掃描，缺轉錄必須停止完整交付 |
| 基礎 4、5 | 多行 HTML 表、虛構段落、真實重複段落及 OCR 漏段 |
| 基礎 7、8 | 行內下標、展示式及由不同物件組成的分數 |
| 進階 1 | 雙欄基線錯開、左表右式、橫跨兩欄的分隔句 |
| 進階 2 | assessment 拆成兩個 token，sample size 合成一個，須保留原生拼法並轉移段界 |
| 進階 3 | 漏掉 not、減號變加號、32 變 23、額外段落。測試保守拒收 |
| 進階 4 | 48 個實體行加 48 個頁邊行號。結構化 OCR 提供 8 段，投回 7 處切點 |
| 進階 5 | 繁體中文短頁、跨行銜接，不呼叫英文 OCR |

## 決策與保護機制

1. **逐頁分診**　保留上游 per_page_routes 與原始頁碼。mixed 只可作文件總結。無文字層走 ocr_full。使用 256 × 256 網格估計圖像聯集。上游指定整頁且圖像占比超過 10% 時保留整頁辨識。沒有局部警訊、可用且短於 text_chars_min 的稀疏頁可改直出。局部欄位、公式與格線表可以提升舊版漏判頁。上游已標疑的頁面不直接降級。Swift 明確拒絕已降級的分診，Python 可模擬帶 degraded 標記的整頁流程。
2. **閱讀順序**　先找表格與簡單分數，再按跨中線元素及有上下留白的大標題分區。在頁面中央三分之一搜尋共同欄溝，寬度須超過 8 點，右欄起點不超過頁寬的 72%，兩側須有兩對垂直重疊的行框，單一表格也可對應另一欄兩行。每區左欄讀完才讀右欄。欄內公式與表格留在原欄。按字級、行距、縮排組段。只移除固定位置、旁有較大正文且至少連續三行的小行號。相同位置、字級與文字的重畫行記入 overprints，相異文字留下供複核，禁止拼成額外數字。
3. **段落對齊**　每頁以動態規劃找單調最低代價路徑。跳一段代價 0.62，可配對 1 至 3 個相鄰段落。正規化 token 完全一致時，單邊可放寬到 12 段。若分別取 u、v 段，拆併詞先對應為共同單位，兩側各段的一致比例都須至少 0.76。以整組一致比例為 s，代價為 (1−s)(u+v)+0.09(u+v−2)。若兩邊段界相同，分開核對。標題不與相鄰正文合併，跨欄續句只限左欄尚未結句、右欄以小寫英文字母或中日文字起頭、欄界兩側字詞吻合的情況。反向走訪所有同分最佳路徑，若來源指派不唯一就回退。相同內容重複次數不一致也回退。所有閾值都是未校準的原型參數，score 不是機率。
4. **字詞與段界**　原生字與數字優先。英文及數字依詞、中日文字依字、標點獨立切分。NFKC 和 casefold 僅用於對齊。等長替換另查平移與連續錯字。最多兩處英文 1 對 2 或 2 對 1 的空格差異須能無損拼回，且左右各有相符 token。數字拆併、真正插刪、同分歧義或超過差異上限時回退，OCR 孤段不附加。斷行移除連字號須在對應位置有合字證據。跨段只在句尾、前後 token 皆可定位時切段。長度限制為每側 100 區塊、每頁合計 50,000 字元與單一候選 400 token。
5. **結構**　展示式與表格只做同類一對一。以限定的數學記號、命令邊界、正負號、括號、上下標、分子分母順序核對。用字級及基線位移推定上下標時，所有推定記號都必須位於已核對的公式內。例如 x₁₂ 可接受 x_{12}，但 x_12 只會把 1 排成下標。行內公式還要核對字界和兩端錨點。Markdown 表與無屬性的 HTML 表須逐列、逐格相同，保留空格與跳脫豎線的區別。損壞的結構不能吞掉下一段。純文字 Tesseract 僅在全頁唯一、單行簡式或具有原生矩陣的簡單數值表逐格一致時，允許從原生資料排版，另標需複核。
6. **失敗與交付**　掃描頁缺有效 OCR 時記 no_transcript，run.py --out 只交付診斷 JSON，程序狀態 2。其餘頁即使狀態 0 也可能需要複核。overlap_conflict、inline_unverified、ambiguous_alignment 等原因均應呈現。無框表、合併儲存格、複合推導、直排、旋轉、非對稱多欄與純圖片公式仍有侷限。未驗證內容請對照原頁。

## 如何判讀一次融合

假設左欄是 A 組的結果與 x²，右欄是 B 組的結果與 x₂。PDF 的兩個公式都可能只抽出 x2。若數字的位置及大小可核對，而且 OCR 先完整輸出右欄再輸出左欄，程式會按左、右欄排列正文，保留各自的公式標記。原來的 OCR 區塊不會重新編號。若缺一段、兩段無法區分或有不相干的文字穿插，就不重排整區，僅使用保守配對成功的部分。對不上者保留原段並標記複核。

在 fusion.json 中，raw 的 column 為 0 或 1，依序代表左、右欄。跨欄物件或單欄的 column 為 null。items 的 order_repaired 表示程式重排了該區域的 OCR，整頁會標記 review。若以基線和字級辨識行內上下標，projection 保留加入上下標記號後、套入 OCR 前的比對字串，該段 offset、inline 和 cuts 均相對於它。原始文字仍保存在 raw。

另有一組測試將每欄兩段文字與一個公式按欄內原序交錯排列。20 種交錯順序各測完整輸入和任意缺一塊，共 140 種情形。完整時檢查用字、公式及 OCR 原始編號，缺塊時檢查不重排整區、原文與 OCR 證據各只計入一次。

## 儲存格核對與回退

原生表格與 OCR 表格各自保留二維的 cells。PDF 格線決定儲存格邊界，表格轉成純文字後的豎線和換行只供閱讀。表格中的 A|B 仍是一格，可對應 Markdown 的 A\|B 或 HTML 的 A&#124;B。同格多行文字比對時將空白合併，輸出仍保留通過核對的 OCR 原稿。空白格、0 和合併格分開處理。

原生表在 raw 使用 members 保存全部原始行 ID。可逐格定位時，cell_refs 的列、欄順序與 cells 一致，每格列出原始行 ID，空白格為空陣列。表格擷取器和原始行對同一格的文字不一致時，保留原始行，另以 extracted_cells 保存擷取結果。若遇合併格、跨格文字、無法確認的上下標或格線異常，記錄 table_issue 並回退複核。未核對的表格不逐格拼補。舊版手寫測試資料若只提供純文字，仍須使用不含格內豎線或換行的簡單格式。

## 來源資料與介面

- 版本 1 的請求以原始頁碼字串為鍵。先傳 per_page_routes、空的 ocr 與選填的 text_chars_min，再僅對 needs_ocr 頁面傳回收據。單頁收據限 engine、platform、model、runtime、quant、dpi、degenerate、text。run.py 不發出網路請求。
- items 順序就是輸出順序。raw 的 box 使用左上原點 PDF 點數，band、column、reading_index 從零起算。refs 指向原生行或結構，members 記錄組合成員。removed 記錄行號。OCR 區塊以頁內 ID 對應 ocr_blocks，每塊只使用一次或列入 excluded。lines 從 1 起算且含首尾行。
- source 可為 native、native_words_ocr_layout、ocr_structure、native_verified_structure、native_fallback、ocr_page。前三者分別表示直出、原生文字結合 OCR 段界、採納 OCR 標記。後三者表示原生排版經純文字佐證、回退和整頁辨識。
- output_range 對應頁內最終 text。conflicts.offset、cuts、inline 對應清理後、插入標記前的原生群組字串。上述區間為零起算、右端不含的 Unicode 碼位。token_alignment 為同樣慣例的 token 序號區間，OCR 端按 ocr 陣列串連，移除行內分隔符並套用已核對的公式別名。diagnostic_edits 僅供查看被拒絕的候選，不能當作已採用文字。Swift 應按 unicodeScalars 換算。
- 原始標記與稽核附檔均含文件內容。呈現時避免直接執行 HTML，日誌只需頁碼與計數，不把融合結果送入單一引擎的排名。預設不執行線上服務。

## 本機 oMLX 評測

僅在明確選用 glm 或 ovis 時連線至 127.0.0.1。先核對 /health 版本與 /v1/models，再對需要的合成頁送出 /v1/chat/completions。金鑰透過受保護的 OMLX_API_KEY 環境變數傳遞，不放入 CLI、收據或報告。拒絕重新導向、回覆模型不符、版本缺失、明顯重複與截斷輸出。量化標籤從實際模型 ID 解析，缺值記 unknown。

~~~bash
python3 evaluate.py --suite paper --omlx glm ovis --dpi 200 --port 8000 --out omlx-paper
python3 evaluate.py --suite challenge --omlx glm ovis --dpi 200 --port 8000 --out omlx-challenge
~~~

預設 ID 為 GLM-OCR-8bit 和 ovisocr2-int8-mlx，可用 --glm-model 與 --ovis-model 指定已安裝的實際 ID。沒有自動安裝模型，也未決定 PaddleOCR-VL 版本。此次只驗證模擬服務契約，未量測真實 oMLX。正式比較仍須另記模型權重修訂及引擎版本，不與既有 Ollama 測量混排。
