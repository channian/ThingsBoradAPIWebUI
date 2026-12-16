#!/usr/bin/env python3
"""產生不需網路的單檔手冊。只接受 JSON 資料及同目錄下的 PNG、JPEG、WebP。"""
import argparse
import base64
import html
import json
import re
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "guide.html"


def require(test, message):
    if not test:
        raise ValueError(message)


def validate(data):
    for k in ("product", "version", "name", "lead", "shortcuts", "pages", "nodes", "edges", "flows", "issues"):
        require(data.get(k), f"缺少 {k}")
    pages = data["pages"]
    ids = [p["id"] for p in pages] + ["map", "help"]
    require(len(ids) == len(set(ids)), "頁面代號重複")
    for link, title, subtitle, icon in data["shortcuts"]:
        require(link in ids and title and subtitle and icon, "常用操作設定錯誤")
    nodes = data["nodes"]
    for key in ids + list(nodes):
        require(re.fullmatch("[a-z][a-z0-9-]*", key), f"無效代號 {key}")
    for name, n in nodes.items():
        require(82 <= n["x"] <= 918 and 65 <= n["y"] <= 325, f"節點超出圖面 {name}")
        require(n["page"] in ids and n["icon"] in ("server", "screen", "db", "box", "job", "chart"), name)
        require(n["title"] and n["sub"] and n["body"], name)
        require(re.fullmatch("#[0-9a-fA-F]{6}", n["color"]), name)
    for e in data["edges"]:
        require(e["label"] and isinstance(e["data"], bool), "缺少連線標示")
        require(e["from"] in nodes and e["to"] in nodes, str(e))
        require(re.fullmatch(r"[MLHVQClhvqcm 0-9.,-]+", e["path"]), "線段格式錯誤")
        require(all(isinstance(e[k], (int, float)) for k in ("x", "y")), "線段標籤缺少位置")
    for f in data["flows"]:
        require(f["title"] and f["caption"] and f["body"] and f["edges"], "缺少流程說明")
        require(f["page"] in ids and all(isinstance(i,int) and 0 <= i < len(data["edges"]) for i in f["edges"]), f["title"])
    for p in pages:
        require(p["nav"] and p["title"] and p["section"] and p["lead"], p["id"])
        require(all(link in ids for link in p["links"]), p["id"])
        for kind, title, value in p["blocks"]:
            require(kind in ("steps","check","table","image","csv","note","warn","text","code"), kind)
            require(title and value, p["id"])
            if kind in ("steps", "check"):
                require(isinstance(value, list) and all(isinstance(s, str) and s for s in value), title)
            elif kind != "table":
                require(isinstance(value, str), title)
            if kind == "table":
                require(isinstance(value, list) and all(isinstance(row, list) and row and len(row) == len(value[0]) for row in value), title)
            if kind == "csv":
                require(re.fullmatch(r"[a-zA-Z0-9_-]+\.csv", title), title)
    for issue in data["issues"]:
        require(issue["page"] in ids and isinstance(issue["steps"], list) and issue["steps"] and issue["group"] and issue["symptom"] and issue["cause"], str(issue))


def build(source, output):
    source, output = Path(source).resolve(), Path(output).resolve()
    require(source != output and output.suffix.lower() == ".html", "輸出檔名須為 .html")
    data = json.loads(source.read_text(encoding="utf-8"))
    validate(data)
    images = {}
    for page in data["pages"]:
        for kind, title, value in page["blocks"]:
            if kind != "image" or value in images:
                continue
            path = (source.parent / value).resolve()
            ext = path.suffix.lower()
            mime = {".png":"png",".jpg":"jpeg",".jpeg":"jpeg",".webp":"webp"}.get(ext)
            require(mime and path.is_relative_to(source.parent), f"不支援圖片 {value}")
            images[value] = "data:image/" + mime + ";base64," + base64.b64encode(path.read_bytes()).decode()
    data["pictures"] = images
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    template = TEMPLATE.read_text(encoding="utf-8")
    doc = template.replace("@@TITLE@@", html.escape(data["product"]+" · "+data["name"])).replace("@@DATA@@", payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(doc, encoding="utf-8")
    print(f"{output.name}  {len(data['pages'])} 個章節、{len(data['issues'])} 個問題、{len(images)} 張圖")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("output")
    args = parser.parse_args()
    build(args.source, args.output)
