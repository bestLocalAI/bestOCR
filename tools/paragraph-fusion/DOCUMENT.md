# bestOCR 文件交換格式 v1

翻譯、索引、筆記及題庫讀取 **document.json**。從 [選頁範例](fixtures/document.example.json) 看原第 2、4、7 頁，亦可直接使用 [JSON Schema](document.schema.json) 和 [Swift 型別](../../Sources/BestOCRKit/Fusion/BestOCRDocument.swift)。

| 檔案 | 用途 |
|---|---|
| document.json | UTF-8 結構化正文。每個輸出段落可獨立定位，公式與表格另有可直接讀取的資料。 |
| transcript.md | 由同一組區塊組成的閱讀稿。保留原頁註解、空白、公式分隔符及 HTML 或 Markdown 表格。 |
| fusion.json | 來源與決策紀錄。包含原生行框、替代讀法、排除內容及逐頁引擎資訊，只在需要查證時讀取。 |

三份檔案均可能包含原文，應在本機以相同權限保管。標記與掃描文字都是不受信任的輸入，顯示時請使用安全的文字或標記渲染器。若掃描頁缺少有效轉錄，不產生標準文件和閱讀稿。

## 讀取順序與定位

1. 確認 format 為 bestocr.document 且 version 為整數 1。文件格式與融合工作程式協定分開版本管理。欄位集合封閉，遇未知版本停止處理。JSON Schema 採 Draft 2020-12。
2. pages 僅包含實際選取的頁，原始頁碼 page 從 1 起算，嚴格遞增。pdf_page_count 是原始 PDF 總頁數。舊紀錄未保存時為 null。要確認全件，應核對頁碼恰好為 1 到總頁數。
3. 每頁保留實際 route、是否需複核的 review、頁級 issues 及閱讀順序已確定的 blocks。即使 issues 為空，也可能因個別段落衝突而需要複核。排除的 OCR 只在 issues 記 excluded_ocr，替代文字留在稽核檔。
4. 區塊 id 以原頁碼及頁內閱讀順序編號，例如 p4-b3。相同輸入與分段下，單獨選取第 4 頁不會改號。跨文件或重新分段後應搭配文件版本識別，不把編號當作永久識別碼。
5. 由原頁碼尋找 fusion.json 的對應頁，再以從零起算的 item_index 讀取 items。多個段落可共用一筆對齊證據。source 保留原始來源類別，review_reasons 包含回退原因、word_conflict 或 order_repaired 等訊號。共用證據的段落會一併標記。
6. output_range 使用頁內最終正文的 Unicode 碼位，從零起算，右端不含。Swift 以 unicodeScalars 計數。將 blocks 的 text 以兩個 LF 相接，就能還原該頁正文。Markdown 每頁先寫入原有頁碼註解與兩個 LF，各頁以兩個 LF 分隔，末尾再加一個 LF。

## 區塊內容

| kind | markup | 讀取方式 |
|---|---|---|
| heading、paragraph | plain、markdown | 讀取 text。已核對的行內公式保留原有分隔符，標題層級不另推定。 |
| math | latex | text 保存完整展示式，latex 是移除外層分隔符與首尾空白的內容。 |
| table | markdown、html | text 保留核對過的標記，cells 是列優先的二維字串陣列，首列保留表頭。空格、前導零與數字都不轉型。 |
| math、table | plain | 只能引用原文。沒有經核對的 latex 或 cells，須回原頁查證。 |
| scan | verbatim | 整頁轉錄保留成一個區塊，完整保存換行，不推測段落和公式。 |

source 可為 native、native_words_ocr_layout、ocr_structure、native_verified_structure、native_fallback 或 ocr_page。native_verified_structure 的標記由原生幾何產生，純文字 OCR 只提供核對依據。source 不表示準確率。

## 在本機轉換與驗證

~~~bash
python run.py fixtures/paper.pdf fixtures/input.json --out demo
python document.py demo/fusion.json --check demo/document.json --markdown demo/transcript.md
~~~

核對包含 JSON Schema、依稽核資料重建文件及逐位元組比較 Markdown。失敗時回傳非零狀態。只做型別解碼或 Schema 檢查無法確認閱讀順序、區間及來源一致。這些檢查也不能證明辨識內容與 PDF 字形完全一致。

舊版完整的融合紀錄可用下列指令匯出到新檔，無須 PDF 或重新辨識。若舊版沒有保存標題資訊，文字保留為一般段落。

~~~bash
python document.py fusion.json > converted-document.json
~~~

評測的每組輸出另加引擎前綴，例如 tesseract-document.json、tesseract.md、tesseract-fusion.json。規劃階段的 plan.json 不含正文，不能轉換。
