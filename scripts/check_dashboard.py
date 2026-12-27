"""以離線 Chromium 操作實際前端，所有 API 都由本機模擬。需要 playwright 與 Chromium。"""
import os
import shutil
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

STATIC = Path(__file__).resolve().parents[1] / 'static'
OUT = os.getenv("KIS_SCREENSHOTS")
JOBS = [dict(id=i, job_name=f'Zone{z}-Job', endpoint_id=f'kep{180-i}', db_type=db)
        for i, (z, db) in enumerate([(6, 'postgresql'), (8, 'oracle')], 1)]


def gateway(i, zone, count):
    channels = []
    for n in range(count):
        ch = 'K61P1PMS' if n == 0 else f'K{zone}{n:02d}HVAC'
        job = JOBS[i-1]
        table = ('FACTORY.' if i == 2 else '') + f'Zone{zone}_{ch}'
        targets = [dict(job, target_table=table, job_id=i)]
        if n == 3:
            targets.append(dict(job, target_table=table + '_A', job_id=i))
        channels.append(dict(name=ch, shared=not n, sites=[f'K{zone}{n%8}'],
                             devices=[dict(name='PLC', groups=['6F', '6F.HVAC'])],
                             targets=targets if n != 1 else [], warnings=[]))
    return dict(id=i, name=f'Kepware 0{i}', zone=f'Zone {zone}', channels=channels,
                synced_at='2026-12-15T14:30:00')


def main():
    snapshot = dict(tag_count=3561, pending=dict(kw=12, pg=0, scale=8, reload=1), jobs=JOBS,
                    collector_status='ok', warnings=[], gateways=[gateway(1, 6, 32), gateway(2, 8, 18)])
    tasks = [dict(task_id=f'T{i}', type=t, started_at=f'2026-12-15T14:{58-i*8}:00',
                  total=n, success=n, fail=0, skip=0, cancelled=False)
             for i, (t, n) in enumerate([('kw_execute', 36), ('kw_delete', 12), ('pg_execute_scale', 8),
                                         ('kw_execute', 24), ('kw_execute', 48)])]
    errors, writes = [], []
    accept = False
    status = 200

    def intercept(route):
        req = route.request
        path = urlparse(req.url).path
        if path == '/':
            return route.fulfill(path=STATIC / 'index.html')
        if path.startswith('/static/'):
            file = (STATIC / path[8:]).resolve()
            if file.is_relative_to(STATIC) and file.is_file():
                return route.fulfill(path=file)
            errors.append(path)
        if path == '/api/dashboard':
            if req.headers.get('authorization') != 'Bearer dummy':
                errors.append('missing authorization')
            return route.fulfill(json=snapshot, status=status)
        if path == '/api/pg/test':
            return route.fulfill(json={'success': True})
        if path == '/api/history':
            return route.fulfill(json=tasks)
        if path == '/api/collector/routes':
            return route.fulfill(json=dict(jobs=JOBS, routes={}, pending_targets={}))
        if path == '/api/pg/staging/query':
            return route.fulfill(json=dict(data=[], total=0, total_pages=0))
        if path == '/api/pg/tags/search':
            assert req.post_data_json['conditions'] == [
                dict(field='tagname', op='contains', value='TAG_K88')]
            return route.fulfill(json=dict(data=[], total=0, total_pages=0))
        if req.method != 'GET':
            writes.append((path, req.post_data_json))
            return route.fulfill(json={'success': True})
        if path.startswith('/api/pg/ref/'):
            return route.fulfill(json=[dict(id=i, name=f'K61P1PMS-PMS-{i}F-PMS', description='Zone6_K61_PMS',
                                            site=f'K{i}', zone='Zone 6') for i in range(1, 24)])
        return route.fulfill(json=[])

    with sync_playwright() as w:
        browser = w.chromium.launch(executable_path=shutil.which('chromium'))
        p = browser.new_page(viewport=dict(width=1440, height=960), offline=True, service_workers='block')
        p.set_default_timeout(3500)
        p.on('pageerror', lambda e: (errors.append(str(e)), print(e)))
        p.on('dialog', lambda d: d.accept() if accept else d.dismiss())
        p.route('**/*', intercept)
        p.add_init_script("localStorage.kep_token='dummy';localStorage.kep_user='範例帳號';"
                          "localStorage.kep_role=location.search?'viewer':'admin'")
        loc = p.locator

        def button(label):
            return p.get_by_role('button', name=label, exact=True)

        def shot(name):
            p.evaluate('document.fonts.ready')
            assert p.evaluate('document.documentElement.scrollWidth <= innerWidth'), name
            if OUT:
                p.screenshot(path=Path(OUT) / f'KIS-Live-{name}.png', full_page=True, animations='disabled')

        p.goto('http://test.invalid/')
        expect(loc('.db-lane')).to_have_count(2)
        shot('Home')
        for width in (320, 768, 1024, 1280, 1440):
            p.set_viewport_size(dict(width=width, height=960))
            assert p.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        zone = p.get_by_label('篩選園區')
        zone.select_option('Zone 8')
        expect(loc('.db-lane')).to_have_count(1)
        expect(loc('.db-tools .btn')).to_contain_text('18')
        zone.select_option('')
        loc('button.db-task').first.click()
        expect(loc('.db-body')).to_contain_text('成功 36')
        p.keyboard.press('Escape')
        loc('.db-tools .btn').click()
        expect(loc('.db-result')).to_have_count(8)
        button('下一頁').click()
        expect(loc('.db-actions')).to_contain_text('2 / 7')
        button('跨台同名').click()
        expect(loc('.db-result')).to_have_count(2)
        button('待核對').click()
        expect(loc('.db-result')).to_have_count(2)
        button('多張目標表').click()
        p.get_by_label('搜尋 Channel', exact=True).fill('FACTORY.')
        expect(loc('.db-result')).to_have_count(1)
        loc('.db-result').click()
        expect(loc('.db-body')).to_contain_text('6F.HVAC')
        loc('.db-actions .btn').click()
        expect(loc('.kt-context')).to_contain_text('FACTORY.')
        expect(loc('.kt-node')).to_have_count(8)
        expect(loc('.kt-wires g')).to_have_count(10)
        shot('Topology')
        button('監控與備份').click()
        expect(loc('.kt-wires g:not(.kt-fade)')).to_have_count(2)
        button('放大').click()
        loc('button.kt-gateway').click()
        expect(loc('.kt-detail')).to_be_visible()
        p.keyboard.press('Escape')
        button('連線清單').click()
        expect(loc('.kt-panel .kt-edge')).to_have_count(2)
        button('返回總覽').click()
        p.keyboard.press('/')
        p.get_by_label('全站搜尋').fill('目標表對照')
        p.keyboard.press('Enter')
        expect(loc('.settings-refs [aria-pressed=true]')).to_have_text('目標表對照')
        expect(loc('.settings-workspace tbody tr').first).to_be_visible()
        expect(loc('.db-dialog')).to_be_hidden()
        shot('Settings')
        button('Location').click()
        p.get_by_label('搜尋本表').fill('K23')
        expect(loc('.settings-workspace tbody tr')).to_have_count(1)
        button('刪除').click()
        assert not writes, writes
        accept = True
        button('刪除').click()
        expect(loc('.settings-workspace tbody tr')).to_have_count(1)
        assert writes == [('/api/pg/ref/delete', {'table':'location_config', 'id':23})], writes
        p.keyboard.press('1')
        loc('.db-todo').first.click()
        expect(loc('.step-btn.active')).to_contain_text('Collector')
        p.keyboard.press('1')
        p.keyboard.press('/')
        p.get_by_label('全站搜尋').fill('TAG_K88')
        with p.expect_response('**/api/pg/tags/search'):
            p.keyboard.press('Enter')
        expect(loc('.v3-tab-panel:visible h1')).to_have_text('點位查詢')
        p.keyboard.press('1')
        button('切換深色').click()
        p.set_viewport_size(dict(width=390, height=844))
        shot('Mobile')
        loc('.db-tools .btn').click()
        shot('Directory')
        p.keyboard.press('Escape')
        loc('.db-head .db-soft').click()
        expect(loc('.kt-panel .kt-edge')).to_have_count(10)
        shot('MobileTopology')
        button('返回總覽').click()
        for i in range(1, 7):
            loc('.kis-nav button').nth(i).click()
            expect(loc('.v3-tab-panel:visible h1')).to_be_visible()
            if i == 1:
                for step in range(6):
                    loc('.step-btn').nth(step).click()
                    expect(loc('.step-btn').nth(step)).to_have_class('step-btn active')
                    assert p.evaluate('document.documentElement.scrollWidth <= innerWidth'), step
            assert p.evaluate('document.documentElement.scrollWidth <= innerWidth'), i
        snapshot.update(collector_status='restricted', jobs=[], gateways=[])
        p.goto('http://test.invalid/?viewer')
        expect(loc('.db-alert')).to_contain_text('權限')
        expect(loc('.db-title .btn')).to_have_count(0)
        loc('.kis-nav button').last.click()
        expect(loc('.settings-menu button')).to_have_count(3)
        expect(loc('.settings-workspace tbody button')).to_have_count(0)
        status = 503
        loc('.kis-nav button').first.click()
        expect(loc('.db-alert')).to_contain_text('無法載入')
        button('登出').click()
        expect(loc('#login-user')).to_be_visible()
        expect(loc('.kis-mast')).to_have_count(0)
        assert len(writes) == 1, writes
        assert not errors, errors
        browser.close()
        print('離線前端驗收通過')


if __name__ == '__main__':
    main()
