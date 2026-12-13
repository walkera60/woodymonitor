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
    page.add_style_tag(content='* {animation:none!important;transition:none!important}')
    checks=[]
    for design in ('classic','visual'):
        page.evaluate("d=>{document.getElementById('burnerClassicBody').style.display=d==='classic'?'block':'none';document.getElementById('burnerVisualBody').style.display=d==='visual'?'block':'none'}",design)
        assert page.locator('#burner'+design.title()+'Body').is_visible()
        for width in (320,390,768,1440):
            page.set_viewport_size({'width':width,'height':1000})
            page.evaluate("burnerPresentation={state:'stopped',label:'Stopped',temperature:null,start_threshold:null,blocked:false,mode:'Stopped'};liveData={mode:'Stopped'};updateBurnerControlButton();applyBurnerPresentation()")
            before=page.locator('.burner-modern-card').bounding_box()
            page.evaluate("burnerPresentation={state:'waiting_heat',label:'Venter p\u00e5 varmebehov',temperature:70,start_threshold:67,blocked:true,mode:'Stopped'};applyBurnerPresentation()")
            assert page.locator('#burnerHeatWait').evaluate('(e)=>e.scrollHeight<=e.clientHeight && e.scrollWidth<=e.clientWidth')
            assert page.locator('.burner-wait-label').text_content()=='Venter p\u00e5 varmebehov'
            assert '67.0' in page.locator('#burnerHeatWait').text_content()
            assert page.locator('#burnerControlButton').is_disabled()
            after=page.locator('.burner-modern-card').bounding_box()
            assert abs(before['height']-after['height'])<1,(design,width,before,after)
            assert abs(before['width']-after['width'])<1
            checks.append({'design':design,'width':width,'height':after['height']})
            if width in (320,1440):page.screenshot(path=str(artifacts/('burner-wait-'+design+'-'+str(width)+'.png')))
    page.evaluate("burnerPresentation={state:'starting',label:'Starting 1',blocked:true,mode:'Starting 1'};applyBurnerPresentation()")
    assert page.locator('#burnerStatus').text_content()=='Starting 1'
    page.evaluate("burnerPresentation={state:'unknown',label:'Ukendt status',blocked:true,mode:null};applyBurnerPresentation()")
    assert page.locator('#burnerControlButton').is_disabled()
    assert commands==[],commands
    assert not errors,errors
    for script in re.findall(r'<script\b[^>]*>(.*?)</script>',html,re.S|re.I):page.evaluate('(s)=>{new Function(s)}',script)
    (artifacts/'burner-wait-browser.json').write_text(json.dumps({'checks':checks,'page_errors':errors,'writes':commands},indent=2))
    print('PASS waiting: both layouts, four widths, unchanged card dimensions, dynamic threshold, unknown status, Starting 1, JS syntax, zero API writes')
    browser.close()
