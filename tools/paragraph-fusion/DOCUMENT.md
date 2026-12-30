# bestOCR 文件交換格式 v2

翻譯、索引、筆記及題庫讀取 **document.json**。從 [選頁範例](fixtures/document.example.json) 看原第 2、4、7 頁，亦可直接使用 [JSON Schema](document.schema.json) 和 [Swift 型別](../../Sources/BestOCRKit/Fusion/BestOCRDocument.swift)。

| 檔案 | 用途 |
|---|---|
| document.json | UTF-8 結構化正文。每個輸出段落可獨立定位，公式與表格另有可直接讀取的資料。 |
| transcript.md | 由同一組區塊組成的閱讀稿。保留原頁註解、空白、公式分隔符及 HTML 或 Markdown 表格。 |
| fusion.json | 來源與決策紀錄。包含原生行框、替代讀法、排除內容及逐頁引擎資訊，只在需要查證時讀取。 |

三份檔案均可能包含原文，應在本機以相同權限保管。標記與掃描文字都是不受信任的輸入，顯示時請使用安全的文字或標記渲染器。若掃描頁缺少有效轉錄，不產生標準文件和閱讀稿。

## 唯一解讀規則

程式只讀取 document.json 的結構。transcript.md 是供人閱讀的衍生檔，掃描文字本身也可能出現頁碼註解、空行、貨幣符號或表格字元。禁止由 Markdown 反推頁界、段界或公式。fusion.json 是來源證據，核對失敗時停止匯入，不能自行挑選較可信的欄位。

* 文件必須是單一 UTF-8 JSON 物件，無 BOM，結尾恰好一個 LF。各層物件鍵按 ASCII 升冪排列，禁止重複鍵、額外欄位、分隔空白及多餘的 null。數字限 0 到 9007199254740991 的十進位整數，不接受負零、小數或指數。
* 字串按原始 Unicode 純量保留，不正規化。雙引號、反斜線寫為 \"、\\，控制字元優先使用 \b、\t、\n、\f、\r，其餘 U+0000 至 U+001F 使用小寫 \u00xx。其他字元直接寫入 UTF-8，包含斜線。孤立代理碼無效。
* [wire.py](wire.py) 的 decode 以原始位元組檢查唯一編碼、Schema 和跨欄位約束。不得先交給一般 JSON 解碼器重新儲存，否則重複鍵等錯誤會消失。Swift 以 BestOCRDocument.read(_:against:) 連同已核對的工作程式回應讀取。
* issues 與 review_reasons 採不重複、升冪排列的小寫 ASCII 代碼。當且僅當頁面有 issues 或任一區塊有 review_reasons 時，review 為 true。合法的待複核文件可交付，欄位互相矛盾的文件必須拒收。

## 讀取順序與定位

1. 確認 format 為 bestocr.document 且 version 為整數 2。文件格式與融合工作程式協定分開版本管理。欄位集合封閉，遇未知版本停止處理。JSON Schema 採 Draft 2020-12。
2. pages 僅包含實際選取的頁，原始頁碼 page 從 1 起算，嚴格遞增。pdf_page_count 是原始 PDF 總頁數。舊紀錄未保存時為 null。要確認全件，應核對頁碼恰好為 1 到總頁數。
3. 每頁保留實際 route、是否需複核的 review、頁級 issues 及閱讀順序已確定的 blocks。即使 issues 為空，也可能因個別段落衝突而需要複核。排除的 OCR 只在 issues 記 excluded_ocr，替代文字留在稽核檔。
4. 區塊 id 以原頁碼及頁內閱讀順序編號，例如 p4-b3。相同輸入與分段下，單獨選取第 4 頁不會改號。跨文件或重新分段後應搭配文件版本識別，不把編號當作永久識別碼。
5. 由原頁碼尋找 fusion.json 的對應頁，再以從零起算的 item_index 讀取 items。每頁第一筆為 0，後續索引只能加一或沿用前一筆。只有種類、來源與複核原因相同的相鄰文字段落可共用一筆對齊證據。source 保留原始來源類別，review_reasons 包含回退原因、word_conflict 或 order_repaired 等訊號。共用證據的段落會一併標記。
6. output_range 使用頁內最終正文的 Unicode 碼位，從零起算，右端不含。Swift 以 unicodeScalars 計數。將 blocks 的 text 以兩個 LF 相接，就能還原該頁正文。Markdown 每頁先寫入原有頁碼註解與兩個 LF，各頁以兩個 LF 分隔，末尾再加一個 LF。

## 區塊內容

| kind | markup | 讀取方式 |
|---|---|---|
| heading、paragraph | plain、inline_latex | 只解讀 inline_math 明示的行內公式，其他字元皆是原文。標題層級不另推定。 |
| math | latex | text 保存完整展示式，latex 是移除外層分隔符與首尾空白的內容。 |
| table | markdown、html | text 保留核對過的標記，cells 是列優先的二維字串陣列，首列保留表頭。空格、前導零與數字都不轉型。 |
| math、table | plain | 只能引用原文。沒有經核對的 latex 或 cells，須回原頁查證。 |
| scan | verbatim | 整頁轉錄保留成一個區塊，完整保存換行，不推測段落和公式。 |

inline_math 只出現在 inline_latex。每一對 [start,end) 相對於該區塊 text，以 Unicode 純量從零起算，包含公式兩側分隔符，依序排列、非空、不可重疊。下例只有第二個 $x$ 是公式，第一個逐字保留。

~~~json
{"id":"p4-b1","inline_math":[[6,9]],"item_index":0,"kind":"paragraph","markup":"inline_latex","output_range":[0,9],"review_reasons":[],"source":"native_words_ocr_layout","text":"$x$ 與 $x$"}
~~~

展示式只接受成對的 $$ 或 \[ 與 \]，行內公式只接受成對的 $ 或 \( 與 \)。latex 必須等於從 text 提取的公式內容，cells 必須等於 [table_rows](structures.py) 對 text 解析出的矩形表格。若表格寫 15 而 cells 記 150，整份拒收，不以其中一方覆蓋另一方。

source 可為 native、native_words_ocr_layout、ocr_structure、native_verified_structure、native_fallback 或 ocr_page。native_verified_structure 的標記由原生幾何產生，純文字 OCR 只提供核對依據。source 不表示準確率。

## 在本機轉換與驗證

~~~bash
python run.py fixtures/paper.pdf fixtures/input.json --out demo
python document.py --validate demo/document.json
python document.py demo/fusion.json --check demo/document.json --markdown demo/transcript.md
~~~

--validate 只驗證文件本身。--check 另依稽核資料重建文件並逐位元組比較，搭配 --markdown 可再核對閱讀稿。失敗時回傳非零狀態。只做型別解碼或 Schema 檢查無法確認閱讀順序、區間及來源一致。這些檢查也不能證明辨識內容與 PDF 字形完全一致。

v1 的 document.json 缺少明確的行內公式範圍，不可直接改版號。舊版完整的融合紀錄可用下列指令匯出到新檔，無須 PDF 或重新辨識。若舊版沒有保存標題資訊，文字保留為一般段落。

~~~bash
python document.py fusion.json > converted-document.json
~~~

評測的每組輸出另加引擎前綴，例如 tesseract-document.json、tesseract.md、tesseract-fusion.json。規劃階段的 plan.json 不含正文，不能轉換。
