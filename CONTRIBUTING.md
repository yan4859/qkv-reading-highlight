# Contributing

Issues and pull requests are welcome in English or Chinese.

## The most useful thing you can do

Tell us which highlighting method reads better. Run the blind test on the reading page and [report your votes](https://github.com/yan4859/qkv-reading-highlight/issues/new?template=method.yml). `scripts/tally_reports.py` adds up everyone's reports, counting only the latest one from each person per language and model.

## Set up

```bash
uv sync --group dev
uv run pytest          # one process
scripts/test.sh        # all test files in parallel
```

The tests don't download models. They use a small stand-in for the model that follows the same file protocol. Browser tests run when Chrome or Chromium is installed and are skipped otherwise.

## Things to know

- **Interface text** lives in `src/reading_highlight/i18n/strings.json`, with both languages side by side. Write each language naturally; don't translate word for word. A test checks that no key is missing.
- **Highlighting rules exist twice**: `mark/labels.py` for EPUB export and `mark/page.js` for the page. Change both. A browser test compares them across 192 combinations of settings.
- **A new method** needs an entry in `mark/strategies.py` and, if it uses a new score, a provider in `mark/providers.py`. A method's only output is one number per character.
- **Don't add books or other copyrighted text** to tests or issues. `tests/books.py` has short texts written for this project.

Code comments are in Traditional Chinese. English comments are fine in new code.
