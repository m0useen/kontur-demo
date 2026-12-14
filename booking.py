from datetime import datetime, timedelta, timezone
import sqlite3

MSK = timezone(timedelta(hours=3))
SERVICES = {
    "cut": ("Стрижка", 1500, 60),
    "beard": ("Оформление бороды", 900, 30),
    "both": ("Стрижка и борода", 2100, 90),
}
TEAM = {"a": "Артём", "m": "Максим"}
STATUS = {"wait": "Ожидает подтверждения", "ok": "Запись подтверждена",
          "no": "Администратор отклонил заявку", "cancel": "Клиент отменил запись"}
HEADER = "<b>КОНТУР</b>   /   Барбершоп   ·   Демо\n\n"
HOME = ("⌂  В начало", "home")


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS visits(
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER, service TEXT,
        barber TEXT, start INTEGER, finish INTEGER, state TEXT DEFAULT 'wait',
        reminded INTEGER DEFAULT 0)""")
    db.execute("CREATE INDEX IF NOT EXISTS agenda ON visits(owner, start)")
    return db


def stamp(ts):
    d = datetime.fromtimestamp(ts, MSK)
    day = "пн вт ср чт пт сб вс".split()[d.weekday()]
    return f"{day}, {d:%d.%m} · {d:%H:%M}"


def details(service, barber, ts):
    title, price, minutes = SERVICES[service]
    amount = f"{price:,}".replace(",", " ")
    return (f"<b>{title}</b> · {amount} ₽\nМастер — {TEAM[barber]}\n"
            f"{stamp(ts)} МСК · {minutes} мин")


def slots(db, owner, service, barber, now):
    morning = datetime.fromtimestamp(now, MSK).replace(hour=10, minute=0, second=0, microsecond=0)
    busy = db.execute("""SELECT start,finish FROM visits WHERE owner=?
        AND state IN ('wait','ok') AND finish>?""", (owner, now)).fetchall()
    length = SERVICES[service][2] * 60
    result = {}
    for offset in range(7):
        day = morning + timedelta(days=offset)
        opening = int(day.timestamp())
        for ts in range(opening, opening + 9*3600 - length + 1, 1800):
            if ts <= now:
                continue
            if any(start < ts+length and end > ts
                   for start, end in busy):
                continue
            result.setdefault(day.strftime("%Y%m%d"), []).append(ts)
    return result


def grid(items, width=1):
    return [items[i:i+width] for i in range(0, len(items), width)]


def screen(db, owner, action, now):
    def page(body, rows):
        return HEADER + body, rows + [[HOME]]

    if action == "home":
        return (HEADER + "<b>Когда вам удобно?</b>\nЕжедневно с 10 до 19 по Москве.\n\n"
                "Оформите пробную запись и подтвердите её в роли администратора. "
                "Демо видите только вы. Реального визита не будет.",
                [[("✂  Выбрать услугу", "services")], [("Мои записи", "mine")],
                 [("За стойку администратора →", "desk")]])
    if action == "services":
        return page("<b>01   /   Услуга</b>\nЦена и время указаны за один визит.",
                    [[(f"{name} · {price} ₽ · {minutes} мин", f"team:{key}")]
                     for key, (name, price, minutes) in SERVICES.items()])
    if action in ("mine", "desk"):
        admin = action == "desk"
        title = "Заявки администратора" if admin else "Мои записи"
        records = db.execute("""SELECT * FROM visits WHERE owner=? AND start>?
            AND state IN ('wait','ok') ORDER BY start""", (owner, now)).fetchall()
        if not records:
            return page(f"<b>{title}</b>\nПока нет предстоящих визитов.",
                        [[("Создать пробную запись", "services")]])
        return page(f"<b>{title}</b>\n○ На рассмотрении   ·   ✓ Подтверждено\nВремя московское",
                    [[(("○ " if r["state"] == "wait" else "✓ ") + stamp(r["start"]) +
                       " · " + TEAM[r["barber"]], f"{action}:{r['id']}")] for r in records])

    verb, *args = action.split(":")
    if verb == "team":
        service, = args
        return page(f"<b>02   /   Мастер</b>\n{SERVICES[service][0]}",
                    [[(name, f"day:{service}:{key}") for key, name in TEAM.items()],
                     [("‹  Услуги", "services")]])
    if verb in ("day", "time", "review", "book"):
        service, barber, *value = args
        label = SERVICES[service][0] + " · " + TEAM[barber]
        key = f"{service}:{barber}"
        days = slots(db, owner, service, barber, now)
        if verb == "day":
            buttons = [(stamp(times[0]).split(" ·")[0], f"time:{key}:{date}")
                       for date, times in days.items()]
            return page(f"<b>03   /   Дата</b>\n{label}" + ("" if days else "\nСвободных мест нет."),
                        grid(buttons, 2) + [[("‹  Мастера", f"team:{service}")]])
        raw, = value
        back = [("‹  Даты", f"day:{key}")]
        if verb == "time" and raw in days:
            times = days[raw]
            return page(f"<b>04   /   Время по Москве</b>\n{label}\n{stamp(times[0]).split(' ·')[0]}",
                        grid([(stamp(t)[-5:], f"review:{key}:{t}") for t in times], 4) + [back])
        ts = int(raw)
        date = next((d for d, times in days.items() if ts in times), None)
        if not date:
            return page("Это время уже недоступно. Выберите другое окно.", [back, [("Мои записи","mine")]])
        if verb == "review":
            return page("<b>Проверьте запись</b>\n\n" + details(service, barber, ts),
                        [[("Отправить заявку", f"book:{key}:{ts}")],
                         [("‹  Изменить время", f"time:{key}:{date}")]])
        count = db.execute("""SELECT count(*) FROM visits WHERE owner=? AND start>?
                            AND state IN ('wait','ok')""", (owner, now)).fetchone()[0]
        if count >= 5:
            return page("В демо можно держать до пяти записей. Отмените одну из них.", [[("Мои записи","mine")]])
        visit = db.execute("""INSERT INTO visits(owner,service,barber,start,finish)
                              VALUES(?,?,?,?,?)""",
                           (owner,service,barber,ts,ts+SERVICES[service][2]*60)).lastrowid
        return screen(db, owner, f"mine:{visit}", now)

    visit, = args
    row = db.execute("SELECT * FROM visits WHERE id=? AND owner=?", (int(visit), owner)).fetchone()
    if not row or row["start"] <= now:
        return page("Запись недоступна.", [[("Мои записи", "mine")]])
    state = row["state"]
    if verb in ("ok", "no", "cancel"):
        if state == "wait" or (state == "ok" and verb == "cancel"):
            db.execute("UPDATE visits SET state=? WHERE id=?", (verb, row["id"]))
            state = verb
        verb = "mine"
    admin = verb == "desk"
    role = "Администратор" if admin else "Клиент"
    body = (f"<b>{role}   /   № {visit}</b>\n\n" + details(row["service"], row["barber"], row["start"])
            + f"\n\n<b>{STATUS[state]}</b>")
    rows = []
    if state == "wait" and admin:
        rows.append([("✓  Подтвердить", f"ok:{visit}"), ("Отклонить", f"no:{visit}")])
    if not admin and state in ("wait","ok"):
        rows.append([("Открыть как администратор →", f"desk:{visit}")])
        rows.append([("Отменить запись", f"ask:{visit}")])
    if verb == "ask" and state in ("wait","ok"):
        return page(body + "\n\nОтменить визит?", [[("Да, отменить", f"cancel:{visit}")],
                                                   [("Оставить", f"mine:{visit}")]])
    if state == "ok":
        body += "\nНапоминание придёт в течение последнего часа до визита."
    if state in ("no", "cancel"):
        rows.append([("Записаться заново", "services")])
    rows.append([("Все заявки", "desk") if admin else ("Мои записи", "mine")])
    return page(body, rows)


def respond(db, owner, action, now):
    with db:
        db.execute("BEGIN IMMEDIATE")
        return screen(db, owner, action, now)
