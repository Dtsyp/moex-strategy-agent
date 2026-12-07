"""Build a self-contained viewer of previously computed and verified scenarios."""

import argparse
import json
from datetime import date
from math import isfinite
from pathlib import Path
import re


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def _project_leg(leg):
    keys = ("return_pct", "max_drawdown_pct", "annualized_return_pct", "peak_date", "trough_date",
            "recovery_date", "closed_trades", "open_qty")
    result = {k: leg[k] for k in keys}
    for key in ("return_pct", "max_drawdown_pct", "open_qty"):
        if not _finite(result[key]):
            raise ValueError(f"Некорректное значение {key}")
    if result["annualized_return_pct"] is not None and not _finite(result["annualized_return_pct"]):
        raise ValueError("Некорректная годовая экстраполяция")
    if type(result["closed_trades"]) is not int or result["closed_trades"] < 0:
        raise ValueError("Некорректный счётчик сделок")
    points = [{"date": row["date"], "equity": row["equity"]} for row in leg["equity"]]
    if len(points) < 2 or points[0]["date"] != "initial":
        raise ValueError("Пустая кривая капитала или отсутствует начальная точка")
    days = [date.fromisoformat(row["date"]) for row in points[1:]]
    if days != sorted(set(days)) or any(not _finite(p["equity"]) or p["equity"] <= 0 for p in points):
        raise ValueError("Некорректная кривая капитала")
    result["equity"] = points
    result["fills"] = []
    for fill in leg["fills"]:
        if fill["side"] not in ("buy", "sell") or not all(_finite(fill[k]) for k in ("price", "qty", "commission")):
            raise ValueError("Некорректное исполнение")
        result["fills"].append({k: fill[k] for k in ("fill_date", "signal_date", "side", "price", "qty", "commission")})
    return result


def _scenario(path, symbol, window):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        verification = payload["verification"]
        if not isinstance(verification, dict):
            raise ValueError("Отсутствует протокол сверки")
        if verification["status"] != "passed":
            diff = verification.get("first_difference")
            diff = diff if isinstance(diff, dict) else {}
            return {"error": f"Сверка не пройдена. Первое расхождение: {diff.get('date') or 'итог'}, "
                             f"{diff.get('path') or 'диагностика отсутствует'}."}
        rule = payload["rule"]
        if (rule["symbol"] != symbol or rule["window"] != window or rule["kind"] != "close_above_sma"
                or rule["on_equal"] != "cash"):
            raise ValueError("Параметры результата расходятся с ожидаемым правилом")
        first, last = date.fromisoformat(rule["from"]), date.fromisoformat(rule["to"])
        if first > last:
            raise ValueError("Некорректный период")
        if payload["data_mode"] not in ("market", "fixture", "synthetic_fixture"):
            raise ValueError("Неизвестное происхождение цен")
        if not re.fullmatch(r"[0-9a-f]{64}", payload["data_sha256"]):
            raise ValueError("Отсутствует SHA-256 ряда")
        settings = {k: payload["settings"][k] for k in ("cash", "fee", "slippage", "dividends")}
        if not all(_finite(settings[k]) for k in ("cash", "fee", "slippage")):
            raise ValueError("Некорректные настройки симуляции")
        result = {k: payload[k] for k in ("run_id", "parse_mode", "data_mode", "data_sha256")}
        result.update(rule={k: rule[k] for k in ("symbol", "window", "from", "to", "on_equal", "kind")},
                      settings=settings, strategy=_project_leg(payload["strategy"]),
                      buy_hold=_project_leg(payload["buy_hold"]))
        dates = [p["date"] for p in result["strategy"]["equity"]]
        if dates != [p["date"] for p in result["buy_hold"]["equity"]]:
            raise ValueError("Кривые относятся к разным сессиям")
        return result
    except FileNotFoundError:
        return {"error": "Файл прогона отсутствует."}
    except (KeyError, TypeError, ValueError, OSError) as error:
        return {"error": f"Результат недоступен: {error}"}


def build(runs, output):
    scenarios = {f"{s}-{n}": _scenario(runs / f"{s}-{n}.json", s, n)
                 for s in ("SBER", "GAZP") for n in (2, 5, 10)}
    # Inline JSON inside a script element must never contain a literal '<'.
    serialized = json.dumps(scenarios, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c")
    output.write_text(PAGE.replace("@@SCENARIOS@@", serialized), encoding="utf-8")


PAGE = '''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MOEX Strategy Agent · просмотр бэктеста</title>
<style>
:root{color-scheme:light;--ink:#15282b;--muted:#4f6266;--line:#cad6d4;--bg:#f6f8f5;--green:#006d60;--amber:#956019}
*{box-sizing:border-box}body{margin:0;background:var(--bg);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink)}
main{max-width:1024px;margin:auto;padding:32px clamp(14px,4vw,50px) 50px}h1,h2,h3{line-height:1.2;text-wrap:balance}
h1{font-size:clamp(27px,5vw,44px);margin:0;letter-spacing:-.04em}h2{font-size:24px;margin:0 0 10px}h3{font-size:18px}
p{margin:6px 0 14px}header{border-bottom:2px solid var(--ink);padding-bottom:14px;margin-bottom:22px}
header p,.sub{color:var(--muted);max-width:78ch}.controls,.bar,.legend{display:flex;gap:14px;align-items:flex-end;flex-wrap:wrap}
label{display:grid;gap:3px;font-weight:600}.controls select,.controls button,.bar button{border:1px solid #869b96;border-radius:5px;padding:9px 13px;min-height:42px;background:#fff;color:var(--ink);font:inherit}
button{cursor:pointer}.controls button{background:var(--green);color:#fff;border-color:var(--green);font-weight:650}
button:disabled{opacity:.5;cursor:not-allowed}button:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #4266ac;outline-offset:2px}
.rules,.panel{padding:clamp(14px,3vw,24px);border:1px solid var(--line);border-radius:8px;background:#fff;margin:14px 0}
.rules p:last-child,.panel p:last-child{margin-bottom:0}.rules strong{font-size:18px}.notice{color:var(--muted)}
.bar{justify-content:space-between;align-items:center}.bar div{display:flex;gap:4px}.bar button{padding:3px 10px;min-height:34px;font-size:14px}
.bar button[aria-pressed=true]{background:var(--ink);color:#fff}.legend{font-size:14px;color:var(--muted);gap:18px;align-items:center;margin-top:8px}
.legend span:before{content:"";display:inline-block;width:23px;height:0;vertical-align:middle;border-top:3px solid var(--green);margin-right:6px}
.legend span+span:before{border-color:var(--amber);border-top-style:dashed}
svg{width:100%;height:clamp(230px,33vw,320px);display:block;margin:7px 0}
table{width:100%;border-collapse:collapse;font-size:15px;line-height:1.35;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:9px 6px;vertical-align:top;border-bottom:1px solid #dfe6e3}
th{font-weight:650}thead{background:#f4f7f4}th:first-child,td:first-child{text-align:left}tr:last-child>td{border-bottom:0}
.scroll{overflow-x:auto}.trades{min-width:650px}.metric{width:39%}details{margin:10px 0}summary{cursor:pointer;font-weight:650}
.foot{overflow-wrap:anywhere;color:var(--muted);font-size:14px;margin:16px 0}section[hidden]{display:none}
@media(max-width:500px){.rules,.panel{padding:12px}.metric{width:36%}td,th{font-size:13px;padding:8px 3px}.controls{gap:9px}.bar h2{margin-bottom:4px}}
@media print{button,select,.controls,.bar div{display:none}main{padding:0}.panel{break-inside:avoid}.scroll{overflow:visible}}
</style></head><body><main>
<header><h1>MOEX Strategy Agent</h1><p>Офлайн-просмотр сохранённых бэктестов. Выберите акцию и окно средней. Для ввода нового правила на русском и вызова модели откройте приложение Streamlit.</p></header>
<section aria-label="Выбор торгового правила">
<div class="controls"><label>Акция<select id="symbol"><option value="SBER">SBER · Сбербанк</option><option value="GAZP">GAZP · Газпром</option></select></label>
<label>Окно SMA<select id="window"><option>2</option><option selected>5</option><option>10</option></select></label></div>
<div class="rules"><strong id="rule"></strong><p id="period"></p><p id="terms" class="sub"></p></div>
<div class="controls"><button id="confirm">Подтвердить и показать результат</button></div>
<p id="state" class="notice" role="status"></p></section>
<section id="report" hidden aria-label="Результат подтверждённого прогона">
<div class="panel"><div class="bar"><h2 id="chartTitle">Капитал на закрытии</h2><div aria-label="График">
<button id="capital" aria-pressed="true">Капитал</button><button id="draw" aria-pressed="false">Просадка</button></div></div>
<div class="legend"><span>Стратегия</span><span>Купить и держать</span></div>
<svg id="chart" role="img"></svg><p id="chartHint" class="sub"></p></div>
<div class="panel"><h2>Результат за период</h2><table><thead><tr><th class="metric">Метрика</th><th>Стратегия</th><th>Купить и держать</th></tr></thead><tbody id="metrics"></tbody></table></div>
<div class="panel"><h2>Исполнения</h2><details><summary id="strades"></summary><div id="strategyTrades" class="scroll"></div></details>
<details><summary id="htrades"></summary><div id="holdTrades" class="scroll"></div></details></div>
<div class="panel"><h2>Сверка и ограничения</h2><p id="verify"></p><p>Просадка считается от предыдущего максимума капитала, включая начальный капитал. Дробные акции, без плеча и налогов. Незакрытая позиция оценивается по последнему закрытию. Поиск новостей в этом демо выключен.</p><p>Исторический результат не гарантирует будущую доходность. Не инвестиционная рекомендация.</p>
<details><summary>Происхождение расчёта</summary><div id="trace" class="foot"></div></details></div></section>
<noscript>Для подтверждения и просмотра графиков включите JavaScript.</noscript>
</main><script type="application/json" id="dataset">@@SCENARIOS@@</script>
<script>
"use strict";
const runs=JSON.parse(document.getElementById("dataset").textContent);
const $=id=>document.getElementById(id), ns="http://www.w3.org/2000/svg";
const number=(v,d=2)=>new Intl.NumberFormat("ru-RU",{maximumFractionDigits:d}).format(v);
const pct=v=>v==null?"не определена":number(v,3)+" %";
const money=v=>number(v)+" ₽";
const day=s=>s==="initial"?"до первого открытия":s?String(s).split("-").reverse().join("."):"—";
const mode=m=>({live:"новый вызов модели в сохранённом прогоне",replay:"воспроизведение записи модели",template:"шаблон",fixture:"учебный пример",formal:"готовое формализованное правило"})[m]||m;
const dataMode=m=>m==="market"?"исторический ряд":"синтетический учебный ряд";
const pick=()=>runs[$("symbol").value+"-"+$("window").value];
function txt(id,t){$(id).textContent=t}
function element(tag,value){const x=document.createElement(tag);x.textContent=value;return x}
function init(){
 const r=pick(), symbol=$("symbol").value, n=$("window").value;
 $("report").hidden=true;$("confirm").disabled=!!r.error;
 txt("rule",symbol+" · Держать акцию, пока закрытие строго выше простой средней за "+n+" сессий. При равенстве и ниже держать деньги.");
 if(r.error){txt("period","");txt("terms","");txt("state",r.error);return}
 txt("period",day(r.rule.from)+" — "+day(r.rule.to)+" · "+dataMode(r.data_mode)+". Сигнал после закрытия, исполнение на следующем открытии.");
 const s=r.settings;
 const dividends=({excluded:"без дивидендов",false:"без дивидендов",none:"без дивидендов"})[s.dividends]||String(s.dividends);
 txt("terms","Начальный капитал "+money(s.cash)+", комиссия "+pct(s.fee*100)+" и проскальзывание "+pct(s.slippage*100)+" на каждой стороне, "+dividends+". Разбор правила: "+mode(r.parse_mode)+".");
 txt("state","Проверьте условия перед просмотром сохранённого результата.");
}
function svg(tag,attrs,text){
 const node=document.createElementNS(ns,tag);for(const [key,value] of Object.entries(attrs))node.setAttribute(key,value);
 if(text!==undefined)node.textContent=text;return node;
}
let drawdown=false;
function draw(){
 if($("report").hidden)return;
 const r=pick(), graph=$("chart");
 const width=Math.max(265,Math.round(graph.clientWidth)),height=Math.max(215,Math.round(graph.clientHeight));
 const left=width<550?55:76,right=12,top=20,bottom=30,w=width-left-right,h=height-top-bottom;
 graph.replaceChildren();graph.setAttribute("viewBox","0 0 "+width+" "+height);
 const title=drawdown?"Просадка от предыдущего максимума":"Капитал на закрытии";
 graph.setAttribute("aria-label",title+" для стратегии и удержания по торговым сессиям");txt("chartTitle",title);
 graph.append(svg("title",{},title+" для стратегии и удержания"));
 const sets=[r.strategy.equity,r.buy_hold.equity].map(series=>{
   let peak=series[0].equity;return series.map(p=>{peak=Math.max(peak,p.equity);return drawdown?100*(p.equity/peak-1):p.equity});
 });
 const vals=sets.flat();let min=Math.min(...vals),max=Math.max(...vals);
 const pad=(max-min)*.07 || (drawdown?1:Math.max(1,max*.005));
 min-=pad;max=drawdown?0:max+pad;
 const count=sets[0].length, x=i=>left+w*i/(count-1), y=v=>top+h*(max-v)/(max-min);
 for(let i=0;i<=4;i++){
   const v=min+(max-min)*i/4, row=y(v);
   graph.append(svg("line",{x1:left,x2:width-right,y1:row,y2:row,stroke:"#dce4e1"}));
   const label=drawdown?number(v,1)+"%":(max>=10000?number(v/1000,1)+" тыс.":number(v,1));
   graph.append(svg("text",{x:left-6,y:row+4,"text-anchor":"end",fill:"#41585a","font-size":"11"},label));
 }
 sets.forEach((values,j)=>{
   const coords=values.map((v,i)=>(i?"L":"M")+x(i).toFixed(2)+" "+y(v).toFixed(2)).join(" ");
   graph.append(svg("path",{d:coords,fill:"none",stroke:j?"#956019":"#006d60","stroke-width":j?2.2:2.7,"stroke-dasharray":j?"6 4":"none","stroke-linejoin":"round"}));
 });
 const days=r.strategy.equity, indices=width>=530?[0,Math.floor((count-1)/2),count-1]:[0,count-1];
 for(const i of new Set(indices)){
   graph.append(svg("text",{x:x(i),y:height-7,"text-anchor":i===0?"start":i===count-1?"end":"middle",fill:"#41585a","font-size":"11"},i===0?"Старт":day(days[i].date)));
 }
 txt("chartHint",drawdown?"Ноль означает текущий максимум. Чем ниже кривая, тем больше снижение капитала.":"По горизонтали — торговые сессии. Начальная точка показывает капитал до первого открытия.");
 $("capital").setAttribute("aria-pressed",String(!drawdown));$("draw").setAttribute("aria-pressed",String(drawdown));
}
function fillTable(leg,target){
 const box=$(target);box.replaceChildren();
 if(!leg.fills.length){box.append(element("p","За период исполнений нет."));return}
 const t=element("table","");t.className="trades";
 const head=t.createTHead().insertRow();
 for(const col of ["Сигнал","Исполнение","Сторона","Цена","Акции","Комиссия"])head.append(element("th",col));
 const body=t.createTBody();
 for(const f of leg.fills){
  const row=body.insertRow();
  for(const v of [f.signal_date?day(f.signal_date):"По плану удержания",day(f.fill_date),f.side==="buy"?"Покупка":"Продажа",money(f.price),number(f.qty,5),money(f.commission)])
     row.append(element("td",v));
 }
 box.append(t);
}
function confirmRule(){
 const r=pick();if(r.error)return;
 $("report").hidden=false;$("confirm").disabled=true;drawdown=false;
 txt("state","Подтверждено. Показан сохранённый расчёт: "+r.rule.symbol+", SMA("+r.rule.window+").");
 for(const d of $("report").querySelectorAll("details"))d.open=false;
 const metrics=[
 ["Конечный капитал",l=>money(l.equity.at(-1).equity)],["Доходность",l=>pct(l.return_pct)],
 ["Годовая экстраполяция",l=>pct(l.annualized_return_pct)],["Максимальная просадка",l=>pct(l.max_drawdown_pct)],
 ["Пик перед просадкой",l=>day(l.peak_date)],["Дно просадки",l=>day(l.trough_date)],
 ["Восстановление",l=>l.trough_date?(l.recovery_date?day(l.recovery_date):"до конца периода не было"):"—"],
 ["Завершённые сделки",l=>String(l.closed_trades)],["Исполнения",l=>String(l.fills.length)],
 ["Остаток акций",l=>number(l.open_qty,5)],["Комиссии за период",l=>money(l.fills.reduce((a,b)=>a+b.commission,0))]
 ];
 $("metrics").replaceChildren();
 for(const [label,get] of metrics){const row=element("tr","");for(const v of [label,get(r.strategy),get(r.buy_hold)])row.append(element("td",v));$("metrics").append(row)}
 txt("strades","Стратегия · "+r.strategy.fills.length);txt("htrades","Купить и держать · "+r.buy_hold.fills.length);
 fillTable(r.strategy,"strategyTrades");fillTable(r.buy_hold,"holdTrades");
 txt("verify","В сохранённом прогоне два независимых расчёта согласовались по журналам, кривым и метрикам обеих стратегий.");
 txt("trace","ID прогона: "+r.run_id+" · Режим разбора: "+mode(r.parse_mode)+" · Данные: "+dataMode(r.data_mode)+" · SHA-256: "+r.data_sha256);
 draw();
}
$("confirm").addEventListener("click",confirmRule);$("symbol").addEventListener("change",init);$("window").addEventListener("change",init);
$("capital").addEventListener("click",()=>{drawdown=false;draw()});$("draw").addEventListener("click",()=>{drawdown=true;draw()});
window.addEventListener("resize",draw);init();
</script></body></html>'''


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--runs", type=Path, required=True)
    args.add_argument("--output", type=Path, required=True)
    options = args.parse_args()
    build(options.runs, options.output)
