"""Isolated settings regressions; no network calls reach the controller."""
import json
from pathlib import Path
import sys
from urllib.parse import urlparse, parse_qs
from playwright.sync_api import sync_playwright
from browser_support import launch_browser, prepare_browser_assets, route_external_asset

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'tools'))
from build_frontend import render
html=render().decode('utf-8')
assert render()==(root/'web/index.html').read_bytes()
artifacts=root/'test-results'
artifacts.mkdir(exist_ok=True)
schedule={day:[False]*24 for day in ['mon','tue','wed','thu','fri','sat','sun']}
settings=dict(enabled=True,test_mode=True,auto_timer_enabled=False,auto_timer_mode='live',
    selected_plan_id='winter',active_plan_name='Winter plan',plans=[dict(id='winter',name='Winter plan',schedule=schedule)],
    schedule=schedule,auto_schedule=schedule,heat_indicator_enabled=True,heat_demand_minutes=30,
    heat_call_stable_seconds=30,heat_call_min_on_seconds=600,heat_call_min_off_seconds=300,
    decision={},local_time='2026-10-25T19:00:00+01:00')
assets=prepare_browser_assets(html)
with sync_playwright() as pw:
    browser=launch_browser(pw)
    page=browser.new_page(viewport={'width':390,'height':1000})
    page.set_default_navigation_timeout(60000)
    errors=[];requests=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    def route(r):
        url=urlparse(r.request.url)
        if url.hostname=='woody.test':
            if r.request.resource_type=='document':
                r.fulfill(content_type='text/html',body=html)
            elif url.path=='/api/v1/settings/advanced-timer/heat-controls' and r.request.method=='POST':
                values=parse_qs(url.query)
                requests.append(values)
                for param,key in [('stable_seconds','heat_call_stable_seconds'),('min_on_seconds','heat_call_min_on_seconds'),('min_off_seconds','heat_call_min_off_seconds')]:
                    if param in values:settings[key]=int(values[param][0])
                r.fulfill(content_type='application/json',body=json.dumps(settings))
            elif url.path.startswith('/api/'):
                r.fulfill(status=503,content_type='application/json',body='{"detail":"Isolated settings test"}')
            elif url.path in ['/burner-card-image.png','/burner-visual.png','/pellet-system.png','/woody-icon.svg']:
                r.fulfill(path=str(root/'web'/url.path[1:]))
            else:r.fulfill(status=404,body='')
        elif r.request.method=='GET' and url.scheme=='https':route_external_asset(r, assets)
        else:r.abort()
    page.route('**/*',route)
    page.goto('http://woody.test/',wait_until='domcontentloaded')
    page.wait_for_timeout(1800)
    page.evaluate('for(let i=1;i<10000;i++)clearInterval(i)')
    page.evaluate('''settings => {
        advancedTimerSettings=settings;
        timerPlanViewId='winter';
        ensureAdvancedTimerCard();
        renderAdvancedTimer();
        showPage('settings');
    }''',settings)
    page.wait_for_timeout(150)
    page.locator('.timer-heat-protection').evaluate('(e)=>e.open=true')
    ids=['timerHeatStableSeconds','timerHeatMinOnSeconds','timerHeatMinOffSeconds']
    assert [page.locator('#'+id).input_value() for id in ids]==['0.5','10','5']
    assert 'seconds' not in page.locator('.timer-heat-protection').inner_text().lower()
    assert page.locator('.timer-heat-protection').inner_text().count('minutes')==3
    assert page.locator('label[for=timerPlanSelect]').inner_text()=='View schedule'
    layout=[]
    for width in [360,390,768,1440]:
        page.set_viewport_size({'width':width,'height':1000})
        select=page.locator('#timerPlanSelect')
        box=select.bounding_box()
        assert box and box['width']<=220 and box['height']==34,box
        for id in ['timerPlanSelect']+ids:
            style=page.locator('#'+id).evaluate('(e)=>({background:getComputedStyle(e).backgroundColor,overflow:e.scrollWidth>e.clientWidth+1})')
            assert style['background']=='rgb(17, 25, 35)',(id,style)
        assert page.locator('.timer-plan-panel').evaluate('(e)=>e.scrollWidth<=e.clientWidth+1')
        assert page.locator('.timer-heat-protection').evaluate('(e)=>e.scrollWidth<=e.clientWidth+1')
        page.locator('#advancedTimerCard').screenshot(path=str(artifacts/f'timer-settings-{width}.png'))
        layout.append({'width':width,'select':box})

    def save(values):
        for id,value in zip(ids,values):page.locator('#'+id).fill(str(value))
        count=len(requests)
        page.locator('#timerHeatProtectionSave').click()
        page.wait_for_function("document.getElementById('timerHeatControlStatus').textContent==='Saved'")
        assert len(requests)==count+1
        return requests[-1]

    expected=lambda a,b,c:{'stable_seconds':[str(a)],'min_on_seconds':[str(b)],'min_off_seconds':[str(c)]}
    assert save([0.5,10,5])==expected(30,600,300)
    assert save([1.25,2.5,0])==expected(75,150,0)
    # Existing five-second configurations survive the minutes round trip exactly.
    page.evaluate('''() => {
        advancedTimerSettings.heat_call_stable_seconds=5;
        timerHeatProtectionDirty=false;
        document.activeElement.blur();
        syncTimerHeatControls();
    }''')
    assert float(page.locator('#'+ids[0]).input_value())==5/60
    assert save([5/60,0,0])==expected(5,0,0)
    assert save([120,120,120])==expected(7200,7200,7200)
    for id,value in [(ids[0],'0'),(ids[0],''),(ids[0],'120.1'),(ids[1],'-1')]:
        for field in ids:page.locator('#'+field).fill('1')
        page.locator('#'+id).fill(value)
        count=len(requests)
        page.locator('#timerHeatProtectionSave').click()
        page.wait_for_timeout(50)
        assert len(requests)==count,'Invalid duration was submitted'
    assert not errors,errors
    (artifacts/'timer-settings-browser.json').write_text(json.dumps({'layouts':layout,'mocked_requests':requests,'page_errors':errors},indent=2))
    browser.close()
print('PASS: dark compact controls at four widths, English labels, minutes/seconds round trips, fractional/zero/minimum/maximum values and invalid-input rejection; all writes mocked')
