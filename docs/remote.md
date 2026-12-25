# Running the model on another computer

Use this when the computer you read on is slow and another one has a good graphics card. There are two ways.

## Option 1: run the whole app there (simpler)

Install the project on the other computer and set, in its `config.json`:

```json
{ "server": { "listen": "tailscale", "hosts": ["my-gpu-box"] } }
```

Then open `http://my-gpu-box:8862` from any of your devices. `hosts` lists the names you type in the browser. Requests to any other name are refused, which protects you from websites that try to reach local services. On Linux, `deploy/install-service.sh HOST` sets it up to start at boot.

## Option 2: keep the app here, send only the model work

In `config.json` on this computer:

```json
{ "backend": "ssh",
  "ssh": { "host": "my-gpu-box", "repo": "reading-highlight", "jobs": "reading-highlight-data/jobs" } }
```

- `host` is a name from your ssh config. Key-based login must already work.
- `repo` and `jobs` are folders on the other computer, relative to its home folder.
- `deploy/sync.sh my-gpu-box` copies the program there and sets up its Python environment. The app runs this by itself when versions differ, unless you set `"sync": false`.
- Download the models on that computer: `uv run rhl download Qwen/Qwen2.5-3B-Instruct stanza:zh-hant`.

If the connection drops, the work continues on the other side and the app picks it up again.

## If the card is shared

`local.runner` (or `ssh.runner`) puts a command in front of the model process, for example a job queue. `{label}` becomes the job's name.

```json
{ "local": { "runner": ["my-queue", "--name", "{label}", "--"], "max_group_tokens": 20000 } }
```

`max_group_tokens` fixes how long chapters are split. Set it if jobs may land on cards with different amounts of memory; otherwise the same chapter could be split differently each time.
