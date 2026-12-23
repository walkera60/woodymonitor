"""Mobile startup scheduling and lazy Excel loader, with no network or burner."""
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_support import launch_browser

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'web/src/scripts/application'
startup = (APP / '15-startup.js').read_text()
navigation = (APP / '11-navigation.js').read_text().split('/* ============================================================')[0]
history = (APP / '04-history.js').read_text()
excel = history[history.index('let excelLibraryPromise'):history.index('async function exportHistoryExcel')]
names = ['loadLive','loadStatus','loadSystemStatus','updateSiloForecast','updateAutoUpdateButtons',
         'loadHistoryParameters','loadControllerSettings','loadMqttSettings','loadFeederSettings',
         'loadTimezoneSettings','loadCleaningSettings','loadCleaningAnalysis','loadAdvancedTimerSettings',
         'loadTimerHeatOverlay','loadWeatherCompensationStatus','loadHomeAssistantSettings',
         'loadSiloCapacity','loadPelletPrice','runGraphAutoUpdate','updatePelletChart',
         'loadActivityLog','updateHistoryChart']

with sync_playwright() as pw:
    browser = launch_browser(pw)
    page = browser.new_page(viewport={'width':390,'height':844}, is_mobile=True, has_touch=True)
    page.clock.install()
    page.route('https://woody.test/**', lambda route: route.fulfill(status=200, content_type='application/javascript', body='window.XLSX={};'))
    page.set_content('<meta name="woody-xlsx-url" content="https://woody.test/xlsx.js">' +
                     ''.join('<section class="page'+(' active' if n=='dashboard' else '')+'" id="page-'+n+'"></section>' for n in ('dashboard','consumption','settings','log')))
    page.evaluate('names => {window.calls=[]; names.forEach(name => window[name]=async (...args)=>{calls.push(name); return {}});}', names)
    page.add_script_tag(content=navigation+'\n'+startup+'\n'+excel)
    calls = page.evaluate('calls')
    assert calls[0]=='loadLive', calls
    assert 'loadActivityLog' not in calls
    assert 'loadControllerSettings' not in calls
    assert 'loadHistoryParameters' not in calls
    page.clock.fast_forward(1000)
    assert 'loadHistoryParameters' in page.evaluate('calls')
    page.clock.fast_forward(10000)
    assert 'loadActivityLog' not in page.evaluate('calls')
    page.evaluate("showPage('settings')")
    assert 'loadControllerSettings' in page.evaluate('calls')
    page.evaluate("showPage('dashboard');showPage('settings')")
    assert page.evaluate("calls.filter(v=>v==='loadControllerSettings').length")==1
    page.evaluate("showPage('log')")
    page.clock.fast_forward(100)
    assert page.evaluate("calls.filter(v=>v==='loadActivityLog').length")==1
    page.clock.fast_forward(10000)
    assert page.evaluate("calls.filter(v=>v==='loadActivityLog').length")==2
    page.evaluate("showPage('dashboard')")
    page.clock.fast_forward(10000)
    assert page.evaluate("calls.filter(v=>v==='loadActivityLog').length")==2
    assert page.evaluate("typeof XLSX==='undefined'")
    page.evaluate("async()=>await Promise.all([loadExcelLibrary(),loadExcelLibrary()])")
    assert page.evaluate("typeof XLSX!=='undefined'")
    assert page.locator('script[src="https://woody.test/xlsx.js"]').count()==1
    browser.close()
print('Mobile startup scheduling and on-demand Excel library: PASS')
