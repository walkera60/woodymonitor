"""History paging/labels use mocked API ranges and never touch the controller."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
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
now=datetime(2026,10,26,12,tzinfo=timezone.utc)
now_ms=int(now.timestamp()*1000)
requests=[];mode={'empty':False,'error':False}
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
            elif url.path=='/api/v1/history/multi':
                assert r.request.method=='GET'
                query=parse_qs(url.query);requests.append(query)
                end=datetime.fromisoformat(query['end'][0].replace('Z','+00:00')) if 'end' in query else now
                start=datetime.fromisoformat(query['start'][0].replace('Z','+00:00')) if 'start' in query else end-timedelta(hours=float(query.get('hours',['24'])[0]))
                rows=[] if mode['empty'] else [dict(parameter='boiler_temp',value=60+i,timestamp=(start+(end-start)*i/3).isoformat()) for i in range(4)]
                if mode['error']:r.fulfill(status=503,body='Unavailable')
                else:r.fulfill(content_type='application/json',body=json.dumps(dict(start=start.isoformat(),end=end.isoformat(),bucket_seconds=60,data=rows)))
            elif url.path.startswith('/api/'):r.fulfill(status=503,content_type='application/json',body='{}')
            elif url.path in ['/burner-card-image.png','/burner-visual.png','/pellet-system.png','/woody-icon.svg']:r.fulfill(path=str(root/'web'/url.path[1:]))
            else:r.fulfill(status=404,body='')
        elif r.request.method=='GET' and url.scheme=='https':route_external_asset(r, assets)
        else:r.abort()
    page.route('**/*',route)
    page.goto('http://woody.test/',wait_until='domcontentloaded')
    page.wait_for_timeout(1500)
    page.evaluate('for(let i=1;i<10000;i++)clearInterval(i)')
    page.evaluate('''now => {
        Date.now=()=>now;
        document.getElementById('dashboardParameterList').innerHTML='<label><input type="checkbox" checked data-parameter="boiler_temp">Boiler</label>';
        historyStart=null;historyEnd=null;historyDisplayedRange=null;historyHours=24;
    }''',now_ms)
    page.evaluate('async () => await updateHistoryChart()')
    assert page.evaluate('historyChart !== null')
    assert requests[-1]['hours']==['24']
    assert page.locator('#historyPeriodNext').is_disabled()
    label=page.locator('#historyPeriodLabel')
    assert '25 Oct 2026' in label.inner_text() and '26 Oct 2026' in label.inner_text()
    original=page.evaluate('historyPeriodWindow()')
    page.locator('#historyPeriodPrevious').click()
    page.wait_for_function('historyDisplayedRange && historyDisplayedRange.end=== '+str(original['start']))
    assert page.evaluate('historyPeriodWindow().end-historyPeriodWindow().start')==86400000
    assert 'start' in requests[-1] and 'end' in requests[-1]
    assert page.locator('#historyPeriodNext').is_enabled()
    # A little time passes while viewing the previous window: forward still
    # returns to the live period rather than leaving a tiny extra page to visit.
    page.evaluate('now => Date.now=()=>now',now_ms+15000)
    now=now+timedelta(seconds=15)
    page.locator('#historyPeriodNext').click()
    page.wait_for_function('historyDisplayedRange && historyDisplayedRange.end=== '+str(now_ms+15000))
    assert page.evaluate('historyStart===null && historyEnd===null')
    assert page.locator('#historyPeriodNext').is_disabled()
    page.evaluate('now => Date.now=()=>now',now_ms)
    now=now-timedelta(seconds=15)
    # Custom ranges and both sides of the daylight-saving change use real elapsed time.
    page.locator('#dashboardHistoryFra').fill('2026-10-25T01:00')
    page.locator('#dashboardHistoryTil').fill('2026-10-25T04:00')
    page.evaluate('applyDashboardHistoryDateRange()')
    page.wait_for_function('historyDisplayedRange && historyDisplayedRange.end===Date.parse("2026-10-25T03:00:00Z")')
    assert page.evaluate('historyPeriodWindow().end-historyPeriodWindow().start')==4*3600000
    assert 'CEST' in label.inner_text() and 'CET' in label.inner_text()
    old=page.evaluate('historyPeriodWindow()')
    page.locator('#historyPeriodPrevious').click()
    page.wait_for_function('historyDisplayedRange && historyDisplayedRange.end=== '+str(old['start']))
    assert page.evaluate('historyPeriodWindow().end-historyPeriodWindow().start')==old['end']-old['start']
    # Zoom label matches the actual visible scale and survives an automatic refresh.
    page.evaluate('historyZoomIn()')
    zoom=page.evaluate('historyPeriodWindow()')
    assert zoom['end']-zoom['start'] < old['end']-old['start']
    assert page.evaluate('Date.parse(document.getElementById("historyPeriodLabel").dataset.start)')==zoom['start']
    page.evaluate('async () => await updateHistoryChart()')
    assert page.evaluate('historyPeriodWindow()')==zoom
    page.evaluate('historyResetZoom()')
    # Empty/error periods cannot leave a stale graph under a new date label.
    mode['empty']=True
    page.locator('#historyPeriodPrevious').click()
    page.wait_for_function('document.getElementById("historyPeriodLabel").textContent.includes("No data")')
    assert page.evaluate('historyChart===null')
    mode['empty']=False
    page.evaluate('async () => await updateHistoryChart()')
    assert page.evaluate('historyChart!==null')
    mode['error']=True
    page.locator('#historyPeriodPrevious').click()
    page.wait_for_function('document.getElementById("historyPeriodLabel").textContent.includes("Unable to load history")')
    assert page.evaluate('historyChart===null')
    mode['error']=False
    page.evaluate('async () => await updateHistoryChart()')
    for width in [360,390,768,1440]:
        page.set_viewport_size({'width':width,'height':1000})
        nav=page.locator('.history-period-navigation')
        assert nav.evaluate('(e)=>e.scrollWidth<=e.clientWidth+1')
        assert page.locator('#historyPeriodPrevious').is_visible()
        assert page.locator('#historyPeriodNext').is_visible()
        nav.screenshot(path=str(artifacts/f'history-navigation-{width}.png'))
    assert not errors,errors
    (artifacts/'history-browser.json').write_text(json.dumps({'request_count':len(requests),'widths':[360,390,768,1440],'page_errors':errors},indent=2))
    browser.close()
print('PASS: previous/next, live limit, backend dates, custom/DST ranges, zoom/refresh, empty/error periods and four widths; all APIs mocked')
