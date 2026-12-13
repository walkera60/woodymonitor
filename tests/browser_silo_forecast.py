"""Render the forecast in mobile and desktop viewports with one shared API snapshot."""
from pathlib import Path
import re
from playwright.sync_api import sync_playwright

SILO_SCRIPT = open("web/src/scripts/application/12-silo.js", encoding="utf-8").read()
SETTINGS_SCRIPT = open("web/src/scripts/application/14-controller-settings.js", encoding="utf-8").read()
SAVE_REFILL_FUNCTION = re.search(
    r"(?ms)^async function saveSiloRefill\(\) \{.*?^\}", SETTINGS_SCRIPT
).group(0)
HTML = """<!doctype html><html><body>
<div id="siloDailyConsumption"></div><div id="siloLastRefill"></div>
<div id="siloEmptyDate"></div><div id="siloDaysRemaining"></div>
<canvas id="siloForecastChart"></canvas>
</body></html>"""

SNAPSHOT = {
    "generated_at": "2026-11-21T11:20:00+00:00",
    "timezone": "Europe/Copenhagen",
    "current_kg": 180,
    "current_timestamp": "2026-11-21T11:19:30+00:00",
    "current_fresh": True,
    "history": [
        {"timestamp": "2026-11-18T12:00:00+00:00", "value": 11},
        {"timestamp": "2026-11-18T18:00:00+00:00", "value": 8},
    ],
    "last_refill_at": None,
    "refill_documented": False,
    "daily_consumption_kg": 15.83,
    "estimated_empty_at": "2026-12-02T20:10:00+00:00",
    "days_remaining": 11.37,
}

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(executable_path="/usr/bin/chromium", headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
    results = []
    for width in (390, 1440):
        page = browser.new_page(viewport={"width": width, "height": 900}, timezone_id="Europe/Copenhagen")
        page.set_content(HTML)
        result = page.evaluate("""async ({source, snapshot}) => {
            const API = '/api/v1';
            let siloForecastChart = null;
            let siloForecastBusy = false;
            window.__chartConfigs = [];
            window.Chart = function(_ctx, config) {
                window.__chartConfigs.push(config);
                this.destroy = () => {};
            };
            window.fetch = async () => ({ok:true, json:async()=>snapshot});
            window.confirm = () => false;
            const run = new Function('API','siloForecastChart','siloForecastBusy',
                source + '\\nreturn updateSiloForecast().then(() => ({'
                + 'daily:document.getElementById("siloDailyConsumption").textContent,'
                + 'refill:document.getElementById("siloLastRefill").textContent,'
                + 'empty:document.getElementById("siloEmptyDate").textContent,'
                + 'days:document.getElementById("siloDaysRemaining").textContent,'
                + 'axisMin:window.__chartConfigs.at(-1).options.scales.x.min,'
                + 'datasets:window.__chartConfigs.at(-1).data.datasets.map(d=>d.data)'
                + '}));');
            return await run(API, siloForecastChart, siloForecastBusy);
        }""", {"source": SILO_SCRIPT, "snapshot": SNAPSHOT})
        assert result["daily"] == "15.83", result
        assert result["refill"] == "--", result
        assert result["days"] == "12", result
        actual, forecast = result["datasets"]
        assert actual == [{"x": 1795260000000, "y": 180}], result
        assert actual[-1] == forecast[0], result
        assert forecast[0]["y"] == 180 and forecast[-1]["y"] == 0, result
        assert result["axisMin"] == 1795260000000, result
        results.append(result)

        documented = dict(SNAPSHOT)
        documented.update(
            refill_documented=True,
            last_refill_at="2026-11-19T18:30:00+00:00",
            last_refill_level_kg=212,
            history=[
                {"timestamp":"2026-11-19T18:30:00+00:00","value":212},
                {"timestamp":"2026-11-20T18:30:00+00:00","value":196},
            ],
        )
        filled = page.evaluate("""async ({source, snapshot}) => {
            const API='/api/v1'; let siloForecastChart=null; let siloForecastBusy=false;
            window.__chartConfigs=[];
            window.Chart=function(_ctx,config){window.__chartConfigs.push(config);this.destroy=()=>{};};
            window.fetch=async()=>({ok:true,json:async()=>snapshot}); window.confirm=()=>false;
            const run=new Function('API','siloForecastChart','siloForecastBusy',source+
                '\\nreturn updateSiloForecast().then(()=>({refill:document.getElementById("siloLastRefill").textContent,'+
                'axisMin:window.__chartConfigs.at(-1).options.scales.x.min,'+
                'actual:window.__chartConfigs.at(-1).data.datasets[0].data,'+
                'forecast:window.__chartConfigs.at(-1).data.datasets[1].data}));');
            return await run(API,siloForecastChart,siloForecastBusy);
        }""", {"source": SILO_SCRIPT, "snapshot": documented})
        assert filled["refill"].endswith("212 kg"), filled
        assert filled["axisMin"] == 1795113000000, filled
        assert [point["y"] for point in filled["actual"]] == [212,196,180], filled
        assert filled["actual"][-1] == filled["forecast"][0], filled
        assert filled["forecast"][0]["y"] == 180, filled
        page.close()
    assert results[0] == results[1], "mobile and desktop rendered different snapshots"

    template = open("web/src/index.html", encoding="utf-8").read()
    assert 'siloRecordRefill' not in template and 'Record refill' not in template
    save_page = browser.new_page()
    save_page.set_content("""<input id="siloRefillKg" value="212"><button id="siloRefillSave">Save</button><small id="siloRefillStatus"></small>""")
    save_result = save_page.evaluate("""async ({source}) => {
        const calls=[]; let liveLoads=0, forecastLoads=0;
        window.fetch=async(url,options)=>{
            calls.push({url,method:options.method});
            const matches=calls.length===1;
            return {ok:true,json:async()=>matches
                ? {value:'212',refill_recorded:true}
                : {value:'195',refill_recorded:false,refill_pending:true,refill_error:'Controller read-back did not match'}};
        };
        const run=new Function('loadLive','updateSiloForecast',source+'\\nreturn saveSiloRefill();');
        await run(async()=>{liveLoads++;},async()=>{forecastLoads++;});
        const success={status:document.getElementById('siloRefillStatus').textContent,
            input:document.getElementById('siloRefillKg').value,calls:calls.slice(),liveLoads,forecastLoads};
        document.getElementById('siloRefillKg').value='195';
        await run(async()=>{liveLoads++;},async()=>{forecastLoads++;});
        return {success,mismatch:{status:document.getElementById('siloRefillStatus').textContent,
            input:document.getElementById('siloRefillKg').value,calls:calls.slice()}};
    }""", {"source": SAVE_REFILL_FUNCTION})
    assert "genopfyldning registreret" in save_result["success"]["status"], save_result
    assert save_result["success"]["input"] == "", save_result
    assert len(save_result["success"]["calls"]) == 1
    assert "/controller/settings/magazine_content?value=212&refill=true" in save_result["success"]["calls"][0]["url"]
    assert save_result["mismatch"]["input"] == "", save_result
    assert "afventer stabile controlleraflæsninger" in save_result["mismatch"]["status"], save_result
    assert len(save_result["mismatch"]["calls"]) == 2
    assert all("settings/silo/refill" not in call["url"] for call in save_result["mismatch"]["calls"])
    save_page.close()
    browser.close()
print("PASS: current-period chart, documented refill anchor, automatic refill-on-content-save with verified read-back, no separate Record refill button")
