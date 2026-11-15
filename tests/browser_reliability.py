"""Freshness, backup health and single-owner UI checks; all APIs mocked."""
from pathlib import Path
from datetime import datetime, timezone
import json,sys
from urllib.parse import urlparse,parse_qs
from playwright.sync_api import sync_playwright
from browser_support import launch_browser, prepare_browser_assets, route_external_asset
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'tools'))
from build_frontend import render
html=render().decode('utf-8')
assert render()==(root/'web/index.html').read_bytes()
artifacts=root/'test-results';artifacts.mkdir(exist_ok=True)
stamp='2026-10-25T19:00:00+00:00'
now=int(datetime.fromisoformat(stamp).timestamp()*1000)
live=dict(connected=True,timestamp=stamp,values=dict(mode='Stopped',boiler_temp=62),errors={})
backup=dict(state='healthy',last_success_at=stamp,last_daily_success_at=stamp,error=None)
mode={'live_failed':False,'system_failed':False}
posts=[]
assets=prepare_browser_assets(html)
with sync_playwright() as pw:
    browser=launch_browser(pw)
    page=browser.new_page(viewport={'width':390,'height':1000},timezone_id='Europe/Copenhagen')
    page.set_default_navigation_timeout(60000)
    errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
    def route(r):
        url=urlparse(r.request.url)
        if url.hostname=='woody.test':
            if r.request.resource_type=='document':r.fulfill(content_type='text/html',body=html)
            elif url.path=='/api/v1/live':
                r.fulfill(status=503 if mode['live_failed'] else 200,content_type='application/json',body=json.dumps(live))
            elif url.path=='/api/v1/system/info':
                r.fulfill(status=503 if mode['system_failed'] else 200,content_type='application/json',body=json.dumps(dict(backup=backup)))
            elif url.path=='/api/v1/settings/ui':
                if r.request.method=='POST':posts.append(url.query)
                design=parse_qs(url.query).get('burner_card_design',['classic'])[0]
                r.fulfill(content_type='application/json',body=json.dumps(dict(burner_card_design=design)))
            elif url.path.startswith('/api/'):r.fulfill(status=503,content_type='application/json',body='{}')
            elif url.path in ['/burner-card-image.png','/burner-visual.png','/pellet-system.png','/woody-icon.svg']:r.fulfill(path=str(root/'web'/url.path[1:]))
            else:r.fulfill(status=404,body='')
        elif r.request.method=='GET' and url.scheme=='https':route_external_asset(r, assets)
        else:r.abort()
    page.route('**/*',route)
    page.goto('http://woody.test/',wait_until='domcontentloaded')
    page.wait_for_timeout(1600)
    page.evaluate('for(let i=1;i<10000;i++)clearInterval(i)')
    page.evaluate('now => {window.testNow=now;Date.now=()=>window.testNow}',now)
    page.evaluate('async()=>await loadLive()')
    status=page.locator('#liveDataStatus')
    assert status.get_attribute('data-state')=='fresh'
    clock=page.locator('#lastUpdate').inner_text()
    assert '25 Oct 2026' in status.inner_text()
    page.evaluate('window.testNow+=121000;updateTopbarClock()')
    assert status.get_attribute('data-state')=='stale'
    assert page.locator('#lastUpdate').inner_text()==clock,'Displayed source timestamp advanced without data'
    assert not page.locator('#connection').evaluate('(e)=>e.classList.contains("connected")')
    mode['live_failed']=True
    page.evaluate('async()=>await loadLive()')
    assert status.get_attribute('data-state')=='offline'
    assert 'Connection lost' in status.inner_text()
    assert page.locator('#lastUpdate').inner_text()==clock
    mode['live_failed']=False
    live['connected']=False
    page.evaluate('async()=>await loadLive()')
    assert 'Controller disconnected' in status.inner_text()
    live.update(connected=True,timestamp='2026-10-25T19:02:01+00:00')
    page.evaluate('async()=>await loadLive()')
    assert status.get_attribute('data-state')=='fresh'
    for invalid in [None,'invalid-date','2026-10-25T20:00:00+00:00']:
        live['timestamp']=invalid
        page.evaluate('async()=>await loadLive()')
        assert status.get_attribute('data-state')=='unknown'
    live['timestamp']='2026-10-25T19:02:01+00:00'
    page.evaluate('async()=>await loadLive()')

    # No design writes on page load; only explicit user changes save a preference.
    assert posts==[],posts
    page.evaluate('async()=>await setBurnerCardDesign("visual")')
    assert page.locator('#burnerVisualBody').is_visible()
    page.evaluate('document.getElementById("statusBoilerTemp").textContent="67.4"')
    page.wait_for_function('document.getElementById("visualBoilerTemp").textContent==="67.4"')
    page.evaluate('async()=>await setBurnerCardDesign("classic")')
    assert page.locator('#burnerClassicBody').is_visible()
    assert len(posts)==2
    assert page.locator('.woody-burner-timer-field').count()==1
    assert page.locator('.woody-burner-alarm-field').count()==1
    assert page.locator('.burner-alarm-dialog').count()==1
    assert page.locator('#burnerControlNotice').count()==1

    page.evaluate("showPage('settings')")
    page.evaluate('async()=>await loadSystemInfo()')
    health=page.locator('#systemBackupStatus')
    assert health.get_attribute('data-state')=='healthy'
    assert page.locator('#systemBackupLast').inner_text()!='--'
    for state in ['running','overdue','not_run','error']:
        backup['state']=state
        backup['error']='Not enough free space for the backup.' if state=='error' else None
        page.evaluate('async()=>await loadSystemInfo()')
        assert health.get_attribute('data-state')==state
    assert 'free space' in page.locator('#systemBackupDetails').inner_text()
    mode['system_failed']=True
    page.evaluate('async()=>await loadSystemInfo()')
    assert health.get_attribute('data-state')=='unavailable'
    assert 'refresh' in page.locator('#systemBackupDetails').inner_text()
    mode['system_failed']=False
    backup.update(state='healthy',error=None)
    page.evaluate('async()=>await loadSystemInfo()')
    for width in [360,390,768,1440]:
        page.set_viewport_size({'width':width,'height':1000})
        assert health.evaluate('(e)=>e.scrollWidth<=e.clientWidth+1')
        health.screenshot(path=str(artifacts/f'backup-health-{width}.png'))
        assert status.evaluate('(e)=>!!e.closest("#page-settings .woody-system-tile")')
        assert status.evaluate('(e)=>e.scrollWidth<=e.clientWidth+1')
        status.screenshot(path=str(artifacts/f'live-freshness-{width}.png'))
        page.evaluate("showPage('settings')")
    assert not errors,errors
    (artifacts/'reliability-browser.json').write_text(json.dumps(dict(widths=[360,390,768,1440],page_errors=errors,explicit_design_writes=len(posts)),indent=2))
    browser.close()
print('PASS: real-source clock, stale/offline/unknown/recovery states, single header, visual mirroring, no startup writes, backup health/error states and four widths; all APIs mocked')
