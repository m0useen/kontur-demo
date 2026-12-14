from datetime import datetime
from html import escape
from pathlib import Path
from booking import connect, respond, MSK

db = connect(":memory:")
now = int(datetime(2026,12,17,9,0,tzinfo=MSK).timestamp())
ts = now+6*3600
panels = []
for title, action in [
    ("Выбор услуги","services"), ("Выбор времени","time:both:a:20261217"),
    ("Заявка клиента",f"book:both:a:{ts}"), ("Решение администратора","desk:1"),
    ("Ответ клиенту","ok:1")]:
    body, rows = respond(db,1,action,now)
    keys = "".join("<div>" + "".join(f"<span>{escape(t)}</span>" for t,_ in row) + "</div>" for row in rows)
    panels.append(f'<section><h3>0{len(panels)+1} &nbsp; / &nbsp; {title}</h3><article>{body}</article>{keys}</section>')
db.close()
page = """<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Контур • Запись в Telegram</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f6f3eb;color:#172e2a;font:16px/1.45 'Segoe UI',sans-serif}
main{max-width:1120px;margin:auto;padding:5vw 28px}header,footer{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
header{font-weight:700;letter-spacing:2px;font-size:13px;border-bottom:1px solid #b4beb8;padding-bottom:18px}
h1{font-size:clamp(35px,5vw,68px);letter-spacing:-.05em;line-height:1.04;margin:36px 0 18px}
p{max-width:620px;font-size:18px}nav{display:flex;flex-wrap:wrap;gap:7px;margin:32px 0 16px}
button{color:#193a33;background:none;border:1px solid #aebcb1;border-radius:32px;padding:10px 15px;cursor:pointer;font:inherit}
button.active,button:hover{background:#193a33;color:white}aside{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:16px}
section{padding:18px;border-radius:20px;background:#193a33;color:white;font-size:14px}
h3{margin:3px 0 18px;color:#d4ecaa;font-size:15px}
article{white-space:pre-line;background:#fff;color:#152f29;padding:15px;border-radius:12px;margin-bottom:6px}
div{display:flex;gap:4px;margin:4px 0}span{flex:1;background:#33564c;text-align:center;padding:9px 2px;border-radius:7px;font-size:13px}
footer{margin-top:24px;color:#546a5f;font-size:14px}
@media print{nav{display:none}section[hidden]{display:block}main{padding:0}aside{grid-template-columns:1fr 1fr 1fr;gap:6px}section{padding:9px;font-size:12px}span{font-size:11px}*{print-color-adjust:exact}h1{font-size:32px}}
</style><main><header>КОНТУР &nbsp; / &nbsp; БАРБЕРШОП <small>ДЕМО-ПРОЕКТ &nbsp; • &nbsp; TELEGRAM</small></header>
<h1>От выбора услуги<br>до подтверждения визита</h1>
<p>Клиент видит цену, длительность и свободное время. Администратор получает все детали в одной карточке и отвечает одним нажатием.</p>
<nav><button onclick="show(0)">01 &nbsp; Как выбирают время</button><button onclick="show(1)">02 &nbsp; Как подтверждают запись</button></nav>
<aside>""" + "".join(panels) + """</aside>
<footer>Макеты экранов бота · Данные вымышлены · Кнопки внутри карточек для иллюстрации<strong>Михаил / Разработка Telegram-ботов</strong></footer></main>
<script>function show(n){document.querySelectorAll('section').forEach((s,i)=>s.hidden=n?i<2:i>=2);
document.querySelectorAll('button').forEach((b,i)=>b.classList.toggle('active',i===n))}show(1);if(location.hash==='#card')document.querySelector('nav').style.display='none'</script></html>"""
Path(__file__).with_name("Kontur.html").write_text(page, encoding="utf-8")
docs = Path(__file__).with_name("docs")
docs.mkdir(exist_ok=True)
(docs / "index.html").write_text(page, encoding="utf-8")
