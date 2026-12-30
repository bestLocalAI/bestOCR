## Why

同一頁的 PDF 文字層常保有正確用字，卻將雙欄交錯排列或拆散分數。OCR 可能恢復段落和公式，也可能調換欄序或誤讀數值。逐行表決會重複輸出這些片段。

## What Changes

以原頁碼分診，將文字層的座標、用字與本機 OCR 的段落及結構對齊。只有在欄位與原文能相互核對時才移動 OCR 區塊。公式比對保留上下標和分數的作用範圍。無法確認時保留原段，將衝突與來源記入稽核檔。用合成 PDF 和獨立指定的轉錄真值回歸測試。

## Non-Goals

維持選用式入口。沿用既有正式引擎路由、consensus 和評測資料庫。此變更不切換 #80 或 #82 的正式設定，不下載模型、不呼叫雲端，也不使用機密文件。

## Capabilities

### New Capabilities

- paragraph-fusion

### Modified Capabilities

(none)

## Impact

- Sources/BestOCRKit/Fusion/ParagraphFusionBridge.swift
- Sources/bestocr-fuse/ParagraphFusionCLI.swift
- Tests/BestOCRKitTests/ParagraphFusionBridgeTests.swift
- tools/paragraph-fusion/
- plugins/bestocr/skills/ocr/SKILL.md
- Package.swift
