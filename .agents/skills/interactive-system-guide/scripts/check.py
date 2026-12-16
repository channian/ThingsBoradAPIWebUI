#!/usr/bin/env python3
"""離線測試已產生的互動手冊。需安裝 Playwright 與 Chromium。"""
import argparse
import json
import shutil
from xml.etree import ElementTree
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def check(file, svg_output=None):
    errors = []
    chromium = shutil.which("chromium") or shutil.which("chromium-browser")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium)
        page = browser.new_page(offline=True, viewport={"width": 1366, "height": 850})
        page.set_default_timeout(4000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda req: errors.append(req.url) if req.url.startswith(("http:", "https:")) else None)
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.set_content(Path(file).read_text(encoding="utf-8"))
        loc = page.locator
        data = json.loads(loc("#data").text_content())
        expect(loc("nav a")).to_have_count(len(data["pages"]) + 2)
        for i, flow in enumerate(data["flows"]):
            loc(f'[data-flow="{i}"]').click()
            expect(loc("#chart .inspect b")).to_have_text(flow["caption"])
            expect(loc("#chart .wire:not(.faint)")).to_have_count(len(flow["edges"]))
        loc('[data-flow="0"]').click()
        with page.expect_download() as diagram:
            loc("#export").click()
        svg = diagram.value.path().read_bytes()
        assert ElementTree.fromstring(svg).tag == "{http://www.w3.org/2000/svg}svg"
        if svg_output:
            target = Path(svg_output)
            assert target.suffix == ".svg"
            target.write_bytes(svg)
        for key, node in data["nodes"].items():
            loc(f'#chart g[data-node="{key}"]').press("Enter")
            expect(loc("#chart .inspect b")).to_have_text(node["title"])
            expect(loc("#chart .inspect a")).to_have_attribute("href", "#" + node["page"])
        loc('[data-zoom="map"]').click()
        expect(loc("#zoom .node")).to_have_count(len(data["nodes"]))
        page.keyboard.press("Escape")
        for article in data["pages"]:
            loc('nav a[href="#' + article["id"] + '"]').click()
            expect(loc("article h1")).to_have_text(article["title"])
            for i, (kind, title, value) in enumerate(article["blocks"]):
                if kind == "image":
                    loc(f'article [data-zoom="{i}"]').click()
                    page.wait_for_function("document.querySelector('#zoom img')?.naturalWidth > 0")
                    page.keyboard.press("Escape")
                elif kind == "check":
                    checkbox = loc(f'[data-check="{i}"] input').first
                    checkbox.check()
                    expect(checkbox).to_be_checked()
                    loc(f'[data-reset="{i}"]').click()
                    expect(checkbox).not_to_be_checked()
                elif kind == "csv":
                    with page.expect_download() as download:
                        loc(f'[data-csv="{i}"]').click()
                    assert download.value.suggested_filename == title
                    assert download.value.path().read_text(encoding="utf-8-sig") == value + "\n"
        page.keyboard.press("Control+k")
        loc("#term").fill(data["issues"][0]["symptom"])
        loc("#term").press("Enter")
        expect(loc("#problem0")).to_have_attribute("open", "")
        loc("#problem0 .answer a").click()
        expect(loc("nav [aria-current]")).to_have_attribute("href", "#" + data["issues"][0]["page"])
        loc('nav a[href="#help"]').click()
        for btn in loc("[data-filter]").all():
            btn.click()
            group = btn.get_attribute("data-filter")
            count = sum(group == "全部" or item["group"] == group for item in data["issues"])
            expect(loc("details:visible")).to_have_count(count)
        loc("#q").fill("zz-no-such-symptom-zz")
        expect(loc("#empty")).to_be_visible()
        loc("#q").fill("")
        loc("[data-filter]").first.click()
        assert page.pdf(format="A4").startswith(b"%PDF")
        page.set_viewport_size({"width": 390, "height": 844})
        for link in loc("nav a").all():
            loc("#menu").click()
            target = link.get_attribute("href")
            link.click()
            expect(link).to_have_attribute("aria-current", "page")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), target
            if target == "#map":
                loc("#chart .minimap button").last.click()
                expect(loc("#chart .minimap button").last).to_have_attribute("aria-pressed", "true")
        browser.close()
    if errors:
        raise RuntimeError(errors)
    print(f"{file} 離線互動與手機版面檢查通過")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html")
    parser.add_argument("--svg", help="另存完整架構圖")
    args = parser.parse_args()
    check(args.html, args.svg)
