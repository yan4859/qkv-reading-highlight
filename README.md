# QKV Reading Highlight

[繁體中文](README.zh-Hant.md)

Drop in a book or article. Key phrases turn bold, minor ones fade, and you can skim it.

![The same passage before and after highlighting](docs/images/before-after.png)

An open-source language model reads the text on your own computer. The app looks at where the model's attention goes: which phrases it returns to when it sees the title, and which ones later text keeps looking back at. No text is generated, nothing is rewritten, and your documents stay on your machine.

**Why “QKV”:** attention is built from three vectors per token: query (Q), key (K) and value (V). The default method uses all three. Matching the title's Q against the text's K gives title relevance. Matching the Q of later sentences against the K of earlier text, then weighting by the length of V, gives look-back.

- **Reads** EPUB, Word (DOCX), plain text, Markdown, or pasted text
- **Gives you** a reading page in the browser, a highlighted copy of your EPUB, or a single web page you can send to your phone
- **Adjusts as you read**: how much to bold or fade, by word, phrase or sentence, with no reprocessing
- **Works in** Traditional and Simplified Chinese. English is experimental.
- **Interface** in English and Traditional Chinese

## Help us find the best method

This is an early version, and **we haven't settled which highlighting method works best**. The app includes several, and you can switch between them while you read:

| Method | What it treats as important |
|---|---|
| Attention (default) | An even mix of title relevance and how often later text looks back |
| Title relevance only | What the model attends to when it reads the title |
| Word frequency | Words that appear often in the chapter. No language model needed for this one, so it's the one to beat |
| Embeddings, contrastive perplexity | Optional extras. Turn them on under **Advanced and experimental** before processing |

You can also mark by phrase, by “vector phrase” or by sentence.

To compare them fairly, open any document and press **Blind test: which reads better?** in the Settings panel. You see one passage marked two ways, without being told which is which, and pick the better one. Six comparisons take a few minutes. **Report on GitHub** then opens a [form](https://github.com/yan4859/qkv-reading-highlight/issues/new?template=method.yml) with your votes filled in.

The report contains vote counts, the document language and the model name. It has no titles or text from your documents, and nothing is sent until you submit the form yourself. The default method may change based on what people report.

## Before you rely on it

- It's a skimming aid. It doesn't guarantee that every important phrase is bold.
- **Fading can hit words that flip the meaning.** In our tests on 17 Chinese books, 43% of standalone negations such as “not” were faded, compared with 30% of all phrases. If a sentence matters, read the faded words too, or press <kbd>H</kbd> to turn highlighting off.
- Everything was tuned on Chinese books. English uses the same settings and hasn't been calibrated.
- Fiction works less well than nonfiction. Bold tends to land on characters and recurring objects, not plot turns.
- PDF isn't supported. Copy-protected (DRM) books can't be opened.

## Install

You need Python 3.12 or later, [uv](https://docs.astral.sh/uv/), and macOS or Linux.

```bash
git clone https://github.com/yan4859/qkv-reading-highlight
cd qkv-reading-highlight
uv sync
uv run rhl serve
```

Open <http://127.0.0.1:8862>. The first time, you choose a model. The page shows how much will be downloaded before anything starts.

| Model | Download | Memory | Answers found / wrongly faded | License |
|---|---|---|---|---|
| Qwen2.5-3B-Instruct (default) | 6.2 GB | about 7 GB | 52% / 3.9% | Qwen Research, **non-commercial** |
| Qwen2.5-1.5B-Instruct | 3.1 GB | about 4 GB | 44% / 6.6% | Apache-2.0 |
| Qwen3-0.6B | 1.5 GB | about 2.5 GB | 46% / 6.2% | Apache-2.0 |

“Answers found” and “wrongly faded” come from DRCD, a Chinese reading-comprehension test. With the question as the query, they show how often the answer was bold and how often it was faded. The parser for Chinese adds another 0.24 GB. After the download, everything works offline.

### How fast is it?

| Hardware | Model | Time |
|---|---|---|
| NVIDIA RTX 3060 Ti, 8 GB | 3B | a 220,000-character book in about 6 minutes |
| Apple M5 | 0.6B | a 7,700-character chapter in 16 seconds |
| The same Mac, CPU only | 0.6B | the same chapter in 27 seconds |

CPU-only works but is slow. Start with one chapter.

## Use it

1. Drop a file on the page, or paste text and give it a title. The title matters: it's how the model decides what's important.
2. Choose chapters and press **Start processing**. You can close the page; work continues, and finished chapters can be read right away.
3. Read. The panel on the right changes everything instantly.
4. Export an EPUB or a web page. The marks match what you see on screen. Your original file is never changed.

### Mac app

`macos/build.sh` builds an app in `dist/` that wraps the same pages. It opens EPUBs from Finder, saves with the system dialog, and notifies you when a book is done. It needs macOS 14 or later and either a local install of this project or the address of a server you already run.

The app isn't notarized by Apple. If you download it instead of building it, macOS blocks the first launch. Open **System Settings → Privacy & Security**, scroll down, and choose **Open Anyway**.

### Command line

```bash
uv run rhl mark book.epub                      # writes book.highlighted.html next to it
uv run rhl mark book.epub --list               # show the chapters it found
uv run rhl mark book.epub --chapters 1,3-5
uv run rhl mark notes.txt --title "Why tides happen"
uv run rhl epub book.epub --level sentence --bold 8
```

## Configure

Settings live in `config.json` in the data folder (`~/Library/Application Support/reading-highlight` on macOS, `~/.local/share/reading-highlight` on Linux) or in `~/.config/reading-highlight/config.json`. Every key is optional.

```json
{
  "model": "Qwen/Qwen2.5-1.5B-Instruct",
  "local": { "device": "auto" },
  "shelf": { "target": "/path/to/your/books" },
  "server": { "port": 8862, "listen": "local" }
}
```

- `shelf.target`: a folder, or `host:folder` over ssh. When it's set, an **Add to bookshelf** button appears.
- `server.listen`: `local` accepts connections from this computer only. `tailscale` also accepts your own Tailscale network. There are no accounts or passwords, so don't expose the port to the internet.
- `backend`: set it to `ssh` to run the model on another computer. See [docs/remote.md](docs/remote.md).

## API

For plugins, on the same port. Requests from other websites are refused unless you list them in `server.origins`.

```bash
curl -s http://127.0.0.1:8862/v1/mark -H 'Content-Type: application/json' \
  -d '{"title": "潮汐的原因", "text": "月球的引力拉住海水，所以一天有兩次漲潮。"}'
```

- `POST /v1/mark` takes `title` and `text`, and returns each phrase with its start, end, scores and level (`bold`, `none`, `fade1`, `fade2`).
- `POST /v1/answer` takes `question`, `reasoning` and `answer`, and returns marks for the answer only.
- `GET /v1/models` lists the calibrated models.

Offsets count Unicode characters. Add `"offsets": "utf16"` for JavaScript, and `"html": true` for a ready-made page.

## How it works

Each phrase gets two scores. *Title relevance* is how strongly the title attends to the phrase, using the attention heads that did best at finding answers. *Looked back at* is how much later sentences attend to it. The two are ranked within the chapter and averaged. Then, in each paragraph, the top 10% turn bold and the bottom 30% fade in two steps. Faded text always keeps at least 4.5:1 contrast. [docs/design.md](docs/design.md) has the details, the experiments and the papers.

## License

[MIT](LICENSE). Models and dependencies have their own licenses; see [THIRD_PARTY.md](THIRD_PARTY.md).
