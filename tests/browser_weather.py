"""Exercise the production weather form in an isolated browser, without app APIs."""
from pathlib import Path
import json
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright
from browser_support import launch_browser

root = Path(__file__).resolve().parents[1]
source = (root / 'web/src/scripts/application/01-weather.js').read_text()
css = (root / 'web/src/styles/23-weather-compensation-ui.css').read_text()
curves = [dict(to_temp=t, before_minutes=0, after_minutes=i*30, full_day=i==5)
          for i, t in enumerate([12, 8, 7, 6, 5.5, 5])]

with sync_playwright() as pw:
    browser = launch_browser(pw)
    page = browser.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    def route(request):
        values = parse_qs(urlparse(request.request.url).query)
        if 'curve6_to' in values:
            for index in [4, 5]:
                curves[index]['to_temp'] = float(values['curve6_to'][0])
        request.fulfill(body=json.dumps({'settings': {'curves': curves, 'summer_stop_temp': 18}}),
                        content_type='application/json')
    page.route('**/*', route)
    page.goto('http://woody.test/')
    page.set_content('<style>' + css + '</style><table class="weather-curve-table">'
                     '<tbody id="weatherCurveRows"></tbody></table>')
    page.add_script_tag(content='''const API="/api/v1";
        async function loadAdvancedTimerSettings() {}
        function updateAdvancedTimerBadge() {}
        function updateBurnerNextSchedule() {}
    ''')
    page.add_script_tag(content=source)
    page.evaluate('''curves => {
        weatherCompensationSettings = {settings: {curves, summer_stop_temp: 18}};
        renderWeatherCompensationSettings();
    }''', curves)
    fifth, sixth = page.locator('#weatherCurveTemp5'), page.locator('#weatherCurveTemp6')
    assert fifth.input_value() == sixth.input_value() == '5'
    assert fifth.evaluate('(e) => e.readOnly && e.getAttribute("aria-readonly") === "true"')
    assert not sixth.evaluate('(e) => e.readOnly')
    assert fifth.evaluate('(e) => getComputedStyle(e).borderStyle') == 'dashed'
    # Actual typing cannot alter Curve 5.
    fifth.focus()
    fifth.press('ArrowUp')
    fifth.press('7')
    assert fifth.input_value() == '5'
    for value in ['4.5', '5.5', '-2', '', '5']:
        sixth.fill(value)
        assert fifth.input_value() == value
    # Save must use current Non-stop even with stale server settings or DOM tampering.
    sixth.fill('4.5')
    fifth.evaluate('(e) => e.value = "79"')
    with page.expect_request('**/settings/weather-compensation/config?*') as request:
        page.evaluate('saveWeatherCurves()')
    values = parse_qs(urlparse(request.value.url).query)
    assert values['curve5_to'] == values['curve6_to'] == ['4.5'], values
    assert fifth.input_value() == '4.5'
    assert values['curve5_after'] == ['120']
    assert fifth.evaluate('(e) => e.readOnly')
    assert not errors, errors
    browser.close()
print('Weather Curve 5 browser checks passed.')
