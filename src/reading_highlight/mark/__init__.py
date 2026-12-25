"""處理文件程式（定義 6-1～6-6、7-1～7-8）：丟一份文件進去，吐出標好重點的網頁或 epub。

- units：文件 → 一章一章
- lang：語言偵測、簡轉繁（只給分析用）
- strategies、providers：標示策略的登記表，和每種訊號怎麼算
- worker：斷詞、跑模型、算分數（不存 Q／K／V）；可以在本機，也可以在別台
- engine：把工作交給 worker（本機子行程或 ssh）
- levels、labels：分數對齊到詞、片語、句，轉成章內百分位，再定標示級別
- render、epub_out：產生網頁、epub
- pipeline：命令列把上面串起來
"""

MARK_SCHEMA = 2   # 2：加向量片語（10-3）。 結果格式或算法改了就加一，舊的快取不再沿用
