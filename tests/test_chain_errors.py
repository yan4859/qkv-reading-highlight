"""操作鏈：錯誤（工作單第 14、17～19 條）。每一種都要有看得懂的訊息，服務不能當掉。"""
from __future__ import annotations

import io
import json
import zipfile

import pytest
from books import CHAPTERS, make_docx, make_epub, xhtml
from server import Live


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    d = tmp_path_factory.mktemp("err")
    s = Live(d / "data", {"server": {"max_upload_mb": 2, "hosts": ["my-box"], "origins": ["https://reader.example"]}})
    yield s
    s.stop()


def zipped(**files) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in files.items():
            z.writestr(k.replace("__", "/"), v)
    return b.getvalue()


def test_14_unreadable_files(live, tmp_path):
    good = make_epub(tmp_path / "good.epub").read_bytes()
    enc = '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><enc:EncryptedData xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptionMethod Algorithm="%s"/></enc:EncryptedData></encryption>'
    pics = make_epub(tmp_path / "pics.epub", bodies=['<div><img src="a.jpg" alt=""/></div>'], toc=False).read_bytes()
    drm = make_epub(tmp_path / "drm.epub", extra={"META-INF/encryption.xml": enc % "http://www.w3.org/2001/04/xmlenc#aes128-cbc"}).read_bytes()
    cases = {
        "a.pdf": (b"%PDF-1.7\n...", "pdf"), "a.png": (b"\x89PNG\r\n\x1a\n" + b"0" * 50, "image"), "b.jpg": (b"\xff\xd8\xff\xe0" + b"0" * 50, "image"),
        "a.zip": (zipped(**{"a.txt": "x"}), "archive"), "a.7z": (b"7z\xbc\xaf\x27\x1c" + b"0" * 50, "archive"), "a.gz": (b"\x1f\x8b\x08" + b"0" * 50, "archive"),
        "a.doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 50, "old_office"), "a.xlsx": (zipped(xl__workbook="x"), "other_office"),
        "a.rtf": (b"{\\rtf1 hello}", "rtf"), "a.html": (b"<!DOCTYPE html><html><p>x</p></html>", "html_file"), "a.mobi": (b"0" * 60 + b"BOOKMOBI" + b"0" * 50, "kindle"),
        "cut.epub": (good[: len(good) // 2], "bad_epub"), "junk.epub": (b"not a zip at all", "bad_epub"), "drm.epub": (drm, "drm"), "pics.epub": (pics, "no_text"),
        "empty.txt": (b"", "empty_file"), "blank.txt": (b"\n \n\t\n", "empty_text"), "bin.txt": (bytes(range(256)) * 20, "binary"),
        "fake.epub": (b"%PDF-1.4 renamed", "pdf"), "cut.docx": (make_docx(tmp_path / "x.docx").read_bytes()[:200], "bad_docx"),
        "broken.docx": (zipped(word__document_xml="x").replace(b"document_xml", b"document.xml"), "bad_docx"),
        "noopf.epub": (zipped(**{"META-INF/container.xml": "<container/>"}), "bad_epub"),
    }
    seen = set()
    for name, (data, code) in cases.items():
        (tmp_path / name).write_bytes(data)
        e = live.upload(tmp_path / name, ok=False)
        assert e["code"] == code, (name, e)
        assert "err." not in e["message"] and "{" not in e["message"] and len(e["message"]) > 8, e
        seen.add(e["message"])
    assert len(live.state()["docs"]) == 0 and not list((live.data / "incoming").glob("*"))
    # 改錯副檔名但內容是好的：照樣讀得到；字型混淆不是防拷
    assert live.upload(tmp_path / "good.epub", "其實是epub.txt")["format"] == "epub"
    font = make_epub(tmp_path / "font.epub", title="字型", extra={"META-INF/encryption.xml": enc % "http://www.idpf.org/2008/embedding"})
    assert live.upload(font)["title"] == "字型"


def test_18_strange_names_sizes_and_markup(live, tmp_path):
    p = make_epub(tmp_path / "s.epub", [("<script>alert(1)</script>", ["<b>粗體</b> & <script>document.title='pwned'</script> 這些字要照原樣顯示，海水每天漲落兩次。</script><!--"])],
                  title="</script><script>alert(2)</script>")
    names = ["../../etc/passwd.epub", "有 空格 和「引號」\"'.epub", "ＦＵＬＬ　全形.epub", "長" * 300 + ".epub", "..", "", "a\nb\0c.epub", "C:\\書\\檔.epub", "%2e%2e%2fx.epub"]
    before = {x for x in tmp_path.rglob("*")}
    for i, n in enumerate(names):
        q = make_epub(tmp_path / f"n{i}.epub", title=f"名字{i}")
        doc = live.upload(q, n)
        live.run(doc["id"], [1])
        r, h, data = live.export(doc["id"], format="epub", versions=["standard"])
        assert zipfile.is_zipfile(io.BytesIO(data)) and "/" not in r["name"] and "\n" not in h["Content-Disposition"]
        assert len(r["name"].encode()) < 255
        assert (live.data / "library" / doc["id"] / "source.epub").exists()
    assert not any("passwd" in str(x) for x in {x for x in tmp_path.rglob("*")} - before)
    doc = live.upload(p)
    live.run(doc["id"])
    st, _, out = live.raw("GET", f"/read/{doc['id']}")
    html = out.decode()
    assert html.count("<script") == 2 and html.count("</script>") == 2 and "<!--" not in html.split("<body>")[1].split("window.RHL_I18N")[0]
    assert "<script>document.title='pwned'</script>" in live.page(doc["id"])["units"][0]["blocks"][1][2]
    # 太大
    (tmp_path / "big.txt").write_bytes("海水漲落。".encode() * 200_000)
    e = live.upload(tmp_path / "big.txt", ok=False)
    assert e["code"] == "too_big" and "2 MB" in e["message"]


def test_19_other_websites_are_blocked(live, tmp_path):
    doc = live.upload(make_epub(tmp_path / "o.epub", title="擋"))
    post = lambda h, path=f"/api/docs/{doc['id']}": live.raw("POST", path, b"{}", {"Content-Type": "text/plain", **h})
    H = f"127.0.0.1:{live.port}"
    for h in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}, {"Origin": f"http://localhost:{live.port + 1}"}):
        st, hd, out = post(h)
        assert st == 403 and json.loads(out)["error"]["code"] == "bad_origin" and "Access-Control-Allow-Origin" not in hd, h
    assert live.raw("DELETE", f"/api/docs/{doc['id']}", headers={"Origin": "https://evil.example"})[0] == 403
    assert live.raw("POST", "/v1/mark", b'{"title":"a","text":"b"}', {"Origin": "https://evil.example"})[0] == 403
    # DNS 改指到本機的網域：讀也不行
    for host in ("evil.example", f"evil.example:{live.port}", ""):
        assert live.raw("GET", "/api/state", headers={"Host": host})[0] == 403
    for host in (H, f"localhost:{live.port}", "my-box:8862", "10.1.2.3:8862"):
        assert live.raw("GET", "/api/health", headers={"Host": host})[0] == 200
    assert post({"Origin": f"http://{H}"})[0] == 200 and post({"Sec-Fetch-Site": "same-origin"})[0] == 200
    # 設定裡允許的網站可以，而且瀏覽器讀得到回應
    st, hd, _ = live.raw("GET", "/v1/models", headers={"Origin": "https://reader.example"})
    assert st == 200 and hd["Access-Control-Allow-Origin"] == "https://reader.example"
    assert live.raw("OPTIONS", "/v1/mark", headers={"Origin": "https://reader.example"})[0] == 204
    assert live.raw("OPTIONS", "/v1/mark", headers={"Origin": "https://evil.example"})[0] == 403
    st, hd, _ = live.raw("GET", "/")
    assert hd["X-Frame-Options"] == "DENY" and "frame-ancestors 'none'" in hd["Content-Security-Policy"]
    # 讀不到別的檔案
    for path in ("/static/../http.py", "/static/..%2fhttp.py", f"/api/docs/{doc['id']}/files/..%2fdoc.json", f"/api/docs/{doc['id']}/files/source.epub", "/api/docs/..%2f..", "/nope"):
        assert live.raw("GET", path)[0] in (403, 404), path


def test_19_malformed_requests(live):
    bad = [("POST", "/api/text", b"{", {}), ("POST", "/api/text", b"[1]", {}), ("POST", "/api/text", b"\xff\xfe", {}), ("POST", "/api/docs/zz", b"{}", {}),
           ("POST", "/api/docs", b"", {"Transfer-Encoding": "chunked"}), ("PUT", "/api/docs", b"", {}), ("POST", "/api/jobs/nope/cancel", b"{}", {}),
           ("POST", "/api/text", b"x" * (5 * 2**20), {})]
    for m, p, b, h in bad:
        try:
            st = live.raw(m, p, b, h)[0]
        except (ConnectionError, OSError):
            st = 413                                    # 太大的內容沒讀完就關掉連線，也算擋下來
        assert 400 <= st < 502 and st != 500, (m, p, st)
    assert live.state()["storage"]["ok"]
