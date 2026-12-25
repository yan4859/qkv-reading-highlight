# QKV 閱讀重點標示

[English](README.md)

把書或文章丟進來，重要的片語加粗、不重要的變淡，方便略讀。

![同一段文字，標示前後](docs/images/before-after.png)

做法是讓開源語言模型在你自己的電腦上把文章讀一遍，看它的注意力落在哪裡：看到標題時會回頭找哪些片語、後面的文字一直回看哪些片語。過程中不生成文字，也不改寫，文件不會離開你的電腦。

**為什麼叫 QKV**：模型的注意力由每個 token 的三個向量算出來：查詢（Q）、鍵（K）、值（V）。預設的標示方法三個都用到：拿標題的 Q 去對內文的 K，得到「標題相關度」；拿後面句子的 Q 去對前面文字的 K，再乘上 V 的長度，得到「被回看量」。

- **能讀**：epub、Word（docx）、純文字、Markdown，或直接貼上文字
- **能得到**：瀏覽器裡的閱讀頁、標好重點的 epub、可以傳到手機的單一網頁
- **邊讀邊調**：加粗和淡化的比例、以詞／片語／句為單位，改了馬上變，不用重新處理
- **文件語言**：繁體中文、簡體中文；英文是實驗
- **介面語言**：繁體中文、英文

## 幫我們找出最好的方法

這是早期版本，**哪一種標示方法最好，我們還沒有定論**。程式裡放了好幾種，讀的時候可以隨時切換：

| 方法 | 把什麼當成重點 |
|---|---|
| 注意力法（預設） | 標題相關度和被回看量各半 |
| 只用標題相關度 | 模型讀到標題時，注意力落在哪裡 |
| 詞頻 | 在這一章常出現的詞。這種不需要語言模型，所以是其他方法至少要贏過的對照組 |
| 嵌入、對比困惑度 | 要另外算，處理前在「進階與實驗」勾選 |

標示的單位也可以換：片語、向量片語、句。

想公平比較，就打開任何一份文件，在設定裡按「盲比：哪一種好讀？」。同一段文字會用兩種標法並排，不寫哪邊是哪種，你選比較好讀的那個。比六組只要幾分鐘。最後按「到 GitHub 回報」，會開一張已經填好票數的[回報單](https://github.com/yan4859/qkv-reading-highlight/issues/new?template=method.yml)。

回報的內容只有票數、文件語言和模型名稱，沒有書名和內文，而且要你自己按送出才會送。預設的方法之後可能會照大家的回報調整。

## 使用前要知道

- 這是輔助略讀的工具，不保證每個重點都有加粗。
- **淡化可能蓋到會讓意思相反的字。** 我們在 17 本中文書上量過，單獨成一個單位的否定詞（「不」「沒有」等）有 43% 被淡化，全部片語平均是 30%。重要的句子請連淡字一起讀，或按 <kbd>H</kbd> 關掉標示。
- 所有設定都是用中文書調的。英文沿用同樣的設定，沒有校正過。
- 小說的效果比說明文差：粗體常落在人物和反覆出現的東西上，不是情節轉折。
- 不支援 PDF。有防拷（DRM）的書打不開。

## 安裝

需要 Python 3.12 以上、[uv](https://docs.astral.sh/uv/)，以及 macOS 或 Linux。

```bash
git clone https://github.com/yan4859/qkv-reading-highlight
cd qkv-reading-highlight
uv sync
uv run rhl serve
```

打開 <http://127.0.0.1:8862>。第一次使用要先選模型，畫面會寫清楚要下載多少，按了才開始。

| 模型 | 下載 | 記憶體 | 找到答案／誤淡化 | 授權 |
|---|---|---|---|---|
| Qwen2.5-3B-Instruct（預設） | 6.2 GB | 約 7 GB | 52%／3.9% | Qwen Research，**只能非商業使用** |
| Qwen2.5-1.5B-Instruct | 3.1 GB | 約 4 GB | 44%／6.6% | Apache-2.0 |
| Qwen3-0.6B | 1.5 GB | 約 2.5 GB | 46%／6.2% | Apache-2.0 |

「找到答案」「誤淡化」來自中文閱讀測驗 DRCD：拿題目當查詢，看答案有多少比例被加粗、多少比例被整個變淡。中文斷詞模型另外要 0.24 GB。下載完之後不需要網路。

### 要跑多久

| 硬體 | 模型 | 時間 |
|---|---|---|
| NVIDIA RTX 3060 Ti 8 GB | 3B | 22 萬字的書約 6 分鐘 |
| Apple M5 | 0.6B | 7,700 字的一章 16 秒 |
| 同一台 Mac，只用 CPU | 0.6B | 同一章 27 秒 |

只有 CPU 也能跑，但是很慢，建議先試一章。

## 怎麼用

1. 把檔案拖進網頁，或貼上文字並給一個標題。標題很重要，模型靠它判斷什麼是重點。
2. 選章節，按「開始處理」。網頁可以關掉，工作會繼續；處理好的章馬上就能讀。
3. 開始讀。右邊的設定一改，畫面立刻變。
4. 匯出 epub 或網頁，標示的位置和畫面上看到的一樣。原檔不會被改動。

### Mac App

執行 `macos/build.sh`，會在 `dist/` 做出一個 App，畫面和網頁相同。它可以從 Finder 打開 epub、用系統的視窗存檔、處理完發通知。需要 macOS 14 以上，以及這台電腦上裝好的本專案，或一個已經在跑的服務的網址。

App 沒有經過 Apple 公證。如果是下載來的（不是自己建置的），第一次打開會被系統擋下。請到「系統設定 → 隱私權與安全性」，往下捲，按「強制打開」。

### 命令列

```bash
uv run rhl mark 書.epub                        # 在旁邊產生「書.標示.html」
uv run rhl mark 書.epub --list                 # 只看認到哪些章
uv run rhl mark 書.epub --chapters 1,3-5
uv run rhl mark 筆記.txt --title "潮汐的原因"
uv run rhl epub 書.epub --level sentence --bold 8
```

## 設定

設定寫在資料資料夾的 `config.json`（macOS：`~/Library/Application Support/reading-highlight`；Linux：`~/.local/share/reading-highlight`），或 `~/.config/reading-highlight/config.json`。每一項都可以不寫。

```json
{
  "model": "Qwen/Qwen2.5-1.5B-Instruct",
  "local": { "device": "auto" },
  "shelf": { "target": "/你的/書/資料夾" },
  "server": { "port": 8862, "listen": "local" }
}
```

- `shelf.target`：一個資料夾，或「主機:資料夾」（用 ssh）。有設定才會出現「放上書櫃」的按鈕。
- `server.listen`：`local` 只有這台電腦連得到；`tailscale` 再加上你自己的 Tailscale 網路。程式沒有帳號密碼，不要把連接埠開到網際網路上。
- `backend`：設成 `ssh` 可以在另一台電腦跑模型，見 [docs/remote.md](docs/remote.md)。

## API

給外掛用，和網頁同一個連接埠。其他網站送來的請求會被擋掉，除非列在 `server.origins`。

```bash
curl -s http://127.0.0.1:8862/v1/mark -H 'Content-Type: application/json' \
  -d '{"title": "潮汐的原因", "text": "月球的引力拉住海水，所以一天有兩次漲潮。"}'
```

- `POST /v1/mark`：給 `title`、`text`，回傳每個片語的起訖位置、各種分數和標示級別（`bold`、`none`、`fade1`、`fade2`）。
- `POST /v1/answer`：給 `question`、`reasoning`、`answer`，只回傳回答部分的標示。
- `GET /v1/models`：已校正的模型。

位置以 Unicode 字為單位；JavaScript 請加 `"offsets": "utf16"`。加 `"html": true` 會附上做好的網頁。

## 原理

每個片語有兩個分數。「標題相關度」是標題對這個片語的注意力有多強，只看最會找答案的那幾個注意力頭；「被回看量」是後面的句子回頭看它多少。兩個分數各自在章內排名，再取平均。每一段裡最高的 10% 加粗，最低的 30% 分兩級變淡，最淡的字對比仍至少 4.5:1。細節、實驗和論文見 [docs/design.md](docs/design.md)。

## 授權

[MIT](LICENSE)。模型和相依套件各有自己的授權，見 [THIRD_PARTY.md](THIRD_PARTY.md)。
