"""Isolated UI regressions. Every controller/API request is intercepted locally.
Run: python tests/browser_burner.py
The original third-party chart libraries are loaded from their configured CDNs.
"""
import json, re, sys
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright
from browser_support import launch_browser, prepare_browser_assets, route_external_asset
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'tools'))
from build_frontend import render
html=render().decode('utf-8')
assert render()==(root/'web/index.html').read_bytes(), 'Generated frontend is stale'
artifacts=root/'test-results'
artifacts.mkdir(exist_ok=True)
assets=prepare_browser_assets(html)
with sync_playwright() as pw:
    browser=launch_browser(pw)
    page=browser.new_page()
    page.set_default_navigation_timeout(60000)
    errors=[]
    page.on('pageerror',lambda e: errors.append(str(e)))
    commands=[]
    def route(r):
        request=r.request
        url=urlparse(request.url)
        if url.hostname=='woody.test':
            if request.resource_type=='document':
                r.fulfill(status=200,content_type='text/html',body=html)
            elif url.path.startswith('/api/'):
                if request.method!='GET':
                    commands.append((request.method,url.path))
                    r.fulfill(status=200,content_type='application/json',body='{"ok":true}')
                else:
                    r.fulfill(status=503,content_type='application/json',body='{"detail":"Isolated browser test"}')
            elif url.path in ['/burner-card-image.png','/burner-visual.png','/pellet-system.png','/woody-icon.svg']:
                r.fulfill(path=str(root/'web'/url.path[1:]))
            else:
                r.fulfill(status=404,body='')
        elif request.method=='GET' and url.scheme=='https':
            route_external_asset(r, assets)
        else:
            r.abort()
    page.route('**/*',route)
    page.goto('http://woody.test/',wait_until='domcontentloaded')
    page.wait_for_timeout(2500)
    print('PAGE ERRORS',errors)
    # Stop polling during deterministic display tests; no controller commands are sent.
    page.evaluate('for(let i=1;i<10000;i++) clearInterval(i); burnerPresentation=null')
    result=[]
    for width in [320,360,390,520,700,768,1024,1440,1920]:
        page.set_viewport_size({'width':width,'height':1000})
        page.evaluate('''() => {
            advancedTimerSettings={enabled:true,test_mode:false,selected_plan_id:'winter',plans:[{id:'winter',name:'Winter weekday plan'}],decision:{weather_enabled:true,weather_available:true,weather_preview:false,weather_curve:3,source:'weather',weather_before_minutes:30,weather_after_minutes:30,weather_extension_minutes:30,next_transition:{on:false,label:'Mon 22:15 CET',at:'2026-10-26T21:15:00Z'}}};
            // Populate both API models: the old decorator only overwrote the label
            // after weather data had loaded, which an empty fixture missed.
            weatherCompensationSettings={enabled:true,available:true,active_curve:3,
                settings:{curves:[{}, {}, {before_minutes:30,after_minutes:30,full_day:false}]}};
            updateAdvancedTimerBadge();
            liveData={mode:'Stopped'};
            document.getElementById('burnerStatus').textContent='Stopped';
            updateBurnerControlButton();
            document.getElementById('burnerAlarm').textContent='Long alarm message: '+ 'Controller temperature sensor communication failure. '.repeat(15);
            updateCleaningStatus();
        }''')
        page.wait_for_timeout(150)
        row=page.locator('.burner-modern-card .burner-header-left')
        assert not page.get_by_text('OPERATING STATUS',exact=True).is_visible()
        assert page.get_by_text('ALARM',exact=True).is_visible()
        assert page.locator('#burnerControlLabel').inner_text()=='START'
        boxes=[page.locator('.burner-modern-card '+sel).bounding_box() for sel in ['.burner-control-wrapper','.woody-burner-timer-field','.woody-burner-alarm-field']]
        assert max(b['y'] for b in boxes)-min(b['y'] for b in boxes)<1, boxes
        assert max(b['height'] for b in boxes)-min(b['height'] for b in boxes)<1, boxes
        assert boxes[0]['x']+boxes[0]['width']<=boxes[1]['x']+1
        assert boxes[1]['x']+boxes[1]['width']<=boxes[2]['x']+1
        assert boxes[2]['x']+boxes[2]['width']<=width, boxes
        compact=row.bounding_box()['width']<=520
        assert abs(boxes[0]['width']-(52.8 if compact else 99))<1, boxes
        assert boxes[2]['width']<boxes[1]['width'], boxes

        assert page.locator('#burnerNextSchedule').inner_text()=='Next Stop: Mon 22:15'
        assert page.locator('#advancedTimerBurnerBadge').inner_text()=='Advanced Timer: Active'
        assert page.locator('#weatherCompensationBurnerBadge').inner_text()=='Weather Compensation: Active · Curve 3 · +30 min'
        assert page.locator('#burnerExtendedRuntime').count()==0
        alignment=page.evaluate('''() => {
            const card=document.querySelector('.burner-modern-card');
            const start=card.querySelector('.burner-control-wrapper');
            const operating=card.querySelector('.woody-burner-timer-field');
            const alarm=card.querySelector('.woody-burner-alarm-field');
            const style=e=>getComputedStyle(e);
            const centred=group=>{
                const children=[...group.children].filter(e=>e.getBoundingClientRect().height>0);
                const top=Math.min(...children.map(e=>e.getBoundingClientRect().top));
                const bottom=Math.max(...children.map(e=>e.getBoundingClientRect().bottom));
                const box=group.getBoundingClientRect();
                return Math.abs((top+bottom)/2-(box.top+box.bottom)/2)<2;
            };
            return {start:style(start).alignItems,operating:style(operating).textAlign,alarm:style(alarm).textAlign,
                icon:style(card.querySelector('#burnerAlarmIcon')).alignSelf,
                centre:[start,operating,alarm].map(centred),
                overflow:[start,operating,alarm].some(e=>e.scrollWidth>e.clientWidth+1)};
        }''')
        assert alignment=={'start':'center','operating':'left','alarm':'left','icon':'center','centre':[True,True,True],'overflow':False},alignment
        colors=page.locator('#weatherCompensationBurnerBadge').evaluate('(e)=>getComputedStyle(e).color')
        assert colors=='rgb(74, 222, 128)',colors
        alarm=page.locator('.woody-burner-alarm-field')
        alarm.click()
        assert page.locator('.burner-alarm-dialog').is_visible()
        assert 'failure.' in page.locator('.burner-alarm-dialog p').inner_text()
        page.get_by_role('button',name='Close',exact=True).click()
        row.screenshot(path=str(artifacts/f'burner-{width}.png'))
        result.append({'width':width,'fields':boxes,'text':row.inner_text()})
        # Use the real cleaning renderer: one existing warning, inline before text.
        for initial_alarm in ['None', '⚠ Cleaning due']:
            page.evaluate("""initial => {
                cleaningSettings={last_cleaning:new Date(Date.now()-40*86400000).toISOString(),interval_days:30};
                document.getElementById('burnerAlarm').textContent=initial;
                updateCleaningStatus();
            }""", initial_alarm)
            page.wait_for_timeout(50)
            assert page.locator('#burnerAlarm').inner_text()=='Cleaning due'
            assert page.locator('#burnerAlarmIcon').inner_text()=='⚠'
            assert page.locator('#burnerAlarmIcon').count()==1
            inline=page.evaluate("""() => {
                const field=document.querySelector('.woody-burner-alarm-field');
                const title=field.querySelector('.woody-burner-field-title');
                const icon=document.getElementById('burnerAlarmIcon');
                const text=document.getElementById('burnerAlarm');
                const row=field.querySelector('.burner-header-alarm');
                const box=e=>e.getBoundingClientRect();
                const a=box(icon),b=box(text),f=box(field),h=box(title),r=box(row);
                return {
                    left:getComputedStyle(title).textAlign==='left' && getComputedStyle(text).textAlign==='left',
                    inline:Math.abs((a.top+a.bottom)/2-(b.top+b.bottom)/2)<1 && a.right<=b.left && b.left-a.right<5,
                    oneLine:b.height<=parseFloat(getComputedStyle(text).lineHeight)+1,
                    centred:Math.abs((h.top+r.bottom)/2-(f.top+f.bottom)/2)<2,
                    aligned:Math.abs(h.left-r.left)<1 && Math.abs(a.left-r.left)<1,
                    overflow:field.scrollWidth>field.clientWidth+1,
                    color:getComputedStyle(text).color,
                    extraIcon:getComputedStyle(text,'::before').content
                };
            }""")
            assert inline=={'left':True,'inline':True,'oneLine':True,'centred':True,'aligned':True,
                            'overflow':False,'color':'rgb(251, 191, 36)','extraIcon':'none'},(width,inline)
        row.screenshot(path=str(artifacts/f'burner-cleaning-{width}.png'))
        fit=page.evaluate("""() => {
            const field=document.querySelector('.woody-burner-alarm-field');
            const text=document.getElementById('burnerAlarm');
            const icon=document.getElementById('burnerAlarmIcon');
            const row=field.querySelector('.burner-header-alarm');
            const range=document.createRange();range.selectNodeContents(text);
            const style=getComputedStyle(field);
            const needed=range.getBoundingClientRect().width+icon.getBoundingClientRect().width+
                parseFloat(getComputedStyle(row).columnGap)+parseFloat(style.paddingLeft)+
                parseFloat(style.paddingRight)+parseFloat(style.borderLeftWidth)+parseFloat(style.borderRightWidth);
            return {width:field.getBoundingClientRect().width,needed};
        }""")
        assert abs(fit['width']-fit['needed'])<1.5,(width,fit)
        # A long unbroken controller message must stay inside the same compact field.
        page.evaluate("document.getElementById('burnerAlarm').textContent='SENSOR_COMMUNICATION_FAILURE_'.repeat(20);updateCleaningStatus()")
        assert abs(alarm.bounding_box()['width']-fit['width'])<1,(width,fit,alarm.bounding_box())
        assert not alarm.evaluate('(e)=>e.scrollWidth>e.clientWidth+1')
        alarm.click()
        assert 'SENSOR_COMMUNICATION_FAILURE_' in page.locator('.burner-alarm-dialog p').inner_text()
        page.get_by_role('button',name='Close',exact=True).click()
        page.evaluate("document.getElementById('burnerAlarm').textContent='None';updateCleaningStatus()")

        # Active controller alarms take precedence over cleaning and keep their text/color.
        page.evaluate("document.getElementById('burnerAlarm').textContent='Overheat';updateCleaningStatus()")
        assert page.locator('#burnerAlarm').inner_text()=='Overheat'
        assert page.locator('#burnerAlarm').evaluate('(e)=>getComputedStyle(e).color')=='rgb(255, 91, 91)'
        page.evaluate("""() => {
            cleaningSettings={last_cleaning:new Date().toISOString(),interval_days:30};
            document.getElementById('burnerAlarm').textContent='None';updateCleaningStatus();
        }""")
        page.wait_for_timeout(50)
        assert not page.locator('#burnerAlarm').is_visible()
        assert page.locator('#burnerAlarmIcon').inner_text()=='✓'

    # Configuration badges remain visible alongside the current Non-stop mode.
    saved_models = page.evaluate('''() => ({timer:advancedTimerSettings, weather:weatherCompensationSettings})''')
    def render_mode(curve, **extra):
        page.evaluate('''data => {
            advancedTimerSettings={enabled:true,test_mode:false,selected_plan_id:'winter',
                plans:[{id:'winter',name:'Winter plan'}],decision:{
                    source:'weather',weather_enabled:true,weather_available:true,weather_preview:false,
                    weather_curve:data.curve,weather_full_day:data.curve===6,
                    weather_extension_minutes:30,reason:'Weather Compensation curve '+data.curve,
                    ...data.extra}};
            updateAdvancedTimerBadge();
        }''', {'curve':curve,'extra':extra})
    for curve in range(1,6):
        render_mode(curve)
        field=page.locator('.woody-burner-timer-field')
        assert len(re.findall(r'Curve '+str(curve)+r'\b',field.inner_text(),re.I))==1,field.inner_text()
        assert not page.locator('#burnerNextSchedule').is_visible()
    render_mode(6)
    assert page.locator('#burnerNextSchedule').inner_text()=='Non-stop'
    assert page.locator('#advancedTimerBurnerBadge').is_visible()
    # An unrelated warning must still be visible in continuous operation.
    render_mode(6,blocked_reason='Controller data unavailable or stale')
    assert page.locator('#burnerControlNotice').inner_text()=='Controller data unavailable or stale'
    render_mode(6,source='weather-last-valid',weather_available=False,using_last_valid_curve=True)
    assert page.locator('#burnerNextSchedule').inner_text()=='Non-stop'
    page.evaluate('''() => {weatherCompensationSettings={enabled:true,available:true,preview_mode:false,
        active_curve:6,full_day:true,generated_at:new Date().toISOString()};}''')
    render_mode(None,evaluation_pending=True,source='timer',weather_enabled=False,
                weather_full_day=False,blocked_reason='Awaiting current engine evaluation',reason='Advanced Timer schedule')
    assert page.locator('#burnerNextSchedule').inner_text()=='Non-stop'
    assert not page.locator('#burnerControlNotice').is_visible()
    page.evaluate('''() => {weatherCompensationSettings.generated_at='2000-01-01T00:00:00Z';updateAdvancedTimerBadge();}''')
    assert 'Non-stop' not in page.locator('.woody-burner-timer-field').inner_text()
    assert 'Awaiting' not in page.locator('.woody-burner-timer-field').inner_text()
    # A real controller warning survives even when the engine is pending.
    render_mode(None,evaluation_pending=True,source='timer',weather_enabled=False,
                blocked_reason='Controller data unavailable or stale')
    assert page.locator('#burnerControlNotice').inner_text()=='Controller data unavailable or stale'
    render_mode(6,source='auto-live',weather_enabled=False)
    assert 'Non-stop' not in page.locator('.woody-burner-timer-field').inner_text()
    render_mode(6,summer_stop_active=True,source='summer-stop',reason='Summer Stop')
    assert page.locator('#summerStopBurnerBadge').is_visible()
    assert 'Non-stop' not in page.locator('.woody-burner-timer-field').inner_text()
    # Even a stale Non-stop decision must not override disabled settings.
    for timer_enabled, weather_enabled in [(True,True),(False,True),(True,False),(False,False)]:
        page.evaluate("enabled => {weatherCompensationSettings={enabled};}", weather_enabled)
        render_mode(6)
        page.evaluate("enabled => {advancedTimerSettings.enabled=enabled;updateAdvancedTimerBadge();}", timer_enabled)
        for badge, label, enabled in [
            ('advancedTimerBurnerBadge','Advanced Timer',timer_enabled),
            ('weatherCompensationBurnerBadge','Weather Compensation',weather_enabled),
        ]:
            locator = page.locator('#'+badge)
            assert locator.is_visible()
            assert locator.inner_text()==label+(': Active' if enabled else ': Inactive')
            assert locator.evaluate('(e)=>getComputedStyle(e).color')==(
                'rgb(74, 222, 128)' if enabled else 'rgb(156, 163, 175)')
        assert page.locator('#burnerNextSchedule').is_visible()==(timer_enabled and weather_enabled)
        if timer_enabled and weather_enabled:
            assert page.locator('#burnerNextSchedule').inner_text()=='Non-stop'
    # Preview, engine warnings and Summer Stop affect control, not configuration.
    page.evaluate("() => {weatherCompensationSettings={enabled:true};}")
    for overrides in [
        {'weather_preview':True},
        {'source':'auto-live','weather_enabled':False,'weather_configured_enabled':True},
        {'source':'summer-stop','summer_stop_active':True},
        {'blocked_reason':'Controller data unavailable or stale'},
    ]:
        render_mode(6, **overrides)
        assert page.locator('#advancedTimerBurnerBadge').inner_text()=='Advanced Timer: Active'
        assert page.locator('#weatherCompensationBurnerBadge').inner_text()=='Weather Compensation: Active'
    # Without the weather API model, use configuration rather than live-control status.
    page.evaluate("() => {weatherCompensationSettings=null;}")
    render_mode(6,source='auto-live',weather_enabled=False,weather_configured_enabled=True)
    assert page.locator('#weatherCompensationBurnerBadge').inner_text()=='Weather Compensation: Active'
    render_mode(6,weather_configured_enabled=False,weather_enabled=False)
    assert page.locator('#weatherCompensationBurnerBadge').inner_text()=='Weather Compensation: Inactive'
    page.evaluate('''models => {advancedTimerSettings=models.timer;weatherCompensationSettings=models.weather;updateAdvancedTimerBadge();}''',saved_models)

    page.evaluate('''() => {advancedTimerSettings.enabled=false; updateAdvancedTimerBadge();}''')
    for id in ['advancedTimerBurnerBadge','weatherCompensationBurnerBadge']:
        assert page.locator('#'+id).is_visible()
        expected = 'rgb(156, 163, 175)' if id=='advancedTimerBurnerBadge' else 'rgb(74, 222, 128)'
        assert page.locator('#'+id).evaluate('(e)=>getComputedStyle(e).color')==expected
    assert page.locator('#burnerExtendedRuntime').count()==0
    page.evaluate('''() => {advancedTimerSettings.enabled=true;advancedTimerSettings.decision.next_transition.on=true;updateAdvancedTimerBadge();}''')
    assert page.locator('#burnerNextSchedule').inner_text()=='Next Start: Mon 22:15'
    page.evaluate('''() => {advancedTimerSettings.decision.blocked_reason='Period locked';updateAdvancedTimerBadge();}''')
    assert page.locator('#burnerControlNotice').inner_text()=='Period locked'
    assert page.locator('#burnerNextSchedule').inner_text()=='Next Start: Mon 22:15'
    page.locator('.woody-burner-alarm-field').focus()
    page.keyboard.press('Enter')
    assert page.locator('.burner-alarm-dialog').is_visible()
    page.keyboard.press('Escape')
    assert not page.locator('.burner-alarm-dialog').is_visible()
    page.evaluate("document.getElementById('burnerAlarm').textContent='None'")
    page.wait_for_timeout(50)
    assert not page.locator('#burnerAlarm').is_visible()
    assert page.locator('#burnerAlarm').text_content()=='None'
    page.evaluate("document.getElementById('burnerAlarm').textContent='Cleaning due'")
    page.wait_for_timeout(50)
    assert page.locator('#burnerAlarm').is_visible()
    # Exact, case-insensitive status colors must not affect values or button appearance.
    for status in ['Running','running','RUNNING','RuNnInG','Stopped','Shut off','Summer stop',
                   'Ignition','Starting','Cleaning','Error','Unknown','Not Running','Running 50%',
                   'PreRunning','Running stopped',' Running','Running ','--','']:
        color=page.evaluate("""status => {
            const element=document.getElementById('burnerStatus');
            const button=document.getElementById('burnerControlButton');
            const snapshot=()=>JSON.stringify({classes:button.className,style:button.getAttribute('style'),
                background:getComputedStyle(button).background,disabled:button.disabled,label:button.textContent,
                live:liveData,decision:burnerIsRunning(status)});
            element.textContent=status;
            const before=snapshot();
            updateBurnerStatusColor();
            return {value:element.textContent,color:getComputedStyle(element).color,unchanged:before===snapshot()};
        }""", status)
        expected='rgb(52, 211, 153)' if status.lower()=='running' else 'rgb(251, 191, 36)'
        assert color=={'value':status,'color':expected,'unchanged':True},(status,color)
    # Exercise the existing button handlers. The route above captures all writes.
    assert not any(path.startswith('/api/v1/controller/') for _,path in commands), commands
    commands.clear()
    page.evaluate("loadLive=async()=>{};burnerPresentation=null")
    approve={'value':True}
    page.on('dialog',lambda dialog: dialog.accept() if approve['value'] else dialog.dismiss())
    page.evaluate("liveData={mode:'Stopped'};updateBurnerControlButton()")
    page.locator('#burnerControlButton').click()
    page.wait_for_function('!burnerCommandBusy')
    assert commands==[('POST','/api/v1/controller/burner/start')],commands
    page.evaluate("liveData={mode:'Running'};updateBurnerControlButton()")
    page.locator('#burnerControlButton').click()
    page.wait_for_function('!burnerCommandBusy')
    assert commands[-1]==('POST','/api/v1/controller/burner/stop'),commands
    approve['value']=False
    page.evaluate("liveData={mode:'Stopped'};updateBurnerControlButton()")
    page.locator('#burnerControlButton').click()
    assert len(commands)==2,'Cancelled confirmation sent a command'
    assert not errors,errors
    # Parse every inline script, including ones after the closing HTML tag.
    for i,script in enumerate(re.findall(r'<script\b[^>]*>(.*?)</script>',html,re.S|re.I)):
        page.evaluate('(s)=>{new Function(s)}',script)
    (artifacts/'burner-browser.json').write_text(json.dumps({'layouts':result,'page_errors':errors},indent=2),encoding='utf-8')
    print('PASS: nine widths, preserved Start width, content-sized Alarm width, inline cleaning warning, exact status colors, labels, plan/curve, extension, schedule/locks, alarms, start/stop/cancel handlers and JS syntax; all API writes mocked')
    # Presentation must fit the existing status fields without resizing cards.
    for design,width in ((d,w) for d in ('classic','visual') for w in (320,390,768,1440)):
        page.evaluate("d=>{document.getElementById('burnerClassicBody').style.display=d==='classic'?'block':'none';document.getElementById('burnerVisualBody').style.display=d==='visual'?'block':'none'}",design)
        page.set_viewport_size({'width':width,'height':1000})
        before=page.locator('.burner-modern-card').bounding_box()
        page.evaluate("burnerPresentation={state:'waiting_heat',label:'Venter på varmebehov',temperature:70,start_threshold:67,blocked:true,mode:'Stopped'};applyBurnerPresentation()")
        assert page.locator('.burner-wait-label').text_content()=='Venter på varmebehov'
        assert '67.0' in page.locator('#burnerHeatWait').text_content()
        assert page.locator('#burnerControlButton').is_disabled()
        after=page.locator('.burner-modern-card').bounding_box()
        assert abs(before['height']-after['height'])<1,(width,before,after)
    print('PASS: waiting presentation, dynamic threshold, blocked START and unchanged card height')
    browser.close()
