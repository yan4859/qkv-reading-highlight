# 設計筆記 · Design notes

程式註解裡的「定義 2-6」這類編號，指的是下面這些決定。
*Comments in the code refer to these numbered decisions. English summaries follow each group.*

## 分數

| 編號 | 決定 |
|---|---|
| 2-3 | **片語**：Stanza 斷詞後，虛詞（的、了、著、句末助詞）黏到前一個詞；數詞、量詞、複合名詞、形容詞和被修飾的詞合併；最多 8 個字；標點自成一個單位；不跨句 |
| 2-4、4-4 | **被回看量**：後面不同句的字對這個字的注意力總和 × V 向量的長度 ÷ 後面的字數。開頭 4 個 token、標點、換行不算（它們會吸走大量注意力） |
| 2-5 | **預設合成**：標題相關度和被回看量各自換成章內百分位，各半平均 |
| 4-3 | **標題相關度的查詢**：每一段用自己的標題路徑「書名 › 章名 › 小節名」，減掉空查詢「N/A」的注意力 |
| 7-4 | 太長的章照小標題切成幾組，各跑一次；百分位仍在整章內一起排 |
| 7-5 | 沒有標題的文件用書名當查詢，所以貼上的文字一定要給標題 |
| 10-3 | **向量片語**：詞當最小單位，相鄰兩個詞要不要併，看交界處前後 token 在第 2 層和最後一層的向量差 |

*Scores: title relevance (attention from the heading path to the text, minus an empty query, using selected heads) and look-back (attention received from later sentences, weighted by value norm). Each becomes a percentile within the chapter; the default is their average. Phrases come from dependency parsing; “vector phrases” merge neighbouring words by how close their hidden states are.*

### 英文（實驗） · English (experimental)

單字不切開（doesn't、well-known 算一個）。片語：名詞連同冠詞、形容詞、複合名詞；介系詞、助動詞、not、and 黏到後面所屬的詞；最多 6 個單字、4 個實詞。沒有用英文資料校正過。

*Words are never split. A phrase is a noun with its determiners and modifiers, with prepositions, auxiliaries, “not” and conjunctions attached to the word they belong to, up to 6 words. Keeping “not” with its verb also means negations aren't faded alone. None of this has been calibrated on English data.*

## 標示

| 編號 | 決定 |
|---|---|
| 2-6 | 每段最高 10% 加粗（至少 1 個、最多 20%），最低 15% 淡 2、再上去 15% 淡 1 |
| 19 | 淡化的字對背景至少 4.5:1（WCAG AA） |
| 5-2 | 可以限制每句最多幾個粗體，預設不限 |
| 13-6 | 短段合併：詩（一行一段）和對話會變成行行都粗，把連續短段湊到 N 個單位再算比例，預設關 |
| 6-6 | 註腳和參考書目照常顯示，但不給模型讀、不標示 |
| 8-1～8-3 | epub 是原書的複本，只在片語外面包 `<span>`；淡化用透明度，才會跟著閱讀器的字色和深色模式；寫完讀回來，字必須和原書一字不差 |

*Marks: per paragraph, top 10% bold and bottom 30% faded in two steps, never below 4.5:1 contrast. EPUB export wraps spans in a copy of the book and verifies that the text is unchanged.*

## 介面

| 編號 | 決定 |
|---|---|
| 2-9 | 本機 API 三個端點：標文件、標 agent 的回答、列出模型 |
| 2-10 | 標回答時沒給推理過程，結果標「近似」（`approximate`） |
| 7-7、9-1 | 閱讀頁有標示開關和閱讀計時，用來比較開和關哪個讀得快；紀錄只存在瀏覽器 |
| 7-8 | 分數另外存一份，同樣的輸入不重算 |

## 離線篩選（DRCD）

拿 DRCD 的問題當查詢，看答案片段被加粗、被整個淡化的比例。挑注意力頭用訓練集 1,000 題，篩選用測試集 3,493 題，兩者不重疊。及格：加粗至少 20%、誤淡化不超過 15%，且都要贏過詞頻、標題字比對、嵌入三個基準。

| 模型 | 答案被加粗 | 答案被淡化 | 及格 |
|---|---|---|---|
| Qwen2.5-3B | 52% | 3.9% | 是 |
| Qwen2.5-1.5B | 44% | 6.6% | 是 |
| Qwen3-0.6B | 46% | 6.2% | 是 |
| Qwen2.5-0.5B | 39% | 12.4% | 否，輸給基準 |

DRCD 只考「找不找得到答案」，不等於略讀的效果。我們沒有做過正式的閱讀實驗。

*Screening: using DRCD questions as queries, we measure how often the answer span is bold or faded. This tests answer finding, not skimming. We haven't run a formal reading study.*

## 參考文獻 · References

- Chen et al. 2024, *Attention in Large Language Models Yields Efficient Zero-Shot Re-Rankers* (ICR)
- Zhang et al. 2025, *Query-Focused Retrieval Heads* (QRHead)
- Zhang et al. 2023, *H2O: Heavy-Hitter Oracle*
- Xiao et al. 2023, *Efficient Streaming Language Models with Attention Sinks*
- Jiang et al. 2024, *LongLLMLingua*
- Gu et al. 2024, *An AI-Resilient Text Rendering Technique for Reading and Skimming Documents* (GP-TSM)
- Shao et al. 2018, *DRCD: a Chinese Machine Reading Comprehension Dataset*
