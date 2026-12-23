"""Cleaning UI integration; every API request is mocked, including registrations."""
import copy
import json
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright
from browser_support import launch_browser, prepare_browser_assets, route_external_asset

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/'tools'))
from build_frontend import render
html = render().decode()
assert render() == (root/'web/index.html').read_bytes()
assets = prepare_browser_assets(html)
settings = {'last_cleaning':None, 'interval_days':30, 'history':[]}
analysis = {'components':{
    'boiler':{'status':'normal','percent':25,'reference_c':100,'corrected_current_c':105,
              'drift_c':5,'forecast':{'earliest_days':14,'latest_days':28},'reason':'Matched conditions'},
    'grate':{'status':'learning','percent':None,'reason':'Calibrating clean baseline',
              'calibration':{'stable_blocks':0,'required_blocks':24,'elapsed_hours':0.0,'required_hours':6,
                             'progress_percent':0,'sensor':'chute_temp'}}},
    'history':[]}
writes = []
errors = []
analysis_available = True
with sync_playwright() as pw:
    browser = launch_browser(pw)
    page = browser.new_page()
    page.set_default_timeout(10000)
    page.on('pageerror', lambda error: errors.append(str(error)))
    def route(r):
        request = r.request
        url = urlparse(request.url)
        if url.hostname != 'woody.test':
            if request.method == 'GET' and url.scheme == 'https':
                route_external_asset(r, assets)
            else:
                r.abort()
            return
        if request.resource_type == 'document':
            r.fulfill(content_type='text/html', body=html)
            return
        if url.path.startswith('/api/'):
            if request.method != 'GET':
                writes.append((request.method,url.path,parse_qs(url.query)))
            if url.path == '/api/v1/cleaning/analysis':
                if analysis_available:
                    r.fulfill(json=analysis)
                else:
                    r.fulfill(status=404,json={'detail':'Old backend has no analysis route'})
            elif url.path == '/api/v1/settings/cleaning':
                r.fulfill(json=settings)
            elif url.path == '/api/v1/cleaning' and request.method == 'POST':
                target = parse_qs(url.query)['target'][0]
                event = {'at':'2026-11-15T12:00:00+00:00','target':target}
                settings['history'].append(event)
                analysis['history'] = copy.deepcopy(settings['history'])
                r.fulfill(json=settings)
            else:
                r.fulfill(status=503,json={'detail':'Isolated browser test'})
        elif url.path in ['/burner-card-image.png','/burner-visual.png','/pellet-system.png','/woody-icon.svg']:
            r.fulfill(path=str(root/'web'/url.path[1:]))
        else:
            r.fulfill(status=404,body='')
    page.route('**/*', route)
    page.goto('http://woody.test/',wait_until='domcontentloaded',timeout=60000)
    page.wait_for_timeout(1800)
    page.evaluate('for(let i=1;i<10000;i++) clearInterval(i)')
    page.wait_for_function('!cleaningAnalysisLoading')
    for width in [320,390,768,1440]:
        page.set_viewport_size({'width':width,'height':1200})
        for mode in ['classic','visual']:
            page.evaluate('''mode => {
                document.getElementById('burnerClassicBody').style.display=mode==='classic'?'':'none';
                document.getElementById('burnerVisualBody').style.display=mode==='visual'?'block':'none';
            }''',mode)
            page.wait_for_timeout(100)
            card = page.locator('.burner-modern-card')
            shown = card.bounding_box()
            page.evaluate("document.querySelectorAll('.cleaning-indicator').forEach(e=>e.hidden=true)")
            baseline = card.bounding_box()
            page.evaluate("document.querySelectorAll('.cleaning-indicator').forEach(e=>e.hidden=false)")
            assert abs(shown['width']-baseline['width'])<1,(width,mode,shown,baseline)
            assert abs(shown['height']-baseline['height'])<1,(width,mode,shown,baseline)
            host = page.locator('.burner-cleaning-bottom')
            indicator = host.locator('.cleaning-indicator')
            assert indicator.is_visible()
            bounds=indicator.bounding_box()
            assert bounds['height']<=30
            assert bounds['x']>=shown['x'] and bounds['x']+bounds['width']<=shown['x']+shown['width']
            assert page.locator('.cleaning-indicator').count()==1
            button=page.locator('#burnerCleaningButton').bounding_box()
            assert abs((bounds['y']+bounds['height']/2)-(button['y']+button['height']/2))<1
            footer=host.bounding_box()
            right_padding=host.evaluate('e=>parseFloat(getComputedStyle(e).paddingRight)')
            assert abs(bounds['x']+bounds['width']-(footer['x']+footer['width']-right_padding))<2
            assert button['x']+button['width']<=bounds['x'],(width,mode,button,bounds)
            assert indicator.locator('[data-component="boiler"] .cleaning-value').inner_text()=='25%'
            assert indicator.locator('[data-component="grate"] .cleaning-value').inner_text()=='Calibrating 0/24'
            assert indicator.locator('.cleaning-bar').count()==2
    # Local calendar days in the shared footer of both Burner designs. Server clock
    # wins over a wrong client clock/timezone; predictor percentage cannot reset it.
    page.evaluate("""() => {
        acceptCleaningSettings({as_of:'2026-11-23T07:00:00+01:00',timezone:'Europe/Copenhagen',interval_days:10,
            last_cleaning:'2026-11-22T16:31:37.864713+00:00',components:{
            boiler:{last_cleaning:'2026-11-21T10:56:16.774493+00:00'},
            grate:{last_cleaning:'2026-11-22T16:31:37.864713+00:00'}}});
        Date.now=()=>0;
        updateCleaningStatus();
    }""")
    for width in [390,1280]:
        page.set_viewport_size({'width':width,'height':1000})
        for mode in ['classic','visual']:
            page.evaluate("mode=>{document.getElementById('burnerClassicBody').style.display=mode==='classic'?'':'none';document.getElementById('burnerVisualBody').style.display=mode==='visual'?'block':'none';}",mode)
            status=page.locator('#burnerCleaningStatus')
            assert status.is_visible()
            assert status.inner_text()=='Boiler 2 days\nGrate 1 day',status.inner_text()
            assert status.evaluate('e=>e.scrollWidth<=e.clientWidth'),(width,mode)
    page.evaluate("""() => {
        cleaningAnalysis={components:{boiler:{status:'learning',percent:null},grate:{status:'normal',percent:0}}};
        renderCleaningIndicator();updateCleaningStatus();
    }""")
    assert page.locator('#burnerCleaningStatus').inner_text()=='Boiler 2 days\nGrate 1 day'
    page.evaluate('async()=>{await loadCleaningAnalysis();}')
    indicator.click()
    dialog=page.locator('#cleaningDetails')
    assert dialog.is_visible()
    assert 'Reference: 100 °C' in dialog.inner_text()
    assert 'Calibrating: 0/24 stable ten-minute measurements' in dialog.inner_text()
    assert 'Corrected current: 105 °C' in dialog.inner_text()
    assert '14–28 days' in dialog.inner_text()
    assert 'not measured soot' in dialog.inner_text()
    page.on('dialog',lambda d:d.accept())
    for target,label in [('boiler','Reset Boiler Cleaning'),('grate','Reset Grate Cleaning'),('both','Reset Boiler and Grate')]:
        dialog.get_by_role('button',name=label,exact=True).click()
        page.wait_for_function('!document.querySelector("[data-clean-target]").disabled')
        assert [entry for entry in writes if entry[1]=='/api/v1/cleaning'][-1]==('POST','/api/v1/cleaning',{'target':[target]}),writes
    assert 'Boiler and Grate' in dialog.inner_text()
    page.keyboard.press('Escape')
    assert not dialog.is_visible()
    # Until an approved backend restart, old /cleaning ignores target parameters.
    # Keep all three registrations disabled if the new analysis API is absent.
    analysis_available=False
    page.evaluate('async () => {await loadCleaningAnalysis();openCleaningDetails();}')
    page.wait_for_function('!cleaningAnalysisLoading')
    assert all(dialog.locator('[data-clean-target]').nth(i).is_disabled() for i in range(3))
    before=len(writes)
    page.evaluate("() => registerCleaning('boiler')")
    assert len(writes)==before
    page.keyboard.press('Escape')
    analysis_available=True
    # High chute temperature is a separate warning, and cannot clear an alarm.
    analysis['components']={'boiler':{'status':'recommended','percent':100},'grate':{'status':'check','percent':None}}
    analysis['chute_warning']={'message':'Possible Chute safety event'}
    page.evaluate('''() => {
        document.getElementById('burnerAlarm').textContent='Controller chute alarm';
        updateCleaningStatus();
        cleaningAnalysis={components:{boiler:{status:'recommended',percent:100},grate:{status:'check',percent:null}},
            chute_warning:{message:'Possible Chute safety event'}};
        renderCleaningIndicator();openCleaningDetails();
    }''')
    page.wait_for_function('!cleaningAnalysisLoading')
    assert indicator.locator('[data-component="grate"] .cleaning-value').inner_text()=='Check'
    assert page.locator('#burnerAlarm').text_content()=='Controller chute alarm'
    assert page.locator('#burnerAlarmIcon').text_content()=='⚠'
    # Native dialog supports keyboard close and buttons remain actual buttons.
    page.keyboard.press('Escape')
    assert not dialog.is_visible()
    # Check every status color without changing layout.
    for status, expected in [('normal','rgb(74, 222, 128)'),('approaching','rgb(251, 191, 36)'),('recommended','rgb(248, 113, 113)')]:
        page.evaluate('''status => {cleaningAnalysis={components:{boiler:{status,percent:status==='normal'?25:status==='approaching'?75:100},grate:{status:'learning'}}};renderCleaningIndicator();}''',status)
        color=indicator.locator('[data-component="boiler"] .cleaning-bar').evaluate("e=>getComputedStyle(e,'::after').backgroundColor")
        assert color==expected,(status,color)
    page.locator('.burner-modern-card').screenshot(path=str(root/'test-results/cleaning-indicator.png'))
    assert not any('/controller/' in path for _,path,_ in writes), writes
    assert errors==[],errors
    browser.close()
print('PASS: separate indices, Learning, colors, keyboard dialog, three registrations, alarm preservation; right-aligned shared Cleaning footer; unchanged card dimensions in both designs at four widths. All API writes mocked.')
